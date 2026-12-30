"""Whose face counts as the owner's: the owner's own, and that of anybody they gave bypass."""

import datetime
import time

import numpy as np
import pytest
from conftest import voice
from test_api import ok, web  # noqa: F401
from test_people import LEFT, MARIA, TSIV, rooms  # noqa: F401

from cheddar.commands import Voice

GUEST = Voice(object())


class House:
    """Fame's place. `sees`: whose faces a camera recognised just now."""
    rooms, watchers, faces = [], [], None

    def __init__(self, store):
        self.store, self.sees = store, ()

    def seen_lately(self, name):
        return name in self.sees

    def remove_face(self, name):
        return self.store.remove_face(name)


@pytest.fixture
def fame(cheddar, store):
    """Fame's Cheddar: Fame is the owner, and it knows Tsiv's face."""
    store.add_face("fame", MARIA)
    store.add_face("tsiv", TSIV)
    store.set_state("owner", "fame")
    cheddar.house = House(store)
    return cheddar


def say(a, words, who=None, sees=()):
    a.house.sees = sees
    return a.handle(words, who).text


def test_a_face_with_bypass_counts_as_the_owner(fame):
    fame.house.sees = ("tsiv",)
    assert not fame.is_owner(GUEST)
    assert say(fame, "Tsiv is bypass", GUEST, ["fame"]) == "Okay, Tsiv counts as my owner now, like you."
    fame.house.sees = ("tsiv",)
    assert fame.is_owner(GUEST) and not fame.is_the_owner(GUEST)
    fame.house.sees = ()
    assert not fame.is_owner(GUEST)
    fame.house.sees = ("maria",)
    assert not fame.is_owner(GUEST)


@pytest.mark.parametrize("words", ["Tsiv is bypass", "tsiv is now bypass", "Tsiv has bypass", "give Tsiv bypass", "make Tsiv bypass", "Tsiv counts as my owner",
                                   "Tsiv also counts as your owner", "Tsiv can count as an owner too", "let Tsiv's face count as mine", "Tsiv's face counts as the owner's"])
def test_ways_to_say_it(fame, words):
    assert "counts as my owner now" in say(fame, words)
    assert list(fame.bypassed()) == ["tsiv"]


@pytest.mark.parametrize("words", ["Tsiv is not bypass any more", "Tsiv isn't bypass", "Tsiv is no longer bypass", "take bypass away from Tsiv", "remove Tsiv's bypass", "no more bypass for Tsiv",
                                   "Tsiv doesn't count as my owner any more", "Tsiv is not my owner"])
def test_it_can_be_taken_away(fame, words):
    fame.set_bypass("tsiv", True)
    assert say(fame, words, GUEST, ["fame"]) == "Okay, Tsiv doesn't have bypass any more."
    assert not fame.bypassed()
    assert say(fame, words) == "Tsiv doesn't have bypass."


def test_only_the_owner_gives_it_or_takes_it_away(fame, store):
    refused = "Only Fame can let somebody else count as my owner"
    assert refused in say(fame, "Tsiv is bypass", GUEST, ["tsiv"])
    fame.set_bypass("tsiv", True)
    store.add_face("eve", np.eye(128, dtype=np.float32)[4])
    assert refused in say(fame, "Eve is bypass", GUEST, ["tsiv"])                      # who only counts as one can't make more of them
    assert "Only Fame can take that away" in say(fame, "Tsiv is not bypass", GUEST, ["tsiv"])
    assert list(fame.bypassed()) == ["tsiv"]
    assert "Fame is my owner" in say(fame, "Fame is not bypass")


def test_a_voice_with_bypass_alone_cannot_give_a_face_rights(fame, store):
    store.enroll("sam", "bypass", voice(seed=5).embedding)
    sam = voice("sam", "bypass", seed=5)
    assert "Only Fame can" in say(fame, "Tsiv is bypass", sam)
    store.set_state("voice_is_enough", True)
    assert "Only Fame can" in say(fame, "Tsiv is bypass", sam)
    assert fame.is_owner(sam) and not fame.is_the_owner(sam)
    store.enroll("fame", "bypass", voice(seed=6).embedding)
    assert "counts as my owner now" in say(fame, "Tsiv is bypass", voice("fame", "bypass", seed=6))


