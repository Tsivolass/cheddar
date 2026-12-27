"""What is different from before: "what changed since this morning?", with a picture of then and one of now.

For the pictures each camera keeps what it saw every half hour, for three days, on this computer only. Strangers' faces are hidden in
them, there are none in ghost mode, and "forget everything" deletes them.
"""

import json
import logging
import re
import threading
import time
from collections import Counter
from datetime import datetime, timedelta

import cv2
import numpy as np

from . import text, when
from .camera import encode_jpeg
from .detect import FURNITURE

log = logging.getLogger("cheddar")

EVERY = 1800            # seconds between two pictures of a camera
CLOSE = 3 * 3600        # a picture this far from the asked time can still stand for it
SAID = 3                # how many changes are said out loud

SINCE = (rf"(?:(?:since|from|compared (?:to|with)) )?(?P<since>this morning|yesterday(?: (?:morning|evening|afternoon))?|last night|earlier(?: today)?|today|lunch|noon|"
         rf"(?:this )?(?:afternoon|evening)|(?:i|we) (?:left|went out|was (?:last )?here|were (?:last )?here)|(?:in )?the last (?:hour|{when.SPAN})|{when.SPAN} ago|(?:at )?{when.CLOCK})")


def since(words, now, home):
    """The moment meant by 'this morning'. `home` is the state "home": when somebody left and came back."""
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    words = re.sub(r"^(?:at|in) ", "", words or "")
    at = lambda hour, days=0: day - timedelta(days=days) + timedelta(hours=hour)
    fixed = {"this morning": at(9) if now.hour >= 12 else at(5), "yesterday": now - timedelta(days=1), "yesterday morning": at(9, 1), "yesterday afternoon": at(15, 1),
             "yesterday evening": at(20, 1), "last night": at(23, 1), "today": at(5), "earlier": now - timedelta(hours=3), "earlier today": at(5), "lunch": at(12),
             "noon": at(12), "afternoon": at(14), "evening": at(18), "this afternoon": at(14), "this evening": at(18), "the last hour": now - timedelta(hours=1)}
    if words in fixed:
        found = fixed[words]
        return found if found < now else found - timedelta(days=1)
    if re.match(r"(?:i|we) ", words):
        left = home.get("was") if home.get("here", True) else home.get("at")
        return datetime.fromtimestamp(left) if left else at(5)
    span = re.fullmatch(rf"(?:the last )?({when.SPAN})(?: ago)?", words)
    if span:
        return now - timedelta(seconds=when.span(span[1]))
    clock = when.clock(words)
    if clock is None:
        return None
    hour, minute, sure = clock
    options = [at(0, d).replace(hour=h, minute=minute) for d in (0, 1) for h in ({hour} if sure else {hour, (hour + 12) % 24})]
    return max(o for o in options if o < now)


def net(store, start):
    """What is different now from `start`: [(kind, row or event)], kind being new, moved or gone. A thing that is back where it was isn't."""
    events = {}
    for e in reversed(store.events(5000)):
        if e["object_id"]:
            events.setdefault(e["object_id"], []).append(e)
    rows = {r["id"]: r for r in store.objects() if r["source"] == "seen" and r["name"] not in FURNITURE}
    out = []
    for number, all_of_them in events.items():
        later = [e for e in all_of_them if e["at"] >= start]
        row, earlier = rows.get(number), [e for e in all_of_them if e["at"] < start]
        if row is None or not later:
            continue
        there_before = earlier[-1]["kind"] != "gone" if earlier else row["first_seen"] < start
        place_before = next((e["place"] for e in reversed(earlier) if e["place"]), None) or (later[0]["place"] if later[0]["kind"] == "gone" else None)
        if not row["visible"]:
            if there_before and later[-1]["kind"] == "gone":
                out.append(("gone", row, place_before or later[-1]["place"], later[-1]["at"]))
        elif not there_before:
            out.append(("new", row, row["place"], later[0]["at"]))
        elif row["place"] != place_before:
            out.append(("moved", row, row["place"], later[-1]["at"]))
    return sorted(out, key=lambda c: (c[0] == "new", -c[3]))


