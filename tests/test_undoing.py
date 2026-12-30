"""Earlier versions of files, and sorting photos: with real files, real pictures that are made up here, and a clock of its own."""

import os
import stat
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
import pytest
from conftest import voice
from test_api import ok
from test_records import web  # noqa: F401  (a fixture)

from cheddar import CheddarError, computer, pc, photolook, photosort, recycle, tools, undoing, versions
from cheddar.commands import Assistant
from cheddar.photosort import Sorter
from cheddar.versions import Versions

DAY = 86400


class Computer:
    """A computer whose folders lie where the test says."""

    def __init__(self, root):
        self.root, self.shown = root, []

    def folder(self, name):
        found = self.root / name.replace("my ", "").strip().capitalize()
        return found if found.is_dir() else None

    def unity_projects(self):
        return []

    def idle(self):
        return 3600.0

    def show(self, path):
        self.shown.append(path)


@pytest.fixture
def home(tmp_path):
    for name in ("Documents", "Desktop", "Pictures"):
        (tmp_path / "home" / name).mkdir(parents=True)
    return (tmp_path / "home").resolve()


def today(hour, minute=0):
    return datetime(2026, 11, 24, hour, minute).timestamp()


class Clock:
    now = today(14)

    def __call__(self):
        return self.now


def put(path, words, at):
    """Write a file and give it the date it would have had then."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(words.encode() if isinstance(words, str) else words)
    os.utime(path, (at, at))
    return path


@pytest.fixture
def kept(store, home):
    """Versions of the test's own folders, without the thread: `kept.look()` is one walk."""
    v = Versions(store, Computer(home), clock=Clock())
    store.set_state("undo folders", [str(home / "Documents")])
    store.set_state("undo on", True)

    def look():
        assert v.pass_()
    v.look = look
    yield v
    v.stop()


def words_of(v, path):
    file = next(f for f in v.all() if f.path == str(path))
    return [v.read(x.sha).decode() for x in v.versions(file.id)]


def test_changes_are_kept_and_come_back(kept, home):
    essay = put(home / "Documents" / "Uni" / "essay.txt", "one\ntwo\n", today(9) - DAY)
    kept.look()
    put(essay, "one\ntwo\nthree\n", today(9, 12))
    kept.look()
    put(essay, "ruined", today(13))
    kept.look()
    kept.look()         # nothing changed, so nothing more is kept
    assert words_of(kept, essay) == ["one\ntwo\n", "one\ntwo\nthree\n", "ruined"]
    [(file, what, at, lines, _)] = kept.changed(today(0), today(14))
    assert (file.name, what, at, lines) == ("essay.txt", "changed", today(13), 2)

    morning = kept.pick(file, today(5), today(12))
    assert kept.read(morning.sha) == b"one\ntwo\nthree\n" and morning.at == today(9, 12)
    kept.restore(morning.id)
    assert essay.read_text() == "one\ntwo\nthree\n"
    assert kept.undo().name == "essay.txt" and essay.read_text() == "ruined"
    with pytest.raises(CheddarError, match="nothing to undo"):
        kept.undo()
    assert not list((home / "Documents").rglob("*.part"))


def test_a_deleted_file(kept, home):
    notes = put(home / "Documents" / "Σημειώσεις" / "ψώνια.txt", "γάλα", today(9))
    kept.look()
    notes.unlink()
    notes.parent.rmdir()
    kept.look()
    [(file, what, *_)] = kept.changed(today(0), today(14, 1))
    assert what == "deleted" and kept.named("ψωνια")[0].id == file.id      # without the accent, too
    version = kept.pick(file)
    kept.restore(version.id)
    assert notes.read_text(encoding="utf-8") == "γάλα"
    kept.undo()
    assert not notes.exists()
    kept.restore(version.id)        # its copy stayed
    assert notes.exists()


def test_a_new_name(kept, home):
    old = put(home / "Documents" / "draft.txt", "the same words", today(9) - DAY)
    kept.look()
    old.rename(old.with_name("final.txt"))
    kept.look()
    [(file, what, _, _, was)] = kept.changed(today(0), today(15))
    assert (file.name, what, was) == ("final.txt", "renamed", "draft.txt")
    assert len(list((kept.folder / "objects").glob("*/*"))) == 1        # the same content is kept once
    assert kept.named("draft.txt")[0].gone


def test_a_new_file_is_new_only_after_the_first_walk(kept, home):
    put(home / "Documents" / "old.txt", "written this morning", today(8))
    kept.look()
    put(home / "Documents" / "born.txt", "new", today(13))
    kept.look()
    assert {(f.name, what) for f, what, *_ in kept.changed(today(0), today(15))} == {("old.txt", "changed"), ("born.txt", "new")}


