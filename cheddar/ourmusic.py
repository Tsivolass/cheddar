"""The same song at the same moment in two homes, with one queue that both add to: "listen together with Fame".

Each home plays it on its own Spotify. Only the track's number and name, where it is and the queue go between them, so no music is sent.
The one whose idea it was keeps the queue and decides; the other says what somebody did there. Both keep to one agreement about time
(`agreement`): "from this moment the song runs from here".
"""

import logging
import math
import re
import secrets
import threading
import time
from dataclasses import asdict, dataclass, field

from . import CheddarError, lan
from .agreement import LONGEST, Agreed, ask_here, number, pack, unpack
from .link import LinkError, TooOld, clean

log = logging.getLogger("cheddar")

LEAD = 2.0              # seconds at least from a change to its moment, so that both hear of it in time
POLL = 2.5              # seconds between two looks at Spotify
OFF = 0.75              # seconds beside the agreement: then the two may be 1.5 apart
CORRECT_EVERY = 60.0    # seconds between two corrections
JUMP = 6.0              # further off than this: somebody went there on purpose
HEARTBEAT = 4.0
LOST = 30.0             # the other side doesn't answer, or Spotify shows nothing
ANSWER = 75.0
FAILS = 6               # commands in a row that Spotify didn't take
QUEUE = 100
AHEAD = 3               # songs of the queue that the other side knows of: a message is small
NOT_CONNECTED = "I'm not connected to Spotify yet. You can do that on the Control page."


@dataclass(frozen=True)
class Track:
    uri: str
    title: str
    by: str = ""
    length: float = 0.0

    def __str__(self):
        return f"{self.title} by {self.by}" if self.by else self.title


def clean_track(value):
    """A track as the other side or Spotify gives it, checked. None if it isn't one."""
    if not isinstance(value, dict) or not isinstance(value.get("uri"), str) or not re.fullmatch(r"spotify:track:[A-Za-z0-9]{1,40}", value["uri"]):
        return None
    return Track(value["uri"], clean(value.get("title"), 50) or "a song", clean(value.get("by"), 30), number(value.get("length"), 0, LONGEST) or 0.0)


def _item(item):
    """Spotify's description of a song. A song that it plays in place of another goes by the one that was asked for."""
    item = item if isinstance(item, dict) else {}
    artists = ", ".join(str(a.get("name", "")) for a in item.get("artists") or () if isinstance(a, dict))
    uri = (item.get("linked_from") or {}).get("uri") or item.get("uri")
    return clean_track({"uri": uri, "title": item.get("name"), "by": artists, "length": (item.get("duration_ms") or 0) / 1000})


class Unplayable(CheddarError):
    """Spotify won't play this song here."""


class Player:
    """This home's Spotify, and how long it takes to answer."""

    def __init__(self, spotify, clock=time.monotonic):
        self.spotify, self.clock, self.delay, self.measured = spotify, clock, 0.4, False

    def _timed(self, method, path, data=None, **query):
        """(answer, the middle of the time it took)"""
        began = self.clock()
        answer = self.spotify._call(method, path, data, **query)
        took = min(10.0, self.clock() - began)
        self.delay = took if not self.measured else 0.7 * self.delay + 0.3 * took
        self.measured = True
        return answer, began + took / 2

    def _player(self, method, path, data=None, **query):
        try:
            self._timed(method, "/me/player" + path, data, **query)
        except lan.Refused as error:
            if error.status == 404 and path == "/play":        # no device is awake
                try:
                    self._timed(method, "/me/player/play", data, device_id=self.spotify._device())
                    return
                except lan.Refused as again:
                    error = again
            if error.status in (403, 404) and path == "/pause":        # paused already, or nothing is playing
                return
            if error.status in (403, 404) and path == "/play" and data:
                raise Unplayable("Spotify won't play that song here.") from None
            raise CheddarError(f"Spotify had a problem (error {error.status}).") from None

    def look(self):
        """({"track", "playing", "at"} or None, the moment it was so)"""
        try:
            row, moment = self._timed("GET", "/me/player", market="from_token")
        except lan.Refused as error:
            raise CheddarError(f"Spotify had a problem (error {error.status}).") from None
        row = row or {}
        track = _item(row.get("item"))
        if not track:
            return None, moment
        return {"track": track, "playing": bool(row.get("is_playing")), "at": (row.get("progress_ms") or 0) / 1000}, moment

    def find(self, words):
        if not self.spotify.connected:
            raise CheddarError(NOT_CONNECTED)
        title, _, artist = words.partition(" by ")
        found = next(filter(None, map(_item, self.spotify._search("track", f"{title} {artist}".strip()))), None)
        if not found:
            raise CheddarError(f"I can't find {words} on Spotify.")
        return found

    def playable(self, track):
        """Is it there in this country? If Spotify doesn't say, playing it will."""
        try:
            row = self.spotify._call("GET", f"/tracks/{track.uri.rsplit(':', 1)[1]}", market="from_token")
        except lan.Refused as error:
            return error.status != 404
        except CheddarError:
            return True
        return not isinstance(row, dict) or row.get("is_playable") is not False

    def start(self, track, at):
        self._player("PUT", "/play", {"uris": [track.uri], "position_ms": max(0, int(at * 1000))})

    def pause(self):
        self._player("PUT", "/pause")

    def seek(self, at):
        self._player("PUT", "/seek", position_ms=max(0, int(at * 1000)))


