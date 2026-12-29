"""Doing things on this computer: opening programs, sites and files, the volume, windows and power.

Only what is listed here can happen. Nothing in here runs a command that somebody said or sent: names are looked up
in lists of what is installed, addresses are checked, and only documents, pictures, music and videos count as files.
"""

import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from collections import namedtuple
from difflib import SequenceMatcher
from pathlib import Path

from . import CheddarError
from .computer import MAC, WINDOWS

Program = namedtuple("Program", "name kind start")   # kind: app, address, run
PROGRAMS_FOR = 600       # seconds that the list of programs is kept
MARK = 0xC4EDDA2        # on every key press and mouse click of mine, to tell them from the user's
COUNTDOWN = 15           # seconds between "turning off" and doing it, to say cancel

# What people say, and what the program is called.
NICKNAMES = {
    "chrome": "google chrome", "vs code": "visual studio code", "vscode": "visual studio code", "code": "visual studio code",
    "edge": "microsoft edge", "teams": "microsoft teams", "explorer": "file explorer", "files": "file explorer", "my files": "file explorer",
    "calc": "calculator", "obs": "obs studio", "browser": "browser", "internet": "browser", "the web": "browser",
    "vlc": "vlc media player", "premiere": "adobe premiere pro", "photoshop": "adobe photoshop", "epic games": "epic games launcher",
    "epic": "epic games launcher", "control panel": "control panel",
}

# Windows has these under a translated name, so they are started by what they are.
ALWAYS = {
    "calculator": ("run", ["calc.exe"]), "notepad": ("run", ["notepad.exe"]), "paint": ("run", ["mspaint.exe"]),
    "file explorer": ("run", ["explorer.exe"]), "task manager": ("run", ["taskmgr.exe"]), "control panel": ("run", ["control.exe"]),
    "settings": ("address", "ms-settings:"), "camera": ("address", "microsoft.windows.camera:"),
    "store": ("address", "ms-windows-store:"), "microsoft store": ("address", "ms-windows-store:"),
}

SITES = {
    "youtube": "www.youtube.com", "youtube music": "music.youtube.com", "google": "www.google.com", "gmail": "mail.google.com",
    "google maps": "maps.google.com", "maps": "maps.google.com", "google drive": "drive.google.com", "google docs": "docs.google.com",
    "google calendar": "calendar.google.com", "calendar": "calendar.google.com", "google photos": "photos.google.com",
    "google translate": "translate.google.com", "netflix": "www.netflix.com", "twitch": "www.twitch.tv", "reddit": "www.reddit.com",
    "twitter": "x.com", "x": "x.com", "facebook": "www.facebook.com", "messenger": "www.messenger.com",
    "instagram": "www.instagram.com", "tiktok": "www.tiktok.com", "github": "github.com", "claude": "claude.ai",
    "chatgpt": "chatgpt.com", "whatsapp": "web.whatsapp.com", "whatsapp web": "web.whatsapp.com", "discord": "discord.com/app",
    "spotify": "open.spotify.com", "amazon": "www.amazon.com", "skroutz": "www.skroutz.gr", "wikipedia": "www.wikipedia.org",
    "disney plus": "www.disneyplus.com", "disney+": "www.disneyplus.com", "prime video": "www.primevideo.com",
    "max": "www.max.com", "ertflix": "www.ertflix.gr", "stack overflow": "stackoverflow.com", "outlook": "outlook.live.com",
    "steam store": "store.steampowered.com", "unity asset store": "assetstore.unity.com", "asset store": "assetstore.unity.com",
    "unity documentation": "docs.unity3d.com", "unity docs": "docs.unity3d.com", "linkedin": "www.linkedin.com",
    "pinterest": "www.pinterest.com", "ebay": "www.ebay.com", "imdb": "www.imdb.com", "crunchyroll": "www.crunchyroll.com",
    "soundcloud": "soundcloud.com",
}

FOLDERS = {"downloads": "Downloads", "documents": "Documents", "desktop": "Desktop", "pictures": "Pictures", "photos": "Pictures",
           "music": "Music", "videos": "Videos", "movies": "Videos"}
_WINDOWS_FOLDERS = {"Downloads": "{374DE290-123F-4565-9164-39C4925E467B}", "Documents": "Personal", "Desktop": "Desktop",
                    "Pictures": "My Pictures", "Music": "My Music", "Videos": "My Video"}

