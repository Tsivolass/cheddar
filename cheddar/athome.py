"""What you can say to Cheddar about your things and yourself: papers, lending, looking back, the best guess, exercise and how you sit."""

import re
import time
from datetime import date

from . import body, rewind, text, when
from .atdesk import ALLOWED, as_said, turned_off
from .commands import NO_CAMERA, ROUTES, Reply, your
from .store import in_view
from .text import STRONG

EARLY = []
PAPER = r"(?P<kind>receipt|warranty|guarantee|letter|bill|invoice|paper|document|ticket|contract)"


def early(*patterns, claude=False):
    def register(function):
        EARLY.extend((re.compile(p), function) for p in patterns)
        if claude:
            ALLOWED.add(function.__name__)
        return function
    return register


# -- paper memory ----------------------------------------------------------------------------------------------------------------


@early(rf"(?:remember|save|keep|file|scan|store|note)(?: down)? (?:this|that|the|my) {PAPER}(?: (?:for|of|from|about) (?:my |the |a |an )?(?P<about>.+))?",
       rf"(?:this|here) is (?:the|my|a|an) {PAPER}(?: (?:for|of|from|about) (?:my |the |a |an )?(?P<about>.+))?")
def _keep_paper(self, voice, kind, about=None):
    if self.papers is None:
        return None
    self._may_change(voice)
    if self.store.ghost:
        from .commands import GHOST_BLOCKED
        return GHOST_BLOCKED
    frames = held_up(self)
    if not frames:
        return "I have no camera for that. Take a photo with your phone on my Records page."
    kind = {"guarantee": "warranty", "invoice": "bill"}.get(kind, kind)
    return self.papers.keep(frames, as_said(self, about) if about else "", kind)


def held_up(self):
    """The two sharpest pictures of what somebody holds up to the camera, or []."""
    from .scan import sharpness
    frames = []
    for _ in range(3):      # the hand moves, so one of them is sharp
        frame = self._best_view()
        if frame is not None:
            frames.append(frame)
        time.sleep(0.35)
    return sorted(frames, key=sharpness, reverse=True)[:2]


@early(r"(?:is|are) (?:my |the |our )?(?P<name>.+?) (?:still )?(?:under|in|covered by|within) (?:the )?(?:warranty|guarantee)(?: still)?", r"(?:do i|do we) (?:still )?have (?:a )?(?:warranty|guarantee) (?:for|on) (?:my |the |our )?(?P<name>.+)",
       r"(?:when does|how long (?:does|is)|until when (?:does|is)) (?:the )?(?:warranty|guarantee) (?:of|for|on) (?:my |the |our )?(?P<name>.+?)(?: (?:end|run out|last|valid|expire))?", claude=True)
def _warranty(self, voice, name):
    if self.papers is None:
        return None
    said, row = self.papers.warranty(name)
    return Reply(said, row["picture"]) if said else f"I have no paper about {your(name)}. Hold up the receipt and say: remember this receipt."


@early(r"when did (?:i|we) (?:buy|get|order|purchase) (?:my |the |our |this |that )?(?P<name>.+)", r"how (?:much|expensive) (?:did (?:i|we) pay for|was|were|did(?! (?:i|we)\b)) (?:my |the |our |this |that )?(?P<cost>.+?)(?: cost)?",
       r"what did (?:i|we) pay for (?:my |the |our )?(?P<cost>.+)", r"where did (?:i|we) (?:buy|get) (?:my |the |our )?(?P<shop>.+)", claude=True)
def _bought(self, voice, name=None, cost=None, shop=None):
    from .papers import spoken
    row = next(iter(self.papers.find(name or cost or shop, ("receipt", "warranty")) if self.papers else []), None)
    if not row:
        return None
    if cost and row["price"]:
        return Reply(f"{row['price'].rstrip('.')}.", row["picture"])
    if name and row["day"]:
        return Reply(f"On {spoken(row['day'])}.", row["picture"])
    return Reply(f"I have the {text.strip_article(row['title'])}, but I can't read that on it.", row["picture"])


