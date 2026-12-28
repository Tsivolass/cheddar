"""Everything Cheddar can do besides answering: the list, what is said for it, and doing it.

An action is a dict such as {"do": "volume", "way": "set", "level": 30, "on": "tv"}. It can come from a sentence, from Claude,
from an automation or from another of your Cheddars, and `clean` lets nothing else through. `on` is where it happens: "here"
(this computer), "tv", "spotify", or the id of another Cheddar.
"""

import re
import threading
import time
from collections import defaultdict
from urllib.parse import quote

from . import CheddarError, music, pc, text
from .lights import COLOURS, Lights
from .music import Spotify
from .tv import TV

WAYS = {
    "media": ("play", "pause", "next", "previous", "stop"),
    "volume": ("up", "down", "set", "mute", "unmute"),
    "power": ("on", "off", "restart", "sleep", "lock", "screen off", "cancel"),
    "light": ("on", "off", "set", "brighter", "dimmer"),
    "loan": ("lent", "borrowed", "back"),
}
# name: the fields it can have
KINDS = {
    "open": ("what", "on"), "close": ("what", "on"), "switch": ("what", "on"), "visit": ("what", "on"), "search": ("what", "on"),
    "youtube": ("what", "on"), "music": ("what", "kind", "device", "on"), "media": ("way", "on"), "volume": ("way", "level", "on"), "power": ("way", "on"),
    "light": ("way", "what", "level", "colour"), "input": ("what",), "show": ("what", "on"), "say": ("what", "on"), "loan": ("way", "what", "key"), "notes": ("text",), "minimise": ("on",), "screenshot": ("on",),
    "playing": (), "health": ("on",), "everything off": (),
}
NEEDS_WHAT = {"open", "close", "switch", "visit", "search", "input", "show", "say"}
MUSIC = ("", "playlist", "song", "artist", "album", "liked")
FOR_FRIENDS = {"open", "visit", "media", "volume", "show", "youtube"}   # what "play and open things" lets another Cheddar do here
REMEMBER_LAST = 3 * 3600


def clean(action):
    """The action with only what belongs in it, or None if it isn't one."""
    if not isinstance(action, dict) or action.get("do") not in KINDS:
        return None
    kind, out = action["do"], {"do": action["do"]}
    for field in KINDS[kind]:
        value = action.get(field)
        if value is None or value == "":
            continue
        if field == "level":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
                return None
            out[field] = round(value)
            continue
        if not isinstance(value, str):
            return None
        value = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f\ud800-\udfff]", " ", value)).strip()[:1500 if kind == "visit" else 3000 if kind == "notes" else 200]
        if field == "way" and value not in WAYS[kind] or field == "kind" and value not in MUSIC or field == "colour" and value not in COLOURS:
            return None
        out[field] = value
    if kind in WAYS and "way" not in out or kind in NEEDS_WHAT and not out.get("what"):
        return None
    if out.get("way") == "set" and "level" not in out and "colour" not in out:
        return None
    if kind == "visit" and not pc.safe_address(out["what"]):
        return None
    return out


# -- what people say ------------------------------------------------------------------------------------------------------

_VERB = (r"(?:open|launch|start|boot|fire|load|run|play|watch|put|turn|switch|set|make|dim|brighten|mute|unmute|pause|resume|stop|skip|close|quit|"
         r"exit|shut|power|wake|restart|reboot|lock|sleep|minimi[sz]e|show|search|google|take|lights?|volume|next|go)\b")
_SPLIT = re.compile(rf"(?:\s*,)?\s+(?:and then|then|and also|and)\s+(?={_VERB})|\s*,\s*(?={_VERB})")
_LIGHT = r"(?:all )?(?:of )?(?:the |my )?(?:(?P<which>[\w' ]+?) )?(?P<sort>lights?|lamps?)(?: (?:in|at|by) (?:the |my )?(?P<room>[\w' ]+?))?"
_COLOUR = "|".join(sorted(COLOURS, key=len, reverse=True))
_IT = r"(?: (?:it|this|that|the (?:music|song|video|movie|film|show|playback|tv)|my music))?"
_FUN = re.compile(r"^(?:me )?(?:some|something|a|an|any|the)\s+")


def _same_computer(name):
    return re.sub(r"\bcomputer\b", "pc", re.sub(r"\bp\.? ?c\b\.?", "pc", name.lower())).strip()


