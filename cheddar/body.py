"""Where somebody's shoulders, knees and elbows are: for a word about your posture and for counting repetitions.

RTMPose (Apache 2.0) finds 17 points of a person on this computer. Nothing of it is kept but the numbers: how you sit well, and your sets.
"""

import logging
import threading
import time
from collections import deque

import cv2
import numpy as np

from . import CheddarError, models, text

log = logging.getLogger("cheddar")

NOSE, L_EAR, R_EAR, L_SHOULDER, R_SHOULDER, L_ELBOW, R_ELBOW, L_WRIST, R_WRIST, L_HIP, R_HIP, L_KNEE, R_KNEE, L_ANKLE, R_ANKLE = 0, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16
SURE = 0.35
WIDTH, HEIGHT = 192, 256
MEAN, SPREAD = np.array([123.675, 116.28, 103.53], np.float32), np.array([58.395, 57.12, 57.375], np.float32)


class Body:
    def __init__(self):
        import onnxruntime as ort
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self.model = ort.InferenceSession(str(models.fetch("body")["body.onnx"]), options, providers=["CPUExecutionProvider"])

    def points(self, picture, box):
        """17 rows of x, y in pixels and how sure. `box`: around the person, as fractions of the picture."""
        height, width = picture.shape[:2]
        x1, y1, x2, y2 = box[0] * width, box[1] * height, box[2] * width, box[3] * height
        middle, high = ((x1 + x2) / 2, (y1 + y2) / 2), max(y2 - y1, (x2 - x1) * HEIGHT / WIDTH) * 1.25
        zoom = HEIGHT / max(high, 1)
        matrix = np.float32([[zoom, 0, WIDTH / 2 - middle[0] * zoom], [0, zoom, HEIGHT / 2 - middle[1] * zoom]])
        crop = cv2.warpAffine(picture, matrix, (WIDTH, HEIGHT), flags=cv2.INTER_LINEAR)
        given = ((crop[..., ::-1].astype(np.float32) - MEAN) / SPREAD).transpose(2, 0, 1)[None]
        across, down = self.model.run(None, {self.model.get_inputs()[0].name: given})
        x, y = across[0].argmax(1) / 2, down[0].argmax(1) / 2
        return np.c_[(x - matrix[0, 2]) / zoom, (y - matrix[1, 2]) / zoom, np.minimum(across[0].max(1), down[0].max(1))]


def nearest(people):
    return max(people, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), default=None)


# -- how somebody sits --------------------------------------------------------------------------------------------------------


def height_of_head(p):
    """How far the head is above the shoulders, in shoulder widths. It gets smaller when somebody slumps or leans in. None if it can't be told."""
    ears = [p[i] for i in (L_EAR, R_EAR, NOSE) if p[i, 2] > SURE]
    if p[L_SHOULDER, 2] < SURE or p[R_SHOULDER, 2] < SURE or not ears:
        return None
    left, right = p[L_SHOULDER, :2], p[R_SHOULDER, :2]
    wide = np.linalg.norm(left - right)
    if wide < 20:
        return None     # from the side
    return float(((left + right) / 2 - np.mean([e[:2] for e in ears], axis=0))[1] / wide)


class Sitting:
    """Says something about it, but only when somebody really has been slouching or sitting for too long."""

    EVERY = 15
    LOW = 0.80              # of how high the head is when sitting well
    SLOUCH_FOR = 240        # seconds, most of them
    SIT_FOR = 75 * 60
    BREAK = 150             # seconds away that count as a break
    AGAIN = 40 * 60         # between two remarks about the same thing

    def __init__(self, store, house, say, body=None, busy=lambda: False, clock=time.time):
        self.store, self.house, self.say, self.busy, self.clock = store, house, say, busy, clock
        self.body, self.seen, self.since, self.last_seen, self.said = body, deque(), None, 0.0, {}
        self.learning = None

    @property
    def on(self):
        return self.store.get_state("posture", False)

    def learn(self):
        """How they sit just now is how it should be. Returns what to say."""
        values = []
        for _ in range(5):
            value = self._measure()
            if value is not None:
                values.append(value)
            time.sleep(0.3)
        if len(values) < 3:
            raise CheddarError("I don't see your head and both shoulders. Sit in front of a camera and say it again.")
        self.store.set_state("sitting", {"head": float(np.median(values)), "at": self.clock()})
        self.store.set_state("posture", True)
        self.seen.clear()
        return "Got it. That's how you sit well. I'll only speak up when you slouch for a while."

    def _measure(self):
        w = self.house.in_front_of() if self.house else None
        box = nearest(w.people) if w and not w.dark else None
        if box is None:
            return None
        self.body = self.body or Body()
        frame = w.current()
        return height_of_head(self.body.points(frame, box)) if frame is not None else None

    def tick(self):
        now = self.clock()
        if not self.on or self.store.ghost or not self.house:
            self.since = None
            return
        if any(w.people for w in self.house.working):
            if self.since is None or now - self.last_seen > self.BREAK:
                self.since = now
                self.seen.clear()
            self.last_seen = now
        elif now - self.last_seen > self.BREAK:
            self.since = None
            return
        well = self.store.get_state("sitting")
        value = self._measure() if well else None
        if value is not None:
            self.seen.append((now, value < self.LOW * well["head"]))
            while self.seen and now - self.seen[0][0] > self.SLOUCH_FOR:
                self.seen.popleft()
        if self.busy():
            return
        if len(self.seen) >= 10 and now - self.seen[0][0] > 0.85 * self.SLOUCH_FOR and sum(bad for _, bad in self.seen) > 0.8 * len(self.seen):
            self._remark("slouch", "You're slouching. Sit up a bit.", now)
        elif self.since and now - self.since > self.SIT_FOR:
            self._remark("long", f"You've been sitting for {round((now - self.since) / 60)} minutes. Stand up for a moment.", now)

    def _remark(self, kind, words, now):
        if now - self.said.get(kind, 0) > self.AGAIN:
            self.said[kind] = now
            self.seen.clear()
            self.say(words)


