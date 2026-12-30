"""The trailer, the coach, "where was I" and the save keeper. Videos are small generated ones, cut with the real ffmpeg."""

import json
import shutil
import subprocess
import time
import zipfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from conftest import voice
from nearby_homes import soon
from test_api import ok
from test_brain import brain, message, words  # noqa: F401  (brain is a fixture)
from test_records import web  # noqa: F401

from cheddar import CheddarError, beats, coach, ffmpeg, ingame, moments, pc, replays, saves, titles, tools, trailer
from cheddar.actions import Hands
from cheddar.clips import Clips
from cheddar.commands import Assistant
from cheddar.desktop import Window
from cheddar.places import Screen
from cheddar.store import GhostModeError

FFMPEG = shutil.which("ffmpeg")
real = pytest.mark.skipif(not FFMPEG, reason="there is no ffmpeg here")
GAME = r"D:\SteamLibrary\steamapps\common\Hollow Knight\hollow_knight.exe"


def level(seed, wide=1280, tall=720):
    rng = np.random.default_rng(seed)
    base = cv2.resize(rng.integers(0, 255, (3, 5, 3), np.uint8), (wide, tall), interpolation=cv2.INTER_CUBIC)
    return np.clip(base.astype(int) + rng.integers(-6, 6, (tall, wide, 1)), 0, 255).astype(np.uint8)


def video(path, seconds=12, loud=(5, 7), size="320x180", fps=30):
    """A quiet, still picture, except between `loud` where it moves and there is a tone."""
    path.parent.mkdir(parents=True, exist_ok=True)
    moving = f"testsrc2=size={size}:rate={fps}:duration={seconds}"
    still = f"color=c=gray:size={size}:rate={fps}:duration={seconds}"
    subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", still, "-f", "lavfi", "-i", moving, "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                    "-filter_complex", f"[0:v][1:v]overlay=enable='between(t,{loud[0]},{loud[1]})'[v];[2:a]volume=enable='not(between(t,{loud[0]},{loud[1]}))':volume=0.01[a]",
                    "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True)
    return path


def clicks(path, bpm, first, seconds=30, rate=beats.RATE):
    sound = np.zeros(seconds * rate, np.float32)
    click = (np.random.default_rng(1).standard_normal(400) * np.exp(-np.arange(400) / 80)).astype(np.float32)
    for at in np.arange(first, seconds - 0.5, 60 / bpm):
        sound[int(round(at * rate)):][:400] += click * 0.3
    return sound


class Pc(pc.Computer):
    def __init__(self, folder):
        super().__init__()
        self.root, self.shown = folder, []

    def _folder(self, name):
        return self.root / name

    def show(self, path):
        self.shown.append(Path(path))


class Play:
    """A pretended screen with one game on it."""

    def __init__(self):
        self.path, self.picture, self.alive = GAME, level(1), True
        self.window = Window(7, "hollow_knight", "Hollow Knight", "UnityWndClass", False, (0, 0, 1920, 1080), 1.0, 70)
        self.sight = ingame.Sight(lambda program, title: False, lambda: self.window, self.front, lambda: [Screen((0, 0, 1920, 1080), (0, 0, 1920, 1040), True, 1.0)],
                                  lambda handle: self.picture)

    def front(self):
        return (self.path, False) if self.path else None

    def away(self):
        self.path, self.window = None, None


class Faces:
    """One face in the middle of every picture."""
    faces = True

    def all_faces(self, frame):
        return [(0.4, 0.4, 0.6, 0.6)]


@pytest.fixture
def kit(store, tmp_path):
    a = Assistant(store)
    a.said, a.now, a.quiet, a.in_game, a.opened = [], [datetime(2026, 11, 24, 21).timestamp()], [False], [False], []
    a._need_owner = lambda *_: None
    k = tools.Kit(lambda w, quiet=False: a.said.append(w), lambda w, page="": None, lambda: None, a.opened.append, a.said.append, lambda: a.quiet[0], lambda: a.in_game[0])
    computer = Pc(tmp_path)
    a.hands, a.computer, a.house = Hands(store), computer, Faces()
    a.hands.computer = computer
    a.play = Play()
    clips = Clips(store, None, computer)
    tool = ffmpeg.Tool(tmp_path / "tool", FFMPEG or "ffmpeg")
    places = {"documents": tmp_path / "Documents", "home": tmp_path / "home", "local": tmp_path / "AppData/Local", "roaming": tmp_path / "AppData/Roaming", "steam": tmp_path / "steam"}
    for folder in places.values():
        folder.mkdir(parents=True, exist_ok=True)
    a.places = places
    r = a.tools.replays = replays.Replays(a, k, a.play.sight, clips, lambda: tool, lambda: places, a.play.front, lambda: a.now[0])
    r.played.running = lambda process: a.play.alive
    r.saves.running = lambda: []
    yield a
    r.stop()


