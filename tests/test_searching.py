"""Copy history, finding files by what is in them, and finding game assets."""

import contextlib
import importlib.util
import os
import re
import struct
import time
import zipfile
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
import pytest
from test_api import ok
from test_records import web  # noqa: F401

from cheddar import CheddarError, clipboard, contents, gather, meaning, models, pc, searching
from cheddar.commands import Assistant, Voice, normalise
from cheddar.copied import Copied, kind_of, secret
from cheddar.files import Files
from cheddar.index import ENOUGH, split_name
from cheddar.indexer import Reading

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


# -- finding files ------------------------------------------------------------------------------------------------------

CONCEPTS = ["rent|μίσθωση|ενοικ", "tax|φορολογ", "flight|πτήση", "moussaka|μουσακά", "insurance|ασφ", "car|αυτοκίνητ", "beach|παραλία", "cheese|τυρί",
            "footstep|βήμα", "printer|εκτυπωτ", "stone|πέτρα", "moss|βρύα", "wood|ξύλο", "red", "blue"]


class Stand:
    """A small stand-in for the models: one number for each matter that it knows, in both languages."""

    needed = ()

    def _rows(self, texts):
        out = np.zeros((len(texts), meaning.WIDE), np.float32)
        for row, said in zip(out, texts):
            said = said.split("query: ")[-1].lower()
            for n, concept in enumerate(CONCEPTS):
                row[n] = len(re.findall(rf"\b(?:{concept})", said)) > 0
            row[len(CONCEPTS)] = 0.3          # every text is a little like every other
        return meaning.unit(out)

    text = words = _rows

    def pictures(self, pictures):
        out = np.zeros((len(pictures), meaning.WIDE), np.float32)
        for row, p in zip(out, pictures):
            blue, green, red = p.reshape(-1, 3).mean(0)
            row[CONCEPTS.index("red" if red > 150 > blue else "blue" if blue > 150 > red else "moss|βρύα")] = 1
        return out

    def release(self):
        pass


class Computer:
    def __init__(self, home, projects=()):
        self.home, self.projects, self.opened = home, projects, []

    def folder(self, name):
        return self.home / name.title()

    def unity_projects(self):
        return list(self.projects)

    def idle(self):
        return None

    def show(self, path):
        self.opened.append(str(path))


def colour(path, blue, green, red):
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), np.full((60, 80, 3), (blue, green, red), np.uint8))


def write(path, words):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(words, encoding="utf-8")


@pytest.fixture
def home(tmp_path):
    docs, pictures = tmp_path / "home/Documents", tmp_path / "home/Pictures"
    write(docs / "rental_agreement.txt", "Contract to rent a flat.\nThe rent is 450 euros.")
    write(docs / "scan0012.txt", "ΑΣΦΑΛΙΣΤΗΡΙΟ αυτοκινήτου.\nΑσφάλεια για ένα έτος.")
    write(docs / "letter.html", "<html><body><p>Your tax return is ready.</p></body></html>")
    write(docs / "broken.docx", "this is no zip file")
    write(docs / ".hidden.txt", "rent rent rent")
    write(docs / "my passwords.txt", "rent")
    write(docs / "wallet.kdbx", "rent")
    write(docs / "node_modules/readme.md", "rent")
    write(docs / "notes.md", "rent\npassword: hunter2")
    colour(pictures / "IMG_20250714_101500.jpg", 20, 30, 230)     # red
    colour(pictures / "sea.png", 230, 40, 20)                      # blue
    game = tmp_path / "home/Documents/Cheese Game"
    colour(game / "Assets/Textures/stone_moss_01.png", 30, 200, 30)
    write(game / "Assets/Audio/FootstepsWood_02.wav", "RIFF")
    write(game / "Assets/Models/Cheese.fbx", "x")
    write(game / "ProjectSettings/x.asset", "x")
    return tmp_path / "home"


def searcher(store, home, **more):
    computer = Computer(home, [("Cheese Game", home / "Documents/Cheese Game", "6000")])
    f = Files(store, computer, models=Stand(), **more)
    store.set_state("file search", True)
    return f


@pytest.fixture(scope="module")
def reading():
    r = Reading()
    yield r
    r.stop()


@pytest.fixture
def indexed(store, home, reading):
    f = searcher(store, home, reader=reading)
    assert f.indexer.pass_()
    yield f
    f.index.close()


def names(found):
    return [Path(f.path).name for f in found]


