"""Looking for a lost thing, furniture in a photo of a room, and seeming to be home while away."""

import base64
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from test_actions import FakeComputer
from test_api import ok
from test_records import web  # noqa: F401  (a fixture)

from cheddar import CheddarError, furnish, hunt, lights, pretend, rooms, tools
from cheddar.actions import Hands
from cheddar.camera import encode_jpeg
from cheddar.commands import Assistant, Voice
from cheddar.house import House
from cheddar.lights import Lamp
from cheddar.store import GhostModeError, Store


def kit(said=None, noted=None, alerted=None, quiet=False):
    said, noted, alerted = (x if x is not None else [] for x in (said, noted, alerted))
    return tools.Kit(lambda words, quiet=False: said.append((words, quiet)), lambda words, page="": alerted.append(words), lambda: None, None, noted.append, lambda: quiet, lambda: False)


def assistant(store, house=None):
    a = Assistant(store, house)
    a.shown, a.show = [], lambda page: a.shown.append(page)
    a.said = []
    rooms.add(a, kit(a.said))
    return a


def seen(store, name, place, at, room="bedroom"):
    return store.save_sighting(None, name, name, place, (0.4, 0.4, 0.5, 0.5), at=at, room=room)


# -- a lost thing -----------------------------------------------------------------------------------------------------------------------


def evidence(*rows):
    return [{"place": place, "points": points, "why": why} for place, points, why in rows]


def test_the_order_of_places():
    ranked = hunt.rank("keys", evidence(("on the desk", 0.5, "a"), ("on the sofa", 0.45, "b"), ("in your bag", 0.2, "c"), ("on the sofa", 0.2, "d")))
    assert [p["place"] for p in ranked] == ["on the sofa", "on the desk", "in your bag"]
    assert ranked[0]["why"] == "b" and ranked[0]["also"] == ["d"]


def test_guesses_go_by_the_last_word():
    assert hunt.kinds("car keys") == hunt.GUESSES["key"] and hunt.kinds("Tsiv's wallet") == hunt.GUESSES["wallet"]
    assert hunt.kinds("monkey wrench") == () and hunt.kinds("κλειδιά") == ()


def test_made_up_histories(store):
    """Last seen on the desk yesterday, but it has turned up on the sofa far more often, and they found it in the car twice."""
    a, now = assistant(store), time.time()
    number = seen(store, "keys", "on the desk", now - 86400)
    for days in (9, 8, 7, 6, 5):
        store.log(number, "keys", "moved", "on the sofa", at=now - days * 86400, room="bedroom")
    row = store.find_object("keys")[0]

    def order(found_before):
        return [p["place"] for p in hunt.rank("keys", hunt.evidence(a, "keys", row, now, found_before))]
    assert order([])[:2] == ["on the desk", "on the sofa"]
    assert order([("in the car", "", now - 3 * 86400), ("in the car", "", now - 20 * 86400)])[0] == "in the car"
    store.save_sighting(number, "keys", "keys", "on the desk", (0.4, 0.4, 0.5, 0.5), at=now - 30 * 86400, room="bedroom")     # seen there long ago
    row = store.find_object("keys")[0]
    assert order([])[0] == "on the sofa"
    assert order([])[-3:] == list(hunt.GUESSES["key"])


def test_what_was_carried_away(store):
    a, now = assistant(store), time.time()
    number = seen(store, "keys", "on the desk", now - 3600)
    store.log(number, "keys", "gone", "on the desk", at=now - 1800, room="bedroom", who="maria")
    store.mark_gone(number)
    a.rewind = SimpleNamespace(on=True, moment=lambda event: ("cam", now - 1800), times=lambda folder, start, end: [1])
    places = hunt.rank("keys", hunt.evidence(a, "keys", store.find_object("keys")[0], now, []))
    carried = next(p for p in places if p["place"] == "with Maria")
    assert carried["say"] == "I'd ask Maria first" and "was next to them" in carried["why"] and carried["link"].startswith("rewind#")
    assert carried["points"] > next(p for p in places if p["place"] == "on the desk")["points"]


