"""Medicine: reminders that come once whatever the clock does, and answers that keep what was said apart from what was seen."""

import datetime
import os
import time

import pytest

from cheddar import CheddarError
from cheddar.medicine import Medicine, understand


def at(day, hour, minute=0, month=6):
    return datetime.datetime(2026, month, day, hour, minute).timestamp()


@pytest.fixture
def med(store):
    said, sent, now = [], [], [at(1, 7)]
    m = Medicine(store, said.append, sent.append, clock=lambda: now[0])
    m.said, m.sent, m.now, m.there = said, sent, now, [True]
    m.away = lambda: not m.there[0]

    def until(moment, step=30):
        while now[0] < moment:
            now[0] += step
            m.tick()
    m.until = until
    return m


def handled(store, name, when, who=""):
    store.put("INSERT INTO events (object_id, name, kind, at, since, who, place, room) VALUES (NULL, ?, 'moved', ?, ?, ?, '', 'bedroom')", name, when, when, who)


@pytest.mark.parametrize("words, name, amount, times, days", [
    ("vitamin d every morning at 9", "vitamin d", "", ["09:00"], []), ("two pills at 8 and 20", "pills", "two", ["08:00", "20:00"], []), ("my iron at 9 every evening", "iron", "", ["21:00"], []),
    ("500 mg of metformin at 8 am and 8 pm", "metformin", "500 mg", ["08:00", "20:00"], []), ("one pill at 8, 14 and 20", "pill", "", ["08:00", "14:00", "20:00"], []),
    ("my pills on mondays and thursdays at 9", "pills", "", ["09:00"], [0, 3]), ("magnesium at half past eleven at night", "magnesium", "", ["23:30"], []), ("two tablets of magnesium before bed", "magnesium", "two tablets", [], []),
    ("μαγνήσιο every day at 8", "μαγνήσιο", "", ["08:00"], [])])
def test_what_is_taken_when(words, name, amount, times, days):
    found = understand(words)
    assert (found["name"], found["amount"], found["times"], found["days"]) == (name, amount, times, days)


def test_what_is_not_medicine():
    for words in ("the bus every day at 8", "the dog out every morning at 7", "my kids to school at 8", "a shower every morning at 9", "it every day", "notes every day at 9"):
        assert understand(words) is None, words


def test_a_day_without_an_answer(med):
    assert med.add("vitamin D", ["09:00"]) == "Okay, I'll remind you at 9:00 AM."
    med.until(at(1, 8, 59))
    assert not med.said
    med.until(at(1, 9, 1))
    assert med.said == ["Time for your vitamin D."] and not med.asking
    med.until(at(1, 9, 22))
    assert med.said[1:] == ["Did you take your vitamin D?"] and med.asking and not med.sent
    med.until(at(2, 8, 50))
    assert len(med.said) == 2 and med.sent == ["I don't know whether your vitamin D was taken. Nobody said."]
    assert med.today("", "vitamin d") == "It's due at 9:00 AM."
    med.until(at(2, 9, 1))
    assert len(med.said) == 3


def test_told(med):
    med.add("vitamin D", ["09:00"])
    med.until(at(1, 9, 5))
    assert med.answer("", "taken", "it") == "Noted."
    med.until(at(1, 12))
    assert len(med.said) == 1 and not med.sent
    assert med.today("", "vitamins") == "You said yes at 9:05 AM."
    assert med.answer("", "taken", "it") is None, "hours later, that is about something else"
    assert med.answer("", "taken", "vitamin d") == "You said yes at 9:05 AM.", "it isn't written down twice"


def test_said_before_the_time(med):
    med.add("vitamin D", ["09:00"])
    med.until(at(1, 8, 10))
    med.answer("", "taken", "vitamin d")
    med.until(at(1, 12))
    assert not med.said and med.today("", "vitamin d") == "You said yes at 8:10 AM."