# -- counting repetitions ---------------------------------------------------------------------------------------------------------


def _angle(p, a, b, c):
    """At b, in degrees, or None."""
    if min(p[a, 2], p[b, 2], p[c, 2]) < SURE:
        return None
    u, v = p[a, :2] - p[b, :2], p[c, :2] - p[b, :2]
    return float(np.degrees(np.arccos(np.clip(u @ v / (np.linalg.norm(u) * np.linalg.norm(v) + 1e-6), -1, 1))))


def _both(*points):
    """The angle on the side that can be seen, or the mean of both."""
    def measure(p):
        angles = [a for a in (_angle(p, *points), _angle(p, *(i + 1 for i in points))) if a is not None]
        return float(np.mean(angles)) if angles else None
    return measure


def _least(*points):
    """The smaller one: lunges and curls are done with one side at a time."""
    def measure(p):
        angles = [a for a in (_angle(p, *points), _angle(p, *(i + 1 for i in points))) if a is not None]
        return min(angles) if angles else None
    return measure


# name: (what to measure, the least that it has to change by in one repetition, in degrees)
EXERCISES = {
    "squat": (_both(L_HIP, L_KNEE, L_ANKLE), 22), "push up": (_both(L_SHOULDER, L_ELBOW, L_WRIST), 22), "pull up": (_both(L_SHOULDER, L_ELBOW, L_WRIST), 30),
    "sit up": (_both(L_SHOULDER, L_HIP, L_KNEE), 25), "curl": (_least(L_SHOULDER, L_ELBOW, L_WRIST), 30), "lunge": (_least(L_HIP, L_KNEE, L_ANKLE), 25),
    "shoulder press": (_both(L_HIP, L_SHOULDER, L_ELBOW), 25), "jumping jack": (_both(L_HIP, L_SHOULDER, L_WRIST), 40),
}
OTHER_NAMES = {"press up": "push up", "chin up": "pull up", "bicep curl": "curl", "biceps curl": "curl", "overhead press": "shoulder press", "star jump": "jumping jack",
               "kneebend": "squat", "knee bend": "squat"}


def exercise(words):
    """The name of an exercise for "push-ups" or "pushups", or None."""
    name = " ".join(w[:-1] if w.endswith("s") and not w.endswith("ss") else w for w in words.lower().replace("-", " ").split())
    name = name.replace("pushup", "push up").replace("pullup", "pull up").replace("situp", "sit up").replace("pressup", "press up").replace("chinup", "chin up")
    return name if name in EXERCISES else OTHER_NAMES.get(name)


class Reps:
    """Counts how often a joint bends and straightens again. How far depends on who does it, so that is learned from the last few repetitions."""

    LEAST = 0.45            # seconds for one repetition
    PART = 0.6              # of the usual movement that counts as one

    def __init__(self, name):
        self.measure, self.least = EXERCISES[name]
        self.count, self.last, self.recent, self.swings = 0, 0.0, deque(maxlen=3), deque(maxlen=6)
        self.way, self.high, self.low, self.before = 0, None, None, 0.0     # which way it goes, and how far it has got

    def see(self, points, now):
        """True if that was one more."""
        value = self.measure(points)
        return value is not None and self.add(value, now)

    def add(self, value, now):
        self.recent.append(value)
        value = float(np.median(self.recent))       # one wild guess doesn't count
        if self.high is None:
            self.high = self.low = value
        need = max(self.least, self.PART * float(np.median(self.swings)) if len(self.swings) > 1 else 0)
        if self.way >= 0:
            self.high = max(self.high, value)
            if self.high - value >= need:
                if self.way:
                    self.swings.append(self.high - self.before)
                self.way, self.before, self.low = -1, self.high, value
                return False
        if self.way <= 0:
            self.low = min(self.low, value)
            if value - self.low >= need:
                if self.way:
                    self.swings.append(self.before - self.low)
                bent, self.way, self.before, self.high = self.way < 0, 1, self.low, value
                if (bent or not self.count) and now - self.last >= self.LEAST:
                    self.count, self.last = self.count + 1, now
                    return True
        return False


