"""Showing something once and having it done again, and pointing at things on the screen."""

import ctypes
import json
import sys
import threading
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from test_api import ok
from test_records import web  # noqa: F401  (a fixture)
from window import Real, until

from cheddar import CheddarError, desktop, finding, keys, learned, pc, pointing, repeating, showing, steps, tools
from cheddar.actions import Hands
from cheddar.commands import CLAUDE, Assistant, Voice
from cheddar.desktop import Control, Event, Window
from cheddar.routines import Routines
from cheddar.store import GhostModeError, Store
from cheddar.weather import Weather

LIGHT, DARK = ((245, 245, 245), (225, 225, 225), (30, 30, 30)), ((40, 40, 40), (62, 62, 62), (230, 230, 230))      # background, button, writing


class App:
    """A window with buttons: {"Export": (x, y, width, height)}, for the size of 100 percent. A name with # is written without what follows."""

    def __init__(self, handle, program, title, box, buttons, theme=LIGHT, scale=1.0, kind="Main", owned=False, field=None):
        self.handle, self.program, self.title, self.box, self.buttons, self.theme, self.scale, self.kind, self.owned, self.field = handle, program, title, box, buttons, theme, scale, kind, owned, field
        self.clicked, self.keys, self.text, self.on_click, self.elevated = [], [], "", {}, False

    def info(self):
        return Window(self.handle, self.program, self.title, self.kind, self.owned, self.box, self.scale, 1000 + self.handle)

    def draw(self):
        background, face, ink = self.theme
        s, image = self.scale, np.zeros((self.box[3] - self.box[1], self.box[2] - self.box[0], 3), np.uint8)
        image[:] = background
        for label, (x, y, w, h) in self.buttons.items():
            a, b = (round(x * s), round(y * s)), (round((x + w) * s), round((y + h) * s))
            if not label.startswith("_"):
                cv2.rectangle(image, a, b, face, -1)
                cv2.rectangle(image, a, b, tuple(v // 2 + 60 for v in ink), 1)
            cv2.putText(image, label.lstrip("_").split("#")[0], (round((x + 8) * s), round((y + h * 0.68) * s)), cv2.FONT_HERSHEY_SIMPLEX, 0.5 * s, ink, max(1, round(s)), cv2.LINE_AA)
        return image

    def at(self, x, y):
        x, y = (x - self.box[0]) / self.scale, (y - self.box[1]) / self.scale
        return next((n for n, (a, b, w, h) in self.buttons.items() if a <= x <= a + w and b <= y <= b + h), None)


class Desktop:
    """Stands for the module `desktop`: windows, a mouse, and somebody who uses them."""

    def __init__(self, *apps):
        self.apps, self.listeners, self.mouse, self.drawn, self.names, self.password = list(apps), [], (5, 5), [], True, False
        self.whole, self.slow, self.pressed_at = (-1280, 0, 1920, 1080), 0, None
        self.codes = {chr(c): (c,) for c in range(ord("A"), ord("Z") + 1)}

    # what I can see
    def windows(self):
        return [a.info() for a in self.apps if a.title]

    def window(self, handle):
        return next((a.info() for a in self.apps if a.handle == handle), None)

    def front(self):
        return self.apps[0].info() if self.apps else None

    def app(self, x, y):
        return next((a for a in self.apps if a.box[0] <= x < a.box[2] and a.box[1] <= y < a.box[3]), None)

    def under(self, x, y):
        found = self.app(x, y)
        return found and found.info()

    def screen(self):
        return self.whole

    def picture(self, box):
        left, top, right, bottom = max(box[0], self.whole[0]), max(box[1], self.whole[1]), min(box[2], self.whole[2]), min(box[3], self.whole[3])
        image = np.full((self.whole[3] - self.whole[1], self.whole[2] - self.whole[0], 3), 90, np.uint8)
        for a in reversed(self.apps):
            image[a.box[1] - self.whole[1]:a.box[3] - self.whole[1], a.box[0] - self.whole[0]:a.box[2] - self.whole[0]] = a.draw()
        return image[top - self.whole[1]:bottom - self.whole[1], left - self.whole[0]:right - self.whole[0]].copy(), (left, top)

    def out_of_reach(self, window):
        return next(a for a in self.apps if a.handle == window.handle).elevated

    def caps_lock(self):
        return False

    def letter(self, event, shift, right_alt, caps):
        c = chr(event.code)
        return ("´",) if event.code == 0xBA else c.upper() if (shift or caps) and c.isalpha() else c.lower() if c.isalnum() or c == " " else ""

    def typed_by(self, rows):
        return "".join(chr(r[-1]) if len(r) > 1 else chr(r[-1]).lower() for r in rows)

    def Controls(self):
        return self

    def at(self, x, y, within=0):
        a = self.app(x, y)
        name = a and a.at(x, y)
        if not self.names or not name:
            return None
        bx, by, w, h = (v * a.scale for v in a.buttons[name])
        return Control(name.split("#")[0], 50004 if name.startswith("_") else 50000, False, tuple(map(round, (a.box[0] + bx, a.box[1] + by, a.box[0] + bx + w, a.box[1] + by + h))), 1000 + a.handle)

    def named(self, handle, name, within=0):
        a = next(a for a in self.apps if a.handle == handle)
        places = [(a.box[0] + (x + 5) * a.scale, a.box[1] + (y + 5) * a.scale) for label, (x, y, _, _) in a.buttons.items() if label.split("#")[0] == name]
        return [c for c in (self.at(*p) for p in places) if c]

    def focused(self, within=0):
        return Control("", 50004, self.password, None, 1000 + self.apps[0].handle) if self.names and self.apps else None

    # what I do
    def bring(self, window):
        a = next(a for a in self.apps if a.handle == window.handle)
        self.apps.remove(a)
        self.apps.insert(0, a)

    def move(self, x, y):
        self.mouse = x, y
        self.tell(Event("move", x, y, 0, mine=True))

    def button(self, which, down, mine=True):
        x, y = self.mouse
        a = self.app(x, y)
        event = Event("press" if down else "release", x, y, which, at=time.monotonic(), mine=mine, window=a and a.info(), front=self.front())
        if down and a:
            event = event._replace(picture=a.draw(), corner=a.box[:2])
        self.tell(event)
        if a and not down:
            self.bring(a.info())
            a.clicked.append(a.at(x, y))
            a.on_click.get(a.at(x, y), lambda: None)()

    def wheel(self, notches):
        self.apps[0].keys.append(("wheel", notches))

    def Listener(self, heard, pictures=False):
        self.listeners.append(heard)
        return SimpleNamespace(stop=lambda: self.listeners.remove(heard))

    def tell(self, event):
        for heard in list(self.listeners):
            heard(event)

    def show_sign(self, words):
        return self.Drawing(words, 0, 0)

    ring = staticmethod(desktop.ring)

    def Drawing(self, image, left, top, seconds=None):
        drawing = SimpleNamespace(image=image, left=left, top=top, open=True)
        drawing.close = lambda: setattr(drawing, "open", False)
        self.drawn.append(drawing)
        return drawing

    # what the user does
    def click(self, name, app=0, times=1, which="left"):
        a = self.apps[app]
        x, y, w, h = a.buttons[name]
        self.mouse = round(a.box[0] + (x + w / 2) * a.scale), round(a.box[1] + (y + h / 2) * a.scale)
        for _ in range(times):
            self.button(which, True, mine=False)
            self.button(which, False, mine=False)

    def key(self, code, *held, secret=False):
        for c in (*held, code):
            self.tell(Event("key", code=c, at=time.monotonic(), window=self.front(), front=self.front(), secret=secret))
        for c in (code, *held):
            self.tell(Event("keyup", code=c, at=time.monotonic()))

    def types(self, words, secret=False):
        for c in words:
            self.key(ord(c.upper()), *((0x10,) if c.isupper() else ()), secret=secret)


class Keyboard:
    """Stands for the module `keys`: what I type arrives in the window in front."""

    def __init__(self, desk):
        self.desk = desk

    def let_go(self):
        pass

    def hold(self, names, down):
        if names:
            self.desk.apps[0].keys.append((*names, down))

    def press(self, *names):
        a = self.desk.apps[0]
        a.keys.append(names)
        if isinstance(names[-1], int):
            a.text += self.desk.typed_by([names])

    def write(self, words):
        self.desk.apps[0].text += words


BUTTONS = {"File": (10, 40, 60, 26), "Edit": (74, 40, 60, 26), "Export video": (420, 300, 130, 32), "Export audio": (420, 340, 130, 32), "Cancel": (290, 300, 110, 32), "_Name": (60, 120, 300, 28), "Save": (420, 390, 130, 32)}


def editor(handle=1, box=(100, 80, 740, 560), **more):
    return App(handle, "blender", "My film - Blender", box, dict(BUTTONS), **more)


@pytest.fixture
def desk():
    return Desktop(editor())


@pytest.fixture
def fast(monkeypatch, desk):
    """Doing it again without waiting for anything, on the desk of the test."""
    monkeypatch.setattr(repeating, "PATIENCE", 0.5)
    monkeypatch.setattr(repeating.Player, "_quiet_first", lambda self, within: None)
    real = repeating.Player.__init__
    monkeypatch.setattr(repeating.Player, "__init__", lambda self, windows, start, read=None, controls=None: real(self, windows, start, read, controls, keyboard=Keyboard(desk)))


@pytest.fixture
def able(store, desk, fast):
    """An assistant on that desk, with Claude's answers in `.answers`."""
    a, said, answers, sent = Assistant(store), [], [], []
    a.hands = Hands(store)
    a.routines = Routines(a, Weather(store), tell=lambda words, quiet=False: said.append(words))
    a.writer = SimpleNamespace(apps={})
    kit = tools.Kit(lambda words, quiet=False: said.append(words), lambda *w: None, lambda: None, lambda p: None, lambda w: None, lambda: False, lambda: False)
    showing.add(a, kit)
    a.tools.showing.learned.windows = a.tools.pointing.windows = desk
    a.tools.showing.learned.read = lambda picture: ""
    a.tools.pointing.sleep = lambda s: None

    def see(picture, request, schema):
        sent.append((picture, request))
        return {"about": True, "done": False, "say": "Click it.", "label": "", "box": [], "more": False, **answers.pop(0)}

    def switch_on():
        a.brain = a.tools.pointing.brain = SimpleNamespace(available=True, send_pictures=True, _see=see, ask=lambda *w, **k: "Claude's normal answer")
        store.set_state("pointing", True)
    yield SimpleNamespace(a=a, say=lambda words, voice=None: a.handle(words, voice).text, told=said, desk=desk, learned=a.tools.showing.learned, points=a.tools.pointing, answers=answers, sent=sent, claude=switch_on,
                          show=a.tools.showing, store=store)
    a.tools.showing.learned.stop()
    a.tools.pointing.stop()


def shown(able, name="export the video", do=None):
    """Show it once: File, Export video."""
    assert "watching" in able.say(f"learn how to {name}")
    (do or (lambda: (able.desk.click("File"), able.desk.click("Export video"))))()
    assert able.say("that's it") == f"Got it. Say {name}, and I'll do it."
    for app in able.desk.apps:
        app.clicked, app.keys, app.text = [], [], ""
    return able.learned.rows()[0]


def again(able, said="export the video"):
    """Say it, and wait until it's done. Returns what was announced."""
    able.told.clear()
    assert able.say(said) == "Okay."
    until(lambda: able.told)
    return able.told[0]


# -- finding a button again ------------------------------------------------------------------------------------------------------------------------------------


def middle(app, name):
    x, y, w, h = app.buttons[name]
    return round((x + w / 2) * app.scale), round((y + h / 2) * app.scale)


def seen(name="Export video", **more):
    app = editor(**more)
    x, y = middle(app, name)
    return app, finding.look(app.draw(), x, y)


def near(found, place, by=3):
    return not isinstance(found, str) and abs(found.x - place[0]) <= by and abs(found.y - place[1]) <= by


def test_a_button_that_moved():
    app, look = seen()
    app.buttons["Export video"], app.buttons["Cancel"] = (180, 200, 130, 32), (320, 200, 110, 32)
    assert near(finding.find(app.draw(), look, middle(editor(), "Export video")), middle(app, "Export video"))


@pytest.mark.parametrize("name", ["File", "Export video", "Export audio", "Save", "Cancel"])
def test_other_colours(name):
    app, look = seen(name)
    app.theme = DARK
    assert near(finding.find(app.draw(), look), middle(app, name))


@pytest.mark.parametrize("scale", [1.25, 1.5, 2.0])
def test_a_screen_with_larger_things(scale):
    big = editor(box=(0, 0, round(640 * scale), round(480 * scale)), scale=scale)
    _, look = seen()
    found = finding.find(big.draw(), look, scale=scale)
    assert found == finding.NOTHING or near(found, middle(big, "Export video"), 6)
    known = lambda x, y: big.at(x, y) == "Export video"
    assert near(finding.find(big.draw(), look, scale=scale, known=known), middle(big, "Export video"), 8)


@pytest.mark.parametrize("name", ["File", "Export video", "Export audio", "Save", "Cancel"])
@pytest.mark.parametrize("theme", [LIGHT, DARK])
def test_a_button_that_is_gone(name, theme):
    app, look = seen(name)
    del app.buttons[name]
    app.theme = theme
    assert finding.find(app.draw(), look, thorough=True) == finding.NOTHING
    assert finding.find(np.full((480, 640, 3), 245, np.uint8), look, thorough=True) == finding.NOTHING


def rows_with_delete(names):
    buttons = {}
    for n, name in enumerate(names):
        buttons[f"_{name}"], buttons[f"Delete#{name}"] = (20, 60 + 44 * n, 200, 30), (380, 60 + 44 * n, 90, 30)
    return App(1, "files", "List", (0, 0, 640, 480), buttons)


def test_of_several_that_look_the_same_the_row_decides():
    app = rows_with_delete(["holiday", "invoice", "letter", "music"])
    x, y = middle(app, "Delete#letter")
    look = finding.look(app.draw(), x, y)
    assert finding.twins(app.draw(), look, x, y)
    look = finding.look(app.draw(), x, y, reach=finding.ROW)
    moved = rows_with_delete(["letter", "holiday", "invoice", "music"])
    assert near(finding.find(moved.draw(), look, (x, y), twin=True), middle(moved, "Delete#letter"))
    gone = rows_with_delete(["holiday", "invoice", "music"])
    assert isinstance(finding.find(gone.draw(), look, (x, y), twin=True), str)
    assert isinstance(finding.find(rows_with_delete(["same"] * 4).draw(), look, (x, y), twin=True), str)


def form(cursor=None, ring=True):
    """Two empty fields, one of them with the cursor in it. Browsers draw another line around that one."""
    picture = np.full((372, 522, 3), 240, np.uint8)
    for n, y in enumerate((151, 191)):
        cv2.rectangle(picture, (38, y), (283, y + 20), (255, 255, 255), -1)
        cv2.rectangle(picture, (38, y), (283, y + 20), (105, 105, 105), 1)
        if cursor == n:
            if ring:
                cv2.rectangle(picture, (37, y - 1), (284, y + 21), (0, 0, 0), 2)
            cv2.line(picture, (42, y + 3), (42, y + 17), (0, 0, 0), 1)
    return picture


@pytest.mark.parametrize("before, after", [(None, None), (None, 0), (None, 1), (0, None), (0, 1), (1, 0)])
def test_an_empty_field_is_where_it_was(before, after):
    look = finding.look(form(before, ring=False), 160, 161, reach=finding.ROW)
    assert near(finding.find(form(after, ring=False), look, (160, 161), twin=True), (160, 161))
    assert near(finding.find(form(after, ring=False), finding.look(form(before, ring=False), 160, 201, reach=finding.ROW), (160, 201), twin=True), (160, 201))


# -- what is written down ----------------------------------------------------------------------------------------------------------------------------------------


def taking(desk, private=lambda program, title: False):
    taking = steps.Taking(desk, desk, private)
    desk.listeners.append(taking.feed)
    return taking


def did(taking):
    taking.end_typing()
    return [steps.described(s) for s in taking.steps]


def test_letters_become_one_step(desk):
    t = taking(desk)
    desk.click("_Name")
    desk.types("Hello wprld")
    for _ in range(4):
        desk.key(0x08)
    desk.types("orld")
    desk.key(0x0D)
    assert did(t) == ["Click the _Name field", "Type 11 letters", "Press Enter"] and t.steps[1]["text"] == "Hello world"


def test_an_accent_waits_for_its_letter(desk):
    assert desktop.joined("´", "ά"[0:1]) == "´ά" and desktop.joined("΄", "α") == "ά" and desktop.joined("¨", "u") == "ü" and desktop.joined("^", "x") == "^x"
    t = taking(desk)
    desk.key(0xBA)
    desk.types("e")
    t.end_typing()
    assert t.steps[0]["text"] == "é"


def test_shortcuts_and_clicks(desk):
    t = taking(desk)
    desk.click("File", times=2)
    desk.key(ord("S"), 0x11, 0x10)
    for _ in range(3):
        desk.key(0x09)
    desk.click("Edit", which="right")
    desk.key(0x09, 0x12)        # Alt and Tab: only another window
    desk.key(0x5B)
    assert did(t) == ["Double-click the File button", "Press Ctrl+Shift+S", "Press Tab 3 times", "Right-click the Edit button"]


@pytest.mark.parametrize("how", ["old", "new", "unknown", "late"])
def test_passwords_are_never_kept(desk, how):
    t = taking(desk)
    desk.password, desk.names = how == "new", how not in ("unknown", "late")
    desk.types("secret", secret=how == "old")
    t.end_typing()
    assert "secret" not in repr(t.steps) and t.steps[0]["text"] == "" and t.steps[0]["codes"] == []
    assert did(t) == ["You type a password here" if how in ("old", "new") else "Type what you tell me each time"]


def test_a_page_counts_as_unknown_unless_it_says_field(desk):
    chrome = desk.apps[0].info()._replace(program="chrome")
    field, area = Control("", 50004, False, None, 1), Control("", 50030, False, None, 1)
    assert steps.secret(chrome, False, None) is None and steps.secret(chrome, False, area) is None and steps.secret(chrome, False, field) is False
    assert steps.secret(chrome, False, field._replace(password=True)) is True and steps.secret(desk.apps[0].info(), False, area) is False


def test_what_is_nobodys_business_is_left_out(desk):
    desk.apps += [App(2, "chrome", "Tools - Cheddar - Google Chrome", (0, 600, 400, 900), {"That's it": (10, 10, 90, 30)}), App(3, "chrome", "Eurobank - Google Chrome", (800, 0, 1200, 300), {"Login": (10, 10, 90, 30)}),
                  App(4, "explorer", "", (0, 1040, 1920, 1080), {"Start": (0, 0, 60, 40)}, kind="Shell_TrayWnd")]
    t = taking(desk, lambda program, title: bool(steps.screens.NEVER.search(title)))
    desk.click("That's it", 1)
    desk.click("Login", 2)
    desk.types("1234")
    desk.click("Start", 3)
    assert t.steps == [] and t.left_out == {"Chrome"}
    assert steps.own(desk.apps[1].info()._replace(title="Cheddar - Google Chrome")) and not steps.own(desk.apps[1].info()._replace(title="Cheddar cheese - Google Chrome"))


@pytest.mark.parametrize("step, risky", [
    ({"do": "click", "name": "Send", "control": 50000}, True), ({"do": "click", "name": "", "words": "Διαγραφή"}, True), ({"do": "click", "name": "Place order"}, True), ({"do": "click", "name": "Export"}, False),
    ({"do": "click", "name": "Sender"}, False), ({"do": "press", "keys": ["delete"]}, True), ({"do": "press", "keys": ["enter"]}, False), ({"do": "press", "keys": ["enter"], "program": "Discord"}, True),
    ({"do": "press", "keys": ["enter"], "program": "powershell"}, True), ({"do": "press", "keys": ["enter"], "program": "chrome", "title": "(2) WhatsApp - Google Chrome"}, True),
    ({"do": "press", "keys": ["enter"], "program": "chrome", "title": "Skroutz - Google Chrome"}, False)])
def test_what_cannot_be_taken_back(step, risky):
    assert bool(steps.danger({"window": {"program": step.pop("program", "blender"), "title": step.pop("title", "")}, "times": 1, "button": "left", **step})) == risky


# -- once, and then again ------------------------------------------------------------------------------------------------------------------------------------------------


def test_shown_once_and_done_again(able):
    row = shown(able)
    assert [steps.described(s) for s in row["steps"]] == ["Click the File button", "Click the Export video button"]
    app = able.desk.apps[0]
    app.box, app.theme = (-1000, 300, -360, 780), DARK      # on the other screen, in other colours
    assert again(able) == "Done: export the video." and app.clicked == ["File", "Export video"]
    assert able.learned.rows()[0]["runs"] == 1 and not able.desk.listeners and not any(d.open for d in able.desk.drawn)


def test_what_looks_different_is_found_by_its_name(able):
    """As a field in a browser does, once the cursor is in it. Not if there are two of that name, or none."""
    shown(able)
    app, draw = able.desk.apps[0], able.desk.apps[0].draw
    app.box = 300, 200, 940, 680

    def other():
        picture = draw()
        for x, y, w, h in (place for label, place in app.buttons.items() if label.startswith("Export video")):
            cv2.rectangle(picture, (x - 3, y - 3), (x + w + 3, y + h + 3), (30, 90, 200), -1)
        return picture
    app.draw = other
    assert again(able) == "Done: export the video." and app.clicked == ["File", "Export video"]
    app.buttons["Export video#2"] = (300, 380, 130, 30)
    assert "step 2" in again(able) and app.clicked == ["File", "Export video", "File"]


@pytest.mark.parametrize("said", ["export the video", "Export my video!", "do the export", "run export the video", "please export the video again", "do the video export thing"])
def test_ways_to_ask_for_it(able, said):
    row = shown(able)
    assert bool(able.learned.meant(said)) == (said != "do the video export thing") and row["name"] == "export the video"


@pytest.mark.parametrize("said", ["run blender", "export", "video", "export the video in 10 minutes", "what is the video", "do it", "where is the video", "start the video", "don't export the video"])
def test_what_does_not_ask_for_it(able, said):
    shown(able)
    assert able.learned.meant(said) is None


def test_a_name_in_greek(able):
    row = shown(able, "Εξαγωγή βίντεο")
    assert row["name"] == "Εξαγωγή βίντεο" and able.learned.meant("εξαγωγη βιντεο")
    assert again(able, "Εξαγωγή βίντεο") == "Done: Εξαγωγή βίντεο."


def test_it_asks_for_a_name(able):
    assert able.say("watch me do this") == "Okay, I'm watching. Press F9 or say done when you're finished."
    able.desk.click("File")
    assert able.say("done") == "Got it. What shall I call it?"
    assert "already means something" in able.say("call it what time is it")
    assert ":" in able.say("what time is it")       # they went on to something else, and may still name it
    able.claude()
    assert able.say("why is the sky blue") == "Claude's normal answer" and able.say("call it nothing special yet") == "Okay. Say nothing special yet, and I'll do it."
    shown(able, "tidy the timeline")
    able.say("watch me")
    able.desk.click("Edit")
    able.say("that is it")
    assert able.say("Clean Up The Scene") == "Okay. Say Clean Up The Scene, and I'll do it." and able.learned.meant("clean up the scene")
    able.say("watch me do this")
    assert able.say("finished") == "I didn't see you do anything."
    able.say("watch me do this")
    able.desk.click("Edit")
    n = len(able.learned.rows())
    assert able.say("cancel") == "Okay, I forgot what I saw." and len(able.learned.rows()) == n and able.learned.watching is None


def test_f9_ends_it(able):
    able.say("learn how to export the video")
    able.desk.click("File")
    heard = able.desk.listeners[0]
    assert heard(Event("key", code=0x78, at=time.monotonic())) is True       # and the program doesn't get it
    until(lambda: able.told)
    assert able.told == ["Got it. Say export the video, and I'll do it."] and able.learned.watching is None


def test_it_stops_after_five_minutes(able, monkeypatch):
    monkeypatch.setattr(steps, "LONGEST", 0.3)
    able.say("learn how to export the video")
    able.desk.click("File")
    until(lambda: able.told)
    assert able.told[0].startswith("That was 5 minutes, so I stopped. Got it.")


def test_a_button_that_is_not_there_any_more(able):
    shown(able)
    app = able.desk.apps[0]
    del app.buttons["Export video"]
    assert again(able) == "I can't find the Export video button, so I stopped at step 2 of 2." and app.clicked == ["File"]


def test_two_that_cannot_be_told_apart(able):
    app = able.desk.apps[0] = rows_with_delete(["holiday", "invoice", "letter"])
    shown(able, "tidy the letter", lambda: able.desk.click("Delete#letter"))
    app.buttons = rows_with_delete(["same", "same2"]).buttons
    assert able.say("tidy the letter") == "That clicks the Delete button. Shall I do it?" and able.say("yes") == "Okay."
    until(lambda: able.told)
    assert "Delete button" in able.told[0] and app.clicked == []


@pytest.mark.parametrize("how", ["mouse", "key", "stop"])
def test_the_user_takes_over(able, how):
    shown(able)
    app = able.desk.apps[0]
    app.on_click["File"] = {"mouse": lambda: able.desk.tell(Event("move", 900, 900, 40)), "key": lambda: able.desk.key(0x1B), "stop": lambda: able.told.append(able.say("stop"))}[how]
    assert again(able) == ("Stopped." if how == "stop" else "You took over, so I stopped.")
    time.sleep(0.2)
    assert app.clicked == ["File"] and able.learned.player is None and len(able.told) == 1


def test_a_desk_that_was_bumped_is_nobody(able):
    shown(able)
    able.desk.apps[0].on_click["File"] = lambda: able.desk.tell(Event("move", 300, 300, 2))
    assert again(able) == "Done: export the video."


def test_text_arrives(able):
    def do():
        able.desk.click("_Name")
        able.desk.types("My holiday film")
        able.desk.key(0x0D)
    row = shown(able, "name the film", do)
    assert "holiday" not in json.dumps([steps.described(s) for s in row["steps"]])
    assert again(able, "name the film") == "Done: name the film."
    app = able.desk.apps[0]
    assert app.text == "My holiday film" and app.keys[-1] == ("enter",)


def test_letters_that_are_shortcuts_are_pressed(able):
    able.desk.names = False
    row = shown(able, "move it", lambda: able.desk.types("gx"))
    assert row["steps"][0]["ask"] and row["steps"][0]["text"] == ""       # it may have been a password
    able.desk.names = True
    able.desk.focused = lambda within=0: Control("", 50033, False, None, 1001)      # Windows knows that it's no field
    shown(able, "move it", lambda: able.desk.types("gx"))
    assert again(able, "move it") == "Done: move it." and able.desk.apps[0].keys == [(ord("G"),), (ord("X"),)]


def test_where_windows_knows_no_field_only_a_few_letters_are_kept(desk):
    """A program that draws its own field for a password doesn't say so."""
    desk.focused = lambda within=0: Control("", 50033, False, None, 1001)
    t = taking(desk)
    desk.types("hunter")
    t.end_typing()
    assert t.steps[0]["ask"] and t.steps[0]["text"] == "" and t.steps[0]["codes"] == []


def test_text_that_is_asked_each_time(able):
    row = shown(able, "name the film", lambda: (able.desk.click("_Name"), able.desk.types("old")))
    able.learned.change(row["id"], 1, ask=True)
    assert able.say("name the film") == "What shall I type?" and able.say("Ταινία 5") == "Okay."
    until(lambda: able.told)
    assert able.desk.apps[0].text == "Ταινία 5"
    assert able.say("name the film") == "What shall I type?" and able.say("never mind") == "Okay." and able.a.pending is None


def test_a_password_field_stops_it(able):
    shown(able, "name the film", lambda: (able.desk.click("_Name"), able.desk.types("old")))
    able.desk.password = True
    assert "password" in again(able, "name the film") and able.desk.apps[0].text == ""


def test_another_window_in_front(able):
    """What I type must not end up in a chat that opened meanwhile."""
    shown(able, "name the film", lambda: (able.desk.click("_Name"), able.desk.types("old")))
    chat = App(9, "discord", "Friends - Discord", (0, 0, 90, 60), {})
    bring = able.desk.bring
    able.desk.bring = lambda w: None if w.program == "blender" and chat in able.desk.apps else bring(w)
    able.desk.apps[0].on_click["_Name"] = lambda: able.desk.apps.insert(0, chat)
    assert "Another window came to the front" in again(able, "name the film") and chat.text == ""


def test_the_program_is_started(able, monkeypatch):
    shown(able)
    app = able.desk.apps.pop()
    started = []
    monkeypatch.setattr(able.learned.computer, "find_program", lambda name: SimpleNamespace(name="Blender 4.2") if name == "Blender" else None)
    monkeypatch.setattr(able.learned.computer, "start", lambda program: (started.append(program.name), able.desk.apps.append(app)))
    assert again(able) == "Done: export the video." and started == ["Blender 4.2"]
    able.desk.apps.clear()
    monkeypatch.setattr(able.learned.computer, "find_program", lambda name: None)
    assert again(able).startswith("I can't find Blender on this computer.")


def test_a_program_that_runs_as_administrator(able):
    shown(able)
    able.desk.apps[0].elevated = True
    assert again(able).startswith("Blender runs as administrator, and Windows doesn't let me touch that") and not able.desk.apps[0].clicked


def test_which_window():
    w = Window(1, "blender", "Film 2 - Blender", "Main", False, (0, 0, 9, 9), 1.0, 1)
    wanted = {"program": "blender", "title": "Film 1* - Blender", "kind": "Main", "owned": False}
    assert repeating.fits(wanted, w) == 1.0 and repeating.fits(wanted, w._replace(program="gimp")) == 0
    dialog = {**wanted, "title": "Export", "owned": True}
    assert repeating.fits(dialog, w) == 0 and repeating.fits(dialog, w._replace(title="Export", owned=True)) == 1.0


def test_programs_in_a_frame_are_told_apart_by_their_title():
    w = Window(1, "ApplicationFrameHost", "Calculator", "ApplicationFrameWindow", False, (0, 0, 9, 9), 1.0, 1)
    wanted = {"program": "ApplicationFrameHost", "title": "Calculator", "kind": "ApplicationFrameWindow", "owned": False}
    assert repeating.fits(wanted, w) == 1.0 and repeating.fits(wanted, w._replace(title="Settings")) == 0 and steps.program_of(wanted) == "Calculator"


def test_only_for_the_owner(able):
    shown(able)
    able.store.enroll("Tsiv", "bypass", np.ones(4))
    for stranger in (Voice(None), Voice(np.ones(4), "Maria", "trusted")):
        for said in ("export the video", "watch me do this", "forget export the video"):
            assert "owner" in able.say(said, stranger), said
    assert able.desk.apps[0].clicked == [] and able.learned.watching is None and able.learned.rows()


def test_ghost_mode(able):
    row = shown(able)
    able.store.ghost = True
    assert "host mode" in able.say("export the video") and "host mode" in able.say("watch me do this")
    with pytest.raises(GhostModeError):
        able.learned.run(row)
    with pytest.raises(CheddarError):
        able.learned.by_rule("export the video", True)
    able.store.ghost = False
    able.say("watch me do this")
    able.desk.click("File")
    able.store.ghost = True
    until(lambda: able.told)
    assert able.told[0].startswith("I didn't see you do anything.") and len(able.learned.rows()) == 1


def test_it_survives_a_restart_and_is_forgotten(able, tmp_path):
    row = shown(able)
    folder = able.store.folder
    other = Store(folder)
    fresh = learned.Learned(other, None, lambda p, t: False)
    assert fresh.meant("export the video")["steps"] == row["steps"] and fresh._ready(row["steps"][1], None)["look"].picture.size
    other.close()
    assert able.say("forget how to export the video") == "Forget this: export the video?" and able.say("yes") == "Okay, I forgot it."
    assert not able.learned.rows() and not able.learned.clicks.rows()
    shown(able)
    able.say("forget everything")
    able.say("yes")
    assert not able.learned.rows() and not able.learned.clicks.rows()


def test_shown_again_replaces_it(able):
    shown(able)
    shown(able, do=lambda: able.desk.click("Export audio"))
    assert len(able.learned.rows()) == 1 and [s["name"] for s in able.learned.rows()[0]["steps"]] == ["Export audio"] and len(able.learned.clicks.rows()) == 1
    assert able.say("what have you learned") == "One thing: export the video."


def test_in_a_rule(able):
    shown(able)
    assert able.say("every Friday at 6 pm, export the video") == 'Okay. On Fridays at 6:00 PM, I\'ll do "export the video".'
    assert able.say("export the video in 10 minutes").startswith("Okay.") and [r["steps"] for r in able.a.routines.rows()] == [[{"repeat": "export the video"}]] * 2
    able.a.routines.perform([{"repeat": "export the video"}])
    assert able.desk.apps[0].clicked == ["File", "Export video"]
    able.told.clear()
    able.a.routines.perform([{"repeat": "export the video"}], trusted=False)
    assert "owner" in able.told[0]
    shown(able, "tidy up the bin", lambda: able.desk.key(0x2E))
    assert "when you ask me yourself" in able.say("every Friday at 6, tidy up the bin") and len(able.a.routines.rows()) == 2
    able.learned.gaming = lambda: True
    able.told.clear()
    able.a.routines.perform([{"repeat": "export the video"}])
    assert "in a game" in able.told[0]


def test_a_password_keeps_it_out_of_rules(able):
    row = shown(able, "sign me up", lambda: able.desk.types("secret", secret=True))
    assert row["steps"][0]["password"] and "needs a password" in able.say("every Friday at 6 pm, sign me up")


def test_nothing_of_it_is_for_claude(able):
    assert "_watch" not in able.a.atdesk.ALLOWED and "_watch_how" not in able.a.atdesk.ALLOWED
    assert "don't understand" in able.a._claude_says("learn how to export the video", CLAUDE)


@pytest.mark.parametrize("said", ["watch me do this", "Watch me", "watch what I do", "let me show you how", "let me show you how to do this", "record what I'm doing", "learn how to export the video", "Cheddar, let me show you how to export the video",
                                  "watch how I export the video", "let me teach you to export the video", "I'll show you how to export the video"])
def test_ways_to_begin(able, said):
    assert able.say(said).startswith("Okay, I'm watching."), said


@pytest.mark.parametrize("said", ["watch my desk", "watch my posture", "look at this", "let me show you something", "learn my face", "learn this mug", "watch out", "remember how I like my coffee", "learn how I look", "watch the door",
                                  "show me how to export the video", "teach blue mug", "watch the news", "learn blue mug", "how do I learn guitar"])
def test_ways_not_to_begin(able, said):
    assert able.a.route_of(said) not in ("_watch", "_watch_how"), said


def test_not_on_windows(store):
    if pc.WINDOWS:
        pytest.skip("this is Windows")
    a = Assistant(store)
    showing.add(a, tools.Kit(*[lambda *w, **k: None] * 7))
    assert a.handle("watch me do this").text == "I can only learn that on Windows." and a.tools.pointing.ready is False
    assert Assistant(store).handle("watch me do this").text == "I can't do that in this mode."
    with pytest.raises(CheddarError):
        desktop.front()


# -- pointing ----------------------------------------------------------------------------------------------------------------------------------------------------------------


BLENDER = Window(1, "blender", "My film - Blender", "Main", False, (0, 0, 800, 600), 1.0, 1)
CHROME = Window(2, "chrome", "News - Google Chrome", "Chrome_WidgetWin_1", False, (0, 0, 800, 600), 1.0, 2)


@pytest.mark.parametrize("said", ["how do i add a bevel in blender", "where is the export button", "where is the render settings", "show me how to add a bevel", "point at the button for exporting", "how do i do this here", "how do i change the font on this page",
                                  "where do i click to export", "which button do i press", "where can i find the modifiers in blender", "how do i open the layers panel", "how do i export this", "how can i add a light in blender", "what do i click next",
                                  "show me where to click", "where should i click here", "find the search box", "how do i rename my layer"])
def test_a_question_about_the_screen(said):
    assert pointing.about_screen(said, BLENDER, [BLENDER, CHROME]) == BLENDER, said


@pytest.mark.parametrize("said", ["how do i cook rice", "where are my keys", "how do i get to the airport", "how do i say hello in greek", "where is the remote button", "where is my phone", "how are you", "how do i tie a tie", "where is maria",
                                  "how do i get out of here", "how do i get from here to athens", "show me my keys", "show me how to cook pasta", "where is the tv", "how old is the earth", "how do i turn on the tv", "where is the power button on my tv",
                                  "how do i open the door", "find my wallet", "where is my red button", "how do i feel", "show me the settings", "what is the weather", "how do i change a tire", "where are my glasses in here", "point the camera at the door"])
def test_a_question_about_something_else(said):
    assert pointing.about_screen(said, BLENDER, [BLENDER, CHROME]) is None, said


def test_a_question_depends_on_the_window():
    assert pointing.about_screen("how do i add a bevel in blender", CHROME, [CHROME, BLENDER]) == BLENDER
    assert pointing.about_screen("how do i add a bevel in blender", CHROME, [CHROME]) is None and pointing.about_screen("how do i export this", CHROME, [CHROME]) is None
    assert pointing.about_screen("where is the export button", None, []) is None
    assert pointing.about_screen("where is the panic button", BLENDER, [BLENDER], lambda name: name == "panic button") is None


def box_of(app, name, picture):
    """Where a button is in the picture that Claude got."""
    x, y, w, h = (v * app.scale * picture.shape[1] / (app.box[2] - app.box[0]) for v in app.buttons[name])
    return [round(x), round(y), round(x + w), round(y + h)]


@pytest.mark.parametrize("box, scale", [((100, 80, 740, 560), 1.0), ((-1280, 0, 0, 1080), 1.5), ((0, 0, 1920, 1080), 2.0)])
def test_the_ring_is_around_the_right_thing(able, box, scale):
    able.claude()
    able.desk.names = False
    app = able.desk.apps[0] = editor(box=box, scale=scale)
    see = able.a.brain._see
    able.a.brain._see = lambda picture, request, schema: {**see(picture, request, schema), "box": box_of(app, "Export video", picture)}
    able.answers.append({"say": "Click Export video."})
    assert able.say("where is the export button") == "Click Export video."
    x, y, w, h = BUTTONS["Export video"]
    wanted = [box[0] + x * scale, box[1] + y * scale, box[0] + (x + w) * scale, box[1] + (y + h) * scale]
    assert np.abs(np.array(able.points.now.box) - wanted).max() <= 3
    ring = able.desk.drawn[-1]
    place = round(wanted[0]) - round(10 * scale) - ring.left, round((wanted[1] + wanted[3]) / 2) - ring.top
    assert tuple(ring.image[place[1], place[0]]) == (*desktop.RING, 255) and ring.image[round((wanted[1] + wanted[3]) / 2) - ring.top, round((wanted[0] + wanted[2]) / 2) - ring.left, 3] == 0
    assert able.sent[0][0].shape[1] <= 1400 and "where is the export button" in able.sent[0][1]


def test_windows_knows_the_button_better():
    box = (100, 100, 200, 130)
    assert pointing.snapped(box, Control("", 1, False, (95, 98, 210, 134), 1)) == (95, 98, 210, 134)
    for other in (None, Control("", 1, False, None, 1), Control("", 1, False, (0, 0, 1900, 1000), 1), Control("", 1, False, (300, 100, 400, 130), 1)):
        assert pointing.snapped(box, other) == box


def test_one_step_after_the_other(able):
    able.claude()
    able.answers += [{"say": "Click File.", "box": [10, 40, 70, 66], "more": True}, {"say": "Now click Export video.", "box": [420, 300, 550, 332], "more": True}, {"say": "Choose a folder.", "more": True}, {"done": True, "say": ""}]
    assert able.say("how do I export this in Blender?") == "Click File."
    able.desk.click("Edit")         # not that one
    time.sleep(0.3)
    assert able.told == [] and able.desk.drawn[0].open
    able.desk.click("File")
    until(lambda: able.told)
    assert able.told == ["Now click Export video."] and not able.desk.drawn[0].open and able.desk.drawn[1].open and "Click File." in able.sent[1][1]
    assert able.say("next") == "Choose a folder." and not able.desk.drawn[1].open
    assert able.say("next") == "That's it."
    until(lambda: able.points.now is None)
    assert not able.desk.listeners and able.points.today() == 4


@pytest.mark.parametrize("said", ["thanks", "stop showing me", "stop", "got it", "okay"])
def test_the_ring_goes_away(able, said):
    able.claude()
    able.answers.append({"box": [10, 40, 70, 66], "more": True})
    able.say("where is the file menu")
    assert able.desk.drawn[0].open
    able.say(said)
    assert not able.desk.drawn[0].open and able.points.now is None and not able.desk.listeners


def test_click_it_for_me(able):
    able.claude()
    app = able.desk.apps[0]
    able.answers.append({"say": "Click File.", "label": "File", "box": [10, 40, 70, 66]})
    able.say("where is the file menu")
    assert able.say("click it for me") == "Okay." and app.clicked == ["File"]
    until(lambda: able.points.now is None)
    app.buttons["Send"] = (300, 200, 90, 30)
    able.answers.append({"say": "Click Send.", "label": "Send", "box": [300, 200, 390, 230]})
    able.say("where is the send button")
    assert able.say("click it") == "That looks like Send. Shall I click it?" and app.clicked == ["File"]
    assert able.say("no") == "Okay, I won't." and app.clicked == ["File"]
    able.say("click it")
    app.buttons["Send"] = (300, 260, 90, 30)        # it moved meanwhile
    assert able.say("yes") == "That isn't there any more." and app.clicked == ["File"]


def test_it_asks_before_the_first_picture(able):
    able.claude()
    able.store.set_state("pointing", None)
    question = "For that I send a picture of this window to Claude. Is that okay?"
    assert able.say("where is the export button") == question and not able.sent
    assert able.say("no") == "Claude's normal answer" and not able.sent and able.say("where is the export button") != question
    assert able.say("which button do I press to export") == question
    able.answers.append({"say": "Click Export video."})
    assert able.say("yes") == "Click Export video." and len(able.sent) == 1


def test_not_about_the_screen_after_all(able):
    able.claude()
    able.answers.append({"about": False})
    assert able.say("how do I cut an onion") == "Claude's normal answer" and able.points.now is None and not able.desk.drawn


def test_private_windows_and_limits(able):
    able.claude()
    app = able.desk.apps[0]
    app.title, app.program = "Eurobank - Google Chrome", "chrome"
    assert "private" in able.say("where is the login button")
    able.store.set_state("screen skip", ["film"])
    app.title, app.program = "My film - Blender", "blender"
    able.a.tools.pointing.private = lambda program, title: "film" in title
    assert "private" in able.say("where is the login button") and not able.sent
    able.a.tools.pointing.private = lambda program, title: False
    able.store.set_state("pointed", [time.strftime("%Y-%m-%d"), pointing.A_DAY])
    assert "my limit" in able.say("where is the login button") and not able.sent and able.points.now is None
    able.store.ghost = True
    able.say("where is the login button")
    assert not able.sent
    able.store.ghost = False
    able.a.brain.send_pictures = False
    able.say("where is the login button")
    assert not able.sent


def test_a_private_window_after_the_click(able):
    able.claude()
    able.answers.append({"box": [10, 40, 70, 66], "more": True})
    able.say("where is the file menu")
    bank = App(7, "chrome", "winbank - Google Chrome", (0, 0, 500, 400), {})
    able.desk.apps[0].on_click["File"] = lambda: able.desk.apps.insert(0, bank)
    able.desk.click("File")
    until(lambda: able.told)
    assert "private" in able.told[0] and len(able.sent) == 1


def test_asked_on_my_own_page_it_means_the_window_behind(able):
    able.claude()
    able.desk.apps.insert(0, App(5, "msedge", "Cheddar - Personal - Microsoft\u200b Edge", (0, 0, 800, 600), {}))
    able.answers.append({"say": "Click File.", "box": [10, 40, 70, 66]})
    assert able.say("where is the file menu") == "Click File." and able.desk.apps[0].program == "blender"


def test_a_stranger_does_not_see_the_screen(able):
    able.claude()
    able.store.enroll("Tsiv", "bypass", np.ones(4))
    assert "owner" in able.say("where is the export button", Voice(None)) and not able.sent


def test_what_the_guide_says(able):
    shown(able)
    for said in ("export the video", "do the export", "run export the video"):
        assert able.learned.meant(said), said
    assert able.say("every Friday at 6 pm, export the video").startswith("Okay. On Fridays") and able.say("what have you learned") == "One thing: export the video."
    assert able.say("forget how to export the video").startswith("Forget this") and able.say("no") == "Okay."
    able.claude()
    for said in ("How do I add a bevel in Blender?", "Where is the export button?", "Show me how to rename this layer", "Where do I click to change the font?", "How do I do this here?"):
        able.answers.append({"say": "Click it."})
        assert able.say(said) == "Click it.", said


# -- the page ------------------------------------------------------------------------------------------------------------------------------------------------------------------


def test_the_page(web, desk, fast):  # noqa: F811
    state = ok(web("GET", "/api/showing"))
    assert state["rows"] == [] and state["windows"] == pc.WINDOWS and not state["pointing"]["ready"]
    part = web.a.tools.showing.learned
    part.windows, part.read = desk, lambda picture: ""
    ok(web.post("/api/showing/watch", {"name": ""}))
    assert ok(web("GET", "/api/showing"))["watching"]
    desk.click("_Name")
    desk.types("private words")
    desk.click("Save")
    number = ok(web.post("/api/showing/finish", {}))["unnamed"]
    ok(web.post("/api/showing/name", {"id": number, "name": "Ονόμασέ το"}))
    status, body = web("GET", "/api/showing")
    assert b"private words" not in (body if isinstance(body, bytes) else json.dumps(body).encode())
    row = ok((status, body))["rows"][0]
    assert row["name"] == "Ονόμασέ το" and [s["say"] for s in row["steps"]] == ["Click the _Name field", "Type 13 letters", "Click the Save button"] and row["asks"] == [] and row["risks"] == []
    assert web("GET", f"/snapshot/{row['steps'][0]['picture']}?as=clean")[0] == 200
    assert ok(web.post("/api/showing/text", {"id": number, "step": 1})) == {"words": "private words"}
    ok(web.post("/api/showing/step", {"id": number, "step": 1, "text": "other words", "ask": False}))
    ok(web.post("/api/showing/step", {"id": number, "step": 0, "delete": True}))
    assert [s["n"] for s in ok(web("GET", "/api/showing"))["rows"][0]["steps"]] == [1, 2]
    ok(web.post("/api/showing/run", {"id": number}))
    until(lambda: part.rows()[0]["runs"])
    assert desk.apps[0].text == "other words"
    ok(web.post("/api/showing/step", {"id": number, "step": 1, "ask": True}))
    for path, data in (("run", {"id": number}), ("run", {"id": number, "answers": []}), ("run", {"id": 999}), ("run", {"id": "x"}), ("text", {"id": number, "step": 2}), ("text", {"id": number, "step": 50}), ("step", {"id": number, "step": 1, "text": 5}),
                       ("step", {"id": number, "step": 1, "text": "x" * 3000}), ("step", {"id": number, "step": 1, "ask": "yes"}), ("name", {"id": number, "name": ""}), ("name", {"id": number, "name": "what time is it"}), ("remove", {})):
        status, body = web.post(f"/api/showing/{path}", data)
        assert 400 <= status < 500, (path, data, status)
    ok(web.post("/api/pointing", {"on": False}))
    assert ok(web("GET", "/api/showing"))["pointing"]["on"] is False
    ok(web.post("/api/showing/remove", {"id": number}))
    assert not part.rows() and not part.clicks.rows()


# -- Windows itself -------------------------------------------------------------------------------------------------------------------------------------------------------------


def test_the_layout_of_what_windows_gets():
    size = ctypes.sizeof
    if size(ctypes.c_void_p) == 8:
        assert (size(keys.Input), size(desktop.Message), size(desktop.HeardMouse), size(desktop.HeardKey), size(desktop.Focus)) == (40, 48, 32, 24, 72)
        assert (keys._Either.key.offset, keys.Input.of.offset, desktop.HeardMouse.extra.offset, desktop.HeardKey.extra.offset, desktop.Focus.box.offset) == (0, 8, 24, 16, 56)
    assert size(desktop.Point) == 8 and size(desktop.Box) == 16 and size(desktop.Blend) == 4


def test_where_the_mouse_goes():
    for start, size in ((0, 1920), (-1280, 3200), (-3840, 7680)):
        for place in range(start, start + size, 7):
            assert desktop.share(place, start, size) * size // 65536 + start == place


def test_the_ring_stays_near_its_box():
    for box in ((5, 5, 40, 25), (1880, 1050, 1915, 1078), (900, 500, 1000, 540), (-1200, 10, -1100, 40)):
        image, left, top = desktop.ring(box, (-1280, 0, 1920, 1080), 1.5)
        assert image.dtype == np.uint8 and max(image.shape) < 700 and left <= box[0] and top <= box[1] and left + image.shape[1] >= box[2] and top + image.shape[0] >= box[3]


@pytest.fixture
def real(tmp_path):
    window = Real(tmp_path)
    yield window
    window.close()


on_windows = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")


@on_windows
def test_windows_shown_once_and_done_again(real, store):
    said = []
    part = learned.Learned(store, None, lambda program, title: False, said.append, read=lambda picture: "")
    assert part.watch("export the video").startswith("Okay")
    assert part.recorder.sign.shown
    real.click("Export audio")
    real.click("field")
    real.types("Hello World")
    real.user(keys.Key(0x0D, 0x1C))
    real.user(keys.Key(0x0D, 0x1C, 2))
    assert real.wait("clicked") == "Export audio" and real.wait("typed") == "Hello World"
    row, more = part.finish()
    assert [s["do"] for s in row["steps"]] == ["click", "click", "write", "press"], (row, more)
    assert row["steps"][2]["text"] == "Hello World" or row["steps"][2]["ask"], row["steps"][2]
    assert row["steps"][0]["window"]["title"] == "Cheddar test window"
    if row["steps"][2]["ask"]:
        part.change(row["id"], 2, text="Hello World", ask=False)
        row = part.get(row["id"])
    real.move(400, 330)
    real.click("Cancel")
    part.run(row)
    assert real.told("clicked") == ["Export audio", "Cancel", "Export audio"]
    until(lambda: len(real.told("typed")) == 2, 10)
    assert real.told("typed")[-1] == "Hello World"
    assert part.get(row["id"])["runs"] == 1


@on_windows
def test_windows_tells_my_input_from_theirs(real):
    events = []
    listener = desktop.Listener(events.append, pictures=True)
    try:
        real.click("Cancel")
        desktop.move(*real.middle("Cancel"))
        desktop.button("left", True)
        desktop.button("left", False)
        keys.press("f7")
        until(lambda: any(e.kind == "keyup" and e.mine for e in events))
    finally:
        listener.stop()
    presses = [e for e in events if e.kind == "press"]
    assert [e.mine for e in presses] == [False, True] and all(e.window.title == "Cheddar test window" and e.picture is not None for e in presses)
    assert (presses[0].x, presses[0].y) == real.middle("Cancel") == (presses[1].x, presses[1].y)
    assert any(e.kind == "key" and e.code == 0x76 and e.mine for e in events)
    count = len(events)
    keys.press("f7")
    time.sleep(0.2)
    assert len(events) == count


@on_windows
def test_windows_the_users_mouse_stops_it(real, store):
    part = learned.Learned(store, None, lambda program, title: False, read=lambda picture: "")
    part.watch("press them all")
    for name in ("Export video", "Export audio", "Cancel"):
        real.click(name)
    row, _ = part.finish()
    player_seen = threading.Event()

    def bump():
        until(lambda: len(real.told("clicked")) >= 4, 20)
        real.user(keys.Mouse(60, 40, 0, 1))
        player_seen.set()
    threading.Thread(target=bump, daemon=True).start()
    with pytest.raises(repeating.Stopped):
        part.run({**row, "steps": row["steps"] * 6})
    assert player_seen.is_set() and part.player is None


@on_windows
def test_windows_the_ring(real):
    x, y, w, h = real.boxes["Export video"]
    box = x, y, x + w, y + h
    ring = desktop.Drawing(*desktop.ring(box, desktop.screen()), seconds=20)
    try:
        assert ring.shown
        time.sleep(0.4)
        picture, corner = desktop.picture((x - 60, y - 40, x + w + 120, y + h + 120))
        orange = (np.abs(picture.astype(int) - desktop.RING).max(2) < 12)
        rows, columns = np.nonzero(orange)
        assert orange.sum() > 300 and abs(columns.min() + corner[0] - (x - 10)) <= 6 and abs(rows.min() + corner[1] - (y - 10)) <= 6
        assert desktop.under(*real.middle("Export video")).title == "Cheddar test window" == desktop.under(x - 10, y + h // 2).title
        desktop.move(*real.middle("Export video"))
        desktop.button("left", True)
        desktop.button("left", False)
        assert real.wait("clicked") == "Export video"
    finally:
        ring.close()
    time.sleep(0.2)
    picture, _ = desktop.picture((x - 60, y - 40, x + w + 120, y + h + 120))
    assert (np.abs(picture.astype(int) - desktop.RING).max(2) < 12).sum() < 20 and not ring.shown


@on_windows
def test_windows_what_it_knows(real):
    front = next(w for w in desktop.windows() if w.title == "Cheddar test window")
    desktop.bring(front)
    assert desktop.front().handle == front.handle and desktop.window(front.handle).program.lower().startswith("python") and front.scale >= 1
    assert desktop.out_of_reach(front) is False and desktop.window(12345678) is None
    left, top, right, bottom = front.box
    assert right - left >= 500 and desktop.picture(front.box)[0].shape[:2] == (bottom - top, right - left)
    controls = desktop.Controls()
    found = None
    for _ in range(5):
        found = found or controls.at(*real.middle("Export video"), within=3)
    assert found and found.process == front.process and found.password is False
    controls.focused(within=3)
    assert desktop.letter(Event("key", code=ord("A"), scan=30, layout=ctypes.windll.user32.GetKeyboardLayout(0) & 0xFFFFFFFFFFFFFFFF)) in ("a", "α")
