"""What the app on the phone asks for: photos, its buttons, its widgets and its places."""

import base64
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
from test_calls import soon, two  # noqa: F401  (a fixture)
from test_records import web  # noqa: F401  (a fixture)
from test_ringing import home  # noqa: F401  (a fixture)

from cheddar import tools
from cheddar.camera import encode_jpeg

pocket = tools.load()[tools.MODULES.index("pocket")]       # all of them, in their own order: the later ones are asked first

PHONE = "a" * 16
PHOTO = base64.b64encode(encode_jpeg(np.full((480, 640, 3), 90, np.uint8), 90)).decode()


class Tool:
    """A camera's models, without the models."""
    model_lock = __import__("contextlib").nullcontext()

    def guess_object(self, frame):
        return 0.2, 0.2, 0.6, 0.7

    def look_like(self, frame, box):
        return np.ones(4, np.float32)

    def picture(self, frame):
        return encode_jpeg(frame, 80)

    def faces(self, frame):
        return []


@pytest.fixture
def phone(web):  # noqa: F811
    """The page of a Cheddar that knows one phone, and models that say what they are told to."""
    a = web.app.assistant
    kit = SimpleNamespace(announce=lambda *w: None, alert=lambda *w: None, note=lambda *w: None)
    from cheddar import handset
    a.tools.phones = SimpleNamespace(lines=handset.Lines(a.store, None), last=None)
    a.tools.phones.lines._keep(PHONE, name="Tsiv's phone", app="android", at=0)
    pocket.add(a, kit)
    a.taught_names = []
    a.house = SimpleNamespace(_tool=Tool, faces=lambda *w: [], all_faces=lambda f: [], watchers=[], rooms=[], taught=SimpleNamespace(recognise=lambda v: SimpleNamespace(name="")),
                              teach_from=lambda file, box, name: a.taught_names.append((name, box)) or 1, seen_lately=lambda n: False)
    a.brain = SimpleNamespace(available=True, send_pictures=True, identify=lambda f: {"name": "a bike lock", "sure": True, "detail": "It is made by Abus."},
                              _see=lambda f, words, schema: {"answer": "It says 42."})
    web.a = a
    return web


def ask(phone, where, /, **data):
    status, answer = phone.post(where, data)
    assert status == 200, answer
    return answer


def test_whats_that(phone):
    assert ask(phone, "/api/pocket/photo", photo=PHOTO, do="what") == {"text": "That's a bike lock. It is made by Abus.", "name": "bike lock", "mine": False}
    assert ask(phone, "/api/pocket/photo", photo=PHOTO, do="what", note="what does it say?")["text"] == "It says 42."
    phone.a.house.taught.recognise = lambda v: SimpleNamespace(name="blue mug")
    phone.a.store.known = lambda: {"blue mug": {"one": True}}
    assert ask(phone, "/api/pocket/photo", photo=PHOTO, do="what")["text"] == "That's your blue mug."


def test_without_claude(phone):
    phone.a.brain = None
    phone.a.tools.owned._local = lambda *w: ""
    status, answer = phone.post("/api/pocket/photo", {"photo": PHOTO, "do": "what", "note": "what does it say?"})
    assert status == 409 and "Settings page" in answer["error"]
    assert phone.post("/api/pocket/photo", {"photo": PHOTO, "do": "what"})[0] == 409
    assert phone.post("/api/pocket/photo", {"photo": "no", "do": "what"})[0] == 400
    assert phone.post("/api/pocket/photo", {"photo": PHOTO, "do": "eat"})[0] == 400


def test_learn_this(phone):
    found = ask(phone, "/api/pocket/photo", photo=PHOTO, do="learn")
    assert found["box"] == [0.2, 0.2, 0.6, 0.7]
    assert "one look" in ask(phone, "/api/pocket/learn", still=found["still"], name="My bike lock", box=[0.1, 0.1, 0.5, 0.5])["text"].replace("1 look", "one look")
    assert phone.a.taught_names == [("bike lock", (0.1, 0.1, 0.5, 0.5))]
    assert phone.post("/api/pocket/learn", {"still": found["still"], "name": "x y", "box": [0, 0, 1, 1]})[0] == 409


def test_remember_this(phone):
    part = phone.a.tools.whereabouts
    part.share(PHONE, True)
    part.seen(PHONE, 1.0, 1.0, 10, time.time())
    assert ask(phone, "/api/places/save", name="Daphne's", phone=PHONE)["text"] == "Okay, this is Daphne's."
    assert ask(phone, "/api/pocket/photo", photo=PHOTO, do="remember", phone=PHONE)["text"] == "Okay, I'll remember the bike lock, at Daphne's."
    assert ask(phone, "/api/pocket/photo", photo=PHOTO, do="remember", note="where I parked")["text"] == "Okay, I'll remember it."
    photos = phone("GET", "/api/pocket/photos")[1]["photos"]
    assert [(p["words"], p["place"]) for p in photos] == [("Where I parked", ""), ("Bike lock", "Daphne's")]
    reply = phone.a.handle("show me the photo of the bike lock")
    assert reply.text.startswith("Bike lock, ") and reply.text.endswith("at Daphne's.") and reply.snapshot == photos[1]["picture"]
    ask(phone, "/api/pocket/photos/remove", id=photos[0]["id"])
    assert len(phone.a.tools.pocket.photos.rows()) == 1


