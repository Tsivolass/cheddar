"""The keyboard, the windows and the screen of this computer, for typing into other programs and seeing what is open. Windows only.

Nothing here decides anything. `messages` and `dictation` do, and they check which window is in front before every key that matters.
"""

import re
import time

import numpy as np

from . import CheddarError, pc

CODES = {"enter": 0x0D, "escape": 0x1B, "backspace": 0x08, "tab": 0x09, "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "up": 0x26, "down": 0x28, "end": 0x23, "delete": 0x2E,
         "left": 0x25, "right": 0x27, "home": 0x24, "pageup": 0x21, "pagedown": 0x22, "insert": 0x2D, "space": 0x20, "/": 0xBF, ",": 0xBC, ".": 0xBE,
         **{f"f{n}": 0x6F + n for n in range(1, 13)}, **{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"}}
# Keys that can be held to dictate: rarely held alone for anything else.
HOLD = {"right ctrl": 0xA3, "right alt": 0xA5, "caps lock": 0x14, "f8": 0x77, "f9": 0x78, "pause": 0x13, "mouse 4": 0x05, "mouse 5": 0x06}
_WORDS = {"control": "ctrl", "κοντρόλ": "ctrl", "strg": "ctrl", "command": "ctrl", "cmd": "ctrl", "option": "alt", "esc": "escape", "return": "enter", "del": "delete", "page up": "pageup", "page down": "pagedown",
          "slash": "/", "comma": ",", "dot": ".", "period": ".", "space bar": "space", "spacebar": "space", "arrow down": "down", "down arrow": "down", "arrow up": "up", "up arrow": "up",
          "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "kay": "k", "okay": "k", "ef": "f", "eff": "f", "gee": "g", "jay": "j", "pee": "p", "tea": "t"}
MODIFIERS = ("ctrl", "alt", "shift")
# Closing, quitting, or something else that nobody means by "jump to a chat".
REFUSED = {("alt", "f4"), ("ctrl", "w"), ("ctrl", "q"), ("ctrl", "f4"), ("ctrl", "shift", "w"), ("ctrl", "alt", "delete"), ("ctrl", "shift", "escape"), ("alt", "tab"), ("alt", "escape"), ("ctrl", "escape")}
CHUNK = 40              # letters at a time: some programs lose some if they all come at once
_UP, _UNICODE = 0x0002, 0x0004


def _need():
    if not pc.WINDOWS:
        raise CheddarError("I can only type into other programs on Windows.")


def combination(words):
    """("ctrl", "k") for "Ctrl+K", "control K" or "ctrl and k". None if it isn't one key with others held, or not one for this."""
    said = words.lower().replace("plus", "+")
    for long in sorted((w for w in _WORDS if " " in w), key=len, reverse=True):
        said = said.replace(long, _WORDS[long])
    names = [_WORDS.get(n, n) for n in re.split(r"[\s+]+(?:and\s+|then\s+)?|\s*-\s*", said.strip()) if n]
    held, last = [n for n in MODIFIERS if n in names[:-1]], names[-1] if names else ""
    if not names or len(names) != len(held) + 1 or last not in CODES or last in (*MODIFIERS, "win", "enter", "backspace") or not held and not re.fullmatch(r"f\d+|/", last):
        return None
    return None if (*held, last) in REFUSED else (*held, last)


def shown(names):
    """"Ctrl+K"."""
    return "+".join(n.upper() if len(n) == 1 or re.fullmatch(r"f\d+", n) else n.capitalize() for n in names)


def units(words):
    """The 16 bit numbers that Windows wants for some text. An emoji is two of them."""
    raw = words.encode("utf-16-le", "ignore")
    return [int.from_bytes(raw[i:i + 2], "little") for i in range(0, len(raw), 2)]


def _send(events):
    """events: [(key code, letter, flags)]"""
    import ctypes
    from ctypes import wintypes

    class Key(ctypes.Structure):
        _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

    class Mouse(ctypes.Structure):      # the largest of the three kinds of input, which sets the size of all of them
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

    class Either(ctypes.Union):
        _fields_ = [("key", Key), ("mouse", Mouse)]

    class Input(ctypes.Structure):
        _fields_ = [("kind", wintypes.DWORD), ("of", Either)]
    row = (Input * len(events))()
    for one, (code, letter, flags) in zip(row, events):
        one.kind, one.of.key = 1, Key(code, letter, flags, 0, 0)
    if ctypes.windll.user32.SendInput(len(events), row, ctypes.sizeof(Input)) != len(events):
        raise CheddarError("Windows didn't let me type there.")


def press(*names):
    """One key, or several together, such as press("ctrl", "k")."""
    _need()
    codes = [CODES[n] for n in names]
    _send([(c, 0, 0) for c in codes] + [(c, 0, _UP) for c in reversed(codes)])


def write(words):
    """Type some text where the cursor is. A new line is Shift+Enter, because Enter alone sends a message in most chats."""
    _need()
    for n, line in enumerate(re.split(r"\r?\n", words)):
        if n:
            press("shift", "enter")
        line = "".join(c for c in line if c >= " " and c != "\x7f")
        for start in range(0, len(line), CHUNK):
            _send([(0, unit, _UNICODE | flag) for unit in units(line[start:start + CHUNK]) for flag in (0, _UP)])
            time.sleep(0.015)


def erase(count):
    for _ in range(0, count, CHUNK):
        some = min(count, CHUNK)
        _need()
        _send([(CODES["backspace"], 0, flag) for _ in range(some) for flag in (0, _UP)])
        count -= some
        time.sleep(0.015)


def down(code):
    """Is this key held down just now?"""
    import ctypes
    return bool(ctypes.windll.user32.GetAsyncKeyState(code) & 0x8000)


def anything_else_down(but):
    """Is another key than this one held? Then it is a shortcut."""
    same = {but, *{0xA3: (0x11,), 0xA5: (0x12, 0x11, 0xA2)}.get(but, ())}
    return any(down(code) for code in range(0x08, 0xDF) if code not in same)


def let_go(within=2.0):
    """Wait until Ctrl, Alt, Shift and the Windows key are up, or what is typed becomes shortcuts."""
    until = time.monotonic() + within
    while time.monotonic() < until and any(down(c) for c in (0x10, 0x11, 0x12, 0x5B, 0x5C)):
        time.sleep(0.02)


# -- windows ---------------------------------------------------------------------------------------------------------


def front():
    """(handle, title, program) of the window in front, or (0, "", "")."""
    if not pc.WINDOWS:
        return 0, "", ""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = wintypes.HWND
    handle = user32.GetForegroundWindow() or 0
    words = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(wintypes.HWND(handle), words, 512)
    return handle, words.value, re.split(r"[\\/]", (pc.in_front() or ("",))[0])[-1].rpartition(".")[0]


def focus(handle, within=2.0):
    """Bring a window to the front, and make sure that it is there."""
    _need()
    import ctypes
    user32 = ctypes.windll.user32
    until = time.monotonic() + within
    if front()[0] == handle:
        return
    if user32.IsIconic(ctypes.c_void_p(handle)):
        user32.ShowWindow(ctypes.c_void_p(handle), 9)
    while time.monotonic() < until:
        pc._press(CODES["alt"])     # Windows only lets a program come forward right after a key was pressed
        user32.SetForegroundWindow(ctypes.c_void_p(handle))
        time.sleep(0.15)
        if front()[0] == handle:
            return
    raise CheddarError("I couldn't bring that window to the front.")


def grab(handle=None):
    """What a window that is in front looks like, or None. (rows, columns, blue green red)"""
    if not pc.WINDOWS:
        return None
    import ctypes
    from ctypes import wintypes
    user32, gdi = ctypes.windll.user32, ctypes.windll.gdi32
    for function in (user32.GetDC, user32.GetForegroundWindow, gdi.CreateCompatibleDC, gdi.CreateCompatibleBitmap, gdi.SelectObject):
        function.restype = ctypes.c_void_p
    try:    # real pixels, also on a screen that is set to 150 percent
        user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    except AttributeError:
        pass
    handle, box = handle or user32.GetForegroundWindow(), wintypes.RECT()
    # Without the invisible border that Windows counts as part of it.
    if not handle or ctypes.windll.dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(handle), 9, ctypes.byref(box), ctypes.sizeof(box)):
        return None
    left, top = max(box.left, user32.GetSystemMetrics(76)), max(box.top, user32.GetSystemMetrics(77))
    right = min(box.right, user32.GetSystemMetrics(76) + user32.GetSystemMetrics(78))
    bottom = min(box.bottom, user32.GetSystemMetrics(77) + user32.GetSystemMetrics(79))
    width, height = right - left, bottom - top
    if width < 60 or height < 60:
        return None
    screen = user32.GetDC(None)
    memory = gdi.CreateCompatibleDC(ctypes.c_void_p(screen))
    picture = gdi.CreateCompatibleBitmap(ctypes.c_void_p(screen), width, height)
    before = gdi.SelectObject(ctypes.c_void_p(memory), ctypes.c_void_p(picture))
    try:
        if not gdi.BitBlt(ctypes.c_void_p(memory), 0, 0, width, height, ctypes.c_void_p(screen), left, top, 0x00CC0020):
            return None
        gdi.SelectObject(ctypes.c_void_p(memory), ctypes.c_void_p(before))
        header = (ctypes.c_int32 * 10)(40, width, -height, 1 | 32 << 16, 0, 0, 0, 0, 0, 0)      # BITMAPINFOHEADER, the first row on top
        out = np.empty((height, width, 4), np.uint8)
        lines = gdi.GetDIBits(ctypes.c_void_p(memory), ctypes.c_void_p(picture), 0, height, out.ctypes.data_as(ctypes.c_void_p), header, 0)
        return out[:, :, :3].copy() if lines else None
    finally:
        gdi.DeleteObject(ctypes.c_void_p(picture))
        gdi.DeleteDC(ctypes.c_void_p(memory))
        user32.ReleaseDC(None, ctypes.c_void_p(screen))
