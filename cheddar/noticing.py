"""Watching something until it changes, guiding a repair, falling asleep, and medicine: what can be said for them."""

import logging
import re
import threading
import time

from . import CheddarError, text, tools, when
from .atdesk import as_said, ask
from .brain import SETUP_HINT
from .commands import ROUTES, YES, normalise
from .lookout import without_faces
from .medicine import ANY, is_medicine, spoken, understand
from .store import GhostModeError

EARLY, early = tools.sentences()
log = logging.getLogger("cheddar")


# -- watch this for me ------------------------------------------------------------------------------------------------------

_COLOUR = (r"(?:(?:light |dark |bright )?(?:red|green|blue|yellow|orange|white|black|purple|pink|amber|brown|golden(?: brown)?|gr[ae]y)|"
           r"a(?:nother| different) colou?r)")
_STATE = (r"(?:(?:completely|fully|almost|nearly) )?(?:on|off|out|dark|blank|open|opened|closed|shut|free|empty|full|clear|vacant|available|taken|occupied|ready|"
          r"done|finished|dry|frozen|melted|boiled|cooked|burnt|burned|clean|gone|back|visible|printed|charged|awake|over)")
_THEN = (rf"(?:(?:is |starts? (?:to )?)?(?:boil|smok|burn|steam|leak|overflow|blink|flash|melt|mov|spin|print|fall|cry)(?:e|s|es|ing)?(?: over| down| off| again)?|"
         rf"(?:turns?|goes|go|becomes?|gets?|is|are|changes? to|switches|comes?) (?:{_COLOUR}|{_STATE})|changes?(?: colou?rs?)?|opens?|closes|stops?(?: (?:mov|spinn|blink|flash|runn|shak|turn|print|smok|steam|boil|burn|leak|dripp|cry)ing)?|"
         r"finish(?:es)?|completes|arrives?|appears?|disappears?|shows? up|wakes? up|lights? up|breaks|drops|rises|dries|(?:reaches|hits|says|shows) .+)")
_TELL = r"(?:tell me|let me know|warn me|alert me|message me|ping me|notify me|shout|say something|give me a shout)"
_THING = r"(?:it|this|that|(?:the|my|our|your|this|that|these|those|his|her|their|a|an) .+?|[^\W\d]+'s .+?|(?:hot |cold )?(?:water|milk|coffee|tea|pasta|rice|soup|sauce))"
_SHOWN = re.compile(r"(?:it|this|that|this (?:thing|one|here)|that (?:thing|one|there)|what i(?:'m| am) (?:holding|showing you|pointing at))")
# What no camera at home sees, or what something else here is for.
_ELSEWHERE = re.compile(r"\b(?:friends?|wife|husband|girlfriend|boyfriend|m[uo]m|dad|mother|father|brother|sister|boss|neighbou?r|guests?|people|someone|somebody|anyone|"
                        r"shops?|stores?|bank|pharmacy|museum|restaurant|supermarket|gym|school|office|library|match|matches|game|film|movie|show|concert|episode|series|"
                        r"bus|train|flight|plane|ferry|metro|sun|moon|weather|rain|snow|storm|wind|music|song|playlist|album|video|stream|timer|alarm|call|meeting|"
                        r"price|news|internet|wi-?fi|power|electricity|email|mail|message|posture|sale|week|month|year|day|time|battery)\b")
_PROGRAM = re.compile(r"\b(?:render|rendering|export|build|install|installation|download|update|upload|compile|file|files|program|app|computer|pc|laptop|unity|blender|backup|scan|copy)\b")
_DONE = re.compile(r"\b(?:is|are|gets?) (?:done|finished|ready|over|complete)|finish(?:es)?|completes|stops?$")


def _split_place(self, words):
    """("the water boils", "Kitchen") for "the water boils in the kitchen", if that is a camera or a room."""
    found = re.fullmatch(r"(?P<rest>.+?)(?: that is)? (?:in|on|at|with|through) (?P<place>(?:the |my )?[\w' -]+)", words)
    place = found and self.routines and self.routines._where(found["place"])
    return (found["rest"], place) if place else (words, None)


