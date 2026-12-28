"""Fell asleep: when somebody has clearly fallen asleep on the sofa, at the desk or in bed, Cheddar asks once, quietly, whether they are awake. A minute
without a move or an answer later it pauses the music, and turns off the TV and the lights. Off until it is switched on, and it never touches the computer's power.

Sitting still in front of a film is not being asleep, however long: only somebody who lies down, or whose head has sunk to the shoulders, can be.
"""

import logging
import threading
import time
from collections import deque
from datetime import datetime

import numpy as np

from . import CheddarError, text
from .body import L_EAR, L_HIP, L_SHOULDER, NOSE, R_EAR, R_HIP, R_SHOULDER, SURE, height_of_head
from .detect import iou

log = logging.getLogger("cheddar")

EVERY = 10                  # seconds between two looks
FOR = 12 * 60               # seconds of lying still, or with the head down
QUIET = 4 * 60              # ...the last of them without a single move
MOVES = 2                   # that a sleeper may make in all that time
MOVED = 0.18                # of the size of the upper body: less is only the camera's noise
JOINTS = 2                  # that have to move together
LOST = 90                   # seconds without being seen, under a blanket for example
ANSWER = 60                 # seconds to say something or move
AGAIN = 45 * 60             # after somebody turned out to be awake
EVENING, MORNING = 21, 7    # outside of these hours only while something plays
PLAYS = 5 * 3600            # seconds that music may have been playing since it was asked for
BACK = 12 * 3600            # seconds during which it can all be turned on again
DOWN = 0.35                 # height of the head over the shoulders, in shoulder widths. Upright it's about 0.9
FLAT = 55                   # degrees from upright


def _middle(p, *joints):
    seen = [p[j, :2] for j in joints if p[j, 2] > SURE]
    return np.mean(seen, axis=0) if seen else None


def _tilt(low, high):
    """Degrees between a line and straight up."""
    across, up = high[0] - low[0], low[1] - high[1]
    return float(np.degrees(np.arctan2(abs(across), up)))


def sleeps_like_this(p):
    """Is this how somebody sleeps: lying, or with the head down? None if it can't be told."""
    shoulders, hips, head = _middle(p, L_SHOULDER, R_SHOULDER), _middle(p, L_HIP, R_HIP), _middle(p, L_EAR, R_EAR, NOSE)
    if shoulders is None:
        return None
    if hips is not None and _tilt(hips, shoulders) > FLAT:
        return True
    if hips is None and head is not None and _tilt(shoulders, head) > FLAT:
        return True
    height = height_of_head(p)
    if height is not None and height < DOWN:
        return True
    return False if head is not None else None


def size_of(p):
    """Of the upper body, in pixels, from whatever can be seen of it."""
    sure = p[p[:, 2] > SURE, :2]
    if len(sure) < 3:
        return None
    shoulders, hips = _middle(p, L_SHOULDER, R_SHOULDER), _middle(p, L_HIP, R_HIP)
    long = np.linalg.norm(shoulders - hips) if shoulders is not None and hips is not None else 0
    wide = np.linalg.norm(p[L_SHOULDER, :2] - p[R_SHOULDER, :2]) if min(p[L_SHOULDER, 2], p[R_SHOULDER, 2]) > SURE else 0
    return float(max(long, wide, 0.25 * np.ptp(sure, axis=0).max(), 12))


def moved(before, after, share=MOVED):
    """Did at least two joints move, and not just in the noise?"""
    size = size_of(before)
    both = (before[:, 2] > SURE) & (after[:, 2] > SURE)
    if size is None or both.sum() < 3:
        return False
    return int((np.linalg.norm(after[both, :2] - before[both, :2], axis=1) > share * size).sum()) >= JOINTS


class Sleeper:
    """Somebody in the picture of one camera, over the last minutes."""

    def __init__(self, box, now):
        self.box, self.last, self.since = box, now, now
        self.points, self.looks = deque(maxlen=3), deque()      # looks: (when, sleeps like this, moved)

    def see(self, box, points, now):
        self.box, self.last = box, now
        way = sleeps_like_this(points)
        # Against the middle of the last looks, since one of them may have been a wild guess.
        moves = len(self.points) == self.points.maxlen and moved(np.median(self.points, axis=0), points)
        self.points.append(points)
        self.looks.append((now, way, moves))
        while now - self.looks[0][0] > FOR:
            self.looks.popleft()

    def asleep(self, now):
        told = [way for _, way, _ in self.looks if way is not None]
        return (now - self.since >= FOR and len(self.looks) >= 0.6 * FOR / EVERY and len(told) >= 0.5 * len(self.looks) and sum(told) >= 0.85 * len(told)
                and sum(m for _, _, m in self.looks) <= MOVES and not any(m for t, _, m in self.looks if now - t < QUIET))