def clip(a, path, game="Hollow Knight"):
    a.tools.replays.coach.clips.shelf.add({"file": str(path), "game": game, "seconds": 12, "size": 1})


def say(a, words, who=None):
    reply = a.handle(words, who) if who else a.handle(words)
    return reply.text


# -- what is said -------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("said, route", [
    ("make a trailer", "_trailer"), ("make a 30 second trailer from my best clips", "_trailer"), ("cut me a one minute highlight reel", "_trailer"), ("stop the trailer", "_no_trailer"),
    ("how is the trailer going", "_trailer_now"), ("coach me", "_coach"), ("look at my last match", "_coach"), ("what did I do wrong", "_wrong"), ("what do I keep doing wrong", "_habit"),
    ("where was I in Elden Ring", "_where_in"), ("what was I doing in this game", "_where_in"), ("note for this game: the key is in the tower", "_game_note"),
    ("remember where I was in my games", "_where_on"), ("stop remembering where I was in my games", "_where_off"), ("back up my saves", "_back_up"), ("back up my Elden Ring saves", "_back_up"),
    ("always back up my saves", "_saves_on"), ("back up my saves from now on", "_back_up"), ("stop backing up my saves", "_saves_off"), ("bring back my save from yesterday", "_bring_back"),
    ("bring back my Hollow Knight save from yesterday at 9", "_bring_back"), ("restore my save", "_bring_back"), ("what saves do you have", "_copies")])
def test_sentences(said, route):
    tools.load()
    found = Assistant.route_of(None, said)
    assert found == route or (route, said) == ("_back_up", "back up my saves from now on") and found == "_saves_on", found


@pytest.mark.parametrize("said", ["play the trailer", "make a trailer for Dune", "coach me through squats", "back up my photos", "back up everything", "save a copy of my recipe",
                                  "where was i born", "what did you save", "load my desk", "save that clip"])
def test_look_alikes(said):
    tools.load()
    ours = {name for name in dir(replays) if name.startswith("_")}
    assert Assistant.route_of(None, said) not in ours - {"_clip"}


def test_guide_examples_are_understood():
    tools.load()
    guide = (Path(__file__).parent.parent / "docs" / "replays.md").read_text(encoding="utf-8")
    examples = [e for line in guide.splitlines() if line.startswith("- \"") or line.startswith("- \"") for e in line.split('"')[1::2]]
    assert len(examples) > 15
    for said in examples:
        assert Assistant.route_of(None, said), said


def test_sentences_about_other_things_go_elsewhere(kit):
    """Without a game or a clip they are not about games."""
    kit.play.away()
    asked = []
    kit.brain = SimpleNamespace(available=True, ask=lambda words, *a, **k: asked.append(words) or "Hm.", forget=lambda: None)
    for said in ("what did I do wrong", "where was I in the queue", "what was I doing in the kitchen", "what do I keep doing wrong"):
        say(kit, said)
    assert len(asked) == 4
    assert not kit.tools.replays.wherewas.shelf.rows()


# -- beats --------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("bpm", [72, 96, 120, 128, 150])
@pytest.mark.parametrize("first", [0.0, 0.17, 0.41])
def test_beats(bpm, first):
    period, start = beats.find(clicks(None, bpm, first))
    assert abs(60 / period - bpm) < 0.2
    true = 60 / bpm
    for n in (0, 10, 30):
        assert abs((start + n * period - first - n * true + true / 2) % true - true / 2) < 0.02


def test_no_beat_in_silence():
    with pytest.raises(CheddarError):
        beats.find(np.zeros(beats.RATE * 10, np.float32))


