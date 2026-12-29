"""What is about games and making them: a hint without spoilers, a game night with a friend, "two more games", building a Unity game at night, and
setups of the desk."""

import re
from datetime import datetime, timedelta

from . import CheddarError, atdesk, ingame, nearby, pc, steps, text, tools, when
from .commands import ROUTES, normalise
from .counting import Counting
from .desks import Desks
from .gamenight import GameNight
from .hints import SOLUTION, Hints
from .nightbuild import NightBuild

EARLY, early = tools.sentences()


def add(a, kit):
    private = steps.private(a.screens)
    computer = a.hands.computer if a.hands else pc.Computer()

    def aloud(words):
        """What was asked for comes through during a game as well."""
        voice = kit.voice()
        if not kit.playing() or voice is None or voice.quiet:
            return kit.announce(words)
        kit.note(f"cheddar: {words}")
        voice.speak(a.in_my_language(words))

    def busy():
        return bool(a.gaming and a.gaming.playing or a.calls and a.calls.call)

    def explained(trouble):
        return a.unity.ask(trouble, "") if a.unity and a.unity.ask else ""

    sight = ingame.Sight(private)
    a.tools.hints = Hints(a.store, a.brain, sight)
    a.tools.counting = Counting(a.store, sight, aloud, lambda: bool(a.gaming and a.gaming.playing))
    a.tools.desks = Desks(a.store, computer, private, kit.announce, kit.playing)
    a.tools.nightbuild = NightBuild(a.store, computer, kit.announce, busy, kit.quiet, explained)
    a.tools.gamenight = GameNight(a, kit, lambda *asked, **more: tools.offer(a, kit, *asked, **more), aloud)
    return [a.tools.counting, a.tools.desks, a.tools.nightbuild, a.tools.gamenight]


def forget(a):
    """The shelves are emptied with everything else."""
    if a.tools.hints:
        a.tools.hints.forget()
        a.tools.counting.end()
        a.tools.counting.unlearn()
        a.tools.nightbuild.forget()


def _part(self, name):
    found = getattr(self.tools, name)
    if found is None:
        raise CheddarError("I can't do that in this mode.")
    return found


# -- a hint -------------------------------------------------------------------------------------------------------------------------------------------

_HERE = r"(?: here| (?:in|with|on|at) this (?:game|level|puzzle|boss|part|room|place|fight)| with (?:him|her|it|them))?"


def _hint(self, voice, step=None, asked=None):
    """None unless a game is in front: then it's about something else."""
    hints = self.tools.hints
    window = hints and hints.sight.game()
    if not window:
        return None
    self._need_owner(voice, "look at your game")
    asked = asked or self._said.strip()
    if hints.agreed is False:
        return "Hints are switched off. You can switch them on on the Tools page."
    if hints.agreed or ingame.against_others(window):
        return hints.hint(window, asked, step)

    def agree(yes):
        self.store.set_state("hints", yes)
        return hints.hint(window, asked, step) if yes else "Okay, no hints."
    return atdesk.ask(self, "For a hint I send a picture of the game to Claude. Is that okay?", lambda: agree(True), lambda: agree(False))


@early(rf"(?:help,? )?i(?:'m| am) (?:really |so |totally |completely |still )?(?:stuck|lost){_HERE}(?: again)?", r"(?:(?:can i (?:have|get)|give me|i (?:need|want|could use)|do you have|is there|got) )?(?:an?|any|some)(?: small| little| tiny)? hints?",
       r"hint", rf"what (?:do i do|should i do|am i supposed to do|do i need to do|next){_HERE}(?: next)?", r"where (?:do|should) i (?:go|look)(?: next| here| from here)?",
       r"how (?:do|can|should) i (?:beat|get past|get through|get out of|solve|kill|defeat|cross|reach|unlock|pass|survive|win) .+")
def _stuck(self, voice):
    return _hint(self, voice)


@early(r"(?:give me |can i have |i need )?(?:another|one more|a (?:better|clearer|bigger|second))(?: hint| one)", r"(?:i )?(?:still )?(?:don't|do not) (?:get|understand) (?:it|that)", r"that (?:didn't|doesn't|did not|does not) help(?: me)?",
       r"more help", r"be (?:a bit |a little )?(?:clearer|more specific)")
