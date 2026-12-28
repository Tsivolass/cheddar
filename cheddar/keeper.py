"""Starts Cheddar and stays in the background, to update it and start it again.

Everything this needs is loaded at the beginning, because the files are replaced while it runs.
"""

import os
import shutil
import signal
import socket
import subprocess
import sys
import time

from . import CheddarError, computer, update

PATIENCE = 3600     # seconds a new version may take to start. It may have to download new models first
FINE = (0, 130)     # exit codes of somebody stopping it


def keep(argv, folder, port):
    """Run `cheddar` with these words until it stops for good. Returns its exit code."""
    if _runs_already(port):
        where = f"http://localhost:{port}/"
        if not os.environ.get("CHEDDAR_WINDOW"):
            raise CheddarError(f"I'm already running. Open {where}")
        print(f"Open {where} to see what I see.")
        return 0
    child, asked_to_stop = None, False

    def stop(number, _):
        # Ctrl and C reaches the other process by itself. In the middle of an update, that is finished first.
        nonlocal asked_to_stop
        asked_to_stop = True
        if child and number == signal.SIGTERM:
            child.terminate()
    signal.signal(signal.SIGINT, stop)      # not SIG_IGN: the other process would inherit that
    signal.signal(signal.SIGTERM, stop)

    trial = _at_start(folder)
    while True:
        if asked_to_stop:
            return 130
        update.not_up(folder)
        child = subprocess.Popen([sys.executable, *update.current()[1], "-m", "cheddar", *argv], env={**os.environ, "CHEDDAR_KEPT": str(os.getpid())})
        code = _watch(child, folder) if trial else child.wait()
        if trial and not update.is_up(folder) and code not in (*FINE, -signal.SIGTERM):
            print(f"Version {trial} doesn't start here, so I'm going back to the one before.")
            update.go_back(folder)
            update.tell_later(folder, f"Version {trial} didn't start on this computer, so I went back. I'll wait for the next one.", failed=trial)
            trial = None
            continue
        trial, argv = None, [a for a in argv if a != "--save"]     # that was for once
        if code != update.AGAIN:
            return code if code >= 0 else 128 - code
        child = None
        trial = _do(folder, update.take_job(folder))


def _runs_already(port):
    try:
        socket.create_connection(("127.0.0.1", port), 0.5).close()
    except OSError:
        return False
    return bool(computer.running(port))


def _watch(child, folder):
    """Wait for a version that never ran here before, but not forever."""
    until = time.monotonic() + PATIENCE
    while child.poll() is None:
        if update.is_up(folder):
            update.tidy(folder)
            return child.wait()
        if time.monotonic() > until:
            child.kill()
        time.sleep(0.5)
    return child.returncode


def _at_start(folder):
    """Nobody is using Cheddar just before it starts, so that is a good time too. Returns the new version, if it is one."""
    if not update.automatic(folder) or update.impossible():
        return None
    try:
        found = update.look(timeout=5)
        if update.number(found["version"]) <= update.number(update.current()[0]) or found["version"] == update.news(folder).get("failed"):
            return None
        print(f"Downloading version {found['version']}.")
        update.fetch(found, folder / "update")
    except (CheddarError, OSError):
        return None     # next time, then
    return _do(folder, {"do": "update", "version": found["version"], "file": found["file"]})


def _do(folder, job):
    """Returns the version that has to prove itself now, or None."""
    if job.get("do") == "gpu":
        print("Setting up the graphics card. This can take a while.")
        with subprocess.Popen([sys.executable, *update.current()[1], "-m", "cheddar", "gpu", "on" if job.get("on") else "off", "--data", str(folder)],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace") as work:
            last = ""
            for line in work.stdout:
                print(line, end="")
                last = line.strip() or last
        update.tell_later(folder, last)
    elif job.get("do") == "restore":
        try:
            old = computer.restore(folder, folder / "safe copy" / "memory.zip")
            shutil.rmtree(old / "safe copy", ignore_errors=True)
            update.tell_later(folder, f"My memory is back, as it was on {job.get('made')}.")
        except CheddarError as error:
            update.tell_later(folder, str(error))
    elif job.get("do") == "update":
        version, old = job["version"], update.current()[0]
        print(f"Installing version {version}.")
        try:
            update.install(folder, folder / "update" / job["file"], version)
        except Exception as error:
            print(error)
            words = str(error) if isinstance(error, CheddarError) else f"Something went wrong ({type(error).__name__})."
            update.tell_later(folder, f"I couldn't update to version {version}. {words} I'm still version {old}.", failed=version)
            return None
        update.tell_later(folder, f"I updated myself from version {old} to {version}.", failed="")
        return version
    return None


def left_alone():
    """A function that says whether the keeper is gone, for the process it started."""
    number = int(os.environ.get("CHEDDAR_KEPT") or 0)
    if not number:
        return lambda: False
    if sys.platform != "win32":
        return lambda: os.getppid() != number
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x00100000, False, number)     # SYNCHRONIZE: only to wait for its end
    return lambda: bool(handle) and kernel.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 0
