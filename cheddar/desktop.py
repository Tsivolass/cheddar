"""What Windows knows and does on the screen: which window is where, every key and click as it happens, the mouse, what a button is called, and
drawing on top of everything. Windows only. Nothing here decides anything: `steps` and `pointing` do.

Everything counts in real pixels over all screens together, so a place left of the main screen is below zero. Each thread that asks for one
has to say so first, which `_windows_functions` does.
"""

import ctypes
import logging
import queue
import re
import threading
import time
import unicodedata
from collections import namedtuple
from functools import lru_cache
from types import SimpleNamespace

import cv2
import numpy as np

from . import CheddarError, keys, pc

log = logging.getLogger("cheddar")

# kind: what sort of window its program says it is. owned: does it belong to another, like a dialog? box: left, top, right, bottom. scale: 1.5 on a screen at 150 percent
Window = namedtuple("Window", "handle program title kind owned box scale process")
# kind: press, release, wheel, move, key, keyup. code: the button, how far, or the number of the key. mine: did I do it? layout: which keyboard.
# window: where it happened. front: the one in front. picture: what that window looked like just before a press, and corner: where it begins
Event = namedtuple("Event", "kind x y code scan at mine layout window front picture corner secret", defaults=(0, 0, 0, 0, 0.0, False, 0, None, None, None, (0, 0), False))
Control = namedtuple("Control", "name kind password box process")
# A field of a web page. n: its number, for `Controls.enter` and `again`. hint: what a page says about it besides its name. key: what the page calls it
# inside. value: what is written in it. locked: it can't be changed
Field = namedtuple("Field", "n name hint key kind password box value locked")
FIELDS, WORDS = 80, 1_000_000       # that I read at most of a page: fields, and letters

_PRESSES = {0x0201: ("press", "left"), 0x0202: ("release", "left"), 0x0204: ("press", "right"), 0x0205: ("release", "right"), 0x0207: ("press", "middle"), 0x0208: ("release", "middle"),
            0x020A: ("wheel", ""), 0x0200: ("move", "")}
_BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
_TWOS = {"´": "\u0301", "΄": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303", "¨": "\u0308", "΅": "\u0308\u0301", "¸": "\u0327", "ˇ": "\u030c", "˚": "\u030a", "˘": "\u0306", "˙": "\u0307", "˝": "\u030b", "˛": "\u0328"}


# Of a fixed size, so that their layout can be checked on any 64-bit computer.
class Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32)]


class Box(ctypes.Structure):
    _fields_ = [("left", ctypes.c_int32), ("top", ctypes.c_int32), ("right", ctypes.c_int32), ("bottom", ctypes.c_int32)]


class Message(ctypes.Structure):
    _fields_ = [("window", ctypes.c_void_p), ("what", ctypes.c_uint32), ("w", ctypes.c_size_t), ("l", ctypes.c_ssize_t), ("time", ctypes.c_uint32), ("at", Point), ("private", ctypes.c_uint32)]