def test_the_whole_search_by_voice(store):
    a, now = assistant(store), time.time()
    number = seen(store, "keys", "on the sofa", now - 86400)
    for days in (4, 3, 2):
        store.log(number, "keys", "moved", "on the desk", at=now - days * 86400, room="bedroom")
    store.mark_gone(number)
    first = a.handle("help me find my keys").text
    assert first.startswith("I'd look on the sofa first: they were there yesterday at ") or first.startswith("I'd look on the sofa first: they were there "), first
    assert a.handle("not there").text == "Then try on the desk: they have turned up there 3 times."
    assert a.handle("no, they're not there either").text.startswith("Then try in your jacket pocket: that's only a guess, keys often end up there.")
    assert a.handle("found them in the car").text == "Good. I'll remember that."
    assert a.tools.hunt.current() is None and a.handle("not there").text != "Good."
    again = a.handle("i lost my keys").text
    assert again == "I'd look in the car first: you found them there before.", again


def test_running_out_of_places(store):
    a = assistant(store)
    a.brain = None
    assert a.handle("i lost my umbrella").text == "I'm out of ideas for your umbrella."
    a.handle("i lost my wallet")
    for _ in range(2):
        assert a.handle("not there").text.startswith("Then try ")
    assert a.handle("not there").text == "I'm out of ideas for your wallet."


@pytest.mark.parametrize("said", ["i lost my job", "i lost the game", "i lost my temper", "i've lost my way", "i lost my grandma", "i lost my phone number", "i lost my file",
                                  "i lost weight", "help me find a good film", "help me find the cheapest flight", "i found it hard to sleep", "not there", "found them",
                                  "found them in the car", "ask claude to look", "stop looking", "where are my keys", "find my keys"])
def test_what_is_no_search(store, said):
    a = assistant(store)
    a.handle(said)
    assert a.tools.hunt.current() is None and not a.tools.hunt.found.rows()


def test_found_is_about_the_right_thing(store):
    a = assistant(store)
    a.handle("i lost my keys")
    a.handle("i found my wallet in the car")
    assert a.tools.hunt.current() and not a.tools.hunt.found.rows()
    a.handle("I found my keys in the Πόρτα")
    assert a.tools.hunt.current() is None and a.tools.hunt.found.rows()[0]["place"] == "in the Πόρτα"


def test_found_at_last_is_not_a_place(store):
    a = assistant(store)
    a.handle("i lost my keys")
    assert a.handle("found them in the end").text == "Good." and not a.tools.hunt.found.rows()


def test_a_stranger_may_not_change_what_is_remembered(store):
    a = assistant(store)
    store.enroll("tsiv", "bypass", [1.0, 0.0])
    a.handle("i lost my keys")
    reply = a.handle("found them in the car", Voice(object()))
    assert "won't change anything" in reply.text and a.tools.hunt.current()
    a.brain = SimpleNamespace(available=True)
    assert "only send pictures" in a.handle("ask claude to look", Voice(object())).text


def test_ghost_mode_and_forgetting(store):
    a = assistant(store)
    a.handle("i lost my keys")
    store.ghost = True
    assert "Ghost mode" in a.handle("help me find my wallet").text
    a.tools.hunt.tick()
    with pytest.raises(GhostModeError):
        a.tools.hunt.begin("wallet")
    store.ghost = False
    store.forget_everything()
    assert a.tools.hunt.current() is None


def test_a_restart_keeps_the_search(tmp_path):
    first = Store(tmp_path / "d")
    assistant(first).handle("i lost my keys")
    first.close()
    again = Store(tmp_path / "d")
    a = assistant(again)
    assert a.tools.hunt.current()["name"] == "keys" and a.handle("not there").text.startswith("Then try ")
    again.close()


def test_every_camera_looks_first(store, watcher):
    a = assistant(store, House(store, [watcher]))
    watcher.detector.things = [("keys", 0.9, (0.4, 0.4, 0.5, 0.5))]
    watcher.camera.start()
    reply = a.handle("help me find my keys")
    assert reply.text.startswith("Your keys are ") and reply.snapshot and a.tools.hunt.current()["seen"], reply.text
    assert a.handle("not there").text.startswith("I'd look in your jacket pocket first"), "it may have taken something else for them"


def test_it_says_when_a_camera_sees_it(store):
    a = assistant(store)
    a.handle("i lost my keys")
    a.tools.hunt.tick()
    seen(store, "keys", "on the bed", time.time())
    a.tools.hunt.tick()
    a.tools.hunt.tick()
    assert [w for w, _ in a.said] == ["I can see your keys now, on the bed."] and not a.tools.hunt.found.rows(), "not found until they say so"
    assert a.handle("found them").text == "Good. I'll remember that." and a.tools.hunt.found.rows()[0]["place"] == "on the bed"


