"""Room scan: walk along a drawer or a shelf with a phone, and everything in it is written down with its place.

The page on the phone takes pictures out of a short video and sends them here one by one. Claude names what is in the sharpest of them. Without a key the
detector on this computer does it, which knows fewer things.
"""

import logging
import secrets
import threading
import time

import cv2
import numpy as np

from . import CheddarError, text
from .detect import FURNITURE

log = logging.getLogger("cheddar")

MOST = 60               # pictures in one scan
LOOK_AT = 16            # that Claude gets
AT_ONCE = 8
LASTS = 900             # seconds until an unfinished scan is dropped


def sharpness(frame):
    small = cv2.resize(frame, (320, max(1, round(320 * frame.shape[0] / frame.shape[1]))), interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), cv2.CV_32F).var())


def best(frames, most=LOOK_AT):
    """The sharpest picture of each part of the walk, without those that show the same as the one before."""
    n = min(most, len(frames))
    parts = [frames[len(frames) * i // n:len(frames) * (i + 1) // n] for i in range(n)]
    out, last = [], None
    for part in parts:
        frame = max(part, key=sharpness)
        tiny = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
        if last is None or np.abs(tiny - last).mean() > 6:
            out.append(frame)
            last = tiny
    return out


def together(lists):
    """One list out of several that overlap: the same thing in the same part counts once, with the highest number."""
    out = {}
    for items in lists:
        for i in items:
            key = next((k for k in out if k[1] == i["where"] and text.same_exact(k[0], i["name"])), (i["name"], i["where"]))
            out[key] = max(out.get(key, 0), i["count"])
    return [{"name": n, "where": w, "count": c} for (n, w), c in out.items()]


class Scans:
    def __init__(self, store, house=None, brain=None):
        self.store, self.house, self.brain = store, house, brain
        self.open, self.lock = {}, threading.Lock()

    def start(self, place):
        if self.store.ghost:
            raise CheddarError("Ghost mode is on.")
        number = secrets.token_hex(8)
        with self.lock:
            self.open = {k: v for k, v in self.open.items() if time.time() - v["at"] < LASTS}
            if len(self.open) >= 4:
                raise CheddarError("I'm still busy with other scans. Try again in a few minutes.")
            self.open[number] = {"place": text.strip_article(place.strip().lower()), "frames": [], "at": time.time()}
        return number

    def add(self, number, frame):
        with self.lock:
            scan = self.open.get(number)
            if scan is None:
                raise CheddarError("That scan is gone. Start again.")
            if len(scan["frames"]) < MOST:
                scan["frames"].append(frame)

    def finish(self, number):
        """[{"name", "where", "count"}] that was found, to be looked over by whoever did the scan. Nothing is kept yet."""
        with self.lock:
            scan = self.open.pop(number, None)
        if scan is None or not scan["frames"]:
            raise CheddarError("I didn't get any pictures. Start again.")
        frames = best(scan["frames"])
        if self.brain and self.brain.available:
            found = together([self.brain.contents(frames[i:i + AT_ONCE], scan["place"]) for i in range(0, len(frames), AT_ONCE)])
        elif self.house:
            found = together([self._detect(f) for f in frames])
        else:
            raise CheddarError("I need my Claude key for that.")
        if not found:
            raise CheddarError("I couldn't make anything out. Go slowly, close to the things, with the light on.")
        return scan["place"], found

    def _detect(self, frame):
        tool = self.house._tool()
        with tool.model_lock:
            seen = tool.detector.careful(frame, minimum=0.4)
        counts = {}
        for d in seen:
            if d.name not in FURNITURE and d.name != "person":
                counts[d.name] = counts.get(d.name, 0) + 1
        return [{"name": n, "count": c, "where": ""} for n, c in counts.items()]

    def keep(self, place, items):
        """Write them down as told: "in the desk drawer". What was in there before is replaced, since this is what is in there now."""
        place = text.strip_article(place.strip().lower())
        spots = {}
        for i in items:
            spots.setdefault(f"{i['where']} of the {place}" if i["where"] and i["where"] not in place else place, []).append((i["name"], i["count"], ""))
        with self.store._together():
            for s in self.store.stashes():
                if text.same_exact(s["name"], place) or s["name"].endswith(f" of the {place}"):
                    for item in self.store.stash_items(s["id"]):
                        self.store.take_stash_item(item["id"], item["quantity"])
            for spot, rows in spots.items():
                self.store.add_stash_items(spot, rows)
        return f"I know {text.pluralize(sum(i['count'] for i in items), 'thing')} in the {place} now."