class HeardMouse(ctypes.Structure):     # MSLLHOOKSTRUCT
    _fields_ = [("at", Point), ("data", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("time", ctypes.c_uint32), ("extra", ctypes.c_size_t)]


class HeardKey(ctypes.Structure):       # KBDLLHOOKSTRUCT
    _fields_ = [("code", ctypes.c_uint32), ("scan", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("time", ctypes.c_uint32), ("extra", ctypes.c_size_t)]


class Focus(ctypes.Structure):          # GUITHREADINFO
    _fields_ = [("size", ctypes.c_uint32), ("flags", ctypes.c_uint32), *((n, ctypes.c_void_p) for n in ("active", "focus", "capture", "menu", "moving", "caret")), ("box", Box)]


class Blend(ctypes.Structure):          # BLENDFUNCTION
    _fields_ = [("how", ctypes.c_uint8), ("flags", ctypes.c_uint8), ("whole", ctypes.c_uint8), ("each", ctypes.c_uint8)]


@lru_cache(1)
def _library():
    """The functions of Windows with what goes in and out of each. Loaded separately, so that others' ideas of them don't get in the way."""
    P, HANDLE, DWORD, BOOL, INT, UINT = ctypes.POINTER, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_int, ctypes.c_uint
    WP, LP, TEXT = ctypes.c_size_t, ctypes.c_ssize_t, ctypes.c_wchar_p
    HOOK = ctypes.WINFUNCTYPE(LP, INT, WP, LP)
    wanted = {
        "user32": {
            "SetThreadDpiAwarenessContext": (HANDLE, HANDLE), "SetWindowsHookExW": (HANDLE, INT, HOOK, HANDLE, DWORD), "CallNextHookEx": (LP, HANDLE, INT, WP, LP), "UnhookWindowsHookEx": (BOOL, HANDLE),
            "GetMessageW": (INT, P(Message), HANDLE, UINT, UINT), "PeekMessageW": (BOOL, P(Message), HANDLE, UINT, UINT, UINT), "PostThreadMessageW": (BOOL, DWORD, UINT, WP, LP),
            "TranslateMessage": (BOOL, P(Message)), "DispatchMessageW": (LP, P(Message)), "GetForegroundWindow": (HANDLE,), "WindowFromPoint": (HANDLE, Point), "GetAncestor": (HANDLE, HANDLE, UINT),
            "GetWindow": (HANDLE, HANDLE, UINT), "GetWindowTextW": (INT, HANDLE, TEXT, INT), "GetClassNameW": (INT, HANDLE, TEXT, INT), "GetWindowThreadProcessId": (DWORD, HANDLE, P(DWORD)),
            "GetWindowRect": (BOOL, HANDLE, P(Box)), "GetDpiForWindow": (UINT, HANDLE), "GetCursorPos": (BOOL, P(Point)), "SetCursorPos": (BOOL, INT, INT), "GetSystemMetrics": (INT, INT), "GetKeyboardLayout": (HANDLE, DWORD),
            "ToUnicodeEx": (INT, UINT, UINT, P(ctypes.c_uint8), TEXT, INT, UINT, HANDLE), "GetKeyState": (ctypes.c_short, INT), "GetGUIThreadInfo": (BOOL, DWORD, P(Focus)), "GetWindowLongW": (ctypes.c_int32, HANDLE, INT),
            "CreateWindowExW": (HANDLE, DWORD, TEXT, TEXT, DWORD, INT, INT, INT, INT, HANDLE, HANDLE, HANDLE, HANDLE), "DestroyWindow": (BOOL, HANDLE), "SetWindowDisplayAffinity": (BOOL, HANDLE, DWORD),
            "UpdateLayeredWindow": (BOOL, HANDLE, HANDLE, P(Point), P(Point), HANDLE, P(Point), DWORD, P(Blend), DWORD), "SetWindowPos": (BOOL, HANDLE, HANDLE, INT, INT, INT, INT, UINT),
            "GetDC": (HANDLE, HANDLE), "ReleaseDC": (INT, HANDLE, HANDLE)},
        "gdi32": {"CreateCompatibleDC": (HANDLE, HANDLE), "CreateDIBSection": (HANDLE, HANDLE, HANDLE, UINT, P(HANDLE), HANDLE, DWORD), "SelectObject": (HANDLE, HANDLE, HANDLE), "DeleteObject": (BOOL, HANDLE), "DeleteDC": (BOOL, HANDLE)},
        "kernel32": {"GetModuleHandleW": (HANDLE, TEXT), "GetCurrentThreadId": (DWORD,), "GetCurrentProcess": (HANDLE,), "OpenProcess": (HANDLE, DWORD, BOOL, DWORD), "CloseHandle": (BOOL, HANDLE),
                     "QueryFullProcessImageNameW": (BOOL, HANDLE, DWORD, TEXT, P(DWORD))},
        "advapi32": {"OpenProcessToken": (BOOL, HANDLE, DWORD, P(HANDLE)), "GetTokenInformation": (BOOL, HANDLE, INT, HANDLE, DWORD, P(DWORD))},
        "dwmapi": {"DwmGetWindowAttribute": (ctypes.c_int32, HANDLE, DWORD, HANDLE, DWORD)},
        "ole32": {"CoInitializeEx": (ctypes.c_int32, HANDLE, DWORD), "CoCreateInstance": (ctypes.c_int32, HANDLE, HANDLE, DWORD, HANDLE, P(HANDLE))},
        "oleaut32": {"SysAllocString": (HANDLE, TEXT), "SysFreeString": (None, HANDLE)}}
    out = SimpleNamespace(HOOK=HOOK)
    for library, functions in wanted.items():
        dll = ctypes.WinDLL(library, use_last_error=True)
        for name, (result, *given) in functions.items():
            function = getattr(dll, name)
            function.restype, function.argtypes = result, given
            setattr(out, name, function)
    return out


def _windows_functions():
    if not pc.WINDOWS:
        raise CheddarError("I can only do that on Windows.")
    api = _library()
    api.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))      # real pixels on every screen
    return api


