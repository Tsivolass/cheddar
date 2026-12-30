"""Living: questions about one's own life (asklife.py), deciding things (deciding.py) and the travel desk (traveldesk.py)."""

import logging
import re
import threading
from datetime import datetime

from . import CheddarError, asklife, atdesk, daily, deciding, paying, text, tools, traveldesk, when
from .commands import GHOST_BLOCKED, ROUTES, Reply, normalise
from .deciding import DANGER, RISKY, WAIT
from .tools import sentences

log = logging.getLogger("cheddar")
EARLY, early = sentences()

EVERY = 20      # seconds between two looks at the trips and at old decisions


def _part(self, name):
    part = getattr(self.tools, name)
    if part is None:
        raise CheddarError("I can't do that in this mode.")
    return part


def _claimed(t, *mine):
    """Does a part that knows better answer this sentence? The more specific one wins. `mine`: those that I may take over from."""
    return any(p.fullmatch(t) for p, f in ROUTES if f.__module__ != __name__ and f.__name__ not in mine)


APPOINTMENTS = r"(?:eye )?(?:dentist|doctor|gp|hairdresser|barber|vet|physio(?:therapist)?|therapist|optician|dermatologist|orthodontist|accountant|lawyer|mechanic|plumber|electrician)"


# -- ask my life ----------------------------------------------------------------------------------------------------------------


@early(r"(?P<q>how (?:often|many times) (?:did|have|do) (?:i|we) .+)", r"(?P<q>how much(?: money)? (?:did|have) (?:i|we) (?:pay|paid|spend|spent) .+)",
       r"(?P<q>what did (?:i|we) (?:do|get up to) (?!wrong\b).+)", r"(?P<q>when was the last time (?:that )?(?:i|we) .+)", r"(?P<q>when did (?:i|we) .+)",
       r"(?P<q>(?:ask|search|look (?:in|through)) my life(?: (?:for|about))?[:,]? .+)")
def _life(self, voice, q):
    explicit = re.match(r"ask|search|look", q)
    if not explicit and _claimed(q, "_history", "_bought", "_week"):
        return None
    thing = re.match(r"(?:when did (?:i|we) (?:last )?|when was the last time (?:i|we) )(?:use|used|see|saw|touch|touched|move|moved|have|had) (?P<name>.+)", q)
    if thing and self.store.find_object(text.strip_article(thing["name"]))[1] == text.STRONG:
        return None         # a thing that the camera knows: it has its own history
    bought = re.match(r"(?:when did (?:i|we) (?:buy|get|order|purchase)|how much did (?:i|we) pay for) (?:my |the |our |this |that )?(?P<name>.+)", q)
    if bought and self.papers and not asklife.take_period(q, datetime.now())[1] and self.papers.find(bought["name"], ("receipt", "warranty")):
        return None         # there is a paper for it, which answers that itself
    stranger = voice is not None and not voice.tier and bool(self.store.people())
    found = asklife.answer(self, q, ask=not stranger)       # a stranger's question costs nothing either
    if found is None:
        kind = asklife.understand(q)[0]
        no_key = not (self.brain and self.brain.available)
        history = re.match(r"when did (?:i|we) last (?:use|see|touch|move|have) ", q)
        place = re.fullmatch(r"when did (?:i|we) last (?:see|have) (?:a |an |my |the |our )?(?P<who>" + APPOINTMENTS + ")", q)
        if place:           # no camera sees that
            return f"I can't find the {place['who']} in your calendar."
        if history or kind == "did" or not (explicit or no_key):
            return None
        found = asklife.Answer(asklife.NOT_FOUND, [], False)
    self._known_voice(voice, "read that out")
    return Reply(found.say, found.lines[0].picture or None if found.lines and found.found else None, private=True)


# -- decide with me -------------------------------------------------------------------------------------------------------------


def _voice(self):
    return getattr(self._talking, "voice", None)


def _spoken_to(self, said):
    return normalise(self._in_english(said) or said)


