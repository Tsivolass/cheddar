"""Copy history, finding files by what is in them, and finding game assets."""

import contextlib
import time

import pytest
from test_api import ok
from test_records import web  # noqa: F401

from cheddar import CheddarError, clipboard, pc, searching
from cheddar.commands import Assistant, Voice, normalise
from cheddar.copied import Copied, kind_of, secret

NOW = time.time()


class Board:
    def __init__(self):
        self.on, self.own, self.there, self.puts = b"before", False, None, []

    def put(self, kinds):
        self.on = next(iter(kinds.values()), b"")
        self.puts.append(self.on.decode("utf-16-le").rstrip("\0"))

    @contextlib.contextmanager
    def kept(self):
        before = self.on
        yield
        self.on = before

    def mine(self):
        return self.own

    def copied(self):
        return self.there


class Keyboard:
    def __init__(self):
        self.pressed = []

    def press(self, *keys):
        self.pressed.append(keys)

    def let_go(self):
        pass


def history(store, clock=None, front=("w", "Notes", "notepad")):
    c = Copied(store, Board(), Keyboard(), lambda: front, clock or time.time, sleep=lambda s: None)
    store.set_state("copy history", True)
    return c


@pytest.fixture
def copying(cheddar, store):
    cheddar.tools.copied = history(store)
    return cheddar


@pytest.mark.parametrize("words", [
    "hunter2!Xy", "sk-proj-abc123def456ghi789", "4111 1111 1111 1111", "password: hunter2", "Ο κωδικός είναι 1234ab", "482913",
    "-----BEGIN PRIVATE KEY-----\nabc", "https://x.com/reset?token=abcdefgh12345678", "nikos\nTr0ub4dor&3",
    "abandon ability able about above absent absorb abstract absurd abuse access accident"])
def test_secrets_are_left_out(store, words):
    assert secret(words)
    assert not history(store).keep(words) and history(store).rows() == []


@pytest.mark.parametrize("words", ["see you on Friday", "https://skroutz.gr/c/40/kinita.html", "Εγνατία 12, 546 25 Θεσσαλονίκη", "6912 345678", "ana@example.com",
                                   "C:\\Users\\me\\Documents\\Report2.docx", "getComponent()"])
def test_ordinary_things_are_kept(store, words):
    assert not secret(words) and history(store).keep(words)


def test_kinds():
    assert [kind_of(w) for w in ("skroutz.gr/x", "a@b.gr", "+30 691 234 5678", "Tsimiski 10, 54623", "hello there")] == ["link", "mail", "number", "address", "text"]


def test_what_is_never_kept(store):
    c = history(store)
    assert not c.keep("hello", program="keepassxc") and not c.keep("hello", title="Bank - InPrivate") and not c.keep("x" * 60_000) and not c.keep("  ")
    store.set_state("screen skip", ["diary"])
    assert not c.keep("hello", title="My diary")
    store.ghost = True
    assert not c.keep("hello") and c.rows() == []
    store.ghost = False
    store.set_state("copy history", False)
    assert not c.keep("hello") and not c.file.exists()


def test_three_days_and_not_too_many(store):
    now = [NOW]
    c = history(store, lambda: now[0])
    c.keep("old thing")
    now[0] += 3 * 86400 + 1
    assert c.rows() == []
    for i in range(320):
        c.keep(f"thing number {i}")
    assert len(c.rows()) == 300 and c.rows()[0]["words"] == "thing number 319"
    c.keep("thing number 100")          # again: it moves to the top, once
    assert c.rows()[0]["words"] == "thing number 100" and len(c.rows()) == 300


def test_it_survives_a_restart_and_deleting_leaves_nothing(store):
    history(store).keep("https://example.com/a-page-about-printers")
    again = history(store)
    assert again.rows("printer") and again.rows("toaster") == []
    again.remove()
    assert not again.file.exists() and again.rows() == []


def test_looking_at_the_clipboard(store):
    c = history(store)
    c.board.there = ("a few words", [])
    assert c.look()
    c.board.own = True
    c.board.there = ("put there by Cheddar", [])
    assert not c.look()
    c.board.own = False
    c.board.there = None            # it said that it was a secret
    assert not c.look()
    c.board.there = ("", ["C:\\Users\\me\\Άδεια.pdf"])
    assert c.look() and [r["words"] for r in c.rows()] == ["Άδεια.pdf", "a few words"]


