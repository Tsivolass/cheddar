"""The owner's phones as phones: Cheddar rings them, and they can call home, a friend, or Cheddar itself.

A phone keeps a line open (handset.py), from Cheddar's app or from its page. "Call my phone" connects it with this room, a friend's
call rings on it as well, and "call me at 7 and say get up" is a call from Cheddar. Nothing goes through anybody else's computer.
"""

import json
import logging
import re
import threading
import time

import numpy as np

from . import CheddarError, handset, text
from .commands import ROUTES
from .tools import sentences

log = logging.getLogger("cheddar")
EARLY, early = sentences()
WITH_FRIENDS = "ring my phone"      # does a friend's call ring on it as well?
FOR_GUARD = "call for guard"        # does it ring when the guard sees somebody?
GOODBYE = re.compile(r"(?:(?:okay|ok|thanks|thank you|no|great)[, ]+)*(?:hang up|end (?:the )?call|that's all|that's it|(?:good)?bye(?: bye)?(?: cheddar)?|no thanks|no thank you)")
BLOCK = 640                         # samples sent at once: 40 ms
AHEAD = 0.3                         # seconds that I send earlier than they are heard
TRIES, AGAIN = 3, 120               # a call that nobody answers is made again after so many seconds
GUARD_AGAIN = 600


