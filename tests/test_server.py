import http.client
import json

import cv2
import numpy as np
import pytest
from conftest import FakeCamera

from cheddar.camera import Camera
from cheddar.commands import Assistant
from cheddar.house import House
from cheddar.server import App


class Client:
    def __init__(self, app):
        self.app = app

    def __call__(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.app.port, timeout=5)
        head = {k.replace("_", "-"): v for k, v in headers.items()}
        c.request(method, path, body, head)
        r = c.getresponse()
        self.headers = r.headers
        data = r.read()
        c.close()
        return r.status, json.loads(data) if r.headers["Content-Type"] == "application/json" else data

    def post(self, path, body, **headers):
        return self("POST", path, json.dumps(body) if isinstance(body, dict) else body, X_Cheddar="1", **headers)


@pytest.fixture
def make_app(store, watcher):
    apps = []

    def make(camera=None, **kw):
        watcher.camera = camera or FakeCamera()
        app = App(Assistant(store, House(store, [watcher])), port=0, quiet=True, **kw)
        app.start()
        apps.append(app)
        return Client(app)
    yield make
    for app in apps:
        app.stop()


def test_pages_and_state(make_app):
    web = make_app()
    for path in ("/", "/app.js", "/style.css", "/recorder.js"):
        status, body = web("GET", path)
        assert status == 200 and len(body) > 100
    status, state = web("GET", "/api/state?after=0")
    assert status == 200 and state["cameras"][0]["status"] == "working" and not state["ghost"]


def test_say(make_app, store):
    web = make_app()
    status, reply = web.post("/api/say", {"text": "add my passport"})
    assert status == 200 and "keep track of your passport" in reply["text"]
    assert [entry["text"][:3] for entry in web("GET", "/api/state?after=0")[1]["lines"]] == ["you", "che"]


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8000", "localhost.evil.example", ""])
def test_other_host_names_are_refused(make_app, host):
    assert make_app()("GET", "/api/state", Host=host)[0] == 403


def test_other_websites_cannot_post(make_app, store):
    web = make_app()
    assert web("POST", "/api/say", '{"text": "forget everything"}', Origin="https://evil.example")[0] == 403
    assert web("OPTIONS", "/api/say")[0] == 501  # so a browser's cross-site preflight fails too


def test_key_needed_when_open_to_the_network(make_app):
    web = make_app(host="0.0.0.0")
    key = web.app.key
    assert key in web.app.url
    assert web("GET", "/api/state")[0] == 403 and web("GET", "/?key=wrong")[0] == 403
    assert web("GET", f"/?key={key}")[0] == 200
    assert "HttpOnly" in web.headers["Set-Cookie"]
    assert web("GET", "/api/state", Cookie=f"key={key}")[0] == 200


def test_the_other_name_needs_the_key_but_this_computer_does_not(make_app):
    web = make_app(also="mypc.tail1234.ts.net")
    key = web.app.key
    assert "key" not in web.app.url and web.app.other_url == f"https://mypc.tail1234.ts.net/?key={key}"
    assert web("GET", "/api/state")[0] == 200
    there = {"Host": "mypc.tail1234.ts.net", "X-Forwarded-For": "100.64.0.9"}
    assert web("GET", "/api/state", **there)[0] == 403
    assert web("GET", "/api/state", Cookie=f"key={key}", **there)[0] == 200
    # Somebody elsewhere who pretends to be at this computer
    assert web("GET", "/api/state", Host="localhost", X_Forwarded_For="100.64.0.9")[0] == 403
    assert web("GET", "/api/state", Host="evil.example", Cookie=f"key={key}")[0] == 403


def test_bad_requests_are_sentences(make_app):
    web = make_app()
    for path, body in (("/api/say", "nonsense"), ("/api/say", {"text": 5}), ("/api/say", {}), ("/api/teach", {"name": "x"}),
                       ("/api/teach", {"name": "x", "box": [0, 0, 2, 2]}), ("/api/teach", {"name": "x", "box": ["a", 0, 1, 1]})):
        status, reply = web.post(path, body)
        assert status == 400 and reply["error"].endswith("."), (path, body)
    assert web.post("/api/say", "x" * 70000)[0] == 413
    assert web.post("/api/say", "x" * 6_000_000)[0] == 413  # more than fits in the network's buffers: it has to be read, not cut off
    assert web.post("/api/audio", b"123", X_Rate="16000")[0] == 400
    assert web.post("/nope", {})[0] == 404 and web("GET", "/nope")[0] == 404