def _light(t):
    for pattern in (rf"(?:turn|switch|put) (?P<way>on|off) {_LIGHT}", rf"(?:turn|switch|put) {_LIGHT} (?P<way>on|off)", rf"{_LIGHT} (?P<way>on|off|out)",
                    rf"(?:set|turn|dim|put|make|change|switch|bring)(?: down| up)? {_LIGHT}(?: down| up)? (?:to |at )?(?P<level>\d{{1,3}})(?: ?%| ?per ?cent)?",
                    rf"(?:set|turn|make|change|switch|put) {_LIGHT} (?:to |in )?(?P<colour>{_COLOUR})",
                    rf"(?P<way>dim|brighten) {_LIGHT}", rf"(?:make|turn) {_LIGHT} (?P<way>brighter|dimmer|darker|up|down)",
                    rf"turn (?P<way>up|down) {_LIGHT}"):
        found = re.fullmatch(pattern, t)
        if not found:
            continue
        said = found.groupdict()
        which = (said["which"] or "").strip()
        which = re.sub(r"^(?:all|all of|every)$|^(?:the|my|all the) ", "", which)
        what = said["room"] or (f"{which} {said['sort']}" if which and said["sort"].startswith("lamp") else which)
        way = {"out": "off", "dim": "dimmer", "darker": "dimmer", "down": "dimmer", "brighten": "brighter", "up": "brighter"}.get(said.get("way"), said.get("way"))
        level = said.get("level")
        return {"do": "light", "way": way or "set", "what": what, "level": min(100, int(level)) if level else None, "colour": said.get("colour")}
    return None


def _play(rest, where):
    """What "play ..." means. `where` is youtube, spotify or None."""
    rest = rest.strip()
    if re.fullmatch(r"(?:me )?(?:(?:some|my|the) )?(?:music|songs|something|tunes)", rest):
        return {"do": "music", "kind": "liked", "what": ""} if where != "youtube" else {"do": "youtube", "what": "music"}
    if re.fullmatch(r"(?:my |the )?(?:liked|favou?rite|saved) (?:songs|music|tracks)|(?:the )?songs i like", rest):
        return {"do": "music", "kind": "liked", "what": ""}
    for pattern, kind in ((r"(?:my |the |a |our )?(?:playlist (?:called |named )?(?P<x>.+)|(?P<y>.+?) playlist)", "playlist"),
                          (r"the album (?P<x>.+)|(?:the )?(?P<y>.+? by .+?) album|(?:the )?(?P<z>.+) album", "album"),
                          (r"(?:the |a )?(?:song|track)s? (?:called |named )?(?!by |from |of )(?P<x>.+)", "song"),
                          (r"(?:me )?(?:some |any |the )?(?:songs?|music|tracks?|something) (?:by|from|of) (?P<x>.+)", "artist")):
        found = re.fullmatch(pattern, rest)
        if found and where != "youtube":
            return {"do": "music", "kind": kind, "what": next(v for v in found.groupdict().values() if v)}
    if where == "spotify":
        return {"do": "music", "kind": "", "what": _FUN.sub("", rest)}
    rest = re.sub(r"^(?:me )?(?:a |an |some |any |the (?:latest |newest |last )?)?(?:videos?|clips?|episodes?) (?:by|from|of|about|on|with) ", "", rest)
    rest = re.sub(r"^(?:me )?(?:something|anything) (?:by|from|about|with|like) ", "", rest)
    return {"do": "youtube", "what": _FUN.sub("", rest) if not rest.startswith("the ") else rest}


