"""Where the owner's phones are: places, how long the way there takes, when to leave, and what the guard can do with it.

A phone only tells it once GPS is switched on in Cheddar's app, and it goes over the phone's own line to this computer and nowhere else:
not to a friend's Cheddar, not to Claude, not into a log file. Kept are places with a name and how many minutes a way took.
The path itself isn't, and where a phone is now is forgotten when Cheddar stops.
"""

import logging
import math
import re
import statistics
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from . import CheddarError, maplinks, text, tools, when
from .commands import ROUTES
from .store import GhostModeError
from .tools import sentences

log = logging.getLogger("cheddar")
EARLY, early = sentences()

SHARING = "gps phones"          # state of the store: {id: True} for the phones that tell where they are
SWITCHES = {"guard": "gps guard", "near": "gps near", "call": "gps call", "face": "gps face"}      # what the page can switch on: all of them start off
ARMED = "gps armed"             # the guard is on because everybody left, so coming home ends it
HOME = "home"
RADIUS, BESIDE = 150, 75        # metres: this near is at a place, and this much farther is away from it
VAGUE = 250                     # a phone that is less sure than that doesn't say anything about places
STAYS, SETTLED = 90, 480        # seconds in a place until it isn't only passed, and in an unknown one until that must be where they wanted to go
FRESH, NEAR_FRESH = 900, 300
FAR = 500
SLACK, WARN = 5, 10             # minutes: earlier than it has to be, and told before that
LONGEST = 12 * 60               # minutes: what takes longer wasn't one way
EVERY = 15


def metres(a, b):
    """Between two (latitude, longitude)."""
    (p, q), (r, s) = ([math.radians(x) for x in one] for one in (a, b))
    h = math.sin((r - p) / 2) ** 2 + math.cos(p) * math.cos(r) * math.sin((s - q) / 2) ** 2
    return 12_742_000 * math.asin(min(1.0, math.sqrt(h)))


def spoken(minutes):
    minutes = max(1, round(minutes))
    if minutes < 60:
        return text.pluralize(minutes, "minute")
    hours, rest = divmod(minutes, 60)
    return text.pluralize(hours, "hour") + (f" and {text.pluralize(rest, 'minute')}" if rest else "")


def distance(far):
    return f"about {round(far, -1 if far < 95 else -2):.0f} metres" if far < 950 else f"about {far / 1000:.0f} kilometres"


def plain(name):
    """How a place is kept: "Daphne's house" and "my friend Daphne's" are both daphne."""
    name = text.strip_article(re.sub(r"\s+", " ", name.replace("\u2019", "'")).strip(" .,!?").lower())
    name = re.sub(r"(?<=[^\W\d]{2})'s?(?: (?:house|place|home|flat|apartment))?$|(?<='s) (?:house|place|home|flat|apartment)$", "", name)
    return re.sub(r"^(?:my )?friend ", "", name)[:40]


def at(name):
    """'at home', "at Daphne's", 'at the gym'. `name` as it is kept."""
    return "at " + to(name) if name != HOME else "at home"


def to(name):
    """'home', "Daphne's", 'the gym', 'work'"""
    if name in (HOME, "work", "school", "university", "uni", "church"):
        return name
    return name if name.endswith("'s") else f"the {name}"


@dataclass
class Spot:
    """Where one phone is."""
    lat: float
    lon: float
    accuracy: float
    at: float
    place: str = ""             # a name, or "" on the way or somewhere else
    maybe: tuple = ()           # (place, since when): there, but it may only be passed
    outside: float = 0.0        # when it was first outside of `place`
    left: tuple = ()            # (from where, when, latitude, longitude)
    still: tuple = ()           # (latitude, longitude, since when)
    heading: str = ""           # where they said they are going

    @property
    def where(self):
        return self.lat, self.lon


