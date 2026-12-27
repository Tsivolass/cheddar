"""The calls, kitchen, calendar and character parts of the pages."""

import base64
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from test_api import Client, ok

from cheddar import CheddarError, server
from cheddar.agenda import Agenda
from cheddar.camera import encode_jpeg
from cheddar.commands import Assistant
from cheddar.habits import Habits
from cheddar.routines import Routines
from cheddar.store import Store
from cheddar.weather import Weather


class Brain:
    available, send_pictures, key, budget = True, True, "", 5

    def groceries(self, frames):
        assert frames[0].shape == (40, 60, 3)
        return [{"name": "milk", "low": True}, {"name": "eggs", "low": False}]


class Calls:
    call = None

    def __init__(self):
        self.did = []

    def status(self):
        return {"name": "Fame", "state": "ringing"}

    def start(self, friend, video=False):
        self.did.append((friend["name"], video))
        return "Calling Fame."

    def answer(self, video=True):
        self.did.append(("answer", video))

    def decline(self):
        raise CheddarError("Nobody is calling.")

    def handle(self, t, voice=None):
        return None

    def mute(self, on):
        self.did.append(("mute", on))


@pytest.fixture
def web(tmp_path):
    store = Store(tmp_path)
    a = Assistant(store, brain=Brain())
    a.routines = Routines(a, Weather(store))
    a.agenda, a.habits, a.calls = Agenda(store), Habits(store, a.routines), Calls()
    a.friends = SimpleNamespace(link=SimpleNamespace(friends=lambda: [{"id": "f1", "name": "Fame"}]))
    app = server.App(a, port=0, quiet=True)
    app.start()
    client = Client(app)
    client.a, client.store = a, store
    yield client
    app.stop()
    store.close()


def test_calling_from_the_page(web):
    assert ok(web("GET", "/api/everyday"))["friends"] == [{"id": "f1", "name": "Fame"}]
    ok(web.post("/api/call/start", {"friend": "f1", "video": True}))
    assert web.post("/api/call/start", {"friend": "nobody"})[0] == 404
    ok(web.post("/api/call/do", {"way": "answer without camera"}))
    ok(web.post("/api/call/do", {"way": "unmute"}))
    assert web.post("/api/call/do", {"way": "listen in"})[0] == 400
    assert web.post("/api/call/do", {"way": "decline"})[0] == 409
    assert web.a.calls.did == [("Fame", True), ("answer", False), ("mute", False)]
    assert ok(web("GET", "/api/state"))["call"]["state"] == "ringing"


def test_the_shopping_list(web):
    ok(web.post("/api/shopping/add", {"name": "Milk and eggs"}))
    assert ok(web("GET", "/api/everyday"))["shopping"] == ["milk", "eggs"]
    ok(web.post("/api/shopping/remove", {"name": "milk"}))
    assert ok(web("GET", "/api/everyday"))["shopping"] == ["eggs"]


def test_a_photo_of_the_fridge(web):
    photo = base64.b64encode(encode_jpeg(np.full((40, 60, 3), 90, np.uint8))).decode()
    answer = ok(web.post("/api/fridge", {"photo": photo}))
    assert answer["ask"] and "Milk" in answer["text"]
    assert [i["name"] for i in ok(web("GET", "/api/everyday"))["fridge"]["items"]] == ["milk", "eggs"]
    web.a.handle("yes")
    assert ok(web("GET", "/api/everyday"))["shopping"] == ["milk"]
    for wrong in ("", "nonsense!", base64.b64encode(b"not a picture").decode(), None, 5):
        assert web.post("/api/fridge", {"photo": wrong})[0] == 400


def test_the_calendar_address_never_comes_back(web):
    web.a.friends = None
    web.a.agenda.fetch = lambda address: "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"
    ok(web.post("/api/calendar", {"address": "https://calendar.example/secret-1234/basic.ics"}))
    status, body = web("GET", "/api/settings")[:2]
    assert status == 200 and "secret-1234" not in str(body)
    assert ok(web("GET", "/api/settings"))["manner"]["calendar"]["on"]
    ok(web.post("/api/calendar/travel", {"minutes": 45}))
    assert web.a.agenda.travel == 45
    ok(web.post("/api/calendar", {"address": ""}))
    assert not web.a.agenda.link
    assert web.post("/api/calendar", {"address": "http://plain.example/x.ics"})[0] == 409


def test_what_is_coming_up(web):
    at = (datetime.now() + timedelta(days=1)).replace(hour=17, minute=0, second=0, microsecond=0)
    row = web.a.agenda.add("dentist", at.timestamp())
    assert [(e["title"], e["when"], e["own"]) for e in ok(web("GET", "/api/everyday"))["coming"]] == [("dentist", "tomorrow at 5:00 PM", row["id"])]
    ok(web.post("/api/calendar/remove", {"id": row["id"]}))
    assert ok(web("GET", "/api/everyday"))["coming"] == []


def test_a_habit_becomes_a_rule_only_after_a_yes(web):
    now = time.time()
    web.store.set_state("done", [[now - day * 86400, {"do": "light", "way": "off"}] for day in range(8, 0, -1)])
    habit = ok(web("GET", "/api/everyday"))["habits"][0]
    assert not web.a.routines.rows()
    assert web.post("/api/habit", {"n": 0, "words": "something else", "yes": True})[0] == 409
    ok(web.post("/api/habit", {**habit, "yes": True}))
    assert len(web.a.routines.rows()) == 1
    assert ok(web("GET", "/api/everyday"))["habits"] == []


def test_how_it_is(web):
    web.a.friends = None
    ok(web.post("/api/manner", {"style": "dry", "voice": 3, "language": "el", "gestures": False, "gaming": False}))
    now = ok(web("GET", "/api/settings"))["manner"]
    assert (now["style"], now["voice"], now["language"], now["gestures"], now["gaming"]) == ("dry", 3, "el", False, False)
    for wrong in ({"style": "rude"}, {"voice": 10}, {"language": "xx"}, {"gestures": "yes"}):
        assert web.post("/api/manner", wrong)[0] == 400


def test_facts_can_be_forgotten(web):
    number = web.store.add_fact("I'm allergic to nuts")
    assert [f["words"] for f in ok(web("GET", "/api/memory"))["facts"]] == ["I'm allergic to nuts"]
    ok(web.post("/api/fact/remove", {"id": number}))
    assert ok(web("GET", "/api/memory"))["facts"] == []
