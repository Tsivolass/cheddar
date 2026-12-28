"""The pages about records, typing and Rewind, and the picture that both draw on during a call."""

import base64
import json
import re
import time
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from test_api import Client, ok
from test_calls import connected, soon, two  # noqa: F401  (two is a fixture)

from cheddar import CheddarError, calls, more, server
from cheddar.actions import Hands
from cheddar.camera import encode_jpeg
from cheddar.commands import Assistant
from cheddar.house import House
from cheddar.routines import Routines
from cheddar.weather import Weather


@pytest.fixture
def web(store, watcher):
    a = Assistant(store, House(store, [watcher]))
    a.hands, a.routines = Hands(store), Routines(a, Weather(store))
    app = server.App(a, port=0, quiet=True)
    more.add(a, lambda words, quiet=False: None, show=app.show)
    a.papers.read = lambda frame: "PLAISIO\nTotal 89,90 €\n12/05/2026\nWarranty 2 years"
    app.start()
    client = Client(app)
    client.a, client.store, client.app = a, store, app
    yield client
    app.stop()


PHOTO = base64.b64encode(encode_jpeg(np.random.default_rng(0).integers(0, 255, (400, 600, 3), np.uint8))).decode()


def test_the_pages_open(web):
    for page in ("/records", "/rewind", "/records.js", "/rewind.js", "/typing.js"):
        status, body = web("GET", page)
        assert status == 200 and body


def test_no_name_is_used_twice_on_a_page():
    """Scripts of one page share their names, so the second `let busy` stops the whole script."""
    folder = Path(server.__file__).parent / "web"
    for page in folder.glob("*.html"):
        seen = {}
        for script in re.findall(r'<script src="/?([\w.]+)"', page.read_text(encoding="utf-8")):
            for line in re.findall(r"^(?:let|const|(?:async )?function|class) ?\*? ?(.+)", (folder / script).read_text(encoding="utf-8"), re.M):
                first = re.match(r"\w+", line)
                names = [first[0]] if first else re.findall(r"\w+", line.split("}")[0])
                names += re.findall(r", (\w+) =", line) if first and not re.match(r"\w+(?: = .*=>|\()", line) else []
                for name in names:
                    assert seen.setdefault(name, script) == script, f"{page.name}: {name} is in {seen[name]} and {script}"
        assert seen, page.name


def test_every_example_in_the_computer_guide_is_understood(web, monkeypatch):
    """docs/computer.md promises these, so none of them may need Claude."""
    a, reached = web.a, []
    monkeypatch.setattr(a, "_ask_claude", lambda said, voice: pytest.fail(f"not understood: {said}"))
    for name in ("put", "send", "take_back", "instead"):
        monkeypatch.setattr(a.writer, name, lambda *given, name=name, **more: reached.append(name) or (("Typed. Send it?", True) if name == "put" else "Okay."))
    guide = (Path(__file__).parent.parent / "docs" / "computer.md").read_text(encoding="utf-8")
    said = re.findall(r'"([^"]+)"', guide.split("## What you can say")[1].split("## Typing into other programs")[0])
    assert len(said) > 40
    for words in said:
        if words not in ("yes", "no", "no, say I'm on my way"):
            a.pending = None
            answer = a.handle(words)
            assert answer.text and "went wrong" not in answer.text and "don't know that one" not in answer.text, f"{words}: {answer.text}"
    assert reached.count("put") == 5 and "send" in reached


def test_what_claude_never_gets_to_ask(web):
    a = web.a
    for key in ("screen", "week", "rewind"):
        ok(web.post("/api/computer", {key: True}))
    for words in ("how was my week", "how long did i work today", "what was that site i had open yesterday", "rewind to 10 minutes ago", "count my squats"):
        assert a._claude_says(words, None).startswith("I don't understand that."), words
    assert a._claude_says("what have i lent", None) == "Nobody has anything of yours."


def test_papers(web):
    assert ok(web.post("/api/paper", {"photo": PHOTO, "about": "headset"}))["text"].startswith("Got it: ")
    got = ok(web("GET", "/api/records"))["papers"][0]
    assert "headset" in got["title"].lower() and "good until 12 May 2028" in got["facts"]
    assert web("GET", "/snapshot/" + got["picture"] + "?as=clean")[1][:2] == b"\xff\xd8"
    ok(web.post("/api/paper/remove", {"id": got["id"]}))
    assert ok(web("GET", "/api/records"))["papers"] == []
    assert web.post("/api/paper", {"photo": "junk"})[0] == 400
    web.a.handle("ghost mode on")
    assert web.post("/api/paper", {"photo": PHOTO})[0] == 409


