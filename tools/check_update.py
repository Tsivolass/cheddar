"""Updates a really installed Cheddar, with pretend releases from this computer instead of GitHub. For the automatic tests.

    python tools/check_update.py PYTHON              a Cheddar installed for that Python, started with -m cheddar
    python tools/check_update.py path/Cheddar.exe    the one for Windows, with its window

It changes that installation, so don't use your own.
"""

import functools
import http.server
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from release import describe

CODE = Path(__file__).resolve().parent.parent
PORT = 8791
BROKEN = '\n\ndef run(args):\n    raise CheddarError("I am broken.")\n'


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def publish(where, version, extra=""):
    """A release with the code as it is here, but another version."""
    code = where.parent / f"code-{version}"
    shutil.copytree(CODE / "cheddar", code / "cheddar", ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copy(CODE / name, code)
    init, cli = code / "cheddar/__init__.py", code / "cheddar/cli.py"
    init.write_text(re.sub(r'__version__ = ".*"', f'__version__ = "{version}"', init.read_text("utf-8")), "utf-8")
    cli.write_text(cli.read_text("utf-8") + extra, "utf-8")
    here, latest = where / "download" / f"v{version}", where / "latest/download"
    here.mkdir(parents=True)
    latest.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, "-m", "pip", "wheel", "--quiet", "--no-deps", "-w", str(here), str(code)], check=True)
    (latest / "update.json").write_text(json.dumps(describe(next(here.glob("*.whl")), f"This is {version}.")), "utf-8")


def ask(path, data=None):
    request = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", None if data is None else json.dumps(data).encode(), {"X-Cheddar": "1"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def wait_for(what, check, seconds=240):
    until, last = time.time() + seconds, None
    while time.time() < until:
        try:
            last = ask("/api/settings")
            if check(last):
                print(f"ok: {what} (version {last['version']}, news: {last['update']['news']!r})", flush=True)
                return last
        except OSError as error:
            last = error
        time.sleep(0.5)
    raise SystemExit(f"FAILED: {what}. Last: {last}")


def main(program):
    exe = program.name.lower() == "cheddar.exe"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        site, home = Path(folder, "site"), Path(folder, "home")
        site.mkdir()
        home.mkdir()
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(site)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        env = {**os.environ, "CHEDDAR_RELEASES": f"http://127.0.0.1:{server.server_address[1]}", "CHEDDAR_HOME": str(home)}
        settings = {"camera": ["none"], "no_voice": True, "port": PORT, "auto_update": False}
        (home / "settings.json").write_text(json.dumps(settings), "utf-8")

        def start():
            return subprocess.Popen([str(program), "--tray"] if exe else [str(program), "-P", "-m", "cheddar"], env=env, cwd=folder)

        def stop(running):
            if exe:
                assert subprocess.run([str(program), "--quit"], timeout=60).returncode == 0
            else:
                running.send_signal(signal.SIGINT if os.name == "nt" else signal.SIGTERM)
            running.wait(60)
            time.sleep(1)
            try:
                ask("/api/settings")
            except OSError:
                print("ok: it stopped", flush=True)
                return
            raise SystemExit("FAILED: it still runs.")

        running = start()
        before = wait_for("it starts", lambda s: True)
        publish(site, "99.0.0")
        ask("/api/update/check", {})
        assert ask("/api/settings")["update"]["found"] == {"version": "99.0.0", "notes": "This is 99.0.0."}
        print(ask("/api/update", {})["text"])
        now = wait_for("the button updates it", lambda s: s["version"] == "99.0.0")
        assert now["boot"] != before["boot"] and "updated myself" in now["update"]["news"]
        publish(site, "99.0.1", BROKEN)
        ask("/api/update", {})
        wait_for("a broken version is taken back", lambda s: s["version"] == "99.0.0" and "didn't start" in s["update"]["news"])
        stop(running)
        settings["auto_update"] = True
        (home / "settings.json").write_text(json.dumps(settings), "utf-8")
        running = start()
        wait_for("the broken one isn't tried again", lambda s: s["version"] == "99.0.0")
        stop(running)
        publish(site, "99.0.2")
        running = start()
        wait_for("it updates by itself when it starts", lambda s: s["version"] == "99.0.2")
        stop(running)
    print("All good.")


if __name__ == "__main__":
    main(Path(sys.argv[1]).absolute())
