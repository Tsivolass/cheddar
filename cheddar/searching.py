"""Finds files by what is in them, pictures by how they look, and what was copied earlier."""

import re
from datetime import datetime

from . import CheddarError, atdesk, text, tools, when
from .commands import ROUTES, Reply
from .copied import Copied, shown

EARLY, early = tools.sentences()


# -- what was copied ---------------------------------------------------------------------------------------------------

KIND = r"(?P<kind>link|web address|e-?mail address|address|phone number|number|file|text|words|thing)"


def _copied_how(n):
    """"... from yesterday about the printer". The names have a number, since one pattern can have both ways of saying it."""
    return rf"(?: (?:from |on )?(?P<when{n}>{when.PAST}))?(?: (?:about|with|for|from|of) (?P<about{n}>.+?))?"


IT = rf"(?:(?:the|that) {KIND} (?:that )?i(?: have|'ve)? copied{_copied_how('')}|(?:what|the (?:one|stuff)) i(?: have|'ve)? copied{_copied_how(2)})(?: again)?"
_KINDS = {"link": "link", "web address": "link", "e-mail address": "mail", "email address": "mail", "address": "address", "phone number": "number", "number": "number", "file": "files"}
_NO = {"link": "a link", "mail": "a mail address", "address": "an address", "number": "a number", "files": "a file", "": "anything"}


def _copied(self):
    if self.tools.copied is None:
        raise CheddarError("I can't do that in this mode.")
    return self.tools.copied


def _keeping(self, voice):
    """The history, once somebody allowed it; until then, a question."""
    copied = _copied(self)
    self._need_owner(voice, "use what you copied")
    if copied.on:
        return copied, None

    def yes():
        copied.switch(True)
        return "Okay. I keep it for three days, only on this computer."
    return copied, atdesk.ask(self, "I'm not keeping what you copy. Shall I start?", yes)


def _which(copied, kind=None, when_=None, about=None):
    """The row that is meant, or a sentence that says there is none."""
    kind, start, end, said = _KINDS.get(kind, ""), 0.0, None, ""
    if when_:
        first, last, said = when.past(when_)
        start, end = first.timestamp(), last.timestamp()
    rows = copied.rows(about or "", kind, start, end)
    if rows:
        return rows[0]
    if about:
        return "I didn't keep anything like that."
    return f"I don't have {_NO[kind]} that you copied{' ' + said if said else ''}."


def _earlier(copied):
    """The one before the one that was talked about, or before the newest."""
    newest = copied.rows()
    row = copied.before(copied.last or newest[0]["id"]) if newest else None
    return row or "There is nothing before that."


def _use(self, voice, verb, find):
    copied, question = _keeping(self, voice)
    if question:
        return question
    row = find(copied)
    if isinstance(row, str):
        return Reply(row)
    if verb == "paste":
        copied.paste(row)
        return Reply(f"Pasted {shown(row, 40)}.")
    if verb == "copy":
        copied.copy(row)
        return Reply(f"Copied {shown(row, 40)}, ready to paste.")
    copied.last = row["id"]
    said = text.capitalize(shown(row))
    return Reply(said if said.endswith((".", "!", "?", "...")) else said + ".")


@early(r"(?P<verb>paste|copy) (?:me )?(?:(?:what|the (?:one|thing)) i(?: have|'ve)? copied )?before (?:that|this)(?: one)?")
def _before_again(self, voice, verb):
    return _use(self, voice, verb, _earlier)


@early(r"(?:what|which (?:one|thing)) (?:did i|have i|had i) (?:copy|copied) before (?:that|this)(?: one)?", r"what was (?:the one |what )?i copied before (?:that|this)(?: one)?")
def _before_that(self, voice):
    return _use(self, voice, "say", _earlier)


@early(rf"(?P<verb>paste|copy|get)(?: me)? {IT}", claude=True)
def _again(self, voice, verb, kind=None, when=None, when2=None, about=None, about2=None):
    return _use(self, voice, "copy" if verb == "get" else verb, lambda c: _which(c, kind, when or when2, about or about2))


@early(rf"what (?:is|was) {IT}", rf"(?:find|read me|tell me) {IT}", rf"what (?:did i|have i) (?:just |last )?(?:copy|copied){_copied_how('')}",
       rf"(?:what|which) {KIND} (?:did i|have i) (?:copy|copied){_copied_how('')}", claude=True)
def _what_copied(self, voice, kind=None, when=None, when2=None, about=None, about2=None):
    return _use(self, voice, "say", lambda c: _which(c, kind, when or when2, about or about2))


@early(r"(?:show|open)(?: me)? (?:what i(?: have|'ve)? copied|(?:the |my )?(?:copy|clipboard) history|the things i(?: have|'ve)? copied)")
def _copy_page(self, voice):
    self._need_owner(voice, "show what you copied")
    self.tools.show("/tools#copied")
    return Reply("It's on my Tools page.")


@early(r"(?P<on>keep|remember|save) (?:what|everything|the things) (?:that )?i copy(?: and paste)?", r"(?:(?:turn|switch) (?P<on>on)|(?P<on2>start)) (?:the |my )?(?:copy|clipboard) history",
       r"(?:turn|switch) (?:the |my )?(?:copy|clipboard) history (?P<on>on|off)", r"(?:turn|switch) (?P<off>off) (?:the |my )?(?:copy|clipboard) history",
       r"(?P<off>stop keeping|don't keep|stop remembering|don't remember|stop saving|don't save) (?:what|everything|the things) i copy", r"(?P<off>stop) (?:the |my )?(?:copy|clipboard) history")
def _copy_switch(self, voice, on=None, on2=None, off=None):
    on = bool(on and on != "off" or on2)
    copied = _copied(self)
    self._need_owner(voice, "change that")
    copied.switch(on)
    return Reply("Okay. I keep it for three days, only on this computer." if on else "Okay, and I deleted what I had.")


@early(r"(?:forget|delete|clear|erase|wipe) (?:all |everything )?(?:of )?(?:what|that|the things) i(?: have|'ve)? copied", r"(?:forget|delete|clear|erase|wipe) everything i(?: have|'ve)? copied",
       r"(?:delete|clear|erase|wipe|empty) (?:the |my )?(?:copy|clipboard) history")
def _copy_forget(self, voice):
    copied = _copied(self)
    self._need_owner(voice, "delete that")
    copied.remove()
    return Reply("Okay, it's deleted.")


def add(a, kit):
    a.tools.show = kit.show
    a.tools.copied = Copied(a.store)
    return [a.tools.copied]


def forget(a):
    (a.tools.copied or Copied(a.store)).remove()


ROUTES[:0] = EARLY
