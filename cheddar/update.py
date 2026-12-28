"""New versions from GitHub: is there one, fetch it, and put it in place, or the old one back if the new one doesn't start.

Two processes share the work. The one that watches and listens (`Updates`) finds and fetches a new version, leaves a job in
<data>/update and stops with the code AGAIN. The one that started it (keeper.py) does the job and starts Cheddar again.
The keeper uses only the standard library here, so that nothing in use gets replaced.
"""

import hashlib
import http.client
import importlib.metadata
import importlib.util
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import sysconfig
import threading
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime
from email.parser import Parser
from pathlib import Path

from . import CheddarError, __version__, graphics, internet
from .computer import load_settings

FROM = "https://github.com/Tsivolass/cheddar/releases"
AGAIN = 75                  # the exit code that means: there is a job, do it and start me again
BIGGEST = 60_000_000        # bytes; Cheddar itself is well under one megabyte
EVERY = 3 * 3600            # seconds between looks
NIGHT = range(3, 6)         # the hours in which I may update by myself

log = logging.getLogger("cheddar")


def source():
    return os.environ.get("CHEDDAR_RELEASES") or FROM


def number(version):
    return tuple(int(n) for n in version.split("."))


# -- what is there -----------------------------------------------------------------------------------------


def installed():
    """(version, folder, editable) of the Cheddar among this Python's packages, or None."""
    site = sysconfig.get_path("purelib")
    importlib.invalidate_caches()
    for d in importlib.metadata.distributions(name="cheddar", path=[site]):
        try:
            editable = json.loads(d.read_text("direct_url.json") or "{}").get("dir_info", {}).get("editable", False)
        except ValueError:
            editable = False
        return d.version, Path(site), editable
    return None


def current():
    """(version, flags for Python) of the Cheddar to run. Started in a folder with the source code, `python -m cheddar` takes that.
    But updates go among the packages, so what is there is used once it is newer."""
    here = installed()
    if here and not here[2] and (Path(__file__).resolve().parent.parent == here[1].resolve() or number(here[0]) > number(__version__)):
        return here[0], ["-P"]
    return __version__, []


def impossible():
    """Why this Cheddar can't update itself, as a sentence, or None."""
    here = installed()
    if here and here[2]:
        return "This is a copy for working on my code, so I leave it alone. Use git pull."
    if importlib.util.find_spec("pip") is None:
        return "This Python has no pip, so I can't install anything."
    if not os.access(sysconfig.get_path("purelib"), os.W_OK):
        return "I'm not allowed to change the folder I'm installed in."
    return None


def look(timeout=15):
    """{"version", "file", "sha256", "notes"} of the newest version, which may be the one that is here already."""
    try:
        with internet.opened(_request(f"{source()}/latest/download/update.json"), timeout) as response:
            found = json.loads(response.read(100_000))
        version, file, sha256 = found["version"], found["file"], found["sha256"]
        if not (re.fullmatch(r"\d+(\.\d+){1,3}", version) and file == f"cheddar-{version}-py3-none-any.whl" and re.fullmatch(r"[0-9a-f]{64}", sha256)):
            raise ValueError(file)
    except urllib.error.HTTPError as error:
        raise CheddarError("I found no published version on GitHub." if error.code == 404 else f"GitHub had a problem ({error.code}). Try again later.") from None
    except (OSError, http.client.HTTPException) as error:
        log.warning("no answer about new versions: %r", getattr(error, "reason", None) or error)
        raise CheddarError(internet.why(error, "GitHub")) from None
    except (ValueError, KeyError, TypeError):
        raise CheddarError("GitHub gave an answer about versions that I don't understand.") from None
    return {"version": version, "file": file, "sha256": sha256, "notes": str(found.get("notes") or "")[:4000]}


def _request(url):
    return urllib.request.Request(url, headers={"User-Agent": "Cheddar"})


