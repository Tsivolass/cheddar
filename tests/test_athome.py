"""Papers, lending, Rewind, the best guess, scans, exercise, and what is reminded of."""

import math
import time
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from cheddar import CheddarError, body, more
from cheddar.body import Coach, Reps, Sitting, Workout
from cheddar.commands import Assistant
from cheddar.lending import Lending
from cheddar.papers import Papers, by_rules, later
from cheddar.rewind import Rewind, folder_of, usual
from cheddar.scan import Scans, best, together

RECEIPT = "PLAISIO\nLogitech headset G Pro\nTotal 89,90 €\n{day}\nΕγγύηση 2 έτη"


def assistant(store, **parts):
    a = Assistant(store)
    a._need_owner = lambda voice, what: None
    for name, part in parts.items():
        setattr(a, name, part)
    return a, lambda words: a.handle(words).text


def frame(shade=120):
    return np.full((720, 1280, 3), shade, np.uint8)


# -- papers ----------------------------------------------------------------------------------------------------------------


def test_what_rules_find_on_a_receipt():
    day = date.today() - timedelta(days=100)
    got = by_rules(RECEIPT.format(day=f"{day:%d/%m/%Y}"))
    assert (got["kind"], got["day"], got["price"]) == ("warranty", day.isoformat(), "89,90 euros") and got["until"] == later(day, 24).isoformat()
    bill = by_rules("ΔΕΗ\nΣύνολο 54,20 €\nΕξόφληση έως 15/01/2030")
    assert bill["deadline"] == "2030-01-15" and bill["kind"] == "bill"


def test_a_receipt_and_its_warranty(store):
    day = date.today() - timedelta(days=100)
    papers = Papers(store, read=lambda f: RECEIPT.format(day=f"{day:%d/%m/%Y}"))
    a, say = assistant(store, papers=papers)
    a._best_view = frame
    assert say("remember this receipt for my headset").startswith("Got it")
    assert say("is my headset still under warranty").startswith("Yes, until ")
    assert say("how much did I pay for my headset") == "89,90 euros."
    assert say("when did I buy my headset").startswith("On ")
    reply = a.handle("show me the receipt for my headset")
    assert reply.snapshot and store.snapshot_path(reply.snapshot).is_file()
    assert say("is my drill still under warranty").startswith("I have no paper about your drill.")
    papers.remove(store.rows("SELECT id FROM papers")[0]["id"])
    assert store.snapshot_path(reply.snapshot) is None or not store.snapshot_path(reply.snapshot).exists()


def test_a_paper_that_cannot_be_read(store):
    a, say = assistant(store, papers=Papers(store, read=lambda f: "~"))
    a._best_view = frame
    assert say("remember this receipt").startswith("I can't read it.")
    a._best_view = lambda: None
    assert "phone" in say("remember this receipt")
    say("ghost mode on")
    a._best_view = lambda: pytest.fail("it looked")
    say("remember this receipt")


def test_claude_reads_it_better(store):
    brain = SimpleNamespace(available=True, paper=lambda frames, today: {"readable": True, "kind": "letter", "title": "letter from the bank", "about": "card", "day": "", "until": "", "deadline": "not a day", "price": "", "todo": ""})
    papers = Papers(store, brain, read=lambda f: "")
    assert papers.keep([frame()]) == "Got it: letter from the bank."


def test_deadlines_are_told_once(store):
    said, at = [], datetime.now().replace(hour=10)
    papers = Papers(store, tell=said.append, read=lambda f: "")
    for title, field, days in (("bill for electricity", "deadline", 2), ("warranty for headset", "until", 10), ("receipt", "until", 300)):
        store.put(f"INSERT INTO papers (kind, title, about, words, day, until, deadline, price, picture, at) VALUES ('bill', ?, '', '', '', {'?, ' + repr('') if field == 'until' else repr('') + ', ?'}, '', 'x.jpg', 1)",
                  title, (date.today() + timedelta(days=days)).isoformat())
    papers.tick(at)
    papers.tick(at)
    assert sorted(said) == ["The warranty on your headset runs out in 10 days.", "Your bill for electricity is due in 2 days."]
    papers.tick(at + timedelta(days=1))
    assert said[2:] == ["Your bill for electricity is due tomorrow."]
    papers.tick(at.replace(hour=3) + timedelta(days=9))
    assert len(said) == 3       # not at night


# -- lending --------------------------------------------------------------------------------------------------------------------


class Friends:
    on = True

    def __init__(self):
        self.told = []
        self.link = SimpleNamespace(friends=lambda: [{"id": "f1", "name": "Fame"}])

    def named(self, name):
        return "Fame" if name.lower() == "fame" else None

    def command(self, friend, action):
        self.told.append((friend, action["way"], action["what"]))


