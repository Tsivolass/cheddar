"""What the phone in your pocket is good for on the way: reminders at a place, telling a friend that you arrived, things that begin before you're
home, the parked car, SOS, what you said without internet, what you share, and the phone as a mouse for the computer.

Where the phone is comes from whereabouts.py and stays on this computer. A friend hears about it only from what the owner asked for:
"tell Fame when I'm home", or an SOS."""

import logging
import math
import re
import threading
import time
from datetime import datetime

from . import CheddarError, clipboard, desktop, keys, pc, routines, text, tools, when, whereabouts
from .commands import ROUTES, Reply
from .store import GhostModeError
from .tools import sentences
from .whereabouts import HOME, metres, plain, to

log = logging.getLogger("cheddar")
EARLY, early = sentences()

CARS, DEVICES = "my cars", "phone devices"      # state of the store: names of Bluetooth devices, the chosen ones and the last ones seen
SOS_TO = "sos to"
OUT, NEAR = 2000, 1200          # metres: "almost home" begins inside of the second, after having been outside of the first
TRY_AGAIN, GIVE_UP = 300, 7200  # seconds, for a friend's Cheddar that doesn't answer
CARRY = 30                      # minutes: a relative time from a note that comes later than this is over
PARKED_FOR = 14 * 86_400
SOS_SHOWN = 3600
BIGGEST = 20 << 20
HOUSE = ("home", "house", "my house", "my home", "my place", "flat", "my flat", "apartment", "my apartment")
_RESERVED = re.compile(r"(?:con|prn|aux|nul|com\d|lpt\d)(?:\.|$)", re.I)


