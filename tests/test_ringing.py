"""Phones that ring. `Handset` is what the apps do, over a real connection to the real page."""

import base64
import json
import os
import socket
import struct
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
from test_calls import soon, two  # noqa: F401  (a fixture)

from cheddar import calls, handset, ringing
from cheddar.commands import Assistant, Voice
from cheddar.server import App
from cheddar.tools import Kit

STRANGER = Voice(object())


class Handset:
    def __init__(self, port, number="a" * 16, name="Tsiv's phone", app="android", hello=True, more=None, **headers):
        self.events, self.sound, self.closed = [], b"", False
        self.s = socket.create_connection(("127.0.0.1", port), timeout=20)
        head = {"Host": f"127.0.0.1:{port}", "Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Version": "13",
                "Sec-WebSocket-Key": base64.b64encode(os.urandom(16)).decode(), **headers}
        self.s.sendall(("GET /api/line HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in head.items()) + "\r\n").encode())
        self.file = self.s.makefile("rb")
        self.status = int(self.file.readline().split()[1])
        while self.file.readline().strip():
            pass
        if self.status == 101:
            threading.Thread(target=self._listen, daemon=True).start()
            if hello:
                self.tell("hello", id=number, name=name, app=app, **(more or {}))
                soon(lambda: self.got("welcome") or self.closed)

    def send(self, data, kind=1, last=True):
        mask, size = os.urandom(4), len(data)
        head = bytes([(0x80 if last else 0) | kind]) + (bytes([0x80 | size]) if size < 126 else struct.pack("!BH", 0xFE, size) if size < 65536 else struct.pack("!BQ", 0xFF, size))
        self.s.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def tell(self, event, **more):
        self.send(json.dumps({"event": event, **more}).encode())

    def _listen(self):
        try:
            while True:
                first, size = self.file.read(2)
                size = size if size < 126 else int.from_bytes(self.file.read(2 if size == 126 else 8), "big")
                data = self.file.read(size)
                if first & 15 == 1:
                    self.events.append(json.loads(data))
                elif first & 15 == 2:
                    self.sound += data
        except (OSError, ValueError):
            self.closed = True

    def got(self, event):
        return next((e for e in reversed(self.events) if e["event"] == event), None)

    def press(self, event):
        self.tell(event, id=soon(lambda: self.got("ring") or self.got("calling"))["id"])

    def hang(self):
        self.s.shutdown(socket.SHUT_RDWR)
        self.s.close()


@pytest.fixture
def home(store, two):  # noqa: F811
    """Tsiv's home with its page, linked with Fame's."""
    tsiv, fame = two
    a = Assistant(store)
    a.calls, a.friends = tsiv.calls, SimpleNamespace(link=tsiv.link, on=True, named=lambda n: None)
    said = []
    app = App(a, port=0, quiet=True, mouth=SimpleNamespace(say=lambda words: (said.append(words), (np.full(1600, 0.3, np.float32), 16000))[1]))
    kit = Kit(tsiv.tell, lambda words, page="": tsiv.alerts.append((words, page)), lambda: None, lambda page: None, lambda line: None, lambda: False, lambda: False)
    phones = ringing.Phones(a, kit)
    a.tools.phones = phones
    app.start()
    opened = []

    def phone(*given, **more):
        opened.append(Handset(app.port, *given, **more))
        return opened[-1]
    yield SimpleNamespace(a=a, app=app, phones=phones, phone=phone, tsiv=tsiv, fame=fame, said=said)
    phones.stop()
    for p in opened:
        p.s.close()
    app.stop()


BLOCK = (np.full(640, 0.25) * 32767).astype("<i2").tobytes()


def test_call_my_phone_and_talk_with_the_room(home):
    phone = home.phone()
    assert home.a.handle("call my phone").text == "Calling your phone."
    ring = soon(lambda: phone.got("ring"))
    assert ring["name"] == "Home" and not ring["loud"]
    phone.press("answer")
    soon(lambda: phone.got("talking"))
    phone.send(BLOCK, 2)
    speaker = soon(lambda: home.tsiv.speakers)[0]
    soon(lambda: speaker.playing.count)
    home.tsiv.voice.say(np.random.default_rng(1).normal(0, 0.1, 16000).astype(np.float32))
    soon(lambda: len(phone.sound) > 8000)
    assert not home.fame.calls.call
    phone.press("end")
    soon(lambda: home.tsiv.calls.call is None and speaker.closed)
    assert soon(lambda: phone.got("stop"))["text"] == ""


def test_hanging_up_at_home_ends_it_on_the_phone(home):
    phone = home.phone()
    home.a.handle("call my phone")
    phone.press("answer")
    soon(lambda: phone.got("talking"))
    assert home.a.handle("hang up").text == "Call ended."
    soon(lambda: phone.got("stop"))


def test_declining_on_the_phone(home):
    phone = home.phone()
    home.a.handle("call my phone")
    phone.press("decline")
    soon(lambda: "Your phone can't talk right now." in home.tsiv.said)


def test_two_phones_ring_and_the_first_has_it(home):
    one, other = home.phone(), home.phone("b" * 16, "my phone", "iphone")
    home.a.handle("call my phone")
    soon(lambda: other.got("ring"))
    one.press("answer")
    assert soon(lambda: other.got("stop"))["text"] == "Answered on another phone."
    soon(lambda: one.got("talking"))
    other.press("answer")
    other.press("end")          # too late: it isn't part of the call any more
    other.send(BLOCK, 2)
    time.sleep(0.2)
    assert home.tsiv.calls.call.state == "talking" and not home.tsiv.speakers[0].playing.count


def test_a_phone_that_connects_late_still_rings(home, monkeypatch):
    monkeypatch.setattr(ringing.Phones, "_messages", lambda self: True)     # it got a message, and somebody pressed it
    home.a.handle("call my phone")
    assert home.tsiv.alerts == [("Somebody at home is calling you. Press this to answer.", "phone")]
    phone = home.phone(app="browser")
    phone.press("answer")
    soon(lambda: phone.got("talking"))


def test_without_a_phone_it_says_what_to_do(home):
    assert "Tools page" in home.a.handle("call my phone").text
    phone = home.phone()
    phone.hang()
    soon(lambda: not home.phones.lines.here())
    assert home.a.handle("call my phone").text == "Your phone isn't connected. Open Cheddar's app on it."


def test_the_phone_calls_home(home):
    phone = home.phone()
    phone.tell("dial", to="home")
    assert soon(lambda: phone.got("calling"))["name"] == "Home"
    soon(lambda: any("Tsiv's phone is calling. Say answer" in w for w in home.tsiv.said))
    home.a.handle("answer")
    soon(lambda: phone.got("talking"))
    phone.send(BLOCK, 2)
    soon(lambda: home.tsiv.speakers[0].playing.count)


def test_nobody_at_home_wants_to_talk(home):
    phone = home.phone()
    phone.tell("dial", to="home")
    soon(lambda: home.tsiv.calls.call)
    home.a.handle("decline")
    assert soon(lambda: phone.got("stop"))["text"] == "Nobody can talk right now."
    soon(lambda: home.phones.lines.here()[0].call is None)


def test_the_phone_gives_up(home):
    phone = home.phone()
    phone.tell("dial", to="home")
    phone.press("end")
    soon(lambda: "You missed a call from Tsiv's phone." in home.tsiv.quiet)
    assert not home.tsiv.alerts     # the phone knows that itself


def test_a_friend_rings_the_phone_too_and_talks_with_it(home):
    phone = home.phone()
    home.tsiv.link.set_sharing(home.tsiv.friend["id"], calls=True)
    home.fame.calls.start(home.fame.friend)
    assert soon(lambda: phone.got("ring"))["name"] == "Fame"
    phone.press("answer")
    soon(lambda: home.fame.calls.call.state == "talking" and phone.got("talking"))
    phone.send(BLOCK, 2)
    soon(lambda: home.fame.speakers[0].playing.count)
    home.fame.voice.say(np.random.default_rng(1).normal(0, 0.1, 16000).astype(np.float32))
    soon(lambda: len(phone.sound) > 8000)
    assert not home.tsiv.speakers and home.tsiv.voice.passes is None      # this room isn't part of it
    home.fame.calls.hang_up()
    soon(lambda: phone.got("stop") and home.tsiv.calls.call is None)


def test_answered_at_home_the_phone_stops(home):
    phone = home.phone()
    home.tsiv.link.set_sharing(home.tsiv.friend["id"], calls=True)
    home.fame.calls.start(home.fame.friend)
    soon(lambda: phone.got("ring"))
    home.a.handle("answer")
    assert soon(lambda: phone.got("stop"))["text"] == "Answered at home."
    soon(lambda: home.fame.calls.call.state == "talking")


def test_a_friends_call_can_stay_at_home(home):
    phone = home.phone()
    home.a.store.set_state(ringing.WITH_FRIENDS, False)
    home.tsiv.link.set_sharing(home.tsiv.friend["id"], calls=True)
    home.fame.calls.start(home.fame.friend)
    soon(lambda: "Fame is calling." in home.tsiv.alerts)
    assert not phone.got("ring")


def test_the_phone_calls_a_friend(home, monkeypatch):
    home.tsiv.calls.voice = lambda: None        # also from a computer without a microphone
    phone = home.phone()
    fame = next(p for p in phone.got("welcome")["people"] if p["name"] == "Fame")
    phone.tell("dial", to=fame["id"])
    soon(lambda: home.fame.calls.call)
    home.fame.calls.handle("answer")
    soon(lambda: phone.got("talking"))
    phone.send(BLOCK, 2)
    soon(lambda: home.fame.speakers[0].playing.count)
    phone.press("end")
    soon(lambda: home.fame.calls.call is None)


def test_dialling_what_cannot_be_reached_is_a_sentence(home):
    phone = home.phone()
    phone.tell("dial", to="nobody")
    assert soon(lambda: phone.got("stop"))["text"] == "I don't know who that is."
    home.tsiv.calls.voice = lambda: None
    phone.events.clear()
    phone.tell("dial", to="home")
    assert "no microphone" in soon(lambda: phone.got("stop"))["text"]


# -- Cheddar itself on the phone -------------------------------------------------------------------------------------------------


class Ears:
    """Every block with sound in it is a sentence: the next one of `words`."""

    def __init__(self, *words):
        self.words = list(words)

    def feed(self, samples):
        return [samples] if self.words and np.abs(samples).max() > 0.1 else []

    def transcribe(self, samples):
        return self.words.pop(0)

    def reset(self):
        pass


def test_cheddar_calls_says_it_and_can_be_talked_to(home):
    home.phones._ears = lambda: Ears("Hey Cheddar, what time is it?", "Bye.")
    phone = home.phone()
    home.phones.tell("Get up.")
    ring = soon(lambda: phone.got("ring"))
    assert (ring["name"], ring["words"]) == ("Cheddar", "Get up.")
    phone.press("answer")
    soon(lambda: phone.sound)
    assert home.said == ["Get up."]

    def talk():
        phone.send(BLOCK, 2)
        return len(home.said) == 2
    soon(talk)
    assert home.said[1].startswith("It's ")
    soon(lambda: phone.send(BLOCK, 2) or phone.got("stop"))
    assert home.said[2] == "Bye."


def test_calling_cheddar(home):
    home.phones._ears = lambda: Ears()
    phone = home.phone()
    phone.tell("dial", to="cheddar")
    soon(lambda: phone.got("talking") and phone.sound)
    assert home.said == ["Yes?"]
    phone.press("end")
    soon(lambda: phone.got("stop") or home.phones.lines.here()[0].call is None)


def test_nobody_answers_it_tries_again_and_then_writes(home, monkeypatch):
    monkeypatch.setattr(handset, "RING_FOR", 0.2)
    monkeypatch.setattr(ringing, "AGAIN", 0)
    home.phones._ears = lambda: Ears()
    phone = home.phone()
    home.phones.tell("Get up.")
    soon(lambda: ("Get up.", "") in home.tsiv.alerts)
    assert sum(e["event"] == "ring" for e in phone.events) == ringing.TRIES


def test_find_my_phone_rings_loudly(home):
    assert "ringing" not in home.a.handle("find my phone").text     # not connected: only what I saw
    phone = home.phone()
    for said in ("find my phone", "ring my phone", "make my phone ring", "i can't find my phone"):
        phone.events.clear()
        assert home.a.handle(said).text == "It's ringing."
        assert soon(lambda: phone.got("ring"))["loud"]
        phone.tell("ping")          # it does that by itself now and then, and isn't found yet
        time.sleep(0.3)
        assert not phone.got("stop")
        phone.press("answer")
        soon(lambda: phone.got("stop"))


def test_the_guard_calls_only_if_wanted(home):
    phone = home.phone()
    home.phones._ears = lambda: Ears()
    home.app.alerts("guard", "Somebody I don't know is in the hall.")
    home.a.store.set_state(ringing.FOR_GUARD, True)
    home.app.alerts("rules", "Fame is calling.")
    home.app.alerts("guard", "Somebody I don't know is in the hall.")
    home.app.alerts("guard", "Somebody I don't know is in the kitchen.")
    assert soon(lambda: phone.got("ring"))["words"].endswith("hall.")
    assert sum(e["event"] == "ring" for e in phone.events) == 1


def test_a_stranger_cannot_ring_anything(home, store):
    phone = home.phone()
    store.enroll("Tsiv", "trusted", np.ones(4, np.float32))
    for said in ("call my phone", "call me", "ring my phone"):
        assert "don't recognise your voice" in home.a.handle(said, STRANGER).text
    assert not phone.got("ring")


# -- phones and their line ---------------------------------------------------------------------------------------------------------


def test_the_key_of_the_page_is_needed_and_no_other_website_gets_in(home):
    assert home.phone(hello=False, Origin="https://evil.example").status == 403
    assert home.phone(hello=False, Origin=f"http://127.0.0.1:{home.app.port}").status == 101
    home.app.open_at("home.example.ts.net")
    assert home.phone(hello=False, Host="home.example.ts.net").status == 403
    assert home.phone(hello=False, Host="home.example.ts.net", Cookie=f"key={home.app.key}").status == 101


def test_the_address_opened_in_a_browser_is_a_sentence(home):
    from test_server import Client
    status, answer = Client(home.app)("GET", "/api/line")
    assert status == 400 and answer["error"] == "This address is for Cheddar's app."


@pytest.mark.parametrize("hello", [{"id": "x"}, {"id": 5}, {"id": "a" * 16, "app": "toaster"}, {}, {"event": "dial", "to": "home"}])
def test_who_doesnt_say_hello_is_hung_up_on(home, hello):
    phone = home.phone(hello=False)
    phone.tell(**{"event": "hello", "app": "android", **hello})
    soon(lambda: phone.closed)
    assert not home.phones.lines.known()


@pytest.mark.parametrize("nonsense", [b"\x81\x05hello", b"\xf1\x80abcd", b"\x82\xff" + b"\xff" * 12, b"\x83\x80abcd"])
def test_nonsense_on_the_line_ends_only_that_line(home, nonsense):
    good, bad = home.phone(), home.phone("b" * 16)
    bad.s.sendall(nonsense)
    soon(lambda: bad.closed)
    assert [n.id for n in soon(lambda: len(home.phones.lines.here()) == 1 and home.phones.lines.here())] == [good.id if hasattr(good, "id") else "a" * 16]


def test_pieces_pings_and_long_messages(home):
    phone = home.phone()
    phone.send(b'{"event": "di', 1, last=False)
    phone.send(b"hey", 9)
    phone.send(b'al", "to": "nobody"}', 0)
    assert soon(lambda: phone.got("stop"))
    phone.events.clear()
    phone.send(json.dumps({"event": "dial", "to": "nobody", "more": "x" * 5000}).encode())
    assert soon(lambda: phone.got("stop"))


@pytest.mark.parametrize("wakes", [True, False])
def test_from_wifi_to_the_mobile_network(home, monkeypatch, wakes):
    """The phone connects anew before the old line is known to be dead. It is one phone, and the call it had is over.
    On Windows, whoever reads from a connection doesn't notice that it was closed here."""
    if not wakes:
        monkeypatch.setattr(handset.Socket, "close", lambda self: self.connection.shutdown(1))
    old = home.phone()
    home.a.handle("call my phone")
    old.press("answer")
    soon(lambda: old.got("talking"))
    new = home.phone()
    soon(lambda: old.closed and home.tsiv.calls.call is None)
    assert len(home.phones.lines.here()) == 1 and len(home.phones.lines.known()) == 1
    home.a.handle("call my phone")
    soon(lambda: new.got("ring"))


def test_a_phone_that_goes_silent_ends_the_call(home, monkeypatch):
    monkeypatch.setattr(handset, "SILENCE", 0.3)
    phone = home.phone()
    home.a.handle("call my phone")
    phone.press("answer")
    soon(lambda: phone.got("talking"))
    soon(lambda: phone.closed and home.tsiv.calls.call is None)


def lasting(home, call=None):
    return Handset(home.app.port, more={"stays": True, **({"call": call} if call is not None else {})})


@pytest.mark.parametrize("how", ["hangs", "is replaced", "is silent"])
def test_a_call_goes_on_when_the_phone_comes_back(home, monkeypatch, how):
    phone = lasting(home)
    phone.tell("dial", to="home")
    call = soon(lambda: home.tsiv.calls.call)
    home.a.handle("answer")
    talking = soon(lambda: phone.got("talking"))
    if how == "is silent":
        monkeypatch.setattr(handset, "SILENCE", 0.3)
        phone.tell("ping")
        soon(lambda: phone.closed)
    elif how == "hangs":
        phone.hang()
        time.sleep(0.5)
    assert home.tsiv.calls.call is call and call.state == "talking"
    monkeypatch.setattr(handset, "SILENCE", 12)
    phone = lasting(home, talking["id"])
    assert soon(lambda: phone.got("talking"))["id"] == talking["id"]
    before = home.tsiv.speakers[0].playing.count
    phone.send(BLOCK, 2)
    soon(lambda: home.tsiv.speakers[0].playing.count > before)
    home.tsiv.voice.say(np.random.default_rng(1).normal(0, 0.1, 16000).astype(np.float32))
    soon(lambda: len(phone.sound) > 8000)
    phone.tell("end", id=talking["id"])
    soon(lambda: home.tsiv.calls.call is None)


def test_a_phone_that_comes_back_before_anybody_answered(home):
    phone = lasting(home)
    phone.tell("dial", to="home")
    call = soon(lambda: phone.got("calling"))["id"]
    phone.hang()
    time.sleep(0.3)
    phone = lasting(home, call)
    assert soon(lambda: phone.got("calling"))["id"] == call
    home.a.handle("answer")
    soon(lambda: phone.got("talking"))


def test_a_phone_that_stays_away_ends_the_call(home, monkeypatch):
    monkeypatch.setattr(handset, "BACK", 0.5)
    phone = lasting(home)
    phone.tell("dial", to="home")
    home_call = soon(lambda: phone.got("calling"))["id"]
    soon(lambda: home.tsiv.calls.call)
    home.a.handle("answer")
    soon(lambda: phone.got("talking"))
    phone.hang()
    soon(lambda: home.tsiv.calls.call is None)
    phone = lasting(home, home_call)
    assert soon(lambda: phone.got("stop"))["id"] == home_call


def test_only_the_same_phone_gets_the_call_back_and_hanging_up_meanwhile_ends_it(home):
    phone = lasting(home)
    phone.tell("dial", to="home")
    soon(lambda: home.tsiv.calls.call)
    home.a.handle("answer")
    call = soon(lambda: phone.got("talking"))["id"]
    phone.hang()
    other = Handset(home.app.port, "b" * 16, "Other", more={"stays": True, "call": call})
    soon(lambda: other.got("stop"))
    assert home.tsiv.calls.call and not other.got("talking")
    lasting(home)
    soon(lambda: home.tsiv.calls.call is None)


def test_phones_are_remembered_renamed_and_removed(home, store):
    phone = home.phone(name="  Maria\u2019s   phone " + "x" * 90)
    row = home.phones.lines.rows()[0]
    assert row["here"] and len(row["name"]) <= 30
    home.phones.lines.rename(row["id"], "Maria's phone")
    assert soon(lambda: phone.got("named"))["name"] == "Maria's phone"
    assert home.a.handle("call Maria's phone").text == "Calling Maria's phone."
    phone.press("decline")
    soon(lambda: home.tsiv.calls.call is None)
    home.phones.lines.remove(row["id"])
    soon(lambda: phone.got("removed") and phone.closed)
    assert home.phones.lines.rows() == []


@pytest.mark.parametrize("said, words, at", [
    ("call me in 20 minutes", "You asked me to call you.", 1200), ("call me in 20 minutes and say get up and shower", "Get up and shower.", 1200),
    ("call my phone in an hour and tell me the food is ready", "The food is ready.", 3600),
    ("call me in 10 minutes and remind me to feed the cat", "Don't forget to feed the cat.", 600)])
def test_calls_at_a_time(said, words, at, store):
    from cheddar.routines import Routines
    a = Assistant(store)
    r = Routines(a, None, lambda *x, **k: None, lambda m: None, clock=lambda: 1_800_000_000.0)
    made = r.understand(said)
    assert made["steps"] == [{"call": words}] and made["when"]["at"] == pytest.approx(1_800_000_000 + at, abs=61)


@pytest.mark.parametrize("said, kind", [("wake me up by phone at 7", "once"), ("wake me up at 7 with a call", "once"), ("call me every weekday at 8 and wake me up", "time"),
                                        ("call me when you see a stranger", None)])
def test_other_ways_to_say_when(said, kind, store):
    from cheddar.routines import Routines
    a = Assistant(store)
    r = Routines(a, None, lambda *x, **k: None, lambda m: None)
    made = r.understand(said)
    assert made and "call" in made["steps"][0] and (kind is None or made["when"]["kind"] == kind and "Time to get up" in made["steps"][0]["call"])
    assert "call your phone" in r.does({"steps": made["steps"]})


def test_an_ordinary_alarm_stays_one(store):
    from cheddar.routines import Routines
    r = Routines(Assistant(store), None, lambda *x, **k: None, lambda m: None)
    assert r.understand("wake me up at 7")["sort"] == "alarm" and r.understand("wake me up at 7:30 every weekday")["steps"][0].keys() == {"say"}


def test_calls_uses_the_same_time_to_ring():
    assert handset.RING_FOR > calls.RING_FOR


# -- the page ----------------------------------------------------------------------------------------------------------------------


def test_the_page_shows_and_changes_all_of_it(home):
    from test_server import Client
    web = Client(home.app)
    phone = home.phone()
    status, state = web("GET", "/api/ringing")
    assert status == 200 and state["friends"] and not state["guard"] and state["pair"] == ""
    assert [p["name"] for p in state["people"]] == ["Cheddar", "Home", "Fame"]
    number = state["phones"][0]["id"]
    assert web.post("/api/ringing/test", {"id": number})[1]["text"] == "It's ringing."
    assert soon(lambda: phone.got("ring"))["loud"]
    phone.press("decline")
    web.post("/api/ringing/rename", {"id": number, "name": "Maria's phone"})
    web.post("/api/ringing/choose", {"friends": False, "guard": True})
    home.app.open_at("home.example.ts.net")
    state = web("GET", "/api/ringing")[1]
    assert state["phones"][0]["name"] == "Maria's phone" and not state["friends"] and state["guard"]
    assert state["pair"] == f"cheddar://pair?host=home.example.ts.net&key={home.app.key}"
    web.post("/api/ringing/remove", {"id": number})
    assert web("GET", "/api/ringing")[1]["phones"] == []
    assert web.post("/api/ringing/test", {"id": number})[0] == 409
    for path in ("/phone", "/phone.js", "/line.js", "/tools-ringing.js"):
        assert web("GET", path)[0] == 200