def _put(self, said, wanted):
    """Say the next step, and listen for what comes back without my name."""
    d = self.tools.deciding
    if not wanted and not d.fresh():
        return Reply(said, private=True)

    def raw(heard):
        t = _spoken_to(self, heard)
        if wanted:
            if re.fullmatch(r"(?:never ?mind|stop|cancel|forget it|no thanks|leave it)(?: (?:it|that|deciding|the decision))?", t):
                d.stop()
                return self.in_my_language("Okay.")
            if self.route_of(t) not in (None, "_fact", "_recall", "_hello", "_awake", "_next_step"):
                return None     # something else: the question stays
            reply = _put(self, *d.answer(heard if t == normalise(heard) else t))
        else:
            reply = _about(self, _voice(self), t)
        if reply is None:
            return None
        reply = reply if isinstance(reply, Reply) else Reply(reply)
        reply.text = self.in_my_language(reply.text)
        return reply
    atdesk.ask(self, said, lambda: "Okay.", seconds=WAIT, raw=raw)
    return Reply(said, private=True)


_SPAN = rf"(?:{when.N}) (?:day|week|month|year)s?"
KEEP = r"(?:keep|save|remember|note|write down) (?:that|this|the|my) decision(?: with (?:its|the) reason)?"
REMIND = (rf"(?:(?:remind|ask) me (?:in|after) (?P<span>{_SPAN}) how (?:it|that|the decision) (?:went|goes|turned out|worked out)"
          rf"|(?:remind|ask) me how (?:it|that|the decision) (?:went|goes|turned out|worked out) (?:in|after) (?P<span2>{_SPAN})"
          rf"|(?:in|after) (?P<span3>{_SPAN}),? (?:remind|ask) me how (?:it|that) (?:went|goes))")
WHY = r"why(?: that(?: one)?)?"
WHAT_IF = r"(?:and |but )?what if (?P<more>.+)"


def _about(self, voice, t):
    """What may be said right after a recommendation. None if it is none of that."""
    for pattern, function in ((KEEP, _keep), (REMIND, _remind), (WHY, _why), (WHAT_IF, _what_if)):
        if found := re.fullmatch(pattern, t):
            return function(self, voice, **found.groupdict())
    return None


@early(r"(?:help me (?:to )?(?:decide|choose)|decide with me|help me make (?:a decision|up my mind)|i (?:can't|cannot) (?:decide|make up my mind))(?:[:,]? (?P<choice>.+))?", claude=True)
def _decide(self, voice, choice=None):
    d = _part(self, "deciding")
    if d.knows:
        self._known_voice(voice, "use what I know about you")
    return _put(self, *d.begin(atdesk.as_said(self, choice or "")))


@early(r"should (?:i|we) (?P<choice>.+ or .+)", rf"should (?:i|we) (?P<choice>.*(?:{DANGER.pattern}).*)")
def _should(self, voice, choice):
    t = f"should i {choice}"
    if DANGER.search(t) or any(p.search(t) for _, p in RISKY):
        return _put(self, *_part(self, "deciding").begin(t))
    options = deciding.options_in(choice)
    if not options or options[-1] in ("on", "off") or _claimed(t, "_dose") or re.search(r"\b(?:pills?|medicine|vitamins?|dose)\b", choice):
        return None
    return _decide(self, voice, choice)


@early(KEEP, claude=True)
def _keep(self, voice):
    self._may_change(voice)
    _part(self, "deciding").keep()
    return Reply("Kept.", private=True)


@early(REMIND)
def _remind(self, voice, span=None, span2=None, span3=None):
    self._may_change(voice)
    day = paying.coming_day(f"in {span or span2 or span3}", datetime.now().date())
    _part(self, "deciding").keep(datetime(day.year, day.month, day.day, 18).timestamp())
    return Reply(f"Okay, I'll ask you on {day.day} {day:%B}.", private=True)


@early(WHY)
def _why(self, voice):
    return self.tools.deciding.why() if self.tools.deciding else None


@early(WHAT_IF)
def _what_if(self, voice, more):
    return self.tools.deciding.what_if(more) if self.tools.deciding else None