def test_the_threads_end(store):
    a = assistant(store)
    for part in (a.tools.hunt, a.tools.pretend):
        part.start()
        part.stop()
        assert not part.thread.is_alive()


def claude(answer, asked):
    return SimpleNamespace(available=True, _see=lambda frames, request, schema: asked.append((frames, request)) or answer)


def test_claude_looks_once_with_faces_hidden(store, watcher):
    house = House(store, [watcher])
    house.faces = lambda frame, people: [SimpleNamespace(box=(0.1, 0.1, 0.5, 0.5))]
    watcher.camera.frame = np.random.default_rng(1).integers(0, 255, (720, 1280, 3), np.uint8)
    a, asked = assistant(store, house), []
    a.brain = claude({"found": True, "sure": False, "picture": 1, "where": "behind the mug."}, asked)
    a.handle("i lost my keys")
    reply = a.handle("ask claude to look")
    assert reply.text == "Claude thinks your keys are behind the mug." and reply.snapshot
    frames, request = asked[0]
    assert len(frames) == 1 and float(frames[0][150:300, 200:550].std()) < float(watcher.camera.frame[150:300, 200:550].std()) / 2 and "keys" in request
    assert a.handle("ask claude to look").text == "Claude already looked for this one." and len(asked) == 1
    assert a.tools.hunt.current()["places"][0]["place"] == "behind the mug"


def test_without_a_key(store):
    a = assistant(store)
    a.brain = None
    a.handle("i lost my keys")
    assert "I need Claude" in a.handle("ask claude to look").text


def test_the_page_of_a_search(web):  # noqa: F811
    rooms.add(web.a, kit())
    seen(web.store, "keys", "on the sofa", time.time() - 9000)
    web.store.mark_gone(web.store.find_object("keys")[0]["id"])
    assert "on the sofa" in ok(web.post("/api/hunt", {"name": "my keys"}))["text"]
    got = ok(web("GET", "/api/hunt"))
    assert got["search"]["places"][0]["place"] == "on the sofa" and got["search"]["places"][0]["why"]
    assert "Then" in ok(web.post("/api/hunt/not", {"id": 0}))["text"]
    assert web.post("/api/hunt/not", {"id": 99})[0] == 404 and web.post("/api/hunt/not", {"id": "x"})[0] == 400 and web.post("/api/hunt", {})[0] == 400
    assert ok(web.post("/api/hunt/found", {"place": "in the car"}))["text"] == "Good. I'll remember that."
    assert web.post("/api/hunt/found", {})[0] == 409 and web.post("/api/hunt/claude", {})[0] == 409
    web.store.ghost = True
    assert web.post("/api/hunt", {"name": "keys"})[0] == 409


# -- furniture ------------------------------------------------------------------------------------------------------------------------------


SIZE = (1600, 1200)


def camera(pitch, tall=1500, lens=furnish.measure.ORDINARY):
    """A camera `tall` mm above the floor that looks down by `pitch` degrees. Returns what takes mm to pixels: x right, y down from the camera, z forward."""
    turn = np.radians(pitch)
    turned = np.array([[1, 0, 0], [0, np.cos(turn), -np.sin(turn)], [0, np.sin(turn), np.cos(turn)]])
    k = np.array([[lens * SIZE[0], 0, SIZE[0] / 2], [0, lens * SIZE[0], SIZE[1] / 2], [0, 0, 1.0]])

    def seen_at(points):
        p = np.atleast_2d(np.array(points, np.float64)) @ turned.T @ k.T
        return p[:, :2] / p[:, 2:]
    return seen_at


def sheet_on_the_floor(seen_at, z):
    return seen_at([[-148, 1500, z + 105], [148, 1500, z + 105], [148, 1500, z - 105], [-148, 1500, z - 105]])


def worst_error(floor, seen_at, spots=((0, 2500), (-700, 3500), (800, 3000))):
    """How far off, in parts, a 2 m wide and 80 cm high piece comes out at these places."""
    worst = 0.0
    for x, z in spots:
        front, _ = furnish.place(floor, seen_at([[x, 1500, z]])[0], 2000, 800, 900)
        truth = seen_at([[x - 1000, 700, z], [x + 1000, 700, z], [x + 1000, 1500, z], [x - 1000, 1500, z]])
        for a, b in ((0, 1), (0, 3)):
            worst = max(worst, abs(np.linalg.norm(front[a] - front[b]) / np.linalg.norm(truth[a] - truth[b]) - 1))
    return worst


