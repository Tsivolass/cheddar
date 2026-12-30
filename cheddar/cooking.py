"""The home, day by day: what can be said for cooking along with a recipe (cook.py, recipe.py), whose turn it is (chores.py), the sleep log
(sleeplog.py) and what the things at home take (spares.py)."""

import logging
import re
import threading
from datetime import date, datetime, timedelta

from . import CheddarError, atdesk, daily, recipe, text, tools, when
from .chores import _SAME, _VERBS, KNOWN, Chores, plain
from .commands import ROUTES, Reply
from .cook import ASLEEP, FRESH, Cook, kitchen_cameras
from .eatfirst import DAY, day_in
from .inventory import _BEINGS
from .sleeplog import SleepLog
from .spares import PART, Spares
from .store import GhostModeError

log = logging.getLogger("cheddar")

EARLY, early = tools.sentences()
EVERY = 30                  # seconds between two looks at the clock, the kitchen and the bed
NAME = r"[^\W\d_]+(?:'s)?(?: [^\W\d_]+)??"
NUM = rf"(?:\d+(?:[.,]\d+)?(?: ?/ ?\d+)?|{when.N})"


class Home:
    """The clock of the four."""

    def __init__(self, a):
        self.a = a
        self.stopping, self.thread = threading.Event(), None

    def start(self):
        self.stopping.clear()
        self.thread = threading.Thread(target=self._run, name="home days", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        while not self.stopping.wait(EVERY):
            self.tick()

    def tick(self):
        t = self.a.tools
        for part in (t.cook, t.chores, t.sleep, t.spares):
            try:
                part.tick()
            except CheddarError as error:
                log.info("at home: %s", error)
            except Exception:       # one of them must not stop the others
                log.exception("something at home went wrong")


def add(a, kit):
    shelf = lambda kind: tools.Shelf(a.store, kind)
    a.tools.cook = Cook(shelf("recipe"), a.store, a.house, kit, lambda: a.routines)
    a.tools.chores = Chores(shelf("chore"), shelf("chore done"), a.store, kit)
    a.tools.sleep = SleepLog(shelf("night"), a.store, a.house, kit, idle=lambda: a.hands.computer.idle() if a.hands else None, agenda=lambda: a.agenda)
    a.tools.spares = Spares(shelf("spare"), a.store, kit, a.brain)
    a.tools.show_cooking = kit.show
    return [Home(a)]


def forget(a):
    """The shelves are emptied with everything else."""
    if a.tools.cook is None:
        return
    for key in ("cook", "chore away", "chore since", "chore skip", "chore reminded", "sleep last use", "sleep log", "sleep camera"):
        a.store.drop("DELETE FROM state WHERE key = ?", key)
    a.tools.spares.last = None
    a.tools.sleep.lying = a.tools.sleep.in_bed = None


def _part(self, name):
    part = getattr(self.tools, name)
    if part is None:
        raise CheddarError("I can't do that in this mode.")
    return part


def _awake(self):
    if self.store.ghost:
        raise GhostModeError


# -- cooking: what is cooked ------------------------------------------------------------------------------------------------------------

_PEOPLE = rf"(?: for (?P<n>{when.N}) (?:people|persons|of us|servings|portions))"
_MEAL = r"(?:dinner|lunch|breakfast|something|food|a meal|together|a recipe|with me)"


def _cooking(self, seconds=ASLEEP):
    """The cook, if "next" and the like are about the recipe. Otherwise None: a repair guide that was used since has these words."""
    cook = self.tools.cook
    if cook is None or not cook.within(seconds):
        return None
    guide = self.tools.guide
    if guide and guide.active and guide.row["used"] > cook.state["used"]:
        return None
    return cook


def _now(self):
    """For short words such as "next": while music plays they are only about the cooking if it was spoken of lately."""
    return _cooking(self, FRESH if self.hands and self.hands.playing_since else ASLEEP)


def _begin(self, row, n=None):
    return self.tools.cook.begin(row["id"], when.count(n) if n else 0)


def _which(self):
    cook = self.tools.cook
    names = [r["name"] for r in cook.rows()]
    if not names:
        return "I have no recipes yet. Say make me something with lentils, or paste one on my Tools page."
    return f"Which one? {text.join(names[:4])}."


@early(r"(?:(?:let's|let us) cook(?: together)?|cook with me|(?:start|help me) cooking)(?: with me)?")
def _cook_with_me(self, voice):
    cook = _part(self, "cook")
    return cook.resume() or _which(self)


@early(rf"(?:(?:let's|let us|i want to|help me) cook|start cooking) (?P<name>.+?)(?: with me)?{_PEOPLE}?(?: with me)?", rf"cook (?P<name>.+?) with me{_PEOPLE}?",
       rf"(?:(?:let's|let us) (?:make|bake)) (?P<name>.+?)(?: with me)?{_PEOPLE}?(?P<saved>)", claude=True)
def _cook_this(self, voice, name, n=None, saved=None):
    cook = self.tools.cook
    if cook is None:
        return None
    if re.fullmatch(_MEAL, name):
        return cook.resume() or _which(self)
    row = cook.find(name)
    if row:
        return _begin(self, row, n)
    if saved is not None:       # "let's make a plan" is about who knows what
        return None
    return _write(self, voice, atdesk.as_said(self, name), n)


@early(r"(?:make|cook) (?:me )?something with (?P<wish>.+?)(?: with me)?", r"(?:write|invent|make up) (?:me )?a (?:new )?recipe (?:with|for|of|using) (?P<wish>.+)",
       r"(?:let's|let us) cook something with (?P<wish>.+)", claude=True)
def _make_something(self, voice, wish):
    return _write(self, voice, atdesk.as_said(self, wish), None) if self.tools.cook else None


def _write(self, voice, wish, n):
    self._may_change(voice)
    _awake(self)
    fridge = self.store.get_state("fridge")
    kitchen = [i["name"] for i in fridge["items"]] if fridge else []
    kitchen += [i["name"] for i in self.store.stash_items() if re.search(r"kitchen|cupboard|pantry|fridge|freezer|κουζ", i["place"], re.I)]
    kitchen += self.tools.fresh.for_cooking() if self.tools.fresh else []
    people = f" for {when.count(n)} people" if n else ""
    found = recipe.written(self.store, self.brain, wish + people, list(dict.fromkeys(kitchen))[:60], daily.about(self.store), self.store.get_state("language", "en") == "el")
    row = self.tools.cook.keep(found)
    return _begin(self, row, n)


@early(r"(?:save|keep|remember|copy) (?:this|the) recipe(?: (?:in front of you|here|from (?:the|this) (?:book|page)))?", r"read this recipe", claude=True)
def _save_recipe(self, voice):
    cook = _part(self, "cook")
    self._may_change(voice)
    _awake(self)
    watcher = self.house.in_front_of() if self.house else None
    frame = watcher.current() if watcher else None
    if frame is None:
        raise CheddarError("I need a camera for that. Or send a photo on my Tools page.")
    from .lookout import without_faces
    row = cook.keep(recipe.photographed(self.store, self.brain, [without_faces(self.house, frame)], self.store.get_state("language", "en") == "el"))
    return f"Got it: {row['name']}."


@early(r"(?:what|which) recipes (?:do (?:you|i|we) (?:have|know)|have (?:i|we) (?:saved|got)|are there)", r"(?:list|show)(?: me)? (?:my |the |our )?(?:saved )?recipes", claude=True)
def _recipes(self, voice):
    cook = _part(self, "cook")
    names = [r["name"] for r in cook.rows()]
    return f"{text.join(names[:8])}{' and more' if len(names) > 8 else ''}." if names else "None yet."


@early(r"show (?:me )?the (?:recipe|cooking page)(?: on (?:the|my) (?:screen|computer))?")
def _show_recipe(self, voice):
    if not (self.tools.cook and self.tools.cook.row):
        return None
    self.tools.show_cooking("/tools#cooking")
    return "It's on the screen."


@early(r"(?:delete|forget|remove) (?:the |my )?(?P<name>.+?) recipe", r"(?:delete|forget|remove) (?:the |my )?recipe (?:for|of) (?P<name>.+)")
def _forget_recipe(self, voice, name):
    cook = self.tools.cook
    row = cook and cook.find(name)
    if not row:
        return None
    self._may_change(voice)
    cook.remove(row["id"])
    return "Deleted."


@early(r"(?:stop|quit|finish|end|cancel) (?:cooking|the recipe)", r"(?:i(?:'m| am)|we(?:'re| are)) (?:done|finished) cooking")
def _stop_cooking(self, voice):
    cook = self.tools.cook
    if not (cook and cook.state):
        return None
    cook.stop()
    return "Okay."


# -- cooking: the steps --------------------------------------------------------------------------------------------------------------


def _with_timer(self, words):
    """The step, and the offer to time it if it has a time."""
    cook = self.tools.cook
    found = cook.state and cook.time_here()
    if not found or self.routines is None:
        return words
    _, said = found
    greek_step = words.startswith(("Βήμα", "Τελευταίο"))
    question = f"Να χρονομετρήσω {said.replace('minutes', 'λεπτά').replace('minute', 'λεπτό')};" if greek_step else f"Shall I time {said}?"
    offered = cook.state["at"]

    def yes():
        return cook.start_timer() if cook.state and cook.state["at"] == offered else "Okay."

    def raw(sentence):
        t = re.sub(r"[^\w' ]", "", sentence.lower()).strip()
        if re.fullmatch(r"go on|continue|carry on|next(?: step)?|επόμενο", t):
            self.pending = None
            return _with_timer(self, cook.go())
        return None
    atdesk.ask(self, question, yes, raw=raw)
    return f"{words} {question}"


def _reply(self, words):
    return Reply(_with_timer(self, words).strip()) if words else None


@early(r"(?:next|next step|(?:go )?on to the next(?: step| one)?|go on|move on|continue|carry on|(?:what is|and) next|what now|done|ready|(?:i(?:'m| am)|that is|it is) (?:done|ready)|i (?:did|have) (?:it|that)|skip (?:this |that |the )?step)")
def _next_step(self, voice):
    cook, workout = _now(self), self.coach and self.coach.workout
    if not cook or workout and workout.active:
        return None
    if re.fullmatch(r"\W*(?:ready|i(?:'m| am) ready)\W*", self._said, re.I) and cook.state["at"] >= 0:
        return None
    return _reply(self, cook.go())


@early(r"(?:go )?(?:back|one back|back one(?: step)?|to the previous(?: step| one)?)|(?:the )?previous(?: step| one)?|(?:the )?step before(?: that)?|back a step")
def _go_back(self, voice):
    cook = _now(self)
    return Reply(cook.go(-1)) if cook else None


@early(rf"(?:go (?:back )?to |jump to |read |show me |what is )?(?:the )?step (?:number )?(?P<n>{when.N})")
def _step(self, voice, n):
    cook, at = _cooking(self), when.count(n)
    if not cook:
        return None
    steps = len(cook.row["steps"])
    return _reply(self, cook.go(to=at - 1)) if 1 <= at <= steps else f"There are {text.pluralize(steps, 'step')}."


@early(r"(?:repeat|say)(?: (?:it|that|this|the step))?(?: again| once more)?|again|once more|what|pardon|sorry|what did you say|what was that(?: again)?|come again|(?:what|which) step (?:am i|are we)(?: at| on)?|where (?:was i|were we|am i)|"
       r"what (?:is|was) (?:the|this|that) step(?: again)?")
def _repeat(self, voice):
    cook = _cooking(self, FRESH)
    if not cook:
        return None
    cook._save()
    return cook.words()


@early(r"(?:what is|how much is) left(?: to do)?", r"how many (?:more )?steps(?: (?:are )?(?:left|to go|there))?|how far (?:am i|are we)|(?:am i|are we) (?:nearly |almost )?(?:done|there|finished)(?: yet)?")
def _steps_left(self, voice):
    cook = _cooking(self)
    return cook.left() if cook else None


@early(r"what (?:(?:do|will) (?:i|we) need|(?:are|is) (?:the|my) ingredients)(?: again| for (?:this|that|it))?", r"(?:(?:read|list)(?: me)? )?the ingredients(?: again)?")
def _ingredients(self, voice):
    cook = _cooking(self)
    return cook.need() if cook else None


@early(r"how (?:much|many) (?P<food>(?:(?!(?:sleep|slept|time|longer|money|more|is|are|do|does|did|have|has|i|we|will|would|can)\b)[\w'-]+ ?){1,4}?)"
       r"(?: (?:do (?:i|we) (?:need|use|put)(?: in)?|goes in|is it|was it|again))*(?: again)?")
def _how_much(self, voice, food):
    cook = _cooking(self)
    return cook.how_much(food) if cook else None


@early(rf"(?:make (?:it|this)|scale (?:it|this|the recipe) (?:to|for)|change it to|now) (?:for )?(?P<n>{when.N})(?: (?:people|persons|servings|portions|of us))?",
       rf"(?:(?:it is|we are|cooking) )?for (?P<n>{when.N}) (?:people|persons|servings|portions|of us)", rf"we are (?P<n>{when.N})(?: people)? (?:tonight|today)")
def _scale(self, voice, n):
    cook = _cooking(self)
    return cook.scale(when.count(n)) if cook else None


@early(r"(?:(?:convert|change) (?:it |that |this |the recipe )?(?:to|into)|(?:use|in|give it to me in|what is (?:it|that) in)) (?P<way>grams|metric|celsius|cups|millilitres|milliliters)(?: and celsius)?(?: please| again)?",
       r"(?P<way>as the recipe says)")
def _convert(self, voice, way):
    cook = _cooking(self)
    if not cook:
        return None
    said = cook.use_metric(way not in ("cups", "as the recipe says"))
    return f"{said} {cook.words()}" if cook.state["at"] >= 0 else said


@early(r"(?P<no>stop|don't|do not)? ?(?:always )?(?:use|using|convert(?:ing)? to|give me) (?:grams|metric|grams and celsius) (?:always|from now on|in recipes|for recipes|when i cook)",
       r"always (?:use|convert to) (?:grams|metric)(?: and celsius)?", r"(?P<no>stop) (?:always )?(?:using grams|converting(?: to grams)?)")
def _always_metric(self, voice, no=None):
    _part(self, "cook")
    self._may_change(voice)
    self.store.set_state("cook metric", not no)
    return "Okay, as the recipe says." if no else "Okay, grams and Celsius from now on."


_UNIT = r"(?:cups?|ounces?|oz|fluid ounces?|fl oz|pounds?|pints?|quarts?|sticks?)"


@early(rf"(?:how (?:many|much) (?:grams|millilitres|milliliters|ml) (?:is|are|in)|convert|what is) (?P<n>{NUM}|an?|half an?) (?P<unit>{_UNIT})(?: of)?(?: (?P<food>.+?))??(?: (?:in|to|into) (?:grams|metric|millilitres|milliliters|ml))?",
       rf"how much (?:is|does) (?P<n>{NUM}|an?|half an?) (?P<unit>{_UNIT}) of (?P<food>.+?)(?: (?:weigh|in grams))")
def _measure(self, voice, n, unit, food=None):
    if not re.search(r"\b(?:grams|metric|millilit\w*|ml|weigh)\b", self._said, re.I):
        return None
    number = "1/2" if n.startswith("half") else "1" if n in ("a", "an") else str(when.count(n)) if n in when._WORDS else n.replace(" ", "")
    return recipe.how_much(number, unit, food or "")


@early(r"(?:what is |convert )?(?P<n>\d{3}) ?(?:degrees )?(?:°f|f|fahrenheit)(?: (?:in|to|into) (?:celsius|centigrade))?")
def _oven(self, voice, n):
    return f"{recipe.metric(n + ' F').replace('°C', ' degrees')}."


@early(r"(?:(?:set|start|put on) (?:the|that|a) timer|time (?:it|this|that)(?: for me)?)(?: (?:for|on) (?:it|this|that|the step))?")
def _set_timer(self, voice):
    cook = _cooking(self)
    if not cook:
        return None
    self.pending = None
    return cook.start_timer()


@early(r"(?:watch|keep an eye on|look after) (?:the |my )(?P<what>pan|pot|milk|stove)(?: for me)?", r"(?:(?:let me know|warn me) )?when (?P<what>it|the (?:pan|pot|soup|sauce)) boils(?P<boil>)(?: over)?", claude=True)
def _watch_pan(self, voice, what, boil=None):
    if boil is not None and not re.search(r"\b(?:tell|know|warn)\b", self._said, re.I) or what == "it" and not _cooking(self):
        return None
    if self.tools.lookout is None:
        return None
    self._may_change(voice)
    name = "the pot" if what == "it" or what.startswith("the ") else f"the {what}"
    thing = "milk" if what == "milk" else "water"
    cameras = kitchen_cameras(self.house)
    return self.tools.lookout.begin(name, f"the {thing} boils", "claude", place=cameras[0].name if cameras else None)


# -- whose turn ------------------------------------------------------------------------------------------------------------------------

_CHORE = r"(?:the |my |our )?(?P<chore>.+?)"
_JOB = "|".join(sorted({*KNOWN, *_SAME, *_VERBS}, key=len, reverse=True))      # for the looser sentences: only jobs in a home
_A_JOB = (r"(?:(?:do|doing|clean(?:ing)?|wash(?:ing)?|tak(?:e|ing) out|empty(?:ing)?|water(?:ing)?|walk(?:ing)?|feed(?:ing)?|scrub(?:bing)?|tidy(?:ing)?|chang(?:e|ing)) )?"
          rf"(?:(?:the|my|our) )?(?P<chore>{_JOB})")
_DID = r"(?P<verb>did|done|cleaned|washed|took out|taken out|vacuumed|hoovered|mopped|dusted|watered|emptied|walked|ironed|cooked|finished)"


def _chores(self):
    return self.tools.chores


def _me(self, voice):
    """Who is speaking, by name. None if I can't tell."""
    owner = text.capitalize(self.store.get_state("owner", ""))
    if voice is None or voice.pressed:
        return owner or "You"
    return text.capitalize(voice.name) if voice.name else owner if not self.store.people() else None


def _is_person(self, name):
    """Somebody I know of, so that "he did the dishes" stays what it was."""
    known = [*_chores(self).people(), *self.store.faces(), *(p[0] for p in self.store.people()), self.store.get_state("owner", "")]
    friends = [f["name"] for f in self.friends.link.friends()] if self.friends else []
    return any(n and text.same_exact(n, name) for n in (*known, *friends))


_NO_NAME = re.compile(r"(?:he|she|it|they|you|who|what|how|when|where|why|someone|somebody|anyone|anybody|nobody|everyone|everybody|that|this|the|a|an|my|your|our|his|her|their|and|but|then|so)\b")


def _named(name):
    """Could this be somebody's name? A chore that is known can be done by a person who is only a name."""
    return not _NO_NAME.match(name)


def _who(self, voice, who):
    if who in ("i", "me", "we", "i've", "i have"):
        name = _me(self, voice)
        if not name:
            raise CheddarError("I don't know your voice. Say it with your name, such as: Maria did the dishes.")
        return name
    return atdesk.as_said(self, who)


def _names(self, voice, words):
    """"Tsiv and Maria", or None if these aren't names."""
    parts = [p.strip() for p in re.split(r",| and | & ", words) if p.strip()]
    if not parts or any(re.match(r"(?:the|a|an|my|our|your|his|her|their|this|that)\b", p) or len(p.split()) > 2 for p in parts):
        return None
    return [_chores(self).person(_who(self, voice, p)) for p in parts]


def _whose(self, row, voice):
    who = _chores(self).turn(row)
    if who is None:
        return "Nobody is here to do it today." if row["people"] or _chores(self).people() else f"I don't know who does it. Say: add a chore called {row['name']} for Tsiv and Maria."
    return "It's your turn." if who == "You" or who == _me(self, voice) and voice is not None and voice.name else f"It's {who}'s turn."


@early(rf"(?:whose|who is) turn is it(?: today)?(?: (?:to|for) (?:(?:do|clean|wash|take out|empty|water|walk|feed) )?{_CHORE})?(?: today| tonight)?", rf"whose turn (?:is it )?(?:with|on) {_CHORE}",
       rf"whose turn is (?!it\b){_CHORE}(?: today| tonight)?", rf"who (?:should|has to|is going to|is supposed to) (?:do|clean|wash|take out|empty|water|walk) {_CHORE}(?: today| tonight)?", claude=True)
def _turn(self, voice, chore=None):
    chores = _chores(self)
    if chores is None:
        return None
    if chore is None:
        due = chores.due()[:3]
        if not due:
            return None         # it may be a game
        said = text.join(f"the {r['name']}, {who}" for r in due if (who := chores.turn(r)))
        return f"{text.capitalize(said)}." if said else None
    row = chores.find(chore)
    if row is None:
        if not chores.known(chore):
            return None
        row = {"id": 0, "name": plain(chore), "people": []}
    self._known_voice(voice, "say whose turn it is")
    return _whose(self, row, voice)


@early(rf"(?P<who>i|we|i've|(?!(?:what|who|how|when|where|why|which)\b){NAME})(?: have| has)?(?: just| already)? {_DID}(?: doing)? {_CHORE}(?: today| just now| already| this morning| tonight| yesterday)?")
def _did(self, voice, who, verb, chore):
    chores = _chores(self)
    if chores is None or who not in ("i", "i've", "we") and not (_is_person(self, who) or _named(who) and chores.find(chore)):
        return None
    row, job = chores.find(chore), {"cooked": "cooking", "vacuumed": "vacuuming", "hoovered": "vacuuming", "mopped": "mopping", "dusted": "dusting"}.get(verb)
    if row is None and job:         # "I vacuumed the living room" is the vacuuming
        row = chores.find(job)
    if row is None and (not chores.known(chore) or verb == "finished"):
        return None
    self._may_change(voice)
    _awake(self)
    row = row or chores.add(chore)
    chores.did(row, _who(self, voice, who))
    if row["name"] == "shopping":
        return None             # the shopping list is cleared by these words too
    return "Noted."


@early(rf"(?:no,? )?(?:that|it) was (?P<who>i|me|{NAME})(?: who did (?:it|that))?", rf"(?:no,? )?(?P<who>{NAME}) did (?:it|that)(?: not me)?")
def _was(self, voice, who):
    chores = _chores(self)
    name = "i" if who == "me" else who
    if chores is None or not chores.done.rows() or chores.clock() - chores.done.rows()[0]["t"] > 600 or name != "i" and not _is_person(self, name):
        return None
    self._may_change(voice)
    _awake(self)
    return "Changed." if chores.correct(_who(self, voice, name)) else None


@early(r"(?:no,? )?(?:i|we) (?:didn't|did not)(?: do (?:it|that))?", r"(?:undo|scratch|remove|delete) (?:that|the last) chore", r"(?:no,? )?nobody did (?:it|that)")
def _undid(self, voice):
    chores = _chores(self)
    if chores is None or not chores.done.rows() or chores.clock() - chores.done.rows()[0]["t"] > 600:
        return None
    self._may_change(voice)
    return "Taken back." if chores.correct() else None


@early(rf"who (?:did|cleaned|washed|took out|emptied|watered) {_CHORE}(?: last| the last time| today| yesterday)?", claude=True)
def _who_did(self, voice, chore):
    chores = _chores(self)
    row = chores and chores.find(chore)
    if not row:
        return None
    self._known_voice(voice, "say who did it")
    last = chores.last(row)
    return f"{last['who']}, {text.humanize(last['t'])}." if last else "Nobody that I know of."


@early(r"who (?:does|did|has done|is doing) (?:the )?most(?: (?:of the )?(?:chores|work|housework|around here|at home|in the house))?(?: (?:this|last) (?P<span>week|month))?(?: around here)?", claude=True)
def _most(self, voice, span=None):
    chores = _chores(self)
    if not chores or not chores.rows():
        return None
    self._known_voice(voice, "say who does what")
    return chores.most(7 if span == "week" else 28)


@early(rf"{_A_JOB} (?:is|are) (?:for|shared by|between|done by|the job of) (?P<names>.+)", rf"(?P<names>.+?) (?:do(?:es)?|take turns (?:at|with|doing)|share) {_A_JOB}(?P<turns>)")
def _who_does(self, voice, chore, names, turns=None):
    chores = _chores(self)
    if chores is None or turns is not None and not re.search(r"\b(?:take turns|share)\b", self._said, re.I):
        return None
    people = _names(self, voice, names)
    if not people:
        return None
    self._may_change(voice)
    _awake(self)
    row = chores.add(chore, people=people)
    return f"Okay, {row['name']}: {text.join(row['people'])}."


_EVERY = r"(?:(?P<daily>daily|every day|each day)|(?P<weekly>weekly|every week|once a week)|every other day(?P<other>)|every (?P<n>" + when.N + r") (?P<unit>days|weeks)|(?P<needed>when (?:it is )?needed))"


def _days(found):
    if found.get("daily"):
        return 1
    if found.get("weekly"):
        return 7
    if found.get("other") is not None:
        return 2
    if found.get("n"):
        return when.count(found["n"]) * (7 if found["unit"] == "weeks" else 1)
    return 0


@early(rf"add (?:a |the )?(?:new )?chore(?: called)?:? (?P<chore>.+?)(?:,? {_EVERY})?(?: for (?P<names>.+))?")
def _new_chore(self, voice, chore, names=None, **every):
    chores = _part(self, "chores")
    self._may_change(voice)
    _awake(self)
    people = _names(self, voice, names) if names else None
    row = chores.add(chore, every=_days(every) or None, people=people)
    return f"Okay, {row['name']} is a chore."


@early(rf"(?:(?:we|i) )?{_A_JOB}(?: (?:is|are|should be|has to be)(?: done| a chore)?)? {_EVERY}(?P<said>)")
def _how_often(self, voice, chore, said, **every):
    chores = _chores(self)
    if chores is None or not re.search(r"\b(?:we|i|is|are|should|has to)\b", self._said, re.I):
        return None
    self._may_change(voice)
    _awake(self)
    chores.add(chore, every=_days(every))
    return "Okay."


@early(rf"(?:(?:cleaning|doing) )?(?:the )?(?P<chore>.+?) counts (?:(?P<twice>double|twice(?: as much)?)|(?P<thrice>triple|three times(?: as much)?)|(?P<n>{when.N}) (?:times(?: as much)?|points)|(?P<once>(?:as )?one|normal|once))(?: more)?")
def _weight(self, voice, chore, twice=None, thrice=None, n=None, once=None):
    chores = _chores(self)
    if chores is None or not chores.known(chore):
        return None
    self._may_change(voice)
    _awake(self)
    chores.add(chore, weight=2 if twice else 3 if thrice else 1 if once else min(max(when.count(n), 1), 10))
    return "Okay."


@early(r"(?:delete|remove|forget) (?:the )?(?P<chore>.+?) (?:chore|from (?:the )?chores)")
def _drop_chore(self, voice, chore):
    chores = _chores(self)
    row = chores and chores.find(chore)
    if not row:
        return None
    self._may_change(voice)
    chores.remove(row["id"])
    return "Deleted."


@early(r"(?:what|which) (?:are the |are our )?chores(?: (?:are there|do we have))?", r"(?:list|show me) (?:the |our )?chores", r"what chores (?:are|is) (?:due|left)", claude=True)
def _list_chores(self, voice):
    chores = _chores(self)
    if chores is None:
        return None
    rows = chores.due() or chores.rows()
    if not rows:
        return "There are no chores yet. Say: dishes are for Tsiv and Maria."
    self._known_voice(voice, "say what there is to do")
    said = text.join(f"{r['name']}, {who}" if (who := chores.turn(r)) else r["name"] for r in rows[:5])
    return f"{text.capitalize(said)}."


@early(rf"skip (?P<who>me|{NAME}) (?:today|for today|tonight|this time)")
def _skip(self, voice, who):
    chores = _chores(self)
    name = "i" if who == "me" else who
    if not chores or not chores.rows() or name != "i" and not _is_person(self, name):
        return None
    self._may_change(voice)
    _awake(self)
    chores.skip(_who(self, voice, name))
    return "Okay, not today."


@early(rf"(?:(?:i'm|i am)|(?P<who>{NAME}) is) (?:away|gone|on holiday|not here|travelling|traveling) (?:(?:until|till|to) (?P<day>{DAY})|(?P<today>today|tonight)|(?P<week>this week)|for (?P<n>{when.N}) (?P<unit>days?|weeks?))")
def _away(self, voice, who=None, day=None, today=None, week=None, n=None, unit=None):
    chores = _chores(self)
    if not chores or not chores.rows() or who and not _is_person(self, who):
        return None
    now = chores.today
    if day:
        until = day_in(day, now)
    elif today:
        until = now
    elif week:
        until = now + timedelta(days=6 - now.weekday())
    else:
        until = now + timedelta(days=when.count(n) * (7 if unit.startswith("week") else 1))
    if not until or until < now:
        return None
    self._may_change(voice)
    _awake(self)
    chores.away(_who(self, voice, who or "i"), until)
    return "Okay."


@early(rf"(?:(?:i'm|i am)|(?P<who>{NAME}) is) back(?: home| again)?(?: now)?")
def _back_home(self, voice, who=None):
    chores = _chores(self)
    if not chores or who and not _is_person(self, who):
        return None
    name = _me(self, voice) if not who else who
    if not name or not chores.is_away(name):
        return None
    self._may_change(voice)
    _awake(self)
    chores.back(name)
    return "Welcome back."


@early(r"(?:turn |switch )?(?P<state>on|off) (?:the )?chore reminders?", r"(?:turn |switch )?(?:the )?chore reminders? (?P<state>on|off)",
       r"(?P<state>stop )?remind(?:ing)? (?:us|me) (?:about |of )(?:the )?chores")
def _chore_reminder(self, voice, state=None):
    _part(self, "chores")
    self._may_change(voice)
    on = state not in ("off", "stop ")
    self.store.set_state("chore reminder", on)
    return "Okay, I'll say in the evening whose turn it is." if on else "Okay, no more chore reminders."


# -- the sleep log ----------------------------------------------------------------------------------------------------------------------


def _sleep(self, voice, what="tell how you slept"):
    """The sleep log, for its owner only. Raises if it's off and offers to switch it on."""
    diary = _part(self, "sleep")
    self._need_owner(voice, what)
    return diary


def _ask_to_start(self, diary):
    def yes():
        diary.switch(True)
        return "Okay. Ask me tomorrow. It stays on this computer."
    return atdesk.ask(self, "I'm not keeping a sleep log. Shall I start?", yes)


@early(r"how (?:did|have) i (?:sleep|slept)(?: last night)?", r"how much (?:did i sleep|i slept|have i slept)(?: (?P<span>last night|this week|lately|this month))?")
def _how_slept(self, voice, span=None):
    diary = _sleep(self, voice)
    if not diary.on:
        return _ask_to_start(self, diary)
    if span in ("this week", "lately", "this month"):
        return diary.average(30 if span == "this month" else 7)
    return diary.last_night()


@early(r"how does my sleep (?:compare|look)", r"(?:what is )?my average (?:sleep|bedtime)", r"(?:how|when) do i usually (?:sleep|go to bed)")
def _compare_sleep(self, voice):
    diary = _sleep(self, voice)
    return diary.compare() if diary.on else _ask_to_start(self, diary)


@early(r"what (?:goes|went|is) (?:together )?with my (?:short|bad) nights", r"why (?:do|did) i sleep (?:so )?(?:little|badly|less)")
def _short_nights(self, voice):
    diary = _sleep(self, voice)
    return diary.went_with() if diary.on else _ask_to_start(self, diary)


@early(r"(?:i(?:'m| am)) (?:up|awake)(?: now)?|i (?:just )?(?:woke|got) up")
def _up(self, voice):
    diary, follow, dozing = self.tools.sleep, self.tools.follow, self.tools.dozing
    if not (diary and diary.on) or dozing and dozing.asked:
        return None
    return "Okay." if follow and follow.hush() else "Good morning."


@early(r"i(?:'ve| have| am|'m)?(?: just)? (?:had|drank|drinking|having) (?:a |an |another |some |two |a cup of |a glass of )?(?P<what>coffee|espresso|double espresso|freddo|freddo espresso|cappuccino|latte|beer|beers|wine|whisky|drink|drinks|ouzo|tsipouro|cocktail)(?: just now| tonight)?")
def _had(self, voice, what):
    diary = self.tools.sleep
    hour = datetime.fromtimestamp(diary.clock()).hour if diary else 0
    if not (diary and diary.on and (hour >= 15 or hour < 5) and self.is_owner(voice)):
        return None
    _awake(self)
    diary.had("coffee" if re.search(r"coffee|espresso|freddo|cappuccino|latte", what) else "alcohol")
    return "Noted."


@early(r"(?P<state>start|stop) (?:the |my )?sleep log", r"(?:turn |switch )?(?P<state>on|off) (?:the |my )?sleep log", r"(?:turn |switch )?(?:the |my )?sleep log (?P<state>on|off)",
       r"(?P<state>start |stop )?(?:track(?:ing)?|log(?:ging)?) my sleep")
def _sleep_switch(self, voice, state=None):
    diary = _sleep(self, voice, "change that")
    on = (state or "").strip() not in ("stop", "off")
    diary.switch(on)
    return "Okay. I keep only the times, on this computer." if on else "Okay, I've stopped."


@early(r"(?P<no>stop using|don't use|do not use|use|watch) (?:the )?bedroom camera (?:for )?(?:(?:my|the) )?(?:sleep(?: log)?|when i sleep)")
def _sleep_camera(self, voice, no):
    _sleep(self, voice, "change that")
    on = no in ("use", "watch")
    self.store.set_state("sleep camera", on)
    return "Okay. Only the times are kept, never a picture." if on else "Okay, not the camera."


@early(r"(?:forget|delete|erase) (?:my |the )?sleep (?:log|history)")
def _forget_sleep(self, voice):
    diary = _sleep(self, voice, "delete that")

    def yes():
        diary.remove()
        return "Deleted."
    return atdesk.ask(self, "Delete every night I have written down?", yes)


# -- what things take --------------------------------------------------------------------------------------------------------------------

_THE = r"(?:the|my|our)"
_PARTS = rf"(?:{PART}s?)"


def _spare_part(self, row):
    spares = self.tools.spares
    spares.last = row["id"], spares.clock()
    return row


def _last(self):
    """The part that was just spoken of, or None."""
    spares = self.tools.spares
    number, at = spares and spares.last or (0, 0)
    return spares.shelf.get(number) if spares and spares.clock() - at < 180 else None


def _one(self, words):
    """The row that is meant, or None. Raises if there are several."""
    rows = self.tools.spares.find(words)
    if len(rows) > 1 and len({r["thing"].lower() for r in rows}) > 1:
        raise CheddarError(f"Which one? {text.join(sorted({r['thing'] for r in rows})[:4])}.")
    return _spare_part(self, rows[0]) if rows else None


@early(rf"{_THE} (?P<thing>(?!(?:recipe|plan)\b).+?) (?:takes|uses|needs) (?:a |an |the )?(?P<part>(?:[\w.-]+ ){{0,5}}?{_PARTS})(?: (?:type|size) [\w.-]+)?")
def _takes(self, voice, thing, part):
    spares = self.tools.spares
    someone = _BEINGS.search(thing) or _is_person(self, thing)
    seasoning = part.split()[-1] in ("salt", "oil") and not re.search(r"\b(?:dishwasher|car|bike|engine|chain)\b", thing)
    if spares is None or someone or seasoning or re.match(r"(?:one|it|that|some)\b", part):
        return None
    self._may_change(voice)
    _awake(self)
    _spare_part(self, spares.keep(atdesk.as_said(self, thing), atdesk.as_said(self, part)))
    return "Okay."


@early(rf"(?:what|which)(?: (?:kind|type|size|sort)(?: of)?)? (?P<part>{_PARTS}) (?:does|do) {_THE} (?P<thing>.+?) (?:take|use|need|have)",
       rf"what (?:does|do) {_THE} (?P<thing>.+?) (?:take|use)(?P<part>)", rf"what (?:is|are) the (?P<part>{_PARTS}) (?:for|of|in) {_THE} (?P<thing>.+)")
def _which_part(self, voice, thing, part=None):
    spares = self.tools.spares
    if spares is None:
        return None
    rows = spares.find(f"{thing} {part}" if part else thing) or spares.find(thing)
    if not rows:
        return f"I don't know that yet. Say: the {thing} takes, and what it takes." if part else None
    _spare_part(self, rows[0])
    return f"{text.capitalize(text.join(r['part'] for r in rows[:3]))}."


def _date(self, words):
    day = self.tools.spares.today
    if words in (None, "today", "just now", "now", "this morning", "tonight"):
        return day
    if words == "yesterday":
        return day - timedelta(days=1)
    found = day_in(words.removeprefix("last ").removeprefix("on "), day)
    if not found:
        return None
    if found > day:
        found = found - timedelta(days=7) if re.fullmatch(rf"(?:last |on )?(?:{'|'.join(when.DAYS)})", words) else date(found.year - 1, found.month, found.day)
    return found


_WHEN_CHANGED = r"(?: (?P<day>today|yesterday|just now|this morning|(?:on|last) [\w ]+?))?"


@early(rf"(?:i|we)(?:'ve| have)?(?: just)? (?:changed|replaced) (?:a |an |the |my |our )?(?P<what>(?:.+? )?{_PARTS})(?: (?:of|in|on|for) (?:the |my |our )?(?P<thing>.+?))??{_WHEN_CHANGED}")
def _changed_part(self, voice, what, thing=None, day=None):
    spares = self.tools.spares
    when_ = spares and _date(self, day)
    if not when_:
        return None
    words = f"{thing} {what}" if thing else what
    kind = spares.kind(what)
    spoken_thing = thing or re.sub(rf"\s*{_PARTS}$", "", what)
    row = _one(self, words)
    if row is None:
        if not spoken_thing or spoken_thing == what:
            return "Which one? Say, for example: I changed the vacuum filter."
        row = spares.keep(atdesk.as_said(self, spoken_thing), kind)
    self._may_change(voice)
    _awake(self)
    spares.changed(_spare_part(self, row), when_)
    return "Noted."


@early(r"when did (?:i|we) (?:last )?(?:change|replace) (?:the |my |our )?(?P<what>.+?)(?: (?:the )?last(?: time)?)?", r"when (?:was|were) (?:the |my |our )?(?P<what>.+?) (?:last )?(?:changed|replaced)(?: last)?", claude=True)
def _when_changed(self, voice, what):
    spares = self.tools.spares
    row = spares and _one(self, what)
    if not row:
        return "I don't know that one." if spares and re.search(rf"\b{_PARTS}\b", what) else None
    return spares.when(row)


@early(rf"(?:the |my |our )?(?P<what>.+?) (?:is|are|gets?|should be|needs to be|has to be) (?:changed|replaced|cleaned) every (?P<n>{when.N} )?(?P<unit>day|week|month|year)s?",
       rf"(?:remind me to )?(?:change|replace) (?:the |my )?(?P<what>.+?) every (?P<n>{when.N} )?(?P<unit>day|week|month|year)s?")
def _period(self, voice, what, unit, n=None):
    spares = self.tools.spares
    if spares is None:
        return None
    row = _one(self, what)
    if row is None:
        found = re.fullmatch(rf"(?P<thing>.+?) (?P<part>{_PARTS})", what)
        if not found:
            return None
        row = spares.keep(atdesk.as_said(self, found["thing"]), found["part"])
    self._may_change(voice)
    _awake(self)
    spares.every(_spare_part(self, row), when.count(n.strip()) * {"day": 1, "week": 7, "month": 30, "year": 365}[unit] if n else {"day": 1, "week": 7, "month": 30, "year": 365}[unit])
    return "Okay, I'll say when it's time." if spares.shelf.get(row["id"])["changed"] else "Okay. Tell me when you change it."


@early(rf"(?:do (?:we|i) (?:still )?have|have (?:we|i) got|is there)(?: a| any| another)? spare(?: one| ones)?(?: (?P<what>{_PARTS}))?(?: (?:for|of) (?:the |my |our )?(?P<thing>.+?))?(?: left)?",
       rf"(?:do (?:we|i) have|have (?:we|i) got|is there)(?: a| any)? spare (?P<what>(?:[\w.-]+ ){{0,4}}?{_PARTS})(?: (?:for|of) (?:the |my |our )?(?P<thing>.+?))?", claude=True)
def _have_spare(self, voice, what=None, thing=None):
    spares = self.tools.spares
    if spares is None:
        return None
    words = " ".join(w for w in (thing, what) if w)
    row = _one(self, words) if words else _last(self)
    if row is None:
        return None
    self._known_voice(voice, "say what you have")
    return spares.spare(row)


@early(r"(?:put|add|write) (?:it|that|one|a new one|another one) (?:on|to|onto) (?:the |my |our )?(?:shopping |grocery )?list")
def _buy_it(self, voice):
    row = _last(self)
    if not row:
        return None
    return _buy(self, voice, row)


@early(rf"(?:put|add|write) (?:a |an |the |some )?(?:new |spare )?(?P<what>(?:.+? )?{_PARTS})(?: (?:for|of) (?:the |my |our )?(?P<thing>.+?))? (?:on|to|onto) (?:the |my |our )?{daily.LIST}")
def _buy_named(self, voice, what, thing=None):
    spares = self.tools.spares
    rows = spares and spares.find(f"{thing} {what}" if thing else what)
    if not rows or not thing and spares.kind(what) == what and not spares.find(what):
        return None
    if not thing and spares.kind(what) != what and not any(text.same_exact(what, r["part"]) for r in rows) and not any(set(text.tokens(r["thing"])) & set(text.tokens(what)) for r in rows):
        return None             # "HDMI cable" isn't the cable of the lamp
    return _buy(self, voice, rows[0])


def _buy(self, voice, row):
    self._may_change(voice)
    name = row["part"] if re.search(r"\d", row["part"]) else f"{row['part']} for the {row['thing']}"
    daily.buy(self.store, [name])
    return f"{text.capitalize(name)} is on the list."


@early(r"(?:read|scan|look at|remember) (?:the|this) (?:label|part|old one)(?: (?:of|for|on|from) (?:the |my |our )?(?P<thing>.+))?", claude=True)
def _read_label(self, voice, thing=None):
    spares = _part(self, "spares")
    self._may_change(voice)
    _awake(self)
    watcher = self.house.in_front_of() if self.house else None
    frame = watcher.current() if watcher else None
    if frame is None:
        raise CheddarError("I need a camera for that. Or send a photo on my Tools page.")
    from .lookout import without_faces
    part, sure = spares.read([without_faces(self.house, frame)], thing or "")
    if thing:
        _spare_part(self, spares.keep(atdesk.as_said(self, thing), part))
    return f"{part}." if sure else f"I think it's a {part}."


@early(r"(?:what|which) spare parts (?:do you (?:know|remember)|are there)(?: about)?", r"(?:list|show me) (?:the |my |our )?spare parts", claude=True)
def _list_parts(self, voice):
    rows = _part(self, "spares").rows()
    said = text.join(f"{r['thing']}, {r['part']}" for r in rows[:6])
    return f"{said}." if rows else "None yet. Say, for example: the bathroom lamp takes a GU10 bulb."


ROUTES[:0] = EARLY
