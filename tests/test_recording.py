"""Clips, bugs, play tests and the devlog. The recording itself is tested with the real ffmpeg and a generated picture."""

import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from conftest import voice
from nearby_homes import Desk, Neighbour, link, soon
from test_api import ok
from test_brain import brain, message, words  # noqa: F401  (brain is a fixture)
from test_records import web  # noqa: F401

from cheddar import CheddarError, devlog, ffmpeg, loopback, monitors, playtest, playtests, recorder, recording, tools, unitylog
from cheddar.actions import Hands
from cheddar.camera import encode_jpeg
from cheddar.commands import Assistant
from cheddar.monitors import Place, Sight
from cheddar.store import GhostModeError

FFMPEG = shutil.which("ffmpeg")
real = pytest.mark.skipif(not FFMPEG, reason="there is no ffmpeg here")
windows = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
GAME = Sight("Cheese Game", r"C:\Games\Cheese\Cheese.exe", "Cheese Game", built=True, window=7, process=70, place=Place(size=(320, 240)))
EDITOR = Sight("Cheese Game", r"C:\Unity\Unity.exe", "Cheese Game - Level1", editor=True, window=8, process=80, place=Place(size=(320, 240), fast=False))
OTHER = Sight("Hollow", r"C:\Games\Hollow\hollow.exe", "Hollow", window=9, process=90, place=Place(size=(320, 240)))


# -- a stream without ffmpeg --------------------------------------------------------------------------------------------------------


def stamp(ticks):
    return bytes([0x21 | (ticks >> 30 & 7) << 1, ticks >> 22 & 0xFF, ticks >> 14 & 0xFE | 1, ticks >> 7 & 0xFF, ticks << 1 & 0xFE | 1])


def packet(number, start, load, whole=False, clock=None):
    """One packet of a transport stream, filled up to its size."""
    flags = (0x40 if whole else 0) | (0x10 if clock is not None else 0)
    extra = bytes([flags]) + ((clock >> 1).to_bytes(4, "big") + bytes([(clock & 1) << 7 | 0x7E, 0]) if clock is not None else b"")
    extra += b"\xff" * (183 - len(extra) - len(load))
    return bytes([0x47, (0x40 if start else 0) | number >> 8, number & 0xFF, 0x30, len(extra)]) + extra + load


