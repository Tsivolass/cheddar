"""Is the window open? The user shows a place once, and how it looks closed and open. After that this computer compares by itself.

What is compared is the drawing of the edges, cell by cell, and most of all where open and closed differ in the pictures that were shown. Edges stay
where they are when the light changes, at night and in infrared. There are three answers: open, closed, and "I can't tell"."""

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime

import cv2
import numpy as np

from . import CheddarError, text
from .camera import decode_jpeg, encode_jpeg
from .detect import overlap
from .forecast import rain_soon
from .lookout import without_faces
from .store import GhostModeError
from .watcher import TOO_DARK

log = logging.getLogger("cheddar")

SIDE, CELLS, WAYS = 96, 12, 8
AROUND = 0.12           # of the box that is looked at with it
ENOUGH = 3              # pictures of each, in different light
MARGIN = {1: 0.25, 2: 0.2, ENOUGH: 0.15}        # how much more it has to look like the one than like the other, with so many pictures of each. Measured on made-up windows and doors
FURTHEST = {1: 0.62, 2: 0.55, ENOUGH: 0.5}      # less alike than this is neither: something stands in front of it, or the camera was moved
MOST, PLACES = 12, 12   # pictures of each that are kept, and places
WHEN = "23:00"
CORRECT = 900           # seconds in which "no, it's closed" is about my last answer
RAIN_EVERY, RAIN_AGAIN = 1800, 6 * 3600


def cut(frame, box):
    height, width = frame.shape[:2]
    mx, my = (box[2] - box[0]) * AROUND, (box[3] - box[1]) * AROUND
    return frame[int(max(0, box[1] - my) * height):int(np.ceil(min(1, box[3] + my) * height)), int(max(0, box[0] - mx) * width):int(np.ceil(min(1, box[2] + mx) * width))]


