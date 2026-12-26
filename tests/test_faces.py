import cv2
import numpy as np
import pytest

from cheddar import models
from cheddar.faces import LEAD, MATCH, STRANGER, UNKNOWN, UNSURE, Face, Sightings, blur, straighten, who

DESK, DOOR = (0.1, 0.2, 0.3, 0.9), (0.6, 0.2, 0.8, 0.9)
AXES = np.eye(8, dtype=np.float32)
ANNA, BORIS, STRANGE = AXES[0], AXES[1], AXES[2]
KNOWN = {"Anna": np.stack([ANNA] * 3), "Boris": np.stack([BORIS] * 3)}


def mix(**parts):
    """A unit vector with the given likeness to Anna and Boris."""
    v = parts.get("anna", 0.0) * ANNA + parts.get("boris", 0.0) * BORIS
    return v + (1 - v @ v) ** 0.5 * STRANGE


def face(person, vector, quality=0.9):
    x1, y1, x2, _ = person
    middle = (x1 + x2) / 2
    return Face((middle - 0.02, y1 + 0.02, middle + 0.02, y1 + 0.1), vector, quality)


class Room:
    """Calls update once a second with whoever is in `at`: {box: vector or None}."""

    def __init__(self, known=KNOWN):
        self.sightings, self.known, self.now = Sightings(), dict(known), 1000.0

    def look(self, at, times=1, step=1.0):
        for _ in range(times):
            self.now += step
            names = self.sightings.update([face(box, v) for box, v in at.items()], list(at), self.known, self.now)
        return names


def test_who_names_only_clear_matches():
    assert who(ANNA, KNOWN) == "Anna" and who(BORIS, KNOWN) == "Boris"
    assert who(mix(anna=MATCH + 0.02), KNOWN) == "Anna"
    assert who(mix(anna=MATCH - 0.02), KNOWN) == ""
    assert who(STRANGE, KNOWN) == "" and who(ANNA, {}) == "" and who(None, KNOWN) == ""


def test_who_will_not_choose_between_lookalikes():
    assert who(mix(anna=MATCH + 0.1, boris=MATCH + 0.1 - LEAD / 2), KNOWN) == ""


def test_who_takes_one_example_or_many():
    assert who(ANNA, {"Anna": ANNA}) == "Anna"
    assert who(ANNA, {"Anna": [list(mix(anna=0.8)), list(ANNA)]}) == "Anna"


def test_a_name_needs_several_looks():
    room = Room()
    assert room.look({DESK: ANNA}, 2) == [UNSURE]
    assert room.look({DESK: ANNA}) == ["Anna"]


def test_answers_in_the_order_of_the_people():
    room = Room()
    assert room.look({DESK: ANNA, DOOR: BORIS}, 4) == ["Anna", "Boris"]
    assert room.look({DOOR: BORIS, DESK: ANNA}) == ["Boris", "Anna"]
    assert room.look({}) == []


def test_turning_away_is_not_being_a_stranger():
    room = Room()
    assert room.look({DESK: None}, 30) == [UNSURE]
    room.look({DESK: ANNA}, 3)
    assert room.look({DESK: None}, 30) == ["Anna"]


def test_a_stranger_needs_several_good_looks():
    room = Room()
    assert room.look({DESK: STRANGE}, 3) == [UNSURE]
    assert room.look({DESK: STRANGE}) == [UNKNOWN]
    assert room.look({DESK: None}, 5) == [UNKNOWN]


def test_everyone_is_a_stranger_before_introductions():
    assert Room(known={}).look({DESK: ANNA}, 4) == [UNKNOWN]


def test_half_matches_are_neither_known_nor_unknown():
    assert Room().look({DESK: mix(anna=(MATCH + STRANGER) / 2)}, 20) == [UNSURE]


def test_one_wrong_look_changes_nothing():
    room = Room()
    room.look({DESK: ANNA}, 4)
    for wrong in (BORIS, STRANGE):
        assert room.look({DESK: wrong}) == ["Anna"]
        assert room.look({DESK: ANNA}, 5) == ["Anna"]
    stranger = Room()
    stranger.look({DESK: STRANGE}, 5)
    assert stranger.look({DESK: ANNA}) == [UNKNOWN]


def test_a_name_is_never_given_for_scattered_mistakes():
    room = Room()
    seen = {room.look({DESK: v})[0] for v in [STRANGE, ANNA, STRANGE, BORIS, STRANGE, STRANGE, ANNA] * 5}
    assert seen <= {UNSURE, UNKNOWN}


def test_someone_else_in_the_same_seat_loses_the_name_first():
    room = Room()
    room.look({DESK: ANNA}, 5)
    assert [room.look({DESK: BORIS})[0] for _ in range(7)] == ["Anna"] + [UNSURE] * 3 + ["Boris"] * 3


def test_leaving_ends_the_name():
    room = Room()
    room.look({DESK: ANNA}, 5)
    assert room.look({}, 2) == []
    assert room.look({DESK: None}) == ["Anna"]  # the person detector blinked
    room.look({}, 7)
    assert room.look({DESK: None}) == [UNSURE]
    assert room.look({DESK: ANNA}, 3) == ["Anna"]
    assert room.look({DOOR: None}) == [UNSURE]  # somebody over there need not be her


def test_nobody_is_in_two_places():
    room = Room()
    assert room.look({DESK: ANNA, DOOR: mix(anna=0.9)}, 6) == ["Anna", UNSURE]
    room = Room()
    room.look({DESK: mix(anna=0.9)}, 5)
    room.look({DESK: None, DOOR: ANNA}, 2)
    assert room.look({DESK: None, DOOR: ANNA}) == [UNSURE, "Anna"]