def test_what_is_read_and_what_never(indexed, home):
    known = sorted(Path(p).name for p in indexed.index.known())
    assert known == sorted(["rental_agreement.txt", "scan0012.txt", "letter.html", "broken.docx", "notes.md", "IMG_20250714_101500.jpg", "sea.png",
                            "stone_moss_01.png", "FootstepsWood_02.wav", "Cheese.fbx"])
    words = [w for w, in indexed.index._open().execute("SELECT words FROM files")]
    assert not any("hunter2" in w for w in words)


def test_finding_documents_in_both_languages(indexed):
    assert names(indexed.search("the rent contract"))[0] == "rental_agreement.txt"
    assert "rental_agreement.txt" in names(indexed.search("το συμβόλαιο ενοικίου"))[:2]
    assert names(indexed.search("car insurance"))[0] == "scan0012.txt"
    assert indexed.search("car insurance")[0].line.startswith("ΑΣΦΑΛΙΣΤΗΡΙΟ")
    assert indexed.search("the boat licence") == []
    assert names(indexed.search("tax", types=("html",))) == ["letter.html"] and indexed.search("tax", types=("pdf",)) == []


def test_finding_photos_and_when(indexed):
    assert names(indexed.search("a red thing", "photo")) == ["IMG_20250714_101500.jpg"]
    assert names(indexed.search("blue", "photo")) == ["sea.png"]
    since, until = searching.stretch("last summer", datetime(2026, 3, 1))
    assert names(indexed.search("", "photo", since=since, until=until)) == ["IMG_20250714_101500.jpg"]
    assert indexed.search("cheese", "photo") == []


@pytest.mark.parametrize("words,first,last", [("2024", (2024, 1), (2025, 1)), ("last year", (2025, 1), (2026, 1)), ("june", (2025, 6), (2025, 7)),
                                              ("june 2024", (2024, 6), (2024, 7)), ("last summer", (2025, 6), (2025, 9)), ("this winter", (2025, 12), (2026, 3)),
                                              ("last winter", (2025, 12), (2026, 3)), ("last month", (2026, 2), (2026, 3))])
def test_stretches_of_time(words, first, last):
    now = datetime(2026, 3, 15)
    since, until = searching.stretch(words, now)
    if words == "last winter":
        now = datetime(2026, 8, 1)
        since, until = searching.stretch(words, now)
    assert (datetime.fromtimestamp(since), datetime.fromtimestamp(until)) == (datetime(*first, 1), datetime(*last, 1))


def test_assets(indexed):
    assert split_name("FootstepsWood_02") == "Footsteps Wood 02"
    stone = indexed.search("mossy stone", "asset", ("texture",))
    assert names(stone)[0] == "stone_moss_01.png" and stone[0].project == "Cheese Game"
    assert names(indexed.search("footsteps", "asset", ("sound",))) == ["FootstepsWood_02.wav"]
    assert names(indexed.search("cheese", "asset", ("model",))) == ["Cheese.fbx"]
    assert names(indexed.search("τυρί", "asset", ("model",))) == ["Cheese.fbx"], "what it means, when no name has the word"
    assert indexed.search("a dragon", "asset", ("model",)) == []


def test_only_what_changed_is_read_again(indexed, home):
    reads = []
    real = indexed.indexer.read
    indexed.indexer.read = lambda path, picture=True: reads.append(Path(path).name) or real(path, picture)
    assert indexed.indexer.pass_() and reads == []
    write(home / "Documents/new.txt", "my flight")
    os.utime(home / "Documents/letter.html", (1, 1))
    (home / "Documents/rental_agreement.txt").rename(home / "Documents/flat.txt")
    assert indexed.indexer.pass_() and sorted(reads) == ["flat.txt", "letter.html", "new.txt"]
    assert names(indexed.search("rent")) and "rental_agreement.txt" not in names(indexed.search("rent"))
    (home / "Documents/new.txt").unlink()
    indexed.indexer.pass_()
    assert indexed.search("flight") == []
    indexed.indexer.read = real


def test_a_folder_that_is_away_is_not_forgotten(indexed, home):
    (home / "Pictures").rename(home / "Elsewhere")
    indexed.store.set_state("file folders", [str(home / "Documents"), str(home / "Pictures")])
    indexed.indexer.pass_()
    assert names(indexed.search("blue", "photo")) == ["sea.png"]


