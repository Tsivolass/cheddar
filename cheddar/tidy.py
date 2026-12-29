"""How tidy is it? Compared with how it looked when the user said "this is tidy": the things that the camera knows, and the picture for what it has no
word for. Light that changes and people in the picture don't count, and what is missing doesn't either: something put away is tidy."""

import math
import threading
import time
from collections import Counter
from datetime import datetime

import cv2
import numpy as np

from . import CheddarError, text
from .camera import decode_jpeg, encode_jpeg
from .detect import FURNITURE, WORN_ONCE, overlap
from .lookout import without_faces
from .store import GhostModeError

EACH = 0.115            # one thing out of place, as a part of what is left of the ten: 1 makes 9, 3 make 7, 6 make 5
HEAVY = {"jacket", "coat", "shirt", "t-shirt", "hoodie", "sweater", "jumper", "trousers", "jeans", "pants", "dress", "towel", "blanket", "laundry", "clothes"}
SAME_PLACE = 1.0        # how far a thing may be from where it was, in its own sizes
NAMED = 3               # things that are said
WEEKLY, HOURS = 6, (18, 20)     # Sunday evening
SMALL = 160             # pixels of the width at which the pictures are compared
STRONG = 0.30           # how different the edges of a spot have to be
PIECE = 0.0025          # of the picture: a smaller spot is nothing
ELSEWHERE = 0.12         # how different the whole picture may be


def _maps(frame):
    height = round(SMALL * frame.shape[0] / frame.shape[1])
    small = cv2.GaussianBlur(cv2.resize(frame, (SMALL, height), interpolation=cv2.INTER_AREA), (0, 0), 0.8).astype(np.float32)
    grey = small.mean(2)
    flat = np.log(grey + 12)
    flat = flat - cv2.GaussianBlur(flat, (0, 0), 9)             # without what only the light does
    colour = (small + 12) / (grey + 12)[..., None]
    return flat, colour / np.median(colour, axis=(0, 1))        # and without the colour of the lamp


