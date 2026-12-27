"""Timers, reminders, rules, and who is home, with a clock that the tests move."""

import datetime
import threading
import time
from types import SimpleNamespace as Some

import pytest

from cheddar import CheddarError, when
from cheddar.commands import Assistant, Voice, normalise
from cheddar.routines import Routines, between
from cheddar.weather import Weather
from test_actions import FakeComputer
from cheddar.actions import Hands

SATURDAY = datetime.datetime(2026, 12, 26, 14, 5)


@pytest.mark.parametrize("said, moment", [
    ("x at 8", (26, 20, 0)), ("x at 3", (26, 15, 0)), ("x at 2", (27, 2, 0)), ("x at 8 in the morning", (27, 8, 0)), ("x at half past seven", (26, 19, 30)),
    ("x at quarter to 3", (26, 14, 45)), ("x at seven thirty", (26, 19, 30)), ("x at 7:15 pm", (26, 19, 15)), ("x at 7.15 p.m", (26, 19, 15)),
    ("x tomorrow at 9", (27, 9, 0)), ("x tomorrow at 3", (27, 15, 0)), ("x tonight at 9", (26, 21, 0)), ("x at 9 tonight", (26, 21, 0)), ("x tonight", (26, 20, 0)),
    ("x at midnight", (27, 0, 0)), ("x at 1 tonight", (27, 1, 0)), ("x on monday at 10", (28, 10, 0)), ("x in 20 minutes", (26, 14, 25)), ("x in an hour and a half", (26, 15, 35)),
    ("x in half an hour", (26, 14, 35)), ("x in twenty five minutes", (26, 14, 30)), ("x in 1 hour and 20 minutes", (26, 15, 25)), ("in 2 hours x", (26, 16, 5)),
    ("x at 16:30", (26, 16, 30)), ("x at 12", (27, 0, 0)), ("x at noon", (27, 12, 0))])
def test_times(said, moment):
    day, hour, minute = moment
    assert when.split(said, SATURDAY)[0] == (datetime.datetime(2026, 12, day, hour, minute), "x")


@pytest.mark.parametrize("said, at, days", [
    ("every day at 9 x", "09:00", []), ("x every night at 11", "23:00", []), ("x every weekday at 7:30", "07:30", [0, 1, 2, 3, 4]), ("x on weekends at 10", "10:00", [5, 6]),
    ("x every monday and thursday at 6 in the evening", "18:00", [0, 3]), ("at 5 every day x", "17:00", []), ("x every day at 8 pm", "20:00", [])])
def test_times_that_come_back(said, at, days):
    assert when.split(said, SATURDAY)[0] == ({"kind": "time", "at": at, "days": days}, "x")


@pytest.mark.parametrize("said", ["put 3 keys at the door", "x at 25", "x at 9:75", "look at 5 cups", "what is in the drawer", "x in the kitchen"])
def test_not_a_time(said):
    assert when.split(said, SATURDAY) == []


def test_between():
    at = lambda h: SATURDAY.replace(hour=h)
    assert between(at(23), "22:00", "05:00") and between(at(3), "22:00", "05:00") and not between(at(12), "22:00", "05:00")
    assert between(at(19), "18:00", None) and not between(at(17), "18:00", None)


class Home:
    """Two rooms with three cameras, without pictures."""

    def __init__(self):
        room = lambda name: Some(name=name, presence=Some(here=False), lit=[], cameras=[], recognised_at={}, stranger=False, names=[], recognised=[])
        self.bedroom, self.kitchen = room("bedroom"), room("kitchen")
        self.rooms, self.watchers = [self.bedroom, self.kitchen], []
        for name, r in (("desk", self.bedroom), ("bed", self.bedroom), ("kitchen", self.kitchen)):
            w = Some(name=name, room=r.name, identities=[], people=[])
            self.watchers.append(w)
            r.lit.append(w)
            r.cameras.append(w)
        self.working = self.watchers

    def seen_lately(self, name):
        return False


