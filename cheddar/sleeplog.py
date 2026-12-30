"""When somebody went to bed and got up, from what they say, from when the computer was used, and if they allow it from whether somebody lies in the
bed in front of the bedroom camera. Only times are kept, never a picture. Off until it is switched on."""

import logging
import re
import time
from datetime import date, datetime, timedelta

from . import text

log = logging.getLogger("cheddar")

GAP = 3 * 3600              # seconds without the computer that can be a night
LONGEST = 16 * 3600
JOINED = 45 * 60            # awake for less than this in the night doesn't end it
LYING = 600                 # seconds of lying before it counts as being in bed
UP = 300                    # ...and without lying down again before somebody is up
NIGHTS, EACH, DIFFERENCE = 14, 5, 0.75      # nights, on each side, and hours, before I say what went with short ones
_BEDROOM = re.compile(r"bed|sleep|υπνοδωμ|κρεβατ", re.I)
BY = {"you": "what you told me", "computer": "your computer", "camera": "the camera"}
FACTORS = (("screen", "the computer after midnight"), ("game", "a game after midnight"), ("coffee", "coffee late in the day"), ("alcohol", "a drink in the evening"),
           ("early", "something early in your calendar"))


def night_of(t):
    """The morning that a time in the evening or the night belongs to."""
    return (datetime.fromtimestamp(t) + timedelta(hours=6)).date()


def times(row):
    """(bed, up, "your computer") of a night, or None if both aren't known. The latest sign of being up, and the earliest of being up again."""
    bed, up = row["bed"], row["up"]
    if not bed or not up:
        return None
    first, last = max(bed, key=bed.get), min(up, key=up.get)
    if not 3600 <= up[last] - bed[first] <= LONGEST:
        return None
    return bed[first], up[last], text.join([BY[s] for s in dict.fromkeys((first, last))])


def hours(seconds):
    """"6 and a half hours" """
    halves = round(seconds / 1800)
    whole, half = divmod(halves, 2)
    return f"{whole}{' and a half' if half else ''} {'hour' if whole == 1 and not half else 'hours'}"