def differs(now, then, hidden=()):
    """[(part of the picture, box)] of the spots that look different from then, the biggest first. `hidden`: boxes that don't count.
    None if nearly everything does: then it's another place, or somebody turned the camera."""
    (a, colour_a), (b, colour_b) = _maps(now), _maps(cv2.resize(then, (now.shape[1], now.shape[0])))
    # The camera may have been nudged, so each pixel may find its like next to it.
    kernel = np.ones((3, 3), np.uint8)
    near = np.maximum(np.maximum(cv2.erode(b, kernel) - a, a - cv2.dilate(b, kernel)), 0)
    tint = np.abs(colour_a - colour_b).max(2)
    noise = float(np.median(near)) + float(np.median(tint))
    if noise > ELSEWHERE:
        return None
    different = cv2.GaussianBlur((near + 0.6 * np.maximum(0, tint - 0.06)).astype(np.float32), (0, 0), 1.5) > STRONG * 0.6 + 2 * noise
    height, width = a.shape
    for x1, y1, x2, y2 in hidden:
        different[max(0, int(y1 * height) - 2):int(y2 * height) + 3, max(0, int(x1 * width) - 2):int(x2 * width) + 3] = False
    mask = cv2.morphologyEx(different.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    spots = [(stats[i][4] / mask.size, (stats[i][0] / width, stats[i][1] / height, (stats[i][0] + stats[i][2]) / width, (stats[i][1] + stats[i][3]) / height)) for i in range(1, n)]
    return sorted((s for s in spots if s[0] >= PIECE), key=lambda s: -s[0])


def _near(a, b):
    ax, ay, bx, by = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2, (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return math.hypot(ax - bx, ay - by) <= SAME_PLACE * max(a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1], 0.03)


def out_of_place(now, then):
    """Of [(name, box)] now, those that have no counterpart where it was tidy."""
    free, out = list(then), []
    for name, box in now:
        same = next((t for t in free if t[0] == name and _near(t[1], box)), None)
        if same:
            free.remove(same)
        else:
            out.append((name, box))
    return out


def score(things, spots):
    """0 to 10. `spots`: parts of the picture that are different and that no known thing explains."""
    weight = sum(1.6 if set(text.tokens(name)) & HEAVY else 1.0 for name, _ in things)
    weight += sum(min(3.0, 0.7 + 40 * part) for part, _ in spots[:8])
    return max(0, min(10, round(10 * math.exp(-EACH * weight))))


def names_of(things):
    """'Two mugs and a jacket', at most three sorts."""
    counts = Counter(name for name, _ in things).most_common(NAMED)
    # A name the user gave belongs to one thing: "the blue mug" and not "a blue mug".
    return text.join(f"{text.number(n)} {text.pluralize(n, name).split(' ', 1)[1]}" if n > 1 else text.a(name) for name, n in counts)


class Tidy:
    """`tell(words)` returns False at a bad moment."""

    def __init__(self, shelf, scores, store, house, tell, clock=time.time):
        self.shelf, self.scores, self.store, self.house, self.tell, self.clock = shelf, scores, store, house, tell, clock
        self.lock = threading.RLock()

    # -- how it should look ---------------------------------------------------------------------------------------------------------------

    def _things(self, w):
        """[(name, box)] of what lies around in this camera's picture: no furniture, and nothing that somebody wears or holds."""
        with w.lock:
            people = list(w.people)
            return [(t.name, tuple(map(float, t.box))) for t in w.world.confirmed()
                    if not t.misses and not t.ignored and t.label not in FURNITURE and t.name not in FURNITURE and not t.carried
                    and not (t.label in WORN_ONCE and any(overlap(t.box, p) > 0.5 for p in people))], people

    def _cameras(self, room):
        if self.store.ghost:
            raise GhostModeError
        cameras = [w for w in self.house.working if not w.dark and room in (None, w.room)] if self.house else []
        if not cameras:
            raise CheddarError("I can't see the room right now.")
        return cameras

    def here(self):
        """The room that somebody is in."""
        w = self.house.in_front_of() if self.house else None
        return w.room if w else None

    def keep(self, room):
        """This is tidy."""
        for w in self._cameras(room):
            frame = w.current()
            if frame is None:
                continue
            things, people = self._things(w)
            with self.lock:
                for old in self.shelf.rows():
                    if old["camera"] == w.name:
                        self.shelf.remove(old["id"])
                self.shelf.add({"camera": w.name, "room": w.room, "things": things, "people": [list(map(float, p)) for p in people]}, encode_jpeg(without_faces(self.house, frame), 85))

    def rooms(self):
        return list(dict.fromkeys(r["room"] for r in self.shelf.rows()))

    # -- how it looks -----------------------------------------------------------------------------------------------------------------------

    def look(self, room):
        """(score, things out of place, are there other spots?). Several cameras see the same things, so the one with the most to say counts."""
        kept, best = {r["camera"]: r for r in self.shelf.rows()}, None
        for w in self._cameras(room):
            row, frame = kept.get(w.name), w.current()
            path = self.store.snapshot_path(row["picture"]) if row else None
            then = decode_jpeg(path.read_bytes()) if path else None
            if then is None or frame is None:
                continue
            things, people = self._things(w)
            out = out_of_place(things, [(n, tuple(b)) for n, b in row["things"]])
            known = [b for _, b in things] + [tuple(b) for _, b in row["things"]]
            spots = differs(frame, then, [*known, *people, *row["people"]])
            if spots is None:
                raise CheddarError("That looks like another place. If the camera was moved, say this is tidy when it is.")
            found = score(out, spots), out, bool(spots)
            best = found if best is None or found[0] < best[0] else best
        if best is None:
            raise CheddarError("Say this is tidy when it is, then I can compare.")
        return best

    def rate(self, room):
        """What to say: 'Seven out of ten. Two mugs and a jacket are out of place.'"""
        points, things, more = self.look(room)
        self._remember(room, points)
        said = f"{text.capitalize(text.number(points)) if points else 'Zero'} out of ten."
        if not things:
            return said + (" Something else lies around." if more and points < 10 else "")
        several = len(things) > 1 or text.is_plural(things[0][0])
        return f"{said} {text.capitalize(names_of(things))} {'are' if several else 'is'} out of place."

    def put_away(self, room):
        """'Two mugs and a jacket.', for "what should I put away"."""
        _, things, more = self.look(room)
        return f"{text.capitalize(names_of(things))}." if things else "Something that I have no name for." if more else "Nothing."

    def _remember(self, room, points):
        """One number a day, the last one."""
        today = datetime.fromtimestamp(self.clock()).date().isoformat()
        with self.lock:
            rows = self.scores.rows()
            for r in rows:
                if (r["day"], r["room"]) == (today, room or ""):
                    self.scores.remove(r["id"])
            for r in rows[400:]:
                self.scores.remove(r["id"])
            self.scores.add({"day": today, "room": room or "", "points": points})

    def history(self):
        return [{"day": r["day"], "room": r["room"], "points": r["points"]} for r in reversed(self.scores.rows())]

    def tick(self):
        """Once a week, if that is switched on."""
        now = datetime.fromtimestamp(self.clock())
        if not self.store.get_state("tidy weekly", False) or now.weekday() != WEEKLY or not HOURS[0] <= now.hour < HOURS[1] or self.store.ghost:
            return
        today = now.date().isoformat()
        if self.store.get_state("tidy said", "") == today:
            return
        try:
            words = self.rate(next(iter(self.rooms()), None))
        except CheddarError:
            return
        if self.tell(words):
            self.store.set_state("tidy said", today)
