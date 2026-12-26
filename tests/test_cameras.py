"""Several cameras in one room, and cameras that come and go."""

import json
import time

import numpy as np
import pytest
from conftest import FakeCamera, FakeDetector, FakeEmbedder
from test_house import BLUE, GREEN, MUG, OTHER, RED, paint

from cheddar import CheddarError
from cheddar.commands import Assistant
from cheddar.house import House
from cheddar.watcher import Watcher

TABLE = ("dining table", 0.9, (0.1, 0.5, 0.95, 0.95))
PERSON = ("person", 0.9, (0.05, 0.05, 0.3, 0.9))


class Cameras:
    """`places`: {camera name: room}"""

    def __init__(self, store, places):
        self.store, self.said, self.now = store, [], time.time() - 300
        self.changes = 0
        made = [self.make("0", room, name) for name, room in places.items()]
        self.house = House(store, made, make=self.make, on_change=self.changed)
        self.assistant = Assistant(store, self.house, room=next(iter(places.values()), "bedroom"))

    def changed(self):
        self.changes += 1

    def make(self, source, room, name):
        w = Watcher(self.store, FakeCamera(), FakeDetector(), FakeEmbedder(), room=room, announce=self.said.append, name=name)
        w.camera.source = source if source != "0" else name
        return w

    def __getitem__(self, name):
        return self.house.camera(name)

    def show(self, camera, *things):
        """`things`: (label, box, colour)"""
        w = self[camera]
        w.camera.frame = np.full((720, 1280, 3), 120, np.uint8)
        for _, box, colour in things:
            paint(w, box, colour)
        w.detector.things = [(label, 0.7, box) for label, box, _ in things]

    def look(self, *cameras, times=4, step=3.0):
        for _ in range(times):
            self.now += step
            for name in cameras or [w.name for w in self.house.watchers]:
                w = self[name]
                w.look(w.camera.frame, careful=True, now=self.now)

    def names(self):
        return sorted(r["name"] for r in self.store.objects())

    def kinds(self):
        return [e["kind"] for e in self.store.events(50)][::-1]


@pytest.fixture
def desk(store):
    return Cameras(store, {"laptop": "bedroom", "phone": "bedroom"})


def test_one_mug_seen_by_two_cameras_is_one_mug(desk, store):
    desk.show("laptop", ("cup", MUG, RED))
    desk.show("phone", ("cup", OTHER, RED))
    desk.look()
    assert desk.names() == ["cup"] and desk.kinds() == ["appeared"]
    assert "from laptop" in store.objects()[0]["place"]  # whose picture is meant


def test_two_mugs_seen_by_two_cameras_are_two(desk):
    desk.show("laptop", ("cup", MUG, RED), ("cup", OTHER, RED))
    desk.show("phone", ("cup", MUG, RED), ("cup", OTHER, RED))
    desk.look()
    assert desk.names() == ["cup", "cup"]


def test_different_things_are_not_joined(desk):
    desk.show("laptop", ("cup", MUG, RED))
    desk.show("phone", ("cup", MUG, BLUE))
    desk.look()
    assert desk.names() == ["cup", "cup"]


def test_cameras_in_different_rooms_do_not_share(store):
    flat = Cameras(store, {"laptop": "bedroom", "phone": "kitchen"})
    for name in ("laptop", "phone"):
        flat.show(name, ("cup", MUG, RED))
    flat.look()
    assert flat.names() == ["cup", "cup"] and {r["room"] for r in store.objects()} == {"bedroom", "kitchen"}


def test_it_is_gone_only_when_no_camera_sees_it(desk, store):
    desk.show("laptop", ("cup", MUG, RED))
    desk.show("phone", ("cup", OTHER, RED))
    desk.look()
    desk.show("laptop")
    desk.look(times=6)
    assert store.objects(visible=True) and "gone" not in desk.kinds()
    assert "from phone" in store.objects()[0]["place"]  # the one that still sees it describes where it is
    desk.show("phone")
    desk.look(times=6)
    assert not store.objects(visible=True) and desk.kinds().count("gone") == 1
    desk.show("laptop", ("cup", OTHER, RED))
    desk.look()
    assert desk.names() == ["cup"]


def test_the_better_description_wins(desk, store):
    desk.show("laptop", ("cup", MUG, RED))
    desk.look("laptop")
    w = desk["phone"]
    desk.show("phone", ("cup", (0.5, 0.45, 0.6, 0.6), RED))
    w.detector.things.append(TABLE)
    desk.look()
    assert "dining table" in next(r for r in store.objects() if r["name"] == "cup")["place"]


