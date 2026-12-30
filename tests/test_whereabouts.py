"""Places, trips and the GPS layer of the guard. All coordinates are made up, near 0,0."""

from datetime import datetime
from types import SimpleNamespace

import pytest

from cheddar import CheddarError, handset, unlocking, whereabouts
from cheddar.commands import Assistant, Voice
from cheddar.tools import Kit

PHONE, OTHER = "a" * 16, "b" * 16
HOME, DAPHNE, FAR = (0.0, 0.0), (0.0, 0.05), (0.0, 0.2)         # 5.6 km and 22 km away
START = datetime(2026, 12, 7, 18, 0).timestamp()                # a Monday


class Now:
    t = START

    def __call__(self):
        return self.t


class House:
    def __init__(self):
        self.faces_now, self.watchers, self.rooms, self.faces = set(), [1], [], None

    def seen_lately(self, name):
        return name in self.faces_now


@pytest.fixture
def w(store):
    a, now = Assistant(store), Now()
    said, sent, notes = [], [], []
    kit = Kit(lambda words, quiet=False: said.append(words), lambda words, page="": sent.append(words), lambda: None, None, notes.append, lambda: False, lambda: False)
    lines = handset.Lines(store, None)
    a.tools.phones = SimpleNamespace(lines=lines, last=None)
    a.tools.whereabouts = part = whereabouts.Whereabouts(a, kit, now)
    lines._keep(PHONE, name="Tsiv's phone", app="android", at=0)
    part.share(PHONE, True)

    def go(where, minutes=0, phone=PHONE, accuracy=20):
        """Time goes by, and the phone says where it is, twice as a phone does."""
        now.t += minutes * 60
        for _ in range(3):
            part.seen(phone, *where, accuracy, now.t)
            now.t += 60
    part.go, part.now, part.said, part.sent, part.notes = go, now, said, sent, notes
    part.say = lambda words, voice=None: a.handle(words, voice).text
    part.home = lambda: (go(HOME), part.save("home"))
    return part


def drive(w, to, minutes):
    """Leaves, is on the way, arrives."""
    w.go((0.0, 0.01))
    w.now.t += (minutes - 3) * 60
    w.go(to)


def test_distances():
    assert round(whereabouts.metres((0, 0), (0, 1)) / 1000) == 111
    assert whereabouts.spoken(75) == "1 hour and 15 minutes" and whereabouts.spoken(0.2) == "1 minute"
    assert {whereabouts.plain(n) for n in ("Daphne's house", "daphne's", "Daphne", "my friend Daphne's place")} == {"daphne"}
    assert whereabouts.at("home") == "at home" and whereabouts.at("gym") == "at the gym" and whereabouts.at("Daphne's") == "at Daphne's"


def test_a_trip_to_a_place_that_is_new(w):
    """The user's own words: I'm going to Daphne's, mark how many minutes it takes me."""
    assert w.home()[1] == "Okay, this is home."
    said = w.say("I'm going to Daphne's, mark how many minutes it takes me")
    assert said == "Okay, I'll time it. I don't know where that is yet, so say I'm at Daphne's when you're there."
    drive(w, DAPHNE, 20)
    assert w.say("I'm at Daphne's").startswith("Okay, this is Daphne's. It took you 2")
    ways = w.ways.rows()
    assert len(ways) == 1 and (ways[0]["from"], ways[0]["to"]) == ("home", "Daphne's") and 19 <= ways[0]["minutes"] <= 24


def test_it_remembers_where_they_stopped(w):
    w.home()
    w.say("I'm going to Daphne's house")
    drive(w, DAPHNE, 20)
    for _ in range(4):
        w.go(DAPHNE)
    assert w.places.rows()[0]["name"] == "Daphne's" and "I'll remember that place" in w.sent[-1] and w.spots[PHONE].place == "Daphne's"


def test_every_trip_counts(w):
    w.home()
    w.go(DAPHNE)
    w.save("Daphne's")
    for minutes in (20, 30, 22):
        w.go((0.0, 0.02))
        w.go(HOME, 15)
        w.now.t += 600
        drive(w, DAPHNE, minutes)
    usual, enough, way = w.takes("Daphne's")
    assert way == "often" and 19 <= usual <= 24 and 28 <= enough <= 32 and not w.sent
    assert w.say("how long does it take to get to Daphne's").startswith("Usually 2")


