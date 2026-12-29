"""The home: laundry, food that goes off, what was left open, how tidy it is, and packing."""

import logging
import re
import threading
import time
from datetime import date

from . import CheddarError, atdesk, daily, packet, reading, text, tools, when
from .commands import ROUTES, Reply, normalise
from .detect import crop, overlap
from .eatfirst import DAY, TYPICAL, EatFirst, day_in, name_of
from .forecast import NO_PLACE, there
from .habits import DOORS
from .laundry import Laundry
from .lookout import without_faces
from .opened import Openings
from .packing import Packing, find, in_words, is_bag, items_in, left_in
from .tidy import Tidy
from .watcher import Watcher

log = logging.getLogger("cheddar")

EARLY, early = tools.sentences()
FIRST = []          # those that have to be asked before the rules and the drawers: "I put my jeans in the wash" isn't about where the jeans are
EVERY = 20          # seconds between two looks at the clock
PATIENCE = 2.5      # seconds that an answer waits for the weather
AGAIN = 1800        # seconds before somebody hears the same again on the way out


def sooner(*patterns, claude=False):
    def register(function):
        FIRST.extend((re.compile(p), function) for p in patterns)
        return early(*patterns, claude=claude)(function)
    return register


class Household:
    """What the five of them share: when to speak up, and the clock."""

    def __init__(self, a, kit):
        self.a, self.kit = a, kit
        self.said = {}          # words: when somebody heard them on the way out
        self.stopping, self.thread = threading.Event(), None

    def first(self, t, voice):
        for pattern, function in FIRST:
            match = pattern.fullmatch(t)
            reply = function(self.a, voice, **match.groupdict()) if match else None
            if reply is not None:
                return reply
        return None

    # -- speaking up ---------------------------------------------------------------------------------------------------------------------

    @property
    def away(self):
        return bool(self.a.routines and self.a.routines.home is False)

    def tell(self, words, late=False):
        """Say something that nobody asked for just now. False if this is a bad moment. `late`: also at night."""
        if self.a.store.ghost or self.a.calls and self.a.calls.call or self.kit.quiet() and not late:
            return False
        if self.away:
            self.kit.alert(words, "/tools")
            return True
        if self.kit.playing():
            return False
        self.kit.announce(words)
        return True

    def packed(self, words):
        """"Charger, packed.", and for a moment "no" is enough to object."""
        def no():
            self.a.tools.packing.out()
            return "Okay, not packed."
        if not words.endswith(", packed.") or not tools.offer(self.a, self.kit, words, lambda: "Okay.", no, 20):
            self.kit.announce(words, quiet=self.kit.quiet() or self.kit.playing())

    def leaving(self):
        """What to say to somebody who goes out: what isn't packed, and what is open."""
        try:
            said = [w for w in (self.a.tools.packing.leaving(), self.a.tools.openings.leaving()) if w]
        except CheddarError:
            return None
        return " ".join(said) or None

    def on_the_way(self, at_the_door=False):
        """The same by itself, at the door or after they left, and not twice."""
        now = time.time()
        if at_the_door:
            house = self.a.house
            doors = [w for w in house.working if set(text.tokens(f"{w.name} {w.room}")) & set(DOORS)] if house else []
            words = self.a.tools.packing.at_the_door() if any(w.people for w in doors) else None
        else:
            words = self.leaving()
        if not words or now - self.said.get(words, 0) < AGAIN:
            return None
        self.said = {words: now}
        return words

    # -- running ---------------------------------------------------------------------------------------------------------------------------

    def start(self):
        self.stopping.clear()
        self.thread = threading.Thread(target=self._run, name="household", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(10)
        for thread in self.a.tools.packing.threads:
            thread.join(2)

    def _run(self):
        while not self.stopping.wait(EVERY):
            self.tick()

    def tick(self):
        if self.a.store.ghost:
            return
        tasks = (self.a.tools.laundry.tick, lambda: self.a.tools.fresh.tick(here=not self.away), lambda: self.a.tools.openings.tick(home=not self.away), self.a.tools.tidy.tick)
        for task in tasks:
            try:
                task()
            except CheddarError as error:
                log.info("household: %s", error)
            except Exception:       # one of them must not stop the others
                log.exception("something at home went wrong")


def _part(self, name):
    part = getattr(self.tools, name)
    if part is None:
        raise CheddarError("I can't do that in this mode.")
    return part


# -- packing ------------------------------------------------------------------------------------------------------------------------------------

BAG = r"(?:(?:suit|brief)case|back ?pack|rucksack|luggage|duffel(?: bag)?|(?:travel |school |gym |hand |sports |weekend )?bags?|hand luggage|trolley)"
PLIST = r"(?:packing list|list for (?:packing|the (?:trip|bag|suitcase|holidays?))|pack list)"
_I = r"(?:i|we)(?:'ve| have|'m| am)?(?: just| already| now)*"
# What is said to me and isn't the name of a thing.
_VERB = re.compile(r"^(?:do|does|did|can|could|will|would|turn|play|open|close|stop|start|set|tell|show|call|send|remind|put|add|take|remove|get|give|make|find|look|read|write|say|go|let|check|"
                   r"no|yes|okay|nothing|never|nevermind|cancel|forget|wait|hello|hi|thanks|good|there|that|this)\b|\b(?:i|we|you|he|she|it|they|is|are|was|were|has|isn't|aren't|what|where|when|who|how|why)\b")


_NOT_LUGGAGE = re.compile(r"\b(?:lunch(?: ?box)?|breakfast|dinner|sandwich(?:es)?|shopping|groceries|dishwasher)\b", re.I)


def _open_list(self):
    packing = self.tools.packing
    return packing.row() if packing else None


def _with_weather(self, words, first=False):
    """The answer, and the weather there if this is where packing begins. If the network is slow that comes later, by itself."""
    packing, lock, state, ready = self.tools.packing, threading.Lock(), {"late": False, "said": None}, threading.Event()
    if packing.row()["began"]:
        return Reply(words)

    def ask():
        said = packing.began()
        with lock:
            state["said"], late = said, state["late"]
            ready.set()
        if said and late:
            self.tools.household.kit.announce(said)
    packing.start(ask)
    ready.wait(PATIENCE)
    with lock:
        state["late"] = not ready.is_set()
        weather = state["said"]
    return Reply(" ".join(w for w in ((weather, words) if first else (words, weather)) if w))


def _trip(self, words):
    """(place, day) in "Crete on Friday", with the day of the trip from the calendar if it is there."""
    now = self.tools.packing.clock()
    found = re.search(rf"^(?P<place>.*?),? ?\b(?P<day>{DAY})$", words or "")
    day = day_in(found["day"], date.fromtimestamp(now)) if found else None
    place = re.sub(r"^(?:(?:my|our|the|a) )*(?:(?:trip|flight|holidays?|vacation|weekend|journey) )?(?:(?:to|in|on) )?", "", (found["place"] if day else words or "").strip())
    if NO_PLACE.fullmatch(place):
        place = ""
    if self.agenda and place and not day:
        event = self.agenda.find(place) or next((e for e in self.agenda.between(now, now + 14 * 86400) if text.coverage(place, e["place"] or "") == 1), None)
        day = event and date.fromtimestamp(event["start"])
    if not words:       # just "I'm packing", and the trip may be in the calendar with its place
        trip = _coming_trip(self, now)
        if trip:
            return trip
    return atdesk.as_said(self, place)[:40] if place else "", day


def _coming_trip(a, now):
    """(place, day) of a trip in the calendar in the next three days, or None."""
    events = a.agenda.between(now, now + 3 * 86400) if a.agenda else ()
    trip = next((e for e in events if e["place"] and re.search(r"\b(?:trip|flight|holidays?|vacation|travel|ferry)\b", e["title"], re.I)), None)
    return trip and (trip["place"].split(",")[0].strip()[:40], date.fromtimestamp(trip["start"]))


@sooner(rf"{_I} (?:packing|starting to pack|gonna pack|going to pack|about to pack)(?: (?:up|my (?:things|stuff|{BAG})|the {BAG}|a {BAG}))?(?: for (?P<trip>.+))?",
        r"(?:let us|let's|time to|help me) pack(?: (?:up|my (?:things|stuff|bags?)))?(?: for (?P<trip>.+))?",
        rf"(?:start|make|open|create|begin|new) (?:me )?(?:a |the |my |another )?(?:new )?{PLIST}(?: for (?P<trip>.+))?", claude=True)
def _packing(self, voice, trip=None):
    if trip and re.match(r"(?:the |a |my )?(?:shop|shopping|lunch|move|moving)\b", trip):
        return None
    self._may_change(voice)
    packing = _part(self, "packing")
    row = packing.begin(*_trip(self, trip))
    if row["items"]:
        return _with_weather(self, "Okay.")
    reply = _with_weather(self, "What goes on the list?", first=True)
    _listen(self)
    return reply


def _listen(self):
    """What is said next goes on the list, for as long as it sounds like things to pack."""
    def raw(said):
        t = normalise(said)
        names = [n for n, _ in items_in(t)]
        if not names or "?" in said or _VERB.search(t) or max(len(n.split()) for n in names) > 4 or not _open_list(self) or self.means_something(said):
            return None
        self.tools.packing.write_down(re.sub(r"^(?:(?:okay|so|um|uh|and|also)\b[, ]*)+", "", text.clean_speech(said), flags=re.I))
        _listen(self)
        return "Okay."
    atdesk.ask(self, "", lambda: "Okay.", "Okay.", 60, raw)


@sooner(rf"(?:put|write|add|note|list|get)(?: down)? (?:on|to|onto|in) (?:the |my |our )?{PLIST}(?: down)?[:,]? (?P<what>.+)",
        rf"(?:put|write|add|note|list|get)(?: down)? (?P<what>.+?)(?: down)? (?:on|to|onto|in|for) (?:the |my |our )?(?:{PLIST}|packing)",
        rf"(?:(?:for|on) )?(?:the |my |our )?{PLIST}[:,] (?P<what>.+)", r"(?:list down|write down|put down|note down) for packing[:,]? (?P<what>.+)", r"(?:for )?packing[:,] (?P<what>.+)", claude=True)
def _write_down(self, voice, what):
    self._may_change(voice)
    packing = _part(self, "packing")
    new = packing.write_down(atdesk.as_said(self, what))
    return Reply("Okay." if new else "It's on the list already.")


@sooner(rf"(?:{_I} )?(?:need|have|want|must|don't forget|remember)(?: to)?(?: pack| take| bring)(?: along| with me)? (?P<what>.+?)(?: along| with me)?")
def _must_pack(self, voice, what):
    if _open_list(self) is None or not re.search(r"\bpack\b", normalise(self._said)) or re.fullmatch(r"(?:everything|it|that|this|up|my (?:bags?|things|stuff))", what):
        return None
    return _write_down(self, voice, what)


@sooner(rf"(?:take|remove|delete|cross|strike|scratch)(?: off)? (?P<what>.+?) (?:off|from|out of)(?: of)? (?:the |my |our )?(?:{PLIST}|list)", rf"{_I} (?:don't|do not|won't) (?:need|want|take|have to (?:pack|take|bring)) (?:to (?:pack|take|bring) )?(?P<what>.+?)(?: on (?:the|this) trip| after all| any ?more)?")
def _cross_out(self, voice, what):
    row = _open_list(self)
    said_which = re.search(r"\bpack", normalise(self._said))
    if row is None:
        return Reply("There is no packing list.") if said_which else None
    names = [n for n, _ in items_in(what)]
    if not any(find(row["items"], n) for n in names):
        return Reply("That isn't on the list.") if said_which else None
    self._may_change(voice)
    for n in names:
        self.tools.packing.cross_out(n)
    return Reply("Okay.")


_ALL = r"(?:everything|it all|all of it|all)"


@sooner(rf"{_I} (?:done|finished|ready)(?: with)? (?:packing|the packing)", rf"(?:my|the|our) {BAG} (?:is|are) (?:packed|ready)", rf"{_I} (?:all )?packed(?: up)?", rf"{_I} (?:packed|got) {_ALL}(?: packed)?",
        rf"(?:did|have) (?:i|we) (?:pack|packed|got|get) {_ALL}(?: packed)?", rf"(?:is|do i have) {_ALL} (?:packed|in (?:the|my) {BAG})", r"(?:am i|are we) (?:done|finished) packing", rf"{_ALL} is (?:packed|in(?: (?:the|my) {BAG})?)")
def _packed_all(self, voice):
    row = _open_list(self)
    if row is None or not row["items"]:
        return Reply("There is no packing list.") if re.search(r"\bpack", normalise(self._said)) and row is None and re.match(r"(?:did|have|am|are|is)\b", normalise(self._said)) else None
    left = left_in(row)
    if left and re.fullmatch(rf"{_I} (?:packed|got) {_ALL}(?: packed)?|{_ALL} is .+", normalise(self._said)):       # told, and not asked
        def yes():
            self._may_change(voice)
            for i in left:
                self.tools.packing.tick(i["name"], i["n"])
            return "Okay, that's everything."
        return atdesk.ask(self, f"{text.capitalize(in_words(left))} too?", yes)
    return Reply(f"You haven't packed {in_words(left)}." if left else "Yes, everything.")


@sooner(rf"{_I} (?:packed|put|placed|threw|stuffed|got) (?P<what>.+?)(?: (?:in|into|inside|to) (?:the|my|our) (?P<bag>{BAG}))?", rf"(?P<what>.+?) (?:is|are|went|goes|go)(?: now| already)? (?:in|into|inside) (?:the|my|our) (?P<bag>{BAG})",
        r"(?P<what>.+?) (?:is|are) (?P<bag>packed)", claude=True)
def _packed(self, voice, what, bag=None):
    """Only while a list is open. Without one these are about a drawer, a bag that things are kept in, or lunch."""
    row, t = _open_list(self), normalise(self._said)
    if row is None or not (bag or re.match(rf"{_I} packed\b", t)) or re.match(r"(?:what|who|where|if|when|up)\b", what):
        return None
    if what in ("it", "that", "this", "them", "these"):
        return None
    items = items_in(atdesk.as_said(self, what))
    if not bag and not any(find(row["items"], n) for n, _ in items) and any(_NOT_LUGGAGE.search(n) for n, _ in items):
        return None         # "I packed my lunch"
    self._may_change(voice)
    packing = self.tools.packing
    ticked = []
    for name, n in items:
        item = packing.tick(name, n)
        if item is None:
            packing.also(name, n)
        ticked.append(item)
    left = left_in(packing.row())
    partly = [i for i in ticked if i and i["packed"] < i["n"]]
    words = "Okay, that's everything." if not left and row["items"] else f"Okay, {in_words(partly)} to go." if partly else "Okay."
    return _with_weather(self, words)


_NOT = r"(?:is not|are not|isn't|aren't|was not|wasn't|not)"


@sooner(rf"(?:no,? )?{_I} (?:took|taken|pulled|got) (?P<what>.+?) (?:back )?out(?: (?:again|of (?:the|my|our) {BAG}))*", rf"(?:no,? )?(?:it|that|this|(?P<what>.+?)) {_NOT} (?:packed|in (?:the|my|our) {BAG}|in there)(?: yet)?",
        r"(?:no,? )?i (?:haven't|have not|didn't|did not) pack(?:ed)? (?P<what>.+?)(?: yet)?", claude=True)
def _unpacked(self, voice, what=None):
    row = _open_list(self)
    if row is None or re.match(r"(?:is|are|what|why|did)\b", normalise(self._said)):
        return None
    what = None if what in ("it", "that", "this") else what
    self._may_change(voice)
    done = [self.tools.packing.out(n, k) for n, k in items_in(what)] if what else [self.tools.packing.out()]
    return Reply("Okay.") if any(done) or what and any(find(row["items"], n) for n, _ in items_in(what)) else None


@sooner(r"(?:what is|what do i have|what have i got) (?:still )?(?:left|missing)(?: to pack| on (?:the|my) packing list| in (?:the|my) bag)?", r"what (?:do i|must i|should i) (?:still )?(?:have|need)?(?: ?to)? ?(?:still )?pack(?: still)?",
        r"what (?:haven't i|have i not|didn't i) pack(?:ed)?(?: yet)?", r"what else (?:do i (?:have|need) to|should i|must i) pack", claude=True)
def _left(self, voice):
    row = _open_list(self)
    if row is None or not row["items"]:
        return Reply("There is no packing list.") if "pack" in normalise(self._said) else None
    self._known_voice(voice, "read out your list")
    left = left_in(row)
    return Reply(f"{text.capitalize(in_words(left, 12))}." if left else "Nothing, everything is packed.")


@sooner(rf"what is (?:on|in) (?:the |my |our )?{PLIST}", rf"(?:show|read)(?: me)? (?:the |my |our )?{PLIST}", claude=True)
def _the_list(self, voice):
    row = _open_list(self)
    if row is None or not row["items"]:
        return Reply("There is no packing list." if row is None else "The packing list is empty.")
    self._known_voice(voice, "read out your list")
    self.tools.household.kit.show("/tools#packing") if re.match(r"show", normalise(self._said)) else None
    return Reply(f"{text.capitalize(in_words([i for i in row['items'] if not i.get('extra')], 12, 'n'))}.")


@sooner(rf"what is (?:already )?in (?:the|my|our) {BAG}(?: already| so far)?", r"what (?:have i|did i)(?: already)? pack(?:ed)?(?: already| so far)?", rf"what (?:have i|did i) put in (?:the|my) {BAG}", claude=True)
def _in_bag(self, voice):
    row = _open_list(self)
    if row is None or not row["items"]:
        return None
    self._known_voice(voice, "read out your list")
    packed = [i for i in row["items"] if i["packed"]]
    return Reply(f"{text.capitalize(in_words(packed, 12, 'packed'))}." if packed else "Nothing yet.")


@sooner(rf"(?:is|are) (?P<what>.+?) (?:packed|in (?:the|my|our) {BAG})(?: already| yet)?", r"(?:did|have) i pack(?:ed)? (?P<what>.+?)(?: already| yet)?", rf"(?:did|have) i put (?P<what>.+?) in (?:the|my) {BAG}(?: already| yet)?",
        r"where (?:is|are) (?P<where>my .+|the .+)", claude=True)
def _is_packed(self, voice, what=None, where=None):
    row = _open_list(self)
    item = row and find(row["items"], items_in(what or where)[0][0] if items_in(what or where) else "")
    if not item:
        return None
    self._known_voice(voice, "tell what you packed")
    if where:       # what a camera sees says more
        seen = next((r for r in self.store.objects(visible=True) if text.match_strength(item["name"], r["name"]) == text.STRONG), None)
        return Reply("In your bag.") if item["packed"] == item["n"] and not seen else None
    if item["packed"] and item["n"] > item["packed"]:
        return Reply(f"{text.capitalize(text.number(item['packed']))} of {text.number(item['n'])}.")
    return Reply("Not yet." if not item["packed"] else "I think so, I saw it go in." if item["seen"] else "Yes.")


@sooner(r"(?:pack|take|put) (?:the )?same (?:things )?(?:as|like) (?:last time|the last time|before|(?:for|in|on|to) (?P<place>.+))(?: on (?:the|my) list)?",
        rf"(?:use|take|copy|open|reuse) (?:the |my )?(?:last|old|previous|same) {PLIST}(?: again)?", rf"(?:the )?same {PLIST} as (?:last time|before|for (?P<place>.+))", rf"(?:use|take|copy|reuse) the {PLIST} (?:for|of|from) (?P<place>.+)", claude=True)
def _same_again(self, voice, place=None):
    self._may_change(voice)
    packing = _part(self, "packing")
    names = packing.again(place or "")
    if names is None:
        return Reply("I don't have an old list." if not place else "I don't have a list for that.")
    return _with_weather(self, f"{text.capitalize(text.join(names if len(names) < 9 else [*names[:7], f'{len(names) - 7} more']))}." if names else "They're all on the list already.")


@sooner(rf"(?:close|forget|delete|clear|throw away|remove|cancel) (?:the |my |our )?{PLIST}", r"(?:stop|cancel) (?:the )?packing", claude=True)
def _close_list(self, voice):
    self._may_change(voice)
    return Reply("Okay." if _part(self, "packing").close() else "There is no packing list.")


@sooner(rf"(?:this|that|it|here) is (?:my|the) (?P<bag>{BAG})(?: (?:for the trip|i'm packing|to pack))?", rf"(?:i'm packing|use|take|watch) (?:this|that) (?P<bag>{BAG})")
def _this_bag(self, voice, bag):
    """Without a list that is a thing to be learned, as before."""
    if _open_list(self) is None:
        return None
    self._may_change(voice)
    w = self.house.in_front_of() if self._can_look() else None
    if w is None:
        return Reply("I need a camera for that.")
    with w.lock:
        bags = [t for t in w.world.confirmed() if not t.misses and is_bag(t)]
        people = list(w.people)
    if not bags:
        return Reply("I don't see a bag. You can draw a box around it on my page.")
    middle = lambda t: abs((t.box[0] + t.box[2]) / 2 - 0.5) + abs((t.box[1] + t.box[3]) / 2 - 0.5)
    self.tools.packing.choose(w, track=min(bags, key=lambda t: (not t.carried and not any(overlap(t.box, p) > 0.1 for p in people), middle(t))))
    return Reply("Okay.")


# -- laundry -----------------------------------------------------------------------------------------------------------------------------------------

WASHER = r"(?:wash|washing machine|washer|laundry machine)"
LOAD = r"(?:wash|washing|laundry|load(?: of (?:laundry|washing))?|washing machine)"
HERS = r"(?:it|them|everything|(?:the|my|our) (?:laundry|wash|washing|clothes|load|washing machine|dryer))"


def _laundry(self):
    return self.tools.laundry


@sooner(rf"{_I} (?:put|threw|thrown|stuck|loaded) (?P<what>.+?) (?:in|into|inside|in to) (?:the )?(?P<where>{WASHER}|(?:tumble )?dryer)", rf"(?P<what>.+?) (?:is|are|went) (?:in|into) (?:the )?(?P<where>{WASHER}|(?:tumble )?dryer)(?: now)?", claude=True)
def _in_the_wash(self, voice, what, where):
    if _laundry(self) is None or re.match(r"(?:what|who|when|where|if|how|is|are)\b", what) or re.search(r"\b(?:dishes|plates|cups|car|dog|cat)\b", what):
        return None
    self._may_change(voice)
    general = re.fullmatch(rf"(?:a |an |another |some |more )?{LOAD}|{HERS}|(?:my |the |some )?(?:clothes|things|stuff)", what)
    if "dryer" in where:
        if general:
            _laundry(self).to_dryer()
        else:
            _laundry(self).put_on(atdesk.as_said(self, what), place="dryer")
        return Reply("Okay.")
    _laundry(self).put_on("" if general else atdesk.as_said(self, what))
    return Reply("Okay.")


@sooner(rf"{_I} (?:put|turned|switched|started|start|starting|putting|did|doing)(?: on)? (?:a|the|another|my|some) (?:new )?{LOAD}(?: on)?(?: with (?P<what>.+))?", rf"(?:the |a )?{LOAD} is (?:on|running)", claude=True)
def _wash_on(self, voice, what=None):
    if _laundry(self) is None or re.search(r"\bdid the\b", normalise(self._said)):
        return None
    self._may_change(voice)
    _laundry(self).put_on(atdesk.as_said(self, what) if what else "")
    return Reply("Okay.")


@sooner(rf"(?:it|the {LOAD}|a {LOAD}|this (?:one|program|programme)|my {LOAD})(?: usually| always| only)? (?:takes|needs|lasts|runs)(?: for)?(?: about| around)? (?P<span>{when.SPAN})(?: long)?", claude=True)
def _wash_takes(self, voice, span):
    part = _laundry(self)
    minutes = round(when.span(span) / 60)
    if part is None or normalise(self._said).startswith("it ") and not any(r["place"] == "wash" and part.clock() - r["since"] < 900 for r in part.loads()) or not 10 <= minutes <= 480:
        return None
    self._may_change(voice)
    part.takes(minutes)
    return Reply("Okay.")


@sooner(rf"{_I} (?:hung|hanged|took|taken|folded|emptied|put|unloaded|ironed) (?:up |out |away |down )?{HERS}(?: up| out| away| down| to dry| on the (?:line|balcony|rack))*",
        rf"(?:the |my |our )?{LOAD} is (?:hung(?: up)?|hanging|out|on the (?:line|balcony|rack)|drying|put away|folded|done and (?:hung|out))", claude=True)
def _wash_out(self, voice):
    part, t = _laundry(self), normalise(self._said)
    if part is None or not part.loads() or not re.search(r"\b(?:up|out|away|down|dry|drying|on the|folded|emptied|unloaded|hung|hanging|ironed)\b", t):
        return None
    if not re.search(r"\b(?:hung|hanged|folded|unloaded|ironed|emptied|dry|laundry|washing|wash|clothes|load|machine|dryer)\b", t) and not any(part.clock() >= part.ready(r) for r in part.loads()):
        return None         # "I put it away" is about something else while the machine still runs
    self._may_change(voice)
    part.out()
    return Reply("Okay.")


@sooner(rf"what is in (?:the )?(?:{WASHER}|(?:tumble )?dryer)", r"what (?:am i|are we) washing", rf"(?:is )?(?:there )?anything in (?:the )?(?:{WASHER}|(?:tumble )?dryer)", claude=True)
def _whats_washing(self, voice):
    part = _laundry(self)
    return Reply(part.in_words()) if part and part.shelf.rows() else None


@sooner(rf"when (?:is|will) (?:the |my )?{LOAD} (?:be )?(?:done|ready|finished)", rf"how (?:long|much longer) (?:does|will|is) (?:the |my )?{LOAD} (?:still )?(?:take|need|going to take|last|be)(?: still)?",
        rf"is (?:the |my )?(?:{LOAD}|dryer) (?:done|ready|finished)(?: yet)?", claude=True)
def _wash_when(self, voice):
    return Reply(_laundry(self).when()) if _laundry(self) and _laundry(self).loads() else None


@sooner(r"(?:is|are) (?P<what>(?:my|the|our) .+?) (?:clean|washed|dirty|in the (?:wash|laundry|dryer))(?: yet| again| already)?", r"(?:did|have) (?:i|we) wash(?:ed)? (?P<what>(?:my|the|our) .+?)(?: yet| already)?",
        r"when did (?:i|we) (?:last )?wash (?P<what>(?:my|the|our) .+?)(?: last)?", claude=True)
def _is_clean(self, voice, what):
    part = _laundry(self)
    if part is None or re.search(r"\b(?:room|desk|kitchen|floor|house|car|dishes|windows?|bathroom|hands?|hair|flat|apartment)\b", what):
        return None
    said = part.clean(items_in(what)[0][0])
    return Reply(said) if said else None


# -- what goes off -----------------------------------------------------------------------------------------------------------------------------------

NOT_FOOD = re.compile(r"\b(?:passport|cards?|licen[cs]e|contract|warranty|subscription|tickets?|visa|insurance|offer|coupon|voucher|password|domain|membership|permit|certificate|lease|alarm|lights?|"
                      r"timer|bomb|phone|siren|fireworks?|tv|heating|meeting|deal|sale|code|link|session|trial|rent|bill|screen|computer|it|that|this|everything|power|electricity|token|account|key|invite|invitation)\b")
EAT = r"(?:go(?:es|ing)?|will go|expires?|expiring|spoils?|turns?) ?(?:off|bad|out of date)?"


@sooner(rf"(?P<what>(?:the|my|our|this|that|some)? ?.+?) (?:(?:go(?:es)?|will go|is going|are going) (?:off|bad|out of date)|expires?|will expire|(?:is|are) (?:only )?(?:good|best(?: before)?|to be eaten|use by)(?: until| till| by| before)?|(?:has|have) to (?:go|be eaten)|"
        rf"should be eaten|must be eaten|(?:has|have) (?:a |an )?(?:use by|best before|expiry) date(?: of)?) (?:by |until |on |before )?(?P<day>{DAY})", claude=True)
def _goes_off(self, voice, what, day):
    if self.tools.fresh is None or NOT_FOOD.search(re.sub(r"^(?:(?:this|that) )+", "", what)) or re.match(r"(?:what|which|when|who|does|do|is|are|if|i|we|you|he|she|they)\b", what):
        return None
    fresh, name = self.tools.fresh, name_of(atdesk.as_said(self, what))
    found = day_in(day, fresh.today)
    if not name or not found:
        return None
    self._may_change(voice)
    fresh.keep(name, found, strict="use by" in normalise(self._said))
    return Reply("Okay.")


@sooner(r"(?:i|we)(?:'ve| have)?(?: just)? (?:bought|got)(?: us)? (?P<what>.+?)(?: today| just now| from the (?:shop|supermarket|market|butcher|store))?", claude=True)
def _bought_food(self, voice, what):
    """Fresh things get about the time that they usually keep. They also come off the shopping list, as before."""
    fresh, names = self.tools.fresh, [name_of(n) for n in daily._foods(what)]
    if fresh is None or not any(_keeps(n) for n in names) or any(len(n.split()) > 3 for n in names):
        return None
    self._may_change(voice)
    daily._bought(self, voice, what)
    rows = fresh.bought([n for n in names if _keeps(n)])
    return Reply(" ".join(fresh.about(r) for r in rows[:3])) if rows else None


def _keeps(name):
    return any(n in TYPICAL for n in (text.bare(name), text.singular_phrase(name.lower()), text.pluralize(2, text.singular_phrase(name.lower())).removeprefix("2 ")))


@sooner(rf"what (?:is |are |will )?(?:about to |going to )?(?:{EAT})(?: soon| next| first| this week| in the next days| soonest| today| tomorrow)*", r"(?:is|does|will) (?:any(?:thing| food)|something) (?:about to |going to )?(?:go(?:es)?|expires?|expiring|going) ?(?:off|bad)?(?: soon| today| this week)?",
        r"what has to (?:go|be eaten)(?: soon| today| first)?", claude=True)
def _soon(self, voice):
    fresh, t = self.tools.fresh, normalise(self._said)
    if fresh is None or not re.search(r"\b(?:off|bad|expir\w*|spoils?|eaten|out of date|has to go)\b", t):
        return None
    return Reply(fresh.soon(6 if "week" in t else 3))


@sooner(r"what (?:should|must|do|can|shall) (?:i|we) (?:have to )?(?:eat|use(?: up)?|finish)(?: up)? first", r"what (?:should|must) (?:i|we) (?:eat|use) (?:up )?(?:soon|today)", claude=True)
def _first(self, voice):
    return Reply(self.tools.fresh.first()) if self.tools.fresh and self.tools.fresh.rows() else None


@sooner(r"when (?:does|do|will|is|are) (?P<what>.+?) (?:go (?:off|bad)|expire|going (?:off|bad)|spoil)", r"how long (?:is|are|does|do|will) (?P<what>.+?) (?:still )?(?:good|keep|last|stay good)(?: for)?",
        r"(?:is|are) (?P<what>.+?) (?:still )?(?:(?:good|okay|ok|fine|edible|off|bad|expired)(?: to eat)?|safe to eat)", r"can (?:i|we) still (?:eat|drink|use) (?P<what>.+)",
        r"what is the (?:expiry |expiration |use by |best before )?date (?:on|of) (?P<what>.+)", claude=True)
def _food_date(self, voice, what):
    row = self.tools.fresh and self.tools.fresh.find(name_of(what))
    return Reply(self.tools.fresh.about(row)) if row else None


@sooner(r"(?:i|we|[^\W\d]+)(?:'ve| have| has)?(?: just)? (?:ate|eaten|finished|used up|drank|drunk|cooked|binned|threw|thrown|tossed)(?: away| out| up)? (?P<what>.+?)(?: away| out| up| today)?", r"(?P<what>(?:the|my|our) .+?) (?:is|are) (?:all )?(?:empty|finished|gone|eaten|used up)")
def _eaten(self, voice, what):
    fresh = self.tools.fresh
    names = [name_of(n) for n in daily._foods(what)]
    if fresh is None or not any(fresh.find(n) for n in names):
        return None
    self._may_change(voice)
    for n in names:
        fresh.gone(n)
    return Reply("Okay.")


@sooner(r"(?:read|check|look at|scan) (?:the |this )?(?:expiry |expiration |use by |best before )?date(?: (?:on|of) (?P<what>.+))?", r"(?:look at|read|check|scan) (?:this|the) (?:packet|package|pack|carton)",
        r"(?:what|which) (?:is the )?(?:expiry |expiration |use by |best before )?date is (?:on )?(?:this|here)(?: .+)?", r"when does this (?:expire|go off)", claude=True)
def _read_date(self, voice, what=None):
    self._may_change(voice)
    _part(self, "fresh")
    if self.store.ghost:
        return Reply("Ghost mode is on, so I'm not looking.")
    w = self.house.in_front_of() if self._can_look() else None
    frame = w.current() if w else None
    if frame is None:
        return Reply("I need a camera for that. Or take a photo on my page.")
    box = w.guess_object(frame)
    what = None if what and re.fullmatch(r"(?:this|that|it|the (?:packet|package|pack|carton))(?: .*)?", what) else what
    return Reply(read_packet(self, [crop(frame, box, 0.15), frame] if box else [frame], name_of(atdesk.as_said(self, what)) if what else ""))


def date_on(self, pictures):
    """What a packet says, as packet.Found."""
    found = packet.look(reading.reader(), pictures, _part(self, "fresh").today)
    if found is None:
        raise CheddarError("I can't read a date. Hold it closer, or tell me.")
    return found


def read_packet(self, pictures, name=""):
    """Reads the date on this computer and remembers it. Returns what to say."""
    fresh, found = self.tools.fresh, date_on(self, pictures)
    day = f"{found.day.day} {found.day:%B}" + (f" {found.day.year}" if found.day.year != fresh.today.year and (found.day - fresh.today).days > 300 else "")

    def keep(name):
        fresh.keep(name, found.day, strict=found.strict)
        return f"{text.capitalize(name)}, {day}."

    def named(said):
        t = normalise(said)
        if not t or _VERB.match(re.sub(r"^(?:it|that|this) is ", "", t)) or len(t.split()) > 6:
            return None
        return keep(name_of(re.sub(r"^\W*(?:it|that|this)(?:'s| is) ", "", said, flags=re.I)))

    if name and found.sure:
        return keep(name)
    if name:
        return atdesk.ask(self, f"Is it {day}?", lambda: keep(name), "Then tell me the date.").text
    return atdesk.ask(self, f"{day}. What is it?", lambda: "Say its name.", "Okay.", 60, named).text


# -- is it open? -------------------------------------------------------------------------------------------------------------------------------------

_OPENS = r"(?:windows?|doors?|gates?|garage|shutters?|blinds?|balcony|hatch|skylight|drawers?|cupboards?|cabinets?|fridge|freezer|lid)"
OPENING = rf"(?:the |my |our )?(?P<name>(?:[\w']+ ){{0,3}}?{_OPENS})"
_NIGHT = rf"(?:at night|in the evening|every (?:night|evening)|before (?:bed|i go to (?:bed|sleep))|when i (?:go to (?:bed|sleep)|leave|go out|say good night)|when it(?: is going to|'s going to)? rains?|(?:(?:every (?:night|day|evening) )?at (?P<at>{when.CLOCK})))"
_STATE = r"(?P<state>open|closed|shut)"


def _opened(self, name=None):
    part = self.tools.openings
    return part.called(name or "") if part else None


@sooner(rf"(?:(?:let me know|warn me|remind me|check|say|notify me|ask me|alert me) )?{_NIGHT},? (?:if|whether|when|that) {OPENING} (?:is|are) (?:still )?(?:open|not (?:closed|shut))",
        rf"(?:(?:let me know|warn me|remind me|check|say|notify me|alert me) )?(?:if|whether|when) {OPENING} (?:is|are) (?:still )?(?:open|not (?:closed|shut)),? {_NIGHT}", claude=True)
def _watch_opening(self, voice, name, at=None):
    """Asked for by the owner, so for this one picture Claude may look where it is, if it isn't known yet."""
    part = self.tools.openings
    if part is None:
        return None
    self._may_change(voice)
    clock = when.usual(at, "night") if at else None
    place = part.called(name)
    if place:
        part.shelf.change(place["id"], watch=True, **({"clock": clock} if clock else {}))
        return Reply("Okay." if all(part.shown(place["id"])) else _show_me(part, place))
    if not self._can_look():
        return Reply("I need a camera for that.")
    found = _locate(self, name)
    if found is None:
        self.tools.household.kit.show("/tools#openings")
        return Reply(f"Draw a box around the {name} on my page first.")
    place = part.shelf.get(part.add(name, *found, watch=True))
    if clock:
        part.shelf.change(place["id"], clock=clock)
    return Reply(_show_me(part, place))


def _show_me(part, place):
    closed, _ = part.shown(place["id"])
    return f"Okay. Say \"that's {'open' if closed else 'closed'}\" when the {place['name']} is {'open' if closed else 'closed'}, so I know how it looks."


def _locate(self, name):
    """(camera, box), found by Claude in a picture without faces, or None."""
    if not (self.brain and self.brain.available and getattr(self.brain, "send_pictures", True)):
        return None
    for w in sorted(self.house.working, key=lambda w: w is not self.house.in_front_of())[:3]:
        frame = w.current()
        if frame is None or w.dark:
            continue
        try:
            found = self.brain.locate(without_faces(self.house, frame), name)
        except CheddarError:
            return None
        if found["found"] and found["sure"] and found["box"]:
            return w.name, found["box"]
    return None


@sooner(rf"(?:stop (?:watching|checking)|don't (?:watch|check)|(?:don't|do not|stop) (?:tell|telling|warn|warning|remind|reminding) me (?:any ?more )?(?:if|when|about|whether)) {OPENING}(?: (?:is|are) open)?(?: any ?more| at night)*", claude=True)
def _unwatch_opening(self, voice, name):
    place = _opened(self, name)
    if not place or not place["watch"]:
        return None
    self._may_change(voice)
    self.tools.openings.shelf.change(place["id"], watch=False)
    return Reply("Okay.")


@sooner(rf"(?:that|this|it) is (?:how|what) (?:it|that|{OPENING}) looks?(?: like)?(?: when (?:it is |it's )?)? ?{_STATE}", rf"(?:that|this)(?: one)? is (?:it )?{_STATE}", rf"(?:no,? )?(?:it|that) (?:is|was) (?:not {_STATE.replace('state', 'isnt')}|{_STATE})",
        r"(?:no,? )?(?:it|that) (?:isn't|wasn't) (?P<isnt2>open|closed|shut)", rf"(?:no,? )?{OPENING.replace('?P<name>', '?P<name2>')} is {_STATE.replace('state', 'state2')}", claude=True)
def _looks_open(self, voice, name=None, state=None, isnt=None, isnt2=None, name2=None, state2=None):
    """Teaches how it looks, or corrects what I said just now."""
    part, isnt, state = self.tools.openings, isnt or isnt2, state or state2
    if part is None:
        return None
    opened = state == "open" if state else isnt != "open"
    corrected = None
    if not re.match(r"(?:that|this|it) is (?:how|what)", normalise(self._said)):
        place = _opened(self, name2)
        if part.last and place and part.last[1] == place["id"] and part.last[2] is not None:
            self._may_change(voice)
            corrected = part.corrected(opened)
    if corrected:
        return Reply(corrected)
    place = _opened(self, name or name2)
    if place is None or name2 and all(part.shown(place["id"])) or isnt:
        return None
    self._may_change(voice)
    return Reply(part.teach(place, opened))


@sooner(rf"(?:is|are) {OPENING} (?:still |really )?{_STATE}(?: right now)?", rf"(?:did|have) (?:i|we) (?:leave|left) {OPENING} {_STATE}", rf"(?:did|have) (?:i|we) (?P<shut>close|closed|shut) {OPENING}", rf"check (?:if|whether) {OPENING} is {_STATE}", claude=True)
def _is_open(self, voice, name, state=None, shut=None):
    """For a place that I was shown. Any other door is Claude's to look at."""
    place = _opened(self, name)
    if place is None:
        return None
    self._known_voice(voice, "tell what is open")
    if self.store.ghost:
        return Reply("Ghost mode is on, so I'm not looking.")
    return Reply(self.tools.openings.answer(place, "closed" if shut else "open" if state == "open" else "closed"))


@sooner(r"(?:what|which (?:windows?|doors?)) (?:is|are) (?:still )?open", r"is (?:anything|something|any (?:window|door)|a (?:window|door)) (?:still )?open", r"(?:are|is) (?:all )?(?:the )?(?:windows|doors|windows and doors|everything) (?:closed|shut)", claude=True)
def _whats_open(self, voice):
    part = self.tools.openings
    if part is None or not part.rows():
        return None
    self._known_voice(voice, "tell what is open")
    looks = [(p, part.look(p).state) for p in part.rows()]
    opened, unsure = [p for p, s in looks if s == "open"], [p for p, s in looks if s not in ("open", "closed")]
    said = [part.words(opened)] if opened else [] if unsure else ["Nothing."] if normalise(self._said).startswith(("what", "which")) else ["Everything is closed."]
    if unsure:
        said.append(f"I can't tell about {text.join(text.the(p['name']) for p in unsure)}.")
    return Reply(" ".join(said))


def _going_to_bed(self, voice):
    """The rule that somebody has for these words runs too."""
    part = self.tools.openings
    words = part.leaving() if part and not self.store.ghost else None
    if not words:
        return None
    t = normalise(self._said)
    rules = self.routines.phrase(t) if self.routines else None
    reply = self._call(rules, t, voice) if rules else Reply("Good night.")
    reply.text = f"{reply.text} {words}"
    return reply


# Not among the routes: "good night" stays a greeting, which a rule may have more to say to.
FIRST.append((re.compile(r"good ?night(?: cheddar)?|(?:i(?:'m| am)|we(?:'re| are)) going to (?:bed|sleep)"), _going_to_bed))


# -- how tidy it is ----------------------------------------------------------------------------------------------------------------------------------

_HERE = r"(?:it|here|this|this room|my (?:room|desk|place)|the (?:room|desk|place|house|flat)|everything|in here)"


def _room(self, words):
    """The room that is meant, None for the one somebody is in."""
    tidy = _part(self, "tidy")
    words = text.strip_article(words or "")
    return next((r for r in self._rooms() if words and text.same_exact(r, words)), None) or tidy.here()


@sooner(r"(?:this|that|it) is (?:how|what) (?:(?:tidy|clean)(?: it)? looks?(?: like)?|it looks?(?: like)? when (?:it is |it's )?(?:tidy|clean))", r"(?:this|that|it) is tidy", r"it is (?:all )?tidy (?:now|again)", r"(?P<room>(?:the|my) .+?) is (?:tidy|clean) (?:now|again)?",
        r"remember (?:this|how it looks) (?:as )?(?:tidy|when it is tidy)", claude=True)
def _this_is_tidy(self, voice, room=None):
    tidy = self.tools.tidy
    if tidy is None or room and not any(text.same_exact(text.strip_article(room), r) for r in (*self._rooms(), "room", "desk")):
        return None
    self._may_change(voice)
    tidy.keep(_room(self, room))
    return Reply("Okay.")


@sooner(rf"how (?:tidy|messy|untidy|clean) (?:is|are) (?P<room>{_HERE}|(?:the |my )?[\w ]+?)(?: today| right now| now)?", r"how is my room looking", r"(?:rate|score) (?P<room>my room|the room|my desk)", r"what is (?:my|the) tidy score", claude=True)
def _how_tidy(self, voice, room=None):
    if self.tools.tidy is None or room and not re.fullmatch(_HERE, room) and not any(text.same_exact(text.strip_article(room), r) for r in self._rooms()):
        return None
    return Reply(self.tools.tidy.rate(_room(self, room)))


@sooner(r"what is (?:out of place|lying around|in the wrong place|messy)(?: here| in (?P<room>.+))?", r"what (?:should|must|can|do) (?:i|we) (?:have to )?(?:put away|tidy(?: up)?|clean up)(?: first)?(?: in (?P<room>.+))?", claude=True)
def _put_away(self, voice, room=None):
    if self.tools.tidy is None or not self.tools.tidy.rooms():
        return None
    return Reply(self.tools.tidy.put_away(_room(self, room)))


@sooner(r"(?P<way>don't |stop )?(?:tell(?:ing)? me |say )?(?:once a week|every week|weekly|every sunday)(?:,)? how (?:tidy|messy) (?:it|my room|the room) is", r"(?P<way>don't |stop )?(?:tell(?:ing)? me )?how (?:tidy|messy) (?:it|my room|the room) is (?:once a week|every week|weekly|every sunday)")
def _weekly(self, voice, way=None):
    if self.tools.tidy is None:
        return None
    self._may_change(voice)
    self.store.set_state("tidy weekly", not way)
    return Reply("Okay.")


# -- together ------------------------------------------------------------------------------------------------------------------------------------------


def add(a, kit):
    shelf = lambda kind: tools.Shelf(a.store, kind)
    home = a.tools.household = Household(a, kit)
    def weather(place, day):
        trip = None if place else _coming_trip(a, a.tools.packing.clock())
        return there(*(trip or (place, day)), a.store.get_state("city", {}))
    a.tools.packing = Packing(shelf("packing"), a.store, a.house, home.packed, weather, a.brain)
    a.tools.laundry = Laundry(shelf("laundry"), a.store, home.tell)
    a.tools.fresh = EatFirst(shelf("fresh"), a.store, home.tell)
    a.tools.openings = Openings(shelf("opening"), shelf("opening look"), a.store, a.house, home.tell, lambda words: kit.alert(words, "/tools#openings"), kit.note)
    a.tools.openings.pause = lambda: home.stopping.wait(2)
    a.tools.tidy = Tidy(shelf("tidy"), shelf("tidy score"), a.store, a.house, home.tell)
    Watcher.looked = staticmethod(a.tools.packing.looked)
    if a.tools.lookout:
        a.tools.lookout.finished = _machine_stopped(a.tools.laundry)
    return [home]


def _machine_stopped(laundry):
    def finished(name):
        if re.search(rf"\b(?:{WASHER}|dryer|laundry)\b", name.lower()):
            laundry.stopped()
    return finished


def forget(a):
    """The shelves are emptied with everything else. What is left are the things that were worked out from them."""
    if a.tools.packing:
        a.tools.packing._forget_ticks()
        a.tools.openings.known, a.tools.openings.last = {}, None
        a.tools.household.said = {}
    for key in ("packing looks", "eat first said", "tidy said"):
        a.store.drop("DELETE FROM state WHERE key = ?", key)


ROUTES[:0] = EARLY
