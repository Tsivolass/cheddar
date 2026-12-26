import numpy as np
import pytest

from cheddar.detect import Detection, suppress
from cheddar.world import Presence, Taught, World, describe_place, position_words, tidy

CUP = (0.50, 0.50, 0.56, 0.60)
CUP2 = (0.10, 0.70, 0.16, 0.80)
DESK = (0.30, 0.50, 0.90, 0.95)


def d(name, box, score=0.7):
    return Detection(name, score, box)


class Room:
    """Drives a World, assigning ids the way the watcher does."""

    def __init__(self):
        self.world, self.now, self.ids = World(), 1000.0, 0

    def look(self, *detections, careful=True, step=3.0, vectors=None):
        self.now += step
        embed = (lambda boxes: np.stack([vectors[b] for b in boxes])) if vectors else (lambda boxes: None)
        out = []
        for event in self.world.update(list(detections), self.now, careful, embed):
            if event.kind == "appeared":
                self.ids += 1
                event.track.object_id = self.ids
                if vectors:
                    event.track.embedding = vectors[event.track.box]
            out.append((event.kind, event.track.name))
        return out

    def settle(self, *detections, **kw):
        return [e for _ in range(3) for e in self.look(*detections, **kw)]


def test_needs_several_looks_before_believing():
    room = Room()
    assert room.look(d("cup", CUP)) == []
    assert room.look(d("cup", CUP)) == []
    assert room.look(d("cup", CUP)) == [("appeared", "cup")]
    assert room.look(d("cup", CUP)) == []


def test_one_frame_ghost_is_forgotten():
    room = Room()
    room.look(d("cup", CUP))
    assert room.settle() == [] and room.world.tracks == []


def test_weak_detections_never_start_an_object_but_do_sustain_one():
    room = Room()
    assert room.settle(d("cup", CUP, 0.3)) == []
    room.settle(d("cup", CUP))
    assert room.settle(d("cup", CUP, 0.2)) == [] and len(room.world.confirmed()) == 1


def test_gone_only_after_repeated_careful_looks():
    room = Room()
    room.settle(d("cup", CUP))
    for _ in range(10):
        assert room.look(careful=False) == []  # quick looks prove nothing
    assert room.look() == [] and room.look() == []
    assert room.look() == [("gone", "cup")]


def test_someone_in_the_way_is_not_gone():
    room = Room()
    room.settle(d("cup", CUP))
    for _ in range(10):
        assert room.look(d("person", (0.4, 0.1, 0.8, 1.0))) == []


def test_moved_is_one_object_not_two():
    room = Room()
    room.settle(d("cup", CUP))
    events = room.settle(d("cup", CUP2))
    assert events == [("moved", "cup")]
    assert len(room.world.confirmed()) == 1 and room.ids == 1


def test_different_looking_cup_is_a_different_cup():
    room = Room()
    looks = {CUP: np.array([1.0, 0.0]), CUP2: np.array([0.0, 1.0])}
    room.settle(d("cup", CUP), vectors=looks)
    events = room.settle(d("cup", CUP2), vectors=looks)
    assert ("appeared", "cup") in events and ("gone", "cup") in events and room.ids == 2


def test_two_cups_side_by_side():
    room = Room()
    assert room.settle(d("cup", CUP), d("cup", CUP2)) == [("appeared", "cup")] * 2


def test_label_flicker_does_not_create_objects():
    room = Room()
    room.settle(d("cell phone", CUP))
    for name in ("remote", "cell phone", "remote", "cell phone"):
        assert room.look(d(name, CUP, 0.5)) == []
    assert [t.name for t in room.world.confirmed()] == ["cell phone"]


def test_jitter_is_not_movement():
    room = Room()
    room.settle(d("cup", CUP))
    for i in range(10):
        wobble = 0.01 * (i % 3)
        assert room.look(d("cup", tuple(v + wobble for v in CUP))) == []


@pytest.mark.parametrize("box, words", [
    ((0, 0, .1, .1), "in the top left of the picture"), ((.45, .45, .55, .55), "in the middle of the picture"),
    ((.9, .4, 1, .6), "on the right side of the picture"), ((.4, .9, .6, 1), "at the bottom of the picture"),
])
def test_position_words(box, words):
    assert position_words(box) == words


def test_places():
    assert describe_place("cup", CUP, [("desk", DESK)]) == "on the desk"
    assert describe_place("cup", CUP, [("desk", DESK), ("laptop", (.58, .4, .75, .6))]) == "on the desk, next to the laptop"
    assert describe_place("cup", CUP, [("desk", DESK), ("chair", (.45, .4, .7, .9))]) == "on the desk"
    # At floor level in front of the desk we cannot claim it is on it.
    assert describe_place("shoes", (.5, .85, .58, .94), [("desk", DESK)]) == "by the desk"
    assert describe_place("cup", CUP, []) == "in the middle of the picture"


