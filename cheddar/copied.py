"""Remembers what was copied on this computer, for three days: "paste the link I copied this morning".

It starts switched off and works on Windows. Only words, links and the names of files are kept, in a file of their own that no backup
has. Passwords and the like are left out: whatever says that it is a secret, whatever comes from a password manager or a private
window, and whatever looks like one. Nothing of it is ever sent anywhere, not to Claude either.
"""

import logging
import math
import re
import sqlite3
import threading
import time
from collections import Counter

from . import CheddarError, clipboard, keys, pc, reading, recoverywords, screens
from .messages import SHELLS

log = logging.getLogger("cheddar")

DAYS = 3
MOST = 300
LETTERS = 50_000        # something longer isn't kept: half of it would be wrong to paste
STATE = "copy history"

LINK = re.compile(r"(?:https?://|www\.)\S+|(?:[a-z0-9-]+\.)+(?:com|gr|org|net|io|eu|dev|app|ai|tv|me|gg|edu|gov|info)(?:/\S*)?", re.I)
MAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
NUMBER = re.compile(r"\+?[\d ()./-]{6,20}")
ADDRESS = re.compile(r"(?=.{6,200}$)(?=.*[^\W\d_]{4})(?=.*\b\d{1,4}\b)(?=.*(?:,|\b\d{3} ?\d{2}\b|\b(?:street|road|avenue|str|st|ave|οδ[οό]ς|οδο[υύ]|λεωφ\w*|πλατε[ιί]α)\b))", re.I | re.S)

# -- what is not to be kept ------------------------------------------------------------------------------------------

_KEYS = re.compile(r"-----BEGIN |\b(?:sk|pk|rk|xox[abprs]|gh[pousr]|glpat|hf|npm|pypi|shpat|whsec|dop_v1|AGE-SECRET-KEY)[-_](?=[\w-]*\d)[\w-]{12,}|\bgithub_pat_\w{20,}|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\bAIza[\w-]{30,}|"
                   r"\beyJ[\w-]{10,}\.[\w-]{10,}|\bBearer [\w.~+/-]{16,}|\bssh-(?:rsa|ed25519) |\botpauth://|[?&](?:token|key|sig|signature|password|access_token|auth|secret|code)=[\w%.~+/-]{8,}|://[^/\s:@]+:[^/\s@]+@", re.I)
_NAMED = re.compile(r"\b(?:pass ?word|passwd|pwd|pass ?code|passphrase|pin(?: code)?|puk|cvv|cvc|otp|secret|api[ _-]?key|token|private[ _-]?key|recovery (?:code|key|phrase)s?|seed phrase|"
                    r"κωδικ[οό][ςσ]|κωδικο[ιί]|συνθηματικ[οό]|κλειδ[ιί])\b[^\n]{0,20}?(?:[:=]|\bis\b|\bείναι\b)\s*\S", re.I)
_CODE = re.compile(r"(?:[a-z]{1,2}-)?\d{4,8}|\d{3}[ -]\d{3}", re.I)       # what a text message or an app gives to sign in with
_EVERYDAY = set("the and for you are was that this with have not but from they will can your".split())


def _card(words):
    """Is there a number in it that adds up as those of cards do?"""
    for found in re.finditer(r"(?<![\w-])\d(?:[ -]?\d){12,18}(?![\w-])", words):
        digits = [int(c) for c in found[0] if c.isdigit()]
        if sum(d if n % 2 == 0 else sum(divmod(2 * d, 10)) for n, d in enumerate(reversed(digits))) % 10 == 0:
            return True
    return False


def _random(word):
    """Does this look like a password or a key, and not like something that a person reads?"""
    if not 8 <= len(word) <= 400 or LINK.match(word) or MAIL.fullmatch(word) or re.search(r"^(?:[a-z]:)?[\\/]|^~/", word, re.I) or NUMBER.fullmatch(word):
        return False
    if len(word) >= 24 and re.fullmatch(r"[0-9a-f-]+|[\w+/=-]+", word, re.I) and re.search(r"\d", word) and re.search(r"[a-z]", word, re.I):
        return True
    if re.fullmatch(r"[^\W\d_]+(?:[_'’.-]?[^\W\d_]+)*[.,;:!?)]?|\w+\([^)]*\);?|[\w-]+\.\w{1,5}", word):       # a word, a call in a program, or the name of a file
        return False
    sorts = sum(bool(re.search(p, word)) for p in (r"[a-zα-ωά-ώ]", r"[A-ZΑ-Ω]", r"\d", r"[^\w\s]"))
    if sorts < 3 and not re.search(r"\d.*[a-z].*\d|[a-z]\d.*[^\w\s]|[^\w\s].*[a-z]\d", word, re.I):
        return False
    counts = Counter(word)
    return -sum(n / len(word) * math.log2(n / len(word)) for n in counts.values()) > 2.5