# Opening one of these shows something. Anything that could run is not on the list.
FILE_KINDS = set("pdf txt md doc docx odt rtf xls xlsx ods csv ppt pptx odp jpg jpeg png gif webp heic bmp svg psd mp3 wav flac m4a ogg "
                 "aac mp4 mkv mov avi webm epub".split())
MOST_FILES = 40000

_HOST = re.compile(r"(?=.{4,200}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}")


# -- names --------------------------------------------------------------------------------------------------


def _words(name):
    return re.findall(r"[^\W_]+|\+", name.lower())


def likeness(asked, name):
    """0..1: how well a spoken name fits a program, playlist or file. Below 0.6 it isn't it."""
    q, n = _words(asked), _words(name)
    if not q or not n:
        return 0.0
    a, b = "".join(q), "".join(n)
    if a == b:
        return 1.0
    if set(q) <= set(n):
        return 0.75 + 0.2 * len(a) / len(b)
    if len(a) > 3 and b.startswith(a):       # "photo shop" for "Photoshop 2026"
        return 0.75 + 0.15 * len(a) / len(b)
    close = SequenceMatcher(None, a, b).ratio()
    if close >= 0.8 and len(a) > 3:
        return 0.6 + 0.3 * (close - 0.8)
    alike = lambda word: max(SequenceMatcher(None, word, other).ratio() for other in n) if len(word) > 3 else float(word in n)
    if min(map(alike, q)) >= 0.75:           # one word misheard
        return 0.6 + 0.1 * len(a) / max(len(a), len(b))
    return 0.0


def closest(asked, items, name=lambda item: item, least=0.6):
    """(item, likeness) of the best fit, or (None, 0.0). The shorter name wins a draw."""
    ranked = sorted(((likeness(asked, name(i)), -len(name(i)), -n) for n, i in enumerate(items)), reverse=True)
    if not ranked or ranked[0][0] < least:
        return None, 0.0
    return items[-ranked[0][2]], ranked[0][0]


def address(words):
    """'https://...' for a site by its name or its address, or None. "skroutz dot gr" is an address too."""
    said = re.sub(r"\s*\bdot\b\s*", ".", words.strip().lower())
    said = re.sub(r"^(?:https?://)?", "", said).removesuffix("/")
    said = re.sub(r"\s+(?:website|web site|site|page)$", "", said)
    if said in SITES:
        return "https://" + SITES[said]
    return f"https://{said}" if _HOST.fullmatch(said) else None


def safe_address(url):
    """Is this a plain https address, without a name, a password or a port in it?"""
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(url)
        return bool(parts.scheme == "https" and parts.netloc == parts.hostname and _HOST.fullmatch(parts.hostname)
                    and len(url) < 1500 and re.fullmatch(r"[\x21-\x7e]+", url) and not re.search(r"[\"'<>\\^`{|}]", url))
    except ValueError:
        return False


def site_of(url):
    """'example.com' for "https://www.example.com/page"."""
    return url.split("/")[2].lower().removeprefix("www.")


def well_known(url):
    return site_of(url) in {s.split("/")[0].removeprefix("www.") for s in SITES.values()}


# -- this computer ----------------------------------------------------------------------------------------------


def _quietly(command, seconds=20):
    """What a command prints, or None. Without a window on Windows."""
    try:
        done = subprocess.run(command, capture_output=True, timeout=seconds, stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _start(command):
    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=not WINDOWS, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))


def _json(file):
    try:
        return json.loads(Path(file).read_text("utf-8-sig"))
    except (OSError, ValueError):
        return None


