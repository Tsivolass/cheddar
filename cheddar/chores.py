"""Whose turn it is. It goes to whoever has done the least in the last weeks, counted by how much each job weighs, and days away count against nobody."""

import re
import time
from datetime import date, datetime, timedelta

from . import CheddarError, text

WINDOW = 28                 # days that count
REMIND = 18, 21             # the hours in which the evening reminder is said, once a day
CORRECT = 600               # seconds in which "no, that was Maria" is about what was just noted
# What is a chore without somebody adding it first, so that "I did my best" stays what it was.
KNOWN = ("dishes", "trash", "recycling", "bathroom", "toilet", "kitchen", "floors", "vacuuming", "mopping", "cooking", "plants", "litter box", "dog walk", "dusting", "windows",
         "ironing", "sheets", "fridge", "oven", "washing up")
_SAME = {"rubbish": "trash", "garbage": "trash", "bins": "trash", "bin": "trash", "washing up": "dishes", "dishwasher": "dishes", "floor": "floors", "litter": "litter box",
         "cat litter": "litter box", "plant": "plants", "dog": "dog walk"}
_VERBS = {"vacuumed": "vacuuming", "hoovered": "vacuuming", "vacuum": "vacuuming", "hoover": "vacuuming", "mopped": "mopping", "mop": "mopping", "dusted": "dusting",
          "dust": "dusting", "ironed": "ironing", "iron": "ironing", "cooked": "cooking", "cook": "cooking"}
_LEAD = re.compile(r"^(?:(?:do|doing|clean(?:ing)?|wash(?:ing)?|tak(?:e|ing) out|empty(?:ing)?|water(?:ing)?|walk(?:ing)?|feed(?:ing)?|scrub(?:bing)?|tidy(?:ing)?|chang(?:e|ing)) )?"
                   r"(?:(?:the|my|our) )?")


def plain(words):
    """"taking out the rubbish" -> "trash"."""
    words = re.sub(r"\s+", " ", words.strip(" .,!?").lower())
    words = _SAME.get(words, words)
    words = _LEAD.sub("", words).strip() or words
    return _SAME.get(words, _VERBS.get(words, words))