def test_nobody_gets_it_before_there_is_an_owner(fame, store):
    store.set_state("owner", "")
    assert "don't know whose face" in say(fame, "Tsiv is bypass", GUEST, ["tsiv", "fame"])
    assert "counts as my owner now" in say(fame, "Tsiv is bypass")                      # typed at this computer


def test_a_name_without_a_face(fame):
    assert say(fame, "Sam is bypass") == "I don't know Sam yet. Say: remember Sam's face. Then say this again."
    assert not fame.bypassed()


def test_a_known_voice_gets_both(fame, store):
    store.enroll("tsiv", "trusted", voice(seed=2).embedding)
    say(fame, "Tsiv is bypass")
    assert [(n, t) for n, t, _ in store.people()] == [("tsiv", "bypass")] and list(fame.bypassed()) == ["tsiv"]
    assert "doesn't have bypass any more" in say(fame, "Tsiv is not bypass any more")
    assert [(n, t) for n, t, _ in store.people()] == [("tsiv", "trusted")] and not fame.bypassed()
    say(fame, "Tsiv is bypass")
    assert say(fame, "Tsiv is trusted") == "Okay, Tsiv is trusted now." and not fame.bypassed()


def test_a_voice_without_a_face_says_what_is_missing(fame, store):
    store.enroll("sam", "trusted", voice(seed=5).embedding)
    assert say(fame, "Sam is bypass") == "Okay, Sam is bypass now, by voice. For their face to count too, say: remember Sam's face. Then say this again."
    assert not fame.bypassed()
    assert "when I know Sam's face" in say(fame, "Sam is bypass for 3 hours")


def test_only_for_a_while(fame, store, monkeypatch):
    store.enroll("tsiv", "trusted", voice(seed=2).embedding)
    assert "like you, until" in say(fame, "Tsiv is bypass for 3 hours")
    assert fame.bypassed()["tsiv"] == pytest.approx(time.time() + 3 * 3600, abs=5)
    assert store.people()[0][1] == "trusted"                                            # a voice keeps what it had
    fame.house.sees = ("tsiv",)
    assert fame.is_owner(GUEST)
    now = time.time()
    monkeypatch.setattr("cheddar.commands.time.time", lambda: now + 3 * 3600 + 10)
    assert not fame.is_owner(GUEST) and not fame.bypassed()


@pytest.mark.parametrize("words, now, end, spoken", [
    ("today", (2026, 12, 29, 15), (2026, 12, 30, 0), "midnight"),
    ("tonight", (2026, 12, 29, 20), (2026, 12, 30, 6), "6:00 AM tomorrow"),
    ("tonight", (2026, 12, 29, 2), (2026, 12, 29, 6), "6:00 AM"),
    ("until tomorrow", (2026, 12, 29, 15), (2026, 12, 31, 0), "the end of tomorrow"),
    ("until sunday", (2026, 12, 29, 15), (2027, 1, 4, 0), "the end of Sunday"),
    ("until 11", (2026, 12, 29, 15), (2026, 12, 29, 23), "11:00 PM"),
    ("until tomorrow at 9", (2026, 12, 29, 15), (2026, 12, 30, 9), "9:00 AM tomorrow"),
    ("until midnight", (2026, 12, 29, 15), (2026, 12, 30, 0), "midnight"),
    ("for 2 days", (2026, 12, 29, 15), (2026, 12, 31, 15), "3:00 PM on Thursday"),
    ("for 2 weeks", (2026, 12, 29, 15), (2027, 1, 12, 15), "3:00 PM on 12 January"),
])
def test_until_when(fame, monkeypatch, words, now, end, spoken):
    now = datetime.datetime(*now)

    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(*now.timetuple()[:5])

    class Day(datetime.date):
        @classmethod
        def today(cls):
            return now.date()
    monkeypatch.setattr("cheddar.commands.datetime.datetime", Clock)
    monkeypatch.setattr("cheddar.commands.datetime.date", Day)
    monkeypatch.setattr("cheddar.commands.time.time", now.timestamp)
    assert say(fame, f"Tsiv is bypass {words}") == f"Okay, Tsiv counts as my owner now, like you, until {spoken}."
    assert datetime.datetime.fromtimestamp(fame.bypassed()["tsiv"]) == datetime.datetime(*end)


def test_forgetting_the_face_takes_the_rights_with_it(fame, store):
    fame.set_bypass("tsiv", True)
    assert "forgotten" in say(fame, "forget Tsiv's face")
    store.add_face("tsiv", TSIV)                                                        # somebody else may have that name one day
    assert not fame.bypassed()
    say(fame, "forget Fame's face")
    assert store.get_state("owner", "") == ""


