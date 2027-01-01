"""Whole conversations: going on without "hey Cheddar", what Claude knows of what was said before, and the window in front."""

import json
import time
from collections import namedtuple
from types import SimpleNamespace

import numpy as np
import pytest
from conftest import voice
from test_api import ok
from test_brain import brain, message, words  # noqa: F401  (a fixture)
from test_control import web  # noqa: F401  (a fixture)
from test_voice import talk  # noqa: F401  (a fixture)

from cheddar import voice as voice_module
from cheddar.commands import NOT_FOR_ME, ROUTES, Reply, normalise


Window = namedtuple("Window", "handle title program box")
ME, TELEVISION = voice(seed=1).embedding, voice(seed=2).embedding


@pytest.fixture
def me(talk, monkeypatch):  # noqa: F811
    """Somebody who talks for `seconds`, and `.asked`: what reached Claude."""
    talk.asked = []

    def claude(said, voice, *more):
        talk.asked.append((said, voice.follows))
        return Reply("" if voice.follows and "pizza" in said else f"About {said}".rstrip("?"))
    monkeypatch.setattr(talk.assistant, "_ask_claude", claude)
    talk.me = lambda sentence, print=ME: (talk.say(sentence, 0.1, print) or Reply("-")).text
    return talk


def test_it_goes_on_without_the_name(me):
    assert me.me("Hey Cheddar, how tall is the Eiffel Tower?") == "About how tall is the Eiffel Tower"
    assert me.me("And who built it?") == "About And who built it"
    assert "passport" in me.me("Add my passport.") and me.me("Who was Gustave Eiffel?") != "-"
    assert [follows for _, follows in me.asked] == [False, True, True]


@pytest.mark.parametrize("enough", ["That's all.", "Okay, thanks.", "Thank you, Cheddar.", "Nothing else, bye.", "I'm done", "stop listening"])
def test_what_ends_it(me, enough):
    me.me("Hey Cheddar, add my passport.")
    assert me.me(enough) == "-" and me.said[-1] == "Okay."
    assert me.me("Add my wallet.") == "-" and len(me.assistant.store.objects()) == 1


def test_only_the_voice_that_began(me):
    me.me("Hey Cheddar, add my passport.")
    assert me.me("Add my wallet.", TELEVISION) == "-" and me.me("Buy now and save.", TELEVISION) == "-"
    assert "wallet" in me.me("Add my wallet.")
    assert "keys" in me.me("Hey Cheddar, add my keys.", TELEVISION)       # but anybody can call me
    assert me.me("Add my drill.") == "-"


def test_a_voice_that_i_know(me, store):
    store.enroll("tsiv", "bypass", ME)
    store.enroll("fame", "trusted", TELEVISION)
    me.me("Hey Cheddar, add my passport.")
    assert me.me("What about tomorrow?", TELEVISION) == "-" and me.me("What about tomorrow?") != "-"


def near(vector, alike):
    """A voiceprint that is `alike` (0 to 1) to this one."""
    other = np.eye(len(vector), dtype=np.float32)[0]
    other = other - vector * float(np.dot(other, vector))
    return vector * alike + other / np.linalg.norm(other) * (1 - alike * alike) ** 0.5


def test_a_voice_varies(me, store):
    """Two sentences of one person are often no more alike than 0.4, so who began counts and what they say."""
    store.enroll("tsiv", "bypass", ME)
    heard = []
    me.assistant._ask_claude = lambda said, voice, *more: heard.append((voice.name, voice.tier)) or Reply("Yes.")
    me.me("Hey Cheddar, is it far to Mars?")
    assert me.me("How long does it take to go there?", near(ME, 0.38)) == "Yes." and heard[-1] == ("tsiv", "trusted")
    assert me.me("Who painted the Mona Lisa?", near(ME, 0.28)) == "-" and "wallet" in me.me("Add my wallet.", near(ME, 0.28))
    assert me.me("Add my drill.", near(ME, 0.1)) == "-"
    assert me.me("How long does it take to go there?", near(ME, 0.5)) == "Yes." and heard[-1] == ("tsiv", "bypass")


