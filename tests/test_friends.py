import time

import numpy as np
import pytest

from cheddar import link as link_module
from cheddar.commands import Assistant
from cheddar.friends import Friends
from cheddar.link import Link
from cheddar.store import Store

VECTOR, BOX = np.ones(3, np.float32), (0, 0, 1, 1)


class Home:
    """One person's Cheddar, without a camera."""

    def __init__(self, folder):
        self.store = Store(folder, room="living room")
        self.assistant = Assistant(self.store)
        self.friends = self.assistant.friends = Friends(self.store)
        self.friends.link = Link(self.store, self.friends.answer, address="127.0.0.1", port=0)
        self.friends.switch(True)

    def see(self, name, place="on the desk", **kw):
        return self.store.save_sighting(None, name, name, place, BOX, None, VECTOR, room="living room", **kw)

    def say(self, words, voice=None):
        return self.assistant.handle(words, voice).text


@pytest.fixture
def homes(tmp_path, monkeypatch):
    monkeypatch.setattr(link_module, "POLL_SECONDS", 0.01)
    tsiv, fame = Home(tmp_path / "tsiv"), Home(tmp_path / "fame")
    fame.friends.link.accept(tsiv.friends.link.invite("Tsiv")["code"], "Fame")
    fame.friends.link.set_sharing("Tsiv", home=True, things=True)
    yield tsiv, fame
    for home in (tsiv, fame):
        home.friends.stop()
        home.store.close()


def test_asking_about_things(homes):
    tsiv, fame = homes
    fame.see("drill")
    assert tsiv.say("Is my drill at Fame's place?") == "Fame's Cheddar can see the drill now, on the desk in the living room."
    assert "on the desk" in tsiv.say("ask fame where my drill is") and "on the desk" in tsiv.say("did I leave my drill at Fame's")
    assert "doesn't know" in tsiv.say("is my passport at Fame's")
    fame.store.add_stash_items("hall closet", [("ladder", 1, "")])
    assert "in the hall closet" in tsiv.say("where is the ladder at Fame's")
    assert [a["what"] for a in fame.friends.link.asked()][0] == "where is: ladder"


def test_private_things_are_not_mentioned_in_any_way(homes):
    tsiv, fame = homes
    fame.see("fame's vape")
    fame.see("drill", "on the desk, next to the fame's vape")
    fame.store.describe("fame's vape", category="vape", private=True)
    fame.store.add_stash_items("drawer", [("fame's vape", 1, "")])
    for words in ("vape", "fame's vape", "vapes"):
        assert "doesn't know" in tsiv.say(f"ask Fame about the {words}"), words
    answer = tsiv.say("is my drill at Fame's")
    assert "vape" not in answer and "in the living room" in answer


def test_asking_who_is_home(homes):
    tsiv, fame = homes
    for words in ("is Fame home", "who is at Fame's", "is anyone at Fame's place", "does Fame have people over", "where is Fame"):
        assert tsiv.say(words) == "Fame's Cheddar doesn't know who is home.", words
    fame.store.start_visit("maria", "living room", time.time() - 7200)
    assert tsiv.say("is Fame home") == "Fame's Cheddar saw Maria at home 2 hours ago."


def test_nothing_is_shared_until_it_is_switched_on(homes):
    tsiv, fame = homes
    tsiv.see("drill")
    assert "hasn't shared" in fame.say("is my drill at Tsiv's") and "hasn't shared" in fame.say("is Tsiv home")


def test_ghost_mode_answers_nothing(homes):
    tsiv, fame = homes
    fame.see("drill")
    fame.store.ghost = True
    assert "doesn't know" in tsiv.say("is my drill at Fame's") and "doesn't know" in tsiv.say("is Fame home")


def test_strangers_cannot_ask(homes):
    from conftest import voice
    tsiv, _ = homes
    tsiv.store.enroll("Tsiv", "bypass", VECTOR)
    assert "don't recognise your voice" in tsiv.say("is Fame home", voice())
    assert "Fame's Cheddar" in tsiv.say("is Fame home", voice("Tsiv", "bypass"))


def test_without_friends_the_words_mean_what_they_did(cheddar, store):
    assert "I don't" in cheddar.handle("where is fame").text or "haven't" in cheddar.handle("where is fame").text
    assert "camera" in cheddar.handle("is anyone home").text


def test_switched_off(homes):
    tsiv, _ = homes
    tsiv.friends.switch(False)
    assert "switched off" in tsiv.say("is Fame home") and not tsiv.friends.link.status()["listening"]


def test_a_place_never_says_who_is_home(homes):
    tsiv, fame = homes
    fame.friends.link.set_sharing("Tsiv", home=False)
    fame.store.add_face("maria", np.eye(128, dtype=np.float32)[0])
    for place in ("on Maria", "on someone"):
        fame.see("watch", place)
        assert tsiv.say("is my watch at Fame's") == "Fame's Cheddar can see the watch now, in the living room."


def test_private_covers_drawers_and_what_is_next_to_it(homes):
    tsiv, fame = homes
    fame.store.add_stash_items("fame's safe", [("gold ring", 1, "")])
    assert "safe" in tsiv.say("is my gold ring at Fame's")
    fame.say("keep Fame's safe private")
    assert "safe" not in tsiv.say("is my gold ring at Fame's")


def test_possessives_read_naturally_and_the_apostrophe_is_optional(homes):
    tsiv, fame = homes
    fame.see("Tsiv's mod")
    assert tsiv.say("is Tsiv's mod at Fames") == "Fame's Cheddar can see Tsiv's mod now, on the desk in the living room."