# -- windows ----------------------------------------------------------------------------------------------------------------------------------------------


def window(handle):
    """The Window with this handle, or None."""
    api, box, owner, title = _windows_functions(), Box(), ctypes.c_uint32(), ctypes.create_unicode_buffer(512)
    if not handle or not api.GetWindowThreadProcessId(handle, ctypes.byref(owner)):
        return None
    kind, path, size = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(1024), ctypes.c_uint32(1024)
    api.GetWindowTextW(handle, title, 512)
    api.GetClassNameW(handle, kind, 256)
    if api.DwmGetWindowAttribute(handle, 9, ctypes.byref(box), ctypes.sizeof(box)) and not api.GetWindowRect(handle, ctypes.byref(box)):     # the first without the invisible border
        return None
    process = api.OpenProcess(0x1000, False, owner.value)
    if process:
        api.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(size))
        api.CloseHandle(process)
    program = re.split(r"[\\/]", path.value)[-1].rpartition(".")[0]
    return Window(handle, program, title.value, kind.value, bool(api.GetWindow(handle, 4)), (box.left, box.top, box.right, box.bottom), (api.GetDpiForWindow(handle) or 96) / 96, owner.value)


def front():
    return window(_windows_functions().GetForegroundWindow())


def under(x, y):
    """The window that a click there would reach."""
    api = _windows_functions()
    return window(api.GetAncestor(api.WindowFromPoint(Point(x, y)), 2))


def windows():
    """All that have a title and can be seen, the one in front first."""
    _windows_functions()
    return [w for w in (window(handle) for handle, _, _ in pc._windows()) if w]


def bring(which):
    """To the front, and wait until it is there."""
    _windows_functions()
    keys.focus(which.handle)


def out_of_reach(which):
    """Does this window belong to a program that runs as administrator, while I don't? Windows then hides from me what is done in it."""
    api = _windows_functions()
    raised = lambda handle: _raised(api, handle)
    if raised(api.GetCurrentProcess()):
        return False
    process = api.OpenProcess(0x1000, False, which.process)
    if not process:
        return False
    try:
        return raised(process) is not False
    finally:
        api.CloseHandle(process)


def _raised(api, process):
    """True or False, or None if Windows doesn't let me ask, which it only does about a program with more rights than mine."""
    token, answer, size = ctypes.c_void_p(), ctypes.c_uint32(), ctypes.c_uint32()
    if not api.OpenProcessToken(process, 0x0008, ctypes.byref(token)):
        return None
    try:
        return bool(answer.value) if api.GetTokenInformation(token, 20, ctypes.byref(answer), 4, ctypes.byref(size)) else None
    finally:
        api.CloseHandle(token)


def screen():
    """(left, top, right, bottom) of all screens together."""
    left, top, width, height = map(_windows_functions().GetSystemMetrics, (76, 77, 78, 79))
    return left, top, left + width, top + height


def picture(box):
    """(picture, corner) of what is there on the screen, as far as it is on one. The picture is None if Windows doesn't give one, as while it's locked."""
    whole = screen()
    left, top, right, bottom = max(box[0], whole[0]), max(box[1], whole[1]), min(box[2], whole[2]), min(box[3], whole[3])
    return (keys.picture(left, top, right, bottom, floating=True) if right - left > 8 and bottom - top > 8 else None), (left, top)


# -- the mouse and the keyboard ---------------------------------------------------------------------------------------------------------------------------


def cursor():
    at = Point()
    _windows_functions().GetCursorPos(ctypes.byref(at))
    return at.x, at.y


