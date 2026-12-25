"""Sentences that sound like commands but aren't, and others that deserve to be understood."""

import pytest
from conftest import voice
from test_house import BLUE, GREEN, MUG, OTHER, RED, Rooms, paint
from test_people import MARIA

THIRD = (0.10, 0.70, 0.18, 0.80)


@pytest.fixture
def home(store):
    rooms = Rooms(store, ["bedroom", "kitchen"])
    room = rooms.watchers["bedroom"]
    for box, colour in ((MUG, RED), (OTHER, BLUE), (THIRD, GREEN)):
        paint(room, box, colour)
    rooms.see("bedroom", ("cup", 0.7, MUG), ("cell phone", 0.7, OTHER), ("remote", 0.7, THIRD))
    rooms.house.correct(next(r["id"] for r in store.objects() if r["name"] == "cup"), "Tsiv's mod", category="vape")
    store.add_stash_items("desk drawer", [("passport", 1, "")])
    store.add_stash_items("bed drawer", [("hdmi cable", 3, "")])
    return rooms


def snapshot(store):
    return ([(r["name"], r["visible"]) for r in store.objects()], sorted((k, v["category"]) for k, v in store.known().items()),
            [(i["name"], i["quantity"], i["place"]) for i in store.stash_items()], len(store.examples()))


@pytest.mark.parametrize("words", [
    "the phone is really slow", "the phone is actually in the kitchen", "the remote is actually mine", "that remote is really old",
    "that's not my phone", "there is no phone", "there's no remote here", "that's not a bad idea", "this isn't my phone",
    "Tsiv's mod is a mess", "Tsiv's mod is a bit dirty", "Tsiv's mod is a gift", "I have one phone and one laptop",
    "my dad is in the garden", "my phone is in trouble", "delete that", "forget this", "forget what I just said",
    "do I have one remote", "that's not my remote, it's mine"])
def test_remarks_change_nothing(home, store, words):
    before = snapshot(store)
    home.say(words)
    assert snapshot(store) == before


@pytest.mark.parametrize("words, name", [
    ("that's not a remote, it's airpods", "airpods"), ("that's not a remote it's an apple watch", "apple watch"),
    ("that's not a remote it's theo's lighter", "Theo's lighter"), ("that's an ashtray not a remote", "ashtray"),
    ("that's not my remote, it's Maria's", "Maria's remote"), ("the remote is actually a lighter", "lighter")])
def test_corrections_get_the_whole_name(home, words, name):
    assert name in home.say(words)
    assert name in home.names() and "remote" not in home.names()


def test_a_name_without_an_apostrophe_is_recognised_if_the_person_is_known(home, store):
    store.add_face("maria", MARIA)
    home.say("that's not my remote it's marias")
    assert "Maria's remote" in home.names()


@pytest.mark.parametrize("words, answer", [
    ("looking for my phone", "cell phone is"), ("what room is my phone in", "in the bedroom"), ("is my phone in the kitchen", "in the bedroom"),
    ("where are my remote and my phone", "cell phone is"), ("where are my phone, remote and Tsiv's mod", "Tsiv's mod is"),
    ("have you seen my phone anywhere", "cell phone is"), ("any idea where my phone is", "cell phone is"),
    ("do you remember where I put my passport", "desk drawer"), ("can you see my remote", "remote is"),
    ("how many vapes do I have", "1 vape on record"), ("who's in the kitchen", "can't see anyone in the kitchen"),
    ("anyone here", "can't see anyone"), ("add Tsiv's mod to vapes", "filed under vape"),
    ("father's blu pod is a vape", "teach father's blu pod"), ("forget Maria's voice", "voice called maria")])
def test_other_ways_to_ask(home, words, answer):
    assert answer in home.say(words)


def test_telling_where_something_is(home, store):
    assert "passport" in home.say("my passport is in the safe")
    assert "In the hall closet" in home.say("remember that the ladder is in the hall closet")
    assert "4 hdmi cables" in home.say("I put one hdmi cable back in the bed drawer")
    assert home.say("in Tsiv's drawer I have a lighter") == "Got it. In tsiv's drawer: 1 lighter."
    assert "Tsiv's mod in the desk drawer" in home.say("I moved Tsiv's mod to the desk drawer")
    assert home.say("this is Tsiv's lighter").startswith("Okay, I've had 1 look at Tsiv's lighter")


def test_a_closed_drawer_is_not_something_i_can_see_into(home, store):
    room = home.watchers["bedroom"]
    store.save_sighting(None, "necklace", "necklace", "by the bed", (0, 0, .1, .1), None, room.embedder([room.camera.frame])[0], room="bedroom")
    assert "necklace" in home.say("what's by the bed") or "necklace" in home.say("what's at the bed")
    assert "necklace" not in home.say("what's in the bed drawer")


def test_one_quick_look_does_not_contradict_what_is_being_watched(home):
    home.watchers["bedroom"].detector.things = []
    assert "can't see" not in home.say("find my phone") and "I can see it now" in home.say("find my phone")


def test_stop_guarding_stops(home, store):
    for stop in ("stop guarding", "stop guard mode", "disable guard mode", "end guard mode", "guard mode off"):
        home.say("guard mode on")
        assert store.get_state("guard")
        assert home.say(stop) == "Guard mode is off." and not store.get_state("guard")


def test_turning_off_the_camera_is_ghost_mode(home, store):
    assert "Ghost mode is on" in home.say("turn off the camera") and store.ghost


def test_private_covers_a_whole_category(home, store):
    home.say("keep my vapes private")
    assert store.known()["Tsiv's mod"]["private"] and "vape" not in store.known()


def test_saying_something_is_nothing_needs_the_right_to_delete_if_it_has_a_name(home, store):
    store.enroll("tsiv", "bypass", voice(seed=9).embedding)
    helper = voice("ana", "trusted", seed=5)
    before = snapshot(store)
    assert "bypass" in home.assistant.handle("that's not a mod", helper).text and snapshot(store) == before
    events = len(store.events(50))
    assert "ignore things" in home.assistant.handle("that's not a remote", helper).text
    assert len(store.events(50)) >= events and "remote" in home.names()  # hidden, not deleted
    assert not next(r for r in store.objects() if r["name"] == "remote")["visible"]


@pytest.mark.parametrize("words, name", [("i am tsiv i am bypass", "tsiv"), ("this is tsiv i'm bypass", "tsiv"), ("this is ana, she's trusted", "ana")])
def test_introductions_without_commas(words, name):
    from cheddar.commands import introduced
    assert introduced(words.split(" ", 2)[2]) == name


def test_odd_characters_are_harmless(home):
    assert "wrong inside me" not in home.say("add \ud800\x00hat")