def test_at_another_time_than_usual(med):
    med.add("ibuprofen", [])
    med.now[0] = at(1, 15, 30)
    assert med.answer("", "taken", "ibuprofen") == "Noted." and med.today("", "ibuprofen") == "You said yes at 3:30 PM."


def test_seen_is_not_told(med, store):
    med.add("vitamin D", ["09:00"], thing="vitamin bottle")
    store.set_state("owner", "Kostas")
    handled(store, "vitamin bottle", at(1, 8, 57), "Kostas")
    med.until(at(1, 9, 1))
    assert med.said == ["Did you take your vitamin D?"], "it asks, and claims nothing"
    med.until(at(1, 14))
    assert med.today("", "vitamin d") == "I saw you with it at 8:57 AM, but you didn't say."
    assert med.history(med.rows()[0])[0]["how"] == ""
    store.set_state("owner", "Somebody Else")
    assert med.today("", "vitamin d").startswith("I saw somebody with it")


def test_the_box_is_moved_after_the_reminder(med, store):
    med.add("vitamin D", ["09:00"], thing="vitamin bottle")
    med.until(at(1, 9, 2))
    handled(store, "vitamin bottle", at(1, 9, 3))
    med.until(at(1, 9, 5))
    assert len(med.said) == 1
    med.until(at(1, 9, 8))
    assert med.said[1:] == ["Did you take your vitamin D?"]


def test_yes_no_and_skip(med):
    med.add("vitamin D", ["09:00"])
    med.add("iron", ["09:00"])
    med.until(at(1, 9, 21))
    assert med.said == ["Time for your vitamin D and iron.", "Did you take your vitamin D and iron?"] or med.said[0] == "Time for your vitamin D and your iron."
    assert med.not_yet("") == "Okay, I'll ask again in 20 minutes." and med.not_yet("") is None
    med.until(at(1, 9, 45))
    assert len(med.said) == 3 and med.answer("", "taken", asked=True) == "Noted." and not med.asking
    assert med.answer("", "taken", asked=True) is None
    med.until(at(2, 9, 1))
    assert med.answer("", "skipped", "iron") == "Okay, skipped."
    assert med.today("", "iron") == "You said you skipped it at 9:01 AM." and "didn't say" in med.today("", "vitamin d")


def test_two_a_day_and_midnight(med):
    med.add("pills", ["08:00", "23:50"], "two")
    med.until(at(1, 8, 1))
    med.answer("", "taken", "them")
    med.until(at(2, 0, 11))
    assert med.said == ["Time for your two pills.", "Time for your two pills.", "Did you take your two pills?"]
    med.answer("", "taken", asked=True)
    assert med.today("", "pills") == "You said yes at 12:11 AM."
    assert [(h["day"], h["time"], h["how"]) for h in med.history(med.rows()[0])] == [("2026-06-02", "23:50", ""), ("2026-06-02", "08:00", ""), ("2026-06-01", "23:50", "taken"), ("2026-06-01", "08:00", "taken")]


def test_a_restart_asks_nothing_twice_and_catches_up(med, store):
    med.add("vitamin D", ["09:00"])
    med.until(at(1, 9, 5))
    again = Medicine(store, med.said.append, med.sent.append, clock=med.clock)
    again.tick()
    assert len(med.said) == 1
    med.now[0] = at(2, 11)
    again = Medicine(store, med.said.append, med.sent.append, clock=med.clock)
    again.tick()
    assert med.said[1:] == ["Time for your vitamin D."], "two hours late is better than not at all"
    med.now[0] = at(5, 18)
    again = Medicine(store, med.said.append, med.sent.append, clock=med.clock)
    again.tick()
    assert len(med.said) == 2, "nine hours late isn't"
    assert [h["day"] for h in again.history(again.rows()[0])] == [f"2026-06-0{d}" for d in (5, 4, 3, 2, 1)]


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs a time zone that can be changed")
def test_summer_time(med):
    before = os.environ.get("TZ")
    try:
        os.environ["TZ"] = "Europe/Athens"
        time.tzset()
        for month, day in ((3, 29), (10, 25)):       # the clock jumps over 3:30, and shows it twice
            med.forget()
            med.said.clear()
            med.now[0] = at(day - 1, 12, month=month)
            med.add("vitamin D", ["09:00"])
            med.add("iron", ["03:30"])
            due = []
            for _ in range(3 * 24 * 60):
                med.now[0] += 60
                n = len(med.said)
                med.tick()
                if len(med.said) > n and med.said[-1].startswith("Time"):
                    due.append(datetime.datetime.fromtimestamp(med.now[0]).strftime("%d %H:%M"))
            assert [d for d in due if "09:" in d] == [f"{d:02d} 09:00" for d in range(day, day + 3)]
            assert len(due) == 6, due
    finally:
        os.environ.pop("TZ") if before is None else os.environ.update(TZ=before)
        time.tzset()