def picture_of(second, whole, size=400):
    ticks = round(second * 90000)
    head = b"\x00\x00\x01\xe0\x00\x00\x80\x80\x05" + stamp(ticks)
    return packet(0x100, True, head + b"x" * 100, whole, ticks) + b"".join(packet(0x100, False, b"y" * 170) for _ in range(size // 170))


HEAD = packet(0, True, b"programs") + packet(0x1000, True, b"streams")


class Stream:
    """Stands in for ffmpeg.Running: a test decides what comes and when it dies."""

    def __init__(self, tool, arguments, heard, said, clock):
        self.heard, self.clock, self.alive, self.sent = heard, clock, arguments != ["broken"], 0.0
        tool.streams.append(self)

    def send(self, seconds, fps=10):
        for _ in range(round(seconds * fps)):
            self.heard(HEAD * (self.sent == 0) + picture_of(self.sent, round(self.sent * fps) % fps == 0), self.clock())
            self.sent += 1 / fps

    def why(self):
        return "no"

    def stop(self):
        self.alive = False


@pytest.fixture
def pretend(store, tmp_path, monkeypatch):
    """A Recorder with a clock of its own and without ffmpeg."""
    monkeypatch.setattr(ffmpeg, "Running", Stream)
    now, tool = [1000.0], SimpleNamespace(installed=True, folder=tmp_path / "tool", streams=[])
    store.set_state("recording", True)
    r = recorder.Recorder(store, tool, ways=lambda place: [("card", ["good"]), ("slow", ["good"])], clock=lambda: now[0])
    r.now, r.streams = now, tool.streams

    def play(sight, seconds, fps=10):
        for _ in range(round(seconds * fps)):
            r.step(sight)
            now[0] += 1 / fps
            if r.running:
                r.running.send(1 / fps, fps)
        r.step(sight)
    r.play = play
    return r


def test_pictures_come_out_of_any_pieces():
    data = HEAD + b"".join(picture_of(n / 10, n % 10 == 0) for n in range(25))
    for piece in (1, 100, 187, 188, 189, 5000, len(data)):
        p = recorder.Pictures("take")
        found = [f for at in range(0, len(data), piece) for f in p.feed(data[at:at + piece], 5.0)]
        assert [round(f.time, 3) for f in found] == [n / 10 for n in range(24)], piece      # the last one may go on
        assert [f.whole for f in found] == [n % 10 == 0 for n in range(24)]
        assert b"".join(f.data for f in found) == data[len(HEAD):len(HEAD) + sum(len(f.data) for f in found)] and sorted(p.head) == [0, 0x1000]
    with pytest.raises(ValueError):
        recorder.Pictures("take").feed(b"this is not a video" * 20, 0)


def test_times_can_be_moved():
    data = recorder.moved(picture_of(2.0, True), 3.5)
    p = recorder.Pictures("take")
    assert p.feed(data + picture_of(9, True), 0)[0].time == 5.5
    clock = (int.from_bytes(data[6:10], "big") << 1 | data[10] >> 7) / 90000
    assert clock == 5.5 and recorder.moved(data, -3.5) == picture_of(2.0, True)


def test_only_the_last_minute_stays(pretend):
    pretend.play(GAME, 100)
    assert 64 < pretend.seconds <= 68 and pretend.size == sum(len(p.data) for p in pretend.pictures)
    cut = pretend.cut(30)
    assert 30 <= cut.seconds <= 31.1 and cut.pictures[0].whole and cut.pictures[-1] is pretend.pictures[-1]


def test_nothing_of_another_window_is_kept(pretend):
    """Between the last look at which the game was in front and the next one, the user may have opened anything."""
    pretend.play(GAME, 10)
    last = pretend.good
    pretend.now[0] += 0.3
    pretend.running.send(0.3)
    pretend.step(None)
    assert not pretend.recording and pretend.pictures and all(p.came <= last for p in pretend.pictures)
    pretend.now[0] += 60
    pretend.step(None)
    assert pretend.cut(5).seconds >= 5          # still there for a moment
    pretend.now[0] += 100
    pretend.step(None)
    assert not pretend.pictures and pretend.size == 0


def test_ghost_mode_and_switching_off_throw_it_away(pretend, store):
    pretend.play(GAME, 5)
    store.ghost = True
    with pytest.raises(GhostModeError):
        pretend.cut(5)
    pretend.step(GAME)
    assert not pretend.pictures and not pretend.running and not pretend.streams[-1].alive
    store.ghost = False
    pretend.play(GAME, 5)
    store.set_state("recording", False)
    pretend.step(GAME)
    assert not pretend.pictures and not pretend.running


def test_a_dead_ffmpeg_starts_again_and_the_clip_goes_on(pretend):
    pretend.play(GAME, 10)
    pretend.streams[-1].alive = False
    pretend.play(GAME, 10)
    assert len(pretend.streams) == 2
    cut = pretend.cut(15)
    assert len(cut.parts) == 2 and 15 <= cut.seconds <= 16.2
    p = recorder.Pictures("whole")
    times = [f.time for f in p.feed(b"".join(cut.packets()), 0)]
    steps = np.diff(times)
    assert times[0] == 0 and (steps > 0).all() and steps.max() < 0.2


def test_the_next_way_is_tried_if_one_does_not_work(pretend):
    pretend.ways = lambda place: [("nvidia", ["broken"]), ("amd", ["broken"]), ("slow", ["good"])]
    pretend.play(GAME, 3)
    assert pretend.take.way == "slow" and pretend.recording and not pretend.trouble
    pretend.ways = lambda place: [("nvidia", ["broken"])]
    pretend.play(OTHER, 3)
    assert "can't record this screen" in pretend.trouble and len(pretend.streams) < 12
    before = len(pretend.streams)
    pretend.play(OTHER, 30)
    assert len(pretend.streams) == before       # not again and again
    pretend.play(OTHER, 40)
    assert len(pretend.streams) > before


def test_a_way_that_gives_nothing_is_left_after_ten_seconds(pretend):
    for _ in range(120):
        pretend.step(GAME)
        pretend.now[0] += 0.1
    assert [pretend.take.way, len(pretend.streams)] == ["slow", 2]


def test_a_new_size_starts_again_and_another_game_is_not_mixed_in(pretend):
    from dataclasses import replace
    pretend.play(GAME, 10)
    pretend.play(replace(GAME, window=71, place=Place(left=20, top=20, size=(100, 80))), 2)       # a small window of the game in front of it
    assert len(pretend.streams) == 1
    pretend.play(replace(GAME, place=Place(size=(640, 480))), 5)
    assert len(pretend.streams) == 2 and pretend.seconds < 6
    pretend.play(OTHER, 4)
    assert pretend.cut(60).sight.name == "Hollow" and pretend.cut(60).seconds < 5


def test_too_little_is_no_clip(pretend):
    with pytest.raises(CheddarError, match="nothing to save"):
        pretend.cut(30)
    pretend.play(GAME, 0.5)
    with pytest.raises(CheddarError, match="only just"):
        pretend.cut(30)


# -- with the real ffmpeg -------------------------------------------------------------------------------------------------------------


def generated(place):
    """A picture whose brightness counts the seconds, in 25 steps of 10, with something that moves."""
    width, height = place.size
    source = f"testsrc=size={width}x{height}:rate=30,geq=lum='if(lt(Y,{height // 2}),16+8*mod(floor(T),25),lum(X,Y))':cb=128:cr=128"
    return [("nothing", ["-f", "lavfi", "-i", "nosuchthing", "-f", "mpegts", "pipe:1"]),
            ("made up", ["-re", "-f", "lavfi", "-i", source, "-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-pix_fmt", "yuv420p", "-g", "30", "-bf", "0", "-flush_packets", "1",
                         "-muxdelay", "0", "-muxpreload", "0", "-f", "mpegts", "pipe:1"])]


def frames(file):
    video, out = cv2.VideoCapture(str(file)), []
    while True:
        there, frame = video.read()
        if not there:
            return out
        out.append(frame)


def counter(frame):
    return frame[10:100].mean() * 219 / 255 / 8


@real
def test_a_real_recording(store, tmp_path):
    """Twenty seconds, ffmpeg is killed in between, and the last ten become a video with sound."""
    store.set_state("recording", True)
    r = recorder.Recorder(store, ffmpeg.Tool(tmp_path / "tool", FFMPEG), ways=generated)
    begun, killed, sounded = time.monotonic(), False, time.perf_counter()
    processes = []
    try:
        while time.monotonic() - begun < 20 or r.seconds < 12:
            assert time.monotonic() - begun < 80
            r.step(GAME)
            now = time.perf_counter()
            if now - sounded > 0.1:
                r.sound.add(sounded, 48000, np.full((int((now - sounded) * 48000), 2), 9000, np.int16))
                sounded = now
            if r.running and r.running.process not in processes:
                processes.append(r.running.process)
            if not killed and time.monotonic() - begun > 12 and r.recording:
                r.running.process.kill()
                killed = True
            time.sleep(0.05)
        assert r.size < 60 << 20 and killed
        cut = r.cut(10)
        newest = counter_at(r)
        file = tmp_path / "clip.mp4"
        cut.save(r.tool, file)
    finally:
        r.stop()
    assert all(p.poll() is not None for p in processes) and len(processes) >= 3        # the way that doesn't work, and one before and after
    got = frames(file)
    assert abs(len(got) / 30 - cut.seconds) < 0.5 and 9.9 <= cut.seconds <= 11.5
    assert got[-1].shape == (240, 320, 3) and abs(counter(got[-1]) - newest) < 1.2
    assert sorted(p.name for p in tmp_path.glob("clip*")) == ["clip.mp4"]
    heard = subprocess.run([FFMPEG, "-v", "error", "-i", str(file), "-f", "s16le", "-ac", "1", "pipe:1"], capture_output=True, check=True)
    assert not heard.stderr
    sound = np.frombuffer(heard.stdout, np.int16)
    assert abs(len(sound) / 44100 - cut.seconds) < 1.5 or abs(len(sound) / 48000 - cut.seconds) < 0.5
    assert np.median(np.abs(sound[len(sound) // 2:-9600])) > 6000


@real
def test_a_real_clip_by_voice(room, tmp_path):
    """With its picture for the page, and what the page gets to play."""
    room.a.store.set_state("recording", True)
    room.r.recorder.ways, room.front = lambda place: generated(place)[1:], GAME
    soon(lambda: room.r.step() or room.r.recorder.seconds > 3, 60)
    assert room("clip that").startswith("Clipped the last ")
    row = room.r.clips.last()
    still = room.r.clips.store.snapshot_path(row["picture"]).read_bytes()
    assert cv2.imdecode(np.frombuffer(still, np.uint8), 1).shape == (240, 320, 3) and len(frames(row["file"])) > 80


def counter_at(r):
    """What the newest picture that was kept shows."""
    return int(r.pictures[-1].time) % 25


@real
def test_ffmpeg_that_fails_leaves_nothing_behind(tmp_path):
    tool = ffmpeg.Tool(tmp_path, FFMPEG)
    with pytest.raises(CheddarError, match="couldn't make the video"):
        tool.result(["-f", "mpegts", "-i", "pipe:0", "-c", "copy", "-f", "mp4", str(tmp_path / "x.mp4")], [b"nonsense" * 100])


def test_the_ways_fit_the_screen():
    names = lambda place: [n for n, _ in ffmpeg.ways(place)]
    assert names(Place()) == ["nvidia", "amd", "intel", "windows", "processor", "slow"]
    assert names(Place(turned=True)) == ["slow"] and names(Place(size=(5120, 1440))) == ["nvidia", "amd", "windows", "processor", "slow"]
    part = dict(ffmpeg.ways(Place(adapter=1, output=2, left=10, top=20, size=(800, 600), corner=(1930, 20), whole=False)))
    assert "ddagrab=output_idx=2:framerate=60:offset_x=10:offset_y=20:video_size=800x600" in part["nvidia"] and "d3d11va=dx:1" in part["nvidia"]
    assert part["slow"][part["slow"].index("-offset_x") + 1] == "1930"
    assert "offset_x" not in " ".join(dict(ffmpeg.ways(Place()))["nvidia"])


def test_a_download_that_is_not_the_right_file_is_thrown_away(tmp_path, monkeypatch):
    import io
    tool = ffmpeg.Tool(tmp_path / "tool")
    monkeypatch.setattr(ffmpeg.internet, "opened", lambda request, seconds: io.BytesIO(b"x" * ffmpeg.BUILD[2]))
    with pytest.raises(CheddarError, match="damaged"):
        tool.fetch()
    assert not tool.installed and not list((tmp_path / "tool").iterdir())


# -- sound ------------------------------------------------------------------------------------------------------------------------------


def test_sound_is_put_where_it_was_heard():
    s = loopback.Sound(20)
    block = lambda value, seconds, rate=48000: np.full((int(rate * seconds), 2), value, np.int16)
    for n in range(10):
        s.add(100 + n / 10 + 0.003 * (-1) ** n, 48000, block(100, 0.1))        # pieces are never quite on time
    s.add(103, 44100, block(300, 1, 44100))         # other speakers, after a gap
    assert len(s.pieces) == 2
    out = s.cut(99.5, 104.5)
    at = lambda second: int(out[int((second - 99.5) * 48000), 0])
    assert len(out) == 5 * 48000 and [at(99.8), at(100.5), at(102), at(103.5), at(104.3)] == [0, 100, 0, 300, 0]
    s.drop(102)
    assert not s.cut(103, 104).any() and s.cut(100, 101).any()
    s.add(130, 48000, block(1, 0.1))
    assert len(s.pieces) == 1


def test_every_kind_of_sound_becomes_two_channels():
    left = np.array([[0.5, 0.0]], "<f4").tobytes()
    assert loopback.rows_of(left, 2, 3, 32).tolist() == [[16383, 0]]
    assert loopback.rows_of(np.array([[16384]], "<i2").tobytes(), 1, 1, 16).tolist() == [[16383, 16383]]
    six = loopback.rows_of(np.array([[0, 0, 0.5, 0, 0, 0.5]], "<f4").tobytes(), 6, 3, 32)[0]
    assert six[0] < six[1] and loopback.rows_of(b"", 2, 1, 24) is None
    assert loopback.rows_of(np.array([[np.nan, 9]], "<f4").tobytes(), 2, 3, 32).tolist() == [[0, 32767]]


# -- which window -----------------------------------------------------------------------------------------------------------------------------


def built(folder, name="Cheese", company="Tsiv Games", product="Cheese Game"):
    data = folder / f"{name}_Data"
    data.mkdir(parents=True)
    (data / "app.info").write_text(f"{company}\n{product}\n", encoding="utf-8")
    (folder / f"{name}.exe").write_bytes(b"MZ")
    return folder / f"{name}.exe"


def test_what_is_a_game_and_what_is_not(tmp_path):
    made = built(tmp_path)
    mine = monitors.what_is(str(made), "Whatever", False)
    assert mine.built and not mine.editor and mine.name == "Cheese Game"
    unity = monitors.what_is(r"C:\Program Files\Unity\Hub\Editor\6000.0.1f1\Editor\Unity.exe", "Cheese Game - Level1 - Windows, Mac, Linux - Unity 6 (6000.0.1f1) <DX12>", False)
    assert unity.editor and unity.name == "Cheese Game"
    steam = monitors.what_is(r"D:\SteamLibrary\steamapps\common\Hollow Knight\hollow_knight.exe", "Hollow Knight", True)
    assert steam and steam.name == "Hollow Knight" and not steam.built
    for path, title, whole in ((r"C:\Program Files\Google\Chrome\Application\chrome.exe", "Cheese Game - YouTube", True), (r"C:\Windows\explorer.exe", "Documents", False), ("", "", False),
                               (r"C:\Program Files\Microsoft VS Code\Code.exe", "Door.cs - Cheese Game", False)):
        assert monitors.what_is(path, title, whole) is None, path


def test_the_part_of_the_screen():
    screen = (1920, 0, 3840, 1080)
    assert monitors.inside((1920, 0, 3840, 1080), screen) == (0, 0, 1920, 1080)
    assert monitors.inside((1801, 101, 2602, 702), screen) == (0, 102, 682, 600)        # half of it is on the other screen, and all is even
    assert monitors.inside((0, 0, 1920, 1080), screen) is None and monitors.inside((2000, 0, 2100, 90), screen) is None


# -- what Unity writes down ----------------------------------------------------------------------------------------------------------------------


UNITY = """Loading scene
[cheddar] scene Level1
NullReferenceException: Object reference not set to an instance of an object
  at Door.Open () [0x00001] in C:\\Users\\tsiv\\Cheese\\Assets\\Scripts\\Door.cs:42
  at Player.Update () [0x00010] in C:\\Users\\tsiv\\Cheese\\Assets\\Scripts\\Player.cs:9

The key is missing
UnityEngine.Debug:LogWarning (object)
Chest:Start () (at Assets/Scripts/Chest.cs:7)

Just saying hello
UnityEngine.Debug:Log (object)
Chest:Start () (at Assets/Scripts/Chest.cs:8)

Assets/Scripts/Door.cs(3,5): error CS1002: ; expected
[cheddar] at 1.0 2.0 3.0
"""


def test_the_errors_of_unity(tmp_path):
    now, file = [1000.0], tmp_path / "Player.log"
    file.write_text("NullReferenceException: an old one\n\n", encoding="utf-8")
    log = unitylog.Log(file, clock=lambda: now[0])
    data = UNITY.encode() + b"KeyNotFoundException: no such key\n  at Bag.Take () [0x0] in Assets/Bag.cs:5\n"
    for at in range(0, len(data), 77):          # as it is written, in pieces
        with open(file, "ab") as f:
            f.write(data[at:at + 77])
        log.read()
    got = log.troubles()
    assert [(t["kind"], t["words"][:22], t["where"]) for t in got] == [
        ("error", "NullReferenceException", "Door, line 42"), ("error", "CS1002: ; expected", "Door, line 3"), ("error", "KeyNotFoundException: ", "Bag, line 5"), ("warning", "The key is missing", "Chest, line 7")]
    assert [e.words for e in log.lines if e.kind == "cheddar"] == ["scene Level1", "at 1.0 2.0 3.0"]
    now[0] += 11 * 60
    with open(file, "wb") as f:             # the game was started again
        f.write(b"ArgumentException: new\n\n")
    log.read()
    assert [t["words"] for t in log.troubles()] == ["ArgumentException: new"]


def test_the_log_of_a_build(tmp_path, monkeypatch):
    monkeypatch.setattr(unitylog.pc, "WINDOWS", True)
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "me"))
    assert unitylog.player_log(str(built(tmp_path / "a"))) == tmp_path / "me/AppData/LocalLow/Tsiv Games/Cheese Game/Player.log"
    assert unitylog.player_log(str(built(tmp_path / "b", company="..", product=".."))) is None and unitylog.player_log(str(tmp_path / "x.exe")) is None


# -- what can be said ----------------------------------------------------------------------------------------------------------------------------


class Room:
    """An assistant with everything of recording, where a test decides what is in front."""

    def __init__(self, store, tmp_path, tool=None):
        self.a = a = Assistant(store)
        self.desk, self.said, self.noted, self.shown = Desk(tmp_path), [], [], []
        a.hands = Hands(store, self.desk, None)
        self.front, self.playing, self.alive, self.frame = None, False, True, np.random.default_rng(1).integers(0, 255, (240, 320, 3), np.uint8)
        self.kit = tools.Kit(lambda w, quiet=False: (self.noted if quiet else self.said).append(w), lambda w, page="": None, lambda: None, self.shown.append, self.noted.append, lambda: False, lambda: self.playing)
        self.r = a.tools.recording = recording.Recording(a, self.kit, look=lambda: self.front, grab=lambda window=None: self.frame, tool=tool or ffmpeg.Tool(tmp_path / "tool", FFMPEG or "ffmpeg"),
                                                         listen=None, running=lambda process: self.alive)
        a._need_owner = lambda *_: None

    def __call__(self, sentence, who=None):
        return self.a.handle(sentence, who).text


@pytest.fixture
def room(store, tmp_path):
    r = Room(store, tmp_path)
    yield r
    r.r.stop()


@pytest.fixture
def filled(room, monkeypatch):
    """With a minute of a game in memory, and saving that writes a small file."""
    monkeypatch.setattr(ffmpeg, "Running", Stream)
    room.r.tool.streams, now = [], [1000.0]
    room.r.recorder.clock, room.r.recorder.ways = lambda: now[0], lambda place: [("card", ["good"])]
    monkeypatch.setattr(recorder.Cut, "save", lambda self, tool, target: target.write_bytes(b"video"))
    monkeypatch.setattr(room.r.clips, "still", lambda file: encode_jpeg(room.frame))
    room.a.store.set_state("recording", True)

    def play(sight, seconds):
        room.front = sight
        for _ in range(round(seconds * 10)):
            room.r.step()
            now[0] += 0.1
            room.r.tool.streams[-1].send(0.1)
        room.r.step()
    room.play = play
    play(GAME, 70)
    return room


def test_clip_that(filled):
    assert filled("clip that") == "Clipped."
    row = filled.r.clips.last()
    assert row["game"] == "Cheese Game" and 30 <= row["seconds"] <= 31 and Path(row["file"]).parent == filled.desk.root / "Videos" / "Cheddar"
    assert re.fullmatch(r"Cheese Game \d{4}-\d\d-\d\d \d\d\.\d\d\.\d\d\.mp4", Path(row["file"]).name) and row["picture"]
    assert filled("clip the last 10 seconds") == "Clipped." and filled.r.clips.last()["seconds"] in (10, 11)
    assert filled("clip the last 5 minutes") == "Clipped. I only keep the last minute."
    assert len({r["file"] for r in filled.r.clips.rows()}) == 3
    assert filled("what clips do I have").startswith("3 clips. The last one is from Cheese Game")
    assert filled("play my last clip") == "Here it is." and filled.desk.opened == [filled.r.clips.last()["file"]]
    assert "Delete the clip" in filled("delete the last clip") and filled("yes") == "It's gone." and len(filled.r.clips.rows()) == 2
    Path(filled.r.clips.last()["file"]).unlink()        # by hand
    assert len(filled.r.clips.rows()) == 1


def test_a_short_clip_says_so(filled):
    filled.r.recorder.forget()
    filled.play(GAME, 12)
    assert filled("clip that") == "Clipped the last 12 seconds."


def test_clip_that_when_nothing_was_recorded(room):
    assert room("clip that") == "I wasn't recording. Shall I keep the last minute of your games in mind from now on?"
    assert room("no") == "Okay." and not room.r.recorder.on
    room("clip that")
    assert room("yes") == "Okay, from now on." and room.r.recorder.on
    assert room("clip that") == "I only record while a game or Unity is in front."
    assert "don't record" in room("stop recording my games") and not room.r.recorder.on
    assert room("remember the last half minute of my games").startswith("Okay") and room.r.recorder.on
    room.r.tool.given = None        # it isn't here yet
    assert "isn't here yet" in room("clip that")


def test_only_the_owner_switches_it_on(room):
    del room.a._need_owner
    stranger = voice("", "")
    assert "only record games for my owner" in room("start recording my games", stranger) and not room.r.recorder.on
    room("clip that", stranger)
    room("yes", stranger)
    assert not room.r.recorder.on


def test_strangers_change_and_hear_nothing(filled, monkeypatch):
    monkeypatch.setattr(filled.a.store, "people", lambda: {"tsiv": object()})
    stranger = SimpleNamespace(name="", tier="", embedding=None, pressed=False, talk=None, stranger=True)
    for sentence in ("clip that", "log that bug: the door is open", "what bugs are open", "what clips do I have", "start a play test"):
        assert "don't recognise your voice" in filled(sentence, stranger), sentence
    assert not filled.r.clips.rows() and not filled.r.bugs.rows() and not filled.r.tests.test


def test_ghost_mode_keeps_nothing(filled):
    filled.a.store.ghost = True
    for sentence in ("clip that", "log that bug: the door is open", "start a play test", "write a devlog about this week"):
        filled(sentence)
    filled.r.step()
    filled.a.store.ghost = False
    assert not filled.r.clips.shelf.rows() and not filled.r.bugs.rows() and not filled.r.tests.test and not filled.r.recorder.pictures
    assert not list((filled.desk.root / "Videos").glob("**/*.mp4"))


def test_private_programs_are_never_recorded(room):
    room.a.screens = SimpleNamespace(private=lambda program, title: program == "hollow")
    room.front = OTHER
    assert room.r.look() is None
    room.front = GAME
    assert room.r.look() is GAME


def test_what_cannot_be_seen_is_not_recorded(filled):
    filled.r.seen = lambda: 1 / 0
    with pytest.raises(ZeroDivisionError):
        filled.r.step()
    assert not filled.r.recorder.running


LOOKALIKES = ["clip the hedge", "save the last slice of pizza", "where are my hair clips", "what is a bug", "is there a bug in the kitchen", "there is a bug in my room", "that is a bugatti", "the bug is on the wall",
              "start a test", "stop the test", "add a bug spray to my list", "new bug spray", "turn on recording", "start recording",  "play the last song", "delete the last note", "ask maria to try the soup", "write a letter about this week", "log that i drank water", "send the last picture to fame",
              "how many bugs are in the garden", "record a song", "the door is fixed", "open the door", "remember the last time we met"]


def test_lookalikes_are_for_somebody_else(room, monkeypatch):
    mine = {f.__name__ for _, f in recording.EARLY}
    asked = []
    monkeypatch.setattr(room.a, "_ask_claude", lambda said, voice: asked.append(said) or recording.Reply("claude"))
    for sentence in LOOKALIKES:
        route = room.a.route_of(sentence)
        assert route not in mine - {"_how_many", "_bug", "_ask_test"}, (sentence, route)
        room(sentence)
    assert not room.a.pending or room.a.pending[0] != "ask"
    for sentence in ("there is a bug", "that's a bug", "ask Maria to try the soup"):       # nothing of Unity is open
        room(sentence)
        assert not room.r.bugs.rows()
    assert len(asked) >= 2


def examples():
    guide = (Path(__file__).parent.parent / "docs" / "recording.md").read_text(encoding="utf-8")
    return [s for line in guide.splitlines() if line.startswith("- ") for s in re.findall(r'"([^"]+)"', line)]


def test_every_example_in_the_guide_is_understood(room, monkeypatch):
    mine = {f.__name__ for _, f in recording.EARLY}
    said = [s for s in examples() if s != "do things together"]
    assert len(said) > 25
    for sentence in said:
        assert room.a.route_of(sentence) in mine, sentence
        assert not (room.a.routines and room.a.routines.understand(sentence)), sentence


# -- bugs ------------------------------------------------------------------------------------------------------------------------------------------


def test_a_bug_with_everything(filled, monkeypatch, tmp_path):
    file = tmp_path / "Player.log"
    file.write_text("", encoding="utf-8")
    monkeypatch.setattr(unitylog, "player_log", lambda path: file)
    filled.play(GAME, 1)
    file.write_text(UNITY, encoding="utf-8")
    filled.play(GAME, 1)
    assert filled("Log that bug: the door doesn't open") == "Logged."
    row = filled.r.bugs.rows()[0]
    assert (row["words"], row["project"], row["n"], row["open"], len(row["errors"])) == ("The door doesn't open", "Cheese Game", 1, True, 3) and row["picture"]
    clip = filled.r.bugs.video(row)
    assert "Cheese Game bug 1 " in clip["file"] and Path(clip["file"]).is_file()
    copied = filled.r.bugs.as_text([row])
    assert copied.startswith("- [ ] **The door doesn't open** (Cheese Game, ") and "- Error in Door, line 42: `NullReferenceException" in copied and "- Video: Cheese Game bug 1" in copied
    filled.r.bugs.delete(row["id"])
    assert not Path(clip["file"]).exists() and not filled.r.clips.rows()


def test_what_happened_is_asked_once(filled):
    assert filled("that's a bug") == "What happened?"
    assert len(filled.r.bugs.rows()) == 1           # kept already
    assert filled("Well, the cheese falls through the floor") == "Logged."
    assert filled.r.bugs.rows()[0]["words"] == "The cheese falls through the floor"
    assert filled("log that bug") == "What happened?" and filled("nothing") != "Logged."
    assert filled("log that bug") == "What happened?"
    assert "bugs are open" in filled("how many bugs are open")         # another question isn't the answer
    assert [r["words"] for r in filled.r.bugs.rows()] == ["", "", "The cheese falls through the floor"]
    assert filled("read me the bugs") == "Bug 3. Bug 2. The cheese falls through the floor."


def test_asking_about_bugs_and_fixing_them(room):
    room.front = GAME
    assert room("what bugs are open") == "No bugs are open." and room("how many bugs are open") == "No bugs are open."
    for words_ in ("the door doesn't open", "the red door is too small", "the music stops after the boss", "the menu is empty"):
        assert room(f"log that bug: {words_}") == "Logged, without a video."
    assert room("how many bugs are open") == "Four bugs are open."
    assert room("what bugs are open in cheese game") == "The menu is empty. The music stops after the boss. The red door is too small. And one more."
    assert room("the door bug is fixed") == "I know two like that. Say its number: 2 or 1."
    assert room("bug 1 is fixed") == "Okay, fixed: The door doesn't open."
    assert room("the door bug is fixed") == "Okay, fixed: The red door is too small."
    assert room("the music bug is solved").startswith("Okay") and room("how many bugs are open") == "One bug is open."
    assert room("the music bug is back").startswith("Okay, open again") and room("the ghost bug is fixed") == "I don't know that bug."
    assert "know no bugs in" in room("what bugs are open in some other thing")
    room.r.bugs.add("Another project", OTHER)
    assert room.r.bugs.rows()[0]["n"] == 1 and room.r.bugs.projects() == ["Hollow", "Cheese Game"]


# -- play tests ----------------------------------------------------------------------------------------------------------------------------------------


def walk(test, seconds, where, begin=0):
    for s in range(seconds):
        test.played = begin + s
        x, z = where(s)
        test.told(f"at {x:.1f} 0.0 {z:.1f}")
    test.played = begin + seconds


def test_where_somebody_got_stuck():
    t = playtest.Test("Cheese Game")
    t.told("scene Level1")
    walk(t, 60, lambda s: (s * 4, 0))
    walk(t, 45, lambda s: (240 + s % 2 * 0.3, 0), 60)               # stands at a door
    walk(t, 60, lambda s: (240, s * 4), 105)
    walk(t, 90, lambda s: (240 + 8 * np.sin(s / 2), 240 + 8 * np.cos(s / 2)), 165)       # looks for something
    walk(t, 40, lambda s: (240 + s * 4, 240), 255)
    t.told("died")
    walk(t, 30, lambda s: (s * 4, 0), 296)                            # begins again far away, which is no stuck
    t.told("scene Level2")
    t.told("event found the key")
    walk(t, 30, lambda s: (s * 4, 0), 326)
    got = t.report("closed")
    stuck = [(e["t"], e["words"]) for e in got["lines"] if e["kind"] == "stuck"]
    assert len(stuck) == 2 and 58 <= stuck[0][0] <= 62 and "Stood in one spot for 4" in stuck[0][1] and "in Level1, near 240, 0, 0" in stuck[0][1]
    assert 155 <= stuck[1][0] <= 185 and "Went back and forth in one place" in stuck[1][1]
    assert [(s["name"], s["deaths"], round(s["seconds"], -1)) for s in got["scenes"]] == [("Level1", 1, 330), ("Level2", 0, 30)]
    assert got["exact"] and got["lines"][-1]["words"] == "Closed the game in Level2, 61 seconds after dying."
    assert playtest.in_words(got, "Fame") == "Fame played Cheese Game for 6 minutes, died once and got stuck twice."


@pytest.mark.parametrize("scale", (0.01, 1, 100))
def test_a_normal_walk_is_not_stuck(scale):
    """However large the world is. Short stops belong to playing."""
    rng, t = np.random.default_rng(3), playtest.Test()
    x = z = 0.0
    for s in range(600):
        t.played = s
        if s % 40 > 8:
            x, z = x + scale * (3 + rng.normal()), z + scale * rng.normal() * 2
        t.path.append((s, x, 0.0, z, ""))
    assert playtest.stuck(t.path) == []


def test_from_outside_only_a_still_picture_is_seen(room):
    t = playtest.Test("Hollow")
    for n in range(12):
        t.played = n * 10
        frame = room.frame if 3 <= n < 9 else np.random.default_rng(n).integers(0, 255, (240, 320, 3), np.uint8)
        t.picture(frame, 100 if n > 3 else 1)
    got = t.report("stopped")
    assert not got["exact"] and [e["words"] for e in got["lines"] if e["kind"] == "still"] == ["Hardly anything moved for 60 seconds, and nobody touched the keyboard or the mouse."]
    assert 0 < len(got["stills"]) <= 8 and "after" not in got["lines"][-1]["words"]
    black = playtest.Test()
    black.picture(np.zeros((240, 320, 3), np.uint8), 0)
    assert not black.pictures


def test_nobody_is_named_in_an_error():
    assert playtest.hidden(r"No file C:\Users\Anna Maria\Cheese\a.png") == r"No file C:\Users\...\Cheese\a.png" and playtest.hidden("in /home/anna/x") == "in /home/.../x"


def through(room, clock, sight, seconds):
    room.front = sight
    for _ in range(seconds):
        clock[0] += 1
        room.r.tests.step(sight)


def test_a_play_test_here(room, monkeypatch, tmp_path):
    file, clock = tmp_path / "Player.log", [0.0]
    file.write_text("[cheddar] scene Level1\n", encoding="utf-8")
    monkeypatch.setattr(unitylog, "player_log", lambda path: file)
    room.r.tests.clock = lambda: clock[0]
    assert "write down what you say" in room("start a play test")
    assert room("yes").startswith("Okay") and room("start a play test") == "A play test is running already."
    through(room, clock, None, 5)
    through(room, clock, GAME, 30)
    ears = SimpleNamespace(ears=SimpleNamespace(voiceprint=lambda samples: np.zeros(4, np.float32)))
    monkeypatch.setattr("cheddar.voice.is_a_cheddar", lambda vector: False)
    assert room.r.tests.hears(ears, "Where do I go now?", np.zeros(1600))
    with open(file, "a", encoding="utf-8") as f:
        f.write(UNITY)
    through(room, clock, GAME, 5)
    through(room, clock, None, 40)
    assert not room.r.tests.hears(ears, "What's for dinner?", np.zeros(1600))     # said while something else was in front
    through(room, clock, GAME, 5)
    room.alive = False
    through(room, clock, None, 1)
    assert not room.r.tests.test and room.said == ["The report of the play test is on my Tools page."]
    got = room.r.tests.shelf.rows()[0]["report"]
    kinds = [e["kind"] for e in got["lines"]]
    assert got["exact"] and 38 <= got["seconds"] <= 41 and got["scenes"][0]["name"] == "Level1" and kinds[-1] == "end" and {"said", "away", "error"} <= set(kinds)
    assert "Where do I go now?" in [e["words"] for e in got["lines"]] and "dinner" not in json.dumps(got)
    assert room("how did the play test go") == f"Somebody played Cheese Game for {got['seconds']} seconds."


def test_a_play_test_that_never_begins(room, monkeypatch):
    room("start a play test")
    room("no")
    assert room("stop the play test") == "Okay, no play test." and room("stop the play test") == "No play test is running."
    room("start a play test of Cheese Game")
    room.r.tests.step(OTHER)
    assert not room.r.tests.test.sight          # another game is nobody's business
    room.r.tests.test.asked -= playtests.WAIT + 1
    room.r.tests.step(None)
    assert not room.r.tests.test and room.said[-1].startswith("I didn't see Cheese Game")


@pytest.fixture
def two(tmp_path):
    """Two linked homes with recording."""
    homes = []
    for name in ("Tsiv", "Fame"):
        n = Neighbour(tmp_path / name)
        n.name = name
        n.front, n.alive = None, True
        n.r = n.assistant.tools.recording = recording.Recording(n.assistant, n.kit, look=lambda n=n: n.front, grab=lambda window=None: np.random.default_rng().integers(0, 255, (240, 320, 3), np.uint8),
                                                                tool=ffmpeg.Tool(tmp_path / name / "tool", "ffmpeg"), listen=None, running=lambda process, n=n: n.alive)
        n.assistant._need_owner = lambda *_: None
        n.friend = lambda n=n: n.friends.link.friends()[0]
        homes.append(n)
    link(*homes, together=True)
    yield homes
    for n in homes:
        n.close()


def test_a_friend_plays_and_nothing_goes_over_without_two_yeses(two):
    me, fame = two
    said = lambda home, sentence: home.assistant.handle(sentence, None).text
    assert said(me, "ask Fame to play test Cheese Game") == "I asked Fame."
    fame.is_playing = True
    fame.r.tests.tick()
    assert not fame.said            # not while they play something
    fame.is_playing = False
    fame.r.tests.tick()
    assert fame.said == ["Tsiv would like to see how you play cheese game. Say yes or no."] or fame.said == ["Tsiv would like to see how you play Cheese Game. Say yes or no."]
    assert "write down" in said(fame, "yes") and said(fame, "no") == "Okay. Just start the game."
    soon(lambda: any("is going to play" in s for s in me.said))
    clock = [0.0]
    fame.r.tests.clock = lambda: clock[0]
    through(fame, clock, OTHER, 5)
    assert not fame.r.tests.test.sight
    through(fame, clock, GAME, 60)
    fame.alive = False
    through(fame, clock, None, 1)
    assert not me.r.tests.shelf.rows()
    fame.r.tests.tick()
    assert re.fullmatch(r"Send the report to Tsiv\? It has the times and \d pictures? of the game\.", fame.said[-1])
    assert said(fame, "yes") == "Okay."
    got = soon(me.r.tests.shelf.rows)[0]
    assert got["who"] == "Fame" and not got["mine"] and got["report"]["seconds"] in (59, 60)
    stills = me.r.tests.files(got)
    assert stills and all(me.store.snapshot_path(name).is_file() for _, name in stills)
    me.r.tests.remove(got["id"])
    assert not me.r.tests.pictures.rows()
    soon(lambda: fame.r.tests.shelf.rows()[0]["sent"] == "Tsiv")
    assert any(s.startswith("The play test from Fame is here. Fame played Cheese Game") for s in soon(lambda: [s for s in me.said if "is here" in s]))


def test_a_friend_who_says_no_or_has_it_switched_off(two):
    me, fame = two
    me.r.tests.ask(me.friend(), "Cheese Game")
    fame.r.tests.tick()
    assert fame.assistant.handle("no", None).text == "Okay, I'll say no." and not fame.r.tests.test
    soon(lambda: any("doesn't want to" in s for s in me.said))
    fame.friends.set_sharing(fame.friend()["id"], together=False)
    with pytest.raises(CheddarError, match="hasn't switched on"):
        me.r.tests.ask(me.friend(), "Cheese Game")
    me.friends.set_sharing(me.friend()["id"], together=False)
    with pytest.raises(CheddarError, match="Switch on doing things together with Fame"):
        me.r.tests.ask(me.friend(), "Cheese Game")


def test_an_answer_nobody_asked_for_is_ignored(two):
    me, fame = two
    fame.r.tests._tell(fame.friend(), True)
    assert not me.said


def test_what_comes_from_a_friend_is_checked():
    jpeg = lambda size: __import__("base64").b64encode(encode_jpeg(np.zeros((size, size, 3), np.uint8))).decode()
    good = {"game": "Cheese\u202e Game\n", "seconds": 60, "exact": True, "scenes": [{"name": "A", "seconds": 5, "deaths": 1, "more": "x"}],
            "lines": [{"t": 1e99, "kind": "said", "words": "hi " * 500}, {"t": 0, "kind": "run", "words": "x"}], "stills": [{"t": 1, "jpeg": jpeg(100)}, {"t": 1, "jpeg": jpeg(3000)}], "evil": 1}
    out = playtest.checked(good)
    assert out["game"] == "Cheese Game" and out["scenes"] == [{"name": "A", "seconds": 5, "deaths": 1}] and len(out["stills"]) == 1 and "evil" not in out
    assert len(out["lines"]) == 1 and out["lines"][0]["t"] == 86400 and len(out["lines"][0]["words"]) <= 300
    for bad in ([], {}, None, {**good, "seconds": "x"}, {**good, "seconds": float("nan")}, {**good, "lines": 5}, {**good, "stills": [{"t": 1, "jpeg": "%%"}]}, {**good, "lines": ["x"]}):
        with pytest.raises(CheddarError):
            playtest.checked(bad)


def test_an_older_cheddar_over_there(two):
    me, fame = two
    del fame.friends.link.parts["playtest"]
    with pytest.raises(CheddarError, match="needs a newer Cheddar"):
        me.r.tests.ask(me.friend(), "Cheese Game")


# -- the devlog -------------------------------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def project(room, tmp_path, monkeypatch):
    """A Unity project inside a git repository."""
    if not shutil.which("git"):
        pytest.skip("there is no git here")
    root = tmp_path / "work"
    (root / "Cheese" / "ProjectSettings").mkdir(parents=True)
    git = lambda *more, **env: subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *more], check=True, capture_output=True,
                                              env={**__import__("os").environ, **env})
    git("init", "-q")
    old = (datetime.now() - timedelta(days=20)).isoformat()
    git("commit", "-q", "--allow-empty", "-m", "Very old", GIT_AUTHOR_DATE=old, GIT_COMMITTER_DATE=old)
    git("commit", "-q", "--allow-empty", "-m", "Doors open with a key\n\nLong story")
    git("commit", "-q", "--allow-empty", "-m", "Η μουσική σταματά")
    monkeypatch.setattr(room.desk, "unity_projects", lambda: [("Cheese Game", root / "Cheese", "6000.0.1f1")])
    return root


def done(room):
    soon(lambda: not room.r.devlogs.busy.locked())


def test_a_devlog_without_a_key(room, project):
    room.front = GAME
    room("log that bug: the door doesn't open")
    room("bug 1 is fixed")
    assert room("write a devlog about this week") == "I'm on it."
    done(room)
    row = room.r.devlogs.shelf.rows()[0]
    assert row["title"] == "Cheese Game, this week" and row["text"] == "Done:\n- Doors open with a key\n- Η μουσική σταματά\n\nFixed bugs:\n- The door doesn't open" and not row["draft"]
    assert room.said[-1] == "The devlog is on my Tools page."
    room("make a devlog for Cheese Game about this month")
    done(room)
    assert "Very old" in room.r.devlogs.shelf.rows()[0]["text"]
    assert room("write a devlog for Tetris") == "I don't know a project called Tetris."


def test_a_devlog_by_claude(room, project, brain):  # noqa: F811
    room.a.brain = claude = brain(message(words(json.dumps({"title": "Doors", "text": "This week the doors open."}))))
    room.r.devlogs.write("Cheese Game", *devlog.period("this week"), "Greek")
    done(room)
    row = room.r.devlogs.shelf.rows()[0]
    assert (row["title"], row["text"], row["draft"]) == ("Doors", "This week the doors open.", True)
    asked = json.dumps(claude.server.requests[-1], ensure_ascii=False)
    assert "in Greek" in asked and "Doors open with a key" in asked and str(project) not in asked


def test_no_git_and_no_repository(tmp_path):
    assert devlog.commits(tmp_path / "nowhere", 0) == [] and devlog.commits(Path(__file__).parent, 0, git=str(tmp_path / "nogit")) == []


def test_a_summary_by_claude(room, brain):  # noqa: F811
    room.a.brain = brain(message(words(json.dumps({"lines": ["Nobody finds the key."] * 9}))))
    t = playtest.Test("Cheese Game")
    t.played = 60
    t.note("said", "Where is the key?")
    number = room.r.tests.keep(t.report("closed"))
    assert room.r.tests.sum_up(number).count("\n") == 4
    room.a.store.ghost = True
    with pytest.raises(CheddarError):
        room.r.tests.sum_up(number)


# -- the page ----------------------------------------------------------------------------------------------------------------------------------------------


def test_the_page(web, monkeypatch):  # noqa: F811
    r = web.a.tools.recording
    assert ok(web("GET", "/api/clips"))["clips"] == [] and not ok(web("GET", "/api/clips"))["on"]
    monkeypatch.setattr(r, "grab", lambda window=None: None)
    assert ok(web.post("/api/bugs/add", {"words": "The door"}))["text"] == "Logged, without a video."
    bug = ok(web("GET", "/api/bugs"))["bugs"][0]
    ok(web.post("/api/bugs/change", {"id": bug["id"], "words": "<b>The door</b>", "fixed": True}))
    assert ok(web("GET", f"/api/bugs/text?ids={bug['id']},x"))["text"].startswith("- [x] **<b>The door</b>**")
    ok(web.post("/api/playtest/start", {"words": True}))
    assert ok(web("GET", "/api/playtests"))["running"] == {"game": "", "waiting": True, "words": True} and not web.a.pending
    ok(web.post("/api/playtest/stop", {}))
    report = {"game": "G", "seconds": 5, "exact": True, "scenes": [], "stills": [], "lines": [{"t": 1, "kind": "said", "words": "hm"}, {"t": 5, "kind": "end", "words": "Closed the game."}]}
    number = r.tests.keep(report)
    assert web.post("/api/playtest/line", {"id": number, "line": 0, "words": "another"})[0] == 409
    ok(web.post("/api/playtest/line", {"id": number, "line": 0, "words": 'Said: "hm"'}))
    assert "hm" not in ok(web("GET", f"/api/playtest/text?id={number}"))["text"]
    for path in ("/api/bugs/add", "/api/bugs/change", "/api/bugs/remove", "/api/clips/show", "/api/clips/remove", "/api/clips/send", "/api/clips/make", "/api/playtest/ask", "/api/playtest/answer", "/api/playtest/send",
                 "/api/playtest/line", "/api/playtest/summary", "/api/devlog/write", "/api/devlog/change"):
        for data in ({}, {"id": "x"}, {"id": 999999, "words": 5, "friend": [], "line": 3, "text": "a", "title": "b"}):
            status, answer = web.post(path, data)
            assert 400 <= status < 500, (path, data, status, answer)
    status, script = web("GET", "/CheddarPlaytest.cs")
    assert status == 200 and web("GET", "/clip.mp4?id=../x")[0] == 200


def test_forget_everything(filled):
    filled("clip that")
    filled("log that bug: the door")
    filled("start a play test")
    file = Path(filled.r.clips.last()["file"])
    recording.forget(filled.a)
    filled.a.store.forget_everything()
    assert not filled.r.clips.rows() and not filled.r.bugs.rows() and not filled.r.tests.test and not filled.r.recorder.pictures
    assert file.is_file()           # an ordinary file in the user's own folder, as the guide says


def test_a_restart_keeps_what_was_kept(filled, tmp_path):
    filled("log that bug: the door")
    again = Room(filled.a.store, tmp_path / "again", tool=filled.r.tool)
    assert again.r.recorder.on and again.r.bugs.rows()[0]["words"] == "The door" and again.r.clips.rows()
    again.r.stop()


def test_the_thread_looks_only_while_it_has_to(room):
    looks = []
    room.r.seen = lambda: looks.append(1)
    room.r.start()
    soon(lambda: room.r.thread.is_alive())
    assert not looks
    room.r.tool.given = "/nowhere/ffmpeg"
    room.r.switch(True)
    soon(lambda: looks)
    begun = time.monotonic()
    room.r.stop()
    assert time.monotonic() - begun < 5 and not room.r.thread.is_alive()


# -- on a real Windows computer ----------------------------------------------------------------------------------------------------------------------------------


@windows
def test_windows_records_the_screen(tmp_path):
    """Everything together, as tools/try/recording.py does it. Needs the internet for ffmpeg."""
    import runpy
    script = runpy.run_path(str(Path(__file__).parent.parent / "tools" / "try" / "recording.py"))
    script["main"](tmp_path)


@windows
def test_windows_sound_fails_politely():
    sound = loopback.Sound(5)
    ears = loopback.Loopback(sound)
    time.sleep(1.5)
    ears.stop()
    assert not ears.thread.is_alive() and isinstance(ears.trouble, str)
