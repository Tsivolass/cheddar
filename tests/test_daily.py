import time
import urllib.error
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest

from cheddar import CheddarError, agenda, changes, daily
from cheddar.agenda import Agenda, read
from cheddar.changes import Scenes
from cheddar.commands import Assistant, Voice
from cheddar.habits import Habits, Outings
from cheddar.routines import Routines
from cheddar.store import Store
from cheddar.weather import Weather


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path)
    yield store
    store.close()


class Brain:
    available = True

    def __init__(self):
        self.asked, self.food = [], []

    def ask(self, question, remember, look, hands=None, about="", style=""):
        self.asked.append((question, about, style, hands))
        return "Paris."

    def groceries(self, frames):
        return self.food

    def forget(self):
        pass


@pytest.fixture
def me(store):
    a = Assistant(store, brain=Brain())
    a.routines = Routines(a, Weather(store), lambda words, quiet=False: None)
    a.agenda, a.habits = Agenda(store), Habits(store, a.routines)
    return a


def says(me, words, voice=None):
    return me.handle(words, voice).text


GUEST = Voice(np.ones(4, np.float32))


# -- facts ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("said, kept", [
    ("I'm allergic to nuts", "I'm allergic to nuts"), ("Remember that I don't eat meat", "I don't eat meat"), ("I hate coriander.", "I hate coriander"),
    ("my favourite colour is green", "My favourite colour is green"), ("I am vegetarian", "I'm vegetarian"), ("I really like jazz", "I really like jazz"),
    ("remember that my shoe size is 43", "My shoe size is 43"), ("I work at a bakery", "I work at a bakery")])
def test_it_keeps_what_you_say_about_yourself(me, said, kept):
    assert says(me, said) == "I'll remember that."
    assert [r["words"] for r in me.store.facts()] == [kept]


def test_a_birthday_without_an_apostrophe(me):
    me.store.add_face("fame", np.ones(4, np.float32))
    says(me, "fames birthday is May 21")
    says(me, "james birthday is May 22")
    assert {r["who"] for r in me.store.facts()} == {"Fame", "James"}
    assert says(me, "when is fames birthday").startswith("21 May")


@pytest.mark.parametrize("said", ["I'd like to see a film", "I like to know when the shop opens", "I'm looking for my keys", "I think so", "I have three cables in the drawer",
                                  "I'm home", "I want you to play some jazz", "remember my face", "I am trusted", "my favourite mug is on the desk"])
def test_other_sentences_are_not_facts(me, said):
    says(me, said)
    assert not me.store.facts()


def test_what_it_knows_reaches_claude_and_comes_back_in_your_words(me):
    says(me, "I'm allergic to nuts")
    assert says(me, "what do you know about me") == "You're allergic to nuts."
    assert says(me, "what am I allergic to") == "You're allergic to nuts."
    says(me, "suggest a good film")
    assert "I'm allergic to nuts" in me.brain.asked[-1][1]
    assert me.brain.asked[-1][3] is None
    assert says(me, "forget that I'm allergic to nuts") == "Forgotten."
    assert not me.store.facts()


@pytest.mark.parametrize("said, day", [("Fame's birthday is 3 May", "05-03"), ("fame's birthday is on may 3rd", "05-03"), ("Fame's birthday is the third of may", "05-03"),
                                       ("Fame's birthday is May twenty first 1999", "05-21"), ("Fame's birthday is on the 31st of december", "12-31")])
def test_birthdays(me, said, day):
    assert says(me, said) == "Noted."
    row = me.store.facts()[0]
    assert (row["who"], row["day"]) == ("Fame", day)
    assert says(me, "when is Fame's birthday").startswith(daily.shown_day(day))


def test_birthdays_can_change_and_are_in_the_briefing(me):
    today = datetime.now()
    says(me, "my birthday is 3 may")
    says(me, f"my birthday is {today.day} {daily.MONTHS[today.month - 1]}")
    assert len(me.store.facts()) == 1
    assert "Happy birthday!" in me.routines.briefing()
    assert says(me, "Fame's birthday is 31 february") == "There is no such day."