def gives_away(words):
    """Is a key or a password written out in it?"""
    return bool(_KEYS.search(words) or _NAMED.search(words))


def secret(words):
    """Is this a password, a key, the number of a card or something else that must not lie around?"""
    words = words.strip()
    if gives_away(words) or _CODE.fullmatch(words) or _card(words):
        return True
    if len(words.split()) == 1 and _random(words):
        return True
    lines = [w for w in words.splitlines() if w.strip()]
    if 2 <= len(lines) <= 12 and any(len(line.split()) == 1 and _random(line.strip()) for line in lines):       # a name and a password
        return True
    said = words.split()
    if len(said) in (12, 15, 18, 21, 24) and all(re.fullmatch(r"[a-z]{3,8}", w) for w in said) and not _EVERYDAY & set(said):
        return True         # the words that bring back a wallet: another list than mine, but they look like this
    known = set(recoverywords.WORDS)
    said = re.findall(r"[a-z]+", words.lower())
    return len(said) >= 12 and sum(w in known for w in said) >= 0.9 * len(said)


def kind_of(words):
    words = words.strip()
    return "link" if LINK.fullmatch(words) else "mail" if MAIL.fullmatch(words) else "number" if NUMBER.fullmatch(words) else "address" if ADDRESS.match(words) else "text"


def shown(row, most=80):
    """How to say what was copied: "the link to skroutz.gr"."""
    words = re.sub(r"\s+", " ", row["words"]).strip()
    if row["kind"] == "link":
        return f"the link to {re.sub(r'^(?:https?://)?(?:www[.])?', '', words, flags=re.I).split('/')[0]}"
    if row["kind"] == "files":
        return f"the file {words[:most]}" if "\n" not in row["words"].strip() else f"{len(row['words'].splitlines())} files"
    return words if len(words) <= most else words[:most].rsplit(" ", 1)[0] + "..."


