"""Watching one thing: the detector on pretend pictures, and what is said and asked, with a pretend Claude."""

import datetime
import json

import cv2
import numpy as np
import pytest

from cheddar import CheddarError
from cheddar.lookout import LOOKS_A_DAY, Lookout, Watch, caution, close_up
from cheddar.spot import Spot
from cheddar.store import GhostModeError

BOX = (0.4, 0.4, 0.6, 0.7)


class Scene:
    """A still room with noise, light that drifts and, if wanted, somebody who walks past."""

    def __init__(self, seed=1):
        self.r = np.random.default_rng(seed)
        room = cv2.resize(self.r.integers(40, 200, (18, 32, 3), np.uint8), (640, 360), interpolation=cv2.INTER_CUBIC)
        self.room, self.n = room.astype(np.float32), 0
        self.noise = [self.r.normal(0, 5, room.shape).astype(np.float32) for _ in range(5)]

    def look(self, change=None, person=None):
        self.n += 1
        frame = self.room.copy()
        if change:
            change(frame)
        frame *= 1 + 0.12 * np.sin(self.n / 25)
        if person is not None:
            frame[60:, max(0, person):max(0, person + 130)] = (90, 60, 50)
        return np.clip(frame + np.roll(self.noise[self.r.integers(5)], int(self.r.integers(640)), 1), 0, 255).astype(np.uint8)


def patch(colour, size=60):
    def draw(frame):
        frame[180:180 + size, 300:300 + size] = colour
    return draw


def looks(spot, scene, n, **more):
    return [said for _ in range(n) if (said := spot.see(scene.look(**more)))]


def test_light_noise_and_somebody_passing_are_no_change():
    scene, spot = Scene(), Spot(BOX)
    assert looks(spot, scene, 100) == []
    for _ in range(4):
        assert [said for x in range(-130, 700, 130) if (said := spot.see(scene.look(person=x)))] == [], "somebody walks past"
        assert looks(spot, scene, 10) == []


@pytest.mark.parametrize("before, after, size", [((60, 60, 240), (60, 230, 60), 5), ((70, 70, 70), (250, 250, 250), 5), (None, (20, 200, 220), 14)])
def test_small_changes_are_caught(before, after, size):
    scene, spot = Scene(2), Spot(BOX)
    assert looks(spot, scene, 30, change=before and patch(before, size)) == []
    assert "changed" in looks(spot, scene, 12, change=patch(after, size))


def test_moving_and_still():
    scene, spot = Scene(3), Spot(BOX)

    def turning(frame):
        frame[150:220, 280:360] = 60
        x = 285 + 11 * (scene.n % 6)
        frame[160:210, x:x + 12] = 240
    looks(spot, scene, 12)
    assert looks(spot, scene, 25, change=turning)[-1] in ("moving", "changed")
    spot.learn()
    assert "still" not in looks(spot, scene, 40, change=turning) and spot.alive
    assert "still" in looks(spot, scene, 30)


def test_a_lamp_that_changes_the_whole_picture_is_light():
    scene, spot = Scene(4), Spot(BOX)
    looks(spot, scene, 20)

    def lamp(frame):
        frame[:, :320] *= 0.3
        frame[:, 320:] *= 1.4
    assert set(looks(spot, scene, 10, change=lamp)) <= {"light"}


def test_behind_somebody_nothing_is_said():
    scene, spot = Scene(5), Spot(BOX)
    looks(spot, scene, 20)
    assert [spot.see(scene.look(change=patch((0, 255, 0))), hidden=True) for _ in range(20)] == [None] * 20
    assert "changed" in looks(spot, scene, 10, change=patch((0, 255, 0)))


# -- the whole of it ------------------------------------------------------------------------------------------------------------


class Claude:
    """Says what it was told to say, and keeps what it was asked."""

    def __init__(self, store):
        self.store, self.available, self.say, self.asked = store, True, [], []
        self.box = BOX

    def locate(self, frame, name):
        self.asked.append(("locate", name, frame))
        return {"found": self.box is not None, "sure": True, "where": "", "box": self.box}

    def _see(self, frames, request, schema):
        self.asked.append(("look", request, frames))
        now, sure, *say = self.say.pop(0) if self.say else ("no", True)
        if isinstance(now, Exception):
            raise now
        return {"now": now, "sure": sure, "say": say[0] if say else ""}

    def count(self, kind="look"):
        return sum(a[0] == kind for a in self.asked)