def fetch(found, folder):
    """Download a version and check that it arrived whole. Returns the file."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / found["file"]
    try:
        with internet.opened(_request(f"{source()}/download/v{found['version']}/{found['file']}"), 60) as response:
            data = response.read(BIGGEST + 1)
        if hashlib.sha256(data).hexdigest() != found["sha256"]:
            raise CheddarError("The new version arrived damaged, so I threw it away. Try again.")
        target.write_bytes(data)
    except (OSError, http.client.HTTPException) as error:
        raise CheddarError(f"I couldn't download the new version. {internet.why(error, 'GitHub')}") from None
    return target


# -- notes between the two processes, and to the next start -------------------------------------------------


def _read(folder, name):
    try:
        out = json.loads((folder / "update" / name).read_text("utf-8"))
        return out if isinstance(out, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(folder, name, what):
    (folder / "update").mkdir(parents=True, exist_ok=True)
    part = folder / "update" / (name + ".part")
    part.write_text(json.dumps(what), "utf-8")
    part.replace(folder / "update" / name)


def leave_job(folder, job):
    _write(folder, "job.json", job)


def take_job(folder):
    job = _read(folder, "job.json")
    (folder / "update/job.json").unlink(missing_ok=True)
    return job


def tell_later(folder, words, **more):
    """What to say about it once Cheddar runs again."""
    _write(folder, "news.json", {**_read(folder, "news.json"), "text": words, "told": False, **more})


def news(folder):
    return _read(folder, "news.json")


def told(folder):
    """The news, if nobody has heard it yet."""
    now = news(folder)
    if not now.get("text") or now.get("told"):
        return ""
    _write(folder, "news.json", {**now, "told": True})
    return now["text"]


def say_up(folder):
    """Everything has started, so this version works."""
    _write(folder, "up.json", {"version": __version__})


def is_up(folder):
    return bool(_read(folder, "up.json"))


def not_up(folder):
    (folder / "update/up.json").unlink(missing_ok=True)


# -- putting it in place ------------------------------------------------------------------------------------------


def pip(*words):
    return subprocess.run([sys.executable, "-P", "-m", "pip", *words, "--disable-pip-version-check", "--quiet"],
                          stdin=subprocess.DEVNULL).returncode == 0


def needs(wheel):
    """What the new version needs, as words for pip. On a graphics card the usual ONNX Runtime must not be put over the card's."""
    with zipfile.ZipFile(wheel) as archive:
        name = next(n for n in archive.namelist() if re.fullmatch(r"cheddar-[^/]+\.dist-info/METADATA", n))
        wanted = Parser().parsestr(archive.read(name).decode("utf-8")).get_all("Requires-Dist") or []
    builds, out = [name for name, _ in graphics.installed()], []
    for need in wanted:
        if "extra ==" in need:
            continue
        if re.match(r"onnxruntime\b(?!-)", need):
            if graphics.NVIDIA in builds:
                need = need.replace("onnxruntime", graphics.NVIDIA + "[cuda,cudnn]", 1)
            elif graphics.ANY in builds:
                continue
        out.append(need)
    return out


def _versions():
    importlib.invalidate_caches()
    return {(d.metadata["Name"] or "").lower(): d.version for d in importlib.metadata.distributions(path=[sysconfig.get_path("purelib"), sysconfig.get_path("platlib")])}


def _own(site):
    return [p for p in [site / "cheddar", *site.glob("cheddar-*.dist-info")] if p.exists()]


def install(folder, wheel, version):
    """Replace this Cheddar by the one in `wheel`. If that goes wrong, everything is as before, and it raises a CheddarError."""
    site, spare = Path(sysconfig.get_path("purelib")), folder / "update/old"
    shutil.rmtree(spare, ignore_errors=True)
    spare.mkdir(parents=True)
    for path in _own(site):
        shutil.copytree(path, spare / path.name, ignore=shutil.ignore_patterns("__pycache__"))
    _write(folder, "versions.json", _versions())
    _copy_memory(folder / "cheddar.db", folder / "update/memory.db")
    try:
        if not pip("install", "--prefer-binary", *needs(wheel)):
            raise CheddarError("I couldn't download everything the new version needs.")
        if not pip("install", "--no-deps", "--no-index", "--force-reinstall", str(wheel)):
            raise CheddarError("Installing the new version didn't work.")
        got = subprocess.run([sys.executable, "-P", "-m", "cheddar", "--version"], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120)
        if got.stdout.strip() != version:
            raise CheddarError("The new version doesn't start.")
    except Exception:
        go_back(folder, memory=False)
        raise