class Dozing:
    """`ask(question)` says it quietly. `note(line)` only writes it down. `busy()`: a call, a game or an alarm. `heard()`: when somebody last said something to me."""

    def __init__(self, store, house, hands, ask, note, busy=lambda: False, heard=lambda: 0.0, body=None, clock=time.time):
        self.store, self.house, self.hands, self.ask, self.note, self.busy, self.heard, self.body, self.clock = store, house, hands, ask, note, busy, heard, body, clock
        self.people = {}            # name of a camera: [Sleeper]
        self.asked = None           # (when, camera, [how each of them lay then], how many looks they moved in)
        self.awake_at = 0.0         # when somebody turned out to be awake
        self.stopping, self.thread = threading.Event(), None

    @property
    def on(self):
        return self.store.get_state("notice sleep", False)

    # -- looking ----------------------------------------------------------------------------------------------------------

    def tick(self):
        now = self.clock()
        if not self.on or self.store.ghost or not self.house or self.busy():
            self.people, self.asked = {}, None
            return
        if self.asked:
            return self._wait(now)
        for w in self.house.working:
            if w.dark:
                self.people.pop(w.name, None)
            else:
                self._see(w, now)
        w = self._somebody_asleep(now)
        if w and now - self.awake_at > AGAIN and self._worth_it(now):
            self.asked = now, w.name, [np.median(s.points, axis=0) for s in self.people[w.name]], 0
            self.ask("Are you awake?")
            self.asked = self.clock(), *self.asked[1:]

    def _see(self, w, now):
        """Whoever this camera sees, and how they lie or sit."""
        sleepers, frame = self.people.setdefault(w.name, []), w.current()
        if frame is None:
            return
        for box in list(w.people)[:4]:
            mine = max((s for s in sleepers if s.last < now), key=lambda s: iou(s.box, box), default=None)
            if mine is None or iou(mine.box, box) < 0.3:
                mine = Sleeper(box, now)
                sleepers.append(mine)
            mine.see(box, self._points(frame, box), now)
        self.people[w.name] = [s for s in sleepers if now - s.last < LOST]

    def _points(self, frame, box):
        if self.body is None:
            from .body import Body
            self.body = Body()
        return self.body.points(frame, box)

    def _somebody_asleep(self, now):
        """The camera that sees everybody in a room asleep, or None."""
        for room in self.house.rooms:
            views = [(w, self.people.get(w.name) or []) for w in room.cameras]
            if any(s for _, sleepers in views for s in sleepers if not s.asleep(now)):
                continue        # with somebody who is awake, or whom I don't know enough about yet
            w, sleepers = max(views, key=lambda v: len(v[1]), default=(None, []))
            if sleepers and room.people <= len(sleepers) and self._mine(room):
                return w
        return None

    def _mine(self, room):
        """Not somebody else for sure: guests may sleep with the light on."""
        owner = self.store.get_state("owner", "")
        return not owner or not room.names or owner in room.names

    @property
    def playing(self):
        hands = self.hands
        return bool(hands and hands.playing_since and not hands.paused and self.clock() - hands.playing_since < PLAYS)

    def _worth_it(self, now):
        idle = self.hands.computer.idle()
        if idle is not None and idle < QUIET:
            return False        # somebody is at the computer
        hour = datetime.fromtimestamp(now).hour
        return hour >= EVENING or hour < MORNING or self.playing or bool(self.hands.tv.known) and self.hands.tv.is_on

    # -- after the question ---------------------------------------------------------------------------------------------------

    def _wait(self, now):
        when, name, lay, moves = self.asked
        w, idle = self.house.camera(name), self.hands.computer.idle()
        if w is None or self.heard() > when or idle is not None and idle < now - when:
            return self.awake()
        frame = w.current()
        if frame is None or len(w.people) > len(lay) or w.shared.people > len(lay):
            return self.awake()     # somebody came in, or got up
        now_ = [self._points(frame, box) for box in w.people]
        still = all(any(not moved(before, p) for before in lay) for p in now_) and len(now_) == len(lay)
        moves += not still
        self.asked = when, name, lay, moves
        if moves >= 2:
            return self.awake()
        if now - when >= ANSWER:
            self.asked, self.people, self.awake_at = None, {}, now
            self.all_off(w)

    def awake(self):
        """They are awake after all. True if I had asked."""
        was, self.asked = self.asked, None
        self.people = {}
        if was:
            self.awake_at = self.clock()
        return bool(was)

    # -- turning off, and on again --------------------------------------------------------------------------------------------------

    def all_off(self, w):
        """The music, the TV and the lights here, as far as they are on. Never a computer."""
        did, back, hands = [], [], self.hands
        on, played = hands._it(None), self.playing
        alone = not any(room.people for room in self.house.rooms if room is not w.shared)       # or somebody else may be watching
        if not alone or on == "tv" and hands.tv.known or on not in ("here", "tv", "spotify"):
            pass        # it goes off as a whole, or it's another computer
        # On this computer the key for pausing would start what somebody has paused by hand. The one for stopping never does.
        elif self._do({"do": "media", "way": "pause" if on == "spotify" else "stop", "on": on}) and played:
            did.append("stopped what was playing")
            back.append({"do": "media", "way": "play", "on": on})
        off = []
        if alone and hands.tv.known and hands.tv.is_on and self._do({"do": "power", "way": "off", "on": "tv"}):
            off.append("the TV")
            back.append({"do": "power", "way": "on", "on": "tv"})
        lamps = [lamp for lamp in self._lamps(w) if self._do({"do": "light", "way": "off", "what": lamp})]
        if lamps:
            off.append("the lights" if len(lamps) > 1 else text.the(lamps[0]))
            back += [{"do": "light", "way": "on", "what": lamp} for lamp in lamps]
        if off:
            did.append(f"turned off {text.join(off)}")
        if did:
            self.store.set_state("dozed", {"at": self.clock(), "back": back})
            self.note(f"You seemed to be asleep, so I {text.join(did)}.")

    def _lamps(self, w):
        """The names of the lamps that are on in this room. If I can't tell which those are, all of them, unless somebody is in another room."""
        lights = self.hands.lights
        lamps = [lamp for lamp in lights.all(fresh=True) if lamp.on or lamp.system == "wiz" and self._wiz_is_on(lamp)] if lights.known else []
        here = [lamp.name for lamp in lamps if text.same_exact(lamp.room or lamp.name, w.room) or w.room.lower() in lamp.name.lower()]
        others = [room for room in self.house.rooms if room is not w.shared]
        if here or any(room.people for room in others):
            return here
        return [lamp.name for lamp in lamps if not any(text.same_exact(lamp.room, room.name) for room in others)]

    def _wiz_is_on(self, lamp):
        """The list of these lamps doesn't say."""
        lights = self.hands.lights
        try:
            return bool(lights._wiz(lights.known["wiz"]["lamps"][lamp.id]["address"], "getPilot", {}).get("state"))
        except (OSError, KeyError):
            return False

    def _do(self, action):
        try:
            self.hands.do(action)
            return True
        except CheddarError as error:
            log.info("asleep: %s", error)
            return False

    def turn_back_on(self):
        """Undo it. Returns what to say, or None if I turned nothing off lately."""
        row = self.store.get_state("dozed")
        if not row or self.clock() - row["at"] > BACK:
            return None
        self.store.set_state("dozed", None)
        self.awake_at = self.clock()
        problems = []
        for action in row["back"]:
            try:
                self.hands.do(action)
            except CheddarError as error:
                problems.append(str(error))
        return " ".join(dict.fromkeys(problems)) or "It's back on."

    # -- running ------------------------------------------------------------------------------------------------------------------------

    def start(self):
        self.thread = threading.Thread(target=self._run, name="dozing", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        while not self.stopping.wait(1.0 if self.asked else EVERY):
            try:
                self.tick()
            except Exception:
                log.exception("noticing whether somebody sleeps failed")
                self.stopping.wait(300)
