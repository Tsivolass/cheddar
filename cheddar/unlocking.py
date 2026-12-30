"""Opens the lock screen of this computer: from the page, the phone, or another computer of the same owner.

Cheddar can't do it by itself, and that is good. A small Windows service does (windows/Unlock.cs), once its owner has typed the password into that
service's own window. Cheddar never sees the password. It asks over a pipe that only this user of the computer can open, and hears how it went.
"""

import ctypes
import os
import threading
import time
from importlib import resources

from . import CheddarError
from .commands import ROUTES
from .computer import WINDOWS
from .nearby import _computer
from .tools import sentences

EARLY, early = sentences()
PIPE = r"\\.\pipe\cheddar-unlock"
BY_VOICE = "unlock by voice"
NOT_SET = "I can't unlock this computer yet. Set it up once on my Tools page, under This computer."
ANSWERS = {"ok": "Unlocked.", "open": "It isn't locked.", "elsewhere": "Somebody else is signed in on this computer, or you are signed out. Then I can't unlock it.",
           "keys": "Windows wants Ctrl, Alt and Delete first. I can't press those.",
           "refused": "Windows didn't take the password. Type it in anew on my Tools page.", "again": "Windows didn't take the password twice, so I stopped trying. Type it in anew on my Tools page."}


class Unlock:
    """`ask(word)`: says one word to the service and returns its answer, or None if it isn't there. `run(words)`: starts the program as an administrator."""

    def __init__(self, a, ask=None, run=None):
        self.a, self.ask, self.run = a, ask or _ask, run or _run
        self.busy = threading.Lock()
        if a.friends:
            a.friends.link.parts["unlock"] = self._for_my_other_computer

    def state(self):
        """none (not set up), open, locked, elsewhere, or again (it wants the password anew)."""
        return self.ask("state") or "none"

    def open(self):
        """Returns what to say."""
        if not self.busy.acquire(blocking=False):
            raise CheddarError("I'm at it already.")
        try:
            said = self.ask("unlock")
        finally:
            self.busy.release()
        if said is None:
            raise CheddarError(NOT_SET)
        if said not in ("ok", "open"):
            raise CheddarError(ANSWERS.get(said, "That didn't work."))
        return ANSWERS[said]

    def there(self, friend):
        """The same on another computer of mine."""
        if not friend["own"]:
            raise CheddarError("I only unlock your own computers.")
        status, answer = self.a.friends.link.near(friend["id"], {"do": "unlock"}, 45)
        words = answer.get("text")
        if status in ("answered", "failed") and words in (NOT_SET, *ANSWERS.values()):
            if status == "failed":
                raise CheddarError(words.replace("this computer", friend["called"]).replace("my Tools page", "its Tools page"))
            return words
        raise CheddarError(f"{friend['called']} doesn't let me do that. Allow turning it off and locking it there, on the Settings page under Friends.")

    def _for_my_other_computer(self, friend, what):
        if not friend["own"] or not friend["share"].get("power"):
            return "not_shared", {}
        try:
            return "answered", {"text": self.open()}
        except CheddarError as error:
            return "failed", {"text": str(error)}

    def setup(self, away=False):
        """Opens the window for the password, or takes everything away again."""
        if not WINDOWS:
            raise CheddarError("That only works on Windows.")
        self.run(["remove"] if away else ["setup", _who()])


def _ask(word):
    if not WINDOWS:
        return None
    missing = 0
    while missing < 6:
        try:
            with open(PIPE, "r+b", buffering=0) as pipe:
                pipe.write(word.encode())
                return pipe.read(64).decode("ascii", "replace").strip()
        except FileNotFoundError:
            missing += 1
            time.sleep(0.05)        # between two questions it is away for a moment
        except OSError:             # somebody else is asking just now
            missing += 0.2
            time.sleep(0.3)
    return None


def _who():
    """Who is signed in here, as Windows writes it: S-1-5-21-..."""
    from ctypes import wintypes
    advapi, kernel = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    kernel.LocalFree.argtypes, kernel.CloseHandle.argtypes = [ctypes.c_void_p], [wintypes.HANDLE]
    token, size, words = wintypes.HANDLE(), wintypes.DWORD(), wintypes.LPWSTR()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        found = ctypes.create_string_buffer(256)
        if not advapi.GetTokenInformation(token, 1, found, 256, ctypes.byref(size)) or not advapi.ConvertSidToStringSidW(
                ctypes.c_void_p.from_buffer(found).value, ctypes.byref(words)):
            raise ctypes.WinError(ctypes.get_last_error())
        said = words.value
        kernel.LocalFree(ctypes.cast(words, ctypes.c_void_p))
        return said
    finally:
        kernel.CloseHandle(token)


def _run(words):
    """Windows asks first whether this program may change the computer."""
    program = resources.files("cheddar").joinpath("CheddarUnlock.exe")
    if not os.path.isfile(str(program)):
        raise CheddarError("That comes with the installer, Cheddar-Setup.exe. This Cheddar was started from its source code.")
    if ctypes.windll.shell32.ShellExecuteW(None, "runas", str(program), " ".join(words), None, 1) <= 32:
        raise CheddarError("Windows didn't start it. Say yes when it asks whether Cheddar unlock may change this computer.")


def add(a, kit):
    a.tools.unlock = Unlock(a)
    return []


def unlock(self, place=None, seen=False):
    """Of this computer, or of another one of mine. Whoever calls this has made sure that they may."""
    part = self.tools.unlock
    if part is None:
        raise CheddarError("I can't do that in this mode.")
    if self.tools.whereabouts and not seen:     # `seen`: I saw the owner's face for it, so they are here
        self.tools.whereabouts.need_near()
    return part.there(place) if place else part.open()


_IT = r"(?:it|(?:the |my |this )?(?:screen|computer|pc|lock screen))"


@early(rf"(?:unlock|un lock) {_IT}(?: (?:for me|now))?", r"open (?:the |my )?lock screen", rf"(?:log|sign) me in(?: ?(?:to|on) {_IT})?", r"(?:unlock|un lock) (?P<where>.+)")
def _unlock(self, voice, where=None):
    there = _computer(self, where) if where else None
    if where and not there and (not self.hands or where.removeprefix("the ") != self.hands.here):
        return None
    if voice is not None and not voice.pressed:
        if not self.store.get_state(BY_VOICE, False):
            return "I don't unlock by voice. Press Unlock on my Control page, or allow it on the Tools page."
        self._need_owner(voice, "unlock computers")
    return unlock(self, there, voice is not None and not voice.pressed)


ROUTES[:0] = EARLY
