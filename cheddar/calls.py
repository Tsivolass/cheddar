"""Calls between two Cheddars: "hey Cheddar, call Fame". Voice, and pictures if both want them.

A call goes over one connection of `link`, made by whoever calls: first it rings, then it carries the sound both ways. Pictures have a
second connection, so that they never hold up the sound. Nothing is recorded anywhere, and nothing passes through anybody else's
server: Tailscale connects the two computers. A friend can only make this computer ring if the switch for it is on, and
nobody is heard or seen before somebody here answers.
"""

import json
import logging
import re
import secrets
import threading
import time
from collections import deque

import cv2
import numpy as np

from . import CheddarError, text
from .camera import encode_jpeg
from .sound import BYE, RATE, RING, WAIT, Echo, InStep, Level, Playing, tones

log = logging.getLogger("cheddar")

RING_FOR = 40           # seconds
AGAIN = 5               # seconds between two rings
PING = 3
LINKED_IN = 10          # seconds for the line to be there after a call came in
PICTURES = 12           # a second
WIDE = 640
FAINT = 0.0004
ON_THE_LINE = "You're on the line."     # shown, not said: the friend is talking already
AWAKE = 600             # in quiet hours it rings only if somebody was here within this many seconds

_PLEASE = r"(?:(?:yes|okay|ok|please|and|hey|cheddar|just)[, ]+)*"
ANSWER = re.compile(rf"{_PLEASE}(?:(?:answer|an answer|and sir|accept|take|pick up|get)(?: (?:it|the call|the phone|that|him|her|them|fame))?|pick it up|yes|yeah|yep|sure|okay|ok|hello)"
                    r"(?P<blind>,? (?:with(?:out| no)|no) (?:the |my )?(?:video|camera|picture))?")
DECLINE = re.compile(rf"{_PLEASE}(?:no[, ]+)?(?:decline|the client|de ?cline|reject|refuse|ignore|hang up|deny|not now|no|nope|don't answer|do not answer|i can't(?: talk)?|busy)(?: (?:it|the call|that|him|her|them|now|thanks|thank you|right now))*")
HANG_UP = re.compile(r"(?:hang(?:ed)? up|hangup|end|end call|stop|finish|leave|cancel|close|drop|quit)(?: (?:the|this|my) call| it| calling| now)?|(?:good)?bye(?: bye)?|stop calling|never mind")
MUTE = re.compile(r"(?:mute|turn off)(?: (?:me|my mic(?:rophone)?|the mic(?:rophone)?|it))?|(?:turn|switch) (?:my |the )?mic(?:rophone)? off")
UNMUTE = re.compile(r"(?:unmute|un mute)(?: (?:me|my mic(?:rophone)?|the mic(?:rophone)?))?|(?:turn|switch) (?:on (?:my |the )?mic(?:rophone)?|(?:my |the )?mic(?:rophone)? on)")
CAMERA = re.compile(r"(?:turn|switch) (?:(?P<a>on|off) (?:my |the )?(?:camera|video)|(?:my |the )?(?:camera|video) (?P<b>on|off))|(?P<c>start|stop|show|hide) (?:my |the |me |sending )?(?:camera|video)")
LOUDER = re.compile(r"(?:turn (?:it|them|him|her|\w+) |volume )?(?P<way>up|down)|(?P<word>louder|quieter|softer)")

# What Greek answers sound like to somebody who expects English is hopeless, so these are taken as they are.
GREEK = {"answer": ("απαντησε", "απαντα", "ναι", "σηκωσε το", "δεξου", "δεξου το"), "decline": ("απορριψη", "απορριψε", "οχι", "κλεισε το", "κλεισε", "αγνοησε το", "αγνοησε")}