def edges(part):
    """12 x 12 cells of 8 directions: which way the edges run there, whatever the light."""
    grey = cv2.cvtColor(cv2.resize(part, (SIDE, SIDE), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY).astype(np.float32)
    grey = np.log(cv2.GaussianBlur(grey, (0, 0), 1) + 12)
    dx, dy = cv2.Sobel(grey, cv2.CV_32F, 1, 0), cv2.Sobel(grey, cv2.CV_32F, 0, 1)
    strong, way = np.hypot(dx, dy), (np.arctan2(dy, dx) % np.pi) / np.pi * WAYS
    out = np.stack([cv2.resize(cv2.GaussianBlur(strong * np.clip(1 - np.abs((way - k + WAYS / 2) % WAYS - WAYS / 2), 0, 1), (0, 0), 3), (CELLS, CELLS), interpolation=cv2.INTER_AREA)
                    for k in range(WAYS)], 2)
    out /= np.sqrt(cv2.boxFilter((out ** 2).sum(2), -1, (3, 3)) + 0.05)[..., None]
    size = np.linalg.norm(out, axis=2, keepdims=True)
    return out / np.maximum(size, 1e-6) * np.minimum(1, size * CELLS / max(1e-6, float(np.linalg.norm(out))))


def _apart(a, b):
    return np.linalg.norm(a - b, axis=2)


def compare(now, closed, opened):
    """"open", "closed" or None, from `edges` of now and of the pictures that were shown."""
    between = np.min([_apart(c, o) for c in closed for o in opened], axis=0)
    within = [_apart(rows[i], rows[j]) for rows in (closed, opened) for i in range(len(rows)) for j in range(i)]
    weight = between / (np.mean(within, axis=0) + 0.35) if within else between
    weight = weight / max(1e-6, float(weight.sum()))
    to_closed, to_open = (min(float((weight * _apart(now, one)).sum()) for one in rows) for rows in (closed, opened))
    shown = min(ENOUGH, len(closed), len(opened))
    if min(to_closed, to_open) > FURTHEST[shown] or abs(to_closed - to_open) < MARGIN[shown]:
        return None
    return "open" if to_open < to_closed else "closed"


@dataclass
class Answer:
    state: str = ""     # "open", "closed", or why not: "dark", "hidden", "camera", "teach" or "unsure"
    frame: object = None

    @property
    def sure(self):
        return self.state in ("open", "closed")


class Openings:
    """`tell(words)` says something that nobody asked for and returns False at a bad moment. `alert(words)` goes to the phone."""

    def __init__(self, shelf, looks, store, house, tell, alert, note, clock=time.time):
        self.shelf, self.looks, self.store, self.house = shelf, looks, store, house
        self.tell, self.alert, self.note, self.clock = tell, alert, note, clock
        self.lock = threading.RLock()
        self.known = {}         # picture file: its edges
        self.last = None        # (when, place, frame) of what I said last
        self.rained = 0.0, None # when I last asked about rain, and when I last said something about it
        self.rain, self.pause = rain_soon, lambda: time.sleep(2)

    # -- the places --------------------------------------------------------------------------------------------------------------------

    def rows(self):
        return list(reversed(self.shelf.rows()))

    def called(self, name=""):
        """The place that is meant, or None. Without a name: the one that was talked about, or the only one."""
        rows = self.rows()
        if name:
            exact = [r for r in rows if text.same_exact(r["name"], name)]
            close = exact or [r for r in rows if text.match_strength(name, r["name"]) == text.STRONG]
            return close[0] if len(close) == 1 or exact else None
        if self.last and self.clock() - self.last[0] < CORRECT:
            return next((r for r in rows if r["id"] == self.last[1]), None)
        return rows[0] if len(rows) == 1 else None

    def add(self, name, camera, box, watch=False):
        with self.lock:
            if any(text.same_exact(r["name"], name) for r in self.rows()):
                raise CheddarError(f"I already know a place called {name}. Remove it first.")
            if len(self.rows()) >= PLACES:
                raise CheddarError(f"I can watch {PLACES} places at most. Remove one first.")
            number = self.shelf.add({"name": name, "camera": camera, "box": [round(float(v), 4) for v in box], "watch": watch, "clock": WHEN, "said": ""})
            self.last = self.clock(), number, None
            return number

    def remove(self, number):
        with self.lock:
            for r in self.looks.rows():
                if r["place"] == number:
                    self.looks.remove(r["id"])
            return self.shelf.remove(number)

    def shown(self, number):
        """(pictures of it closed, open)"""
        rows = [r for r in self.looks.rows() if r["place"] == number]
        return [r for r in rows if not r["open"]], [r for r in rows if r["open"]]

    def _view(self, place):
        """(watcher, picture) or (None, None)"""
        w = self.house.camera(place["camera"]) if self.house and not self.store.ghost else None
        frame = w.current() if w else None
        return (w, frame) if frame is not None else (None, None)

    def teach(self, place, opened, frame=None):
        """This is how it looks open, or closed. Faces are hidden in what is kept. Returns what to say."""
        if self.store.ghost:
            raise GhostModeError
        if frame is None:
            w, frame = self._view(place)
            if frame is None:
                raise CheddarError(f"The camera for the {place['name']} isn't working.")
            if float(cut(frame, place["box"]).mean()) < TOO_DARK:
                raise CheddarError("It's too dark, I can't see it.")
            if self._hidden(w, place):
                raise CheddarError("Somebody is in front of it. Step aside and say it again.")
        with self.lock:
            same = self.shown(place["id"])[bool(opened)]
            for old in same[MOST - 1:]:
                self.looks.remove(old["id"])
            self.looks.add({"place": place["id"], "open": bool(opened)}, encode_jpeg(cut(without_faces(self.house, frame), place["box"]), 90))
            closed, shown = self.shown(place["id"])
            self.last = self.clock(), place["id"], None
        if not closed or not shown:
            return f"Okay. Now show me how it looks {'closed' if shown else 'open'}."
        return "Okay." if min(len(closed), len(shown)) >= ENOUGH else "Okay. Show me again when the light is different."

    @staticmethod
    def _hidden(w, place):
        with w.lock:
            return any(overlap(place["box"], p) > 0.12 for p in w.people)

    # -- open or closed ----------------------------------------------------------------------------------------------------------------

    def look(self, place):
        closed, opened = self.shown(place["id"])
        if not closed or not opened:
            return Answer("teach")
        w, frame = self._view(place)
        if frame is None:
            return Answer("camera")
        part = cut(frame, place["box"])
        if float(part.mean()) < TOO_DARK:
            return Answer("dark", frame)
        if self._hidden(w, place):
            return Answer("hidden", frame)
        closed, opened = [self._edges(r) for r in closed], [self._edges(r) for r in opened]
        closed, opened = [e for e in closed if e is not None], [e for e in opened if e is not None]
        return Answer(closed and opened and compare(edges(part), closed, opened) or "unsure", frame)

    def _edges(self, row):
        if row["picture"] not in self.known:
            path = self.store.snapshot_path(row["picture"])
            frame = decode_jpeg(path.read_bytes()) if path else None
            if frame is None:
                return None
            self.known[row["picture"]] = edges(frame)
        return self.known[row["picture"]]

    def answer(self, place, asked=None):
        """What to say when somebody asks whether it is open. `asked`: "open" or "closed"."""
        found = self.look(place)
        the = text.the(place["name"])
        if found.sure:
            self.last = self.clock(), place["id"], found.frame
            yes = "" if asked is None else "Yes, " if asked == found.state else "No, "
            return f"{yes}{the if yes else text.capitalize(the)} is {found.state}."
        closed, opened = self.shown(place["id"])
        self.last = self.clock(), place["id"], found.frame if found.state == "unsure" else None
        return {"dark": f"It's too dark, I can't see {the}.", "hidden": f"Somebody is in front of {the}.", "camera": f"The camera for {the} isn't working.", "unsure": "I can't tell.",
                "teach": f"Show me first how it looks {'closed' if not closed else 'open'}."}[found.state]

    def corrected(self, opened):
        """ "No, it's closed." Returns what to say, or None if I hadn't said anything about it."""
        if not self.last or self.clock() - self.last[0] > CORRECT or self.last[2] is None:
            return None
        place = next((r for r in self.rows() if r["id"] == self.last[1]), None)
        return place and self.teach(place, opened, self.last[2])

    # -- by itself -----------------------------------------------------------------------------------------------------------------------

    def open_ones(self):
        """The watched places that are open for sure."""
        found = []
        for place in self.rows():
            answer = self.look(place) if place["watch"] else None
            if answer and answer.state == "open":
                self.last = self.clock(), place["id"], answer.frame
                found.append(place)
        return found

    def _surely_open(self):
        """The same, looked at twice: a shadow or a hand that is just passing isn't worth a word that nobody asked for."""
        first = {p["id"] for p in self.open_ones()}
        if first:
            self.pause()
        return [p for p in self.open_ones() if p["id"] in first] if first else []

    @staticmethod
    def words(places, why=""):
        names = text.join(text.the(p["name"]) for p in places)
        return f"{why}{names if why else text.capitalize(names)} {'are' if len(places) > 1 else 'is'} open."

    def leaving(self):
        """'The window is open.', or None. For somebody who is going out or to bed."""
        places = self.open_ones()
        return self.words(places) if places else None

    def tick(self, home=True):
        if self.store.ghost or not any(p["watch"] for p in self.rows()):
            return
        self._at_night()
        self._rain(home)

    def _at_night(self):
        now = datetime.fromtimestamp(self.clock())
        minutes, due = now.hour * 60 + now.minute, []
        for p in self.rows():
            hour, minute = map(int, p["clock"].split(":"))
            late = (minutes - hour * 60 - minute) % 1440
            if p["watch"] and late < 10 and p["said"] != now.date().isoformat():
                due.append(p)
        if not due:
            return
        for p in due:
            self.shelf.change(p["id"], said=now.date().isoformat())
        due_ids = {p["id"] for p in due}
        found = [p for p in self._surely_open() if p["id"] in due_ids]
        if found:
            if not self.tell(self.words(found), True):
                self.note(self.words(found))
        for p in due:
            state = self.look(p).state
            if state not in ("open", "closed", "teach"):
                self.note({"dark": f"I couldn't look at {text.the(p['name'])}, it's too dark."}.get(state, f"I couldn't tell whether {text.the(p['name'])} is open."))

    def _rain(self, home):
        now, city = self.clock(), self.store.get_state("city", {})
        asked, said = self.rained
        if not city or now - asked < RAIN_EVERY or said and now - said < RAIN_AGAIN:
            return
        self.rained = now, said
        places = self._surely_open()
        if places and self.rain(city["at"]):
            words = self.words(places, "It's going to rain soon, and ")
            if not home:        # to the phone, at any hour: the window is open and nobody is there to shut it
                self.alert(words)
                self.rained = now, now
            elif self.tell(words):
                self.rained = now, now