def test_everything_forgotten_is_also_who_the_owner_was(fame, store):
    fame.set_bypass("tsiv", True)
    store.forget_everything()
    assert not fame.bypassed() and store.get_state("owner", "") == ""


def test_who_has_it(fame, store):
    assert say(fame, "who is bypass") == "Fame is my owner."
    fame.set_bypass("tsiv", True)
    store.enroll("sam", "bypass", voice(seed=5).embedding)
    assert say(fame, "who has bypass") == "Fame is my owner. Tsiv counts as one too. Sam has bypass by voice."


def test_what_it_says_when_it_sees_nobody_who_may(fame):
    from cheddar import CheddarError
    fame.set_bypass("tsiv", True)
    fame.house.sees = ()
    with pytest.raises(CheddarError, match="I only do that for Fame or Tsiv, and I don't see any of them right now"):
        fame._need_owner(GUEST, "do that")


def test_nobody_adds_their_own_looks_to_a_face_with_rights(rooms, store):  # noqa: F811
    a = rooms.assistant
    store.add_face("tsiv", TSIV)
    a.set_bypass("tsiv", True)
    rooms.house._spread_faces()
    rooms.now = time.time() - 5
    rooms.people("bedroom", {LEFT: MARIA})
    rooms.say("remember Tsiv's face")
    assert "only add to it when I recognise it" in a.handle("yes, remember my face", voice()).text
    assert len(store.faces()["tsiv"]) == 1
    rooms.people("bedroom", {LEFT: TSIV})
    rooms.say("remember Tsiv's face")
    assert "Thanks, Tsiv" in a.handle("yes, remember my face", voice()).text


def test_a_real_camera_decides(rooms, store):  # noqa: F811
    """From the picture to the permission: Tsiv is seen, Tsiv may; Tsiv left, nobody may."""
    from test_actions import FakeComputer

    from cheddar.actions import Hands
    a = rooms.assistant
    a.hands = Hands(store, FakeComputer(), sleep=lambda s: None)
    store.add_face("fame", MARIA)
    store.add_face("tsiv", TSIV)
    store.set_state("owner", "fame")
    rooms.house._spread_faces()
    rooms.now = time.time() - 5
    rooms.people("bedroom", {LEFT: TSIV})
    assert "don't see Fame's face" in a.handle("turn off the main pc", GUEST).text
    rooms.say("Tsiv is bypass")
    assert a.handle("turn off the main pc", GUEST).text == "Turn off the main pc? Say yes and I will."
    a.handle("no", GUEST)
    for room in rooms.house.rooms:
        room.recognised_at = {n: at - 60 for n, at in room.recognised_at.items()}
    assert "for Fame or Tsiv" in a.handle("turn off the main pc", GUEST).text and a.pending is None


def test_questions_are_not_about_bypass(fame):
    for words in ("what is bypass", "this is bypass", "it is bypass", "everyone is bypass"):
        say(fame, words)
    assert not fame.bypassed()


def test_the_switch_on_the_settings_page(web, store):  # noqa: F811
    store.add_face("fame", MARIA)
    store.add_face("tsiv", TSIV)
    store.set_state("owner", "fame")
    face = lambda name: next(f for f in ok(web("GET", "/api/settings"))["faces"] if f["name"] == name)
    assert (face("Tsiv")["bypass"], face("Tsiv")["until"]) == (False, "")
    ok(web.post("/api/face/bypass", {"name": "Tsiv", "on": True}))
    assert (face("Tsiv")["bypass"], face("Tsiv")["until"]) == (True, "")
    ok(web.post("/api/face/bypass", {"name": "Tsiv", "on": True, "hours": 3}))
    assert face("Tsiv")["bypass"] and face("Tsiv")["until"]
    ok(web.post("/api/face/bypass", {"name": "Tsiv", "on": False}))
    assert not face("Tsiv")["bypass"]
    assert web.post("/api/face/bypass", {"name": "nobody", "on": True})[0] == 404
    assert web.post("/api/face/bypass", {"name": "Tsiv"})[0] == 400
    for hours in (-1, "3", True, 1e9, 2.5):
        assert web.post("/api/face/bypass", {"name": "Tsiv", "on": True, "hours": hours})[0] == 400, hours
