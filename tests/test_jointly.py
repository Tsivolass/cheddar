"""Two friends together over the link: one shows a window to the other, and both listen to the same music.

Two real Cheddars over local sockets. Windows, Spotify and the clock of nothing else are pretended."""

import json
import random
import threading
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from conftest import voice
from nearby_homes import Neighbour, friend, link, soon

from cheddar import CheddarError, tools

tools.load()        # first, as Cheddar does it: of two parts that know the same words, the later one in the list is asked first

from cheddar import desktop, jointly, myscreen, ourmusic, pc, screenwire, theirscreen, windowshot  # noqa: E402
from cheddar.commands import normalise  # noqa: E402
from cheddar.music import Spotify  # noqa: E402

EDITOR = desktop.Window(11, "code", "Γιώργος.py - Editor", "x", False, (100, 50, 740, 450), 1.0, 1)
BANK = desktop.Window(12, "firefox", "Eurobank e-Banking", "x", False, (0, 0, 640, 400), 1.0, 2)


def page(seed=0):
    """Something like a window with text in it."""
    picture = np.full((400, 640, 3), 245, np.uint8)
    for n in range(10):
        cv2.putText(picture, f"line {n} of text {seed}", (12, 30 + 36 * n), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (20, 20, 20), 2, cv2.LINE_AA)
    return picture


class Pretend:
    """A computer with windows on it."""

    ready = True

    def __init__(self):
        self.all, self.pictures = [EDITOR, BANK], {EDITOR.handle: page(), BANK.handle: page(7)}
        self.states, self.is_locked, self.marks, self.signs, self.grabbed = {}, False, [], [], []
        self.screen = np.full((720, 1280, 3), 90, np.uint8)

    def front(self):
        return self.all[0]

    def windows(self):
        return list(self.all)

    def window(self, handle):
        return next((w for w in self.all if w.handle == handle), None)

    def screens(self):
        return [(0, 0, 1280, 720), (1280, 0, 2560, 720)]

    def box(self, handle):
        return self.window(handle).box

    def state(self, handle):
        return self.states.get(handle, "there") if self.window(handle) else "gone"

    def grab(self, handle):
        self.grabbed.append(handle)
        return self.pictures[handle].copy() if handle in self.pictures else None

    def grab_screen(self, place):
        self.grabbed.append(place)
        return self.screen.copy()

    def locked(self):
        return self.is_locked

    def draw(self, image, left, top, seconds=None):
        thing = SimpleNamespace(image=image, left=left, top=top, seconds=seconds, shown=True)
        thing.close = lambda: setattr(thing, "shown", False)
        self.marks.append(thing)
        return thing

    def sign(self, words):
        self.signs.append(words)
        return SimpleNamespace(close=lambda: self.signs.append("closed"))


class Speaker(Spotify):
    """A pretend Spotify: one device, songs that run by the clock, and answers that take a while."""

    SONGS = {"Aaa1": ("Hotel California", "Eagles", 300), "Bbb2": ("Zorba", "Theodorakis", 200), "Ccc3": ("Short Song", "Nobody", 6)}

    def __init__(self, delay=0.0, wobble=0.0, seed=1):
        super().__init__(None)
        self.delay, self.wobble, self.chance = delay, wobble, random.Random(seed)
        self.uri, self.playing, self.at, self.since = None, False, 0.0, time.monotonic()
        self.failing, self.missing, self.commands, self.lock = 0, set(), [], threading.Lock()

    connected = True

    def position(self):
        return self.at + (time.monotonic() - self.since) * self.playing

    def put(self, uri=None, playing=None, at=None):
        """As somebody does with their own hand."""
        with self.lock:
            at = self.position() if at is None else at
            self.uri, self.playing = uri or self.uri, self.playing if playing is None else playing
            self.at, self.since = at, time.monotonic()

    def _item(self, code):
        name, by, length = self.SONGS[code]
        return {"uri": f"spotify:track:{code}", "name": name, "artists": [{"name": by}], "duration_ms": length * 1000}

    def _search(self, kind, words):
        return [self._item(code) for code, (name, *_) in self.SONGS.items() if name.lower().split()[0] in words.lower()]

    def _device(self, asked=""):
        return "dev"

    def _call(self, method, path, data=None, **query):
        took = self.delay + self.chance.uniform(0, self.wobble)
        time.sleep(took / 2)
        with self.lock:
            if self.failing:
                raise CheddarError("I can't reach Spotify right now.")
            if method != "GET":
                self.commands.append((path.rsplit("/", 1)[1], data, query))
            if path == "/me/player" and method == "GET":
                out = self.uri and {"is_playing": self.playing, "progress_ms": int(self.position() * 1000), "item": self._item(self.uri.rsplit(":", 1)[1])}
            elif path.startswith("/tracks/"):
                out = {"is_playable": path.rsplit("/", 1)[1] not in self.missing}
            else:
                out = None
                if path.endswith("/play"):
                    self.uri, self.at, self.playing = data["uris"][0], data["position_ms"] / 1000, True
                elif path.endswith("/pause"):
                    self.at, self.playing = self.position(), False
                elif path.endswith("/seek"):
                    self.at = query["position_ms"] / 1000
                self.since = time.monotonic()
        time.sleep(took / 2)
        return out


