import time
from types import SimpleNamespace

import numpy as np
import pytest

from cheddar import gaming
from cheddar.gaming import Gaming, is_game
from cheddar.gestures import HELD, Gestures, Held, sign_of
from cheddar.store import Store


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path)
    yield store
    store.close()


def hand(straight, thumb, turned=0.0):
    """21 points of a hand that points up, with these fingers stretched and the thumb in this direction."""
    points = np.zeros((21, 2))
    for f, x in enumerate((-0.35, 0.0, 0.3, 0.6)):
        base = np.array([x, -1.0])
        reach = (0.45, 0.8, 1.05) if f in straight else (0.35, 0.05, -0.1)
        points[5 + 4 * f] = base
        for joint, up in enumerate(reach):
            points[6 + 4 * f + joint] = base + [0, -up]
    points[1], points[2] = (-0.3, -0.2), (-0.5, -0.4)
    points[3], points[4] = points[2] + np.array(thumb) * 0.4, points[2] + np.array(thumb) * 0.8
    c, s = np.cos(turned), np.sin(turned)
    return points @ np.array([[c, s], [-s, c]]) * 100 + 300


ALL = (0, 1, 2, 3)


def test_an_open_palm():
    assert sign_of(hand(ALL, (-1, -0.6))) == "palm"
    assert sign_of(hand(ALL, (-1, -0.6), np.pi / 2)) is None       # sideways: reaching for something
    assert sign_of(hand((0, 1), (-0.2, -0.2))) is None
    assert sign_of(hand((), (-0.1, 0.1))) is None                  # a fist


def test_thumbs():
    # A thumbs up is a fist turned on its side, so in the hand's own frame the thumb goes sideways.
    assert sign_of(hand((), (-1, 0), np.pi / 2)) == "up"
    assert sign_of(hand((), (-1, 0), -np.pi / 2)) == "down"
    assert sign_of(hand((), (-1, 0))) is None
    assert sign_of(hand((0,), (-1, 0), np.pi / 2)) is None


def test_no_hand_at_all():
    assert sign_of(np.zeros((21, 2))) is None


def test_a_sign_has_to_be_held():
    held, at = Held(), np.array([10.0, 10.0])
    sign = lambda name, where=at: [(name, where, 5.0)]
    assert held.see(sign("palm"), 0) is None
    assert held.see(sign("palm"), HELD - 0.1) is None
    assert held.see(sign("palm"), HELD) == "palm"
    assert held.see(sign("palm"), HELD + 0.1) is None        # it doesn't count twice
    held = Held()
    held.see(sign("palm"), 0)
    held.see(sign("palm", at + 40), 0.4)            # waving
    assert held.see(sign("palm"), 0.8) is None
    held = Held()
    held.see(sign("up"), 0)
    held.see([], 0.5)
    assert held.see(sign("up"), 0.9) is None


class Hand:
    def __init__(self):
        self.playing_since, self.paused, self.did = 0.0, False, []

    def do(self, action):
        self.did.append(action)
        self.paused = action["way"] == "pause"
        return "Paused."


@pytest.fixture
def me(store):
    camera = SimpleNamespace(name="desk", people=[(0.2, 0.2, 0.8, 1.0)], dark=False, current=lambda: np.zeros((480, 640, 3), np.uint8))
    a = SimpleNamespace(store=store, house=SimpleNamespace(working=[camera]), calls=None, routines=SimpleNamespace(ringing=None), pending=None, hands=Hand(),
                        said=[], told=[])
    a.handle = lambda words: a.said.append(words) or SimpleNamespace(spoken="Okay.")
    a.announce = a.told.append
    signs = Gestures(a)
    signs.model = SimpleNamespace(signs=lambda crop: a.shown)
    a.shown, a.signs = [], signs
    return a


def show(me, sign):
    me.shown, now = [(sign, np.array([100.0, 100.0]), 50.0)], time.time()
    return [r for r in (me.signs.look(now + i * 0.2) for i in range(6)) if r]


def test_nothing_happens_when_nothing_waits_for_a_sign(me):
    me.signs.model = None       # it isn't even looked for
    assert me.signs.meaning() == {} and show(me, "palm") == []


def test_a_palm_pauses_the_music_and_plays_it_again(me):
    me.hands.playing_since = time.time() - 60
    assert show(me, "palm") == ["pause"]
    me.signs.held.clear()
    assert show(me, "palm") == ["play"]
    assert [a["way"] for a in me.hands.did] == ["pause", "play"]
    assert show(me, "up") == []


def test_yes_and_no_to_a_question(me):
    me.pending = ("do", time.time() + 30, [])
    assert show(me, "up") == ["yes"]
    assert show(me, "down") == ["no"]
    assert me.said == ["yes", "no"]


def test_a_thumb_never_deletes_anything(me):
    me.pending = ("forget everything", time.time() + 30, None)
    assert show(me, "up") == [] and me.said == []


def test_calls_and_alarms(me):
    me.calls = SimpleNamespace(call=SimpleNamespace(state="ringing"))
    assert show(me, "up") == ["answer"]
    assert show(me, "down") == ["decline"]
    me.calls.call.state = "talking"
    assert me.signs.meaning() == {}
    me.calls, me.routines.ringing = None, {"id": "a"}
    assert show(me, "palm") == ["stop"]


def test_signs_can_be_switched_off(me):
    me.hands.playing_since = time.time()
    me.store.set_state("gestures", False)
    assert me.signs.meaning() == {}
    me.store.set_state("gestures", True)
    me.store.ghost = True
    assert me.signs.meaning() == {}


# -- games --------------------------------------------------------------------------------------------------------------

STEAM = r"D:\SteamLibrary\steamapps\common\Hades\Hades.exe"


def test_what_is_a_game():
    assert is_game(STEAM) and is_game(r"C:\Riot Games\VALORANT\live\VALORANT.exe") and is_game(r"C:\Games\old.exe", whole_screen=True)
    assert not is_game(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    assert not is_game(r"C:\Riot Games\Riot Client\RiotClientServices.exe") and not is_game(r"C:\Program Files (x86)\Steam\steamapps\common\wallpaper_engine\wallpaper64.exe")
    assert not is_game("") and not is_game(None, True)


def test_a_game_starts_and_ends(store):
    now, front, heard = [1000.0], [None], []
    games = Gaming(store, heard.append, lambda: front[0], lambda: now[0])
    games.tick()
    front[0] = (STEAM, True)
    games.tick()
    assert games.on and heard == [True]
    front[0], now[0] = (r"C:\chrome.exe", False), 1010.0
    games.tick()
    assert games.on         # only looking something up
    now[0] = 1000 + gaming.ENDS + 1
    games.tick()
    assert not games.on and heard == [True, False]


def test_saying_it_counts_until_the_next_game(store):
    now, front, heard = [1000.0], [None], []
    games = Gaming(store, heard.append, lambda: front[0], lambda: now[0])
    games.switch(True)
    games.tick()
    assert games.on and heard == [True]
    games.switch(False)
    front[0] = (STEAM, False)
    games.tick()
    assert games.on
    games.switch(False)
    games.tick()
    assert not games.on
    store.set_state("gaming by itself", False)
    games.forced = None
    assert not games.on
