"""Which game or Unity window is in front, and where on which screen it is, in the way that the recording needs it. Windows only."""

import ctypes
import functools
import re
import time
from ctypes import wintypes
from dataclasses import dataclass, replace
from pathlib import Path

from . import desk, desktop, pc

LEAST = 320, 200            # pixels: anything smaller is a little window of something that is starting
AGAIN = 10                  # seconds until I ask Windows again about a screen on which nothing moved: that costs a few milliseconds
_last = [(None, 0.0, None)]     # what place_of was asked last, when, and the answer


@dataclass(frozen=True)
class Place:
    """A part of one screen. Real pixels."""
    adapter: int = 0        # the number of the graphics card that the screen hangs on
    output: int = 0         # the number of the screen on that card
    left: int = 0           # from the corner of that screen
    top: int = 0
    size: tuple = (1920, 1080)
    corner: tuple = (0, 0)  # the same place, counted over all screens
    whole: bool = True      # is it all of that screen?
    turned: bool = False    # does the screen stand on its side?
    bright: bool = False    # is it set to HDR?
    fast: bool = True       # 60 pictures a second, or 30


@dataclass(frozen=True)
class Sight:
    """What is in front: a game, Unity, or a program that was built with Unity."""
    name: str               # what to call it: "Cheese Game"
    path: str
    title: str = ""
    editor: bool = False    # Unity itself
    built: bool = False     # made with Unity
    window: int = 0
    process: int = 0
    place: Place = Place()


def built_with_unity(path):
    """The folder with the data of a program that was made with Unity, or None."""
    path = Path(path)
    data = path.with_name(path.stem + "_Data")
    return data if path.suffix and any((data / name).is_file() for name in ("app.info", "globalgamemanagers", "data.unity3d")) else None


def maker(data):
    """(company, name) as they stand in a build made with Unity, or None. Its log is in a folder that is called like this."""
    try:
        lines = (data / "app.info").read_text("utf-8-sig", "replace").splitlines()
    except OSError:
        return None
    return (lines[0].strip(), lines[1].strip()) if len(lines) > 1 and lines[0].strip() and lines[1].strip() else None


def called(path, title):
    """The name of a game: of its folder on Steam and the like, of its window, or of its file."""
    data = built_with_unity(path)
    made = data and maker(data)
    if made:
        return made[1][:60]
    folder = re.search(r"[\\/](?:steamapps[\\/]common|epic games|xboxgames|gog games|games)[\\/]([^\\/]+)[\\/]", path, re.I)
    if folder:
        return folder[1][:60]
    title = re.sub(r"[™®©]|\s+", " ", title).strip()
    return title if 0 < len(title) <= 40 else desk.shown(path)


def what_is(path, title, whole_screen):
    """A Sight without its place, or None for everything that isn't a game or Unity."""
    program = re.split(r"[\\/]", path)[-1].lower()
    if not program:
        return None
    if program == "unity.exe":
        return Sight(desk.project_of(path, title), path, title, editor=True)
    kind = desk.kind_of(path, title, whole_screen)
    built = kind in ("game", "other") and built_with_unity(path) is not None
    return Sight(called(path, title), path, title, built=built) if kind == "game" or built else None


def seen():
    """The Sight in front of the user, or None."""
    if not pc.WINDOWS:
        return None
    found, window = pc.in_front(), desktop.front()
    if not found or not window or not found[0] or re.split(r"[\\/]", found[0])[-1].rpartition(".")[0] != window.program:
        return None
    sight = what_is(found[0], window.title, found[1])
    return sight and replace(sight, window=window.handle, process=window.process, place=place_of(window.box, window.handle, not sight.editor))


def inside(box, screen):
    """(left, top, width, height) of a window on a screen, counted from the corner of the screen, in even numbers. None if hardly anything of it is there."""
    left, top, right, bottom = max(box[0], screen[0]), max(box[1], screen[1]), min(box[2], screen[2]), min(box[3], screen[3])
    left, top = left + (left - screen[0]) % 2, top + (top - screen[1]) % 2
    width, height = (right - left) // 2 * 2, (bottom - top) // 2 * 2
    return (left - screen[0], top - screen[1], width, height) if width >= LEAST[0] and height >= LEAST[1] else None


