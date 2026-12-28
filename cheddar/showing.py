"""Doing again what was shown once on this computer, and pointing at things on the screen.

"Watch me do this", "that's it", "export the video". And "where is the export button?", "how do I add a bevel in Blender?"
"""

import re
import time

from . import CheddarError, atdesk, steps, text, tools
from .commands import ROUTES, Reply, normalise
from .learned import Learned, key
from .pointing import Pointing

EARLY, early = tools.sentences()
NAMING = 90         # seconds in which the next sentence can be the name
_SOME = r"(?:this|that|it|something|what i do|what i'm doing|what i am doing)"


def add(a, kit):
    private = steps.private(a.screens)
    learned = Learned(a.store, a.hands.computer if a.hands else None, private, kit.announce, kit.playing)
    pointing = Pointing(a.store, a.brain, private, kit.announce)
    a.tools.showing, a.tools.pointing = Showing(a, learned, kit), pointing
    return [learned, pointing]


def forget(a):
    """The shelves are emptied with everything else."""
    if a.tools.showing:
        a.tools.showing.learned.stop()
    if a.tools.pointing:
        a.tools.pointing.stop()


class Showing:
    """What is said about the things that were shown once. `first` sees every sentence, because the names are up to the user."""

    def __init__(self, a, learned, kit):
        self.a, self.learned, self.kit = a, learned, kit
        self.naming = None      # (id, until) of what has no name yet
        learned.ended = lambda: kit.announce(self.finished())

    def first(self, t, voice):
        """Before the rules and everything else. None if it's none of my business."""
        a, learned = self.a, self.learned
        stops = re.fullmatch(r"(?:stop|cancel|wait|no|halt)(?: (?:it|that|this|there|doing that))?", t)
        if learned.player and stops:
            learned.stop_all()
            return "Stopped."
        if a.tools.pointing and stops and a.tools.pointing.stop():
            return "Okay."
        if learned.watching is not None:
            if re.fullmatch(r"(?:cancel|forget (?:it|that)|never mind|don't watch(?: me)?|stop and forget(?: it| that)?)(?: (?:it|that|this))?", t):
                a._may_change(voice)
                learned.cancel()
                return "Okay, I forgot what I saw."
            if re.fullmatch(r"(?:okay |and )?(?:that is (?:it|all|how(?: (?:you|it is) (?:do it|done))?)|(?:i(?:'m| am) )?(?:done|finished|ready)|this is it|finish(?: it)?|stop(?: (?:it|watching|recording|now))?(?: me)?|the end|end(?: recording)?)", t):
                a._may_change(voice)
                return self.finished()
        named = self._named(t, voice)
        if named:
            return named
        forget = re.fullmatch(r"(?:forget|unlearn|delete|remove) (?:how (?:to|i|you) )?(?P<name>.+)", t)
        row = learned.meant(forget["name"]) if forget else None
        if row:
            return self.forget(row, voice)
        row = learned.meant(t) or learned.meant(a._said)
        return self.repeat(row, voice) if row else _pointed(a, t, voice)

    # -- watching --------------------------------------------------------------------------------------------------------------------------------------

    def taken(self, name):
        """Why something can't have this name, or ""."""
        if len(key(name)) < 3 or len(name) > 60 or len(name.split()) > 9:
            return "That's no good as a name. Choose something like export the video."
        return f'"{text.capitalize(name)}" already means something to me. Choose other words.' if self.a.means_something(name) else ""

    def watch(self, voice, name=""):
        self.a._need_owner(voice, "watch what you do")
        problem = name and self.taken(name)
        if problem:
            return problem
        self.naming = None
        if self.a.tools.pointing:
            self.a.tools.pointing.stop()
        return self.learned.watch(name)

    def finished(self):
        row, more = self.learned.finish()
        if row is None:
            return " ".join(filter(None, ["I didn't see you do anything.", more]))
        if row["named"]:
            said = f"Got it. Say {row['name']}, and I'll do it."
        else:
            self.naming = row["id"], time.time() + NAMING
            said = "Got it. What shall I call it?"
        return " ".join(filter(None, [more, said]))

    def _named(self, t, voice):
        """The answer to "What shall I call it?"."""
        number, until = self.naming or (0, 0)
        if time.time() > until:
            return None
        said = re.fullmatch(r"(?P<how>(?:(?:you can )?(?:call|name) (?:it|this|that)|(?:it is|this is|that is)(?: called)?|its name is) )?(?P<x>.+)", t)
        if re.fullmatch(r"(?:no|nothing|never mind|cancel|no name|i don't know|whatever|later)", t):
            self.naming = None
            return "Okay. You can give it a name on the Tools page."
        if re.fullmatch(r"(?:delete|forget) (?:it|that|this)", t):
            self.a._may_change(voice)
            self.naming = None
            self.learned.remove(number)
            return "Okay, I forgot it."
        name = atdesk.as_said(self.a, said["x"]).strip(" .,!?")
        problem = self.taken(name)
        if not said["how"] and (problem or re.match(r"(?:how|what|why|who|whose|which|when|where|is|are|was|were|does|did|should|tell|i|i'm|you|we|he|she|they)\b", t)):
            return None         # they went on to something else
        self.a._need_owner(voice, "learn that")
        if problem:
            return problem
        name = self.learned.rename(number, name)
        self.naming = None
        return f"Okay. Say {name}, and I'll do it."

    def forget(self, row, voice):
        self.a._need_owner(voice, "forget that")

        def yes():
            self.learned.remove(row["id"])
            return "Okay, I forgot it."
        return atdesk.ask(self.a, f"Forget this: {row['name']}?", yes)

    # -- doing it ------------------------------------------------------------------------------------------------------------------------------------------

    def repeat(self, row, voice):
        a = self.a
        a._need_owner(voice, "do that")
        if a.store.ghost:
            return "Ghost mode is on, so I don't do that."
        return self._asked(row, self.learned.questions(row), {})

    def _asked(self, row, left, answers):
        """What has to be typed is asked first, one after the other. Then whether to do what can't be taken back."""
        if not left:
            return self._sure(row, answers)

        def raw(said):
            words = said.strip()
            if not words or re.fullmatch(atdesk.NO + r".*", normalise(words)):
                return None
            self.a.pending = None
            reply = self._asked(row, left[1:], {**answers, left[0]: words})
            return reply.text if isinstance(reply, Reply) else reply
        nth = "" if len(left) + len(answers) == 1 else f" at step {row['steps'].index(self.learned.step(row, left[0])) + 1}"
        return atdesk.ask(self.a, f"What shall I type{nth}?", lambda: raw("yes"), raw=raw)

    def _sure(self, row, answers):
        dangers = self.learned.dangers(row)

        def go():
            self.learned.begin(row, answers)
            return "Okay."
        return atdesk.ask(self.a, f"That {text.join(dangers[:3])}. Shall I do it?", go, "Okay, I won't.") if dangers else go()