def test_a_name_taught_in_one_camera_holds_in_the_other(desk, store):
    desk.show("laptop", ("cup", MUG, RED))
    desk.show("phone", ("cup", OTHER, (30, 60, 225)))
    desk.look()
    assert desk.names() == ["cup"]
    desk.house.correct(store.objects()[0]["id"], "Tsiv's mug")
    desk.look()
    assert desk.names() == ["Tsiv's mug"]
    assert [b[0] for w in desk.house.watchers for b in w.boxes()] == ["Tsiv's mug"] * 2


def test_the_user_can_say_that_two_are_not_one(desk, store):
    desk.show("laptop", ("cup", MUG, RED))
    desk.show("phone", ("cup", OTHER, RED))
    desk.look()
    desk.house.separate(store.objects()[0]["id"], "phone")
    desk.look()
    assert desk.names() == ["cup", "cup"]
    with pytest.raises(CheddarError):
        desk.house.separate(store.objects()[0]["id"], "phone")


def test_the_user_can_say_that_two_are_one(desk, store):
    desk.show("laptop", ("cup", MUG, RED))
    desk.show("phone", ("cup", MUG, BLUE))
    desk.look()
    first, second = store.objects()
    desk.house.merge(first["id"], [second["id"]])
    desk.look()
    assert desk.names() == ["cup"]


def test_forgetting_and_dismissing_hold_for_both(desk, store):
    desk.show("laptop", ("cup", MUG, RED))
    desk.show("phone", ("cup", OTHER, RED))
    desk.look()
    desk.house.dismiss(store.objects()[0]["id"])
    desk.look()
    assert desk.names() == []


def test_people_are_counted_once(desk):
    for name in ("laptop", "phone"):
        desk.show(name)
        desk[name].detector.things = [PERSON]
    desk.look()
    assert desk.assistant.handle("is anyone here").text == "I can see someone in the room."
    desk["laptop"].detector.things = []
    desk.look(times=20)
    assert desk.store.last_presence()["state"] == "arrived"  # the phone still sees them
    desk["phone"].detector.things = []
    desk.look(times=20)
    assert desk.store.last_presence()["state"] == "left"


def test_somebody_one_camera_knows_is_no_stranger_to_the_other(desk):
    room = desk.house.rooms[0]
    a, b = room.cameras
    a.faces_seen, b.faces_seen = (["tsiv"], 1, 100.0), ([""], 1, 99.0)
    assert room.together(100.0) == (["tsiv"], 1)
    b.faces_seen = ["", "tsiv"], 2, 99.0
    assert room.together(100.0) == (["tsiv", ""], 2)
    assert room.together(108.0) == (["tsiv"], 1)  # too long ago


def test_turning_the_camera_is_not_news(store):
    desk = Cameras(store, {"phone": "bedroom"})
    spots = [((0.1 + i * 0.2, 0.2, 0.2 + i * 0.2, 0.35), c) for i, c in enumerate((RED, BLUE, GREEN))]
    desk.show("phone", *(("cup", b, c) for b, c in spots))
    desk["phone"].detector.things.append(TABLE)
    desk.look()
    before = desk.kinds()
    desk.show("phone")
    desk.look(times=5)
    assert desk.kinds() == before and not store.objects(visible=True)
    desk.show("phone", *(("cup", (b[0], b[1] + 0.4, b[2], b[3] + 0.4), c) for b, c in spots))
    desk.look()
    assert desk.kinds() == before and len(store.objects(visible=True)) == 3


def test_adding_moving_renaming_and_removing_cameras(desk, store):
    added = desk.house.add_camera("device:abc", "Kitchen", "Fame's phone")
    assert (added.name, added.room) == ("fame's phone", "kitchen") and desk.changes == 1
    with pytest.raises(CheddarError):
        desk.house.add_camera("device:abc", "kitchen")
    with pytest.raises(CheddarError):
        desk.house.change_camera("phone", "laptop")
    desk.house.change_camera("fame's phone", "phone two", "bedroom")
    assert [w.name for w in desk.house.rooms[0].cameras] == ["laptop", "phone", "phone two"] and len(desk.house.rooms) == 1
    desk.house.remove_camera("phone two")
    desk.house.change_camera("phone", room="hall")
    assert [r.name for r in desk.house.rooms] == ["bedroom", "hall"]
    assert desk.house.add_camera("device:x", "hall").name == "hall"
    assert desk.house.add_camera("device:y", "hall").name == "hall 2"


def test_a_house_without_cameras_still_works(store):
    empty = Cameras(store, {})
    assert "working camera" in empty.assistant.handle("status").text
    assert "camera" in empty.assistant.handle("teach mug").text
    assert empty.house.in_front_of() is None and empty.house.capture() is None