class Computer:
    """The computer Cheddar runs on. Every action returns nothing, or raises a CheddarError with a sentence."""

    def __init__(self):
        self._programs, self._listed = [], 0.0
        self._lock = threading.Lock()
        self.off_at = 0.0     # when it is going to turn off, if it is
        self._timer = None

    # -- opening things ---------------------------------------------------------------------------------

    def programs(self, fresh=False):
        """Everything that can be started by its name."""
        with self._lock:
            if fresh or not self._programs or time.time() - self._listed > PROGRAMS_FOR:
                found = [*self._installed(), *steam_games(), *epic_games()]
                once = {}
                for p in found:
                    if not re.search(r"\buninstall|\bremove\b|απεγκατάσταση|\breadme\b|\brelease notes\b", p.name, re.I):
                        once.setdefault(p.name.lower(), p)
                self._programs, self._listed = list(once.values()), time.time()
            return self._programs

    def _installed(self):
        if WINDOWS:
            out = _quietly(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"], 40)
            try:
                rows = json.loads(out or "[]")
            except ValueError:
                rows = []
            rows = rows if isinstance(rows, list) else [rows]
            return [Program(str(r["Name"]), "app", str(r["AppID"])) for r in rows if isinstance(r, dict) and r.get("Name") and r.get("AppID")]
        if MAC:
            places = [Path("/Applications"), Path("/System/Applications"), Path("/System/Applications/Utilities"), Path.home() / "Applications"]
            return [Program(a.stem, "run", ["open", "-a", str(a)]) for place in places for a in [*place.glob("*.app"), *place.glob("*/*.app")]]
        out = []
        data = [os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share"),
                *(os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":"), "/var/lib/flatpak/exports/share"]
        for file in (f for place in data for f in Path(place, "applications").glob("*.desktop")):
            try:
                entry = file.read_text("utf-8", "replace").split("\n[Desktop Action")[0]
            except OSError:
                continue
            name = re.search(r"^Name=(.+)$", entry, re.M)
            if name and not re.search(r"^(?:NoDisplay|Hidden)=true", entry, re.M):
                out.append(Program(name[1].strip(), "run", ["gio", "launch", str(file)]))
        return out

    def find_program(self, asked):
        """The Program that is meant, or None."""
        asked = re.sub(r"^(?:the|my|a|an)\s+|\s+(?:app|application|program|game)$", "", asked.strip().lower())
        name = NICKNAMES.get(asked, asked)
        for fresh in (False, True):
            if fresh and time.time() - self._listed < 20:
                break
            found, score = closest(name, self.programs(fresh), lambda p: p.name, least=0.75)
            if found:
                return found
        if WINDOWS and name in ALWAYS:
            return Program(name.title(), *ALWAYS[name])
        return closest(name, self.programs(), lambda p: p.name)[0]

    def start(self, program):
        try:
            if program.kind == "app":
                _start(["explorer.exe", "shell:AppsFolder\\" + program.start])
            elif program.kind == "address":
                self._hand_over(program.start)
            else:
                _start(program.start)
        except OSError as error:
            raise CheddarError(f"I couldn't start {program.name} ({error.strerror}).") from None

    @staticmethod
    def _hand_over(target):
        """Let the system open a file, a folder or an address with whatever it uses for that."""
        if WINDOWS:
            os.startfile(target)
        else:
            _start(["open" if MAC else "xdg-open", target])

    def visit(self, url):
        if not safe_address(url):
            raise CheddarError("I only open ordinary web addresses.")
        try:
            self._hand_over(url)
        except OSError as error:
            raise CheddarError(f"I couldn't open the browser ({error.strerror}).") from None

    def ask_claude(self, words, app):
        """Open a new chat with this filled in, in the Claude app or on its site. Nothing is sent."""
        from urllib.parse import quote
        try:
            self._hand_over(("claude://claude.ai/new" if app else "https://claude.ai/new") + ("?q=" + quote(words, safe="") if words else ""))
        except OSError as error:
            raise CheddarError(f"I couldn't open Claude ({error.strerror}).") from None

    def show(self, path):
        """Open a folder, or a file that `find_file` found."""
        try:
            self._hand_over(str(path))
        except OSError as error:
            raise CheddarError(f"I couldn't open {Path(path).name} ({error.strerror}).") from None

    def folder(self, asked):
        """The path of downloads, documents and so on, or None."""
        name = FOLDERS.get(re.sub(r"^(?:the|my)\s+|\s+folder$", "", asked.strip().lower()))
        return name and self._folder(name)

    @staticmethod
    def _folder(name):
        if WINDOWS:
            import winreg
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders") as key:
                    return Path(winreg.QueryValueEx(key, _WINDOWS_FOLDERS[name])[0])
            except OSError:
                pass
        return Path.home() / ("Movies" if MAC and name == "Videos" else name)

    def files(self):
        """[(path, when it was changed)] of documents, pictures, music and videos in the usual folders."""
        out, looked = [], 0
        for start in dict.fromkeys(self._folder(n) for n in _WINDOWS_FOLDERS):
            for here, folders, names in os.walk(start):
                folders[:] = [] if len(Path(here).relative_to(start).parts) >= 5 else [
                    f for f in folders if not f.startswith((".", "$")) and f not in ("node_modules", "Library", "Temp", "PackageCache")]
                looked += len(names)
                out += [Path(here, n) for n in names if n.rpartition(".")[2].lower() in FILE_KINDS and not n.startswith(("~", "."))]
                if looked > MOST_FILES:
                    break
        return out

    def find_file(self, asked):
        """The document, picture, song or video that is meant, the newest if several fit. None if there isn't one."""
        asked = re.sub(r"^(?:the|my)\s+|\s+(?:file|document)$", "", asked.strip().lower())
        files = self.files()
        changed = lambda f: f.stat().st_mtime if f.exists() else 0.0
        if re.fullmatch(r"(?:last|latest|newest|most recent) download", asked):
            here = self._folder("Downloads")
            return max((f for f in files if here in f.parents), key=changed, default=None)
        if asked in ("last screenshot", "latest screenshot"):
            asked = "screenshot"
        scored = [(likeness(asked, f.stem), f) for f in files]
        best = max((s for s, _ in scored), default=0.0)
        if best < 0.75:
            return None
        return max((f for s, f in scored if s > best - 0.1), key=changed)

    def unity_projects(self):
        """[(name, path, version)], the last one used first."""
        file = (Path(os.environ.get("APPDATA", "")) if WINDOWS else Path.home() / "Library/Application Support" if MAC else
                Path.home() / ".config") / "UnityHub/projects-v1.json"
        rows, out = (_json(file) or {}), []
        rows = rows.get("data", rows) if isinstance(rows, dict) else {}
        for path, row in rows.items() if isinstance(rows, dict) else ():
            if isinstance(row, dict):
                where = Path(str(row.get("path") or path))
                if (where / "ProjectSettings").is_dir():
                    when = row.get("lastModified")
                    out.append((when if isinstance(when, (int, float)) else 0, str(row.get("title") or where.name), where, str(row.get("version") or "")))
        return [(title, where, version) for _, title, where, version in sorted(out, key=lambda r: -r[0])]

    def unity_editor(self, version):
        """The program file of this version of Unity, from where Unity Hub puts them, or None."""
        tools = Path(os.environ.get("APPDATA", "")) / "UnityHub" if WINDOWS else None
        places = [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Unity/Hub/Editor" if WINDOWS else
                  Path("/Applications/Unity/Hub/Editor") if MAC else Path.home() / "Unity/Hub/Editor"]
        other = _json(tools / "secondaryInstallPath.json") if tools else None
        if isinstance(other, str) and other:
            places.append(Path(other))
        file = "Editor/Unity.exe" if WINDOWS else "Unity.app/Contents/MacOS/Unity" if MAC else "Editor/Unity"
        return next((place / version / file for place in places if re.fullmatch(r"[\w.]+", version) and (place / version / file).is_file()), None)

    def open_unity(self, path, version):
        """Open a project in the editor it was made with."""
        editor = self.unity_editor(version)
        if not editor:
            raise CheddarError(f"That project needs Unity {version or 'in a version I can not tell'}, and I can't find it on this computer.")
        try:
            _start([str(editor), "-projectPath", str(path)])
        except OSError as error:
            raise CheddarError(f"I couldn't start Unity ({error.strerror}).") from None

    # -- sound -------------------------------------------------------------------------------------------------

    def media(self, way):
        """play, pause, next, previous or stop, for whatever is playing."""
        if WINDOWS:
            _press({"play": 0xB3, "pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}[way])
        elif MAC:
            script = {"play": "play", "pause": "pause", "stop": "pause", "next": "next track", "previous": "previous track"}[way]
            if _quietly(["osascript", "-e", f'if application "Spotify" is running then tell application "Spotify" to {script}',
                         "-e", f'if application "Music" is running then tell application "Music" to {script}']) is None:
                raise CheddarError("I couldn't reach a music player on this Mac.")
        elif _quietly(["playerctl", way]) is None:
            raise CheddarError("Nothing is playing that I can control here.")

    def volume(self, way, level=None):
        """up, down, mute, unmute, or set with a level from 0 to 100."""
        if WINDOWS:
            up, down, mute = 0xAF, 0xAE, 0xAD     # one press is 2 percent
            if way == "set":
                _press(down, 50)
                _press(up, round(level / 2))
            elif way == "mute":                   # that key turns it on and off, and "up" always turns it off
                _press(up)
                _press(down)
                _press(mute)
            elif way == "unmute":
                _press(up)
                _press(down)
            else:
                _press(up if way == "up" else down, 5)
            return
        if MAC:
            change = {"up": "output volume (output volume of (get volume settings) + 10)", "mute": "output muted true", "unmute": "output muted false",
                      "down": "output volume (output volume of (get volume settings) - 10)", "set": f"output volume {level}"}[way]
            done = _quietly(["osascript", "-e", f"set volume {change}"])
        else:
            sink, change = "@DEFAULT_AUDIO_SINK@", {"up": "10%+", "down": "10%-", "set": f"{level}%"}.get(way)
            done = _quietly(["wpctl", "set-volume", "-l", "1", sink, change] if change else ["wpctl", "set-mute", sink, str(int(way == "mute"))])
        if done is None:
            raise CheddarError("I couldn't change the volume of this computer.")

    # -- windows ---------------------------------------------------------------------------------------------------

    def _on_windows(self, what):
        if not WINDOWS:
            raise CheddarError(f"I can only {what} on Windows.")

    def _window(self, asked):
        """[handles] of the windows of the program that is meant, and its name."""
        windows = _windows()
        name = NICKNAMES.get(asked, asked)
        scored = [(max(likeness(name, title), likeness(name, program), likeness(asked, program)), handle, program, title)
                  for handle, title, program in windows]
        best = max(scored, default=(0.0, 0, "", ""))
        if best[0] < 0.7:
            raise CheddarError(f"I don't see a window of {asked}.")
        return [h for s, h, program, _ in scored if program == best[2] and s >= 0.6], best[2] if likeness(name, best[2]) >= 0.6 else asked

    def close(self, asked):
        """Ask a program to close, as if somebody pressed the X. It can still ask about unsaved work."""
        self._on_windows("close programs")
        import ctypes
        handles, _ = self._window(asked)
        for handle in handles:
            ctypes.windll.user32.PostMessageW(ctypes.c_void_p(handle), 0x0010, 0, 0)

    def switch(self, asked):
        self._on_windows("switch windows")
        import ctypes
        user32, handle = ctypes.windll.user32, ctypes.c_void_p(self._window(asked)[0][0])
        if user32.IsIconic(handle):
            user32.ShowWindow(handle, 9)
        _press(0x12)     # Windows only lets a program come forward right after a key was pressed
        user32.SetForegroundWindow(handle)

    def minimise(self):
        self._on_windows("minimise windows")
        _press(0x4D, hold=0x5B)      # Windows+M

    def screenshot(self):
        self._on_windows("take a screenshot")
        _press(0x2C, hold=0x5B)      # Windows+Print Screen saves it in Pictures, Screenshots

    # -- power --------------------------------------------------------------------------------------------------------

    def power(self, way):
        """off or restart (after a countdown), cancel, sleep, lock, screen off."""
        if way in ("off", "restart"):
            # Not Windows' own countdown: that one closes programs without letting them ask about unsaved work.
            self._later(COUNTDOWN, self._finish, way)
            self.off_at = time.time() + COUNTDOWN
        elif way == "cancel":
            if self._timer:
                self._timer.cancel()
            self.off_at = 0.0
        elif WINDOWS:
            import ctypes
            if way == "lock":
                ctypes.windll.user32.LockWorkStation()
            elif way == "screen off":
                ctypes.windll.user32.PostMessageW(ctypes.c_void_p(0xFFFF), 0x0112, 0xF170, 2)
            else:   # later, so that the answer can still be heard
                self._later(4, lambda: ctypes.windll.powrprof.SetSuspendState(0, 0, 0))
        else:
            command = {("sleep", True): ["pmset", "sleepnow"], ("sleep", False): ["systemctl", "suspend"],
                       ("lock", True): ["pmset", "displaysleepnow"], ("lock", False): ["loginctl", "lock-session"],
                       ("screen off", True): ["pmset", "displaysleepnow"], ("screen off", False): ["xset", "dpms", "force", "off"]}[way, MAC]
            if _quietly(command) is None:
                raise CheddarError("This computer didn't let me do that.")

    def _later(self, seconds, work, *given):
        if self._timer:
            self._timer.cancel()
        self._timer = threading.Timer(seconds, work, given)
        self._timer.daemon = True
        self._timer.start()

    @staticmethod
    def _finish(way):
        if WINDOWS:
            _quietly(["shutdown", "/s" if way == "off" else "/r", "/t", "0"])
        elif MAC:
            _quietly(["osascript", "-e", 'tell application "System Events" to ' + ("shut down" if way == "off" else "restart")])
        else:
            _quietly(["systemctl", "poweroff" if way == "off" else "reboot"])

    @property
    def turning_off(self):
        return time.time() < self.off_at

    def idle(self):
        """Seconds since somebody used the keyboard or mouse here, or None if that can't be told."""
        if not WINDOWS:
            return None
        import ctypes

        class LastInput(ctypes.Structure):
            _fields_ = [("size", ctypes.c_uint), ("at", ctypes.c_uint)]
        last = LastInput(ctypes.sizeof(LastInput), 0)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(last)):
            return None
        return ((ctypes.windll.kernel32.GetTickCount() - last.at) & 0xFFFFFFFF) / 1000

    def health(self):
        """{"battery": percent or None, "plugged": bool, "free": gigabytes}"""
        battery, plugged = None, True
        if WINDOWS:
            import ctypes
            status = (ctypes.c_ubyte * 12)()
            if ctypes.windll.kernel32.GetSystemPowerStatus(status):
                plugged, battery = status[0] == 1, status[2] if status[2] <= 100 and not status[1] & 128 else None
        elif MAC:
            out = _quietly(["pmset", "-g", "batt"]) or ""
            found = re.search(r"(\d+)%", out)
            battery, plugged = int(found[1]) if found else None, "AC Power" in out
        else:
            for place in Path("/sys/class/power_supply").glob("BAT*"):
                try:
                    battery, plugged = int((place / "capacity").read_text()), (place / "status").read_text().strip() != "Discharging"
                except (OSError, ValueError):
                    pass
        return {"battery": battery, "plugged": plugged, "free": shutil.disk_usage(Path.home()).free / 1e9}


def _press(key, times=1, hold=None):
    """Press a key on the keyboard, if need be while holding another."""
    import ctypes
    from ctypes import wintypes
    press = ctypes.windll.user32.keybd_event
    press.argtypes, press.restype = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t], None
    if hold:
        press(hold, 0, 1, MARK)
    for _ in range(times):
        press(key, 0, 1, MARK)
        press(key, 0, 3, MARK)
    if hold:
        press(hold, 0, 3, MARK)


def _windows():
    """[(handle, title, program)] of the windows that can be seen on Windows, the front one first."""
    import ctypes
    from ctypes import wintypes
    user32, kernel32, found = ctypes.windll.user32, ctypes.windll.kernel32, []
    kernel32.OpenProcess.restype = wintypes.HANDLE

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(handle, _):
        length = user32.GetWindowTextLengthW(handle)
        hidden = ctypes.c_int(0)
        ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(handle), 14, ctypes.byref(hidden), 4)
        if user32.IsWindowVisible(handle) and length and not hidden.value:
            title, owner, path = ctypes.create_unicode_buffer(length + 1), wintypes.DWORD(), ctypes.create_unicode_buffer(1024)
            user32.GetWindowTextW(handle, title, length + 1)
            user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
            process = kernel32.OpenProcess(0x1000, False, owner.value)
            if process:
                size = wintypes.DWORD(1024)
                kernel32.QueryFullProcessImageNameW(wintypes.HANDLE(process), 0, path, ctypes.byref(size))
                kernel32.CloseHandle(wintypes.HANDLE(process))
            program = path.value.rpartition("\\")[2].rpartition(".")[0]
            if title.value != "Program Manager":
                found.append((handle, title.value, "" if program == "ApplicationFrameHost" else program))
        return True
    user32.EnumWindows(each, 0)
    return found