def share(place, start, size):
    """A place on the screen the way Windows wants it: of 65536 parts. Rounded up, or it lands one pixel before."""
    return -(-(place - start) * 65536 // size)


def move(x, y):
    left, top, right, bottom = screen()
    keys.send(keys.Mouse(share(x, left, right - left), share(y, top, bottom - top), 0, 0x8000 | 0x4000 | 0x0001))
    time.sleep(0.01)
    if cursor() != (x, y):
        _windows_functions().SetCursorPos(x, y)


def button(which, down):
    keys.send(keys.Mouse(0, 0, 0, _BUTTONS[which][0 if down else 1]))


def wheel(notches):
    keys.send(keys.Mouse(0, 0, round(notches * 120) & 0xFFFFFFFF, 0x0800))


def letter(event, shift=False, right_alt=False, caps=False):
    """What a key types: "a", "" for one that types nothing, or ("´",) for an accent that waits for its letter."""
    api, held, out = _windows_functions(), (ctypes.c_uint8 * 256)(), ctypes.create_unicode_buffer(8)
    for code in ((0x10, 0xA0) if shift else ()) + ((0x11, 0xA2, 0x12, 0xA5) if right_alt else ()):
        held[code] = 0x80
    held[0x14] = int(caps)
    count = api.ToUnicodeEx(event.code, event.scan, held, out, 8, 4, event.layout)     # 4: leave no trace, or the accent the user typed is lost
    if count < 0:
        return (out.value[:1],)
    return "".join(c for c in out.value[:count] if c >= " " and c != "\x7f")


def typed_by(rows):
    """The words that these keys give in the window in front, each row the keys that are pressed together."""
    api, which, out, accent = _windows_functions(), front(), "", ""
    layout = api.GetKeyboardLayout(api.GetWindowThreadProcessId(which.handle, None) if which else 0) or 0
    for *held, code in rows:
        typed = letter(Event("key", code=code, scan=0, layout=layout), 0x10 in held, 0xA5 in held)
        if isinstance(typed, tuple):
            accent = typed[0]
        else:
            out, accent = out + (joined(accent, typed) if accent else typed), ""
    return out


def joined(accent, typed):
    """An accent and the letter after it: "ά"."""
    both = unicodedata.normalize("NFC", typed[:1] + _TWOS.get(accent, "")) if typed else ""
    return both + typed[1:] if len(both) == 1 and both != typed[:1] else accent + typed


class Listener:
    """Tells `heard` about every key, click and movement of the mouse, from a thread of its own, until `stop()`.

    `heard` has to be quick, since Windows waits for it. If it returns True, the key goes no further. `pictures`: with one of the window before each click."""

    def __init__(self, heard, pictures=False):
        self.heard, self.pictures = heard, pictures
        self.api, self.number, self.works = _windows_functions(), 0, False
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._run, name="listener", daemon=True)
        self.thread.start()
        self.ready.wait(5)
        if not self.works:
            self.stop()
            raise CheddarError("Windows didn't let me watch the mouse and the keyboard.")

    def stop(self):
        if self.number:
            self.api.PostThreadMessageW(self.number, 0x0012, 0, 0)
        if threading.current_thread() is not self.thread:
            self.thread.join(3)

    def _run(self):
        api, message = _windows_functions(), Message()
        api.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)      # from now on this thread can be sent messages
        self.number = api.GetCurrentThreadId()
        key, mouse = api.HOOK(self._key), api.HOOK(self._mouse)     # kept in names: Windows calls them for as long as the hooks are there
        me = api.GetModuleHandleW(None)
        hooks = [api.SetWindowsHookExW(13, key, me, 0), api.SetWindowsHookExW(14, mouse, me, 0)]
        self.works = all(hooks)
        self.ready.set()
        try:
            while self.works and api.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                pass
        finally:
            for hook in filter(None, hooks):
                api.UnhookWindowsHookEx(hook)

    def _tell(self, **event):
        try:
            return self.heard(Event(at=time.monotonic(), **event)) is True
        except Exception as error:      # never what was typed
            log.error("watching the mouse and keyboard failed: %s", type(error).__name__)
            return False

    def _key(self, code, what, where):
        if code == 0:
            k = HeardKey.from_address(where)
            before = front() if what in (0x0100, 0x0104) else None
            thread = self.api.GetWindowThreadProcessId(before.handle, None) if before else 0
            if self._tell(kind="key" if what in (0x0100, 0x0104) else "keyup", code=k.code, scan=k.scan, mine=k.extra == pc.MARK, layout=self.api.GetKeyboardLayout(thread) or 0,
                          window=before, front=before, secret=bool(before) and _password_box(self.api, thread)):
                return 1
        return self.api.CallNextHookEx(None, code, what, where)

    def _mouse(self, code, what, where):
        if code == 0 and what in _PRESSES:
            m = HeardMouse.from_address(where)
            kind, how = _PRESSES[what]
            x, y, more = m.at.x, m.at.y, {}
            if kind == "move":
                was = cursor()
                how = abs(x - was[0]) + abs(y - was[1])
            else:
                more = {"window": under(x, y), "front": front()}
            if kind == "wheel":
                how = ctypes.c_int16(m.data >> 16).value / 120
            if kind == "press" and self.pictures and more["window"]:
                more["picture"], more["corner"] = picture(_with(more["window"].box, more["front"], x, y))
            self._tell(kind=kind, x=x, y=y, code=how, mine=m.extra == pc.MARK, **more)
        return self.api.CallNextHookEx(None, code, what, where)


