"""Packing, laundry, food that goes off, what was left open and how tidy it is: what can be said, what sounds alike and mustn't, the cameras'
part with made-up pictures, and the page."""

import re
from datetime import date, datetime, timedelta
from pathlib import Path

import cv2
import numpy as np
import pytest
from conftest import voice
from test_api import ok
from test_models import need
from test_records import web  # noqa: F401  (a fixture)

from cheddar import CheddarError, forecast, household, packet, reading, tidy, tools
from cheddar.bagwatch import BagWatch
from cheddar.commands import Assistant, Reply
from cheddar.eatfirst import day_in
from cheddar.opened import compare, edges
from cheddar.watcher import Watcher

GUIDE = Path(__file__).parent.parent / "docs" / "household.md"
NOON = datetime(2026, 12, 29, 12, 0).timestamp()


@pytest.fixture
def a(web, monkeypatch):  # noqa: F811
    """An assistant with everything in it, a clock that the test moves (`.now`), and `.heard` with what was said by itself. What isn't understood is "CLAUDE"."""
    a = web.a
    a.heard, a.phone, a.noted, a.now, a.night, a.web = [], [], [], [NOON], [False], web
    monkeypatch.setattr(a, "_ask_claude", lambda said, voice, *more: Reply("CLAUDE"))
    monkeypatch.setattr(a.hands, "do_all", lambda actions, trusted=True: "Did it.")
    kit = a.tools.household.kit
    kit.announce = lambda words, quiet=False: a.heard.append(words)
    kit.alert = lambda words, page="": a.phone.append(words)
    kit.quiet, kit.playing, kit.voice = lambda: a.night[0], lambda: False, lambda: None
    kit.show = lambda page: None
    a.house.faces, a.house.all_faces = object(), lambda frame: []
    a.tools.openings.note = a.noted.append
    a.tools.openings.pause = lambda: None
    a.tools.openings.rain = lambda at: False
    for part in (a.tools.packing, a.tools.laundry, a.tools.fresh, a.tools.openings, a.tools.tidy):
        part.clock = lambda: a.now[0]
    a.tools.packing.weather = lambda place, day: f"It will be 24 degrees and dry in {place or 'Athens'}."
    yield a
    for thread in a.tools.packing.threads:
        thread.join(5)


def say(a, *sentences, voice=None):
    return [a.handle(s, voice).text for s in sentences][-1]


def items(a):
    row = a.tools.packing.row()
    return {i["name"]: (i["packed"], i["n"]) for i in row["items"]} if row else None


def start(a, what="two t-shirts, my charger and the passport"):
    a.handle("I'm packing for Crete")
    a.pending = None
    a.handle(f"put on my packing list: {what}")


# -- packing ------------------------------------------------------------------------------------------------------------------


def test_dictating_the_list(a):
    assert say(a, "I'm packing for Crete") == "It will be 24 degrees and dry in Crete. What goes on the list?"
    assert say(a, "two t-shirts, my charger and the passport") == "Okay."
    assert items(a) == {"t-shirts": (0, 2), "charger": (0, 1), "passport": (0, 1)}
    assert say(a, "add sunscreen to the packing list") == "Okay." and "sunscreen" in items(a)
    assert say(a, "take the charger off the list") == "Okay." and "charger" not in items(a)
    assert say(a, "add sunscreen to the packing list") == "It's on the list already."


def test_nothing_is_ever_put_on_the_list_by_itself(a):
    say(a, "I'm packing for Crete")
    assert items(a) == {}


def test_listening_for_the_list_stops_at_other_talk(a):
    say(a, "I'm packing for Crete")
    assert say(a, "what time is it") != "Okay." and items(a) == {}


@pytest.mark.parametrize("told, left", [
    ("I packed the charger", {"charger": 1}), ("the passport is in the bag", {"passport": 1}), ("I put my charger and two t-shirts in my bag", {"charger": 1, "t-shirts": 2}),
    ("I packed one t-shirt", {"t-shirts": 1}), ("the passport is packed", {"passport": 1})])
def test_ticking_by_telling(a, told, left):
    start(a)
    assert say(a, told).startswith("Okay")
    assert {n: p for n, (p, _) in items(a).items() if p} == left


def test_taking_out_and_asking(a):
    start(a)
    say(a, "I put my charger and two t-shirts in my bag")
    assert say(a, "I took the charger out again") == "Okay." and items(a)["charger"] == (0, 1)
    assert say(a, "what's left to pack") == "The charger and the passport."
    assert say(a, "what's in my bag") == "Two t-shirts."
    assert say(a, "is my passport packed") == "Not yet." and say(a, "is the passport in my bag?") == "Not yet."
    assert say(a, "did I pack everything") == "You haven't packed the charger and the passport."
    assert say(a, "I'm done packing") == "You haven't packed the charger and the passport."
    say(a, "I packed the charger", "I packed the passport")
    assert say(a, "did I pack everything") == "Yes, everything." and say(a, "what's left to pack") == "Nothing, everything is packed."
    assert say(a, "is my passport packed") == "Yes."


def test_counts(a):
    start(a)
    assert say(a, "I packed one t-shirt") == "Okay, one t-shirt to go." and say(a, "is the t-shirts packed") == "One of two."
    assert say(a, "I packed the other t-shirt") == "Okay." and items(a)["t-shirts"] == (2, 2)


def test_telling_that_everything_is_packed_asks(a):
    start(a)
    assert say(a, "I packed everything").endswith("too?") and say(a, "yes") == "Okay, that's everything."
    assert all(p == n for p, n in items(a).values())


