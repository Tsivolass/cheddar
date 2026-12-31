"""Interpreting between Greek and English, and notes of a call or of a conversation: what can be said about them."""

import logging
import re
import threading

from . import CheddarError, text, tools, when
from .atdesk import ask
from .commands import ROUTES, Reply
from .interpret import Interpreter
from .minutes import Minutes, pack
from .oncall import OnCall

log = logging.getLogger("cheddar")

EARLY, early = tools.sentences()
_CALL = r"(?:calls?|conversations?|talk|chat)"
_NOTES = rf"(?:(?:the|my|our) )?(?:(?:last|latest) )?(?:notes|summary|minutes)(?: (?:of|from|on) (?:(?:the|my|our) )?(?:(?:last|latest) )?{_CALL})"


class Room:
    """What is said without my name in front comes by here. It is only looked at while I interpret or take notes."""

    def __init__(self, a, kit):
        self.a = a
        self.minutes = Minutes(a, kit.note, kit.announce)
        self.interpreter = Interpreter(a, kit.note)
        self.oncall = OnCall(a, kit.voice, kit.announce, self.minutes)
        self.stopping, self.thread = threading.Event(), None

    @property
    def busy(self):
        """Is everything that is said here written down or interpreted just now?"""
        recording = self.a.tools.recording
        return bool(self.interpreter.now or self.minutes.room or recording and recording.tests.test)

    def hears(self, talk, sentence, samples):
        """True if somebody took it."""
        if self.a.store.ghost:
            return False
        call = self.a.calls and self.a.calls.call
        if call and call.state == "talking":
            return self.oncall.i_said(talk, sentence, samples)
        recording = self.a.tools.recording
        return any([self.interpreter.hears(talk, sentence, samples), self.minutes.hears(talk, sentence, samples), recording and recording.tests.hears(talk, sentence, samples)])

    def start(self):
        self.thread = threading.Thread(target=self._watch, name="talking", daemon=True)
        self.thread.start()

    def _watch(self):
        while not self.stopping.wait(0.5):
            self.tick()

    def tick(self):
        for part in (self.interpreter, self.minutes, self.oncall):
            try:
                part.tick()
            except Exception as error:      # never with the words, which belong in no log
                log.error("%s: %s", type(part).__name__, type(error).__name__)

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(2)
        self.interpreter.stop(aloud=False)
        self.minutes.end()      # everybody agreed to these, so they are kept

    def forget(self):
        self.interpreter.stop(aloud=False)
        self.interpreter.forget_lines()
        self.oncall.forget()
        self.minutes.room = None


def add(a, kit):
    room = a.tools.room = Room(a, kit)
    a.on_forget.append(room.interpreter.forget_lines)
    if a.calls:
        a.calls.words = room.oncall
    if a.friends:
        a.friends.notes = room.minutes.told
    return [room]


def forget(a):
    if a.tools.room:
        a.tools.room.forget()


# -- interpreting in the room ------------------------------------------------------------------------------------------------------


@early(r"(?:(?:start|begin) )?(?:interpret(?:ing)?|translat(?:e|ing))(?: (?:between|for) us(?: two| both)?| what we say| (?:the|this|our) (?:conversation|room)| everything (?:we|that we) say)(?: (?:from|between|into|to) (?:greek|english)(?: (?:and|to|into) (?:greek|english))?)?",
       r"(?:start|begin) (?:interpreting|translating|to (?:interpret|translate))(?: (?:from|between) (?:greek|english) (?:and|to|into) (?:greek|english))?",
       r"interpret(?: (?:from|between) (?:greek|english) (?:and|to|into) (?:greek|english))?", r"be (?:our|my|an?|the) (?:interpreter|translator)", r"(?:turn|switch) on the interpreter")
def _interpret(self, voice):
    room = self.tools.room
    if not room:
        return None
    self._may_change(voice)
    words = room.interpreter.start(voice.talk if voice else None)
    return Reply(words, silent=words.startswith("I'm interpreting. "))     # that one it says by itself, in both languages