def _another_hint(self, voice):
    window = self.tools.hints and self.tools.hints.sight.game()
    return _hint(self, voice, "more", "Another hint, please.") if window and self.tools.hints.spot(window) else None


@early(r"(?:okay |ok )?just tell me(?: (?:what to do|how|the (?:solution|answer)))?", r"(?:just )?(?:(?:tell|give|show) me )?the (?:solution|answer)", r"what is the (?:solution|answer)", r"(?:just )?spoil it(?: for me)?", r"i give up")
def _solution(self, voice):
    window = self.tools.hints and self.tools.hints.sight.game()
    return _hint(self, voice, SOLUTION, "Just tell me the solution.") if window and self.tools.hints.spot(window) else None


# -- two more games -----------------------------------------------------------------------------------------------------------------------------------------

_MATCH = r"(?:games?|match(?:es)?)"
_STOP = r"(?:,? (?:and |but )?(?:then|after that|that is it|that is all)\b.*|,? and (?:i(?:'m| am| will|'ll)? |we(?:'re| are)? )?(?:stop|go to (?:bed|sleep)|(?:am )?(?:done|finished)).*)"


def _in_a_game(self):
    return bool(self.gaming and self.gaming.playing or self.tools.counting.sight.game())


@early(rf"(?:okay,? |ok,? )?(?:just |only |i(?:'ll| will)? (?:just )?play )?(?P<n>{when.N}) more {_MATCH}(?P<stop>{_STOP})?", rf"(?:okay,? |ok,? )?(?:just |only |i(?:'ll| will)? (?:just )?play )?(?P<n>{when.N}) {_MATCH}(?P<stop>{_STOP})", claude=True)
def _more_games(self, voice, n, stop=None):
    counting = self.tools.counting
    count = when.count(n)
    # "One more game" may be about cards. Two of them, or stopping after it, is a plan.
    return counting.begin(count) if counting and (stop or count > 1 or _in_a_game(self)) else None


@early(rf"(?:okay,? |ok,? )?(?:(?:this|that|it) is |this will be )?(?:my |the |our )?(?:very )?last (?:{_MATCH}|one)(?P<stop>{_STOP})?(?: for (?:today|tonight|me))?")
def _last_game(self, voice, stop=None):
    return self.tools.counting.begin(1) if self.tools.counting and _in_a_game(self) else None


@early(rf"how many (?:more )?{_MATCH}(?: are| do i have| have i got| can i)?(?: still)? (?:left|to go|play)", rf"how many more {_MATCH}", claude=True)
def _games_left(self, voice):
    if not self.tools.counting:
        return None
    left = self.tools.counting.left()
    return "I'm not counting your games. Say: two more games." if left is None else "None. That was the last one." if left <= 0 else f"{text.capitalize(text.number(left))}."


@early(rf"(?:never mind|forget(?: about)?|stop counting|don't count|quit counting) (?:the |my |our )?{_MATCH}", r"(?:okay,? )?i(?:'ll| will) (?:just )?keep playing", r"stop counting")
def _uncounted(self, voice):
    return "Okay." if self.tools.counting and self.tools.counting.end() else None


@early(rf"(?:and )?that (?:was|is) (?:one|another(?: one)?|a {_MATCH}|the end)", rf"(?:that|this|the) (?:{_MATCH}|one) is (?:over|done|finished)", r"(?:that is )?(?:another |one )(?:one )?(?:done|down)", rf"count (?:that|this)(?: (?:{_MATCH}|one))?")
def _that_was_one(self, voice):
    return self.tools.counting and self.tools.counting.one()


@early(rf"(?:no,? )?that (?:wasn't|was not) (?:one|(?:a |the end of a )?{_MATCH})", rf"(?:don't count that(?: one)?|that (?:one |{_MATCH} )?(?:doesn't|didn't|does not|did not) count)")
def _not_one(self, voice):
    return self.tools.counting and self.tools.counting.back()


# -- a game night -----------------------------------------------------------------------------------------------------------------------------------------------

_NIGHT = r"(?:game|gaming|games) (?:night|evening)"
_ME = r"(?:me|i|us|myself)"