def test_two_writes_in_the_same_instant(kept, home):
    """The same size and the same date: a file that was written just before it was read is read again."""
    f = put(home / "Documents" / "a.txt", "aaaa", today(14) - 1)
    kept.look()
    put(f, "bbbb", today(14) - 1)
    kept.clock.now += 1
    kept.look()
    assert words_of(kept, f) == ["aaaa", "bbbb"]


def test_a_file_that_is_being_written_is_left_for_later(kept, home, monkeypatch):
    f = put(home / "Documents" / "a.txt", "half", today(9))
    real = os.stat
    sizes = iter([4, 5])

    def growing(path, **k):
        info = real(path, **k)
        if str(path).endswith("a.txt") and (size := next(sizes, None)):
            return os.stat_result((*info[:6], size, *info[7:]))
        return info
    monkeypatch.setattr(versions.os, "stat", growing)
    assert kept.capture(str(f)) is None and not kept.versions(1)


def test_a_crash_in_the_middle(kept, home, monkeypatch, store):
    f = put(home / "Documents" / "a.txt", "first " * 100, today(9))
    kept.look()
    put(f, "second " * 100, today(10))

    def crash(*_):
        raise KeyboardInterrupt     # the power goes out while the copy is put in its place
    monkeypatch.setattr(versions.os, "replace", crash)
    monkeypatch.setattr(versions.Path, "unlink", lambda *a, **k: None)
    with pytest.raises(KeyboardInterrupt):
        kept.capture(str(f))
    monkeypatch.undo()
    assert list((kept.folder / "objects").rglob("*.part"))
    kept.stop()
    again = Versions(store, kept.computer, clock=kept.clock)
    assert [again.read(v.sha) for v in again.versions(1)] == [b"first " * 100]
    assert not list((again.folder / "objects").rglob("*.part"))
    assert again.pass_() and len(again.versions(1)) == 2
    again.stop()


def test_a_damaged_copy_is_never_given_back(kept, home):
    f = put(home / "Documents" / "a.txt", "good words " * 50, today(9))
    kept.look()
    put(f, "new", today(10))
    kept.look()
    first = kept.versions(1)[0]
    blob = kept._blob(first.sha)
    blob.write_bytes(blob.read_bytes()[:-3])
    with pytest.raises(CheddarError, match="damaged"):
        kept.restore(first.id)
    assert f.read_text() == "new"


def test_a_file_that_is_open_or_read_only(kept, home, monkeypatch):
    f = put(home / "Documents" / "essay.docx", "old", today(9))
    kept.look()
    put(f, "new", today(10))
    kept.look()
    first = kept.versions(1)[0]

    def locked(*_):
        raise PermissionError
    monkeypatch.setattr(versions.os, "replace", locked)
    monkeypatch.setattr(versions.Versions, "_keep_blob", lambda *a: True)
    with pytest.raises(CheddarError, match="open in a program"):
        kept.restore(first.id)
    monkeypatch.undo()
    assert f.read_text() == "new" and not list(f.parent.glob(".cheddar*"))
    os.chmod(f, 0o400)
    with pytest.raises(CheddarError, match="read only"):
        kept.restore(first.id)
    os.chmod(f, 0o600)


def test_what_is_never_copied(kept, home, monkeypatch):
    docs = home / "Documents"
    for name in ("node_modules/x.js", ".git/config", "Temp/t.txt", "Library/l.txt", "~$essay.docx", "my passwords.txt", "part.tmp", "game/ProjectSettings/p.asset"):
        put(docs / name, "x", today(9))
    put(docs / "game" / "Library" / "cache.bin", "x", today(9))
    put(docs / "game" / "Assets" / "windows" / "door.cs", "x", today(9))      # in a game, any folder may be an asset's
    monkeypatch.setattr(versions, "LARGE", 100)
    put(docs / "film.mp4", "x" * 101, today(9))
    outside = put(home / "elsewhere" / "secret.txt", "x", today(9))
    if not pc.WINDOWS:
        os.symlink(outside.parent, docs / "link")
        os.symlink(outside, docs / "shortcut.txt")
    kept.look()
    assert sorted(Path(f.path).relative_to(docs).as_posix() for f in kept.all()) == ["game/Assets/windows/door.cs", "game/ProjectSettings/p.asset"]


def test_a_cloud_file_that_is_only_online(monkeypatch, tmp_path):
    put(tmp_path / "online.docx", "x", today(9))
    real = os.scandir

    class Online:
        def __init__(self, entry):
            self.entry, self.name, self.path = entry, entry.name, entry.path

        def stat(self, **k):
            info = self.entry.stat(**k)
            return type("Info", (), {"st_mode": info.st_mode, "st_size": info.st_size, "st_mtime_ns": info.st_mtime_ns, "st_file_attributes": 0x400000})()

        def is_dir(self, **k):
            return False

    class Listing(list):
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass
    monkeypatch.setattr(versions.os, "scandir", lambda p: Listing(Online(e) for e in real(p)))
    assert not list(versions.walk([str(tmp_path)], lambda: False, ""))