def test_driving_past_is_no_visit(w):
    w.home()
    w.places.add({"name": "gym", "lat": 0.0, "lon": 0.02})
    w.places.add({"name": "Daphne's", "lat": DAPHNE[0], "lon": DAPHNE[1]})
    w.seen(PHONE, 0.0, 0.01, 10, w.now.t + 1)
    for lon in (0.012, 0.02, 0.03):
        w.now.t += 60
        w.seen(PHONE, 0.0, lon, 10, w.now.t)
    w.go(DAPHNE, 5)
    assert [x["to"] for x in w.ways.rows()] == ["Daphne's"]


def test_one_wrong_look_is_not_leaving(w):
    w.home()
    w.seen(PHONE, 0.0, 0.02, 60, w.now.t)
    w.now.t += 60
    w.go(HOME)
    assert w.spots[PHONE].place == "home" and not w.spots[PHONE].left
    w.seen(PHONE, 0.0, 0.5, 900, w.now.t)                       # it doesn't know
    w.seen(PHONE, 0.0, 0.5, 10, w.now.t - 90_000)               # from yesterday
    assert w.spots[PHONE].where == HOME


def _known(w, minutes=20, **more):
    w.home()
    w.places.add({"name": "Daphne's", "lat": DAPHNE[0], "lon": DAPHNE[1]})
    for d in range(1, 4):
        w.ways.add({"from": "home", "to": "Daphne's", "minutes": minutes, "began": START - d * 7 * 86_400})


@pytest.mark.parametrize("said", ["remind me to leave so I'm at Daphne's at 8", "I want to be at Daphne's at 8", "I'm going to Daphne's at 8", "I have to be at Daphne's house at 8 pm",
                                  "tell me when to leave for Daphne's at 8", "when should I leave for Daphne's at 8", "get me to Daphne's by 8", "remind me to leave for Daphne's at 8 tonight"])
def test_when_to_leave(w, said):
    _known(w)
    assert w.say(said) == "It takes about 20 minutes, so I'll tell you to leave at 7:35 PM."
    w.tick()
    assert not w.said
    w.now.t = datetime(2026, 12, 7, 19, 26).timestamp()
    w.go(HOME)
    w.now.t = datetime(2026, 12, 7, 19, 29).timestamp()
    w.tick()
    w.tick()
    assert w.said == ["In 6 minutes you have to leave for Daphne's."] == w.sent
    w.now.t = datetime(2026, 12, 7, 19, 35).timestamp()
    w.tick()
    w.tick()
    assert w.said[1:] == ["Time to leave for Daphne's, to be there at 8:00 PM."] and not w.plans.rows()


def test_who_left_already_hears_nothing(w):
    _known(w)
    w.say("I want to be at Daphne's at 8")
    w.now.t = datetime(2026, 12, 7, 19, 10).timestamp()
    w.go((0.0, 0.02))
    w.now.t = datetime(2026, 12, 7, 19, 40).timestamp()
    w.tick()
    assert not w.said and not w.plans.rows()


def test_on_week_days(w):
    _known(w)
    assert w.say("I have to be at Daphne's at 9 every weekday") == "It takes about 20 minutes, so I'll tell you to leave at 8:35 AM tomorrow."
    for day in (8, 9):
        w.now.t = datetime(2026, 12, day, 8, 36).timestamp()
        w.tick()
        w.tick()
    assert len(w.said) == 2 and w.plans.rows()
    w.now.t = datetime(2026, 12, 12, 8, 36).timestamp()         # a Saturday
    w.tick()
    assert len(w.said) == 2 and "on Monday" in w.state()["plans"][0]["leave"]


def test_at_the_usual_time(w):
    _known(w)
    assert w.say("remind me to leave for Daphne's at the same time tomorrow") == "It takes about 20 minutes, so I'll tell you to leave at 6:00 PM tomorrow."


def test_what_is_not_a_place(w):
    w.home()
    for said in ("I'm going to sleep", "I'm going to bed", "I'm going to be late", "I'm off to a party", "I'm at the end of my patience", "I need to be quiet at 8"):
        w.say(said)
        assert not w.spots[PHONE].heading, said
    assert [r["name"] for r in w.places.rows()] == ["home"] and not w.plans.rows()


def test_without_gps(w):
    w.share(PHONE, False)
    assert "Switch on GPS" in w.say("I'm going to Daphne's and time how long it takes")
    w._told(SimpleNamespace(id=PHONE), {"lat": 1, "lon": 1, "accuracy": 5, "at": w.now.t})
    assert not w.spots


