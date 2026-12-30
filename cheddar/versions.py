"""Earlier versions of the files in chosen folders, so that a change or a delete can be taken back.

The copies lie in Cheddar's own folder, under "versions", named by what is in them, so that the same content is kept once. What they
are copies of is written in versions.db next to them. None of it goes into a backup. A copy counts only once all of it is on the disk
and it is written in that list, so a crash leaves at most a part that is swept away at the next start.
"""

import difflib
import hashlib
import logging
import os
import shutil
import sqlite3
import stat
import threading
import time
import unicodedata
import uuid
import zlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import CheddarError, gather, waiting
from .longpaths import long

log = logging.getLogger("cheddar")

ON, FOLDERS, LIMIT, LAST = "undo on", "undo folders", "undo limit", "undo last"
SEEN = "undo seen"              # {folder: when it was last walked through}: what appears in it after that is new
GIGABYTES = 5
DAYS = 14
LARGE = 50 << 20            # bytes: a larger file is never copied
MOST = 60_000               # files that are followed
AGAIN, LATELY, HOT = 300, 30, 1800     # seconds: between two walks, between two looks at files that changed less than HOT ago
UNSURE = 2.0                # seconds: a file changed this shortly before it was read is read again at the next look
FIRST = set("txt md markdown csv doc docx odt rtf xls xlsx ods ppt pptx odp pdf tex py js ts cs cpp c h hpp java kt go rs json yaml yml xml html css sh ps1 bat "
            "sql ipynb shader unity prefab asmdef".split())