def in_front():
    """(path of the program in front, does something fill the whole screen?) on Windows, elsewhere None."""
    if not WINDOWS:
        return None
    import ctypes
    from ctypes import wintypes
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    kernel32.OpenProcess.restype, user32.GetForegroundWindow.restype = wintypes.HANDLE, wintypes.HWND
    owner, path, size, state = wintypes.DWORD(), ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024), ctypes.c_int(0)
    user32.GetWindowThreadProcessId(wintypes.HWND(user32.GetForegroundWindow()), ctypes.byref(owner))
    process = kernel32.OpenProcess(0x1000, False, owner.value)
    if process:
        kernel32.QueryFullProcessImageNameW(wintypes.HANDLE(process), 0, path, ctypes.byref(size))
        kernel32.CloseHandle(wintypes.HANDLE(process))
    ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
    return path.value, state.value == 3         # 3: a program draws straight to the screen, as games do


# -- games ------------------------------------------------------------------------------------------------------------


def _steam_folder():
    if WINDOWS:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                return Path(winreg.QueryValueEx(key, "SteamPath")[0])
        except OSError:
            return None
    return Path.home() / ("Library/Application Support/Steam" if MAC else ".steam/steam")


def steam_manifests(folder=None):
    """What Steam writes down about each game that it has here, in all its folders."""
    folder = folder or _steam_folder()
    if not folder:
        return
    try:
        libraries = re.findall(r'"path"\s+"((?:[^"\\]|\\.)+)"', (folder / "steamapps/libraryfolders.vdf").read_text("utf-8", "replace"))
    except OSError:
        return
    for place in dict.fromkeys([str(folder), *(p.replace("\\\\", "\\") for p in libraries)]):
        for file in Path(place, "steamapps").glob("appmanifest_*.acf"):
            try:
                yield file.read_text("utf-8", "replace")
            except OSError:
                continue


