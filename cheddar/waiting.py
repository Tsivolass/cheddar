""""It's done.": notices when a download, an install, a render or anything else on this computer that takes long is finished, and tells
you, also on your phone.

Downloads and Steam are noticed by themselves. For the rest you say "tell me when it's done", and Cheddar watches how hard that program
works: once it has been busy and then goes quiet, or ends, it's done.
"""

import logging
import re
import threading
import time
from collections import defaultdict
from pathlib import Path

from . import CheddarError, desk, keys, pc

log = logging.getLogger("cheddar")

EVERY = 3
PARTS = (".crdownload", ".part", ".partial", ".opdownload", ".download")
WORTH = 45              # seconds a download has to take before it's worth telling
BUSY = 0.25             # processor cores in use that count as working
QUIET = 0.35            # of how hard it worked before: below this it has stopped
QUIET_FOR = 15          # seconds
SETTLE = 6              # seconds to find out how hard it works
LONGEST = 24 * 3600
FAILED = re.compile(r"\b(?:error|failed|failure|crash(?:ed)?|not responding|has stopped|exception|σφάλμα|απέτυχε)\b", re.I)


# -- how hard a program works ---------------------------------------------------------------------------------------------


def processes():
    """{number: (parent, name)} of everything that runs on Windows."""
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("number", wintypes.DWORD), ("heap", ctypes.c_size_t), ("module", wintypes.DWORD),
                    ("threads", wintypes.DWORD), ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD), ("name", ctypes.c_wchar * 260)]
    kernel32, out = ctypes.windll.kernel32, {}
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    snapshot = ctypes.c_void_p(kernel32.CreateToolhelp32Snapshot(2, 0))
    entry = Entry(size=ctypes.sizeof(Entry))
    more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
    while more:
        out[entry.number] = entry.parent, entry.name
        more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    kernel32.CloseHandle(snapshot)
    return out


