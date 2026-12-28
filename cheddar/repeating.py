"""Does again what `steps` wrote down: brings up the right window, looks for each button by its picture and only clicks what it found.

It waits for windows and buttons to be there, not for a fixed time. It stops when something isn't there, when it can't tell which of several
is meant, and at once when the user touches the mouse or the keyboard.
"""

import re
import threading
import time
from difflib import SequenceMatcher

import cv2
import numpy as np

from . import CheddarError, finding, keys, reading, steps

PATIENCE = 10           # seconds to wait for a button, or longer if the user had to wait for it too
STARTING = 60           # seconds that a program may take to start
NUDGE = 12              # pixels: a mouse that is moved, not a desk that was bumped
CHUNK = 40              # letters between two looks at which window is in front


class Stopped(CheddarError):
    """The user took over."""


def _title(words):
    return re.sub(r"\d+|[*●•]", "", words.lower()).strip()


def fits(wanted, window):
    """How well a window fits the one of a step, 0 to 1. 0 if it's another program's, or if only a dialog with that title will do."""
    if wanted["program"].lower() != window.program.lower():
        return 0.0
    a, b = _title(wanted["title"]), _title(window.title)
    alike = 1.0 if a == b else SequenceMatcher(None, a, b).ratio()
    if (wanted["owned"] or steps.framed(wanted["program"])) and alike < 0.6:
        return 0.0
    kind = lambda k: re.sub(r"[0-9a-f]{4,}|\d+", "", k)       # some programs add a number that changes
    return max(0.05, 0.6 * alike + 0.2 * (kind(wanted["kind"]) == kind(window.kind)) + 0.2 * (wanted["owned"] == window.owned))


