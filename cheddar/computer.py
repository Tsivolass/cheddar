"""Living on somebody's computer: remembered options, starting by itself, backups, and checking that all is well."""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from . import CheddarError

WINDOWS, MAC = sys.platform == "win32", sys.platform == "darwin"

# -- options kept between runs --------------------------------------------------------------------


def load_settings(folder):
    try:
        saved = json.loads((folder / "settings.json").read_text("utf-8"))
        return saved if isinstance(saved, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(folder, settings):
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / "settings.part"
    part.touch(mode=0o600)  # it can hold a camera's password
    part.write_text(json.dumps(settings, indent=1), "utf-8")
    part.replace(folder / "settings.json")


# -- starting when somebody signs in ------------------------------------------------------------------


def _start_file():
    if WINDOWS:
        return Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/Cheddar.cmd"
    if MAC:
        return Path.home() / "Library/LaunchAgents/app.cheddar.plist"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd/user/cheddar.service"


def starts_itself():
    return _start_file().exists()


def window_script(exe, folder):
    """The same for Cheddar.exe, which needs no console."""
    quote = lambda path: '"' + str(path).replace("%", "%%") + '"'
    elsewhere = "" if folder == (Path.home() / ".cheddar").resolve() else f" --data {quote(folder)}"
    return f'@chcp 65001 >nul\r\n@start "" {quote(exe)} --tray{elsewhere}\r\n'


def start_script(python, folder, system):
    """What goes into the file that starts Cheddar, for "windows", "mac" or "linux"."""
    if system == "windows":
        quote = lambda path: '"' + str(path).replace("%", "%%") + '"'
        # The first line lets the rest hold letters such as those in a Greek user name.
        return ("@chcp 65001 >nul\r\n"
                f'@start "Cheddar" /min {quote(python)} -m cheddar --data {quote(folder)}\r\n')
    if system == "mac":
        from xml.sax.saxutils import escape
        words = "".join(f"<string>{escape(str(w))}</string>" for w in (python, "-m", "cheddar", "--data", folder))
        return ('<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict><key>Label</key><string>app.cheddar</string>'
                f"<key>ProgramArguments</key><array>{words}</array><key>RunAtLoad</key><true/></dict></plist>\n")
    quote = lambda path: '"' + str(path).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'
    return (f"[Unit]\nDescription=Cheddar\n\n[Service]\nExecStart={quote(python)} -m cheddar --data {quote(folder)}\n"
            "Restart=on-failure\nRestartSec=10\n\n[Install]\nWantedBy=default.target\n")


def autostart(folder, turn=None):
    """Turn starting at sign-in "on" or "off", or just say how it is. Returns a sentence."""
    file = _start_file()
    if turn == "on":
        file.parent.mkdir(parents=True, exist_ok=True)
        exe = os.environ.get("CHEDDAR_EXE")
        script = window_script(exe, folder.resolve()) if WINDOWS and exe else start_script(sys.executable, folder.resolve(), "windows" if WINDOWS else "mac" if MAC else "linux")
        file.write_bytes(script.encode("utf-8"))
        if not (WINDOWS or MAC) and not _systemctl("daemon-reload", "enable cheddar"):
            return f"I wrote {file}, but systemd wouldn't take it. Try: systemctl --user enable cheddar"
        return "I'll start by myself whenever you sign in to this computer, with the options you saved."
    if turn == "off":
        if not (WINDOWS or MAC) and file.exists():
            _systemctl("disable cheddar")
        file.unlink(missing_ok=True)
        return "I won't start by myself any more."
    return "I start by myself when you sign in." if file.exists() else "I don't start by myself. To change that: cheddar autostart on"


def _systemctl(*commands):
    try:
        return all(subprocess.run(["systemctl", "--user", *c.split()], capture_output=True, timeout=20).returncode == 0 for c in commands)
    except (OSError, subprocess.TimeoutExpired):
        return False


# -- backups ----------------------------------------------------------------------------------------------

_KEPT = re.compile(r"cheddar\.db|settings\.json|snapshots/\d{8}-\d{6}-[0-9a-f]{6}\.jpg")


def backup(folder, target=None):
    """Everything Cheddar remembers, in one file. Safe while Cheddar runs. Returns the file."""
    if not (folder / "cheddar.db").is_file():
        raise CheddarError("There is nothing to back up yet.")
    target = Path(target) if target else Path.home() / f"cheddar-backup-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    part = target.with_name(target.name + ".part")
    try:
        with tempfile.TemporaryDirectory(dir=folder) as spare:
            copy = Path(spare) / "cheddar.db"
            source, out = sqlite3.connect(folder / "cheddar.db"), sqlite3.connect(copy)
            try:
                source.backup(out)
            finally:
                source.close()
                out.close()
            part.touch(mode=0o600)
            with zipfile.ZipFile(part, "w") as archive:
                archive.write(copy, "cheddar.db", zipfile.ZIP_DEFLATED)
                if (folder / "settings.json").is_file():
                    archive.write(folder / "settings.json", "settings.json")
                for picture in sorted((folder / "snapshots").glob("*.jpg")):
                    try:
                        archive.write(picture, f"snapshots/{picture.name}")
                    except FileNotFoundError:
                        pass  # it was tidied away in the meantime
        part.replace(target)
    except OSError as error:
        part.unlink(missing_ok=True)
        raise CheddarError(f"I couldn't write the backup to {target} ({error.strerror}).") from None
    return target


# What isn't in a backup and belongs to this computer: models, keys, and what it keeps for friends.
STAYS = ("models", "kept", "claude-key", "calendar-link", "safe-copy-key", "form-details", "versions")


def restore(folder, source):
    """Put a backup in place. What was there is kept next to it. Returns where, or None if there was nothing."""
    try:
        archive = zipfile.ZipFile(source)
        names = [n for n in archive.namelist() if _KEPT.fullmatch(n)]
    except (OSError, zipfile.BadZipFile):
        raise CheddarError(f"I can't read {source} as a backup.") from None
    with archive:
        if "cheddar.db" not in names:
            raise CheddarError(f"{source} isn't a Cheddar backup.")
        fresh = folder.with_name(folder.name + ".restoring")
        shutil.rmtree(fresh, ignore_errors=True)
        (fresh / "snapshots").mkdir(parents=True, mode=0o700)
        try:
            for name in names:
                with archive.open(name) as packed, open(fresh / name, "wb") as out:
                    shutil.copyfileobj(packed, out)
            check = sqlite3.connect(fresh / "cheddar.db")
            try:
                good = check.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            finally:
                check.close()
        except (OSError, zipfile.BadZipFile, sqlite3.DatabaseError):
            good = False
        if not good:
            shutil.rmtree(fresh, ignore_errors=True)
            raise CheddarError("That backup is damaged. I haven't changed anything.")
    old, moved = None, []
    try:
        if folder.exists():
            old = folder.with_name(f"{folder.name}-before-{time.strftime('%Y%m%d-%H%M%S')}")
            steps = [(folder, old), *((old / name, fresh / name) for name in STAYS), (fresh, folder)]
        else:
            steps = [(fresh, folder)]
        for here, there in steps:
            if here.name in STAYS and not here.exists():
                continue
            here.rename(there)
            moved.append((here, there))
    except OSError:
        try:
            for here, there in reversed(moved):
                there.rename(here)
        except OSError:
            raise CheddarError(f"I couldn't finish, and I couldn't undo it either. Your memory is safe in {old}: "
                               f"rename that folder back to {folder.name}.") from None
        shutil.rmtree(fresh, ignore_errors=True)
        raise CheddarError("Something is still using Cheddar's folder, so I haven't changed anything. Stop Cheddar and try again.") from None
    return old


# -- is everything all right? ---------------------------------------------------------------------------------


def running(port):
    """Is a Cheddar serving its page on this port? None if something else is."""
    import http.client
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/api/state")
        return (connection.getresponse().getheader("Server") or "").startswith("Cheddar") or None
    except OSError:
        return False
    except http.client.HTTPException:
        return None
    finally:
        connection.close()


def checkup(folder, port, sources):
    """Yields (fine, sentence) for each thing Cheddar needs. `fine` is None for things that are optional."""
    from . import models
    from .camera import list_cameras
    yield True, f"Python {sys.version.split()[0]}."
    folder.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(folder).free / 1e9
    yield free > 2, f"{free:.0f} GB free where I keep things ({folder})." + ("" if free > 2 else " I need at least 2 GB.")
    from . import graphics
    advice = graphics.advice()
    card = graphics.providers()[0] in graphics.PROVIDERS or type(graphics.providers()[0]) is tuple
    yield (None, advice) if advice else (True, "The neural networks run on the graphics card." if card else "The neural networks run on the processor.")
    missing = models.missing([*models.VISION, *models.VOICE])
    yield not missing, "All models are here." if not missing else f"Not downloaded yet: {', '.join(missing)}. Run: cheddar download"

    found = [name for _, name in list_cameras()]
    network = [s for s in sources if ":" in s or s == "browser"]
    if found:
        yield True, f"Cameras on this computer: {', '.join(found)}."
    elif network:
        yield True, "No camera on this computer, but you use another one."
    elif "none" not in sources:
        yield False, "I can't find a camera on this computer. Is it plugged in, and not in use by another program?"

    from .voice import find_device
    for kind, word in (("input", "microphone"), ("output", "speaker")):
        try:
            yield True, f"The {word} is {find_device(kind)['name']}."
        except CheddarError:
            yield None, f"No {word} on this computer. You can use the one in your browser or phone."

    from .brain import Brain, saved_key
    yield (True, "There is a Claude login. (I haven't tried it: that would cost a little.)") if Brain(None, key=saved_key(folder)).available else (
        None, "No Claude key, so I only answer questions about your things. You can enter one on the Settings page.")

    from .link import tailscale_address
    address = tailscale_address()
    yield (True, f"Tailscale is on ({address}).") if address else (None, "Tailscale isn't on. It is only needed for friends and phones.")
    alive = running(port)
    yield (True, f"I'm running, at http://127.0.0.1:{port}.") if alive else (
        (None, "I'm not running at the moment.") if alive is False else
        (False, f"Another program uses port {port}. Start me with --port {port + 1}."))
    yield None if not _start_file().exists() else True, autostart(folder)