@pytest.mark.parametrize("pitch", [20, 35])
def test_sizes_from_a_sheet_on_the_floor(pitch):
    seen_at, noise = camera(pitch), np.random.default_rng(pitch)
    for z in (1800, 2500):
        corners = sheet_on_the_floor(seen_at, z) + noise.normal(0, 0.7, (4, 2))       # dots are never put exactly
        assert worst_error(furnish.sheet_on_floor(corners, SIZE), seen_at) < 0.05


def test_sizes_from_things_on_the_wall():
    seen_at = camera(20)
    door = seen_at([[-450, -550, 4000], [450, -550, 4000], [450, 1500, 4000], [-450, 1500, 4000]])
    assert worst_error(furnish.upright(door, SIZE, door=2050), seen_at) < 0.02
    paper = seen_at([[-105, 200, 4000], [105, 200, 4000], [105, 497, 4000], [-105, 497, 4000]])
    assert worst_error(furnish.upright(paper, SIZE, seen_at([[0, 1500, 4000]])[0]), seen_at) < 0.02
    level = camera(0)
    floor = furnish.door_straight(level([[0, -550, 4000]])[0], level([[0, 1500, 4000]])[0], SIZE)
    assert worst_error(floor, level) < 0.01 and abs(floor["height"] - 1500) < 10
    with pytest.raises(CheddarError):
        furnish.door_straight((800, 900), (800, 200), SIZE)      # upside down


def test_further_back_is_smaller_and_the_picture_has_the_real_size():
    seen_at = camera(25)
    floor = furnish.sheet_on_floor(sheet_on_the_floor(seen_at, 2000), SIZE)
    room = np.full((SIZE[1], SIZE[0], 3), 160, np.uint8)
    red = np.zeros((200, 500, 4), np.uint8)
    red[...] = (0, 0, 230, 255)
    widths = []
    for z in (2500, 3500):
        picture = furnish.compose(room, floor, [(red, tuple(seen_at([[0, 1500, z]])[0]), 2000, 800, 900)])
        columns = np.nonzero(((picture[..., 2].astype(int) - picture[..., 1]) > 80).any(axis=0))[0]
        truth = seen_at([[-1000, 700, z], [1000, 700, z]])      # the top is nearer to a camera that looks down
        widths.append(np.ptp(columns))
        assert abs(np.ptp(columns) / (truth[1, 0] - truth[0, 0]) - 1) < 0.05
        assert picture[int(seen_at([[0, 1500, z + 300]])[0, 1]) + 2, 20].sum() == 480, "the room beside it is as it was"
    assert widths[1] < widths[0]
    with pytest.raises(CheddarError):
        furnish.place(floor, (800, 0), 2000, 800, 900)


def test_does_it_fit():
    assert furnish.fit_words(2000, 1600, "sofa") == "It fits: the space is about 200 cm and the sofa 160 cm wide."
    assert furnish.fit_words(1500, 1900, "sofa").startswith("It doesn't fit")
    assert "tape" in furnish.fit_words(1620, 1600, "sofa")


def product(background=(255, 255, 255)):
    picture = np.full((400, 600, 3), background, np.uint8)
    cv2.rectangle(picture, (100, 150), (500, 300), (40, 70, 130), -1)
    for x in (110, 470):
        cv2.rectangle(picture, (x, 300), (x + 20, 350), (20, 30, 50), -1)
    return picture


def test_cut_out_of_a_plain_background():
    cutout = furnish.cut_out(product())
    assert cutout.shape[2] == 4 and abs(cutout.shape[1] - 401) <= 2 and abs(cutout.shape[0] - 201) <= 2
    assert cutout[50, 200, 3] == 255 and cutout[-10, 200, 3] == 0, "between the legs is nothing"


def test_cut_out_with_a_box():
    busy = np.random.default_rng(3).integers(100, 200, (400, 600, 3), np.uint8)
    busy[120:300, 150:450] = (30, 40, 200)
    with pytest.raises(CheddarError, match="box"):
        furnish.cut_out(busy)
    cutout = furnish.cut_out(busy, (0.2, 0.2, 0.8, 0.85))
    assert abs(cutout.shape[1] - 300) < 12 and abs(cutout.shape[0] - 180) < 12