class Workout:
    """Counts aloud, says when the rest is over, and remembers the sets."""

    PAUSE = 9               # seconds without a repetition before the set is over
    REST = 90
    GIVE_UP = 60            # seconds to begin

    def __init__(self, store, house, say, body=None, clock=time.time):
        self.store, self.house, self.say, self.body, self.clock = store, house, say, body, clock
        self.name, self.reps, self.began, self.rest_until, self.watcher = None, None, 0.0, 0.0, None
        self.sets = []

    @property
    def active(self):
        return self.reps is not None

    def begin(self, name):
        if not self.house or not self.house.working:
            raise CheddarError("I need a camera for that.")
        self.body = self.body or Body()
        if name != self.name:
            self.sets = []
        self.name, self.reps, self.began, self.rest_until = name, Reps(name), self.clock(), 0.0
        self.watcher = self.house.in_front_of()
        last = self.history(name, 1)
        return f"Go. Last time you did {last[0]['reps']}." if last and not self.sets else "Go."

    def finish(self):
        """The set is over. Returns what to say."""
        reps, self.reps = self.reps, None
        if reps is None:
            return ""
        if not reps.count:
            return "I didn't see any. Make sure I can see all of you, from the side."
        best = self.best(self.name)
        if not self.store.ghost:
            self.store.put("INSERT INTO workouts (exercise, reps, seconds, at) VALUES (?, ?, ?, ?)", self.name, reps.count, reps.last - self.began, self.clock())
        self.sets.append(reps.count)
        self.rest_until = self.clock() + self.REST
        return f"{text.pluralize(reps.count, self.name)}." + (" That's your best." if best and reps.count > best else "") + f" Rest {self.REST} seconds."

    def stop(self):
        """Done for today. Returns what to say."""
        said = self.finish() if self.active else ""
        self.rest_until = 0.0
        sets, name, self.sets = self.sets, self.name, []
        return f"{text.pluralize(sum(sets), name)} in {text.pluralize(len(sets), 'set')}. Well done." if sets else said or "Okay."

    def tick(self):
        """One look. Called about ten times a second while a set is going on."""
        now = self.clock()
        if self.rest_until and now >= self.rest_until:
            self.rest_until = 0.0
            self.say("Rest is over. Say next set when you're ready.")
        if not self.active:
            return
        w = self.watcher if self.watcher in self.house.working else self.house.in_front_of()
        box, frame = nearest(w.people) if w else None, w.current() if w else None
        if box is not None and frame is not None and self.reps.see(self.body.points(frame, box), now):
            self.say(str(self.reps.count))
        if self.reps.count and now - self.reps.last > self.PAUSE or not self.reps.count and now - self.began > self.GIVE_UP:
            self.say(self.finish())

    # -- progress ------------------------------------------------------------------------------------------------------------

    def history(self, name=None, limit=200):
        return self.store.rows("SELECT * FROM workouts WHERE ? IS NULL OR exercise = ? ORDER BY at DESC LIMIT ?", name, name, limit)

    def best(self, name):
        return max((r["reps"] for r in self.history(name)), default=0)

    def progress(self, name=None):
        """"Your best set of push ups is 22, on 3 May. This week you did 60, last week 45."."""
        rows, now = self.history(name), self.clock()
        if not rows:
            return f"I haven't counted any {name + 's' if name else 'exercises'} yet."
        if name is None:
            names = list(dict.fromkeys(r["exercise"] for r in rows if now - r["at"] < 7 * 86400))
            return ("This week: " + text.join(text.pluralize(sum(r["reps"] for r in rows if r["exercise"] == n and now - r["at"] < 7 * 86400), n) for n in names) + ".") if names else "Nothing this week."
        weeks = [sum(r["reps"] for r in rows if n * 7 * 86400 <= now - r["at"] < (n + 1) * 7 * 86400) for n in (0, 1)]
        top = max(rows, key=lambda r: (r["reps"], -r["at"]))
        return f"Your best set of {name}s is {top['reps']}, {text.humanize(top['at'], now)}. This week you did {weeks[0]}, last week {weeks[1]}."


class Coach:
    """Runs both: a look every few seconds for how somebody sits, many a second while they count."""

    def __init__(self, sitting, workout):
        self.sitting, self.workout = sitting, workout
        self.stopping, self.thread = threading.Event(), None

    def start(self):
        self.thread = threading.Thread(target=self._run, name="coach", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        looked = 0.0
        while not self.stopping.wait(0.08 if self.workout.active else 1.0):
            try:
                self.workout.tick()
                if not self.workout.active and time.time() - looked >= Sitting.EVERY:
                    looked = time.time()
                    self.sitting.tick()
            except Exception:
                log.exception("looking at how somebody moves failed")
                self.stopping.wait(30)