@dataclass
class Session:
    id: str
    friend: dict
    lead: bool              # it was my idea
    began: float
    phase: str = "asked"            # then "on"
    queue: list = field(default_factory=list)       # there: only the song that is on and the next ones
    index: int = 0
    agreed: Agreed | None = None
    done: tuple | None = None       # the key of the agreement that my Spotify has been told
    settle: float = 0.0
    fresh: bool = False             # the next look says how well the last command landed
    lag: float = 0.0                # seconds that a command takes to be heard, beyond its answer
    odd: int = 0                    # looks in a row that don't fit: one may be wrong
    corrected: float = -math.inf
    off: float | None = None        # how far my song is from the agreement
    their_off: float | None = None
    their_delay: float = 0.0
    trip: float = 0.0
    heard: float = 0.0
    silent: float | None = None     # since when Spotify shows nothing
    fails: int = 0
    over: bool = False
    news: threading.Event = field(default_factory=threading.Event)
    look: threading.Event = field(default_factory=threading.Event)
    threads: list = field(default_factory=list)

    @property
    def name(self):
        return self.friend["name"]

    @property
    def current(self):
        return self.queue[self.index] if 0 <= self.index < len(self.queue) else None


class OurMusic:
    def __init__(self, a, kit, clock=time.monotonic):
        self.a, self.kit, self.clock = a, kit, clock
        self.lock = threading.RLock()
        self.session = None
        self.player = None

    @property
    def link(self):
        return self.a.friends.link

    def _spotify(self):
        """This computer's Spotify as a `Player`, or None if it isn't connected."""
        spotify = self.a.hands and self.a.hands.spotify
        if not spotify or not spotify.connected:
            return None
        if not self.player or self.player.spotify is not spotify:
            self.player = Player(spotify, self.clock)
        return self.player

    def tell(self, words):
        self.kit.announce(words, quiet=self.kit.quiet() or self.kit.playing())

    def _thread(self, e, work, *given, **more):
        t = threading.Thread(target=work, args=given, kwargs=more, name="our music", daemon=True)
        e.threads.append(t)
        t.start()

    def _near(self, e, **what):
        """(status, answer), and how long the line takes."""
        began = self.clock()
        status, answer = self.link.near(e.friend["id"], {"do": "music", "id": e.id, **what}, 5)
        took = self.clock() - began
        e.trip = min(took, 0.7 * e.trip + 0.3 * took) if e.trip else took
        return status, answer

    # -- beginning ------------------------------------------------------------------------------------------------------------

    def invite(self, friend, words=""):
        """Ask the other home. What they say comes later, in words."""
        name = friend["name"]
        if self.a.store.ghost:
            raise CheddarError("Ghost mode is on, so I don't tell anybody what you play.")
        if not friend["share"]["together"]:
            raise CheddarError(f"First switch on Do things together for {name}, on the Settings page.")
        if self.session:
            raise CheddarError(f"You're already listening with {self.session.name}. Say: stop listening together.")
        player = self._spotify()
        if not player:
            try:
                self.link.near(friend["id"], {"do": "music", "id": secrets.token_hex(8), "step": "nospotify"})
            except CheddarError:
                pass
            raise CheddarError(NOT_CONNECTED)
        track = player.find(words) if words else None
        e = Session(secrets.token_hex(8), friend, True, self.clock(), queue=[track] if track else [])
        with self.lock:
            if self.session:
                raise CheddarError("One at a time.")
            self.session = e
        try:
            status, _ = self._near(e, step="ask", title=str(track or ""))
        except TooOld:
            self.end(e)
            raise CheddarError(f"{name} needs a newer Cheddar.") from None
        except CheddarError:
            self.end(e)
            raise
        if status != "answered":
            self.end(e)
            raise CheddarError({"not_shared": f"{name} hasn't switched on Do things together yet.", "no_spotify": f"{name}'s Cheddar isn't connected to Spotify.",
                                "busy": f"{name} can't right now."}.get(status, f"{name}'s Cheddar can't ask right now."))
        self._thread(e, self._talk, e)
        return f"I'm asking {name}."

    def _wanted(self, friend, what):
        """The other home would like to."""
        name = friend["name"]
        if not self._spotify():
            self.tell(f"{name} wants to listen together, but I'm not connected to Spotify here.")
            return "no_spotify", {}
        if self.a.store.ghost or self.session:
            return "busy", {}
        e = Session(what["id"], friend, False, self.clock())

        def yes():
            with self.lock:
                if self.session or self.clock() - e.began > ANSWER:
                    return "That's no longer going on."
                e.phase, e.heard, self.session = "on", self.clock(), e
            self._thread(e, self._say, e, "yes")
            self._thread(e, self._watch, e)
            return "Okay."

        def no():
            self._thread(e, self._say, e, "no")
            return "Okay."
        title = clean(what.get("title"), 90)
        if not ask_here(self.a, self.kit, name, f"{name} wants to listen to {title or 'music'} with you. Shall we?", yes, no):
            return "busy", {}
        return "answered", {}

    def _say(self, e, step, **more):
        try:
            self._near(e, step=step, **more)
        except CheddarError:
            pass            # they notice by themselves

    def _accepted(self, e):
        """They said yes. Start with my song, or with whatever plays here."""
        e.heard = self.clock()
        player = self._spotify()
        found = None
        try:
            found, moment = player.look() if player else (None, 0.0)
        except CheddarError as error:
            log.info("listening together: %s", error)
        with self.lock:
            if self.session is not e:
                return
            e.phase = "on"
            if e.queue:
                self._agree(e, True, 0.0, self._ahead(e))
            elif found:
                e.queue = [found["track"]]
                soon = self._ahead(e)
                self._agree(e, found["playing"], found["at"] + (self.clock() - moment + soon) * found["playing"], soon * found["playing"])
            e.news.set()
        self._thread(e, self._watch, e)
        self.tell(f"{e.name} is in." if e.current else f"{e.name} is in. Say: add a song to our queue.")

    # -- what the one who leads decides ----------------------------------------------------------------------------------------------------

    def _ahead(self, e):
        """Seconds from now to the moment of a change."""
        return max(LEAD, 2 * max(self.player.delay if self.player else 0, e.their_delay) + 0.5)

    def _agree(self, e, playing, at, soon=0.0):
        n = e.agreed.n + 1 if e.agreed else 1
        e.agreed = Agreed(n, self.link.me, playing, at, self.clock() + soon)
        e.odd = 0
        e.news.set()
        e.look.set()

    def _go_to(self, e, index):
        e.index = index
        self._agree(e, True, 0.0, self._ahead(e))

    def _do(self, e, what, at=None, track=None, index=None, where=""):
        """Somebody did something, here or there. Only on the side that leads. Returns a sentence if there is something to say."""
        with self.lock:
            a = e.agreed
            if what == "add" and track:
                if len(e.queue) >= QUEUE:
                    return "The queue is full."
                ran_out = self._finished(e)
                e.queue.append(track)
                if e.phase == "on" and (not a or ran_out):
                    self._go_to(e, len(e.queue) - 1)
                e.news.set()
            elif e.phase != "on" or not a or not e.current:
                return None
            elif what == "pause" and a.playing:
                self._agree(e, False, a.place(self.clock()) if at is None else at)
            elif what == "play" and not a.playing:
                soon = self._ahead(e)
                self._agree(e, True, a.at if at is None else at + soon, soon)      # pressed there, it runs already
            elif what == "seek" and at is not None:
                soon = self._ahead(e) * a.playing
                self._agree(e, a.playing, at + soon, soon)
            elif what == "track" and track:
                e.queue.insert(e.index + 1, track)
                e.index += 1
                soon = self._ahead(e)
                self._agree(e, True, 0.0 if at is None else at + soon, soon)
            elif what == "skip" and index == e.index:
                if e.index + 1 >= len(e.queue):
                    return "There's nothing after this one in our queue."
                self._go_to(e, e.index + 1)
            elif what == "cant" and track and track.uri == e.current.uri:
                gone = e.queue.pop(e.index)
                if e.index < len(e.queue):
                    self._go_to(e, e.index)
                else:
                    e.index = max(0, e.index - 1)
                    self._agree(e, False, e.current.length if e.current else 0.0)
                words = f"{gone.title} can't be played {where}, so I skipped it."
                self.tell(words.replace(" there,", f" at {e.name}'s,"))
                self._thread(e, self._say, e, "skipped", title=gone.title, there=where == "here")
        return None

    @staticmethod
    def _finished(e):
        """Has the last song that was on run to its end?"""
        a, track = e.agreed, e.current
        return bool(a and track and not a.playing and track.length and (a.at or 0) >= track.length - 1)

    def _the_end_of_a_song(self, e):
        """The next one is agreed on a little before this one ends, so that both go on at the same moment."""
        with self.lock:
            a, track, now = e.agreed, e.current, self.clock()
            if not a or not a.playing or not track or not track.length:
                return
            ends = a.since + max(0.0, track.length - a.at)
            if e.index + 1 < len(e.queue) and now >= ends - self._ahead(e):
                e.index += 1
                self._agree(e, True, 0.0, max(0.0, ends - now))
            elif now >= ends:
                self._agree(e, False, track.length)

    # -- my own Spotify ---------------------------------------------------------------------------------------------------------------------

    def _watch(self, e):
        while self.session is e:
            e.look.clear()
            wait = POLL
            try:
                if self.a.store.ghost or not self._allowed(e):
                    self.leave("", "Listening together ended.")
                    break
                if e.lead:
                    self._the_end_of_a_song(e)
                elif self.clock() - e.heard > LOST:
                    self.end(e, f"I lost {e.name}'s Cheddar, so I stopped listening together.")
                    break
                wait = self.step(e)
                e.fails = 0
            except CheddarError as error:
                e.fails += 1
                if "Premium" in str(error):
                    self.leave("premium", str(error))
                elif e.fails >= FAILS:
                    self.leave("lost", "Spotify isn't answering here, so I stopped listening together.")
                else:
                    log.info("listening together: %s", error)
            except Exception:
                log.exception("listening together went wrong")
            e.look.wait(wait)

    def _allowed(self, e):
        return any(f["id"] == e.friend["id"] and f["share"]["together"] for f in self.link.friends())

    def step(self, e):
        """Look at my Spotify once: do what was agreed, or see what somebody did here. Returns how long to wait."""
        player = self._spotify()
        if not player:
            raise CheddarError(NOT_CONNECTED)
        a, track = e.agreed, e.current
        if not player.measured:
            player.look()
        if not a or not track:
            return POLL
        now = self.clock()
        early = player.delay / 2 + e.lag        # so much before its moment a command has to leave
        if e.done != a.key:
            if a.playing and now < a.since - early:
                return min(POLL, a.since - early - now)
            return self._follow(e, player, a, track, early)
        if now < e.settle:
            return max(0.05, e.settle - now)
        found, moment = player.look()
        if e.agreed is not a:           # changed while I looked
            return 0.0
        there = a.place(moment)
        ending = a.playing and track.length and there > track.length - 8 or self._finished(e)      # what Spotify does then is its own idea
        if not found:
            e.silent = e.silent or now
            if now - e.silent > LOST and not ending:
                self.leave("lost", "Spotify shows nothing here any more, so I stopped listening together.")
            return POLL
        e.silent = None
        if found["track"].uri != track.uri:
            if not ending and self._twice(e):
                self._by_hand(e, "track", found["at"], found["track"])
        elif found["playing"] != a.playing:
            if not ending and self._twice(e):
                self._by_hand(e, "play" if found["playing"] else "pause", found["at"])
        else:
            e.off = found["at"] - there
            if e.fresh and a.playing and abs(e.off) < 3:       # learn how late a command is heard
                e.lag = min(3.0, max(0.0, e.lag - e.off / 2))
            e.fresh = False
            if abs(e.off) > JUMP:
                if not ending and self._twice(e):
                    self._by_hand(e, "seek", found["at"])
                return POLL
            e.odd = 0
            if a.playing and abs(e.off) > OFF and now - e.corrected >= CORRECT_EVERY:
                e.corrected = now
                player.seek(a.place(self.clock() + player.delay / 2 + e.lag))
                e.settle, e.fresh = self.clock() + self._settle(player), True
        return POLL

    @staticmethod
    def _twice(e):
        e.odd += 1
        return e.odd >= 2

    @staticmethod
    def _settle(player):
        return max(1.5, 2 * player.delay + 1)

    def _follow(self, e, player, a, track, early):
        """Tell my Spotify what was agreed."""
        if a.playing:
            if not player.playable(track):
                self._cant(e, track)
                return 0.0
            try:
                player.start(track, a.at + max(0.0, self.clock() + player.delay / 2 + e.lag - a.since))
            except Unplayable:
                self._cant(e, track)
                return 0.0
            e.fresh = True
        else:
            player.pause()
        e.done, e.settle, e.odd = a.key, self.clock() + self._settle(player), 0
        return max(0.05, e.settle - self.clock())

    def _cant(self, e, track):
        e.done = e.agreed.key
        if e.lead:
            self._do(e, "cant", track=track, where="here")
        else:
            self._ask_lead(e, "cant", track=track)

    def _by_hand(self, e, what, at, track=None):
        """Somebody changed it here: then it changes for both."""
        e.odd = 0
        if e.lead:
            self._do(e, what, at=at, track=track)
        else:
            self._ask_lead(e, what, at=at, track=track)

    def _ask_lead(self, e, what, at=None, track=None, index=None):
        """Tell the other side what somebody did here. Returns what it says about that."""
        if at is not None and what != "pause":
            at += 0.75 * e.trip
        status, answer = self._near(e, step="do", what=what, at=at, track=track and asdict(track), index=index, **self._mine(e))
        if answer.get("over") is True or status == "not_shared":
            self.end(e, f"{e.name} stopped listening together.")
            return None
        e.heard = self.clock()
        self._take(e, answer.get("state"))
        words = answer.get("words")
        return clean(words, 100) if words else None

    # -- between the two -----------------------------------------------------------------------------------------------------------------------

    def _mine(self, e):
        return {"off": e.off, "delay": self.player.delay if self.player else 0}

    def _theirs(self, e, what):
        e.their_off = number(what.get("off"), -LONGEST, LONGEST)
        e.their_delay = number(what.get("delay"), 0, 10) or 0.0

    def _state(self, e):
        """What the one who leads knows, for the moment at which it arrives there."""
        a = e.agreed
        return {"agreed": a and pack(a, self.clock() + 0.75 * e.trip), "songs": [asdict(t) for t in e.queue[e.index:e.index + 1 + AHEAD]], "index": e.index,
                "count": len(e.queue)}

    def _take(self, e, state):
        """The other side's state, checked."""
        if not isinstance(state, dict) or not isinstance(state.get("agreed"), dict) or not isinstance(state.get("songs"), list):
            return
        new = unpack(state["agreed"], self.clock(), (e.friend["id"],))
        songs = [clean_track(s) for s in state["songs"][:1 + AHEAD]]
        index = number(state.get("index"), 0, QUEUE)
        if new is None or index is None or not all(songs):
            return
        with self.lock:
            if e.agreed and new.key < e.agreed.key:
                return
            e.index = int(index)
            e.queue = [None] * e.index + songs      # what was before doesn't matter here
            if not e.agreed or new.key > e.agreed.key:
                e.agreed, e.odd = new, 0
                e.look.set()

    def _talk(self, e):
        """The one who leads: wait for the yes, then say what is new, and hear from the other side now and then."""
        while self.session is e:
            e.news.clear()
            if self.a.store.ghost:
                self.leave("", "Listening together ended.")
                break
            if e.phase == "asked":
                if self.clock() - e.began > ANSWER:
                    self.end(e, f"{e.name} didn't answer.")
                e.news.wait(0.5)
                continue
            try:
                with self.lock:
                    state = self._state(e)
                status, answer = self._near(e, step="now", state=state, **self._mine(e))
                if answer.get("over") is True or status == "not_shared":
                    self.end(e, f"{e.name} stopped listening together.")
                else:
                    e.heard = self.clock()
                    self._theirs(e, answer)
            except LinkError:
                if self.clock() - e.heard > LOST:
                    self.end(e, f"I lost {e.name}'s Cheddar, so I stopped listening together.")
            e.news.wait(HEARTBEAT)

    def asked(self, friend, what):
        """On a thread of the link."""
        step, code = what.get("step"), what.get("id")
        if step == "ask":
            return self._wanted(friend, what)
        if step == "nospotify":
            self.tell(f"{friend['name']} wanted to listen together, but their Cheddar isn't connected to Spotify.")
            return "answered", {}
        e = self.session
        if e is None or e.id != code or e.friend["id"] != friend["id"]:
            return "answered", {"over": True}
        if self.a.store.ghost:
            return "answered", {"over": True}
        e.heard = self.clock()
        if step == "yes" and e.lead and e.phase == "asked":
            self._thread(e, self._accepted, e)
        elif step == "no" and e.lead and e.phase == "asked":
            self.end(e, f"{e.name} can't right now.")
        elif step == "stop":
            why = {"premium": f"{e.name}'s Spotify needs Premium for this, so we stopped listening together.",
                   "lost": f"{e.name}'s Spotify stopped answering, so we stopped listening together."}.get(what.get("why"), f"{e.name} stopped listening together.")
            self.end(e, why)
        elif step == "skipped" and not e.lead:
            title, where = clean(what.get("title"), 50) or "a song", f"at {e.name}'s" if what.get("there") is True else "here"
            self.tell(f"{title} can't be played {where}, so it was skipped.")
        elif step == "now" and not e.lead:
            self._theirs(e, what)
            self._take(e, what.get("state"))
            return "answered", self._mine(e)
        elif step == "do" and e.lead:
            self._theirs(e, what)
            words = self._do(e, what.get("what"), number(what.get("at"), 0, LONGEST), clean_track(what.get("track")), what.get("index"), where="there")
            return "answered", {"state": self._state(e), "words": words}
        return "answered", {}

    # -- what is said or pressed here -------------------------------------------------------------------------------------------------------------

    def _on(self):
        e = self.session
        return e if e and e.phase == "on" else None

    def add(self, words, now=False):
        """A song into the queue. `now`: play it now, if something else is on."""
        e = self.session
        if e is None:
            return None
        if not e.lead and e.phase != "on":
            return None
        player = self._spotify()
        if not player:
            raise CheddarError(NOT_CONNECTED)
        track = player.find(words)
        what = "track" if now and e.agreed else "add"
        said = self._do(e, what, track=track) if e.lead else self._ask_lead(e, what, track=track)
        return said or (f"{track}, for you both." if now else f"Added {track} to our queue.")

    def order(self, what):
        """"pause", "play" or "skip" for both homes. None if nothing is on."""
        e = self._on()
        if e is None:
            return None
        said = self._do(e, what, index=e.index) if e.lead else self._ask_lead(e, what, index=e.index)
        return said or "Okay."

    def coming(self):
        """What is on and what comes, in words. None if nothing is on."""
        e = self._on()
        if e is None:
            return None
        ahead = [t for t in e.queue[e.index + 1:e.index + 1 + AHEAD] if t]
        if not ahead:
            return "Nothing comes after this one. Say: add a song to our queue."
        return f"Next is {ahead[0]}" + (f", then {ahead[1].title}." if len(ahead) > 1 else ".")

    def leave(self, why="", words=None):
        """Stop. What plays in each home goes on playing."""
        e = self.session
        if e:
            self._thread(e, self._say, e, "stop", why=why)
            self.end(e, words)
        return e

    def end(self, e, words=None):
        with self.lock:
            if self.session is not e:
                return
            self.session, e.over = None, True
        e.news.set()
        e.look.set()
        if words:
            self.tell(words)

    def start(self):
        """There is nothing to do before somebody wants to listen."""

    def stop(self):
        e = self.leave()
        for t in e.threads if e else ():
            if t is not threading.current_thread():
                t.join(3)

    def shown(self):
        """For the page."""
        e = self.session
        if not e:
            return None
        with self.lock:
            a, track = e.agreed, e.current
            apart = None if e.off is None or e.their_off is None else round(abs(e.off - e.their_off), 1)
            return {"name": e.name, "phase": e.phase, "title": str(track) if track else "", "playing": bool(a and a.playing), "apart": apart,
                    "next": [str(t) for t in e.queue[e.index + 1:e.index + 1 + AHEAD] if t]}