def _night(self):
    if self.friends is None:
        raise CheddarError("I can't do that in this mode.")
    return nearby._friends_on(self, self.tools.gamenight)


def _player(self, name):
    """The friend that is meant. Without a name it's the only one, or the only one that I do things together with."""
    friends = self.friends.link.friends()
    if not name:
        together = [f for f in friends if f["share"]["together"]] or friends
        if len(together) == 1:
            return together[0]
        raise CheddarError(f"With whom? I know {text.join(f['name'] for f in friends[:6])}.")
    found = self._friend(name)
    if not found:
        raise CheddarError(f"I'm not linked with a Cheddar of {text.capitalize(name)}.")
    return found


def _timed(words, usual):
    """("fame to play valheim", moment or None): a day and a time at the end belong to the evening, so 9 is 9 PM. `usual`: "21:00", for a day without a time."""
    found = next(((then, rest) for then, rest in when.split(words) if isinstance(then, datetime) and words.startswith(rest)), None)
    if not found:
        return words, None
    then, rest = found
    said = words[len(rest):]
    if not re.search(rf"\b(?:at|by) |{when.CLOCK}", re.sub(rf"\b{when.ONE_DAY}\b", "", said)):
        hour, minute = map(int, usual.split(":"))
        then = then.replace(hour=hour, minute=minute, second=0, microsecond=0)
    elif then.hour < 12 and not re.search(r"\b(?:a\.? ?m\.?|morning|midnight|noon|midday)\b", said):
        then += timedelta(hours=12)
        if then - timedelta(days=1) > datetime.now() and not re.search(when.ONE_DAY, said):
            then -= timedelta(days=1)
    return rest, then.timestamp()


@early(rf"(?:plan|organi[sz]e|arrange|set up|schedule|make|have|do) (?:a |an |another |the |our |next )?{_NIGHT}(?: with (?P<rest>.+))?", claude=True)
def _plan_night(self, voice, rest=None):
    night = _night(self)
    self._known_voice(voice, "plan something with your friends")
    words, at = _timed(rest or "", night.at)
    who = re.fullmatch(r"(?P<name>.+?)(?:,? (?:to play|for|playing|and play|in) (?P<game>.+))?", words)
    name, game = (who["name"], who["game"]) if who else ("", None)
    return night.plan(_player(self, name), _game(self, game), at)


@early(rf"(?:find|pick|look for|choose) (?:an? |the next )?(?:free |good )?(?:evening|night|day) (?:for|when) (?:(?P<name>.+?) and {_ME}|(?:me|us) and (?P<name2>.+?)|us)(?: both)?(?: (?:to|can) play(?: (?P<game>.+))?)?",
       r"(?:find|pick|look for|choose) (?:an? |the next )?(?:free |good )?(?:evening|night|day) (?:to play|for) (?P<game>.+?) with (?P<name>.+)",
       r"ask (?P<name>.+?) (?:if|whether) (?:he|she|they) (?:wants?|would like|(?:has|have) time|can|feels? like)(?: to)? (?:play(?:ing)?) (?P<game>.+)", claude=True)
def _find_evening(self, voice, name=None, game=None, name2=None):
    night = _night(self)
    self._known_voice(voice, "plan something with your friends")
    game, at = _timed(game or "", night.at)
    if game and not at:
        name, at = _timed(name or "", night.at)
    return night.plan(_player(self, name or name2), _game(self, game), at)


def _game(self, words):
    """The name of a game the way it's written, if I have it here."""
    words = re.sub(r"^(?:some|the game|a game of|a round of) ", "", (words or "").strip())
    if not words or re.fullmatch(r"(?:together|something|a game|games|online|with us)", words):
        return ""
    found = self.hands and pc.closest(words, self.hands.computer.programs(), lambda p: p.name, least=0.75)[0]
    return found.name if found else text.capitalize(atdesk.as_said(self, words))


@early(r"when are we (?:both |all )?free(?: (?:to play|together))?(?: .+)?", rf"when (?:are|can) (?:(?P<name>[^\W\d]+) and {_ME}|me and (?P<name2>[^\W\d]+)) (?:both )?(?:free|play)(?: .+)?",
       r"(?:which|what) evenings? (?:are we both free|do we both have time|suits? us both)", claude=True)