def test_lending_and_getting_it_back(store):
    friends = Friends()
    lending = Lending(store, friends)
    a, say = assistant(store, lending=lending)
    a._friendly = lambda who: bool(friends.named(who)) or any(r["who"] == who for r in lending.rows())
    assert say("I lent Fame my drill") == "Okay, Fame has your drill."
    assert say("where is my drill").startswith("You lent it to Fame ")
    assert say("I borrowed Fame's charger") == "Okay, you have Fame's charger."
    assert say("what have I lent") == "Fame has your drill." and say("what do I have of Fame's") == "You have Fame's charger."
    assert say("I'm going to Fame's") == "Fame still has your drill. Take Fame's charger with you."
    assert say("Fame gave me back my drill") == "Good, your drill is back."
    assert say("what have I lent") == "Nobody has anything of yours."
    time.sleep(0.1)
    assert sorted(friends.told) == [("f1", "back", "drill"), ("f1", "borrowed", "charger"), ("f1", "lent", "drill")]


def test_the_friends_side(store):
    lending = Lending(store)
    friend = {"id": "t1", "name": "Tsiv"}
    assert lending.told(friend, {"way": "lent", "what": "drill", "key": "ab"}) == "Tsiv lent you their drill."
    assert lending.told(friend, {"way": "lent", "what": "drill", "key": "ab"}) == ""
    assert lending.in_words() == "You have Tsiv's drill."
    assert lending.told({"id": "x", "name": "Someone"}, {"way": "back", "what": "drill", "key": "ab"}) == ""      # not theirs
    assert lending.told(friend, {"way": "back", "what": "drill", "key": "ab"}) == "Tsiv says the drill is back." and not lending.rows()


def test_long_gone_things_come_up_once(store):
    lending = Lending(store)
    lending.lent("drill", "Fame")
    assert lending.overdue() == ""
    month = time.time() + 30 * 86400
    assert lending.overdue(month) == "Fame has had your drill for 30 days." and lending.overdue(month) == ""


def test_the_calendar_knows_what_to_take(store):
    lending = Lending(store)
    lending.lent("drill", "Fame")
    assert more.visiting(lending, {"title": "Dinner at Fame's", "place": ""}) == "Fame still has your drill."
    assert more.visiting(lending, {"title": "Famous last words", "place": None}) == ""


def test_what_is_no_loan(store):
    a, say = assistant(store, lending=Lending(store))
    for words in ("my dog has my shoe", "I gave Maria my number", "Sam took my photo", "who has my drill"):
        say(words)
    assert not store.rows("SELECT * FROM loans")


# -- Rewind -------------------------------------------------------------------------------------------------------------------------


class Watcher:
    name = room = "desk"
    dark = False

    def __init__(self):
        self.people, self.shade, self.hidden = [], 120, 0
        self.shared = SimpleNamespace(people=self.people)

    def current(self):
        picture = frame(90)
        picture[200:300, 400:600] = self.shade          # where the wallet lies
        return picture

    def hide_strangers(self, picture, people):
        self.hidden += 1
        return picture


@pytest.fixture
def tape(store):
    w = Watcher()
    house = SimpleNamespace(watchers=[w], working=[w], rooms=[SimpleNamespace(name="desk", people=w.people)], in_front_of=lambda: w)
    alerts, notes = [], []
    r = Rewind(store, house, alert=lambda *given: alerts.append(given), note=notes.append)
    return SimpleNamespace(r=r, w=w, alerts=alerts, notes=notes, house=house)


def test_nothing_is_kept_until_it_is_on(store, tape):
    tape.r.tick(1000.0)
    assert not tape.r.cameras()
    tape.r.switch(True)
    for n in range(10):
        tape.r.tick(1000.0 + n * 2)
    assert len(tape.r.times(folder_of("desk"))) == 1       # nobody is there
    tape.w.people.append((0.1, 0.1, 0.5, 0.9))
    for n in range(10, 20):
        tape.r.tick(1000.0 + n * 2)
    assert len(tape.r.times(folder_of("desk"))) == 11 and tape.w.hidden == 11
    tape.r.switch(False)
    assert not tape.r.times(folder_of("desk"))


def test_ghost_mode_and_a_day(store, tape):
    a, say = assistant(store, rewind=tape.r, house=None)
    tape.r.switch(True)
    now = time.time()
    tape.r.tick(now - 25 * 3600)
    tape.r.tick(now)
    tape.r.tidy(now)
    assert tape.r.times(folder_of("desk")) == [int(now * 1000)]
    say("ghost mode on")
    tape.r.last.clear()
    tape.r.tick(now + 100)
    assert len(tape.r.times(folder_of("desk"))) == 1