@pytest.mark.skipif(not hasattr(os, "symlink") or pc.WINDOWS, reason="links need rights on Windows")
def test_links_are_not_followed(home, tmp_path):
    write(tmp_path / "outside/secret plan.txt", "x")
    os.symlink(tmp_path / "outside", home / "Documents/link")
    os.symlink(tmp_path / "outside/secret plan.txt", home / "Documents/plan.txt")
    assert not any("plan" in path for path, *_ in gather.walk(home / "Documents"))


def test_it_stops_for_a_game_and_keeps_what_it_read(store, home, reading):
    playing = [False]
    f = searcher(store, home, reader=reading, playing=lambda: playing[0])
    read = []

    def one(path, picture=True):
        read.append(path)
        playing[0] = len(read) >= 2
        return reading(path, picture)
    f.indexer.read = one
    assert not f.indexer.pass_()
    some = f.index.count()
    assert 0 < some < 10 and len(read) == 2
    f.indexer.step()
    assert f.indexer.state == "resting" and f.index.count() == some
    playing[0], f.indexer.read = False, reading
    store.ghost = True
    f.indexer.step()
    assert f.indexer.state == "off" and f.index.count() == some
    store.ghost = False
    f.indexer.step()
    assert f.indexer.state == "ready" and f.index.count() == 10 and not f.busy()
    f.index.close()


