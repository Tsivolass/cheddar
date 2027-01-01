"""Everything that is about more than one camera: which are in which room, teaching, correcting, forgetting,
and pictures to name later."""

import sqlite3
import threading
import time
import uuid

from . import CheddarError, text
from .camera import decode_jpeg, encode_jpeg
from .detect import NAMES
from .faces import Sightings, who
from .store import NOT_A_THING, box_of
from .watcher import SAME_ODD, Room
from .world import Taught

SORTS = set(NAMES.values())
SHOTS = 3          # pictures taken for "remember this"
MOST_LOOKS = 10    # at one face
SAME_CROP = 0.93   # two pictures of one thing taken moments apart
MOST_CAMERAS = 8
BETWEEN = 1.0      # seconds between them, so that there is time to turn the thing round


class House:
    """The cameras in their rooms, and what has been taught, which holds in all of them."""

    def __init__(self, store, watchers, faces=None, make=None, on_change=lambda: None):
        """`make(source, room, name)` returns a Watcher for a camera that is added later. `on_change` is called when
        the user has added, moved, renamed or removed one."""
        self.store, self.watchers, self.faces = store, [], faces
        self.make, self.on_change = make, on_change
        self.running = False
        self._changing = threading.Lock()   # around changes to the list of cameras
        self.taught = Taught.load(store)
        for w in watchers:
            self._join(w)
        self._hiding, self._hide_again, self._hidden = None, False, True
        self._hide_lock = threading.Lock()  # guards the three above

    # -- all rooms at once -----------------------------------------------------------------

    def start(self):
        self.running = True
        for w in self.watchers:
            w.start()
        if self.store.get_state("faces_to_hide", False):
            self._hide_faces()  # we were stopped in the middle of it

    def stop(self):
        self.running = False
        for w in self.watchers:
            w.stop()

    def room(self, name):
        """The first camera in a room, or None."""
        return next((w for w in self.watchers if w.room == name), None)

    def camera(self, name):
        return next((w for w in self.watchers if w.name == name), None)

    @property
    def rooms(self):
        """Each Room once."""
        return list(dict.fromkeys(w.shared for w in self.watchers))

    def seen_lately(self, name, within=30.0):
        """Was this person's face recognised just now?"""
        now = time.time()
        return any(now - r.recognised_at.get(name, 0.0) <= within for r in self.rooms)

    @property
    def working(self):
        """Cameras with a usable picture right now."""
        return [w for w in self.watchers if w.current() is not None]

    def in_front_of(self, room=None):
        """The camera that somebody would be holding something up to: the one with the closest person."""
        cameras = [w for w in self.working if room in (None, w.room)]
        size = lambda w: max(((b[2] - b[0]) * (b[3] - b[1]) for b in w.people), default=0)
        return max(cameras, key=size) if cameras else None

    def _live(self, object_id):
        """[(camera, track)] for a thing in view. Several cameras in one room can have the same thing."""
        return [(w, t) for w in self.watchers for t in w.world.confirmed() if t.object_id == object_id]

    def _tool(self):
        """A Watcher to use the models with, also when there is no camera yet."""
        if self.watchers:
            return self.watchers[0]
        if self.make is None:
            raise CheddarError("I need a camera for that.")
        spare = self.make("device:none", "", "")
        spare.faces = self.faces
        return spare

    # -- the cameras. The user says which are in the same room. ---------------------------------------

    def _join(self, watcher):
        """Put a camera with the others in its room. It must not be running."""
        watcher.faces, watcher.taught, watcher.known_faces = self.faces, self.taught, self.store.faces()
        first = self.room(watcher.room)
        if first and first is not watcher:
            watcher.join(first.shared)
        if watcher not in self.watchers:
            self.watchers = [*self.watchers, watcher]

    def free_name(self, name, but=None):
        """This name, or with a number if another camera has it."""
        taken = {w.name for w in self.watchers if w is not but}
        return next(n for n in (name, *(f"{name} {i}" for i in range(2, 1000))) if n not in taken)

    def add_camera(self, source, room, name=""):
        room = text.clean_name(room)
        if not room:
            raise CheddarError("Which room is it in?")
        if self.make is None:
            raise CheddarError("I can't add cameras in this mode.")
        with self._changing:
            if any(w.camera.source == source for w in self.watchers):
                raise CheddarError("I'm already using that camera.")
            if len(self.watchers) >= MOST_CAMERAS:
                raise CheddarError(f"I can use {MOST_CAMERAS} cameras at most. Remove one first.")
            watcher = self.make(source, room, self.free_name(text.clean_name(name) or room))
            self._join(watcher)
            if self.running and not self.store.ghost:
                watcher.start()
        self.on_change()
        return watcher

    def change_camera(self, name, new_name=None, room=None):
        """Rename a camera, or say that it is in another room."""
        with self._changing:
            watcher = self._the_camera(name)
            new_name = text.clean_name(new_name or "") or watcher.name
            room = text.clean_name(room or "") or watcher.room
            if self.free_name(new_name, but=watcher) != new_name:
                raise CheddarError(f"There is another camera called {new_name}.")
            watcher.name = new_name
            if room != watcher.room:
                watcher.stop()
                there = self.room(room)
                with watcher.lock:
                    watcher.join(there.shared if there else Room(self.store, room))
                if self.running and not self.store.ghost:
                    watcher.start()
        self.on_change()
        return watcher

    def remove_camera(self, name):
        with self._changing:
            watcher = self._the_camera(name)
            self.watchers = [w for w in self.watchers if w is not watcher]
            watcher.stop()
            watcher.shared.cameras = [w for w in watcher.shared.cameras if w is not watcher]
        self.on_change()

    def _the_camera(self, name):
        watcher = self.camera(name)
        if watcher is None:
            raise CheddarError("I don't have that camera any more.")
        return watcher

    def separate(self, object_id, camera):
        """What this camera sees is not the thing that the others in the room see, it only looks like it."""
        with self._all_locks():
            found = next(((w, t) for w, t in self._live(object_id) if w.name == camera), None)
            if not found or len(self._live(object_id)) < 2:
                raise CheddarError("Only one camera sees that right now, so there is nothing to tell apart.")
            watcher, track = found
            track.taught, track.likeness = "", 0.0
            new = watcher._part(track, track.label)
            watcher.shared.apart.add(frozenset((object_id, new)))
            pairs = [sorted(p) for p in watcher.shared.apart]
            for w in self.watchers:
                w.shared.apart = watcher.shared.apart
            self.store.set_state("apart", pairs[-200:])
            return new

    # -- teaching ------------------------------------------------------------------------------

    def teach(self, name, box=None, room=None, frame=None, one=None, category=None, camera=None):
        """Learn a thing from the current picture (or `frame`, if one was frozen earlier).
        Returns (picture file, examples so far), or None if there is nothing to learn from."""
        watcher = self.camera(camera) if camera else self.in_front_of(room)
        if watcher is None:
            return None
        frame = watcher.current() if frame is None else frame
        if frame is None:
            return None
        box = box or watcher.guess_object(frame)
        if box is None:
            return None
        return self.teach_views(name, [(watcher, frame, box)], one, category)

    def teach_views(self, name, views, one=None, category=None):
        """Learn a thing from several cameras at once. `views`: [(camera, frame, box)], the best one first."""
        files = []
        for watcher, frame, box in views:
            files.append(self.store.save_snapshot(watcher.picture(frame), box, name))
            self._learn(name, watcher.look_like(frame, box), files[-1], box, one, category)
        self._spread({watcher: (frame, box) for watcher, frame, box in views})
        return files[0], len(self.taught.examples.get(name, ()))

    def teach_everywhere(self, name):
        """Learn what somebody is holding up, from every camera in the room that surely shows it too.
        Returns (picture file, examples so far, cameras that saw it), or None."""
        views = self.views()
        if not views or views[0][2] is None:
            return None
        sure = [(w, frame, box) for w, frame, box, certain in views if certain]
        return *self.teach_views(name, sure), len(sure)

    def views(self, camera=None, frames=None, box=None):
        """What each camera in a room shows of one thing at the same moment: [(camera, frame, box or None, sure)].
        First the camera it is held up to, or `camera`, where the thing is in `box`. `frames`, if they were frozen
        earlier, is {camera: frame}. None if no camera works."""
        first = camera or self.in_front_of()
        if first is None:
            return None
        frames = frames or {w: w.current() for w in [first, *first.shared.cameras]}
        if frames.get(first) is None:
            return None
        box = box or first.guess_object(frames[first])
        found = [(first, frames[first], box, box is not None)]
        vector = first.look_like(frames[first], box) if box else None
        for w, frame in frames.items():
            if w is not first and frame is not None:
                other, likeness = w.find_alike(frame, vector) if box else (None, 0.0)
                found.append((w, frame, other, likeness >= SAME_ODD))
        return found

    def teach_from(self, file, box, name, one=None, category=None):
        """Learn from a picture that was kept earlier. Returns examples so far, or None if the picture is gone."""
        path = self.store.snapshot_path(file)
        frame = decode_jpeg(path.read_bytes()) if path else None
        if frame is None:
            return None
        self._learn(name, self._tool().look_like(frame, box), file, box, one, category)
        self._spread()
        return len(self.taught.examples.get(name, ()))

    def _learn(self, name, vector, file, box, one=None, category=None, by=""):
        one = self._one_or_sort(name) if one is None else one
        self.store.teach(name, vector, file, box, by)
        if name != NOT_A_THING and (one is not None or category is not None):
            self.store.describe(name, category, one)

    def _one_or_sort(self, name):
        """For the first example of a name: "lighter" is a sort of thing, "tsiv's lighter" is one of them."""
        if name == NOT_A_THING or self.store.examples(name):
            return None  # settled already
        known = self.store.known().get(name)
        return known is not None and bool(known["one"]) or name not in SORTS

    def _spread(self, views=None):
        """Everybody gets to know what was learned. `views`: {camera: (frame, box)} it was learned from just now."""
        self.taught = Taught.load(self.store)
        for w in self.watchers:
            w.learned(self.taught, *(views or {}).get(w, ()))

    def _example(self, object_id):
        """(vector, picture file, box) for a stored thing: as it looks now if it is in view, else as last seen."""
        row = self.store.object(object_id)
        for watcher, track in sorted(self._live(object_id), key=lambda f: f[0].shared.owner.get(object_id) is not f[0]):
            frame = watcher.current()
            if not track.misses and frame is not None:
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

    def correct(self, object_id, name, one=None, category=None, by=""):
        """The user says what something really is. It is renamed, and remembered as an example. `by`: or somebody else said so."""
        row = self.store.object(object_id)
        if row is None:
            return False
        since = min((t.first for _, t in self._live(object_id)), default=0.0)
        example = self._example(object_id)
        if example:
            self._learn(name, *example, one, category, by)
            self._refile(object_id, example[0], name, since)
        elif one is not None or category is not None:
            self.store.describe(name, category, one)
        particular = name in self.store.known() and bool(self.store.known()[name]["one"])
        with self._all_locks():
            tracks = [t for _, t in self._live(object_id)]
            was = self.store.known().get(row["name"])
            if tracks and row["name"] != name and was and was["one"] and self.store.examples(row["name"]):
                # A lookalike: the real one is still known, and what happened to it before still happened to it.
                object_id = self.store.split_object(object_id, min(t.first for t in tracks), name)
            else:
                self.store.rename_object(object_id, name)
            for track in tracks:
                track.object_id = object_id
                track.taught, track.likeness, track.one = name if example else "", 1.0, particular
            self.store.settle_doubt(object_id)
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
            live = [t for _, t in self._live(row["id"])]
            if live:  # something else in view had the name by mistake
                new = self.store.split_object(row["id"], min(t.first for t in live), live[0].label)
                for track in live:
                    track.taught, track.likeness, track.object_id = "", 0.0, new
            if row["important"]:
                self.store.set_important(object_id)
            if self.store.object(row["id"]):
                self.store.merge_objects(object_id, [row["id"]])

    def dismiss(self, object_id, forget=True, by=""):
        """The user says it is nothing: don't report things that look like it again. `forget`: and delete it from memory."""
        row, since = self.store.object(object_id), 0.0
        if row is None:
            return
        example = self._example(object_id)
        with self._all_locks():
            tracks = [t for _, t in self._live(object_id)]
            was = self.store.known().get(row["name"])
            if tracks and was and was["one"] and self.store.examples(row["name"]):
                # Only this lookalike is nothing. The real one keeps its history.
                since = min(t.first for t in tracks)
                object_id = self.store.split_object(object_id, since, tracks[0].label)
                for track in tracks:
                    track.object_id = object_id
        if example:
            self._learn(NOT_A_THING, *example, by=by)
            self._refile(object_id, example[0], NOT_A_THING, since)
        if forget:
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
        if row and row["source"] == "seen" and row["name"] != row["label"] and not self.store.examples(row["name"]):
            self.correct(keep, row["name"])  # the detector would go back to its own word for it

    def rename(self, old, new):
        seen = [r for r in self.store.objects() if r["name"] == old and r["source"] == "seen"]
        if seen and old != new and not self.store.examples(old):
            # The name comes from the detector, which would use it again. So this one has to be learned.
            if len(seen) > 1:
                raise CheddarError(f"I know {text.pluralize(len(seen), old)}, so I can't tell which one is {new}. "
                                   "Right-click the right one on my web page and choose Edit.")
            self.store.rename(old, new)
            self.correct(seen[0]["id"], new)
            return
        with self._all_locks():
            self.store.rename(old, new)
            for w in self.watchers:
                for track in w.world.tracks:
                    if track.taught == old:
                        track.taught = new
        self._spread()

    def be_patient(self):
        """This thread is not in a hurry: people and their questions go first."""
        self._tool().model_lock.patient.yes = True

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
        watcher = self.in_front_of(room)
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
        if len(self.store.own_faces().get(name, ())) < MOST_LOOKS:
            self.store.add_face(name, best.vector)
        else:
            self.store.swap_face(name, best.vector)
        self._spread_faces()
        return len(self.store.own_faces().get(name, ()))  # it may have been forgotten this very moment

    def name_person(self, name):
        """The user says who the one person in view is. That holds while they stay there, also with their face turned away. True if there is just one."""
        seen = [w for w in self.working if not w.dark and w.people]
        if not seen or max(len(w.people) for w in seen) > 1 or len({w.shared for w in seen}) > 1:
            return False
        for w in seen:
            w.sightings.told(name)
        return True

    def all_faces(self, frame):
        """The boxes of all faces in a picture, also of people who are known."""
        tool = self._tool()
        with tool.model_lock:
            people = [d.box for d in tool.detector.quick(frame, 0.3) if d.name == "person"]
            return [f.box for f in self.faces(frame, people)]

    def remove_face(self, name):
        name = name.strip().lower()
        with self._all_locks():
            count = self.store.remove_face(name)
            for w in self.watchers:
                w.visits.open.pop(name, None)
                w.identities = [(box, "" if n == name else n) for box, n in w.identities]
            self._spread_faces()
        if count and self.faces and (self.watchers or self.make):
            self.store.set_state("faces_to_hide", True)
            self._hide_faces()
        if count:
            self.store.drop_scenes()
        return count

    def _hide_faces(self):
        """Hide the face of somebody who asked to be forgotten in the pictures that were kept before."""
        with self._hide_lock:
            self._hide_again = True
            if self._hiding and self._hiding.is_alive() and not self._hidden:
                return  # it will go round once more
            self._hidden = False
            self._hiding = threading.Thread(target=self._hide_all, name="hide faces", daemon=True)
            self._hiding.start()

    def _hide_all(self):
        w = self._tool()
        w.model_lock.patient.yes = True
        try:
            self._hide_in_all(w)
        except sqlite3.ProgrammingError:
            pass  # the memory was closed. "faces_to_hide" is still set, so this goes on next time

    def _hide_in_all(self, w):
        while True:
            with self._hide_lock:
                self._hide_again = missed = False
            for path in sorted(self.store.snapshots.glob("*.jpg")):
                try:
                    frame = decode_jpeg(path.read_bytes())
                    if frame is None:
                        continue
                    with w.model_lock:
                        people = [d.box for d in w.detector.quick(frame, 0.5) if d.name == "person"]
                    hidden = w.hide_strangers(frame, people)
                    if hidden is not frame:
                        missed |= not self.store.replace_snapshot(path.name, encode_jpeg(hidden, 90))
                except OSError:
                    missed |= path.exists()
            with self._hide_lock:
                if self._hide_again:
                    continue
                if not missed:
                    self.store.set_state("faces_to_hide", False)
                self._hidden = True
                return

    def faces_changed(self):
        """Another Cheddar knows more people now, or fewer."""
        with self._all_locks():
            self._spread_faces()

    def _spread_faces(self):
        for w in self.watchers:
            w.known_faces = self.store.faces()
            w.sightings = Sightings()
            if not w.known_faces:  # nobody is recognised any more, so nobody can be said to come or go
                w.visits.close()
                w.identities = []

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
            self._spread_faces()


class _Locks:
    def __init__(self, locks):
        self.locks = locks

    def __enter__(self):
        for lock in self.locks:
            lock.acquire()

    def __exit__(self, *_):
        for lock in reversed(self.locks):
            lock.release()