@early(r"what (?:did|have) i decided?(?: (?:about|on) (?P<about>.+))?", r"(?:show|list|read)(?: me)? (?:my|the) decisions", claude=True)
def _decided(self, voice, about=None):
    d = _part(self, "deciding")
    self._known_voice(voice, "tell what you decided")
    wanted = set(text.tokens(about or ""))
    rows = [r for r in d.shelf.rows() if not wanted or wanted & set(text.tokens(f"{r['choice']} {r['pick']}"))]
    if not rows:
        return "I have no decision like that." if about else "I haven't kept any decisions."
    lines = [f"{text.capitalize(r['pick'] or r['choice'])}" + (f", because {r['because']}" if r["because"] else "") + (f". It went like this: {r['outcome']}" if r["outcome"] else "")
             for r in rows[:6]]
    return Reply(".\n".join(lines).rstrip(".") + ".", private=True)


@early(r"(?:stop|cancel) (?:deciding|the decision)")
def _stop_deciding(self, voice):
    _part(self, "deciding").stop()
    return "Okay."


# -- the travel desk --------------------------------------------------------------------------------------------------------------


_DAY = rf"(?:today|tomorrow|(?:on |next |this )?(?:{'|'.join(when.DAYS)})|(?:on )?{daily.DATE})"
_MOVE = r"(?P<kind>flight|train|ferry|boat|bus)"
_NOT_PLACE = re.compile(r"(?:the |a |an |my )?(?:bed|sleep|work|school|shop|shops|supermarket|office|gym|lunch|dinner|good|now)\b|(?:the|a|an|my) ")


def _desk(self):
    return _part(self, "travel")


def _place(self, words):
    return text.capitalize(atdesk.as_said(self, words))


@early(rf"(?:i(?:'m| am)|we(?:'re| are)) (?:leaving for|off to|travell?ing to|flying to|going on a trip to) (?P<place>.+?) (?P<day>{_DAY})",
       r"(?:i(?:'m| am)|we(?:'re| are)) (?:travell?ing to|going on a trip to) (?P<place>[^,]+)", r"(?:start|make|new) (?:me )?(?:a )?trip to (?P<place>.+)", claude=True)
def _going(self, voice, place, day=None):
    if _NOT_PLACE.match(place):
        return None
    self._may_change(voice)
    d = _desk(self)
    when_ = paying.coming_day(day, d.today()) if day else None
    name = _place(self, place)
    d.begin(name, when_)
    return f"Okay, {name}{' ' + traveldesk.spoken_day(when_, d.today()) if when_ else ''}."


@early(r"(?:show(?: me)?|open|read me|what is (?:in|on)|what is|how is) (?:my|our|the) trip(?: (?:to|for) (?P<place>.+))?", r"(?:my|our) trip (?:to|for) (?P<place>.+)",
       r"(?:show(?: me)?|open)? ?(?:my|our) trips?", claude=True)
def _trip(self, voice, place=None):
    d = _desk(self)
    self._known_voice(voice, "tell about your trips")
    trip = d.current(place or "")
    if not trip:
        return f"I have no trip to {_place(self, place)}." if place else "I have no trip coming up."
    self.show("tools#trips")
    first = d.span(trip)[0]
    move = next((b for b in trip["bookings"] if b["kind"] in traveldesk.MOVES), None)
    say = f"Your trip to {trip['place']}" + (f" is {traveldesk.spoken_day(first, d.today())}" if first else " has no dates yet")
    say += f", and the {move['kind']} leaves at {traveldesk.clock_of(move)}." if move and traveldesk.clock_of(move) else "."
    rows = [f"{day.day} {day:%B}: " + ", ".join(f"{time} {what}".strip() for time, what, _ in items) + "." for day, items in d.days(trip)]
    return Reply("\n".join([say, *rows]), private=True)


@early(rf"(?:what time|when) (?:is|does) (?:my|the|our) {_MOVE}(?: (?:(?P<back>back|home)|to (?P<place>.+?)))?(?: (?:leave|go))?")
def _what_time(self, voice, kind, place=None, back=None):
    d = _desk(self)
    kind = "ferry" if kind == "boat" else kind
    trip, b = d.find((kind,), place or "")
    if b and back:      # the last one of the trip, not the next
        moves = [x for x in trip["bookings"] if x["kind"] == kind]
        if len(moves) < 2:
            self._known_voice(voice, "tell about your trips")
            return f"I don't have your {kind} back."
        b = moves[-1]
    if not b:
        return None         # the calendar may know
    self._known_voice(voice, "tell about your trips")
    day = traveldesk.spoken_day(traveldesk.day_of(b), d.today())
    at = f"At {traveldesk.clock_of(b)} {day}" if traveldesk.clock_of(b) else text.capitalize(day)
    return Reply(f"{at}{', from ' + b['from'] if b['from'] else ''}.", private=True)