TEXT = set("txt md markdown csv tex py js ts cs cpp c h hpp java kt go rs json yaml yml xml html css sh ps1 bat sql ipynb shader unity prefab asmdef ini cfg toml log srt".split())
# What may be opened as it is. Anything else could start a program by being opened, so it is opened as words, or not at all.
SAFE_TO_OPEN = set("txt md csv doc docx odt rtf xls xlsx ods ppt pptx odp pdf png jpg jpeg gif webp bmp json log".split())

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, size INTEGER NOT NULL, mtime INTEGER NOT NULL, gone REAL, fresh INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS versions (id INTEGER PRIMARY KEY, file INTEGER NOT NULL, sha TEXT NOT NULL, at REAL NOT NULL, size INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS versions_file ON versions(file, at);
CREATE TABLE IF NOT EXISTS blobs (sha TEXT PRIMARY KEY, stored INTEGER NOT NULL, packed INTEGER NOT NULL);
"""


def plain(words):
    """For comparing names: capitals and accents don't count."""
    return "".join(c for c in unicodedata.normalize("NFD", words.casefold()) if not unicodedata.combining(c))


def midnight(now):
    return datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def as_text(data):
    """The lines of a text file, or None if it isn't one."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace").splitlines()
    if b"\0" in data:
        return None
    for code in ("utf-8-sig", "cp1253"):        # cp1253 is what Greek Windows wrote before
        try:
            return data.decode(code).splitlines()
        except UnicodeDecodeError:
            pass
    return None


@dataclass
class Version:
    id: int
    file: int
    sha: str
    at: float           # when the file came to have this content
    size: int


@dataclass
class File:
    id: int
    path: str
    size: int
    mtime: int
    gone: float
    fresh: int          # it appeared while I was following its folder

    @property
    def name(self):
        return os.path.basename(self.path)


def walk(roots, stop, skip):
    """(path, size, mtime_ns) of the files under the chosen folders. Never a link, a cloud file that is only online, or `skip`."""
    waiting_ = [(r, _is_assets(r)) for r in roots]
    while waiting_ and not stop():
        here, assets = waiting_.pop()
        try:
            with os.scandir(long(here)) as entries:
                entries = list(entries)
        except OSError:
            continue
        unity = gather.unity_project({e.name for e in entries})
        for entry in entries:
            path = os.path.join(here, entry.name)
            try:
                info = entry.stat(follow_symlinks=False)
                if gather.skipped(entry, info) or path == skip:
                    continue
                if stat.S_ISDIR(info.st_mode):
                    inside = assets or unity and entry.name == "Assets"
                    if entry.name.lower() not in (gather.NOT_IN_ASSETS | {"library"} if inside else gather.NOT_FOLDERS):
                        waiting_.append((path, inside))
                    continue
                if not stat.S_ISREG(info.st_mode) or info.st_size > LARGE or entry.name.lower() in ("desktop.ini", "thumbs.db"):
                    continue
                if not assets and gather.SECRET.search(entry.name) or entry.name.lower().endswith((*waiting.PARTS, ".tmp")):
                    continue
                path.encode()
            except (OSError, UnicodeEncodeError):
                continue
            yield path, info.st_size, info.st_mtime_ns


def _is_assets(folder):
    return os.path.basename(folder) == "Assets" and os.path.isdir(os.path.join(os.path.dirname(folder), "ProjectSettings"))


class Versions:
    def __init__(self, store, computer, playing=lambda: False, clock=time.time, idle=None):
        self.store, self.computer, self.playing, self.clock = store, computer, playing, clock
        self.idle = idle or computer.idle
        self.folder = store.folder / "versions"
        self.lock = threading.RLock()
        self.db = None
        self.state, self.done, self.total, self.full, self.trouble = "waiting", 0, 0, False, ""
        self.wake, self.stopping, self.thread = threading.Event(), threading.Event(), None
        self.next = 0.0

    # -- settings -------------------------------------------------------------------------------------------------------

    @property
    def on(self):
        return self.store.get_state(ON, False)

    def usual(self):
        found = [self.computer.folder(n) for n in ("documents", "desktop")]
        found += [Path(where) / "Assets" for _, where, _ in self.computer.unity_projects()]
        return list(dict.fromkeys(str(Path(f).resolve()) for f in found if f and os.path.isdir(f)))

    def folders(self):
        kept = self.store.get_state(FOLDERS, None)
        return self.usual() if kept is None else kept

    def add_folder(self, asked):
        folder = Path(os.path.expanduser(asked.strip().strip('"')))
        if not folder.is_absolute() or not folder.is_dir():
            raise CheddarError("I can't find that folder. Give its whole path, like C:\\Users\\you\\Documents.")
        folder = folder.resolve()
        if folder == Path(folder.anchor):
            raise CheddarError("That is a whole drive. Pick a folder on it.")
        if folder == self.store.folder.resolve() or self.store.folder.resolve() in folder.parents:
            raise CheddarError("That is my own folder.")
        self.store.set_state(FOLDERS, list(dict.fromkeys([*self.folders(), str(folder)])))
        self.soon()

    def remove_folder(self, folder):
        """Stop following a folder, and delete the copies of what was in it."""
        rest = [f for f in self.folders() if f != folder]
        self.store.set_state(FOLDERS, rest)
        with self.lock:
            for file in self.all():
                if _under(file.path, folder) and not any(_under(file.path, r) for r in rest):
                    self._drop_file(file.id)
        self.store.set_state(SEEN, {f: at for f, at in self.store.get_state(SEEN, {}).items() if f != folder})

    @property
    def limit(self):
        return self.store.get_state(LIMIT, GIGABYTES)

    def set_limit(self, gigabytes):
        if not 1 <= gigabytes <= 500:
            raise CheddarError("Pick between 1 and 500 GB.")
        self.store.set_state(LIMIT, gigabytes)
        self.full = False
        self.soon()

    def switch(self, on):
        self.store.set_state(ON, bool(on))
        if on:
            if self.store.get_state(FOLDERS, None) is None:
                self.store.set_state(FOLDERS, self.usual())
            self.soon()
            self.start()
        else:
            self.stop()

    def soon(self):
        self.next = 0.0
        self.wake.set()

    # -- the list and the copies ----------------------------------------------------------------------------------------

    def _open(self):
        with self.lock:
            if self.db is None:
                (self.folder / "objects").mkdir(parents=True, exist_ok=True)
                if os.name == "posix":
                    os.chmod(self.folder, 0o700)
                self.db = sqlite3.connect(self.folder / "versions.db", check_same_thread=False)
                self.db.execute("PRAGMA journal_mode = WAL")
                self.db.execute("PRAGMA secure_delete = ON")
                with self.db:
                    self.db.executescript(SCHEMA)
                self._sweep_blobs()         # what a crash left behind
            return self.db

    def _rows(self, sql, *args):
        with self.lock:
            if self.db is None and not (self.folder / "versions.db").is_file():
                return []       # nothing was ever kept: don't make the folder for asking
            return self._open().execute(sql, args).fetchall()

    def _write(self, sql, *args):
        with self.lock, self._open() as db:
            return db.execute(sql, args)

    def all(self):
        return [File(*r) for r in self._rows("SELECT * FROM files")]

    def file(self, number):
        return next((File(*r) for r in self._rows("SELECT * FROM files WHERE id = ?", number)), None)

    def versions(self, file_id):
        """Oldest first."""
        return [Version(*r) for r in self._rows("SELECT * FROM versions WHERE file = ? ORDER BY at, id", file_id)]

    def _history(self):
        """{file: its versions, oldest first}, for all of them at once."""
        out = {}
        for r in self._rows("SELECT * FROM versions ORDER BY file, at, id"):
            out.setdefault(r[1], []).append(Version(*r))
        return out

    def version(self, number):
        return next((Version(*r) for r in self._rows("SELECT * FROM versions WHERE id = ?", number)), None)

    def used(self):
        return self._rows("SELECT COALESCE(SUM(stored), 0) FROM blobs")[0][0] if self.db or (self.folder / "versions.db").is_file() else 0

    def count(self):
        return self._rows("SELECT COUNT(*) FROM files WHERE gone IS NULL")[0][0] if self.db or (self.folder / "versions.db").is_file() else 0

    def _blob(self, sha):
        return self.folder / "objects" / sha[:2] / sha

    def read(self, sha):
        """What a copy holds, checked against its name."""
        row = self._rows("SELECT packed FROM blobs WHERE sha = ?", sha)
        try:
            data = Path(long(self._blob(sha))).read_bytes()
            data = zlib.decompress(data) if row and row[0][0] else data
        except (OSError, zlib.error):
            data = None
        if data is None or hashlib.sha256(data).hexdigest() != sha:
            raise CheddarError("That copy is damaged.")
        return data

    def _keep_blob(self, data, sha, must):
        """Put content on the disk, if it isn't there. Returns False if there is no room for it."""
        row = self._rows("SELECT stored FROM blobs WHERE sha = ?", sha)
        blob = self._blob(sha)
        if row and blob.is_file() and blob.stat().st_size == row[0][0]:
            return True
        packed = zlib.compress(data, 6)
        packed, is_packed = (packed, 1) if len(packed) < len(data) else (data, 0)
        if not must and not self._make_room(len(packed)):
            return False
        blob.parent.mkdir(exist_ok=True)
        part = blob.with_name(f"{sha}.{uuid.uuid4().hex}.part")
        try:
            with open(long(part), "wb") as out:
                out.write(packed)
                out.flush()
                os.fsync(out.fileno())
            os.replace(long(part), long(blob))
        finally:
            Path(long(part)).unlink(missing_ok=True)
        self._write("INSERT OR REPLACE INTO blobs VALUES (?, ?, ?)", sha, len(packed), is_packed)
        return True

    def capture(self, path, must=False, fresh=0.0):
        """Keep the content that a file has now. Returns the sha, or None if it can't be read just now or there is no room.

        `must`: it is about to be replaced, so it is kept whatever the limit. `fresh`: when its folder was last walked through
        without it, so that it has appeared since."""
        try:
            before = os.stat(long(path), follow_symlinks=False)
            # reading a file that is only online would download it
            if not stat.S_ISREG(before.st_mode) or before.st_size > LARGE or (getattr(before, "st_file_attributes", 0) or 0) & gather.AWAY:
                return None
            with open(long(path), "rb") as file:
                data = file.read(LARGE + 1)
            after = os.stat(long(path), follow_symlinks=False)
        except OSError:
            return None
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or len(data) != after.st_size:
            return None         # somebody is writing it. The next look gets it
        sha, now = hashlib.sha256(data).hexdigest(), self.clock()
        if not data and not must and abs(now - after.st_mtime) < UNSURE:
            return None         # many programs empty a file first and then write it. The next look gets it
        with self.lock:
            self._open()
            if not must and not any(_under(path, r) for r in self.folders()):
                return None         # its folder was taken off the list a moment ago
            if not self._keep_blob(data, sha, must):
                self.full = True
                return None
            row = self._rows("SELECT id FROM files WHERE path = ?", path)
            number = row[0][0] if row else self._write("INSERT INTO files (path, size, mtime, fresh) VALUES (?, 0, 0, ?)", path, int(bool(fresh))).lastrowid
            last = self.versions(number)
            mtime = min(after.st_mtime, now)
            if not last or last[-1].sha != sha:
                # A file that was copied here keeps its old date: what counts then is when I saw it.
                at = mtime if mtime > (last[-1].at if last else fresh) else now
                self._write("INSERT INTO versions (file, sha, at, size) VALUES (?, ?, ?, ?)", number, sha, at, len(data))
            # Two writes within a moment can leave the same size and date, so such a file is read again.
            sure = abs(now - after.st_mtime) > UNSURE
            self._write("UPDATE files SET size = ?, mtime = ?, gone = NULL WHERE id = ?", after.st_size, after.st_mtime_ns if sure else -1, number)
        return sha

    # -- room ------------------------------------------------------------------------------------------------------------

    def _droppable(self):
        """[(when it stopped being current, id)] of the versions that may go. The newest of each file stays, and so does the one
        from before today, which is what "undo my day" needs."""
        today, out = midnight(self.clock()), []
        for all_ in self._history().values():
            keep = {all_[-1].id, next((v.id for v in reversed(all_) if v.at < today), all_[-1].id)}
            out += [(after.at, v.id) for v, after in zip(all_, all_[1:]) if v.id not in keep]
        return sorted(out)

    def _drop_version(self, number):
        version = self.version(number)
        self._write("DELETE FROM versions WHERE id = ?", number)
        if version and not self._rows("SELECT 1 FROM versions WHERE sha = ? LIMIT 1", version.sha):
            self._write("DELETE FROM blobs WHERE sha = ?", version.sha)
            try:
                os.remove(long(self._blob(version.sha)))
            except OSError:
                pass        # the sweep at the next start gets it

    def _make_room(self, more):
        """Is there room for this much more, after the oldest copies that may go have gone?"""
        limit, used = self.limit * 1e9, self.used()
        for _, number in self._droppable() if used + more > limit else []:
            self._drop_version(number)
            used = self.used()
            if used + more <= limit:
                break
        return used + more <= limit

    def prune(self):
        """What is older than two weeks goes."""
        old = self.clock() - DAYS * 86400
        with self.lock:
            if self.db is None and not (self.folder / "versions.db").is_file():
                return
            for until, number in self._droppable():
                if until < old:
                    self._drop_version(number)
            for file in self.all():
                if file.gone and file.gone < old:
                    self._drop_file(file.id)
            self._make_room(0)
            self._clean_opened()

    def _drop_file(self, number):
        for version in self.versions(number):
            self._drop_version(version.id)
        self._write("DELETE FROM files WHERE id = ?", number)

    def _sweep_blobs(self):
        """Delete copies that nothing points to, and halves of copies."""
        used = {r[0] for r in self._rows("SELECT sha FROM versions")}
        kept = {r[0] for r in self._rows("SELECT sha FROM blobs")}
        for sha in kept - used:
            self._write("DELETE FROM blobs WHERE sha = ?", sha)
        for place in (self.folder / "objects").glob("*/*"):
            if place.name not in used:
                try:
                    place.unlink()
                except OSError:
                    pass
        # A version whose copy is gone can't be brought back, so it isn't offered.
        for sha in [s for s in used if not self._blob(s).is_file()]:
            self._write("DELETE FROM versions WHERE sha = ?", sha)
            self._write("DELETE FROM blobs WHERE sha = ?", sha)

    def clear(self):
        """Delete every copy. The files themselves aren't touched."""
        with self.lock:
            if self.db:
                self.db.close()
                self.db = None
            shutil.rmtree(self.folder, onerror=_writable_again)
            self.store.set_state(LAST, None)
            self.store.set_state(SEEN, {})
            self.full, self.done, self.total = False, 0, 0

    # -- looking --------------------------------------------------------------------------------------------------------

    def halted(self):
        return self.stopping.is_set() or not self.on or self.store.ghost or self.playing()

    def pass_(self):
        """Once through the chosen folders: new and changed files are copied, and what is gone is noted."""
        roots = [r for r in self.folders() if os.path.isdir(r)]
        known = {f.path: f for f in self.all()}
        found = {}
        for path, size, mtime in walk(roots, self.halted, str(self.store.folder.resolve())):
            found[path] = (size, mtime)
            if len(found) >= MOST:
                break
        if self.halted():
            return False
        changed = [p for p, f in found.items() if p in known and (known[p].gone or (known[p].size, known[p].mtime) != f)]
        new = [p for p in found if p not in known]
        new.sort(key=lambda p: (p.rpartition(".")[2].lower() not in FIRST, -found[p][1]))
        there = [r for r in roots if os.path.isdir(r)]      # a drive that was pulled out meanwhile has not lost its files
        seen, started = self.store.get_state(SEEN, {}), self.clock()
        for path, file in known.items():
            if path not in found and not file.gone and any(_under(path, r) for r in there) and not os.path.lexists(long(path)):
                self._write("UPDATE files SET gone = ? WHERE id = ?", self.clock(), file.id)
        self.total, self.done = len(found), len(found) - len(changed) - len(new)
        self.state = "copying"
        self.full = False
        for path in changed + new:
            if self.halted():
                return False
            fresh = max((at for r, at in seen.items() if _under(path, r)), default=0.0)
            if self.capture(path, fresh=fresh) is None and self.full and path not in known:
                break           # no more first copies. Changes of what is followed still have their turn
            self.done += 1
            self._breathe(found[path][0])
        self.store.set_state(SEEN, {r: started for r in there})
        self.prune()
        self.state = "ready"
        return True

    def lately(self):
        """Only the files that changed a short while ago: they are likely to change again."""
        hot = self._rows("SELECT * FROM files WHERE gone IS NULL AND id IN (SELECT file FROM versions WHERE at > ?)", self.clock() - HOT)
        for file in (File(*r) for r in hot):
            if self.halted():
                return
            try:
                info = os.stat(long(file.path), follow_symlinks=False)
            except OSError:
                continue
            if (info.st_size, info.st_mtime_ns) != (file.size, file.mtime):
                self.capture(file.path)

    def _breathe(self, size):
        """Stay out of the way while somebody uses the computer."""
        idle = self.idle()
        if idle is None or idle < 60:
            self.stopping.wait(0.02 + size / 40e6)

    def step(self):
        asked = self.wake.is_set()
        self.wake.clear()
        if not self.on or self.store.ghost:
            self.state = "off"
        elif self.playing():
            self.state = "resting"
        else:
            try:
                if asked or time.monotonic() >= self.next:
                    if self.pass_():
                        self.next, self.trouble = time.monotonic() + AGAIN, ""
                else:
                    self.lately()
            except Exception as error:      # the names of files stay out of the log
                log.error("keeping old versions failed: %s", type(error).__name__)
                self.trouble, self.next = ("The disk is full." if getattr(error, "errno", 0) == 28 else "Something went wrong while I copied your files."), time.monotonic() + AGAIN

    def start(self):
        if not self.on:
            try:
                self.prune()        # copies grow old while it is off, too
            except Exception as error:
                log.error("tidying old versions failed: %s", type(error).__name__)
            return
        if self.thread and self.thread.is_alive():
            return
        self.stopping.clear()
        self.thread = threading.Thread(target=self._run, name="old versions", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.wake.set()
        if self.thread:
            self.thread.join(10)
        with self.lock:
            if self.db:
                self.db.close()
                self.db = None

    def _run(self):
        _background()
        while not self.stopping.is_set():
            self.step()
            self.wake.wait(LATELY)

    def _clean_opened(self):
        """The copies that were opened to look at go after a day."""
        for old in (self.folder / "open").glob("*"):
            if self.clock() - old.stat().st_mtime > 86400:
                _writable_again(os.remove, str(old), None)

    # -- asking ----------------------------------------------------------------------------------------------------------

    def named(self, words):
        """The followed files that these words name: the whole name, else the name without its ending, else all words in it.
        The one that changed last comes first."""
        wanted = plain(words.strip()).replace(" dot ", ".")
        files, history = self.all(), self._history()
        for good in (lambda n: n == wanted, lambda n: os.path.splitext(n)[0] == wanted,
                     lambda n: len(wanted) > 2 and all(w in n for w in wanted.split())):
            found = [f for f in files if good(plain(f.name))]
            if found:
                return sorted(found, key=lambda f: -max((v.at for v in history.get(f.id, ())), default=0))
        return []

    def current(self, file):
        """The sha of what is on the disk now, or None if the file isn't there or can't be read."""
        try:
            with open(long(file.path), "rb") as f:
                return hashlib.sha256(f.read(LARGE + 1)).hexdigest()
        except OSError:
            return None

    def pick(self, file, start=None, end=None):
        """The version to bring back. With a time (`end`; `start` if that stretch isn't over): what it was then. Without: the last
        one that differs from what is there now. None if there is nothing to go back to."""
        versions, now = self.versions(file.id), self.current(file)
        if not versions:
            return None
        if end is None:
            return next((v for v in reversed(versions) if v.sha != now), None)
        at = end if end < self.clock() - 60 else start if start is not None else end
        found = next((v for v in reversed(versions) if v.at <= at), None)
        return found or next((v for v in versions if v.at <= end), None)

    def changed(self, start, end):
        """[(file, "changed"|"new"|"deleted"|"renamed", when, lines or None, old name)] for a stretch of time, the latest first."""
        out, born, died = [], {}, {}
        history = self._history()
        for file in self.all():
            versions = history.get(file.id, [])
            inside = [v for v in versions if start <= v.at <= end]
            before = [v for v in versions if v.at < start]
            if file.gone and start <= file.gone <= end and versions:
                died.setdefault(versions[-1].sha, []).append(len(out))
                out.append((file, "deleted", file.gone, None, ""))
            elif inside and (before or len(versions) > 1 or not file.fresh):
                old, new = (before[-1] if before else inside[0]), inside[-1]
                if len(versions) == 1:      # changed before I had a first copy
                    out.append((file, "changed", new.at, None, ""))
                elif old.sha != new.sha:
                    out.append((file, "changed", new.at, self._lines(file, old, new), ""))
            elif inside and not file.gone:
                born.setdefault(versions[0].sha, []).append(len(out))
                out.append((file, "new", inside[-1].at, None, ""))
        drop = set()
        for sha, places in born.items():
            for new, old in zip(places, died.get(sha, [])):
                out[new] = (out[new][0], "renamed", out[old][2], None, out[old][0].name)
                drop.add(old)
        return sorted((r for i, r in enumerate(out) if i not in drop), key=lambda r: -r[2])

    def _texts(self, file, *versions):
        if file.name.rpartition(".")[2].lower() not in TEXT or any(v and v.size > 1 << 20 for v in versions):
            return None
        out = [as_text(self.read(v.sha)) if v else [] for v in versions]
        return None if any(t is None for t in out) else out

    def _lines(self, file, old, new):
        """How many lines were added, changed or taken out, for a text file."""
        try:
            texts = self._texts(file, old, new)
        except CheddarError:
            return None
        if not texts:
            return None
        codes = difflib.SequenceMatcher(None, *texts, autojunk=False).get_opcodes()
        return sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in codes if tag != "equal")

    def difference(self, number, most=400):
        """The lines that differ between a kept version and what is there now, for the page."""
        version = self.version(number)
        file = version and self.file(version.file)
        texts = file and self._texts(file, version)
        if not texts:
            return None
        try:
            with open(long(file.path), "rb") as f:
                now = as_text(f.read((1 << 20) + 1)[:1 << 20]) or []
        except OSError:
            now = []
        return list(difflib.unified_diff(texts[0], now, "then", "now", lineterm="", n=2))[2:most]

    # -- bringing back ----------------------------------------------------------------------------------------------------

    def _safe_place(self, file):
        """Never through a link: a folder that was swapped for one must not take the file somewhere else."""
        parent = os.path.dirname(file.path)
        real = parent
        while not os.path.lexists(long(real)):
            real = os.path.dirname(real)
        if os.path.normcase(os.path.realpath(real)) != os.path.normcase(real) or os.path.islink(file.path) or not any(_under(file.path, r) for r in self.folders()):
            raise CheddarError("That folder isn't where it was, so I left it.")

    def restore(self, number):
        """Put a kept version back in place of the file. The one that is there is kept first. Returns the file."""
        if self.store.ghost:
            raise CheddarError("Ghost mode is on.")
        version = self.version(number)
        file = version and self.file(version.file)
        if not file:
            raise CheddarError("I don't have that version any more.")
        data = self.read(version.sha)
        self._safe_place(file)
        there = os.path.lexists(long(file.path))
        kept = None
        if there:
            kept = self.capture(file.path, must=True)
            if kept is None:
                raise CheddarError(f"I can't read {file.name} as it is now, so I left it. Close it and try again.")
        self._put(file, data, kept)
        self.store.set_state(LAST, {"file": file.id, "back": kept, "put": version.sha, "at": self.clock()})
        return file

    def _put(self, file, data, expected):
        """Write next to it, then swap in one step. `expected`: what the file must still hold, or None if there is none."""
        part = os.path.join(os.path.dirname(file.path), f".cheddar-{uuid.uuid4().hex}.part")
        try:
            os.makedirs(long(os.path.dirname(file.path)), exist_ok=True)
            with open(long(part), "xb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            if expected:
                if not os.stat(long(file.path)).st_mode & stat.S_IWUSR:
                    raise CheddarError(f"{file.name} is read only, so I left it.")
                shutil.copymode(long(file.path), long(part))
                if self.current(file) != expected:
                    raise CheddarError(f"{file.name} changed just now, so I left it. Try again.")
            os.replace(long(part), long(file.path))
        except PermissionError:
            raise CheddarError(f"{file.name} is open in a program. Close it and try again.") from None
        except OSError as error:
            raise CheddarError(f"I couldn't write {file.name} ({error.strerror}).") from None
        finally:
            Path(long(part)).unlink(missing_ok=True)
        self.capture(file.path, must=True)

    def undo(self):
        """Take back the last bringing back."""
        last = self.store.get_state(LAST, None)
        file = last and self.file(last["file"])
        if not file:
            raise CheddarError("There is nothing to undo.")
        if self.store.ghost:
            raise CheddarError("Ghost mode is on.")
        self._safe_place(file)
        if self.current(file) != last["put"]:
            raise CheddarError(f"{file.name} changed since then, so I left it.")
        if last["back"]:
            self._put(file, self.read(last["back"]), last["put"])
        else:           # it had been deleted: it goes again, and its copy stays
            try:
                os.remove(long(file.path))
            except OSError:
                raise CheddarError(f"{file.name} is open in a program. Close it and try again.") from None
            self._write("UPDATE files SET gone = ? WHERE id = ?", self.clock(), file.id)
        self.store.set_state(LAST, None)
        return file

    def open_copy(self, number):
        """A read-only copy of a version, to look at. Returns its path."""
        version = self.version(number)
        file = version and self.file(version.file)
        if not file:
            raise CheddarError("I don't have that version any more.")
        data = self.read(version.sha)
        stem, ending = os.path.splitext(file.name)
        if ending[1:].lower() not in SAFE_TO_OPEN:
            if as_text(data[:4096]) is None:
                raise CheddarError("Opening that kind of file could start something. Bring it back instead.")
            ending += ".txt"
        place = self.folder / "open"
        place.mkdir(exist_ok=True)
        self._clean_opened()
        copy = place / f"{stem[:80]} from {datetime.fromtimestamp(version.at):%d-%m %H.%M} v{version.id}{ending}"
        if not copy.exists():
            Path(long(copy)).write_bytes(data)
            os.utime(long(copy), (self.clock(), self.clock()))
            os.chmod(long(copy), stat.S_IRUSR)
        return str(copy)


def _under(path, folder):
    """Does it lie in that folder, however the letters are written there?"""
    path, folder = os.path.normcase(path), os.path.normcase(os.path.join(folder, ""))
    return path.startswith(folder)


def _writable_again(function, path, _):
    """Windows won't delete a read-only file."""
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        function(path)
    except OSError:
        pass


def _background():
    """Low priority for reading and writing, so that nothing else waits for it."""
    if os.name == "nt":
        import ctypes
        ctypes.windll.kernel32.SetThreadPriority(ctypes.c_void_p(-2), 0x00010000)        # -2: this thread