@pytest.fixture
def make(tmp_path, monkeypatch):
    homes = []

    def one(name="tsiv"):
        h = Neighbour(tmp_path / name)
        h.assistant._need_owner = h.assistant._may_change = h.assistant._known_voice = lambda *_: None
        h.computer = Pretend()
        monkeypatch.setattr(jointly, "Real", lambda: h.computer)
        jointly.add(h.assistant, h.kit)
        h.screen, h.view, h.music = (h.assistant.tools.myscreen, h.assistant.tools.theirscreen, h.assistant.tools.ourmusic)
        h.spotify = h.assistant.hands.spotify = Speaker()
        h.name = name.capitalize()
        homes.append(h)
        return h
    yield one
    for h in homes:
        for part in (h.screen, h.view, h.music):
            part.stop()
        h.close()
    soon(lambda: not [t for t in threading.enumerate() if t.name in ("screen", "our music")])


@pytest.fixture
def two(make):
    tsiv, fame = make("tsiv"), make("fame")
    link(tsiv, fame, together=True)
    return tsiv, fame


def hear(home, said, who=None):
    return home.assistant.handle(said, who).text


def showing(tsiv, fame, said="show Fame this window"):
    assert hear(tsiv, said) == "I'm asking Fame."
    soon(lambda: fame.said)
    assert hear(fame, "yes") == "Okay."
    soon(lambda: fame.view.view and fame.view.view.number)


def seen(home):
    """The picture that the page gets."""
    number, jpeg = home.view.picture(0)
    return cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR) if jpeg else None


def near(a, b, within=8):
    return a is not None and a.shape == b.shape and np.abs(a.astype(int) - b).mean() < within


# -- the pictures on the line -------------------------------------------------------------------------------------------------------


def test_only_what_changed_goes_and_arrives_as_it_was():
    before = np.full((1080, 1920, 3), 255, np.uint8)
    assert not screenwire.changed(before, before.copy()).any() and screenwire.changed(None, before).all()
    after = before.copy()
    cv2.putText(after, "typed", (700, 500), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 0), 2)
    squares = screenwire.changed(before, after)
    assert 1 <= squares.sum() <= 4 and len(screenwire.rectangles(squares)) == 1
    canvas = before.copy()
    sent = [m for r in screenwire.rectangles(squares) for m in screenwire.encode(after, r, 80)]
    assert all(screenwire.paint(canvas, m) for m in sent) and near(canvas, after, 1) and sum(map(len, sent)) < 20_000
    noise = np.random.default_rng(1).integers(0, 255, (1080, 1920, 3), np.uint8)       # the worst there is: it is cut into pieces that fit
    pieces = screenwire.encode(noise, (0, 0, 15, 9), 80)
    assert len(pieces) > 1 and max(map(len, pieces)) <= screenwire.PIECE + 4
    canvas = np.zeros_like(noise)
    assert all(screenwire.paint(canvas, m) for m in pieces) and canvas[1000:].any()


def test_rectangles_cover_exactly_what_changed():
    chance = np.random.default_rng(3)
    for _ in range(200):
        squares = chance.random((chance.integers(1, 9), chance.integers(1, 12))) < 0.4
        covered = np.zeros(squares.shape, int)
        for column, row, columns, rows in screenwire.rectangles(squares):
            covered[row:row + rows, column:column + columns] += 1
        assert (covered == squares).all()


def test_what_a_friend_sends_is_checked_before_it_is_opened(monkeypatch):
    canvas = np.zeros((300, 300, 3), np.uint8)
    good = screenwire.encode(np.full((128, 128, 3), 200, np.uint8), (0, 0, 1, 1), 80)[0]
    assert screenwire.paint(canvas, good)
    opened = []
    monkeypatch.setattr(screenwire.cv2, "imdecode", lambda *a: opened.append(1))
    huge = cv2.imencode(".jpg", np.zeros((3000, 3000, 3), np.uint8))[1].tobytes()
    png = cv2.imencode(".png", np.zeros((8, 8, 3), np.uint8))[1].tobytes()
    for bad in (b"", b"\0" * 4, b"\0\0\0\0" + png, b"\0\0\0\0" + huge, b"\x01\x00\x01\x00" + good[4:], b"\0\x07\0\0" + good[4:], b"\0\0\0\0\xff\xd8\xff"):
        assert not screenwire.paint(canvas, bad), bad[:12]
    assert not opened
    assert screenwire.size_of(1920, 1080) and not screenwire.size_of(5000, 100) and not screenwire.size_of("640", 400) and not screenwire.size_of(True, 400)


