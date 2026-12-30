"""Keeps copies of the saves of games. Each copy is a zip in Documents/Cheddar/Saves, made when something changed and the folder has been
still for a minute. The last ten are kept, and one for each of the last four weeks. Bringing one back keeps what is there now first, unpacks
into a new folder and swaps the two, so that a failure in the middle leaves the old one. Nothing outside the folder of a game is followed.
"""

import hashlib
import logging
import os
import re
import shutil
import threading
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from . import CheddarError, monitors, pc
from .handover import safe_name
from .played import key_of
from .store import GhostModeError

log = logging.getLogger("cheddar")

STILL = 60              # seconds without a change until the folder is copied
EVERY = 30              # seconds between two looks
BIG = 500 << 20         # bytes: more than that is only copied after asking
FILES = 20_000
LAST, WEEKS = 10, 4
STAMP = "%Y-%m-%d %H.%M.%S"
NAMED = re.compile(r"(\d{4}-\d\d-\d\d \d\d\.\d\d\.\d\d)(?: \(\d+\))?\.zip")


class TooBig(CheddarError):
    pass


def usual_places(computer):
    """{"documents", "home", "local", "roaming", "steam"}: where games put their saves."""
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local")
    return {"documents": Path(computer._folder("Documents")), "home": home, "local": local, "roaming": Path(os.environ.get("APPDATA") or home / "AppData/Roaming"), "steam": pc._steam_folder()}


def steam_library(folder):
    """{key: (name, number)} of the games that Steam has here."""
    out = {}
    for words in pc.steam_manifests(folder) if folder else ():
        number, name = re.search(r'"appid"\s+"(\d+)"', words, re.I), re.search(r'"name"\s+"([^"]+)"', words)
        if number and name and not re.search(r"redistributable|steamworks|proton|steam linux runtime|soundtrack", name[1], re.I):
            folder = re.search(r'"installdir"\s+"([^"]+)"', words)
            out[key_of(name[1])] = name[1], number[1], folder[1] if folder else name[1]
    return out


def running_programs():
    """[path or name] of every program that runs, or None if I can't tell."""
    if not pc.WINDOWS:
        return []
    out = pc._quietly(["powershell", "-NoProfile", "-NonInteractive", "-Command", "Get-Process | ForEach-Object { if ($_.Path) { $_.Path } else { $_.ProcessName + '.exe' } }"], 30)
    return out.splitlines() if out else None


def files_in(folder):
    """[(name inside it with /, path, size, time)] of the files that really are in the folder: no link leads out of it."""
    root = os.path.realpath(folder) + os.sep
    out = []
    for here, folders, names in os.walk(folder):
        folders[:] = [f for f in folders if not os.path.islink(os.path.join(here, f)) and os.path.realpath(os.path.join(here, f)).startswith(root)]
        for name in names:
            path = os.path.join(here, name)
            try:
                if os.path.islink(path) or not os.path.realpath(path).startswith(root):
                    continue
                stat = os.stat(path)
            except OSError:
                continue
            out.append((os.path.relpath(path, folder).replace(os.sep, "/"), Path(path), stat.st_size, stat.st_mtime_ns))
        if len(out) > FILES:
            raise CheddarError("That folder has far too many files to be saves.")
    return sorted(out)


def fingerprint(files):
    digest = hashlib.sha256()
    for name, path, *_ in files:
        content = hashlib.sha256()
        with open(path, "rb") as f:
            while chunk := f.read(1 << 20):
                content.update(chunk)
        digest.update(name.encode("utf-8", "surrogateescape") + b"\0" + content.digest())
    return digest.hexdigest()


def inside(name):
    """Is this a plain name of a file within the folder, as a copy of mine has them?"""
    parts = name.split("/")
    return bool(name) and "\\" not in name and ":" not in name and all(p not in ("", ".", "..") for p in parts)