def test_sizes_on_a_shop_page():
    assert furnish.sizes_in("Sofa Width: 180 cm, Depth: 90cm Height 85 cm") == {"w": 1800, "d": 900, "h": 850}
    assert furnish.sizes_in("Τραπέζι Πλάτος 120 εκ Ύψος 75 εκ") == {"w": 1200, "h": 750}
    assert furnish.sizes_in("Διαστάσεις 200 x 90 x 80 cm") == {"w": 2000, "d": 900, "h": 800}
    assert furnish.sizes_in("2 x 3 x 4 for 3") == {}


class Answer:
    def __init__(self, body):
        self.body = body

    def read(self, most):
        return self.body[:most]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


def test_the_picture_of_a_shop():
    png = cv2.imencode(".png", product())[1].tobytes()
    page = b'<html><head><meta property="og:image" content="/s.png"><meta property="og:title" content="Sofa"></head><body>Width: 180 cm</body></html>'
    asked = []

    def opened(request, timeout):
        asked.append(request.full_url)
        return Answer(png if request.full_url.endswith(".png") else page)
    picture, sizes, title = furnish.from_shop("shop.example.com/sofa", opened)
    assert picture.shape[:2] == (400, 600) and sizes == {"w": 1800} and title == "Sofa" and asked[1] == "https://shop.example.com/s.png"
    for bad in ("http://192.168.1.1/x", "http://printer.local/x", "file:///etc/passwd"):
        with pytest.raises(CheddarError):
            furnish.from_shop(bad, opened)

    def blocked(request, timeout):
        raise OSError("403")
    with pytest.raises(CheddarError, match="upload it"):
        furnish.from_shop("shop.example.com/sofa", blocked)


@pytest.mark.parametrize("said", ["show this sofa in my room", "will this table look good there", "would that armchair look nice in my living room", "how would this desk look in my bedroom"])
def test_asking_for_the_preview(store, said):
    a = assistant(store)
    assert a.handle(said).text.startswith("It's on my Tools page") and a.shown == ["tools#furnish"]


@pytest.mark.parametrize("said", ["show me the sofa", "will the table fit there", "show the table in my notes", "how does this look", "will this work in my room"])
def test_what_does_not_open_the_preview(store, said):
    a = assistant(store)
    a.handle(said)
    assert "tools#furnish" not in a.shown


def b64(data):
    return base64.b64encode(data).decode()


def test_furnishing_on_the_page(web):  # noqa: F811
    rooms.add(web.a, kit())
    seen_at = camera(25)
    room = np.full((SIZE[1], SIZE[0], 3), 150, np.uint8)
    photo, sofa = b64(encode_jpeg(room, 95)), b64(cv2.imencode(".png", product())[1].tobytes())
    assert web.post("/api/furnish/room", {"photo": photo})[0] == 409, "no way to hide faces, so nothing is kept"
    web.a.house.faces = lambda frame, people: [SimpleNamespace(box=(0.0, 0.0, 0.1, 0.1))]
    assert web.post("/api/furnish/measure", {"how": "floor", "points": [[0, 0]] * 4})[0] == 409
    ok(web.post("/api/furnish/room", {"photo": photo}))
    ok(web.post("/api/furnish/piece", {"file": sofa, "name": "καναπές", "w": 180, "h": 85, "d": 90}))
    corners = (sheet_on_the_floor(seen_at, 2000) / SIZE).tolist()
    assert ok(web.post("/api/furnish/measure", {"how": "floor", "points": corners, "sheet": "a4"}))["warning"] == ""
    got = ok(web("GET", "/api/furnish"))
    piece = got["pieces"][0]
    assert got["measured"] and piece["name"] == "καναπές" and piece["w"] == 180
    status, jpeg = web("GET", "/furnish.jpg")
    before = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    assert status == 200 and (before != 150).any(axis=2).sum() > 10000
    x, y = seen_at([[-500, 1500, 3000]])[0] / SIZE
    ok(web.post("/api/furnish/move", {"id": piece["id"], "x": float(x), "y": float(y)}))
    assert web("GET", "/furnish.jpg")[1] != jpeg and ok(web("GET", "/api/furnish"))["version"] != got["version"]
    assert web.post("/api/furnish/move", {"id": piece["id"], "x": 0.5, "y": 0.0})[0] == 409
    space = (seen_at([[-1200, 1500, 2500], [1200, 1500, 2500]]) / SIZE).tolist()
    assert ok(web.post("/api/furnish/fit", {"points": space, "id": piece["id"]}))["text"].startswith("It fits: the space is about 24")
    for bad in ({"how": "floor", "points": [[0, 0]] * 4}, {"how": "floor", "points": corners[:2]}, {"how": "nose", "points": corners}, {"how": "floor", "points": [["a", 0]] * 4}):
        assert web.post("/api/furnish/measure", bad)[0] in (400, 409), bad
    for bad in ({"file": b64(b"nothing"), "w": 1, "h": 1, "d": 1}, {"file": sofa, "w": -1, "h": 1, "d": 1}, {"file": sofa, "w": 100, "h": 100, "d": 100, "box": [1]}):
        assert web.post("/api/furnish/piece", bad)[0] == 400, bad
    assert web.post("/api/furnish/look", {"link": "http://10.0.0.1/"})[0] == 409
    again = furnish.Furnish(web.store)
    assert again.room()["floor"] and again.pieces.rows()[0]["spot"], "kept over a restart"
    ok(web.post("/api/furnish/remove", {"id": piece["id"]}))
    web.store.ghost = True
    assert web.post("/api/furnish/room", {"photo": photo})[0] == 409
    web.store.ghost = False
    ok(web.post("/api/furnish/clear", {}))
    assert ok(web("GET", "/api/furnish"))["room"] == 0 and web("GET", "/furnish.jpg")[0] != 200