# -- the screen ------------------------------------------------------------------------------------------------------------------------


def test_a_window_is_shown_pointed_at_and_stopped(two, monkeypatch):
    monkeypatch.setattr(myscreen, "SHARPEN", 0.0)
    tsiv, fame = two
    assert hear(tsiv, "show Fame this window") == "I'm asking Fame."
    soon(lambda: fame.said)
    assert fame.said == ["Tsiv wants to show you a window. Say yes or no."] and fame.alerts == fame.said
    assert seen(fame) is None and tsiv.computer.grabbed == [11], "one look to see that it can be taken, and nothing before the yes"
    assert hear(fame, "yes") == "Okay." and fame.shown == ["tools#screen"]
    soon(lambda: near(seen(fame), page()))
    assert fame.view.shown()["title"] == "Γιώργος.py - Editor" and tsiv.screen.shown()["phase"] == "live"
    assert tsiv.noted[-1] == "Fame sees your window \u201cΓιώργος.py - Editor\u201d now." and tsiv.computer.signs[0].startswith("Fame sees")
    assert set(tsiv.computer.grabbed) == {11}, "that window and nothing else"
    tsiv.computer.pictures[11] = page(2)
    soon(lambda: near(seen(fame), page(2)))

    assert fame.view.point(0.5, 0.25)
    soon(lambda: tsiv.computer.marks)
    mark, (image, middle) = tsiv.computer.marks[0], myscreen.mark("Fame", 1.0)
    assert (mark.left + middle, mark.top + middle) == (100 + 320, 50 + 100) and mark.seconds == 3 and mark.image.shape == image.shape
    for bad in ([2, 0], ["0", 0], [0.5], [True, 0], None):
        tsiv.screen._point(tsiv.screen.share, bad)
    assert len(tsiv.computer.marks) == 1

    tsiv.computer.states[11] = "minimised"
    soon(lambda: fame.view.shown()["state"] == "minimised")
    assert near(seen(fame), page(2)), "the last picture stays"
    assert not fame.view.point(0.5, 0.5)
    del tsiv.computer.states[11]
    soon(lambda: fame.view.shown()["state"] == "")

    assert hear(tsiv, "stop showing") == "Okay, Fame doesn't see it any more."
    soon(lambda: not fame.view.view)
    soon(lambda: "Tsiv stopped showing." in fame.said)
    assert seen(fame) is None and tsiv.screen.share is None and not mark.shown
    soon(lambda: "closed" in tsiv.computer.signs)
    assert hear(tsiv, "stop sharing my screen") == "I'm not showing anything."
    assert not mine(tsiv, "stop showing"), "then these words are for the ring on the screen"
    assert not [s for s in tsiv.said if "lost" in s]


@pytest.mark.parametrize("end, sentence", [
    ("closed", "The window is closed, so I stopped showing."), ("locked", "The computer is locked, so I stopped showing."),
    ("ghost", "Ghost mode is on, so I stopped showing."), ("late", "That was two hours, so I stopped showing."),
    ("off", "Showing things to Fame was switched off.")])
def test_it_ends_by_itself(two, end, sentence):
    tsiv, fame = two
    showing(tsiv, fame)
    if end == "closed":
        tsiv.computer.all.remove(EDITOR)
    elif end == "locked":
        tsiv.computer.is_locked = True
    elif end == "ghost":
        tsiv.store.ghost = True
    elif end == "late":
        tsiv.screen.clock = lambda: time.monotonic() + 7300
    else:
        tsiv.friends.link.set_sharing("Fame", together=False)
    soon(lambda: sentence in tsiv.said + tsiv.noted)
    soon(lambda: not fame.view.view)


def test_the_friend_can_stop_or_say_no(two):
    tsiv, fame = two
    showing(tsiv, fame, "show my screen to Fame")
    assert near(seen(fame), tsiv.computer.screen) and fame.view.shown()["kind"] == "screen"
    assert hear(fame, "stop watching Tsiv's screen") == "Okay, I closed what Tsiv was showing."
    soon(lambda: "Fame stopped looking." in tsiv.said)
    assert tsiv.screen.share is None
    fame.said.clear()
    assert hear(tsiv, "show Fame my other screen") == "I'm asking Fame."
    soon(lambda: fame.said)
    assert hear(fame, "no") == "Okay."
    soon(lambda: "Fame said no." in tsiv.said)
    assert (1280, 0, 2560, 720) not in tsiv.computer.grabbed, "nothing of a screen is looked at before the yes"


def test_the_switch_is_needed_on_both_sides(make):
    tsiv, fame = make("tsiv"), make("fame")
    link(tsiv, fame)
    assert hear(tsiv, "show Fame this window") == "First switch on Do things together for Fame, on the Settings page."
    tsiv.friends.link.set_sharing("Fame", together=True)
    assert hear(tsiv, "show Fame this window") == "Fame hasn't switched on Do things together yet." and not fame.said
    assert hear(tsiv, "listen together with Fame") == "Fame hasn't switched on Do things together yet."
    assert tsiv.screen.share is None and tsiv.music.session is None