class SleepLog:
    """`idle()` gives the seconds since the computer was used, or None."""

    def __init__(self, shelf, store, house, kit, idle=lambda: None, agenda=lambda: None, body=None, clock=time.time):
        self.shelf, self.store, self.house, self.kit, self.idle, self.agenda, self.body, self.clock = shelf, store, house, kit, idle, agenda, body, clock
        self.lying = self.seen_lying = self.in_bed = self.upright = None

    @property
    def on(self):
        return self.store.get_state("sleep log", False)

    def switch(self, on):
        self.store.set_state("sleep log", on)
        self._forget_use()

    def _forget_use(self):
        self.store.drop("DELETE FROM state WHERE key = 'sleep last use'")

    # -- writing down -----------------------------------------------------------------------------------------------------------

    def night(self, day):
        """The row of the night that ends on this day, made if it isn't there."""
        row = next((r for r in self.shelf.rows() if r["night"] == day.isoformat()), None)
        return row or self.shelf.get(self.shelf.add({"night": day.isoformat(), "bed": {}, "up": {}, "had": []}))

    def heard(self, t):
        """Every sentence passes here: "good night" and "I'm up" are noted."""
        if not self.on or self.store.ghost:
            return
        if re.fullmatch(r"good ?night(?: cheddar)?|(?:i(?:'m| am)) (?:going|off) to (?:bed|sleep)(?: now)?", t):
            if not 6 <= datetime.fromtimestamp(self.clock()).hour < 19:     # "good night" after lunch is a nap or a joke
                self.went_to_bed(self.clock())
        elif re.fullmatch(r"good morning(?: cheddar)?|(?:i(?:'m| am)) (?:up|awake)(?: now)?|i (?:just )?(?:woke|got) up", t):
            self.got_up(self.clock(), "you")

    def went_to_bed(self, t, source="you"):
        row = self.night(night_of(t))
        self.shelf.change(row["id"], bed={**row["bed"], source: t})

    def got_up(self, t, source):
        """Belongs to the night that somebody went to bed in, or to this morning. In the middle of the day it means nothing."""
        open_ = next((r for r in sorted(self.shelf.rows(), key=lambda r: r["night"], reverse=True)
                      if r["bed"] and 3600 <= t - max(r["bed"].values()) <= LONGEST), None)
        if open_ is None and not 4 <= datetime.fromtimestamp(t).hour < 15:
            return
        row = open_ or self.night(date.fromtimestamp(t))
        if source == "you" and "you" in row["up"]:
            return                  # "good morning" again at eleven doesn't move it
        self.shelf.change(row["id"], up={**row["up"], source: t})
        self._calendar(row)

    def stretch(self, start, end, source):
        """Away from the computer, or in bed, from start to end."""
        hour = datetime.fromtimestamp(start).hour
        if not GAP <= end - start <= LONGEST or not (hour >= 19 or hour < 6) or not 2 <= datetime.fromtimestamp(end).hour < 15:
            return
        row = self.night(night_of(start))
        bed, up = row["bed"].get(source), row["up"].get(source)
        if bed and up:
            if start - up < JOINED:
                start = bed
            elif up - bed >= end - start:
                return
        self.shelf.change(row["id"], bed={**row["bed"], source: start}, up={**row["up"], source: end})
        self._calendar(row)

    def had(self, what):
        """"coffee", "alcohol" or "game" in the evening before the coming night."""
        row = self.night(night_of(self.clock()))
        if what not in row["had"]:
            self.shelf.change(row["id"], had=[*row["had"], what])

    def _calendar(self, row):
        agenda, day = self.agenda(), date.fromisoformat(row["night"])
        if not agenda or "early" in row["had"]:
            return
        morning = datetime.combine(day, datetime.min.time()).timestamp()
        if any(morning + 3600 <= e["start"] < morning + 10 * 3600 for e in agenda.between(morning, morning + 10 * 3600)):
            self.shelf.change(row["id"], had=[*self.shelf.get(row["id"])["had"], "early"])

    def remove(self, number=None):
        return self.shelf.remove(number)

    # -- saying -----------------------------------------------------------------------------------------------------------------

    def nights(self, days=None):
        """[(day, bed, up, by, had)] of the nights that are complete, the newest first."""
        floor = (date.fromtimestamp(self.clock()) - timedelta(days=days - 1)).isoformat() if days else ""
        out = []
        for row in sorted(self.shelf.rows(), key=lambda r: r["night"], reverse=True):
            found = row["night"] >= floor and times(row)
            if found:
                had = set(row["had"])
                if "computer" in row["bed"] and datetime.fromtimestamp(row["bed"]["computer"]).hour < 6:
                    had.add("screen")
                out.append((date.fromisoformat(row["night"]), *found, had))
        return out

    def last_night(self):
        today = date.fromtimestamp(self.clock())
        found = next((n for n in self.nights() if n[0] == today), None)
        if not found:
            return "I don't know when you slept last night."
        _, bed, up, by, _ = found
        clock = lambda t: text.clock(datetime.fromtimestamp(t))
        return f"About {hours(up - bed)}, from {clock(bed)} to {clock(up)}, going by {by}."

    def average(self, days=7):
        rows = self.nights(days)
        if not rows:
            return "I don't know about any night in that time."
        total = sum(up - bed for _, bed, up, _, _ in rows)
        return f"About {hours(total / len(rows))} a night, over {text.pluralize(len(rows), 'night')} that I know."

    def compare(self):
        """The average, the earliest and the latest bedtime."""
        rows = self.nights(30)
        if len(rows) < 2:
            return "I don't know enough nights yet."
        evening = lambda t: (datetime.fromtimestamp(t).hour * 60 + datetime.fromtimestamp(t).minute + 12 * 60) % (24 * 60)
        beds = sorted((bed for _, bed, _, _, _ in rows), key=evening)
        clock = lambda t: text.clock(datetime.fromtimestamp(t))
        total = sum(up - bed for _, bed, up, _, _ in rows)
        return f"About {hours(total / len(rows))} on average. Earliest to bed at {clock(beds[0])}, latest at {clock(beds[-1])}."

    def went_with(self):
        """What went together with short nights. Only with enough nights, and only a large difference."""
        rows = self.nights(90)
        if len(rows) < NIGHTS:
            return f"I need {NIGHTS} nights for that, and have {len(rows)}."
        found = []
        for key, words in FACTORS:
            with_ = [up - bed for _, bed, up, _, had in rows if key in had]
            without = [up - bed for _, bed, up, _, had in rows if key not in had]
            if len(with_) >= EACH and len(without) >= EACH:
                less = sum(without) / len(without) - sum(with_) / len(with_)
                if less >= DIFFERENCE * 3600:
                    found.append((less, words, sum(with_) / len(with_), sum(without) / len(without)))
        if not found:
            return "Nothing I know of went together with your short nights."
        _, words, a, b = max(found)
        return f"Shorter nights went together with {words}: about {hours(a)}, against {hours(b)}."

    # -- looking ----------------------------------------------------------------------------------------------------------------

    def tick(self):
        if not self.on:
            return
        if self.store.ghost:
            self._forget_use()
            self.lying = self.in_bed = None
            return
        self._computer()
        if self.kit.playing() and datetime.fromtimestamp(self.clock()).hour < 5:
            self.had("game")
        if self.store.get_state("sleep camera", False):
            self._camera()

    def _computer(self):
        idle = self.idle()
        if idle is None:
            return
        used, last = self.clock() - idle, self.store.get_state("sleep last use")
        if last and used - last >= GAP:
            self.stretch(last, used, "computer")
        if not last or used > last:
            self.store.set_state("sleep last use", used)

    def _camera(self):
        """In bed after 10 minutes of lying there. Up once somebody was seen on their feet and nobody lay down again."""
        now = self.clock()
        if 12 <= datetime.fromtimestamp(now).hour < 20 or not self.house:
            self.lying = self.in_bed = self.upright = None
            return
        cameras = [w for w in self.house.working if _BEDROOM.search(f"{w.room} {w.name}") and not w.dark]
        ways = [self._lies(w, box) for w in cameras for box in list(w.people)[:3]]
        if True in ways:
            self.lying, self.seen_lying, self.upright = self.lying or now, now, None
            if now - self.lying >= LYING:
                self.in_bed = self.in_bed or self.lying
            return
        if not self.in_bed:
            if cameras and self.lying and now - self.seen_lying > 120:      # they got up again. In the dark nothing is known
                self.lying = None
            return
        if False in ways:
            self.upright = self.upright or now
        if self.upright and now - self.upright >= UP:
            self.stretch(self.in_bed, self.upright, "camera")
            self.lying = self.in_bed = self.upright = None

    def _lies(self, w, box):
        from .dozing import sleeps_like_this
        if self.body is None:
            from .body import Body
            self.body = Body()
        frame = w.current()
        return None if frame is None else sleeps_like_this(self.body.points(frame, box))