def test_removing_a_camera_keeps_what_another_still_sees(desk, store):
    desk.show("laptop", ("cup", MUG, RED))
    desk.show("phone", ("cup", OTHER, RED))
    desk.look()
    desk.house.start()
    try:
        desk.house.remove_camera("laptop")
        assert store.objects()[0]["visible"]
        desk.house.remove_camera("phone")
        assert not store.objects()[0]["visible"]
    finally:
        desk.house.stop()


def test_teaching_from_every_angle(desk, store):
    desk.show("laptop", ("cup", (0.35, 0.3, 0.65, 0.7), RED), ("bottle", OTHER, BLUE))
    desk.show("phone", ("bottle", MUG, BLUE), ("cup", OTHER, RED))
    said = desk.assistant.handle("teach my mug").text
    assert "2 looks" in said and "Two cameras saw it at once" in said
    assert [tuple(round(v, 2) for v in __import__("json").loads(e["box"])) for e in store.examples("mug")] == [
        (0.35, 0.3, 0.65, 0.7), OTHER]
    desk.show("phone", ("bottle", MUG, BLUE))  # the phone can't see it now, so it must not learn the bottle
    assert "3 looks" in desk.assistant.handle("teach my mug").text


def test_what_i_am_not_sure_about(store):
    desk = Cameras(store, {"laptop": "bedroom"})
    vector = lambda *v: np.array(v, np.float32) / np.linalg.norm(v)
    store.teach("tsiv's mug", vector(1, 0, 0))
    desk.house.refresh()
    desk["laptop"].embedder = lambda crops: np.stack([vector(0.78, (1 - 0.78 ** 2) ** 0.5, 0)] * len(crops))
    desk.show("laptop", ("cup", MUG, RED))
    desk.look()
    (doubt,) = store.doubts()
    assert (doubt["guess"], doubt["other"], doubt["name"]) == ("tsiv's mug", "cup", "cup")
    store.settle_doubt(doubt["object_id"])
    desk.now += 100
    desk.look()
    assert not store.doubts()  # asked once is enough


def test_mixups(store):
    from cheddar.world import Taught
    unit = lambda *v: np.array(v, np.float32) / np.linalg.norm(v)
    taught = Taught({"veev": np.stack([unit(1, 0, 0), unit(1, 0.1, 0)]), "vuse": np.stack([unit(1, 0.2, 0)]),
                     "keys": np.stack([unit(0, 0, 1), unit(0, 0.1, 1), unit(0, 0, 1)])})
    found = {m["name"]: m for m in taught.mixups()}
    assert [n for n, _ in found["veev"]["mixed"]] == ["vuse"] and found["veev"]["missed"]
    assert found["keys"] == {"name": "keys", "looks": 3, "missed": 0, "mixed": []}


# -- through the web page ----------------------------------------------------------------------------


@pytest.fixture
def page(desk):
    from test_server import Client

    from cheddar.server import App
    app = App(desk.assistant, port=0, quiet=True)
    app.start()
    client = Client(app)
    client.desk = desk
    yield client
    app.stop()


def good(answer):
    assert answer[0] == 200, answer[1]
    return answer[1]


def test_devices_join_keep_their_place_and_can_be_removed(page, store):
    from cheddar.camera import Camera, encode_jpeg
    made = page.desk.house.make
    page.desk.house.make = lambda source, room, name: _with_camera(made(source, room, name), Camera(source))
    token, picture = "a" * 32, encode_jpeg(np.full((90, 160, 3), 80, np.uint8))
    assert page.post("/api/frame", picture, X_Device=token)[0] == 409
    assert good(page.post("/api/join", {"token": token, "name": "Tsiv's phone", "room": "Kitchen"})) == {
        "name": "tsiv's phone", "room": "kitchen"}
    assert good(page.post("/api/join", {"token": "b" * 32, "name": "tsiv's phone", "room": "bedroom"}))["name"] == "tsiv's phone 2"
    assert good(page.post("/api/frame", picture, X_Device=token)) == {"ghost": False}
    cameras = good(page("GET", "/api/state"))["cameras"]
    assert [c["name"] for c in cameras] == ["laptop", "phone", "tsiv's phone", "tsiv's phone 2"]
    assert page("GET", "/view?camera=tsiv%27s%20phone")[1][:2] == b"\xff\xd8" and page("GET", "/view?camera=tsiv%27s%20phone%202")[0] == 404
    good(page.post("/api/camera/change", {"camera": "tsiv's phone", "room": "bedroom"}))
    assert good(page.post("/api/join", {"token": token}))["room"] == "bedroom"  # it comes back where it was put
    good(page.post("/api/camera/remove", {"camera": "tsiv's phone"}))
    assert page.post("/api/frame", picture, X_Device=token)[0] == 409
    assert page.post("/api/join", {"token": "short"})[0] == 400


def _with_camera(watcher, camera):
    watcher.camera = camera
    return watcher