def test_a_stranger_neither_hears_nor_changes_what_it_knows(me):
    says(me, "I'm allergic to nuts")
    me.store.enroll("tsiv", "bypass", np.ones(4, np.float32))
    assert "nuts" not in says(me, "what do you know about me", GUEST)
    assert "don't recognise" in says(me, "I'm allergic to dogs", GUEST)
    says(me, "suggest a good film", GUEST)
    assert "nuts" not in me.brain.asked[-1][1]


def test_forgetting_everything_includes_facts_and_lists(me):
    for words in ("I'm allergic to nuts", "add milk to the shopping list", "I always take my keys", "add dentist to my calendar tomorrow at 5 pm"):
        says(me, words)
    me.store.forget_everything()
    assert not me.store.facts() and not me.store.get_state("shopping") and not me.store.get_state("entries") and not me.store.get_state("always take")


# -- what is different --------------------------------------------------------------------------------------------------

def seen(store, name, place, at, number=None):
    return store.save_sighting(number, name, name, place, (.1, .1, .2, .2), at=at, room="bedroom")


def test_net_changes_leave_out_what_is_back(store):
    now = time.time()
    phones = seen(store, "headphones", "on the desk", now - 90000)
    mug, box, wallet = seen(store, "mug", "on the desk", now - 90000), seen(store, "box", "by the door", now - 600), seen(store, "wallet", "on the desk", now - 90000)
    store.log(phones, "headphones", "moved", "on the bed", now - 900)
    seen(store, "headphones", "on the bed", now - 900, phones)
    store.log(mug, "mug", "moved", "on the bed", now - 900)
    store.log(mug, "mug", "moved", "on the desk", now - 100)
    store.log(box, "box", "appeared", "by the door", now - 600)
    store.log(wallet, "wallet", "gone", "on the desk", now - 300)
    store.mark_gone(wallet)
    store.log(mug, "mug", "appeared", "on the desk", now - 90000)
    found = changes.net(store, now - 3600)
    assert [(c[0], c[1]["name"]) for c in found] == [("gone", "wallet"), ("moved", "headphones"), ("new", "box")]
    assert [changes.said(c, f"your {c[1]['name']}") for c in found] == [
        "your wallet is gone from the desk", "your headphones are now on the bed", "there is a new box by the door"]


@pytest.mark.parametrize("words, hours", [("this morning", 11), ("the last hour", 1), ("two hours ago", 2), ("3 pm", 5), ("yesterday", 24), ("last night", 21), ("9 pm", 23)])
def test_since_when(words, hours):
    now = datetime(2027, 1, 6, 20)
    assert now - changes.since(words, now, {}) == timedelta(hours=hours)


def test_since_i_left():
    now = datetime(2027, 1, 6, 20)
    left, back = now.timestamp() - 9000, now.timestamp() - 600
    assert changes.since("i left", now, {"here": True, "at": back, "was": left}).timestamp() == left
    assert changes.since("i left", now, {"here": False, "at": back, "was": left}).timestamp() == back


class Watcher:
    name, room, dark = "desk", "bedroom", False

    def __init__(self):
        self.frame, self.people, self.tracks = np.full((360, 640, 3), 90, np.uint8), [], []
        self.world = SimpleNamespace(confirmed=lambda: self.tracks)

    def current(self):
        return self.frame

    def picture(self, frame, quality=85):
        from cheddar.camera import encode_jpeg
        return encode_jpeg(frame, quality)


def test_pictures_of_before_and_after(me):
    now, w = time.time(), Watcher()
    me.house = SimpleNamespace(working=[w], watchers=[w], rooms=[])
    me.scenes = Scenes(me.store, me.house)
    me.scenes.keep(now - 7200)
    me.scenes.keep(now - 7000)       # too soon after
    assert len(me.store.scenes()) == 1
    box = seen(me.store, "box", "by the door", now - 600)
    me.store.log(box, "box", "appeared", "by the door", now - 600)
    w.tracks = [SimpleNamespace(object_id=box)]
    reply = me.handle("what's different since two hours ago")
    assert reply.text == "There is a new box by the door."
    import cv2
    picture = cv2.imread(str(me.store.snapshot_path(reply.snapshot)))
    assert picture.shape == (720, 1928, 3)
    assert says(me, "what has changed in the last half a minute") != ""
    me.store.keep_scene(b"x", "desk", "bedroom", now + 4 * 86400)
    assert len(me.store.scenes()) == 1 and len(list(me.store.snapshots.glob("*.jpg"))) == 2      # the old one is gone
    me.store.forget_everything()
    assert not list(me.store.snapshots.glob("*.jpg"))


