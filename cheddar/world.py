"""From flickering detections to steady facts.

A detector run on one frame says "cup, 41%". This module turns a stream of those
into "the cup by the laptop has been there since 2 PM", and only reports a change
when it has been confirmed by several looks. No models and no clock in here, so
all of it can be tested with made-up detections.
"""

from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np

from . import text
from .detect import FURNITURE, WORN_ONCE, confusable, iou, overlap
from .store import NOT_A_THING

APPEAR_SCORE = 0.40   # needed to start believing in a new object
KEEP_SCORE = 0.15     # enough to keep believing in one we already know
CONFIRM_LOOKS = 3
GONE_LOOKS = 3        # careful looks without it...
GONE_SECONDS = 6.0    # ...spread over at least this long
SAME_THING = 0.75     # embedding similarity to call it the same object seen earlier
# Measured by teaching 21 household objects from three photos each and looking for them in 80 other scenes: at 0.84 it found 76,
# and gave a lookalike the name of something that wasn't there in 1. At 0.82 that was 78 and 4, which is too often.
TAUGHT_MATCH = 0.84
TAUGHT_LEAD = 0.03    # and this far ahead of the runner-up
# Of 585 other things in those scenes, 1 in 20 came closer than this to something taught, and 1 in 100 closer than 0.78.
TAUGHT_DOUBT = 0.76   # worth asking about
REACH = 0.5           # how far around a person, as a share of their size, things are within reach


def position_words(box):
    """'in the top left' and so on, for the middle of a box."""
    x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    column = "left" if x < 1 / 3 else "right" if x > 2 / 3 else ""
    row = "top" if y < 1 / 3 else "bottom" if y > 2 / 3 else ""
    if row and column:
        return f"in the {row} {column} of the picture"
    if row:
        return f"at the {row} of the picture"
    if column:
        return f"on the {column} side of the picture"
    return "in the middle of the picture"


SURFACES = {"desk", "table", "coffee table", "side table", "nightstand", "bed", "couch", "chair", "bench", "stool"}

SEATS = {"chair", "stool", "bench"}


def describe_place(name, box, others):
    """Where something is, using what is around it. `others` is [(name, box)].

    One camera cannot see depth, so "on" is only claimed when the object's base
    sits inside the top part of a surface; otherwise it is "by".
    """
    area = lambda b: (b[2] - b[0]) * (b[3] - b[1])
    foot = ((box[0] + box[2]) / 2, box[3])
    under = [(n, b) for n, b in others
             if n in FURNITURE and n != name and area(b) > 2 * area(box) and overlap(box, b) > 0.5
             and b[0] <= foot[0] <= b[2] and b[1] <= foot[1] <= b[3]]
    where = ""
    if under:
        # A chair pushed up to a desk overlaps everything on the desk, so seats come second.
        n, b = min(under, key=lambda o: (o[0] in SEATS, area(o[1])))
        on_top = n in SURFACES and foot[1] <= b[1] + 0.75 * (b[3] - b[1])
        where = f"on the {n}" if on_top else f"in or by the {n}" if n == "shelf" else f"by the {n}"
    near, best = None, 0.12
    for n, b in others:
        if n == name or n in SURFACES or n == "carpet" or (under and n in where):
            continue
        dx = max(b[0] - box[2], box[0] - b[2], 0)
        dy = max(b[1] - box[3], box[1] - b[3], 0)
        gap = (dx * dx + dy * dy) ** 0.5
        if gap < best:
            near, best = n, gap
    if near:
        return f"{where}, next to {text.the(near)}" if where else f"next to {text.the(near)}"
    return where or position_words(box)


@dataclass(eq=False)  # two of them are never the same one, however alike
class Track:
    box: tuple
    first: float
    last: float
    votes: dict = field(default_factory=lambda: defaultdict(float))
    looks: int = 1
    misses: int = 0
    missing_since: float = 0.0
    embedding: object = None
    taught: str = ""
    likeness: float = 0.0   # how well it matches the taught object
    one: bool = True        # the taught name means one particular object, not a sort of thing
    carried: bool = False   # on or in the hands of a person at the last look
    reached: float = 0.0    # when a person was last within reach of it
    near: str = ""          # who that was, if their face is known and nobody else was
    ignored: bool = False   # the user said this is not a thing
    double: str = ""        # ignored because there is only one thing of this name, and it is in view already
    doubt: str = ""         # a taught name it might deserve, though not surely
    odd: bool = False       # it doesn't look like what the detector calls it
    checked: float = 0.0    # when it was last compared with what was taught
    object_id: int = None   # set once it is confirmed and stored
    anchor: tuple = None    # box at the time its place was last recorded
    place: str = ""
    shifted: int = 0
    score: float = 0.0

    @property
    def label(self):
        return max(self.votes, key=self.votes.get)

    @property
    def name(self):
        return self.taught or self.label

    @property
    def confirmed(self):
        return self.object_id is not None