def steam_games(folder=None):
    out = []
    for words in steam_manifests(folder):
        number, name = re.search(r'"appid"\s+"(\d+)"', words, re.I), re.search(r'"name"\s+"([^"]+)"', words)
        if number and name and not re.search(r"redistributable|steamworks|proton|steam linux runtime|soundtrack", name[1], re.I):
            out.append(Program(name[1], "address", f"steam://rungameid/{number[1]}"))
    return out


def epic_games(folder=None):
    folder = folder or (Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Epic/EpicGamesLauncher/Data/Manifests" if WINDOWS else None)
    out = []
    for file in folder.glob("*.item") if folder else ():
        row = _json(file) or {}
        name, app = (row.get("DisplayName"), row.get("AppName")) if isinstance(row, dict) else (None, None)
        if name and isinstance(app, str) and re.fullmatch(r"[\w-]+", app) and row.get("LaunchExecutable"):
            out.append(Program(str(name), "address", f"com.epicgames.launcher://apps/{app}?action=launch&silent=true"))
    return out


# -- waking another computer or a TV ---------------------------------------------------------------------------------------


def clean_mac(words):
    """'aa:bb:cc:dd:ee:ff', or None if it isn't the address of a network card."""
    digits = re.sub(r"[^0-9a-f]", "", str(words).lower())
    return ":".join(digits[i:i + 2] for i in range(0, 12, 2)) if len(digits) == 12 and digits not in ("0" * 12, "f" * 12) else None


def own_macs():
    """The addresses of this computer's network cards, for others to wake it with."""
    if WINDOWS:
        out = _quietly(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                        "(Get-NetAdapter -Physical | Where-Object Status -eq Up).MacAddress"], 40) or ""
        found = out.split()
    elif MAC:
        found = re.findall(r"ether ([0-9a-f:]{17})", (_quietly(["ifconfig", "en0"]) or "") + (_quietly(["ifconfig", "en1"]) or ""))
    else:
        found = []
        for card in Path("/sys/class/net").glob("*/device"):
            try:
                found.append((card.parent / "address").read_text().strip())
            except OSError:
                pass
    return list(dict.fromkeys(filter(None, map(clean_mac, found))))[:4]


def wake(macs, addresses=()):
    """Send the packet that turns on a computer or a TV with these network cards. It only reaches the same network."""
    to = ["255.255.255.255", *(re.sub(r"\.\d+$", ".255", a) for a in addresses if a)]
    try:
        to += [re.sub(r"\.\d+$", ".255", row[4][0]) for row in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
               if not row[4][0].startswith("127.")]
    except OSError:
        pass
    sent = False
    for mac in filter(None, map(clean_mac, macs)):
        packet = b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            for place in dict.fromkeys(to):
                for port in (9, 7):
                    try:
                        s.sendto(packet, (place, port))
                        sent = True
                    except OSError:
                        pass
    if not sent:
        raise CheddarError("I couldn't send the wake-up call. Is this computer on the network?")
