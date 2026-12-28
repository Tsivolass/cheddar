"""Signs with your hand: an open palm to pause the music, thumbs up for yes and thumbs down for no.

It only looks for them while there is something to answer or to pause, and a sign has to be held for a moment. Nothing is kept.
"""

import logging
import threading
import time

import cv2
import numpy as np

from . import CheddarError, models

log = logging.getLogger("cheddar")

HELD = 0.7              # seconds
REST = 2.5              # seconds before the next one counts
LISTEN = 3 * 3600       # how long after starting music a palm can pause it
PALM_SCORE, HAND_SCORE = 0.55, 0.9

_grid = lambda n, each: np.repeat(np.stack(np.meshgrid(np.arange(n), np.arange(n)), -1).reshape(-1, 2), each, 0)
ANCHORS = np.concatenate([(_grid(24, 2) + 0.5) / 24, (_grid(12, 6) + 0.5) / 12]).astype(np.float32)


class Hands:
    """Finds hands in a picture and says what they show."""

    def __init__(self):
        import onnxruntime as ort
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        self.palms, self.hands = (ort.InferenceSession(str(models.fetch(name)[name + ".onnx"]), options, providers=["CPUExecutionProvider"]) for name in models.HANDS)

    def _palms(self, picture):
        """[(score, landmarks as 7 points in pixels)]"""
        height, width = picture.shape[:2]
        size = max(height, width)
        scale = 192 / size
        small = cv2.resize(picture, (max(1, round(width * scale)), max(1, round(height * scale))), interpolation=cv2.INTER_AREA)
        square = np.zeros((192, 192, 3), np.uint8)
        square[:small.shape[0], :small.shape[1]] = small
        boxes, scores = self.palms.run(None, {self.palms.get_inputs()[0].name: square[None, ..., ::-1].astype(np.float32) / 255})
        scores = 1 / (1 + np.exp(-np.clip(scores[0, :, 0], -50, 50)))
        good = np.flatnonzero(scores > PALM_SCORE)
        points = (boxes[0, good, 4:18].reshape(-1, 7, 2) / 192 + ANCHORS[good][:, None]) * size
        out = []
        for i in np.argsort(-scores[good]):     # the best one of each place
            middle = points[i].mean(0)
            if all(np.linalg.norm(middle - p.mean(0)) > np.ptp(p, 0).max() for _, p in out):
                out.append((float(scores[good][i]), points[i]))
        return out[:2]

    def _points(self, picture, palm):
        """The 21 points of the hand that this palm belongs to, in pixels, or None."""
        up = palm[2] - palm[0]
        angle = np.arctan2(up[0], -up[1])
        turn = np.array([[np.cos(angle), np.sin(angle)], [-np.sin(angle), np.cos(angle)]])       # makes the hand point up
        flat = palm @ turn.T
        low, high = flat.min(0), flat.max(0)
        side = float((high - low).max()) * 3
        middle = (low + high) / 2 - [0, 0.4 * (high - low).max()]
        if side < 24:
            return None
        zoom = 224 / side
        matrix = np.c_[turn * zoom, 112 - middle * zoom]
        crop = cv2.warpAffine(picture, matrix, (224, 224), flags=cv2.INTER_AREA)
        points, sure, *_ = self.hands.run(None, {self.hands.get_inputs()[0].name: crop[None, ..., ::-1].astype(np.float32) / 255})
        if float(sure[0][0]) < HAND_SCORE:
            return None
        return ((points[0].reshape(21, 3)[:, :2] - matrix[:, 2]) / zoom) @ turn

    def signs(self, picture):
        """[("palm" or "up" or "down", middle, size)]"""
        out = []
        for _, palm in self._palms(picture):
            points = self._points(picture, palm)
            sign = points is not None and sign_of(points)
            if sign:
                out.append((sign, points.mean(0), float(np.linalg.norm(points[9] - points[0]))))
        return out


def sign_of(points):
    """What a hand of 21 points shows, or None. Point 0 is the wrist, 4 the tip of the thumb, 8, 12, 16 and 20 the other tips."""
    wrist, size = points[0], np.linalg.norm(points[9] - points[0])
    if size < 1e-6:
        return None
    far = lambda i: np.linalg.norm(points[i] - wrist)
    straight = [far(tip) > 1.2 * far(joint) for tip, joint in ((8, 6), (12, 10), (16, 14), (20, 18))]
    bent = [far(tip) < 1.05 * far(joint) for tip, joint in ((8, 6), (12, 10), (16, 14), (20, 18))]
    hand, thumb = (points[9] - wrist) / size, (points[4] - points[2]) / size
    if all(straight):
        spread = np.linalg.norm(points[8] - points[20]) / size
        return "palm" if hand[1] < -0.8 and spread > 0.55 and np.linalg.norm(points[4] - points[17]) > 0.9 * size else None
    if all(bent) and np.linalg.norm(thumb) > 0.5 and abs(thumb[1]) > 1.4 * abs(thumb[0]) and abs(hand[1]) < 0.75:
        tips = points[[8, 12, 16, 20], 1]
        if thumb[1] < 0 and points[4, 1] < tips.min():
            return "up"
        if thumb[1] > 0 and points[4, 1] > tips.max():
            return "down"
    return None


