"""New versions. The whole way, with a real installation, is in tools/check_update.py."""

import hashlib
import http.server
import json
import subprocess
import sys
import threading
import time
import zipfile
from datetime import datetime
from types import SimpleNamespace

import pytest

from cheddar import CheddarError, __version__, api, cli, computer, graphics, keeper, update


@pytest.fixture
def github(tmp_path, monkeypatch):
    """Pretends to be GitHub. Returns a function that publishes a version."""
    files = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = files.get(self.path)
            self.send_response(404 if body is None else 200)
            self.end_headers()
            self.wfile.write(body or b"")

        def log_message(self, *args):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    monkeypatch.setenv("CHEDDAR_RELEASES", f"http://127.0.0.1:{server.server_address[1]}")
    monkeypatch.setenv("CHEDDAR_KEPT", "1")
    monkeypatch.setattr(update, "impossible", lambda: None)

    def publish(version, /, content=b"a wheel", **changes):
        file = f"cheddar-{version}-py3-none-any.whl"
        files[f"/download/v{version}/{file}"] = content
        files["/latest/download/update.json"] = json.dumps({"version": version, "file": file, "sha256": hashlib.sha256(b"a wheel").hexdigest(), "notes": "Better.", **changes}).encode()
    yield publish
    server.shutdown()
    server.server_close()


def test_fetches_a_new_version(github, tmp_path):
    stopped, u = [], None
    u = update.Updates(tmp_path, lambda: stopped.append(1))
    with pytest.raises(CheddarError, match="no published version"):
        u.go()
    github(__version__)
    assert "up to date" in u.go() and not stopped
    github("99.10.0")
    assert "99.10.0" in u.go() and stopped and (tmp_path / "update/cheddar-99.10.0-py3-none-any.whl").read_bytes() == b"a wheel"
    assert update.take_job(tmp_path) == {"do": "update", "version": "99.10.0", "file": "cheddar-99.10.0-py3-none-any.whl"}
    assert update.take_job(tmp_path) == {}
    assert update.number("3.10.0") > update.number("3.9.1")


@pytest.mark.parametrize("changes", [{"content": b"something else"}, {"file": "../evil.whl"}, {"file": "other-99.0.0-py3-none-any.whl"}, {"sha256": 5}, {"version": "x"}])
def test_nothing_odd_is_installed(github, tmp_path, changes):
    github("99.0.0", **changes)
    u = update.Updates(tmp_path, lambda: pytest.fail("restarted"))
    with pytest.raises(CheddarError):
        u.go()
    assert not list(tmp_path.rglob("*.whl")) and update.take_job(tmp_path) == {}


def test_without_internet(monkeypatch, tmp_path):
    monkeypatch.setenv("CHEDDAR_RELEASES", "http://127.0.0.1:9")
    u = update.Updates(tmp_path, None)
    assert u.look() is None and "GitHub" in u.problem and not u.found


def test_by_itself_only_at_night_when_nobody_needs_it(github, tmp_path):
    at = lambda hour: datetime(2027, 1, 5, hour, 10).timestamp()
    now, stopped, busy = [at(15)], [], [False]
    u = update.Updates(tmp_path, lambda: stopped.append(1), lambda: busy[0], lambda: now[0])
    github("99.0.0")
    u.tick()
    assert u.found and not stopped
    now[0], busy[0] = at(4), True
    u.tick()
    assert not stopped
    busy[0] = False
    computer.save_settings(tmp_path, {"auto_update": False})
    u.tick()
    assert not stopped
    computer.save_settings(tmp_path, {})
    u.said = {"failed": "99.0.0"}
    u.tick()
    assert not stopped
    u.said = {}
    u.tick()
    assert stopped


def test_what_the_new_version_needs(tmp_path, monkeypatch):
    wheel = tmp_path / "cheddar-9.0.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("cheddar-9.0.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: cheddar\nRequires-Dist: numpy>=2\nRequires-Dist: onnxruntime>=1.33\n"
                         "Requires-Dist: pytest; extra == \"dev\"\n\nRequires-Dist: nothing\n")
    with_build = lambda *names: monkeypatch.setattr(graphics, "installed", lambda: [(n, "1") for n in names])
    with_build("onnxruntime")
    assert update.needs(wheel) == ["numpy>=2", "onnxruntime>=1.33"]
    with_build("onnxruntime-gpu")
    assert update.needs(wheel) == ["numpy>=2", "onnxruntime-gpu[cuda,cudnn]>=1.33"]
    with_build("onnxruntime-directml")
    assert update.needs(wheel) == ["numpy>=2"]