def test_the_weather_is_said_once(a):
    said = say(a, "I'm packing for Crete")
    assert said.count("24 degrees") == 1
    for sentence in ("put on my packing list: my charger", "I packed the charger", "I'm packing for Crete", "what's left to pack"):
        a.pending = None
        assert "degrees" not in say(a, sentence), sentence
    assert not any("degrees" in w for w in a.heard)


def test_the_weather_of_a_trip_in_the_calendar(a, monkeypatch):
    seen = []
    events = [{"title": "Flight", "place": "Chania, Greece", "start": NOON + 86400, "end": NOON + 90000}]
    monkeypatch.setattr(a, "agenda", type("A", (), {"between": lambda self, x, y: events, "find": lambda self, w: None})())
    monkeypatch.setattr("cheddar.household.there", lambda place, day, home: seen.append((place, day)) or "Warm.")
    household.add(a, a.tools.household.kit)   # the real weather function of the part, with the calendar
    a.tools.packing.clock = lambda: a.now[0]
    say(a, "put on my packing list: socks")
    assert a.tools.packing.began() == "Warm." and seen == [("Chania", date(2026, 12, 30))]


def test_pack_the_same_as_last_time(a):
    start(a)
    say(a, "I packed the charger", "close the packing list")
    assert say(a, "pack the same as last time").startswith("Two t-shirts, the charger and the passport.")
    assert all(p == 0 for p, _ in items(a).values())


def test_the_same_as_last_time_without_one(a):
    assert say(a, "pack the same as last time") == "I don't have an old list."


def test_leaving_with_something_left(a):
    start(a)
    say(a, "I packed two t-shirts", "I packed the charger")
    assert "You haven't packed the passport." in say(a, "I'm leaving")
    say(a, "I packed the passport")
    assert "packed" not in say(a, "I'm leaving")


LOOK_ALIKES = (
    "I put my keys in the drawer", "I took two HDMI cables", "add milk to the shopping list", "I packed my lunch", "I packed up my desk", "I put the milk in the fridge", "I put my keys on the table",
    "my keys are in the drawer", "where are my keys", "what's on the shopping list", "take milk off the shopping list", "I bought a new car", "I put my car in the wash", "I put the dishes in the washer",
    "I put the dishes in the dishwasher", "the passport office opens at 9", "I hung up the phone", "I washed my hands", "I did the dishes", "is my room clean", "how clean is the air", "how messy is politics",
    "how tidy is my code", "is the shop open", "is chrome open", "open the door", "close the window", "open youtube", "is the file open", "tell me if the store is open", "my passport expires on 3/1",
    "the alarm goes off at 7", "the offer expires on Friday", "the deal is only good until Friday", "the meeting has to go on Friday", "I ate dinner", "I finished the report", "I threw away the old list",
    "I drank coffee", "I bought him a present", "I don't have my charger", "pack it in", "what's in the box", "the laundry room is cold", "this is how it looks", "the bomb goes off tomorrow",
    "is the milk shop still open", "I took out the trash", "I put it away", "I am done with work")


def test_there_are_enough_look_alikes():
    assert len(LOOK_ALIKES) >= 30


@pytest.mark.parametrize("list_open", [False, True])
def test_look_alikes_are_left_alone(a, list_open, monkeypatch):
    if list_open:
        start(a)
    first, taken = a.tools.household.first, []

    def spy(t, v):
        reply = first(t, v)
        if reply is not None:
            taken.append((t, reply.text))
        return reply
    monkeypatch.setattr(a.tools.household, "first", spy)
    before = items(a)
    for said in LOOK_ALIKES:
        a.pending = None
        a.handle(said)
    assert not taken, taken
    assert items(a) == before and not a.tools.laundry.loads() and not a.tools.fresh.rows() and not a.tools.openings.rows()


def test_without_a_list_nothing_is_packed(a):
    for said in ("I packed my bag", "the passport is in my bag", "is my passport packed", "I'm done packing", "I took the charger out again", "no, that's not packed", "what's left"):
        a.pending = None
        say(a, said)
        assert a.tools.packing.row() is None, said


# -- the cameras and the bag ---------------------------------------------------------------------------------------------------

BAG, ITEM_AT, IN_BAG = (0.55, 0.5, 0.8, 0.8), (0.15, 0.6, 0.21, 0.66), (0.64, 0.62, 0.70, 0.68)
AT_BAG, AT_ITEM, AWAY = (0.5, 0.2, 0.7, 0.9), (0.1, 0.2, 0.3, 0.9), None


class Scene:
    """What a camera sees, look by look, through the real Watcher, World and BagWatch."""

    def __init__(self, a, watcher):
        self.a, self.w, self.now = a, watcher, NOON
        Watcher.looked = staticmethod(a.tools.packing.looked)

    def see(self, looks, item=None, person=None, bag=BAG, extra=()):
        for _ in range(looks):
            self.now += 1.0
            self.a.now[0] = self.now
            things = [("suitcase", 0.9, bag)] if bag else []
            things += [("headphones", 0.85, item)] if item else []
            things += [("person", 0.9, person)] if person else []
            self.w.detector.things = [*things, *extra]
            self.w.look(self.w.camera.frame, careful=True, now=self.now)


@pytest.fixture
def scene(a, watcher):
    watcher.camera.frame = np.full((720, 1280, 3), 130, np.uint8)
    say(a, "put on my packing list: headphones, passport")
    s = Scene(a, watcher)
    s.see(8, item=ITEM_AT)
    return s