def test_private_windows_are_asked_about_and_not_followed_into(two):
    tsiv, fame = two
    tsiv.computer.all = [BANK, EDITOR]
    assert hear(tsiv, "show Fame this window") == "That looks private. Show it to Fame anyway?"
    assert tsiv.screen.share is None and not tsiv.computer.grabbed
    assert hear(tsiv, "yes") == "I'm asking Fame."
    soon(lambda: fame.said)
    hear(fame, "yes")
    soon(lambda: near(seen(fame), page(7)))
    tsiv.screen.end()
    soon(lambda: not fame.view.view)
    soon(lambda: "closed" in tsiv.computer.signs)

    tsiv.computer.all = [EDITOR, BANK]          # an ordinary one, which then turns to the bank
    fame.said.clear()
    showing(tsiv, fame)
    tsiv.computer.all[0] = EDITOR._replace(title="Eurobank e-Banking - Editor")
    soon(lambda: fame.view.shown()["state"] == "hidden")
    taken = len(tsiv.computer.grabbed)
    tsiv.computer.pictures[11] = page(9)
    until = time.monotonic() + 0.5
    soon(lambda: time.monotonic() > until)
    assert near(seen(fame), page()) and len(tsiv.computer.grabbed) == taken


def test_what_can_not_be_shown(two):
    tsiv, fame = two
    tsiv.computer.pictures[11] = np.zeros((400, 640, 3), np.uint8)
    assert hear(tsiv, "show Fame this window") == myscreen.NOT_ALONE and not tsiv.computer.signs
    tsiv.computer.is_locked = True
    assert "locked" in hear(tsiv, "show Fame my screen")
    tsiv.computer.is_locked, tsiv.computer.ready = False, False
    assert hear(tsiv, "show Fame my screen") == "I can only show the screen of a computer with Windows."
    tsiv.computer.ready, tsiv.store.ghost = True, True
    assert hear(tsiv, "show Fame my screen") == "Ghost mode is on, so I don't show anything." and not fame.said
    tsiv.store.ghost = False
    fame.is_quiet = True
    assert hear(tsiv, "show Fame my screen") == "Fame can't look right now." and not fame.said


def test_a_stranger_shows_nothing(two):
    tsiv, fame = two
    del tsiv.assistant._need_owner
    tsiv.store.enroll("tsiv", "bypass", [1.0, 0.0])
    assert "only show your screen" in hear(tsiv, "show Fame this window", voice())
    assert tsiv.screen.share is None and not tsiv.computer.grabbed


def test_on_a_call(two):
    """A call has the word otherwise."""
    tsiv, fame = two
    for home, other in ((tsiv, "Fame"), (fame, "Tsiv")):
        home.assistant.calls.call = SimpleNamespace(state="talking", name=other, friend={"name": other}, id="x", speaker=None, handset=None, leaving=False)
        home.assistant.calls.words = None
    assert hear(tsiv, "show Fame this window", voice()) == "I'm asking Fame."
    soon(lambda: fame.said)
    assert hear(fame, "yes", voice()) == "Okay."
    soon(lambda: fame.view.view and fame.view.view.number)
    assert hear(tsiv, "stop showing", voice()) == "Okay, Fame doesn't see it any more."
    assert hear(tsiv, "what time is it", voice()) == "Not during a call. Say hang up first."
    tsiv.assistant.calls.call = fame.assistant.calls.call = None


def test_a_friend_who_sends_rubbish(two):
    tsiv, fame = two
    for what in ({"step": "ask", "id": "nonsense"}, {"step": "ask"}, {"step": "show", "id": "0" * 16}, {"step": "yes", "id": "0" * 16}):
        status, _ = fame.friends.link.near(friend(fame)["id"], {"do": "screen", **what})
        assert status == "failed", what
    assert not tsiv.said and tsiv.view.view is None and tsiv.screen.share is None


def test_how_fast_it_is(two, capsys):
    """Over a local line: from a change to it being there, what a second costs, and how many bytes."""
    tsiv, fame = two
    tsiv.computer.pictures[11] = screenwire.fit(cv2.resize(page(), (1920, 1080)))
    showing(tsiv, fame)
    delays = []
    for n in range(1, 8):
        picture = tsiv.computer.pictures[11].copy()
        cv2.rectangle(picture, (900, 500), (1100, 560), (n * 30, 0, 0), -1)
        before, began = fame.view.view.number, time.monotonic()
        tsiv.computer.pictures[11] = picture
        soon(lambda b=before, v=n * 30: fame.view.view.number > b and abs(int(fame.view.view.canvas[530, 1000, 0]) - v) < 25)
        delays.append(time.monotonic() - began)
    print(json.dumps({"median delay in seconds": round(sorted(delays)[3], 3)}))
    assert sorted(delays)[3] < 5