class OnTheGo:
    def __init__(self, a, kit, clock=time.time):
        self.a, self.kit, self.clock, self.places = a, kit, clock, a.tools.whereabouts
        self.tasks, self.parked = tools.Shelf(a.store, "at a place"), tools.Shelf(a.store, "parked")
        self.out, self.unsent, self.sos_from = set(), [], None
        self.lock, self.stopping, self.thread = threading.RLock(), threading.Event(), None
        self.places.trips = self
        if a.tools.phones:
            a.tools.phones.lines.heard.update({"bluetooth": self._bluetooth, "late": lambda line, said: self.late(said.get("text"), said.get("at"))})
        if a.friends:
            a.friends.link.parts["sos"] = self._sos_asked

    def start(self):
        if self.a.agenda:
            self.a.agenda.way = self.way
        self.thread = threading.Thread(target=self._run, name="on the go", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        while not self.stopping.wait(20):
            try:
                self.tick()
            except Exception as error:      # without the words: they can say where somebody is
                log.error("something for on the way had a problem: %s", type(error).__name__)

    @staticmethod
    def later(work):
        """Whatever takes time: positions come in on the thread of the phone's line."""
        threading.Thread(target=work, name="on the go", daemon=True).start()

    # -- when I'm there ---------------------------------------------------------------------------------------------------------------

    def add(self, on, place, kind, who="", **more):
        """`on`: arrive, leave or near. `kind`: remind, tell or do. Returns the name of the place, and whether I know where it is."""
        row = self.places._place(place)
        name = row["name"] if row else HOME if place in HOUSE else self.places._called(plain(place))
        self.tasks.add({"on": on, "place": name, "kind": kind, "phone": self.places._mine(who), "words": "", "again": False, **more})
        return name, bool(row)

    def waits(self, place):
        """Is there something to do at this place, which I may not know yet?"""
        return any(plain(r["place"]) == plain(place) for r in self.tasks.rows())

    def _due(self, on, number, name):
        for row in self.tasks.rows():
            if row["on"] == on and row["phone"] in ("", number) and plain(row["place"]) == plain(name):
                self._do(row)

    def arrived(self, number, name):
        self._due("arrive", number, name)
        for row in self.tasks.rows():       # a phone that was silent on the last part of the way
            if row["on"] == "near" and row["place"] == name and (number, row["id"]) in self.out:
                self.out.discard((number, row["id"]))
                self._do(row)

    def left(self, number, name):
        self._due("leave", number, name)

    def moved(self, number, spot):
        for row in self.tasks.rows():
            place = row["on"] == "near" and row["phone"] in ("", number) and self.places._place(row["place"])
            if not place:
                continue
            far, key = metres(spot.where, (place["lat"], place["lon"])), (number, row["id"])
            if far > OUT:
                self.out.add(key)
            elif far <= NEAR and key in self.out:
                self.out.discard(key)
                self._do(row)

    def _do(self, row):
        if not row["again"]:
            self.tasks.remove(row["id"])
        self.later(lambda: self._work(row))

    def _work(self, row):
        try:
            if row["kind"] == "remind":
                self.places._tell(row["words"], aloud=row["place"] == HOME and row["on"] == "arrive")
            elif row["kind"] == "tell":
                self._tell(row, self.clock())
            elif self.a.routines:
                self.a.routines.perform(row["steps"], trusted=row.get("trusted", False))
        except Exception as error:
            log.error("something for a place had a problem: %s", type(error).__name__)

    def _tell(self, row, since):
        """Tell a friend. Their computer can be off just then, so it tries for a while."""
        name = next((f["name"] for f in self.a.friends.link.friends() if f["id"] == row["friend"]), "") if self.a.friends else ""
        if not name:
            return
        try:
            self.a.friends.command(row["friend"], {"do": "say", "what": row["words"]})
        except CheddarError as error:
            if self.clock() - since > GIVE_UP:
                self.kit.alert(f"I couldn't tell {name}: {row['words']} {error}", "pocket")
                return
            if since == self.clock():
                self.kit.alert(f"I couldn't tell {name} yet. I'll keep trying.", "pocket")
            with self.lock:
                self.unsent.append((row, since, self.clock()))
            return
        self.kit.alert(f"I told {name}: {row['words']}", "pocket")
        self.kit.note(f"cheddar: I told {name}: {row['words']}")

    def tick(self):
        now = self.clock()
        with self.lock:
            again = [u for u in self.unsent if now - u[2] >= TRY_AGAIN]
            self.unsent = [u for u in self.unsent if u not in again]
        for row, since, _ in again:
            self._tell(row, since)

    def words(self, row):
        """A task, for the page."""
        there = whereabouts.at(row["place"])
        head = {"arrive": there, "leave": f"when you leave {to(row['place'])}", "near": f"almost {there}" if row["place"] != HOME else "almost home"}[row["on"]]
        friend = next((f["name"] for f in self.a.friends.link.friends() if f["id"] == row.get("friend")), "a friend") if self.a.friends else "a friend"
        what = row["words"] if row["kind"] == "remind" else f"tell {friend}: {row['words']}" if row["kind"] == "tell" else (self.a.routines.does(row) if self.a.routines else "")
        return f"{text.capitalize(head)}: {what}"

    # -- when to leave for what is in the calendar -----------------------------------------------------------------------------------------

    def way(self, event):
        """Minutes to a place that the entry names, with some to spare. 0 if they are there, None if I don't know one."""
        said = f" {event['place']} | {event['title']} ".lower()
        found = [r for r in self.places.places.rows() if r["name"] != HOME and re.search(rf"(?<!\w){re.escape(plain(r['name']))}(?!\w)", said)]
        if not found or self.a.store.ghost:
            return None
        name, number = max((r["name"] for r in found), key=len), self.places._mine()
        spot = self.places.spots.get(number)
        if spot and spot.place == name:
            return 0
        took = self.places.from_here(number, name, event["start"]) or self.places.takes(name, HOME, event["start"])
        return math.ceil(took[1] + whereabouts.SLACK) if took else None

    # -- the car ---------------------------------------------------------------------------------------------------------------------------

    def cars(self):
        return self.a.store.get_state(CARS, [])

    def _bluetooth(self, line, said):
        name, on = str(said.get("name") or "").strip()[:60], said.get("on") in (True, "true")
        if not name or line.id not in self.places.sharing():
            return
        seen = self.a.store.get_state(DEVICES, [])
        if name not in seen:
            self.a.store.set_state(DEVICES, [name, *seen][:8])
            if said.get("car") in (True, "true"):       # the device itself says that it is one
                self.a.store.set_state(CARS, [name, *self.cars()][:4])
        if not on and name in self.cars():
            try:        # in a garage there may be no network, so the phone says where that was, and when
                lat, lon, accuracy, at = (float(said.get(k)) for k in ("lat", "lon", "accuracy", "at"))
                good = all(map(math.isfinite, (lat, lon, accuracy, at))) and abs(lat) <= 90 and abs(lon) <= 180 and accuracy < 500
            except (TypeError, ValueError):
                good = False
            if good:
                self._keep_car(line.id, lat, lon, accuracy, min(at, self.clock()))
            else:
                self.later(lambda: self.park(line.id))

    def choose_car(self, name, on):
        rest = [c for c in self.cars() if c != name]
        self.a.store.set_state(CARS, [name, *rest][:4] if on else rest)

    def park(self, number):
        """The car is where this phone is. Returns whether that is known."""
        self.places._ask(number)
        spot = self.places.spots.get(number)
        if not spot or self.clock() - spot.at > 180:
            return False
        return self._keep_car(number, spot.lat, spot.lon, spot.accuracy, self.clock())

    def _keep_car(self, number, lat, lon, accuracy, when):
        try:
            for old in self.parked.rows():
                if old["phone"] == number:
                    self.parked.remove(old["id"])
            self.parked.add({"phone": number, "lat": lat, "lon": lon, "accuracy": round(accuracy), "when": when})
        except GhostModeError:
            return False
        return True

    def car(self, number=""):
        """The row of where the car is, or None."""
        rows = [r for r in self.parked.rows() if self.clock() - r["when"] < PARKED_FOR]
        return next((r for r in rows if r["phone"] == number), None) or (rows[0] if rows and len({r["phone"] for r in rows}) == 1 else None)

    def where_car(self, row):
        """'At the gym, 20 minutes ago.'"""
        where = self.places.near((row["lat"], row["lon"]))
        spot = self.places.spots.get(row["phone"])
        far = metres(spot.where, (row["lat"], row["lon"])) if spot and self.clock() - spot.at < whereabouts.FRESH else 0
        parts = [p for p in (where, f"{whereabouts.distance(far)} from your phone" if far > 60 else "") if p]
        return text.capitalize(", ".join([*parts, text.humanize(row["when"], self.clock())]))

    # -- SOS ----------------------------------------------------------------------------------------------------------------------------------

    def sos_friend(self):
        wanted = self.a.store.get_state(SOS_TO, "")
        return next((f for f in (self.a.friends.link.friends() if self.a.friends and self.a.friends.on else []) if f["id"] == wanted), None)

    def choose_sos(self, number):
        """Who hears it. Asks their Cheddar at once whether it would work, and returns what to say."""
        self.a.store.set_state(SOS_TO, number)
        friend = self.sos_friend()
        if not friend:
            return "SOS is off."
        try:
            status, _ = self.a.friends.link.near(friend["id"], {"do": "sos", "check": True})
        except CheddarError as error:
            return f"Saved, but I couldn't try it: {error}"
        if status == "answered":
            return f"{friend['name']}'s Cheddar will ring."
        return self._refused(friend, status)

    @staticmethod
    def _refused(friend, status):
        return (f"{friend['name']} hasn't allowed calls from you, so it won't work yet. It's a switch in their Cheddar: Settings, Friends." if status == "not_shared" else
                f"{friend['name']}'s Cheddar is older, so it says it only once and doesn't ring at night. It should be updated.")

    def sos(self, number=""):
        """Returns (what to say, the friend's id, to call them)."""
        friend = self.sos_friend()
        if not friend:
            raise CheddarError("Choose first who gets it, under More. In an emergency, call 112.")
        what, where = {"do": "sos"}, ""
        if number in self.places.sharing():
            self.places._ask(number, 4)
            spot = self.places.spots.get(number)
            if spot:
                where = self.places.near(spot.where)
                what.update(where=where, lat=round(spot.lat, 6), lon=round(spot.lon, 6), accuracy=round(spot.accuracy), ago=round(self.clock() - spot.at))
        try:
            status = self.a.friends.link.near(friend["id"], what)[0]
        except CheddarError:
            status = "error"
        if status == "answered":
            return f"{friend['name']}'s Cheddar is ringing{' and knows where you are' if 'lat' in what else ''}.", friend["id"]
        words = "SOS. I need help." + (f" I'm {where}." if where else "") + (f" {self.map(what)}" if "lat" in what else "")
        try:
            self.a.friends.command(friend["id"], {"do": "say", "what": words})
        except CheddarError as error:
            raise CheddarError(f"{error} Call 112.") from None
        return f"{friend['name']}'s Cheddar has said it.", friend["id"]

    @staticmethod
    def map(spot):
        return f"https://maps.google.com/?q={spot['lat']},{spot['lon']}"

    def _sos_asked(self, friend, what):
        """A friend needs help. That rings, also at night, until somebody says stop."""
        if not friend["share"]["calls"]:
            return "not_shared", {}
        if what.get("check"):
            return "answered", {}
        lat, lon = what.get("lat"), what.get("lon")
        placed = all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in (lat, lon)) and abs(lat) <= 90 and abs(lon) <= 180
        where = text.capitalize(re.sub(r"[^\w' .,-]", " ", what["where"])[:80].strip()) if isinstance(what.get("where"), str) else ""
        ago = what.get("ago")
        self.sos_from = {"id": friend["id"], "name": friend["name"], "where": where, "at": self.clock(), "map": self.map({"lat": round(lat, 6), "lon": round(lon, 6)}) if placed else "",
                         "old": round(ago / 60) if isinstance(ago, (int, float)) and math.isfinite(ago) and ago > 300 else 0}
        words = f"SOS from {friend['name']}. They need help." + (f" {where}." if where else "")
        if self.a.calls:
            self.a.calls.urgent[friend["id"]] = time.time() + 900      # their call rings as well, whatever the time
        if self.a.routines:
            now = self.a.routines.clock()
            self.a.routines.ringing = {"id": "sos", "say": words, "next": now, "left": routines.RINGS - 1}       # one less, so that it doesn't send the message again
        else:
            self.kit.announce(words)
        self.kit.alert(words + (" The map is in the app." if placed else ""), "pocket")
        return "answered", {}

    def sos_now(self):
        """For the page: somebody's SOS from the last hour."""
        s = self.sos_from
        return {**s, "ago": text.humanize(s["at"], self.clock())} if s and self.clock() - s["at"] < SOS_SHOWN else None

    # -- what was said without internet -----------------------------------------------------------------------------------------------------------

    def late(self, words, at=None):
        """Said on the phone a while ago. The list and reminders are done now. Anything else is kept as a note: nobody wants a light to go off hours later."""
        if not isinstance(words, str) or not words.strip():
            return ""
        words = " ".join(words.split())[:500]
        now = self.clock()
        try:
            at = min(float(at), now)
        except (TypeError, ValueError):
            at = now
        a, sentence, said = self.a, words.strip(" .!").lower(), ""
        relative = re.search(rf"\b(?:in|after) {when.SPAN}", sentence)
        reminds = re.match(r"(?:please )?remind me\b|when i\b.* remind me\b", sentence)
        if a.route_of(sentence) == "_buy" or reminds and not (relative and now - at > CARRY * 6):
            said = a.handle(words).text
        elif a.tools.desk:
            a.tools.desk.note(words + ("" if now - at < 3600 else f" (said {datetime.fromtimestamp(at):%A} at {text.clock(datetime.fromtimestamp(at))})"), "")
            said = f"Noted: {words}"
        self.kit.note(f"you, without internet: {words}")
        if said:
            self.kit.alert(said, "pocket")
        return said

    # -- what is shared from other apps ------------------------------------------------------------------------------------------------------------

    def folder(self):
        return pc.Computer._folder("Downloads") / "Cheddar"

    def keep_file(self, name, data):
        """Into Downloads, Cheddar. It is never opened. Returns what to say."""
        if len(data) > BIGGEST:
            raise CheddarError("That file is too big. The most is 20 MB.")
        name = re.sub(r"[\x00-\x1f\x7f<>:\"/\\|?*\u202a-\u202e\u2066-\u2069]", " ", name)
        name = re.sub(r"\s+", " ", name).strip(" .") or "file"
        if _RESERVED.match(name):
            name = "_" + name
        stem, dot, kind = name.rpartition(".") if "." in name else (name, "", "")
        stem, kind = stem[:100].strip() or "file", kind[:12]
        folder = self.folder()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for n in range(1, 1000):
                file = folder / f"{stem}{'' if n == 1 else f' ({n})'}{dot}{kind}"
                try:
                    with open(file, "xb") as out:
                        out.write(data)
                except FileExistsError:
                    continue
                return f"{file.name} is on your computer, in Downloads, Cheddar."
        except OSError as error:
            raise CheddarError(f"I couldn't save it ({error.strerror}).") from None
        raise CheddarError("There are too many files with that name.")

    def take(self, do, words):
        """A link or some text: open, copy or note."""
        if do == "open":
            found = re.search(r"https?://\S+", words)
            if not found or not self.a.hands:
                raise CheddarError("I can't open that.")
            self.a.hands.computer.visit(found[0])
            return "It's open on your computer."
        if do == "copy":
            if not pc.WINDOWS:
                raise CheddarError("I can only do that on Windows.")
            clipboard.put({clipboard.TEXT: words.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le", "ignore") + b"\0\0"})
            return "Copied. Paste it on your computer."
        if not self.a.tools.desk:
            raise CheddarError("I can't do that in this mode.")
        self.a.tools.desk.note(words[:1000], "")
        return "Noted."

    # -- the phone as a mouse, a keyboard and a remote ------------------------------------------------------------------------------------------------

    MEDIA = {"play": 0xB3, "next": 0xB0, "previous": 0xB1, "louder": 0xAF, "quieter": 0xAE, "mute": 0xAD}
    KEYS = ("enter", "escape", "backspace", "tab", "up", "down", "left", "right", "space")

    def remote(self, do, given):
        if not self.a.hands:
            raise CheddarError("I can't do that in this mode.")
        if not pc.WINDOWS:
            raise CheddarError("I can only move the mouse on Windows.")
        whole = lambda name, most: max(-most, min(most, round(given[name]))) if isinstance(given.get(name), (int, float)) and math.isfinite(given[name]) else 0
        if do == "move":
            keys.send(keys.Mouse(whole("x", 4000), whole("y", 4000), 0, 0x0001))
        elif do == "click":
            which = "right" if given.get("button") == "right" else "left"
            for _ in range(2 if given.get("double") is True else 1):
                desktop.button(which, True)
                desktop.button(which, False)
        elif do == "hold":
            desktop.button("left", given.get("on") is True)
        elif do == "scroll":
            keys.send(keys.Mouse(0, 0, whole("y", 2400) & 0xFFFFFFFF, 0x0800))
        elif do == "text" and isinstance(given.get("text"), str):
            keys.write(given["text"][:2000])
        elif do == "key" and given.get("key") in self.MEDIA:
            keys.press(self.MEDIA[given["key"]])
        elif do == "key" and given.get("key") in self.KEYS:
            keys.press(given["key"])
        else:
            raise CheddarError("I don't know that button.")

    # -- for the page -----------------------------------------------------------------------------------------------------------------------------------------

    def state(self, number=""):
        car, friend, seen = self.car(number), self.sos_friend(), self.a.store.get_state(DEVICES, [])
        return {"tasks": [{"id": r["id"], "words": self.words(r), "unknown": self.places._place(r["place"]) is None} for r in self.tasks.rows()],
                "car": {"id": car["id"], "words": self.where_car(car), "lat": car["lat"], "lon": car["lon"]} if car else None,
                "devices": [{"name": n, "car": n in self.cars()} for n in dict.fromkeys([*self.cars(), *seen])],
                "sos": {"id": friend["id"], "name": friend["name"]} if friend else None,
                "friends": [{"id": f["id"], "name": f["name"]} for f in (self.a.friends.link.friends() if self.a.friends and self.a.friends.on else []) if not f["own"]],
                "computer": bool(self.a.hands) and pc.WINDOWS, "tv": bool(self.a.hands and getattr(self.a.hands, "tv", None) and self.a.hands.tv.known)}


# -- what can be said ------------------------------------------------------------------------------------------------------------------------------------------------


def _part(self):
    if self.tools.onthego is None:
        raise CheddarError("I can't do that in this mode.")
    return self.tools.onthego


_BEGIN = r"(?:(?P<again>whenever|every time|each time)|when|once|as soon as|if|the moment|the next time|next time)"
_AWAY = r"(?P<near>i(?:'m| am| get)? ?(?:almost|nearly|close to|near|about to (?:be|get|arrive)|\w+ minutes? (?:away )?from)(?: at| to)?)"
_TRIGGER = rf"{_BEGIN} (?:{_AWAY}|(?P<gone>i(?:'m| am)? ?(?:leave|leaving))|i(?:'m| am| get| come| arrive| reach| arrived| got)(?: safely| safe)?(?: back)?(?P<at> at| to| in)?) (?P<place>.+?)"
_VERBS = r"(?:remind|tell|let|text|message|send|say|turn|switch|play|start|wake|open|put|set|dim|call|ring|lock|make|warm|stop|pause)"
_NO_PLACE = r"(?:bed|sleep|(?:the )?(?:end|point|computer|pc|desk|screen|keyboard|game|menu|lobby|top|bottom)|my (?:computer|pc|desk|screen)|level\b.*|it|this|that|work on .+)"


@early(rf"{_TRIGGER}(?:,|,? then)? (?P<what>{_VERBS} .+)", rf"(?:please )?(?P<what>{_VERBS} .+?),? {_TRIGGER}")
def _there(self, voice, place, what, again=None, near=None, gone=None, at=None):
    part = self.tools.onthego
    if part is None or not part.places.sharing():
        return None
    place = re.sub(r"(?: again| safely| safe| back)+$", "", place.strip(" ,"))
    known = part.places._place(place)
    home = place in HOUSE or bool(known and known["name"] == HOME)
    to_friend = re.fullmatch(r"(?:tell|let|text|message) (?P<who>[^\W\d]+)(?: know)?(?:,? (?:that )?(?P<words>.+))?", what)
    friend = to_friend and to_friend["who"] not in ("me", "us") and self._friend(to_friend["who"])
    cameras = bool(self.house and self.house.watchers)
    if home and cameras and not friend and not near:
        return None         # there I see it myself, and rules have that already
    if not known and not home:
        if near or gone or not at or at == " in" or re.fullmatch(_NO_PLACE, place) or len(place.split()) > 4 or self.routines and self.routines._where(place):
            return None
        if not friend and not re.match("remind me", what):
            return None
    on = "near" if near else "leave" if gone else "arrive"
    who = voice.name if voice else ""
    if to_friend and not friend and to_friend["who"] not in ("me", "us"):
        return f"I can only tell friends who have a Cheddar, and I don't know {text.capitalize(to_friend['who'])}."
    said = {"again": bool(again)}
    if friend:
        self._known_voice(voice, "send messages")
        words = to_friend["words"]
        name = known["name"] if known else HOME if home else part.places._called(plain(place))
        said.update(kind="tell", friend=friend["id"], words=text.capitalize(words[:180].rstrip(".")) + "." if words else
                    {"near": f"I'm almost {whereabouts.at(name)}." if name != HOME else "I'm almost home.", "leave": f"I'm leaving {to(name)}.", "arrive": "I'm home." if name == HOME else f"I'm {whereabouts.at(name)}."}[on])
        does = f"I'll tell {friend['name']}"
    else:
        self._known_voice(voice, "remind you")
        steps = self.routines and self.routines.steps(what)
        if not steps:
            return None
        does = "I'll remind you" if len(steps) == 1 and "say" in steps[0] else "I'll do that"
        said.update(kind="remind", words=steps[0]["say"]) if does == "I'll remind you" else said.update(kind="do", steps=steps, trusted=self.is_owner(voice))
    name, there = part.add(on, place, who=who, **said)
    each = "each time " if again else ""
    then = f"{each}when you're almost {whereabouts.at(name)}" if on == "near" and name != HOME else f"{each}when you're almost home" if on == "near" else f"{each}when you leave {to(name)}" if on == "leave" else f"{each}when you're {whereabouts.at(name)}"
    return f"Okay, {does} {then}." + ("" if there else f" I don't know where that is yet. Say I'm {whereabouts.at(name)} once you're there.")


@early(r"(?:what|which) (?:reminders|things) (?:do i have )?(?:at|for) (?:my )?places", r"what (?:do i have|is there) to do (?:at|in) (?P<place>.+)")
def _what_there(self, voice, place=None):
    part = self.tools.onthego
    if part is None or place and not part.waits(place):
        return None
    rows = [part.words(r) for r in part.tasks.rows() if not place or plain(r["place"]) == plain(place)]
    return " ".join(r.rstrip(".") + "." for r in rows[:5]) or "None."


@early(r"(?:remember|save|mark) (?:where|that) i(?:'ve| have)? parked(?: (?:the|my) car)?(?: here)?", r"i(?:'ve| have)?(?: just)? parked(?: (?:the|my) car)? here", r"(?:the|my) car is(?: parked)? here", r"(?:remember|save) (?:where )?(?:the|my) car(?: is)?(?: here)?")
def _parked(self, voice):
    part = _part(self)
    self._known_voice(voice, "remember where your car is")
    number, _ = part.places.spot(voice.name if voice else "")
    return "Okay, I know where the car is." if part.park(number) else "I can't tell where your phone is right now."


@early(r"where (?:did|have) (?:i|we) (?:park|parked|leave|left|put)(?: (?:the|my|our) car)?", r"where is (?:the|my|our) car(?: parked)?", r"find (?:the|my|our) car")
def _where_car(self, voice):
    part = self.tools.onthego
    if part is None or not re.search(r"\bcar\b|\bpark", self._said, re.I):
        return None
    row = part.car(part.places._mine(voice.name if voice else ""))
    if row is None:
        return None if not re.search(r"\bpark", self._said, re.I) else "I don't know. Say I parked here next time, or choose your car under Places in the app."
    self._known_voice(voice, "say where your car is")
    return f"{part.where_car(row)}. The map is in the app, under Places."


@early(r"(?:send (?:an |the )?)?(?:sos|s\.o\.s\.?)(?: now)?", r"send (?:an |the )?(?:emergency|sos)(?: message| call| alert)?(?: to [^\W\d]+)?")
def _sos(self, voice):
    part = _part(self)
    return part.sos(part.places._mine(voice.name if voice else ""))[0]


@early(r"where (?:did|have|could|might) i (?:leave|left|forget|forgotten|lose|lost)(?: behind)? (?:my |the )?(?P<name>.+)")
def _left_it(self, voice, name):
    """What I saw and was told, and then what the phone adds: a photo of it, and where they were since."""
    part = self.tools.onthego
    if part is None or name == "off":
        return None
    row, strength = self.store.find_object(name)
    row = row if row and strength == text.STRONG else None
    if row and any(r["name"] == row["name"] for r in self.store.in_view()):
        return None         # it is right here
    since = row["last_seen"] if row else 0
    more, picture = [], None
    photo = next((p for p in self.tools.pocket.photos.rows() if p["at"] > since and set(text.tokens(name)) <= set(text.tokens(f"{p['note']} {p['name']}"))), None) if self.tools.pocket else None
    if photo:
        more.append(f"You took a photo of it {whereabouts.at(photo['place']) + ' ' if photo['place'] else ''}{text.humanize(photo['at'], part.clock())}.")
        picture, since = photo["picture"], photo["at"]
    if row or photo:
        been = list(dict.fromkeys(w["to"] for w in reversed(part.places.ways.rows()) if w["to"] != HOME and w["began"] + w["minutes"] * 60 > since and part.clock() - w["began"] < 14 * 86_400))
        if been:
            more.append(f"Since then you were {text.join([whereabouts.at(n) for n in been[-4:]])}.")
    if not more:
        return None
    self._known_voice(voice, "tell where you were")
    first = self._lookup(name) if row else None
    return Reply(" ".join([*([first.text] if first else []), *more]), picture or first and first.snapshot)


@early(r"(?:cancel|forget|delete|remove) (?:the |my |all )?(?:reminders?|things) (?:at|for) (?P<place>.+)", r"(?:don't|do not) remind me at (?P<place>.+)")
def _nothing_there(self, voice, place):
    part = self.tools.onthego
    rows = [r for r in part.tasks.rows() if plain(r["place"]) == plain(place)] if part else []
    if not rows:
        return None
    self._may_change(voice)
    for r in rows:
        part.tasks.remove(r["id"])
    return "Okay."


def add(a, kit):
    a.tools.onthego = OnTheGo(a, kit)
    return [a.tools.onthego]


def forget(a):
    """The shelves are emptied with everything else. Which device is the car and who gets an SOS are choices, and stay."""
    if a.tools.onthego:
        a.tools.onthego.out, a.tools.onthego.unsent, a.tools.onthego.sos_from = set(), [], None
    a.store.drop("DELETE FROM state WHERE key = ?", DEVICES)


ROUTES[:0] = EARLY