def test_no_pictures_are_kept_in_ghost_mode(store):
    store.ghost = True
    scenes = Scenes(store, SimpleNamespace(working=[Watcher()]))
    with pytest.raises(Exception):  # noqa: B017  (whatever stops it)
        scenes.keep()
    assert not list(store.snapshots.glob("*.jpg"))


# -- leaving ----------------------------------------------------------------------------------------------------------------

@pytest.fixture
def out(me):
    w = Watcher()
    me.house = SimpleNamespace(working=[w], watchers=[w], rooms=[])
    me.outings = Outings(me.store, me.house, lambda r: r["place"])
    me.keys = seen(me.store, "keys", "on the desk", time.time())
    return me


def test_it_learns_what_you_take(out):
    now = time.time()
    for day in range(4):
        at = now - (5 - day) * 86400
        out.store.log(out.keys, "keys", "gone", "on the desk", at - 60)
        if day == 1:
            out.store.log(out.keys, "cup", "gone", "on the desk", at - 60)
        out.outings.left(at)
    assert out.outings.usual() == ["keys"]
    assert says(out, "do I have everything") == "You don't have your keys. They're on the desk."
    assert says(out, "I'm leaving") == "You don't have your keys. They're on the desk."


def test_telling_it_what_you_take(out):
    assert says(out, "I always take my keys and my wallet with me") == "Okay. If you leave without them, I'll say so."
    assert says(out, "what am I forgetting") == "You don't have your keys. They're on the desk."
    out.store.mark_gone(out.keys)
    assert says(out, "I'm leaving") == "See you later."
    assert says(out, "I don't take my keys any more") == "Okay, I won't mention that."
    assert out.outings.usual() == ["wallet"]


def test_a_word_at_the_door_once(out):
    says(out, "I always take my keys")
    assert out.outings.at_the_door() is None
    out.house.working[0].name, out.house.working[0].people = "front door", [(0, 0, 1, 1)]
    assert "keys" in out.outings.at_the_door()
    assert out.outings.at_the_door() is None


def test_the_phone_hears_what_stayed_behind(out):
    told = []
    out.routines.alert = told.append
    says(out, "I always take my keys")
    out.routines._set_home(False, time.time())
    assert told == ["You don't have your keys. They're on the desk."]


# -- habits --------------------------------------------------------------------------------------------------------------------

BLUE = {"do": "light", "way": "set", "colour": "blue"}


def nights(me, days, minute=0):
    base = datetime.now().replace(hour=23, minute=0, second=0, microsecond=0)
    for day in range(days, 0, -1):
        me.habits.clock = lambda day=day: (base - timedelta(days=day)).timestamp() + (minute * 60 if day % 2 else 0)
        me.habits.did([BLUE])
    me.habits.clock = lambda: base.timestamp()


def test_a_habit_is_offered_once_and_becomes_a_rule_only_with_a_yes(me):
    nights(me, 3)
    assert not me.habits.found()
    nights(me, 5, 8)
    assert me.habits.found()[0][0] == BLUE
    assert me.habits.offer([BLUE]) and me.habits.offer([BLUE]) is None       # once a day
    assert "Shall I do that by myself every day?" in says(me, "what are my habits")
    assert says(me, "yes").startswith("Okay, every day at 11:0")
    rule = me.routines.rows()[-1]
    assert rule["steps"] == [{"act": BLUE}] and rule["when"]["kind"] == "time"
    assert not me.habits.found()


def test_a_no_is_remembered(me):
    nights(me, 5)
    says(me, "what are my habits")
    assert says(me, "no thanks") == "Okay, I won't ask again."
    assert not me.habits.found() and not me.routines.rows()