@pytest.fixture
def world(store):
    """`w.pass_(seconds)` lets time go by; `w.said` is what was said out loud, `w.shown` what was only written down."""
    a = Assistant(store)
    a.hands = Hands(store, FakeComputer(), sleep=lambda s: None)
    a.hands.computer.idle = lambda: None
    a.house = home = Home()
    now, said, shown, sent = [SATURDAY.timestamp()], [], [], []
    a.routines = r = Routines(a, Weather(store), lambda words, quiet=False: (shown if quiet else said).append(words), sent.append, clock=lambda: now[0])
    store.add_face("tsiv", __import__("numpy").eye(4, dtype="float32")[0]) if hasattr(store, "add_face") else None
    store.set_state("owner", "tsiv")

    def settle():
        for t in threading.enumerate():
            if t.name == "routine":
                t.join(5)

    def pass_(seconds, step=2.0):
        end = now[0] + seconds
        while now[0] < end:
            now[0] = min(end, now[0] + step)
            for room in home.rooms:
                for camera in room.lit:
                    room.recognised_at.update({n: now[0] for _, n in camera.identities if n})
            r.tick()
        settle()

    def person(camera, name=None, stranger=False):
        """Somebody is at this camera now. No name: nobody there any more."""
        w = next(w for w in home.watchers if w.name == camera)
        room = next(x for x in home.rooms if x.name == w.room)
        w.people, w.identities = ([1], [((0, 0, 1, 1), name)]) if name is not None else ([], [])
        room.presence.here, room.stranger = any(c.people for c in room.cameras), stranger
    return Some(say=lambda words, voice=None: a.handle(words, voice).text, assistant=a, r=r, now=now, said=said, shown=shown, sent=sent, pass_=pass_, person=person,
                settle=settle, home=home, store=store, done=a.hands.computer.done, make=lambda words: r.understand(normalise(words)))


def test_a_timer_rings_until_somebody_says_something(world):
    assert world.say("Set a pasta timer for 8 minutes") == "8 minutes, pasta. Starting now."
    assert world.say("how long is left on the timer") == "1 timer: pasta in 8 minutes."
    world.pass_(470)
    assert world.said == []
    world.pass_(60)
    assert world.said == ["Your pasta timer is done."] * 2 and world.sent == ["Your pasta timer is done."]
    assert world.say("stop") == "Okay."
    world.pass_(120)
    assert len(world.said) == 2 and world.r.rows() == []


def test_a_timer_gives_up_in_the_end(world):
    world.say("timer for one minute")
    world.pass_(900)
    assert 5 <= len(world.said) <= 8


def test_cancel_a_timer_and_an_alarm(world):
    world.say("set a timer for 10 minutes")
    world.say("set a 5 minute timer for the eggs")
    assert world.say("cancel the eggs timer") == "Okay, the timer is off."
    assert world.say("cancel all timers") == "Okay, the timer is off."
    assert world.say("wake me up at 7") == "I'll wake you tomorrow at 7:00 AM."
    assert world.say("turn off the alarm") == "Okay, the alarm is off."
    assert world.say("what timers do I have") == "There is no timer set."


def test_an_alarm_with_a_snooze(world):
    world.say("wake me up at 7")
    world.pass_(17 * 3600, 20)
    assert world.said[0] == "Good morning. Time to get up."
    world.r.ringing = {"id": "x", "say": "Up.", "next": world.now[0] + 99, "left": 3}
    assert world.say("snooze") == "I'll be back in 9 minutes."
    world.r.ringing = {"id": "x", "say": "Up.", "next": world.now[0] + 99, "left": 3}
    assert world.say("five more minutes") == "I'll be back in 5 minutes."


def test_reminders(world):
    assert world.say("Remind me to call my mum at 6") == "I'll remind you at 6:00 PM."
    assert world.say("remind me in 20 minutes about the oven") == "I'll remind you in 20 minutes."
    assert "at 6:00 PM: Don't forget to call your mum" in world.say("what reminders do I have")
    world.pass_(4 * 3600, 20)
    assert world.said == ["You wanted me to remind you about the oven.", "Don't forget to call your mum."] and len(world.sent) == 2


def test_the_old_reminder_still_works(world):
    assert "If you leave the bedroom" in world.say("remind me to take my wallet when I leave")
    assert "If you leave the bedroom" in world.say("remind me about my wallet")