@early(r"(?:what is|where is|give me|read me) (?:the |my )?(?:address (?:of|for) (?:the|my|our) hotel|hotel(?:'s)? address)", r"where is (?:my|our) hotel")
def _hotel(self, voice):
    trip, b = _desk(self).find(("hotel",))
    if not b:
        return None
    self._known_voice(voice, "tell about your trips")
    where = ", ".join(x for x in (b["name"], b["address"]) if x)
    return Reply(f"{where}." if where else "I don't have its address.", private=True)


@early(r"(?:what is|read me|show me|tell me) (?:my|the) (?:booking|reservation|confirmation) (?:code|number|reference)(?: for (?:the|my) (?P<kind>flight|train|ferry|bus|hotel))?",
       r"what (?P<seat>seat) (?:am i in|do i have)", r"what is my (?P<seat>seat)(?: number)?")
def _code(self, voice, kind=None, seat=None):
    d, key = _desk(self), "seat" if seat else "code"
    for trip in d.rows():
        for b in trip["bookings"]:
            if b[key] and (not kind or b["kind"] == kind) and (traveldesk.day_of(b, "end") or traveldesk.day_of(b)) >= d.today():
                self._known_voice(voice, "read out your bookings")
                return Reply(f"{b[key]}, for {d.short(b)}.", private=True)
    return None


@early(r"(?:when|what time) (?:do|should) (?:i|we) (?:have to |need to |got to )?(?:leave|set off|head out)(?: for (?:the |my )?(?:airport|station|port|flight|train|ferry|boat|bus|trip))?")
def _leave(self, voice):
    d = _desk(self)
    trip, b = d.find(ahead=14 * 86400)
    if not b:
        return None
    soon = self.agenda.between(d.clock(), d.clock() + 86400) if self.agenda else ()
    if traveldesk.moment(b) - d.clock() > 86400 and any(e["place"] and not e["all_day"] for e in soon):
        return None         # an appointment comes first: the calendar answers
    self._known_voice(voice, "tell about your trips")
    return Reply(d.when_to_leave(trip, b), private=True)


@early(r"(?:is everything|are we|am i) (?:all )?(?:ready|set) for (?:my|the|our) trip(?: to (?P<place>.+))?", r"what (?:is|am i) (?:still )?missing (?:for|from) (?:my|the|our) trip(?: to (?P<place>.+))?", claude=True)
def _ready(self, voice, place=None):
    d = _desk(self)
    self._known_voice(voice, "tell about your trips")
    trip = d.current(place or "")
    return Reply(d.ready(trip), private=True) if trip else "I have no trip like that."


@early(rf"(?:it takes|it is) (?:me |us )?(?:about )?(?P<span>{when.SPAN}) (?:to (?:get to |reach )?)(?:the )?(?P<place>(?:[\w' -]+ )?(?:airport|station|port|harbou?r|terminal))", claude=True)
def _travel_time(self, voice, span, place):
    self._may_change(voice)
    _desk(self).set_travel(re.sub(r"harbou?r$", "port", re.sub(r"^train station$", "station", place)), round(when.span(span) / 60))
    return "Okay."


@early(rf"(?:give me|leave me|allow) (?P<span>{when.SPAN}) (?:before|for) (?:my |a |the )?(?P<kind>flight|train|ferry|ferries|bus)(?:e?s)?", claude=True)
def _buffer(self, voice, span, kind):
    self._may_change(voice)
    _desk(self).set_buffer("ferry" if kind == "ferries" else kind, round(when.span(span) / 60))
    return "Okay."


