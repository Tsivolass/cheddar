"""Pages and files that move on to another computer, over a real link."""

import hashlib
import json
import os
import random
import secrets
import threading
import time
from pathlib import Path

import pytest

from cheddar import CheddarError, clipboard, handover, keys, pc
from cheddar import link as link_module
from cheddar.handover import Browser, good_page, is_program, safe_name

from nearby_homes import Neighbour, friend, link, soon


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(link_module, "POLL_SECONDS", 0.01)


@pytest.fixture
def two(tmp_path):
    """Tsiv and Fame, where Fame takes what Tsiv sends."""
    a, b = Neighbour(tmp_path / "a"), Neighbour(tmp_path / "b")
    link(a, b)
    b.friends.link.set_sharing("Tsiv", receive=True)
    yield a, b
    a.close(), b.close()


@pytest.fixture
def own(two):
    """Both belong to the same person."""
    a, b = two
    a.friends.link.set_sharing("Fame", own=True, called="laptop")
    b.friends.link.set_sharing("Tsiv", own=True, called="main pc")
    return two


def put(home, name, data=b"words", where="Downloads", at=None):
    path = home.desk.root / where / name
    path.write_bytes(data)
    if at:
        os.utime(path, (at, at))
    return path


def arrived(home):
    return sorted(f.name for f in (home.desk.root / "Downloads").iterdir())


class Keyboard:
    """A browser with some tabs, as seen by somebody with a keyboard and a clipboard."""

    def __init__(self, *tabs, program="chrome"):
        self.tabs, self.at, self.marked, self.program, self.pressed = list(tabs), 0, False, program, []
        self.board, self.focused = "what was copied before", []

    def front(self):
        return 7, "A page", self.program

    def focus(self, handle):
        self.focused.append(handle)

    def let_go(self):
        pass

    def press(self, *names):
        self.pressed.append(names)
        if names == ("ctrl", "l"):
            self.marked = True
        elif names == ("ctrl", "c") and self.marked and self.tabs[self.at]:
            self.board = self.tabs[self.at]
        elif names == ("escape",):
            self.marked = False
        elif names in (("ctrl", "pagedown"), ("ctrl", "pageup")):
            self.at = (self.at + (1 if names[1] == "pagedown" else -1)) % len(self.tabs)

    # the clipboard
    def clear(self):
        self.board = ""

    def words(self):
        return self.board

    def kept(self):
        import contextlib

        @contextlib.contextmanager
        def kept():
            before = self.board
            yield
            self.board = before
        return kept()


def browse(home, *tabs, **more):
    k = Keyboard(*tabs, **more)
    home.assistant.tools.handover.browser = Browser(k, k, lambda seconds: None, lambda: [(3, "x", "explorer"), (5, "y", "firefox")])
    return k


# -- pages


@pytest.mark.parametrize("words", ["Continue on my other PC.", "send this page to my laptop", "carry on reading on the laptop", "Open this page on my laptop.", "push this tab to the laptop",
                                   "send the page I'm on to my other computer", "continue this on my other PC"])
def test_the_page_goes_on_there(own, words):
    a, b = own
    k = browse(a, "https://example.com/a?b=c#d")
    assert a.say(words) == "example.com is open on the laptop."
    assert b.desk.opened == ["https://example.com/a?b=c#d"] and k.board == "what was copied before" and not b.said


def test_a_page_for_a_friend(two):
    a, b = two
    browse(a, "https://el.wikipedia.org/wiki/Αθήνα")
    assert a.say("Send this page to Fame's PC.") == "el.wikipedia.org is open on Fame's pc."
    assert b.desk.opened == ["https://el.wikipedia.org/wiki/%CE%91%CE%B8%CE%AE%CE%BD%CE%B1"] and b.said == ["Tsiv sent you a page from el.wikipedia.org."]
    assert a.say("share this page with Fame").startswith("el.wikipedia.org")
    assert len(b.said) == 1 and b.noted     # the second one is only written down


@pytest.mark.parametrize("words", ["send all my tabs to my laptop", "open these tabs on the laptop", "move all of my tabs to my other pc"])
def test_all_tabs(own, words):
    a, b = own
    tabs = ["https://a.example/", "https://a.example/", "", "https://b.example/x", "http://127.0.0.1:8000/", "https://a.example/", "https://c.example/"]
    k = browse(a, *tabs)
    assert "keyboard" in a.say(words)
    soon(lambda: a.said)
    assert a.said == ["3 pages opened on the laptop."] and b.desk.opened == ["https://a.example/", "https://b.example/x", "https://c.example/"]
    assert k.at == 0 and k.board == "what was copied before"


