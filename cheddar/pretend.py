"""Pretending that somebody is home: replays a normal evening with the lights, and the TV if wanted.

Learning is off at first. While it is on, every ten minutes is noted which lamps are on, and nothing else, for four weeks. An evening is then
made of the lamps that were on at that time on at least half of the evenings like it, each run made shorter by a few minutes at both ends, so
that no two days are the same and nothing is on when it is usually off. Without a history it is a plain evening.

It starts only when nobody has been seen for a while, and ends when somebody known comes home. Nothing about it goes to a friend or a phone.
The lamps changing doesn't count as somebody being there: the guard and the presence only look for people.
"""

import logging
import math
import random
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone

from . import CheddarError, daily, when

log = logging.getLogger("cheddar")

SLOT = 10                   # minutes between two notes
KEPT_DAYS = 28
ENOUGH = 3                  # evenings before the history is trusted
GONE = 600                  # seconds with nobody there before it starts
TICK = 5
LATEST = 24 * 60 + 30       # nothing stays on after half past midnight
LONGEST = 30 * 86400
TV = "TV"


def sunset(day, lat, lon):
    """When the sun goes down there, as a local time, by the NOAA formula. Within a few minutes."""
    g = 2 * math.pi / 365 * (day.timetuple().tm_yday - 1)
    off = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g) - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    tilt = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
            - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    across = math.cos(math.radians(90.833)) / (math.cos(math.radians(lat)) * math.cos(tilt)) - math.tan(math.radians(lat)) * math.tan(tilt)
    minutes = 720 - 4 * (lon - math.degrees(math.acos(max(-1.0, min(1.0, across))))) - off
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc).astimezone() + timedelta(minutes=minutes)