def test_risky_things_are_never_a_habit(me):
    me.habits.did([{"do": "power", "way": "off"}, {"do": "close", "what": "x"}, {"do": "media", "way": "pause"}])
    assert not me.store.get_state("done", [])


# -- the calendar ------------------------------------------------------------------------------------------------------------------

def ics(*events):
    return "BEGIN:VCALENDAR\r\n" + "".join(f"BEGIN:VEVENT\r\n{e}\r\nEND:VEVENT\r\n" for e in events) + "END:VCALENDAR\r\n"


NOW = datetime(2027, 1, 6, 12)       # a Wednesday


def starts(words, days=60):
    return [datetime.fromtimestamp(e["start"]) for e in read(words, NOW) if e["start"] < (NOW + timedelta(days=days)).timestamp()]


@pytest.mark.parametrize("year", [1931, 1958, 1969, 1970, 1971, 2020])
def test_a_birthday_that_began_long_ago(year):
    """Windows can't convert times before 1970, and one such event mustn't take the others away."""
    lines = ["BEGIN:VCALENDAR"]
    for i, start in enumerate((f"DTSTART:{year}0503T170000Z", f"DTSTART;TZID=Europe/Athens:{year}0503T200000")):
        lines += ["BEGIN:VEVENT", f"UID:{i}", start, "RRULE:FREQ=YEARLY", f"SUMMARY:Birthday {i}", "END:VEVENT"]
    lines += ["BEGIN:VEVENT", "UID:x", "DTSTART:99991231T235959Z", "SUMMARY:Never", "END:VEVENT", "END:VCALENDAR"]
    found = agenda.read("\r\n".join(lines), datetime(2027, 1, 6, 20))
    assert {e["title"] for e in found} >= {"Birthday 0", "Birthday 1"}
    assert all(datetime.fromtimestamp(e["start"]).strftime("%Y%m") == "202705" for e in found if e["title"] != "Never")


def test_reading_a_calendar():
    found = read(ics("SUMMARY:Dentist\\, again\r\nLOCATION:Main\r\n  Street 5\r\nDTSTART:20270108T170000\r\nDTEND:20270108T180000",
                     "SUMMARY:Holiday\r\nDTSTART;VALUE=DATE:20270110\r\nDTEND;VALUE=DATE:20270112", "SUMMARY:Broken\r\nDTSTART:soon",
                     "SUMMARY:Off\r\nSTATUS:CANCELLED\r\nDTSTART:20270108T170000", "SUMMARY:Long ago\r\nDTSTART:20200108T170000"), NOW)
    assert [(e["title"], e["place"], e["all_day"]) for e in found] == [("Dentist, again", "Main Street 5", False), ("Holiday", "", True)]
    assert found[1]["end"] - found[1]["start"] == 2 * 86400


def test_time_zones():
    utc = read(ics("SUMMARY:A\r\nDTSTART:20270108T150000Z"), NOW)[0]
    athens = read(ics("SUMMARY:A\r\nDTSTART;TZID=Europe/Athens:20270108T170000"), NOW)[0]
    outlook = read(ics("SUMMARY:A\r\nDTSTART;TZID=GTB Standard Time:20270108T170000"), NOW)[0]
    assert utc["start"] == athens["start"] == outlook["start"]
    unknown = read(ics("SUMMARY:A\r\nDTSTART;TZID=Nowhere/Land:20270108T170000"), NOW)[0]
    assert datetime.fromtimestamp(unknown["start"]) == datetime(2027, 1, 8, 17)


@pytest.mark.parametrize("rule, days", [
    ("FREQ=WEEKLY;BYDAY=MO,WE", [(1, 6), (1, 11), (1, 13), (1, 18)]), ("FREQ=WEEKLY;INTERVAL=2", [(1, 6), (1, 20), (2, 3), (2, 17)]),
    ("FREQ=DAILY;COUNT=2", [(1, 6), (1, 7)]), ("FREQ=DAILY;UNTIL=20270108T235959", [(1, 6), (1, 7), (1, 8)]),
    ("FREQ=MONTHLY;BYDAY=1WE", [(1, 6), (2, 3), (3, 3)]), ("FREQ=MONTHLY;BYDAY=-1FR", [(1, 29), (2, 26)]), ("FREQ=MONTHLY;BYMONTHDAY=31", [(1, 31)]),
    ("FREQ=MONTHLY;BYMONTHDAY=-1", [(1, 31), (2, 28)]), ("FREQ=YEARLY", [(1, 6)]), ("FREQ=SOMETIMES", [(1, 6)])])