def _with(box, front, x, y):
    """The part of the screen to look at for a click in this window: all of it, and for a small one that popped up also what is around the click."""
    if front and box[2] - box[0] < 500 and box[3] - box[1] < 500:
        box = min(box[0], x - 430), min(box[1], y - 80), max(box[2], x + 430), max(box[3], y + 80)
    return box


def _password_box(api, thread):
    """Is the cursor in an old kind of field for passwords?"""
    focus, kind = Focus(size=ctypes.sizeof(Focus)), ctypes.create_unicode_buffer(256)
    if not api.GetGUIThreadInfo(thread, ctypes.byref(focus)) or not focus.focus:
        return False
    api.GetClassNameW(focus.focus, kind, 256)
    return "edit" in kind.value.lower() and bool(api.GetWindowLongW(focus.focus, -16) & 0x20)


def caps_lock():
    return bool(_windows_functions().GetKeyState(0x14) & 1)


# -- what things are called -------------------------------------------------------------------------------------------------------------------------------


def _number(words):
    """An identity such as {30cbe57d-...} the way Windows wants it."""
    import uuid
    return ctypes.create_string_buffer(uuid.UUID(words).bytes_le, 16)


class Variant(ctypes.Structure):
    """A value for Windows. `kind`: 8 for words, 3 for a number, 11 for yes or no."""
    _fields_ = [("kind", ctypes.c_uint16), ("a", ctypes.c_uint16), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("words", ctypes.c_void_p), ("rest", ctypes.c_void_p)]


