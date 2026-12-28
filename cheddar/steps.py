"""Turns what somebody does with the mouse and the keyboard into steps that can be done again: "click the Export button", "type 12 letters".

A step knows the program and window, where in it the click was, what was there (a small picture and, if Windows knows it, the name of the button)
and how long the user waited, not when. Passwords, private windows and what is done on Cheddar's own page are left out.
"""

import logging
import queue
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import desk, finding, keys, screens, text
from .desktop import joined

log = logging.getLogger("cheddar")

LONGEST = 300           # seconds
MOST = 200              # steps
LETTERS = 2000          # in one step
SHORTCUTS = 3           # letters in a row that can be shortcuts, where Windows doesn't know of a field
STALE = 0.4             # seconds after which Windows may already tell about something else than what was clicked
F9 = 0x78

_OWN = re.compile(r"(?:^|(?:Camera|Control|Memory|Records|Rewind|Settings|Tools) - )Cheddar(?: and \d+ more pages?)?(?: - (?:Personal|Work|Profile \d+|Προσωπικό))?"
                  r"(?: [-–—] [^-–—]*(?:Chrome|Edge|Firefox|Opera|Brave|Vivaldi|Arc|Zen)[^-–—]*)?$")
# The taskbar, the Start menu and the desktop only bring another program up, and I do that myself.
_SHELL = {"startmenuexperiencehost", "searchhost", "searchapp", "searchui", "shellexperiencehost", "textinputhost", "lockapp"}
_SHELL_KINDS = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "TaskListThumbnailWnd", "XamlExplorerHostIslandWindow", "MultitaskingViewFrame", "Progman", "WorkerW"}
_SHIFT, _CTRL, _ALT, _WIN = {0x10, 0xA0, 0xA1}, {0x11, 0xA2, 0xA3}, {0x12, 0xA4, 0xA5}, {0x5B, 0x5C}
_NAMES = {code: name for name, code in keys.CODES.items() if not re.fullmatch(r"[a-z0-9/,.]", name)}

# What Windows calls the kinds of controls.
EDIT, COMBO, DOCUMENT = 50004, 50003, 50030
_KINDS = {50000: "button", 50002: "checkbox", COMBO: "list", EDIT: "field", 50005: "link", 50011: "menu item", 50013: "option", 50015: "slider", 50016: "number", 50019: "tab", 50031: "button"}
_TYPED_IN = {EDIT, COMBO, DOCUMENT, 50016, 50020, 50025, 50029}      # also cells of a table, and what draws itself but says that it is something
_NAMELESS = {50008, 50010, 50018, 50021, 50023, 50026, 50028, DOCUMENT, 50032, 50033, 50036}      # areas, whose name says nothing about the click

RISKY = re.compile(r"\b(?:delete|remove|erase|discard|trash|recycle|wipe|format|uninstall|reset|buy|pay|purchase|order|checkout|check out|subscribe|donate|transfer|send|submit|publish|post|tweet|"
                   r"διαγραφ\w*|διάγραφ\w*|κατάργησ\w*|αφαίρεσ\w*|μορφοποίησ\w*|αγορ\w*|πληρωμ\w*|πλήρωσ\w*|παραγγελ\w*|αποστολ\w*|στείλε|υποβολ\w*|δημοσίευσ\w*)\b", re.I)

_MESSAGES = re.compile(r"\b(?:whatsapp|messenger|discord|telegram|instagram|slack|teams|viber|gmail|outlook|mail|chat|messages|μηνύματα)\b", re.I)


def own(window):
    """Is it Cheddar's own page or window?"""
    return window.program.lower() == "cheddar" or bool(_OWN.search(window.title)) and (window.program.lower() in desk.BROWSERS or not window.program)


def shell(window):
    return window.program.lower() in _SHELL or window.program.lower() == "explorer" and window.kind in _SHELL_KINDS


def web(window):
    """Does it show a web page? Then only Windows' own word tells whether a field is for a password."""
    return window.program.lower() in desk.BROWSERS or window.kind.startswith(("Chrome_WidgetWin", "Mozilla"))


def secret(window, old_field, control):
    """Is what is typed there a password? True, False, or None if I can't tell. `old_field`: Windows says so of a classic field."""
    if old_field or control and control.password:
        return True
    if control is None or web(window) and control.kind not in (EDIT, COMBO):
        return None
    return False


def framed(program):
    """Is that only the frame which Windows puts around programs from its store, such as the calculator? Then the title is what tells them apart."""
    return program.lower() in ("", "applicationframehost")


def program_of(window):
    return desk.shown(window["program"] + ".exe") if not framed(window["program"]) else window["title"] or "a program"