def _both_free(self, voice, name=None, name2=None):
    night = _night(self)
    self._known_voice(voice, "say when you are free")
    return night.both_free(_player(self, name or name2))


def _planned(self, name=None):
    """(the part, the next game night or a sentence that there is none)."""
    night = _night(self)
    row = night.next(_player(self, name)["id"] if name else None)
    if not row:
        raise CheddarError("There is no game night planned.")
    return night, row


@early(rf"when is (?:the |our |my )?(?:next )?{_NIGHT}(?: with (?P<name>.+))?", rf"(?:is there|do (?:i|we) have) (?:a |any )?{_NIGHT}(?: planned| with (?P<name>.+))?", claude=True)
def _when_night(self, voice, name=None):
    self._known_voice(voice, "say what you planned")
    night, row = _planned(self, name)
    return night.words(row)


@early(rf"(?:cancel|call off|delete|forget(?: about)?|drop) (?:the |our |my )?(?:next )?{_NIGHT}(?: with (?P<name>.+))?")
def _cancel_night(self, voice, name=None):
    self._may_change(voice)
    night, row = _planned(self, name)
    return night.cancel(row)


@early(rf"(?:say |tell them |tell (?:him|her) )?(?P<yes>yes|no) to (?:the |that )?{_NIGHT}", rf"(?P<yes>accept|decline) (?:the |that )?{_NIGHT}", rf"i(?: can|'ll| will)? (?P<yes>make|come to|be at|can't make|cannot make) (?:the |that )?{_NIGHT}")
def _answer_night(self, voice, yes):
    self._may_change(voice)
    night = _night(self)
    row = next((r for r in night.rows() if r["state"] == "asked" and not r["mine"]), None)
    return night.answer(row, yes not in ("no", "decline", "can't make", "cannot make")) if row else "Nobody asked for one."


@early(rf"(?:start|begin) (?:the |our )?{_NIGHT}")
def _start_night(self, voice):
    self._known_voice(voice, "call your friends")
    night, row = _planned(self)
    if row["state"] != "yes" or row["when"] - night.clock() > 3600:
        return night.words(row)
    return night.begin(row)


# -- a build at night -----------------------------------------------------------------------------------------------------------------------------------------------------

_NIGHTLY = r"(?P<how>tonight|overnight|this night|during the night|while (?:i(?:'m| am) asleep|i sleep)|every night|each night|at night|nightly)"
_BUILD = r"(?:(?:the|my|our|last night's|that|tonight's|the night) )?(?:nightly |night )?builds?"


@early(rf"(?:build|compile|make (?:a |an? new )?build of) (?P<name>.+?) {_NIGHTLY}", rf"{_NIGHTLY},? (?:build|compile) (?P<name>.+)", claude=True)
def _build_tonight(self, voice, name, how):
    builds = self.tools.nightbuild
    if builds is None:
        return None
    mine = re.fullmatch(r"(?:it|this|my|the|our|this|that)?(?: ?(?:last|current|unity))*(?: ?(?:game|project))?", name)
    if not mine and not builds.computer.unity_projects():
        return None         # "build my shelf tonight"
    found = builds.project("" if mine else re.sub(r"^(?:the|my|our) | (?:game|project)$", "", name))
    if not found:
        return None
    self._may_change(voice)
    return builds.plan(*found, every=how in ("every night", "each night", "at night", "nightly"))


@early(rf"did {_BUILD} (?:work|succeed|break|fail|finish|go well|go through)(?: last night| tonight)?", rf"(?:how did {_BUILD} go|how was {_BUILD}|is {_BUILD} (?:done|finished|ready|okay|ok|broken)|what about {_BUILD})(?: last night)?", claude=True)
def _build_worked(self, voice):
    builds = self.tools.nightbuild
    if builds is None or not (builds.results() or builds.jobs()):
        return None
    last = builds.results()[0]["at"] if builds.results() else 0
    if self.unity and self.unity.built and self.unity.built[1] > last and not builds.now:
        return None         # they built it themselves since then
    return builds.last()


