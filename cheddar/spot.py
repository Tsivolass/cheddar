"""Has one part of a camera's picture changed? Worked out on this computer, many times a minute, so that Claude only has to look when something happened.

Light that comes and goes, soft shadows, a camera that changes its brightness, noise and people who walk past are not changes.
"""

from collections import deque

import cv2
import numpy as np

LONGEST = 96            # pixels of the longest side of the part, as it is compared
WARM_UP = 6             # quiet looks in a row to learn how it looks
AT_MOST = 24            # looks to wait for them. After that it is something that moves all by itself
STEADY = 4              # looks in a row that have to agree on something new
RESTLESS = 14           # looks over which something counts as moving
LEAST = 14              # how different a pixel has to be, out of 255
PART = 0.012            # of the part that has to be different
STRONG, FEW = 2.5, 4     # or so many times as different, and so many pixels of it
DEEP = 0.7              # how much darker or brighter, as a logarithm, is more than a shadow
EVERYWHERE = 0.35       # of the rest of the picture: then it was the light, or somebody moved the camera


def _soft(picture):
    return cv2.GaussianBlur(picture.astype(np.float32), (3, 3), 0.8)


def _edges(look):
    grey = look.mean(2)
    return np.hypot(cv2.Sobel(grey, cv2.CV_32F, 1, 0, scale=0.25), cv2.Sobel(grey, cv2.CV_32F, 0, 1, scale=0.25))


class Spot:
    """`box`: the part, as fractions of the picture."""

    def __init__(self, box):
        self.box = box
        self.learn()

    def learn(self):
        """How it looks from now on is how it was."""
        self.first, self.tries, self.before, self.reference = [], 0, None, None
        self.noise = self.edges = self.whole = None
        self.new = deque(maxlen=STEADY)         # was it different from the reference in the last looks, and settled?
        self.moved = deque(maxlen=RESTLESS)     # was it different from the look before?
        self.alive = False                      # did it move all by itself while I learned it?

    # -- what is compared -----------------------------------------------------------------------------------------

    def _cut(self, frame):
        """The part with something around it, small, and where in it the part is."""
        height, width = frame.shape[:2]
        x1, y1, x2, y2 = self.box[0] * width, self.box[1] * height, self.box[2] * width, self.box[3] * height
        mx, my = max(8, 0.4 * (x2 - x1)), max(8, 0.4 * (y2 - y1))
        a, b, c, d = int(max(0, x1 - mx)), int(max(0, y1 - my)), int(min(width, x2 + mx)), int(min(height, y2 + my))
        scale = min(1.0, LONGEST / max(x2 - x1, y2 - y1, 1))
        small = cv2.resize(frame[b:d, a:c], (max(8, round((c - a) * scale)), max(8, round((d - b) * scale))), interpolation=cv2.INTER_AREA)
        inside = np.zeros(small.shape[:2], bool)
        inside[int((y1 - b) * scale):max(int((y1 - b) * scale) + 3, int(np.ceil((y2 - b) * scale))), int((x1 - a) * scale):max(int((x1 - a) * scale) + 3, int(np.ceil((x2 - a) * scale)))] = True
        return _soft(small), inside

    def _differ(self, now, then):
        """How much of the part differs between two looks, without what only the light did."""
        ring = ~self.inside if (~self.inside).mean() > 0.25 else np.ones_like(self.inside)
        light = np.median(((now + 10) / (then + 10))[ring], axis=0)
        now = np.clip((now + 10) / light - 10, 0, None)
        grey, was = now.mean(2), then.mean(2)
        wide = max(6.0, max(grey.shape) / 7)
        shade = (cv2.GaussianBlur(grey, (0, 0), wide) + 10) / (cv2.GaussianBlur(was, (0, 0), wide) + 10)
        rest = (now + 10) / shade[..., None] - 10 - then
        colour = np.maximum(np.abs(rest[..., 2] - rest[..., 1]), np.abs(rest[..., 0] - rest[..., 1]))
        different = np.maximum(np.abs(rest.mean(2)), colour)
        need = LEAST + 0.35 * self.edges + (0 if self.noise is None else 4 * self.noise) + 60 * float(np.abs(np.log(light)).max())
        share = float((different > need)[self.inside].mean())
        if (different > STRONG * need)[self.inside].sum() >= FEW:       # a lamp on a router is tiny
            share = max(share, self.least)
        shaded = float((np.abs(np.log(shade)) > DEEP)[self.inside].mean())
        return share if shaded < 0.3 else max(share, shaded)

    def _everywhere(self, frame):
        """How much of the rest of the picture is different from when I learned it."""
        small = cv2.GaussianBlur(cv2.cvtColor(cv2.resize(frame, (64, 36), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY), (3, 3), 0).astype(np.float32)
        if self.whole is None:
            self.whole = small
            return 0.0
        rest = np.ones((36, 64), bool)
        rest[int(self.box[1] * 36):int(np.ceil(self.box[3] * 36)), int(self.box[0] * 64):int(np.ceil(self.box[2] * 64))] = False
        if rest.mean() < 0.3:
            return 0.0
        ratio = (small + 10) / (self.whole + 10)
        return float((np.abs(np.log(ratio / np.median(ratio[rest]))) > 0.25)[rest].mean())

    # -- looking ------------------------------------------------------------------------------------------------------

    def see(self, frame, hidden=False):
        """"changed": it looks different now, and stays that way. "moving": it was still before and now keeps moving. "still": the other way round.
        "light": everything changed. Otherwise None. `hidden`: somebody is in front of it."""
        now, self.inside = self._cut(frame)
        if hidden or self.before is not None and self.before.shape != now.shape:
            self.before = None if hidden else now
            self.new.clear()
            return None
        before, self.before = self.before, now
        if self.reference is None:
            return self._warm_up(frame, now)
        if before is None:
            return None
        moves = self._differ(now, before) >= self.least
        self.moved.append(moves)
        different = self._differ(now, self.reference) >= self.least
        self.new.append(different and not moves)
        if len(self.moved) == RESTLESS:
            if not self.alive and sum(self.moved) >= 0.7 * RESTLESS:
                return "moving"
            if self.alive and not any(self.moved):
                return "still"
        if self.alive:
            return None
        if len(self.new) == STEADY and all(self.new):
            return "light" if self._everywhere(frame) > EVERYWHERE else "changed"
        if not different and not moves:     # daylight that slowly goes, for example
            self.reference += 0.03 * (now - self.reference)
        return None

    def _warm_up(self, frame, now):
        """Whoever asked for it may still be walking away, so wait for some quiet looks."""
        if self.edges is None:
            self.least = max(PART, 4 / self.inside.sum())
            self.edges = _edges(now)
        if self.first:      # not known yet for each pixel, so the same for all of them
            self.noise = min(6.0, float(np.median(np.abs(now - self.first[-1]))))
        moves = bool(self.first) and self._differ(now, self.first[-1]) >= self.least
        self.moved.append(moves)
        self.first = [*self.first[-WARM_UP + 1:], now]
        self.tries += 1
        calm = len(self.first) == WARM_UP and not any(list(self.moved)[-WARM_UP + 1:])
        if not calm and self.tries < AT_MOST:
            return None
        looks = np.stack(self.first)
        self.alive = not calm and sum(self.moved) >= 0.6 * len(self.moved)
        self.reference = np.median(looks, axis=0)
        self.edges = _edges(self.reference)
        self.noise = np.minimum(np.median(np.abs(np.diff(looks, axis=0)).mean(3), axis=0), 6)
        self.first = []
        self.moved.clear()
        self._everywhere(frame)
        return None