def test_a_short_sentence_has_to_mean_something(me):
    me.me("Hey Cheddar, add my passport.")
    assert me.me("The blue one.", None) == "-" and not me.asked
    assert "wallet" in me.me("Add my wallet.", None)


def test_what_is_for_somebody_else(me):
    me.me("Hey Cheddar, add my passport.")
    before = list(me.said)
    assert me.me("Okay.") == "-" and me.me("Do you want pizza?") == "-"
    assert me.said == before and me.me("Add my wallet.") != "-"
    assert me.me("I want pizza.") == me.me("More pizza!") == "-"
    assert me.me("Add my drill.") == "-", "two in a row, so they talk with somebody else"


def test_time_passes(me, monkeypatch):
    me.me("Hey Cheddar, add my passport.")
    me.talking_until -= voice_module.TALKING + 1
    assert me.me("Add my wallet.") == "-"


def test_not_during_a_call_or_notes(me):
    me.me("Hey Cheddar, add my passport.")
    me.assistant.calls = SimpleNamespace(call=object(), expects=lambda s: False, handle=lambda *a: None)
    assert me.me("Add my wallet.") == "-"
    me.assistant.calls = None
    me.assistant.tools.room = SimpleNamespace(busy=True, hears=lambda *a: True)
    assert me.me("Add my wallet.") == "-"


def test_it_can_be_switched_off(me):
    assert me.me("Hey Cheddar, turn off conversation mode.").startswith("Okay. From now on")
    assert me.me("Add my wallet.") == "-"
    assert me.me("Hey Cheddar, only listen when I say hey Cheddar") == "Okay. From now on, say hey Cheddar every time."
    assert me.me("Hey Cheddar, conversation mode on").startswith("Okay. After I answer") and "wallet" in me.me("Add my wallet.")


def test_claude_can_say_that_it_was_not_for_me(cheddar, brain):  # noqa: F811
    cheddar.brain = b = brain(message(words(NOT_FOR_ME)), message(words("Paris.")))
    v = voice(seed=1)
    v.follows = True
    assert cheddar.handle("did you feed the cat already", v).text == "" and b.turns == []
    assert NOT_FOR_ME in json.dumps(b.server.requests[0]["messages"])
    v.follows = False
    assert cheddar.handle("what is the capital of france", v).text == "Paris." and NOT_FOR_ME not in json.dumps(b.server.requests[1]["messages"])


def test_claude_knows_what_i_answered_myself(cheddar, brain, store):  # noqa: F811
    cheddar.brain = b = brain(message(words("The green one.")), message(words("Okay.")))
    cheddar.handle("add my passport")
    cheddar.handle("which colour does it have")
    sent = b.server.requests[0]["messages"]
    assert sent[0]["content"] == "add my passport" and "passport" in sent[1]["content"] and len(sent) == 3
    store.set_ghost(True) if hasattr(store, "set_ghost") else None
    assert len(b.turns) == 2


# -- the window in front ---------------------------------------------------------------------------------------------------------------------


class Front:
    ready = True

    def __init__(self, title="MikeWasOutSki - Discord"):
        self.shown, self.seen = Window(1, title, "Discord", (0, 0, 800, 600)), 0
        self.windows = SimpleNamespace(windows=lambda: [self.shown, Window(2, "My bank", "chrome", (0, 0, 9, 9)), Window(3, "Deadlock", "steam", (0, 0, 9, 9))])

    def window(self):
        return self.shown

    def private(self, program, title):
        return "bank" in title

    def picture(self, window):
        self.seen += 1
        return np.zeros((600, 800, 3), np.uint8), (0, 0)


def looks(cheddar):
    cheddar.hands = SimpleNamespace(places=lambda: {}, counting=False)
    cheddar.tools.infront = Front()
    return cheddar.tools.infront


LOOK = {"type": "tool_use", "id": "a", "name": "window", "input": {}}