def test_notes_and_loans(web):
    ok(web.post("/api/note/add", {"words": "fix the jump", "project": "Dungeon"}))
    web.a.lending.lent("drill", "Fame")
    got = ok(web("GET", "/api/records"))
    assert (got["notes"][0]["words"], got["notes"][0]["project"], got["loans"][0]["thing"]) == ("Fix the jump", "Dungeon", "Drill")
    ok(web.post("/api/note/remove", {"id": got["notes"][0]["id"]}))
    ok(web.post("/api/loan/back", {"id": got["loans"][0]["id"]}))
    got = ok(web("GET", "/api/records"))
    assert got["notes"] == got["loans"] == [] and got["week"] is None


def test_scanning_from_the_phone(web):
    web.a.scans.brain = SimpleNamespace(available=True, contents=lambda frames, place: [{"name": "red pen", "count": 2, "where": ""}])
    number = ok(web.post("/api/scan/start", {"place": "Desk drawer"}))["id"]
    ok(web.post("/api/scan/frame", {"id": number, "photo": PHOTO}))
    got = ok(web.post("/api/scan/finish", {"id": number}))
    assert got == {"place": "desk drawer", "items": [{"name": "red pen", "where": "", "count": 2}]}
    ok(web.post("/api/scan/keep", {"place": "Desk drawer", "items": [{"name": "red pens", "count": 3, "where": ""}]}))
    assert "3 red pens" in web.a.handle("what's in the desk drawer").text
    assert web.post("/api/scan/keep", {"place": "Desk drawer", "items": ["x"]})[0] == 400
    assert web.post("/api/scan/frame", {"id": "nothing", "photo": PHOTO})[0] == 409


def test_programs_and_their_keys(web):
    got = ok(web("GET", "/api/computer"))
    assert got["ready"] and {"discord", "viber", "claude", "slack", "teams"} <= {a["key"] for a in got["apps"]}
    ok(web.post("/api/typing/app", {"name": "Guilded", "jump": "Ctrl+G", "site": "guilded.gg", "sends": True}))
    new = next(a for a in ok(web("GET", "/api/computer"))["apps"] if a["key"] == "guilded")
    assert (new["jump"], new["site"], new["own"], new["known"], new["sends"]) == ("Ctrl+G", "https://guilded.gg", True, False, True)
    for bad in ("Alt+F4", "k", "Ctrl+W", "hello"):
        assert web.post("/api/typing/app", {"name": "Guilded", "jump": bad})[0] == 400
    ok(web.post("/api/typing/reset", {"key": "guilded"}))
    assert "guilded" not in {a["key"] for a in ok(web("GET", "/api/computer"))["apps"]}
    ok(web.post("/api/typing/name", {"who": "fame", "app": "viber", "name": "Φήμη"}))
    assert ok(web("GET", "/api/computer"))["names"] == [{"who": "Fame", "app": "viber", "name": "Φήμη"}]


def test_what_is_kept_track_of(web):
    got = ok(web("GET", "/api/computer"))
    assert not any(got[k] for k in ("screen", "rewind", "week", "posture", "unity")) and got["done"]
    for key in ("screen", "rewind", "week", "unity"):
        ok(web.post("/api/computer", {key: True}))
    ok(web.post("/api/computer", {"dictation": "off"}))
    ok(web.post("/api/screen/skip", {"name": "WhatsApp", "on": True}))
    got = ok(web("GET", "/api/computer"))
    assert all(got[k] for k in ("screen", "rewind", "week", "unity")) and got["dictation"] == "off" and got["skipped"] == ["whatsapp"]
    assert web.post("/api/computer", {"dictation": "enter"})[0] == 400 and web.post("/api/computer", {"screen": "yes"})[0] == 400
    assert ok(web("GET", "/api/records"))["week"][-1]["hours"] == {}
    assert web.post("/api/computer", {"posture": True})[0] == 409      # nobody is in view


def test_rewind_page(web):
    r = web.a.rewind
    assert ok(web("GET", "/api/rewind"))["on"] is False
    r.switch(True)
    r.tick(time.time())
    camera = ok(web("GET", "/api/rewind"))["cameras"][0]
    times = ok(web("GET", f"/api/rewind/frames?id={camera['id']}"))["times"]
    assert web("GET", f"/tape/{camera['id']}/{times[0]}.jpg")[1][:2] == b"\xff\xd8"
    for path in ("/tape/../cheddar.db", "/tape/" + camera["id"] + "/..%2f..%2fcheddar.db", "/tape/"):
        assert web("GET", path)[0] == 404
    web.a.handle("ghost mode on")
    ok(web.post("/api/rewind/erase", {}))
    assert ok(web("GET", "/api/rewind"))["cameras"] == []