def test_something_once_later(world):
    assert world.say("pause in 30 minutes") == "Okay. In 30 minutes, I'll pause the music."
    world.pass_(1900, 20)
    assert ("media", "pause") in world.done and world.r.rows() == []


def test_what_was_missed_while_off(world):
    world.say("remind me at 6 to call Fame")
    world.say("pause at 6")
    world.now[0] += 8 * 3600
    world.pass_(4)
    assert world.said == ["While I was off, at 6:00 PM: Don't forget to call fame."] and "I was off when I should have done this" in world.shown[0] and world.done == []


def test_a_rule_at_a_time(world):
    assert world.say("every weekday at 9 open discord") == "Okay. On weekdays at 9:00 AM, I'll open discord."
    world.pass_(24 * 3600, 20)      # Sunday
    assert world.done == []
    world.pass_(24 * 3600, 20)
    assert world.done == [("start", "Discord")]


def test_at_the_desk(world):
    assert "at the desk after 6:00 PM" in world.say("when I sit at my desk after 6, open unity")
    world.pass_(100)
    world.person("desk", "tsiv")
    world.pass_(60)
    assert world.done == []                             # it is five past two
    world.now[0] = SATURDAY.replace(hour=18, minute=30).timestamp()
    world.pass_(10)
    assert world.done == [("start", "Unity Hub")]
    world.pass_(300)
    world.person("desk")
    world.pass_(60)
    world.person("desk", "tsiv")                        # only fetched a glass of water
    world.pass_(60)
    assert len(world.done) == 1
    world.person("desk")
    world.pass_(700)
    world.person("desk", "fame")                        # somebody else
    world.pass_(60)
    assert len(world.done) == 1
    world.person("desk", "tsiv")
    world.pass_(10)
    assert len(world.done) == 2


def test_leaving_a_place(world):
    world.say("when I leave the desk pause the music")
    world.person("desk", "tsiv")
    world.pass_(60)
    world.person("desk")
    world.pass_(30)
    assert world.done == []
    world.pass_(60)
    assert world.done == [("media", "pause")]


def test_leaving_and_coming_home(world):
    world.say("when everyone leaves pause the music and turn on the guard")
    world.say("when I come home greet me and turn off the guard")
    world.person("bed", "tsiv")
    world.pass_(30)
    world.person("bed")
    world.pass_(9 * 60)
    assert world.said == []
    world.pass_(90)
    assert world.said == ["It looks like everyone left, so in a minute I'll switch things off. Say anything if you're still here."] and world.done == []
    world.pass_(90)
    assert world.done == [("media", "pause")] and world.store.get_state("guard") is True and not world.r.home
    world.pass_(3 * 3600, 20)
    world.person("kitchen", "")                         # the face can't be seen yet
    world.pass_(10)
    assert len(world.said) == 1
    world.person("kitchen", "tsiv")
    world.pass_(4)
    assert world.said[1:] == ["Welcome back, Tsiv. You were out for 3 hours."] and world.store.get_state("guard") is False
    world.pass_(300)
    assert len(world.said) == 2


def test_still_here_after_all(world):
    world.say("when everyone leaves pause the music")
    world.person("bed", "tsiv")
    world.pass_(30)
    world.person("bed")
    world.pass_(10 * 60 + 20)
    assert len(world.said) == 1
    world.say("I'm still here")
    world.pass_(9 * 60)
    assert world.done == [] and world.r.home


def test_dark_at_night_is_not_gone(world):
    world.say("when everyone leaves pause the music")
    world.now[0] = SATURDAY.replace(hour=23, minute=30).timestamp()
    world.person("bed", "tsiv")
    world.pass_(30)
    world.person("bed")
    world.home.bedroom.lit = []
    world.pass_(3 * 3600, 20)
    assert world.r.home and world.said == [] and world.done == []


def test_saying_that_i_leave(world):
    world.say("when everyone leaves pause the music")
    world.person("desk", "tsiv")
    world.pass_(10)
    assert world.say("I'm leaving") == "See you later."
    world.settle()
    assert world.done == [("media", "pause")]
    world.pass_(60)                                     # shoes
    assert world.r.home is False
    world.person("desk")
    world.pass_(400)
    assert world.r.home is False and world.said == []


