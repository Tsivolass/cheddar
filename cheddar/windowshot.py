"""What `myscreen` needs of this computer: one window alone (not what lies over it), a whole screen, and whether there is still anything to see. Windows only."""

import ctypes
import functools
from types import SimpleNamespace

import numpy as np

from . import desktop, keys, monitors, pc

_LOCK = 0           # WTS_SESSIONSTATE_LOCK


@functools.lru_cache(1)
def _library():
    handle, word, number = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int
    wanted = {"user32": {"PrintWindow": (number, handle, handle, word), "IsWindow": (number, handle), "IsIconic": (number, handle), "IsWindowVisible": (number, handle),
                         "GetWindowRect": (number, handle, ctypes.POINTER(desktop.Box)), "GetDC": (handle, handle), "ReleaseDC": (number, handle, handle)},
              "gdi32": {"CreateCompatibleDC": (handle, handle), "CreateCompatibleBitmap": (handle, handle, number, number), "SelectObject": (handle, handle, handle),
                        "GetDIBits": (number, handle, handle, word, word, handle, handle, word), "DeleteObject": (number, handle), "DeleteDC": (number, handle)},
              "dwmapi": {"DwmGetWindowAttribute": (ctypes.c_int32, handle, word, handle, word)},
              "wtsapi32": {"WTSQuerySessionInformationW": (number, handle, word, number, ctypes.POINTER(handle), ctypes.POINTER(word)), "WTSFreeMemory": (None, handle)}}
    out = SimpleNamespace()
    for library, functions in wanted.items():
        dll = ctypes.WinDLL(library, use_last_error=True)
        for name, (result, *given) in functions.items():
            function = getattr(dll, name)
            function.restype, function.argtypes = result, given
            setattr(out, name, function)
    return out


def _api():
    desktop._windows_functions()        # real pixels on every screen, for this thread
    return _library()


def box(handle):
    """(left, top, right, bottom) of what can be seen of the window, without the shadow around it."""
    api, out = _api(), desktop.Box()
    if api.DwmGetWindowAttribute(handle, 9, ctypes.byref(out), ctypes.sizeof(out)) and not api.GetWindowRect(handle, ctypes.byref(out)):
        return None
    return out.left, out.top, out.right, out.bottom


def state(handle):
    """"there", "minimised" or "gone"."""
    api = _api()
    if not api.IsWindow(handle) or not api.IsWindowVisible(handle):
        return "gone"
    return "minimised" if api.IsIconic(handle) else "there"


def grab(handle):
    """The window's own picture, also where something lies over it. None if Windows doesn't give it."""
    api, whole, seen = _api(), desktop.Box(), box(handle)
    if not seen or not api.GetWindowRect(handle, ctypes.byref(whole)):
        return None
    width, height = whole.right - whole.left, whole.bottom - whole.top
    if not (0 < width <= 16000 and 0 < height <= 16000):
        return None
    screen = api.GetDC(None)
    memory = api.CreateCompatibleDC(screen)
    bitmap = api.CreateCompatibleBitmap(screen, width, height)
    before = api.SelectObject(memory, bitmap)
    try:
        done = api.PrintWindow(handle, memory, 2)       # PW_RENDERFULLCONTENT: also what a graphics card drew
        api.SelectObject(memory, before)
        if not done:
            return None
        header = (ctypes.c_int32 * 10)(40, width, -height, 1 | 32 << 16, 0, 0, 0, 0, 0, 0)      # BITMAPINFOHEADER, the first row on top
        out = np.empty((height, width, 4), np.uint8)
        if not api.GetDIBits(memory, bitmap, 0, height, out.ctypes.data_as(ctypes.c_void_p), header, 0):
            return None
        left, top = max(0, seen[0] - whole.left), max(0, seen[1] - whole.top)
        return out[top:seen[3] - whole.top, left:seen[2] - whole.left, :3].copy()
    finally:
        api.DeleteObject(bitmap)
        api.DeleteDC(memory)
        api.ReleaseDC(None, screen)


def screens():
    """[(left, top, right, bottom)], the main one first."""
    boxes = [row[3] for row in monitors.screens()]
    return sorted(boxes, key=lambda b: (b[0], b[1]) != (0, 0))


def grab_screen(place):
    _api()
    return keys.picture(*place)


def locked():
    """Is the computer locked? Then there is nothing to show, and nobody to stop it."""
    api, data, length = _api(), ctypes.c_void_p(), ctypes.c_uint32()
    if not api.WTSQuerySessionInformationW(None, 0xFFFFFFFF, 25, ctypes.byref(data), ctypes.byref(length)):      # WTSSessionInfoEx of this session
        return False
    try:
        return length.value >= 20 and ctypes.c_int32.from_address(data.value + 16).value == _LOCK
    finally:
        api.WTSFreeMemory(data)


class Real:
    """The computer that Cheddar runs on, as `myscreen` sees it."""

    ready = pc.WINDOWS
    front = staticmethod(desktop.front)
    windows = staticmethod(desktop.windows)
    window = staticmethod(desktop.window)
    screens = staticmethod(screens)
    box = staticmethod(box)
    state = staticmethod(state)
    grab = staticmethod(grab)
    grab_screen = staticmethod(grab_screen)
    locked = staticmethod(locked)

    @staticmethod
    def draw(image, left, top, seconds=None):
        return desktop.Drawing(image, left, top, seconds, secret=True)      # left out of what is shown

    @staticmethod
    def sign(words):
        return desktop.show_sign(words)