@early(rf"(?:my|our|the) {_MOVE}(?: to (?P<place>.+?))? (?:is|leaves|goes)(?: at)? (?P<clock>{when.CLOCK}) (?P<day>{_DAY})",
       rf"(?:my|our|the) {_MOVE}(?: to (?P<place>.+?))? (?:is|leaves|goes) (?P<day>{_DAY}) at (?P<clock>{when.CLOCK})", claude=True)
def _typed(self, voice, kind, clock, day, place=None):
    d = _desk(self)
    date_, time_ = paying.coming_day(day, d.today()), when.usual(clock)
    if not date_ or not time_:
        return None
    self._may_change(voice)
    _, booking = d.add({"kind": "ferry" if kind == "boat" else kind, "to": _place(self, place) if place else "", "start": f"{date_.isoformat()}T{time_}"})
    return f"Okay, {d.short(booking)}."


@early(r"(?:my |the |our )?(?:hotel(?:'s)? address|address of (?:the|my|our) hotel) is (?P<address>.+)", claude=True)
def _address(self, voice, address):
    d = _desk(self)
    trip = d.current()
    if not trip or not d.span(trip)[0]:
        return "Tell me about the trip first: I'm leaving for Athens on Friday."
    self._may_change(voice)
    old = next((b for b in trip["bookings"] if b["kind"] == "hotel"), None)
    d.add({**(old or {"kind": "hotel", "start": d.span(trip)[0].isoformat()}), "address": atdesk.as_said(self, address)})
    return "Noted."


@early(r"(?:add|put|keep|save) (?:this|that|the|my) (?:ticket|booking|reservation|boarding pass) (?:to|in|on|into|for) (?:my |the |our )?trip(?: to .+)?",
       r"(?:add|put|keep|save) (?:this|that|my) boarding pass", claude=True)
def _ticket(self, voice):
    d = _desk(self)
    self._may_change(voice)
    if self.store.ghost:
        return GHOST_BLOCKED
    from .athome import held_up
    frames = held_up(self)
    return d.keep_ticket(frames) if frames else "I have no camera for that. Add a photo of it on my Tools page."


@early(r"(?:remind me|tell me)(?: when)? to check in(?: online)?(?: (?:for|to) (?:my|the|our) flight(?: to .+)?)?")
def _checkin(self, voice):
    d = _desk(self)
    trip, b = d.find(("flight",))
    if not b:
        return None
    self._may_change(voice)
    d.shelf.change(trip["id"], checkin=True)
    return "Okay, I'll tell you a day before the flight."


@early(r"(?:cancel|delete|forget|remove) (?:my|the|our) trip(?: to (?P<place>.+))?", claude=True)
def _cancel(self, voice, place=None):
    d = _desk(self)
    self._may_change(voice)
    trip = d.current(place or "")
    if not trip:
        return "I have no trip like that."
    return atdesk.ask(self, f"Delete the trip to {trip['place']}?", lambda: (d.remove(trip["id"]), "Deleted.")[1])


# -- keeping an eye on the clock --------------------------------------------------------------------------------------------------


class Living:
    def __init__(self, a, kit):
        self.a, self.kit = a, kit
        self.stopping, self.thread = threading.Event(), None

    def offer(self, question, raw):
        return tools.offer(self.a, self.kit, question, lambda: "Okay.", seconds=WAIT, raw=raw)

    def tick(self):
        self.a.tools.travel.tick()
        self.a.tools.deciding.tick(self.offer)

    def start(self):
        self.thread = threading.Thread(target=self._run, name="living", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        while not self.stopping.wait(EVERY):
            try:
                self.tick()
            except Exception:
                log.exception("trips or decisions had a problem")


def add(a, kit):
    a.tools.deciding = deciding.Deciding(tools.Shelf(a.store, "decision"), a)
    # A leave-now is the point of it, so it is said at night and during a game too.
    a.tools.travel = traveldesk.TravelDesk(tools.Shelf(a.store, "trip"), a, kit.announce, lambda words: kit.alert(words, "/tools#trips"), kit.quiet)
    return [Living(a, kit)]


def forget(a):
    """The shelves are emptied with everything else."""
    if a.tools.deciding:
        a.tools.deciding.stop()
    for key in ("travel to", "travel guess"):
        a.store.drop("DELETE FROM state WHERE key = ?", key)


ROUTES[:0] = EARLY