def test_the_first_time_in_the_morning(world):
    world.say("every morning give me the briefing")
    world.say("remind me to pay the rent at 5 pm on monday")
    world.now[0] = datetime.datetime(2026, 12, 28, 3, 0).timestamp()
    world.person("bed", "tsiv")
    world.pass_(60)
    world.person("bed")
    world.pass_(5 * 3600 + 600, 20)                     # 8:11
    world.person("kitchen", "tsiv")
    world.pass_(20)
    world.pass_(3600, 20)
    assert len(world.said) == 1
    assert world.said[0] == "Good morning, Tsiv. It's 8:11 AM on Monday 28 December. Today: at 5:00 PM, pay the rent."


def test_words_of_my_own(world):
    assert world.say("when I say movie time, pause and open discord").startswith('Okay. When you say "movie time"')
    assert world.say("Movie time!") == "On it."
    world.settle()
    assert world.done == [("media", "pause"), ("start", "Discord")]
    assert "already means something" in world.say("when I say pause, open discord")


def test_a_thing(world, monkeypatch):
    rows = [{"name": "keys", "label": "key"}]
    real = world.store.objects
    monkeypatch.setattr(world.store, "objects", lambda *a, **k: rows if k.get("visible") else real(*a, **k))
    world.say("when my keys are gone tell me")
    world.pass_(60)
    rows.clear()
    world.pass_(20)
    assert world.said == []
    world.pass_(60)
    assert world.said == ["I can't see the keys any more."]
    rows.append({"name": "keys", "label": "key"})
    world.pass_(60)
    assert len(world.said) == 1


def test_a_stranger(world):
    world.say("when someone I don't know comes into the kitchen, send me a message that someone is in the kitchen")
    world.pass_(100)
    world.person("kitchen", "tsiv")
    world.pass_(20)
    assert world.sent == []
    world.person("kitchen", "", stranger=True)
    world.pass_(20)
    assert world.sent == ["Someone is in the kitchen."]


def test_ghost_mode_sees_nobody(world):
    world.say("when someone comes into the kitchen open discord")
    world.pass_(100)
    world.store.ghost = True
    world.person("kitchen", "tsiv")
    world.pass_(60)
    assert world.done == []


def test_quiet_at_night(world):
    world.say("every day at 11:30 pm say hello world")
    world.say("remind me to take the pill at 11:45 pm")
    world.pass_(10 * 3600, 20)
    assert world.shown == ["Hello world."] and world.said == ["Don't forget to take the pill."]


def test_a_failing_step_does_not_stop_the_rest(world):
    world.say("when I say good night turn off the lights and pause")
    assert world.say("good night") == "Good night."
    world.settle()
    assert world.done == [("media", "pause")] and "don't have any lights" in world.shown[0] and world.said == []


def test_list_and_change_rules(world):
    assert world.say("what are my rules").startswith("There are none yet")
    world.say("when I say movie time open discord")
    world.say("every day at 9 say wake up everybody")
    listed = world.say("what are my rules")
    assert '1. When you say "movie time": open discord' in listed and '2. Every day at 9:00 AM: say "Wake up everybody"' in listed
    assert world.say("turn off rule 2") == "That rule is off now: Every day at 9:00 AM."
    assert "(off)" in world.say("what are my rules")
    assert world.say("delete the rule about movie time") == 'I deleted the rule: When you say "movie time".'
    assert len(world.r.rules()) == 1


def test_who_may_make_rules(world):
    guest = Voice(object())
    assert "don't see Tsiv's face" in world.say("turn off the main pc in 10 minutes", guest)
    assert world.r.rows() == []
    world.store.enroll("tsiv", "bypass", [1.0, 0.0])
    assert "won't change anything" in world.say("when I say movie time open discord", guest)
    assert world.say("set a timer for 5 minutes", guest).startswith("5 minutes")


def test_a_guests_rule_does_not_open_files(world):
    world.say("open my cv in 1 minute", Voice(object()))
    world.pass_(90)
    assert world.done == [] and any("can't find" in s or "called" in s for s in world.said + world.shown)