# -- while away ----------------------------------------------------------------------------------------------------------------------------


def minutes(hours, extra=0):
    return hours * 60 + extra


def test_when_the_sun_goes_down():
    athens = (37.98, 23.73)
    for day, hour, minute in ((date(2026, 6, 21), 17, 51), (date(2026, 12, 21), 15, 9), (date(2026, 3, 20), 16, 34)):
        down = pretend.sunset(day, *athens).astimezone(timezone.utc)
        assert abs((down.hour * 60 + down.minute) - (hour * 60 + minute)) <= 4, (day, down)


def history(lamps_at, days=14, last=date(2026, 6, 1)):
    """Evenings noted every ten minutes from 17:00 to 01:00. `lamps_at(day, minute)`: what is on."""
    return {(last - timedelta(days=n)).isoformat(): {str(m): lamps_at(last - timedelta(days=n), m) for m in range(minutes(17), minutes(25), 10)} for n in range(1, days + 1)}


def test_a_normal_evening_is_replayed():
    noted = history(lambda day, m: (["Desk"] if minutes(19) <= m < minutes(23) else []) + (["Hall"] if minutes(21) <= m < minutes(22) else [])
                    + (["Attic"] if m == minutes(20) and day.day % 7 == 0 else []))
    plans = []
    for n in range(10):
        plan = pretend.evening(date(2026, 6, 1) + timedelta(days=n), ["Desk", "Hall", "Attic"], noted, minutes(19, 30))
        assert [p[0] for p in plan] == ["Desk", "Hall"], "the attic is usually off"
        for name, start, end in plan:
            low, high = (minutes(19), minutes(23)) if name == "Desk" else (minutes(21), minutes(22))
            assert low <= start < end <= high, (name, start, end)
        plans.append(tuple(plan))
    assert len(set(plans)) == len(plans), "no two days the same"


def test_weekends_are_their_own():
    noted = history(lambda day, m: ["Desk"] if (m >= minutes(22) if day.weekday() in (4, 5) else m < minutes(20)) else [], days=28)
    friday, monday = date(2026, 6, 5), date(2026, 6, 8)
    assert all(start >= minutes(22) for _, start, _ in pretend.evening(friday, ["Desk"], noted, minutes(18)))
    assert all(end <= minutes(20) for _, _, end in pretend.evening(monday, ["Desk"], noted, minutes(18)))


def test_a_plain_evening_without_history():
    for n in range(20):
        plan = pretend.evening(date(2026, 1, 1) + timedelta(days=n), ["A", "B", "C", "D"], {}, minutes(17, 15), tv=True)
        assert {p[0] for p in plan} <= {"A", "B", "C", "TV"} and plan
        assert all(minutes(17) <= start < end <= minutes(23, 30) for _, start, end in plan), plan


@pytest.mark.parametrize("words, expected", [("until sunday", datetime(2026, 6, 7, 23, 59, 59)), ("until next monday", datetime(2026, 6, 8, 23, 59, 59)),
                                             ("until tomorrow", datetime(2026, 6, 2, 23, 59, 59)), ("for 3 days", datetime(2026, 6, 4, 12, 0)),
                                             ("until 5 july", datetime(2026, 7, 5, 23, 59, 59)), ("until the cows come home", None)])