class Saves:
    """`places`: see `usual_places`. `history()`: what was played, as `Played.history` has it. `playing()`: the key of the game being played.
    `ask(game)`: a copy is too big to make without a yes."""

    def __init__(self, store, places, history=dict, playing=lambda: None, running=running_programs, ask=lambda game: None, clock=time.time):
        self.store, self.places, self.history, self.playing, self.running, self.ask, self.clock = store, places, history, playing, running, ask, clock
        self.lock = threading.RLock()       # one copy or restore at a time
        self.writing = threading.Lock()     # the switches are changed from the page, by voice and after a copy
        self.seen, self.done, self.trouble, self.asked = {}, {}, {}, set()

    # -- which games, and what is switched on -----------------------------------------------------------------------------

    @property
    def settings(self):
        return {"all": False, "games": {}, **self.store.get_state("save keeper", {})}

    def set(self, key=None, **changes):
        with self.writing:
            settings = self.settings
            if key is None:
                settings.update(changes)
            else:
                settings["games"] = {**settings["games"], key: {**settings["games"].get(key, {}), **changes}}
            self.store.set_state("save keeper", settings)

    @property
    def any_on(self):
        settings = self.settings
        return settings["all"] or any(g.get("on") for g in settings["games"].values())

    def on(self, key):
        settings = self.settings
        own = settings["games"].get(key, {}).get("on")
        return settings["all"] if own is None else own

    @property
    def root(self):
        return self.places()["documents"] / "Cheddar" / "Saves"

    def games(self):
        """{key: {"name", "folder" (a Path or None), "path" (of its program)}} of every game that I know about."""
        places, chosen, history = self.places(), self.settings["games"], self.history()
        steam = steam_library(places["steam"])
        names = {**{k: g["name"] for k, g in chosen.items() if g.get("name")}, **{k: n for k, (n, _, _) in steam.items()}, **{k: r["name"] for k, r in history.items()}}
        listed = self._listing(places)
        out = {}
        for key, name in names.items():
            own = chosen.get(key, {}).get("folder")
            path = history.get(key, {}).get("path", "")
            folder = Path(own) if own else self._folder(places, listed, key, steam.get(key, ("", "", ""))[1], path)
            if folder is None and chosen.get(key, {}).get("seen"):
                folder = Path(chosen[key]["seen"])      # where they were when I copied them: the whole folder may be lost
            out[key] = {"name": name, "folder": folder, "path": path, "installed": steam.get(key, ("", "", ""))[2]}
        return out

    @staticmethod
    def _listing(places):
        """{place: {key of a folder's name: folder}} for the places where a game's folder is called like the game."""
        def folders(where):
            try:
                return {key_of(e.name): Path(e.path) for e in os.scandir(where) if e.is_dir()}
            except OSError:
                return {}
        low = places["local"].parent / "LocalLow"
        return {"mine": folders(places["documents"] / "My Games"), "saved": folders(places["home"] / "Saved Games"), "local": folders(places["local"]),
                "roaming": folders(places["roaming"]), "low": {k: v for maker in folders(low).values() for k, v in folders(maker).items()},
                "userdata": folders(places["steam"] / "userdata") if places["steam"] else {}}

    def _folder(self, places, listed, key, number, path):
        """Where the game most likely keeps its saves, or None."""
        data = path and monitors.built_with_unity(path)
        made = data and monitors.maker(data)
        if made:
            own = places["local"].parent / "LocalLow" / safe_name(made[0]) / safe_name(made[1])
            if own.is_dir():
                return own
        for place in ("mine", "saved", "low"):
            if key in listed[place]:
                return listed[place][key]
        unreal = listed["local"].get(key)
        if unreal and (unreal / "Saved" / "SaveGames").is_dir():
            return unreal / "Saved" / "SaveGames"
        if key in listed["roaming"]:
            return listed["roaming"][key]
        for user in listed["userdata"].values() if number else ():
            if (user / number / "remote").is_dir():
                return user / number / "remote"
        return None

    def choose(self, name, folder):
        """The user says where the saves of a game are. Returns the key."""
        key = key_of(name)
        path = Path(str(folder).strip().strip('"'))
        if not key:
            raise CheddarError("Which game is that?")
        if not path.is_absolute() or not path.is_dir():
            raise CheddarError("I don't find that folder. Give the whole path.")
        places = self.places()
        real = Path(os.path.realpath(path))
        broad = [places["home"], places["documents"], places["local"], places["local"].parent, places["roaming"], places["documents"] / "My Games", places["home"] / "Saved Games"]
        mine = [Path(os.path.realpath(p)) for p in (self.root, self.store.folder)]
        if any(Path(os.path.realpath(b)).is_relative_to(real) for b in broad) or any(real.is_relative_to(m) or m.is_relative_to(real) for m in mine):
            raise CheddarError("That folder holds much more than the saves of one game. Choose the folder of the saves.")
        self.set(key, name=name.strip()[:80], folder=str(path))
        return key

    # -- copying ------------------------------------------------------------------------------------------------------------

    def folder_of(self, name):
        return self.root / (safe_name(name)[:80] or "Game")

    def copies(self, name):
        """[(when, path)] of the copies of a game, the newest first."""
        out = []
        for file in self.folder_of(name).glob("*.zip"):
            found = NAMED.fullmatch(file.name)
            if found:
                out.append((datetime.strptime(found[1], STAMP).timestamp(), file))
        return sorted(out, key=lambda c: (c[0], c[1].stat().st_mtime_ns), reverse=True)

    def copy(self, key, game=None, big=False, keep=None):
        """A new copy if something changed since the last one. Returns its path, or None. `keep`: a copy that mustn't be thinned out."""
        if self.store.ghost:
            raise GhostModeError
        game = game or self.games().get(key)
        if not game or not game["folder"] or not game["folder"].is_dir():
            raise CheddarError(f"I don't know where the saves of {game['name'] if game else 'that game'} are. Choose the folder on my Tools page.")
        with self.lock:
            files = files_in(game["folder"])
            if not files:
                return None
            if sum(f[2] for f in files) > BIG and not (big or self.settings["games"].get(key, {}).get("big")):
                raise TooBig(f"The saves of {game['name']} are more than 500 MB.")
            try:
                mark = fingerprint(files)
                copies = self.copies(game["name"])
                if copies and mark_of(copies[0][1]) == mark:
                    return None
                target = self.folder_of(game["name"])
                target.mkdir(parents=True, exist_ok=True)
                stem = datetime.fromtimestamp(self.clock()).strftime(STAMP)
                final = next(p for p in (target / f"{stem}{n}.zip" for n in ("", *(f" ({n})" for n in range(2, 100)))) if not p.exists())
                part = final.with_suffix(".part")
                try:
                    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=3, strict_timestamps=False) as archive:
                        for name, path, *_ in files:
                            archive.write(path, name)
                        archive.comment = mark.encode()
                    part.rename(final)
                finally:
                    part.unlink(missing_ok=True)
                self.set(key, name=game["name"], seen=str(game["folder"]))
            except OSError as error:
                log.warning("saves couldn't be copied: %s", error)
                raise CheddarError(f"I couldn't copy the saves of {game['name']}. Is the disk full?") from None
            self._thin(game["name"], {final, keep})
            return final

    def _thin(self, name, keep):
        copies = self.copies(name)
        stays = {path for _, path in copies[:LAST]} | keep
        now = datetime.fromtimestamp(self.clock())
        for back in range(WEEKS):
            week = (now - timedelta(weeks=back)).isocalendar()[:2]
            stays |= set([path for at, path in copies if datetime.fromtimestamp(at).isocalendar()[:2] == week][:1])
        for _, path in copies:
            if path not in stays:
                path.unlink(missing_ok=True)

    def tick(self):
        """One look at the folders of the games that are switched on."""
        if self.store.ghost or not self.any_on:
            return
        now = self.clock()
        for key, game in self.games().items():
            folder = game["folder"]
            if not folder or not self.on(key) or not folder.is_dir():
                continue
            try:
                state = tuple((name, size, at) for name, _, size, at in files_in(folder))
                if state != self.seen.get(key, (None,))[0]:
                    self.seen[key] = state, now
                if now - self.seen[key][1] < STILL or state == self.done.get(key) or key == self.playing():
                    continue
                self.copy(key, game)
                self.done[key] = state
                self.trouble.pop(key, None)
            except TooBig as error:
                self.trouble[key] = str(error)
                if key not in self.asked and self.ask(game["name"]) is not False:
                    self.asked.add(key)
            except (CheddarError, OSError, GhostModeError) as error:
                self.trouble[key] = str(error)

    # -- bringing back -------------------------------------------------------------------------------------------------------

    def is_running(self, key, game):
        """Does the game run? A CheddarError if I can't tell."""
        if key == self.playing():
            return True
        programs = self.running()
        if programs is None:
            raise CheddarError(f"I can't tell whether {game['name']} is running, so I don't touch its saves.")
        known = game["path"].replace("\\", "/").casefold()
        exe = known.rpartition("/")[2]
        for program in programs:
            program = program.strip().replace("\\", "/")
            parts = program.split("/")
            if known and program.casefold() in (known, exe) or any(key_of(p.removesuffix(".exe")) in (key, key_of(game.get("installed", "")) or key) for p in parts if p):
                return True
        return False

    def restore(self, key, copy):
        """Puts a copy back where the saves are."""
        if self.store.ghost:
            raise GhostModeError
        game = self.games().get(key)
        if not game or not game["folder"]:
            raise CheddarError("I don't know where those saves go.")
        if self.is_running(key, game):
            raise CheddarError(f"Close {game['name']} first.")
        with self.lock:
            folder = Path(os.path.realpath(game["folder"]))     # a folder that was moved elsewhere stays moved
            fresh, old = (folder.with_name(f"{folder.name}.cheddar-{kind}") for kind in ("new", "old"))
            self.mend()
            try:
                shutil.rmtree(fresh, ignore_errors=True)
                self._unpack(copy, fresh)
                if folder.is_dir():
                    self.copy(key, {**game, "folder": folder}, big=True, keep=copy)
                    if old.exists():
                        raise CheddarError(f"There is an older folder in the way: {old.name}. Move it away first.")
                    self.store.set_state("save swap", str(folder))
                    os.rename(folder, old)
                try:
                    os.rename(fresh, folder)
                except OSError:
                    if old.exists():
                        os.rename(old, folder)
                    raise
            except (OSError, zipfile.BadZipFile) as error:
                log.warning("saves couldn't be brought back: %s", error)
                raise CheddarError(f"I couldn't bring it back. Your saves are as they were. Close {game['name']} and try again.") from None
            finally:
                shutil.rmtree(fresh, ignore_errors=True)
                self.mend()
            # What I didn't copy, such as a link, may only be in the old folder, so then it stays.
            if old.is_dir() and not any(os.path.islink(os.path.join(here, n)) or not os.path.realpath(os.path.join(here, n)).startswith(str(old) + os.sep)
                                        for here, folders, names in os.walk(old) for n in (*folders, *names)):
                shutil.rmtree(old, ignore_errors=True)
            self.done.pop(key, None)

    @staticmethod
    def _unpack(copy, fresh):
        with zipfile.ZipFile(copy) as archive:
            rows = archive.infolist()
            if not all(inside(row.filename) for row in rows) or len(rows) > FILES:
                raise CheddarError("That copy has names in it that don't belong there, so I left it alone.")
            fresh.mkdir(parents=True)
            for row in rows:
                target = fresh.joinpath(*row.filename.split("/"))
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(row) as inner, open(target, "wb") as out:
                    shutil.copyfileobj(inner, out, 1 << 20)
                at = time.mktime((*row.date_time, 0, 0, -1))
                os.utime(target, (at, at))

    def mend(self):
        """If I was stopped between the two halves of a swap, put the saves back."""
        swapped = self.store.get_state("save swap", "")
        if not swapped:
            return
        folder = Path(swapped)
        old = folder.with_name(f"{folder.name}.cheddar-old")
        try:
            if not folder.exists() and old.is_dir():
                os.rename(old, folder)
        except OSError as error:
            log.warning("saves couldn't be put back: %s", error)
            return
        self.store.set_state("save swap", "")


def mark_of(path):
    try:
        with zipfile.ZipFile(path) as archive:
            return archive.comment.decode("ascii", "replace")
    except (OSError, zipfile.BadZipFile):
        return ""


def said_when(at, now=None):
    """"yesterday at 21:40" """
    then, now = datetime.fromtimestamp(at), datetime.fromtimestamp(now or time.time())
    days = (now.date() - then.date()).days
    day = "today" if days == 0 else "yesterday" if days == 1 else f"{then.day} {then:%B}"
    return f"{day} at {then:%H:%M}"
