"""The eyes: looks at the camera, decides when to think hard, and records what changed.

Running the detector flat out would keep a laptop's fan on all day to watch a
still room. Instead: a glance whenever something moves, one careful look once it
settles, and a careful look every minute regardless.
"""

import threading
import time
from contextlib import contextmanager

import cv2
import numpy as np

from . import text
from .camera import encode_jpeg, looks_broken
from .detect import FURNITURE, WORN_ONCE, confusable, crop, iou, overlap
from .faces import UNKNOWN, Sightings, blur, who
from .store import NO_IDEA, GhostModeError, box_of, in_view
from .visits import Visits
from .world import APPEAR_SCORE, KEEP_SCORE, Match, Presence, Taught, World, describe_place, within_reach

GLANCE_EVERY = 0.7       # while things are moving
SETTLE = 1.5             # stillness needed before a careful look
IDLE_GLANCE = 5.0        # while nothing moves
IDLE_CAREFUL = 60.0
RESTFUL = 4.0            # while a game needs the graphics card, everything takes this many times as long
BUSY_CAREFUL = 20.0      # even if it never settles (a fan, a TV)
MOTION = 0.004           # fraction of the picture that must change
NEWS_WINDOW = 30.0       # how long after movement a new sighting still counts as something happening
PERSON_SCORE = 0.55
FAINT = 0.05             # how unsure a box may be and still be compared with taught objects
TOO_DARK = 18            # average brightness out of 255
SAME_SORT = 0.60         # enough for a necklace that turns up to be the necklace that went missing
# Measured on 14 household objects from several sides: 19 out of 20 views of one thing are more alike than this.
SAME_ANGLE = 0.68        # enough for a cup in one camera to be the cup another camera in the room sees
SAME_TAUGHT = 0.75       # ...if that would also give it a name of its own, such as "Maria's cup"
SAME_ODD = 0.82          # ...if the detector has another word for it in the other picture
RECHECK = 60.0           # how often things without a taught name are compared with what was taught
FACES_EVERY = 1.0        # seconds
TAKEN_WITHIN = 10.0      # someone this close before a thing vanished probably took it
PEOPLE_FOR = 8.0         # seconds that what one camera saw of the people in a room counts for the others
ON_SOMEONE = WORN_ONCE | {"bracelet", "ring", "earphones", "gloves", "shoes"}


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


class Turns:
    """A lock for the models: one inference at a time, however many rooms.

    Watching can wait. A person who asked something goes before all of it, or on a
    slow computer with several cameras they might wait for one look after another.
    """

    def __init__(self):
        self.free = threading.Condition()
        self.busy, self.asked = False, 0
        self.patient = threading.local()    # .yes is set in threads that only watch

    def __enter__(self):
        patient = getattr(self.patient, "yes", False)
        with self.free:
            self.asked += not patient
            try:
                self.free.wait_for(lambda: not self.busy and not (patient and self.asked))
                self.busy = True
            finally:
                self.asked -= not patient

    def __exit__(self, *_):
        with self.free:
            self.busy = False
            self.free.notify_all()


    @contextmanager
    def hurry(self):
        """While a thread that only watches holds a room's lock: people wait for that lock, so it goes first as well."""
        before, self.patient.yes = getattr(self.patient, "yes", False), False
        try:
            yield
        finally:
            self.patient.yes = before

    def give_way(self):
        """In the middle of watching: if a person is waiting, let them go first."""
        if self.asked and getattr(self.patient, "yes", False):
            self.__exit__()
            self.__enter__()