def begin_watch(self, name, until, shown=False):
    """Whichever way suits it. Returns what to say."""
    until, place = _split_place(self, until)
    name, elsewhere = _split_place(self, name)
    how = ("moves" if re.search(r"(?:moves?|(?:is|starts?) moving|starts? to move|changes)$", until) else
           "stops" if re.search(r"stops?(?: (?:moving|spinning|turning|running|shaking))?$", until) else "claude")
    return self.tools.lookout.begin(as_said(self, name), as_said(self, until), how, shown=shown, place=place or elsewhere)


@early(rf"(?:watch|look at|keep an eye on|observe) (?P<name>.+?)(?: for me)?,? (?:and|then) {_TELL} (?:when|if|once|as soon as) (?P<until>.+)", claude=True)
def _watch_and_tell(self, voice, name, until):
    """Somebody who says this wants the camera, so it can be anything."""
    if self.tools.lookout is None:
        return None
    shown = bool(_SHOWN.fullmatch(name))
    if not shown and not re.match(rf"{_THING}$", name) or re.match(r"(?:i|we|you)\b", until):
        return None
    until = re.sub(r"^(?:it|they|this|that)\b", lambda _: "it" if shown else name, until)
    self._may_change(voice)
    return begin_watch(self, name, until, shown)


@early(rf"(?:{_TELL} )?(?P<way>when|once|as soon as|if) (?P<name>{_THING}) (?P<then>{_THEN})(?P<place> (?:in|on|at) [\w' -]+)?", claude=True)
def _tell_when(self, voice, way, name, then, place=None):
    asked = re.search(r"\b(?:tell|know|warn|alert|message|ping|notify|shout|say)\b", self._said, re.I)
    if self.tools.lookout is None or not asked or _ELSEWHERE.search(name):
        return None
    if way == "if" and re.match(r"(?:is|are)\b", then) and not re.search(r"\blet me know\b", self._said, re.I):
        return None         # "tell me if the door is open" is about now
    if place and not _split_place(self, f"x{place}")[1]:
        return None
    shown, done = bool(_SHOWN.fullmatch(name)), _DONE.search(then)
    if shown and (done or re.fullmatch(rf"(?:is|are|gets?|goes) {_STATE}|opens?|closes|arrives?|changes?|breaks|(?:reaches|hits|says|shows) .+", then)):
        return None         # "tell me when it's done" is about a program, and the others are about who knows what
    if done:
        self._may_change(voice)
        try:
            if self.waiting and not re.search(r"\b(?:washing|laundry|oven|dryer|food|dinner|dishwasher|kettle|pasta|rice|water|coffee|tea|soup|cake|bread|pizza|eggs?|toast)\b", name):
                return self.waiting.watch(name)
        except CheddarError:
            if _PROGRAM.search(name) or not self._can_look():
                raise
        if _PROGRAM.search(name):
            return None
    self._may_change(voice)
    return begin_watch(self, name, f"{name} {then}{place or ''}", shown)


@early(r"(?:watch|keep an eye on|look after) (?P<name>.+?) for (?:me|a (?:while|moment|minute|bit))", r"keep an eye on (?P<name>.+)", r"watch (?P<name>this(?: thing)?|that(?: thing)?|it)")
def _watch_it(self, voice, name):
    """Without saying what for: whether it moves."""
    if self.tools.lookout is None or _ELSEWHERE.search(name) or not re.match(rf"(?:{_THING}|{_SHOWN.pattern})$", name):
        return None
    shown = bool(_SHOWN.fullmatch(name))
    self._may_change(voice)
    return begin_watch(self, name, f"{'it' if shown else name} moves", shown).replace("I'll tell you.", "I'll tell you if it moves.")


def begin_typed(self, words):
    """From the page: "the water boils in the kitchen"."""
    t = re.sub(r"^(?:when|if|once|as soon as) ", "", normalise(words))
    found = re.fullmatch(rf"(?P<name>{_THING}) {_THEN}(?: (?:in|on|at) [\w' -]+)?", t)
    return begin_watch(self, found["name"] if found else "it", t)


@early(r"(?:stop|quit|cancel|forget|never mind)(?: about)? (?:watching|looking at|keeping an eye on)(?: (?:for )?(?P<name>.+?))?(?: for me)?")
def _stop_watch(self, voice, name=None):
    if self.tools.lookout is None or not self.tools.lookout.watches or name in ("me", "us"):
        return None
    self._may_change(voice)
    everything = not name or bool(_SHOWN.fullmatch(name)) or re.fullmatch(r"everything|them|all(?: of (?:it|them|that))?", name)
    stopped = self.tools.lookout.stop_watching("" if everything else text.strip_article(name))
    if everything and self.waiting:
        self.waiting.stop_watching()
    return "Okay." if stopped else None