def place_of(box, window, fast=True):
    """The Place of a window, or None while it isn't on a screen."""
    api, monitor = desktop._windows_functions(), _monitor()(window, 2)
    asked = box, window, monitor, fast
    before, at, place = _last[0]
    if asked != before or time.monotonic() - at > AGAIN:
        place = _place(api, box, window, monitor, fast)
        _last[0] = asked, time.monotonic(), place
    return place


def _place(api, box, window, monitor, fast):
    for adapter, output, handle, screen, turned, bright in screens():
        if handle == monitor:
            part = inside(box, screen)
            if not part or api.GetWindowLongW(window, -16) & 0x20000000:       # put away
                return None
            left, top, width, height = part
            whole = (width, height) == (screen[2] - screen[0], screen[3] - screen[1])
            return Place(adapter, output, left, top, (width, height), (screen[0] + left, screen[1] + top), whole, turned, bright, fast)
    return None


@functools.lru_cache(None)
def _monitor():
    function = ctypes.WinDLL("user32").MonitorFromWindow
    function.restype, function.argtypes = ctypes.c_void_p, [ctypes.c_void_p, wintypes.DWORD]
    return function


class About(ctypes.Structure):          # DXGI_OUTPUT_DESC1, which begins like DXGI_OUTPUT_DESC
    _fields_ = [("name", ctypes.c_wchar * 32), ("box", wintypes.RECT), ("used", wintypes.BOOL), ("turned", ctypes.c_uint), ("monitor", ctypes.c_void_p),
                ("bits", ctypes.c_uint), ("colours", ctypes.c_uint), ("light", ctypes.c_float * 11)]


def screens():
    """[(card, screen on that card, handle, (left, top, right, bottom), stands on its side, HDR)], numbered as ffmpeg numbers them."""
    desktop._windows_functions()        # real pixels
    create = ctypes.WinDLL("dxgi").CreateDXGIFactory1
    create.restype, create.argtypes = ctypes.c_int32, [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    factory, out, pointer = ctypes.c_void_p(), [], ctypes.POINTER(ctypes.c_void_p)
    if create(desktop._number("770aae78-f26f-4dba-a829-253c83d1b387"), ctypes.byref(factory)) or not factory:
        return out
    try:
        for a in range(16):
            card = ctypes.c_void_p()
            if desktop._method(factory, 7, ctypes.c_uint, pointer)(factory, a, ctypes.byref(card)) or not card:        # EnumAdapters
                break
            try:
                for o in range(16):
                    screen = ctypes.c_void_p()
                    if desktop._method(card, 7, ctypes.c_uint, pointer)(card, o, ctypes.byref(screen)) or not screen:      # EnumOutputs
                        break
                    try:
                        found = _about(screen)
                    finally:
                        desktop._method(screen, 2)(screen)
                    if found and found.used:
                        out.append((a, o, found.monitor, (found.box.left, found.box.top, found.box.right, found.box.bottom), found.turned > 1, found.colours == 12))
            finally:
                desktop._method(card, 2)(card)
    finally:
        desktop._method(factory, 2)(factory)
    return out


def _about(screen):
    about, newer = About(), ctypes.c_void_p()
    ask = desktop._method(screen, 0, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
    if ask(screen, desktop._number("068346e8-aaec-4b84-add7-137f513f77a1"), ctypes.byref(newer)) == 0 and newer:       # IDXGIOutput6 also knows about HDR
        try:
            if desktop._method(newer, 27, ctypes.POINTER(About))(newer, ctypes.byref(about)) == 0:
                return about
        finally:
            desktop._method(newer, 2)(newer)
    return about if desktop._method(screen, 7, ctypes.POINTER(About))(screen, ctypes.byref(about)) == 0 else None


@functools.lru_cache(None)
def _kernel():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype, kernel32.OpenProcess.argtypes = ctypes.c_void_p, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes, kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p], [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
    return kernel32


def running(process):
    """Is this program still there? True if that can't be told."""
    if not pc.WINDOWS or not process:
        return True
    kernel32 = _kernel()
    handle, code = kernel32.OpenProcess(0x1000, False, process), wintypes.DWORD()
    if not handle:
        return ctypes.get_last_error() == 5     # it is there, but I may not ask
    try:
        return not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259
    finally:
        kernel32.CloseHandle(handle)