@pytest.mark.parametrize("count", [1, 2, 3, 29, 60])
def test_walking_through_tabs_ends_where_it_began(count):
    k = Keyboard(*[f"https://example.com/{n}" for n in range(count)])
    k.at = count // 2
    found = Browser(k, k, lambda s: None).addresses(every=True)
    assert len(found) == len(set(found)) == min(count, handover.MOST_TABS) and k.at == count // 2


def test_the_browser_may_be_behind_something(own):
    a, b = own
    k = browse(a, "https://example.com/", program="notepad")
    a.say("continue on my laptop")
    assert k.focused == [5, 7] and b.desk.opened


@pytest.mark.parametrize("bad", ["file:///C:/Windows/system32/calc.exe", "javascript:alert(1)", "ms-settings:", "https://user:pw@example.com", "https://user@example.com", "ftp://example.com/", "chrome://settings",
                                 "http://localhost:8000/", "http://127.0.0.1/", "http://[::1]/", "https://", "", "C:\\Windows\\calc.exe", "\\\\host\\share", "https://exa mple.com/", "https://example.com:99999/",
                                 "http://good.example\\@bad.example/", "https://example.com/" + "a" * 3000, "search-ms:query=x", "https://-x.com/", "https://0.0.0.0/"])
@pytest.mark.parametrize("mine", [True, False])
def test_not_a_page(bad, mine):
    assert good_page(bad, mine) is None


def test_which_pages_friends_may_open():
    for inside in ("http://192.168.1.1/reboot", "https://example.com:8443/", "http://router/", "http://[fe80::1]/"):
        assert good_page(inside) is None and good_page(inside, own=True)
    assert good_page("https://παράδειγμα.example/α β?x='\"<>") == "https://xn--hxajbheg2az3al.example/%CE%B1%20%CE%B2?x=%27%22%3C%3E"


def test_the_other_side_checks_pages_itself(two):
    a, b = two
    near = lambda url: a.friends.link.near(friend(a)["id"], {"do": "page", "url": url})[0]
    for bad in ("file:///C:/x.exe", "http://192.168.1.1/", None, 5, ["https://example.com"], "https://a@b.example/"):
        assert near(bad) == "failed"
    assert not b.desk.opened
    assert [near("https://example.com/") for _ in range(handover.PAGES_PER_MINUTE + 1)][-2:] == ["answered", "busy"]


# -- files


def test_the_newest_download(own):
    a, b = own
    put(a, "old.pdf", at=1000)
    big = random.Random(1).randbytes(3_000_001)
    put(a, "η εργασία μου.pdf", big, at=2000)
    put(a, "film.mkv.crdownload", at=3000)
    for words in ("send the newest download to my laptop", "Send the latest download to my other PC."):
        assert a.say(words) == "Sending η εργασία μου.pdf to the laptop."
        soon(lambda: not a.assistant.tools.handover.sending)
    soon(lambda: len(b.said) == 2 and len(a.said) == 2)
    assert arrived(b) == ["η εργασία μου (2).pdf", "η εργασία μου.pdf"]
    assert (b.desk.root / "Downloads/η εργασία μου (2).pdf").read_bytes() == big
    assert a.said[0] == "η εργασία μου.pdf is on the laptop." and b.said[0] == "The main pc sent you η εργασία μου.pdf. It's in Downloads." and not b.desk.opened


@pytest.mark.parametrize("words", ["send the file budget on my desktop to Fame's PC", "copy the budget file to Fame", "send budget from my desktop to Fame's computer", "send the spreadsheet called budget to Fame's pc"])
def test_a_file_by_name(two, words):
    a, b = two
    put(a, "Budget 2026.xlsx", where="Desktop")
    assert a.say(words) == "Send Budget 2026.xlsx to Fame?" and not arrived(b)
    assert a.say("yes") == "Sending Budget 2026.xlsx to Fame's pc."
    soon(lambda: b.said and a.said)
    assert arrived(b) == ["Budget 2026.xlsx"] and b.said == ["Tsiv sent you Budget 2026.xlsx. It's in Downloads."]