def test_two_weeks_and_the_limit(kept, home, store):
    f = put(home / "Documents" / "a.bin", os.urandom(1000), today(9) - 30 * DAY)
    kept.clock.now = today(9) - 30 * DAY
    kept.look()
    for days in (20, 10, 1):
        kept.clock.now = today(9) - days * DAY
        put(f, os.urandom(1000), kept.clock.now - 10)
        kept.look()
    for hour in (10, 11):
        kept.clock.now = today(hour)
        put(f, os.urandom(1000), today(hour) - 10)
        kept.look()
    ages = [round((today(14) - v.at) / DAY) for v in kept.versions(1)]
    # pruned at today 11: what stopped being current more than 14 days ago is gone, the one that was current until 10 days ago stays
    assert ages == [20, 10, 1, 0, 0]
    kept.clock.now = today(14)
    store.set_state("undo limit", 3000e-9)        # room for three
    kept.prune()
    left = kept.versions(1)
    assert len(left) == 3 and kept.used() <= 3000
    assert [round((today(14) - v.at) / DAY) for v in left][0] == 1, "the one from before today stays, so that today can be undone"
    store.set_state("undo limit", 1500e-9)        # room for one: still never the only way back from today
    kept.prune()
    assert len(kept.versions(1)) == 2
    put(home / "Documents" / "b.bin", os.urandom(1000), today(13))
    kept.look()
    assert kept.full and [Path(x.path).name for x in kept.all() if kept.versions(x.id)] == ["a.bin"]
    assert len(list((kept.folder / "objects").glob("*/*"))) == 2


def test_long_paths_and_greek_names(kept, home):
    deep = home / "Documents"
    for _ in range(6):
        deep = deep / ("φάκελος με μεγάλο όνομα " * 2).strip()
    f = deep / "αναφορά.txt"
    from cheddar.longpaths import long
    os.makedirs(long(deep), exist_ok=True)
    with open(long(f), "w", encoding="utf-8") as out:
        out.write("παλιό")
    kept.look()
    with open(long(f), "w", encoding="utf-8") as out:
        out.write("καινούριο")
    kept.look()
    file = kept.named("αναφορα")[0]
    kept.restore(kept.versions(file.id)[0].id)
    with open(long(f), encoding="utf-8") as back:
        assert back.read() == "παλιό"


def test_folders_and_forgetting(kept, home, store):
    with pytest.raises(CheddarError, match="whole drive"):
        kept.add_folder(os.path.abspath(os.sep))
    with pytest.raises(CheddarError, match="my own folder"):
        kept.add_folder(str(store.folder))
    with pytest.raises(CheddarError):
        kept.add_folder("relative")
    put(home / "Documents" / "a.txt", "words", today(9))
    put(home / "Desktop" / "b.txt", "other words", today(9))
    kept.add_folder(str(home / "Desktop"))
    kept.look()
    assert kept.count() == 2
    kept.remove_folder(str(home / "Desktop"))
    assert kept.count() == 1 and len(list((kept.folder / "objects").glob("*/*"))) == 1
    kept.stop()
    kept.clear()
    assert not kept.folder.exists() and (home / "Documents" / "a.txt").exists()
    assert "versions" in computer.STAYS


def test_opening_a_copy_starts_nothing(kept, home):
    script = put(home / "Documents" / "run.bat", "del everything", today(9))
    binary = put(home / "Documents" / "tool.exe", b"MZ\0\0\0", today(9))
    kept.look()
    ids = {f.name: kept.versions(f.id)[0].id for f in kept.all()}
    copy = Path(kept.open_copy(ids[script.name]))
    assert copy.suffix == ".txt" and copy.read_text() == "del everything" and not copy.stat().st_mode & stat.S_IWUSR
    with pytest.raises(CheddarError, match="could start something"):
        kept.open_copy(ids[binary.name])
    kept.stop()
    kept.clear()        # a read-only file goes too
    assert not kept.folder.exists()


def test_the_thread(store, home):
    v = Versions(store, Computer(home))
    put(home / "Documents" / "a.txt", "words", time.time() - 100)
    store.set_state("undo folders", [str(home / "Documents")])
    v.start()
    assert v.thread is None, "off until switched on"
    v.switch(True)
    until(lambda: v.count() == 1 and v.state == "ready")
    v.stop()
    assert not v.thread.is_alive()
    again = Versions(store, Computer(home))         # after a restart
    assert again.on and again.count() == 1 and again.folders() == [str(home / "Documents")]
    again.switch(False)
    assert again.count() == 1, "switching off keeps what there is"
    again.stop()


