"""Things that look like other things. Whatever goes wrong with the lookalike must not cost the real one anything."""

import time

import numpy as np
import pytest
from test_house import MUG, OTHER, Rooms, paint

from cheddar.store import NOT_A_THING

CORNER = (0.1, 0.1, 0.2, 0.25)
REAL, LOOKALIKE = 10, 20


def like(cosine, axis=1):
    v = np.zeros(6)
    v[0], v[axis] = cosine, (1 - cosine ** 2) ** 0.5
    return v


class Looks:
    """What a crop looks like is decided by the blue value of its middle."""

    def __init__(self, **looks):
        self.by_blue = {120: np.eye(6)[5], REAL: like(1), LOOKALIKE: like(0.9)}

    def __call__(self, crops):
        return np.stack([self.by_blue[int(c[c.shape[0] // 2, c.shape[1] // 2, 0])] for c in crops]).astype(np.float32)


@pytest.fixture
def room(store):
    rooms = Rooms(store, ["bedroom"])
    watcher = rooms.watchers["bedroom"]
    looks = watcher.embedder = Looks()

    def show(*things):
        """(what the detector calls it, where, what it looks like)"""
        watcher.camera.frame[:] = 120
        for _, box, blue in things:
            paint(watcher, box, (blue, 200, 30))
        rooms.see("bedroom", *[(name, 0.7, box) for name, box, _ in things], looks=4 if things else 12)
    rooms.show, rooms.looks = show, looks
    rooms.thing = lambda name: next((r for r in store.objects() if r["name"] == name), None)
    return rooms


def test_dismissing_a_lookalike_keeps_the_real_one(room, store):
    room.show(("necklace", MUG, REAL))
    room.house.correct(store.objects()[0]["id"], "Maria's necklace")
    store.set_important(store.objects()[0]["id"])
    room.show()
    room.show(("necklace", OTHER, LOOKALIKE))  # a cable, taken for it
    assert room.thing("Maria's necklace")["visible"]
    room.say("that's not a necklace")
    real = room.thing("Maria's necklace")
    assert real and real["important"] and not real["visible"] and real["place"] == "in the middle of the picture"
    assert {e["name"] for e in store.examples()} == {"Maria's necklace", NOT_A_THING}


def test_dismissing_one_thing_does_not_delete_others_that_look_like_it(room, store):
    store.add_told_object("keys")
    room.say("remind me about my keys")
    room.show(("keys", MUG, LOOKALIKE))
    room.show(("keys", MUG, LOOKALIKE), ("bracelet", OTHER, REAL))
    room.house.dismiss(room.thing("bracelet")["id"])
    assert room.names() == ["keys"] and room.thing("keys")["important"]


def test_a_new_name_lasts_when_the_thing_moves(room, store):
    room.show(("cup", MUG, REAL))
    room.say("rename cup to Tsiv's mug")
    room.show()
    room.show(("cup", OTHER, REAL))
    assert room.names() == ["Tsiv's mug"]


def test_which_of_two_to_rename_is_asked(room, store):
    room.show(("cup", MUG, REAL), ("cup", OTHER, LOOKALIKE))
    assert "can't tell which one" in room.say("rename cup to Tsiv's mug")
    assert room.names() == ["cup", "cup"]


def test_a_better_match_gets_only_its_own_history_back(room, store):
    room.show(("cup", MUG, REAL))
    room.house.correct(store.objects()[0]["id"], "Tsiv's mug")
    store.set_important(store.objects()[0]["id"])
    room.show()
    room.show(("cup", OTHER, LOOKALIKE))
    room.show(("cup", OTHER, LOOKALIKE), ("cup", MUG, REAL))
    mug, cup = room.thing("Tsiv's mug"), room.thing("cup")
    assert mug["place"] == "in the middle of the picture" and mug["important"]
    assert cup["place"] == "on the right side of the picture" and not cup["important"]


def test_an_unclear_look_does_not_turn_a_name_into_its_category(room, store):
    room.show(("cup", MUG, REAL))
    room.house.correct(store.objects()[0]["id"], "Tsiv's mod", category="vape")
    room.show()
    room.house.teach("father's pod", OTHER, "bedroom", category="vape")
    room.show(("cup", MUG, REAL))
    room.looks.by_blue[30] = like(0.97)  # between the two
    room.show(("cup", CORNER, 30))
    assert "Tsiv's mod" in room.names() and "vape" not in room.names()


def test_only_one_stays_only_one(room, store):
    two = ("necklace", MUG, REAL), ("necklace", OTHER, LOOKALIKE)
    room.show(*two)
    assert room.names() == ["necklace", "necklace"]
    room.say("I only have one necklace")
    for _ in range(3):
        room.show(*two)
        assert room.names() == ["necklace"]
    room.show()
    room.show(("necklace", CORNER, LOOKALIKE))  # moved: found where it is now
    assert room.names() == ["necklace"] and room.thing("necklace")["place"] == "in the top left of the picture"


def test_joining_with_something_only_told_keeps_what_was_seen(room, store):
    store.add_told_object("coffee mug")
    told = store.objects()[0]["id"]
    room.show(("cup", MUG, REAL))
    room.house.merge(told, [room.thing("cup")["id"]])
    row = store.object(told)
    assert (row["name"], row["source"], row["label"]) == ("coffee mug", "seen", "cup") and row["embedding"]
    room.show()
    room.show(("cup", MUG, REAL))
    assert room.names() == ["coffee mug"]


def test_being_told_about_it_later_does_not_hide_where_it_was_seen(room, store):
    room.show(("book", MUG, REAL))
    room.show()
    store.add_told_object("notebook")
    room.house.merge(room.thing("notebook")["id"], [room.thing("book")["id"]])
    assert "middle of the picture" in room.say("where is my notebook")


def test_what_was_only_told_survives_a_mix_up(room, store):
    room.say("add passport")
    room.show(("book", MUG, REAL))
    room.house.teach("passport", MUG, "bedroom")
    room.show(("book", MUG, REAL))
    assert room.thing("passport")["source"] == "seen"
    room.house.correct(room.thing("passport")["id"], "notebook of mine")
    assert room.names() == ["notebook of mine", "passport"]
    assert "haven't seen it" in room.say("where is my passport")


def test_seen_in_another_room_is_not_gone(store):
    rooms = Rooms(store, ["bedroom", "kitchen"])
    bedroom, kitchen = rooms.watchers["bedroom"], rooms.watchers["kitchen"]
    rooms.now = time.time() - 480
    paint(bedroom, MUG, (30, 30, 230))
    rooms.house.teach("Tsiv's keys", MUG, "bedroom")
    rooms.see("bedroom", ("keys", 0.7, MUG))
    light = np.full_like(bedroom.camera.frame, 120)
    bedroom.camera.frame = np.full_like(light, 3)
    rooms.see("bedroom", looks=1)
    rooms.now += 400
    paint(kitchen, OTHER, (30, 30, 230))
    rooms.see("kitchen", ("keys", 0.7, OTHER))
    bedroom.camera.frame = light
    rooms.see("bedroom", looks=10)
    (row,) = store.objects()
    assert (row["room"], row["visible"]) == ("kitchen", 1)


# -- a second opinion about words -------------------------------------------------------------------------


class Doubter:
    """Words that disagrees with the names it is told to."""

    def __init__(self, *names):
        self.names = names

    def doubt(self, name, vector, score):
        return name in self.names


CUP = ("cup", 0.7, (0.4, 0.4, 0.5, 0.55))


def test_a_word_that_is_only_a_guess_is_not_stated_as_a_fact(seeing, store):
    seeing.watcher.words = Doubter("cup")
    seeing.see(CUP)
    said = seeing.handle("where is my cup").text
    assert "may be your cup" in said and "not sure" in said and "I can see it now" not in said
    [doubt] = store.doubts()
    assert doubt["guess"] == "cup"
    seeing.see(CUP, ("bottle", 0.7, (0.7, 0.4, 0.8, 0.55)))
    assert seeing.handle("what's in the room").text == "I can see a bottle. I'm less sure of this: a cup."
    assert "NOT SURE" in seeing.memory_text()
    # Once someone has said that it is one, it is a fact.
    seeing.house.correct(doubt["object_id"], "cup", one=False)
    assert "not sure" not in seeing.handle("where is my cup").text and not store.doubts()


def test_several_of_which_some_are_doubtful(seeing, store):
    seeing.see(CUP)
    seeing.watcher.words = Doubter("cup")
    seeing.see(CUP, ("cup", 0.7, (0.7, 0.4, 0.8, 0.55)))
    said = seeing.handle("where is my cup").text
    assert said.startswith("Your cup is ") and "I can also see something that may be a cup, but I'm not sure" in said
    seeing.see(CUP, ("cup", 0.7, (0.7, 0.4, 0.8, 0.55)), ("cup", 0.7, (0.1, 0.7, 0.2, 0.85)))
    assert "2 things that may be a cup" in seeing.handle("where is my cup").text or "two things that may be a cup" in seeing.handle("where is my cup").text


def test_no_doubts_when_both_agree(seeing, store):
    seeing.watcher.words = Doubter("bottle")
    seeing.see(CUP)
    assert "I can see it now" in seeing.handle("where is my cup").text and not store.doubts()


def test_a_doubtful_find_in_the_live_picture(seeing):
    seeing.watcher.words = Doubter("cup")
    seeing.watcher.detector.things = [CUP]
    assert "not certain" in seeing.handle("find my cup").text


def test_the_words_that_are_shipped():
    from cheddar.detect import NAMES, Words
    words = Words()
    assert set(NAMES.values()) <= set(words.words) and len(words.vectors) == len(words.words)
    assert all(w in words.words for group in words.SAME for w in group)
    np.testing.assert_allclose(np.linalg.norm(words.vectors, axis=1), 1, atol=0.01)
    candle = words.vectors[words.words.index("candle")]
    assert not words.doubt("candle", candle, 0.5) and words.doubt("cup", candle, 0.5)
    assert words.doubt("cup", words.vectors[words.words.index("wall")], 0.5)
    assert not words.doubt("blue mug", candle, 0.5) and not words.doubt("cup", None, 0.5)