def test_a_thing_that_goes_into_the_bag_is_ticked_and_can_be_taken_back(a, scene):
    scene.see(3, item=ITEM_AT, person=AT_ITEM)
    scene.see(4, item=IN_BAG, person=AT_BAG)
    scene.see(12, item=IN_BAG)
    assert items(a)["headphones"] == (1, 1)
    assert a.heard[0] == "Headphones, packed.", a.heard
    assert say(a, "what's in my bag") == "The headphones." and say(a, "is my headphones packed") == "I think so, I saw it go in."
    assert say(a, "no, that's not packed") in ("Okay, not packed.", "Okay.")
    assert items(a)["headphones"] == (0, 1)
    scene.see(12, item=IN_BAG)
    assert items(a)["headphones"] == (0, 1), "not again, it was told that this is wrong"


def test_the_weather_when_it_sees_somebody_start(a, scene):
    a.tools.packing._save(a.tools.packing.row(), began=False)
    scene.see(4, item=ITEM_AT, person=AT_BAG)       # somebody walks past the bag
    scene.see(5, item=ITEM_AT)
    assert not a.heard
    scene.see(15, item=ITEM_AT, person=AT_BAG)
    for thread in a.tools.packing.threads:
        thread.join(5)
    assert a.heard == ["It will be 24 degrees and dry in Athens."]


@pytest.mark.parametrize("what", ["covered", "out of sight", "carried past", "stays beside"])
def test_what_is_not_packed_is_not_ticked(a, scene, what):
    if what == "covered":
        scene.see(4, item=ITEM_AT, person=AT_ITEM)
        scene.see(20, extra=[("blanket", 0.9, (0.12, 0.55, 0.26, 0.7))])
    elif what == "out of sight":
        scene.see(30)
    elif what == "carried past":
        scene.see(3, item=ITEM_AT, person=AT_ITEM)
        for x in (0.3, 0.5, 0.62, 0.8, 0.9):
            scene.see(1, item=(x, 0.6, x + 0.06, 0.66), person=(x - 0.1, 0.2, x + 0.1, 0.9))
        scene.see(20)
    else:
        scene.see(3, item=ITEM_AT, person=AT_ITEM)
        scene.see(3, item=(0.45, 0.7, 0.51, 0.76), person=AT_BAG)
        scene.see(20, item=(0.45, 0.7, 0.51, 0.76))
    assert items(a)["headphones"] == (0, 1) and not a.heard


def test_the_same_scene_without_a_bag_or_with_two_ticks_nothing(a, scene):
    other = [("backpack", 0.9, (0.3, 0.1, 0.45, 0.4)), ("backpack", 0.9, (0.7, 0.1, 0.85, 0.4))]
    for bag, extra in ((None, ()), (None, other)):
        scene.see(8, item=ITEM_AT, bag=bag, extra=extra)
        scene.see(3, item=IN_BAG, person=AT_BAG, bag=bag, extra=extra)
        scene.see(12, item=IN_BAG, bag=bag, extra=extra)
        assert items(a)["headphones"] == (0, 1)


def test_nothing_is_watched_in_ghost_mode_or_without_a_list(a, scene):
    scene.see(3, item=ITEM_AT, person=AT_ITEM)
    a.store.ghost = True
    for n in range(20):
        a.tools.packing.looked(scene.w, scene.now + n, True, [AT_BAG])
    a.store.ghost = False
    assert items(a)["headphones"] == (0, 1) and not a.heard


def test_the_bag_watch_alone():
    """A thing that was never outside isn't packed, however long it lies there."""
    watch = BagWatch()
    for n in range(40):
        assert not watch.look(n, True, BAG, [AT_BAG] if n < 5 else [], {"x": IN_BAG})


def test_claude_looks_into_the_bag_only_if_switched_on(a, scene, monkeypatch):
    asked = []

    class Brain:
        available = True

        def _see(self, picture, request, schema):
            asked.append(request)
            return {"seen": [{"name": "passport", "count": 1, "sure": True}, {"name": "gun", "count": 1, "sure": True}, {"name": "headphones", "count": 1, "sure": False}]}
    a.tools.packing.brain = Brain()
    a.house.faces, a.house.all_faces = object(), lambda frame: []
    scene.see(6, person=AT_BAG)
    scene.see(8)
    assert not asked, "off by default"
    a.web.post("/api/packing/pictures", {"on": True})
    scene.see(6, person=AT_BAG)
    scene.see(8)
    for thread in a.tools.packing.threads:
        thread.join(5)
    assert len(asked) == 1 and "passport" in asked[0]
    assert items(a) == {"headphones": (0, 1), "passport": (1, 1)}


# -- laundry ------------------------------------------------------------------------------------------------------------------


def test_the_wash(a):
    assert say(a, "I put a wash on") == "Okay."
    assert say(a, "I put my jeans and the black hoodie in the wash") == "Okay."
    assert say(a, "what's in the wash").startswith("The jeans and the black hoodie, in the wash since")
    assert say(a, "is my blue shirt clean") == "I haven't heard of it being washed."
    assert say(a, "is my black hoodie clean").startswith("It's in the wash since")
    a.tools.laundry.tick()
    assert not a.heard
    a.now[0] += 2 * 3600 + 1
    a.tools.laundry.tick()
    a.tools.laundry.tick()
    assert a.heard == ["The wash should be done."]
    a.now[0] += 3 * 3600 + 1
    a.tools.laundry.tick()
    a.now[0] += 3 * 3600
    a.tools.laundry.tick()
    assert a.heard == ["The wash should be done.", "The laundry is still in the washing machine."]
    assert say(a, "I hung it up") == "Okay." and say(a, "what's in the wash") == "Nothing that I know of."
    assert say(a, "is my black hoodie clean").startswith("It was washed today")


