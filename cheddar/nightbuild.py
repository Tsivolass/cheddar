"""Builds a Unity game at night, while nobody is at the computer, and says in the morning whether it worked or what stops it.

The project isn't touched while it's open in the editor: then I build from a copy of my own. The editor of the user is never closed. I keep the
computer awake while I build, and never wake it up or turn it off.
"""

import hashlib
import logging
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import CheddarError, pc, text, unity

log = logging.getLogger("cheddar")

EVERY = 30              # seconds between two looks whether I can begin
FROM, UNTIL = 1, 7      # hours of the day between which I build, unless somebody chose another one to begin at
EMPTY = 900             # seconds without a key or the mouse until nobody is there
BACK = 20               # seconds without them below which somebody is there again
LONGEST = 4 * 3600
ROOM = 3 << 30          # bytes that have to be free besides what a copy needs
KEEP = 3                # builds of each game
HISTORY = 12            # results
PARTS = ("Assets", "Packages", "ProjectSettings")       # what a project consists of. Unity makes all the rest from it
NOBODY = "Somebody was here all night, or the computer was asleep or off."
NOT_SHIPPED = re.compile(r"DoNotShip|BackUpThisFolder|DontShip", re.I)      # folders with help for finding mistakes, next to the game

_WHY = [(re.compile(p, re.I), words) for p, words in (
    (r"no valid unity editor license|license (?:is )?(?:not|in)valid|not (?:been )?activated|no unity editor license|com\.unity\.editor\.headless", "Unity didn't find its licence. Open Unity Hub and sign in."),
    (r"another unity instance is running|multiple unity instances", "The project was open somewhere else."),
    (r"build target .{0,60}(?:is )?not supported|module .{0,40}is not installed|platform .{0,30}not installed", "The part of Unity that builds for Windows isn't installed. Unity Hub can add it."),
    (r"no space left|not enough (?:disk )?space|disk full", "The disk is full."),
    (r"an error occurred while resolving packages|failed to resolve packages", "One of the project's packages couldn't be loaded."))]


class Stopped(Exception):
    """A build was stopped from outside. Its words say why, or are empty if nobody has to hear about it."""


def version_of(project):
    """The version of Unity that a project was made with, or ""."""
    try:
        words = (Path(project) / "ProjectSettings/ProjectVersion.txt").read_text("utf-8", "replace")
    except OSError:
        return ""
    found = re.search(r"^m_EditorVersion:\s*([\w.]+)", words, re.M)
    return found[1] if found else ""


def scenes(project):
    """The names of the scenes that a build has, or None if I can't read the list."""
    try:
        words = (Path(project) / "ProjectSettings/EditorBuildSettings.asset").read_text("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    if not words.startswith("%YAML"):
        return None
    return [Path(path.strip().strip("\"'")).stem for on, path in re.findall(r"-\s+enabled:\s*(\d)\s*\n\s+path:[ \t]*(.*)", words) if on == "1" and path.strip()]


def is_open(project):
    """Does an editor have this project? Its lock file can be left over from a crash, and then a copy does no harm either."""
    return (Path(project) / "Temp/UnityLockfile").exists()


def _files(root):
    """{path inside: (size, time)} of all files below a folder."""
    out, root = {}, Path(root)
    for folder, _, names in os.walk(root):
        for name in names:
            file = Path(folder, name)
            try:
                about = file.stat()
            except OSError:
                continue        # it went away just now
            out[file.relative_to(root).as_posix()] = about.st_size, about.st_mtime
    return out


def _changed(have, wanted):
    """Which files of `wanted` aren't the same in `have`. File systems keep the time with different exactness."""
    return [name for name, (size, at) in wanted.items() if name not in have or have[name][0] != size or abs(have[name][1] - at) > 2]


def bring_up_to_date(project, copy, check=lambda: None):
    """Make `copy` the same as the project, without what Unity makes itself. Only reads the project. `check()` raises if I have to stop."""
    for part in PARTS:
        source, target = Path(project) / part, Path(copy) / part
        wanted, have = _files(source), _files(target)
        for name in _changed(have, wanted):
            check()
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(source / name, target / name)
            except FileNotFoundError:
                pass        # deleted meanwhile
        for name in have.keys() - wanted.keys():
            (target / name).unlink(missing_ok=True)


def size_of(folder):
    return sum(size for name, (size, _) in _files(folder).items() if not NOT_SHIPPED.search(name.split("/")[0]))


def said_size(size):
    return f"{size / (1 << 30):.1f} GB" if size >= 1 << 30 else f"{max(1, round(size / (1 << 20)))} MB"


def troubles(words):
    """[Trouble] from the log of a build, each once."""
    out = []
    for line in words.splitlines():
        found = unity.COMPILER.match(line.strip())
        if found:
            one = unity.Trouble(found[1].replace("\\", "/"), int(found[2]), found[3], found[4].strip())
            if one not in out:
                out.append(one)
    return out[:50]


def why(words):
    """What else a log says about a build that failed, or ""."""
    return next((said for pattern, said in _WHY if pattern.search(words)), "")


def awake(on):
    """Keep this computer from going to sleep for as long as this thread runs, or let it again. The screen may turn off."""
    if pc.WINDOWS:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint32(0x80000000 | (0x00000001 if on else 0)))