def test_forgetting_and_meeting_people_takes_effect():
    room = Room()
    room.look({DESK: ANNA}, 5)
    del room.known["Anna"]
    assert room.look({DESK: ANNA}) == [UNSURE]
    assert room.look({DESK: ANNA}, 4) == [UNKNOWN]
    room.known["Anna"] = KNOWN["Anna"]
    assert room.look({DESK: ANNA}, 6) == ["Anna"]


def test_a_face_belongs_to_the_person_whose_head_it_is():
    behind, front = (0.3, 0.1, 0.6, 0.9), (0.4, 0.4, 0.7, 1.0)
    sightings = Sightings()
    faces = [face(front, BORIS), face(behind, ANNA)]
    for now in range(3):
        names = sightings.update(faces, [behind, front], KNOWN, now)
    assert names == ["Anna", "Boris"]


def test_faces_outside_every_person_are_ignored():
    assert Sightings().update([face(DOOR, ANNA)], [DESK], KNOWN, 1.0) == [UNSURE]
    assert Sightings().update([face(DOOR, ANNA)], [], KNOWN, 1.0) == []


def test_straighten_undoes_tilt_and_size():
    from cheddar.faces import LANDMARKS
    turn = cv2.getRotationMatrix2D((56, 56), 30, 2.5) + [[0, 0, 100], [0, 0, 120]]
    moved = np.c_[LANDMARKS, np.ones(5)] @ turn.T
    picture = np.zeros((400, 400, 3), np.uint8)
    for x, y in moved:
        cv2.circle(picture, (round(x), round(y)), 6, (255, 255, 255), -1)
    square = straighten(picture, moved)
    assert square.shape == (112, 112, 3)
    assert all(square[round(y), round(x)].min() > 200 for x, y in LANDMARKS)
    assert square[10, 10].max() == 0


def test_blur_leaves_almost_nothing():
    picture = np.random.default_rng(0).integers(0, 255, (200, 300, 3), np.uint8)
    before = picture.copy()
    blur(picture, (0.4, 0.4, 0.6, 0.6))
    covered = np.argwhere((picture != before).any(axis=2))
    assert covered.min(0)[0] <= 72 and covered.max(0)[0] >= 127  # reaches past the box
    assert len(np.unique(picture[80:120, 120:180].reshape(-1, 3), axis=0)) <= 16
    assert (picture[:60] == before[:60]).all() and (picture[:, :90] == before[:, :90]).all()


@pytest.mark.parametrize("box", [(-0.1, -0.1, 0.05, 0.05), (0.99, 0.99, 1.2, 1.2), (0.5, 0.5, 0.5, 0.5), (2, 2, 3, 3)])
def test_blur_copes_with_boxes_at_the_edge(box):
    blur(np.zeros((50, 50, 3), np.uint8), box)


class FakeFinder:
    """Takes any white patch for a face."""

    def detect(self, canvas):
        rows, columns = np.nonzero(canvas.min(axis=2) > 200)
        if not len(rows):
            return 0, None
        x, y = columns.min(), rows.min()
        w, h = columns.max() + 1 - x, rows.max() + 1 - y
        marks = [(0.3, 0.4), (0.7, 0.4), (0.5, 0.6), (0.35, 0.8), (0.65, 0.8)]
        return 1, np.array([[x, y, w, h, *(v for a, b in marks for v in (x + a * w, y + b * h)), 0.9]], np.float32)


def test_close_ups_and_the_whole_picture_agree_where_a_face_is():
    from cheddar.faces import Faces
    faces = Faces.__new__(Faces)
    faces.finders = {Faces.WHOLE: FakeFinder(), Faces.CLOSE: FakeFinder()}
    squares = []
    faces._identify = lambda bgr, landmarks: (squares.append(straighten(bgr, landmarks)), (None, 0.0))[1]
    picture = np.zeros((1080, 1920, 3), np.uint8)
    picture[400:450, 1200:1240] = 255
    where = (1200 / 1920, 400 / 1080, 1240 / 1920, 450 / 1080)
    for people in ((), [(0.6, 0.33, 0.7, 0.9)], [(0.6, 0.33, 0.7, 0.9), (0.55, 0.3, 0.68, 0.7)]):
        (found,) = faces(picture, people)
        assert np.allclose(found.box, where, atol=0.003)
        assert squares[-1][56, 56].min() > 200
        assert Sightings().update([found], [(0.6, 0.33, 0.7, 0.9)], KNOWN, 1.0) == [UNSURE]


@pytest.mark.skipif(bool(models.missing(["faces"])), reason="models not downloaded")
def test_no_faces_on_a_wall():
    from cheddar.faces import Faces
    wall = np.full((720, 1280, 3), 200, np.uint8)
    faces = Faces()
    assert faces(wall) == [] and faces(wall, [DESK, (0.0, 0.0, 1.0, 1.0), (0.5, 0.5, 0.501, 0.501)]) == []


@pytest.mark.skipif(bool(models.missing(["faces"])), reason="models not downloaded")
def test_a_scribble_is_not_trusted_as_a_face():
    from cheddar.faces import LANDMARKS, Faces
    noise = np.random.default_rng(1).integers(0, 255, (112, 112, 3), np.uint8)
    vector, quality = Faces()._identify(noise, LANDMARKS)
    assert vector is None and 0 <= quality < 0.5