class Copied:
    def __init__(self, store, board=clipboard, keyboard=keys, front=keys.front, clock=time.time, sleep=time.sleep):
        self.store, self.board, self.keyboard, self.front, self.clock, self.sleep = store, board, keyboard, front, clock, sleep
        self.file = store.folder / "copied.db"
        self.lock = threading.Lock()
        self.private = screens.Screens(store).private
        self.last = 0                                       # the one that was talked about, for "before that"
        self.thread, self.number, self.stopping = None, 0, threading.Event()

    @property
    def on(self):
        return self.store.get_state(STATE, False)

    def switch(self, on):
        if on and not pc.WINDOWS:
            raise CheddarError("I can only do that on Windows.")
        self.store.set_state(STATE, bool(on))
        if on:
            self.start()
        else:
            self.stop()
            self.remove()

    # -- what is kept -----------------------------------------------------------------------------------------------

    def _do(self, sql, *given):
        with self.lock:
            fresh = not self.file.exists()
            if fresh and not sql.startswith("INSERT"):
                return []
            db = sqlite3.connect(self.file, timeout=10)
            db.row_factory = sqlite3.Row
            try:
                db.execute("PRAGMA secure_delete = ON")     # so that nothing of it is left in the file
                if fresh:
                    db.execute("CREATE TABLE copied (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, kind TEXT, words TEXT, program TEXT)")
                with db:
                    return db.execute(sql, given).fetchall()
            finally:
                db.close()

    def keep(self, words, files=(), program="", title=""):
        """Something was copied. True if it was kept."""
        if not self.on or self.store.ghost or self.private(program, title):
            return False
        kind, words = ("files", "\n".join(re.split(r"[\\/]", f)[-1] for f in files)) if files else (kind_of(words), words)
        if not words.strip() or len(words) > LETTERS or kind != "files" and secret(words):
            return False
        self._do("DELETE FROM copied WHERE words = ?", words)
        self._do("INSERT INTO copied (at, kind, words, program) VALUES (?, ?, ?, ?)", self.clock(), kind, words, program[:60])
        self.tidy()
        return True

    def tidy(self):
        self._do("DELETE FROM copied WHERE at < ? OR id NOT IN (SELECT id FROM copied ORDER BY id DESC LIMIT ?)", self.clock() - DAYS * 86400, MOST)

    def rows(self, about="", kind="", since=0.0, until=None):
        """The newest first."""
        found = self._do("SELECT * FROM copied WHERE at >= ? AND at <= ? ORDER BY id DESC", max(since, self.clock() - DAYS * 86400), until or self.clock() + 60)
        if kind:
            found = [r for r in found if r["kind"] == kind or kind == "address" and r["kind"] == "mail"] or [r for r in found if kind == "address" and r["kind"] == "link"]
        wanted = [w[:max(4, len(w) - 2)] for w in screens.search_words(about)]
        if not about:
            return found
        fits = lambda r: sum(bool(re.search(rf"\b{re.escape(w)}", reading.plain(f"{r['words']} {r['program']}"))) for w in wanted)
        best = max(map(fits, found), default=0)
        return [r for r in found if best and fits(r) == best]

    def get(self, number):
        return next(iter(self._do("SELECT * FROM copied WHERE id = ?", number)), None)

    def before(self, number):
        return next(iter(self._do("SELECT * FROM copied WHERE id < ? ORDER BY id DESC LIMIT 1", number)), None)

    def remove(self, number=None):
        if number is not None:
            self._do("DELETE FROM copied WHERE id = ?", number)
            return
        self.last = 0
        with self.lock:
            for file in (self.file, self.file.with_name(self.file.name + "-journal")):
                file.unlink(missing_ok=True)

    # -- using it again ---------------------------------------------------------------------------------------------

    def _put(self, row):
        self.board.put({clipboard.TEXT: row["words"].replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le") + b"\0\0"})

    def copy(self, row):
        self._put(row)
        self.last = row["id"]

    def paste(self, row):
        """Into the window in front. Afterwards the clipboard has again what it had."""
        window, title, program = self.front()
        if not window or program.lower() == "explorer" and not title:
            raise CheddarError("Click where it should go first.")
        if SHELLS.match(program) and "\n" in row["words"].strip():
            raise CheddarError("That has several lines, and each would be a command there.")
        with self.board.kept():
            self._put(row)
            self.keyboard.let_go()
            if self.front()[0] != window:
                raise CheddarError("Another window came to the front, so I didn't paste it.")
            self.keyboard.press("ctrl", "v")
            self.sleep(0.6)         # the program takes it from the clipboard a moment later
        self.last = row["id"]

    # -- noticing that something was copied ----------------------------------------------------------------------------

    def start(self):
        if not pc.WINDOWS or not self.on or self.thread:
            return
        self.stopping.clear()
        self.tidy()
        self.thread = threading.Thread(target=self._run, name="copied", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        thread, self.thread = self.thread, None
        if not thread:
            return
        import ctypes
        while thread.is_alive():
            if self.number:
                ctypes.windll.user32.PostThreadMessageW(self.number, 0x0012, 0, 0)      # WM_QUIT
            thread.join(0.1)

    def look(self):
        """Take what is on the clipboard now."""
        if self.board.mine():
            return False
        _, title, program = self.front()
        if self.private(program, title):
            return False
        found = self.board.copied()
        return bool(found) and self.keep(*found, program=program, title=title)

    def _run(self):
        """Windows sends a message to this thread's window each time that something is copied."""
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.windll.kernel32
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, *[ctypes.c_int] * 4, wintypes.HWND, *[ctypes.c_void_p] * 3]
        user32.AddClipboardFormatListener.argtypes = user32.RemoveClipboardFormatListener.argtypes = user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        window = user32.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, wintypes.HWND(-3), None, None, None)     # one that nobody sees
        try:
            if not window or not user32.AddClipboardFormatListener(window):
                log.error("Windows doesn't tell me what is copied (error %s)", ctypes.get_last_error())
                return
            message = wintypes.MSG()
            user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)       # from now on somebody can send me one
            self.number = kernel32.GetCurrentThreadId()
            user32.SetTimer(window, 1, 3_600_000, None)
            while not self.stopping.is_set() and user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == 0x0113:       # WM_TIMER, once an hour
                    self.tidy()
                elif message.message == 0x031D:     # WM_CLIPBOARDUPDATE
                    try:
                        self.look()
                    except CheddarError:
                        pass            # another program holds on to it
                    except Exception as error:
                        log.error("I couldn't keep what was copied: %s", type(error).__name__)
        finally:
            self.number = 0
            if window:
                user32.RemoveClipboardFormatListener(window)
                user32.DestroyWindow(window)