class Chores:
    def __init__(self, jobs, done, store, kit, clock=time.time):
        self.jobs, self.done, self.store, self.kit, self.clock = jobs, done, store, kit, clock

    @property
    def today(self):
        return date.fromtimestamp(self.clock())

    # -- what there is ----------------------------------------------------------------------------------------------------------

    def rows(self):
        return sorted(self.jobs.rows(), key=lambda r: r["name"])

    def find(self, words):
        name = plain(words)
        return next((r for r in self.rows() if text.same_exact(r["name"], name) or text.same_exact(plain(r["name"]), name)), None)

    def known(self, words):
        """Is this a job in a home, or one that was added?"""
        return bool(self.find(words)) or plain(words) in KNOWN

    def add(self, words, every=None, weight=None, people=None):
        """A new job, or changes to one. Returns its row."""
        row = self.find(words)
        for name in people or ():
            self._joined(name)
        changes = {k: v for k, v in (("every", every), ("weight", weight), ("people", people)) if v is not None}
        if row:
            self.jobs.change(row["id"], **changes)
            return self.jobs.get(row["id"])
        name = plain(words)
        if not name or len(name) > 40:
            raise CheddarError("That's too long for the name of a chore.")
        if len(self.rows()) >= 40:
            raise CheddarError("That is a lot of chores. Delete some on my Tools page.")
        return self.jobs.get(self.jobs.add({"name": name, "every": 0, "weight": 1, "people": [], **changes}))

    def remove(self, number):
        return self.jobs.remove(number)

    def people(self):
        """Everybody who has a job or did one."""
        found = {}
        for name in [n for r in self.rows() for n in r["people"]] + [d["who"] for d in reversed(self.done.rows())]:
            found.setdefault(name.lower(), name)
        return list(found.values())

    def person(self, name):
        """The same name as it is already written."""
        name = name.strip(" .,")
        return next((p for p in self.people() if text.same_exact(p, name)), name[:1].upper() + name[1:])

    def _joined(self, name):
        """Remember since when somebody is part of this: nobody has to catch up on what was done before."""
        since = self.store.get_state("chore since", {})
        if name.lower() not in since:
            self.store.set_state("chore since", {**since, name.lower(): self.today.isoformat()})

    # -- away and skipping ------------------------------------------------------------------------------------------------------

    @property
    def spans(self):
        """[[name, first day, last day]] of when somebody was or is away."""
        return self.store.get_state("chore away", [])

    def away(self, name, until):
        first = self.today.isoformat()
        others = [s for s in self.spans if not (text.same_exact(s[0], name) and s[2] >= first)]
        floor = (self.today - timedelta(days=WINDOW)).isoformat()
        self.store.set_state("chore away", [s for s in others if s[2] >= floor] + [[self.person(name), first, until.isoformat()]])

    def back(self, name):
        yesterday = (self.today - timedelta(days=1)).isoformat()
        self.store.set_state("chore away", [[n, a, min(b, yesterday) if text.same_exact(n, name) else b] for n, a, b in self.spans])

    def is_away(self, name, day=None):
        day = (day or self.today).isoformat()
        return any(text.same_exact(n, name) and a <= day <= b for n, a, b in self.spans)

    def skip(self, name):
        day, names = self.store.get_state("chore skip", ["", []])
        names = names if day == self.today.isoformat() else []
        self.store.set_state("chore skip", [self.today.isoformat(), [*names, self.person(name)]])

    def skipped(self, name):
        day, names = self.store.get_state("chore skip", ["", []])
        return day == self.today.isoformat() and any(text.same_exact(n, name) for n in names)

    # -- whose turn -------------------------------------------------------------------------------------------------------------

    def recent(self, days=WINDOW):
        floor = self.clock() - days * 86400
        return [d for d in self.done.rows() if d["t"] >= floor]

    def scores(self, names):
        """What each of them has done, in points. For the days they were away, or not part of it yet, they count
        as having done as much as everybody else does."""
        rows = self.recent()
        first = min((date.fromtimestamp(d["t"]) for d in rows), default=self.today)
        days = [first + timedelta(days=n) for n in range((self.today - first).days + 1)]
        everybody = {n.lower() for n in (*self.people(), *names)}
        points = {n: sum(d["weight"] for d in rows if d["who"].lower() == n) for n in everybody}
        since = self.store.get_state("chore since", {})
        there = {n: sum(day.isoformat() >= since.get(n, "") and not self.is_away(n, day) for day in days) for n in everybody}
        usual = sum(points.values()) / max(1, sum(there.values()))
        return {n: points[n.lower()] + usual * (len(days) - there[n.lower()]) for n in names}

    def turn(self, row):
        """Whose turn this job is, or None if nobody can."""
        names = row["people"] or self.people()
        free = [n for n in names if not self.is_away(n) and not self.skipped(n)]
        if not free:
            return None
        scores = self.scores(free)
        last = {}
        for d in reversed(self.done.rows()):
            if d["chore"] == row["id"]:
                last[d["who"].lower()] = d["t"]
        return min(free, key=lambda n: (round(scores[n], 2), last.get(n.lower(), 0), names.index(n)))

    def last(self, row):
        return next((d for d in self.done.rows() if d["chore"] == row["id"]), None)

    def due(self):
        """The jobs that come back and haven't been done for long enough."""
        out = []
        for row in self.rows():
            last = self.last(row)
            if row["every"] and (last is None or (self.today - date.fromtimestamp(last["t"])).days >= row["every"]):
                out.append(row)
        return out

    # -- doing them ---------------------------------------------------------------------------------------------------------------

    def did(self, row, who):
        self._joined(self.person(who))
        return self.done.add({"chore": row["id"], "who": self.person(who), "weight": row["weight"], "t": self.clock()})

    def correct(self, who=None):
        """What was just noted was somebody else's doing, or nobody's. Returns the job, or None."""
        entry = next(iter(self.done.rows()), None)
        if not entry or self.clock() - entry["t"] > CORRECT:
            return None
        if who:
            self.done.change(entry["id"], who=self.person(who))
        else:
            self.done.remove(entry["id"])
        return self.jobs.get(entry["chore"])

    def most(self, days=WINDOW):
        """"Maria does the most: 9 points to Tsiv's 4." """
        rows = self.recent(days)
        points = {}
        for d in rows:
            points[d["who"]] = points.get(d["who"], 0) + d["weight"]
        if not points:
            return "Nobody has done a chore that I know of."
        ranked = sorted(((name if name != "You" else "you", n) for name, n in points.items()), key=lambda p: -p[1])
        if len(ranked) == 1:
            return f"Only {ranked[0][0]} so far."
        if ranked[0][1] == ranked[1][1]:
            return f"{ranked[0][0]} and {ranked[1][0]} are level."
        rest = text.join(f"{name} {n}" for name, n in ranked[1:4])
        return f"{ranked[0][0]} does the most, {ranked[0][1]} points. Then {rest}."

    # -- once a day -------------------------------------------------------------------------------------------------------------

    def tick(self):
        now = datetime.fromtimestamp(self.clock())
        if (self.store.ghost or not self.store.get_state("chore reminder", False) or not REMIND[0] <= now.hour < REMIND[1]
                or self.store.get_state("chore reminded") == self.today.isoformat() or self.kit.quiet() or self.kit.playing()):
            return
        lines = [f"{who} for the {r['name']}" for r in self.due()[:3] if (who := self.turn(r))]
        if lines:
            self.store.set_state("chore reminded", self.today.isoformat())
            self.kit.announce(f"Today it's {text.join(lines)}.")