class Held:
    """Has the same sign been there, in the same place, for long enough?"""

    def __init__(self):
        self.sign, self.since, self.at, self.last, self.rest = None, 0.0, None, 0.0, 0.0

    def see(self, signs, now):
        """The sign, once, when it has been held."""
        if now < self.rest:
            return None
        for sign, middle, size in signs:
            if sign == self.sign and np.linalg.norm(middle - self.at) < 0.8 * size:
                self.last = now
                if now - self.since >= HELD:
                    self.sign, self.rest = None, now + REST
                    return sign
                return None
        if signs:
            (self.sign, self.at, _), self.since, self.last = signs[0], now, now
        elif now - self.last > 0.35:    # one missed picture doesn't matter
            self.sign = None
        return None


class Gestures:
    """Looks for signs while they could mean something, and does what they mean."""

    def __init__(self, assistant, note=lambda line: None):
        self.assistant, self.note = assistant, note
        self.model, self.held = None, {}
        self.stopping, self.thread = threading.Event(), None

    @property
    def on(self):
        return self.assistant.store.get_state("gestures", True)

    def meaning(self, now=None):
        """{sign: what to do} just now. Empty when nothing is waiting for one."""
        a, now = self.assistant, now or time.time()
        if not self.on or a.store.ghost or not a.house:
            return {}
        call = a.calls and a.calls.call
        if call and call.state == "ringing":
            return {"up": "answer", "down": "decline"}
        if call:
            return {}
        if a.routines and a.routines.ringing:
            return {"palm": "stop", "up": "stop"}
        if a.pending and a.pending[1] > now and a.pending[0] in ("do", "buy", "habit", "ask"):
            return {"up": "yes", "down": "no"}
        hands = a.hands
        if hands and hands.playing_since and now - hands.playing_since < LISTEN:
            return {"palm": "play" if hands.paused else "pause"}
        return {}

    def look(self, now=None):
        """One look through every camera with somebody in front of it."""
        now = now or time.time()
        means = self.meaning(now)
        if not means:
            self.held.clear()
            return None
        for w in self.assistant.house.working:
            frame, people = w.current(), list(w.people)
            if frame is None or w.dark or not people:
                continue
            signs = [s for s in self._signs(frame, people) if s[0] in means]
            sign = self.held.setdefault(w.name, Held()).see(signs, now)
            if sign:
                self.held.clear()
                self._do(means[sign])
                return means[sign]
        return None

    def _signs(self, frame, people):
        height, width = frame.shape[:2]
        out = []
        for box in sorted(people, key=lambda b: (b[0] - b[2]) * (b[3] - b[1]))[:2]:     # the nearest two
            x1, y1, x2, y2 = box[0] * width, box[1] * height, box[2] * width, box[3] * height
            wide, y2 = x2 - x1, min(y2, y1 + 1.6 * (x2 - x1))
            x1, x2, y1 = int(max(0, x1 - 0.35 * wide)), int(min(width, x2 + 0.35 * wide)), int(max(0, y1 - 0.2 * wide))
            crop = frame[y1:int(y2), x1:x2]
            if min(crop.shape[:2]) >= 60:
                out += [(sign, middle + [x1, y1], size) for sign, middle, size in self.model.signs(crop)]
        return out

    def _do(self, what):
        a = self.assistant
        self.note(f"(I saw your sign: {what})")
        if what in ("pause", "play"):
            try:
                a.hands.do({"do": "media", "way": what})
            except CheddarError as error:
                a.announce(str(error))
            return
        reply = a.handle(what)
        if reply.spoken and what != "stop":
            a.announce(reply.spoken)

    def start(self):
        self.thread = threading.Thread(target=self._run, name="gestures", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        while not self.stopping.wait(0.15 if self.meaning() else 1.0):
            try:
                if self.model is None and self.meaning():
                    self.model = Hands()
                if self.model:
                    self.look()
            except Exception:
                log.exception("looking for signs failed")
                self.stopping.wait(60)
