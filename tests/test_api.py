import cv2
import numpy as np
import pytest
from test_house import MUG, OTHER, RED, Rooms, paint
from test_server import Client

from cheddar.friends import Friends
from cheddar.server import App


@pytest.fixture
def web(store):
    rooms = Rooms(store, ["bedroom", "kitchen"])
    rooms.assistant.friends = Friends(store, rooms.house)
    app = App(rooms.assistant, port=0, quiet=True)
    app.start()
    client = Client(app)
    client.rooms = rooms
    paint(rooms.watchers["bedroom"], MUG, RED)
    rooms.see("bedroom", ("bottle", 0.7, MUG), ("cup", 0.7, OTHER))
    yield client
    app.stop()


def ok(answer):
    status, reply = answer
    assert status == 200, reply
    return reply


def named(store, name):
    return next(r for r in store.objects() if r["name"] == name)


def test_edit_a_detection(web, store):
    live = ok(web("GET", "/api/live?room=bedroom"))
    bottle = next(b for b in live["boxes"] if b["name"] == "bottle")
    assert web("GET", f"/api/still/{live['still']}")[1][:2] == b"\xff\xd8"
    ok(web.post("/api/correct", {"id": bottle["id"], "name": "Tsiv's lighter", "one": True, "category": "lighters"}))
    memory = ok(web("GET", "/api/memory"))
    thing = next(t for t in memory["things"] if t["name"] == "Tsiv's lighter")
    assert (thing["category"], thing["one"], thing["pictures"], thing["examples"]) == ("lighter", True, 2, 1)
    assert memory["categories"] == ["lighter"]


def test_dismiss_and_undo(web, store):
    ok(web.post("/api/dismiss", {"id": named(store, "cup")["id"]}))
    memory = ok(web("GET", "/api/memory"))
    assert [t["name"] for t in memory["things"]] == ["bottle"] and len(memory["ignored"]) == 1
    ok(web.post("/api/example/remove", {"id": memory["ignored"][0]["id"]}))
    assert ok(web("GET", "/api/memory"))["ignored"] == []


def test_teaching_uses_the_frozen_picture(web, store):
    live = ok(web("GET", "/api/live?room=bedroom"))
    web.rooms.watchers["bedroom"].camera.frame = np.full((720, 1280, 3), 120, np.uint8)  # it has been taken away since
    ok(web.post("/api/teach", {"name": "my mod", "box": list(MUG), "still": live["still"]}))
    red = store.taught()["mod"][0]
    assert red[2] == red.max() > 0.5
    assert web.post("/api/teach", {"name": "x", "box": list(MUG), "still": live["still"], "one": "yes"})[0] == 400
    status, reply = web.post("/api/teach", {"name": "x", "box": list(MUG), "still": "gone"})
    assert status == 409 and "too old" in reply["error"] and "x" not in store.taught()


def test_name_later(web, store):
    batch = ok(web.post("/api/capture", {"note": "vape"}))["batch"]
    shot = ok(web("GET", "/api/memory"))["captures"][0]
    assert (shot["batch"], shot["note"]) == (batch, "vape")
    file = shot["shots"][0]["file"]
    reply = ok(web.post("/api/teach", {"name": "Tsiv's mod", "category": "vape", "file": file, "box": list(MUG)}))
    assert reply["examples"] == 1
    ok(web.post("/api/capture/remove", {"batch": batch}))
    memory = ok(web("GET", "/api/memory"))
    taught = next(t for t in memory["taught"] if t["name"] == "Tsiv's mod")
    assert taught["category"] == "vape" and taught["examples"][0]["picture"] == file
    crop = web("GET", f"/snapshot/{file}?as=crop&box=0.1,0.1,0.2,0.2")[1]
    assert crop[:2] == b"\xff\xd8" and crop != web("GET", f"/snapshot/{file}?as=crop")[1]
    assert web("GET", f"/snapshot/{file}?as=crop&box=junk")[0] == 200
    assert web.post("/api/teach", {"name": "x", "box": list(MUG), "file": "20200101-000000-abcdef.jpg"})[0] == 404


def test_every_picture_of_a_thing(web, store):
    row = named(store, "bottle")
    detail = ok(web("GET", f"/api/thing?id={row['id']}"))
    (picture,) = detail["pictures"]
    sizes = {how: cv2.imdecode(np.frombuffer(web("GET", f"/snapshot/{picture['file']}?as={how}")[1], np.uint8), 1).shape
             for how in ("clean", "marked", "crop")}
    assert sizes["clean"] == sizes["marked"] == (720, 1280, 3) and max(sizes["crop"]) <= 320
    assert detail["history"][0]["what"] == "Turned up"
    ok(web.post("/api/picture/remove", {"file": picture["file"]}))
    assert web("GET", f"/snapshot/{picture['file']}")[0] == 404
    assert ok(web("GET", f"/api/thing?id={row['id']}"))["snapshot"] is None


def test_settings_of_a_name(web, store):
    ok(web.post("/api/describe", {"name": "cup", "category": "Kitchen things", "private": True}))
    assert dict(store.known()["cup"]) == {"name": "cup", "category": "kitchen thing", "one": 0, "private": 1}
    ok(web.post("/api/rename", {"old": "cup", "name": "Fame's cup"}))
    assert named(store, "Fame's cup") and store.known()["Fame's cup"]["private"] == 1
    ok(web.post("/api/remind", {"id": named(store, "Fame's cup")["id"], "on": True}))
    assert named(store, "Fame's cup")["important"]
    ok(web.post("/api/forget", {"id": named(store, "Fame's cup")["id"]}))
    assert [r["name"] for r in store.objects()] == ["bottle"]