@early(rf"(?:find|show me|show|where is|get|read|open|do (?:i|we) have) (?:my |the |our |a |an |that )?{PAPER}(?: (?:for|of|from|about|on) (?:my |the |our )?(?P<about>.+))?",
       rf"what (?:does|did) (?:my |the |our |that )?{PAPER} (?:from|about|of|for) (?:my |the |our )?(?P<about>.+?) say", claude=True)
def _find_paper(self, voice, kind, about=None):
    if self.papers is None:
        return None
    self._known_voice(voice, "read out papers")
    rows = self.papers.find(about, (kind,)) if about else self.store.rows("SELECT * FROM papers WHERE kind = ? OR ? IN ('paper', 'document') ORDER BY at DESC", kind, kind)
    if not rows:
        return None if re.match(r"where|do", self._said, re.I) else f"I have no {kind}{' like that' if about else ''}."
    from .papers import spoken
    row = rows[0]
    facts = [f"from {spoken(row['day'])}"] if row["day"] else []
    facts += [f"{row['price']}"] if row["price"] else []
    facts += [f"good until {spoken(row['until'])}"] if row["until"] else [f"due {spoken(row['deadline'])}"] if row["deadline"] else []
    return Reply(f"{text.capitalize(text.strip_article(row['title']))}{', ' + ', '.join(facts) if facts else ''}.", row["picture"])


@early(r"(?:what|which)(?: (?:papers|bills|deadlines|letters))? (?:is|are|do i have) (?:due|coming up|to pay)(?: soon| next)?", r"(?:do i have|are there|what are)(?: any| my| the)? (?:deadlines|bills to pay|bills)(?: soon| coming up)?", claude=True)
def _due(self, voice):
    if self.papers is None:
        return None
    self._known_voice(voice, "read out papers")
    from .papers import spoken
    rows = self.store.rows("SELECT * FROM papers WHERE deadline >= ? ORDER BY deadline LIMIT 4", date.today().isoformat())
    return "Nothing is due." if not rows else text.capitalize("; ".join(f"{text.strip_article(r['title'])} by {spoken(r['deadline'])}" for r in rows)) + "."


# -- lending -----------------------------------------------------------------------------------------------------------------------------


_WHO = r"(?P<who>[^\W\d][\w'-]*(?: [^\W\d][\w'-]*)?)"


@early(rf"(?:i|we)(?:'ve| have)? (?:lent|gave|loaned|borrowed out) {_WHO} (?:my|the|our) (?P<thing>.+?)(?: to borrow)?", rf"(?:i|we)(?:'ve| have)? (?:lent|loaned) (?:my|the|our) (?P<thing>.+?) to {_WHO}",
       rf"{_WHO} (?:has )?(?:borrowed|took|is borrowing|has) my (?P<thing>.+)", claude=True)
def _lent(self, voice, who, thing):
    if self.lending is None or who in ("who", "someone", "somebody", "anyone", "anybody", "he", "she", "they", "it", "nobody") or re.search(r"\b(?:back|birthday|number|address|name|permission|photo|picture|word|love|best|opinion|attention|heart|time)\b", thing):
        return None
    if re.fullmatch(r"(?:[\w'-]+ )+(?:has|took) my .+", self._said.rstrip("."), re.I) and not self._friendly(who):
        return None     # "my dog has my shoe" isn't a loan
    self._may_change(voice)
    return self.lending.lent(thing, as_said(self, who))


@early(rf"(?:i|we)(?:'ve| have)? (?:borrowed|have|got|took) {_WHO}'s (?P<thing>.+)", rf"(?:i|we)(?:'ve| have)? borrowed (?:a |an |the |some )?(?P<thing>.+?) (?:from|off) {_WHO}", rf"{_WHO} lent me (?:their|his|her|a|an|the|some) (?P<thing>.+)", claude=True)
def _borrowed(self, voice, who, thing):
    if self.lending is None or re.match(r"i (?:have|got|took)\b", self._said, re.I) and not self._friendly(who):
        return None
    self._may_change(voice)
    return self.lending.lent(thing, as_said(self, who), mine=False)


