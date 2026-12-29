"""What is in the wash, since when, and a word when it is likely done. Once more if it still lies there, and then no more."""

import threading
import time
from datetime import datetime, timedelta

from . import text
from .packing import find, items_in

USUAL = 120             # minutes that a wash takes, until somebody says how long theirs does
DRYER = 90
LIES = 3 * 3600         # seconds after which it still lies there
STALE = 86400           # nobody says a word about a load that is older than that
KEEP = 60               # loads that are remembered, for "is my blue shirt clean"


class Laundry:
    """`tell(words)` returns False if this is a bad moment, and is asked again later."""

    def __init__(self, shelf, store, tell, clock=time.time):
        self.shelf, self.store, self.tell, self.clock = shelf, store, tell, clock
        self.lock = threading.RLock()

    @property
    def minutes(self):
        return self.store.get_state("wash minutes", USUAL)

    def loads(self):
        """Those that nobody has taken out yet, the newest first."""
        return [r for r in self.shelf.rows() if not r["over"]]

    def put_on(self, words="", minutes=None, place="wash"):
        """A machine runs. Things that go into one that was filled just now belong to the same load."""
        with self.lock:
            now, things = self.clock(), [n for n, _ in items_in(words)]
            row = next((r for r in self.loads() if r["place"] == place and now - r["since"] < 1800 and not r["said"]), None)
            if row:
                new = [t for t in things if not any(text.same_exact(t, o) for o in row["things"])]
                self.shelf.change(row["id"], things=[*row["things"], *new][:60], minutes=minutes or row["minutes"])
                return
            for old in self.loads():
                if old["place"] == place:       # what was in it before must be out, or the new one wouldn't fit
                    self.shelf.change(old["id"], over=now)
            for old in self.shelf.rows()[KEEP - 1:]:
                self.shelf.remove(old["id"])
            self.shelf.add({"things": things[:60], "since": now, "minutes": minutes or (self.minutes if place == "wash" else DRYER), "place": place, "said": 0, "done": None, "over": None})

    def to_dryer(self):
        with self.lock:
            now, row = self.clock(), next((r for r in self.loads() if r["place"] == "wash"), None)
            if row:
                self.shelf.change(row["id"], place="dryer", since=now, minutes=DRYER, said=0, done=None)
            else:
                self.put_on(place="dryer")

    def takes(self, minutes):
        """How long it takes, for this load and the next ones."""
        with self.lock:
            self.store.set_state("wash minutes", minutes)
            row = next((r for r in self.loads() if r["place"] == "wash"), None)
            if row:
                self.shelf.change(row["id"], minutes=minutes)

    def out(self):
        """It hangs, or is folded. Returns how many loads that was."""
        with self.lock:
            rows = self.loads()
            for r in rows:
                self.shelf.change(r["id"], over=self.clock())
            return len(rows)

    def stopped(self):
        """Somebody asked to be told when the machine stops, and was told just now."""
        with self.lock:
            row = next(iter(self.loads()), None)
            if row and not row["said"]:
                self.shelf.change(row["id"], said=1, done=self.clock())

    def ready(self, row):
        return row["since"] + 60 * row["minutes"]

    def tick(self):
        """At most one sentence for each load when it's done, and one when it was forgotten."""
        now = self.clock()
        for row in self.loads():
            if now - row["since"] > STALE:
                self.shelf.change(row["id"], over=now)
            elif row["said"] == 0 and now >= self.ready(row):
                if self.tell(f"The {'dryer' if row['place'] == 'dryer' else 'wash'} should be done."):
                    self.shelf.change(row["id"], said=1, done=self.ready(row))
            elif row["said"] == 1 and now >= row["done"] + LIES:
                if self.tell(f"The laundry is still in the {'dryer' if row['place'] == 'dryer' else 'washing machine'}."):
                    self.shelf.change(row["id"], said=2)

    # -- what to say ------------------------------------------------------------------------------------------------------------------

    def in_words(self):
        rows = self.loads()
        if not rows:
            return "Nothing that I know of."
        said = []
        for r in rows:
            things = text.capitalize(text.join([text.the(t) for t in r["things"]] if r["things"] else ["a load"]))
            where, done = "in the dryer" if r["place"] == "dryer" else "in the wash", self.ready(r)
            now = self.clock()
            when = f"since {_clock(r['since'])}" + (f", done at about {_clock(done)}" if done > now else ", and it should be done")
            said.append(f"{things}, {where} {when}.")
        return " ".join(said)

    def when(self):
        rows = self.loads()
        if not rows:
            return "Nothing is in the wash that I know of."
        left = round((self.ready(rows[0]) - self.clock()) / 60)
        return f"In about {text.pluralize(left, 'minute') if left < 90 else 'two hours' if left >= 105 else 'an hour and a half'}." if left > 1 and left < 150 else (
            f"At about {_clock(self.ready(rows[0]))}." if left > 1 else "It should be done.")

    def clean(self, name):
        """Whether this is clean, as far as I was told, or None if I never heard of any laundry."""
        rows = self.shelf.rows()
        for r in rows:
            if find([{"name": t} for t in r["things"]], name):
                if not r["over"]:
                    return f"It's in the {'dryer' if r['place'] == 'dryer' else 'wash'} since {_clock(r['since'])}."
                return f"It was washed {_day(r['since'], self.clock())}."
        return "I haven't heard of it being washed." if rows else None


def _clock(at):
    return text.clock(datetime.fromtimestamp(at))


def _day(at, now):
    then, today = datetime.fromtimestamp(at).date(), datetime.fromtimestamp(now).date()
    back = (today - then).days
    return "today" if back == 0 else "yesterday" if back == 1 else f"on {then:%A}" if back < 7 else f"on {then.day} {then:%B}" if then > today - timedelta(days=330) else "long ago"