def test_correcting_the_spelling_keeps_the_settings(web, store):
    ok(web.post("/api/describe", {"name": "cup", "category": "kitchen thing", "one": True, "private": True}))
    ok(web.post("/api/rename", {"old": "cup", "name": "fathers cup"}))
    assert ok(web.post("/api/rename", {"old": "fathers cup", "name": "dad's cup"}))["name"] == "dad's cup"
    ok(web.post("/api/rename", {"old": "dad's cup", "name": "dad's cup"}))
    assert dict(store.known()["dad's cup"]) == {"name": "dad's cup", "category": "kitchen thing", "one": 1, "private": 1}


def test_one_private_cup_is_not_the_only_cup(web, store):
    web.rooms.say("keep my cup private")
    ok(web.post("/api/describe", {"name": "cup", "private": True}))
    assert store.known()["cup"]["one"] == 0


def test_stashes(web, store):
    ok(web.post("/api/stash/add", {"place": "the bed drawer", "name": "HDMI cables", "quantity": 3}))
    (stash,) = ok(web("GET", "/api/memory"))["stashes"]
    assert (stash["place"], stash["items"][0]["quantity"]) == ("bed drawer", 3)
    ok(web.post("/api/stash/take", {"id": stash["items"][0]["id"], "quantity": 2}))
    assert store.stash_items()[0]["quantity"] == 1


def test_settings_page(web, store):
    state = ok(web("GET", "/api/settings"))
    assert state["guard"] is False and state["friends"]["on"] is False and state["faces"] == [] and not state["faces_ready"]
    ok(web.post("/api/guard", {"on": True}))
    assert ok(web("GET", "/api/settings"))["guard"] is True
    assert web.post("/api/face/learn", {"name": "Maria"})[0] == 400  # nobody said they agreed
    assert "model" in ok(web.post("/api/face/learn", {"name": "Maria", "agreed": True}))["text"]
    status, reply = web.post("/api/friends/invite", {"name": "Tsiv"})
    assert status == 409 and "switched off" in reply["error"]


@pytest.mark.parametrize("path", ["correct", "dismiss", "forget", "merge", "remind", "describe", "rename", "unlearn", "example/remove",
                                  "example/move", "picture/remove", "stash/add", "stash/take", "face/forget", "friends/accept",
                                  "friends/share", "friends/remove", "friends/ask", "teach"])
@pytest.mark.parametrize("body", [{}, {"id": True, "name": 5, "box": "x"}, {"id": 999, "keep": 999, "others": [1]}, "junk"])
def test_bad_requests_get_a_sentence(web, path, body):
    status, reply = web.post(f"/api/{path}", body)
    assert status in (400, 404, 409) and reply["error"][-1] in ".?", reply


def test_push_to_talk(web):
    assert web.post("/api/listen", {})[0] == 409 and ok(web("GET", "/api/state"))["voice"] is None

    class Voice:
        level, last_heard, problem, asked = 0.25, "where is the remote", None, 0

        def listen_now(self, seconds):
            self.asked = seconds
    web.app.local_voice = Voice()
    ok(web.post("/api/listen", {}))
    assert web.app.local_voice.asked == 8
    assert ok(web("GET", "/api/state"))["voice"] == {"level": 0.25, "heard": "where is the remote", "addressed": False}


def test_ghost_mode(web, store):
    live = ok(web("GET", "/api/live"))
    bottle = named(store, "bottle")["id"]
    web.rooms.say("ghost mode on")
    for path, body in (("capture", {}), ("teach", {"name": "x", "box": list(MUG), "still": live["still"]}), ("correct", {"id": bottle, "name": "x"}),
                       ("dismiss", {"id": bottle}), ("merge", {"keep": bottle, "others": [bottle + 1]}), ("face/learn", {"name": "x", "agreed": True})):
        assert web.post(f"/api/{path}", body) == (409, {"error": "Ghost mode is on."}), path
    assert web("GET", "/api/live")[0] == 409 and web("GET", f"/api/still/{live['still']}")[0] == 404
    assert ok(web("GET", "/api/memory"))["things"]  # looking at what is remembered is fine


def test_a_key_for_claude(web, store, monkeypatch, tmp_path):
    import zipfile

    from cheddar import CheddarError, computer
    from cheddar.brain import Brain, saved_key
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    key = "sk-ant-api03-" + "x" * 40 + "WXYZ"
    assert web.post("/api/claude/key", {"key": key})[0] == 409     # typing only, without Claude
    brain = web.rooms.assistant.brain = Brain(store)
    assert ok(web("GET", "/api/settings"))["claude"]["ready"] is False

    def refuse(key, client=None):
        raise CheddarError("Claude doesn't accept that key.")
    monkeypatch.setattr(brain, "use_key", refuse)
    assert web.post("/api/claude/key", {"key": key})[0] != 200 and saved_key(store.folder) == ""
    assert web.post("/api/claude/key", {"key": "two words that are long enough"})[0] == 400
    monkeypatch.setattr(brain, "use_key", lambda key: brain.__dict__.update(key=key, _client=None))
    ok(web.post("/api/claude/key", {"key": f" {key}\n"}))
    assert saved_key(store.folder) == key
    status, page = web("GET", "/api/settings")
    assert page["claude"]["key"] == "WXYZ" and page["claude"]["ready"] and key not in str(page)
    with zipfile.ZipFile(computer.backup(store.folder, tmp_path / "b.zip")) as archive:
        assert "claude-key" not in archive.namelist() and not any(key.encode() in archive.read(n) for n in archive.namelist())
    ok(web.post("/api/claude/key", {"key": ""}))
    assert saved_key(store.folder) == "" and not ok(web("GET", "/api/settings"))["claude"]["ready"]
