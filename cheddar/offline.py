"""A small AI on this computer, for when Claude can't be reached, and sums, which need no AI."""

from . import CheddarError, atdesk, text, tools
from .commands import ROUTES
from .ownbrain import SIZE, OwnBrain

EARLY, early = tools.sentences()
IT = r"(?:the |your |an? )?(?:offline|own|local|small|spare) (?:brain|ai|mind)"


def _own(self):
    if self.tools.own is None:
        raise CheddarError("I can't do that in this mode.")
    return self.tools.own


@early(rf"(?:install|download|get|set up|add|fetch) {IT}")
def _install(self, voice):
    self._need_owner(voice, "install that")
    own = _own(self)
    if own.installed or own.progress is not None:
        own.install()       # says which

    def yes():
        own.install()
        return "Okay. I'll write it here when it's ready."
    return atdesk.ask(self, f"That's a download of {SIZE}. Shall I?", yes)


@early(rf"(?:remove|delete|uninstall) {IT}")
def _remove(self, voice):
    self._need_owner(voice, "delete that")
    own = _own(self)
    if not own.installed:
        return "It isn't here."

    def yes():
        own.remove()
        return "It's gone."
    return atdesk.ask(self, f"Shall I delete my own brain? That frees {SIZE}.", yes)


@early(rf"(?:only |always )?use (?:only )?{IT}(?: (?:only|always|for everything))?", r"(?:stop using|don't use|answer without) claude", r"(?:work|stay|go) offline")
def _always(self, voice):
    self._need_owner(voice, "change that")
    if not _own(self).installed:
        return _install(self, voice)
    self.store.set_state("own brain", "always")
    return "Okay, I'll answer everything by myself."


@early(r"(?:use|go back to) claude(?: again)?", rf"use {IT} only (?:when|if) (?:claude|the internet) (?:is|isn't) \w+", r"go (?:back )?online(?: again)?")
def _spare(self, voice):
    self._need_owner(voice, "change that")
    _own(self)
    self.store.set_state("own brain", "spare")
    return "Okay, I'll ask Claude."


@early(r"(?:are you|do you work|can you work) offline", r"(?:which|what) (?:brain|ai) (?:are you using|do you use)", r"who (?:is answering|answers)(?: me)?")
def _which(self, voice):
    own = self.tools.own
    if own and own.first:
        return "My own brain, on this computer."
    ready = bool(own and own.ready)
    if self.brain and self.brain.available:
        return "Claude, and my own brain when I can't reach it." if ready else "Claude."
    return "My own brain, on this computer." if ready else "Just what I know by myself."


# -- sums --------------------------------------------------------------------------------------------------------------------------

_ASK = r"(?:what is |how much is |calculate |work out )"
_WAYS = {"plus": "+", "+": "+", "minus": "-", "-": "-", "times": "*", "x": "*", "*": "*", "multiplied by": "*", "divided by": "/", "over": "/", "/": "/"}


def _shown(n):
    n = round(n, 2)
    return f"{n:,.0f}" if n == int(n) else f"{n:,.2f}".rstrip("0")


@early(rf"{_ASK}?(?P<a>{text.SPOKEN}) ?(?P<way>plus|minus|times|multiplied by|divided by|over|[-+*x/]) ?(?P<b>{text.SPOKEN})")
def _sum(self, voice, a, way, b):
    a, b, way = text.value(a), text.value(b), _WAYS[way]
    if a is None or b is None:
        return None
    if way == "/" and not b:
        return "Nothing can be divided by zero."
    return f"{_shown(a + b if way == '+' else a - b if way == '-' else a * b if way == '*' else a / b)}."


@early(rf"{_ASK}(?P<part>{text.SPOKEN}) ?(?:percent|per cent|%) (?P<of>of|off) (?P<whole>{text.SPOKEN})(?: ?(?P<unit>euros?|dollars?|€))?")
def _percent(self, voice, part, of, whole, unit=None):
    part, whole = text.value(part), text.value(whole)
    if part is None or whole is None:
        return None
    out = part * whole / 100
    return f"{_shown(whole - out if of == 'off' else out)}{' ' + unit.replace('€', 'euros') if unit else ''}."


# -- together -----------------------------------------------------------------------------------------------------------------------


def add(a, kit):
    a.tools.own = OwnBrain(a.store, playing=kit.playing, note=kit.note)
    if a.brain:
        a.brain.spare = a.tools.own
    return [a.tools.own]


ROUTES[:0] = EARLY