def test_a_slow_line_gets_blurrier_pictures_and_never_old_ones(two, monkeypatch):
    """A line on which nothing arrives back until it is let: only two pictures are on the way, and the quality goes down."""
    monkeypatch.setattr(myscreen, "EVERY", 0.02)
    monkeypatch.setattr(myscreen, "SHARPEN", 0.1)
    tsiv, _ = two
    now, sent, qualities = [0.0], [], []
    encode = screenwire.encode
    monkeypatch.setattr(screenwire, "encode", lambda picture, rectangle, quality: qualities.append(quality) or encode(picture, rectangle, quality))
    part = tsiv.screen
    part.clock = lambda: now[0]
    s = myscreen.Share("0" * 16, friend(tsiv), "window", 11, None, "t", False, 0.0)
    s.wire = SimpleNamespace(send=lambda kind, data: sent.append(json.loads(data) if kind == b"E" else None))
    frames = lambda: [m["done"] for m in sent if m and "done" in m]
    part.share = s
    t = threading.Thread(target=part._send, args=(s,), daemon=True)
    t.start()

    def changes():
        tsiv.computer.pictures[11] = page(len(tsiv.computer.grabbed))
    soon(lambda: changes() or len(frames()) == 2)
    until = time.monotonic() + 0.3
    soon(lambda: changes() or time.monotonic() > until)
    assert frames() == [1, 2], "nothing is queued behind what hasn't arrived"
    now[0] = 1.0
    part._arrived(s, 1)
    part._arrived(s, 2)
    part._arrived(s, "nonsense")
    assert s.quality == 50
    soon(lambda: changes() or len(frames()) == 3)
    assert qualities[-1] == 50

    def all_arrive():               # and then nothing moves any more
        now[0] += 0.2
        for number in list(s.sent_at):
            part._arrived(s, number)
        return qualities[-1] == screenwire.STILL
    soon(all_arrive)
    s.over.set()
    t.join(3)
    assert not t.is_alive()


def test_the_real_computer_has_everything_that_is_asked_of_it():
    assert {n for n in dir(Pretend) if not n.startswith("_")} <= set(dir(windowshot.Real))


@pytest.mark.skipif(not pc.WINDOWS, reason="needs real windows")
def test_a_real_window_alone_on_windows(tmp_path):
    from window import Real, until
    one = Real(tmp_path)
    try:
        here = windowshot.Real
        found = lambda: next((w for w in here.windows() if w.title == "Cheddar test window"), None)
        until(found)
        handle = found().handle
        assert here.window(handle).title == "Cheddar test window"
        assert here.state(handle) == "there" and not here.locked() and here.screens()[0][:2] == (0, 0)
        box, alone = here.box(handle), here.grab(handle)
        assert alone is not None and alone.max() > 200 and abs(alone.shape[1] - (box[2] - box[0])) <= 2 and abs(alone.shape[0] - (box[3] - box[1])) <= 2
        cover = here.draw(np.full((box[3] - box[1], box[2] - box[0], 4), (0, 0, 255, 255), np.uint8), box[0], box[1])
        try:
            assert cover.shown
            covered = here.grab(handle)
            assert np.abs(covered.astype(int) - alone).mean() < 10, "what lies over it is not in the picture"
        finally:
            cover.close()
        whole = here.grab_screen(here.screens()[0])
        assert whole is not None and whole.shape[1] == here.screens()[0][2]
        import ctypes
        ctypes.windll.user32.ShowWindow(ctypes.c_void_p(handle), 6)
        until(lambda: here.state(handle) == "minimised")
    finally:
        one.close()
    until(lambda: here.state(handle) == "gone")


# -- music -----------------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def quick(monkeypatch):
    """The waits of the music, made short."""
    for name, value in (("LEAD", 0.5), ("POLL", 0.15), ("HEARTBEAT", 0.3), ("CORRECT_EVERY", 0.5), ("OFF", 0.5)):
        monkeypatch.setattr(ourmusic, name, value)
    monkeypatch.setattr(ourmusic.OurMusic, "_settle", staticmethod(lambda player: 2 * player.delay + 0.3))


def listening(tsiv, fame, said="play Hotel California for us both"):
    assert hear(tsiv, said) == "I'm asking Fame."
    soon(lambda: fame.said)
    assert hear(fame, "yes") == "Okay."


def together(a, b, uri=None, playing=True, within=1.5):
    """Do both play the same, at the same place?"""
    one, two_ = a.spotify, b.spotify
    return one.uri and one.uri == two_.uri and (uri is None or one.uri.endswith(uri)) and one.playing == two_.playing == playing and abs(one.position() - two_.position()) < within


