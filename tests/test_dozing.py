"""Falling asleep: generated people who sit, lie and turn over, and what gets turned off."""

import datetime
from types import SimpleNamespace

import numpy as np
import pytest

from cheddar import CheddarError
from cheddar.actions import Hands
from cheddar.body import L_EAR, L_HIP, L_SHOULDER, NOSE, R_EAR, R_HIP, R_SHOULDER
from cheddar.dozing import AGAIN, Dozing, sleeps_like_this
from cheddar.lights import Lamp

NIGHT, NOON = datetime.datetime(2026, 6, 1, 23).timestamp(), datetime.datetime(2026, 6, 1, 13).timestamp()


def person(way, noise=0.0, seed=0):
    """17 joints. "up": sitting straight. "down": the head has sunk to the chest. "lying": on the side."""
    p = np.zeros((17, 3))
    p[:, 2] = 0.1
    joints = {L_SHOULDER: (360, 300), R_SHOULDER: (240, 300), L_HIP: (340, 500), R_HIP: (260, 500), L_EAR: (325, 195), R_EAR: (275, 195), NOSE: (300, 205)}
    if way == "down":
        joints.update({L_EAR: (325, 275), R_EAR: (275, 275), NOSE: (300, 300)})
    for j, (x, y) in joints.items():
        p[j] = (*((y, 400 - x / 2) if way == "lying" else (x, y)), 0.9)
    p[:, :2] += np.random.default_rng(seed).normal(0, noise, (17, 2))
    return p


def test_ways_to_lie():
    assert [sleeps_like_this(person(w)) for w in ("up", "down", "lying")] == [False, True, True]
    assert sleeps_like_this(np.zeros((17, 3))) is None