class Controls:
    """What programs tell screen readers about a button or a field: its name, and whether it holds a password.

    It is asked on a thread of its own, because a program that hangs doesn't answer. `at` and `focused` give a Control, or None if nothing is known in time."""

    def __init__(self):
        self.asked, self.thread, self.lock = queue.SimpleQueue(), None, threading.Lock()
        self.fields_there = []          # what `fields` found last, as Windows knows it. Only for the thread of its own

    def at(self, x, y, within=0.5):
        return self._ask(lambda it, out: _method(it, 7, Point, ctypes.POINTER(ctypes.c_void_p))(it, Point(x, y), out), within)

    def focused(self, within=0.5):
        return self._ask(lambda it, out: _method(it, 8, ctypes.POINTER(ctypes.c_void_p))(it, out), within)

    def named(self, handle, name, within=1.5):
        """Every Control of a window that has this name, at most 20."""
        return self._ask(lambda it, out: self._all_named(it, handle, name), within, whole=True) or []

    # -- web pages: a browser tells a screen reader what is in them. The first time it may need a second or two for that, and says that there is nothing

    def fields(self, handle, within=4.0):
        """Every Field of the page that a browser window shows, from top to bottom as the page has them. None if I couldn't see a page."""
        return self._ask(lambda it, out: self._all_fields(it, handle), within, whole=True)

    def enter(self, n, within=1.5):
        """Put the cursor into one of the fields that `fields` found, which also scrolls it into view. Did it work?"""
        return bool(self._ask(lambda it, out: n < len(self.fields_there) and _method(self.fields_there[n], 3)(self.fields_there[n]) == 0, within, whole=True))

    def again(self, n, within=1.5):
        """How one of those fields is now, or None if it's gone."""
        return self._ask(lambda it, out: self._field(n), within, whole=True)

    def words(self, handle, within=8.0):
        """All that is written on the page that a browser window shows, also what is out of view. None if I couldn't see a page."""
        return self._ask(lambda it, out: self._page_words(it, handle), within, whole=True)

    @staticmethod
    def _of_kind(it, top, *kinds):
        """All things of some kinds inside another. They have to be released."""
        pointer = ctypes.POINTER(ctypes.c_void_p)
        like, row, count, out, spare = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_int(), [], []
        try:
            for kind in kinds:
                one, both = ctypes.c_void_p(), ctypes.c_void_p()
                if _method(it, 23, ctypes.c_int, Variant, pointer)(it, 30003, Variant(kind=3, words=kind), ctypes.byref(one)) or not one:
                    return out
                spare.append(one)
                if like:
                    if _method(it, 28, ctypes.c_void_p, ctypes.c_void_p, pointer)(it, like, one, ctypes.byref(both)) or not both:
                        return out
                    spare.append(both)
                like = both if like else one
            if _method(top, 6, ctypes.c_int, ctypes.c_void_p, pointer)(top, 4, like, ctypes.byref(row)) or not row or _method(row, 3, ctypes.POINTER(ctypes.c_int))(row, ctypes.byref(count)):
                return out
            for n in range(min(count.value, FIELDS)):
                one = ctypes.c_void_p()
                if _method(row, 4, ctypes.c_int, pointer)(row, n, ctypes.byref(one)) == 0 and one:
                    out.append(one)
            return out
        finally:
            _release(row, *spare)

    def _page(self, it, handle):
        """The largest page inside a window, or None. It has to be released."""
        top, pages = ctypes.c_void_p(), []
        if _method(it, 6, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(it, handle, ctypes.byref(top)) or not top:
            return None
        try:
            for one in self._of_kind(it, top, 50030):
                box = Box()
                _method(one, 43, ctypes.POINTER(Box))(one, ctypes.byref(box))
                pages.append((max(0, box.right - box.left) * max(0, box.bottom - box.top), -len(pages), one))
        finally:
            _release(top)
        pages.sort(key=lambda p: p[:2], reverse=True)
        _release(*(one for _, _, one in pages[1:]))
        return pages[0][2] if pages else None

    def _all_fields(self, it, handle):
        _release(*self.fields_there)
        self.fields_there = []
        page = self._page(it, handle)
        if page is None:
            return None
        try:
            self.fields_there = self._of_kind(it, page, 50004, 50003)
        finally:
            _release(page)
        return [f for f in map(self._field, range(len(self.fields_there))) if f]

    def _field(self, n):
        if n >= len(self.fields_there):
            return None
        api, thing = _windows_functions(), self.fields_there[n]
        about = self._described(api, thing)
        if about is None:
            return None
        hint, key, value, locked = (_property(api, thing, number) for number in (30013, 30011, 30045, 30046))
        return Field(n, about.name, str(hint or "")[:200], str(key or "")[:100], about.kind, about.password, about.box, "" if about.password else str(value or "")[:500],
                     bool(locked) or _property(api, thing, 30010) is False)

    def _page_words(self, it, handle):
        api, pointer = _windows_functions(), ctypes.POINTER(ctypes.c_void_p)
        page, pattern, whole, words = self._page(it, handle), ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        if page is None:
            return None
        try:        # TextPattern, its DocumentRange, and the text of that
            if (_method(page, 16, ctypes.c_int, pointer)(page, 10014, ctypes.byref(pattern)) or not pattern or _method(pattern, 7, pointer)(pattern, ctypes.byref(whole)) or not whole
                    or _method(whole, 12, ctypes.c_int, pointer)(whole, WORDS, ctypes.byref(words)) or not words):
                return None
            return _taken(api, words.value)
        finally:
            _release(whole, pattern, page)

    def _all_named(self, it, handle, name):
        api, pointer = _windows_functions(), ctypes.POINTER(ctypes.c_void_p)
        top, like, row, count, out = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_int(), []
        words = api.SysAllocString(name)
        try:
            if (_method(it, 6, ctypes.c_void_p, pointer)(it, handle, ctypes.byref(top)) or not top
                    or _method(it, 23, ctypes.c_int, Variant, pointer)(it, 30005, Variant(kind=8, words=words), ctypes.byref(like)) or not like
                    or _method(top, 6, ctypes.c_int, ctypes.c_void_p, pointer)(top, 4, like, ctypes.byref(row)) or not row
                    or _method(row, 3, ctypes.POINTER(ctypes.c_int))(row, ctypes.byref(count))):
                return out
            for n in range(min(count.value, 20)):
                out.append(self._about(api, row, lambda it, one, n=n: _method(it, 4, ctypes.c_int, pointer)(it, n, one)))
            return [c for c in out if c]
        finally:
            api.SysFreeString(words)
            for thing in (row, like, top):
                if thing:
                    _method(thing, 2)(thing)

    def _ask(self, which, within, whole=False):
        """`whole`: `which` gives the answer itself, and not one thing to be described."""
        with self.lock:
            if self.thread is None:
                _windows_functions()
                self.thread = threading.Thread(target=self._run, name="controls", daemon=True)
                self.thread.start()
        answer = queue.SimpleQueue()
        self.asked.put((which, answer, time.monotonic() + within, whole))
        try:
            return answer.get(timeout=within)
        except queue.Empty:
            return None

    def _run(self):
        api, it = _windows_functions(), ctypes.c_void_p()
        api.CoInitializeEx(None, 0)
        failed = api.CoCreateInstance(_number("ff48dba4-60ef-4201-aa87-54103eef594e"), None, 1, _number("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee"), ctypes.byref(it))
        while True:
            which, answer, until, whole = self.asked.get()
            found = None
            if not failed and it and time.monotonic() < until:
                try:
                    found = which(it, None) if whole else self._about(api, it, which)
                except OSError as error:        # a program that ended meanwhile
                    log.info("a control didn't answer: %s", type(error).__name__)
            answer.put(found)

    @staticmethod
    def _about(api, it, which):
        thing = ctypes.c_void_p()
        if which(it, ctypes.byref(thing)) or not thing:
            return None
        try:
            return Controls._described(api, thing)
        finally:
            _release(thing)

    @staticmethod
    def _described(api, thing):
        def get(number, into):
            return into if _method(thing, number, ctypes.POINTER(type(into)))(thing, ctypes.byref(into)) == 0 else None
        process, kind, password, box, words = get(20, ctypes.c_int()), get(21, ctypes.c_int()), get(35, ctypes.c_int()), get(43, Box()), get(23, ctypes.c_void_p())
        name = _taken(api, words.value)[:200] if words else ""
        if not process or not kind or password is None:
            return None
        return Control(name, kind.value, bool(password.value), (box.left, box.top, box.right, box.bottom) if box else None, process.value)


def _taken(api, words):
    """The words that Windows made for me. They are mine to throw away."""
    try:
        return ctypes.wstring_at(words)
    finally:
        api.SysFreeString(words)


def _release(*things):
    for thing in things:
        if thing:
            _method(thing, 2)(thing)


def _property(api, thing, number):
    """One of the many things that can be asked about a control: words, a yes or no, or None."""
    value = Variant()
    if _method(thing, 10, ctypes.c_int, ctypes.POINTER(Variant))(thing, number, ctypes.byref(value)):
        return None
    if value.kind == 8:
        return _taken(api, value.words) if value.words else ""
    return bool((value.words or 0) & 0xFFFF) if value.kind == 11 else None


def _method(thing, number, *kinds):
    """One of the functions of an object of Windows, by its place in the table that the object begins with."""
    table = ctypes.cast(thing, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return ctypes.WINFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, *kinds)(table[number])


# -- drawing on the screen -----------------------------------------------------------------------------------------------------------------------------------


class Drawing:
    """A picture on top of everything, from its creation until `close()` or for some seconds. Clicks go through it.

    `image`: blue, green, red and how solid each pixel is. `secret`: leave it out of pictures of the screen."""

    def __init__(self, image, left, top, seconds=None, secret=False):
        self.image, self.left, self.top, self.secret = image, left, top, secret
        self.until = time.monotonic() + seconds if seconds else None
        self.closing, self.ready, self.works = threading.Event(), threading.Event(), False
        self.thread = threading.Thread(target=self._run, name="drawing", daemon=True)
        self.thread.start()
        self.ready.wait(3)

    @property
    def shown(self):
        return self.works and self.thread.is_alive()

    def close(self):
        self.closing.set()
        self.thread.join(2)

    def _run(self):
        handle = None
        try:
            api, message = _windows_functions(), Message()
            height, width = self.image.shape[:2]
            # Layered, clicks go through, always on top, no button in the taskbar, never active. "Static" is a kind of window that Windows has itself.
            handle = api.CreateWindowExW(0x00080000 | 0x20 | 0x08 | 0x80 | 0x08000000, "Static", "", 0x80000000, self.left, self.top, width, height, None, None, None, None)
            if handle and self.secret:
                api.SetWindowDisplayAffinity(handle, 0x11)
            self.works = bool(handle) and self._paint(api, handle, width, height)
            if self.works:
                api.SetWindowPos(handle, ctypes.c_void_p(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040)
            self.ready.set()
            while self.works and not self.closing.wait(0.03) and not (self.until and time.monotonic() > self.until):
                while api.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                    api.TranslateMessage(ctypes.byref(message))
                    api.DispatchMessageW(ctypes.byref(message))
        except Exception:
            log.exception("drawing on the screen failed")
        finally:
            self.ready.set()
            if handle:
                _library().DestroyWindow(handle)

    def _paint(self, api, handle, width, height):
        solid = self.image[:, :, 3:].astype(np.float32) / 255
        pixels = np.ascontiguousarray(np.dstack([(self.image[:, :, :3] * solid).astype(np.uint8), self.image[:, :, 3]]))
        header, bits = (ctypes.c_int32 * 10)(40, width, -height, 1 | 32 << 16, 0, 0, 0, 0, 0, 0), ctypes.c_void_p()
        whole = api.GetDC(None)
        memory = api.CreateCompatibleDC(whole)
        bitmap = api.CreateDIBSection(whole, header, 0, ctypes.byref(bits), None, 0)
        try:
            if not bitmap or not bits:
                return False
            ctypes.memmove(bits, pixels.ctypes.data, pixels.nbytes)
            before = api.SelectObject(memory, bitmap)
            done = api.UpdateLayeredWindow(handle, whole, ctypes.byref(Point(self.left, self.top)), ctypes.byref(Point(width, height)), memory, ctypes.byref(Point(0, 0)), 0, ctypes.byref(Blend(0, 0, 255, 1)), 2)
            api.SelectObject(memory, before)
            return bool(done)
        finally:
            if bitmap:
                api.DeleteObject(bitmap)
            api.DeleteDC(memory)
            api.ReleaseDC(None, whole)


RING = 0, 122, 255          # blue, green, red: an orange that hardly any program uses
RED = 40, 40, 220


def ring(box, whole, scale=1.0):
    """(image, left, top) of a ring around a box on the screen, with an arrow that comes from the side with more room. `whole`: all screens together."""
    line, room, long = round(5 * scale), round(10 * scale), round(90 * scale)
    left, top, right, bottom = box[0] - room, box[1] - room, box[2] + room, box[3] + room
    middle = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
    way = -1 if middle[0] > (whole[0] + whole[2]) / 2 else 1, -1 if middle[1] > (whole[1] + whole[3]) / 2 else 1        # towards the middle of the screens
    tip = (right if way[0] > 0 else left) + way[0] * line, (bottom if way[1] > 0 else top) + way[1] * line
    tail = tip[0] + way[0] * long, tip[1] + way[1] * long
    edge = 3 * line
    x, y = min(left, tail[0]) - edge, min(top, tail[1]) - edge
    size = max(bottom, tail[1]) + edge - y, max(right, tail[0]) + edge - x
    at = lambda p: (int(p[0] - x), int(p[1] - y))
    image = np.zeros((*map(int, size), 4), np.uint8)
    for colour, wide in (((255, 255, 255, 255), line + 2 * max(2, line // 2)), ((*RING, 255), line)):       # white around it, for dark orange programs
        cv2.rectangle(image, at((left, top)), at((right, bottom)), colour, wide, cv2.LINE_AA)
        cv2.arrowedLine(image, at(tail), at(tip), colour, wide, cv2.LINE_AA, tipLength=0.4)
    return image, int(x), int(y)


def sign(words, scale=1.0):
    """The picture of a red sign with a few English words on it."""
    size, thick = 0.62 * scale, max(1, round(1.6 * scale))
    (wide, tall), _ = cv2.getTextSize(words, cv2.FONT_HERSHEY_SIMPLEX, size, thick)
    height, width = round(tall + 24 * scale), round(wide + 60 * scale)
    image = np.zeros((height, width, 4), np.uint8)
    image[:] = (*RED, 235)
    cv2.rectangle(image, (0, 0), (width - 1, height - 1), (255, 255, 255, 255), max(1, round(scale)))
    cv2.circle(image, (round(22 * scale), height // 2), round(7 * scale), (255, 255, 255, 255), -1, cv2.LINE_AA)
    cv2.putText(image, words, (round(40 * scale), (height + tall) // 2), cv2.FONT_HERSHEY_SIMPLEX, size, (255, 255, 255, 255), thick, cv2.LINE_AA)
    return image


def show_sign(words):
    """At the top of the main screen."""
    api = _windows_functions()
    image = sign(words, max(1.0, api.GetSystemMetrics(1) / 1080))
    return Drawing(image, (api.GetSystemMetrics(0) - image.shape[1]) // 2, 0, secret=True)