def test_the_moment_it_left(store, tape):
    tape.r.switch(True)
    tape.w.people.append((0.1, 0.1, 0.5, 0.9))
    now = time.time() - 300
    for n in range(40):
        tape.w.shade = 240 if n < 25 else 90
        tape.r.tick(now + n * 2)
    event = {"camera": "desk", "room": "desk", "box": "[0.3125, 0.2778, 0.46875, 0.41667]", "since": now + 56, "at": now + 78, "kind": "gone"}
    camera, at = tape.r.moment(event)
    assert camera == "desk" and at == pytest.approx(now + 50, abs=2.1)


def test_only_its_own_pictures_are_given_out(store, tape):
    (store.folder / "secret.txt").write_text("x")
    for path in ("../secret.txt", "..%2fsecret.txt", "0123456789/../../secret.txt", "", "/etc/passwd"):
        assert tape.r.picture(path) is None
    tape.r.erase_clip("../..")
    assert (store.folder / "secret.txt").exists()


def test_a_visit_is_told_with_a_clip(store, tape):
    store.set_state("guard", True)
    tape.w.people.append((0.1, 0.1, 0.5, 0.9))
    now = time.time() - 60
    tape.r.tick(now)
    tape.r.came(tape.w, now)
    for n in range(1, 10):
        tape.r.tick(now + n * 2)
    tape.w.people.clear()
    for n in range(10, 16):
        tape.r.tick(now + n * 2)
    until = time.time() + 5
    while not tape.alerts and time.time() < until:
        time.sleep(0.02)
    kind, words, page = tape.alerts[0]
    clip = tape.r.clips()[0]
    assert kind == "guard" and words.startswith("Someone was in the desk") and page == f"/rewind#{clip['id']}" and clip["about"] == words
    assert len(tape.r.times(clip["id"])) >= 9
    tape.r.erase_clip(clip["id"])
    assert not tape.r.clips()


def test_forgetting_a_face_forgets_the_pictures(store, tape):
    tape.r.switch(True)
    tape.r.tick()
    store.remove_face("maria")
    assert not tape.r.cameras()


def test_rewind_by_voice(store, tape):
    a, say = assistant(store, rewind=tape.r)
    a.house, pages = tape.house, []
    a.show = pages.append
    a._known_voice = lambda voice, what: None
    tape.r.switch(True)
    at = time.time() - 600
    tape.r.tick(at)
    assert say("rewind to 10 minutes ago") == "It's on the screen." and pages[0].startswith(f"rewind#{folder_of('desk')}-")
    assert say("rewind to 20 hours ago") == "I have no pictures from then."
    assert say("rewind off") == "Rewind is off, and what I had is deleted."


def test_the_best_guess():
    now = time.time()
    seen = lambda place, days: {"kind": "appeared", "place": place, "room": "bedroom", "at": now - days * 86400}
    events = [seen("on the desk", d) for d in (1, 2, 3)] + [seen("by the bed", 2), seen("on the floor", 200)]
    got = usual(events, now)
    assert [p for p, _, _ in got][:2] == ["on the desk", "by the bed"] and got[0][2] > 0.6
    assert usual(events[:2], now) == [] and usual(events, now, but="on the desk")[0][0] == "by the bed"


# -- scanning a drawer ----------------------------------------------------------------------------------------------------------------


def test_a_drawer(store):
    brain = SimpleNamespace(available=True, contents=lambda frames, place: [{"name": "red screwdriver", "count": 1, "where": ""}, {"name": "aa battery", "count": 4, "where": "left box"}])
    a, say = assistant(store)
    scans = Scans(store, None, brain)
    number = scans.start("my desk drawer")
    for n in range(20):
        scans.add(number, np.random.default_rng(n).integers(0, 255, (360, 640, 3), np.uint8))
    place, items = scans.finish(number)
    assert place == "desk drawer" and len(items) == 2
    assert scans.keep(place, items) == "I know 5 things in the desk drawer now."
    assert "desk drawer" in say("where can I find a screwdriver")
    scans.keep(place, [{"name": "stapler", "count": 1, "where": ""}])
    assert "screwdriver" not in say("what's in the desk drawer")
    with pytest.raises(CheddarError):
        scans.finish(number)


def test_blurred_and_equal_pictures_are_left_out():
    sharp = np.random.default_rng(0).integers(0, 255, (360, 640, 3), np.uint8)
    assert len(best([sharp] * 30)) == 1
    assert together([[{"name": "mug", "count": 1, "where": ""}], [{"name": "mug", "count": 2, "where": ""}, {"name": "pen", "count": 1, "where": ""}]]) == [
        {"name": "mug", "where": "", "count": 2}, {"name": "pen", "where": "", "count": 1}]