def test_what_cannot_be_sent(two):
    a, b = two
    assert a.say("send the file nonsense to Fame's PC") == "I can't find a file called nonsense."
    assert a.say("send the newest download to Fame") == "There is nothing in Downloads."
    put(a, "game.exe")
    assert "Programs only go to your own" in a.say("send the newest download to Fame")
    with open(put(a, "film.mkv", at=time.time() + 5), "wb") as f:
        f.truncate(handover.MOST + 1)
    os.utime(a.desk.root / "Downloads/film.mkv", (time.time() + 9,) * 2)
    assert "too big" in a.say("send the newest download to Fame")
    assert not arrived(b)


@pytest.mark.parametrize("words", ["send my love to Fame", "send it to Fame", "send a message to Fame", "continue on the next song", "copy the keys to the drawer", "open the window on the left", "share my location with Maria",
                                   "take the bus to work", "send that to the printer", "put the file away", "go on", "continue"])
def test_sentences_about_something_else(two, words):
    from cheddar import nearby
    from cheddar.commands import normalise
    a, _ = two
    put(a, "love.pdf")
    a.assistant._said = words
    for pattern, function in nearby.EARLY:
        found = pattern.fullmatch(normalise(words))
        assert not found or function(a.assistant, None, **found.groupdict()) is None, function


def test_only_for_the_owner(two):
    from cheddar.commands import Voice
    import numpy as np
    a, b = two
    a.store.set_state("owner", "tsiv")
    browse(a, "https://example.com/")
    put(a, "a.pdf")
    stranger = Voice(np.ones(192, np.float32), "", "")
    for words in ("send this page to Fame's PC", "send the newest download to Fame", "let Fame send me files"):
        assert "don't see Tsiv" in a.say(words, stranger)
    assert not b.desk.opened and not a.assistant.pending


def test_the_switch(two):
    a, b = two
    assert b.say("Don't let Tsiv send me files.") == "Okay, I take nothing from Tsiv any more."
    browse(a, "https://example.com/")
    assert "doesn't take pages and files from here yet" in a.say("send this page to Fame's PC") and not b.desk.opened
    put(a, "a.pdf")
    a.say("send the newest download to Fame"), a.say("yes")
    soon(lambda: a.said)
    assert "doesn't take" in a.said[0] and not arrived(b)
    for words in ("Let Tsiv send me files.", "Tsiv may send me pages and files", "take files from Tsiv's PC"):
        b.friends.link.set_sharing("Tsiv", receive=False)
        assert b.say(words) == "Okay, Tsiv can send pages and files here." and friend(b)["share"]["receive"]


def test_ghost_mode(two):
    a, b = two
    browse(a, "https://example.com/")
    put(a, "a.pdf")
    a.store.ghost = True
    assert "ghost" in a.say("send this page to Fame's PC").lower() and "ghost" in a.say("send the newest download to Fame").lower()
    a.store.ghost, b.store.ghost = False, True
    assert "just now" in a.say("send this page to Fame's PC") and not b.desk.opened
    a.say("send the newest download to Fame"), a.say("yes")
    soon(lambda: a.said)
    assert not arrived(b)


def test_stop_sending(own, monkeypatch):
    a, b = own
    monkeypatch.setattr(handover, "PIECE", 1000)
    monkeypatch.setattr(handover, "PROGRESS", 0.01)
    put(a, "film.mkv", bytes(50_000_000))
    a.say("send the newest download to my laptop")
    soon(lambda: any("percent is on the laptop" in n for n in a.noted))
    assert "still sending" in a.say("send the newest download to my laptop")
    assert a.say("stop sending") == "Okay."
    soon(lambda: a.said and not arrived(b))
    assert a.said == ["Okay, I stopped sending."] and not b.said


def test_an_older_cheddar(two):
    """3.1.5 knows nothing of this path, so it turns it away like a stranger's request."""
    a, b = two
    receive = b.friends.link._receive
    b.friends.link._receive = lambda path, *more: None if path == link_module.NEAR else receive(path, *more)
    browse(a, "https://example.com/")
    assert "may need to be updated" in a.say("send this page to Fame's PC")
    put(a, "a.pdf")
    a.say("send the newest download to Fame"), a.say("yes")
    soon(lambda: a.said)
    assert "may need to be updated" in a.said[0]
    b.friends.link.parts.clear()        # a newer one without this part
    b.friends.link._receive = receive
    assert "may need to be updated" in a.say("send this page to Fame's PC")