@early(r"what are you (?:watching|waiting for|keeping an eye on)(?: for me)?(?: right now| at the moment)?", r"are you (?:still )?(?:watching|keeping an eye on) (?:anything|something|(?P<name>.+?))(?: for me)?(?: still)?", claude=True)
def _whats_watched(self, voice, name=None):
    if self.tools.lookout is None or name in ("me", "us"):
        return None
    self._known_voice(voice, "tell what I'm watching")
    rows, jobs = self.tools.lookout.watches, [f"{j.called} to finish" for j in self.waiting.jobs] if self.waiting else []
    if name and not _SHOWN.fullmatch(name):
        return "Yes." if any(text.coverage(text.strip_article(name), f"{w.name} {w.until}") >= 0.6 for w in rows) else "No."
    parts = ([f"I'm watching {self.tools.lookout.in_words()}"] if rows else []) + ([f"I'm waiting for {text.join(jobs)}"] if jobs else [])
    return f"{'. '.join(parts)}." if parts else "Nothing in particular."


# -- a guide, step by step ------------------------------------------------------------------------------------------------------

_MAKE = (r"(?:build|assemble|fix|repair|replace|change|swap|install|mount|hang|attach|remove|clean|unclog|unblock|open up|take apart|put together|disassemble|wire|solder|"
         r"glue|sew|sharpen|tighten|adjust|bleed|drill|paint|make|set up|fold|tie|bake|cook)")
_NOT_HANDS = re.compile(r"\b(?:code|coding|program|programming|script|function|bug|class|website|app|game|level|mod|shader|essay|letter|email|e-mail|text|sentence|poem|story|song|playlist|"
                        r"speech|cv|resume|presentation|password|account|settings?|schedule|plan|budget|list|appointment|decision|mind|habits?|sleep|money|friends?|relationship|names?|"
                        r"homework|equation|spreadsheet|language|topic|subject|volume|lights?|channel|rule|reminder|alarm|timer|network|wi-?fi|server|database|model|render|build error)\b")


@early(r"(?:guide|walk|take|talk|lead) me (?:through|step by step through) (?P<wish>.+?)(?:,? step by step)?", r"(?:show me |explain |tell me )?how (?:do i|do you|do we|can i|should i|to) (?P<wish>.+?),? step by step",
       r"(?:give me )?(?:the )?step by step (?:instructions |guide |help )?(?:for |on |to |how (?:do i|to) )+(?P<wish>.+)", rf"help me (?:to )?(?P<hands>{_MAKE} .+?)(?:,? step by step)?", claude=True)
def _guide(self, voice, wish=None, hands=None):
    guide = self.tools.guide
    if guide is None or hands and _NOT_HANDS.search(hands) or re.match(r"(?:the |my )?(?:day|week|calendar|news|plans?|schedule)\b", wish or ""):
        return None
    self._may_change(voice)
    if not (self.brain and self.brain.available):
        return SETUP_HINT
    wish, frame = as_said(self, wish or hands), None
    if re.search(r"\b(?:this|these|that|those)\b", wish, re.I) and not self.store.ghost:
        view = self._best_view()
        frame = without_faces(self.house, view) if view is not None else None
    done, late, said = threading.Event(), threading.Event(), []

    def work():
        try:
            words = guide.begin(wish, frame)
            said.append(words + _may_i_look(self))
        except CheddarError as error:
            said.append(str(error))
        except Exception:
            log.exception("writing a guide failed")
            said.append("Something went wrong while I wrote the steps. Try again.")
        done.set()
        if late.is_set():
            self.tools.guide_says(said[0])
    threading.Thread(target=work, name="writing a guide", daemon=True).start()
    if not done.wait(PATIENCE):
        late.set()
        if not said:
            return "One moment, I'm writing down the steps."
    return said[0]


PATIENCE = 6        # seconds to wait for the steps before saying that they take a moment


def _waiting_for_an_answer(self):
    """Then another question would get the "yes" that belongs to the first."""
    return bool(self.pending and time.time() < self.pending[1])