def test_until_when(words, expected):
    assert pretend.until(words, datetime(2026, 6, 1, 12, 0)) == expected      # a Monday


class Lamps:
    known = {"hue": {}}

    def __init__(self):
        self.on = {"Desk": True, "Hall": False}
        self.changes = []

    def all(self, fresh=False):
        return [Lamp(name, "", "hue", name, on) for name, on in self.on.items()]

    def set(self, name, on=None, **_):
        self.on[name] = on
        self.changes.append((name, on))


class Home:
    def __init__(self, store):
        self.computer = FakeComputer()
        self.computer.idle = lambda: self.idle
        self.hands = Hands(store, self.computer, sleep=lambda s: None)
        self.hands.lights, self.hands.tv = Lamps(), SimpleNamespace(known={})
        self.idle = 3600
        self.room = SimpleNamespace(presence=SimpleNamespace(here=False), people=0, recognised=[], lit=True)
        self.a = assistant(store)
        self.a.hands, self.a.house = self.hands, SimpleNamespace(rooms=[self.room], working=[])
        self.noted, self.alerted, self.now = [], [], datetime(2026, 6, 1, 20, 0).timestamp()
        self.p = self.a.tools.pretend = pretend.Pretend(self.a, kit(noted=self.noted, alerted=self.alerted), lambda: self.now)

    def tick(self, seconds=30):
        self.now += seconds
        self.p.tick()

    @property
    def lamps(self):
        return self.hands.lights.on


def test_only_after_everybody_has_left(store):
    home = Home(store)
    home.a.house.working = [object()]
    assert home.a.handle("pretend i'm home while i'm away").text == "Okay, I'll start once everybody has left."
    home.room.presence.here = True
    home.tick(900)
    home.room.presence.here = False
    home.tick(599)
    assert not home.hands.lights.changes
    home.tick(2)
    assert home.p.state["started"] and home.hands.lights.changes
    assert home.lamps == {name: name in {n for n, s, e in home.p.plan() if s <= pretend.evening_of(datetime.fromtimestamp(home.now))[1] < e} for name in home.lamps}
    home.now = datetime(2026, 6, 2, 3, 0).timestamp()
    home.tick()
    assert not any(home.lamps.values()), "never all night"
    assert not home.alerted and not home.a.said, "nobody is told"


def test_it_ends_when_somebody_known_comes_home(store):
    home = Home(store)
    store.faces = lambda: {"tsiv": []}
    home.a.handle("pretend i'm home")
    home.tick(700)
    home.room.recognised = ["tsiv"]
    home.hands.lights.changes.clear()
    home.tick()
    assert not home.p.state and not home.hands.lights.changes and home.noted == ["Somebody came home, so I stopped pretending."]


def test_a_stranger_coming_in_does_not_end_it(store):
    home = Home(store)
    store.faces = lambda: {"tsiv": []}
    home.a.handle("pretend i'm home")
    home.tick(700)
    home.room.presence.here = True
    home.tick()
    assert home.p.state
    home.idle = 5       # somebody at the computer
    home.tick()
    assert not home.p.state


def test_stopping_switches_off_what_was_switched_on(store):
    home = Home(store)
    home.a.handle("pretend i'm home until sunday")
    assert home.p.state["until"] == datetime(2026, 6, 7, 23, 59, 59).timestamp()
    home.tick(700)
    on = [name for name, is_on in home.lamps.items() if is_on]
    assert on
    assert home.a.handle("stop pretending").text == "Okay." and not any(home.lamps.values())
    assert home.a.handle("stop pretending").text == "I wasn't pretending."


def test_stopping_after_a_restart_still_switches_off(store):
    home = Home(store)
    home.a.handle("pretend i'm home")
    home.tick(700)
    assert any(home.lamps.values())
    again = pretend.Pretend(home.a, kit(), lambda: home.now)
    again.end()
    assert not any(home.lamps.values())


def test_stopped_while_a_lamp_takes_its_time(store):
    home = Home(store)
    real = home.hands.lights.set

    def slow(name, on=None):
        real(name, on=on)
        if on:
            home.p.end()
    home.a.handle("pretend i'm home")
    home.hands.lights.set = slow
    home.tick(700)
    assert not home.p.state and not any(home.lamps.values())


def test_the_last_day_ends_it(store):
    home = Home(store)
    home.a.handle("pretend i'm home until tomorrow")
    home.tick(700)
    home.now = datetime(2026, 6, 3, 0, 1).timestamp()
    home.tick()
    assert not home.p.state and not any(home.lamps.values())