def test_leftovers_go_away(two):
    a, _ = two
    put(a, "cheddar-0123456789abcdef.receiving"), put(a, "cheddar-notes.receiving"), put(a, "other.receiving")
    a.assistant.tools.handover.start()
    assert arrived(a) == ["cheddar-notes.receiving", "other.receiving"]


# -- somebody with bad intentions on the other side


@pytest.mark.parametrize("name, kept", [
    ("..\\..\\Startup\\a.txt", "a.txt"), ("../../etc/passwd", "passwd"), ("C:\\Windows\\win.ini", "win.ini"), ("C:evil.txt", "C_evil.txt"), ("a.txt:stream", "a.txt_stream"), ("a\0b.txt", "ab.txt"), ("..", "file"),
    ("...", "file"), ("", "file"), ("/", "file"), ("CON", "_CON"), ("con.txt", "_con.txt"), ("Nul .tar.gz", "_Nul .tar.gz"), ("COM1.log", "_COM1.log"), ("LPT¹", "_LPT¹"), ("CONIN$", "_CONIN$"), ("a.txt. . .", "a.txt"),
    ("  a.txt  ", "a.txt"), (".bashrc", "bashrc"), ("photo\u202egpj.exe", "photogpj.exe"), ("a\r\nb.txt", "ab.txt"), ("Ποδήλατο.pdf", "Ποδήλατο.pdf"), ("a|b?c*.txt", "a_b_c_.txt"), ("\\\\server\\share\\x.pdf", "x.pdf")])
def test_names_of_files(name, kept):
    assert safe_name(name) == kept


def test_long_names():
    for name in ("α" * 500 + ".pdf", "a" * 5000, "a." + "b" * 400, "a" * 300 + ".tar.gz"):
        made = safe_name(name)
        assert 0 < len(made.encode()) <= 150
    assert safe_name("α" * 500 + ".pdf").endswith(".pdf")


def test_programs():
    for name in ("a.exe", "a.EXE", "a.pdf.lnk", "a.ps1", "a.scr", "a.jar", "a.reg", "a.hta", "a.iso", "a.docm", "a.exe ", "a.exe.", "a.e\u200bxe", "a.url"):
        assert is_program(safe_name(name)), name
    for name in ("a.pdf", "exe", "bat.txt", "receipt from skroutz.com.pdf", "a.zip", "a.docx"):
        assert not is_program(safe_name(name)), name


def offer(a, **what):
    return a.friends.link.open(friend(a)["id"], {"do": "file", **what})


@pytest.mark.parametrize("name", ["..\\..\\x.txt", "../x.txt", "C:\\x.txt", "NUL", "x\0.txt", "/etc/x.txt", "x" * 900 + ".txt"])
def test_path_tricks_stay_in_the_folder(two, name):
    a, b = two
    before = {p for p in b.desk.root.parent.rglob("*")}
    status, _, wire = offer(a, name=name, size=5)
    assert status == "go on"
    wire.send(b"P", b"words")
    wire.tell(done=hashlib.sha256(b"words").hexdigest())
    assert wire.told() == {"saved": True}
    new = {p for p in b.desk.root.parent.rglob("*")} - before
    assert len(new) == 1 and new.pop().parent == b.desk.root / "Downloads"


@pytest.mark.parametrize("what", [{"name": "a.exe", "size": 1}, {"name": "a.txt", "size": handover.MOST + 1}, {"name": "a.txt", "size": -1}, {"name": "a.txt", "size": True}, {"name": "a.txt", "size": 1e3},
                                  {"name": "a.txt"}, {"size": 4}, {"name": ["a"], "size": 4}, {"name": "a.txt", "size": 10 ** 30}])
def test_offers_that_are_turned_down(two, what):
    status, answer, wire = offer(two[0], **what)
    assert status == "failed" and wire is None and answer["text"].endswith(".")


def test_programs_from_an_own_computer(own):
    a, b = own
    put(a, "setup.exe", b"MZ")
    a.say("send the newest download to my laptop")
    soon(lambda: arrived(b) == ["setup.exe"] and b.said)
    assert not b.desk.opened


