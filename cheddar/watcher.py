"""The eyes: looks at the camera, decides when to think hard, and records what changed.

Running the detector flat out would keep a laptop's fan on all day to watch a
still room. Instead: a glance whenever something moves, one careful look once it
settles, and a careful look every minute regardless.
"""

import threading
import time

import cv2
import numpy as np

from . import text
from .camera import encode_jpeg, looks_broken
from .detect import FURNITURE, crop, iou
from .store import GhostModeError
from .world import APPEAR_SCORE, KEEP_SCORE, SAME_THING, Presence, World, describe_place, recognise, recognise_all

GLANCE_EVERY = 0.7       # while things are moving
SETTLE = 1.5             # stillness needed before a careful look
IDLE_GLANCE = 5.0        # while nothing moves
IDLE_CAREFUL = 60.0
BUSY_CAREFUL = 20.0      # even if it never settles (a fan, a TV)
MOTION = 0.004           # fraction of the picture that must change
NEWS_WINDOW = 30.0       # how long after movement a new sighting still counts as something happening
PERSON_SCORE = 0.55
FAINT = 0.05             # how unsure a box may be and still be compared with taught objects
TOO_DARK = 18            # average brightness out of 255


class MotionGate:
    """Cheap check for whether the picture changed."""

    def __init__(self):
        self.reference = None

    def changed(self, frame):
        small = cv2.GaussianBlur(cv2.cvtColor(cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA),
                                              cv2.COLOR_BGR2GRAY), (5, 5), 0).astype(np.int16)
        previous, self.reference = self.reference, small
        if previous is None:
            return True
        # Remove overall brightness drift, e.g. the camera adjusting its exposure.
        diff = small - previous
        diff = np.abs(diff - np.median(diff))
        return float((diff > 14).mean()) > MOTION