def test_ghost_mode_and_games(kept, home, store):
    f = put(home / "Documents" / "a.txt", "one", today(9))
    kept.look()
    store.ghost = True
    put(f, "two", today(10))
    assert not kept.pass_() and len(kept.versions(1)) == 1
    with pytest.raises(CheddarError, match="Ghost"):
        kept.restore(kept.versions(1)[0].id)
    store.ghost = False
    kept.playing = lambda: True
    kept.step()
    assert kept.state == "resting" and len(kept.versions(1)) == 1
    kept.playing = lambda: False
    kept.wake.set()
    kept.step()
    assert len(kept.versions(1)) == 2


def until(condition):
    end = time.monotonic() + 30
    while not condition():
        assert time.monotonic() < end
        time.sleep(0.01)


# -- by voice ----------------------------------------------------------------------------------------------------------------


@pytest.fixture
def able(store, home):
    a = Assistant(store)
    a.shown, a.said = [], []
    k = tools.Kit(lambda w, quiet=False: a.said.append(w), lambda w, page="": None, lambda: None, a.shown.append, a.said.append, lambda: False, lambda: False)
    parts = undoing.add(a, k)
    computer_ = Computer(home)
    a.tools.versions.computer = a.tools.sorter.computer = computer_
    a.tools.versions.idle = lambda: 3600.0
    a.tools.versions.clock = Clock()
    yield a
    for part in parts:
        part.stop()


def switched_on(a, home):
    a.store.set_state("undo folders", [str(home / "Documents")])
    a.store.set_state("undo on", True)


def test_the_whole_way_by_voice(able, home):
    switched_on(able, home)
    v = able.tools.versions
    essay = put(home / "Documents" / "essay.docx", "good", today(9, 12))
    v.pass_()
    put(essay, "bad", today(13))
    v.pass_()
    for said in ("bring back essay.docx as it was this morning", "bring essay dot docx back", "restore my essay.docx", "bring back the old version of essay",
                 "undo my changes to essay.docx", "get back essay.docx from this morning", "can you bring back essay.docx the way it was at 10",
                 "revert essay.docx to this morning", "put essay.docx back how it was 3 hours ago", "restore essay from 12:00"):
        assert able.handle(said).text == "Bring back essay.docx from 09:12? The one now is kept.", said
        assert able.handle("no").text == "Okay, I left it." and essay.read_text() == "bad"
    able.handle("bring back essay.docx")
    assert able.handle("yes").text == "Done." and essay.read_text() == "good"
    assert able.handle("bring back essay.docx as it was at 10").text == "essay.docx is already as it was then."
    assert able.handle("undo that").text == "essay.docx is as it was before." and essay.read_text() == "bad"
    assert able.handle("bring back essay.docx as it was last week").text == "My oldest copy of essay.docx is from 09:12."
    assert able.handle("bring back nothing.txt").text == "I have no copy of that one."


def test_what_did_i_change(able, home):
    switched_on(able, home)
    v = able.tools.versions
    notes = put(home / "Documents" / "notes.txt", "a\n", today(9) - DAY)
    v.pass_()
    put(notes, "a\nb\n", today(10))
    v.pass_()
    for said in ("what did I change today", "which files did I edit", "what files have changed today", "show me what I changed", "what did I work on today"):
        reply = able.handle(said)
        assert reply.text == "notes.txt at 10:00, 1 line." and reply.private, said
    assert able.handle("undo my day").text == "You changed 1 file today. Pick on the screen what to bring back."
    assert able.shown[-1] == "tools#file-history"
    assert able.handle("show me the versions of notes.txt").text == "I have 2 versions of notes.txt, from 10:00 and yesterday at 09:00."
    assert able.handle("what did I change yesterday").text == "I see no changed files yesterday."


def test_switching_on_and_off(able, home):
    assert able.handle("what did I change today").text == undoing.OFF
    assert able.handle("bring back essay.docx").text == undoing.OFF
    reply = able.handle("keep old versions of my files").text
    assert reply == "Okay, I'll keep old versions of the files in Documents and Desktop."
    put(home / "Documents" / "a.txt", "x", time.time() - 50)
    able.tools.versions.soon()
    until(lambda: able.tools.versions.count())
    assert able.handle("turn off file history").text == "I stopped. Delete the old versions too?"
    assert able.handle("no").text == "Okay, I kept them." and able.tools.versions.count() == 1
    assert able.handle("turn file history on").text.startswith("Okay")
    assert able.handle("delete the old versions").text == "Delete every old version I kept? Your files stay."
    cleared, clear = [], able.tools.versions.clear
    able.tools.versions.clear = lambda: (clear(), cleared.append(1))
    assert able.handle("yes").text == "Deleted." and cleared      # it is still on, so it may have begun anew by now