def test_how_long_it_takes_is_remembered(a):
    say(a, "I put a wash on")
    assert say(a, "it takes an hour and a half") == "Okay." and a.tools.laundry.loads()[0]["minutes"] == 90
    say(a, "I hung it up", "I put a wash on")
    assert a.tools.laundry.loads()[0]["minutes"] == 90


def test_the_dryer(a):
    assert say(a, "the laundry is in the dryer") == "Okay." and "in the dryer" in say(a, "what's in the dryer")


def test_putting_it_away_is_about_the_wash_only_when_it_is_done(a):
    say(a, "I put a wash on")
    assert say(a, "I put it away") == "CLAUDE" and a.tools.laundry.loads()
    a.now[0] += 3 * 3600
    assert say(a, "I put it away") == "Okay." and not a.tools.laundry.loads()


def test_the_machine_that_was_watched(a):
    say(a, "I put a wash on")
    a.tools.lookout.finished("the washing machine")
    a.now[0] += 2 * 3600 + 1
    a.tools.laundry.tick()
    assert not a.heard, "it was said already"


def test_quiet_at_night(a):
    say(a, "I put a wash on")
    a.now[0] += 3 * 3600
    a.night[0] = True
    a.tools.laundry.tick()
    assert not a.heard and not a.phone
    a.night[0] = False
    a.tools.laundry.tick()
    assert a.heard == ["The wash should be done."]


# -- what goes off -------------------------------------------------------------------------------------------------------------


def test_what_goes_off(a):
    assert say(a, "the milk goes off on Friday") == "Okay."
    assert say(a, "I bought chicken today") == "The chicken, by about Thursday."
    assert say(a, "what goes off soon") == "The chicken by about Thursday, the milk by Friday."
    assert say(a, "what should I eat first") == "The chicken, by about Thursday."
    assert say(a, "I ate the chicken") == "Okay." and say(a, "I used up the milk") == "Okay." and not a.tools.fresh.rows()
    say(a, "the salad is good until Friday")
    assert say(a, "we threw the salad away") == "Okay." and not a.tools.fresh.rows()


def test_a_used_up_thing_offers_nothing_for_the_shopping_list(a):
    say(a, "the milk goes off on Friday")
    assert say(a, "I used up the milk") == "Okay." and a.pending is None and not a.store.get_state("shopping")


def test_bought_things_come_off_the_shopping_list(a):
    say(a, "add milk to the shopping list", "I bought milk")
    assert not a.store.get_state("shopping") and [r["name"] for r in a.tools.fresh.rows()] == ["milk"]


@pytest.mark.parametrize("said", ["this yoghurt expires on Friday", "the yoghurt is good until the end of the week", "the yoghurt expires on 3/1"])
def test_ways_to_tell(a, said):
    assert say(a, said) == "Okay." and a.tools.fresh.rows()[0]["name"] == "yoghurt"


@pytest.mark.parametrize("words, day", [("on Friday", date(2027, 1, 1)), ("tomorrow", date(2026, 12, 30)), ("3/1", date(2027, 1, 3)), ("in two weeks", date(2027, 1, 12)),
                                        ("the 3rd of January", date(2027, 1, 3)), ("31/2", None)])
def test_days(words, day):
    assert day_in(words, date(2026, 12, 29)) == day


def test_past_meat_is_never_called_fine(a):
    say(a, "I bought chicken today")
    a.now[0] += 6 * 86400
    for said in ("is the chicken still good", "can I still eat the chicken", "when does the chicken go off", "what should I eat first", "what goes off soon"):
        answer = say(a, said)
        assert "Don't eat it" in answer and "good" not in answer.lower(), (said, answer)
    assert a.tools.fresh.for_cooking() == []


def test_once_a_day_before_dinner(a):
    say(a, "the chicken expires today")
    a.tools.fresh.tick()
    assert not a.heard, "noon is too early"
    a.now[0] = datetime(2026, 12, 29, 18, 0).timestamp()
    a.tools.fresh.tick()
    a.tools.fresh.tick()
    assert a.heard == ["The chicken should go today."]


def test_what_to_cook_takes_these_first(a, monkeypatch):
    say(a, "the chicken expires tomorrow")
    given = []
    a.brain = type("B", (), {"available": True})()
    monkeypatch.setattr(a, "_ask_claude", lambda said, voice, more="": given.append(more) or Reply("Soup."))
    assert say(a, "what can I cook") == "Soup." and "should be used up first: chicken" in given[0]


PACKETS = (("BEST BEFORE 03/01/27", date(2027, 1, 3)), ("USE BY 05.02.2027", date(2027, 2, 5)), ("EXP 12/2027", date(2027, 12, 31)), ("BBE 14 MAR 2027", date(2027, 3, 14)),
           ("2027-04-09", date(2027, 4, 9)), ("08.01.", date(2027, 1, 8)))
GREEK_PACKET = ["ΑΝΑΛΩΣΗ ΚΑΤΑ ΠΡΟΤΙΜΗΣΗ ΠΡΙΝ ΑΠΟ:", "21/03/2027"]


@pytest.mark.parametrize("line, day", PACKETS)
def test_dates_as_printed(line, day):
    found = packet.understand([line], date(2026, 12, 29))
    assert found and found.day == day


