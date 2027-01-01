"""Who is in the picture: asking, saying who it is, and knowing a voice better with every sentence."""

import time


import numpy as np
import pytest
from conftest import voice
from test_conversation import near
from test_people import LEFT, MARIA, RIGHT, TSIV, rooms  # noqa: F401  (a fixture)
from test_voice import talk  # noqa: F401  (a fixture)

from cheddar.commands import Reply

FROM_THE_SIDE = near(TSIV, 0.3)     # himself, with headphones on, looking elsewhere: too little to be recognised


@pytest.fixture
def home(rooms, store, monkeypatch):  # noqa: F811
    """The evening of the report: my owner's face is known, but not from the camera in the living room."""
    store.add_face("tsiv", TSIV)
    store.set_state("owner", "tsiv")
    rooms.house._spread_faces()
    rooms.people("bedroom", {LEFT: FROM_THE_SIDE})
    rooms.a = rooms.assistant
    monkeypatch.setattr(rooms.a, "_ask_claude", lambda *a: Reply("CLAUDE"))
    return rooms


ASKED = ("Who can you see right now in the picture? Uh which person is it?", "Okay, who's in the picture right now?", "Which person is in the picture right now?", "Okay, who's in the frame right now?", "who is that", "who do you see")


@pytest.mark.parametrize("asked", ASKED)
def test_asking_who_it_is(home, asked):
    assert home.say(asked).endswith("If you know who it is, say: that's, and the name.")


@pytest.mark.parametrize("said", ["thats Tsiv", "not chief, that tsiv", "not Ds IV, its Tsiv", "the person in the frame is Tsiv", "No, it's Tsiv."])
def test_saying_who_it_is_teaches_it(home, store, said):
    home.say("who is in the picture")
    assert home.say(said) == "Okay, Tsiv. I've learned how they look from here." and len(store.faces()["tsiv"]) == 2
    home.people("bedroom", {LEFT: FROM_THE_SIDE})
    assert all("Tsiv" in home.say(asked) and "someone" not in home.say(asked) for asked in ASKED)
    assert home.say("Could that be Tsiv?") == "Yes, that's Tsiv."


@pytest.mark.parametrize("heard", ["That's chief.", "The person in the frame is Ds IV."])
def test_a_name_that_was_misheard(home, store, heard):
    home.say("who is in the picture")
    me = voice("tsiv", "bypass")
    home.a.store.set_state("voice_is_enough", True)
    assert home.a.handle(heard, me).text.startswith("Okay, Tsiv.") and len(store.faces()["tsiv"]) == 2
    assert home.say("thats chief") == "CLAUDE", "what is typed is spelled right, so it isn't Tsiv"


def test_i_am_the_one_in_the_frame(home, store):
    store.set_state("voice_is_enough", True)
    assert home.a.handle("I'm the person in the frame right now.", voice("tsiv", "bypass")).text.startswith("Okay, Tsiv.")
    assert home.say("that's me") == "And you are? Say: that's, and your name."


def test_an_unknown_voice_cannot_teach_my_owners_face(home, store):
    store.enroll("fame", "trusted", voice(seed=3).embedding)
    home.say("who is in the picture")
    assert home.a.handle("That's Tsiv.", voice(seed=9)).text.startswith("I can't tell by your voice who you are")
    assert len(store.faces()["tsiv"]) == 1


def test_a_new_face_is_asked_first(home, store):
    home.say("who is in the picture")
    assert "okay with you" in home.say("the person in the picture is Maria") and "okay with you" in home.say("That's Maria.") and home.say("That's great.") == "CLAUDE" and list(store.faces()) == ["tsiv"]


def test_somebody_else_stays_themselves(home, store):
    store.add_face("maria", MARIA)
    home.house._spread_faces()
    home.people("bedroom", {LEFT: MARIA})
    home.say("who is in the picture")
    assert home.say("thats Tsiv") == "That looks like Maria, whom I already know."
    assert home.say("could that be Tsiv") == "No, I see Maria."
    home.people("bedroom", {LEFT: MARIA, RIGHT: FROM_THE_SIDE})
    assert home.say("thats Tsiv").startswith("I can see more than one person")


def test_a_face_that_is_turned_away(home, store):
    home.people("bedroom", {LEFT: None})
    home.say("who is in the picture")
    assert home.say("thats Tsiv").startswith("Okay, Tsiv, while they stay there.") and len(store.faces()["tsiv"]) == 1
    home.people("bedroom", {LEFT: None})
    assert "Tsiv" in home.say("who is in the picture")


@pytest.mark.parametrize("said", ["that's great", "it's Tsiv", "is it Fame", "this is fun", "who is that", "who made this picture"])
def test_other_talk_stays_with_claude(home, said):
    home.people("bedroom", {})
    home.a._who_is_there = 0.0
    for r in home.house.rooms:
        r.arrived_at = 0.0
    assert home.say(said) == "CLAUDE"


def test_many_looks_make_room(store):
    rng = np.random.default_rng(1)
    looks = [v / np.linalg.norm(v) for v in rng.normal(size=(10, 128)).astype(np.float32)]
    looks[7] = near(looks[3], 0.99)
    for v in looks:
        store.add_face("tsiv", v)
    store.swap_face("tsiv", TSIV)
    kept = store.faces()["tsiv"]
    assert len(kept) == 10 and np.allclose(kept[-1], TSIV) and sum(np.allclose(k, v) for k in kept for v in (looks[3], looks[7])) == 1


# -- voices ------------------------------------------------------------------------------------------------------------------------------------


def test_a_voice_gets_better_known(talk, store):  # noqa: F811
    me = voice(seed=1).embedding
    store.enroll("tsiv", "bypass", me)
    later = near(me, 0.4)
    assert talk._who(later)[0] == ""
    for _ in range(4):
        assert talk._who(near(me, 0.7))[0] == "tsiv"
    assert talk._who(later)[0] == "tsiv"
    before = store.people()[0][2]
    talk._who(voice(seed=2).embedding)
    talk.assistant.handle("ghost mode on")
    talk._who(me)
    assert np.allclose(store.people()[0][2], before)


def test_only_a_strange_voice_hears_someone(home, store):
    store.enroll("tsiv", "bypass", voice(seed=1).embedding)
    home.say("who is in the picture")
    home.say("thats Tsiv")
    home.people("bedroom", {LEFT: FROM_THE_SIDE})
    almost, stranger = voice(seed=5), voice(seed=6)
    almost.near, stranger.near = 0.36, 0.1
    assert "Tsiv" in home.a.handle("who is in the picture", almost).text
    assert "Tsiv" not in home.a.handle("who is in the picture", stranger).text


def test_my_owners_voice_when_i_see_them(home, store):
    store.enroll("deceived", "bypass", voice(seed=3).embedding)
    assert home.a.handle("this is my voice", voice(seed=1)).text == "Someone I already know has to introduce you to me."
    home.now = time.time() - 5
    home.people("bedroom", {LEFT: TSIV})
    assert home.a.handle("this is my voice", voice(seed=1)).text.startswith("Nice to meet you, Tsiv.")


def test_there_is_no_necklace_on_my_head(home, store):
    home.people("bedroom", {LEFT: None}, ("necklace", 0.9, (0.2, 0.1, 0.3, 0.2)))
    assert any(r["name"] == "necklace" for r in store.objects())
    assert "dropped that necklace" in home.say("Uh there is no necklace on my head.") and not any(r["name"] == "necklace" for r in store.objects())
    assert home.say("there is no necklace on my head") == "CLAUDE"