def test_a_stranger_and_forgetting(able, home, store):
    switched_on(able, home)
    put(home / "Documents" / "a.txt", "x", today(9))
    able.tools.versions.pass_()
    store.enroll("owner", "bypass", [1.0, 0.0])
    stranger = voice(seed=5)
    for said in ("bring back a.txt", "delete the old versions", "keep old versions of my files", "delete the duplicate photos", "what did i change today", "sort my photos"):
        reply = able.handle(said, stranger).text
        assert "a.txt" not in reply and able.pending is None and ("won't" in reply or "owner" in reply.lower() or "only" in reply.lower()), (said, reply)
    undoing.forget(able)
    assert able.tools.versions.count() == 0 and (home / "Documents" / "a.txt").exists()


OTHERS = ["bring back my keys", "what changed since this morning", "what changed", "undo that", "undo it", "put everything back", "bring back the music",
          "what did i do today", "sort my downloads", "clean up my pictures folder", "find photos of my dog", "delete the note about the photos", "restore the volume",
          "bring me back to the call", "go back to 5 pm", "turn off the lights", "what did i say", "go back to the last song", "put back the lid", "find my passport",
          "put the keys back", "set the volume to 30", "restore the volume to 5", "bring it back", "go back to 5 pm", "bring back the keys from yesterday",
          "restore my memory", "bring back my memory", "get my memory back", "restore the backup", "bring back the safe copy"]


@pytest.mark.parametrize("said", OTHERS)
def test_other_sentences_stay_what_they_were(able, home, said):
    switched_on(able, home)
    for name in ("car keys.txt", "memory.txt", "backup.zip"):
        put(home / "Documents" / name, "x", today(9))
    able.tools.versions.pass_()
    for pattern, function in undoing.EARLY:
        match = pattern.fullmatch(said)
        if match:
            able._said = said
            assert function(able, None, **match.groupdict()) is None, function.__name__


def test_without_the_part(cheddar):
    assert cheddar.handle("sort my photos").text == "I can't do that in this mode."


# -- photos ------------------------------------------------------------------------------------------------------------------