def test_what_comes_back(rule, days):
    found = starts(ics(f"UID:x\r\nSUMMARY:A\r\nDTSTART:20270106T170000\r\nRRULE:{rule}"))
    assert [(d.month, d.day) for d in found][:len(days)] == days
    assert all(d.hour == 17 for d in found)
    if "COUNT" in rule or "UNTIL" in rule:
        assert len(found) == len(days)


@pytest.mark.parametrize("until, last", [("20270108T170000", 8), ("20270108T165959", 7), ("20270108", 8)])
def test_the_last_one_of_a_series(until, last):
    assert starts(ics(f"UID:x\r\nSUMMARY:A\r\nDTSTART:20270106T170000\r\nRRULE:FREQ=DAILY;UNTIL={until}"))[-1].day == last
    exactly = datetime(2027, 1, 8, 17).astimezone(timezone.utc)
    for ends, day in ((exactly, 8), (exactly - timedelta(seconds=1), 7)):
        assert starts(ics(f"UID:x\r\nSUMMARY:A\r\nDTSTART:20270106T170000\r\nRRULE:FREQ=DAILY;UNTIL={ends:%Y%m%dT%H%M%SZ}"))[-1].day == day
    assert starts(ics("UID:x\r\nSUMMARY:A\r\nDTSTART;VALUE=DATE:20270106\r\nRRULE:FREQ=DAILY;UNTIL=20270108T000000Z"))[-1].day == 8


def test_one_of_a_series_that_moved_or_was_cancelled():
    found = starts(ics("UID:x\r\nSUMMARY:A\r\nDTSTART:20270106T170000\r\nRRULE:FREQ=DAILY;COUNT=4\r\nEXDATE:20270107T170000",
                       "UID:x\r\nSUMMARY:A\r\nRECURRENCE-ID:20270108T170000\r\nDTSTART:20270108T190000"))
    assert found == [datetime(2027, 1, 6, 17), datetime(2027, 1, 8, 19), datetime(2027, 1, 9, 17)]


@pytest.mark.parametrize("said, title, check", [
    ("add dentist to my calendar tomorrow at 5 pm", "Dentist", (1, 17)), ("put gym in my calendar on friday at 18:00", "Gym", (None, 18)),
    ("I have a dentist appointment tomorrow at 5 pm", "Dentist appointment", (1, 17)), ("add mum's visit to my calendar for tomorrow", "Mum's visit", (1, None))])
def test_your_own_entries(me, said, title, check):
    answer = says(me, said)
    row = me.store.get_state("entries")[0]
    then = datetime.fromtimestamp(row["at"])
    assert row["title"] == title and answer.startswith(title) and answer.endswith("It's in.")
    assert row["all_day"] == (check[1] is None) and then.hour == (check[1] or 0)
    if check[0]:
        assert (then.date() - datetime.now().date()).days == check[0]


def test_an_entry_on_a_date(me):
    says(me, "add exam to my calendar on 3 May at 9 am")
    then = datetime.fromtimestamp(me.store.get_state("entries")[0]["at"])
    assert (then.month, then.day, then.hour) == (5, 3, 9) and then > datetime.now()


def test_asking_about_the_day(me):
    assert "isn't connected" in says(me, "what do I have tomorrow")
    says(me, "add dentist to my calendar tomorrow at 5 pm")
    assert says(me, "what do I have tomorrow") == "Dentist at 5:00 PM."
    assert says(me, "what is next") == "Dentist, tomorrow at 5:00 PM."
    assert says(me, "when is the dentist") == "Tomorrow at 5:00 PM."
    assert says(me, "am I free today") == "Nothing today."
    assert says(me, "remove the dentist from my calendar") == "Dentist is off your calendar."
    assert says(me, "what do I have tomorrow") == "Nothing tomorrow." or "isn't connected" in says(me, "what do I have tomorrow")


