"""What to take along when they go somewhere, and names that speech recognition doesn't get right."""

import time

import numpy as np
from types import SimpleNamespace

import pytest
from test_household import a  # noqa: F401  (a fixture)
from test_records import web  # noqa: F401  (a fixture)

from cheddar import text
from cheddar.commands import Voice

STUDIO = "Okay. When you say you're going to the studio, I'll remind you to take "


@pytest.fixture
def say(a):  # noqa: F811
    a.tools.going.clock = lambda: a.now[0]
    say = lambda words, voice=None: a.handle(words, voice).text
    say.a = a
    return say


@pytest.mark.parametrize("words, once", [
    ("Next time I'm going to the studio, before I go, remind me to get Hercules earphones with me.", True),
    ("When I tell you I'm leaving to go to the studio, remind me to take Hercules earphones with me.", False),
    ("Remind me to take Hercules earphones when I'm going to the studio", False),
    ("whenever I go to the studio remind me to bring Hercules earphones", False),
    ("next time I'm in the studio, tell me before I go to bring Hercules earphones", True)])
def test_every_way_to_say_it(say, words, once):
    assert say(words) == (STUDIO.replace("When you", "Next time you") if once else STUDIO) + "Hercules earphones."
    for going in ("I'm going to the studio.", "going to the studio", "Okay, I'm leaving for the studio now"):
        assert say(going) == "Take Hercules earphones."
    say.a.now[0] += 4 * 3600
    assert say("I'm going to the studio") == ("CLAUDE" if once else "Take Hercules earphones.")


def test_the_whole_conversation(say):
    say("When I'm going to the studio, remind me to take Hercules's earphones")
    assert say("In the Admiral laptop bag") == "What's in the Admiral laptop bag?"
    both = say("There's a guitar tuner. Remind me to take that when I'm going to the studio as well.")
    assert both.endswith(STUDIO + "the guitar tuner from the admiral laptop bag.")
    assert [i["name"] for i in say.a.store.stash_items()] == ["guitar tuner"]
    assert say("Remind me to take my cable as well") == STUDIO + "your cable."
    everything = "Take Hercules's earphones, the guitar tuner from the admiral laptop bag and your cable."
    assert say("Next time I go to the studio, what do I have to get with me?") == everything
    assert say("Didn't I tell you to remind me when I say going to the studio") == everything
    assert say("I'm going to the studio.") == everything
    assert say("Delete the last reminder.") == "Okay, that reminder is gone."
    assert say("Don't remind me to take the guitar tuner from the Admiral laptop bag as well.") == "Okay, I won't remind you about the guitar tuner from the admiral laptop bag."
    assert say("going to the studio") == "Take Hercules's earphones."
    assert say("Delete all the reminders I just set for the studio.") == "Okay, that reminder is gone."
    assert say("I'm going to the studio") == "CLAUDE"
    assert say("Delete the last reminder.") == "There are no reminders."


def test_the_thing_may_come_later(say):
    assert say("Next time I'm in the studio, tell me before I go to bring") == "Remind you to take what?"
    assert say("the earphones") == "Okay. Next time you say you're going to the studio, I'll remind you to take the earphones."
    assert say("when I'm going to the gym, remind me to") == "Remind you to take what?"
    assert say("when I'm going to the gym, remind me") == "Remind you to take what?"
    assert say("never mind") != "Okay. When you say you're going to the gym, I'll remind you to take never mind."


def test_other_things_to_do_and_twice_the_same(say):
    assert say("when I'm going to Daphne's, remind me to call my mum") == "Okay. When you say you're going to Daphne's, I'll remind you to call your mum."
    say("when I'm going to Daphne's, remind me to take the book")
    say("remind me to take the book when I go to Daphne's")
    assert say("I'm going to Daphne's") == "Take the book. Don't forget to call your mum."


def test_rules_from_before_belong_to_it(say):
    a = say.a  # noqa: F811
    a.routines.add("rule", {"kind": "phrase", "words": "going to the studio"}, [{"say": "Take hercules's earphones with you."}], "x")
    a.routines.add("rule", {"kind": "phrase", "words": "going to the studio"}, [{"say": "Take hercules's earphones with you."}], "x")
    assert len(a.routines.rules()) == 1
    assert say("I'm going to the studio") == say("going to the studio") == "Take hercules's earphones with you."
    assert say("delete the reminders for the studio") == "Okay, that reminder is gone." and not a.routines.rules()


def test_the_page(say):
    say("when I'm going to the studio, remind me to take the earphones")
    web = say.a.web  # noqa: F811
    row, = web("GET", "/api/going")[1]["rows"]
    assert (row["place"], row["words"], row["once"]) == ("the studio", "Take the earphones.", False)
    assert web.post("/api/going/remove", {"id": row["id"]})[0] == 200 and web.post("/api/going/remove", {"id": row["id"]})[0] == 404
    assert web("GET", "/api/going")[1]["rows"] == [] and say("what do I have to take to the studio").startswith("Nothing that I know of.")