def noise(rng, h, w, scale):
    return cv2.resize(rng.random((max(2, h // scale), max(2, w // scale))).astype(np.float32), (w, h), interpolation=cv2.INTER_CUBIC)


def scene(seed, h=600, w=800):
    """A made-up picture: a wall, textured ground, shapes and writing."""
    rng = np.random.default_rng(seed)
    img = (np.zeros((h, w, 3), np.float32) + rng.integers(60, 200, 3)) * (0.7 + 0.6 * noise(rng, h, w, 200))[..., None]
    horizon = int(h * rng.uniform(0.3, 0.6))
    img[horizon:] = (np.zeros(3) + rng.integers(30, 180, 3)) * (0.5 + sum(noise(rng, h - horizon, w, s) * a for s, a in ((40, .5), (8, .3), (2, .2))))[..., None]
    img = np.clip(img, 0, 255).astype(np.uint8)
    for _ in range(18):
        colour = [int(v) for v in rng.integers(0, 255, 3)]
        x, y, kind = int(rng.integers(0, w)), int(rng.integers(0, h)), rng.integers(0, 3)
        if kind == 0:
            cv2.rectangle(img, (x, y), (x + int(rng.integers(20, 150)), y + int(rng.integers(20, 150))), colour, -1, cv2.LINE_AA)
        elif kind == 1:
            cv2.circle(img, (x, y), int(rng.integers(10, 60)), colour, -1, cv2.LINE_AA)
        else:
            cv2.putText(img, "".join(chr(int(c)) for c in rng.integers(65, 90, 6)), (x, y), 0, float(rng.uniform(.7, 2)), colour, 2, cv2.LINE_AA)
    return np.clip(img + rng.normal(0, 2, img.shape), 0, 255).astype(np.uint8)


def shaken(img, length, angle):
    k = np.zeros((length, length), np.float32)
    k[length // 2] = 1
    k = cv2.warpAffine(k, cv2.getRotationMatrix2D((length / 2 - .5, length / 2 - .5), angle, 1), (length, length))
    return cv2.filter2D(img, -1, k / k.sum())


def soft(img, sigma):
    return cv2.GaussianBlur(img, (0, 0), sigma)


def grey(img):
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


def test_blurry_or_not():
    for seed in range(8):
        picture = scene(seed)
        sharp = photolook.sharpness(grey(picture))
        assert sharp > photolook.BLURRY, seed
        assert photolook.sharpness(grey(soft(picture, 3))) < photolook.BLURRY, seed
        assert photolook.sharpness(grey(shaken(picture, 15, seed * 23))) < photolook.BLURRY, seed
        # a sharp thing before a soft background, and a sharp picture in the dark
        mask = np.zeros(picture.shape[:2], np.uint8)
        cv2.ellipse(mask, (400, 300), (110, 150), 0, 0, 360, 255, -1)
        portrait = np.where(mask[..., None] > 0, scene(seed + 100), soft(picture, 8))
        assert photolook.sharpness(grey(portrait)) > photolook.BLURRY, seed
        dim = np.clip(picture * 0.3 + np.random.default_rng(seed).normal(0, 4, picture.shape), 0, 255).astype(np.uint8)
        found = photolook.sharpness(grey(dim))
        assert found is None or found > photolook.BLURRY, seed
    assert photolook.sharpness(np.full((300, 300), 128, np.uint8)) is None


def saved(path, img, quality=95, at=None, camera=""):
    ok_, data = cv2.imencode(path.suffix, img, [cv2.IMWRITE_JPEG_QUALITY, quality] if path.suffix == ".jpg" else [])
    data = data.tobytes()
    if camera:      # a comment in the file that holds the camera's date, as its EXIF would
        note = camera.encode() + b"\0"
        data = data[:2] + b"\xff\xfe" + (len(note) + 2).to_bytes(2, "big") + note + data[2:]
    path.write_bytes(data)
    if at:
        os.utime(path, (at, at))
    return path


@pytest.fixture
def sorted_folder(store, home):
    """A folder of made-up photos with one of each sort of thing."""
    pictures = home / "Pictures"
    (pictures / "2024").mkdir()
    a, b = scene(1), scene(2)
    saved(pictures / "beach.jpg", a, camera="2024:06:01 12:00:00")
    (pictures / "2024" / "beach (2).jpg").write_bytes((pictures / "beach.jpg").read_bytes())      # an exact copy
    saved(pictures / "beach-small.jpg", cv2.resize(a, None, fx=.5, fy=.5, interpolation=cv2.INTER_AREA), 60)
    saved(pictures / "burst1.jpg", b, camera="2024:06:02 09:00:00")
    moved = cv2.warpAffine(b, np.float32([[1, 0, 9], [0, 1, 6]]), (800, 600), borderMode=cv2.BORDER_REFLECT)
    saved(pictures / "burst2.jpg", moved, camera="2024:06:02 09:00:01")
    saved(pictures / "shaky.jpg", shaken(scene(3), 17, 40))
    saved(pictures / "pocket.jpg", np.full((600, 800, 3), 6, np.uint8))
    saved(pictures / "wall.png", np.full((600, 800, 3), 180, np.uint8))
    saved(pictures / "Screenshot 2024-01-01.png", scene(4), at=datetime(2024, 1, 1).timestamp())
    saved(pictures / "other.jpg", scene(5))
    (pictures / "IMG_1.HEIC").write_bytes(b"a format that can't be read")
    (pictures / "IMG_1.MOV").write_bytes(b"its moving part")
    (pictures / "IMG_1 copy.HEIC").write_bytes(b"a format that can't be read")
    saved(pictures / "raw.jpg", scene(6))
    (pictures / "raw.CR2").write_bytes(b"the raw file")
    (pictures / recycle.ASIDE).mkdir()
    saved(pictures / recycle.ASIDE / "gone.jpg", a)
    told = []
    s = Sorter(store, Computer(home), told.append)
    s.told = told
    s.begin(s.folder_named(None))
    s.thread.join(60)
    s.pictures = pictures
    yield s
    s.stop()


def names(s, group):
    return [os.path.basename(p["path"]) for p in group["photos"]]


def test_what_is_found(sorted_folder, store):
    s = sorted_folder
    assert s.state == "done" and s.total == 13 and s.unread == 2
    same = {frozenset(names(s, g)): g for g in s.groups if g["kind"] == "same"}
    assert set(same) == {frozenset({"beach.jpg", "beach (2).jpg", "beach-small.jpg"}), frozenset({"burst1.jpg", "burst2.jpg"}),
                         frozenset({"IMG_1.HEIC", "IMG_1 copy.HEIC"})}
    beach = same[frozenset({"beach.jpg", "beach (2).jpg", "beach-small.jpg"})]
    assert names(s, beach)[0] == "beach.jpg" and beach["why"] == "it has the plainest name"
    ticked = {os.path.basename(s.get(i)["path"]) for i in s.ticked()[0]}
    assert ticked == {"beach (2).jpg", "IMG_1 copy.HEIC"}, "only exact copies are ticked, and the one with the video is kept"
    lists = {g["kind"]: names(s, g) for g in s.groups if g["kind"] != "same"}
    assert lists == {"blurry": ["shaky.jpg"], "dark": ["pocket.jpg"], "empty": ["wall.png"], "screenshots": ["Screenshot 2024-01-01.png"]}
    assert s.told == [f"{s.in_words()} Pick on the screen."]
    assert s.in_words() == ("I found 2 exact copies, 2 sets of look-alikes, 1 blurry, 1 very dark, 1 empty and 1 old screenshot. I couldn't read 2 of them.")
    assert not (store.folder / "photo-compare").exists(), "the small pictures are deleted when it is done"


def test_taking_them_away(sorted_folder, monkeypatch):
    monkeypatch.setattr(recycle, "_has_bin", lambda path: False)        # Windows' own is tried further down
    s, pictures = sorted_folder, sorted_folder.pictures
    ids = {os.path.basename(p["path"]): p["id"] for p in s.photos}
    with pytest.raises(CheddarError, match="out of date"):
        s.delete(s.number - 1, [ids["shaky.jpg"]])
    (pictures / "beach.jpg").rename(pictures / "moved.jpg")
    assert s.delete(s.number, [ids["beach (2).jpg"]]) == (0, f"are in a folder called {recycle.ASIDE}", 1), "the one that was kept is gone: the copy stays"
    (pictures / "moved.jpg").rename(pictures / "beach.jpg")
    gone, where, left = s.delete(s.number, [ids["beach (2).jpg"], ids["raw.jpg"] if "raw.jpg" in ids else ids["shaky.jpg"], 999])
    assert gone == 2 and left == 0
    assert (pictures / "beach.jpg").is_file() and not (pictures / "2024" / "beach (2).jpg").exists()
    assert (pictures / "2024" / recycle.ASIDE / "beach (2).jpg").is_file()
    assert (pictures / recycle.ASIDE / "raw.jpg").is_file() and (pictures / recycle.ASIDE / "raw.CR2").is_file(), "its raw file goes with it"
    assert not s.ticked()[0] or all("beach (2)" not in s.get(i)["path"] for i in s.ticked()[0])


def test_the_video_stays_while_a_photo_of_that_name_does(sorted_folder):
    s, pictures = sorted_folder, sorted_folder.pictures
    saved(pictures / "IMG_2.jpg", scene(8))
    saved(pictures / "IMG_2.png", scene(9))
    (pictures / "IMG_2.mov").write_bytes(b"video")
    s.begin(str(pictures))
    s.thread.join(60)
    jpg = next(p["id"] for p in s.photos if p["path"].endswith("IMG_2.jpg"))
    s.delete(s.number, [jpg])
    assert (pictures / "IMG_2.mov").is_file()


def test_when_the_kept_one_goes_another_is_kept(store, home):
    for name in ("a.jpg", "a (2).jpg", "a (3).jpg"):
        saved(home / "Pictures" / name, scene(1))
    s = Sorter(store, Computer(home))
    s.begin(str(home / "Pictures"))
    s.thread.join(60)
    keeper = s.groups[0]["photos"][0]
    assert os.path.basename(keeper["path"]) == "a.jpg" and len(s.ticked()[0]) == 2
    s.delete(s.number, [keeper["id"]])
    assert len(s.ticked()[0]) == 1, "of the two that are left, one stays"
    assert s.delete(s.number, s.ticked()[0])[0] == 1 and len(list((home / "Pictures").glob("*.jpg"))) == 1


def test_a_folder_taken_off_during_a_walk(kept, home, store):
    f = put(home / "Documents" / "a.txt", "x", today(9))
    store.set_state("undo folders", [])
    assert kept.capture(str(f)) is None and not kept.all()


def test_stopping_and_games(store, home):
    for n in range(4):
        saved(home / "Pictures" / f"{n}.jpg", scene(n))
    playing = [True]
    s = Sorter(store, Computer(home), playing=lambda: playing[0])
    s.begin(str(home / "Pictures"))
    assert s.busy()
    with pytest.raises(CheddarError, match="already"):
        s.begin(str(home / "Pictures"))
    s.stop()
    assert not s.busy() and not s.done_once
    with pytest.raises(CheddarError, match="can't find"):
        s.folder_named("nowhere")
    with pytest.raises(CheddarError, match="whole drive"):
        s.folder_named(os.path.abspath(os.sep))


def test_photos_by_voice(able, home):
    assert able.handle("delete the duplicate photos").text == "Say: sort my photos first."
    saved(home / "Pictures" / "a.jpg", scene(1))
    (home / "Pictures" / "b.jpg").write_bytes((home / "Pictures" / "a.jpg").read_bytes())
    for said in ("sort my photos", "find duplicate photos", "find blurry photos in my pictures", "clean up my photos", "go through my photo library",
                 "do I have any duplicate photos", "show me the blurry pictures"):
        assert able.handle(said).text == "I'm looking through them. I'll tell you when I'm done.", said
        able.tools.sorter.thread.join(60)
    assert able.shown[-1] == "tools#photo-sort" and able.said[-1] == "I found 1 exact copy. Pick on the screen."
    assert able.handle("how is the photo sorting going").text == "I found 1 exact copy."
    assert able.handle("delete the duplicate photos").text == "Remove 1 exact copy, 0 MB? One of each stays."
    assert able.handle("yes").text == f"Done. 1 copy is in a folder called {recycle.ASIDE}." or pc.WINDOWS
    assert len(list((home / "Pictures").glob("*.jpg"))) == 1
    assert able.handle("stop sorting my photos").text == "I'm not looking through photos."


def test_the_page(web, store, home):  # noqa: F811
    a = web.a
    k = tools.Kit(lambda w, quiet=False: None, None, lambda: None, lambda page: None, None, lambda: False, lambda: False)
    parts = undoing.add(a, k)
    v, s = a.tools.versions, a.tools.sorter
    shown = Computer(home)
    v.computer = s.computer = shown
    assert ok(web("GET", "/api/undo"))["state"] == "off"
    ok(web.post("/api/undo/switch", {"on": True}))
    f = put(home / "Documents" / "a.txt", "one\n", time.time() - 100)
    ok(web.post("/api/undo/folder", {"folder": str(home / "Documents")}))
    until(lambda: v.count() == 1)
    put(f, "two\n", time.time() - 50)
    v.soon()
    until(lambda: len(v.versions(v.all()[0].id)) == 2)
    got = ok(web("GET", "/api/undo?all=1"))
    assert got["rows"][0]["name"] == "a.txt" and got["bytes"] > 0 and str(home / "Documents") in got["folders"]
    assert ok(web("GET", "/api/undo?words=a.txt"))["rows"]
    rows = ok(web("GET", f"/api/undo/versions?id={got['rows'][0]['id']}"))["rows"]
    assert [r["current"] for r in rows] == [True, False]
    assert ok(web("GET", f"/api/undo/diff?id={rows[1]['id']}"))["lines"][-2:] == ["-one", "+two"]
    ok(web.post("/api/undo/open", {"id": rows[1]["id"]}))
    assert Path(shown.shown[-1]).read_text() == "one\n"
    assert ok(web.post("/api/undo/restore", {"id": rows[1]["id"]})) == {"name": "a.txt"} and f.read_text() == "one\n"
    for path, data in (("/api/undo/restore", {"id": "1"}), ("/api/undo/restore", {"id": 999}), ("/api/undo/folder", {}), ("/api/undo/limit", {"gb": 0}),
                       ("/api/photos/delete", {"ids": "all"}), ("/api/photos/delete", {"ids": [True], "number": 0}), ("/api/photos/scan", {"folder": "no such"})):
        status, body = web.post(path, data)
        assert status in (400, 409) and body["error"], path
    assert web("GET", "/api/undo/versions?id=zz")[0] == 404
    ok(web.post("/api/undo/limit", {"gb": 8}))
    assert v.limit == 8
    ok(web.post("/api/undo/clear", {}))

    saved(home / "Pictures" / "a.jpg", scene(1))
    (home / "Pictures" / "b.jpg").write_bytes((home / "Pictures" / "a.jpg").read_bytes())
    ok(web.post("/api/photos/scan", {"folder": ""}))
    s.thread.join(60)
    got = ok(web("GET", "/api/photos"))
    photos = got["groups"][0]["photos"]
    assert [p["tick"] for p in photos] == [False, True] and not got["busy"]
    status, small = web("GET", f"/photos/small?id={photos[0]['id']}")
    assert status == 200 and small[:2] == b"\xff\xd8"
    assert web("GET", "/photos/small?id=77")[0] == 200
    assert "1 photo" in ok(web.post("/api/photos/delete", {"number": got["number"], "ids": [photos[1]["id"]]}))["words"]
    for part in parts:
        part.stop()


def test_a_crash_leaves_no_small_pictures(store, home):
    (store.folder / "photo-compare").mkdir()
    (store.folder / "photo-compare" / "1.png").write_bytes(b"x")
    Sorter(store, Computer(home)).start()
    assert not (store.folder / "photo-compare").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' recycle bin")
def test_the_windows_recycle_bin(tmp_path):
    f = put(tmp_path / "για τον κάδο.txt", "x", time.time())
    assert recycle.take(str(f)) == "bin" and not f.exists() and not (tmp_path / recycle.ASIDE).exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows locks open files")
def test_windows_an_open_file(kept, home):
    f = put(home / "Documents" / "a.txt", "one", today(9))
    kept.look()
    put(f, "two", today(10))
    kept.look()
    import ctypes
    handle = ctypes.windll.kernel32.CreateFileW(str(f), 0x80000000, 0x1, None, 3, 0, None)     # others may read, nothing else
    try:
        with pytest.raises(CheddarError, match="open in a program"):
            kept.restore(kept.versions(1)[0].id)
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)
    assert f.read_text() == "two" and photosort.sha(str(f))
