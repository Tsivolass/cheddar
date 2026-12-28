"""Music, timers and calls that come along when the owner goes to another room.

Which speaker belongs to which room is what the owner said: a Spotify device for music, and this computer or another one of theirs for what I
say. Nothing moves by itself until this is switched on, and only for the owner's own face. Another computer takes part if it is linked as an
own one on both sides and has this switched on as well."""

import logging
import platform
import threading
import time

from . import CheddarError, lan, pc, text
from .handover import there
from .link import clean

log = logging.getLogger("cheddar")

SETTLE = 8              # seconds in another room before anything moves: not just passing through
EMPTY = 4               # seconds that nobody was left in the first room
SEEN = 120              # seconds since the face was recognised, if they never left the picture
ASK_EVERY = 5           # seconds between two questions to an own computer whether the owner is there
ALARM_FOR = 90          # seconds after an alarm rang here for another computer in which "stop" is meant for it
HERE = "here"


class Follow:
    def __init__(self, assistant, kit, clock=time.time):
        self.assistant, self.kit, self.clock = assistant, kit, clock
        self.friends, self.store = assistant.friends, assistant.store
        self.at, self.at_since = None, 0.0         # (room, computer) where the owner is, and since when
        self.held = None                           # where the owner was when they said themselves where the music should play
        self.home, self.empty_since = None, 0.0    # the same for where the music belongs, and since when nobody is there
        self.elsewhere, self.asked_at = None, 0.0  # (room, computer) from an own computer that sees the owner
        self.alarm = None                          # (own computer, until when) that rang through me
        self.stopping, self.thread = threading.Event(), None
        self.friends.link.parts.update({"with you": self._with_you, "speak": self._speak, "hush": self._hush, "take call": self._take_call, "give call": self._give_call})
        if assistant.routines:
            self.tell, assistant.routines.tell = assistant.routines.tell, self.told

    # -- what the owner chose ---------------------------------------------------------------------------------------------

    @property
    def on(self):
        return bool(self.store.get_state("follow me", False))

    def switch(self, on):
        self.store.set_state("follow me", bool(on))

    def speakers(self):
        """{room: name of the Spotify device}"""
        return self.store.get_state("room speakers", {})

    def voices(self):
        """{room: "here" or the id of an own computer that speaks there}"""
        return self.store.get_state("room voices", {})

    def rooms(self):
        rows = [r.name for r in self.assistant.house.rooms] if self.assistant.house else []
        return list(dict.fromkeys([*rows, self.store.room, *self.speakers(), *self.voices()]))

    def set(self, state, room, value):
        """`state`: "room speakers" or "room voices". Without a value the room has none."""
        rows = {r: v for r, v in self.store.get_state(state, {}).items() if not text.same_exact(r, room)}
        room = next((r for r in self.rooms() if text.same_exact(r, room)), room)
        self.store.set_state(state, dict([*rows.items(), *([(room, value)] if value else [])][-20:]))

    def _own(self):
        return [f for f in self.friends.link.friends() if f["own"]] if self.friends.on else []

    @staticmethod
    def _of(rows, room):
        return next((v for r, v in rows.items() if text.same_exact(r, room)), None)

    # -- where the owner is ---------------------------------------------------------------------------------------------------

    def _seen_here(self):
        """The room of this computer's cameras where the owner is, or None."""
        owner, house = self.store.get_state("owner", ""), self.assistant.house
        if not owner or not house or self.store.ghost:
            return None
        now = self.clock()
        found = [(r.recognised_at.get(owner, 0.0), r) for r in house.rooms if owner in r.names and now - r.recognised_at.get(owner, 0.0) < SEEN]
        return max(found, key=lambda f: f[0])[1] if found else None

    def whereabouts(self):
        """(room, computer that speaks there) of the owner, or None. Asks the own computers only if I don't see them myself."""
        room = self._seen_here()
        if room:
            self.elsewhere = None
            return room.name, self._of(self.voices(), room.name) or HERE
        now = self.clock()
        if now - self.asked_at >= ASK_EVERY:
            self.asked_at, self.elsewhere = now, self._ask_around()
        return self.elsewhere

    def _ask_around(self):
        for f in self._own():
            try:
                status, answer = self.friends.link.near(f["id"], {"do": "with you"}, 2)
            except CheddarError:
                continue
            if status == "answered" and answer.get("here") is True:
                return clean(answer.get("room"), 40).lower() or f["called"], f["id"]
        return None

    def _people(self, place):
        """Is anybody still there?"""
        rooms = self.assistant.house.rooms if self.assistant.house else []
        mine = next((r for r in rooms if r.name == place[0]), None)
        if mine or place[1] == HERE:
            return mine.people if mine else 0
        try:
            status, answer = self.friends.link.near(place[1], {"do": "with you"}, 2)
        except CheddarError:
            return 0
        return answer.get("people") if status == "answered" else 0

    # -- music comes along -------------------------------------------------------------------------------------------------------

    def tick(self):
        """Every second while it is on."""
        now, place = self.clock(), self.whereabouts()
        if place != self.at:
            self.at, self.at_since = place, now
        if place is None or place == self.held:
            return
        self.held = None
        if self.home is None or self.home == place:
            self.home, self.empty_since = place, now
        elif now - self.at_since >= SETTLE - EMPTY:
            if self._people(self.home):
                self.empty_since = now
            elif now - self.at_since >= SETTLE and now - self.empty_since >= EMPTY:
                before, self.home = self.home, place
                self._bring(before[0], place[0])

    def _bring(self, before, room):
        """The music that plays on the speaker of one room goes on in another, if that one has a speaker."""
        spotify, first, then = self._spotify(), self._of(self.speakers(), before), self._of(self.speakers(), room)
        if not spotify or not spotify.connected or not first or not then or text.same_exact(first, then):
            return
        playing = spotify.now()
        if playing and playing["playing"] and self._is(playing["device"], first):
            self._move(then)
            self.kit.note(f"The music moved to the {room}.")

    def _spotify(self):
        return self.assistant.hands.spotify if self.assistant.hands else None

    @staticmethod
    def _is(device, name):
        return device.lower() == platform.node().lower() if name == HERE else pc.likeness(name, device) >= 0.7

    def _move(self, name):
        spotify = self._spotify()
        devices = spotify.devices()
        device = next((d for d in devices if self._is(d.get("name", ""), name)), None) or (
            next((d for d in devices if d.get("type") == "Computer"), None) if name == HERE else pc.closest(name, devices, lambda d: d.get("name", ""), least=0.7)[0])
        if not device:
            raise CheddarError("Spotify isn't open on this computer." if name == HERE else f"Spotify doesn't see {name} right now. Is it switched on?")
        try:
            spotify.move(device["id"])
        except lan.Refused as error:
            raise CheddarError(f"Spotify couldn't move the music (error {error.status}).") from None

    def music_to(self, room):
        """They asked for it. `room`: its name, or "here"."""
        spotify = self._spotify()
        if not spotify or not spotify.connected:
            raise CheddarError("I can only move music that plays on Spotify, and that isn't connected. It's on the Settings page.")
        playing = spotify.now()
        if not playing:
            raise CheddarError("No music is playing on Spotify.")
        if room == HERE:
            seen = self._seen_here()
            room = seen.name if seen else self.store.room
            speaker = self._of(self.speakers(), room) or HERE
        else:
            speaker = self._of(self.speakers(), room)
            if not speaker:
                raise CheddarError(f"I don't know the speaker in the {room}. Say: my {room} speaker is called, and then its name in Spotify.")
        self._move(speaker)
        place = next((r for r in self.rooms() if text.same_exact(r, room)), room)
        self.home, self.held = (place, self._of(self.voices(), place) or HERE), self.at       # it stays there until they go somewhere else
        return f"It plays in the {place}."

    # -- timers and reminders are said where the owner is ------------------------------------------------------------------------------

    def told(self, message, quiet=False):
        """In place of `routines.tell`."""
        computer = self.at[1] if self.at and self.on and not quiet else HERE
        friend = next((f for f in self._own() if f["id"] == computer), None)
        if not friend:
            return self.tell(message, quiet=quiet)
        rings = bool(self.assistant.routines.ringing)

        def work():
            try:
                status, _ = self.friends.link.near(friend["id"], {"do": "speak", "words": message[:600], "rings": rings}, 4)
            except CheddarError:
                status = ""
            self.tell(message, quiet=status == "answered")      # written down here, or said here after all
        threading.Thread(target=work, name="follow", daemon=True).start()

    def hush(self):
        """Somebody says stop to an alarm that another computer rang through me. False if there was none."""
        alarm, self.alarm = self.alarm, None
        if not alarm or self.clock() > alarm[1]:
            return False
        try:
            self.friends.link.near(alarm[0], {"do": "hush"}, 3)
        except CheddarError as error:
            log.info("could not stop the alarm there: %s", error)
        return True

    # -- what an own computer asks. On a thread of the link. ------------------------------------------------------------------------------

    def _allowed(self, friend):
        return friend["own"] and self.on

    def _with_you(self, friend, what):
        if not self._allowed(friend) or self.store.ghost:
            return "not_shared", {}
        room, rooms = self._seen_here(), self.assistant.house.rooms if self.assistant.house else []
        return "answered", {"here": bool(room), "room": room.name if room else "", "people": sum(r.people for r in rooms)}

    def _speak(self, friend, what):
        words = what.get("words")
        if not self._allowed(friend) or not isinstance(words, str) or not words.strip():
            return "not_shared", {}
        if what.get("rings") is True:
            self.alarm = friend["id"], self.clock() + ALARM_FOR
        self.kit.announce(clean(words, 600))
        return "answered", {}

    def _hush(self, friend, what):
        if not self._allowed(friend):
            return "not_shared", {}
        self.assistant.routines.heard()
        return "answered", {}

    # -- a call comes along -------------------------------------------------------------------------------------------------------------------

    def _call(self):
        call = self.assistant.calls.call if self.assistant.calls else None
        if not call or call.state != "talking":
            raise CheddarError("There is no call.")
        return call

    def move_call(self, friend):
        """The call goes on at another own computer, which calls the same person. Returns what to say."""
        call, calls = self._call(), self.assistant.calls
        asked = {"do": "take call", "friend": call.friend["id"], "video": call.camera}
        status, answer = self.friends.link.near(friend["id"], {**asked, "check": True})
        if status != "answered":
            called = text.capitalize(there(friend))
            raise CheddarError(answer.get("text") if status == "failed" and isinstance(answer.get("text"), str) else
                               f"{called} doesn't take calls from here yet. Link it as your own computer and switch on Follow me on its Tools page.")
        calls.moving(call, friend["id"])
        status, answer = self.friends.link.near(friend["id"], asked)
        if status != "answered":
            raise CheddarError(f"{text.capitalize(there(friend))} couldn't take the call.")
        if calls.call is call:
            calls.hang_up()
        return f"{call.name} is being called from {there(friend)}."

    def _take_call(self, friend, what):
        if not self._allowed(friend):
            return "not_shared", {}
        calls = self.assistant.calls
        other = next((f for f in self.friends.link.friends() if f["id"] == what.get("friend") and not f["own"]), None)
        if not other:
            raise CheddarError("That computer isn't linked with that friend. Link them there first, on its Settings page.")
        if not calls or calls.voice() is None:
            raise CheddarError("That computer has no microphone.")
        if calls.call:
            raise CheddarError("That computer is on a call already.")
        if what.get("check") is not True:
            threading.Thread(target=self._call_again, args=(other, what.get("video") is True), name="follow", daemon=True).start()
        return "answered", {}

    def _call_again(self, friend, video):
        """The first computer hangs up in this very moment, so it may take a few tries."""
        problem = ""
        for _ in range(4):
            if self.stopping.wait(1.0):
                return
            try:
                self.assistant.calls.start(friend, video)
                return
            except CheddarError as error:
                problem = str(error)
        self.kit.announce(problem)

    def call_here(self):
        """Bring the call from another own computer to this one."""
        problem = "There is no call to move."
        for f in self._own():
            try:
                status, answer = self.friends.link.near(f["id"], {"do": "give call"})
            except CheddarError as error:
                problem = str(error)
                continue
            if status == "answered":
                return "One moment."
            if status == "not_shared":
                problem = f"{text.capitalize(there(f))} doesn't hand over calls yet. Switch on Follow me on its Tools page."
        raise CheddarError(problem)

    def _give_call(self, friend, what):
        if not self._allowed(friend):
            return "not_shared", {}
        self._call()

        def work():
            try:
                self.move_call(friend)
            except CheddarError as error:
                self.kit.announce(str(error))
        threading.Thread(target=work, name="follow", daemon=True).start()
        return "answered", {}

    # -- running ----------------------------------------------------------------------------------------------------------------------------------

    def start(self):
        self.stopping.clear()
        self.thread = threading.Thread(target=self._run, name="follow", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        said = 0.0
        while not self.stopping.wait(1.0):
            if not self.on:
                self.at = self.home = None
                continue
            try:
                self.tick()
            except CheddarError as error:
                if time.monotonic() - said > 600:       # the same problem over and over helps nobody
                    said = time.monotonic()
                    self.kit.note(str(error))
            except Exception:
                log.exception("following the owner failed")
                self.stopping.wait(30)