def _may_i_look(self):
    """Asked once, when there is a camera."""
    guide = self.tools.guide
    if guide.looking is not None or not self._can_look() or _waiting_for_an_answer(self):
        return ""

    def choose(yes):
        self.store.set_state("guide looks", yes)
        return "Okay. Say next when you're ready."
    return " " + ask(self, "Shall I look along, and send Claude a picture when a step looks done?", lambda: choose(True), lambda: choose(False), seconds=120).text


def _guiding(self):
    """The guide, if "next" and the like are about it: music has to wait while it's being used."""
    guide = self.tools.guide
    return guide if guide and guide.active and (guide.fresh or not (self.hands and self.hands.playing_since)) else None


@early(r"(?:next|next step|(?:go )?on to the next(?: step| one)?|go on|move on|continue|carry on|(?:what is|and) next|what now|(?:i(?:'m| am)|we(?:'re| are)|that is|it is|all) (?:done|finished|ready)|done|finished|ready|"
       r"(?:i )?(?:did|got|have) (?:it|that)|skip (?:this |that |the )?step|(?P<song>next song))(?: next)?")
def _next_step(self, voice, song=None):
    guide, workout = _guiding(self), self.coach and self.coach.workout
    if not guide or re.search(r"done|finished", self._said, re.I) and workout and workout.active or song and text.bare(self._said) != "επομενο":
        return None         # one Greek word means "next" and "next song"
    return guide.go()


@early(r"(?:go )?(?:back|one back|back one(?: step)?|to the previous(?: step| one)?)|(?:the )?(?:previous|last)(?: step| one)?|(?:the )?step before(?: that)?|(?P<song>previous song)")
def _step_back(self, voice, song=None):
    guide = _guiding(self)
    return guide.go(-1) if guide and (not song or text.bare(self._said) == "προηγουμενο") else None


@early(rf"(?:go (?:back )?to |jump to |read |show me |what is )?(?:the )?step (?:number )?(?P<n>{when.N})")
def _step(self, voice, n):
    guide, at = _guiding(self), when.count(n)
    if not guide:
        return None
    steps = len(guide.row["steps"])
    return guide.go(to=at - 1) if 1 <= at <= steps else f"There are {text.pluralize(steps, 'step')}."


@early(r"(?:repeat|say)(?: (?:it|that|this|the step))?(?: again| once more)?|again|once more|what|pardon|sorry|what did you say|what was that(?: again)?|come again|(?:what|which) step (?:am i|are we)(?: at| on)?|where (?:was i|were we|am i)|"
       r"what (?:is|was) (?:the|this|that) step(?: again)?")
def _repeat_step(self, voice):
    guide = _guiding(self)
    return guide.repeat() if guide else None


@early(r"wait|hold on|hang on|(?:just )?(?:one|a) (?:moment|second|minute|sec)|give me (?:a|one) (?:moment|second|minute|sec)|(?:wait|hold on) (?:a|one) (?:moment|second|minute|sec)|pause (?:the )?(?:guide|steps)|not yet|not finished yet")
def _wait(self, voice):
    guide = _guiding(self)
    return guide.wait() if guide else None


@early(r"what (?:tools |parts |things )?(?:do i|will i|do we) need(?: again| for (?:this|that|it))?|(?:which|what) tools(?: (?:do i need|are there))?")
def _tools_needed(self, voice):
    guide = _guiding(self)
    return guide.tools() if guide else None


@early(r"how (?:many|much)(?: more)?(?: steps?)?(?: (?:is|are))?(?: (?:left|to go|there|remaining))+|how many (?:more )?steps(?: (?:are there|do i have))?|how far (?:am i|are we)|(?:am i|are we) (?:nearly |almost )?(?:done|there|finished)(?: yet)?")
def _steps_left(self, voice):
    guide = _guiding(self)
    return guide.left() if guide else None


@early(r"what (?:should|does|will) (?:it|that|this) look like(?: (?:when|once) .+)?|how do i know (?:when|if|that) .*(?:done|finished|right|ready)")
def _how_it_looks(self, voice):
    guide = _guiding(self)
    return guide.finished_looks_like() if guide else None


@early(r"is (?:this|that|it) (?:right|correct|okay|ok|good|fine)(?: (?:so|like this|like that))?|(?:did|have) i (?:do|done) (?:it|this|that) (?:right|correctly|well)|check (?:it|this|that|my work)|does (?:this|that|it) look (?:right|okay|ok|good|correct)|look at (?:it|this)")
def _is_it_right(self, voice):
    guide = _guiding(self)
    if not guide:
        return None
    if not (self.brain and self.brain.available):
        return SETUP_HINT
    return guide.look_now()