def test_nonsense_from_a_phone(w):
    for bad in ({}, {"lat": "x"}, {"lat": float("nan"), "lon": 0, "accuracy": 1, "at": w.now.t}, {"lat": 95, "lon": 0, "accuracy": 1, "at": w.now.t}, {"lat": None, "lon": [], "accuracy": 1, "at": 1}):
        w._told(SimpleNamespace(id=PHONE), bad)
    assert not w.spots


def test_ghost_mode_and_forgetting(w):
    w.home()
    w.a.store.ghost = True
    w.go(DAPHNE)
    assert w.spots[PHONE].place == "home"
    w.a.store.ghost = False
    from cheddar import pocket
    w.a.store.forget_everything()
    pocket.forget(w.a)
    assert not w.places.rows() and not w.spots


def test_where_things_are(w):
    w.home()
    assert w.say("where am I") == "You're at home."
    w.go(DAPHNE)
    assert "6 kilometres from home" in w.say("where am i") and "out" in w.say("where is my phone")
    assert w.say("which places do you know") == "I know home."
    assert w.say("forget the place gym") != "Okay." and w.say("forget the place home") == "I forgot where home is."


def test_strangers_cannot_ask(w, monkeypatch):
    _known(w)
    monkeypatch.setattr(w.a.store, "people", lambda: [("tsiv", None)])
    for said in ("where is my phone", "I'm going to Daphne's", "I want to be at Daphne's at 8", "forget the place Daphne's"):
        w.go(DAPHNE) if said.startswith("where") else None
        assert "recognise your voice" in w.say(said, Voice(object()))


# -- the guard ---------------------------------------------------------------------------------------------------------------------------------


def test_the_guard_follows_the_phones(w):
    guard = lambda: w.a.store.get_state("guard", False)
    with pytest.raises(CheddarError, match="where home is"):
        w.switch("guard", True)
    w.home()
    w.switch("guard", True)
    w.a.tools.phones.lines._keep(OTHER, name="Fame's phone", app="iphone", at=0)
    w.share(OTHER, True)
    w.go(HOME, phone=OTHER)
    w.go(DAPHNE)
    assert not guard()                      # the other phone is still there
    w.go(FAR, phone=OTHER)
    assert guard() and w.sent == ["Everyone left, so the guard is on."]
    w.go(HOME, phone=OTHER)
    assert not guard() and "guard is off" in w.notes[-1]


def test_the_guard_stays_as_somebody_wants_it(w):
    guard = lambda: w.a.store.get_state("guard", False)
    w.home()
    w.switch("guard", True)
    w.go(FAR)
    w.a.store.set_state("guard", False)     # switched off from the phone, for a guest
    w.go(FAR)
    w.tick()
    assert not guard()
    w.go(HOME)
    w.a.store.set_state("guard", True)      # switched on by hand
    w.go(FAR)
    w.go(HOME)
    assert guard()


def test_somebody_i_know_is_still_there(w):
    w.home()
    w.switch("guard", True)
    w.a.house, w.a.routines = House(), SimpleNamespace(_seen_names=lambda now: ({"fame"}, False, 1))
    w.go(FAR)
    assert not w.a.store.get_state("guard", False)


def test_the_phone_rings_when_everyone_is_away(w):
    w.home()
    w.switch("call", True)
    assert not w.calls()
    w.go(FAR)
    assert w.calls()


def test_a_face_without_its_phone(w):
    w.home()
    w.a.store.set_state("owner", "tsiv")
    w.a.house = House()
    w.a.house.faces_now = {"tsiv"}
    w.switch("face", True)
    seen = Voice(object())
    assert w.a.is_owner(seen) and w.a.is_the_owner(seen)
    w.go(FAR)
    assert not w.a.is_owner(seen) and not w.a.is_the_owner(seen) and w.a.is_owner(None)
    w.tick()
    w.tick()
    assert len(w.sent) == 1 and w.sent[0].startswith("I see Tsiv's face at home, but Tsiv's phone is on the way.")
    w.now.t += 3600                         # it may have come home without telling
    assert w.a.is_owner(seen)


def test_unlocking_needs_the_phone(w):
    w.home()
    w.a.tools.unlock = SimpleNamespace(open=lambda: "Unlocked.")
    w.go(FAR)
    assert unlocking.unlock(w.a) == "Unlocked."
    w.switch("near", True)
    with pytest.raises(CheddarError, match="near home"):
        unlocking.unlock(w.a)
    assert "near home" in w.say("unlock my computer")
    assert unlocking.unlock(w.a, seen=True) == "Unlocked."
    w.go(HOME)
    assert unlocking.unlock(w.a) == "Unlocked."
    w.now.t += 3600
    with pytest.raises(CheddarError):
        unlocking.unlock(w.a)