def test_an_install_that_fails_changes_nothing(tmp_path, monkeypatch):
    site, folder, wheel = tmp_path / "site", tmp_path / "data", tmp_path / "cheddar-9.0.0-py3-none-any.whl"
    (site / "cheddar").mkdir(parents=True)
    (site / "cheddar/__init__.py").write_text("old")
    (site / "cheddar-3.0.0.dist-info").mkdir()
    (site / "cheddar-3.0.0.dist-info/METADATA").write_text("Name: cheddar\nVersion: 3.0.0\n")
    folder.mkdir()
    monkeypatch.setattr(update.sysconfig, "get_path", lambda name: str(site))
    monkeypatch.setattr(update, "needs", lambda wheel: [])

    def pip(*words):
        if str(wheel) in words:
            (site / "cheddar/__init__.py").write_text("half")
            (site / "cheddar-9.0.0.dist-info").mkdir()
            return False
        return True
    monkeypatch.setattr(update, "pip", pip)
    with pytest.raises(CheddarError, match="didn't work"):
        update.install(folder, wheel, "9.0.0")
    assert (site / "cheddar/__init__.py").read_text() == "old" and not (site / "cheddar-9.0.0.dist-info").exists()
    assert (site / "cheddar-3.0.0.dist-info/METADATA").exists()


def test_the_keeper_starts_it_again(tmp_path, monkeypatch):
    """The pretend Cheddar counts its starts, and asks for a job the first time."""
    program = ("import pathlib, sys; f = pathlib.Path(sys.argv[1]); n = int(f.read_text() or 0) if f.exists() else 0; f.write_text(str(n + 1)); "
               "sys.exit(75 if n == 0 else 3)")
    popen = subprocess.Popen
    monkeypatch.setattr(keeper.subprocess, "Popen", lambda command, **more: popen([sys.executable, "-c", program, str(tmp_path / "starts")], **more))
    monkeypatch.setattr(keeper.signal, "signal", lambda *_: None)
    monkeypatch.setattr(keeper, "_at_start", lambda folder: None)
    jobs = []
    monkeypatch.setattr(keeper, "_do", lambda folder, job: jobs.append(job))
    update.leave_job(tmp_path, {"do": "gpu", "on": True})
    assert keeper.keep(["--save"], tmp_path, 9) == 3
    assert (tmp_path / "starts").read_text() == "2" and jobs == [{"do": "gpu", "on": True}]


def test_a_second_one_doesnt_start(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(keeper, "_runs_already", lambda port: port == 9000)
    monkeypatch.delenv("CHEDDAR_KEPT", raising=False)
    computer.save_settings(tmp_path, {"port": 9000})
    assert cli.main(["--data", str(tmp_path)]) == 1 and "already running" in capsys.readouterr().err
    monkeypatch.setenv("CHEDDAR_WINDOW", "1")
    assert cli.main(["--data", str(tmp_path)]) == 0 and "Open http://localhost:9000/ to see" in capsys.readouterr().out


def test_news_is_told_once(tmp_path):
    update.tell_later(tmp_path, "I updated myself.", failed="")
    assert update.told(tmp_path) == "I updated myself." and update.told(tmp_path) == "" and update.news(tmp_path)["text"]


def test_words_and_the_page(cheddar, github, tmp_path):
    assert "version " + __version__ in cheddar.handle("what version are you").text
    stopped = []
    cheddar.updates = update.Updates(tmp_path, lambda: stopped.append(1))
    github("99.0.0")
    assert "99.0.0 is out" in cheddar.handle("are you up to date?").text and not stopped
    app = SimpleNamespace(updates=cheddar.updates, card={"name": "RTX"})
    shown = api._update(app)
    assert shown["found"] == {"version": "99.0.0", "notes": "Better."} and shown["auto"] and shown["card"] == "RTX"
    assert "updating to version 99.0.0" in cheddar.handle("update yourself").text and stopped
    assert "updating" in api.WRITES["/api/update"](app, {})["text"]


def test_starting_with_windows(tmp_path):
    line = computer.window_script(r"C:\Users\Σάμ\Programs\Cheddar\Cheddar.exe", tmp_path)
    assert '@start "" "C:\\Users\\Σάμ\\Programs\\Cheddar\\Cheddar.exe" --tray --data "' in line


def test_news_exists_for_this_version():
    sys.path.insert(0, "tools")
    try:
        import release
        assert release.news(__version__)
    finally:
        sys.path.remove("tools")


def test_a_bad_moment(cheddar):
    from cheddar.routines import Routines
    r = Routines(cheddar, None)
    assert not r.busy()
    r.heard()
    assert r.busy()
    r.last_asked = 0
    r.add("reminder", {"kind": "once", "at": time.time() + 60}, [{"say": "Tea."}], "tea")
    assert r.busy()