def test_ghost_mode_still_reminds_but_writes_nothing(med, store):
    med.add("vitamin D", ["09:00"])
    store.ghost = True
    med.until(at(1, 9, 3))
    assert med.said == ["Time for your vitamin D."]
    med.answer("", "taken", "it")
    assert med.today("", "vitamin d") == "You said yes at 9:03 AM." and not med.taken.rows()
    store.ghost = False
    med.until(at(1, 9, 5))
    assert med.taken.rows()[0]["how"] == "taken" and "unsaved" not in med.taken.rows()[0]


def test_nobody_home(med):
    med.add("vitamin D", ["09:00"])
    med.there[0] = False
    med.until(at(1, 9, 1))
    assert not med.said and med.sent == ["Time for your vitamin D."]


def test_everybody_has_their_own(med):
    med.add("iron", ["09:00"])
    med.add("iron", ["09:00"], who="Maria")
    med.until(at(1, 9, 1))
    assert sorted(med.said) == ["Maria, time for your iron.", "Time for your iron."]
    med.answer("Maria", "taken", "it")
    assert med.today("Maria", "iron").startswith("You said yes") and "didn't say" in med.today("", "iron") and med.today("Fame", "iron") == ""


def test_one_answer_is_not_everybody_s(med):
    med.add("iron", ["09:00"])
    med.add("iron", ["09:00"], who="Maria")
    med.until(at(1, 9, 21))
    assert med.answer("Maria", "taken", asked=True) == "Noted." and med.asking and "didn't say" in med.today("", "iron")
    assert med.not_yet("Maria") is None and med.answer("", "taken", asked=True) == "Noted." and not med.asking


def test_names_that_are_nearly_the_same(med):
    med.add("vitamin D", ["09:00"])
    med.add("omega 3", ["09:00"])
    assert not med.named("vitamin c", "") and not med.named("omega 6", "") and not med.named("vitamin b12", "")
    assert [m["name"] for m in med.named("vitamins", "")] == ["vitamin D"] and len(med.named("pills", "")) == 2


def test_days_changes_and_the_page(med):
    med.add("vitamin D", ["09:00"], days=[1])
    med.until(at(1, 12))
    assert not med.said and med.today("", "vitamin d") == "It isn't due today."
    med.until(at(2, 9, 1))
    assert len(med.said) == 1
    assert med.add("vitamin d", ["10:00"]) and len(med.rows()) == 1 and med.rows()[0]["name"] == "vitamin D"
    row = med.rows()[0]
    med.until(at(3, 10, 1))
    med.mark(row["id"], "2026-06-03", "10:00", "taken")
    assert med.history(row)[0]["how"] == "taken"
    med.mark(row["id"], "2026-06-03", "10:00", "")
    assert med.history(row)[0]["how"] == ""
    for wrong in ((row["id"], "2026-06-03", "11:00"), (99, "2026-06-03", "10:00")):
        with pytest.raises(CheddarError):
            med.mark(*wrong, "taken")
    med.remove(row["id"])
    assert not med.rows() and not med.taken.rows()