class Room:
    """What the cameras in one room have in common. The user says which cameras are in the same room."""

    def __init__(self, store, name):
        self.store, self.name = store, name
        self.lock = threading.RLock()       # guards the worlds of all its cameras
        self.cameras = []
        self.presence, self.visits = Presence(), Visits(store, name)
        self.arrived_at = 0.0
        self.recognised_at = {}             # name: when their face was last recognised here
        self.owner = {}                     # object id: the camera whose description of its place is used
        self.places = {}                    # object id: that description
        self.apart = {frozenset(p) for p in store.get_state("apart", [])}  # ids of things that only look like one
        store.nothing_visible(name)

    @property
    def lit(self):
        """Cameras that can tell something about the people here right now."""
        return [w for w in self.cameras if not w.dark and w.current() is not None]

    @property
    def people(self):
        """How many people are here: at least as many as the camera with the best view sees."""
        return max((len(w.people) for w in self.lit), default=0)

    @property
    def names(self):
        """People whose faces are known and who are most likely here, even with their back turned."""
        return self.visits.names if self.lit else []

    @property
    def recognised(self):
        """Those of them who can be told by their face right now."""
        return sorted({name for w in self.lit for _, name in w.identities if name} & set(self.names))

    @property
    def stranger(self):
        """Is somebody here whose face was seen well and is not known?"""
        return self.visits.stranger and bool(self.lit)

    def holders(self, object_id, but=None):
        """[(camera, track)] of the cameras that have a thing in view, or are waiting for it to show again."""
        return [(w, t) for w in self.cameras if w is not but and not w.dark and w.current() is not None
                for t in w.world.confirmed() if t.object_id == object_id]

    def together(self, now):
        """(names, count): the people here, put together from what each camera saw last. Somebody whose face one
        camera knows and another can't make out is one person."""
        views = [w.faces_seen for w in self.lit if now - w.faces_seen[2] <= PEOPLE_FOR]
        known = list(dict.fromkeys(n for names, _, _ in views for n in names if n))
        count = max([len(known), *(count for _, count, _ in views)], default=0)
        unknown = max((names.count("") for names, _, _ in views), default=0)
        return known + [""] * min(unknown, count - len(known)), count