# -- exercise and posture ------------------------------------------------------------------------------------------------------------------


def test_counting():
    reps, counted = Reps("squat"), 0
    for n in range(300):        # ten squats of three seconds, seen ten times a second
        counted += reps.add(130 + 45 * math.cos(n / 30 * 2 * math.pi) + np.random.default_rng(n).normal(0, 3), n / 10)
    assert counted == reps.count == 10
    still = Reps("squat")
    assert not any(still.add(170 + np.random.default_rng(n).normal(0, 4), n / 10) for n in range(300))


@pytest.mark.parametrize("words, name", [("push-ups", "push up"), ("pushups", "push up"), ("squats", "squat"), ("bicep curls", "curl"), ("lunges", "lunge"), ("star jumps", "jumping jack"), ("money", None), ("my day", None)])
def test_names_of_exercises(words, name):
    assert body.exercise(words) == name


class Limbs:
    """A body whose knees bend as the test says."""
    angle = 175.0

    def points(self, picture, box):
        p = np.zeros((17, 3))
        p[:, 2] = 0.9
        bend = math.radians(180 - self.angle)
        for hip, knee, ankle in ((11, 13, 15), (12, 14, 16)):
            p[hip, :2], p[knee, :2] = (300, 300), (300, 400)
            p[ankle, :2] = 300 + 100 * math.sin(bend), 400 + 100 * math.cos(bend)
        return p


def test_a_set_of_squats(store):
    clock, said, limbs = SimpleNamespace(now=1000.0), [], Limbs()
    w = Watcher()
    w.people = [(0.2, 0.1, 0.6, 0.9)]
    house = SimpleNamespace(watchers=[w], working=[w], in_front_of=lambda: w)
    workout = Workout(store, house, said.append, limbs, clock=lambda: clock.now)
    a, say = assistant(store, coach=Coach(Sitting(store, house, said.append), workout))
    a.house = house

    def squats(n):
        for i in range(n * 25):
            clock.now += 0.1
            limbs.angle = 130 + 45 * math.cos(i / 25 * 2 * math.pi)
            workout.tick()
    assert say("count my squats") == "Go."
    squats(5)
    assert said == ["1", "2", "3", "4", "5"]
    limbs.angle = 175
    for _ in range(110):
        clock.now += 0.1
        workout.tick()
    assert said[-1] == "5 squats. Rest 90 seconds." and not workout.active
    clock.now += 100
    workout.tick()
    assert said[-1].startswith("Rest is over")
    assert say("next set") == "Go."
    squats(7)
    assert say("stop") .startswith("12 squats in 2 sets") or say("I'm done").startswith("12 squats in 2 sets")
    assert say("my best squats").startswith("Your best set of squats is 7")


def test_slouching(store):
    clock, said = SimpleNamespace(now=1000.0), []
    w = Watcher()
    w.people = [(0.2, 0.1, 0.6, 0.9)]
    sitting = Sitting(store, SimpleNamespace(working=[w], in_front_of=lambda: w), said.append, clock=lambda: clock.now)
    height = SimpleNamespace(now=0.6)
    sitting._measure = lambda: height.now

    def sit(minutes):
        for _ in range(int(minutes * 4)):
            clock.now += 15
            sitting.tick()
    sit(10)
    assert said == []           # off
    store.set_state("posture", True)
    store.set_state("sitting", {"head": 0.6, "at": 0})
    sit(10)
    height.now = 0.42
    sit(2)
    height.now = 0.6
    sit(5)
    assert said == []           # leaning forward for a moment is fine
    height.now = 0.42
    sit(6)
    assert said == ["You're slouching. Sit up a bit."]
    sit(20)
    assert len(said) == 1
    height.now = 0.6
    sit(40)
    assert said[1].startswith("You've been sitting for ") and len(said) == 2


def test_everything_is_put_together(store):
    from cheddar.actions import Hands
    from cheddar.routines import Routines
    from cheddar.weather import Weather
    a = Assistant(store)
    a.hands = Hands(store)
    a.routines = Routines(a, Weather(store))
    said = []
    parts = more.add(a, lambda words, quiet=False: said.append((words, quiet)))
    assert a.writer and a.desk and a.jobs and a.lending and a.rewind is None and a.coach is None
    a.waiting.tell("Blender is done.", False)
    assert said == [("Blender is done.", True)]
    for p in parts:
        p.start()
    more.stop(parts)
    assert not any(getattr(p, "thread", None) and p.thread.is_alive() for p in parts)
    assert not (a.screens.on or a.desk.on or store.get_state("rewind", False) or store.get_state("posture", False))