def test_dates_in_greek_and_what_isn_t_one():
    today = date(2026, 12, 29)
    assert packet.understand(GREEK_PACKET, today).day == date(2027, 3, 21)
    assert packet.understand(["USE BY 01/01/27"], today).strict
    for nothing in (["PROD 01.12.26"], ["L48213 14:05"], ["1,5% fat 500 ml"], ["31/02/27"], ["2 3 4"]):
        found = packet.understand(nothing, today)
        assert found is None or not found.sure, nothing


@need("reader", "letters")
def test_a_date_read_from_a_generated_packet(a):
    picture = np.full((360, 1000, 3), 235, np.uint8)
    cv2.putText(picture, "BEST BEFORE 17/02/2027", (40, 200), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (20, 20, 20), 4, cv2.LINE_AA)
    found = packet.look(reading.reader(), [picture], date(2026, 12, 29))
    assert found.day == date(2027, 2, 17)
    assert packet.look(reading.reader(), [cv2.rotate(picture, cv2.ROTATE_180)], date(2026, 12, 29)).day == date(2027, 2, 17)
    assert household.read_packet(a, [picture], "milk") == "Milk, 17 February."
    with pytest.raises(CheddarError, match="can't read"):
        household.date_on(a, [np.full((200, 300, 3), 128, np.uint8)])


# -- open or closed -------------------------------------------------------------------------------------------------------------

BOX = (0.35, 0.2, 0.65, 0.8)