class Phones:
    def __init__(self, a, kit):
        self.a, self.kit = a, kit
        self.lines = handset.Lines(a.store, self._dial, self.people)
        self.app, self.own_ears, self.lock, self.stopped = None, None, threading.Lock(), threading.Event()
        self.guard_called = -GUARD_AGAIN
        self.last = None            # (words, when) of the last message to the phones
        if a.calls:
            a.calls.phones = self._with_friend

    def connect(self, app):
        """The web page is there, with my voice and the messages to phones."""
        self.app = app
        app.alerts.also = self._alerted

    def start(self):
        self.lines.start()

    def stop(self):
        self.stopped.set()
        self.lines.stop()

    # -- who is there ----------------------------------------------------------------------------------------------------------------

    def people(self):
        """Who a phone can call."""
        friends = self.a.friends.link.friends() if self.a.friends and self.a.friends.on else []
        return [{"id": "cheddar", "name": "Cheddar"}, {"id": "home", "name": "Home"}, *({"id": f["id"], "name": f["name"]} for f in friends)]

    def _messages(self):
        return bool(self.app and self.app.alerts.phones())

    def _wanted(self, who=""):
        """The lines to ring: the phones of `who`, if any has that name, or all. A CheddarError if there is none."""
        rows = self.lines.known()
        named = {i for i, r in rows.items() if who and (text.same_exact(r["name"], f"{who}'s phone") or r["name"].lower().startswith(who.lower()))}
        here = [n for n in self.lines.here() if not named or n.id in named]
        if not here and not self._messages():
            raise CheddarError("Your phone isn't connected. Open Cheddar's app on it." if rows else
                               "I don't know your phone yet. The Tools page shows how to connect it.")
        return here

    def _ring(self, call, lines, message, loud=False):
        self.lines.ringing = call
        for line in lines:
            call.join(line, loud)
        if not loud:
            self.kit.alert(message, "phone")      # a phone without the app gets a message, and answers on my page

    # -- calls ------------------------------------------------------------------------------------------------------------------------

    def home(self, who=""):
        """Call a phone from this room."""
        if not self.a.calls:
            raise CheddarError("I can't do that in this mode.")
        lines, call = self._wanted(who), handset.Ringing([], "Home")
        said = self.a.calls.phone(call, f"{who}'s phone" if who else "Your phone", True)
        self._ring(call, lines, "Somebody at home is calling you. Press this to answer.")
        return said

    def find(self, who="", only=None):
        """Let a phone ring as loud as it can. `only`: the id of the one."""
        lines = [n for n in self.lines.here() if n.id == only] if only else self._wanted(who)
        if not lines:
            raise CheddarError("That phone isn't connected.")
        call = handset.Ringing([], "Cheddar", "Here I am.")
        self._ring(call, lines, "", loud=True)

        def until_found():
            try:
                while json.loads(call.receive()[1]).get("event") == "ping":     # it is only still there
                    pass
            except OSError:
                pass
            call.close()
        threading.Thread(target=until_found, name="phone", daemon=True).start()
        return "It's ringing."

    def tell(self, words, who="", tries=TRIES):
        """Call a phone myself and say something. Returns at once."""
        self._wanted(who)

        def work():
            for n in range(tries):
                try:
                    call = handset.Ringing([], "Cheddar", words)
                    self._ring(call, self._wanted(who), f"I'm calling you: {words}")
                    if self._converse(call, words):
                        return
                except CheddarError as error:
                    self.kit.note(f"cheddar: {error}")
                if self.stopped.wait(AGAIN if n < tries - 1 else 0):
                    return
            self.kit.alert(words)
        threading.Thread(target=work, name="phone", daemon=True).start()

    def _with_friend(self, call):
        """A friend calls this home. The phones ring as well, if the owner wants that. Without a call: would they?"""
        if not self.a.store.get_state(WITH_FRIENDS, True) or not self.lines.known():
            return None
        lines = self.lines.here()
        if call is None:
            return bool(lines)
        ringing = handset.Ringing([], call.name)
        self._ring(ringing, lines, f"{call.name} is calling.")
        return ringing

    def _alerted(self, kind, message):
        self.last = (message, time.time())
        for line in self.lines.here():      # the apps show it themselves
            if line.app != "browser":
                line.tell("note", text=message[:300])
        away = self.a.tools.whereabouts and self.a.tools.whereabouts.calls()
        if kind == "guard" and (away or self.a.store.get_state(FOR_GUARD, False)) and self.lines.known() and time.monotonic() - self.guard_called > GUARD_AGAIN:
            self.guard_called = time.monotonic()
            try:
                self.tell(message, tries=2)
            except CheddarError:
                pass        # the message went out anyway

    def _dial(self, line, to):
        """Somebody on a phone calls."""
        if to == "cheddar":
            call = self.lines.outgoing(line, "Cheddar")
            self._converse(call, "Yes?")
        elif to == "home":
            if not self.a.calls:
                raise CheddarError("I can't do that in this mode.")
            self.a.calls.phone(self.lines.outgoing(line, "Home"), line.name, False)
        else:
            friend = next((f for f in (self.a.friends.link.friends() if self.a.friends and self.a.friends.on else []) if f["id"] == to), None)
            if not friend or not self.a.calls:
                raise CheddarError("I don't know who that is.")
            self.a.calls.start(friend, handset=self.lines.outgoing(line, friend["name"]))

    # -- talking with me on the phone --------------------------------------------------------------------------------------------------

    def _ears(self):
        voice = self.kit.voice() or self.app and self.app.voice and self.app.voice.talk
        if voice:
            return voice.ears.another(0.6, 20)
        with self.lock:
            if self.own_ears is None:
                from . import models
                from .voice import Ears
                if models.missing(models.VOICE):
                    raise CheddarError("I can't hear you on the phone yet. Switch my microphone on once, on the Settings page.")
                self.own_ears = Ears()
            return self.own_ears.another(0.6, 20)

    def _sound(self, words):
        from .voice import resample
        voice = self.kit.voice()
        samples, rate = voice.mouth.say(words) if voice and voice.mouth else self.app.sound_of(words)
        return resample(samples, rate, handset.RATE)

    def _say(self, call, words):
        """Say it on the phone, no faster than it is heard there."""
        if not words:
            return
        sound = self._sound(self.a.in_my_language(words))
        data = (np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes()
        began = time.monotonic()
        for at in range(0, len(data), BLOCK * 2):
            if call.over:
                return
            call.send(b"A", data[at:at + BLOCK * 2])
            time.sleep(max(0.0, at / 2 / handset.RATE - AHEAD - (time.monotonic() - began)))
        time.sleep(AHEAD + 0.2)
        call.skip()         # what the phone heard meanwhile was mostly me

    def _converse(self, call, words):
        """A call between a phone and me. Returns True if somebody took it, also if they only declined."""
        taken = False
        try:
            ears = self._ears()
            if call.state == "calling":
                call.answered()
                taken = True
                self._say(call, words)
            while True:
                kind, data = call.receive()
                if kind == b"A" and taken:
                    for samples in ears.feed(np.frombuffer(data, "<i2").astype(np.float32) / 32768):
                        if not self._answer(call, ears.transcribe(samples)):
                            return True
                        ears.reset()
                elif kind == b"E":
                    event = json.loads(data).get("event")
                    if event == "answer":
                        taken = True
                        call.answered()
                        self._say(call, words)
                    elif event in ("end", "decline"):
                        return True
        except OSError:
            return taken
        finally:
            call.close()

    def _answer(self, call, heard):
        """What was said on the phone counts like what is typed on my page. False if they said goodbye."""
        from .voice import after_wake
        words = (after_wake(heard) or heard).strip()
        if not any(c.isalnum() for c in words):
            return True
        if GOODBYE.fullmatch(words.lower().strip(" .,!?")):
            self._say(call, "Bye.")
            return False
        self._say(call, self.app.ask(words).spoken)
        return True


def _phones(self):
    if self.tools.phones is None:
        raise CheddarError("I can't do that in this mode.")
    return self.tools.phones


def _whose(voice):
    """Whose phone "my phone" is, if I know the voice."""
    return voice.name if voice else ""


PHONE = r"(?:phone|cell ?phone|cell|mobile(?: phone)?|iphone|android(?: phone)?)"


@early(rf"(?:call|dial|phone|telephone)(?: up)? (?:my|the) {PHONE}(?: from here| please)?")
def _call_my_phone(self, voice):
    self._known_voice(voice, "call your phone")
    return _phones(self).home(_whose(voice))


@early(r"(?:call|phone) me(?: up)?(?: now| back)?(?: on (?:my|the) " + PHONE + r")?")
def _call_me(self, voice):
    self._known_voice(voice, "call you")
    _phones(self).tell("You asked me to call you.", _whose(voice), tries=1)
    return "Calling you."


@early(rf"(?:ring|buzz|ping|beep) my {PHONE}|make my {PHONE} (?:ring|beep|make a (?:sound|noise))|(?:play|make) a (?:sound|noise) on my {PHONE}|let my {PHONE} ring")
def _ring_it(self, voice):
    self._known_voice(voice, "ring your phone")
    return _phones(self).find(_whose(voice))


@early(rf"(?:please )?(?:help me )?find my {PHONE}|i (?:can't|cannot|can not) find my {PHONE}|i(?:'ve| have)? lost my {PHONE}")
def _lost_it(self, voice):
    """If it is connected it can ring. Otherwise I only know where I saw it."""
    if self.tools.phones is None or not self.tools.phones.lines.here():
        return None
    return _ring_it(self, voice)


@early(rf"(?:call|ring|phone) (?P<who>[^\W\d]+(?: [^\W\d]+)?)'s? {PHONE}")
def _call_a_phone(self, voice, who):
    """A phone in this family, or a friend, who is one word and one button away."""
    phones = self.tools.phones
    row = phones and next((r for r in phones.lines.known().values() if text.same_exact(r["name"], f"{who}'s phone")), None)
    if row:
        self._known_voice(voice, "call that phone")
        return phones.home(text.capitalize(who))
    return self._call_friend(voice, who) if self._friend(who) else None


def add(a, kit):
    a.tools.phones = Phones(a, kit)
    return [a.tools.phones]


ROUTES[:0] = EARLY