def run(command):
    """Starts Unity, below everything else that wants the processor. What it starts itself comes after it as well."""
    low = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=low, start_new_session=not pc.WINDOWS)


def kill(process):
    """End a Unity that I started, with what it started."""
    if pc.WINDOWS:
        pc._quietly(["taskkill", "/PID", str(process.pid), "/T", "/F"], 10)
    else:
        import signal
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            pass
    if process.poll() is None:
        process.kill()
    try:
        process.wait(5)
    except subprocess.TimeoutExpired:
        log.warning("a build didn't want to end")


class NightBuild:
    """`busy()`: is a game or a call going on? `tell(words)`: says it, when somebody sits down in the morning. `ask(trouble)`: lets Claude explain an error."""

    def __init__(self, store, computer, tell=lambda words: None, busy=lambda: False, quiet=lambda: False, ask=None, folder=None, run=run, clock=time.time, wait=1.0, idle=None):
        self.store, self.computer, self.tell, self.busy, self.quiet, self.ask, self.start_unity, self.clock = store, computer, tell, busy, quiet, ask, run, clock
        self.folder, self.wait, self.idle = Path(folder or store.folder), wait, idle or computer.idle
        self.now = None             # {"name", "since", "copying"} while I build
        self.lock = threading.RLock()
        self.halt, self.stopping, self.thread = threading.Event(), threading.Event(), None

    # -- what somebody chose -------------------------------------------------------------------------------------------------------------------------

    @property
    def begins(self):
        return self.store.get_state("night build hour", FROM)

    @property
    def gives_way(self):
        """Stop at once when somebody comes back? Otherwise it goes on, below everything else."""
        return self.store.get_state("night build gives way", False)

    def jobs(self):
        """[{"name", "path", "every", "asked", "tried"}]. `tried`: the night in which it was last done."""
        return self.store.get_state("night builds", [])

    def _keep(self, rows):
        self.store.set_state("night builds", rows)

    def results(self):
        """The newest first: {"id", "name", "path", "ok", "at", "size", "file", "folder", "log", "errors", "why", "scenes", "copy", "took", "told"}. `ok` is None if nothing was built."""
        return self.store.get_state("night build results", [])

    def _add(self, **row):
        with self.lock:
            rows = [{"id": secrets.token_hex(4), "at": self.clock(), "told": False, "size": 0, "file": "", "folder": "", "log": "", "errors": [], "why": "", "scenes": [], "copy": False, "took": 0, **row},
                    *self.results()]
            self.store.set_state("night build results", rows[:HISTORY])

    def night(self):
        """The date of the evening before the night we are in, or of the next one."""
        return str((datetime.fromtimestamp(self.clock()) - timedelta(hours=12)).date())

    def in_the_night(self):
        hour = datetime.fromtimestamp(self.clock()).hour
        return self.begins <= hour < UNTIL if self.begins < UNTIL else hour >= self.begins or hour < UNTIL

    # -- what is said for it --------------------------------------------------------------------------------------------------------------------------------

    def project(self, name=""):
        """(name, path) of the project that is meant, the last one used if it has no name."""
        rows = self.computer.unity_projects()
        if not rows:
            raise CheddarError("I don't know any Unity projects on this computer. I get them from Unity Hub.")
        if not name:
            return rows[0][0], rows[0][1]
        found = pc.closest(name, rows, lambda p: p[0], least=0.75)[0]
        return found and (found[0], found[1])

    def plan(self, name, path, every=False):
        """Returns what to say."""
        version = version_of(path)
        if not self.computer.unity_editor(version):
            raise CheddarError(f"{name} needs Unity {version or 'in a version I can not tell'}, and I can't find it on this computer.")
        if scenes(path) == []:
            raise CheddarError(f"{name} has no scenes to build. Add them in Unity, under File, Build Settings.")
        with self.lock:
            old = next((j for j in self.jobs() if j["path"] == str(path)), {})
            job = {"name": name, "path": str(path), "every": every or old.get("every", False), "asked": self.clock(), "tried": ""}
            self._keep([*(j for j in self.jobs() if j["path"] != str(path)), job])
        hour = text.clock(datetime(2000, 1, 1, self.begins))
        return f"Okay, I'll build {name} {'every night' if every else 'tonight'} after {hour}, when nobody is here. Leave the computer on."

    def cancel(self, path=None):
        """No more builds, of one project or of all. Returns whether there was something to stop."""
        with self.lock:
            rows = self.jobs()
            kept = [j for j in rows if path and j["path"] != str(path)]
            self._keep(kept)
            running = self.now is not None and (path is None or self.now["path"] == str(path))
            if running:
                self.halt.set()
        return running or len(kept) < len(rows)

    def words(self, row):
        """How a build went, in a sentence or two."""
        name = row["name"]
        if row["ok"]:
            return f"The build of {name} works, {said_size(row['size'])}."
        if row["ok"] is None:
            return f"I didn't build {name}. {row['why']}"
        if row["errors"]:
            first, more = unity.Trouble(*row["errors"][0]), len(row["errors"]) - 1
            return f"The build of {name} broke. {unity.where(first)}: {self._meaning(row, first)}" + (f" And {more} more." if more else "")
        return f"The build of {name} broke. {row['why'] or 'The log does not say why.'}"

    def _meaning(self, row, trouble):
        """What an error means: what I know myself, then what Claude said about it, then Unity's words."""
        return unity.explain(trouble) or row.get("meaning") or trouble.words.rstrip(".") + "."

    def last(self):
        """What to say when somebody asks whether it worked."""
        if self.now:
            return f"I'm still building {self.now['name']}."
        rows = self.results()
        if rows:
            self.heard()
            return self.words(rows[0])
        jobs = self.jobs()
        return f"I haven't built {jobs[0]['name']} yet." if jobs else "I haven't built anything yet. Say: build my game tonight."

    def news(self):
        """What nobody heard yet about the last night, for the briefing. "" if there is nothing."""
        rows = [r for r in self.results() if not r["told"] and self.clock() - r["at"] < 20 * 3600]
        self.heard()
        return " ".join(self.words(r) for r in reversed(rows[:3]))

    def heard(self):
        with self.lock:
            rows = self.results()
            if any(not r["told"] for r in rows):
                self.store.set_state("night build results", [{**r, "told": True} for r in rows])

    # -- when -----------------------------------------------------------------------------------------------------------------------------------------------------------

    def tick(self):
        """One look: is it time to build, or to say how it went?"""
        if self.in_the_night():
            if self._free():
                night = self.night()
                for job in self.jobs():
                    if job["tried"] != night and not self.stopping.is_set() and self._free():
                        self._try(job, night)
            return
        self._missed()
        idle = self.idle()
        if any(not r["told"] for r in self.results()) and idle is not None and idle < 60 and not self.quiet() and not self.busy():
            words = self.news()
            if words:
                self.tell(words)

    def _free(self):
        idle = self.idle()
        return bool(idle is not None and idle >= EMPTY and not self.busy() and not self.store.ghost and self.computer.health()["plugged"])

    def _missed(self):
        """In the morning: say why something wasn't built. What was only for that night is over."""
        with self.lock:
            now = datetime.fromtimestamp(self.clock())
            last = datetime.combine(now.date() - timedelta(days=now.hour < UNTIL), datetime.min.time()).replace(hour=UNTIL)      # when the last night ended
            before = str(last.date() - timedelta(days=1))
            for job in self.jobs():
                if job["asked"] < last.timestamp() and job["tried"] < before and job.get("missed") != before:
                    self._change(job, None if not job["every"] else {**job, "missed": before})
                    if not any(r["path"] == job["path"] and r["ok"] is None and r["why"] == NOBODY for r in self.results()[:1]):     # said once, not every morning
                        self._add(name=job["name"], path=job["path"], ok=None, why=NOBODY)

    def _change(self, job, new):
        self._keep([r for r in (new if j["path"] == job["path"] else j for j in self.jobs()) if r])

    def _try(self, job, night):
        """Build one, and remember that it was done tonight, unless it was stopped from outside."""
        began = self.clock()
        self.halt.clear()
        try:
            row = self.build(job["name"], job["path"], every=job["every"])
        except CheddarError as error:
            row = {"ok": None, "why": str(error)}
        except Exception as error:
            log.exception("a build at night failed")
            row = {"ok": None, "why": f"Something went wrong ({type(error).__name__})."}
        with self.lock:
            if row is None and self.stopping.is_set():      # I was turned off. If I'm back tonight, I begin again
                return
            there = next((j for j in self.jobs() if j["path"] == job["path"]), None)
            if there:
                self._change(job, {**there, "tried": night} if there["every"] else None)
            if row and there:
                self._add(name=job["name"], path=job["path"], took=round(self.clock() - began), **row)

    # -- building ----------------------------------------------------------------------------------------------------------------------------------------------------------

    def place(self, name, path):
        """The folder with the builds of a game. Two games can have the same name."""
        plain = re.sub(r"[^\w -]", "", name).strip()[:24].strip() or "game"      # short: Unity's own files have long names
        return self.folder / "builds" / f"{plain}-{hashlib.sha1(str(path).encode()).hexdigest()[:4]}"

    def _unchanged(self, path):
        """Was exactly this built already, and is that build still there?"""
        last = next((r for r in self.results() if r["path"] == str(path) and r["ok"] is not None), None)
        if not last or not last["ok"] or not Path(last["file"]).is_file():
            return False
        return all(at < last["at"] - last["took"] for part in PARTS for _, at in _files(Path(path) / part).values())

    def build(self, name, path, every=False):
        """Build it now. Returns the row for `results`, or None if it was stopped or there is nothing new to build."""
        path, version = Path(path), version_of(path)
        if not path.is_dir():
            raise CheddarError("The project isn't there any more.")
        editor, there = self.computer.unity_editor(version), scenes(path)
        if not editor:
            raise CheddarError(f"It needs Unity {version}, and I can't find that on this computer.")
        if there == []:
            raise CheddarError("It has no scenes to build. Add them in Unity, under File, Build Settings.")
        if every and self._unchanged(path):
            return None
        place, target = self.place(name, path), None
        plain = re.sub(r"[^\w -]", "", name).strip()[:60] or "game"
        with self.lock:
            self.now = {"name": name, "path": str(path), "since": self.clock()}
        awake(True)
        try:
            source, copied = path, is_open(path)
            if copied:
                source = self._copy(path, place / "copy")
            self._room(place, 0)
            target = place / datetime.fromtimestamp(self.clock()).strftime("%Y-%m-%d %H-%M")
            target.mkdir(parents=True, exist_ok=True)
            file, words = target / f"{plain}.exe", target.with_suffix(".log")
            code = self._unity([str(editor), "-batchmode", "-quit", "-nographics", "-projectPath", str(source), "-buildWindows64Player", str(file), "-logFile", str(words)])
            row = {**self._result(code, file, words), "scenes": there or [], "copy": copied, "folder": str(target), "log": str(words)}
            if not row["ok"]:
                shutil.rmtree(target, ignore_errors=True)       # half a game is of no use
                row["folder"] = ""
                row["meaning"] = self._ask(row)
            self._tidy(place)
            return row
        except Stopped as stopped:
            if target:
                shutil.rmtree(target, ignore_errors=True)
                target.with_suffix(".log").unlink(missing_ok=True)
            return {"ok": None, "why": str(stopped)} if str(stopped) else None
        except OSError as error:
            raise CheddarError(f"I couldn't write the build ({error.strerror}).") from None
        finally:
            awake(False)
            with self.lock:
                self.now = None

    def _room(self, place, more):
        """Is there room on the disk for `more` bytes and the build?"""
        place.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(place).free
        if free < more + ROOM:
            raise CheddarError(f"The disk is too full: I need {said_size(more + ROOM)}, and {said_size(free)} are free.")

    def _copy(self, project, copy):
        """My own copy of a project that is open. Unity works out the rest again, which takes long the first time, and then only what changed."""
        more = sum(size for part in PARTS for have, wanted in ((_files(copy / part), _files(project / part)),) for size in (wanted[n][0] for n in _changed(have, wanted)))
        if not (copy / "Library").is_dir():
            more += 2 * more        # what Unity makes of it is larger than the files themselves
        self._room(copy, more)
        bring_up_to_date(project, copy, self._go_on)
        return copy

    def _go_on(self):
        """Raises Stopped if I may not."""
        if self.stopping.is_set() or self.halt.is_set():
            raise Stopped
        if self.store.ghost:
            raise Stopped("Ghost mode was switched on.")
        idle = self.idle()
        if self.gives_way and idle is not None and idle < BACK:
            raise Stopped("Somebody came back, so I stopped.")
        if self.clock() - self.now["since"] > LONGEST or not self.in_the_night():
            raise Stopped(f"It wasn't done after {text.pluralize(max(1, round((self.clock() - self.now['since']) / 60)), 'minute')}, so I stopped.")

    def _unity(self, command):
        """The number that Unity ends with."""
        try:
            process = self.start_unity(command)
        except OSError as error:
            raise CheddarError(f"I couldn't start Unity ({error.strerror}).") from None
        while True:
            try:
                return process.wait(self.wait)
            except subprocess.TimeoutExpired:
                pass
            try:
                self._go_on()
            except Stopped:
                kill(process)
                raise

    @staticmethod
    def _result(code, file, log_file):
        """What came of it. Unity says that it went well, and the game has to be there as well."""
        try:
            with open(log_file, "rb") as f:
                f.seek(max(0, log_file.stat().st_size - 8_000_000))
                words = f.read().decode("utf-8", "replace")
        except OSError:
            words = ""
        if code == 0 and file.is_file():
            return {"ok": True, "size": size_of(file.parent), "file": str(file)}
        return {"ok": False, "errors": [list(t) for t in troubles(words)], "why": why(words)}

    def _ask(self, row):
        """Claude explains an error that I don't know, once."""
        first = unity.Trouble(*row["errors"][0]) if row["errors"] else None
        if not first or unity.explain(first) or not self.ask:
            return ""
        try:
            return self.ask(first)
        except CheddarError:
            return ""

    def _tidy(self, place):
        """Only the newest builds stay, and the newest logs."""
        dated = lambda f: re.match(r"\d{4}-\d\d-\d\d \d\d-\d\d", f.name)
        for old in sorted((f for f in place.iterdir() if f.is_dir() and dated(f)), reverse=True)[KEEP:]:
            shutil.rmtree(old, ignore_errors=True)
        for old in sorted((f for f in place.iterdir() if f.suffix == ".log" and dated(f)), reverse=True)[HISTORY:]:
            old.unlink(missing_ok=True)

    def forget(self):
        """The results. The games that were built stay in their folder."""
        self.store.set_state("night build results", [])

    # -- running ---------------------------------------------------------------------------------------------------------------------------------------------------------------

    def start(self):
        self.thread = threading.Thread(target=self._run, name="nightbuild", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(20 if self.now else 5)

    def _run(self):
        while not self.stopping.wait(EVERY):
            try:
                self.tick()
            except Exception:
                log.exception("the builds at night failed")
                self.stopping.wait(300)