def go_back(folder, memory=True):
    """Put the Cheddar back that was there before `install`. `memory`: also what it remembered then."""
    site, spare = Path(sysconfig.get_path("purelib")), folder / "update/old"
    before, now = _read(folder, "versions.json"), _versions()
    for path in _own(site):
        shutil.rmtree(path)
    for path in spare.iterdir():
        shutil.copytree(path, site / path.name)
    changed = [f"{name}=={version}" for name, version in before.items() if name != "cheddar" and now.get(name) not in (None, version)]
    if changed:
        pip("install", "--no-deps", *changed)
    if memory and (folder / "update/memory.db").is_file():
        _copy_memory(folder / "update/memory.db", folder / "cheddar.db")


def _copy_memory(source, target):
    if source.is_file():
        a, b = sqlite3.connect(source), sqlite3.connect(target)
        try:
            a.backup(b)
        finally:
            a.close()
            b.close()


def tidy(folder):
    """After it went well: the copies aren't needed any more."""
    for name in ("old", "memory.db", "versions.json"):
        path = folder / "update" / name
        shutil.rmtree(path, ignore_errors=True) if path.is_dir() else path.unlink(missing_ok=True)
    for wheel in (folder / "update").glob("*.whl"):
        wheel.unlink(missing_ok=True)


# -- in the Cheddar that runs ------------------------------------------------------------------------------------------


def automatic(folder):
    return load_settings(folder).get("auto_update") is not False


class Updates:
    """Looks for new versions now and then. `again()` stops Cheddar so that the keeper can do the job. `busy()` says whether
    somebody needs me just now."""

    def __init__(self, folder, again, busy=lambda: False, clock=time.time):
        self.folder, self.again, self.busy, self.clock = folder, again, busy, clock
        self.kept = bool(os.environ.get("CHEDDAR_KEPT"))
        self.found, self.problem, self.checked = None, "", 0.0
        self.said, self.lock = news(folder), threading.Lock()
        self._stop = threading.Event()

    def why_not(self):
        return impossible() if self.kept else "I was started in a way that doesn't let me restart myself."

    def look(self):
        """Is there something newer? Returns it, or None."""
        try:
            found = look()
            self.problem = ""
            self.found = found if number(found["version"]) > number(__version__) else None
        except CheddarError as error:
            self.problem = str(error)
        self.checked = self.clock()
        return self.found

    def go(self):
        """Fetch the new version and restart into it. Returns a sentence."""
        why = self.why_not()
        if why:
            raise CheddarError(why)
        with self.lock:
            found = self.look()
            if self.problem:
                raise CheddarError(self.problem)
            if not found:
                return f"I'm up to date. This is version {__version__}."
            fetch(found, self.folder / "update")
            leave_job(self.folder, {"do": "update", "version": found["version"], "file": found["file"]})
        self.again()
        return f"I'm updating to version {found['version']}. I'll be back in a minute or two."

    def use_card(self, on=True):
        """Set up the graphics card, for which I have to stop as well."""
        if not self.kept:
            raise CheddarError(self.why_not())
        leave_job(self.folder, {"do": "gpu", "on": on})
        self.again()
        return "I'm stopping to set up the graphics card. That takes a few minutes, and longer on slow internet."

    # -- by itself --

    def start(self):
        if self.kept and not self.why_not():
            threading.Thread(target=self._run, name="updates", daemon=True).start()

    def stop(self):
        self._stop.set()

    def _run(self):
        while not self._stop.wait(60):
            try:
                self.tick()
            except Exception:
                log.exception("looking for updates went wrong")

    def tick(self):
        now = self.clock()
        if now - self.checked >= EVERY:
            self.look()
        if (self.found and automatic(self.folder) and datetime.fromtimestamp(now).hour in NIGHT and not self.busy()
                and self.found["version"] != self.said.get("failed")):
            try:
                self.go()
            except CheddarError as error:
                self.problem, self.checked, self.found = str(error), now, None