@early(rf"{_WHO} (?:gave|brought|returned|has returned|has given|has brought)(?: me)?(?: back)? (?:my|the) (?P<thing>.+?)(?: back)?", rf"i(?:'ve| have)? (?:gave|given|brought|returned|got|have)(?: back)? (?:{_WHO} )?(?:my|the|his|her|their|{_WHO.replace('who', 'who2')}'s) (?P<thing>.+?)(?: back)?(?: (?:to|from) {_WHO.replace('who', 'who3')})?")
def _returned(self, voice, thing, who=None, who2=None, who3=None):
    if self.lending is None or not re.search(r"\b(?:back|returned)\b", self._said, re.I):
        return None
    said = self.lending.back(thing, who or who2 or who3) or self.lending.back(thing)
    if said:
        self._may_change(voice)
    return said


@early(r"(?:what|who)(?: things| stuff)? (?:have i|did i) (?:lent|lend|loaned?|borrowed|borrow)(?: (?:out|to anyone|from anyone))?", rf"what (?:does|do) {_WHO} (?:have|still have) (?:of mine|from me)", rf"what do i (?:have|still have) (?:of|from) {_WHO}(?:'s)?",
       r"who (?:has|borrowed|took) my (?P<thing>.+)", claude=True)
def _whats_lent(self, voice, who=None, thing=None):
    if self.lending is None:
        return None
    self._known_voice(voice, "tell who has what")
    if thing:
        return self.lending.with_whom(thing)
    if not who:
        only = True if re.search(r"\blen[dt]|loan", self._said, re.I) else False
        return self.lending.in_words(mine=only) or ("Nobody has anything of yours." if only else "You haven't borrowed anything.")
    who = self.lending._person(who)
    mine = bool(re.search(r"of mine|from me", self._said, re.I))
    return self.lending.in_words(who, mine) or (f"{who} has nothing of yours." if mine else f"You have nothing of {who}'s.")


@early(rf"(?:i(?:'m| am)|we(?:'re| are)) (?:going|heading|driving|on my way|off|visiting)(?: over)?(?: to)? (?:see |visit |meet )?{_WHO}(?:'s)?(?: (?:place|house|now|today|tonight|tomorrow))*")
def _visiting(self, voice, who):
    if self.lending is None or not self._friendly(re.sub(r"'s$", "", who)):
        return None
    return self.lending.before_visit(self.lending._person(re.sub(r"'s$", "", who))) or "Have fun."


# -- looking back ------------------------------------------------------------------------------------------------------------------------------


_WATCH = r"(?:show me|let me see|play(?: back)?|rewind to|go back to|can i see)"


@early(rf"{_WATCH} (?:the (?:moment|time) )?(?:when|where|how) (?P<name>(?:my|the|our) .+?|[^\W\d]+'s .+?) (?:left|disappeared|went missing|was (?:taken|moved|gone)|moved|got moved|vanished|got taken|went)(?: (?:the|my|off the|from the) .+)?",
       rf"{_WATCH} (?:who|when (?:someone|somebody)) (?:took|moved|touched) (?P<name>.+)")
def _watch_leave(self, voice, name):
    if self.rewind is None:
        return None
    self._known_voice(voice, "show what happened")
    row, strength = self.store.find_object(self._proper(text.strip_article(name)))
    if strength != STRONG:
        return f"I haven't seen {your(text.strip_article(name))}."
    event = next((e for e in self.store.events(20, row["id"], row["name"]) if e["kind"] in ("gone", "moved")), None)
    if not self.rewind.on:
        return turned_off(self, "rewind", "what the cameras saw", REWIND_ON)
    if event is None:
        return f"I haven't seen {your(row['name'])} go anywhere."
    camera, at = self.rewind.moment(event)
    if time.time() - at > rewind.HOURS * 3600 or not self.rewind.times(rewind.folder_of(camera), at - 60, at + 60):
        return f"That was {text.humanize(at)}, and I have no pictures of it."
    self.show(f"rewind#{rewind.folder_of(camera)}-{int((at - 8) * 1000)}")
    near = f" {text.capitalize(event['who'])} was next to {'them' if text.is_plural(row['name']) else 'it'}." if event["who"] and event["who"] != "someone" else ""
    return f"{text.capitalize(text.humanize(at))}. It's on the screen.{near}"