class Watcher:
    """Watches through one camera."""

    def __init__(self, store, camera, detector, embedder, room="bedroom", announce=lambda message: None,
                 taught=None, model_lock=None, faces=None, name=None, alert=lambda kind, message: None, words=None):
        self.store, self.camera = store, camera
        self.detector, self.embedder, self.words = detector, embedder, words
        self.name, self.announce, self.alert = name or room, announce, alert
        self.world, self.gate = World(), MotionGate()
        self.model_lock = model_lock or Turns()
        self.people = []
        self.dark = self.broken = False
        self.last_look = 0.0
        self.problem = None
        self.still = False   # nothing has moved lately, so anything "new" was there all along
        self.taught = Taught.load(store) if taught is None else taught
        self.faces = faces                  # finds faces, or None
        self.known_faces = store.faces()    # only of people who agreed
        self.sightings = Sightings()
        self.identities = []                # [(box, name)] for the people in view, "" if not known
        self.faces_seen = [], 0, 0.0        # who, how many, when
        self._faces_at = self._turned_at = 0.0
        self._stop = threading.Event()
        self._thread = None
        self.shared = None
        self.join(Room(store, room))

    def join(self, shared):
        """Be one of the cameras of this Room. Not while running."""
        if self.shared:
            self.shared.cameras = [w for w in self.shared.cameras if w is not self]
        self.shared = shared
        shared.cameras = [*shared.cameras, self]

    slower = staticmethod(lambda: 1.0)      # set by the program: more than 1 while a game is running

    looked = staticmethod(lambda watcher, now, careful, people: None)      # set by the program: told after every look
    guarded = staticmethod(lambda watcher, now: None)   # set by the program: told when the guard sees somebody come in

    room = property(lambda self: self.shared.name)
    lock = property(lambda self: self.shared.lock)
    presence = property(lambda self: self.shared.presence)
    visits = property(lambda self: self.shared.visits)
    names = property(lambda self: self.shared.names)
    recognised = property(lambda self: self.shared.recognised)
    stranger = property(lambda self: self.shared.stranger)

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
            left, self.world, self.gate, self.people = self.world.confirmed(), World(), MotionGate(), []
            self.last_look, self.identities, self.faces_seen = 0.0, [], ([], 0, 0.0)
            others = [w for w in self.shared.cameras if w is not self and w.running]
            if others:
                gone = [t.object_id for t in left if not self.shared.holders(t.object_id)]
                self.store.not_visible(gone)
                return
            self.shared.presence = Presence()
            self.shared.visits.close()
            self.shared.owner.clear()
            self.store.nothing_visible(self.room)

    @property
    def running(self):
        return bool(self._thread and self._thread.is_alive())

    def _run(self):
        self.model_lock.patient.yes = True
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
            since = (now - careful) / self.slower()
            try:
                if (since >= IDLE_CAREFUL or (settled and careful < still_since)
                        or (settled and unsettled and since >= 2.0) or since >= BUSY_CAREFUL and moving):
                    self.look(frame, careful=True)
                    careful = glance = time.time()
                elif (now - glance) / self.slower() >= (GLANCE_EVERY if moving or self.presence._first and not self.presence.here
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
                detections = self.detector.careful(frame, minimum=FAINT if self.taught else KEEP_SCORE, between=self.model_lock.give_way)
            else:
                detections = self.detector.quick(frame)
        if careful and self.taught:
            self._spot_taught(frame, detections)
        embed = lambda boxes: self._embed([crop(frame, b) for b in boxes])
        with self.lock, self.model_lock.hurry():
            if self._stop.is_set() and self._thread:
                return []
            world = self.world
            self.people = [d.box for d in detections if d.name == "person" and d.score >= PERSON_SCORE]
            # In the dark, not seeing something means nothing.
            events = self.world.update(detections, now, careful and not self.dark, embed)
            if self.world.turned:
                self._turned_at = now
            known_faces = self.known_faces
        # The slow part, while others can use the room. The boxes have settled now; the first sighting is often a blur.
        fresh = [e.track for e in events if e.kind != "gone"]
        vectors = self._embed([crop(frame, t.box) for t in fresh]) if fresh else ()
        picture = self.picture(frame) if fresh else None
        with self.lock, self.model_lock.hurry():
            if self._stop.is_set() and self._thread or self.world is not world:
                return []
            if self.known_faces is not known_faces and fresh:
                picture = self.picture(frame)  # somebody asked to be forgotten meanwhile
            for track, vector in zip(fresh, vectors):
                track.embedding = vector
            # Furniture first, so that things can be described as being on it.
            for event in sorted(events, key=lambda e: e.track.label not in FURNITURE):
                if event.kind == "gone" or event.track in world.tracks:
                    self._record(event, picture, now)
            if careful:
                if self.taught:
                    self._recheck(frame, now)
                self._refresh_places()
            self.store.touch([t.object_id for t in self.world.confirmed() if t.last == now], now)
            self.last_look = now
        if not self.dark:
            self._recognise_people(frame, now)
            self._presence(bool(self.people) or self.shared.people > 0, now)
        self.looked(self, now, careful, list(self.people))
        return events

    # -- people ----------------------------------------------------------------------

    def _recognise_people(self, frame, now):
        if not self.faces or not self.known_faces:
            return
        people = list(self.people)
        if people and now - self._faces_at < FACES_EVERY:
            return
        self._faces_at = now
        with self.model_lock:
            faces = self.faces(frame, people) if people else []
        found = self.sightings.update(faces, people, self.known_faces, now)
        with self.lock:
            if self._stop.is_set() and self._thread:
                return
            self.identities = [(box, name if name in self.known_faces else "") for box, name in zip(people, found)]
            self.shared.recognised_at.update({name: now for _, name in self.identities if name})
            # Somebody may have asked to be forgotten while this look was going on.
            certain = ["" if name == UNKNOWN else name for name in found if name == UNKNOWN or name in self.known_faces]
            self.faces_seen = certain, len(people), now
            arrived = self.visits.update(*self.shared.together(now), now)
            for track in self.world.confirmed():
                if track.reached == self.last_look:
                    near = [name for box, name in self.identities if within_reach(track.box, box)]
                    track.near = near[0] if len(near) == 1 else ""
        if "" in arrived:
            self._guard("Someone I don't know just came into the {room}.", now)
        elif self.shared.arrived_at and now - self.shared.arrived_at > 15:
            if not self.visits.open:
                self._guard("Someone came into the {room}, and I can't see who it is.", now)
            self.shared.arrived_at = 0.0

    def _guard(self, message, now):
        self.shared.arrived_at = 0.0
        if self.store.get_state("guard", False):
            message = message.format(room=self.room)
            self.announce("Heads up. " + message)
            self.alert("guard", message)
            self.guarded(self, now)

    def _spot_taught(self, frame, detections):
        """The detector is unsure about things it has no word for, like a passport.
        If an unsure box looks just like something the user taught, believe it."""
        faint = sorted((d for d in detections if d.name != "person" and d.score < APPEAR_SCORE), key=lambda d: -d.score)
        faint = faint[:16]
        if not faint:
            return
        with self.lock:
            tracked = {t.taught: t for t in self.world.confirmed() if t.taught}
        for d, match in zip(faint, self.taught.recognise_all(self._embed([crop(frame, d.box) for d in faint]))):
            name = match.name
            # Already being watched somewhere else, so this can only be a lookalike.
            if match.one and (name not in tracked or tracked[name].misses or iou(tracked[name].box, d.box) > 0.3):
                d.taught, d.score = name, max(d.score, 0.5)

    def _embed(self, crops):
        parts = []
        for start in range(0, len(crops), 8):  # not all at once: somebody may be waiting for their turn
            with self.model_lock:
                parts.append(self.embedder(crops[start:start + 8]))
        return np.concatenate(parts)

    def _place(self, track):
        if track.carried and track.label in ON_SOMEONE:
            wearer = max(self.identities, key=lambda i: overlap(track.box, i[0]), default=None)
            known = wearer and wearer[1] and overlap(track.box, wearer[0]) > 0.7
            return f"on {text.capitalize(wearer[1])}" if known else "on someone in the room"
        return self.describe(track.name, track.box, self.world.surroundings(exclude=track))

    def describe(self, name, box, around):
        """Where in the room something is. With several cameras, "the picture" could be any of theirs."""
        place = describe_place(name, box, around)
        return place.replace("the picture", f"the picture from {self.name}") if len(self.shared.cameras) > 1 else place

    def _refresh_places(self):
        """Keep descriptions current when it is the surroundings that changed."""
        for track in self.world.confirmed():
            if track.misses:
                continue
            place = self._place(track)
            track.place = place
            if self._speaks_for(track) and place != self.shared.places.get(track.object_id):
                self.shared.places[track.object_id] = place
                self.store.set_place(track.object_id, place)

    # -- one thing, several cameras --------------------------------------------------------------

    def _speaks_for(self, track):
        """Several cameras describe the same spot differently, so one of them does the talking for each thing:
        the first that saw it, until it loses sight of it or another one can put it better."""
        owner = self.shared.owner.get(track.object_id)
        if owner is not self:
            theirs = [t for w, t in self.shared.holders(track.object_id, but=self) if w is owner and not t.misses]
            if theirs and ("the picture" in track.place or "the picture" not in theirs[0].place):
                return False
            self.shared.owner[track.object_id] = self
        return True

    def _tell_others(self, track):
        """What one camera finds out about the name of a thing holds for the others that see it."""
        for _, other in self.shared.holders(track.object_id, but=self):
            if other.taught != track.taught and (track.taught and track.likeness >= other.likeness or not other.taught):
                other.taught, other.likeness, other.one = track.taught, track.likeness, track.one

    def _part(self, track, name):
        """What this camera sees was taken for something else. From here on it is a thing by itself."""
        if self.shared.holders(track.object_id, but=self):
            track.object_id = self.store.save_sighting(None, name, track.label, track.place, track.box, None, track.embedding,
                                                       track.last, self.room)
        else:
            track.object_id = self.store.split_object(track.object_id, track.first, name)
        return track.object_id

    def _seen_by_another(self, track):
        """The thing another camera in this room has in view and this one now sees as well, or None."""
        mine = {t.object_id for t in self.world.confirmed()}
        best = None
        for other in (w for w in self.shared.cameras if w is not self and not w.dark and w.current() is not None):
            for t in other.world.confirmed():
                if t.object_id in mine or t.misses or t.embedding is None or track.taught and t.taught and t.taught != track.taught:
                    continue
                if any(frozenset((t.object_id, i)) in self.shared.apart for i in mine):
                    continue
                likeness = float(np.dot(t.embedding, track.embedding))
                same = track.taught and t.taught == track.taught
                if not same:
                    if not confusable(t.label, track.label) or (t.label in FURNITURE) != (track.label in FURNITURE):
                        continue
                    needed = SAME_ANGLE if t.label == track.label else SAME_ODD
                    if likeness < (max(needed, SAME_TAUGHT) if t.taught or track.taught else needed):
                        continue
                rank = bool(same), likeness
                if best is None or rank > best[0]:
                    best = rank, t
        return best and best[1]

    def _record(self, event, picture, now):
        track = event.track
        if event.kind == "gone":
            row = self.store.object(track.object_id) if track.object_id else None
            if row is None or row["room"] != self.room or any(t.object_id == row["id"] for t in self.world.confirmed()):
                return  # it isn't gone, it has been found somewhere else
            if self.shared.holders(row["id"], but=self):
                return  # another camera still has it
            self.store.mark_gone(track.object_id)
            # What looked like a second one gets another chance: it may be this one.
            self.world.tracks = [t for t in self.world.tracks if t.double != track.name]
            if track.name not in FURNITURE and not self.world.turned:
                taken = track.reached and (track.missing_since or now) - track.reached <= TAKEN_WITHIN
                self.store.log(track.object_id, track.name, "gone", track.place, now, self.room,
                               (track.near or "someone") if taken else "", self.name, box_of(row), track.missing_since or None)
            return
        if event.kind == "appeared":
            self._name(track, now)
            if not track.ignored:
                self._outrank(track)
            twin = None if track.ignored else self._seen_by_another(track)
            if twin:
                track.object_id = twin.object_id
                if twin.taught and not track.taught:
                    track.taught, track.likeness, track.one = twin.taught, twin.likeness, twin.one
                track.place = self._place(track)
                if track.taught != twin.taught:
                    self._settle(track)
                return
            track.object_id = None if track.ignored else self._seen_before(track)
            settings = self.store.known().get(track.name)
            if track.object_id is None and not track.taught and settings and settings["one"] and any(
                    t.name == track.name and not t.misses and t is not track for t in self.world.confirmed()):
                track.ignored, track.double = True, track.name
        else:
            self._reconsider(track, now)
        if track.ignored:
            return
        track.place = self._place(track)
        if event.kind == "moved" and not self._speaks_for(track):
            return
        known = self.store.object(track.object_id) if track.object_id else None
        snapshot = self.store.save_snapshot(picture, track.box, track.name)
        track.object_id = self.store.save_sighting(track.object_id, track.name, track.label, track.place, track.box,
                                                   snapshot, track.embedding, now, self.room)
        self.shared.owner[track.object_id], self.shared.places[track.object_id] = self, track.place
        self._wonder(track)
        if track.name in FURNITURE or self.world.turned:
            return
        # Coming back to the same spot after a restart or a ghost-mode break is not news.
        if event.kind == "appeared" and known is not None and (known["place"], known["room"]) == (track.place, self.room):
            return
        if event.kind == "appeared" and (self.still or now - self._turned_at < NEWS_WINDOW):
            return
        moved = event.kind == "moved" or known is not None and known["source"] == "seen"
        self.store.log(track.object_id, track.name, "moved" if moved else "appeared", track.place, now, self.room, "", self.name,
                       box_of(known) if event.kind == "moved" and known is not None else track.box)

    def _name(self, track, now=0.0):
        """Give a track the name it was taught under. One particular object can only be in one place,
        so if another track has the name already, the one that resembles it more gets it."""
        track.checked = now
        match = self.taught.recognise(track.embedding)
        if match.ignore:
            track.ignored = True
            return
        if match.one:
            for other in self.world.confirmed():
                if other is not track and other.taught == match.name and not other.misses:
                    if other.likeness >= match.likeness:
                        match = Match()
                    else:
                        other.taught, other.likeness = "", 0.0
                        if other.object_id:  # what is on record from before it came belongs to the real one
                            self._part(other, other.label)
                    break
        if match.one and any(r["name"] == match.name and r["room"] != self.room and in_view(r) for r in self.store.objects()):
            match = Match()  # it is in another room right now, so this is a lookalike
        track.taught, track.likeness, track.one = match.name, match.likeness, match.one
        track.doubt = "" if match else self.taught.doubt(track.embedding)
        track.odd = bool(self.words and not match and self.words.doubt(track.label, track.embedding, track.score))

    def _wonder(self, track):
        """Put a thing on the list of what I'm not sure about, if there is something to ask."""
        if track.ignored or track.taught or track.name in FURNITURE or not track.object_id or len(track.votes) == 0:
            return
        if track.doubt and self.taught.one.get(track.doubt) and any(
                t.taught == track.doubt and not t.misses for t in self.world.confirmed()):
            return  # there is only one, and it is in view already
        if track.doubt:
            return self.store.wonder(track.object_id, track.doubt, track.label if track.doubt != track.label else "")
        first, second = sorted([*track.votes.values(), 0.0], reverse=True)[:2]
        if track.looks >= 6 and second >= 0.6 * first:
            other = next(n for n, v in track.votes.items() if v == second and n != track.label)
            return self.store.wonder(track.object_id, track.label, other)
        if track.odd:
            self.store.wonder(track.object_id, track.label, NO_IDEA)

    def doubtful(self, frame, detection):
        """Is there reason to doubt the word that the detector has for this?"""
        return bool(self.words and not detection.taught and self.words.doubt(
            detection.name, self._embed([crop(frame, detection.box)])[0], detection.score))

    def _outrank(self, track):
        """There is only one of these and this is the one that was taught, so anything else that the
        detector gave the same name is a lookalike. What it added to the record goes with it."""
        if not (track.taught and track.one):
            return
        for other in self.world.confirmed():
            if other is not track and other.name == track.name and not other.taught and not other.misses:
                self.store.remove_object(self._part(other, other.label))
                other.object_id, other.ignored, other.double = None, True, track.name

    def _recheck_doubles(self, frame, now):
        """Something was taken for a second one of a thing there is only one of. If it was the real one after all,
        it is noticed afresh."""
        doubles = [t for t in self.world.tracks if t.double and not t.misses and t.last == now and now - t.checked >= RECHECK][:8]
        if not doubles:
            return
        for track, vector in zip(doubles, self._embed([crop(frame, t.box) for t in doubles])):
            track.checked = now
            match = self.taught.recognise(vector)
            if match.one and match.name == track.double and not any(
                    t.taught == match.name and not t.misses and t.likeness >= match.likeness for t in self.world.confirmed()):
                self.world.tracks.remove(track)

    def _recheck(self, frame, now):
        """Compare things that have no taught name yet again: the first look may have been a bad one."""
        self._recheck_doubles(frame, now)
        waiting = [t for t in self.world.confirmed() if not t.taught and not t.misses and t.last == now
                   and now - t.checked >= RECHECK and t.name not in FURNITURE]
        waiting = sorted(waiting, key=lambda t: t.checked)[:8]
        if not waiting:
            return
        for track, vector in zip(waiting, self._embed([crop(frame, t.box) for t in waiting])):
            before, track.embedding = track.embedding, vector
            self._reconsider(track, now)
            if not track.taught:
                track.embedding = before
                self._wonder(track)

    def _reconsider(self, track, now):
        """Look again at what something is called. A name it has already only gives way to a better one."""
        was = track.taught, track.likeness, track.one
        self._name(track, now)
        if track.ignored:
            return self.drop(track)
        vague = "", self.taught.category.get(was[0])  # knowing only the category is no reason to forget which one it is
        if track.taught in vague and was[0] in self.taught and not any(t.taught == was[0] for t in self.world.confirmed()):
            track.taught, track.likeness, track.one = was
        if track.taught != was[0]:
            self._outrank(track)
            self._settle(track)

    def _settle(self, track):
        """A track just got a taught name. If that thing is on record already, it is the same thing."""
        row = track.one and next((r for r in self.store.objects() if r["name"] == track.taught and r["id"] != track.object_id
                                  and not any(t.object_id == r["id"] for t in self.world.confirmed())), None)
        self.store.rename_object(track.object_id, track.name)
        self._tell_others(track)
        if row:
            self.store.merge_objects(row["id"], [track.object_id])
            for w, t in self.shared.holders(track.object_id, but=self):
                if any(o.object_id == row["id"] for o in w.world.confirmed()):
                    w.world.tracks.remove(t)
                else:
                    t.object_id = row["id"]
            track.object_id = row["id"]

    def drop(self, track):
        """Stop reporting something that looks like nothing. It might still be a real thing that
        merely looks like it, so what is on record about it stays."""
        track.ignored = True
        if track.confirmed and track.object_id:
            if not self.shared.holders(track.object_id, but=self):
                self.store.mark_gone(track.object_id)
            track.object_id = None

    def _seen_before(self, track):
        """The stored object this most likely is, if it is one we already know."""
        settings = self.store.known().get(track.name)
        only_one = settings is not None and bool(settings["one"])  # "I only have one necklace"
        if only_one:
            missing = next((t for t in self.world.confirmed() if t.name == track.name and t.misses), None)
            if missing:  # not where it was, and here it is
                self.world.tracks.remove(missing)
                return missing.object_id
        in_use = {t.object_id for t in self.world.confirmed()}
        alike = []
        for row in self.store.objects():
            if row["id"] in in_use or in_view(row) and row["room"] != self.room:
                continue
            if only_one and text.same_exact(row["name"], track.name):
                return row["id"]
            if row["source"] == "told" and text.same_exact(row["name"], track.name):
                return row["id"]  # "remember my keys" and now here they are
            vector = self.store.embedding(row)
            if vector is None or row["room"] != self.room or row["name"] in self.taught and row["name"] != track.name:
                continue
            if track.taught and self.taught.recognise(vector).name != track.taught:
                continue  # taught since it was last seen: only a record that looks like it too will do
            if row["label"] == track.label or row["name"] == track.name:
                alike.append((float(np.dot(vector, track.embedding)), row["id"]))
        if not alike:
            return None
        # Better to follow one necklace through a bad angle than to remember four.
        likeness, object_id = max(alike)
        return object_id if likeness >= SAME_SORT else None

    def _presence(self, person, now):
        change = self.presence.update(person, now)
        if not change:
            return
        self.store.log_presence(change, now, self.room)
        if change == "arrived":
            if self.faces and self.known_faces:
                self.shared.arrived_at = now  # give them a moment to show their face
            else:
                self._guard("Someone just came into the {room}.", now)
        if change == "left":
            left = [r["name"] for r in self.store.objects(visible=True, room=self.room) if r["important"]]
            if left:
                names = text.join(left)
                verb = "are" if len(left) > 1 or text.is_plural(left[0]) else "is"
                self.announce(f"Heads up - your {names} {verb} still in the {self.room}.")
            self.alert("left", self.room)

    # -- things other parts ask for ------------------------------------------------------

    def current(self):
        """The newest usable frame, or None."""
        frame, _ = self.camera.latest()
        return None if frame is None or looks_broken(frame) else frame

    def camera_status(self):
        """"working", or what is wrong in words."""
        status = self.camera.status()
        if status == "working" and self.broken:
            return "sending only a green or black picture. Check the lens cover" + ("" if self.camera.is_browser else ", or run cheddar camtest")
        return status

    def careful_look(self):
        """Look right now, for a question that was just asked. [(name, score, box)], best first."""
        frame = self.current()
        if frame is None:
            return None, []
        with self.model_lock:
            found = self.detector.careful(frame, minimum=FAINT)
        found = [d for d in found if d.name != "person"]
        if self.taught and found:
            likely = found[:24]
            matches = self.taught.recognise_all(self._embed([crop(frame, d.box) for d in likely]))
            for d, match in zip(likely, matches):
                if match:
                    d.taught, d.name, d.score = match.name, match.name, max(d.score, 0.5)
            ignored = {id(d) for d, match in zip(likely, matches) if match.ignore}
            found = [d for d in found if id(d) not in ignored]
        return frame, found

    def look_like(self, frame, box):
        """The numbers that stand for what is in the box."""
        return self._embed([crop(frame, box)])[0]

    def learned(self, taught, frame=None, box=None):
        """New examples have arrived: look at everything in view in a new light.
        `frame` and `box` say where the example came from, if it was in this room just now."""
        with self.lock:
            self.taught = taught
            self.world.tracks = [t for t in self.world.tracks if not t.ignored]  # what was ignored gets another chance
            for track in self.world.confirmed():
                if frame is not None and iou(track.box, box) > 0.3:
                    track.embedding = self.look_like(frame, track.box)
                self._reconsider(track, self.last_look)

    def forget(self, taught):
        """Start again with an empty memory. The caller holds the lock."""
        self.world, self.taught, self.identities, self.faces_seen = World(), taught, [], ([], 0, 0.0)
        self.shared.visits, self.shared.apart = Visits(self.store, self.room), set()
        self.shared.owner.clear()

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
            if size > 0.85:
                continue  # nearly the whole picture is not something being shown
            score = central * size * (0.3 + d.score)
            if score > best_score:
                best, best_score = d.box, score
        return best

    def find_alike(self, frame, vector):
        """(box, likeness) of the thing in a picture that is most like what another camera shows."""
        with self.lock:  # small things that lie around are known already, and what is held up is easy to find
            known = [(t.box, t.embedding) for t in self.world.confirmed()
                     if not t.misses and t.embedding is not None and t.label not in FURNITURE]
        with self.model_lock:
            found = self.detector.quick(frame, minimum=FAINT)
        found = sorted((d.box for d in found if d.name != "person" and d.name not in FURNITURE
                        and not any(iou(d.box, box) > 0.7 for box, _ in known)), key=lambda box: -_area(box))[:12]
        if found:
            known += zip(found, self._embed([crop(frame, box) for box in found]))
        best = max(((float(v @ vector), box) for box, v in known), default=(0.0, None), key=lambda b: b[0])
        return best[1], best[0]

    def boxes(self):
        with self.lock:
            return ([(t.name, t.object_id, t.box, bool(t.taught)) for t in self.world.confirmed()]
                    + [("person", None, box, False) for box in self.people])

    def picture(self, frame, quality=85):
        """The whole scene as a JPEG, to keep. Faces are hidden, except those of people who agreed to be remembered."""
        return encode_jpeg(self.hide_strangers(frame, self.people), quality)

    def hide_strangers(self, frame, people):
        """The picture itself, or a copy if there is a face to hide."""
        if not self.faces:
            return frame
        with self.model_lock:
            strangers = [f.box for f in self.faces(frame, people) if who(f.vector, self.known_faces) == ""]
        if strangers:
            frame = frame.copy()
            for box in strangers:
                blur(frame, box)
        return frame


def _area(box):
    return (box[2] - box[0]) * (box[3] - box[1])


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
