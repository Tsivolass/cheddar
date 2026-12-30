"""Shows a friend one window of this computer, or one whole screen: "show Fame this window". They can point at something on it, and no more.

The friend says yes first. Then the pictures go over one locked connection, only what changed, and never faster than they arrive.
It ends when either side says so, when the window closes or the computer is locked, after two hours, and in ghost mode.
"""

import json
import logging
import secrets
import threading
import time
from dataclasses import dataclass, field

import cv2
import numpy as np

from . import CheddarError, desktop, greek, screenwire, steps
from .infront import InFront
from .link import TooOld

log = logging.getLogger("cheddar")

EVERY = 0.12            # seconds between two looks: at most 8 pictures a second
SHARPEN = 0.5           # seconds of standing still until it is sent again, sharp
LOWEST = 35             # quality on a slow line
WAITING = 2             # pictures that may be on their way. No more are taken until one has arrived
ANSWER = 75.0           # seconds for the friend to say yes
LONGEST = 2 * 3600.0
PING = 3.0
SHOWN = 3               # seconds that a mark stays
MARKS = 3               # at most, at the same time
NOT_ALONE = "I can't take that window alone, so I don't show it. You can show the whole screen instead."


class Private(CheddarError):
    """The window looks private: ask once more."""


@dataclass
class Share:
    id: str
    friend: dict
    kind: str               # "window" or "screen"
    handle: object          # of the window, or None
    place: tuple | None     # of the screen
    title: str
    sure: bool              # they were asked whether to show something private
    began: float
    phase: str = "asked"    # then "live"
    state: str = ""         # "", "minimised" or "hidden": then no pictures go
    got: int = 0            # the newest picture that arrived there
    quality: int = screenwire.STILL
    sent_at: dict = field(default_factory=dict)
    pointed: float = 0.0
    marks: list = field(default_factory=list)
    sign: object = None
    wire: object = None
    words: str | None = None        # what to say when it has ended
    over: threading.Event = field(default_factory=threading.Event)
    accepted: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None


def _drawable(name):
    """A name as OpenCV can write it on the screen: Greek letters come out as question marks."""
    return name if name.isascii() else greek.latin(name).title()


