import cv2
import numpy as np
import pytest
from conftest import voice
from test_house import MUG, RED, Rooms, paint

from cheddar.faces import Face

LEFT, RIGHT = (0.1, 0.1, 0.4, 1.0), (0.6, 0.1, 0.9, 1.0)
MARIA, TSIV, NOBODY = np.eye(128, dtype=np.float32)[:3]


class FakeFaces:
    """Whoever the test put in `.here`: {person box: vector}."""

    def __init__(self):
        self.here = {}

    def __call__(self, bgr, people=()):
        return [Face(head(box), vector, 0.9) for box, vector in self.here.items() if not people or box in people]


def head(box):
    middle, width = (box[0] + box[2]) / 2, (box[2] - box[0]) / 6
    return (middle - width, box[1], middle + width, box[1] + 0.2)


@pytest.fixture
def rooms(store):
    r = Rooms(store, ["bedroom", "kitchen"])
    r.faces = FakeFaces()
    r.house.faces = r.faces
    for w in r.house.watchers:
        w.faces = r.faces

    def people(room, here, *things, looks=8):
        r.faces.here = here
        r.see(room, *[("person", 0.9, box) for box in here], *things, looks=looks)
    r.people = people
    return r


def test_a_face_is_learned_only_with_a_yes(rooms, store):
    rooms.people("bedroom", {LEFT: MARIA})
    assert "okay with you" in rooms.say("remember Maria's face")
    assert not store.faces()
    assert "Thanks, Maria" in rooms.assistant.handle("yes, remember my face", voice()).text
    assert list(store.faces()) == ["maria"]
    rooms.people("bedroom", {LEFT: MARIA})
    assert rooms.say("is Maria here") == "Maria is here, in the bedroom."
    assert "Maria" in rooms.say("who is here")


def test_a_known_voice_can_ask_for_its_own_face(rooms, store):
    rooms.people("bedroom", {LEFT: TSIV})
    assert "Whose face" in rooms.assistant.handle("remember my face", voice()).text and not store.faces()
    assert "Thanks, Tsiv" in rooms.assistant.handle("remember my face", voice("Tsiv", "bypass")).text
    assert "forgotten Tsiv's face" in rooms.assistant.handle("forget my face", voice("Tsiv", "bypass")).text
    assert not store.faces()


def test_two_people_in_view_is_one_too_many(rooms, store):
    rooms.people("bedroom", {LEFT: TSIV, RIGHT: MARIA})
    assert "more than one person" in rooms.assistant.handle("remember my face", voice("Tsiv", "bypass")).text
    assert not store.faces()


def test_nothing_is_kept_about_strangers(rooms, store):
    store.add_face("tsiv", TSIV)
    rooms.house._spread_faces()
    rooms.people("bedroom", {LEFT: TSIV, RIGHT: NOBODY})
    assert "Tsiv" in rooms.say("who is here") and "someone I don't know" in rooms.say("who is here")
    assert {v["name"] for v in store.visits()} == {"tsiv", ""} and list(store.faces()) == ["tsiv"]
    assert "someone I don't know" in rooms.say("who was here today")


def test_faces_of_strangers_are_hidden_in_saved_pictures(rooms, store):
    store.add_face("tsiv", TSIV)
    rooms.house._spread_faces()
    noise = np.random.default_rng(0).integers(0, 255, (72, 128, 3), np.uint8)
    rooms.watchers["bedroom"].camera.frame = cv2.resize(noise, (1280, 720), interpolation=cv2.INTER_NEAREST)
    before = rooms.watchers["bedroom"].camera.frame.copy()
    rooms.people("bedroom", {LEFT: TSIV, RIGHT: NOBODY}, ("cup", 0.7, MUG))
    saved = cv2.imread(str(store.snapshot_path(store.objects()[0]["snapshot"])))

    def difference(box):
        x1, y1, x2, y2 = (np.array(head(box)) * [1280, 720, 1280, 720]).astype(int)
        return np.abs(saved[y1:y2, x1:x2].astype(int) - before[y1:y2, x1:x2]).mean()
    assert difference(LEFT) < 25 < 40 < difference(RIGHT)
    assert (rooms.watchers["bedroom"].camera.frame == before).all()  # what is recognised is the real picture


def test_guard_mode_speaks_up_about_strangers_only(rooms, store):
    store.add_face("tsiv", TSIV)
    rooms.house._spread_faces()
    rooms.people("bedroom", {LEFT: NOBODY})
    assert not rooms.said  # not asked to
    assert "someone I don't know comes in" in rooms.say("guard mode on")
    rooms.people("kitchen", {LEFT: TSIV}, looks=30)
    assert not rooms.said
    rooms.people("kitchen", {LEFT: TSIV, RIGHT: NOBODY})
    assert rooms.said == ["Heads up. Someone I don't know just came into the kitchen."]
    rooms.say("guard mode off")


def test_guard_mode_mentions_people_who_hide_their_face(rooms, store):
    store.add_face("tsiv", TSIV)
    rooms.house._spread_faces()
    rooms.say("guard mode on")
    rooms.people("bedroom", {LEFT: None}, looks=30)
    assert rooms.said == ["Heads up. Someone came into the bedroom, and I can't see who it is."]


def test_guard_mode_without_known_faces_announces_everyone(rooms, store):
    assert "when anyone comes in" in rooms.say("guard mode on")
    rooms.people("bedroom", {LEFT: NOBODY})
    assert rooms.said == ["Heads up. Someone just came into the bedroom."]


def test_who_has_it_and_who_took_it(rooms, store):
    store.add_face("maria", MARIA)
    rooms.house._spread_faces()
    neck = (0.22, 0.4, 0.28, 0.45)
    rooms.people("bedroom", {LEFT: MARIA}, ("necklace", 0.7, neck))
    assert "on Maria" in rooms.say("where is my necklace")
    paint(rooms.watchers["kitchen"], MUG, RED)
    rooms.see("kitchen", ("cup", 0.7, MUG))
    near = (0.3, 0.1, 0.6, 1.0)
    rooms.people("kitchen", {near: MARIA}, ("cup", 0.7, MUG))
    rooms.people("kitchen", {}, looks=12)
    assert "Maria was right there at the time, so they probably took it" in rooms.say("where is my cup")


def test_forgetting_a_face_takes_effect_at_once(rooms, store):
    store.add_face("maria", MARIA)
    rooms.house._spread_faces()
    rooms.people("bedroom", {LEFT: MARIA})
    assert "forgotten Maria's face" in rooms.say("forget Maria's face")
    assert "Maria" not in rooms.say("who is here") and "I don't know any faces" in rooms.say("who was here today")
    assert all(v["name"] == "" for v in store.visits())