@pytest.mark.parametrize("trick", ["more than said", "less than said", "wrong sum", "no sum", "swapped", "again", "changed", "silent end", "huge"])
def test_pieces_that_are_not_right(two, trick):
    a, b = two
    status, _, wire = offer(a, name="a.txt", size=10)
    good = hashlib.sha256(b"0123456789").hexdigest()
    sent, real = [], wire.connection.sendall
    if trick in ("swapped", "again", "changed"):
        class Slow:
            def __getattr__(self, name):
                return getattr(connection, name)

            def sendall(self, data):
                sent.append(data)
        connection, wire.connection = wire.connection, Slow()
        wire.send(b"P", b"01234"), wire.send(b"P", b"56789"), wire.tell(done=good)
        if trick == "swapped":
            sent[0], sent[1] = sent[1], sent[0]
        elif trick == "again":
            sent[1] = sent[0]
        else:
            sent[0] = sent[0][:-1] + bytes([sent[0][-1] ^ 1])
        real(b"".join(sent))
    elif trick == "huge":
        real(b"P" + (2 ** 31).to_bytes(4, "big") + bytes(16))
    else:
        wire.send(b"P", b"0123456789" + (b"x" if trick == "more than said" else b"")[:1] if trick != "less than said" else b"01234")
        if trick == "silent end":
            wire.close()
        else:
            wire.send(b"E", b"[]" if trick == "no sum" else json.dumps({"done": "0" * 64 if trick == "wrong sum" else good}).encode())
    if trick != "silent end":
        with pytest.raises((OSError, AssertionError)):
            assert wire.told().get("saved")
    wire.close()
    soon(lambda: not arrived(b))
    time.sleep(0.05)
    assert not arrived(b) and not b.said


def test_what_is_sent_cannot_be_read_on_the_way(two, monkeypatch):
    a, b = two
    status, _, wire = offer(a, name="a.txt", size=100)
    seen, connection = [], wire.connection

    class Spy:
        def __getattr__(self, name):
            return getattr(connection, name)

        def sendall(self, data):
            seen.append(data)
            connection.sendall(data)
    wire.connection = Spy()
    wire.send(b"P", b"secret" * 10)
    assert b"secret" not in b"".join(seen)
    wire.close()


def test_a_full_disk(two, monkeypatch):
    a, b = two
    from collections import namedtuple
    monkeypatch.setattr(handover.shutil, "disk_usage", lambda p: namedtuple("d", "total used free")(1, 1, 1000))
    assert "enough room" in offer(a, name="a.txt", size=5)[1]["text"]


def test_many_at_once(two):
    a, b = two
    wires = [offer(a, name="a.txt", size=5)[2] for _ in range(handover.AT_ONCE + 1)]
    soon(lambda: len(arrived(b)) == handover.AT_ONCE)
    said = []
    for w in wires:
        w.connection.settimeout(0.5)
        try:
            said.append(w.told())
        except OSError:
            pass
        w.close()
    assert said == [{"text": "Other files are still arriving there. Try again in a minute."}]
    soon(lambda: not arrived(b))
    assert offer(a, name="a.txt", size=5)[0] == "go on"


def test_a_stranger_on_the_line(two):
    """Without the secret nothing gets in, whatever it asks for."""
    a, b = two
    message, signature = b.friends.link._signed(link_module.NEAR, a.friends.link.me, secrets.token_hex(32), {"port": 1, "nonce": secrets.token_hex(16), "what": {"do": "page", "url": "https://example.com/"}})
    first, _, body = message.partition(b"\n")
    assert b.friends.link._receive(link_module.NEAR, "127.0.0.1", message) is None and not b.desk.opened


@pytest.mark.skipif(not pc.WINDOWS, reason="only Windows has this clipboard")
def test_the_clipboard_is_as_before():
    clipboard.put({clipboard.TEXT: "Καλημέρα\0".encode("utf-16-le"), 1: b"plain\0"})
    with clipboard.kept():
        clipboard.clear()
        assert clipboard.words() == ""
        clipboard.put({clipboard.TEXT: "https://example.com/\0".encode("utf-16-le")})
        assert clipboard.words() == "https://example.com/"
    assert clipboard.words() == "Καλημέρα"


@pytest.mark.skipif(pc.WINDOWS, reason="for the others")
def test_not_on_windows(own):
    a, _ = own
    assert a.say("continue on my laptop") == "I can only read the address of a page on Windows."
    with pytest.raises(CheddarError):
        clipboard.words()
    assert keys and Path and threading