def test_saying_it(copying):
    c = copying.tools.copied
    say = lambda words: copying.handle(words).text
    assert say("what did I copy") == "I don't have anything that you copied."
    c.keep("Εγνατία 12, 546 25 Θεσσαλονίκη")
    c.keep("https://www.skroutz.gr/c/printers")
    c.keep("The printer is in the back room")
    assert say("What did I copy?") == "The printer is in the back room."
    assert say("what did I copy before that") == "The link to skroutz.gr."
    assert say("paste what I copied before that") == "Pasted Εγνατία 12, 546 25 Θεσσαλονίκη."
    assert c.board.puts[-1].startswith("Εγνατία") and c.board.on == b"before" and c.keyboard.pressed == [("ctrl", "v")]
    assert say("paste the link I copied today") == "Pasted the link to skroutz.gr." and c.board.puts[-1] == "https://www.skroutz.gr/c/printers"
    assert say("copy the address I copied") == "Copied Εγνατία 12, 546 25 Θεσσαλονίκη, ready to paste." and c.board.on != b"before"
    assert say("find what I copied about the printer") == "The printer is in the back room."
    assert say("what did I copy about toasters") == "I didn't keep anything like that."
    assert say("what did I copy yesterday") == "I don't have anything that you copied yesterday."
    assert say("paste the phone number I copied") == "I don't have a number that you copied."
    assert say("clear my copy history") == "Okay, it's deleted." and c.rows() == []


def test_it_asks_before_it_starts(cheddar, store, monkeypatch):
    monkeypatch.setattr(pc, "WINDOWS", True)
    c = cheddar.tools.copied = history(store)
    store.set_state("copy history", False)
    c.start = c.stop = lambda: None
    assert cheddar.handle("paste the link I copied").text == "I'm not keeping what you copy. Shall I start?"
    assert not c.on
    assert cheddar.handle("yes").text.startswith("Okay.") and c.on
    c.keep("something")
    assert cheddar.handle("stop keeping what I copy").text == "Okay, and I deleted what I had." and not c.on and not c.file.exists()
    assert cheddar.handle("keep what I copy").text.startswith("Okay.") and c.on


def test_only_the_owner(copying, store):
    store.set_state("owner", "Ana")
    copying.tools.copied.keep("something private")
    for words in ("what did I copy", "paste what I copied", "clear my copy history", "keep what I copy"):
        answer = copying.handle(words, voice=Voice(None)).text
        assert answer.startswith("I only") or "recognise" in answer, answer
    assert copying.tools.copied.rows() and not copying.tools.copied.board.puts


def test_no_window_to_paste_into(store):
    c = history(store, front=(0, "", ""))
    c.keep("words")
    with pytest.raises(CheddarError, match="Click where"):
        c.paste(c.rows()[0])
    c = history(store, front=("w", "PowerShell", "powershell"))
    c.keep("one\ntwo")
    with pytest.raises(CheddarError, match="command"):
        c.paste(c.rows()[0])


def test_the_page(web, monkeypatch):  # noqa: F811
    web.a.tools.copied = None
    assert web("GET", "/api/copied")[0] == 409
    c = web.a.tools.copied = history(web.store)
    c.keep("Ένα κείμενο " + "x" * 500)
    there = ok(web("GET", "/api/copied"))
    assert there["on"] and there["rows"][0]["words"].endswith("...") and len(there["rows"][0]["words"]) == 303
    number = there["rows"][0]["id"]
    ok(web.post("/api/copied/copy", {"id": number}))
    assert c.board.puts[0].startswith("Ένα")
    assert web.post("/api/copied/copy", {"id": 999})[0] == 404 and web.post("/api/copied/remove", {"id": "1"})[0] == 400
    ok(web.post("/api/copied/remove", {"id": number}))
    assert ok(web("GET", "/api/copied"))["rows"] == []
    monkeypatch.setattr(pc, "WINDOWS", False)
    ok(web.post("/api/copied/switch", {"on": False}))
    assert web.post("/api/copied/switch", {"on": True})[0] == 409 and not c.on


def test_forget_everything(store):
    a = Assistant(store)
    a.tools.copied = history(store)
    a.tools.copied.keep("words")
    searching.forget(a)
    assert not (store.folder / "copied.db").exists()


@pytest.mark.skipif(not pc.WINDOWS, reason="needs Windows")
def test_windows_marks_what_cheddar_copies_and_skips_secrets():
    import ctypes
    with clipboard.kept():
        clipboard.put({clipboard.TEXT: "hello\0".encode("utf-16-le")})
        assert clipboard.mine() and clipboard.copied() == ("hello", [])
    hush = ctypes.windll.user32.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing")
    with clipboard.kept():
        clipboard.put({clipboard.TEXT: "hunter2\0".encode("utf-16-le"), hush: b"\0\0\0\0"})
        assert clipboard.copied() is None


@pytest.mark.skipif(not pc.WINDOWS, reason="needs Windows")
def test_windows_listener_hears_a_copy(store, monkeypatch):
    from nearby_homes import soon as until
    c = Copied(store)
    monkeypatch.setattr(clipboard, "mine", lambda: False)
    with clipboard.kept():
        c.switch(True)
        try:
            until(lambda: c.number)
            clipboard.put({clipboard.TEXT: "heard by the listener\0".encode("utf-16-le")})
            until(lambda: c.rows())
        finally:
            c.switch(False)
    assert not c.thread