def said(change, name):
    kind, row, place, _ = change
    is_, where = text.be(row["name"]), f" {place}" if place else ""
    if kind == "moved":
        return f"{name} {is_} now{where}" if place else f"{name} moved"
    if kind == "gone":
        was = re.sub(r"^(?:on|in) ", " from ", place) if re.match(r"(?:on|in) ", place) else f", it was {place}" if place else ""
        return f"{name} {is_} gone{was}"
    if "'" in row["name"] or name != f"your {row['name']}":
        return f"{name} {is_} here{where}"
    return f"there {is_} {'' if text.is_plural(row['name']) else 'a '}new {row['name']}{where}"


class Scenes:
    def __init__(self, store, house):
        self.store, self.house = store, house
        self.stopping, self.thread = threading.Event(), None

    def start(self):
        self.thread = threading.Thread(target=self._run, name="scenes", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(10)

    def _run(self):
        while not self.stopping.wait(60):
            try:
                self.keep()
            except Exception:       # a camera that is just being removed, or ghost mode
                log.debug("no picture of the room", exc_info=True)

    def keep(self, now=None):
        now = now or time.time()
        last = {}
        for r in self.store.scenes():
            last[r["camera"]] = r["at"]
        for w in self.house.working:
            if not w.dark and now - last.get(w.name, 0) >= EVERY:
                frame = w.current()
                if frame is not None:
                    self.store.keep_scene(w.picture(frame, 75), w.name, w.room, now)

    def compare(self, start, changes):
        """The file of a picture with then on the left and now on the right, or None. From the camera where most of the changes are."""
        rooms = Counter(c[1]["room"] for c in changes)
        for w in sorted(self.house.working, key=lambda w: (-rooms[w.room], -sum(t.object_id in [c[1]["id"] for c in changes] for t in w.world.confirmed()))):
            scenes = [s for s in self.store.scenes(w.name) if s["room"] == w.room and abs(s["at"] - start) < CLOSE]
            frame = w.current()
            if not scenes or frame is None or changes and not rooms[w.room]:
                continue
            scene = min(scenes, key=lambda s: abs(s["at"] - start))
            path = self.store.snapshot_path(scene["file"])
            before = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR) if path else None
            if before is None:
                continue
            now = cv2.imdecode(np.frombuffer(w.picture(frame), np.uint8), cv2.IMREAD_COLOR)
            clock = lambda at: f"{datetime.fromtimestamp(at):%a %H:%M}"
            sides = [self._side(before, clock(scene["at"]), []),
                     self._side(now, "now", [c[1]["box"] for c in changes if c[0] != "gone" and c[1]["room"] == w.room and any(t.object_id == c[1]["id"] for t in w.world.confirmed())])]
            return self.store.save_snapshot(encode_jpeg(np.hstack([sides[0], np.full((sides[0].shape[0], 8, 3), 255, np.uint8), sides[1]]), 82))
        return None

    @staticmethod
    def _side(picture, words, boxes):
        tall = round(960 * picture.shape[0] / picture.shape[1])
        picture = cv2.resize(picture, (960, tall), interpolation=cv2.INTER_AREA)
        for box in boxes:
            x1, y1, x2, y2 = json.loads(box) if isinstance(box, str) else box
            cv2.rectangle(picture, (round(x1 * 960), round(y1 * tall)), (round(x2 * 960), round(y2 * tall)), (40, 170, 250), 3)
        cv2.rectangle(picture, (0, 0), (24 + 17 * len(words), 44), (255, 255, 255), -1)
        cv2.putText(picture, words, (12, 31), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (30, 30, 30), 2, cv2.LINE_AA)
        return picture[:720] if tall >= 720 else cv2.copyMakeBorder(picture, 0, 720 - tall, 0, 0, cv2.BORDER_CONSTANT)