class Whereabouts:
    def __init__(self, a, kit, clock=time.time):
        self.a, self.kit, self.clock = a, kit, clock
        self.places, self.ways, self.plans = (tools.Shelf(a.store, k) for k in ("place", "way", "leaving"))
        self.spots, self.lock = {}, threading.RLock()
        self.handled = False        # for this time that everybody is away, the guard was switched on or off already
        self.warned = -1e9
        self.trips = None           # onthego.py, which hears of every arrival
        self.stopping, self.thread = threading.Event(), None
        if a.tools.phones:
            a.tools.phones.lines.heard.update({"where": self._told, "gps": self._switched})

    def start(self):
        self.thread = threading.Thread(target=self._run, name="whereabouts", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        while not self.stopping.wait(EVERY):
            try:
                self.tick()
            except Exception as error:      # without the words: they can say where somebody is
                log.error("places had a problem: %s", type(error).__name__)

    # -- what the phones tell ---------------------------------------------------------------------------------------------------------

    def sharing(self):
        """The ids of the phones that tell where they are."""
        known = self.a.tools.phones.lines.known() if self.a.tools.phones else {}
        return [i for i in self.a.store.get_state(SHARING, {}) if i in known]

    def _switched(self, line, said):
        self.share(line.id, said.get("on") in (True, "true"))

    def share(self, number, on):
        with self.lock:
            rows = self.a.store.get_state(SHARING, {})
            if on != (number in rows):
                self.a.store.set_state(SHARING, {**rows, number: True} if on else {i: True for i in rows if i != number})
            if not on:
                self.spots.pop(number, None)

    def _told(self, line, said):
        try:
            lat, lon, accuracy, moment = (float(said.get(k)) for k in ("lat", "lon", "accuracy", "at"))
        except (TypeError, ValueError):
            return
        if all(map(math.isfinite, (lat, lon, accuracy, moment))) and abs(lat) <= 90 and abs(lon) <= 180 and line.id in self.a.store.get_state(SHARING, {}):
            self.seen(line.id, lat, lon, max(1.0, accuracy), moment)

    def seen(self, number, lat, lon, accuracy, moment):
        """A phone is here. It can tell so late, after it had no connection."""
        now = self.clock()
        if self.a.store.ghost or accuracy > VAGUE or not now - 86_400 < moment:
            return
        moment = min(moment, now)
        try:
            with self.lock:
                spot = self.spots.get(number)
                if spot is None:
                    spot = self.spots[number] = Spot(lat, lon, accuracy, moment)
                    place = self._at(spot.where, accuracy)
                    spot.place, spot.still = place, (lat, lon, moment)
                elif moment > spot.at:
                    spot.lat, spot.lon, spot.accuracy, spot.at = lat, lon, accuracy, moment
                    self._move(number, spot)
                if self.trips:
                    self.trips.moved(number, spot)
            self._guard()
        except GhostModeError:
            pass

    def _place(self, name):
        name = plain(name)
        rows = self.places.rows()
        return next((r for r in rows if plain(r["name"]) == name), None) or next(
            (r for r in rows if r["name"] == text.sounds_like(name, [r["name"] for r in rows])), None)

    def _at(self, where, accuracy=0.0):
        """The name of the nearest place that this is in, or ""."""
        found = min(((metres(where, (r["lat"], r["lon"])) - min(accuracy, 50), r["name"]) for r in self.places.rows()), default=(1e9, ""))
        return found[1] if found[0] <= RADIUS else ""

    def _move(self, number, spot):
        if metres(spot.where, spot.still[:2]) > max(120, spot.accuracy):
            spot.still = (spot.lat, spot.lon, spot.at)
        row = self._place(spot.place) if spot.place else None
        if spot.place and (row is None or metres(spot.where, (row["lat"], row["lon"])) > RADIUS + BESIDE + min(spot.accuracy, 100)):
            if row and not spot.outside:        # one look is no proof: indoors, phones jump
                spot.outside = spot.at
                return
            spot.left = (spot.place, spot.outside or spot.at, *((row["lat"], row["lon"]) if row else spot.where))
            spot.place, spot.outside, spot.maybe = "", 0.0, ()
            self._gone(number, spot)
        elif spot.place:
            spot.outside = 0.0
            return
        here = self._at(spot.where, spot.accuracy)
        if not here:
            spot.maybe = ()
        elif not spot.maybe or spot.maybe[0] != here:
            spot.maybe = (here, spot.at)
        self._settle(number, spot, spot.at)

    def _settle(self, number, spot, now):
        """Did they arrive?"""
        if spot.place:
            return
        if spot.maybe and now - spot.maybe[1] >= STAYS:
            self._arrive(number, spot, *spot.maybe)
        elif spot.heading and not self._place(spot.heading) and spot.left and now - spot.still[2] >= SETTLED and metres(spot.still[:2], spot.left[2:]) > 400:
            name = spot.heading         # they never told me where it is, but this is where they stopped
            self.places.add({"name": name, "lat": spot.still[0], "lon": spot.still[1]})
            self._arrive(number, spot, name, spot.still[2], " I'll remember that place.")

    def _gone(self, number, spot):
        now = spot.left[1]
        for row in self.plans.rows():
            if row["phone"] in ("", number) and self.leave_at(row) - now < 2700:
                self._done(row)
        if self.trips:
            self.trips.left(number, spot.left[0])

    def _arrive(self, number, spot, name, moment, more=""):
        said, minutes = "", (moment - spot.left[1]) / 60 if spot.left else 0
        if spot.left and spot.left[0] != name and 1 <= minutes <= LONGEST:
            self.ways.add({"from": spot.left[0], "to": name, "minutes": round(minutes, 1), "began": spot.left[1]})
            if spot.heading == name:
                said = f"{'You got' if name == HOME else 'You got to'} {to(name)} in {spoken(minutes)}.{more}"
        spot.place, spot.maybe, spot.outside, spot.left, spot.heading = name, (), 0.0, (), ""
        if said:
            self._tell(said, aloud=name == HOME)
        if self.trips:
            self.trips.arrived(number, name)

    def _tell(self, words, aloud=True):
        if aloud:
            self.kit.announce(words)
        else:
            self.kit.note(f"cheddar: {words}")
        self.kit.alert(words, "pocket")

    # -- whose phone it is ----------------------------------------------------------------------------------------------------------------

    def _mine(self, who=""):
        """The id of somebody's phone: by its name, or the only one there is. Whoever types is the owner."""
        phones = self.sharing()
        known = self.a.tools.phones.lines.known() if phones else {}
        who = who or self.a.store.get_state("owner", "")
        named = [i for i in phones if who and re.match(rf"{re.escape(who)}\b", known[i]["name"], re.I)]
        return named[0] if named else phones[0] if len(phones) == 1 else ""

    def spot(self, who="", fresh=FRESH):
        """(id, Spot) of somebody's phone, with a sentence as the error if that isn't known."""
        if not self.sharing():
            raise CheddarError("I don't know where your phone is. Switch on GPS in my app, under Places.")
        number = self._mine(who)
        if not number:
            raise CheddarError("I don't know which phone is yours. On the Tools page, name it like Tsiv's phone, with your own name.")
        spot = self.spots.get(number)
        if spot is None or self.clock() - spot.at > fresh:
            self._ask(number)
            spot = self.spots.get(number)
        if spot is None or self.clock() - spot.at > fresh:
            raise CheddarError("I can't tell where your phone is right now.")
        return number, spot

    def _ask(self, number, seconds=8.0):
        """Ask a phone where it is now, and wait a little for the answer."""
        line = next((n for n in self.a.tools.phones.lines.here() if n.id == number), None)
        if not line:
            return
        before = self.spots[number].at if number in self.spots else 0.0
        line.tell("where")
        end = time.monotonic() + seconds
        while time.monotonic() < end and not self.stopping.is_set():
            if number in self.spots and self.spots[number].at > before:
                return
            time.sleep(0.1)

    # -- places and ways -------------------------------------------------------------------------------------------------------------------

    def save(self, name, who="", number=None):
        """This place is called that. Returns what to say."""
        name = self._as_name(name)
        if number is None:
            number, spot = self.spot(who, NEAR_FRESH)
        else:
            spot = self.spots.get(number)
            if spot is None:
                raise CheddarError("I can't tell where that phone is right now.")
        with self.lock:
            here, row, called = self._at(spot.where, spot.accuracy), self._place(name), self._called(name)
            if here and (row is None or here != row["name"]):
                raise CheddarError(f"This is where {to(here)} is already." if here != HOME else "You're at home.")
            if row:
                self.places.change(row["id"], lat=spot.lat, lon=spot.lon)
                called = row["name"]
            else:
                self.places.add({"name": called, "lat": spot.lat, "lon": spot.lon})
            if spot.heading and plain(spot.heading) == name:
                spot.heading = called
            took = self.clock() - spot.left[1] if spot.left and spot.heading == called else 0
            if spot.place != called:
                self._arrive_quietly(number, spot, called)
        return f"Okay, this is {to(called)}." + (f" It took you {spoken(took / 60)}." if took >= 60 else "")

    def _arrive_quietly(self, number, spot, name):
        minutes = (self.clock() - spot.left[1]) / 60 if spot.left else 0
        if spot.left and spot.left[0] != name and 1 <= minutes <= LONGEST and spot.heading == name:
            self.ways.add({"from": spot.left[0], "to": name, "minutes": round(minutes, 1), "began": spot.left[1]})
        spot.place, spot.maybe, spot.outside, spot.left, spot.heading = name, (), 0.0, (), ""
        if self.trips:
            self.trips.arrived(number, name)

    def near(self, where):
        """'at the gym', 'about 300 metres from the gym', or "" if I know no place around there."""
        found = min(((metres(where, (r["lat"], r["lon"])), r["name"]) for r in self.places.rows()), default=(1e9, ""))
        return at(found[1]) if found[0] <= RADIUS else f"{distance(found[0])} from {to(found[1])}" if found[0] < 50_000 else ""

    def _as_name(self, name):
        if re.search(r"['\u2019]s\b", name):
            self.person(plain(name))
        name = plain(name)
        if not name or not re.search(r"\w", name):
            raise CheddarError("That needs a name.")
        return name

    def save_link(self, name, link):
        """A place where nobody has to be: from a link to a map, or its two numbers. Returns what to say."""
        name, there = self._as_name(name), maplinks.where(link)
        with self.lock:
            here, row = self._at(there), self._place(name)
            if here and (row is None or here != row["name"]):
                raise CheddarError(f"This is where {to(here)} is already.")
            called = row["name"] if row else self._called(name)
            if row:
                self.places.change(row["id"], lat=there[0], lon=there[1])
            else:
                self.places.add({"name": called, "lat": there[0], "lon": there[1]})
            home = self._place(HOME)
        far = f", {distance(metres(there, (home['lat'], home['lon'])))} from home" if home and called != HOME else ""
        return f"Okay, I know where {to(called)} is{far}." + ("" if self.sharing() else " Switch on GPS in my app, so that I notice when you get there.")

    def _called(self, name):
        """How a place that is new is kept: with 's if it is somebody's."""
        return text.capitalize(name) + "'s" if name in self.names or self.a._friendly(name) else name

    names = frozenset()

    def person(self, name):
        """From now on this is a name, so the place is "Daphne's" and not "the daphne"."""
        self.names = self.names | {name}

    def forget_place(self, row):
        with self.lock:
            self.places.remove(row["id"])
            for w in self.ways.rows():
                if row["name"] in (w["from"], w["to"]):
                    self.ways.remove(w["id"])
            for p in self.plans.rows():
                if p["to"] == row["name"]:
                    self.plans.remove(p["id"])
            for s in self.spots.values():
                if s.place == row["name"]:
                    s.place = ""

    def takes(self, name, start=HOME, moment=None):
        """(usual minutes, minutes that are nearly always enough, how it is known: "often", "once", "back" or "guess"), or None."""
        moment = datetime.fromtimestamp(self.clock() if moment is None else moment)
        rows = self.ways.rows()
        there = [w for w in rows if (w["from"], w["to"]) == (start, name)]
        way, found = ("often" if len(there) > 1 else "once"), there
        if not found:
            way, found = "back", [w for w in rows if (w["from"], w["to"]) == (name, start)]
        if found:
            alike = []
            for w in found:
                then = datetime.fromtimestamp(w["began"])
                apart = abs((then.hour * 60 + then.minute) - (moment.hour * 60 + moment.minute))
                if min(apart, 1440 - apart) <= 90 and (then.weekday() >= 5) == (moment.weekday() >= 5):
                    alike.append(w)
            took = sorted(w["minutes"] for w in (alike if len(alike) > 2 else found)[:20])
            return statistics.median(took), took[min(len(took) - 1, math.ceil(len(took) * 0.8))], way
        a, b = self._place(start), self._place(name)
        return self._guess((a["lat"], a["lon"]), (b["lat"], b["lon"])) if a and b else None

    @staticmethod
    def _guess(a, b):
        """By car, from nothing but the distance."""
        km = metres(a, b) / 1000 * 1.35
        minutes = 4 + km / (25 if km < 6 else 40 if km < 25 else 75) * 60
        return minutes, minutes * 1.25, "guess"

    def from_here(self, number, name, moment=None):
        """The same, from where a phone is now."""
        spot, row = self.spots.get(number), self._place(name)
        if not spot or self.clock() - spot.at > 3600 or spot.place:
            return self.takes(name, spot.place if spot and spot.place != name else HOME, moment)
        return self._guess(spot.where, (row["lat"], row["lon"])) if row else None

    # -- going there -----------------------------------------------------------------------------------------------------------------------

    def going(self, name, who=""):
        """They are on their way. Returns what to say."""
        number, spot = self.spot(who)
        with self.lock:
            row = self._place(name)
            name = row["name"] if row else self._called(plain(name))
            if spot.place == name:
                return f"You're {at(name)} already."
            spot.heading = name
            if not spot.place and not spot.left:
                spot.left = ("", self.clock(), *spot.where)
            found = self.from_here(number, name) if row else None
        usual = "" if not found else f" It {'should take' if found[2] == 'guess' else 'usually takes' if found[2] == 'often' else 'took'} about {spoken(found[0])}{' last time' if found[2] == 'once' else ''}."
        return f"Okay, I'll time it.{usual}" + ("" if row else f" I don't know where that is yet, so say I'm {at(name)} when you're there.")

    def plan(self, name, moment=None, clock=None, days=(), who=""):
        """Tell them when to leave, to be there at a moment, or at "20:00" on these days of the week."""
        row = self._place(name)
        if not row:
            raise CheddarError(f"I don't know where {to(self._called(plain(name)))} is yet. Say I'm there once you are.")
        number = self._mine(who)
        for old in self.plans.rows():
            if old["to"] == row["name"] and bool(old["days"]) == bool(days):
                self.plans.remove(old["id"])
        self.plans.add({"to": row["name"], "there": moment or 0, "clock": clock or "", "days": list(days), "phone": number, "warned": 0, "skip": 0})
        plan = self.plans.rows()[0]
        leaves, found = self.leave_at(plan), self._way(plan)
        if not found:
            self.plans.remove(plan["id"])
            raise CheddarError("I don't know how long that takes yet. Go there once with GPS on, or say: it takes 20 minutes to get to " + to(row["name"]) + ".")
        guess = "I guess it takes" if found[2] == "guess" else "It takes"
        if leaves <= self.clock():
            self.plans.remove(plan["id"])
            return f"{guess} about {spoken(found[0])}, so leave now."
        return f"{guess} about {spoken(found[0])}, so I'll tell you to leave {self._when(leaves)}."

    def _when(self, moment):
        then, now = datetime.fromtimestamp(moment), datetime.fromtimestamp(self.clock())
        day = (then.date() - now.date()).days
        return f"at {text.clock(then)}" + ("" if day == 0 else " tomorrow" if day == 1 else f" on {then:%A}")

    def there_at(self, plan):
        """When they want to be there: the next time, if it comes back."""
        if not plan["days"]:
            return plan["there"]
        now = datetime.fromtimestamp(max(self.clock(), plan["skip"]))
        hour, minute = map(int, plan["clock"].split(":"))
        for d in range(9):
            then = (now + timedelta(days=d)).replace(hour=hour, minute=minute, second=0, microsecond=0)
            if then > now and then.weekday() in plan["days"]:
                return then.timestamp()
        return now.timestamp() + 1e6

    def _way(self, plan):
        return self.from_here(plan["phone"], plan["to"], self.there_at(plan)) or self.takes(plan["to"], HOME, self.there_at(plan))

    def leave_at(self, plan):
        found = self._way(plan)
        return self.there_at(plan) - ((found[1] if found else 30) + SLACK) * 60

    def usual_time(self, name):
        """(hour, minute) at which they usually set off for a place, or None."""
        began = [datetime.fromtimestamp(w["began"]) for w in self.ways.rows() if w["to"] == name and w["began"]]
        today = [b for b in began if b.weekday() == datetime.fromtimestamp(self.clock()).weekday()]
        found = [b.hour * 60 + b.minute for b in (today if len(today) > 1 else began)[:10]]
        return divmod(int(statistics.median(found)), 60) if found else None

    def _done(self, plan):
        """This time is over: also for one that comes back, until the next day."""
        if plan["days"]:
            self.plans.change(plan["id"], skip=self.there_at(plan), warned=0)
        else:
            self.plans.remove(plan["id"])

    def tick(self):
        now = self.clock()
        if self.a.store.ghost:
            return
        with self.lock:
            for number, spot in list(self.spots.items()):
                line = self.a.tools.phones and any(n.id == number for n in self.a.tools.phones.lines.here())
                if line and now - spot.at < FRESH:
                    self._settle(number, spot, now)
            said = []
            for plan in self.plans.rows():
                spot, there = self.spots.get(plan["phone"]), self.there_at(plan)
                if spot and spot.place == plan["to"] and there - now < 7200 or not plan["days"] and there < now - 60:
                    self._done(plan)
                    continue
                left = (self.leave_at(plan) - now) / 60
                if left <= 0:
                    said.append(f"Time to leave for {to(plan['to'])}, to be there at {text.clock(datetime.fromtimestamp(there))}." if plan["to"] != HOME else "Time to go home.")
                    self._done(plan)
                elif left <= WARN and not plan["warned"]:
                    said.append(f"In {spoken(left)} you have to leave for {to(plan['to'])}.")
                    self.plans.change(plan["id"], warned=1)
        for words in said:
            self._tell(words)
        self._guard()
        self._face(now)

    # -- another layer for the guard ----------------------------------------------------------------------------------------------------------

    def on(self, which):
        return bool(self.a.store.get_state(SWITCHES[which], False))

    def switch(self, which, on):
        if on and not self._place(HOME):
            raise CheddarError("Tell me where home is first: open Places in my app while you're at home.")
        self.a.store.set_state(SWITCHES[which], on)
        if which == "guard" and not on:
            self.a.store.set_state(ARMED, False)

    def _away(self, spot, by=0):
        home = self._place(HOME)
        return bool(home) and spot.place != HOME and not (spot.maybe and spot.maybe[0] == HOME) and metres(spot.where, (home["lat"], home["lon"])) > max(RADIUS + BESIDE, by)

    def everyone_away(self):
        """Is every phone that tells where it is away from home? One that was never heard counts as at home."""
        phones = self.sharing()
        return bool(phones) and all(i in self.spots and self._away(self.spots[i]) for i in phones)

    def _guard(self):
        """On when all phones have left and I see nobody, off when the first is back."""
        store, routines = self.a.store, self.a.routines
        if not self.on("guard"):
            return
        if not self.everyone_away():
            self.handled = False
            if store.get_state(ARMED, False) and any(i in self.spots and self.spots[i].place == HOME for i in self.sharing()):
                store.set_state(ARMED, False)
                if store.get_state("guard", False):
                    store.set_state("guard", False)
                    self.kit.note("cheddar: Your phone is home, so the guard is off.")
            return
        if self.handled:
            return
        if store.get_state("guard", False):
            self.handled = True
            return
        if self.a.house and routines and routines._seen_names(self.clock())[0]:
            return          # somebody I know is there, without a phone
        self.handled = True
        store.set_state("guard", True)
        store.set_state(ARMED, True)
        self._tell("Everyone left, so the guard is on.", aloud=False)

    def calls(self):
        """Should the phone ring when the guard sees somebody?"""
        return self.on("call") and self.everyone_away()

    def doubt(self, name):
        """The owner's face is at home, but their phone is surely somewhere else: where, or ""."""
        if not self.on("face") or name != self.a.store.get_state("owner", ""):
            return ""
        spot = self.spots.get(self._mine(name))
        if not spot or self.clock() - spot.at > FRESH or not self._away(spot, FAR):
            return ""
        return at(spot.place) if spot.place else "on the way"

    def _face(self, now):
        owner = self.a.store.get_state("owner", "")
        if not owner or not self.a.house or now - self.warned < 1800 or not self.a.house.seen_lately(owner):
            return
        where = self.doubt(owner)
        if where:
            self.warned = now
            self.kit.alert(f"I see {text.capitalize(owner)}'s face at home, but {text.capitalize(owner)}'s phone is {where}. Until it's back I don't trust the face alone.", "pocket")

    def need_near(self):
        """Raises a CheddarError unless a phone is near home right now."""
        if not self.on("near"):
            return
        home = self._place(HOME)
        for number in self.sharing():
            if number not in self.spots or self.clock() - self.spots[number].at > 60:
                self._ask(number)
            spot = self.spots.get(number)
            if home and spot and self.clock() - spot.at < NEAR_FRESH and metres(spot.where, (home["lat"], home["lon"])) <= RADIUS + BESIDE + min(spot.accuracy, 100):
                return
        raise CheddarError("I only unlock while your phone is near home, and it isn't, or I can't tell.")

    # -- for the page --------------------------------------------------------------------------------------------------------------------------

    def state(self):
        now, known = self.clock(), self.a.tools.phones.lines.known() if self.a.tools.phones else {}
        phones = []
        for i, r in known.items():
            spot = self.spots.get(i)
            phones.append({"id": i, "name": r["name"], "gps": i in self.sharing(), "where": "" if not spot else at(spot.place) if spot.place else f"on the way to {to(spot.heading)}" if spot.heading else "out",
                           "seen": text.humanize(spot.at, now) if spot else "", "since": spot.left[1] if spot and spot.left and not spot.place else 0})
        places = []
        for r in sorted(self.places.rows(), key=lambda r: (r["name"] != HOME, r["name"].lower())):
            found = self.takes(r["name"]) if r["name"] != HOME else None
            places.append({"id": r["id"], "name": text.capitalize(r["name"]), "lat": r["lat"], "lon": r["lon"], "takes": f"{'About' if found[2] == 'guess' else 'Usually'} {spoken(found[0])} from home" if found else "",
                           "times": sum(r["name"] in (w["from"], w["to"]) for w in self.ways.rows())})
        plans = [{"id": p["id"], "to": text.capitalize(to(p["to"])), "leave": self._when(self.leave_at(p)), "at": text.clock(datetime.fromtimestamp(self.there_at(p))), "again": bool(p["days"])}
                 for p in sorted(self.plans.rows(), key=self.there_at)]
        return {"phones": phones, "places": places, "plans": plans, "switches": {k: self.on(k) for k in SWITCHES}, "home": bool(self._place(HOME))}


# -- what can be said ------------------------------------------------------------------------------------------------------------------------------


def _part(self):
    if self.tools.whereabouts is None:
        raise CheddarError("I can't do that in this mode.")
    return self.tools.whereabouts


def _whose(voice):
    return voice.name if voice else ""


HOUSE = r"(?:house|place|home|flat|apartment)"
_GO = r"(?:i(?:'m| am)|we(?:'re| are)) (?:going|heading|driving|walking|cycling|on (?:my|our) way|off|leaving)(?: (?:over|out|back))?(?: now)?"
_TIMED = r"(?:,? (?:so |and |please )*(?:mark|time|count|measure|track|clock|note|see) (?:it|me|how (?:long|many minutes) (?:it takes|i need)(?: me)?|the (?:time|minutes|trip|way)|my (?:time|trip)))"
_THERE = r"(?:be|arrive|get|get there)"


def _is_a_place(self, part, name, asked=False):
    """Is that a place, and not "I'm going to sleep"? Known ones are, somebody's are, and whatever they asked me to time."""
    if part._place(name):
        return True
    owned = re.search(rf"[^\W\d]{{2,}}'s(?: {HOUSE})?$", name.strip())
    first = re.escape(plain(name))
    if owned:
        part.person(plain(name))
        return True
    if re.search(rf"\b(?:to|for|at)\s+{first}\b", self._said, re.I) and any(w[:1].isupper() for w in re.findall(rf"\b{first}\b", self._said, re.I)):
        part.person(plain(name))
        return True
    return asked


def _moment(part, words):
    """(moment, "HH:MM", days) of "at 8", "tomorrow at 8" or "at 9 every weekday"."""
    now = datetime.fromtimestamp(part.clock())
    days = re.search(when.SOME_DAYS, words)
    at_ = re.search(rf"(?:at|by|for|before) (?P<c>{when.CLOCK})", words) or re.search(rf"(?P<c>{when.CLOCK})", re.sub(when.SOME_DAYS, "", words))
    if not at_:
        return None
    if days:
        return 0, when.usual(at_["c"]), when.days_of(days[0])
    day = re.search(when.ONE_DAY, words)
    then = when.next_time(at_["c"], now, re.sub(r"^(?:on|next|this) ", "", day[0]) if day else None)
    return (then.timestamp(), "", ()) if then else None


_WHEN = rf"(?P<when>(?:(?:{when.ONE_DAY}|{when.SOME_DAYS}),? )?(?:at|by|for|before) {when.CLOCK}(?: (?:{when.ONE_DAY}|{when.SOME_DAYS}))?)"


@early(rf"{_GO} (?:to |for )?(?:see |visit )?(?P<place>.+?)(?: {_WHEN})?(?P<timed>{_TIMED})?", r"(?P<timed>(?:time|track) (?:me|my (?:trip|way))) to (?P<place>.+)")
def _going(self, voice, place, timed=None, when=None):
    part = self.tools.whereabouts
    if part is None or not re.search(r"\b(?:to|for|visit|see|home)\b", self._said, re.I):
        return None
    if not part.sharing():
        return part.spot() if timed else None       # that says how to switch it on
    if not _is_a_place(self, part, place, bool(timed)):
        return None
    self._known_voice(voice, "follow your phone")
    if when:
        return part.plan(place, *_moment(part, when), who=_whose(voice)) if part._place(place) and _moment(part, when) else part.going(place, _whose(voice))
    said = part.going(place, _whose(voice))
    friend = self.lending and self._friendly(plain(place)) and self.lending.before_visit(self.lending._person(plain(place)))
    return f"{said} {friend}" if friend else said


@early(rf"(?:this is|this place is|here is|i(?:'m| am) (?:now )?at) (?P<name>(?:my )?(?:home|work|school|.+? {HOUSE}|.+'s))(?: now)?", r"(?:save|remember|keep|mark) (?:this|the|my) (?:place|spot|location|position) as (?P<name>.+)",
       r"(?:save|remember) where i am as (?P<name>.+)", r"i(?:'m| am) (?:at|there at) (?P<known>.+)", r"i(?:'m| am) (?P<there>there|here)(?: now)?")
def _here(self, voice, name=None, known=None, there=None):
    part = self.tools.whereabouts
    if part is None or not part.sharing():
        return None
    if known or there:      # "I'm at the end of my patience"
        spot = part.spots.get(part._mine(_whose(voice)))
        if there and (not spot or not spot.heading) or known and not part._place(known) and (not spot or plain(spot.heading) != plain(known)) and not (part.trips and part.trips.waits(known)):
            return None
        name = known or spot.heading
    self._known_voice(voice, "remember places")
    return part.save(name, _whose(voice))


_LINK = rf"(?:\S*(?:https?://|maps\.app\.goo\.gl|goo\.gl/maps|maps\.apple)\S*|{maplinks.PAIR})"


@early(rf"(?:save|remember|add|keep|mark) {_LINK} as (?P<name>.+)", rf"(?:(?:save|remember|add|keep|mark) )?(?P<name>.+?)(?: is| lives)?(?: at| in| here| there| as)?:? {_LINK}")
def _by_link(self, voice, name):
    """"The studio is at https://maps.app.goo.gl/...", typed or pasted."""
    part, link = self.tools.whereabouts, maplinks.link_in(self._said)
    if part is None or link and not maplinks.is_map(link) or len(name.split()) > 5 or re.match(r"(?:what|where|who|how|why|when|open|show|read|sum|go|play|is|it|this|that|send|tell|type|write)\b", name):
        return None
    self._may_change(voice)
    return part.save_link(name, link or re.search(maplinks.PAIR, self._said, re.I)[0])


@early(rf"remind me (?:when )?to (?:leave|set off|go|head out)(?: (?:for|to) (?P<going>.+?))?,? (?:so (?:that )?(?:i(?:'m| am)|i can {_THERE}|i {_THERE}|we(?:'re| are))|to {_THERE})(?: at| to)? (?P<place>.+?) {_WHEN}",
       rf"remind me to (?:leave|set off|go|head out) (?:for|to) (?P<place>.+?) {_WHEN}", rf"(?:(?:tell|remind) me )?when (?:(?:i )?(?:have|need|should|must) )?(?:to )?leave (?:for|to (?:be|get)(?: at| to)?) (?P<place>.+?) {_WHEN}",
       rf"(?:i (?:want|have|need|must|got|'ve got)(?: to)?|i(?:'ve| have) got to) (?:be|arrive)(?: at)? (?P<soft>.+?) {_WHEN}", rf"get me to (?P<place>.+?) {_WHEN}")
def _leave_for(self, voice, when, place=None, soft=None, going=None):
    part = self.tools.whereabouts
    if part is None or soft and not part._place(soft):
        return None
    self._known_voice(voice, "remind you")
    place = going if going and place in ("there", None) else place or soft
    moment = _moment(part, when)
    return part.plan(place, *moment, who=_whose(voice)) if moment else "When do you want to be there?"


@early(rf"remind me to (?:leave|set off|go) (?:for|to) (?P<place>.+?)(?: at the (?:same|usual) time)?(?: (?P<day>{when.ONE_DAY}))?")
def _leave_as_usual(self, voice, place, day=None):
    """At the time at which they usually leave."""
    part = self.tools.whereabouts
    row = part and part._place(place)
    if not row:
        return None
    self._known_voice(voice, "remind you")
    clock_ = part.usual_time(row["name"])
    if not clock_:
        return f"When do you want to be there? Say: I want to be {at(row['name'])} at 8."
    now = datetime.fromtimestamp(part.clock())
    then = when.next_time(f"{clock_[0]:02d}:{clock_[1]:02d}", now, re.sub(r"^(?:on|next|this) ", "", day) if day else None)
    if clock_[0] < 12 and then and then.hour != clock_[0]:
        then += timedelta(hours=12)
    if then is None:
        return "That time is over for today."
    found = part.takes(row["name"], HOME, then.timestamp()) or (30, 30, "guess")
    return part.plan(place, then.timestamp() + (found[1] + SLACK) * 60, who=_whose(voice))


@early(r"how (?:long|many minutes) (?:does it|do i|will it|would it|did it)(?: usually)? (?:take|need)(?: me| us)?(?: to (?:get|go|drive|walk|come))?(?: to)? (?P<place>.+)", r"how far (?:is it to|is|away is) (?P<place>.+?)(?: away)?")
def _how_long(self, voice, place):
    part = self.tools.whereabouts
    row = part and part._place(place)
    if not row:
        return None
    number = part._mine(_whose(voice))
    found = part.from_here(number, row["name"]) or part.takes(row["name"])
    if not found:
        return f"I don't know yet. Say I'm going to {to(row['name'])} next time, and I'll time it."
    if found[2] == "guess":
        return f"I guess about {spoken(found[0])}. You haven't gone there with GPS on yet."
    return f"{'Usually' if found[2] == 'often' else 'Last time it took'} {spoken(found[0])}."


@early(rf"when (?:do|should|must) i (?:have to |need to )?(?:leave|set off|go)(?: (?:for|to(?: (?:be|get)(?: at| to)?)?) (?P<place>.+?))(?: {_WHEN})?")
def _when_to_leave(self, voice, place, when=None):
    part = self.tools.whereabouts
    row = part and part._place(place)
    if not row:
        return None
    if when:
        return part.plan(place, *_moment(part, when), who=_whose(voice))
    plan = next((p for p in part.plans.rows() if p["to"] == row["name"]), None)
    return text.capitalize(part._when(part.leave_at(plan))) + "." if plan else f"When do you want to be there? Say: I want to be {at(row['name'])} at 8."


@early(rf"it (?:usually )?takes (?:me |us )?(?:about |around )?(?P<span>{when.SPAN}) to (?:get to |go to |reach |drive to |walk to )?(?P<place>.+)")
def _it_takes(self, voice, span, place):
    part = self.tools.whereabouts
    row = part and part._place(place)
    if not row:
        return None
    self._known_voice(voice, "remember that")
    minutes = when.span(span) / 60
    if not 1 <= minutes <= LONGEST:
        return None
    part.ways.add({"from": HOME, "to": row["name"], "minutes": round(minutes, 1), "began": 0})
    return f"Okay, {spoken(minutes)} to {to(row['name'])}."


@early(r"where am i(?: now| right now)?")
def _where_am_i(self, voice):
    part = self.tools.whereabouts
    if part is None or not part.sharing():
        return None
    _, spot = part.spot(_whose(voice))
    if spot.place:
        return f"You're {at(spot.place)}."
    near = part.near(spot.where)
    return f"You're {near}." if near else "You're far from every place I know." if part.places.rows() else "I don't know any places yet. Say: save this place as, and its name."


@early(r"where is (?:my|the) (?:phone|cell ?phone|mobile|iphone)", claude=True)
def _where_is_it(self, voice):
    """Only if it isn't at home. There, what I saw knows better."""
    part = self.tools.whereabouts
    spot = part and part.spots.get(part._mine(_whose(voice)))
    if not spot or not part._away(spot):
        return None
    self._known_voice(voice, "say where your phone is")
    return f"Your phone {'is' if part.clock() - spot.at < FRESH else 'was'} {at(spot.place) if spot.place else 'out, somewhere on the way'}, {text.humanize(spot.at, part.clock())}."


@early(r"(?:what|which) places do you know", r"(?:list|show me|what are) (?:my|the) places")
def _places(self, voice):
    part = self.tools.whereabouts
    if part is None:
        return None
    names = [to(r["name"]) for r in part.places.rows()]
    return f"I know {text.join(sorted(names))}." if names else "None yet. Switch on GPS in my app, and say: save this place as, and its name."


@early(r"(?:forget|delete|remove) (?:the |my )?(?:place|location) (?:called )?(?P<place>.+)", r"(?:forget|delete|remove) where (?P<place>.+?) (?:is|lives?)")
def _forget_place(self, voice, place):
    part = self.tools.whereabouts
    row = part and part._place(place)
    if not row:
        return None
    self._may_change(voice)
    part.forget_place(row)
    return f"I forgot where {to(row['name'])} is." if row["name"] != HOME else "I forgot where home is."


@early(r"(?:cancel|forget|stop|delete) (?:the |my |all )?(?:leaving|leave|departure) (?:reminders?|alarms?)", r"(?:don't|do not) remind me to leave(?: (?:for|to) (?P<place>.+))?", r"i(?:'m| am) not going to (?P<place>.+?)(?: any ?more)?")
def _no_leaving(self, voice, place=None):
    part = self.tools.whereabouts
    row = part and place and part._place(place)
    if part is None or place and not row:
        return None
    rows = [p for p in part.plans.rows() if not row or p["to"] == row["name"]]
    for spot in part.spots.values():
        if row and spot.heading == row["name"]:
            spot.heading = ""
    for p in rows:
        part.plans.remove(p["id"])
    return "Okay." if rows or row else "There is none."


def add(a, kit):
    a.tools.whereabouts = Whereabouts(a, kit)
    return [a.tools.whereabouts]


def forget(a):
    """The shelves are emptied with everything else. The switches are choices and stay."""
    if a.tools.whereabouts:
        with a.tools.whereabouts.lock:
            a.tools.whereabouts.spots.clear()
    a.store.drop("DELETE FROM state WHERE key = ?", ARMED)


ROUTES[:0] = EARLY