@pytest.fixture
def out(seeing, store):
    house, claude = seeing.house, Claude(store)
    house.faces, house.all_faces = object(), lambda frame: [(0.0, 0.0, 0.1, 0.1)]
    said, sent, scene = [], [], Scene(6)
    now = [datetime.datetime(2026, 6, 1, 12).timestamp()]
    lookout = Lookout(store, house, claude, lambda words, quiet=False: said.append((words, quiet)), sent.append, clock=lambda: now[0], aside=lambda work: work())
    lookout.said, lookout.sent, lookout.claude, lookout.now, lookout.scene, lookout.camera = said, sent, claude, now, scene, seeing.watcher.camera

    def go(seconds, change=None, step=0.7):
        for _ in range(int(seconds / step)):
            now[0] += step
            lookout.camera.frame = scene.look(change)
            lookout.tick()
    lookout.go = go
    lookout.camera.frame = scene.look()
    return lookout


def test_the_water_boils(out):
    assert out.begin("the water", "the water boils", "claude") == "I'll tell you. Don't rely on me alone for the stove."
    out.go(50)
    assert out.claude.count() == 1 and not out.said, "nothing happened, so nobody was asked"
    out.claude.say = [("yes", True, "The water is boiling.")]
    out.go(20, patch((250, 250, 250)))
    assert out.said == [("The water is boiling.", False)] and out.sent == ["The water is boiling."] and not out.watches
    request, frames = out.claude.asked[-1][1:]
    assert "the water boils" in request and len(frames) == 2 and max(frames[0].shape) <= 640


def test_two_unsure_answers_are_one_that_says_so(out):
    out.begin("the printer", "the printer is finished", "claude")
    out.go(10)
    out.claude.say = [("yes", False), ("yes", False)]
    out.go(20, patch((0, 0, 0)))
    assert out.said == [("I think the printer is finished.", False)]
    out.said.clear()
    out.begin("the printer", "the printer is finished", "claude")
    out.claude.say = [("yes", False), ("no", True)]
    out.go(40)
    out.go(20, patch((0, 0, 0)))
    assert not out.said and out.watches


def test_it_is_so_already(out):
    out.claude.say = [("yes", True, "The light is green.")]
    assert out.begin("the light", "the light turns green", "claude") == "Already. The light is green." and not out.watches


def test_claude_is_asked_less_and_less_and_it_ends(out):
    out.begin("the light", "the light turns green", "claude")
    out.go(3600, step=10)
    first = out.claude.count()
    out.go(4 * 3600, step=60)
    assert 4 <= first <= 9 and out.claude.count() - first <= 5
    out.go(4 * 3600, step=60)
    assert not out.watches and out.said == [("It's been 8 hours, so I stopped watching the light.", False)] and out.claude.count() <= 31


def test_something_that_keeps_changing_doesn_t_cost_much(out):
    out.begin("the screen", "the screen shows a cat", "claude")
    for n in range(60):
        out.go(30, patch([(0, 0, 0), (255, 255, 255)][n % 2]), step=3)
    assert out.claude.count() <= 14


def test_one_day_has_an_end(out, store):
    store.set_state("watch looks", ["2026-06-01", LOOKS_A_DAY])
    with pytest.raises(CheddarError, match="for one day"):
        out.begin("the light", "the light turns green", "claude")
    store.set_state("watch looks", ["2026-05-31", LOOKS_A_DAY])
    assert out.begin("the light", "the light turns green", "claude") == "I'll tell you."


def test_moving_needs_no_claude(out, seeing):
    out.brain = None
    with pytest.raises(CheddarError, match="Hold it up"):
        out.begin("the vase", "the vase moves", "moves")
    with pytest.raises(CheddarError, match="By myself"):
        out.begin("the vase", "the vase falls", "claude")
    seeing.see(("vase", 0.9, BOX))
    assert out.begin("the vase", "the vase moves", "moves") == "I'll tell you."
    out.go(30)
    assert not out.said
    out.go(15, patch((0, 0, 0)))
    assert out.said == [("The vase moved.", False)] and out.sent


def test_it_stops(out):
    out.begin("the fan", "the fan stops", "stops")

    def turning(frame):
        x = 285 + 11 * (out.scene.n % 6)
        frame[160:210, x:x + 12] = 250
    out.go(60, turning)
    out.go(20)
    assert not out.said, "it may only rest"
    out.go(60)
    assert out.said == [("The fan stopped moving.", False)]