def test_ghost_mode(phone):
    phone.a.store.ghost = True
    for do in ("what", "learn", "remember"):
        assert phone.post("/api/pocket/photo", {"photo": PHOTO, "do": do})[0] == 409
    assert phone("GET", "/api/pocket")[1]["home"] == "Ghost mode is on"


def test_at_a_glance(phone):
    a, part = phone.a, phone.a.tools.whereabouts
    seen = phone("GET", "/api/pocket")[1]
    assert seen["home"] == "No camera" and not seen["guard"] and seen["alert"] is None and seen["next"] == "" and seen["buttons"] == pocket.USUAL
    a.house.watchers = [1]
    a.routines = SimpleNamespace(_seen_names=lambda now: ({"tsiv"}, True, 2))
    a.tools.phones.last = ("Someone came in.", time.time())
    a.store.set_state("shopping", ["milk"])
    part.places.add({"name": "home", "lat": 0, "lon": 0})
    part.places.add({"name": "Daphne's", "lat": 0, "lon": 0.05})
    part.plan("Daphne's", time.time() + 7200)
    seen = phone("GET", "/api/pocket")[1]
    assert seen["home"] == "Tsiv and someone else at home" and seen["alert"]["text"] == "Someone came in." and seen["shopping"] == ["milk"] and seen["next"].startswith("Leave for Daphne's at ")


def test_buttons(phone):
    assert ask(phone, "/api/pocket/buttons", buttons=["  Movie   time ", "", *"abcdefg"])["buttons"] == ["Movie time", *"abcde"]
    assert phone.post("/api/pocket/buttons", {"buttons": "x"})[0] == 400


def test_what_the_widgets_get(phone):
    part, told = phone.a.tools.pocket, []
    line = SimpleNamespace(tell=lambda event, **more: told.append((event, more)))
    phone.a.store.set_state("shopping", ["milk", "eggs"])
    part.choose(["What is on the shopping list", "Movie time"])
    assert part._short() == {"guard": False, "home": "No camera", "next": "", "list": "milk\neggs", "buttons": "What is on the shopping list\nMovie time"}
    part._pressed(line, {"text": "forget everything"})       # only what is on a button
    part._pressed(line, {})
    assert not [t for t in threading.enumerate() if t.name == "button"] and not told
    part._carry_out(line, "What is on the shopping list")
    assert told[0][0] == "note" and "Milk" in told[0][1]["text"]


def test_places_on_the_page(phone):
    part = phone.a.tools.whereabouts
    assert "Switch on GPS" in phone.post("/api/places/save", {"name": "home", "phone": PHONE})[1]["error"]
    part.share(PHONE, True)
    part.seen(PHONE, 0.0, 0.0, 10, time.time())
    ask(phone, "/api/places/save", name="home", phone=PHONE)
    part.places.add({"name": "gym", "lat": 0, "lon": 0.05})
    ask(phone, "/api/places/switch", which="near", on=True)
    assert ask(phone, "/api/places/link", name="the studio", link="https://maps.google.com/?q=0.3000,0.4000")["text"].startswith("Okay, I know where the studio is, about ")
    assert "no link to a map" in phone.post("/api/places/link", {"name": "x", "link": "https://example.com"})[1]["error"]
    ask(phone, "/api/places/remove", id=next(p for p in phone("GET", "/api/places")[1]["places"] if (p["name"], p["lat"]) == ("Studio", 0.3))["id"])
    state = phone("GET", "/api/places")[1]
    gym = next(p for p in state["places"] if p["name"] == "Gym")
    assert state["home"] and state["switches"]["near"] and state["phones"][0]["where"] == "at home" and gym["takes"].startswith("About")
    assert "I'll tell you to leave" in ask(phone, "/api/places/say", id=gym["id"], clock="09:00", days=[0, 1])["text"]
    assert "I'll time it" in ask(phone, "/api/places/say", id=gym["id"])["text"]
    plan = phone("GET", "/api/places")[1]["plans"][0]
    assert plan["to"] == "The gym" and plan["again"]
    ask(phone, "/api/places/plan/remove", id=plan["id"])
    for bad in ({"id": gym["id"], "clock": "9"}, {"id": gym["id"], "clock": "09:00", "days": ["x"]}, {"id": 999}):
        assert phone.post("/api/places/say", bad)[0] in (400, 404)
    ask(phone, "/api/places/remove", id=gym["id"])
    assert not phone("GET", "/api/places")[1]["plans"] and phone.post("/api/places/switch", {"which": "x", "on": True})[0] == 400


def test_a_line_tells_where_the_phone_is(home):  # noqa: F811
    """Over the real connection, as the apps do it."""
    kit = home.phones.kit
    pocket.add(home.a, kit)
    part, line = home.a.tools.whereabouts, home.phone()
    line.tell("gps", on=True)
    line.tell("where", lat=0.0, lon=0.0, accuracy=12.5, at=time.time())
    soon(lambda: part.spots.get(PHONE))
    assert part.save("home") == "Okay, this is home." and part.sharing() == [PHONE]
    home.phones._alerted("guard", "Someone came in.")
    soon(lambda: line.got("note"))
    assert line.got("note")["text"] == "Someone came in." and home.phones.last[0] == "Someone came in."
    line.tell("gps", on=False)
    soon(lambda: not part.spots)
    assert not part.sharing()