class Player:
    """`windows` is the module `desktop`. `start(program)` opens a program by its name. `read(picture)`: the words in a small picture."""

    def __init__(self, windows, start, read=None, controls=None, keyboard=keys, clock=time.monotonic, sleep=time.sleep):
        self.windows, self.start, self.keys, self.clock, self.sleep = windows, start, keyboard, clock, sleep
        self.read, self.controls = read or (lambda picture: ""), controls or windows.Controls()
        self.stopping, self.why = threading.Event(), ""
        self.target, self.nudged, self.moved, self.touched = (0, 0), 0, 0.0, 0.0
        self.started, self.playing = set(), False

    def stop(self, why=""):
        """`why`: what to tell the user, if they don't know it anyway."""
        self.why = self.why or why
        self.stopping.set()

    # -- noticing the user ------------------------------------------------------------------------------------------------------------------------

    def _heard(self, event):
        """Everything that isn't mine is the user's, also what comes from another program, such as one for remote control."""
        if event.mine or event.kind in ("keyup", "release"):
            return False
        if event.kind == "move":
            if abs(event.x - self.target[0]) + abs(event.y - self.target[1]) <= 3:
                return False
            now = self.clock()
            self.nudged = event.code + (self.nudged if now - self.moved < 1 else 0)
            self.moved = now
            if self.nudged <= NUDGE:
                return False
        self.touched = self.clock()
        if self.playing:
            self.stop("You took over, so I stopped.")
        return False

    def _pause(self, seconds):
        self.sleep(seconds)
        if self.stopping.is_set():
            raise Stopped(self.why)

    def _quiet_first(self, within):
        """Wait until nobody has touched anything for a moment, since whoever asked was just typing or clicking."""
        until = self.clock() + within
        self.touched = self.clock()
        while self.clock() - self.touched < 0.4:
            if self.clock() > until:
                raise CheddarError("You were busy with the mouse or the keyboard, so I left it.")
            self._pause(0.05)

    # -- all of it ----------------------------------------------------------------------------------------------------------------------------------

    def play(self, rows, patient=False):
        """Do the steps. Raises a CheddarError that says which one didn't work. `patient`: nobody asked just now, so the user may be busy."""
        listener = self.windows.Listener(self._heard)
        try:
            self._quiet_first(120 if patient else 5)
            self.keys.let_go()
            self.playing = True
            for number, step in enumerate(rows, 1):
                try:
                    self._do(step)
                except Stopped:
                    raise
                except CheddarError as error:
                    raise CheddarError(str(error) if len(rows) == 1 else f"{str(error).rstrip('.')}, so I stopped at step {number} of {len(rows)}.") from None
        finally:
            self.playing = False
            listener.stop()

    def _do(self, step):
        if step.get("password"):
            raise CheddarError("Here you type a password, and I don't do that")
        until = self.clock() + min(300, max(PATIENCE, 2 * step["wait"] + 5))
        window = self._bring(step, until)
        if step["do"] == "click":
            self._click(step, until)
        elif step["do"] == "scroll":
            x, y = (min(max(b0 + v * window.scale / step["window"]["scale"], b0 + 5), b1 - 5) for b0, b1, v in ((window.box[0], window.box[2], step["x"]), (window.box[1], window.box[3], step["y"])))
            self._move(int(x), int(y))
            self._still_in_front(step)
            self._held(step, lambda: self.windows.wheel(step["notches"]))
            self._pause(0.1)
        elif step["do"] == "write":
            self._settle(window, step)
            self._write(step)
        else:
            self._settle(window, step)
            for _ in range(step["times"]):
                self._still_in_front(step)
                self.keys.press(*step["keys"])
                self._pause(0.03)

    # -- windows ------------------------------------------------------------------------------------------------------------------------------------------

    def _best(self, wanted):
        """The window that fits best. One that is in front already wins a draw."""
        there = [(fits(wanted, w), -n, w) for n, w in enumerate(self.windows.windows())]
        best = max(there, default=(0, 0, None), key=lambda t: (round(t[0], 1), t[1]))
        return best[2] if best[0] else None

    def _bring(self, step, until):
        wanted, name, began = step["window"], steps.program_of(step["window"]), self.clock()
        while True:
            window = self._best(wanted)
            front = self.windows.front()
            closing = front and window and front.owned and front.handle != window.handle and front.process == window.process and self.clock() - began < 2
            if window and not closing:      # a dialog of its own may be about to go away
                if front is None or front.handle != window.handle and not (front.program == window.program and not front.title):     # its own menu may stay open
                    self.windows.bring(window)
                    self._pause(0.1)
                if self.windows.out_of_reach(window):
                    raise CheddarError(f"{name} runs as administrator, and Windows doesn't let me touch that")
                return window
            if not wanted["owned"] and name not in self.started and not any(w.program.lower() == wanted["program"].lower() for w in self.windows.windows()):
                self.started.add(name)
                self.start(name)
                until = max(until, self.clock() + STARTING)
            if self.clock() > until:
                raise CheddarError(f'The window "{wanted["title"][:60]}" isn\'t there' if wanted["owned"] and wanted["title"] else f"I don't see {name}")
            self._pause(0.1)

    def _still_in_front(self, step):
        """Before every key: is it still going to the right program?"""
        if self.stopping.is_set():
            raise Stopped(self.why)
        front = self.windows.front()
        if front is None or front.program.lower() != step["window"]["program"].lower() or front.title and not fits(step["window"], front):
            raise CheddarError("Another window came to the front")

    def _settle(self, window, step):
        """Wait until nothing moves in the window any more, as long as the user waited at most: what I type has to have somewhere to go."""
        until, before = self.clock() + min(3.0, max(0.3, step["wait"])), None
        while self.clock() < until:
            now = self.windows.picture(window.box)[0]
            now = None if now is None else cv2.resize(now, (160, 100), interpolation=cv2.INTER_AREA).astype(np.int16)
            if now is not None and before is not None and (np.abs(now - before).max(2) > 25).mean() < 0.004:
                return
            before = now
            self._pause(0.08)

    # -- the steps ---------------------------------------------------------------------------------------------------------------------------------------------

    def _write(self, step):
        self._still_in_front(step)
        control = self.controls.focused()
        if control and control.password:
            raise CheddarError("There is a field for a password now")
        if step["codes"] and (len(step["text"]) <= 3 or self._types(step)):
            for codes in step["codes"]:
                self._still_in_front(step)
                self.keys.press(*codes)
                self._pause(0.01)
            return
        for start in range(0, len(step["text"]), CHUNK):
            self._still_in_front(step)
            self.keys.write(step["text"][start:start + CHUNK])
        self._pause(0.05)

    def _types(self, step):
        """Would these keys still give the same letters with the keyboard's language of now?"""
        return self.windows.typed_by(step["codes"]) == step["text"]

    def _held(self, step, work):
        self.keys.hold(step.get("held", ()), True)
        try:
            work()
        finally:
            self.keys.hold(step.get("held", ()), False)

    def _move(self, x, y):
        self.target = x, y
        self.windows.move(x, y)

    def _click(self, step, until):
        looks = 0
        while True:
            window, looks = self._bring(step, until), looks + 1
            result = self._find(step, window, thorough=looks % 6 == 5)      # that takes much longer
            if isinstance(result, str) and step.get("name") and looks % 4 == 1:     # a field looks different while the cursor is in it
                result = self._by_name(step, window) or result
            if not isinstance(result, str) and self._confirmed(step, result):
                break
            if self.clock() > until:
                if result == finding.SEVERAL:
                    raise CheddarError(f"I see {steps.label(step)} more than once and can't tell which one you mean" if step.get("name") or step.get("words") else "I see several things that look like what you clicked")
                raise CheddarError(f"I can't find {steps.label(step)}")
            self._pause(0.15)

        def work():
            for _ in range(step["times"]):
                self.windows.button(step["button"], True)
                self.sleep(0.03)
                if step.get("to"):
                    self._drag(result, step["to"])
                self.windows.button(step["button"], False)
                self.sleep(0.03)
        self._held(step, work)
        self._pause(0.05)

    def _drag(self, place, way):
        for n in range(1, 11):
            if self.stopping.is_set():
                return
            self._move(round(place.x + way[0] * place.scale * n / 10), round(place.y + way[1] * place.scale * n / 10))
            self.sleep(0.02)

    def _find(self, step, window, thorough=False):
        """A Place on the screen, NOTHING or SEVERAL."""
        wanted = step["window"]
        picture, (left, top) = self.windows.picture(self.windows.screen() if step["over"] else window.box)
        if picture is None:
            return finding.NOTHING
        scale = window.scale / wanted["scale"]
        size = window.box[2] - window.box[0], window.box[3] - window.box[1]
        same = scale == 1 and abs(size[0] - wanted["size"][0]) <= 2 and abs(size[1] - wanted["size"][1]) <= 2
        expected = (window.box[0] + step["x"] - left, window.box[1] + step["y"] - top) if same else None

        def known(x, y):
            """Has this place the same name, or the same words on it?"""
            if step.get("name"):
                control = self.controls.at(x + left, y + top)
                return bool(control and steps.name_of(control) == step["name"])
            words = reading.plain(step.get("words", ""))
            if len(words) < 2:
                return False
            there = finding.around(picture, step["look"], x, y, scale)
            return there is not None and reading.plain(self.read(there)) == words
        found = finding.find(picture, step["look"], expected, scale, step["twin"], known if thorough else None, thorough)
        return found if isinstance(found, str) else found._replace(x=found.x + left, y=found.y + top)

    def _by_name(self, step, window):
        """Windows' own word for where it is, if there is only one of that name. Browsers and most programs tell."""
        inside = lambda box: window.box[0] <= box[0] + 1 and window.box[1] <= box[1] + 1 and box[2] - 1 <= window.box[2] and box[3] - 1 <= window.box[3]
        found = [c for c in self.controls.named(window.handle, step["name"]) if c.kind == step["control"] and c.box and c.box[2] - c.box[0] > 3 and c.box[3] - c.box[1] > 3 and inside(c.box)]
        return finding.Place((found[0].box[0] + found[0].box[2]) // 2, (found[0].box[1] + found[0].box[3]) // 2, window.scale / step["window"]["scale"], 1.0) if len(found) == 1 else None

    def _confirmed(self, step, place):
        """Put the mouse there and look once more: is it still there, and does a click reach the right program?"""
        self._move(place.x, place.y)
        self._pause(0.06)
        there = self.windows.under(place.x, place.y)
        if there is None or there.program.lower() != step["window"]["program"].lower():
            return False
        control = self.controls.at(place.x, place.y) if step.get("name") else None
        if control and control.kind == step["control"] and steps.name_of(control) == step["name"]:
            return True
        wide, tall = (round(v * place.scale) + 16 for v in step["look"].picture.shape[1::-1])
        picture, corner = self.windows.picture((place.x - wide, place.y - tall, place.x + wide, place.y + tall))
        return picture is not None and finding.still_there(picture, step["look"], place.x - corner[0], place.y - corner[1], place.scale)