class Speaker:
    """This computer's speaker, for as long as a call lasts."""

    def __init__(self, sd):
        device, extra = None, None
        try:        # Windows' newest sound system has the shortest delay
            api = next(a for a in sd.query_hostapis() if "WASAPI" in a["name"] and a["default_output_device"] >= 0)
            device, extra = api["default_output_device"], sd.WasapiSettings(auto_convert=True)
        except Exception:
            pass
        self.stream = None
        for where, settings in ((device, extra), (None, None)):
            try:
                self.rate = int(sd.query_devices(where, "output")["default_samplerate"])
                self.playing = Playing(self.rate)
                self.stream = sd.OutputStream(device=where, channels=1, samplerate=self.rate, dtype="float32", latency="low",
                                              callback=self._more, extra_settings=settings)
                self.stream.start()
                return
            except Exception as error:
                problem = error
                self.close()
        raise CheddarError(f"I couldn't use the speaker for a call ({problem}).")

    def _more(self, out, frames, when, status):
        out[:, 0] = self.playing.take(frames)

    def close(self):
        if self.stream:
            stream, self.stream = self.stream, None
            stream.close()


class Call:
    def __init__(self, friend, number, outgoing, video):
        self.friend, self.id, self.outgoing = friend, number, outgoing
        self.asked_for_video = video
        self.state = "calling" if outgoing else "ringing"       # then talking, then over
        self.camera = video and outgoing        # are my pictures sent?
        self.muted = self.leaving = False       # leaving: I just told them that it ends
        self.began, self.answered = time.time(), None
        self.wire = self.pictures = self.speaker = self.watcher = None
        self.linked, self.unsent = threading.Event(), []        # is there a line yet, and what happened before that
        self.echo, self.level, self.step = Echo(), Level(), InStep()
        self.playing = 0.0                      # how loud the friend was just now
        self.out, self.some = deque(maxlen=40), threading.Condition()       # sound on its way out, newest last
        self.picture, self.number, self.picture_at = None, 0, 0.0           # what the friend's camera sees

    @property
    def name(self):
        return self.friend["name"]