def test_title_in_greek():
    plain = titles.picture("Cheese Game")
    greek = titles.picture("Το τυρί της Ελένης: ώρα για ύπνο, και πάλι από την αρχή " * 2)
    for picture in (plain, greek):
        rows = np.flatnonzero((picture[:, :, 0] > 128).any(axis=1))
        columns = np.flatnonzero((picture[:, :, 0] > 128).any(axis=0))
        assert picture.shape == (1080, 1920, 3) and len(rows) > 40 and columns[0] > 60 and columns[-1] < 1860
    assert not titles.picture("").any()


# -- the plan of a trailer -------------------------------------------------------------------------------------------------------------


def found(*at, file="a"):
    return [{"file": file, "at": t, "id": n} for n, t in enumerate(at)]


def test_cuts_are_on_the_beat_and_short_where_it_is_loud():
    loud = np.r_[np.ones(20), np.full(20, 0.1), np.ones(20), np.full(20, 0.1)]
    parts = trailer.plan(found(*range(5, 200, 8)), {"a": 300}, 30, (0.5, 0.2, loud), title=True)
    assert parts[0][0] is None and parts[-1][0] is None and abs(parts[0][3] - 2.2) < 1e-9
    for (_, _, _begin, end), after in zip(parts, parts[1:]):
        assert end == after[2] and abs((end - 0.2) / 0.5 - round((end - 0.2) / 0.5)) < 1e-6
    lengths = [end - begin for m, _, begin, end in parts if m]
    assert lengths[0] == pytest.approx(1.0) and pytest.approx(2.0) in lengths and abs(parts[-1][3] - 30) < 0.5
    assert max(lengths) <= 5


def test_no_second_twice_and_no_music():
    parts = trailer.plan(found(5, 5.5, 6, 20) + found(5, file="short"), {"a": 30, "short": 2}, 45)
    used = [(start, start + end - begin) for m, start, begin, end in parts if m]
    assert [m["at"] for m, *_ in parts] == [5, 20] or [m["at"] for m, *_ in parts] == [5, 6, 20]
    assert all(a[1] <= b[0] or b[1] <= a[0] for n, a in enumerate(used) for b in used[n + 1:])


def test_the_strongest_fill_the_length_in_their_order():
    rows = [{"file": "a", "at": 10 * n, "id": n, "score": 9 if n in (7, 9) else 1} for n in range(1, 11)]
    parts = trailer.fill(rows, {"a": 200}, 6)
    assert [m["id"] for m, *_ in parts] == [7, 9] and parts[-1][3] == 6


# -- with the real ffmpeg -------------------------------------------------------------------------------------------------------------


@real
def test_the_loud_and_busy_moment_is_found(kit, tmp_path):
    tool = kit.tools.replays.trailer.tool()
    file = video(tmp_path / "a clip.mp4")
    info = moments.probe(tool, file)
    assert info["audio"] and (info["width"], info["height"], info["fps"]) == (320, 180, 30) and abs(info["seconds"] - 12) < 0.3
    (at, _), *rest = moments.pick(*moments.measure(tool, file, info), 3, 4.0)
    assert 4.5 <= at <= 7.5 and all(abs(at - other) >= 4 for other, _ in rest)


@real
def test_a_whole_trailer(kit, tmp_path):
    r = kit.tools.replays
    for n in (1, 2):
        clip(kit, video(tmp_path / f"clip {n}.mp4"))
    with wave_of(tmp_path / "Ωραίο τραγούδι.wav", clicks(None, 120, 0.3)) as music:
        r.trailer.set(music=str(music), title="Το παιχνίδι μου", length=12)
    assert say(kit, "make a trailer") == "I'm on it."
    soon(lambda: r.trailer.progress is None, 90)
    assert not r.trailer.trouble, r.trailer.trouble
    made = Path(r.trailer.made)
    assert made.name == "Trailer 24 Nov.mp4" and made.parent == r.coach.clips.folder
    info = moments.probe(r.trailer.tool(), made)
    assert (info["width"], info["height"], info["fps"], info["audio"]) == (1920, 1080, 30, True) and 9 < info["seconds"] <= 12.1
    assert "The trailer is ready, next to your clips." in kit.said and not list(made.parent.glob("*.part.mp4"))
    # again: never over the first one, and with the moments as they were put
    order = [(m["id"], n > 0) for n, m in enumerate(r.trailer.found)][::-1]
    r.trailer.arrange(order)
    r.trailer.set(music="", title="")
    r.trailer.make()
    soon(lambda: r.trailer.progress is None, 90)
    assert Path(r.trailer.made).name == "Trailer 24 Nov (2).mp4" and made.is_file()