def test_a_part_of_another_page_opens(web, monkeypatch):
    from cheddar.pc import Computer
    opened = []
    monkeypatch.setattr(Computer, "_hand_over", staticmethod(opened.append))
    web.app.show("rewind#abc-1")
    web.app.show("call")
    assert opened[0].endswith("/rewind#abc-1") and opened[1].endswith("/#call")


# -- the picture that both draw on ---------------------------------------------------------------------------------------------------


@pytest.fixture
def talking(two):  # noqa: F811
    tsiv, fame = two
    for p in two:
        picture = np.zeros((1080, 1920, 3), np.uint8)
        cv2.putText(picture, p.name, (200, 600), 0, 9, (255, 255, 255), 20)
        p.camera.current = lambda picture=picture: picture
    connected(tsiv, fame, video=True)
    soon(lambda: tsiv.calls.call.can_draw and fame.calls.call.can_draw)
    soon(lambda: tsiv.calls.call.picture and fame.calls.call.picture)
    return two


def test_both_draw_on_one_picture(talking):
    tsiv, fame = talking
    tsiv.calls.freeze(True)
    here, there = tsiv.calls.board(), soon(lambda: fame.calls.board())
    assert here["id"] == there["id"] and here["mine"] and not there["mine"]
    jpeg = fame.calls.still(there["id"])
    assert jpeg == tsiv.calls.still(here["id"]) and cv2.imdecode(np.frombuffer(jpeg, np.uint8), 1).shape == (720, 1280, 3)
    tsiv.calls.draw(here["id"], [[0.1, 0.1], [0.2, 0.25]])
    soon(lambda: fame.calls.board()["strokes"])
    fame.calls.draw(here["id"], [[0.5, 0.5]])
    soon(lambda: len(tsiv.calls.board()["strokes"]) == 2)
    assert fame.calls.board()["strokes"] == [{"mine": False, "points": [[0.1, 0.1], [0.2, 0.25]]}, {"mine": True, "points": [[0.5, 0.5]]}]
    assert [s["mine"] for s in tsiv.calls.board(after=1, wiped=0)["strokes"]] == [False]
    fame.calls.wipe()
    soon(lambda: not tsiv.calls.board()["strokes"])
    assert tsiv.calls.board(after=2, wiped=0)["from"] == 0
    fame.calls.thaw()
    soon(lambda: tsiv.calls.board() is None)


def test_freezing_their_picture_by_voice(talking):
    tsiv, fame = talking
    assert tsiv.calls.handle("freeze the picture", None) == "Now you can both draw on it."
    board = soon(lambda: tsiv.calls.board())
    assert not board["mine"] and soon(lambda: fame.calls.board())["mine"]
    assert tsiv.calls.handle("wipe it", None) == "Wiped."
    assert tsiv.calls.handle("unfreeze", None) == "Back to the live picture."
    assert tsiv.calls.handle("freeze my desk", None) and soon(lambda: tsiv.calls.board())["mine"]


def test_junk_on_the_board(talking):
    tsiv, fame = talking
    tsiv.calls.freeze(True)
    number = soon(lambda: fame.calls.board())["id"]
    for points in (None, [], [[1]], [["a", 1]], [[5, 5]], [[float("nan"), 0.5]], [[True, 0.5]], [[0.1, 0.1]] * 500, "x"):
        with pytest.raises(CheddarError):
            tsiv.calls.draw(number, points)
        tsiv.calls._event(tsiv.calls.call, "stroke", id=number, points=points if points == points else None) if not isinstance(points, list) or len(points) < 60 else None
    with pytest.raises(CheddarError):
        tsiv.calls.draw("00000000", [[0.1, 0.1]])
    tsiv.calls._event(tsiv.calls.call, "stroke", id="other", points=[[0.1, 0.1]])
    tsiv.calls.draw(number, [[0.3, 0.3]])
    soon(lambda: fame.calls.board()["strokes"])
    assert len(fame.calls.board()["strokes"]) == 1 and fame.calls.call.state == "talking"


def test_a_camera_that_is_off_stays_off(talking):
    tsiv, fame = talking
    fame.calls.film(False)
    tsiv.calls._event(tsiv.calls.call, "freeze")
    with pytest.raises(CheddarError):
        fame.calls.freeze(True)
    time.sleep(0.2)
    assert tsiv.calls.board() is None and fame.calls.board() is None


def test_an_older_cheddar_gets_no_board(talking):
    tsiv, _ = talking
    tsiv.calls.call.can_draw = False
    with pytest.raises(CheddarError, match="too old"):
        tsiv.calls.freeze(True)


def test_the_longest_line_fits_in_one_message():
    points = [[0.1234, 0.5678]] * calls.Board.POINTS
    assert len(json.dumps({"event": "stroke", "id": "0" * 8, "points": points}, separators=(",", ":"))) < 2048