def _one(t, places):
    """The action of one short sentence, or None. `places` is {id: [names]}."""
    names = {_same_computer(n): place for place, all_names in places.items() for n in all_names}
    t = re.sub(r"\bp\.? ?c\b\.?", "pc", t)
    known = "|".join(sorted((re.escape(n).replace("pc", "(?:pc|computer)") for n in names), key=len, reverse=True))
    place = rf"(?:the |my |our |this )?(?P<on>{known})"
    at = lambda found: names[_same_computer(found["on"])]
    go = lambda *patterns: next(filter(None, (re.fullmatch(p, t) for p in patterns)), None)

    # power
    found = go(rf"(?:turn|switch|power|shut)(?: off| down) {place}", rf"(?:turn|switch|power|shut) {place} (?:off|down)", rf"shutdown {place}", rf"{place} off")
    if found:
        return {"do": "power", "way": "off", "on": at(found)}
    found = go(rf"(?:turn|switch|power|boot|fire|start)(?: on| up)? {place}", rf"(?:turn|switch|power|boot|start) {place} (?:on|up)", rf"{place} on",
               rf"wake(?: up)? {place}", rf"wake {place} up")
    if found:
        return {"do": "power", "way": "on", "on": at(found)}
    found = go(rf"(?:restart|reboot) {place}")
    if found:
        return {"do": "power", "way": "restart", "on": at(found)}
    found = go(rf"put {place} to sleep", rf"(?:sleep|suspend) {place}", rf"put {place} (?:in|into|on) (?:sleep|standby)(?: mode)?")
    if found:
        return {"do": "power", "way": "off" if at(found) == "tv" else "sleep", "on": at(found)}
    if re.fullmatch(r"lock (?:the |my )?(?:screen|computer|pc)|lock it", t):
        return {"do": "power", "way": "lock", "on": "here"}
    found = go(rf"lock {place}")
    if found and at(found) != "tv":
        return {"do": "power", "way": "lock", "on": at(found)}
    found = go(r"(?:turn|switch) off (?:the |my |all )?(?:the )?(?:screens?|monitors?|displays?)(?P<on>)", r"(?:turn|switch) (?:the |my )?(?:screens?|monitors?|displays?) off(?P<on>)",
               rf"(?:turn|switch) off the (?:screens?|monitors?) (?:of|on) {place}")
    if found:
        return {"do": "power", "way": "screen off", "on": at(found) if found["on"] else "here"}
    if re.fullmatch(r"(?:cancel|abort|stop) (?:the |that )?(?:shut ?down|restart|countdown)|(?:don't|do not) (?:shut down|turn off|restart)(?: .*)?", t):
        return {"do": "power", "way": "cancel"}

    light = _light(t)
    if light:
        return light

    # where: "... on the tv", "... on my laptop". Twice, for "on youtube on the tv".
    on = service = None
    where = {}
    for _ in range(3):
        found = re.fullmatch(rf"(?P<rest>.+?) (?:on|in|at|to|through|with|using) {place}", t)
        if found and on is None:
            on, t = at(found), found["rest"]
        found = re.fullmatch(r"(?P<rest>(?:play|put) .+?) on (?:my |the )?(?P<device>(?:i|cell|mobile )?phone|ipad|tablet|speakers?|echo|alexa|sonos)", t)
        if found and not on:
            where, t = {"device": re.sub(r".*phone", "phone", found["device"]).removesuffix("s")}, found["rest"]
        found = re.fullmatch(r"(?P<rest>.+?) (?:on|from|in|with|using|through|via) (?P<service>youtube|spotify)", t)
        if found and service is None:
            service, t = found["service"], found["rest"]
    if on:
        where = {"on": on}
    device = where.pop("device", None)

    # playing
    if go(r"(?:play|resume|continue|unpause|keep playing|press play|hit play)" + _IT):
        return {"do": "media", "way": "play", **where}
    if go(r"(?:pause|press pause)" + _IT):
        return {"do": "media", "way": "pause", **where}
    if go(r"(?:stop) (?:it|the (?:music|song|video|movie|film|show|playback)|my music|playing)|stop playing (?:it|music|the music)"):
        return {"do": "media", "way": "pause", **where}
    if go(r"(?:(?:play |go to |skip to )?(?:the )?next|skip)(?: (?:one|song|track|video|this(?: (?:one|song|track))?|it|the song))?", r"skip ahead"):
        return {"do": "media", "way": "next", **where}
    if go(r"(?:play |go (?:back )?to )?(?:the )?(?:previous|last) (?:one|song|track|video)(?: again)?", r"go back (?:a|one) (?:song|track)"):
        return {"do": "media", "way": "previous", **where}
    found = go(r"(?:turn |bring )?(?:the |my )?volume (?P<way>up|down)", r"turn (?P<way>up|down) (?:the |my )?(?:volume|sound|music|it)", r"turn (?:the |my )?(?:volume|sound|music|it) (?P<way>up|down)(?: a (?:bit|little|lot))?",
               r"(?:make it |a (?:bit|little) |much )?(?P<way>louder|quieter|softer)")
    if found:
        return {"do": "volume", "way": {"louder": "up", "quieter": "down", "softer": "down"}.get(found["way"], found["way"]), **where}
    found = go(r"(?:set |turn |put |bring )?(?:the |my )?(?:volume|sound)(?: up| down)?(?: to| at)? (?P<level>\d{1,3})(?: ?%| ?per ?cent)?")
    if found:
        return {"do": "volume", "way": "set", "level": min(100, int(found["level"])), **where}
    found = go(r"(?P<way>mute|unmute)(?: (?:it|yourself|the (?:sound|volume|music|pc|computer|video)))?", rf"(?P<way>mute|unmute) {place}")
    if found:
        return {"do": "volume", "way": found["way"], **({"on": at(found)} if "on" in found.groupdict() else where)}
    if go(r"what is (?:this (?:song|music|track)(?: called)?|playing|the (?:song|track)(?: called)?|the name of (?:this|the) (?:song|track))",
          r"(?:tell me )?(?:what|which) (?:song|track|music) (?:is (?:this|it|that|playing|on)|this is|it is)", r"name this (?:song|track)",
          r"what am i listening to", r"who (?:sings|is singing|made) this(?: song| track)?", r"who is this (?:song |track )?by"):
        return {"do": "playing"}
    found = go(r"(?:play|watch|queue)(?: up)? (?P<x>.+)", r"put on (?P<x>.+)") or (service or on) and go(r"(?:put|stick|throw) (?P<x>(?!my |the |your |it$).+)")
    if found and not re.match(r"(?:hide and seek|(?:a |the )?(?:game|trick|joke)\b)", found["x"]):
        if device:
            return {**_play(found["x"], "spotify"), "device": device}
        return {**_play(found["x"], service), **where}
    if device:
        return None
    found = go(r"(?:search|look) (?:for |up )?(?P<x>.+)", r"find (?:me )?(?P<x>.+)") if service == "youtube" else None
    if found:
        return {"do": "visit", "what": music.results_address(found["x"]), **where}
    if service:
        t = f"{t} on {service}"

    # screens and windows
    found = go(r"(?:switch|change|set|go)(?: (?:it|the tv|tv))? to (?P<x>hdmi ?\d|(?:the )?(?:playstation|ps ?\d|xbox|switch|nintendo|console|cable box|decoder))", r"(?P<x>hdmi ?\d)")
    if found and "tv" in places:
        return {"do": "input", "what": found["x"].removeprefix("the ")}
    if go(r"minimi[sz]e (?:everything|all(?: the)?(?: windows)?|all of them)", r"show (?:me )?(?:the |my )?desktop", r"hide everything"):
        return {"do": "minimise", **where}
    if go(r"(?:take |make )(?:a )?screen ?shot(?: of (?:this|my screen|the screen))?", r"screen ?shot(?: this)?"):
        return {"do": "screenshot", **where}
    if go(r"how much battery (?:is left|do i have(?: left)?|is there)", r"(?:what is )?(?:the |my )?battery(?: level| percentage)?", r"(?:is|are) (?:my |the )?\w+ (?:plugged in|charging)",
          r"how much (?:disk |free )?space (?:is|do i have) (?:left|free)", r"how is (?:the |my )?(?:pc|computer|laptop)(?: doing)?"):
        return {"do": "health", **where}
    found = go(r"google (?!maps|drive|docs|calendar|photos|translate|chrome)(?P<x>.+)", r"search (?:google|the web|online|the internet) for (?P<x>.+)", r"(?:search|look up|search for) (?P<x>.+) on google")
    if found:
        return {"do": "search", "what": found["x"], **where}
    found = go(r"switch(?: over)? to (?:the |my )?(?P<x>.+?)(?: window)?")
    if found and not re.search(r"\bmode$", found["x"]):
        return {"do": "switch", "what": found["x"], **where}
    found = go(r"(?:close|quit|exit|kill)(?: down| out of)? (?:the |my )?(?P<x>.+?)(?: window| app| program)?")
    if found and not re.search(r"\bmode$", found["x"]):
        return {"do": "close", "what": found["x"], **where}
    found = go(r"(?:go to|visit|open(?: up)?) (?P<x>\S+(?:\.| dot )[a-z]{2,}(?:/\S*)?)")
    if found and pc.address(found["x"]):
        return {"do": "visit", "what": pc.address(found["x"]), **where}
    found = go(r"(?:open|launch|start|boot|fire|load|run)(?: up)? (?P<x>.+?)(?: up)?(?: for me)?", r"bring up (?P<x>.+)")
    if found and not re.search(r"\bmode$|^(?:a |the |my )?(?:timer|alarm|countdown|list)\b", found["x"]):
        return {"do": "open", "what": found["x"], **where}
    return None


