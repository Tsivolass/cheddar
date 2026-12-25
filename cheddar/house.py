"""Everything that is about more than one room: teaching, correcting, forgetting, and pictures to name later."""

import threading
import time
import uuid

from . import CheddarError, text
from .camera import decode_jpeg
from .detect import NAMES
from .faces import Sightings, who
from .store import NOT_A_THING, box_of
from .world import Taught

SORTS = set(NAMES.values())
SHOTS = 3          # pictures taken for "remember this"
MOST_LOOKS = 10    # at one face
SAME_CROP = 0.93   # two pictures of one thing taken moments apart
BETWEEN = 1.0      # seconds between them, so that there is time to turn the thing round


class House:
    """The rooms, and what has been taught, which holds in all of them."""

    def __init__(self, store, watchers, faces=None):
        self.store, self.watchers, self.faces = store, list(watchers), faces
        for w in self.watchers:
            w.faces = faces
        self.taught = Taught.load(store)

    # -- all rooms at once -----------------------------------------------------------------

    def start(self):
        for w in self.watchers:
            w.start()

    def stop(self):
        for w in self.watchers:
            w.stop()

    def room(self, name):
        return next((w for w in self.watchers if w.room == name), None)

    @property
    def working(self):
        """Rooms with a usable picture right now."""
        return [w for w in self.watchers if w.current() is not None]

    def in_front_of(self):
        """The room where somebody would be holding something up: the one with a person in it."""
        rooms = self.working
        size = lambda w: max(((b[2] - b[0]) * (b[3] - b[1]) for b in w.people), default=0)
        return max(rooms, key=size) if rooms else None

    # -- teaching ------------------------------------------------------------------------------

    def teach(self, name, box=None, room=None, frame=None, one=None, category=None):
        """Learn a thing from the current picture (or `frame`, if one was frozen earlier).
        Returns (picture file, examples so far), or None if there is nothing to learn from."""
        watcher = self.room(room) if room else self.in_front_of()
        if watcher is None:
            return None
        frame = watcher.current() if frame is None else frame
        if frame is None:
            return None
        box = box or watcher.guess_object(frame)
        if box is None:
            return None
        file = self.store.save_snapshot(watcher.picture(frame), box, name)
        self._learn(name, watcher.look_like(frame, box), file, box, one, category)
        self._spread(watcher, frame, box)
        return file, len(self.taught.examples[name])

    def teach_from(self, file, box, name, one=None, category=None):
        """Learn from a picture that was kept earlier. Returns examples so far, or None if the picture is gone."""
        path = self.store.snapshot_path(file)
        frame = decode_jpeg(path.read_bytes()) if path else None
        if frame is None or not self.watchers:
            return None
        self._learn(name, self.watchers[0].look_like(frame, box), file, box, one, category)
        self._spread()
        return len(self.taught.examples[name])

    def _learn(self, name, vector, file, box, one=None, category=None):
        one = self._one_or_sort(name) if one is None else one
        self.store.teach(name, vector, file, box)
        if name != NOT_A_THING and (one is not None or category is not None):
            self.store.describe(name, category, one)

    def _one_or_sort(self, name):
        """For the first example of a name: "lighter" is a sort of thing, "tsiv's lighter" is one of them."""
        if name == NOT_A_THING or self.store.examples(name):
            return None  # settled already
        known = self.store.known().get(name)
        return known is not None and bool(known["one"]) or name not in SORTS

    def _spread(self, watcher=None, frame=None, box=None):
        self.taught = Taught.load(self.store)
        for w in self.watchers:
            w.learned(self.taught, *((frame, box) if w is watcher else ()))

    def _example(self, object_id):
        """(vector, picture file, box) for a stored thing: as it looks now if it is in view, else as last seen."""
        row = self.store.object(object_id)
        watcher = row and self.room(row["room"])
        if watcher:
            frame = watcher.current()
            with watcher.lock:
                track = next((t for t in watcher.world.confirmed() if t.object_id == object_id and not t.misses), None)
            if track is not None and frame is not None:
                vector = watcher.look_like(frame, track.box)
                # Something may have moved since the last look. Then the numbers from that look are the right ones.
                if track.embedding is None or float(vector @ track.embedding) > 0.7:
                    file = self.store.save_snapshot(watcher.picture(frame), track.box, track.name)
                    self.store.attach_picture(file, object_id)
                    return vector, file, track.box
        if row is None or row["embedding"] is None:
            return None
        picture = row["snapshot"] and self.store.picture(row["snapshot"])
        usable = picture and picture["box"]
        return self.store.embedding(row), row["snapshot"] if usable else None, box_of(picture) if usable else None

    def correct(self, object_id, name, one=None, category=None):
        """The user says what something really is. It is renamed, and remembered as an example."""
        row = self.store.object(object_id)
        if row is None:
            return False
        live = next((t for w in self.watchers for t in w.world.confirmed() if t.object_id == object_id), None)
        since = live.first if live else 0.0
        example = self._example(object_id)
        if example:
            self._learn(name, *example, one, category)
            self._refile(object_id, example[0], name, since)
        elif one is not None or category is not None:
            self.store.describe(name, category, one)
        particular = name in self.store.known() and bool(self.store.known()[name]["one"])
        with self._all_locks():
            track = next((t for w in self.watchers for t in w.world.confirmed() if t.object_id == object_id), None)
            was = self.store.known().get(row["name"])
            if track and row["name"] != name and was and was["one"] and self.store.examples(row["name"]):
                # A lookalike: the real one is still known, and what happened to it before still happened to it.
                object_id = track.object_id = self.store.split_object(object_id, track.first, name)
            else:
                self.store.rename_object(object_id, name)
            if track:
                track.taught, track.likeness, track.one = name if example else "", 1.0, particular
            if particular:
                self._only_one(object_id, name)
        self._spread()
        return True

    def _refile(self, object_id, vector, name, since=0.0):
        """If this very thing was used as an example under another name before, that was the mistake."""
        own = {p["file"] for p in self.store.pictures(object_id) if p["at"] >= since}
        for e in self.store.examples():
            if e["name"] != name and e["picture"] in own:
                if float(self.store.embedding(self.store.example(e["id"])) @ vector) >= SAME_CROP:
                    self.store.move_example(e["id"], name)

    def _only_one(self, object_id, name):
        """There is one "blue mug", and the user just pointed at it."""
        for row in self.store.objects():
            if row["name"] != name or row["id"] == object_id:
                continue
            live = [t for w in self.watchers for t in w.world.confirmed() if t.object_id == row["id"]]
            if live:  # something else in view had the name by mistake
                live[0].taught, live[0].likeness = "", 0.0
                self.store.rename_object(row["id"], live[0].label)
            else:
                self.store.merge_objects(object_id, [row["id"]])

    def dismiss(self, object_id):
        """The user says it is nothing: forget it, and don't report things that look like it again."""
        example = self._example(object_id)
        if example:
            self._learn(NOT_A_THING, *example)
            self._refile(object_id, example[0], NOT_A_THING)
        self.forget_object(object_id)
        self._spread()

    def merge(self, keep, others, only_one=False):
        """These records are all the same thing. `only_one`: and there is no other of its name."""
        others = [i for i in others if i != keep]
        with self._all_locks():
            for w in self.watchers:
                mine = [t for t in w.world.confirmed() if t.object_id == keep or t.object_id in others]
                mine.sort(key=lambda t: (t.object_id != keep, t.misses, -t.score))
                for track in mine[1:]:
                    w.world.tracks.remove(track)
                if mine:
                    mine[0].object_id = keep
            self.store.merge_objects(keep, others)
            row = self.store.object(keep)
            if only_one and row:
                self.store.describe(row["name"], one=True)

    def rename(self, old, new):
        with self._all_locks():
            self.store.rename(old, new)
            for w in self.watchers:
                for track in w.world.tracks:
                    if track.taught == old:
                        track.taught = new
        self._spread()

    def refresh(self):
        """The settings of a name have changed, such as its category."""
        self._spread()

    def remove_example(self, example_id):
        self.store.remove_example(example_id)
        self._spread()

    def move_example(self, example_id, name):
        one = self._one_or_sort(name)
        self.store.move_example(example_id, name)
        if one is not None:
            self.store.describe(name, one=one)
        self._spread()

    # -- "remember this": pictures now, a name later ---------------------------------------------------

    def capture(self, note="", shots=SHOTS):
        """Take a few pictures to be named later. The first is taken before this returns.
        Returns the batch, or None if no camera is working."""
        occupied = [w for w in self.working if w.people] or self.working
        if not occupied:
            return None
        batch, later = uuid.uuid4().hex[:12], []
        take = lambda: [(w, w.current(), time.time()) for w in occupied]
        first = take()

        def rest():
            # Take them all before working on any, or the work would spread them out.
            for _ in range(shots - 1):
                time.sleep(BETWEEN)
                later.extend(take())
            try:
                self._keep(later, batch, note)
            except Exception:  # ghost mode came on, or we are shutting down
                pass
        if shots > 1:
            threading.Thread(target=rest, name="capture", daemon=True).start()
        self._keep(first, batch, note)
        return batch

    def _keep(self, frames, batch, note):
        for w, frame, at in frames:
            if frame is not None:
                box = w.guess_object(frame)
                file = self.store.save_snapshot(w.picture(frame, 92), box, note)
                self.store.add_capture(batch, file, note, box, w.room, at)

    # -- faces, only of people who agreed ---------------------------------------------------------------

    def learn_face(self, name, room=None):
        """Remember the face of the one person in view. Returns how many looks at it there are now."""
        name = name.strip().lower()
        watcher = self.room(room) if room else self.in_front_of()
        if watcher is None:
            raise CheddarError("I don't have a working camera right now, so I can't look.")
        best = None
        for attempt in range(6):
            if attempt:
                time.sleep(0.3)
            frame = watcher.current()
            if frame is None:
                continue
            with watcher.model_lock:
                people = [d.box for d in watcher.detector.quick(frame, 0.5) if d.name == "person"]
                faces = watcher.faces(frame, people)
            if max(len(people), len(faces)) > 1:
                raise CheddarError("I can see more than one person. Only the one I should remember can be in the picture.")
            if faces and faces[0].vector is not None and (best is None or faces[0].quality > best.quality):
                best = faces[0]
        if best is None:
            raise CheddarError("I can't see your face well enough. Come closer, look at the camera, and make sure there is light on you.")
        known = self.store.faces()
        other = who(best.vector, known)
        if other and other != name:
            raise CheddarError(f"That looks like {text.capitalize(other)}, whom I already know.")
        if len(known.get(name, ())) < MOST_LOOKS:
            self.store.add_face(name, best.vector)
        self._spread_faces()
        return len(self.store.faces()[name])

    def remove_face(self, name):
        name = name.strip().lower()
        with self._all_locks():
            count = self.store.remove_face(name)
            for w in self.watchers:
                w.visits.open.pop(name, None)
                w.identities = [(box, "" if n == name else n) for box, n in w.identities]
        self._spread_faces()
        return count

    def _spread_faces(self):
        for w in self.watchers:
            w.known_faces = self.store.faces()
            w.sightings = Sightings()

    # -- forgetting. The locks stop a look in progress from writing back what was just deleted. ---------------

    def _all_locks(self):
        return _Locks([w.lock for w in self.watchers])

    def forget_taught(self, name):
        count = self.store.forget_taught(name)
        self._spread()
        return count

    def forget_object(self, object_id):
        with self._all_locks():
            self.store.remove_object(object_id)
            for w in self.watchers:
                w.world.tracks = [t for t in w.world.tracks if t.object_id != object_id]

    def forget_everything(self):
        with self._all_locks():
            self.store.forget_everything()
            self.taught = Taught.load(self.store)
            for w in self.watchers:
                w.forget(self.taught)


class _Locks:
    def __init__(self, locks):
        self.locks = locks

    def __enter__(self):
        for lock in self.locks:
            lock.acquire()

    def __exit__(self, *_):
        for lock in reversed(self.locks):
            lock.release()