@early(r"stop (?:interpreting|translating|the (?:interpreter|translation|translating|interpreting))(?: (?:for us|now))?", r"(?:turn|switch) off the (?:interpreter|translation)", r"(?P<short>stop)")
def _stop_interpreting(self, voice, short=None):
    room = self.tools.room
    if room and room.interpreter.stop():
        return Reply("I stopped interpreting.", silent=True)
    return None if short or not room else "I'm not interpreting."


# -- notes -----------------------------------------------------------------------------------------------------------------------------


@early(r"(?:start )?(?:take|taking|make|making|keep) (?:some )?(?:notes|minutes) (?:of|about|on|during|for) (?:this|the|our|my) call", r"(?:start )?translat(?:e|ing) (?:this|the|our|my) call")
def _no_call(self, voice):
    """During a call these are taken before they get here."""
    return "You're not on a call."


@early(r"(?:start )?(?:take|taking|make|making|keep) (?:some )?(?:notes|minutes) (?:of|about|on|during|for) (?:this|the|our) (?:conversation|meeting|talk|chat|discussion)", r"(?:start taking|take) (?:notes|minutes)(?: (?:for us|of what (?:we|everybody|everyone) says?|of what is said))?",
       r"write down what (?:we|everybody|everyone) says?")
def _take_notes(self, voice):
    room = self.tools.room
    if not room:
        return None
    self._known_voice(voice, "take notes")

    def yes():
        try:
            self._need_owner(self._talking.voice, "take notes of a conversation")
        except CheddarError:
            self.pending = waiting      # the owner can still say it
            raise
        self.pending = None
        return room.minutes.begin()
    everybody = r"\W*(?:yes\W+)?(?:we all|we both|we|everybody|everyone) (?:agrees?|do|does|said yes|says yes)\W*"
    asked = ask(self, room.minutes.question(), yes, "Okay, no notes.", raw=lambda said: yes() if re.fullmatch(everybody, said, re.I) else None)
    waiting = self.pending
    return asked


@early(r"(?:stop|end|finish) (?:taking |making |the |writing )?(?:notes|minutes)(?: (?:of|for) (?:this|the|our) \w+)?", r"stop writing (?:it |that |everything )?down")
def _stop_notes(self, voice):
    room = self.tools.room
    return room and (room.minutes.end() or "I'm not taking notes.")


def _find(self, who, day):
    """(the newest notes that fit, or None; who it is with). None instead of both if this is about something else: somebody I have no notes of, or
    words at the end that aren't a time."""
    between = when.past(day) if day else None
    if day and not between:
        return None
    if who and who not in ("they", "them", "him", "her", "he", "she", "you"):
        friend = self._friend(who)
        who = friend["name"] if friend else text.capitalize(who)
        if not friend and not self.tools.room.minutes.find(who):
            return None
    else:
        who = None
    return self.tools.room.minutes.find(who, between), who


def _none(who, day):
    return f"I have no notes of a call{' with ' + who if who else ''}{' ' + when.past(day)[2] if day else ''}."


@early(r"what did (?P<who>[^\W\d][\w' ]{0,30}?) and (?:i|me) (?:talk|speak|chat) about(?:,? (?P<day>.+))?", r"what did (?:me|i) and (?P<who>[^\W\d][\w' ]{0,30}?) (?:talk|speak|chat) about(?:,? (?P<day>.+))?",
       r"what did (?:i|we) (?:talk|speak|chat) about with (?P<who>[^\W\d]+)(?:,? (?P<day>.+))?", r"what did we (?:talk|speak) about (?:on|in|during) (?:the|my|our) (?:last )?(?:call|conversation)(?: with (?P<who>[^\W\d]+))?(?:,? (?P<day>.+))?",
       r"what was (?:the|my|our) (?:last )?call with (?P<who>[^\W\d]+) about(?:,? (?P<day>.+))?")
def _talked_about(self, voice, who=None, day=None):
    found = self.tools.room and _find(self, who, day)
    if not found:
        return None
    self._known_voice(voice, "say what was talked about")
    row, who = found
    if not row:
        return _none(who, day)
    return row["gist"] or "I have only the text of it, without a summary. It's on my Tools page."