def understand(t, places):
    """The actions in a sentence as `commands.normalise` leaves it, or None if it isn't only that."""
    if re.fullmatch(r"(?:turn|switch) (?:everything|it all) off|(?:turn|switch) off everything|everything off", t):
        return [{"do": "everything off"}]
    whole = _one(t, places) if not _SPLIT.search(t) and not re.match(r"close .+(?: and |, )", t) else None
    if whole:
        return [_trim(whole)]
    several = re.fullmatch(r"(?P<verb>(?:turn|switch) (?:on|off)|restart|close|wake up) (?P<rest>.+(?: and |, ).+)", t)
    if several and not _SPLIT.search(t):
        parts = [_one(f"{several['verb']} {p}", places) for p in re.split(r"\s*,\s*(?:and )?|\s+and\s+", several["rest"]) if p]
        return [_trim(p) for p in parts] if all(parts) and len(parts) <= 6 else None
    parts, out = [p for p in _SPLIT.split(t) if p], []
    if len(parts) > 6:
        return None
    for part in parts:
        action = _one(part, places)
        if action is None:   # "play rock and roll" isn't two things
            action = _one(t, places) if len(parts) == 2 else None
            return [_trim(action)] if action else None
        before = out[-1] if out else {}
        if action["do"] in ("youtube", "music") and before.get("do") == "open" and before["what"] in ("youtube", "spotify"):
            # "open up youtube and play some vsauce" is one thing
            out.pop()
            action = {**_play(re.sub(r"^(?:play|watch|put on) ", "", part), before["what"]), **{k: v for k, v in action.items() if k == "on"}}
            if "on" not in action and before.get("on"):
                action["on"] = before["on"]
            before = out[-1] if out else {}
        if "on" in KINDS[action["do"]] and "on" not in action and before.get("on") not in (None, "here"):
            if before["on"] != "tv" or action["do"] in ("youtube", "media", "volume") or action["do"] == "open" and action["what"] in pc.SITES:
                action["on"] = before["on"]
        out.append(action)
    return [_trim(a) for a in out]