def test_the_same_song_in_two_homes(two, quick):
    tsiv, fame = two
    tsiv.spotify.delay, fame.spotify.delay, fame.spotify.wobble = 0.05, 0.6, 0.4       # one answers fast, the other slowly and unevenly
    listening(tsiv, fame)
    assert fame.said == ["Tsiv wants to listen to Hotel California by Eagles with you. Shall we?"]
    soon(lambda: together(tsiv, fame, "Aaa1"), 15)
    soon(lambda: tsiv.music.shown()["apart"] is not None and tsiv.music.shown()["apart"] <= 1.5, 15)
    assert hear(fame, "add Zorba to our queue") == "Added Zorba by Theodorakis to our queue."
    assert hear(tsiv, "what's next in our queue") == "Next is Zorba by Theodorakis."
    soon(lambda: hear(fame, "what is next in our queue") == "Next is Zorba by Theodorakis.")
    assert hear(fame, "pause") == "Okay."
    soon(lambda: together(tsiv, fame, "Aaa1", playing=False))
    assert hear(tsiv, "play") == "Okay."
    soon(lambda: together(tsiv, fame, "Aaa1"), 15)
    assert hear(fame, "skip this one") == "Okay."
    soon(lambda: together(tsiv, fame, "Bbb2"), 15)
    assert hear(tsiv, "next song") == "There's nothing after this one in our queue."
    assert hear(fame, "stop listening together") == "Okay, I told Tsiv. Your music goes on by itself."
    soon(lambda: tsiv.music.session is None)
    soon(lambda: "Fame stopped listening together." in tsiv.said)
    assert tsiv.spotify.playing and fame.spotify.playing, "nobody's music is stopped"
    assert {c[0] for h in two for c in h.spotify.commands} <= {"play", "pause", "seek"}, "no queue, volume or device of anybody is touched"


def test_drift_is_put_right_at_most_once_a_minute(two, quick, monkeypatch):
    tsiv, fame = two
    listening(tsiv, fame)
    soon(lambda: together(tsiv, fame, "Aaa1"), 15)
    soon(lambda: fame.music.session.done == fame.music.session.agreed.key and fame.music.session.off is not None)
    fame.spotify.put(at=fame.spotify.position() - 3)            # it fell behind, too little to be somebody's hand
    soon(lambda: abs(fame.spotify.position() - tsiv.spotify.position()) < 1.5, 15)
    monkeypatch.setattr(ourmusic, "CORRECT_EVERY", 60.0)
    fame.music.session.corrected = fame.music.clock()
    seeks = lambda: sum(c[0] == "seek" for c in fame.spotify.commands)
    before = seeks()
    fame.spotify.put(at=fame.spotify.position() - 3)
    soon(lambda: fame.music.session.off < -2)
    until = time.monotonic() + 0.6
    soon(lambda: time.monotonic() > until)
    assert seeks() == before and tsiv.music.session.agreed.n == 1, "not corrected again so soon, and nobody else is disturbed"


@pytest.mark.parametrize("who", ["lead", "other"])
def test_what_somebody_does_by_hand_counts_for_both(two, quick, who):
    tsiv, fame = two
    listening(tsiv, fame)
    soon(lambda: together(tsiv, fame, "Aaa1"), 15)

    def calm():
        """Both have done what was agreed. What somebody presses in the seconds before that is lost."""
        soon(lambda: len({h.music.session.done for h in two} | {h.music.session.agreed.key for h in two}) == 1 and all(time.monotonic() > h.music.session.settle for h in two), 15)
    soon(lambda: all(h.music.session.off is not None for h in two), 15)
    calm()
    mine = (tsiv if who == "lead" else fame).spotify
    mine.put(playing=False)
    soon(lambda: together(tsiv, fame, playing=False), 15)
    calm()
    mine.put(playing=True)
    soon(lambda: together(tsiv, fame, "Aaa1"), 15)
    calm()
    mine.put(at=100.0)
    soon(lambda: together(tsiv, fame, "Aaa1") and 98 < min(tsiv.spotify.position(), fame.spotify.position()), 15)
    calm()
    mine.put(uri="spotify:track:Bbb2", at=0.0, playing=True)          # another song
    soon(lambda: together(tsiv, fame, "Bbb2"), 15)


def test_a_song_that_one_home_does_not_have(two, quick):
    tsiv, fame = two
    fame.spotify.missing = {"Bbb2"}
    listening(tsiv, fame)
    soon(lambda: together(tsiv, fame, "Aaa1"), 15)
    hear(tsiv, "add Zorba to our queue")
    hear(tsiv, "add Short Song to our queue")
    assert hear(tsiv, "skip") == "Okay."
    soon(lambda: together(tsiv, fame, "Ccc3"), 15)
    soon(lambda: "Zorba can't be played at Fame's, so I skipped it." in tsiv.said)
    soon(lambda: "Zorba can't be played here, so it was skipped." in fame.said)


def test_the_queue_goes_on_by_itself_and_ends(two, quick):
    tsiv, fame = two
    listening(tsiv, fame, "play Short Song for us both")
    soon(lambda: together(tsiv, fame, "Ccc3"), 15)
    hear(fame, "add Zorba to our queue")
    soon(lambda: together(tsiv, fame, "Bbb2"), 20)
    assert hear(tsiv, "what's next in our queue") == "Nothing comes after this one. Say: add a song to our queue."