def evening_of(moment):
    """(the date that the evening belongs to, minutes from its midnight): the small hours count to the day before."""
    day = (moment - timedelta(hours=4)).date()
    return day, int((moment - datetime.combine(day, datetime.min.time())).total_seconds() // 60)


def like(day, history):
    """The evenings to learn from: the same day of the week, else the same kind of day, else all. [] if too few."""
    off = lambda d: d.weekday() in (4, 5)       # Friday and Saturday evenings
    for same in (lambda d: d.weekday() == day.weekday(), lambda d: off(d) == off(day), lambda d: True):
        found = [rows for key, rows in history.items() if same(date.fromisoformat(key)) and len(rows) >= 6]
        if len(found) >= ENOUGH:
            return found
    return []


def usual_runs(evenings, lamp, first, last):
    """[(from, to)] in minutes: when the lamp was on on at least half of the evenings that were noted at that time."""
    runs = []
    for minute in range(first - first % SLOT, last, SLOT):
        noted = [rows[str(minute)] for rows in evenings if str(minute) in rows]
        if len(noted) >= ENOUGH and sum(lamp in on for on in noted) >= len(noted) / 2:
            if runs and runs[-1][1] == minute:
                runs[-1][1] = minute + SLOT
            else:
                runs.append([minute, minute + SLOT])
    return runs


def evening(day, lamps, history, sun, tv=False):
    """[(lamp, from, to)] for that evening, in minutes from its midnight. `sun`: the minute at which it sets."""
    chance = random.Random(day.toordinal())
    first = max(sun - 30, 12 * 60)
    evenings = like(day, history)
    out = []
    if evenings:
        for lamp in [*lamps, *([TV] if tv else [])]:
            for start, end in usual_runs(evenings, lamp, first, LATEST):
                start, end = max(start, first) + chance.randint(0, 14), min(end, LATEST) - chance.randint(0, 14)
                if end - start >= SLOT:
                    out.append((lamp, start, end))
        return out
    plain = [(max(sun, 17 * 60 + 30), 23 * 60), (20 * 60 + 15, 22 * 60), (21 * 60 + 30, 22 * 60 + 45)]
    if tv:
        out.append((TV, 20 * 60 + 15 + chance.randint(-10, 10), 22 * 60 + 40 + chance.randint(-15, 15)))
    for lamp, (start, end) in zip(lamps, plain):
        start, end = max(start, sun) + chance.randint(0, 20), end + chance.randint(-20, 25)
        if end - start >= SLOT:
            out.append((lamp, start, end))
    return out


def until(words, now):
    """The moment meant by "until sunday" or "for three days". None if it says none."""
    words = words.strip()
    if words.startswith("for "):
        found = re.fullmatch(when.SPAN, words[4:])
        return now + timedelta(seconds=when.span(words[4:])) if found else None
    words = re.sub(r"^(?:until|till) (?:next |this |the )?", "", words)
    end = lambda d: datetime.combine(d, datetime.max.time().replace(microsecond=0))
    if words in ("tomorrow", "tonight"):
        return end(now.date() + timedelta(days=1)) if words == "tomorrow" else datetime.combine(now.date() + timedelta(days=1), datetime.min.time()) + timedelta(hours=4)
    if words in when.DAYS:
        return end(now.date() + timedelta(days=(when.DAYS.index(words) - now.weekday()) % 7 or 7))
    if re.search("|".join(daily.MONTHS), words) and re.search(r"\d|first|second|third|th\b", words):
        found = daily.day_of(words)
        if found:
            day = date(now.year, int(found[:2]), 1) + timedelta(days=int(found[3:]) - 1)
            return end(day if day >= now.date() else day.replace(year=day.year + 1))
    return None


class Pretend:
    def __init__(self, a, kit, clock=time.time):
        self.a, self.store, self.kit, self.clock = a, a.store, kit, clock
        self.applied = None             # what it last switched on: {names}. None: not switched anything yet
        self.last_there = clock()
        self.noted = 0.0
        self.trouble = ""
        self.stopping, self.thread = threading.Event(), None

    @property
    def state(self):
        return self.store.get_state("pretend", {})

    @property
    def lights(self):
        return self.a.hands and self.a.hands.lights

    def lamps(self):
        """The names of the lamps it may use: those chosen on the page, or all."""
        chosen = self.store.get_state("pretend lamps", [])
        names = [lamp.name for lamp in self.lights.all()] if self.lights else []
        return [n for n in names if not chosen or n in chosen]

    @property
    def tv(self):
        return bool(self.a.hands and self.a.hands.tv.known and self.store.get_state("pretend tv", False))

    @property
    def learning(self):
        return self.store.get_state("pretend learn", False)

    def learn(self, on):
        self.store.set_state("pretend learn", bool(on))
        if not on:
            self.store.set_state("pretend days", {})

    def begin(self, end=None):
        """Get ready. It starts when everybody has left."""
        if not self.lamps() and not self.tv:
            raise CheddarError("I have no lights to do it with. Add them on the Control page.")
        now = self.clock()
        self.applied, self.last_there = None, now
        self.store.set_state("pretend", {"until": min(end.timestamp() if end else now + LONGEST, now + LONGEST), "started": 0})

    def end(self, switch_off=True):
        """`switch_off`: also switch off what I switched on. Not when somebody has come home to it."""
        state = self.state
        if not state:
            return False
        self.store.set_state("pretend", {})
        self.applied = None
        if switch_off:
            for name in state.get("lit", ()):
                self._switch(name, False)
        return True

    def forget(self):
        self.end(switch_off=False)
        for key, empty in (("pretend days", {}), ("pretend lamps", []), ("pretend tv", False), ("pretend learn", False)):
            self.store.set_state(key, empty)

    def plan(self, now=None):
        """[(name, from, to)] for this evening, in minutes from its midnight."""
        day, _ = evening_of(datetime.fromtimestamp(now or self.clock()))
        city = self.store.get_state("city", {})
        sun = 19 * 60
        if city.get("at"):
            down = sunset(day, *city["at"]).replace(tzinfo=None)
            sun = int((down - datetime.combine(day, datetime.min.time())).total_seconds() // 60)
        return evening(day, self.lamps(), self.store.get_state("pretend days", {}), sun, self.tv)

    # -- noting the lights -----------------------------------------------------------------------------------------------------

    def note(self, now):
        """Which lamps are on. Only times and names, for four weeks."""
        if not self.learning or self.store.ghost or self.state.get("started") or not self.lights or now - self.noted < SLOT * 60:
            return
        lamps = self.lights.all(fresh=True)
        if not lamps:
            return
        on = []
        for lamp in lamps:
            if lamp.system == "wiz":        # these don't say it in the list
                try:
                    lamp.on = bool(self.lights._wiz(self.lights.known["wiz"]["lamps"][lamp.id]["address"], "getPilot", {}).get("state"))
                except (OSError, KeyError):
                    continue
            if lamp.on:
                on.append(lamp.name)
        if self.a.hands.tv.known and self.a.hands.tv.is_on:
            on.append(TV)
        self.noted = now
        day, minute = evening_of(datetime.fromtimestamp(now))
        days = self.store.get_state("pretend days", {})
        days.setdefault(day.isoformat(), {})[str(minute - minute % SLOT)] = on
        oldest = (day - timedelta(days=KEPT_DAYS)).isoformat()
        self.store.set_state("pretend days", {k: v for k, v in days.items() if k > oldest})

    # -- doing it --------------------------------------------------------------------------------------------------------------

    def _rooms(self):
        return self.a.house.rooms if self.a.house else []

    def _idle(self):
        return self.a.hands.computer.idle() if self.a.hands else None

    def _somebody(self):
        idle = self._idle()
        return any(r.presence.here or r.people for r in self._rooms()) or idle is not None and idle < GONE

    def _came_home(self):
        """A known face, or somebody at this computer. Without any known faces, anybody: I can't tell them apart."""
        idle = self._idle()
        if idle is not None and idle < 60 or any(r.recognised for r in self._rooms()):
            return True
        return not self.store.faces() and any(r.presence.here and r.lit for r in self._rooms())

    def tick(self):
        now = self.clock()
        self.note(now)
        state = self.state
        if not state or self.store.ghost:
            return
        if now >= state["until"]:
            self.end()
        elif not state["started"]:
            if self._somebody():
                self.last_there = now
            if now - self.last_there >= GONE:
                self.store.set_state("pretend", {**state, "started": now})
                self._apply(now)
        elif self._came_home():
            self.end(switch_off=False)
            self.kit.note("Somebody came home, so I stopped pretending.")
        else:
            self._apply(now)

    def _apply(self, now):
        _, minute = evening_of(datetime.fromtimestamp(now))
        wanted = {name for name, start, end in self.plan(now) if start <= minute < end}
        first = self.applied is None
        applied = set(self.state.get("lit", ()))
        for name in [*self.lamps(), *([TV] if self.tv else [])]:
            on = name in wanted
            if (on != (name in applied) or first and name != TV) and self._switch(name, on):
                applied = applied | {name} if on else applied - {name}
            state = self.state
            if not state:       # stopped while a lamp took its time
                if on:
                    self._switch(name, False)
                return
            if state.get("lit") != sorted(applied):
                self.store.set_state("pretend", {**state, "lit": sorted(applied)})
        self.applied = applied

    def _switch(self, name, on):
        try:
            if name == TV:
                (self.a.hands.tv.on if on else self.a.hands.tv.off)()
            else:
                self.lights.set(name, on=on)
            return True
        except CheddarError as error:
            if str(error) != self.trouble:      # once, and only written down
                self.trouble = str(error)
                self.kit.note(str(error))
            return False

    def start(self):
        self.stopping.clear()
        self.thread = threading.Thread(target=self._run, name="pretend", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        while not self.stopping.wait(TICK):
            try:
                self.tick()
            except Exception:       # a lamp that doesn't answer must not end the evening
                log.exception("pretending that somebody is home failed")