REWIND_ON = "Okay. I keep the last 24 hours, on this computer only, and hide the faces of people I don't know."


@early(rf"(?:rewind|go back|{_WATCH}(?: what happened| the \w+)?)(?: (?:to|at|from|around))* (?P<at>.+?)(?: in the (?P<room>[\w ]+))?", r"what happened (?:in the (?P<room>[\w ]+) )?(?:at|around) (?P<at>.+)")
def _rewind_to(self, voice, at, room=None):
    moment = when.past_moment(at) if self.rewind is not None else None
    if moment is None:
        return None
    self._known_voice(voice, "show what happened")
    if not self.rewind.on:
        return turned_off(self, "rewind", "what the cameras saw", REWIND_ON)
    seconds = moment.timestamp()
    cameras = [w for w in self.house.watchers if not room or w.room == room] or self.house.watchers
    folder = next((f for w in cameras if self.rewind.times(f := rewind.folder_of(w.name), seconds - 300, seconds + 300)), None)
    if not folder:
        return "I have no pictures from then."
    self.show(f"rewind#{folder}-{int(seconds * 1000)}")
    return "It's on the screen."


@early(r"(?:turn |switch )?(?P<state>on|off) (?:the )?rewind", r"(?:turn |switch )?(?:the )?rewind (?P<state>on|off)", r"(?P<state>delete|erase|forget) (?:the )?(?:rewind|last (?:day|24 hours)|recordings?)")
def _rewind_switch(self, voice, state):
    if self.rewind is None:
        return NO_CAMERA
    self._need_owner(voice, "change that")
    if state in ("on", "off"):
        self.rewind.switch(state == "on")
        return REWIND_ON if state == "on" else "Rewind is off, and what I had is deleted."
    self.rewind.erase()
    return "Deleted."


# -- the best guess ---------------------------------------------------------------------------------------------------------------------------------


def usually(self, row):
    """" It usually turns up on the desk or by the bed.", or "" if that can't be told."""
    places = [(place, room) for place, room, share in rewind.usual(self.store.events(400, row["id"], row["name"]), but=row["place"]) if share >= 0.2]
    if not places:
        return ""
    several = self._several_rooms
    return f" {'They' if text.is_plural(row['name']) else 'It'} usually turn{'' if text.is_plural(row['name']) else 's'} up {' or '.join(place + (f' in the {room}' if several and room else '') for place, room in places[:2])}."


@early(r"where (?:could|might|would|can|may) (?P<name>(?:my|the|our) .+?|[^\W\d]+'s .+?) (?:be|have gone|have got to|usually be)", r"(?:take a |make a |your best )?guess where (?P<name>.+?) (?:is|are|might be|could be)",
       r"where (?:do i|does|do) (?:usually |normally )?(?:leave|put|keep|find)? ?(?P<name>(?:my|the|our) .+?)(?: usually| normally)?(?: turn up| end up| go)?", claude=True)
def _guess(self, voice, name):
    row, strength = self.store.find_object(self._proper(text.strip_article(name)))
    if strength != STRONG:
        return self._where(voice, name)         # maybe it's in a drawer, or a friend has it
    if in_view(row):
        return Reply(self._seen_sentence(row), row["snapshot"])
    lent = self.lending and self.lending.with_whom(row["name"])
    if lent:
        return lent
    places = rewind.usual(self.store.events(400, row["id"], row["name"]))
    if not places:
        return self._seen_sentence(row)
    said = ", then ".join(place + (f" in the {room}" if self._several_rooms and room else "") for place, room, _ in places)
    return f"Most likely {said}."