def test_claude_can_use_the_same_words(say):
    assert say.a._claude_plans("when i'm going to the studio, remind me to take the earphones", None) == STUDIO + "the earphones."
    assert say.a._claude_plans("what do i have to take to the studio", None) == "Take the earphones."


@pytest.mark.parametrize("words", ["when I go to bed, remind me to take my pills", "remind me to take my wallet when I leave", "I'm going to sleep", "remind me to call mum at 6 pm",
                                   "what do I have in the drawer", "delete my wallet", "I'm going to the studio", "remind me about my wallet",
                                   "I'm going to the office party on Friday, what's the weather", "what time do I need to get to the office", "I'm going to office hours"])
def test_everything_else_stays_as_it_was(say, words):
    say("when I'm going to the office, remind me to take the badge")
    said = say(words)
    assert "badge" not in said and "going to bed" not in said


def test_names_that_are_hard_to_hear():
    for heard in ("deceive", "deceived", "chieve", "chief", "Tsiv", "tseev", "jeev"):
        assert text.heard_as(heard, ["tsiv", "fame", "maria"]) == "tsiv", heard
    for other in ("ana", "steven", "daphne", "maya", "david", "sofia", "dave"):
        assert text.heard_as(other, ["tsiv", "fame", "maria"]) is None, other


def test_my_owner_needs_no_name(say):
    a, voice = say.a, Voice(embedding=np.ones(8, np.float32))  # noqa: F811
    a.store.set_state("owner", "tsiv")
    assert say("delete my wallet", voice) == "I only delete things for a voice I know, and I don't know yours yet, Tsiv. Say: this is my voice."
    assert say("this is my voice", voice) == "Nice to meet you, Tsiv. You can change ghost mode and delete things."
    assert [p[:2] for p in a.store.people()] == [("tsiv", "bypass")]


@pytest.mark.parametrize("words", ["this is, tsiv, bypass", "This is deceive.", "This is deceived bypass.", "this is bypass"])
def test_a_misheard_name_is_the_one_i_know(say, words):
    a, voice = say.a, Voice(embedding=np.ones(8, np.float32))  # noqa: F811
    a.store.set_state("owner", "tsiv")
    say("delete my wallet", voice)
    assert say(words, voice).startswith("Nice to meet you, Tsiv.")


def test_a_wrong_name_is_put_right(say):
    a = say.a  # noqa: F811
    a.store.enroll("deceived", "bypass", np.ones(8, np.float32))
    a.store.set_state("owner", "tsiv")
    voice = Voice(name="deceived", tier="bypass", embedding=np.ones(8, np.float32))
    assert say("I said chieve, not deceived.", voice) == "Sorry, Tsiv. I've changed it."
    assert [p[:2] for p in a.store.people()] == [("tsiv", "bypass")]
    assert time.time() - a._asked_who > 90 and say("this is Bob", None) != "Nice to meet you, Bob."


def test_as_well_is_not_part_of_the_name(say):
    assert "as well" not in say("Remind me to take the guitar tuner from the Admiral laptop bag as well.")


def test_nobody_becomes_the_owner_by_a_name(say):
    a = say.a  # noqa: F811
    a.store.set_state("owner", "tsiv")
    a.store.enroll("bob", "trusted", np.ones(8, np.float32))
    bob = Voice(name="bob", tier="trusted", embedding=np.ones(8, np.float32))
    assert "Only a bypass voice" in say("I'm Tsiv, not Bob", bob) and [p[0] for p in a.store.people()] == ["bob"]
    assert "I only change that name" in say("I'm Tsiv, not Bob", Voice(embedding=np.ones(8, np.float32)))
    assert say("I'm Rob, not Bob", bob) == "Sorry, Rob. I've changed it."


# -- what was said on the first evening of 2027 ------------------------------------------------------------------------------------------------------


def test_deleting_what_we_just_spoke_about(say, a):  # noqa: F811
    say("when I'm going to the studio, remind me to take my earphones")
    say("when I'm going to the studio, remind me to take the guitar tuner")
    a.brain = SimpleNamespace(turns=[(time.time(), "which", "The only other reminder is about your earphones.")], available=False)
    assert say("Okay, delete that reminder too, I'm going to the studio now.") == "Okay, that reminder is gone. Take the guitar tuner."
    a.brain = None
    assert say("delete that reminder too") == "Okay, that reminder is gone." and say("delete that reminder") == "There are no reminders."


def test_a_reminder_that_hangs_on_a_thing(say, a):  # noqa: F811
    say("add my guitar tuner")
    say("remind me about my guitar tuner")
    assert any(r["important"] for r in a.store.objects())
    assert say("Okay, delete that reminder too, I'm going to the studio now.").startswith("Okay, that reminder is gone.")
    assert not any(r["important"] for r in a.store.objects()) and a.store.objects()


def test_misheard_questions(say):
    say("when I'm going to the studio, remind me to take the guitar tuner")
    assert say("Why do I have to take with me to the studio?") == "Take the guitar tuner."
    assert say("Um the little reminder about Hercules' earphones.") == "There's no reminder about Hercules' earphones. I only have: the guitar tuner."
    assert say("um, the little reminder about the guitar tuner") == "Okay, that reminder is gone."