@early(r"(?:stop|end|close|quit|exit|cancel|leave|finish) (?:the |this |my )?(?:guide|instructions|steps|repair)|stop guiding(?: me)?|i give up")
def _stop_guide(self, voice):
    guide = self.tools.guide
    return guide.close() if guide and guide.active else None


@early(r"(?:continue|resume|open|start|reopen|go back to|back to|carry on)(?: with)? (?:the |my |our )?(?:last )?(?:guide|steps|instructions|repair)(?: again)?")
def _reopen_guide(self, voice):
    return self.tools.guide.reopen() if self.tools.guide else None


@early(r"(?P<no>stop looking along|don't look along|do not look along)|look along(?: with me| through the camera)?")
def _look_along(self, voice, no=None):
    guide = self.tools.guide
    if guide is None:
        return None
    self._may_change(voice)
    self.store.set_state("guide looks", not no)
    return "Okay." if no else "Okay, I'll look when your hands come to rest."


# -- fell asleep ---------------------------------------------------------------------------------------------------------------------

_ASLEEP = r"(?:when|if|once|whether|that|as soon as) i(?:'m| am|'ve| have)? (?:fall(?:en)?|fell|falling|doze off|dozed off|asleep|sleeping|nod off)(?: (?:asleep|off))?"
_OFF = (r"(?:turn|switch|shut) (?:it all |everything |all |the (?:tv|lights|music)(?:(?:,| and|, and) (?:the )?(?:tv|lights|music))* )?off(?: (?:everything|it all|all|the (?:tv|lights|music)(?:(?:,| and|, and) (?:the )?(?:tv|lights|music))*))?")


@early(rf"(?P<no>(?:don't|do not|stop|never) )?(?:{_OFF.replace('turn|switch|shut', 'turn(?:ing)?|switch(?:ing)?|shut(?:ting)?')}|notic(?:e|ing)|watch(?:ing)?|check(?:ing)?|look(?:ing)?|see(?:ing)?)(?: out)?(?: for)? {_ASLEEP}",
       rf"{_ASLEEP},? (?P<no2>don't |do not )?{_OFF}")
def _asleep(self, voice, no=None, no2=None):
    if self.tools.dozing is None:
        return None
    self._may_change(voice)
    on = not (no or no2)
    if on and not self.house:
        return "I need a camera for that."
    self.store.set_state("notice sleep", on)
    return "Okay. I'll ask once if you're awake, then turn off what is on." if on else "Okay, I won't."


@early(rf"(?:(?:yes|yeah|yep|no|nope|hey),? )?i(?:'m| am) (?:still )?(?:up|awake|here|not (?:asleep|sleeping))(?: still)?|(?:no,? )?i (?:wasn't|was not) (?:asleep|sleeping)|{YES}|no|nope")
def _awake(self, voice):
    dozing = self.tools.dozing
    if not dozing or not dozing.asked and self.tools.medicine.asking and not re.search(r"\b(?:up|awake|sleep\w*|asleep)\b", self._said, re.I) or not (dozing.awake() or time.time() - dozing.awake_at < 90):
        return None
    if re.search(r"\bno\b|\bwas\b|wasn't", self._said, re.I) and self.store.get_state("dozed"):
        return dozing.turn_back_on()
    return "Okay."


@early(r"(?:turn|switch|put) (?:it|them|everything|all|it all|that|all of it)(?: all)? (?:back on|on again)(?: again)?")
def _back_on(self, voice):
    return self.tools.dozing.turn_back_on() if self.tools.dozing else None


# -- medicine --------------------------------------------------------------------------------------------------------------------------

_AGAIN = r"(?: (?:already|yet|today|just now|this (?:morning|afternoon|evening)|tonight|now))*"


def _who(self, voice):
    """Whose medicine it is about: "" for the owner, else the name that belongs to the voice."""
    self._known_voice(voice, "talk about medicine")
    owner = self.store.get_state("owner", "")
    if voice is None or voice.pressed or not voice.name or text.same_exact(voice.name, owner) or not owner and voice.tier == "bypass":
        return ""
    return text.capitalize(voice.name)