class Calls:
    """`voice()` is the LocalVoice in use, or None. `speaker()` makes a Speaker."""

    def __init__(self, link, house=None, voice=lambda: None, tell=lambda words, quiet=False: None, alert=lambda words: None,
                 awake=lambda: True, page=lambda: None, speaker=None, ghost=lambda: False, chime=None):
        self.link, self.house, self.voice, self.tell, self.alert = link, house, voice, tell, alert
        self.awake, self.page, self.ghost = awake, page, ghost
        self.make_speaker = speaker or self._own_speaker
        self.chime = chime or self._chime
        self.call, self.lock = None, threading.RLock()
        link.ring = self.ring

    @staticmethod
    def _own_speaker():
        from .voice import _sounddevice
        return Speaker(_sounddevice())

    def _chime(self, notes):
        voice = self.voice()
        if voice:
            voice.play(tones(notes, 24000), 24000, listening=notes is RING)     # they may answer while it rings

    # -- calling somebody ---------------------------------------------------------------------------

    def start(self, friend, video=False):
        """Call a friend, one of `link.friends()`. Returns what to say."""
        if self.voice() is None:
            raise CheddarError("I need a microphone on this computer for calls. You can choose one on my Settings page.")
        with self.lock:
            if self.call:
                raise CheddarError(f"You're on a call with {self.call.name} already.")
            call = self.call = Call(friend, secrets.token_hex(16), True, video)
        name = friend["name"]
        try:
            status, wire = self.link.call(friend["id"], {"id": call.id, "kind": "ring", "video": video})
        except BaseException:
            self._drop(call)
            raise
        if wire is None:
            self._drop(call)
            raise CheddarError({"busy": f"{name} is on another call.",
                                "not_shared": f"{name} hasn't allowed calls from you. It's a switch in their Cheddar: Settings, Friends.",
                                "asleep": f"It's quiet time at {name}'s, so it didn't ring. I left word that you called.",
                                "no_mic": f"{name}'s Cheddar has no microphone, so you can't talk through it."}.get(
                                    status, f"{name}'s Cheddar couldn't take the call."))
        self._connected(call, wire)
        if call.state == "over":        # they thought better of it meanwhile
            return "Call ended."
        self._go(self._listen, call)
        self._go(self._send, call)
        self._go(self._wait, call)
        return f"Calling {name}."

    def _drop(self, call):
        with self.lock:
            call.state = "over"
            if self.call is call:
                self.call = None

    @staticmethod
    def _connected(call, wire):
        with call.some:
            call.wire, events = wire, call.unsent
        try:
            for event in events:
                wire.send(b"E", json.dumps({"event": event}).encode())
        except OSError:
            pass        # `_listen` will notice
        call.linked.set()
        if call.state == "over":
            wire.close()

    @staticmethod
    def _go(work, *given):
        threading.Thread(target=work, args=given, name="call", daemon=True).start()

    def _wait(self, call):
        """While it rings at the other end."""
        time.sleep(2.0)     # "Calling Fame" comes first
        while call.state == "calling":
            if time.time() - call.began > RING_FOR:
                self._over(call, f"{call.name} isn't answering.")
                return
            self.chime(WAIT)
            time.sleep(AGAIN - 2)

    # -- being called ---------------------------------------------------------------------------------

    def ring(self, friend, asked):
        """A friend's Cheddar calls. Runs on a thread of the link."""
        with self.lock:
            call = self.call
            if asked["kind"] == "video":
                if call and call.id == asked["id"] and call.friend["id"] == friend["id"] and call.state == "talking" and not call.pictures:
                    return "ringing", lambda wire: self._show(call, wire)
                return "error", None
            if call:
                self.tell(f"{friend['name']} tried to call you.", quiet=True)
                return "busy", None
            if self.voice() is None:
                self._missed(friend["name"])
                return "no_mic", None
            if not self.awake():
                self._missed(friend["name"])
                return "asleep", None
            call = self.call = Call(friend, asked["id"], False, asked["video"])

        def then(wire):
            self._connected(call, wire)
            self._go(self._send, call)
            self._listen(call)
        self._go(self._announce, call)
        return "ringing", then

    def _missed(self, name):
        self.tell(f"You missed a call from {name}.", quiet=True)
        self.alert(f"You missed a call from {name}.")

    def _announce(self, call):
        """While it rings here."""
        if not call.linked.wait(LINKED_IN):     # their computer went away just now
            return self._over(call, "")
        words = f"{call.name} is {'video calling' if call.asked_for_video else 'calling'}."
        self.alert(words)
        self.chime(RING)
        if call.state == "ringing":
            self.tell(f"{words} Say answer to answer, or decline to decline.")
        spoken = time.time()
        while call.state == "ringing":
            if time.time() - call.began > RING_FOR:
                self._event(call, "end")
                self._over(call, "")
            elif time.time() - spoken > AGAIN + 4:      # the first time, the words need some seconds as well
                self.chime(RING)
                spoken = time.time() - 4
            time.sleep(0.2)

    def expects(self, sentence):
        """Would this be an answer to the ringing, without my name in front? Then `handle` will take it."""
        call = self.call
        return bool(call and call.state == "ringing" and self._understood(sentence))

    @staticmethod
    def _understood(sentence):
        """("answer", without pictures), ("decline", False) or None."""
        t = re.sub(r"[^\w' ]+", " ", sentence.lower())
        t = re.sub(r"\s+", " ", t).strip()
        plain = text.bare(t)
        for word, forms in GREEK.items():
            if plain in forms:
                return word, False
        found = DECLINE.fullmatch(t)
        if found:
            return "decline", False
        found = ANSWER.fullmatch(t)
        return found and ("answer", bool(found["blind"]))

    def answer(self, video=True):
        with self.lock:
            call = self.call
            if not call or call.state != "ringing":
                raise CheddarError("Nobody is calling.")
            call.state = "answering"
        try:
            self._talk(call)
        except CheddarError as error:
            self._over(call, "")
            raise error
        call.camera = video and call.asked_for_video
        self._event(call, "answer")
        return ON_THE_LINE

    def decline(self):
        call = self.call
        if not call or call.state != "ringing":
            raise CheddarError("Nobody is calling.")
        self._event(call, "decline")
        self._over(call, "", missed=False)
        return "Declined."

    # -- on the line -------------------------------------------------------------------------------------

    def _talk(self, call):
        """Connect the microphone and the speaker."""
        voice = self.voice()
        if voice is None:
            raise CheddarError("My microphone is gone, so I can't take the call.")
        call.speaker = self.make_speaker()
        call.answered, call.state = time.time(), "talking"
        from .voice import Resampler
        call.to_speaker, call.from_speaker = Resampler(RATE, call.speaker.rate), Resampler(call.speaker.rate)
        voice.on_call(self.heard, lambda samples, rate: call.speaker.playing.mix(Resampler(rate, call.speaker.rate)(samples)))
        if call.asked_for_video:
            try:
                self.page()
            except Exception:
                log.exception("could not open the page for a call")

    def heard(self, sound):
        """The microphone heard this. Sends it on, and returns it without the friend's voice in it, for me to listen to."""
        call = self.call
        if not call or call.state != "talking" or not call.speaker:
            return sound
        played = call.from_speaker(call.speaker.playing.just_played())
        near, played = call.step(sound, played)
        clean = call.echo.clean(near, played)
        call.playing = max(0.9 * call.playing, float(np.mean(played ** 2)))
        if not call.muted:
            with call.some:
                call.out.append((np.clip(call.level(clean), -1, 1) * 32767).astype("<i2").tobytes())
                call.some.notify()
        # What is this faint next to the friend's voice is what is left of it. I shouldn't take orders from that.
        return clean if float(np.mean(clean ** 2)) > FAINT * call.playing else np.zeros_like(clean)

    def _send(self, call):
        """Everything that goes to the other side, except pictures."""
        told = 0.0
        try:
            while call.state != "over":
                with call.some:
                    if not call.out:
                        call.some.wait(0.5)
                    waiting = list(call.out)
                    call.out.clear()
                for sound in waiting:
                    call.wire.send(b"A", sound)
                if time.time() - told > PING:
                    told = time.time()
                    call.wire.send(b"E", b'{"event": "ping"}')
                    if not call.outgoing and not self._still_allowed(call):
                        self.hang_up()
        except OSError:
            self._lost(call)

    def _still_allowed(self, call):
        return any(f["id"] == call.friend["id"] and f["share"]["calls"] for f in self.link.friends())

    def _event(self, call, event):
        call.leaving = call.leaving or event in ("end", "decline")
        with call.some:
            if call.wire is None:
                call.unsent.append(event)
                return
        try:
            call.wire.send(b"E", json.dumps({"event": event}).encode())
        except OSError:
            pass

    def _listen(self, call):
        """Everything that comes from the other side, except pictures."""
        try:
            while call.state != "over":
                kind, data = call.wire.receive()
                if kind == b"A" and call.state == "talking" and len(data) % 2 == 0:
                    sound = np.frombuffer(data, "<i2").astype(np.float32) / 32768
                    call.speaker.playing.add(call.to_speaker(sound))
                elif kind == b"E":
                    self._happened(call, data)
        except OSError:
            self._lost(call)
        except Exception:
            log.exception("a call broke off")
            self._lost(call)

    def _happened(self, call, data):
        try:
            event = json.loads(data).get("event")
        except (ValueError, AttributeError, RecursionError):
            return
        if event == "end":
            words = "" if call.state == "talking" else f"{call.name} isn't answering." if call.outgoing else ""
            self._over(call, words)
        elif event == "decline" and call.state == "calling":
            self._over(call, f"{call.name} can't talk right now.")
        elif event == "answer" and call.state == "calling":
            try:
                self._talk(call)
            except CheddarError as error:
                self._event(call, "end")
                return self._over(call, str(error))
            self._go(self._dial_pictures, call)

    # -- pictures ---------------------------------------------------------------------------------------------

    def _dial_pictures(self, call):
        for _ in range(3):
            try:
                _, wire = self.link.call(call.friend["id"], {"id": call.id, "kind": "video", "video": True})
            except CheddarError:
                wire = None
            if wire:
                return self._show(call, wire)
            time.sleep(1)

    def _show(self, call, wire):
        """Pictures, both ways, for as long as the call lasts."""
        call.pictures = wire
        self._go(self._film, call, wire)
        try:
            while call.state == "talking":
                kind, data = wire.receive()
                if kind == b"V" and data[:3] == b"\xff\xd8\xff":
                    with call.some:
                        call.picture, call.number, call.picture_at = data, call.number + 1, time.time()
                        call.some.notify_all()
        except OSError:
            pass            # the sound may well go on
        finally:
            call.picture = None
            wire.close()

    def _film(self, call, wire):
        pinged = 0.0
        try:
            while call.state == "talking":
                started = time.time()
                frame = self.view(call) if call.camera else None
                if frame is not None:
                    wire.send(b"V", frame)
                elif started - pinged > PING:
                    pinged = started
                    wire.send(b"E", b"{}")
                time.sleep(max(0.02, 1 / PICTURES - (time.time() - started)))
        except OSError:
            pass

    def view(self, call):
        """What my camera sees just now, as a JPEG, or None."""
        if self.ghost() or not self.house or not self.house.watchers:
            return None
        if call.watcher not in self.house.watchers:
            call.watcher = self.house.in_front_of() or self.house.watchers[0]
        frame = call.watcher.current()
        if frame is None:
            return None
        scale = WIDE / frame.shape[1]
        return encode_jpeg(cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else frame, 60)

    def next_camera(self):
        call = self.call
        if call and self.house and self.house.watchers:
            at = self.house.watchers.index(call.watcher) if call.watcher in self.house.watchers else -1
            call.watcher = self.house.watchers[(at + 1) % len(self.house.watchers)]
            return call.watcher.name
        return ""

    # -- the end ------------------------------------------------------------------------------------------------

    def hang_up(self):
        call = self.call
        if not call:
            raise CheddarError("There is no call.")
        self._event(call, "end")
        self._over(call, "", missed=False, chime=False)
        return "Call ended."

    def _lost(self, call):
        if not call.leaving:        # otherwise they hung up as well because I did, and `_over` is on its way
            self._over(call, f"I lost the connection to {call.name}.")

    def _over(self, call, words, missed=True, chime=True):
        with self.lock:
            if call.state == "over":
                return
            before, call.state = call.state, "over"
            if self.call is call:
                self.call = None
        with call.some:
            call.some.notify_all()
        voice = self.voice()
        if voice:
            voice.on_call(None)
        for thing in (call.speaker, call.pictures, call.wire):
            if thing:
                try:
                    thing.close()
                except Exception:       # a sound card that is gone already
                    log.debug("closing a call", exc_info=True)
        if before == "ringing" and missed:
            self._missed(call.name)
        elif words:
            self.tell(words)
        elif before == "talking" and chime:
            self.chime(BYE)

    def stop(self):
        if self.call:
            self.hang_up()

    # -- what was said during a call ----------------------------------------------------------------------------------

    def handle(self, t, voice=None):
        """The answer, if this is about the call, or None."""
        call = self.call
        if not call:
            return None
        if call.state == "ringing":
            understood = self._understood(t)
            if not understood:
                return None
            return self.answer(not understood[1]) if understood[0] == "answer" else self.decline()
        if HANG_UP.fullmatch(t):
            return self.hang_up()
        if call.state != "talking":
            return None
        if UNMUTE.fullmatch(t):
            return self.mute(False)
        if MUTE.fullmatch(t):
            return self.mute(True)
        found = CAMERA.fullmatch(t)
        if found:
            return self.film(next(g for g in found.groups() if g) in ("on", "start", "show"))
        if re.fullmatch(r"(?:switch|change|next|other|use the other) camera", t):
            return f"Now the {self.next_camera()} camera."
        found = LOUDER.fullmatch(t)
        if found:
            up = (found["way"] or found["word"]) in ("up", "louder")
            call.speaker.playing.volume = min(3.0, max(0.1, call.speaker.playing.volume * (1.5 if up else 0.65)))
            return "Louder." if up else "Quieter."
        # The friend's voice comes out of the speaker here, so on a call nothing that is said does anything else.
        return "Not during a call. Say hang up first." if voice is not None else None

    def mute(self, on):
        if self.call:
            self.call.muted = on
        return "You're muted." if on else "They can hear you."

    def film(self, on):
        if not self.call:
            raise CheddarError("There is no call.")
        self.call.camera = on
        return f"{self.call.name} can see you now." if on else "Your camera is off."

    def status(self):
        """For the page."""
        call = self.call
        if not call:
            return None
        return {"name": call.name, "state": call.state, "video": call.asked_for_video, "camera": call.camera, "muted": call.muted,
                "sees": bool(call.picture) and time.time() - call.picture_at < 5, "cameras": len(self.house.watchers) if self.house else 0,
                "seconds": int(time.time() - call.answered) if call.answered else 0}

    def next_picture(self, after):
        """(number, jpeg) once there is one newer than `after`, or (after, None) when there is no call any more."""
        call = self.call
        while call and call.state == "talking":
            with call.some:
                if call.picture and call.number != after:
                    return call.number, call.picture
                call.some.wait(1.0)
        return after, None
