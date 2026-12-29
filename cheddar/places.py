"""Which screens there are, where a window is on them, and putting it somewhere. Windows only. Nothing here decides anything: `desks` does.

Everything counts in real pixels over all screens together, without the invisible border that Windows gives a window. Windows only gets asked to move
one, and I look whether it did: a program that hangs mustn't make me hang as well.
"""

import ctypes
import time
from collections import namedtuple
from functools import lru_cache
from types import SimpleNamespace

from . import CheddarError
from .desktop import Box, Point, bring, out_of_reach, windows  # noqa: F401  (desks asks here for everything)
from .desktop import _windows_functions

# box: left, top, right, bottom. work: the same without the taskbar. scale: 1.5 for 150 percent
Screen = namedtuple("Screen", "box work main scale")

NORMAL, MAXIMISED, MINIMISED = "normal", "maximised", "minimised"


class Placement(ctypes.Structure):      # WINDOWPLACEMENT
    _fields_ = [("size", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("show", ctypes.c_uint32), ("small", Point), ("large", Point), ("normal", Box)]


class About(ctypes.Structure):          # MONITORINFO
    _fields_ = [("size", ctypes.c_uint32), ("box", Box), ("work", Box), ("flags", ctypes.c_uint32)]


@lru_cache(1)
def _library():
    P, HANDLE, UINT, BOOL, INT = ctypes.POINTER, ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int
    EACH = ctypes.WINFUNCTYPE(BOOL, HANDLE, HANDLE, P(Box), ctypes.c_ssize_t)
    wanted = {"user32": {"EnumDisplayMonitors": (BOOL, HANDLE, HANDLE, EACH, ctypes.c_ssize_t), "GetMonitorInfoW": (BOOL, HANDLE, P(About)), "IsIconic": (BOOL, HANDLE), "IsZoomed": (BOOL, HANDLE),
                         "GetWindowPlacement": (BOOL, HANDLE, P(Placement)), "ShowWindowAsync": (BOOL, HANDLE, INT), "SetWindowPos": (BOOL, HANDLE, HANDLE, INT, INT, INT, INT, UINT),
                         "GetWindowRect": (BOOL, HANDLE, P(Box))},
              "shcore": {"GetDpiForMonitor": (ctypes.c_int32, HANDLE, INT, P(UINT), P(UINT))},
              "dwmapi": {"DwmGetWindowAttribute": (ctypes.c_int32, HANDLE, ctypes.c_uint32, HANDLE, ctypes.c_uint32)},
              "kernel32": {"OpenProcess": (HANDLE, ctypes.c_uint32, BOOL, ctypes.c_uint32), "CloseHandle": (BOOL, HANDLE),
                           "QueryFullProcessImageNameW": (BOOL, HANDLE, ctypes.c_uint32, ctypes.c_wchar_p, P(ctypes.c_uint32))}}
    out = SimpleNamespace(EACH=EACH)
    for library, functions in wanted.items():
        dll = ctypes.WinDLL(library, use_last_error=True)
        for name, (result, *given) in functions.items():
            function = getattr(dll, name)
            function.restype, function.argtypes = result, given
            setattr(out, name, function)
    return out


def _functions():
    _windows_functions()        # real pixels for this thread, or a sentence if this isn't Windows
    return _library()


def _tuple(box):
    return box.left, box.top, box.right, box.bottom


def screens():
    """Every Screen, the main one first."""
    api, out = _functions(), []

    def each(handle, *_):
        about, wide, tall = About(size=ctypes.sizeof(About)), ctypes.c_uint(96), ctypes.c_uint(96)
        if api.GetMonitorInfoW(handle, ctypes.byref(about)):
            api.GetDpiForMonitor(handle, 0, ctypes.byref(wide), ctypes.byref(tall))
            out.append(Screen(_tuple(about.box), _tuple(about.work), bool(about.flags & 1), (wide.value or 96) / 96))
        return 1
    api.EnumDisplayMonitors(None, None, api.EACH(each), 0)
    if not out:
        raise CheddarError("Windows didn't tell me which screens there are.")
    return sorted(out, key=lambda s: not s.main)


def where(handle):
    """(state, box) of a window, or None if it's gone. For a minimised one the box is where it goes when it comes back."""
    api, box = _functions(), Box()
    if not api.GetWindowRect(handle, ctypes.byref(box)):
        return None
    if api.IsIconic(handle):
        place = Placement(size=ctypes.sizeof(Placement))
        api.GetWindowPlacement(handle, ctypes.byref(place))
        main = screens()[0]     # Windows counts this one from the corner of the main screen's free part
        dx, dy = main.work[0] - main.box[0], main.work[1] - main.box[1]
        left, top, right, bottom = _tuple(place.normal)
        return MINIMISED, (left + dx, top + dy, right + dx, bottom + dy)
    return MAXIMISED if api.IsZoomed(handle) else NORMAL, _seen(api, handle)


def _seen(api, handle):
    """What can be seen of it, without the invisible border."""
    box = Box()
    if api.DwmGetWindowAttribute(handle, 9, ctypes.byref(box), ctypes.sizeof(box)):
        api.GetWindowRect(handle, ctypes.byref(box))
    return _tuple(box)


def path(process):
    """The program file of a process, or ""."""
    api, words, size = _functions(), ctypes.create_unicode_buffer(1024), ctypes.c_uint32(1024)
    handle = api.OpenProcess(0x1000, False, process)
    if not handle:
        return ""
    try:
        return words.value if api.QueryFullProcessImageNameW(handle, 0, words, ctypes.byref(size)) else ""
    finally:
        api.CloseHandle(handle)


def _until(check, seconds=1.0):
    end = time.monotonic() + seconds
    while not check():
        if time.monotonic() > end:
            return False
        time.sleep(0.02)
    return True


def near(a, b, by=3):
    return all(abs(x - y) <= by for x, y in zip(a, b))


def put(handle, state, box):
    """Put a window there. `box` for a maximised one is a place on the screen that it should fill. Returns whether it is there now."""
    api = _functions()
    small, large = lambda: bool(api.IsIconic(handle)), lambda: bool(api.IsZoomed(handle))
    if state == MINIMISED:
        api.ShowWindowAsync(handle, 7)      # without making another one active
        return _until(small)
    for _ in range(2):      # one that was maximised before it was minimised comes back maximised
        if small() or large():
            api.ShowWindowAsync(handle, 9)
            _until(lambda: not small() and not large(), 0.7)
    for _ in range(3):      # on a screen with another scale, programs change their own size once they are there
        frame, seen = Box(), _seen(api, handle)
        if near(seen, box) or not api.GetWindowRect(handle, ctypes.byref(frame)):
            break
        left, top, right, bottom = (wanted + outer - inner for wanted, outer, inner in zip(box, _tuple(frame), seen))
        # Without changing which is on top, without making it active, and without waiting for it.
        api.SetWindowPos(handle, None, left, top, right - left, bottom - top, 0x0004 | 0x0010 | 0x4000)
        _until(lambda: near(_seen(api, handle), box), 0.5)
    if state == MAXIMISED:
        api.ShowWindowAsync(handle, 3)
        return _until(large)
    return near(_seen(api, handle), box)