# -- in words ------------------------------------------------------------------------------------------------------------------------------------------------


def label(step):
    """"the Export button", or what else can be said about where it is."""
    if step.get("name"):
        kind = _KINDS.get(step.get("control"), "")
        return f"the {step['name']} {kind}".strip() if not re.search(rf"\b{kind}$", step["name"], re.I) or not kind else f"the {step['name']}"
    return f'"{step["words"]}"' if 1 < len(step.get("words", "")) <= 40 else "what you clicked"


def described(step):
    if step["do"] == "click":
        how = "Drag" if step.get("to") else {2: "Double-click", 3: "Triple-click"}.get(step["times"]) or {"left": "Click", "right": "Right-click", "middle": "Middle-click"}[step["button"]]
        return f"{how} {label(step)}" + (f" with {keys.shown(step['held'])} held" if step.get("held") else "")
    if step["do"] == "scroll":
        return f"Scroll {'up' if step['notches'] > 0 else 'down'}"
    if step["do"] == "write":
        return "You type a password here" if step.get("password") else "Type what you tell me each time" if step["ask"] else f"Type {text.pluralize(len(step['text']), 'letter')}"
    return f"Press {_shown_keys(step['keys'])}" + (f" {step['times']} times" if step["times"] > 1 else "")


def _shown_keys(names):
    return "+".join(keys.shown([n]) if isinstance(n, str) else chr(n) if 0x30 <= n <= 0x5A else "a key" for n in names)


def danger(step):
    """What to say before I repeat a step that can't be taken back: "clicks the Send button". "" for the others."""
    from .messages import SHELLS
    program = step["window"]["program"].lower()
    if step["do"] == "click" and RISKY.search(f"{step.get('name', '')} {step.get('words', '')}"):
        return f"clicks {label(step)}"
    if step["do"] == "press" and "delete" in step["keys"]:
        return "presses Delete"
    if step["do"] == "press" and "enter" in step["keys"]:
        if program in desk.CHATS or program in desk.BROWSERS and _MESSAGES.search(step["window"]["title"]):
            return f"sends a message in {program_of(step['window'])}"
        if SHELLS.match(program):
            return f"runs a command in {program_of(step['window'])}"
    return ""


# -- making the steps ----------------------------------------------------------------------------------------------------------------------------------------------------