def test_a_file_that_takes_too_long_or_is_broken(tmp_path):
    slow = Reading(patience=0)
    write(tmp_path / "a.txt", "words")
    with pytest.raises(ValueError):
        slow(str(tmp_path / "a.txt"))
    assert slow.process is None
    slow.patience = 60
    assert slow(str(tmp_path / "a.txt"))[0] == "words"
    with zipfile.ZipFile(tmp_path / "bomb.docx", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", '<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa">]><x><t>&a;</t></x>')
    (tmp_path / "huge.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 8 + struct.pack(">II", 100_000, 100_000))
    (tmp_path / "bad.pdf").write_bytes(b"%PDF-1.7\nnonsense")
    for name in ("bomb.docx", "huge.png", "bad.pdf", "gone.txt"):
        with pytest.raises(ValueError):
            slow(str(tmp_path / name))
        assert slow(str(tmp_path / "a.txt"))[0] == "words"
    slow.stop()


def test_saying_and_opening(cheddar, indexed, monkeypatch):
    cheddar.tools.files, explorer = indexed, []
    monkeypatch.setattr("cheddar.files.subprocess.Popen", explorer.append)
    say = lambda words: cheddar.handle(words).text
    assert say("find the document about my rent") in ("Rental agreement, in Documents.", "I see two. They're on my Tools page.")
    assert say("find the PDF about the boat licence") == "I can't find it."
    assert say("where's that document about car insurance?") == "Scan0012, in Documents."
    assert say("open it") == "Okay." and indexed.computer.opened[-1].endswith("scan0012.txt")
    assert say("show it in the folder") == "Okay."
    if pc.WINDOWS:      # there the file is also selected
        assert len(explorer) == 1 and re.fullmatch(r'explorer /select,"[A-Z]:\\.+\\Documents\\scan0012\.txt"', explorer[0])
    else:
        assert indexed.computer.opened[-1].endswith("Documents") and not explorer
    assert say("find photos from 2025") == "A photo from 14 July 2025, in Pictures."
    assert say("which project has the cheese model") == "Cheese, in Cheese Game."
    assert say("where's that mossy stone texture?") == "stone_moss_01, in Cheese Game."
    assert say("open the third one") == "There aren't that many."
    indexed.at -= 1000
    assert indexed.recent() == []


def test_open_it_means_nothing_without_a_search(cheddar, store, home):
    cheddar.tools.files = searcher(store, home)
    for words in ("open it", "the second one", "show it in the folder"):
        for pattern, function in searching.EARLY:
            found = pattern.fullmatch(normalise(words))
            if found:
                assert function(cheddar, None, **{k: v for k, v in found.groupdict().items() if v}) is None, words


def test_it_asks_before_it_reads_files(cheddar, store, home):
    f = cheddar.tools.files = searcher(store, home)
    store.set_state("file search", False)
    f.start = f.stop = lambda: None
    assert cheddar.handle("find the PDF about my rent").text == "I'm not looking into your files yet. Shall I start?"
    assert not f.on and cheddar.handle("yes").text.startswith("Okay. I'm downloading") and f.on
    assert cheddar.handle("find the PDF about my rent").text == "I can't find it yet, I'm still reading your files."
    assert cheddar.handle("switch off file search").text == "Okay, and I deleted what I had read." and not f.on
    store.set_state("owner", "Ana")
    assert cheddar.handle("switch on file search", voice=Voice(None)).text.startswith("I only")
    assert cheddar.handle("find the PDF about my rent", voice=Voice(None)).text.startswith("I only")
    assert cheddar.handle("switch on file search").text.startswith("Okay")


def test_switching_off_and_forgetting_delete_it(indexed, store, cheddar):
    assert indexed.index.file.exists()
    cheddar.tools.files = indexed
    searching.forget(cheddar)
    assert not indexed.on and not indexed.index.file.exists() and indexed.search("rent") == []


def test_the_folders(store, home, tmp_path):
    f = searcher(store, home)
    assert f.chosen_folders() == [str(home / "Documents"), str(home / "Pictures")]
    f.add_folder(str(tmp_path))
    f.remove_folder(str(home / "Pictures"))
    assert f.chosen_folders() == [str(home / "Documents"), str(tmp_path)]
    for bad in ("relative/path", str(tmp_path / "nothing"), Path(tmp_path.anchor).as_posix()):
        with pytest.raises(CheddarError):
            f.add_folder(bad)
    f.add_folder(str(home / "Pictures"), assets=True)
    assert (str(home / "Pictures"), True, "Pictures") in f.folders() and (str(home / "Documents/Cheese Game/Assets"), True, "Cheese Game") in f.folders()


def test_the_thread_starts_and_stops(store, home, reading):
    from nearby_homes import soon
    f = searcher(store, home, reader=Reading())
    f.switch(True)
    f.indexer.wake.set()
    try:
        soon(lambda: f.indexer.state == "ready", 60)
        assert f.index.count() == 10
    finally:
        f.stop()
    assert not f.indexer.thread.is_alive()
    f.index.close()


LOOK_ALIKES = """find my keys|where is the red mug|where's my phone|find the drill|find Fame's number|find a video about cats|find my glasses|where did I put the remote
find a recipe for moussaka|show me the kitchen|take a picture of me|take a photo|what's in this picture|where is the picture|show me a picture of a cat
show me my documents|open my documents folder|open the rental agreement file|send the report file to Fame|where's my nail file|find the model number
find a sound|make a sound|play the sound of rain|find me a model train|what material is this|where is the material for the dress
what's the texture of this|find the camera picture|read me this document|what does this paper say|scan this document|find my wallet
search for cheap flights|look for a new job|where is the nearest pharmacy|find my car|copy that|paste that|type paste the link
did you copy that|what did I say before that|send the link to Fame|copy this file to Fame|forget that|delete the last one|turn off the light|open Blender""".replace("\n", "|").split("|")


@pytest.mark.parametrize("words", LOOK_ALIKES)
def test_look_alikes(words):
    said = normalise(words)
    assert not [f.__name__ for p, f in searching.EARLY if p.fullmatch(said)], words


MEANT = """find the PDF about my rent|where's that document about the tax return|find the photo with the red car|photos of the beach from last summer
find my rent pdf|where did I put the PDF about the car insurance|find the file that says KX7Q2M|find the excel file about the budget from 2024
where's that mossy stone texture|find a sound of footsteps in my projects|which project has the cheese model|find the cheese 3d model|do I have a wood texture
open it|show it in the folder|the second one|open the second one|paste the link I copied this morning|what did I copy before that
paste the address I copied yesterday|find what I copied about the printer|keep what I copy|switch on file search|switch off file search""".replace("\n", "|").split("|")


@pytest.mark.parametrize("words", MEANT)
def test_said_in_several_ways(words):
    said = normalise(words)
    assert [f.__name__ for p, f in searching.EARLY if p.fullmatch(said)], words


@pytest.mark.skipif(bool(models.missing(("meaning", "picture-words", "embedder"))), reason="the models aren't here")
def test_the_real_models(store, home, reading, tmp_path):
    for one in (home / "Documents").glob("*.*"):
        one.unlink()
    write(home / "Documents/rental agreement.txt", "RENTAL AGREEMENT. This agreement is made between the landlord and the tenant. The landlord lets the flat on the second "
          "floor to the tenant for use as a home, for three years. The monthly rent is 450 euros, payable on the first of each month.")
    write(home / "Documents/misthotirio.txt", "ΙΔΙΩΤΙΚΟ ΣΥΜΦΩΝΗΤΙΚΟ ΜΙΣΘΩΣΗΣ ΚΑΤΟΙΚΙΑΣ. Στη Θεσσαλονίκη σήμερα, μεταξύ του εκμισθωτή και του μισθωτή συμφωνήθηκαν τα εξής. "
          "Ο εκμισθωτής εκμισθώνει διαμέρισμα 75 τετραγωνικών στον δεύτερο όροφο, για να χρησιμοποιηθεί ως κατοικία. Η μίσθωση διαρκεί τρία έτη. "
          "Το μηνιαίο μίσθωμα ορίζεται σε 420 ευρώ και καταβάλλεται τις πρώτες πέντε ημέρες κάθε μήνα. Ο μισθωτής κατέβαλε εγγύηση δύο μισθωμάτων.")
    write(home / "Documents/washing.txt", "Installation and user manual. Front loading washing machine, 9 kg. Remove the transport bolts before first use.")
    write(home / "Documents/moussaka.txt", "Grandma's moussaka. Aubergines, potatoes, minced beef, tomatoes, bechamel.")
    f = searcher(store, home, reader=reading)
    f.models = f.indexer.models = meaning.Models()
    assert f.indexer.pass_()
    assert names(f.search("my rental agreement"))[0] == "rental agreement.txt"
    # Greek scores lower, and may be only among the closest that the page shows
    assert "misthotirio.txt" in names(f.search("το συμβόλαιο ενοικίου του σπιτιού", enough=ENOUGH - 0.04))
    assert names(f.search("οδηγίες για το πλυντήριο"))[0] == "washing.txt"
    assert f.search("my boat licence") == []
    assert names(f.search("a plain red picture", "photo"))[:1] == ["IMG_20250714_101500.jpg"]
    f.index.close()


def test_the_page_finds_files(web, indexed):  # noqa: F811
    web.a.tools.files = indexed
    there = ok(web("GET", "/api/files"))
    assert there["on"] and there["count"] == 10 and there["bytes"] > 0 and there["folders"] and there["results"] == []
    found = ok(web.post("/api/files/find", {"words": "car insurance", "kind": "doc"}))
    assert found["sure"] and found["results"][0]["name"] == "scan0012" and not found["results"][0]["picture"]
    number = found["results"][0]["id"]
    ok(web.post("/api/files/open", {"id": number}))
    assert indexed.computer.opened[-1].endswith("scan0012.txt")
    photo = ok(web.post("/api/files/find", {"words": "a red thing", "kind": "photo"}))["results"][0]
    status, body = web("GET", f"/files/picture?id={photo['id']}")
    assert status == 200 and body[:2] == b"\xff\xd8"
    for bad in ("../../x", number, 10 ** 6):
        assert web("GET", f"/files/picture?id={bad}")[1] == b""
    assert web.post("/api/files/find", {"words": "x", "kind": "everything"})[0] == 400
    assert web.post("/api/files/folder", {"folder": "nowhere"})[0] == 409
    assert web.post("/api/files/open", {"id": 10 ** 6})[0] == 409
    ok(web.post("/api/files/switch", {"on": False}))
    assert not indexed.index.file.exists() and web.post("/api/files/find", {"words": "x", "kind": "doc"})[0] == 409


def test_a_code_is_found_and_greek_helps(indexed, home):
    write(home / "Documents/booking.txt", "Your flight. Booking reference KX7Q2M.")
    write(home / "Documents/other.txt", "Something else altogether.")
    indexed.indexer.pass_()
    assert names(indexed.search("kx7q2m")) == ["booking.txt"]
    assert names(indexed.search("kx7q2n")) == []
    assert "scan0012.txt" in names(indexed.search("something unknown", also="η ασφάλεια αυτοκινήτου"))


def test_the_guides_examples_are_understood():
    guide = Path(__file__).parent.parent.joinpath("docs/searching.md").read_text("utf-8")
    said = [line[2:] for line in guide.splitlines() if line.startswith("> ")]
    assert len(said) > 20
    for words in said:
        assert [f for p, f in searching.EARLY if p.fullmatch(normalise(words))], words


def test_the_guides_examples_reach_these_sentences(cheddar, indexed):
    """Nothing that comes before takes them: each is answered by this part."""
    cheddar.tools.files, cheddar.tools.copied = indexed, history(indexed.store)
    cheddar.tools.show = lambda page: None
    indexed.start = indexed.stop = lambda: None
    heard = []

    def spied(function):
        def spy(*args, **more):
            heard.append(function)
            return function(*args, **more)
        return spy
    ours = [f for _, f in searching.EARLY]
    saved = list(searching.ROUTES)
    searching.ROUTES[:] = [(p, spied(f) if f in ours else f) for p, f in saved]
    try:
        guide = Path(__file__).parent.parent.joinpath("docs/searching.md").read_text("utf-8")
        for words in (line[2:] for line in guide.splitlines() if line.startswith("> ")):
            heard.clear()
            indexed.store.set_state("file search", True)
            indexed.store.set_state("copy history", True)
            indexed.search("cheese", "asset")
            cheddar.pending = None
            cheddar.handle(words)
            assert heard, words
    finally:
        searching.ROUTES[:] = saved


def test_game_names_are_not_taken_for_secrets_and_a_broken_texture_keeps_its_name(store, home, reading):
    game = home / "Documents/Cheese Game/Assets"
    write(game / "Keys/secret_door.fbx", "x")
    write(game / "Textures/cheese_rind.png", "not a picture")
    f = searcher(store, home, reader=reading)
    f.indexer.pass_()
    assert names(f.search("secret door", "asset")) == ["secret_door.fbx"]
    assert "cheese_rind.png" in names(f.search("cheese rind", "asset"))
    f.index.close()


def test_a_long_line_is_not_cut_off():
    from cheddar.indexer import pieces_of
    assert "the end" in pieces_of("word " * 700 + "the end")[-1]


def test_nothing_is_kept_of_a_file_that_was_cut_off(store, home):
    f = searcher(store, home)

    def cut(path, picture=True):
        f.indexer.stopping.set()
        raise ValueError("stopped")
    f.indexer.read = cut
    f.indexer.one(str(home / "Documents/notes.md"), 1, 1, "doc", "", "")
    assert f.index.count() == 0


@pytest.mark.skipif(not pc.WINDOWS, reason="needs Windows")
def test_windows_hidden_and_cloud_files_are_not_read(home):
    import ctypes
    for name, flag in (("hidden.txt", 0x2), ("system.txt", 0x4), ("online only.txt", 0x1000)):
        write(home / "Documents" / name, "x")
        assert ctypes.windll.kernel32.SetFileAttributesW(str(home / "Documents" / name), flag)
    found = [Path(path).name for path, *_ in gather.walk(home / "Documents")]
    assert "rental_agreement.txt" in found and not {"hidden.txt", "system.txt", "online only.txt"} & set(found)


def test_words_out_of_every_kind_of_document(tmp_path):
    from cheddar.pdf import Pdf
    page = Pdf("x")
    page.page()
    page.text(40, 40, "Booking ΔΕΗ reference")
    (tmp_path / "a.pdf").write_bytes(page.bytes())

    def packed(name, **parts):
        with zipfile.ZipFile(tmp_path / name, "w") as z:
            for part, xml in parts.items():
                z.writestr(part.replace("__", "/") + ".xml", xml)
    packed("a.docx", word__document="<d><body><p><r><t>Booking ΔΕΗ reference</t></r></p></body></d>")
    packed("a.pptx", ppt__slides__slide1="<s><p><r><t>Booking ΔΕΗ reference</t></r></p></s>")
    packed("a.xlsx", xl__sharedStrings="<sst><si><t>Booking ΔΕΗ reference</t></si></sst>")
    packed("a.odt", content="<office:document-content xmlns:office='o'><office:body><p>Booking ΔΕΗ reference</p></office:body></office:document-content>")
    (tmp_path / "a.rtf").write_bytes(rb"{\rtf1\ansi\ansicpg1253 Booking \'c4\'c5\'c7 reference\par}")
    (tmp_path / "a.txt").write_bytes("Booking ΔΕΗ reference".encode("cp1253"))
    (tmp_path / "a.html").write_text("<style>no</style><p>Booking ΔΕΗ reference</p>", encoding="utf-8")
    for file in sorted(tmp_path.glob("a.*")):
        if file.suffix == ".pdf" and not importlib.util.find_spec("pypdf"):
            continue
        found = contents.words(file)
        assert "Booking" in found and "reference" in found and ("ΔΕΗ" in found or file.suffix == ".txt"), (file.name, found)
        assert "no" not in found.split()


def test_what_i_copied_is_not_sent_to_be_translated(copying, store, monkeypatch):
    from types import SimpleNamespace

    from cheddar import greek
    asked = []
    copying.brain = SimpleNamespace(available=True, translate=lambda words, *_: asked.append(words) or "ναι")
    copying.tools.copied.keep("the printer is on the second floor")
    store.set_state("language", "el")
    monkeypatch.setattr(greek, "to_english", lambda *_: "what did i copy")
    assert copying.handle("τι αντέγραψα").text == "The printer is on the second floor." and asked == []
