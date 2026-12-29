"""The same film at the same time in two homes. Each plays its own copy; what goes between them is only where it is and whether it runs.

Both sides hold one agreement: "from this moment the film runs from here", or "it stands here". Whoever pauses, goes on or jumps with their own remote or
mouse makes a new one, with a higher number, and the other side follows. The clocks of two computers differ, so moments are sent as "so many seconds from now".
"""

import logging
import math
import re
import secrets
import threading
import time
from dataclasses import dataclass, field

from . import CheddarError
from .handover import good_page
from .link import LinkError, clean

log = logging.getLogger("cheddar")

LEAD = 3.0              # seconds from "ready" to the start, so that both hear of it in time
JUMP = 3.0              # further away than this from what was agreed: somebody went there on purpose
DRIFT = 0.8             # and this is only running apart
SETTLE = 2.5            # that a player gets to do what it was told, before I look at it again
HEARTBEAT = 4.0
LOST = 30.0             # the other side doesn't answer
CLOSED = 15.0           # no film to be seen any more
ANSWER = 75.0           # that the other home gets to say yes
LONGEST = 100000.0      # seconds a film may have


@dataclass(frozen=True)
class Agreed:
    n: int
    by: str             # the id of the Cheddar on whose side it was made. With the same number the greater one counts
    playing: bool
    at: float | None    # where the film is at the moment `since`. None: one of the players doesn't say
    since: float
    why: str = ""       # "ad": something else is on there. "hand": it has to be moved by hand there

    @property
    def key(self):
        return self.n, self.by

    def place(self, now):
        return None if self.at is None else self.at + max(0.0, now - self.since) * self.playing


@dataclass
class Evening:
    id: str
    friend: str         # their id
    name: str
    lead: bool          # it was my idea
    title: str = ""
    phase: str = "asked"            # then "getting ready", "on", and over
    began: float = 0.0
    player: object = None
    mine: dict | None = None        # {"at", "length", "movable"} once this side is ready
    theirs: dict | None = None
    agreed: Agreed | None = None
    done: tuple | None = None       # the key of the agreement that my player has been told
    settle: float = 0.0
    away: bool = False              # my player shows something else, an ad most likely
    apart: int = 0
    trip: float = 0.0
    heard: float = 0.0
    gone: float | None = None
    news: threading.Event = field(default_factory=threading.Event)      # something to send
    look: threading.Event = field(default_factory=threading.Event)      # something to do with my player
    watching: threading.Thread | None = None
    sending: threading.Thread | None = None