def test_ghost_stranger_no_lights_and_a_restart(store):
    home = Home(store)
    store.enroll("tsiv", "bypass", [1.0, 0.0])
    assert "only do that" in home.a.handle("pretend i'm home", Voice(object())).text and not home.p.state
    store.ghost = True
    assert "Ghost mode" in home.a.handle("pretend i'm home").text and not home.p.state
    store.ghost = False
    assert "didn't get until when" in home.a.handle("pretend i'm home until whenever").text
    home.a.handle("pretend i'm home")
    again = pretend.Pretend(home.a, kit(), lambda: home.now)
    assert again.state["until"] > home.now
    home.now += 700
    again.tick()
    assert again.state["started"]
    home.hands.lights = Lamps()
    home.hands.lights.on = {}
    assert "no lights" in home.a.handle("pretend i'm home").text


def test_a_lamp_that_does_not_answer_is_tried_again(store):
    home = Home(store)
    real, home.hands.lights.set = home.hands.lights.set, None

    def broken(name, on=None):
        raise CheddarError("Desk doesn't answer.")
    home.hands.lights.set = broken
    home.a.handle("pretend i'm home")
    home.tick(700)
    home.tick()
    assert home.noted == ["Desk doesn't answer."]
    home.hands.lights.set = real
    home.tick()
    assert ("Desk", True) in home.hands.lights.changes or ("Hall", True) in home.hands.lights.changes


def test_learning_is_off_at_first_and_keeps_only_times_and_lamps(store):
    home = Home(store)
    home.tick(700)
    assert store.get_state("pretend days", {}) == {}
    assert home.a.handle("learn my lights").text.startswith("Okay, I'll note")
    store.set_state("pretend days", {"2026-01-01": {"1200": ["Desk"]}})
    home.tick(700)
    days = store.get_state("pretend days", {})
    assert list(days) == ["2026-06-01"] and list(days["2026-06-01"].values()) == [["Desk"]], "older than four weeks is gone"
    home.tick(60)
    assert len(store.get_state("pretend days", {})["2026-06-01"]) == 1, "every ten minutes"
    rooms.forget(home.a)
    assert not store.get_state("pretend days", {}) and not home.p.learning


def test_wiz_lamps_are_asked(store, monkeypatch):
    home = Home(store)
    real = lights.Lights(store)
    store.set_state("lights", {"wiz": {"lamps": {"aa": {"address": "10.0.0.2", "name": "Lamp"}}}})
    monkeypatch.setattr(real, "_wiz", lambda address, method, params: {"state": True})
    home.hands.lights = real
    home.p.learn(True)
    home.tick(700)
    assert list(store.get_state("pretend days", {})["2026-06-01"].values()) == [["Lamp"]]


def test_the_page_of_being_away(web):  # noqa: F811
    rooms.add(web.a, kit())
    assert web.post("/api/pretend", {"on": True})[0] == 409, "no lights yet"
    web.a.hands.lights = Lamps()
    got = ok(web("GET", "/api/pretend"))
    assert got["ready"] and not got["on"] and [lamp["name"] for lamp in got["lamps"]] == ["Desk", "Hall"] and got["tonight"]
    ok(web.post("/api/pretend/set", {"lamps": ["Hall"], "learn": True}))
    ok(web.post("/api/pretend", {"on": True, "until": (date.today() + timedelta(days=2)).isoformat()}))
    got = ok(web("GET", "/api/pretend"))
    assert got["on"] and got["until"] and got["learn"] and [lamp["chosen"] for lamp in got["lamps"]] == [False, True] and not any("Desk" in t for t in got["tonight"])
    for bad in ({"on": True, "until": "soon"}, {"on": True, "until": "2001-01-01"}, {"on": "yes"}):
        assert web.post("/api/pretend", bad)[0] == 400, bad
    assert web.post("/api/pretend/set", {"lamps": "Hall"})[0] == 400
    ok(web.post("/api/pretend", {"on": False}))
    assert not ok(web("GET", "/api/pretend"))["on"]


def test_every_sentence_of_the_guide_is_understood(store):
    guide = (Path(__file__).parent.parent / "docs" / "rooms.md").read_text(encoding="utf-8")
    a = assistant(store)
    sentences = [s for line in guide.splitlines() if line.startswith("> ") for s in line[2:].split(" / ")]
    assert len(sentences) >= 12
    for said in sentences:
        assert a.means_something(said), said