def _part(a):
    if a.tools.showing is None:
        raise CheddarError("I can't do that in this mode.")
    return a.tools.showing


# -- what is said for it ----------------------------------------------------------------------------------------------------------------------------------


@early(rf"watch (?:me |how i )?(?:do(?:ing)? )?{_SOME}(?: once| here| on (?:the|my) (?:computer|screen))?", r"watch (?:me|closely|carefully)", rf"let me show you how(?: (?:to|i) do {_SOME}| it is done| it works)?",
       r"(?:watch|record|learn|follow|look at) what i(?:'m doing| am doing| do)(?: on (?:the|my) (?:computer|screen))?", rf"learn how (?:to|i) do {_SOME}")
def _watch(self, voice):
    return _part(self).watch(voice)


@early(r"(?:learn|(?:let me|i(?:'ll| will|'m going to)) show you) how to (?P<name>.+)", r"watch how i (?P<name>.+)", r"(?:let me|i(?:'ll| will|'m going to)) teach you (?:how )?to (?P<name>.+)")
def _watch_how(self, voice, name):
    if re.match(r"(?:look|sit|sleep|walk|talk|speak|sound|feel|am|work out|exercise)\b", name):
        return None
    return _part(self).watch(voice, atdesk.as_said(self, name).strip(" .,!?"))


@early(r"what (?:have you learned|did you learn|did i show you|have i shown you|can you (?:repeat|do again))(?: (?:so far|to do|on (?:the|my) computer))?", r"(?:list )?what i (?:showed|have shown) you")
def _shown(self, voice):
    self._known_voice(voice, "say that")
    rows = _part(self).learned.rows()
    if not rows:
        return "Nothing yet. Say: watch me do this."
    return f"{text.capitalize(text.number(len(rows)))} {'thing' if len(rows) == 1 else 'things'}: {text.join(r['name'] for r in rows[:6])}{' and more' if len(rows) > 6 else ''}."


# -- pointing -----------------------------------------------------------------------------------------------------------------------------------------------------


def _pointed(self, t, voice):
    """A question about the screen, or what is said while the ring is there. None if it's neither."""
    pointing = self.tools.pointing
    if not pointing:
        return None
    if pointing.now:
        if re.fullmatch(r"(?:(?:what is |and )?next|(?:the )?next (?:step|one)|(?:and |okay )?(?:now|then) what|what now|and then|(?:i )?(?:did|clicked)(?: (?:it|that))?)", t):
            return pointing.next()
        if re.fullmatch(r"(?:you )?(?:click|press|do)(?: on)? (?:it|that|this|there)(?: (?:for me|yourself|then))?", t):
            return _click(self, voice)
        if re.fullmatch(r"(?:got it|i see(?: it)?|found it|okay|never mind|(?:hide|remove|take away|clear) (?:the |that )?(?:ring|arrow|circle))", t):
            pointing.stop()
            return "Okay."
        if re.fullmatch(r"(?:thanks|thank you|cheers).*", t):
            pointing.stop()
            return None         # that has an answer of its own
    window = pointing.about(t, lambda name: any(text.same_exact(name, r["name"]) or text.match_strength(name, r["name"]) == text.STRONG for r in self.store.objects()))
    if not window:
        return None
    self._need_owner(voice, "look at your screen")
    goal = self._said.strip()
    if pointing.private(window.program, window.title):
        return "That window looks private, so I don't look at it."
    if pointing.agreed:
        return pointing.ask(goal, window)

    def agree(yes):
        self.store.set_state("pointing", yes)
        words = pointing.ask(goal, window) if yes else None
        return self._ask_claude(goal, voice) if words is None else words
    return atdesk.ask(self, "For that I send a picture of this window to Claude. Is that okay?", lambda: agree(True), lambda: agree(False))


def _click(self, voice):
    pointing = self.tools.pointing
    self._need_owner(voice, "click things")
    risky = pointing.risky()

    def click():
        pointing.click()
        return "Okay."
    return atdesk.ask(self, f"That looks like {risky}. Shall I click it?", click, "Okay, I won't.") if risky else click()


@early(r"stop (?:showing|pointing|helping)(?: (?:me|at (?:it|that)|it))*")
def _enough(self, voice):
    if self.tools.pointing:
        self.tools.pointing.stop()
    return "Okay."


ROUTES[:0] = EARLY