class Taking:
    """Gets one Event after the other and makes `steps` of them. `windows` is the module `desktop`, `controls` its Controls."""

    def __init__(self, windows, controls, private, caps=False, clock=time.monotonic):
        self.windows, self.controls, self.private, self.clock = windows, controls, private, clock
        self.steps, self.left_out = [], set()       # names of programs whose windows are nobody's business
        self.held, self.caps = set(), caps
        self.pressed = None                         # the button that is down: (event, step)
        self.typed = None                           # the letters that are being typed: (step, [(letter, keys)], when it was last looked whether it's a password)
        self.accent = None                          # an accent that waits for its letter: (accent, keys)
        self.last = clock()

    def feed(self, event):
        if event.kind == "press":
            self._press(event)
        elif event.kind == "release":
            self._release(event)
        elif event.kind == "wheel":
            self._wheel(event)
        elif event.kind == "keyup":
            self.held.discard(event.code)
        elif event.kind == "key":
            self._key(event)

    def _where(self, event):
        """The window that a step belongs to, or None if it's to be left out. For a menu that popped up it's the window behind, which has a title."""
        window, front = event.window, event.front
        if window and not window.title and front and front.title and front.program == window.program:
            window = front
        if window is None or own(window) or shell(window):
            return None
        if self.private(window.program, window.title):
            self.left_out.add(desk.shown(window.program + ".exe"))
            return None
        return window

    def _step(self, event, window, **what):
        self.end_typing()
        box = window.box
        step = {**what, "window": {"program": window.program, "title": window.title[:200], "kind": window.kind, "owned": window.owned, "size": [box[2] - box[0], box[3] - box[1]], "scale": window.scale},
                "wait": round(max(0.0, event.at - self.last), 1), "handle": window.handle}
        self.last = event.at
        self.steps.append(step)
        return step

    # the mouse

    def _press(self, event):
        window = self._where(event)
        self.end_typing()
        self.pressed = None
        if window is None or event.picture is None:
            return
        fresh = self.clock() - event.at < STALE
        control = self.controls.at(event.x, event.y) if fresh else None
        if control and (control.process != event.window.process and not framed(window.program) or not control.box or not (control.box[0] <= event.x <= control.box[2] and control.box[1] <= event.y <= control.box[3])):
            control = None          # the click changed the window already
        left, top = event.corner
        x, y, box = event.x - left, event.y - top, control and (control.box[0] - left, control.box[1] - top, control.box[2] - left, control.box[3] - top)
        step = self._step(event, window, do="click", button=event.code, times=1, x=event.x - window.box[0], y=event.y - window.box[1], over=event.window.handle != window.handle,
                          name=name_of(control) if control else "", control=control.kind if control else 0, held=self._modifiers())
        step["seen"] = event.picture, x, y, box
        self.pressed = event, step

    def _release(self, event):
        if not self.pressed or self.pressed[0].code != event.code:
            return
        press, step = self.pressed
        self.pressed = None
        if abs(event.x - press.x) + abs(event.y - press.y) > 8 and event.at - press.at > 0.1:
            step["to"] = [event.x - press.x, event.y - press.y]
            return
        before = self.steps[-2] if len(self.steps) > 1 and self.steps[-1] is step else None
        if (before and before["do"] == "click" and not before.get("to") and before["times"] < 3 and step["wait"] < 0.5 and before["button"] == step["button"] and before["held"] == step["held"]
                and before["handle"] == step["handle"] and abs(before["x"] - step["x"]) + abs(before["y"] - step["y"]) < 8):
            before["times"] += 1
            self.steps.pop()

    def _wheel(self, event):
        window = self._where(event)
        if window is None:
            return
        before = self.steps[-1] if self.steps else None
        if before and before["do"] == "scroll" and before["handle"] == window.handle and (before["notches"] > 0) == (event.code > 0) and before["held"] == self._modifiers():
            before["notches"] += event.code
            self.last = event.at
            return
        self._step(event, window, do="scroll", notches=event.code, x=event.x - window.box[0], y=event.y - window.box[1], held=self._modifiers())

    # the keyboard

    def _modifiers(self):
        return [name for name, codes in (("ctrl", _CTRL), ("alt", _ALT), ("shift", _SHIFT), ("win", _WIN)) if self.held & codes]

    def _key(self, event):
        code, again = event.code, event.code in self.held
        self.held.add(code)
        if code == 0x14 and not again:
            self.caps = not self.caps
        if code in _SHIFT | _CTRL | _ALT | _WIN | {0x14, 0x90, 0x91} or 0xA6 <= code <= 0xB7:       # held keys, the locks, and those for the volume and so on
            return
        window = self._where(event)
        if window is None:
            self.end_typing()
            return
        held = self._modifiers()
        both = "ctrl" in held and "alt" in held         # how Windows sees the right Alt key
        typed = chr(event.scan) if code == 0xE7 else self.windows.letter(event, "shift" in held, both, self.caps) if not {"ctrl", "alt", "win"} & set(held) or both else ""
        if typed:
            self._letter(event, window, typed, None if code == 0xE7 else [*([0x10] if "shift" in held else []), *([0xA5] if both else []), code])
        elif code == 0x08 and self.typed and self.typed[1] and not held:
            self.typed[1].pop()
        else:
            self._shortcut(event, window, held, _NAMES.get(code) or (chr(code).lower() if 0x30 <= code <= 0x5A else code))

    def _shortcut(self, event, window, held, key):
        names = [*held, key]
        if "win" in held or names in (["alt", "tab"], ["alt", "shift", "tab"], ["ctrl", "escape"], ["ctrl", "shift", "escape"]):
            return          # those open the Start menu or another window
        before = self.steps[-1] if self.steps and not self.typed else None
        if before and before["do"] == "press" and before["keys"] == names and before["handle"] == window.handle and event.at - self.last < 2:
            before["times"] += 1
            self.last = event.at
            return
        self._step(event, window, do="press", keys=names, times=1)

    def _letter(self, event, window, typed, code):
        accent, self.accent = self.accent, None
        if isinstance(typed, tuple):
            self.accent = typed[0], code
            return
        if accent:
            typed = joined(accent[0], typed)
        if self.typed is None or self.typed[0]["handle"] != window.handle:
            step = self._step(event, window, do="write", text="", codes=[], ask=False)
            self.typed = [step, [], 0.0]
        step, letters, looked = self.typed
        if event.at - looked > 0.7 or event.secret:
            self.typed[2] = event.at
            fresh = self.clock() - event.at < STALE
            control = self.controls.focused() if fresh and not event.secret else None
            hidden = secret(window, event.secret, control)
            if hidden or step.get("password"):
                step["password"] = True
            elif hidden is None:
                step["ask"] = True          # it may have been a password, so I don't keep it
            step["field"] = bool(control and control.kind in _TYPED_IN)
        if step.get("password") or step["ask"]:
            letters.clear()
        elif len(letters) < LETTERS:
            letters.append((typed, code and ([accent[1], code] if accent else [code])))
        self.last = event.at

    def end_typing(self):
        """The letters so far are one step."""
        typed, self.typed, self.accent = self.typed, None, None
        if not typed:
            return
        step, letters, _ = typed
        if not step.get("field") and len(letters) > SHORTCUTS:      # a program that draws its own fields doesn't say which are for passwords
            step["ask"] = True
            letters.clear()
        step["text"] = "".join(t for t, _ in letters)
        # Where Windows doesn't know of a field, letters can be shortcuts, as G is in Blender. Those have to be pressed again, not written.
        step["codes"] = [] if step.pop("field", False) or any(c is None for _, c in letters) else [c for _, codes in letters for c in codes]
        if not step["text"] and not step["ask"] and not step.get("password"):
            self.steps.remove(step)