class Home:
    """One room with people, and an evening that passes."""

    def __init__(self, store, seeing, monkeypatch, at=NIGHT):
        self.now, self.n, self.people, self.said, self.lines, self.did = at, 0, ["lying"], [], [], []
        seeing.watcher.camera.frame = seeing.watcher.camera.frame[:180, :320]
        self.w, self.spoken, self.busy, self.idle, self.twitch = seeing.watcher, 0.0, False, None, False
        self.hands = Hands(store, SimpleNamespace(idle=lambda: self.idle, media=lambda way: self.did.append(("media", way))))
        self.tv, self.lamps = True, [Lamp("Ceiling", "Bedroom", "hue", "1", True), Lamp("Desk", "Bedroom", "hue", "2", False), Lamp("Stove", "Kitchen", "hue", "3", True)]
        store.set_state("tv", {"address": "10.0.0.9"})
        store.set_state("lights", {"hue": {}})
        monkeypatch.setattr(type(self.hands.tv), "known", property(lambda tv: True))
        monkeypatch.setattr(type(self.hands.tv), "is_on", property(lambda tv: self.tv))
        monkeypatch.setattr(self.hands.tv, "off", lambda: self.did.append("tv off") or setattr(self, "tv", False) or True)
        monkeypatch.setattr(self.hands.tv, "on", lambda: self.did.append("tv on") or setattr(self, "tv", True) or True)
        monkeypatch.setattr(self.hands.lights, "all", lambda fresh=False: self.lamps)
        monkeypatch.setattr(self.hands.lights, "set", lambda name, on, *more: self.did.append((name, on)) or [next(x for x in self.lamps if x.name == name)])
        body = SimpleNamespace(points=self.points)
        self.dozing = Dozing(store, seeing.house, self.hands, self.said.append, self.lines.append, lambda: self.busy, lambda: self.spoken, body, lambda: self.now)
        store.set_state("notice sleep", True)

    def points(self, frame, box):
        p = person(self.people[round(box[0] * 10) // 4], 2.0, self.n)
        self.n += 1
        if self.twitch and self.n % 4 == 0:
            p[:, 0] += 90
        return p

    def pass_(self, minutes):
        for _ in range(int(minutes * 60 / 10)):
            self.w.people = [(0.4 * i, 0.2, 0.4 * i + 0.35, 0.9) for i in range(len(self.people))]
            self.w.shared.presence.people = len(self.people)
            for _ in range(10 if self.dozing.asked else 1):
                self.now += 1 if self.dozing.asked else 10
                self.dozing.tick()


@pytest.fixture
def home(store, seeing, monkeypatch):
    return Home(store, seeing, monkeypatch)


def test_somebody_falls_asleep(home):
    home.pass_(10)
    assert not home.said, "not after ten minutes"
    home.pass_(3)
    assert home.said == ["Are you awake?"]
    home.pass_(2)
    assert home.did == [("media", "stop"), "tv off", ("Ceiling", False)], "not the lamp that was off, and not the kitchen"
    assert home.lines == ["You seemed to be asleep, so I turned off the TV and the Ceiling."]
    home.pass_(30)
    assert len(home.said) == 1
    assert home.dozing.turn_back_on() == "It's back on." and home.did[-2:] == ["tv on", ("Ceiling", True)]
    assert home.dozing.turn_back_on() is None


@pytest.mark.parametrize("way", ["down", "lying"])
def test_only_once_asked_if_they_move(home, way):
    home.people = [way]
    home.pass_(12.3)
    assert home.said
    home.twitch = True
    home.pass_(2)
    assert not home.did and not home.dozing.asked
    home.twitch = False
    home.pass_(AGAIN / 60 - 4)
    assert len(home.said) == 1
    home.pass_(15)
    assert len(home.said) == 2


def test_an_answer_counts_too(home):
    home.pass_(12.3)
    home.spoken = home.now + 1
    home.pass_(3)
    assert home.said and not home.did


def test_a_film_sitting_up_is_not_sleep(home):
    home.people = ["up"]
    home.pass_(180)
    assert not home.said


def test_restless_is_not_asleep(home):
    home.twitch = True
    home.pass_(60)
    assert not home.said


def test_somebody_else_is_awake(home):
    home.people = ["lying", "up"]
    home.pass_(60)
    assert not home.said
    home.people = ["lying", "down"]
    home.pass_(14)
    assert home.said


def test_somebody_comes_in_after_the_question(home):
    home.pass_(12.3)
    home.people = ["lying", "up"]
    home.pass_(3)
    assert home.said and not home.did


def test_by_day_only_while_something_plays(store, seeing, monkeypatch):
    home = Home(store, seeing, monkeypatch, NOON)
    home.tv = False
    home.pass_(30)
    assert not home.said, "a nap"
    monkeypatch.setattr("cheddar.actions.time.time", lambda: home.now)
    home.hands.do({"do": "media", "way": "play", "on": "here"})
    home.did.clear()
    home.pass_(3)
    assert home.said
    home.pass_(2)
    assert home.did[0] == ("media", "stop") and "stopped what was playing" in home.lines[0]
    home.dozing.turn_back_on()
    assert ("media", "play") in home.did


@pytest.mark.parametrize("change", [{"busy": True}, {"idle": 20.0}])
def test_never_in_a_game_a_call_or_at_the_computer(home, change):
    vars(home).update(change)
    home.pass_(40)
    assert not home.said


def test_off_until_switched_on_and_in_ghost_mode(home, store):
    store.set_state("notice sleep", False)
    home.pass_(20)
    store.set_state("notice sleep", True)
    store.ghost = True
    home.pass_(20)
    assert not home.said and not home.n


def test_guests_are_left_alone(home, store, monkeypatch):
    store.set_state("owner", "Kostas")
    monkeypatch.setattr(type(home.w.shared), "names", property(lambda room: ["Maria"]))
    home.pass_(20)
    assert not home.said


def test_with_somebody_in_another_room_only_the_lights_here_go_off(home, monkeypatch):
    kitchen = SimpleNamespace(cameras=[], people=1, names=[], name="kitchen")
    monkeypatch.setattr(type(home.dozing.house), "rooms", property(lambda house: [home.w.shared, kitchen]))
    home.pass_(15)
    assert home.did == [("Ceiling", False)]


def test_a_lamp_that_does_not_answer(home, monkeypatch):
    def fails(*given):
        raise CheddarError("Ceiling doesn't answer.")
    monkeypatch.setattr(home.hands.lights, "set", fails)
    home.pass_(15)
    assert home.lines == ["You seemed to be asleep, so I turned off the TV."]