@early(r"i(?: have to| need to| must| should| always|'ve got to| have got to)? take (?P<words>.+)", r"add (?:a |my |the )?(?:medicine|medication|pill|vitamin)s?:? (?P<words>.+)")
def _i_take(self, voice, words):
    asked = understand(words) if self.tools.medicine else None
    if not asked:
        return None
    known = is_medicine(asked["name"]) or normalise(self._said).startswith("add ")
    if not (asked["often"] or known and asked["times"]) or not known and not asked["times"]:
        return None
    who, name = _who(self, voice), as_said(self, asked["name"])[:60]
    self._may_change(voice)
    if self.store.ghost:
        raise GhostModeError
    add = lambda times: self.tools.medicine.add(name, times, asked["amount"], asked["days"], who)
    if asked["times"]:
        return add(asked["times"]) if known else ask(self, f"Is {name} a medicine?", lambda: add(asked["times"]))

    def at(said):
        found = understand("x at " + re.sub(r"^(?:at|around) ", "", normalise(said)))
        if not found or not found["times"]:
            return None
        self.pending = None
        return add(found["times"])
    return ask(self, "At what time?", lambda: "Say it with the time, for example: at 9.", raw=at)


@early(rf"i(?:'ve| have)?(?: already| just)? (?:took|taken|had|swallowed) (?P<name>.+?){_AGAIN}")
def _i_took(self, voice, name):
    return _told(self, voice, "taken", name)


@early(r"(?:i(?:'ll| will|'m going to| am going to|'m| am)? )?(?:skip(?:ping|ped)?|not (?:taking|going to take)|won't take) (?P<name>.+?)(?: (?:today|this time|tonight|this (?:morning|evening)|for (?:today|now)))*")
def _i_skip(self, voice, name):
    if ANY.fullmatch(name) and not (self.tools.medicine and (self.tools.medicine.asking or "today" in self._said.lower())):
        return None         # "skip it" is about a song
    return _told(self, voice, "skipped", name)


def _told(self, voice, how, name):
    medicine = self.tools.medicine
    name = re.sub(rf"^{when.N} ", "", text.strip_article(name))
    if not medicine or not medicine.rows() or not ANY.fullmatch(name) and not any(medicine.named(name, m["who"]) for m in medicine.rows()):
        return None
    who = _who(self, voice)
    self._may_change(voice)
    return medicine.answer(who, how, name)


@early(rf"(?P<yes>{YES})(?:,? i (?:did|have|took (?:it|them)))?|i did|no(?:pe)?(?:,? (?:i didn't|not yet|i haven't))?|not yet|i didn't(?: take (?:it|them)(?: yet)?)?|i forgot|later")
def _yes_or_no(self, voice, yes=None):
    medicine = self.tools.medicine
    if not medicine or not medicine.asking:
        return None
    if voice is not None and voice.embedding is None and not voice.tier and self.store.people():
        return "That was too short for me to know your voice. Say it longer: I took my medicine."
    who = _who(self, voice)
    return medicine.answer(who, "taken", asked=True) if yes or normalise(self._said) == "i did" else medicine.not_yet(who)


@early(rf"(?:did|have) i (?:already )?(?:take|taken|took|had|have|skip|skipped) (?P<name>.+?){_AGAIN}")
def _did_i_take(self, voice, name):
    medicine, name = self.tools.medicine, text.strip_article(name)
    if not medicine or not (is_medicine(name) or ANY.fullmatch(name) and medicine.asking or any(medicine.named(name, m["who"]) for m in medicine.rows() if not ANY.fullmatch(name))):
        return None
    who = _who(self, voice)
    return medicine.today(who, name) or f"I don't know about {'that' if ANY.fullmatch(name) else f'your {name}'}. Say, for example: I take vitamin D every morning at 9."


@early(r"(?:what|which)(?: (?:medicines?|medications?|pills|vitamins|meds|tablets))?(?: is| are)? (?:do i (?:have to |need to |still have to )?take|my (?:medicines?|medications?|pills|vitamins|meds|tablets))(?: today| every day)?",
       r"when (?:do|should|must) i (?:have to |need to )?take (?P<name>.+)")