def name_of(control):
    name = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", control.name)).strip()
    return "" if control.kind in _NAMELESS or len(name) > 60 else name


class Recorder:
    """Watches until `stop()`, F9, or for five minutes at most. Then `ended()` is called, unless it was `stop`. `read(picture)`: the words in a small picture."""

    def __init__(self, windows, private, ghost=lambda: False, ended=lambda: None, read=None, controls=None):
        self.windows, self.ghost, self.ended, self.read = windows, ghost, ended, read or (lambda picture: "")
        self.taking = Taking(windows, controls or windows.Controls(), private, windows.caps_lock())
        self.blocked = set()        # programs that Windows doesn't let me watch
        self.events, self.finished, self.steps = queue.SimpleQueue(), threading.Event(), None
        self.began, self.cancelled = time.monotonic(), False
        self.taking.controls.focused(0.05)       # browsers only start to tell about their pages once somebody asked
        self.listener = windows.Listener(self._heard, pictures=True)
        self.helper = ThreadPoolExecutor(1, "recorder")
        self.sign = windows.show_sign("Cheddar is watching. F9 when done")
        self.thread = threading.Thread(target=self._run, name="recorder", daemon=True)
        self.thread.start()

    def _heard(self, event):
        if event.code == F9 and event.kind in ("key", "keyup") and not event.mine:
            if event.kind == "key":
                self.events.put(None)
            return True
        if event.kind != "move" and (not event.mine or event.code == 0xE7):       # my own typing is what the user dictated
            self.events.put(event)
        return False

    def cancel(self):
        """Stop, and forget what was seen."""
        self.cancelled, self.ended = True, lambda: None
        self.events.put(None)
        self.thread.join(2)

    def stop(self):
        """Returns the steps."""
        self.ended = lambda: None
        self.events.put(None)
        self.finished.wait(30)
        return self.steps or []

    def _run(self):
        looked = 0.0
        try:
            while time.monotonic() - self.began < LONGEST and len(self.taking.steps) < MOST and not self.ghost():
                try:
                    event = self.events.get(timeout=0.5)
                except queue.Empty:
                    event = False
                if event is None:
                    break
                if event:
                    self.taking.feed(event)
                    if self.taking.steps and "seen" in self.taking.steps[-1]:
                        self.helper.submit(self._complete, self.taking.steps[-1], *self.taking.steps[-1].pop("seen"))
                if time.monotonic() - looked > 1:
                    looked = time.monotonic()
                    front = self.windows.front()
                    if front and not own(front) and self.windows.out_of_reach(front):
                        self.blocked.add(desk.shown(front.program + ".exe"))
        except Exception as error:      # what was typed stays out of the log
            log.error("watching failed: %s", type(error).__name__)
        self.listener.stop()
        self.sign.close()
        self.taking.end_typing()
        self.helper.shutdown(cancel_futures=self.cancelled)
        self.steps = [] if self.cancelled or self.ghost() else [s for s in self.taking.steps if s["do"] != "click" or "look" in s]
        for step in self.steps:
            del step["handle"]
        self.finished.set()
        self.ended()

    def _complete(self, step, picture, x, y, control):
        """What takes too long to be done between two clicks: are there others like it, and what is written on it?"""
        look = finding.look(picture, x, y, control)
        step["twin"] = finding.twins(picture, look, x, y)
        try:
            step["words"] = "" if step["name"] else self.read(finding.thing(look))
        except Exception as error:      # the files for reading aren't there yet, for example
            log.info("couldn't read what was clicked: %s", type(error).__name__)
        step["look"] = finding.look(picture, x, y, control, finding.ROW) if step["twin"] else look


def private(own_list):
    """What `screens` skips: banks, password managers, private windows, and what the user added."""
    return own_list.private if own_list else lambda program, title: bool(screens.NEVER.search(title) or screens.NEVER.search(program))
