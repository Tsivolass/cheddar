"""What was copied on this computer. Windows only. `kept` puts back whatever was there before, also pictures and files."""

import contextlib
import time

from . import CheddarError, pc

TEXT = 13               # CF_UNICODETEXT
_HANDLES = {2, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E}     # these aren't a piece of memory. Windows makes them anew from the others
MOST = 64 << 20         # bytes of it that are worth keeping


@contextlib.contextmanager
def _open():
    if not pc.WINDOWS:
        raise CheddarError("I can only do that on Windows.")
    import ctypes
    from ctypes import wintypes
    user32, kernel32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    word, handle = wintypes.LPCWSTR, ctypes.c_void_p
    for function, gives, takes in (
            (user32.CreateWindowExW, wintypes.HWND, [wintypes.DWORD, word, word, wintypes.DWORD, *[ctypes.c_int] * 4, wintypes.HWND, handle, handle, handle]),
            (user32.DestroyWindow, wintypes.BOOL, [wintypes.HWND]),
            (user32.OpenClipboard, wintypes.BOOL, [wintypes.HWND]), (user32.EnumClipboardFormats, wintypes.UINT, [wintypes.UINT]),
            (user32.GetClipboardData, ctypes.c_void_p, [wintypes.UINT]), (user32.SetClipboardData, ctypes.c_void_p, [wintypes.UINT, ctypes.c_void_p]),
            (kernel32.GlobalLock, ctypes.c_void_p, [ctypes.c_void_p]), (kernel32.GlobalUnlock, wintypes.BOOL, [ctypes.c_void_p]),
            (kernel32.GlobalSize, ctypes.c_size_t, [ctypes.c_void_p]), (kernel32.GlobalAlloc, ctypes.c_void_p, [wintypes.UINT, ctypes.c_size_t]),
            (kernel32.GlobalFree, ctypes.c_void_p, [ctypes.c_void_p])):
        function.restype, function.argtypes = gives, takes
    window = user32.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, None, None, None, None)     # who empties it has to be a window
    try:
        for _ in range(20):     # another program may be using it for a moment
            if user32.OpenClipboard(window):
                break
            time.sleep(0.05)
        else:
            raise CheddarError("Another program is using the clipboard. Try again.")
        try:
            yield ctypes, user32, kernel32
        finally:
            user32.CloseClipboard()
    finally:
        user32.DestroyWindow(window)


def _bytes(ctypes, user32, kernel32, kind):
    handle = user32.GetClipboardData(kind)
    at = handle and kernel32.GlobalLock(handle)
    if not at:
        return None
    try:
        return ctypes.string_at(at, min(kernel32.GlobalSize(handle), MOST))
    finally:
        kernel32.GlobalUnlock(handle)


def everything():
    """{kind: bytes} of all that is on it."""
    out, size, kind = {}, 0, 0
    with _open() as api:
        while kind := api[1].EnumClipboardFormats(kind):
            if kind not in _HANDLES and not 0x200 <= kind <= 0x3FF:
                data = _bytes(*api, kind)
                if data and (size := size + len(data)) <= MOST:
                    out[kind] = data
    return out


def put(kinds):
    """Replace what is on it."""
    with _open() as (ctypes, user32, kernel32):
        user32.EmptyClipboard()
        for kind, data in kinds.items():
            handle = kernel32.GlobalAlloc(0x0002, len(data))        # GMEM_MOVEABLE
            at = handle and kernel32.GlobalLock(handle)
            if at:
                ctypes.memmove(at, data, len(data))
                kernel32.GlobalUnlock(handle)
                if not user32.SetClipboardData(kind, handle):       # otherwise it belongs to Windows now
                    kernel32.GlobalFree(handle)


def words():
    """The text on it, or ""."""
    with _open() as api:
        data = _bytes(*api, TEXT) or b""
    return data.decode("utf-16-le", "ignore").split("\0")[0]


def clear():
    put({})


@contextlib.contextmanager
def kept():
    """Whatever is copied in the meantime, afterwards everything is as before."""
    before = everything()
    try:
        yield
    finally:
        put(before)