def test_snapshots(make_app, store):
    web = make_app()
    name = store.save_snapshot(b"\xff\xd8picture")
    assert web("GET", f"/snapshot/{name}") == (200, b"\xff\xd8picture")
    for bad in ("../cheddar.db", "..%2fcheddar.db", "%2e%2e/cheddar.db", ""):
        assert web("GET", f"/snapshot/{bad}")[0] == 404


def first_frame(web):
    c = http.client.HTTPConnection("127.0.0.1", web.app.port, timeout=5)
    c.request("GET", "/stream")
    r = c.getresponse()
    assert r.readline() == b"--frame\r\n"
    r.readline()
    length = int(r.readline().split(b":")[1])
    r.readline()
    jpeg = r.read(length)
    c.close()
    return cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)


def test_stream_is_live_then_black_in_ghost_mode(make_app):
    web = make_app()
    assert abs(first_frame(web).mean() - 120) < 3
    web.post("/api/say", {"text": "ghost mode on"})
    assert first_frame(web).mean() < 3


def test_browser_camera(make_app, watcher):
    web = make_app(camera=Camera("device:my-phone"))
    post, web.post = web.post, lambda path, body: post(path, body, X_Device="my-phone")
    jpeg = cv2.imencode(".jpg", np.full((480, 640, 3), 90, np.uint8))[1].tobytes()
    assert web.post("/api/frame", jpeg) == (200, {"ghost": False})
    assert watcher.current().shape == (480, 640, 3)
    assert web.post("/api/frame", b"not a picture")[0] == 400
    web.post("/api/say", {"text": "ghost mode on"})
    assert web.post("/api/frame", jpeg) == (200, {"ghost": True})
    assert watcher.current() is None


def test_browser_frames_refused_when_another_camera_is_in_use(make_app):
    assert make_app().post("/api/frame", b"\xff\xd8")[0] == 409
    assert make_app(camera=Camera("device:my-phone")).post("/api/frame", b"\xff\xd8", X_Device="other")[0] == 409


def test_teach_by_drawing(make_app, store):
    status, reply = make_app().post("/api/teach", {"name": "Blue Mug", "box": [0.4, 0.4, 0.6, 0.6]})
    assert status == 200 and "blue mug" in reply["text"] and store.snapshot_path(reply["snapshot"])
    assert list(store.taught()) == ["blue mug"]


@pytest.mark.parametrize("header", ["X-Real-IP", "Via", "X-Forwarded-Proto", "CF-Connecting-IP"])
def test_whatever_came_through_a_proxy_is_not_from_this_computer(make_app, header):
    assert make_app()("GET", "/api/state", **{header: "1.2.3.4"})[0] == 403


def test_a_strange_cookie_from_another_program_does_no_harm(make_app):
    web = make_app(also="mypc.tail1234.ts.net")
    assert web("GET", "/api/state", Host="mypc.tail1234.ts.net", Cookie=f'a={{"b": [1, 2]}}; key={web.app.key}; c:d=e')[0] == 200


def test_strange_requests_get_a_sentence(make_app, store):
    web = make_app()
    for path in ("/api/state?after=%C2%B2", "/api/thing?id=%C2%B2", "/api/thing?id=" + "9" * 30):
        status, reply = web("GET", path)
        assert status in (200, 400), path
    assert web("GET", "/api/state", Host="[bad")[0] == 403
    assert web.post("/api/say", "[" * 50000)[0] == 400
    assert web.post("/api/forget", {"id": 10 ** 30})[0] == 400
    for path in ("/api/rename", "/api/example/move", "/api/teach"):
        assert web.post(path, {"old": "x", "id": 1, "name": "?!", "box": [0.1, 0.1, 0.2, 0.2]})[0] in (400, 404), path
    assert "" not in store.known()


def test_a_full_disk_is_a_sentence(make_app, store, monkeypatch):
    def full(*args, **kw):
        raise OSError(28, "No space left on device")
    web = make_app()
    monkeypatch.setattr(store, "describe", full)
    status, reply = web.post("/api/describe", {"name": "mug", "category": "cup"})
    assert status == 500 and "disk is full" in reply["error"]