def test_the_rules_there_are_at_first(world):
    world.r.seed()
    assert len(world.r.rules()) == 4
    for row in world.r.rules():
        world.r.remove(row["id"])
    world.r.seed()
    assert world.r.rules() == []


def test_a_place_i_do_not_know(world):
    assert "Mine are: bed, bedroom, desk and kitchen" in world.say("when I sit at the workbench open unity")


def test_claude_can_plan(world):
    assert world.assistant._claude_plans("remind me tomorrow at 9 am to pay the rent", None) == "I'll remind you tomorrow at 9:00 AM."
    assert "don't understand" in world.assistant._claude_plans("juggle", None)


def test_the_weather(world, monkeypatch):
    assert "Which town" in world.say("what's the weather")
    monkeypatch.setattr(world.r.weather, "words", lambda tomorrow=False: "Sunny.")
    monkeypatch.setattr(type(world.r.weather), "city", property(lambda s: "Athens"))
    assert world.say("what's the weather like tomorrow") == "Sunny."
    assert world.say("give me the briefing").startswith("Good afternoon. It's 2:05 PM on Saturday 26 December. Sunny.")


def test_too_many(world):
    for _ in range(60):
        world.say("set a timer for 10 minutes")
    assert "enough" in world.say("set a timer for 10 minutes")


def test_the_loop_survives_a_problem(world, monkeypatch):
    monkeypatch.setattr("cheddar.routines.TICK", 0.01)
    calls = []
    monkeypatch.setattr(world.r, "tick", lambda: calls.append(1) or 1 / 0)
    world.r.start()
    time.sleep(0.2)
    world.r.stop()
    assert len(calls) > 2


def test_nonsense_is_not_kept(world):
    with pytest.raises(CheddarError):
        world.make("set a timer for 900 hours")
    for words in ("when was my wallet last here", "if I ask you something will you answer", "where are my keys", "my keys are in the drawer", "when", "every day"):
        assert world.make(words) is None


def test_greetings_can_start_something(world):
    assert world.say("good night") == "Good night."
    for greeting in ("good night", "good morning"):
        assert world.say(f"when I say {greeting}, turn everything off").startswith(f'Okay. When you say "{greeting}", ')
    # A phrase that means something already is refused as a whole, not cut somewhere else.
    before = len(world.r.rows())
    world.say("when I say where are my keys, turn everything off")
    assert len(world.r.rows()) == before == 2


def test_every_example_in_the_guide_is_understood(world, monkeypatch):
    """docs/control.md promises these, so none of them may need Claude."""
    import re
    from pathlib import Path

    from cheddar import music
    from cheddar.gaming import Gaming
    monkeypatch.setattr(music, "find_videos", lambda words: [("aaaaaaaaaaa", "A video", "Somebody")])
    fame = {"id": "f1", "name": "Fame", "called": "Fame's pc"}
    called, told = [], []
    world.assistant.gaming = Gaming(world.assistant.store)
    world.assistant.friends = Some(on=True, link=Some(friends=lambda: [fame]), command=lambda friend, order: told.append(order) or "Said.")
    world.assistant.calls = Some(handle=lambda t, voice: None, start=lambda friend, video: called.append(video) or "Calling Fame.")
    monkeypatch.setattr(world.assistant, "_ask_claude", lambda said, voice: pytest.fail(f"not understood: {said}"))
    monkeypatch.setattr(world.assistant.hands, "places", lambda: {"here": ["main pc", "computer"], "a1": ["laptop"], "tv": ["tv"]})
    monkeypatch.setattr(world.r.weather, "words", lambda *a: "Sunny.")
    guide = (Path(__file__).parent.parent / "docs" / "control.md").read_text(encoding="utf-8")
    said = re.findall(r'"([^"]+)"', guide.split("## What you can say")[1].split("If it doesn't understand")[0])
    assert len(said) > 35
    for words in said:
        if not words.startswith("my city"):  # that asks the internet
            world.assistant.pending = None
            assert world.say(words), words
    assert called == [False, True] and told == [{"do": "say", "what": "Dinner is ready."}]