@early(r"(?:scan|film|go through|catalogue|inventory) (?:my |the |this |our )?(?P<place>.+?)", r"i want to (?:scan|film) (?:my |the |this |our )?(?P<place>.+)")
def _scan(self, voice, place):
    if not re.search(r"\b(?:drawers?|shel(?:f|ves)|cupboard|closet|wardrobe|box|cabinet|bookcase|toolbox|desk|bag|room|chest|rack|crate|garage|storage)\b", place):
        return None
    return f"Open my Records page on your phone, choose Scan a place, and film the {place} slowly."


# -- exercise, and how you sit -------------------------------------------------------------------------------------------------------------------------------


_EXERCISE = r"(?P<name>[a-z -]+?)"


@early(rf"(?:count|start|let's do|do|track|coach)(?: me)?(?: (?:my|some|a few|with|doing))? {_EXERCISE}(?: (?:with|for) me)?", rf"i(?:'m| am) (?:going to do|doing|about to do)(?: some)? {_EXERCISE}")
def _count(self, voice, name):
    if self.coach is None or re.search(r"\b(?:update|upgrade|version)s?\b", name):
        return None
    exercise = body.exercise(name)
    return exercise and self.coach.workout.begin(exercise)


@early(r"(?:next|another|new|start(?: the)? next) set", r"(?:let's )?go again", r"again")
def _next_set(self, voice):
    workout = self.coach and self.coach.workout
    if workout and (workout.sets or workout.active):
        return workout.begin(workout.name)
    return "Which exercise? Say, for example: count my squats." if workout and re.search(r"\bset\b", self._said, re.I) else None


@early(r"(?:i(?:'m| am) |that is |we(?:'re| are) )?(?:done|finished)(?: with (?:the|my) (?:workout|exercise|set|training))?", r"(?:stop|end|finish)(?: (?:counting|the workout|my workout|the set|training|exercising))?")
def _workout_over(self, voice):
    workout = self.coach and self.coach.workout
    if not workout or not (workout.active or workout.sets):
        return None
    if workout.active and re.search(r"\bset\b", self._said, re.I):
        return workout.finish()
    return workout.stop()


@early(rf"how (?:am i doing|is it going|are|is|did) (?:with )?(?:my |the )?{_EXERCISE}(?: (?:going|doing|coming along))?", rf"(?:what is )?my (?:best|record|personal best)(?: (?:for|in|at|with|set of))? {_EXERCISE}", rf"how many {_EXERCISE} (?:did|have) i (?:do|done)(?: (?:today|this week))?",
       r"(?P<name>)(?:my workouts?|how (?:was|is) my (?:workout|training)(?: going)?|what did i train)(?: this week)?", claude=True)
def _progress(self, voice, name):
    exercise = body.exercise(name) if name else None
    if self.coach is None or name and not exercise:
        return None
    return self.coach.workout.progress(exercise)


@early(r"(?:this is how|i(?:'m| am) sitting|remember how) i sit (?:well|right|properly|straight|correctly)", r"i(?:'m| am) sitting (?:up )?(?:straight|well|properly|right|correctly)(?: now)?", r"(?:watch|check|learn|fix|mind) my posture", r"(?:turn |switch )?(?:on (?:the )?posture|(?:the )?posture on)(?: reminders?)?")
def _sit_well(self, voice):
    if self.coach is None:
        return NO_CAMERA
    self._may_change(voice)
    return self.coach.sitting.learn()


@early(r"(?:turn |switch )?(?:off (?:the )?posture|(?:the )?posture off)(?: reminders?)?", r"(?:stop|don't) (?:watch(?:ing)?|check(?:ing)?|mind(?:ing)?|nag(?:ging)? me about) my posture")
def _posture_off(self, voice):
    self._may_change(voice)
    self.store.set_state("posture", False)
    return "Okay, I won't look at how you sit any more."


ROUTES[:0] = EARLY