def _trim(action):
    return {k: v for k, v in action.items() if v not in (None, "")}


# -- doing it ------------------------------------------------------------------------------------------------------------------


def risky(action):
    """Does this need the owner, and a yes?"""
    return action["do"] == "close" or action["do"] == "power" and action["way"] in ("off", "restart", "sleep") and action.get("on") != "tv"


def _shown(words, longest=80):
    """A title from the internet, fit to be read out."""
    words = re.sub(r"\s+", " ", re.sub(r"[^\w\s.,:;!?'&/()%+-]", " ", words)).strip()
    return words if len(words) <= longest else words[:longest].rsplit(" ", 1)[0]


class Hands:
    """`friends` is the Friends that knows the other Cheddars, or None."""

    def __init__(self, store, computer=None, friends=None, sleep=time.sleep):
        self.store, self.computer, self.friends, self.sleep = store, computer or pc.Computer(), friends, sleep
        self.tv, self.lights = TV(store, sleep=sleep), Lights(store)
        self.spotify = Spotify(store, self._start_spotify, sleep=sleep)
        self.last, self.last_at = None, 0.0     # where something was played last: "it" in "turn it up"
        self._counting = None, 0.0              # the place that is about to turn off, and until when that can be stopped
        self._name, self._battery = "", None
        self.playing_since, self.paused = 0.0, False
        self._locks, self._asking = defaultdict(threading.RLock), threading.local()     # one thing at a time in each place

    @property
    def _trusted(self):
        return getattr(self._asking, "trusted", False)

    @property
    def counting(self):
        """The place that is about to turn off, or None."""
        place, until = self._counting
        return place if time.monotonic() < until else None

    @counting.setter
    def counting(self, place):
        self._counting = place, time.monotonic() + pc.COUNTDOWN + 2

    # -- the places there are ----------------------------------------------------------------------------------

    @property
    def here(self):
        """What this computer is called."""
        name = self.store.get_state("computer_name", "")
        if name:
            return name
        if self._battery is None:
            self._battery = self.computer.health()["battery"] is not None
        return "laptop" if self._battery else "main pc"

    def rename_here(self, name):
        name = text.strip_article(text.clean_name(name))
        if not name:
            raise CheddarError("That needs a name.")
        self.store.set_state("computer_name", name)

    def others(self):
        """{id: friend} of the linked Cheddars."""
        return {f["id"]: f for f in self.friends.link.friends()} if self.friends else {}

    def places(self):
        out = {"here": [self.here, "pc", "computer", "this pc", "this one"]}
        for number, f in self.others().items():
            out[number] = [f["called"]]
        taken = {_same_computer(n) for k, names in out.items() if k != "here" for n in names}
        out["here"] = [n for n in out["here"] if _same_computer(n) not in taken]
        out["tv"] = ["tv", "television", "telly", "lg tv", "tv screen", "smart tv"]
        return out

    def called(self, on):
        if on == "tv":
            return "the TV"
        name = self.here if on in (None, "here") else self.others().get(on, {}).get("called", "that computer")
        return text.the(name) if not re.match(r"\w+'s ", name) else text.capitalize(name)

    # -- one action ------------------------------------------------------------------------------------------------

    def describe(self, action):
        """'turn off the main pc', for asking first."""
        kind, on, what = action["do"], action.get("on"), action.get("what", "")
        if kind == "power":
            return {"off": "turn off ", "restart": "restart ", "sleep": "put "}[action["way"]] + self.called(on) + (" to sleep" if action["way"] == "sleep" else "")
        if kind == "close":
            return f"close {what}" + (f" on {self.called(on)}" if on not in (None, "here") else "")
        return kind

    def do(self, action, trusted=True):
        """Do one action. Returns a sentence, or raises a CheddarError with one. Only somebody who is `trusted` gets to
        see the owner's files and projects."""
        action = clean(action)
        if action is None:
            raise CheddarError("I can't do that.")
        on = action.get("on")
        if on is not None and on not in ("here", "tv", "spotify") and on not in self.others():
            raise CheddarError("I don't know that computer any more.")
        with self._locks[on or "here"]:
            self._asking.trusted = trusted
            said = getattr(self, "_" + action["do"].replace(" ", "_"))(on, action)
        way = action.get("way")
        if action["do"] in ("youtube", "music") or action["do"] == "media" and way == "play":
            self.playing_since, self.paused = time.time(), False
        elif action["do"] == "media" and way in ("pause", "stop") or action["do"] == "everything off":
            self.paused = way == "pause"
            self.playing_since = self.playing_since if self.paused else 0.0
        return said

    def do_all(self, actions, trusted=True):
        """Do them in order, as far as it goes. Returns what to say."""
        said = []
        for n, action in enumerate(actions):
            try:
                words = self.do(action, trusted)
            except CheddarError as error:
                if len(actions) == 1:
                    raise
                said.append(str(error))
                if action["do"] == "power" and n + 1 < len(actions):
                    said.append("So I left the rest.")
                    break
                continue
            if words and not (action["do"] == "power" and action.get("way") == "on" and n + 1 < len(actions)):
                said.append(words)
        return " ".join(said) or "Done."

    def _used(self, on):
        self.last, self.last_at = on, time.time()

    def _it(self, on):
        """The place that is meant when none is said: where something was played last."""
        if on:
            return on
        return self.last if self.last and time.time() - self.last_at < REMEMBER_LAST else "here"

    def _there(self, on, action, wait=0.0):
        """Let another Cheddar do it on its computer."""
        return self.friends.command(on, {k: v for k, v in action.items() if k != "on"}, wait)

    def _tv_ready(self):
        return self.tv.on()

    def _start_spotify(self):
        found = self.computer.find_program("spotify")
        if found and "spotify" in found.name.lower():
            self.computer.start(found)
        else:
            raise CheddarError("Spotify isn't open anywhere, and I can't find its program on this computer. Open it on your phone, then ask me again.")

    # each of these does one kind of action

    def _open(self, on, action):
        what, on = re.sub(r"^(?:the|my|a|an)\s+", "", action["what"]), on or "here"
        if on == "tv":
            self._tv_ready()
            return f"Opening {self.tv.open(what)} on the TV."
        if on != "here":
            return self._there(on, action)
        folder = self.computer.folder(what)
        if folder and self._trusted:
            self.computer.show(folder)
            return f"Here is your {folder.name} folder."
        project = self._project(what) if self._trusted else None
        if project:
            return project
        program = self.computer.find_program(what)
        if program and pc.likeness(pc.NICKNAMES.get(what, what), program.name) >= 0.75 or program and not pc.address(what):
            if pc.likeness(pc.NICKNAMES.get(what, what), program.name) >= 0.6:
                self.computer.start(program)
                return f"Opening {program.name}."
        if what in ("browser", "internet", "the web"):
            self.computer.visit("https://www.google.com")
            return "Opening your browser."
        site = pc.address(what)
        if site:
            self.computer.visit(site)
            return f"Opening {what}."
        if self._trusted:
            project = self._project(what, loose=True)
            if project:
                return project
            file = self.computer.find_file(what)
            if file:
                self.computer.show(file)
                return f"Opening {_shown(file.stem)}."
        parts = [p for p in re.split(r"\s*,\s*(?:and )?|\s+and\s+", what) if p]
        if 1 < len(parts) <= 6:       # "open unity, spotify and discord"
            return " ".join(self._each(parts, on))
        raise NotFound(f"I can't find a program, file or site called {what} on this computer.")

    def _each(self, parts, on):
        out = []
        for part in parts:
            try:
                out.append(self._open(on, {"do": "open", "what": part}))
            except NotFound as error:
                out.append(str(error))
        return out

    def _project(self, what, loose=False):
        found = re.fullmatch(r"(?:unity )?project (?:called )?(?P<x>.+)|(?P<y>.+?) (?:unity )?project", what)
        if not found and not loose:
            return None
        projects = self.computer.unity_projects()
        name = (found["x"] or found["y"]) if found else what
        if not projects:
            return None
        if name in ("last", "latest", "unity", "last unity", "latest unity", "current"):
            best = projects[0]
        else:
            best = pc.closest(name, projects, lambda p: p[0], least=0.75)[0]
        if not best:
            return None
        self.computer.open_unity(best[1], best[2])
        return f"Opening your Unity project {_shown(best[0])}. That can take a minute."

    def _close(self, on, action):
        if on not in (None, "here"):
            return self._there(on, action)
        self.computer.close(action["what"])
        return f"I asked {action['what']} to close. If something isn't saved, it will ask you."

    def _switch(self, on, action):
        if on not in (None, "here"):
            return self._there(on, action)
        self.computer.switch(action["what"])
        return "There you go."

    def _visit(self, on, action):
        if on == "tv":
            raise CheddarError("I can't open sites on the TV, only its apps and YouTube.")
        if on not in (None, "here"):
            return self._there(on, action)
        self.computer.visit(action["what"])
        return "Opening it."

    def _search(self, on, action):
        self._visit(on, {"do": "visit", "what": "https://www.google.com/search?q=" + quote(action["what"], safe="")})
        return f"Here is Google on {action['what']}."

    def _youtube(self, on, action):
        what, on = action.get("what", ""), on or "here"
        if not what:
            return self._open(on, {"do": "open", "what": "youtube"})
        try:
            videos = music.find_videos(what)
        except OSError:
            raise CheddarError("I can't reach YouTube right now.") from None
        seen = self.store.get_state("videos", [])
        if not videos:
            if on == "tv":
                raise CheddarError(f"I couldn't find anything for {what} on YouTube.")
            self._visit(on, {"do": "visit", "what": music.results_address(what)})
            return f"I opened what YouTube has for {what}, but I couldn't pick one."
        best = next((v for v in videos[:8] if v[0] not in seen), videos[0])
        if on == "tv":
            self._tv_ready()
            self.tv.youtube(best[0])
        else:
            self._visit(on, {"do": "visit", "what": "https://www.youtube.com/watch?v=" + best[0]})
        self.store.set_state("videos", [*[v for v in seen if v != best[0]], best[0]][-40:])
        self._used(on)
        title, by = _shown(best[1]), _shown(best[2], 40)
        return f"Playing {title or what}{f' by {by}' if by and by.lower() not in title.lower() else ''}{'' if on == 'here' else f' on {self.called(on)}'}."

    def _music(self, on, action):
        what, kind = action.get("what", ""), {"song": "track"}.get(action.get("kind", ""), action.get("kind", ""))
        if not what and kind != "liked":
            return self._media(on, {"way": "play"})
        if not self.spotify.connected:
            if kind in ("playlist", "liked"):
                raise CheddarError(music.NOT_CONNECTED)
            return self._youtube(on, {"what": what + (" songs" if kind == "artist" else " full album" if kind == "album" else "")}) + " Spotify isn't connected yet."
        device = action.get("device") or ({"tv": "tv", "here": "computer", None: ""}[on] if on in ("tv", "here", None) else self.others()[on]["called"])
        said = self.spotify.play(what, kind, device)
        self._used("spotify")
        return f"Playing {_shown(said)} on Spotify."

    def _media(self, on, action):
        on, way = self._it(on), action["way"]
        if on == "here" and self.spotify.connected and not self.last:
            now = self._quiet(self.spotify.now)
            on = "spotify" if now else on
        if on == "spotify":
            self.spotify.media(way)
        elif on == "tv":
            self.tv.media(way)
        elif on == "here":
            self.computer.media(way)
        else:
            return self._there(on, {**action, "do": "media"})
        return {"play": "Playing.", "pause": "Paused.", "stop": "Stopped.", "next": "Skipped.", "previous": "Going back."}[way]

    @staticmethod
    def _quiet(work):
        try:
            return work()
        except (CheddarError, OSError):
            return None

    def _volume(self, on, action):
        on, way, level = self._it(on), action["way"], action.get("level")
        if on == "spotify":
            now = (self._quiet(self.spotify.now) or {}).get("volume")
            if now is None or way in ("mute", "unmute"):
                on = "here"
            else:
                self.spotify.volume(level if way == "set" else min(100, max(0, now + (15 if way == "up" else -15))))
        if on == "tv":
            self.tv.volume(way, level)
        elif on == "here":
            self.computer.volume(way, level)
        elif on != "spotify":
            return self._there(on, action)
        return {"up": "Louder.", "down": "Quieter.", "set": f"The volume is {level} percent.", "mute": "Muted.", "unmute": "The sound is back on."}[way]

    def _power(self, on, action):
        way = action["way"]
        if way == "cancel":
            on, self.counting = on or self.counting or "here", None
            if on in ("here", "tv"):
                was = self.computer.turning_off
                self.computer.power("cancel")
                return "Okay, I stopped it." if was else "Nothing was about to turn off."
            return self._there(on, action)
        on = on or "here"
        if on == "tv":
            if way == "on":
                return "The TV is on." if self.tv.on() else "The TV is already on."
            if way not in ("off", "sleep", "screen off"):
                raise CheddarError("I can turn the TV on and off, but not that.")
            return "The TV is off." if self.tv.off() else "The TV is already off."
        if on == "here":
            if way == "on":
                return f"{text.capitalize(self.called(on))} is on already. I'm running on it."
            self.computer.power(way)
            if way in ("off", "restart"):
                self.counting = "here"
                return f"{'Turning off' if way == 'off' else 'Restarting'} {self.called(on)} in {pc.COUNTDOWN} seconds. Say cancel to stop me."
            return {"sleep": "Good night, computer.", "lock": "Locked.", "screen off": "The screen is off."}[way]
        if way == "on":
            return self._wake(on)
        said = self._there(on, action)
        if way in ("off", "restart"):
            self.counting = on
        return said

    def _wake(self, on):
        row = self.others()[on]
        if self.friends.awake(on):
            return f"{text.capitalize(self.called(on))} is on already."
        if not row.get("macs"):
            raise CheddarError(f"I don't know how to wake {self.called(on)} yet. Its Cheddar tells mine once both have been on at the same time and "
                               "it lets me control it.")
        for _ in range(3):
            pc.wake(row["macs"], [row.get("lan", "")])
            self.sleep(0.5)
        return f"I sent {self.called(on)} the wake-up call. It has to be allowed in its settings, and it takes a minute."

    def _light(self, on, action):
        way, level, colour = action["way"], action.get("level"), action.get("colour")
        change = {"brighter": 25, "dimmer": -25}.get(way, 0)
        done = self.lights.set(action.get("what", ""), way != "off", level, colour, change)
        which = done[0].name if len(done) == 1 else f"{len(done)} lights"
        verb = "is" if len(done) == 1 else "are"
        how = "off" if way == "off" else way if change else f"at {level} percent" if level is not None else colour or "on"
        return f"{text.capitalize(text.the(which)) if len(done) == 1 else which} {verb} {how}."

    def _input(self, on, action):
        self._tv_ready()
        return f"The TV shows {self.tv.input(action['what'])}."

    def _show(self, on, action):
        if on == "tv":
            self.tv.show(action["what"])
            return "I put it on the TV."
        if on in (None, "here"):
            return action["what"]
        return self._there(on, action)

    def _say(self, on, action):
        """Out loud, at another Cheddar. Here it is `friends` that says it."""
        return action["what"] if on in (None, "here", "tv") else self._there(on, action)

    def _minimise(self, on, action):
        if on not in (None, "here"):
            return self._there(on, action)
        self.computer.minimise()
        return "There is your desktop."

    def _screenshot(self, on, action):
        if on not in (None, "here"):
            return self._there(on, action)
        self.computer.screenshot()
        return "I took one. It is in Pictures, Screenshots."

    def _playing(self, on, action):
        if not self.spotify.connected:
            raise CheddarError("I can only tell what Spotify is playing. " + music.NOT_CONNECTED)
        now = self.spotify.now()
        if not now:
            return "Nothing is playing on Spotify."
        title = re.sub(r"\s*[(\[](?:feat|ft|with)\b[^)\]]*[)\]]", "", now["title"], flags=re.IGNORECASE) or now["title"]  # they are in "by" too
        return f"{'' if now['playing'] else 'It was '}{_shown(title)}{', by ' + _shown(now['by'], 60) if now['by'] else ''}."

    def _everything_off(self, on, action):
        """The music, the TV and the lights, as far as there are any."""
        problems = []
        for there, work in ((True, lambda: self.computer.media("stop")), (self.spotify.connected, lambda: self.spotify.media("pause")),
                            (self.tv.known, self.tv.off), (self.lights.known, lambda: self.lights.set("", False))):
            try:
                if there:
                    work()
            except CheddarError as error:
                if there is not True and "Nothing is playing" not in str(error):
                    problems.append(str(error))
        return " ".join(problems) or "Everything is off."

    def _health(self, on, action):
        if on not in (None, "here"):
            return self._there(on, action)
        now = self.computer.health()
        battery = "" if now["battery"] is None else f"The battery is at {now['battery']} percent{' and charging' if now['plugged'] else ''}. "
        return f"{battery}There is {now['free']:.0f} gigabytes free."


class NotFound(CheddarError):
    """There is nothing by that name. Claude may still know what was meant."""
