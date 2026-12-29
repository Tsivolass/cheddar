"""Did that go into the bag? Worked out from the boxes a camera sees, look after look. No pictures and no clock in here.

Something counts as packed when it was clearly outside the bag, somebody took it there, and then it either lies in the bag by itself or was last seen
in it and is gone, although whoever had it can still be seen for long enough to say that they don't hold it any more. Something that is carried past,
covered or taken along again isn't packed. If in doubt it isn't either: a tick too few is said in a word, a wrong one leaves the passport at home.
"""

from .detect import overlap
from .world import within_reach

OUTSIDE = 0.25          # no more of it than this over the bag: it is outside
INSIDE = 0.9            # so much of it over the bag, with nobody there: it lies in it
LIES = 6.0              # seconds it has to lie there
GONE_LOOKS, GONE = 4, 6.0       # careful looks and seconds without it, with nobody in front of the place
IN_HAND = 0.04          # how likely it may be that they still hold it and I only missed it, going by how often I saw it in their hands before
STAYED = 2.5            # seconds that somebody has to be at the bag. Whoever only walks past isn't packing
RECENT = 90.0           # it was outside so long ago at most
PATIENCE = 60.0         # that long somebody may stand in front of the place. After that I don't know


def _middle(box):
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _in(point, box, more=0.0):
    w, h = (box[2] - box[0]) * more, (box[3] - box[1]) * more
    return box[0] - w <= point[0] <= box[2] + w and box[1] - h <= point[1] <= box[3] + h


class _Thing:
    def __init__(self):
        self.box, self.seen = None, 0.0
        self.outside = None         # when it was last clearly outside
        self.lies = None            # since when it lies in the bag with nobody there
        self.gone, self.looks = None, 0     # last seen in the bag; since when it's gone, and careful looks since then
        self.held = self.missed = self.pending = 0      # careful looks in which I saw it with somebody, and in which I didn't although it was
        self.over = 0               # looks in which it was over the bag, since it was outside
        self.luck = 1.0             # how likely I would have missed it since, if they still had it


class BagWatch:
    def __init__(self):
        self.things = {}
        self.at_bag = None          # since when somebody is at the bag without a break...
        self.stayed = []            # ...and (from, to) of the last visits
        self.touched = 0.0

    def look(self, now, careful, bag, people, things):
        """`bag`: its box, or None if it can't be seen. `things`: {key: box} of what is looked for and in view. Returns the keys that went in just now."""
        self._visits(now, bag, people)
        packed = []
        for key, box in things.items():
            t = self.things.setdefault(key, _Thing())
            t.box, t.seen, t.gone, t.looks, t.luck = box, now, None, 0, 1.0
            if careful:
                with_somebody = any(overlap(box, p) > 0.1 for p in people)
                t.held, t.missed = (t.held + 1, t.missed + t.pending) if with_somebody else (0, 0)
            t.pending = 0
            if bag is None:
                continue
            share = overlap(box, bag)
            t.over += _in(_middle(box), bag, 0.05)
            if share <= OUTSIDE:
                t.outside, t.lies, t.over = now, None, 0
            touched = any(overlap(box, p) > 0.1 for p in people)
            if share >= INSIDE and not touched and self._small(box, bag):
                t.lies = t.lies or now
                if self._came(t, now) and now - t.lies >= LIES and self._stayed(t.outside, now):
                    packed.append(key)
            elif share < INSIDE:
                t.lies = None
        for key, t in self.things.items():
            if key in things or t.box is None or not careful or bag is None:
                continue
            t.pending += bool(people)
            if people:
                t.luck *= (t.missed + 1) / (t.held + t.missed + 1.5)
            if t.gone is None:
                if not self._came(t, now) or t.over < 2:
                    t.box = None        # out of sight somewhere else
                    continue
                t.gone = now
            if now - t.gone > PATIENCE:
                t.box = None
            elif not any(overlap(t.box, p) > 0.3 for p in people):
                t.looks += 1
                if t.looks >= GONE_LOOKS and now - t.gone >= GONE and t.luck <= IN_HAND:
                    if self._stayed(t.seen - STAYED, now):
                        packed.append(key)
                    t.box = None
        for key in packed:
            self.things.pop(key, None)
        return packed

    @staticmethod
    def _small(box, bag):
        area = lambda b: (b[2] - b[0]) * (b[3] - b[1])
        return area(box) < 0.6 * area(bag)

    @staticmethod
    def _came(t, now):
        return t.outside is not None and now - t.outside <= RECENT

    def _visits(self, now, bag, people):
        if bag is None:
            return
        there = any(within_reach(_core(bag), p) or overlap(bag, p) > 0.15 for p in people)
        if there:
            self.at_bag, self.touched = self.at_bag or now, now
        elif self.at_bag is not None and now - self.touched > 1.0:
            self.stayed = [*self.stayed[-9:], (self.at_bag, self.touched)]
            self.at_bag = None

    def _stayed(self, start, now):
        """Was somebody at the bag for some seconds, in a visit that wasn't over before `start`?"""
        visits = [*self.stayed, *([(self.at_bag, self.touched)] if self.at_bag is not None else [])]
        return any(b - a >= STAYED and b >= start for a, b in visits)


def _core(box):
    """The middle of a box: within reach of it means at the bag and not only near it."""
    x, y = _middle(box)
    w, h = (box[2] - box[0]) / 6, (box[3] - box[1]) / 6
    return x - w, y - h, x + w, y + h