def place(seconds):
    """1:02:05, as players show it."""
    s = round(seconds)
    return f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02}" if s >= 3600 else f"{s // 60}:{s % 60:02}"


def lasting(seconds):
    s = round(abs(seconds))
    if s < 100:
        return f"{s} second{'s' * (s != 1)}"
    return f"{round(s / 60)} minutes"


def _number(value, low, high):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and low <= value <= high else None


class Film:
    def __init__(self, friends, find, ask, tell, visit=lambda page: None, clock=time.monotonic):
        """`find(on)` returns a player, `ask(question, yes, no)` asks here and returns whether it could."""
        self.friends, self.link, self.find, self.ask, self.tell, self.visit, self.clock = friends, friends.link, find, ask, tell, visit, clock
        self.lock = threading.RLock()
        self.evening = None
        self.link.parts["film"] = self._asked

    # -- beginning ------------------------------------------------------------------------------------------------------------

    def invite(self, friend, title="", page="", player=None):
        """Ask the other home. What they say comes later, in words."""
        if not friend["share"]["together"]:
            raise CheddarError(f"First switch on Do things together for {friend['name']}, on the Settings page.")
        with self.lock:
            if self.evening:
                raise CheddarError(f"You're already watching with {self.evening.name}. Say: stop watching together.")
            e = self.evening = Evening(secrets.token_hex(8), friend["id"], friend["name"], True, clean(title, 80), began=self.clock(), player=player)
        try:
            status, _ = self.link.near(e.friend, {"do": "film", "id": e.id, "step": "ask", "title": e.title, "page": good_page(page) or "" if page else ""})
        except CheddarError:
            self.evening = None
            raise
        if status != "answered":
            self.evening = None
            raise CheddarError({"not_shared": f"{e.name} hasn't switched on Do things together yet."}.get(status, f"{e.name}'s Cheddar can't ask right now."))
        threading.Thread(target=self._talk, args=(e,), name="film", daemon=True).start()
        return f"I'm asking {e.name}."

    def _wanted(self, friend, what):
        """The other home would like to."""
        title, page = clean(what.get("title"), 80), good_page(what["page"]) if isinstance(what.get("page"), str) and 0 < len(what["page"]) <= 2000 else None
        with self.lock:
            if self.evening:
                return "busy", {}
            e = Evening(what["id"], friend["id"], friend["name"], False, title, began=self.clock())

            def yes():
                with self.lock:
                    if self.evening or self.clock() - e.began > ANSWER:
                        return "That's no longer going on."
                    e.phase, e.heard, self.evening = "getting ready", self.clock(), e
                self._send(e, "yes")
                threading.Thread(target=self._talk, args=(e,), name="film", daemon=True).start()
                if page:
                    self.visit(page)
                return "I've opened it. Say ready when you see it." if page else "Put it on, and say ready."

            def no():
                self._send(e, "no")
                return "Okay."
            if not self.ask(f"{e.name} wants to watch {title or 'a film'} with you. Shall we?", yes, no):
                return "busy", {}
        return "answered", {}

    def _send(self, e, step):
        """A word that needs no answer."""
        def work():
            try:
                self.link.near(e.friend, {"do": "film", "id": e.id, "step": step})
            except CheddarError:
                pass            # they notice by themselves
        e.sending = threading.Thread(target=work, name="film", daemon=True)
        e.sending.start()

    def _accepted(self, e):
        e.phase, e.heard = "getting ready", self.clock()
        if e.player is not None:
            try:
                self.ready(e.player)
                return self.tell(f"{e.name} is in. I paused yours until they're ready.")
            except CheddarError:
                e.player = None
        self.tell(f"{e.name} is in. Say ready when you have it on.")

    def ready(self, player=None, on=None):
        """The film is on here. Returns what to say."""
        e = self.evening
        if e is None or e.phase == "asked":
            raise CheddarError(f"{e.name} hasn't answered yet." if e else "You aren't watching anything together.")
        if e.phase == "on":
            return "It's already on."
        player = player or self.find(on)
        now = player.now()
        if now is None:
            raise CheddarError("I don't see a film here. Start it first, and then say ready.")
        player.pause()
        with self.lock:
            again, e.player = e.agreed, player
            e.mine = {"at": now.at, "length": now.length, "movable": now.movable}
            words = f"Okay. Waiting for {e.name}."
            if again:           # it runs already, and I had to be put in the right place by hand
                there = again.place(self.clock())
                if now.at is not None and there is not None and abs(now.at - there) > JUMP and not (e.theirs or {}).get("movable"):
                    raise CheddarError(f"That's {place(now.at)}. Go to {place(there)}, and then say ready.")
                e.phase = "on"
                self._agree(e, True, now.at, LEAD)
                words = "Okay, here we go."
            elif e.lead and e.theirs:
                words = self._begin(e)
        e.news.set()
        return words

    def _begin(self, e):
        """Both are ready. Only the one whose idea it was decides, so that there are never two starts."""
        mine, theirs = e.mine, e.theirs
        at = None if mine["at"] is None or theirs["at"] is None else mine["at"] if mine["at"] == theirs["at"] or not mine["movable"] or theirs["movable"] else theirs["at"]
        e.phase = "on"
        self._agree(e, True, at, LEAD)
        both = mine["length"], theirs["length"]
        if None not in both and abs(both[0] - both[1]) > max(20, 0.02 * both[0]):
            return f"Here we go. {e.name}'s is {lasting(both[1] - both[0])} {'longer' if both[1] > both[0] else 'shorter'} than yours, so it may be another version."
        return "Both ready. Here we go."

    # -- the agreement ----------------------------------------------------------------------------------------------------------------

    def _agree(self, e, playing, at, soon=0.0, why="", mine=False):
        """Make a new one. `mine`: my player is already like that."""
        n = e.agreed.n + 1 if e.agreed else 1
        e.agreed = Agreed(n, self.link.me, playing, at, self.clock() + soon, why)
        if mine:
            e.done, e.settle = e.agreed.key, self.clock() + SETTLE
        e.apart = 0
        e.news.set()
        e.look.set()

    def _packed(self, e):
        """What I know, for the moment at which it arrives there."""
        a, now = e.agreed, self.clock() + 0.75 * e.trip         # connecting takes one way and back, and then this has to get there
        return {"ready": e.mine, "agreed": a and {"n": a.n, "by": a.by, "playing": a.playing, "at": a.at, "since": round(a.since - now, 3), "why": a.why}}

    def _hear(self, e, what):
        """What the other side knows. Returns what to say about it, or None."""
        ready, a = what.get("ready"), what.get("agreed")
        now = self.clock()
        if isinstance(ready, dict):
            e.theirs = {"at": _number(ready.get("at"), 0, LONGEST), "length": _number(ready.get("length"), 0, LONGEST), "movable": ready.get("movable") is True}
        if isinstance(a, dict):
            n, since = _number(a.get("n"), 1, 1e9), _number(a.get("since"), -LONGEST, 60)
            if n is None or since is None or a.get("by") not in (self.link.me, e.friend) or not isinstance(a.get("playing"), bool):
                return None
            new, old = Agreed(int(n), a["by"], a["playing"], _number(a.get("at"), 0, LONGEST), now + since, a.get("why") if a.get("why") in ("ad", "hand") else ""), e.agreed
            if old is None or new.key > old.key:
                e.agreed = new
                e.look.set()
                if e.phase == "getting ready" and e.mine and not old:
                    e.phase = "on"
                    return "Here we go."
                return self._words(e, old, new, now) if old and e.phase == "on" else None
        elif e.lead and e.mine and e.theirs and not e.agreed:
            return self._begin(e)
        return None

    @staticmethod
    def _words(e, old, new, now):
        if new.why:
            return {"ad": f"{e.name} has an ad. I'm waiting for them.", "hand": f"{e.name} has to find the place by hand. I'm waiting for them."}[new.why]
        there, was = new.place(now), old.place(now)
        if None not in (there, was) and abs(there - was) > 2 * JUMP and old.why != "hand":
            return f"{e.name} went {'ahead' if there > was else 'back'} {lasting(there - was)}."
        return f"{e.name} paused." if old.playing and not new.playing else None

    # -- the other side ---------------------------------------------------------------------------------------------------------------------

    def _asked(self, friend, what):
        """On a thread of the link."""
        if not friend["share"]["together"]:
            return "not_shared", {}
        step, code = what.get("step"), what.get("id")
        if not isinstance(code, str) or not re.fullmatch(r"[0-9a-f]{16}", code):
            return "failed", {}
        if step == "ask":
            return self._wanted(friend, what)
        words, e = None, self.evening
        if e is None or e.id != code or e.friend != friend["id"]:
            return "answered", {"over": True}
        with self.lock:
            e.heard = self.clock()
            if step == "yes" and e.lead and e.phase == "asked":
                threading.Thread(target=self._accepted, args=(e,), name="film", daemon=True).start()
            elif step == "no" and e.phase == "asked":
                self.over(e, f"{e.name} can't right now.")
            elif step in ("stop", "ended"):
                self.over(e, f"{e.name} stopped watching together." if step == "stop" else None)
            elif step == "now" and e.phase != "asked":
                words = self._hear(e, what)
            answer = self._packed(e)
        if words:
            self.tell(words)
        return "answered", answer

    def _talk(self, e):
        """Tell the other side what's new, and hear from it now and then."""
        while self.evening is e:
            if e.phase == "asked":
                if self.clock() - e.began > ANSWER:
                    self.over(e, f"{e.name} didn't answer.")
                e.look.wait(0.5)
                continue
            e.news.clear()
            words, before = None, self.clock()
            try:
                with self.lock:
                    what = self._packed(e)
                status, answer = self.link.near(e.friend, {"do": "film", "id": e.id, "step": "now", **what}, 5)
                took = self.clock() - before
                e.trip = min(took, 0.7 * e.trip + 0.3 * took) if e.trip else took
                with self.lock:
                    if self.evening is not e:
                        return
                    if status == "answered" and answer.get("over") is True or status == "not_shared":
                        self.over(e, f"{e.name} stopped watching together.")
                    elif status == "answered":
                        e.heard = self.clock()
                        words = self._hear(e, answer)
            except LinkError:
                if self.clock() - e.heard > LOST:
                    self.over(e, f"I lost {e.name}'s Cheddar, so yours goes on alone.")
            if words:
                self.tell(words)
            if e.phase == "on" and not e.watching:
                e.watching = threading.Thread(target=self._watch, args=(e,), name="film", daemon=True)
                e.watching.start()
            e.news.wait(HEARTBEAT if e.agreed else 2.0)

    # -- my own player -----------------------------------------------------------------------------------------------------------------------------

    def _watch(self, e):
        while self.evening is e:
            e.look.clear()
            wait = 1.0
            try:
                if e.phase == "on":
                    wait = self.step(e)
            except Exception:
                log.exception("watching together went wrong")
            e.look.wait(wait)

    def step(self, e):
        """Look at my player once: do what was agreed, or see what somebody did here. Returns how long to wait."""
        found, every = e.player.now(), e.player.every
        words = None
        with self.lock:
            a, now = e.agreed, self.clock()
            if self.evening is not e or e.phase != "on":
                return every
            if found is None:
                e.gone = e.gone or now
                if now - e.gone > CLOSED:
                    self._send(e, "stop")
                    self.over(e, "The film is closed, so I stopped watching together.")
                return every
            e.gone = None
            length = e.mine["length"]
            if length and found.length and abs(found.length - length) > max(2, 0.01 * length):      # an ad, or the next one
                if (a.place(now) or 0) > length - 60:
                    self._send(e, "ended")
                    self.over(e)
                elif not e.away:
                    e.away = True
                    if a.playing:
                        self._agree(e, False, a.place(now), why="ad", mine=True)
                return every
            if e.away:
                e.away = False
                if a.why == "ad" and a.by == self.link.me:
                    self._agree(e, True, found.at, mine=found.playing is True)
                    return 0
                e.done = None
            if e.done != a.key:
                wait, words = self._follow(e, a, found, now)
            elif now < e.settle or found.playing is None:
                return every
            else:
                wait = self._seen(e, a, found, now)
        if words:
            self.tell(words)
        return every if wait is None else wait

    def _follow(self, e, a, found, now):
        """Do what was agreed. Returns how long to wait before the next step, and what to say."""
        there = a.place(now)
        if None not in (there, found.at) and abs(found.at - there) > (JUMP / 4 if found.movable else JUMP):
            if not (found.movable and e.player.seek(there + 0.2 * (a.playing and now >= a.since))) and abs(found.at - there) > JUMP:
                e.player.pause()
                e.phase, e.mine = "getting ready", None
                self._agree(e, False, there, why="hand", mine=True)
                return None, f"{e.name} is at {place(there)}. Go there too, and then say ready."
        if a.playing and now < a.since:         # not yet
            if found.playing is not False:
                e.player.pause()
            return min(a.since - now, 0.4), None
        if found.playing is not a.playing:
            (e.player.play if a.playing else e.player.pause)()
        e.done, e.settle, e.apart = a.key, now + SETTLE, 0
        return None, None

    def _seen(self, e, a, found, now):
        """My player does what was agreed, or somebody here did something else with it."""
        there = a.place(now)
        if e.mine["length"] and found.at is not None and found.at > e.mine["length"] - 2:
            self._send(e, "ended")
            self.over(e)
        elif found.playing != a.playing:
            self._agree(e, found.playing, None if there is None else found.at, mine=True)
        elif there is None or found.at is None:
            return None
        elif abs(found.at - there) > JUMP:
            self._agree(e, found.playing, found.at, mine=True)
        elif a.playing and abs(found.at - there) > DRIFT:
            e.apart += 1
            if e.apart < 3:             # one look may be wrong
                return None
            off = found.at - there
            if off < 0 and not (found.movable and e.player.seek(there + 0.2)):
                self._agree(e, True, found.at, mine=True)       # I'm behind and can't catch up, so the other one waits a moment
            elif off > 0:
                e.player.pause()
                time.sleep(off)
                e.player.play()
            e.apart, e.settle = 0, self.clock() + SETTLE
        else:
            e.apart = 0
        return None

    # -- what is said here ------------------------------------------------------------------------------------------------------------------------------

    def order(self, playing=None, by=None, to=None):
        """Pause, go on or jump, in both homes. Returns what to say, or None if nothing is on."""
        e = self.evening
        if e is None or e.phase != "on" or not e.agreed:
            return None
        with self.lock:
            a, now = e.agreed, self.clock()
            there = a.place(now)
            if by is not None or to is not None:
                if there is None or not e.mine["movable"] or not (e.theirs or {}).get("movable"):
                    raise CheddarError("I can't move the film in both homes. Move it yourself, and I'll wait for you." if there is not None else "I can't move this one.")
                there = min(max(0.0, there + by if to is None else to), e.mine["length"] or LONGEST)
            if playing and a.why and a.by != self.link.me:
                return self._words(e, a, a, now)
            playing = a.playing if playing is None else playing
            self._agree(e, playing, there, 1.0 if playing else 0.0)
        return "Okay."

    def leave(self):
        """Stop watching together. Both films stay as they are."""
        e = self.evening
        if e:
            self._send(e, "stop")
            self.over(e)
        return e

    def start(self):
        """There is nothing to do before somebody wants to watch."""

    def stop(self):
        """Cheddar ends."""
        e = self.leave()
        for t in (e.sending, e.watching) if e else ():
            if t and t is not threading.current_thread():
                t.join(3)

    def over(self, e, words=None):
        with self.lock:
            if self.evening is not e:
                return
            self.evening = None
        e.news.set()
        e.look.set()
        if words:
            self.tell(words)

    def shown(self):
        """For the page."""
        e = self.evening
        if not e:
            return None
        with self.lock:
            a = e.agreed
            there = a and a.place(self.clock())
            return {"name": e.name, "title": e.title, "phase": e.phase, "ready": e.mine is not None, "theirs": e.theirs is not None, "playing": bool(a and a.playing), "at": place(there) if there is not None else "",
                    "movable": bool(there is not None and e.mine and e.mine["movable"] and e.theirs and e.theirs["movable"])}