class wave_of:
    def __init__(self, path, sound):
        import wave
        with wave.open(str(path), "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(beats.RATE)
            out.writeframes((np.clip(sound, -1, 1) * 32000).astype(np.int16).tobytes())
        self.path = path

    def __enter__(self):
        return self.path

    def __exit__(self, *_):
        pass


@real
def test_stopping_a_trailer_leaves_nothing(kit, tmp_path):
    r = kit.tools.replays
    clip(kit, video(tmp_path / "clip.mp4"))
    r.trailer.make(12)
    assert say(kit, "stop the trailer") == "Okay, I stopped."
    soon(lambda: r.trailer.progress is None, 60)
    assert not list(r.coach.clips.folder.glob("Trailer*")) and not kit.said


def test_a_trailer_waits_for_nothing_and_says_why(kit, tmp_path):
    r = kit.tools.replays
    assert "no clips yet" in say(kit, "make a trailer")
    kit.tools.replays.trailer.playing = lambda: True
    assert "game runs" in say(kit, "make a trailer")
    kit.store.ghost = True
    assert "Ghost mode" in say(kit, "make a trailer")
    with pytest.raises(GhostModeError):
        r.trailer.set(title="x")
    kit.store.ghost = False
    for bad in ("relative.mp3", str(tmp_path / "missing.mp3"), "http://example.com/a.mp3"):
        with pytest.raises(CheddarError):
            r.trailer.set(music=bad)
    with pytest.raises(CheddarError):
        r.trailer.add_file(__file__)
    with pytest.raises(CheddarError):
        r.trailer.arrange([(5, True)])


def test_a_stranger_gets_nothing(kit):
    kit.store.enroll("tsiv", "bypass", [1.0, 0.0])
    del kit._need_owner
    stranger = voice()
    for said in ("make a trailer", "coach me", "back up my saves", "always back up my saves", "bring back my save", "remember where I was in my games"):
        answer = say(kit, said, stranger)
        assert "don't recognise" in answer or "I only" in answer, (said, answer)
    assert not kit.tools.replays.wherewas.on and not kit.tools.replays.saves.any_on


# -- coaching ---------------------------------------------------------------------------------------------------------------------------


def advice(*mistakes, can=True):
    return message(words(json.dumps({"can_tell": can, "mistakes": [{"picture": p, "kind": k, "what": f"{k} was bad.", "instead": f"Do {k} better."} for p, k in mistakes]})))


@real
def test_coaching(kit, brain, tmp_path):  # noqa: F811
    r = kit.tools.replays
    kit.brain = brain(advice((99, "aim"), (2, "position"), (3, "aim"), (4, "position"), (5, "timing")), advice((1, "position")), advice(can=False))
    assert r.coach.again() is None
    clip(kit, video(tmp_path / "clip.mp4", size="640x360"))
    assert say(kit, "what did I do wrong") == "I'm watching it."
    soon(lambda: not r.coach.busy.locked(), 60)
    sent = kit.brain.server.requests[0]
    pictures = [c for c in sent["messages"][0]["content"] if c["type"] == "image"]
    assert 2 <= len(pictures) <= 12 and "Hollow Knight" in sent["messages"][0]["content"][-1]["text"] and sent["output_config"]["format"]["schema"]["required"] == ["can_tell", "mistakes"]
    rows = sorted(r.coach.shelf.rows(), key=lambda row: row["n"])
    assert [row["kind"] for row in rows] == ["position", "aim", "position"], "a number that no picture has is dropped, and three are kept"
    assert all(row["picture"] for row in rows) and kit.said[-1].startswith("At 0:") and "Tools page" in kit.said[-1]
    say(kit, "coach me")
    soon(lambda: not r.coach.busy.locked(), 60)
    assert say(kit, "what do I keep doing wrong") == "Mostly where you stand, 3 of 4 times: Do position better."
    say(kit, "coach me")
    soon(lambda: not r.coach.busy.locked(), 60)
    assert kit.said[-1] == "I can't tell what went wrong from that clip." and len(r.coach.shelf.rows()) == 4
    kit.store.set_state("coached", [r.coach._day(), coach.A_DAY])
    assert "limit" in say(kit, "coach me") and len(kit.brain.server.requests) == 3


def test_coaching_refuses(kit):
    kit.brain = None
    assert "Claude" in say(kit, "coach me")
    kit.brain = SimpleNamespace(available=True, send_pictures=True)
    kit.store.ghost = True
    assert "Ghost mode" in say(kit, "coach me")
    kit.store.ghost = False
    kit.play.path = r"C:\Riot Games\VALORANT\live\VALORANT.exe"
    kit.play.window = Window(7, "VALORANT", "VALORANT", "x", False, (0, 0, 1920, 1080), 1.0, 70)
    kit.tools.replays.coach.read = lambda picture: []
    assert "Not during a match" in say(kit, "coach me")
    kit.tools.replays.coach.read = lambda picture: [("VICTORY", (0.3, 0.4, 0.7, 0.5))]
    assert "no clips" in say(kit, "coach me"), "the screen that says how it ended is after the match"


def test_faces_are_hidden_and_without_that_nothing_goes(kit):
    frame = level(3)
    hidden = moments.hide_faces(kit, frame)
    assert (hidden[320:400, 560:720] != frame[320:400, 560:720]).any() and (hidden[:100] == frame[:100]).all() and (frame == level(3)).all()
    kit.house = SimpleNamespace(faces=True, all_faces=lambda f: (_ for _ in ()).throw(CheddarError("no")))
    with pytest.raises(CheddarError):
        moments.hide_faces(kit, frame)


# -- where was I ------------------------------------------------------------------------------------------------------------------------


def play(a, seconds, step=10):
    for _ in range(seconds // step):
        a.tools.replays.step()
        a.now[0] += step


def test_where_was_i(kit, brain):  # noqa: F811
    r = kit.tools.replays
    play(kit, 600)
    assert not r.wherewas.shelf.rows() and not r.played.history, "off until switched on"
    assert say(kit, "remember where I was in my games") == "Okay."
    play(kit, 900)
    rows = r.wherewas.rows("hollowknight", "picture")
    assert len(rows) == 3
    kept = cv2.imread(str(kit.store.snapshot_path(rows[0]["picture"])))
    face, sharp = kept[330:390, 580:700], kit.play.picture[330:390, 580:700]
    assert np.abs(face.astype(int) - sharp).mean() > 3
    assert say(kit, "note for this game: the key is in the Πύργος tower") == "Noted."
    kit.brain = brain(message(words(json.dumps({"say": "You were by the well. You were fighting a beetle."}))))
    assert say(kit, "where was I in Hollow Knight") == "Your note: the key is in the Πύργος tower. You were by the well. You were fighting a beetle."
    sent = kit.brain.server.requests[0]["messages"][0]["content"]
    assert sum(c["type"] == "image" for c in sent) == 3 and "comes next" in sent[-1]["text"]
    kit.brain = None
    assert say(kit, "what was I doing in this game") == "Your note: the key is in the Πύργος tower."
    # after a restart it is all still there
    again = replays.WhereWas(kit, kit.play.sight)
    assert again.on and again.games() == {"hollowknight": "Hollow Knight"} and len(again.rows("hollowknight")) == 4
    again.remove("hollowknight")
    assert not again.rows("hollowknight") and not list(kit.store.snapshots.glob("*.jpg"))


def test_no_picture_without_hiding_faces_or_in_ghost_mode(kit, monkeypatch):
    r = kit.tools.replays
    r.wherewas.switch(True)
    kit.store.ghost = True
    play(kit, 600)
    assert not r.wherewas.shelf.rows() and not r.played.history
    kit.store.ghost = False

    def cannot(a, frame):
        raise CheddarError("I can't look for faces.")
    monkeypatch.setattr(moments, "hide_faces", cannot)
    play(kit, 600)
    assert not r.wherewas.shelf.rows() and r.wherewas.trouble == "I can't look for faces."


def test_offered_once_after_two_weeks(kit):
    r = kit.tools.replays
    r.wherewas.switch(True)
    play(kit, 300)
    r.wherewas.note(r.played.now, "the key is in the tower")
    kit.play.alive = False
    path, window = kit.play.path, kit.play.window
    kit.play.away()
    play(kit, 30)
    assert r.played.now is None
    kit.now[0] += 15 * 86400
    kit.play.path, kit.play.window, kit.play.alive = path, window, True
    kit.said.clear()
    play(kit, 30)
    assert kit.said == ["Shall I say where you were in Hollow Knight?"]
    assert say(kit, "yes").startswith("Your note: the key is in the tower.")


# -- saves ------------------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def game(kit):
    folder = kit.places["documents"] / "My Games" / "Hollow Knight"
    folder.mkdir(parents=True)
    (folder / "slot1.dat").write_bytes(b"level one")
    (folder / "profiles").mkdir()
    (folder / "profiles" / "Ελένη.sav").write_bytes(b"hers")
    kit.store.set_state("games played", {"hollowknight": {"name": "Hollow Knight", "path": GAME, "at": kit.now[0]}})
    kit.play.away()
    return folder


def test_saves_are_copied_when_still_and_brought_back(kit, game):
    r = kit.tools.replays
    s = r.saves
    assert s.games()["hollowknight"]["folder"] == game
    play(kit, 300)
    assert not s.copies("Hollow Knight"), "off until switched on"
    assert say(kit, "always back up my saves") == "Okay."
    play(kit, 40)
    assert not s.copies("Hollow Knight"), "not still for a minute yet"
    play(kit, 90)
    play(kit, 600)
    assert len(s.copies("Hollow Knight")) == 1, "nothing changed, so there is one"
    kit.now[0] += 86400
    (game / "slot1.dat").write_bytes(b"level two, the save that broke")
    play(kit, 200)
    assert len(s.copies("Hollow Knight")) == 2
    question = say(kit, "bring back my save from yesterday")
    assert question.startswith("Bring back the save of Hollow Knight from yesterday at ") and question.endswith("The one now is kept.")
    assert (game / "slot1.dat").read_bytes() == b"level two, the save that broke"
    assert say(kit, "yes") == "It's back."
    assert (game / "slot1.dat").read_bytes() == b"level one" and (game / "profiles" / "Ελένη.sav").read_bytes() == b"hers"
    assert not list(game.parent.glob("*.cheddar-*"))
    # what was there before is among the copies
    assert any(zipfile.ZipFile(path).read("slot1.dat") == b"level two, the save that broke" for _, path in s.copies("Hollow Knight"))
    assert "newest is Hollow Knight" in say(kit, "what saves do you have") and kit.opened == ["tools#saves"]


def test_restoring_is_refused_while_the_game_runs(kit, game):
    s = kit.tools.replays.saves
    s.copy("hollowknight")
    (game / "slot1.dat").write_bytes(b"new")
    for running in ([GAME], ["C:/x/hollow_knight.exe"], None):
        s.running = lambda running=running: running
        with pytest.raises(CheddarError):
            s.restore("hollowknight", s.copies("Hollow Knight")[0][1])
    assert (game / "slot1.dat").read_bytes() == b"new" and len(s.copies("Hollow Knight")) == 1
    steam = {"name": "Portal 2", "path": "", "installed": "portal2_folder"}
    s.running = lambda: [r"C:\Steam\steamapps\common\portal2_folder\x.exe"]
    assert s.is_running("portal2", steam) and not s.is_running("skyrim", {"name": "Skyrim", "path": ""})


def test_a_failure_in_the_middle_leaves_the_old_saves(kit, game, monkeypatch):
    s = kit.tools.replays.saves
    first = s.copy("hollowknight")
    (game / "slot1.dat").write_bytes(b"new")
    rename = saves.os.rename

    def breaks(a, b):
        if str(a).endswith(".cheddar-new"):
            raise OSError("in use")
        rename(a, b)
    monkeypatch.setattr(saves.os, "rename", breaks)
    with pytest.raises(CheddarError, match="as they were"):
        s.restore("hollowknight", first)
    assert (game / "slot1.dat").read_bytes() == b"new" and not list(game.parent.glob("*.cheddar-*"))
    # stopped between the two halves of the swap: put back when I start again
    rename(game, game.with_name(game.name + ".cheddar-old"))
    kit.store.set_state("save swap", str(game))
    s.mend()
    assert (game / "slot1.dat").read_bytes() == b"new" and not kit.store.get_state("save swap")


def test_a_lost_folder_comes_back(kit, game):
    s = kit.tools.replays.saves
    s.copy("hollowknight")
    shutil.rmtree(game)
    assert s.games()["hollowknight"]["folder"] == game
    assert say(kit, "bring back my save").startswith("Bring back the save of Hollow Knight")
    assert say(kit, "yes") == "It's back." and (game / "slot1.dat").read_bytes() == b"level one"


@pytest.mark.parametrize("name", ["../evil.txt", "a/../../evil.txt", "/etc/evil", "C:/evil", "a\\..\\evil"])
def test_names_in_a_copy_are_checked(kit, game, tmp_path, name):
    s = kit.tools.replays.saves
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr(zipfile.ZipInfo(name), "x")
    with pytest.raises(CheddarError):
        s.restore("hollowknight", bad)
    assert (game / "slot1.dat").read_bytes() == b"level one" and not list(tmp_path.rglob("evil*"))


@pytest.mark.skipif(not hasattr(saves.os, "symlink") or pc.WINDOWS, reason="needs links")
def test_links_out_of_the_folder_are_not_followed(kit, game, tmp_path):
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "passwords.txt").write_text("hunter2", encoding="utf-8")
    (game / "out").symlink_to(secret, target_is_directory=True)
    (game / "one.txt").symlink_to(secret / "passwords.txt")
    s = kit.tools.replays.saves
    first = s.copy("hollowknight")
    assert sorted(zipfile.ZipFile(first).namelist()) == ["profiles/Ελένη.sav", "slot1.dat"]
    (game / "slot1.dat").write_bytes(b"new")
    s.restore("hollowknight", first)
    assert (secret / "passwords.txt").exists() and (game.with_name(game.name + ".cheddar-old") / "out").is_symlink(), "what wasn't copied isn't thrown away"


def test_how_many_are_kept(kit, game):
    s = kit.tools.replays.saves
    start = kit.now[0] - 50 * 86400
    for day in range(50):
        kit.now[0] = start + day * 86400
        (game / "slot1.dat").write_bytes(f"day {day}".encode())
        assert s.copy("hollowknight")
    kept = [datetime.fromtimestamp(at).date() for at, _ in s.copies("Hollow Knight")]
    weeks = {d.isocalendar()[:2] for d in kept}
    assert len(kept) in (11, 12) and len(weeks) == 4 and kept[:10] == sorted(kept, reverse=True)[:10]


def test_very_big_saves_ask_first(kit, game, monkeypatch):
    s = kit.tools.replays.saves
    monkeypatch.setattr(saves, "BIG", 5)
    s.set(all=True)
    play(kit, 200)
    assert not s.copies("Hollow Knight") and "500 MB" in kit.said[-1] and len([w for w in kit.said if "500 MB" in w]) == 1
    assert say(kit, "yes") == "Okay."
    play(kit, 60)
    assert s.copies("Hollow Knight")


def test_where_saves_are_found(kit, tmp_path):
    s = kit.tools.replays.saves
    p = kit.places
    exe = tmp_path / "games" / "Cheese" / "Cheese.exe"
    (exe.parent / "Cheese_Data").mkdir(parents=True)
    (exe.parent / "Cheese_Data" / "app.info").write_text("Mouse Co\nCheese Game\n", encoding="utf-8")
    spots = {"Cheese Game": p["local"].parent / "LocalLow/Mouse Co/Cheese Game", "Valheim": p["local"].parent / "LocalLow/IronGate/Valheim",
             "Satisfactory": p["local"] / "Satisfactory/Saved/SaveGames", "Elden Ring": p["roaming"] / "EldenRing", "Skyrim": p["home"] / "Saved Games/Skyrim",
             "Portal 2": p["steam"] / "userdata/123/620/remote"}
    for folder in spots.values():
        folder.mkdir(parents=True)
    (p["steam"] / "steamapps").mkdir()
    (p["steam"] / "steamapps/libraryfolders.vdf").write_text("", encoding="utf-8")
    (p["steam"] / "steamapps/appmanifest_620.acf").write_text('"appid" "620"\n"name" "Portal 2"', encoding="utf-8")
    kit.store.set_state("games played", {saves.key_of(n): {"name": n, "path": str(exe) if n == "Cheese Game" else "", "at": 1} for n in spots if n != "Portal 2"})
    assert {g["name"]: g["folder"] for g in s.games().values()} == spots
    for broad in (p["home"], p["documents"], p["local"], tmp_path, kit.store.folder):
        with pytest.raises(CheddarError):
            s.choose("Valheim", str(broad))
    mine = tmp_path / "my saves"
    mine.mkdir()
    s.choose("Valheim", str(mine))
    assert s.games()["valheim"]["folder"] == mine


def test_back_up_by_voice(kit, game):
    s = kit.tools.replays.saves
    assert say(kit, "back up my saves") == "I'm on it."
    soon(lambda: kit.said == ["Copied the saves of Hollow Knight."])
    kit.said.clear()
    say(kit, "back up my Hollow Knight saves")
    soon(lambda: kit.said == ["Nothing has changed since the last copy."])
    assert "don't know the saves of Tetris" in say(kit, "back up my Tetris saves") and len(s.copies("Hollow Knight")) == 1
    kit.store.ghost = True
    with pytest.raises(GhostModeError):
        s.copy("hollowknight")


def test_forget_everything(kit, game):
    r = kit.tools.replays
    s = r.saves
    s.copy("hollowknight")
    s.set(all=True)
    r.wherewas.switch(True)
    kit.store.forget_everything()
    replays.forget(kit)
    assert not s.any_on and not r.wherewas.on and not r.played.history and not r.wherewas.shelf.rows() and s.copies("Hollow Knight"), "the copies are the user's files"


# -- the page -------------------------------------------------------------------------------------------------------------------------------


def test_the_page(web, tmp_path):  # noqa: F811
    r = replays.Replays(web.a, tools.Kit(lambda w, quiet=False: None, None, lambda: None, None, lambda line: None, lambda: False, lambda: False), Play().sight,
                        Clips(web.store, None, Pc(tmp_path)), lambda: ffmpeg.Tool(tmp_path / "tool"), lambda: saves.usual_places(Pc(tmp_path)))
    web.a.tools.replays = r
    for path in ("/api/trailer", "/api/coach", "/api/wherewas", "/api/saves"):
        ok(web("GET", path))
    ok(web.post("/api/trailer/set", {"title": "Το δικό μου", "length": 500, "music": "", "fps": 60}))
    assert r.trailer.settings["length"] == 180 and ok(web("GET", "/api/trailer"))["title"] == "Το δικό μου"
    for path, data in (("/api/trailer/set", {"length": "long"}), ("/api/trailer/set", {"fps": 48}), ("/api/trailer/file", {"path": "x.mp4"}), ("/api/trailer/arrange", {"order": [[1]]}),
                       ("/api/coach/look", {"id": -1}), ("/api/wherewas/note", {"game": "!!", "words": "x"}), ("/api/saves/restore", {"key": "nothing", "file": "x"}),
                       ("/api/saves/folder", {"name": "x", "folder": "relative"}), ("/api/wherewas/on", {"on": "yes"})):
        status, body = web.post(path, data)
        assert status in (400, 404, 409) and body["error"], (path, status, body)
    ok(web.post("/api/wherewas/note", {"game": "Elden Ring", "words": "κλειδί"}))
    assert ok(web("GET", "/api/wherewas"))["games"][0]["notes"] == ["κλειδί"]
    assert web("GET", "/trailer-still.jpg?id=1")[0] == 200
    r.stop()


@pytest.mark.skipif(not pc.WINDOWS, reason="needs Windows")
def test_on_windows_the_programs_and_places(tmp_path):
    programs = saves.running_programs()
    assert programs and any(p.lower().endswith("explorer.exe") or "python" in p.lower() for p in programs)
    places = saves.usual_places(pc.Computer())
    assert places["local"].is_dir() and places["roaming"].is_dir() and places["documents"].is_dir()


def test_the_thread_ends(kit):
    r = kit.tools.replays
    r.start()
    began = time.time()
    r.stop()
    assert not r.thread.is_alive() and time.time() - began < 6


def test_a_game_that_i_do_not_know(kit):
    """The first time somebody asks, nothing is switched on yet. That is no question for Claude."""
    assert kit.handle("where was I in Elden Ring").text == "I don't know. If Elden Ring is a game, say: remember where I was in my games."
    kit.tools.replays.wherewas.switch(True)
    assert kit.handle("where was I in Elden Ring").text == "I haven't seen you play Elden Ring yet."
    for said in ("where was i in the queue", "where was i in march", "where was i in 2019"):
        assert "play" not in kit.handle(said).text and "game" not in kit.handle(said).text, said