@dataclass
class Event:
    kind: str       # appeared, moved, gone, seen
    track: Track


def within_reach(box, person):
    w, h = (person[2] - person[0]) * REACH, (person[3] - person[1]) * REACH / 2
    return overlap(box, (person[0] - w, person[1] - h, person[2] + w, person[3] + h)) > 0.5


def _shift(a, b):
    """How far a box moved, in units of its own size."""
    ax, ay, bx, by = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2, (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    size = max(a[2] - a[0], a[3] - a[1], b[2] - b[0], b[3] - b[1], 0.02)
    return ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5 / size


class World:
    def __init__(self):
        self.tracks = []
        self.turned = False     # did the last look show that it was the camera that moved?

    def confirmed(self):
        return [t for t in self.tracks if t.confirmed]

    def surroundings(self, exclude=None):
        return [(t.name, t.box) for t in self.tracks if t is not exclude and t.confirmed]

    @property
    def unsettled(self):
        """True while something is part-way to appearing, moving or vanishing."""
        return any((not t.confirmed and t.score >= APPEAR_SCORE) or t.misses or t.shifted
                   for t in self.tracks if not t.ignored)

    def update(self, detections, now, careful, embed=lambda boxes: None):
        """Fold in one look at the room. Returns the events it confirms.

        Only a careful look can count against something, because a quick look
        misses small things. `embed` turns boxes into unit vectors.
        """
        detections = tidy(detections)
        people = [d.box for d in detections if d.name == "person" and d.score >= APPEAR_SCORE]
        things = [d for d in detections if d.name != "person" and d.score >= KEEP_SCORE]

        pairs = sorted(((iou(t.box, d.box), i, j) for i, t in enumerate(self.tracks) for j, d in enumerate(things)
                        if self._could_be(t, d)), reverse=True)
        track_of, used = {}, set()
        for overlap_score, i, j in pairs:
            if overlap_score < 0.3:
                break
            if i not in used and j not in track_of:
                track_of[j] = self.tracks[i]
                used.add(i)

        fresh = [j for j, d in enumerate(things) if j not in track_of and d.score >= APPEAR_SCORE]
        lost = [t for i, t in enumerate(self.tracks) if i not in used]
        vectors = {}
        missing = [t for t in lost if t.confirmed and t.embedding is not None]
        # What it looks like only matters if it may be something that was elsewhere before.
        compare = [j for j in fresh if any(self._could_be(t, things[j]) for t in missing)]
        if compare:
            made = embed([things[j].box for j in compare])
            if made is not None:
                vectors = dict(zip(compare, made))
        self._follow_moves(things, fresh, lost, vectors, track_of)

        events = []
        for j, track in track_of.items():
            track.carried = any(overlap(things[j].box, person) > 0.7 for person in people)
            self._refresh(track, things[j], now, careful, events)
            if any(within_reach(track.box, person) for person in people):
                track.reached = now
        for j in fresh:
            if j not in track_of:
                d = things[j]
                track = Track(d.box, now, now, embedding=vectors.get(j), score=d.score)
                track.votes[d.name] = d.score
                track.carried = any(overlap(track.box, person) > 0.7 for person in people)
                self.tracks.append(track)
        matched = {id(t) for t in track_of.values()}
        before = len(self.confirmed())
        if careful:
            for track in lost:
                if id(track) not in matched:
                    self._miss(track, people, now, events)
        self.turned = self._camera_moved([e.track for e in events if e.kind in ("moved", "gone")], before)
        return events

    def _camera_moved(self, changed, before):
        """When nearly everything moves or vanishes at once, furniture too, somebody turned the camera."""
        landmarks = [t for t in (*changed, *self.confirmed()) if t.name in FURNITURE]
        return len(changed) >= 3 and len(changed) >= 0.7 * before and (
            not landmarks or any(t.name in FURNITURE for t in changed))

    @staticmethod
    def _could_be(track, detection):
        if track.taught and detection.taught:
            return track.taught == detection.taught
        return confusable(track.label, detection.name) or detection.name in track.votes

    def _follow_moves(self, things, fresh, lost, vectors, track_of):
        """Something that vanished here and turned up there is one object that moved."""
        options = []
        for j in fresh:
            for i, track in enumerate(lost):
                if not (track.confirmed or track.carried) or not self._could_be(track, things[j]):
                    continue
                if track.taught and track.taught == things[j].taught:
                    options.append((2.0, j, i))
                    continue
                if track.embedding is not None and j in vectors:
                    likeness = float(np.dot(track.embedding, vectors[j]))
                    # Something worn or held looks different at every turn, but it stays with its wearer.
                    if likeness >= SAME_THING or track.carried and track.label == things[j].name and not track.taught:
                        options.append((likeness, j, i))
                elif track.label == things[j].name:
                    options.append((0.0, j, i))
        taken = set()
        for _, j, i in sorted(options, reverse=True):
            if j not in track_of and i not in taken:
                track_of[j] = lost[i]
                taken.add(i)

    def _refresh(self, track, detection, now, careful, events):
        for name in track.votes:
            track.votes[name] *= 0.95  # let old mistakes fade
        track.votes[detection.name] += detection.score
        track.box, track.last, track.score = detection.box, now, max(detection.score, track.score * 0.9)
        track.looks += 1
        track.misses, track.missing_since = 0, 0.0
        if track.ignored:
            return
        if not track.confirmed:
            if track.looks >= CONFIRM_LOOKS and track.score >= APPEAR_SCORE:
                track.anchor = track.box
                events.append(Event("appeared", track))
            return
        far = _shift(track.anchor, track.box) > 0.8
        # While somebody has it on them it moves all the time. What counts is where they put it down.
        track.shifted = track.shifted + 1 if far and not track.carried else 0
        if track.shifted >= 2:
            track.anchor, track.shifted = track.box, 0
            events.append(Event("moved", track))

    def _miss(self, track, people, now, events):
        # Someone standing in front of it is not the same as it being gone.
        if any(overlap(track.box, person) > 0.3 for person in people):
            track.reached = now
            if track.confirmed:
                return
        track.misses += 1
        track.missing_since = track.missing_since or now
        if not track.confirmed:
            if track.misses >= 2:
                self.tracks.remove(track)
            return
        if track.misses >= GONE_LOOKS and now - track.missing_since >= GONE_SECONDS:
            self.tracks.remove(track)
            events.append(Event("gone", track))


@dataclass
class Match:
    name: str = ""
    likeness: float = 0.0
    one: bool = False       # one particular object, so only one thing in view can be it
    ignore: bool = False    # looks like something the user said is not a thing

    def __bool__(self):
        return bool(self.name)


class Taught:
    """What things look like that the user has shown or corrected."""

    def __init__(self, examples=None, settings=None, borrowed=None):
        """examples: {name: matrix}; settings: {name: {"category", "one"}}, both optional per name.
        `borrowed` is like examples, for what a friend's Cheddar has learned."""
        self.examples = dict(examples or {})
        self.borrowed = set(borrowed or ()) - set(self.examples)
        for name, matrix in (borrowed or {}).items():
            self.examples[name] = np.concatenate([self.examples[name], matrix]) if name in self.examples else matrix
        settings = settings or {}
        self.category = {n: settings[n]["category"] for n in self.examples if n in settings}
        self.one = {n: bool(settings[n]["one"]) if n in settings else True for n in self.examples}

    @classmethod
    def load(cls, store):
        borrowed = {}
        for r in store.borrowed():
            borrowed.setdefault(r["name"], []).append(store.embedding(r))
        return cls(store.taught(), store.known(), {n: np.stack(v) for n, v in borrowed.items()})

    def __bool__(self):
        return bool(self.examples)

    def __contains__(self, name):
        """Is this a name that comes from teaching, either of a thing or of a category?"""
        return name in self.examples or bool(name) and name in self.category.values()

    def recognise(self, vector):
        """The Match for one crop. Empty if nothing is a clear winner."""
        if vector is None or not self.examples:
            return Match()
        scores = sorted(((float((e @ vector).max()), name) for name, e in self.examples.items()), reverse=True)
        best, name = scores[0]
        if best < TAUGHT_MATCH:
            return Match()
        close = [n for score, n in scores if best - score < TAUGHT_LEAD]
        own = [n for n in close if n not in self.borrowed]
        if len(own) == 1:  # what was taught here goes before what a friend calls it
            close, name = own, own[0]
        if len(close) == 1:
            return Match(name, best, self.one[name] and name != NOT_A_THING, name == NOT_A_THING)
        # Can't tell which of your vapes it is, but it is certainly one of them.
        shared = {self.category.get(n) for n in close}
        if len(shared) == 1 and (category := shared.pop()):
            return Match(category, best)
        return Match()

    def doubt(self, vector):
        """What a crop might be, if `recognise` could not say: worth asking about, too little to claim."""
        names = [n for n in self.examples if n != NOT_A_THING]
        if vector is None or not names:
            return ""
        best, name = max((float((self.examples[n] @ vector).max()), n) for n in names)
        return name if best >= TAUGHT_DOUBT else ""

    def mixups(self):
        """How well each name can be told from the others, tested on its own pictures: each one is looked up as if
        it had not been taught. [{"name", "looks", "missed", "mixed": [(other name, likeness)]}]"""
        names = [n for n in self.examples if n != NOT_A_THING]
        out = []
        for name in names:
            own, missed = self.examples[name], 0
            alike = own @ own.T
            np.fill_diagonal(alike, -1.0)
            others = {n: own @ self.examples[n].T for n in names if n != name}
            for i in range(len(own)):
                rival = max((float(m[i].max()) for m in others.values()), default=-1.0)
                mine = float(alike[i].max())
                missed += mine < TAUGHT_MATCH or mine - rival < TAUGHT_LEAD
            mixed = [(n, float(m.max())) for n, m in others.items() if m.max() >= TAUGHT_MATCH - TAUGHT_LEAD]
            out.append({"name": name, "looks": len(own), "missed": missed, "mixed": sorted(mixed, key=lambda p: -p[1])})
        return out

    def recognise_all(self, vectors):
        """Matches for several crops of one picture. If several resemble one
        particular object, only the closest of them is it."""
        found = [self.recognise(v) for v in vectors]
        best = {}
        for i, match in enumerate(found):
            if match.one and (match.name not in best or match.likeness > found[best[match.name]].likeness):
                best[match.name] = i
        return [m if not m.one or best[m.name] == i else Match() for i, m in enumerate(found)]


def tidy(detections):
    """Drop second and third boxes on one worn thing, and boxes that are only a part of another."""
    people = [d for d in detections if d.name == "person" and d.score >= APPEAR_SCORE]
    kept, worn = [], set()
    for d in sorted(detections, key=lambda d: (not d.taught, -d.score)):
        if d.name != "person":
            wearer = next((i for i, p in enumerate(people) if overlap(d.box, p.box) > 0.7), None)
            if not d.taught and wearer is not None and d.name in WORN_ONCE:
                if (wearer, d.name) in worn:
                    continue
                worn.add((wearer, d.name))
            if any(k.name == d.name and max(overlap(d.box, k.box), overlap(k.box, d.box)) > 0.8 for k in kept):
                continue
        kept.append(d)
    return kept


class Presence:
    """Whether someone is in the room, without flapping when they lean out of shot."""

    ARRIVE_AFTER = 3.0
    LEAVE_AFTER = 25.0

    def __init__(self):
        self.here = False
        self._first = None
        self._last = None

    def update(self, person_visible, now):
        """'arrived', 'left' or None."""
        if person_visible:
            # A gap of more than a few looks restarts the clock, so one false
            # detection a minute never adds up to a person.
            if self._first is None or now - self._last > 4.0:
                self._first = now
            self._last = now
            if not self.here and now - self._first >= self.ARRIVE_AFTER:
                self.here = True
                return "arrived"
        elif self.here and now - self._last >= self.LEAVE_AFTER:
            self.here, self._first = False, None
            return "left"
        return None