def test_teaching_from_all_cameras_on_the_page(page, store):
    desk = page.desk
    desk.show("laptop", ("cup", (0.35, 0.3, 0.65, 0.7), RED), ("bottle", OTHER, BLUE))
    desk.show("phone", ("bottle", MUG, BLUE), ("cup", OTHER, RED))
    first, second = good(page.post("/api/angles", {}))["views"]
    assert (first["camera"], second["camera"], first["sure"], second["sure"]) == ("laptop", "phone", True, True)
    assert second["box"] == list(OTHER)
    answer = good(page.post("/api/teach", {"name": "my mug", "views": [first, second]}))
    assert answer["examples"] == 2 and len(store.examples("mug")) == 2
    # The other way: a box drawn on one picture, looked up in those of the others from the same moment.
    live = good(page("GET", "/api/live?camera=phone"))
    views = good(page.post("/api/angles", {"still": live["still"], "box": list(MUG), "others": [o["still"] for o in live["others"]]}))["views"]
    assert [v["camera"] for v in views] == ["phone", "laptop"] and views[1]["box"] == list(OTHER)
    for bad in ({"name": "x", "views": []}, {"name": "x", "views": [{"still": "no", "box": list(MUG)}]}, {"name": "x", "views": "all"}):
        assert page.post("/api/teach", bad)[0] in (400, 409)


def test_doubts_and_mixups_on_the_page(page, store):
    desk = page.desk
    desk.show("laptop", ("cup", MUG, RED))
    desk.look()
    thing = store.objects()[0]
    store.wonder(thing["id"], "tsiv's mug", "cup")
    (doubt,) = good(page("GET", "/api/doubts"))["doubts"]
    assert (doubt["guess"], doubt["name"], bool(doubt["snapshot"])) == ("tsiv's mug", "cup", True)
    good(page.post("/api/doubt", {"id": doubt["id"], "name": "tsiv's mug"}))
    assert good(page("GET", "/api/doubts"))["doubts"] == [] and desk.names() == ["Tsiv's mug"]
    (name,) = good(page("GET", "/api/mixups"))["names"]
    assert name["name"] == "Tsiv's mug" and name["looks"] == 1 and name["picture"]


def test_choosing_a_microphone(page):
    chosen, kept = [], {}
    page.app.listen_with = lambda name: chosen.append(name) or f"the {name}"
    page.app.remember = kept.update
    assert "the usb" in good(page.post("/api/microphone", {"name": "usb"}))["text"] and kept == {"mic": "usb", "no_voice": None}
    good(page.post("/api/microphone", {"off": True}))
    assert chosen == ["usb", None] and kept["no_voice"] is True


def test_separating_on_the_page(page, store):
    desk = page.desk
    desk.show("laptop", ("cup", MUG, RED))
    desk.show("phone", ("cup", OTHER, RED))
    desk.look()
    box = good(page("GET", "/api/live?camera=phone"))["boxes"][0]
    assert box["cameras"] == 2
    good(page.post("/api/separate", {"id": box["id"], "camera": "phone"}))
    assert desk.names() == ["cup", "cup"]


def test_one_microphone_at_a_time(page):
    quiet = np.zeros(4000, "<i2").tobytes()
    page.app.voice = type("Voice", (), {"push": lambda self, *a: None, "level": 0.0, "last_heard": "", "problem": None})()
    assert good(page.post("/api/audio", quiet, X_Rate="16000", X_Device="one")) == {"say": []}
    assert good(page.post("/api/audio", quiet, X_Rate="16000", X_Device="two"))["taken"]
    page.app.browser_seen -= 10
    assert good(page.post("/api/audio", quiet, X_Rate="16000", X_Device="two")) == {"say": []}


def test_alerts_on_the_page(page, store):
    from test_alerts import ENDPOINT, Phone, b64
    sent, phone = [], Phone("Fame's phone")
    page.app.alerts.post = lambda *a: sent.append(a) or 201
    number = good(page.post("/api/alerts/add", {"name": phone.name, "endpoint": ENDPOINT, "key": b64(phone.public), "secret": b64(phone.secret)}))["id"]
    good(page.post("/api/alerts/test", {"id": number}))
    assert "test" in phone.read(sent[0][1])
    good(page.post("/api/alerts/choose", {"id": number, "guard": False}))
    (row,) = good(page("GET", "/api/settings"))["alerts"]["phones"]
    assert (row["name"], row["guard"], row["left"]) == ("fame's phone", False, True)
    assert page.post("/api/alerts/add", {"name": "x", "endpoint": "https://evil.example/", "key": "a", "secret": "b"})[0] >= 400
    good(page.post("/api/alerts/remove", {"id": number}))
    assert page.post("/api/alerts/test", {"id": number})[0] == 409
    assert json.loads(good(page("GET", "/manifest.json")))["start_url"] == "/"