@early(r"what did i promise(?: (?!(?:to|today|yesterday|last|this|on|the|earlier)\b)(?P<who>[^\W\d]+?))?(?:,? (?P<day>(?:today|yesterday|last|this|on|the|a|two|three|earlier) ?.*))?",
       r"what did (?P<they>(?!(?:you|i|we)\b)[^\W\d]+) promise(?: me| to do(?: for me)?)?(?:,? (?P<day>(?:today|yesterday|last|this|on|the|a|two|three|earlier) ?.*))?",
       r"what do i have to do (?:for (?P<who>[^\W\d]+)|after (?:the|my|our) (?:last )?call(?: with (?P<name>[^\W\d]+))?)")
def _promised(self, voice, who=None, they=None, name=None, day=None):
    found = self.tools.room and _find(self, they or who or name, day)
    if not found:
        return None
    self._known_voice(voice, "say what was talked about")
    row, who = found
    if not row:
        return _none(who, day)
    if not row["gist"]:
        return "I have only the text of it, without a to-do list. It's on my Tools page."
    whose = lambda t: "" if row["kind"] == "room" and text.same_exact(t["who"], row["me"]) or row["kind"] == "call" and not text.same_exact(t["who"], row["with"]) else t["who"]
    todos = [t["what"] for t in row["todos"] if bool(whose(t)) == bool(they) and not t["done"]]
    return text.capitalize(text.join(t.rstrip(".") for t in todos)) + "." if todos else "Nothing that I wrote down."


@early(rf"(?:read|tell|give|show)(?: me)?(?: out)? {_NOTES}(?: with (?P<who>[^\W\d]+))?(?:,? (?P<day>.+))?", rf"what (?:are|is|do) {_NOTES}(?: with (?P<who>[^\W\d]+))?(?:,? (?P<day>.+))?", r"(?:read|show)(?: me)?(?: out)? the (?:last )?call notes")
def _read_notes(self, voice, who=None, day=None):
    found = self.tools.room and _find(self, who, day)
    if not found:
        return None
    self._known_voice(voice, "read out notes")
    row, who = found
    if not row:
        return _none(who, day)
    return " ".join(row["points"] or [row["gist"]]).strip() or "I have only the text of it, without a summary. It's on my Tools page."


@early(rf"(?:delete|erase|throw away|forget) {_NOTES}(?: with (?P<who>[^\W\d]+))?(?:,? (?P<day>.+))?")
def _delete_notes(self, voice, who=None, day=None):
    found = self.tools.room and _find(self, who, day)
    if not found:
        return None
    self._may_change(voice)
    row, who = found
    if not row:
        return _none(who, day)

    def yes():
        self.tools.room.minutes.shelf.remove(row["id"])
        return "Deleted."
    what = f"your call with {row['with']}" if row["kind"] == "call" else "that conversation"
    return ask(self, f"Shall I delete the notes of {what}?", yes)


@early(r"(?:send|give) (?P<who>[^\W\d]+) (?:the|my|our) (?:call )?(?:notes|summary)(?: (?:of|from) (?:the|our|my) (?:last )?call)?", r"(?:send|share|forward) (?:the|my|our) (?:call )?(?:notes|summary)(?: (?:of|from) (?:the|our|my) (?:last )?call)? (?:to|with) (?P<who>[^\W\d]+)")
def _send_notes(self, voice, who):
    friend = self.tools.room and self._friend(who)
    if not friend:
        return None
    self._need_owner(voice, "send notes")
    return send(self, self.tools.room.minutes.find(friend["name"]), friend)


def send(self, row, friend):
    """The summary of a call goes to the friend it was with, never to anybody else."""
    if not row or row.get("sent"):
        return f"I have no notes of a call with {friend['name']}."
    if not row["gist"]:
        raise CheddarError("There is no summary of that call yet.")
    if not self.friends.on:
        raise CheddarError("The link to your friends is switched off. You can switch it on in Settings.")
    if self.store.ghost:
        raise CheddarError("Ghost mode is on, so I'm not sending anything.")
    self.friends.command(friend["id"], {"do": "notes", "text": pack(row)})
    return f"{friend['name']} has the notes."


ROUTES[:0] = EARLY