def mark(name, scale):
    """The picture of a ring with the friend's name under it. Returns (image, where its middle is)."""
    radius, line = round(26 * scale), round(5 * scale)
    words = _drawable(name)
    (wide, tall), _ = cv2.getTextSize(words, cv2.FONT_HERSHEY_SIMPLEX, 0.7 * scale, max(1, round(2 * scale)))
    middle = max(radius + 2 * line, wide // 2 + line)
    image = np.zeros((2 * middle + tall + 2 * line, 2 * middle, 4), np.uint8)
    for colour, thick in (((255, 255, 255, 255), line + 2 * max(2, line // 2)), ((*desktop.RING, 255), line)):
        cv2.circle(image, (middle, middle), radius, colour, thick, cv2.LINE_AA)
    at = (middle - wide // 2, middle + radius + tall + 2 * line)
    for colour, thick in (((255, 255, 255, 255), round(6 * scale)), ((*desktop.RING, 255), max(1, round(2 * scale)))):
        cv2.putText(image, words, at, cv2.FONT_HERSHEY_SIMPLEX, 0.7 * scale, colour, thick, cv2.LINE_AA)
    return image, middle


class MyScreen:
    """`windows` is this computer (`windowshot.Real`), `private(program, title)` says which windows are nobody's business."""

    def __init__(self, a, kit, windows, private, clock=time.monotonic):
        self.a, self.kit, self.windows, self.private, self.clock = a, kit, windows, private, clock
        self.front = InFront(a.store, private, windows, browser=object())
        self.lock = threading.RLock()
        self.share = self.last = None

    @property
    def link(self):
        return self.a.friends.link

    # -- what can be shown -------------------------------------------------------------------------------------------------------

    def choices(self):
        """[(key, words)] for the page."""
        if not self.windows.ready:
            return []
        screens = self.windows.screens()
        out = [(f"screen:{n}", "The whole screen" if len(screens) == 1 else f"Screen {n + 1}") for n in range(len(screens))]
        return out + [(f"window:{w.handle}", w.title) for w in self.windows.windows() if w.title and not steps.own(w) and not steps.shell(w)]

    def _pick(self, kind, which):
        """(handle, place, title, is it private?)"""
        if kind == "screen":
            screens = self.windows.screens()
            front = self.front.window()
            here = next((n for n, s in enumerate(screens) if front and s[0] <= (front.box[0] + front.box[2]) // 2 < s[2] and s[1] <= (front.box[1] + front.box[3]) // 2 < s[3]), 0)
            number = here if which is None else (here + 1) % len(screens) if which == "other" else which
            if not isinstance(number, int) or not 0 <= number < len(screens) or which == "other" and len(screens) == 1:
                raise CheddarError("I don't see another screen.")
            return None, screens[number], "the whole screen" if len(screens) == 1 else f"screen {number + 1}", self._private_on(screens[number])
        window = self.front.window() if which is None else next((w for w in self.windows.windows() if w.handle == which), None)
        if window is None or not window.title:
            raise CheddarError("I don't see a window to show. Click on it first, then say it again.")
        return window.handle, None, window.title, self.private(window.program, window.title)

    def _private_on(self, place):
        front = self.windows.front()
        if not front or not self.private(front.program, front.title):
            return False
        x, y = (front.box[0] + front.box[2]) // 2, (front.box[1] + front.box[3]) // 2
        return place[0] <= x < place[2] and place[1] <= y < place[3]

    # -- beginning ----------------------------------------------------------------------------------------------------------------

    def offer(self, friend, kind, which=None, sure=False):
        """Ask the friend. Raises `Private` if the user has to say once more that they mean it."""
        name = friend["name"]
        if self.a.store.ghost:
            raise CheddarError("Ghost mode is on, so I don't show anything.")
        if not friend["share"]["together"]:
            raise CheddarError(f"First switch on Do things together for {name}, on the Settings page.")
        if self.share:
            raise CheddarError(f"You're already showing {self.share.friend['name']} something. Say: stop showing.")
        if not self.windows.ready:
            raise CheddarError("I can only show the screen of a computer with Windows.")
        if self.windows.locked():
            raise CheddarError("The computer is locked, so there is nothing to show.")
        handle, place, title, private = self._pick(kind, which)
        if private and not sure:
            raise Private("That looks private.")
        s = Share(secrets.token_hex(8), friend, kind, handle, place, title, private, self.clock())
        if handle and self.windows.state(handle) == "there":
            first = self.windows.grab(handle)
            if first is None or first.max() < 8:        # nothing but black: what a few programs give
                raise CheddarError(NOT_ALONE)
        with self.lock:
            if self.share:
                raise CheddarError("One at a time.")
            self.share = s
        try:
            status, _ = self.link.near(friend["id"], {"do": "screen", "step": "ask", "id": s.id, "kind": kind})
        except TooOld:
            self._drop(s)
            raise CheddarError(f"{name} needs a newer Cheddar.") from None
        except CheddarError:
            self._drop(s)
            raise
        if status != "answered":
            self._drop(s)
            raise CheddarError({"not_shared": f"{name} hasn't switched on Do things together yet.",
                                "busy": f"{name} can't look right now."}.get(status, f"{name}'s Cheddar can't show it."))
        s.thread = threading.Thread(target=self._run, args=(s,), name="screen", daemon=True)
        s.thread.start()
        return f"I'm asking {name}."

    def _drop(self, s):
        with self.lock:
            if self.share is s:
                self.share = None
        s.over.set()
        s.accepted.set()

    def answered(self, friend, code, yes):
        """What the friend said."""
        s = self.share
        if not s or s.id != code or s.friend["id"] != friend["id"] or s.phase != "asked":
            return False
        if yes:
            s.accepted.set()
        else:
            self.end(s, f"{friend['name']} said no.")
        return True

    # -- the end --------------------------------------------------------------------------------------------------------------------

    def end(self, s=None, words=None):
        """Stop showing. Nothing more goes out from now on; the thread tells the friend."""
        with self.lock:
            s = s or self.share
            if s is None or s.over.is_set():
                return None
            s.words = words
            s.over.set()
            s.accepted.set()
            if self.share is s:
                self.share = None
            self.last = s
        for thing in (*s.marks, s.sign):
            if thing:
                thing.close()
        return s

    def start(self):
        pass        # nothing runs until somebody shows something

    def stop(self):
        s = self.end() or self.last
        if s and s.thread and s.thread is not threading.current_thread():
            s.thread.join(3)

    def _why_end(self, s):
        """A sentence if it has to end now."""
        if self.a.store.ghost:
            return "Ghost mode is on, so I stopped showing."
        row = next((f for f in self.link.friends() if f["id"] == s.friend["id"]), None)
        if not row or not row["share"]["together"]:
            return f"Showing things to {s.friend['name']} was switched off."
        if self.windows.locked():
            return "The computer is locked, so I stopped showing."
        if self.clock() - s.began > LONGEST:
            return "That was two hours, so I stopped showing."
        if s.handle and self.windows.state(s.handle) == "gone":
            return "The window is closed, so I stopped showing."
        return None

    # -- the pictures ---------------------------------------------------------------------------------------------------------------

    def _state(self, s):
        if s.handle:
            if self.windows.state(s.handle) == "minimised":
                return "minimised"
            now = self.windows.window(s.handle)
            return "hidden" if not s.sure and now and self.private(now.program, now.title) else ""
        return "hidden" if not s.sure and self._private_on(s.place) else ""

    def _run(self, s):
        name = s.friend["name"]
        if not s.accepted.wait(ANSWER):
            self.end(s, f"{name} didn't answer.")
        live = False
        try:
            why = not s.over.is_set() and self._why_end(s)      # much may have changed while they made up their mind
            if why:
                self.end(s, why)
            if not s.over.is_set():
                status, _, s.wire = self.link.open(s.friend["id"], {"do": "screen", "step": "show", "id": s.id, "title": s.title[:120]})
                if not s.wire:
                    self.end(s, f"{name}'s Cheddar didn't take it.")
            if s.wire and not s.over.is_set():
                s.phase, live = "live", True
                what = "your screen" if s.kind == "screen" else f"your window \u201c{s.title}\u201d"
                self.kit.note(f"{name} sees {what} now.")
                s.sign = self.windows.sign(f"{_drawable(name)} sees {'this screen' if s.kind == 'screen' else 'one of your windows'}")
                reader = threading.Thread(target=self._hear, args=(s,), name="screen", daemon=True)
                reader.start()
                self._send(s)
        except CheddarError as error:
            self.end(s, str(error))
        except OSError:
            self.end(s, f"I lost {name}'s Cheddar, so I stopped showing.")
        except Exception:
            log.exception("showing the screen broke off")
            self.end(s, "Something went wrong, so I stopped showing.")
        finally:
            if s.over.is_set():
                self._drop(s)
            if s.wire:
                try:
                    s.wire.send(b"E", b'{"end": 1}')
                except OSError:
                    pass
                s.wire.finish()
            elif s.phase == "asked":
                try:
                    self.link.near(s.friend["id"], {"do": "screen", "step": "stop", "id": s.id})
                except CheddarError:
                    pass            # their question runs out by itself
            if s.sign:
                s.sign.close()
            if live:
                self.kit.note(f"{name} doesn't see it any more.")
            if s.words:
                self.kit.announce(s.words, quiet=self.kit.quiet() or self.kit.playing())

    def _send(self, s):
        sent = sharp = changed_at = None
        number, told, state = 0, 0.0, ""
        while not s.over.is_set():
            started = self.clock()
            why = self._why_end(s)
            if why:
                self.end(s, why)
                return
            s.state = self._state(s)
            if s.state != state:
                state = s.state
                s.wire.send(b"E", json.dumps({"state": state}).encode())
            if not state and number - s.got < WAITING:
                picture = self.windows.grab(s.handle) if s.handle else self.windows.grab_screen(s.place)
                if picture is not None and not self._state(s):       # it may have changed while the picture was taken
                    picture = screenwire.fit(picture)
                    squares = screenwire.changed(sent, picture)
                    if sent is None or sent.shape != picture.shape:
                        sharp, changed_at = np.zeros(squares.shape, bool), np.zeros(squares.shape)
                    quality = s.quality
                    if squares.any():
                        changed_at[squares] = started
                    else:       # nothing moves: what was sent blurred is sent again, sharp
                        squares, quality = ~sharp & (started - changed_at >= SHARPEN), screenwire.STILL
                    if squares.any():
                        number += 1
                        s.sent_at[number] = self.clock()
                        self._frame(s, number, picture, squares, quality)
                        sent, sharp[squares] = picture, quality >= screenwire.STILL
                        told = started
            if started - told > PING:
                told = started
                s.wire.send(b"E", b'{"ping": 1}')
            s.over.wait(max(0.02, EVERY - (self.clock() - started)))

    def _frame(self, s, number, picture, squares, quality):
        s.wire.send(b"E", json.dumps({"f": number, "w": picture.shape[1], "h": picture.shape[0]}).encode())
        for rectangle in screenwire.rectangles(squares):
            for message in screenwire.encode(picture, rectangle, quality):
                if s.over.is_set():
                    return
                s.wire.send(b"P", message)
        s.wire.send(b"E", json.dumps({"done": number}).encode())

    # -- what comes back -------------------------------------------------------------------------------------------------------------

    def _hear(self, s):
        name = s.friend["name"]
        try:
            while not s.over.is_set():
                kind, data = s.wire.receive()
                try:
                    what = json.loads(data) if kind == b"E" else None
                except (ValueError, RecursionError):
                    continue
                if not isinstance(what, dict):
                    continue
                if "end" in what:
                    self.end(s, f"{name} stopped looking.")
                elif "got" in what:
                    self._arrived(s, what["got"])
                elif "point" in what:
                    self._point(s, what["point"])
        except OSError:
            self.end(s, f"I lost {name}'s Cheddar, so I stopped showing.")
        except Exception:
            log.exception("hearing from a friend who looks broke off")
            self.end(s)

    def _arrived(self, s, number):
        """Slow lines get blurrier pictures, which become sharp again when nothing moves."""
        sent = s.sent_at.pop(number, None) if isinstance(number, int) else None
        if sent is None:
            return
        took, s.got = self.clock() - sent, max(s.got, number)
        if took > 0.35:
            s.quality = max(LOWEST, s.quality - 15)
        elif took < 0.15:
            s.quality = min(screenwire.STILL, s.quality + 5)

    def _point(self, s, point):
        """A ring on the real screen, where the friend pointed."""
        good = isinstance(point, list) and len(point) == 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1 for v in point)
        if not good or s.state or self.clock() - s.pointed < 0.2:
            return
        place = self.windows.box(s.handle) if s.handle else s.place
        if not place:
            return
        s.pointed = self.clock()
        image, middle = mark(s.friend["name"], max(1.0, (place[3] - place[1]) / 1080))
        with self.lock:
            if s.over.is_set():
                return
            while len(s.marks) >= MARKS:
                s.marks.pop(0).close()
            x, y = (round(a + f * (b - a)) for a, b, f in ((place[0], place[2], point[0]), (place[1], place[3], point[1])))
            s.marks.append(self.windows.draw(image, x - middle, y - middle, SHOWN))

    def shown(self):
        """For the page."""
        s = self.share
        return s and {"name": s.friend["name"], "kind": s.kind, "title": s.title, "phase": s.phase, "state": s.state}