@early(r"(?:stop|quit|no more) (?:building|builds)(?P<name> .+?)? (?:at night|every night|tonight|overnight)", rf"(?:cancel|stop|forget) {_BUILD}(?: at night| tonight)?", r"don't build(?P<name> .+?)? (?:at night|tonight|any ?more|every night)")
def _no_build(self, voice, name=None):
    builds = self.tools.nightbuild
    if builds is None or not builds.jobs() and not builds.now:
        return None
    self._may_change(voice)
    name = re.sub(r"^(?:it|(?:the|my|our)(?: (?:game|project))?) ?", "", (name or "").strip())
    row = pc.closest(name, builds.jobs(), lambda j: j["name"], least=0.75)[0] if name else None
    return "Okay, no more builds at night." if builds.cancel(row and row["path"]) else None


# -- setups of the desk -----------------------------------------------------------------------------------------------------------------------------------------------------

_SETUP = r"(?:setup|set up|layout)"
_DESK = rf"(?:desk(?:top)?|windows|{_SETUP}|(?:window|screen|desk) (?:layout|{_SETUP}))"


@early(rf"(?:remember|save|store|keep) (?:this|my|the|how my|these|where my) {_DESK}(?: is| are)?(?: now| arranged| placed)?(?: as (?:my |the |a )?(?P<name>.+?)(?: {_SETUP})?)?",
       rf"(?:remember|save|store|keep) this as (?:my |the |a )?(?P<name>.+?) {_SETUP}", rf"(?:call|name) this (?:desk|{_SETUP}) (?P<name>.+?)(?: {_SETUP})?")
def _keep_desk(self, voice, name=None):
    desks = _part(self, "desks")
    self._need_owner(voice, "look at your windows")

    def named(words):
        return desks.remember(atdesk.as_said(self, words))
    if name:
        return named(name)

    def raw(said):
        words = re.sub(rf"^(?:call it |as )?(?:my |the )?|(?: {_SETUP})?$", "", normalise(said))
        if not words or re.fullmatch(atdesk.NO + ".*", words):
            return None
        self.pending = None
        return named(words)
    return atdesk.ask(self, "What shall I call it?", lambda: "Say a name, such as streaming.", raw=raw)


@early(rf"(?P<whole>.+ {_SETUP}|(?:set up|setup|get|prepare) .+)", claude=True)
def _use_desk(self, voice, whole):
    desks = self.tools.desks
    row = desks and desks.meant(whole)
    if not row:
        asked = desks and re.fullmatch(r"(?:set up|setup) (?:my|the) desk(?: for (?P<name>.+))?", whole)
        if not asked:
            return None
        rows = desks.rows()
        if asked["name"] or not rows:
            desks.need(asked["name"] or "streaming")       # says what I know
        if len(rows) > 1:
            return f"Which one: {' or '.join(r['name'] for r in rows[:6])}?"
        row = rows[0]
    self._need_owner(voice, "set up your desk")
    desks.begin(row)
    return f"Here is your {row['name']} setup."


@early(r"(?:what|which)(?: desk| window)? (?:setups|set ups|layouts|desks) (?:do i have|do you (?:know|have)|are there|have you (?:got|learned|remembered)|did (?:i|you) (?:save|remember|make))", r"(?:list|show me|tell me) (?:my|the|all)(?: desk| window)? (?:setups|set ups|layouts)", claude=True)
def _desks(self, voice):
    self._known_voice(voice, "say that")
    rows = _part(self, "desks").rows()
    return f"{text.capitalize(text.join(r['name'] for r in rows[:8]))}." if rows else "None yet. Put your windows where you want them and say: remember this desk as streaming setup."


@early(rf"(?:forget|delete|remove) (?:my |the )?(?P<name>.+?) (?:desk )?{_SETUP}")
def _forget_desk(self, voice, name):
    desks = _part(self, "desks")
    row = desks.need(name)
    self._need_owner(voice, "forget that")

    def yes():
        desks.shelf.remove(row["id"])
        return "Okay, I forgot it."
    return atdesk.ask(self, f"Forget the {row['name']} setup?", yes)


ROUTES[:0] = EARLY