class Watcher:
    def __init__(self, store, camera, detector, embedder, room="bedroom", announce=lambda message: None):
        self.store, self.camera = store, camera
        self.detector, self.embedder = detector, embedder
        self.room, self.announce = room, announce
        self.world, self.presence, self.gate = World(), Presence(), MotionGate()
        self.lock = threading.RLock()        # guards world
        self.model_lock = threading.Lock()   # one inference at a time
        self.people = []
        self.dark = self.broken = False
        self.last_look = 0.0
        self.problem = None
        self.still = False   # nothing has moved lately, so anything "new" was there all along
        self._taught = store.taught()
        self._stop = threading.Event()
        self._thread = None
        store.nothing_visible()

    # -- lifecycle ----------------------------------------------------------------

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self.camera.start()
        self._thread = threading.Thread(target=self._run, name="watcher", daemon=True)
        self._thread.start()

    def stop(self):
        """Stop looking and release the camera. What was in view is no longer claimed to be."""
        self._stop.set()
        self.camera.stop()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=15)
        self._thread = None
        with self.lock:
            self.world, self.presence, self.gate, self.people = World(), Presence(), MotionGate(), []
            self.last_look = 0.0
        self.store.nothing_visible()

    @property
    def running(self):
        return bool(self._thread and self._thread.is_alive())

    def _run(self):
        sequence = 0
        glance = careful = still_since = 0.0
        started, last_motion = time.time(), 0.0
        while not self._stop.is_set():
            frame, new = self.camera.wait(sequence, 1.0)
            if frame is None or new == sequence:
                continue
            sequence = new
            now = time.time()
            self.broken = looks_broken(frame)
            if self.broken:
                self._stop.wait(0.2)
                continue
            if self.gate.changed(frame):
                still_since = 0.0
                if now - started > 5:  # cameras adjust their brightness when they wake up
                    last_motion = now
            elif not still_since:
                still_since = now
            moving = not still_since
            self.still = now - last_motion > NEWS_WINDOW
            settled = still_since and now - still_since >= SETTLE
            with self.lock:
                unsettled = self.world.unsettled
            since = now - careful
            try:
                if (since >= IDLE_CAREFUL or (settled and careful < still_since)
                        or (settled and unsettled and since >= 2.0) or since >= BUSY_CAREFUL and moving):
                    self.look(frame, careful=True)
                    careful = glance = time.time()
                elif now - glance >= (GLANCE_EVERY if moving or self.presence._first and not self.presence.here
                                      else IDLE_GLANCE):
                    self.look(frame, careful=False)
                    glance = time.time()
                self.problem = None
            except GhostModeError:
                return
            except Exception as error:  # keep watching: one bad frame must not blind Cheddar for the day
                self.problem = f"{type(error).__name__}: {error}"
                self._stop.wait(2.0)
            self._stop.wait(0.1)

    # -- one look -------------------------------------------------------------------

    def look(self, frame, careful, now=None):
        """Detect, update the world and write down what changed."""
        now = now or time.time()
        self.dark = float(frame.mean()) < TOO_DARK
        with self.model_lock:
            if careful:
                detections = self.detector.careful(frame, minimum=FAINT if self._taught else KEEP_SCORE)
            else:
                detections = self.detector.quick(frame)
        if careful and self._taught:
            self._spot_taught(frame, detections)
        embed = lambda boxes: self._embed([crop(frame, b) for b in boxes])
        with self.lock:
            if self._stop.is_set() and self._thread:
                return []
            self.people = [d.box for d in detections if d.name == "person" and d.score >= PERSON_SCORE]
            # In the dark, not seeing something means nothing.
            events = self.world.update(detections, now, careful and not self.dark, embed)
            # Furniture first, so that things can be described as being on it.
            for event in sorted(events, key=lambda e: e.track.label not in FURNITURE):
                self._record(event, frame, now)
            if careful:
                self._refresh_places()
            self.store.touch([t.object_id for t in self.world.confirmed() if t.last == now], now)
            self.last_look = now
        if not self.dark:
            self._presence(bool(self.people), now)
        return events

    def _spot_taught(self, frame, detections):
        """The detector is unsure about things it has no word for, like a passport.
        If an unsure box looks just like something the user taught, believe it."""
        faint = sorted((d for d in detections if d.name != "person" and d.score < APPEAR_SCORE), key=lambda d: -d.score)
        faint = faint[:16]
        if not faint:
            return
        with self.lock:
            tracked = {t.taught: t for t in self.world.confirmed() if t.taught}
        names = recognise_all(self._embed([crop(frame, d.box) for d in faint]), self._taught)
        for d, name in zip(faint, names):
            # Already being watched somewhere else, so this can only be a lookalike.
            if name and (name not in tracked or tracked[name].misses or iou(tracked[name].box, d.box) > 0.3):
                d.taught, d.score = name, max(d.score, 0.5)

    def _embed(self, crops):
        with self.model_lock:
            return self.embedder(crops)

    def _place(self, track):
        return describe_place(track.name, track.box, self.world.surroundings(exclude=track))

    def _refresh_places(self):
        """Keep descriptions current when it is the surroundings that changed."""
        for track in self.world.confirmed():
            place = self._place(track)
            if place != track.place and not track.misses:
                track.place = place
                self.store.set_place(track.object_id, place)

    def _record(self, event, frame, now):
        track = event.track
        if event.kind == "gone":
            self.store.mark_gone(track.object_id)
            if track.label not in FURNITURE:
                self.store.log(track.object_id, track.name, "gone", track.place, now)
            return
        if event.kind == "appeared":
            # Look again now that the box has settled; the first sighting is often a blur.
            track.embedding = self._embed([crop(frame, track.box)])[0]
            self._name(track)
            track.object_id = self._seen_before(track)
        track.place = self._place(track)
        known = self.store.object(track.object_id) if track.object_id else None
        snapshot = self.store.save_snapshot(self.picture(frame, track.box, track.name))
        track.object_id = self.store.save_sighting(
            track.object_id, track.name, track.label, track.place, track.box, snapshot, track.embedding, now)
        if track.label in FURNITURE:
            return
        # Coming back to the same spot after a restart or a ghost-mode break is not news.
        if event.kind == "appeared" and known is not None and known["place"] == track.place:
            return
        if event.kind == "appeared" and self.still:
            return
        moved = event.kind == "moved" or known is not None and known["source"] == "seen"
        self.store.log(track.object_id, track.name, "moved" if moved else "appeared", track.place, now)

    def _name(self, track):
        """Give a track its taught name, if it resembles the thing better than any other track does."""
        name, likeness = recognise(track.embedding, self._taught)
        for other in self.world.confirmed():
            if name and other is not track and other.taught == name and not other.misses:
                if other.likeness >= likeness:
                    name, likeness = "", 0.0
                else:
                    other.taught, other.likeness = "", 0.0
                    self.store.rename_object(other.object_id, other.label)
        track.taught, track.likeness = name, likeness

    def _seen_before(self, track):
        """The stored object this most likely is, if it is one we already know."""
        in_use = {t.object_id for t in self.world.confirmed()}
        best, best_score = None, 0.0
        for row in self.store.objects(visible=False):
            if row["id"] in in_use:
                continue
            vector = self.store.embedding(row)
            if track.taught and text.same_exact(row["name"], track.taught):
                return row["id"]
            if row["source"] == "told" and text.same_exact(row["name"], track.name):
                return row["id"]  # "remember my keys" and now here they are
            if vector is None or row["name"] != row["label"] and row["name"] in self._taught:
                continue
            if track.taught and recognise(vector, self._taught)[0] != track.taught:
                continue  # taught since it was last seen: only a record that looks like it too will do
            if row["label"] == track.label:
                score = float(np.dot(vector, track.embedding))
                if score > max(best_score, SAME_THING):
                    best, best_score = row["id"], score
        return best

    def _presence(self, person, now):
        change = self.presence.update(person, now)
        if not change:
            return
        self.store.log_presence(change, now)
        if change == "left":
            left = [r["name"] for r in self.store.objects(visible=True) if r["important"]]
            if left:
                names = text.join(left)
                verb = "are" if len(left) > 1 or text.is_plural(left[0]) else "is"
                self.announce(f"Heads up - your {names} {verb} still in the {self.room}.")

    # -- things other parts ask for ------------------------------------------------------

    def current(self):
        """The newest usable frame, or None."""
        frame, _ = self.camera.latest()
        return None if frame is None or looks_broken(frame) else frame

    def camera_status(self):
        """"working", or what is wrong in words."""
        status = self.camera.status()
        if status == "working" and self.broken:
            return "sending only a green or black picture. Check the lens cover, or run cheddar camtest"
        return status

    def careful_look(self):
        """Look right now, for a question that was just asked. [(name, score, box)], best first."""
        frame = self.current()
        if frame is None:
            return None, []
        with self.model_lock:
            found = self.detector.careful(frame, minimum=FAINT)
        found = [d for d in found if d.name != "person"]
        if self._taught and found:
            likely = found[:24]
            for d, name in zip(likely, recognise_all(self._embed([crop(frame, d.box) for d in likely]), self._taught)):
                if name:
                    d.taught, d.name, d.score = name, name, max(d.score, 0.5)
        return frame, found

    def teach(self, name, box=None):
        """Learn an object from the current picture. Returns (jpeg, examples so far) or None."""
        frame = self.current()
        if frame is None:
            return None
        box = box or self.guess_object(frame)
        if box is None:
            return None
        self.store.teach(name, self._embed([crop(frame, box)])[0])
        self._taught = self.store.taught()
        with self.lock:
            for track in self.world.confirmed():  # rename it at once if it is already being tracked
                if iou(track.box, box) > 0.3:
                    track.embedding = self._embed([crop(frame, track.box)])[0]
                    self._name(track)
                    self.store.rename_object(track.object_id, track.name)
        return self.picture(frame, box, name), len(self._taught[name])

    def guess_object(self, frame):
        """The thing being shown to the camera: big, central, and not furniture or a person."""
        with self.model_lock:
            found = self.detector.quick(frame, minimum=0.1)
        best, best_score = None, 0.0
        for d in found:
            if d.name == "person" or d.name in FURNITURE:
                continue
            x, y = (d.box[0] + d.box[2]) / 2, (d.box[1] + d.box[3]) / 2
            central = 1 - min(1.0, ((x - 0.5) ** 2 + (y - 0.5) ** 2) ** 0.5 / 0.7)
            size = ((d.box[2] - d.box[0]) * (d.box[3] - d.box[1])) ** 0.5
            score = central * size * (0.3 + d.score)
            if score > best_score:
                best, best_score = d.box, score
        return best

    def forget_taught(self, name):
        count = self.store.forget_taught(name)
        self._taught = self.store.taught()
        with self.lock:
            for track in self.world.tracks:
                if track.taught == name:
                    track.taught = ""
                    if track.confirmed:
                        self.store.rename_object(track.object_id, track.label)
        return count

    # Both hold the lock throughout, so that a look in progress cannot write back what was just deleted.

    def forget_everything(self):
        with self.lock:
            self.store.forget_everything()
            self.world = World()
            self._taught = {}

    def forget_object(self, object_id):
        with self.lock:
            self.store.remove_object(object_id)
            self.world.tracks = [t for t in self.world.tracks if t.object_id != object_id]

    def boxes(self):
        with self.lock:
            return ([(t.name, t.score, t.box, bool(t.taught)) for t in self.world.confirmed()]
                    + [("person", 1.0, box, False) for box in self.people])

    @staticmethod
    def picture(frame, box, name):
        """The whole scene with one thing marked, as a JPEG."""
        width = frame.shape[1]
        scale = min(1.0, 1280 / width)
        image = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else frame.copy()
        draw_box(image, box, name, (60, 190, 255))
        return encode_jpeg(image)


def draw_box(image, box, label, colour):
    height, width = image.shape[:2]
    x1, y1, x2, y2 = int(box[0] * width), int(box[1] * height), int(box[2] * width), int(box[3] * height)
    cv2.rectangle(image, (x1, y1), (x2, y2), colour, 2)
    label = label.encode("ascii", "replace").decode()  # OpenCV's font has no other letters
    scale = max(0.45, width / 1800)
    (w, h), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)
    y = y1 - 5 if y1 > h + 10 else y1 + h + 6
    cv2.rectangle(image, (x1, y - h - 4), (x1 + w + 6, y + 5), colour, -1)
    cv2.putText(image, label, (x1 + 3, y), cv2.FONT_HERSHEY_SIMPLEX, scale, (20, 20, 20), 1, cv2.LINE_AA)
