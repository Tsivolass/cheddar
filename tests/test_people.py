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


def learned(rooms, store, *people):
    for name, face in people:
        store.add_face(name, face)
    rooms.house._spread_faces()


def test_nobody_can_say_yes_for_somebody_else(rooms, store):
    tsiv = voice("tsiv", "bypass", seed=2)
    rooms.people("bedroom", {LEFT: MARIA})
    rooms.assistant.handle("remember Maria's face", tsiv)
    assert "not from you" in rooms.assistant.handle("yes, remember my face", tsiv).text and not store.faces()
    for looks in (1, 2, 3):  # and Maria gets to say it until it is enough
        rooms.assistant.handle("yes, remember my face", voice(seed=4))
        assert len(store.faces()["maria"]) == looks
    assert rooms.assistant.pending is None


def test_no_means_no(rooms, store):
    rooms.people("bedroom", {LEFT: MARIA})
    rooms.say("remember Maria's face")
    assert "won't remember" in rooms.assistant.handle("no thanks", voice()).text
    assert "Whose face" in rooms.assistant.handle("yes, remember my face", voice()).text and not store.faces()


def test_an_unknown_voice_hears_no_names(rooms, store):
    learned(rooms, store, ("maria", MARIA))
    store.enroll("tsiv", "bypass", voice(seed=9).embedding)
    stranger = voice(seed=3)
    rooms.people("bedroom", {LEFT: MARIA}, ("cup", 0.7, LEFT))
    rooms.people("bedroom", {LEFT: MARIA}, looks=12)
    rooms.assistant.brain = None
    for words in ("who is here", "what happened", "where is my cup", "when did I last use my cup", "is Maria here", "who was here"):
        assert "Maria" not in rooms.assistant.handle(words, stranger).text, words
    assert "Maria" in rooms.say("who is here")
    rooms.assistant._talking.stranger = True
    assert "maria" not in rooms.assistant.memory_text().lower()


def test_a_turned_back_is_only_probably_somebody(rooms, store):
    learned(rooms, store, ("maria", MARIA))
    rooms.people("bedroom", {LEFT: MARIA})
    rooms.people("bedroom", {}, looks=10)
    rooms.people("bedroom", {RIGHT: None}, looks=5)  # somebody came back in, facing away
    assert rooms.say("is Maria here") == "Maria is probably still in the bedroom, but I can't see their face right now."
    assert "probably Maria" in rooms.say("who is here")


def test_nobody_is_here_in_the_dark(rooms, store):
    learned(rooms, store, ("maria", MARIA))
    rooms.people("bedroom", {LEFT: MARIA})
    room = rooms.watchers["bedroom"]
    room.camera.frame = np.full_like(room.camera.frame, 3)
    rooms.see("bedroom", looks=2)
    assert "I can't see Maria now" in rooms.say("is Maria here")


def test_ghost_mode_ends_the_visits(rooms, store):
    learned(rooms, store, ("maria", MARIA))
    rooms.people("bedroom", {LEFT: MARIA})
    rooms.say("ghost mode on")
    assert "here now" not in rooms.say("who was here today") and all(v["gone"] for v in store.visits())


def test_forgetting_the_last_face_ends_every_visit(rooms, store):
    learned(rooms, store, ("maria", MARIA))
    rooms.people("bedroom", {RIGHT: NOBODY})
    rooms.say("forget Maria's face")
    assert not rooms.watchers["bedroom"].visits.open and not rooms.watchers["bedroom"].stranger


def test_a_forgotten_face_is_hidden_in_old_pictures(rooms, store):
    learned(rooms, store, ("maria", MARIA))
    frame = rooms.watchers["bedroom"].camera.frame
    x1, y1, x2, y2 = (np.array(head(LEFT)) * [1280, 720, 1280, 720]).astype(int)
    frame[y1:y2, x1:x2] = np.random.default_rng(0).integers(0, 255, (y2 - y1, x2 - x1, 3))
    paint(rooms.watchers["bedroom"], MUG, RED)
    rooms.people("bedroom", {LEFT: MARIA}, ("cup", 0.7, MUG))
    file = store.snapshot_path(store.objects()[0]["snapshot"])
    detail = lambda: cv2.imread(str(file))[y1 + 20:y2 - 20, x1 + 20:x2 - 20].std()
    before = detail()
    assert "hiding it in the pictures" in rooms.say("forget Maria's face")
    rooms.house._hiding.join(20)
    assert detail() < before / 2 and store.get_state("faces_to_hide") is False


def test_forgetting_everything_includes_faces(rooms, store):
    learned(rooms, store, ("maria", MARIA))
    rooms.say("forget everything")
    rooms.say("yes")
    assert not store.faces() and not rooms.watchers["bedroom"].known_faces