def test_what_was_held_up_is_watched_where_it_is_put(out, seeing):
    seeing.watcher.detector.things = [("bottle", 0.9, (0.3, 0.2, 0.6, 0.8))]
    out.camera.frame = np.full((360, 640, 3), 120, np.uint8)
    out.camera.frame[72:288, 192:384] = (20, 200, 30)
    assert out.begin("this", "it moves", "moves", shown=True) == "I'll tell you."
    lying = lambda frame: cv2.rectangle(frame, (480, 200), (560, 320), (20, 200, 30), -1)
    seeing.watcher.detector.things = [("bottle", 0.9, (480 / 640, 200 / 360, 560 / 640, 320 / 360))]
    out.go(30, lying)
    assert not out.said and out.watches[0].box[0] == pytest.approx(0.75)
    seeing.watcher.detector.things = []
    out.go(20)
    assert out.said == [("What you showed me moved.", False)]


def test_ghost_mode_and_stopping_and_a_restart(out, store):
    out.begin("the light", "the light turns green", "claude")
    again = Lookout(store, out.house, out.claude, None, None, clock=out.clock)
    again.start()
    again.stop()
    assert [(w.name, w.how, w.box, w.ends) for w in again.watches] == [("the light", "claude", BOX, out.watches[0].ends)]
    store.ghost = True
    asked = out.claude.count()
    out.go(120, patch((0, 0, 0)))
    assert out.claude.count() == asked and out.picture(out.watches[0].id) is None
    with pytest.raises(GhostModeError):
        out.begin("the cup", "the cup moves", "moves")
    assert out.stop_watching("light") == ["the light"] and store.get_state("watches") == []


def test_trouble_with_claude_ends_in_one_sentence(out):
    out.begin("the light", "the light turns green", "claude")
    out.claude.say = [(CheddarError("I can't reach Claude."), 0)] * 9
    out.go(3600, step=10)
    assert len(out.said) == 1 and out.said[0][0].startswith("I can't reach Claude. So I stopped") and out.claude.count() == 5


def test_the_thing_is_gone(out):
    out.begin("the light", "the light turns green", "claude")
    out.claude.say = [("unclear", False)] * 9
    out.claude.box = None
    out.go(3600, step=10)
    assert out.said == [("I can't see the light any more, so I stopped watching.", False)]


def test_faces_never_leave(out):
    out.scene.room[:36, :64] = np.random.default_rng(0).integers(0, 255, (36, 64, 3))
    out.camera.frame = out.scene.look()
    out.begin("the light", "the light turns green", "claude")
    sent = next(a[2] for a in out.claude.asked if a[0] == "locate")
    assert sent[4:32, 4:60].std() < 0.6 * out.camera.frame[4:32, 4:60].std()
    out.stop_watching()
    out.house.faces = None
    with pytest.raises(CheddarError, match="hide faces"):
        out.begin("the light", "the light turns green", "claude")


def test_a_close_up_is_never_too_small():
    frame = np.zeros((1080, 1920, 3), np.uint8)
    assert min(close_up(frame, (0.5, 0.5, 0.505, 0.51)).shape[:2]) >= 200
    assert max(close_up(frame, (0.0, 0.0, 1.0, 1.0)).shape[:2]) == 640


def test_a_warning_where_it_matters():
    for words in ("the water boils", "the oven is hot", "the pan is smoking"):
        assert "stove" in caution(words), words
    assert "a fire" in caution("the candle goes out") and "for that" in caution("the baby wakes up")
    for words in ("the light turns green", "the firefox window opens", "the iron man poster falls", "the water bottle is empty"):
        assert caution(words) == "", words


def test_somebody_in_front_is_waited_for(out, seeing):
    out.begin("the light", "the light turns green", "claude")
    out.go(20)
    seeing.watcher.people = [(0.3, 0.1, 0.7, 1.0)]
    asked = out.claude.count()
    out.go(30, patch((0, 0, 0), 90))
    assert out.claude.count() == asked
    seeing.watcher.people = []
    out.go(20, patch((0, 0, 0), 90))
    assert out.claude.count() == asked + 1


def test_kept_rows_are_plain(store):
    json.dumps(Watch("a", "a moves", "moves", "desk", BOX, 1.0).kept())