def window(opened, light=1.0, tint=(1.0, 1.0, 1.0), seed=0, night=False):
    """A wall with a window in it: closed it is panes behind a cross, open a dark hole with the sash swung in."""
    r = np.random.default_rng(seed)
    wall = cv2.resize(np.random.default_rng(1).integers(90, 180, (18, 32, 3), np.uint8), (1280, 720), interpolation=cv2.INTER_CUBIC).astype(np.float32)
    x1, y1, x2, y2 = 448, 144, 832, 576
    cv2.rectangle(wall, (x1 - 12, y1 - 12), (x2 + 12, y2 + 12), (225, 225, 225), -1)
    if opened:
        cv2.rectangle(wall, (x1, y1), (x2, y2), (60, 90, 60), -1)
        for k in range(9):
            cv2.line(wall, (x1, y1 + 50 * k), (x2, y1 + 50 * k - 80), (130, 160, 120), 6)
        cv2.fillPoly(wall, [np.int32([(x1, y1), (x1 + 150, y1 + 50), (x1 + 150, y2 - 50), (x1, y2)])], (240, 240, 235))
        cv2.line(wall, (x1 + 75, y1 + 25), (x1 + 75, y2 - 25), (90, 90, 90), 8)
    else:
        cv2.rectangle(wall, (x1, y1), (x2, y2), (200, 190, 170), -1)
        cv2.line(wall, ((x1 + x2) // 2, y1), ((x1 + x2) // 2, y2), (240, 240, 240), 18)
        cv2.line(wall, (x1, (y1 + y2) // 2), (x2, (y1 + y2) // 2), (240, 240, 240), 18)
    wall = wall * light * np.array(tint, np.float32) * np.linspace(0.9, 1.1, 1280)[None, :, None]
    if night:
        wall = np.repeat(wall.mean(2, keepdims=True), 3, 2)
    return np.clip(wall + r.normal(0, 3, wall.shape), 0, 255).astype(np.uint8)


LIGHTS = ({}, {"light": 0.7, "tint": (0.8, 1.0, 1.15)}, {"light": 0.5, "night": True})


def cut_of(frame):
    from cheddar.opened import cut
    return edges(cut(frame, BOX))


def test_open_and_closed_with_changing_light():
    closed, opened = ([cut_of(window(o, seed=i, **kw)) for i, kw in enumerate(LIGHTS)] for o in (False, True))
    for o in (False, True):
        for n, kw in enumerate((dict(light=0.85, tint=(1.1, 1.0, 0.9)), dict(light=0.6), dict(light=1.2), dict(light=0.45, night=True))):
            assert compare(cut_of(window(o, seed=20 + n, **kw)), closed, opened) == ("open" if o else "closed"), (o, kw)
    wall = cut_of(np.random.default_rng(5).integers(40, 200, (720, 1280, 3), np.uint8))
    assert compare(wall, closed, opened) is None


@pytest.fixture
def shown(a, watcher):
    """A window that was shown closed and open, three times each."""
    number = a.tools.openings.add("window", watcher.name, BOX)
    place = a.tools.openings.shelf.get(number)
    for i, kw in enumerate(LIGHTS):
        for o in (False, True):
            a.tools.openings.teach(place, o, window(o, seed=i, **kw))
    watcher.camera.frame = window(False, seed=30)
    return watcher


def test_asking_whether_it_is_open(a, shown):
    assert say(a, "is the window closed") == "Yes, the window is closed."
    shown.camera.frame = window(True, seed=31)
    assert say(a, "is the window open") == "Yes, the window is open." and say(a, "what is open") == "The window is open."
    shown.camera.frame = window(True, light=0.09, seed=32)
    assert say(a, "is the window open") == "It's too dark, I can't see the window."
    shown.camera.frame = np.random.default_rng(3).integers(60, 200, (720, 1280, 3), np.uint8)
    assert say(a, "is the window open") == "I can't tell."
    with shown.lock:
        shown.people = [(0.3, 0.1, 0.7, 0.9)]
    assert say(a, "is the window open") == "Somebody is in front of the window."


def test_teaching_by_voice(a, shown):
    assert say(a, "that's how it looks closed") in ("Okay.", "Okay. Show me again when the light is different.")
    assert say(a, "that's open").startswith("Okay")


def test_being_told_that_i_was_wrong(a, shown):
    assert say(a, "is the window open") == "No, the window is closed."
    before = len(a.tools.openings.shown(a.tools.openings.rows()[0]["id"])[1])
    assert say(a, "no, it's open").startswith("Okay")
    assert len(a.tools.openings.shown(a.tools.openings.rows()[0]["id"])[1]) == before + 1


def test_at_night_once_and_when_leaving(a, shown):
    assert say(a, "tell me at night if the window is open") == "Okay."
    shown.camera.frame = window(True, seed=33)
    a.tools.openings.tick()
    assert not a.heard
    a.now[0] = datetime(2026, 12, 29, 23, 1).timestamp()
    a.night[0] = True
    a.tools.openings.tick()
    a.tools.openings.tick()
    assert a.heard == ["The window is open."]
    assert "The window is open." in say(a, "good night") and "The window is open." in say(a, "I'm leaving")
    assert say(a, "stop watching the window") == "Okay."
    assert "open" not in say(a, "good night")


def test_rain_and_an_open_window(a, shown):
    say(a, "tell me at night if the window is open")
    a.store.set_state("city", {"name": "Athens", "at": [38, 23.7], "country": "Greece"})
    a.tools.openings.rain = lambda at: True
    shown.camera.frame = window(True, seed=34)
    a.tools.openings.tick()
    a.now[0] += 60
    a.tools.openings.tick()
    assert a.heard == ["It's going to rain soon, and the window is open."]


@pytest.mark.parametrize("night", [False, True])
def test_rain_while_nobody_is_home_goes_to_the_phone_once(a, shown, night):
    say(a, "tell me at night if the window is open")
    a.store.set_state("city", {"name": "Athens", "at": [38, 23.7], "country": "Greece"})
    a.tools.openings.rain = lambda at: True
    shown.camera.frame = window(True, seed=35)
    a.night[0] = night
    a.routines.home = False
    a.tools.openings.tick(home=False)
    assert a.phone == ["It's going to rain soon, and the window is open."] and not a.heard


def test_two_cameras_tick_a_thing_once(a, watcher, monkeypatch):
    say(a, "put on my packing list: two chargers")
    packing = a.tools.packing
    monkeypatch.setattr(BagWatch, "look", lambda *given: ["chargers"])
    for name in ("desk", "door", "desk"):
        fake = type("W", (), {"name": name, "dark": False, "lock": watcher.lock, "world": watcher.world})()
        monkeypatch.setattr(a.house, "watchers", [fake])
        packing.looked(fake, a.now[0], True, [])
        a.now[0] += 1
        if name == "door":
            assert items(a)["chargers"] == (1, 2), "the second camera saw the same one go in"


def test_a_place_needs_to_be_shown_first(a, watcher):
    a.tools.openings.add("window", watcher.name, BOX)
    assert say(a, "is the window open").startswith("Show me first")
    assert say(a, "is the back door open") == "CLAUDE"


def test_without_claude_a_box_is_drawn(a, watcher):
    a.brain = None
    assert say(a, "tell me at night if the window is open") == "Draw a box around the window on my page first."


# -- how tidy ------------------------------------------------------------------------------------------------------------------


def room(seed=0, light=1.0, blobs=()):
    """A room with some texture, and dark or bright heaps on it."""
    r = np.random.default_rng(seed)
    base = cv2.resize(np.random.default_rng(2).integers(80, 190, (24, 40, 3), np.uint8), (1280, 720), interpolation=cv2.INTER_CUBIC).astype(np.float32)
    for x, y, size, colour in blobs:
        cv2.ellipse(base, (x, y), (size, size // 2), 20, 0, 360, colour, -1)
        cv2.ellipse(base, (x, y), (size // 2, size // 3), -30, 0, 360, (255 - colour[0], 90, 90), -1)
    return np.clip(base * light + r.normal(0, 3, base.shape), 0, 255).astype(np.uint8)


HEAPS = [(300, 500, 120, (20, 30, 40)), (700, 600, 140, (230, 230, 40)), (1000, 450, 130, (40, 20, 220))]
MUG = ("cup", 0.9, (0.45, 0.6, 0.5, 0.68))


def test_the_score(a, watcher):
    watcher.camera.frame = room(0)
    watcher.detector.things = []
    for n in range(5):
        watcher.look(watcher.camera.frame, careful=True, now=NOON + n)
    assert say(a, "this is tidy") == "Okay."
    for seed, light in ((1, 1.0), (2, 0.7), (3, 1.25)):
        watcher.camera.frame = room(seed, light)
        assert say(a, "how tidy is my room") in ("Ten out of ten.", "Nine out of ten."), (seed, light)
    watcher.camera.frame = room(4, blobs=HEAPS)
    assert a.tools.tidy.look(watcher.room)[0] <= 7
    assert say(a, "what should I put away") == "Something that I have no name for."
    watcher.camera.frame = room(5)
    watcher.detector.things = [MUG]
    for n in range(8):
        watcher.look(watcher.camera.frame, careful=True, now=NOON + 100 + n)
    assert say(a, "what's out of place") == "A cup." and say(a, "how tidy is my room") == "Nine out of ten. A cup is out of place."


def test_the_score_is_sensible():
    assert tidy.score([], []) == 10
    assert tidy.score([("cup", None)], []) == 9
    assert tidy.score([("cup", None)] * 2 + [("jacket", None)], []) == 7
    assert tidy.score([("cup", None)] * 40, []) == 0
    assert tidy.names_of([("cup", 0), ("cup", 0), ("jacket", 0), ("pen", 0), ("book", 0)]) == "two cups, a jacket and a pen"


def test_once_a_week_only_if_switched_on(a, watcher):
    watcher.camera.frame = room(0)
    watcher.look(watcher.camera.frame, careful=True, now=NOON)
    say(a, "this is tidy")
    a.now[0] = datetime(2027, 1, 3, 19, 0).timestamp()     # a Sunday
    a.tools.tidy.tick()
    assert not a.heard
    assert say(a, "tell me once a week how tidy my room is") == "Okay."
    a.tools.tidy.tick()
    a.tools.tidy.tick()
    assert a.heard == ["Ten out of ten."]


# -- the weather and the network ---------------------------------------------------------------------------------------------


def test_the_weather_there():
    today = date(2026, 12, 29)

    def fetch(url):
        if "geocoding" in url:
            return {"results": [{"name": "Heraklion", "country_code": "GR", "country": "Greece", "latitude": 35.3, "longitude": 25.1, "population": 170000}]}
        return {"daily": {"temperature_2m_max": [23.6], "precipitation_probability_max": [5], "snowfall_sum": [0]}}
    assert forecast.there("Crete", today + timedelta(1), {"country": "Greece"}, today, fetch) == "It will be 24 degrees and dry in Crete."
    assert forecast.there("", today, None, today, fetch) is None
    assert forecast.there("work", today, None, today, fetch) is None

    def broken(url):
        raise OSError
    assert forecast.there("Crete", today, None, today, broken) is None
    assert not forecast.rain_soon([38, 23], broken)


# -- ghost mode, strangers, no key, restart, forgetting -----------------------------------------------------------------------

CHANGES = ("I'm packing for Crete", "put on my packing list: socks", "I packed the charger", "I put a wash on", "the milk goes off on Friday", "I bought chicken today", "this is tidy")


def test_ghost_mode_keeps_nothing(a, shown):
    start(a)
    before = items(a)
    a.handle("ghost mode on")
    for said in (*CHANGES, "is the window open", "that's open", "tell me at night if the window is open", "read the date", "good night"):
        a.pending = None
        a.handle(said)
    a.tools.household.tick()
    a.store.ghost = False
    assert items(a) == before and not a.tools.laundry.loads() and not a.tools.fresh.rows() and not a.tools.tidy.rooms() and not a.heard
    a.store.ghost = True
    assert a.web("GET", "/api/openings")[0] == 200 and all(p["state"] == "" for p in ok(a.web("GET", "/api/openings"))["places"])
    for path, data in (("/api/opening/teach", {"id": a.tools.openings.rows()[0]["id"], "open": True}), ("/api/packing/tick", {"name": "charger"}), ("/api/laundry/on", {}),
                       ("/api/tidy/keep", {"room": "x"}), ("/api/fresh/photo", {"photo": "x"}), ("/api/packing/bag", {"id": 1})):
        assert a.web.post(path, data)[0] >= 400, path


def test_a_strangers_voice(a, shown):
    start(a)
    a.store.enroll("maria", "bypass", np.ones(192, np.float32) / 14)
    stranger = voice()
    for said in (*CHANGES, "that's open", "tell me at night if the window is open", "I took the charger out again", "take the charger off the list", "I'm done packing"):
        a.pending = None
        a.handle(said, stranger)
    assert items(a) == {"t-shirts": (0, 2), "charger": (0, 1), "passport": (0, 1)} and not a.tools.laundry.loads() and not a.tools.fresh.rows()
    for said in ("what's left to pack", "what's in my bag", "is my passport packed", "what's on my packing list", "is the window open", "what is open"):
        a.pending = None
        assert "recognise your voice" in a.handle(said, stranger).text, said


def test_without_a_claude_key(a, shown):
    a.brain = None
    start(a)
    assert say(a, "I packed the charger") == "Okay." and say(a, "I put a wash on") == "Okay." and say(a, "the milk goes off on Friday") == "Okay."
    assert say(a, "is the window open") == "No, the window is closed." and say(a, "this is tidy") == "Okay."
    assert not ok(a.web("GET", "/api/packing"))["claude"]


def test_it_survives_a_restart(a, shown):
    start(a)
    say(a, "I packed the charger", "I put a wash on", "the milk goes off on Friday", "tell me at night if the window is open")
    again = Assistant(a.store, a.house)
    tools.add(again, a.tools.household.kit)
    for part in (again.tools.packing, again.tools.laundry, again.tools.fresh, again.tools.openings):
        part.clock = lambda: a.now[0]
    assert {i["name"]: i["packed"] for i in again.tools.packing.row()["items"]}["charger"] == 1
    assert again.tools.laundry.loads() and again.tools.fresh.rows()[0]["name"] == "milk"
    assert again.tools.openings.rows()[0]["watch"] and again.tools.openings.answer(again.tools.openings.rows()[0]) == "The window is closed."


def test_forget_everything(a, shown):
    start(a)
    say(a, "I put a wash on", "the milk goes off on Friday", "this is tidy", "I'm leaving")
    a.store.forget_everything()
    tools.forget(a)
    t = a.tools
    assert t.packing.row() is None and not t.laundry.loads() and not t.fresh.rows() and not t.openings.rows() and not t.tidy.rooms()
    assert not a.tools.household.said and not t.packing.seen_by and not list(a.store.rows("SELECT * FROM shelf"))


def test_stop_ends_the_threads(a):
    a.tools.household.start()
    say(a, "I'm packing for Crete")
    a.tools.household.stop()
    assert not a.tools.household.thread.is_alive() and not any(t.is_alive() for t in a.tools.packing.threads)


# -- the page --------------------------------------------------------------------------------------------------------------------


def test_the_page(a, shown):
    server, post = a.web, a.web.post
    assert server("GET", "/tools-household.js")[0] == 200
    ok(post("/api/packing/begin", {"place": "Crete"}))
    ok(post("/api/packing/add", {"words": "two t-shirts, my charger"}))
    ok(post("/api/packing/tick", {"name": "t-shirts"}))
    got = ok(server("GET", "/api/packing"))["open"]
    assert got["place"] == "Crete" and [(i["name"], i["packed"]) for i in got["items"]] == [("t-shirts", 1), ("charger", 0)]
    ok(post("/api/packing/remove", {"name": "charger"}))
    ok(post("/api/packing/close", {}))
    old = ok(server("GET", "/api/packing"))["old"]
    ok(post("/api/packing/reuse", {"id": old[0]["id"]}))
    ok(post("/api/laundry/on", {"things": "jeans"}))
    ok(post("/api/laundry/minutes", {"minutes": 90}))
    assert "jeans" in ok(server("GET", "/api/laundry"))["words"].lower()
    ok(post("/api/laundry/out", {}))
    ok(post("/api/fresh/add", {"name": "milk", "day": "2027-01-03"}))
    assert ok(server("GET", "/api/fresh"))["food"][0]["name"] == "Milk"
    ok(post("/api/fresh/say", {"on": False}))
    places = ok(server("GET", "/api/openings"))["places"]
    assert places[0]["closed"] == 3 and places[0]["state"] == "Closed"
    ok(post("/api/opening/watch", {"id": places[0]["id"], "on": True, "at": "22:30"}))
    assert a.tools.openings.rows()[0]["clock"] == "22:30"
    ok(post("/api/opening/teach", {"id": places[0]["id"], "open": False}))
    ok(post("/api/tidy/keep", {"room": shown.room}))
    assert ok(post("/api/tidy/rate", {"room": shown.room}))["text"] == "Ten out of ten."
    assert ok(server("GET", "/api/tidy"))["rooms"][0]["points"][-1]["points"] == 10
    ok(post("/api/tidy/weekly", {"on": True}))
    ok(post("/api/tidy/forget", {"room": shown.room}))
    ok(post("/api/opening/remove", {"id": places[0]["id"]}))
    assert not a.tools.openings.looks.rows()


@pytest.mark.parametrize("path, data", [
    ("/api/packing/add", {}), ("/api/packing/add", {"words": 5}), ("/api/packing/tick", {"name": "nothing"}), ("/api/packing/reuse", {"id": "x"}), ("/api/packing/reuse", {"id": 999}),
    ("/api/packing/delete", {}), ("/api/packing/bag", {"id": 1}), ("/api/laundry/minutes", {"minutes": 5}), ("/api/laundry/minutes", {"minutes": "soon"}), ("/api/laundry/remove", {}),
    ("/api/fresh/add", {"name": "milk", "day": "Friday"}), ("/api/fresh/add", {"name": "", "day": "2027-01-01"}), ("/api/fresh/add", {"name": "milk", "day": "2099-01-01"}),
    ("/api/fresh/photo", {"photo": "not a photo"}), ("/api/fresh/photo", {}), ("/api/opening/add", {"name": "window", "box": [0, 0, 1, 1]}), ("/api/opening/add", {"name": "", "box": [0, 0, 1, 1]}),
    ("/api/opening/teach", {"id": 999, "open": True}), ("/api/opening/watch", {"id": 999}), ("/api/opening/remove", {}), ("/api/tidy/keep", {"room": "moon"}), ("/api/tidy/rate", {}),
    ("/api/tidy/forget", {})])
def test_wrong_input_from_the_page(a, path, data):
    status, body = a.web.post(path, data)
    assert 400 <= status < 500 and re.search(r"[a-z]", str(body)), (status, body)


def test_every_example_in_the_guide_is_understood(a, watcher, shown):
    a.brain = None
    lines = [s for line in GUIDE.read_text(encoding="utf-8").splitlines() if line.startswith("> ") for s in re.findall(r'"([^"]+)"', line)]
    assert len(lines) > 30
    first, taken = a.tools.household.first, []
    a.tools.household.first = lambda t, v: taken.append(first(t, v)) or taken[-1]
    for said in lines:
        a.pending = None
        a.tools.packing.close()
        start(a, "my charger, the passport and two t-shirts")
        say(a, "I put a wash on", "the chicken expires tomorrow", "the milk goes off on Friday", "the salad is good until Friday")
        a.pending = None
        taken.clear()
        answer = say(a, said)
        assert taken and taken[-1] is not None or answer != "CLAUDE", said


def test_no_route_here_has_the_name_of_another():
    """What Claude may say is chosen by the name of the function, and "good night" must stay free for a rule."""
    from cheddar.commands import ROUTES
    mine = {function.__name__ for _, function in household.EARLY}
    assert not mine & {function.__name__ for _, function in ROUTES if function.__module__ != household.__name__}
    assert "_going_to_bed" not in mine