def test_the_last_song_ends_quietly(two, quick):
    tsiv, fame = two
    listening(tsiv, fame, "play Short Song for us both")
    soon(lambda: tsiv.music.session.agreed and not tsiv.music.session.agreed.playing, 20)
    soon(lambda: not fame.spotify.playing and not tsiv.spotify.playing)
    assert hear(fame, "add Zorba to our queue").startswith("Added")
    soon(lambda: together(tsiv, fame, "Bbb2"), 15)


def test_listening_to_what_is_on_already(two, quick):
    tsiv, fame = two
    tsiv.spotify.put(uri="spotify:track:Bbb2", playing=True, at=40.0)
    listening(tsiv, fame, "listen together with Fame")
    soon(lambda: together(tsiv, fame, "Bbb2") and fame.spotify.position() > 40, 15)


def test_without_spotify_both_hear_of_it(two, quick):
    tsiv, fame = two
    fame.assistant.hands.spotify = SimpleNamespace(connected=False)
    assert hear(tsiv, "listen together with Fame") == "Fame's Cheddar isn't connected to Spotify."
    assert fame.said == ["Tsiv wants to listen together, but I'm not connected to Spotify here."]
    fame.said.clear()
    fame.assistant.hands.spotify, tsiv.assistant.hands.spotify = fame.spotify, SimpleNamespace(connected=False)
    assert hear(tsiv, "listen together with Fame") == ourmusic.NOT_CONNECTED
    assert fame.said == ["Tsiv wanted to listen together, but their Cheddar isn't connected to Spotify."]


def test_spotify_stops_answering_ghost_mode_and_a_lost_friend(two, quick):
    tsiv, fame = two
    listening(tsiv, fame)
    soon(lambda: together(tsiv, fame, "Aaa1"), 15)
    fame.spotify.failing = 1
    soon(lambda: "Spotify isn't answering here, so I stopped listening together." in fame.said, 20)
    soon(lambda: tsiv.music.session is None)
    assert "Fame's Spotify stopped answering, so we stopped listening together." in tsiv.said
    fame.spotify.failing = 0
    for home in two:
        home.said.clear()
    listening(tsiv, fame)
    soon(lambda: together(tsiv, fame, "Aaa1"), 15)
    tsiv.store.ghost = True
    soon(lambda: tsiv.music.session is None and fame.music.session is None)


def test_the_answer_is_no(two, quick):
    tsiv, fame = two
    assert hear(tsiv, "listen together") == "I'm asking Fame."
    soon(lambda: fame.said)
    assert hear(fame, "no") == "Okay."
    soon(lambda: "Fame can't right now." in tsiv.said)
    assert tsiv.music.session is None and not fame.spotify.commands


# -- sentences and the page -----------------------------------------------------------------------------------------------------------------


GUIDE = ["show Fame my screen", "show Fame my other screen", "show Fame this window", "share my screen with Fame", "show my second screen to Fame", "let Fame see this window", "stop showing", "stop sharing my screen",
         "stop watching Tsiv's screen", "listen together with Fame", "let's listen to music together", "play Hotel California for us both", "add Zorba to our queue",
         "what's next in our queue", "skip this one", "stop listening together"]
OTHERS = ["show me my keys", "show Fame my keys", "show me the board", "show me my screen time", "what is on the screen", "show me when my wallet left the desk",
          "add milk to the shopping list", "add milk to our list", "put the cinema on our board", "play some jazz", "play my chill playlist on spotify", "watch Dune with Fame",
          "what's next on my calendar", "listen", "stop watching my posture", "stop reminding me about my wallet", "share what you learned with Fame", "stop listening to me"]


def mine(home, said):
    """Does one of my sentences take it?"""
    t = normalise(said)
    for pattern, function in jointly.EARLY:
        found = pattern.fullmatch(t)
        if found:
            home.assistant._said = said
            if function(home.assistant, None, **found.groupdict()) is not None:
                return True
    return False


def test_every_sentence_of_the_guide_is_understood_without_claude(two):
    tsiv, _ = two
    for said in GUIDE:
        assert any(p.fullmatch(normalise(said)) for p, _ in jointly.EARLY), said


@pytest.mark.parametrize("said", OTHERS)
def test_ordinary_sentences_stay_what_they_were(two, said):
    assert not mine(two[0], said) and not two[0].screen.share and not two[0].music.session


def test_without_anything_on_these_words_are_for_others(two):
    tsiv, _ = two
    for said in ("pause", "stop", "play", "next song", "skip", "resume", "stop listening"):
        assert not mine(tsiv, said), said