def test_it_speaks_up_in_time(store):
    now, told = [NOW.timestamp()], []
    a = Agenda(store, lambda words, quiet=False: told.append(words), clock=lambda: now[0])
    a.online = read(ics("SUMMARY:Dentist\r\nLOCATION:Main Street 5\r\nDTSTART:20270106T140000", "SUMMARY:Call\r\nLOCATION:https://zoom.us/x\r\nDTSTART:20270106T150000",
                        "SUMMARY:Holiday\r\nDTSTART;VALUE=DATE:20270106"), NOW)
    for minutes in range(0, 200):
        now[0] = NOW.timestamp() + minutes * 60
        a.tick()
    assert told == ["You have to leave in 20 minutes: Dentist at 2:00 PM.", "Call in 10 minutes."]


def test_connecting_a_calendar(store):
    pages = {"https://x.test/good.ics": ics("SUMMARY:A\r\nDTSTART:20270108T170000"), "https://x.test/page": "<html>"}

    def fetch(address):
        if address not in pages:
            raise urllib.error.HTTPError(address, 404, "no", {}, None)
        return pages[address]
    a = Agenda(store, clock=NOW.timestamp, fetch=fetch)
    for bad, words in (("http://x.test/good.ics", "https"), ("https://x.test/page", "no calendar"), ("https://x.test/none", "404")):
        with pytest.raises(CheddarError, match=words):
            a.connect(bad)
    assert not a.link
    a.connect("webcal://x.test/good.ics")
    assert a.link == "https://x.test/good.ics" and len(a.online) == 1
    assert (store.folder / agenda.LINK_FILE).exists()
    a.connect("")
    assert not a.link and not a.online


# -- the kitchen ----------------------------------------------------------------------------------------------------------------------

def test_the_shopping_list(me):
    assert says(me, "add milk and some eggs to the shopping list") == "Milk and eggs are on the list."
    assert says(me, "we're out of coffee") == "Coffee is on the list."
    says(me, "add milk to my shopping list")
    assert says(me, "what's on the shopping list") == "Milk, eggs and coffee."
    assert says(me, "I bought milk") == "Crossed off."
    assert says(me, "what do we need") == "Eggs and coffee."
    says(me, "clear the shopping list")
    assert says(me, "what's on my shopping list") == "The shopping list is empty."


def test_the_fridge(me):
    me._best_view = lambda: np.zeros((4, 4, 3), np.uint8)
    me.brain.food = [{"name": "milk", "low": False}, {"name": "eggs", "low": False}]
    assert says(me, "look in the fridge").startswith("I see 2 things.\n")
    me.brain.food = [{"name": "eggs", "low": True}, {"name": "cheese", "low": False}]
    assert "Shall I put them on the shopping list?" in says(me, "check the fridge")
    assert says(me, "yes") == "Okay."
    assert me.store.get_state("shopping") == ["milk", "eggs"]
    assert says(me, "what's in the fridge") == "Eggs and cheese."
    assert says(me, "do we have milk") == "No." and says(me, "do we have any cheese").startswith("Yes")
    says(me, "I'm allergic to nuts")
    says(me, "what can I cook")
    assert "eggs, cheese" in me.brain.asked[-1][1] and "nuts" in me.brain.asked[-1][1]


# -- how it sounds ----------------------------------------------------------------------------------------------------------------------

def test_character_changes_the_words(me):
    assert says(me, "be more cheeky") == "Oh, you'll regret that."
    assert says(me, "thanks") == "Fine, fine."
    says(me, "suggest a good film")
    assert "teas" in me.brain.asked[-1][2]
    assert says(me, "be normal") == "Very well." and says(me, "thanks") == "Okay."


def test_another_voice(me):
    assert says(me, "use another voice") == "This is voice 2."
    assert says(me, "use voice 7") == "This is voice 7." and me.store.get_state("voice number") == 6
    assert "ten voices" in says(me, "use voice 12")