def test_overlapping_names_for_one_thing_collapse():
    kept = suppress([d("cup", CUP, .6), d("bowl", CUP, .5), d("cup", CUP2, .4)])
    assert [(k.name, k.box) for k in kept] == [("cup", CUP), ("cup", CUP2)]


def test_recognise_needs_a_clear_winner():
    a, b = np.array([1.0, 0, 0]), np.array([0, 1.0, 0])
    taught = Taught({"my mug": a[None], "work mug": b[None]})
    match = taught.recognise(a)
    assert (match.name, match.likeness, match.one) == ("my mug", 1.0, True)
    assert not taught.recognise((a + b) / 2 ** .5)       # as much one as the other
    assert not taught.recognise(np.array([0, 0, 1.0]))
    assert not taught.recognise(None) and not Taught().recognise(a)


def near(angle):
    return np.array([np.cos(np.radians(angle)), np.sin(np.radians(angle))])


def test_two_alike_in_one_category_are_called_by_the_category():
    settings = {n: {"category": "vape", "one": 1} for n in ("Tsiv's mod", "father's blu pod")}
    examples = {"Tsiv's mod": near(0)[None], "father's blu pod": near(20)[None]}
    match = Taught(examples, settings).recognise(near(10))
    assert (match.name, match.one) == ("vape", False)
    assert Taught(examples, settings).recognise(near(0)).name == "Tsiv's mod"
    settings["father's blu pod"]["category"] = "pen"
    assert not Taught(examples, settings).recognise(near(10))


def test_things_that_are_nothing():
    taught = Taught({"": near(0)[None], "blue mug": near(60)[None]})
    assert taught.recognise(near(5)).ignore and not taught.recognise(near(5))
    assert taught.recognise(near(60)).name == "blue mug"
    assert all(m.ignore for m in taught.recognise_all([near(0), near(3), near(5)]))


def test_a_taught_thing_is_only_in_one_place():
    mug, almost = np.array([1.0, 0]), np.array([0.98, 0.199])
    names = lambda taught: [m.name for m in taught.recognise_all([almost, mug, almost])]
    assert names(Taught({"my mug": mug[None]})) == ["", "my mug", ""]
    # but there can be any number of a sort of thing
    assert names(Taught({"lighter": mug[None]}, {"lighter": {"category": "", "one": 0}})) == ["lighter"] * 3


def test_presence_debounce():
    p = Presence()
    assert p.update(True, 0) is None and p.update(True, 1.5) is None
    assert p.update(True, 3) == "arrived"
    assert p.update(False, 10) is None and p.update(True, 20) is None
    assert p.update(False, 40) is None
    assert p.update(False, 45.1) == "left"
    assert p.update(False, 100) is None


def test_isolated_false_people_never_add_up():
    p = Presence()
    assert [p.update(True, t) for t in range(0, 600, 60)] == [None] * 10


PERSON = (0.3, 0.1, 0.7, 1.0)


def test_one_necklace_per_neck():
    seen = [d("person", PERSON), d("necklace", (0.45, 0.4, 0.55, 0.5), 0.6), d("necklace", (0.42, 0.5, 0.5, 0.6), 0.5),
            d("necklace", (0.1, 0.8, 0.15, 0.85), 0.5)]  # and one lying on the desk
    assert [k.box[0] for k in tidy(seen) if k.name == "necklace"] == [0.45, 0.1]
    both = [d("cup", (0.1, 0.1, 0.3, 0.3)), d("cup", (0.12, 0.12, 0.2, 0.2), 0.5), d("cup", (0.6, 0.1, 0.7, 0.2))]
    assert len(tidy(both)) == 2  # a box inside another of the same name is a part of it


def test_worn_things_stay_one_thing_while_the_wearer_moves():
    world, now, events = World(), 0.0, []
    for step in range(12):
        x = 0.1 * (step % 4)
        turn = np.eye(12)[step]  # looks different every time
        now += 3
        found = [d("person", (x, 0.1, x + 0.4, 1.0)), d("necklace", (x + 0.15, 0.4, x + 0.2, 0.45))]
        for e in world.update(found, now, True, lambda boxes, turn=turn: [turn] * len(boxes)):
            e.track.object_id = e.track.object_id or len(events) + 1
            events.append(e)
    assert [(e.kind, e.track.label) for e in events] == [("appeared", "necklace")]


def test_ignored_things_raise_no_events():
    world = World()
    for i in range(3):
        world.update([d("cup", CUP)], i, True)
    world.tracks[0].ignored = True
    assert [e for i in range(3, 12) for e in world.update([d("cup", CUP)], i, True)] == []
    assert not world.unsettled