def _seconds(number):
    """Processor time a program has used so far, or None if it has ended."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x1000, False, number)
    if not handle:
        return None
    try:
        code, times = wintypes.DWORD(), (ctypes.c_uint64 * 4)()
        kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
        if code.value != 259:       # it only counts as running with this one
            return None
        place = lambda i: ctypes.byref(times, 8 * i)
        kernel32.GetProcessTimes(ctypes.c_void_p(handle), place(0), place(1), place(2), place(3))
        return (times[2] + times[3]) / 1e7
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


def effort(name):
    """(processor seconds used so far by everything called this and what it started, is it running?)"""
    running = processes()
    mine = {n for n, (_, called) in running.items() if called.lower().rpartition(".")[0] == name.lower()}
    if not mine:
        return 0.0, False
    for _ in range(6):      # what it started, and what that started
        more = {n for n, (parent, _) in running.items() if parent in mine and n not in mine and n > 4}
        if not more:
            break
        mine |= more
    return sum(_seconds(n) or 0.0 for n in mine), True


class Job:
    """Something somebody waits for."""

    def __init__(self, name, now, called=None):
        self.name, self.called, self.start = name, called or desk.shown(name + ".exe"), now
        self.used, self.at, self.most, self.busy, self.quiet = None, now, 0.0, False, None
        self.recent = []

    def see(self, used, running, now):
        """"done", "ended" or None."""
        if not running:
            return "ended"
        if self.used is not None and now > self.at:
            self.recent = [*self.recent[-2:], max(0.0, used - self.used) / (now - self.at)]
        self.used, self.at = used, now
        if now - self.start < SETTLE or len(self.recent) < 2:
            return None
        rate = sum(self.recent) / len(self.recent)
        self.most = max(self.most, rate)
        self.busy = self.busy or rate >= BUSY
        if not self.busy or rate > max(self.most * QUIET, BUSY / 4):
            self.quiet = None
            return None
        self.quiet = self.quiet or now
        return "done" if now - self.quiet >= QUIET_FOR else None


class Waiting:
    def __init__(self, store, tell, computer=None, front=keys.front, effort=effort, windows=None, steam=None, clock=time.time):
        """`tell(words, asked)`: say it, and send it to the phone. `asked`: is somebody waiting for it?"""
        self.store, self.tell, self.computer, self.front, self.effort, self.clock = store, tell, computer or pc.Computer(), front, effort, clock
        self.windows = windows or (lambda: pc._windows() if pc.WINDOWS else [])
        self.steam = steam or pc._steam_folder
        self.jobs, self.downloads, self.games = [], {}, {}
        self.asked = False              # did somebody ask about the download that is going on?
        self.lock = threading.Lock()
        self.stopping, self.thread = threading.Event(), None

    @property
    def on(self):
        return self.store.get_state("tell when done", True)

    # -- being asked ------------------------------------------------------------------------------------------------

    def watch(self, words=""):
        """"tell me when it's done", or when "Blender" or "the download" is. Returns what to answer."""
        now = self.clock()
        words = re.sub(r"^(?:the|my|this|that) ", "", words.strip().lower())
        if re.fullmatch(r"(?:downloads?|file)(?:ing)?|it(?:'s| is)? download\w*", words):
            if not self.downloads:
                self._look_at_downloads(now)
            if not self.downloads and not any(g for g in self.games.values()):
                raise CheddarError("I don't see a download going on.")
            self.asked = True
            return "I'll tell you."
        names = {}
        for _, title, program in self.windows():
            names.setdefault(program, title)
        known = {re.sub(r"\W", "", n.lower()): n for n in names if n}
        kinds = {"render": ("blender", "resolve", "afterfx", "adobe premiere pro", "adobe media encoder", "handbrake", "obs64", "unity"), "rendering": ("blender",), "export": ("resolve", "adobe premiere pro", "audacity"),
                 "build": ("unity", "devenv", "rider64", "code", "unrealeditor", "windowsterminal"), "install": ("msiexec", "setup"), "installation": ("msiexec", "setup")}
        if not words or re.fullmatch(r"it|this|that", words):
            program = self.front()[2]
        elif words in kinds:
            program = next((n for wanted in kinds[words] for flat, n in known.items() if flat.startswith(re.sub(r"\W", "", wanted))), "")
            if not program and words.startswith("install"):
                program = next((n for n, title in names.items() if re.search(r"set ?up|install|εγκατ", f"{n} {title}", re.I)), "")
            program = program or self.front()[2]
        else:
            program = pc.closest(words, list(names), lambda n: desk.shown(n + ".exe") if n else "", least=0.7)[0] or pc.closest(words, list(names), least=0.7)[0]
        if not program:
            raise CheddarError(f"I don't see {'a program for that' if words in kinds or not words else words} running here.")
        with self.lock:
            self.jobs = [j for j in self.jobs if j.name != program][-4:] + [Job(program, now)]
        return f"I'll tell you when {self.jobs[-1].called} is done."

    def stop_watching(self):
        with self.lock:
            had, self.jobs, self.asked = bool(self.jobs or self.asked), [], False
        return had

    # -- looking --------------------------------------------------------------------------------------------------------

    def tick(self):
        now = self.clock()
        with self.lock:
            jobs = list(self.jobs)
        for job in jobs:
            how = job.see(*self.effort(job.name), now)
            if how or now - job.start > LONGEST:
                with self.lock:
                    self.jobs = [j for j in self.jobs if j is not job]
            if not how:
                continue
            bad = any(FAILED.search(title) for _, title, program in self.windows() if program == job.name)
            if bad:
                self.tell(f"{job.called} shows an error.")
            elif how == "ended" and not job.busy:
                self.tell(f"{job.called} was closed.")
            else:
                self.tell(f"{job.called} is done.")
        if self.on or self.asked:
            self._look_at_downloads(now)
            self._look_at_steam(now)

    def _look_at_downloads(self, now):
        folder = self.computer.folder("downloads")
        if not folder or not Path(folder).is_dir():
            return
        found = {}
        for file in Path(folder).iterdir():
            if file.suffix.lower() in PARTS:
                try:
                    found[file.name] = file.stat().st_size
                except OSError:
                    pass
        for name, size in found.items():
            row = self.downloads.setdefault(name, {"start": now, "size": size, "files": self._others(folder)})
            row["size"] = max(row["size"], size)
        for name in [n for n in self.downloads if n not in found]:
            row = self.downloads.pop(name)
            if now - row["start"] < WORTH and not self.asked:
                continue
            new = [f for f in self._others(folder) - row["files"] if not f.lower().endswith((".tmp", *PARTS))]
            plain = re.sub(r"\.(?:crdownload|part|partial|opdownload|download)$", "", name, flags=re.I)
            done = plain if (Path(folder) / plain).is_file() and not re.match(r"Unconfirmed \d+", plain) else new[0] if new else ""
            asked, self.asked = self.asked, False
            self.tell(f"The download of {_said(done)} is done." if done else "A download stopped before it was done.", asked)

    @staticmethod
    def _others(folder):
        return {f.name for f in Path(folder).iterdir() if f.is_file()}

    def _look_at_steam(self, now):
        """Steam writes in a small file for each game whether it is still being fetched."""
        folder = self.steam()
        if not folder:
            return
        for file in (Path(folder) / "steamapps").glob("appmanifest_*.acf"):
            try:
                words = file.read_text("utf-8", "replace")
            except OSError:
                continue
            state, name = re.search(r'"StateFlags"\s+"(\d+)"', words), re.search(r'"name"\s+"([^"]+)"', words)
            if not state or not name:
                continue
            loading = bool(int(state[1]) & 0x400 or int(state[1]) & 0x100000)       # updating, downloading
            since = self.games.get(file.name)
            if loading and not since:
                self.games[file.name] = now
            elif not loading and since:
                self.games[file.name] = None
                if int(state[1]) & 4 and now - since >= WORTH:      # 4: fully installed
                    self.tell(f"{_said(name[1])} is installed.", self.asked)
                    self.asked = False

    def start(self):
        self.thread = threading.Thread(target=self._run, name="waiting", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        problems = defaultdict(int)
        while not self.stopping.wait(EVERY):
            try:
                self.tick()
            except Exception as error:
                problems[type(error)] += 1
                if problems[type(error)] == 1:
                    log.exception("looking whether something is done failed")
                self.stopping.wait(60)


def _said(name):
    """A file's name, fit to be read out."""
    name = re.sub(r"\.\w{1,5}$", "", name)
    name = re.sub(r"\s+", " ", re.sub(r"[^\w\s.'&+-]|_", " ", name)).strip()
    return name if len(name) <= 50 else name[:50].rsplit(" ", 1)[0]