def test_claude_looks_after_one_yes(cheddar, brain, store):  # noqa: F811
    front = looks(cheddar)
    question = "For that I send Claude a picture of the window in front, now and whenever you ask about it. Is that okay?"
    cheddar.brain = b = brain(message(LOOK, stop="tool_use"), message(words(question)), message(LOOK, stop="tool_use"), message(words("Mike asks if you're coming.")))
    assert cheddar.handle("what does he want from me there").text == question and front.seen == 0
    assert "Discord" not in json.dumps(b.server.requests[0]["messages"])
    assert cheddar.handle("yes").text == "Mike asks if you're coming." and front.seen == 1
    sent = json.dumps(b.server.requests[-1]["messages"])
    assert "MikeWasOutSki" in sent and "Deadlock" in sent and "My bank" not in sent and '"type": "image"' in sent
    assert cheddar.handle("don't look at my screen").text == "Okay, Claude gets no pictures of your windows." and not store.get_state("claude window")


def test_nothing_private_goes_out(cheddar, brain, store):  # noqa: F811
    front = looks(cheddar)
    front.shown = Window(2, "My bank", "chrome", (0, 0, 9, 9))
    assert cheddar.handle("you can look at my screen").text.startswith("Okay. When you ask")
    cheddar.brain = b = brain(message(words("I can't tell.")))
    cheddar.handle("what is this thing here about")
    assert "bank" not in json.dumps(b.server.requests[0]["messages"])


# -- updates -----------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("said, does", [
    *((s, "_update") for s in ("update yourself", "Hey Cheddar, update yourself", "update to the newest version", "can you update yourself to version 3.2.3", "go update yourself", "download the new update", "do the update",
                               "check for updates and install them", "restart and update", "get the newest version of yourself", "update your software", "upgrade yourself to the latest version", "run the update")),
    *((s, "_version") for s in ("is there an update", "are there any updates", "check for updates", "look for updates", "are you up to date", "is there a new version of you", "what version are you"))])
def test_updating_by_voice(cheddar, said, does):
    cheddar.updates = SimpleNamespace(go=lambda: "_update", look=lambda: None, problem="")
    cheddar.coach = SimpleNamespace(workout=None)
    assert cheddar.handle(said).text == "_update" if does == "_update" else "the newest" in cheddar.handle(said).text
    assert next(f.__name__ for p, f in ROUTES if p.fullmatch(normalise("count my push ups"))) == "_count"


def test_the_two_switches(web, store):  # noqa: F811
    assert ok(web("GET", "/api/conversation")) == {"on": True, "window": False}
    assert ok(web.post("/api/conversation", {"on": False})) == {"on": False, "window": False} and store.get_state("conversation") is False
    assert ok(web.post("/api/conversation", {"window": True})) == {"on": False, "window": True}


@pytest.mark.parametrize("said", ["English please", "keep to English", "speak English", "only English", "stop speaking Greek", "no Greek please", "answer in English", "talk to me in English only"])
def test_english_means_english(cheddar, brain, store, said):  # noqa: F811
    store.set_state("language", "el")
    assert cheddar.handle(said).text == "Okay, English it is." and store.get_state("language") == "en"
    cheddar.brain = b = brain(message(words("Yes.")), message(words("Yes.")))
    b.turns = [(time.time(), "τι είναι αυτό", "Μια γάτα.")]
    cheddar.handle("what does the cat do there")
    assert "Answer in English" in json.dumps(b.server.requests[0]["messages"])
    cheddar.handle("γιατί το έχει κάνει αυτό")
    assert "Answer in English" in json.dumps(b.server.requests[1]["messages"])
    store.set_state("only english", False)


def test_overheard_greek_is_not_for_me(me, store):
    store.set_state("only english", True)
    me.me("Hey Cheddar, add my passport.")
    assert me.me("Γιατί έχει κάνει το Sanditect. Τι είναι όλα αυτά,") == "-" and "wallet" in me.me("Add my wallet.")
