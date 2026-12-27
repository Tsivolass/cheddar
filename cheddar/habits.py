"""What somebody usually does: the things they take along when they go out, and what they ask for around the same time every day.

Cheddar only speaks up about it. Nothing here ever does something by itself: a habit becomes a rule when somebody says yes.
"""

import time
from collections import Counter
from datetime import datetime

from . import actions, text
from .detect import FURNITURE

BEFORE = 600            # what disappears within this many seconds before somebody leaves went with them
OUTINGS = 12            # how many times of going out are looked at
DOORS = ("door", "hall", "entrance", "entry", "hallway", "corridor", "exit")

DAYS, OFTEN = 14, 4     # on this many different days within the last two weeks it is a habit
AROUND = 30             # minutes around the usual time
WORTH = ("open", "visit", "youtube", "music", "light", "everything off")


class Outings:
    """The things that go out with you."""

    def __init__(self, store, house, spot):
        self.store, self.house, self.spot = store, house, spot
        self.reminded = 0.0

    def left(self, now=None):
        """Everybody has gone, or is about to."""
        now = now or time.time()
        if self.store.ghost:
            return
        took = sorted({e["name"] for e in self.store.events(300) if e["kind"] == "gone" and now - e["at"] < BEFORE and e["name"] not in FURNITURE})
        rows = [o for o in self.store.get_state("outings", []) if now - o["at"] > 1800]     # coming back for the keys isn't one more
        self.store.set_state("outings", [*rows, {"at": now, "took": took}][-OUTINGS:])

    def usual(self):
        """The names of what they usually take, or told me they always take."""
        rows = [o["took"] for o in self.store.get_state("outings", [])]
        counts = Counter(n for took in rows for n in took)
        often = [n for n, c in counts.items() if c >= 3 and c >= 0.6 * len(rows)]
        always, never = self.store.get_state("always take", []), self.store.get_state("never take", [])
        return [*always, *(n for n in often if n not in always and n not in never)]

    def forgotten(self):
        """The rows of usual things that I can still see."""
        if self.store.ghost or not self.house or not self.house.working:
            return []
        visible = self.store.objects(visible=True)
        return [row for name in self.usual() for row in [next((r for r in visible if text.same_exact(r["name"], name)), None)] if row]

    def words(self, rows):
        """'You don't have your keys. They're on the desk.'"""
        if len(rows) == 1:
            them = "They're" if text.is_plural(rows[0]["name"]) else "It's"
            return f"You don't have your {rows[0]['name']}. {them} {self.spot(rows[0])}."
        return f"You don't have {text.join('your ' + r['name'] for r in rows[:4])}."

    def at_the_door(self, now=None):
        """What to say to somebody at a camera by the door, or None."""
        now = now or time.time()
        doors = [w for w in self.house.working if set(text.tokens(f"{w.name} {w.room}")) & set(DOORS)] if self.house else []
        if now - self.reminded < 1800 or not any(w.people for w in doors):
            return None
        rows = self.forgotten()
        if not rows:
            return None
        self.reminded = now
        return self.words(rows)


class Habits:
    """The things somebody asks for again and again at the same time of day."""

    def __init__(self, store, rules, clock=time.time):
        self.store, self.rules, self.clock = store, rules, clock

    def did(self, wanted):
        """Somebody I trust asked for these actions."""
        if self.store.ghost:
            return
        now = self.clock()
        fresh = [[now, a] for a in wanted if a["do"] in WORTH and not actions.risky(a)]
        if fresh:
            self.store.set_state("done", [d for d in [*self.store.get_state("done", []), *fresh] if now - d[0] < DAYS * 86400][-600:])

    @staticmethod
    def _key(action):
        return "|".join(f"{k}={v}".lower() for k, v in sorted(action.items()))

    def found(self):
        """[(action, "23:00")] for habits that aren't rules yet and that nobody said no to."""
        no, planned = self.store.get_state("habits said", []), {self._key(s["act"]) for r in self.rules.rows() for s in r["steps"] if "act" in s}
        groups, out = {}, []
        for at, action in self.store.get_state("done", []):
            groups.setdefault(self._key(action), []).append((at, action))
        for key, all_of_them in groups.items():
            if key in no or key in planned:
                continue
            minutes = [(at, (lambda d: d.hour * 60 + d.minute)(datetime.fromtimestamp(at))) for at, _ in all_of_them]
            near = lambda m, middle: abs((m - middle + 720) % 1440 - 720) <= AROUND
            middle = max((m for _, m in minutes), key=lambda c: len({datetime.fromtimestamp(at).date() for at, m in minutes if near(m, c)}))
            days = {datetime.fromtimestamp(at).date() for at, m in minutes if near(m, middle)}
            if len(days) >= OFTEN:
                offsets = sorted((m - middle + 720) % 1440 - 720 for _, m in minutes if near(m, middle))
                usual = (round((middle + offsets[len(offsets) // 2]) / 5) * 5) % 1440
                out.append((all_of_them[-1][1], f"{usual // 60:02d}:{usual % 60:02d}"))
        return out

    def offer(self, wanted):
        """After doing `wanted`: (action, time) if this is a moment to ask, at most once a day."""
        now = self.clock()
        if now - self.store.get_state("habit asked", 0) < 86400:
            return None
        keys = [self._key(a) for a in wanted]
        clock = datetime.fromtimestamp(now)
        for action, at in self.found():
            hour, minute = map(int, at.split(":"))
            if self._key(action) in keys and abs((clock.hour * 60 + clock.minute - hour * 60 - minute + 720) % 1440 - 720) <= AROUND * 2:
                self.store.set_state("habit asked", now)
                return action, at
        return None

    def answer(self, action, at, yes):
        """Make it a rule, or never ask again. Returns the rule."""
        if not yes:
            self.store.set_state("habits said", [*self.store.get_state("habits said", []), self._key(action)][-100:])
            return None
        return self.rules.add("rule", {"kind": "time", "at": at, "days": []}, [{"act": action}], "a habit of yours")