def test_forget_everything_ends_it(two, quick):
    tsiv, fame = two
    showing(tsiv, fame)
    listening_after = hear(tsiv, "listen together with Fame")
    assert listening_after == "I'm asking Fame."
    jointly.forget(tsiv.assistant)
    soon(lambda: not fame.view.view and tsiv.screen.share is None and tsiv.music.session is None)


def test_the_page_with_two_homes(two, quick):
    from cheddar import api, jointly_page
    tsiv, fame = two
    app = lambda h: SimpleNamespace(assistant=h.assistant)
    ask = lambda h, path, data=None: api.run(api.WRITES if data is not None else api.READS, path, app(h), data or {})
    status, answer = ask(tsiv, "/api/screen")
    assert status == 200 and answer["friends"] == [{"id": friend(tsiv)["id"], "name": "Fame"}] and answer["mine"] is None
    keys = [c["key"] for c in ask(tsiv, "/api/screen/choices")[1]["choices"]]
    assert keys == ["screen:0", "screen:1", "window:11", "window:12"]
    who = {"friend": friend(tsiv)["id"]}
    for bad in ("window", "window:x", "file:1", "screen:9", "window:999"):
        assert ask(tsiv, "/api/screen/show", {**who, "what": bad})[0] in (400, 409), bad
    assert ask(tsiv, "/api/screen/show", {"friend": "nobody", "what": "screen:0"})[0] == 404
    assert ask(tsiv, "/api/screen/show", {**who, "what": "window:12"}) == (200, {"private": True})
    assert ask(tsiv, "/api/screen/show", {**who, "what": "window:12", "sure": True}) == (200, {"words": "I'm asking Fame."})
    soon(lambda: fame.said)
    assert ask(fame, "/api/screen")[1]["theirs"]["phase"] == "asked"
    assert ask(fame, "/api/screen/answer", {"yes": True})[0] == 200 and fame.assistant.pending is None
    soon(lambda: fame.view.view and fame.view.view.number)
    body, kind = tools.FILES["/screen.jpg"](app(fame), {"after": "0"})
    number = int(body[:8])
    assert kind == "application/octet-stream" and number and body[8:11] == b"\xff\xd8\xff"
    fame.view.view.number = number
    assert tools.FILES["/screen.jpg"](app(tsiv), {"after": "junk"})[0] == b"00000000", "nothing is shown to this one"
    for bad in ({"x": 2, "y": 0}, {"x": "0", "y": 0}, {}):
        assert ask(fame, "/api/screen/point", bad)[0] == 400
    assert ask(fame, "/api/screen/point", {"x": 0.1, "y": 0.2})[0] == 200
    assert ask(fame, "/api/screen/stop", {})[0] == 200
    soon(lambda: tsiv.screen.share is None)
    assert ask(fame, "/api/screen/point", {"x": 0.1, "y": 0.2})[0] == 409 and ask(fame, "/api/screen/answer", {"yes": True})[0] == 409

    assert ask(tsiv, "/api/our-music")[1] == {"now": None, "connected": True, "friends": [{"id": who["friend"], "name": "Fame"}]}
    assert ask(tsiv, "/api/our-music/add", {"song": "Zorba"})[0] == 409 and ask(tsiv, "/api/our-music/do", {"what": "skip"})[0] == 409
    fame.said.clear()
    assert ask(tsiv, "/api/our-music/ask", {**who, "song": "Hotel California"}) == (200, {"words": "I'm asking Fame."})
    soon(lambda: fame.said)
    hear(fame, "yes")
    soon(lambda: together(tsiv, fame, "Aaa1"), 15)
    assert ask(tsiv, "/api/our-music/add", {"song": "Zorba"})[0] == 200
    assert ask(tsiv, "/api/our-music")[1]["now"]["next"] == ["Zorba by Theodorakis"]
    assert ask(tsiv, "/api/our-music/do", {"what": "format"})[0] == 400 and ask(tsiv, "/api/our-music/add", {})[0] == 400
    assert ask(tsiv, "/api/our-music/do", {"what": "stop"}) == (200, {}) and tsiv.music.session is None
    assert jointly_page and theirscreen


def test_at_night_only_who_is_still_up_is_asked(two):
    tsiv, fame = two
    fame.is_quiet = True
    fame.assistant.routines.last_asked = 0.0
    fame.assistant.hands.computer.idle = lambda: 3600.0
    assert "Fame" in hear(tsiv, "show Fame my screen") and not fame.said
    fame.assistant.hands.computer.idle = lambda: 20.0       # at the computer
    assert hear(tsiv, "show Fame my screen") == "I'm asking Fame."
    soon(lambda: fame.said)
    assert hear(fame, "no") == "Okay."
    soon(lambda: not tsiv.assistant.tools.myscreen.share)
    fame.assistant.hands.computer.idle = lambda: None       # not a Windows computer, but somebody just talked to it
    said = len(fame.said)
    assert hear(tsiv, "show Fame my screen") == "I'm asking Fame."
    soon(lambda: len(fame.said) > said)