def _what_i_take(self, voice, name=None):
    medicine, name = self.tools.medicine, text.strip_article(name or "")
    if not medicine or name and not (is_medicine(name) or any(medicine.named(name, m["who"]) for m in medicine.rows())) or not name and not is_medicine(self._said) and not medicine.rows():
        return None
    rows = medicine.named(name, _who(self, voice))
    days = lambda m: f" on {text.join([when.DAYS[d].capitalize() for d in m['days']])}" if m["days"] else ""
    listed = [f"{medicine.called(m)[5:]} at {spoken(m['times'])}{days(m)}" for m in rows if m["times"]]
    return text.capitalize("; ".join(listed)) + "." if listed else "You haven't told me. Say, for example: I take vitamin D every morning at 9."


@early(r"(?:stop reminding me|don't remind me|do not remind me|stop asking me|stop asking)(?: any ?more)? (?:about|of|to take) (?P<name>.+?)(?: any ?more)?", r"i(?: don't| do not|'ve stopped| have stopped| stopped) (?:take|taking) (?P<name2>.+?)(?: any ?more)?")
def _no_more(self, voice, name=None, name2=None):
    medicine = self.tools.medicine
    if not medicine or not any(medicine.named(name or name2, m["who"]) for m in medicine.rows()):
        return None
    rows = medicine.named(name or name2, _who(self, voice))
    self._may_change(voice)
    for m in rows:
        medicine.shelf.change(m["id"], times=[])
    return "Okay, no more reminders about " + text.join(["your " + m["name"] for m in rows]) + "." if rows else None


@early(r"(?:should|can|could|may|must|shall|is it (?:okay|ok|safe|fine|bad|dangerous) (?:to|if)|what if|what happens if)(?: i)?(?: i)? (?:take|have|took) (?P<more>.+)", r"how (?:many|much)(?: of)? (?P<name>.+?) (?:can|should|may|could|do|must) i (?:take|have)(?P<rest> .+)?",
       r"i (?:forgot|missed) (?:to take )?(?P<missed>.+?)(?:,? (?:so )?(?:should|can|what|do) .+)")
def _dose(self, voice, more="", name="", rest="", missed=""):
    """How much to take is for somebody who knows about it. Not for me, and not for Claude."""
    said, medicine = more or name or missed, self.tools.medicine
    again = re.search(r"\b(?:again|another|more|twice|double|second|two|both|extra|instead|together)\b", more or "") or name or missed
    mine = medicine and any(m["name"].lower() in said for m in medicine.rows())
    lately = medicine and re.match(r"(?:it|them|that|one|another(?: one)?)\b", more or "") and medicine.lately
    return "I can't judge that. Ask a pharmacist." if again and (is_medicine(said) or mine or lately) else None


# -- what they need ------------------------------------------------------------------------------------------------------------------------


def _softly(kit, words):
    """Quietly, so that it wakes nobody."""
    voice = kit.voice()
    if voice is None or voice.quiet or voice.mouth is None:
        return kit.announce(words)
    kit.note(f"cheddar: {words}")
    samples, rate = voice.mouth.say(words)
    voice.play(samples * 0.35, rate)


def add(a, kit):
    from .dozing import Dozing
    from .guide import Guide
    from .lookout import Lookout
    from .medicine import Medicine
    routines = a.routines

    def question(words, yes, no):
        if not _waiting_for_an_answer(a):
            ask(a, words, yes, no)
            kit.announce(words)

    def busy():
        return bool(a.calls and a.calls.call or kit.playing() or routines and routines.ringing)

    a.tools.guide_says = kit.announce
    a.tools.lookout = Lookout(a.store, a.house, a.brain, kit.announce, lambda words: kit.alert(words, "tools#watches"), kit.quiet)
    a.tools.guide = Guide(a.store, a.house, a.brain, kit.announce, question)
    a.tools.medicine = Medicine(a.store, kit.announce, lambda words: kit.alert(words, "tools#medicine"),
                                away=lambda: bool(kit.playing() or routines and routines.home is False))
    parts = [a.tools.lookout, a.tools.guide, a.tools.medicine]
    if a.house and a.hands:
        a.tools.dozing = Dozing(a.store, a.house, a.hands, lambda words: _softly(kit, a.in_my_language(words)),
                                lambda words: kit.note(f"cheddar: {a.in_my_language(words)}"), busy, lambda: routines.last_asked if routines else 0.0)
        parts.append(a.tools.dozing)
    return parts


def forget(a):
    if a.tools.lookout is None:
        return
    a.tools.lookout.stop_watching()
    a.tools.guide.forget()
    a.tools.medicine.forget()
    a.store.set_state("dozed", None)


ROUTES[:0] = EARLY
