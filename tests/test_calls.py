import socket
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from cheddar import CheddarError, calls, text
from cheddar.calls import Calls
from cheddar.link import CALL, Link, Wire
from cheddar.sound import RATE, RING, STEP, WAIT, Echo, InStep, Level, Playing, tones
from cheddar.voice import Conversation

from test_link import State, raw


class FakeVoice:
    """A LocalVoice: `say(sound)` is somebody talking into the microphone."""

    def __init__(self):
        self.passes, self.chimes, self.heard = None, 0, []

    def play(self, samples, rate, listening=False):
        self.chimes += 1

    def on_call(self, passes, aside=None):
        self.passes = passes

    def say(self, sound):
        for i in range(0, len(sound), 640):
            self.heard.append(self.passes(sound[i:i + 640]) if self.passes else sound[i:i + 640])


class FakeSpeaker:
    rate = 48000

    def __init__(self):
        self.playing, self.closed = Playing(self.rate), False

    def close(self):
        self.closed = True


class Camera:
    name, colour = "desk", 40

    def current(self):
        return np.full((720, 1280, 3), self.colour, np.uint8)


class Person:
    def __init__(self, name):
        self.name, self.voice, self.said, self.quiet, self.alerts, self.speakers = name, FakeVoice(), [], [], [], []
        self.awake, self.ghost, self.pages = True, False, 0
        self.link = Link(State(), lambda friend, question: None, address="127.0.0.1", port=0)
        self.camera = Camera()
        house = SimpleNamespace(watchers=[self.camera], in_front_of=lambda: self.camera)
        self.calls = Calls(self.link, house, lambda: self.voice, self.tell, self.alerts.append, lambda: self.awake, self.page, self.speaker,
                           lambda: self.ghost)

    def tell(self, words, quiet=False):
        (self.quiet if quiet else self.said).append(words)

    def page(self):
        self.pages += 1

    def speaker(self):
        self.speakers.append(FakeSpeaker())
        return self.speakers[-1]

    @property
    def friend(self):
        return self.link.friends()[0]


def soon(check, seconds=5):
    until = time.time() + seconds
    while time.time() < until:
        found = check()
        if found:
            return found
        time.sleep(0.01)
    raise AssertionError("it didn't happen")


@pytest.fixture
def two(monkeypatch):
    from cheddar import link
    monkeypatch.setattr(link, "POLL_SECONDS", 0.01)
    people = Person("Tsiv"), Person("Fame")
    for p in people:
        p.link.start()
    tsiv, fame = people
    fame.link.accept(tsiv.link.invite("Tsiv")["code"], "Fame")
    fame.link.set_sharing(fame.friend["id"], calls=True)
    yield people
    for p in people:
        p.calls.stop()
        p.link.stop()


def connected(tsiv, fame, video=False):
    tsiv.calls.start(tsiv.friend, video)
    soon(lambda: fame.calls.call)
    fame.calls.handle("answer", "somebody")
    soon(lambda: tsiv.calls.call.state == "talking")


# -- ringing -------------------------------------------------------------------------------------------------------

def test_a_call_rings_says_who_it_is_and_how_to_answer(two):
    tsiv, fame = two
    assert tsiv.calls.start(tsiv.friend) == "Calling Fame."
    soon(lambda: fame.said)
    assert fame.said == ["Tsiv is calling. Say answer to answer, or decline to decline."]
    assert fame.alerts == ["Tsiv is calling."] and fame.voice.chimes >= 1
    assert fame.voice.passes is None and tsiv.voice.passes is None      # nobody is heard before somebody answers
    assert fame.calls.status()["state"] == "ringing" and tsiv.calls.status()["state"] == "calling"


def test_calls_are_off_until_they_are_allowed(two):
    tsiv, fame = two
    fame.link.set_sharing(fame.friend["id"], calls=False)
    with pytest.raises(CheddarError, match="hasn't allowed calls"):
        tsiv.calls.start(tsiv.friend)
    assert fame.calls.call is None and not fame.said and tsiv.calls.call is None


def test_declining(two):
    tsiv, fame = two
    tsiv.calls.start(tsiv.friend)
    soon(lambda: fame.calls.call)
    assert fame.calls.handle("decline", None) == "Declined."
    assert soon(lambda: tsiv.said) == ["Fame can't talk right now."]
    assert tsiv.calls.call is None and fame.calls.call is None and not fame.quiet


def test_no_answer_becomes_a_missed_call(two, monkeypatch):
    monkeypatch.setattr(calls, "RING_FOR", 0.3)
    tsiv, fame = two
    tsiv.calls.start(tsiv.friend)
    assert soon(lambda: fame.quiet) == ["You missed a call from Tsiv."]
    assert soon(lambda: tsiv.said) == ["Fame isn't answering."]
    assert fame.alerts[-1] == "You missed a call from Tsiv."


def test_the_caller_gives_up(two):
    tsiv, fame = two
    tsiv.calls.start(tsiv.friend)
    soon(lambda: fame.calls.call)
    assert tsiv.calls.handle("hang up", None) == "Call ended."
    assert soon(lambda: fame.quiet) == ["You missed a call from Tsiv."]


@pytest.mark.parametrize("change, words", [
    (lambda p: setattr(p, "awake", False), "quiet time"), (lambda p: setattr(p, "voice", None), "no microphone")])
def test_a_bad_moment_to_ring(two, change, words):
    tsiv, fame = two
    change(fame)
    with pytest.raises(CheddarError, match=words):
        tsiv.calls.start(tsiv.friend)
    assert fame.quiet == ["You missed a call from Tsiv."] and not fame.said


def test_a_second_call_hears_that_it_is_busy(two):
    tsiv, fame = two
    connected(tsiv, fame)
    with pytest.raises(CheddarError, match="on a call with Fame already"):
        tsiv.calls.start(tsiv.friend)
    assert fame.link.ring(fame.friend, {"id": "0" * 32, "kind": "ring", "video": False}) == ("busy", None)


def test_a_computer_without_a_microphone_cannot_call(two):
    tsiv, _ = two
    tsiv.voice = None
    with pytest.raises(CheddarError, match="need a microphone"):
        tsiv.calls.start(tsiv.friend)


@pytest.mark.parametrize("words, meant", [
    ("Answer.", ("answer", False)), ("answer it", ("answer", False)), ("Yes, answer.", ("answer", False)), ("Hey Cheddar, answer", ("answer", False)),
    ("Pick up!", ("answer", False)), ("answer without video", ("answer", True)), ("answer, no camera", ("answer", True)),
    ("Decline.", ("decline", False)), ("no, decline", ("decline", False)), ("decline it please", None), ("hang up", ("decline", False)),
    ("not now", ("decline", False)), ("Απάντησε.", ("answer", False)), ("Απόρριψη", ("decline", False)),
    ("what is the answer to that question", None), ("I don't know if I should answer", None), ("the weather is nice", None), ("", None)])
def test_what_counts_as_an_answer(words, meant):
    assert Calls._understood(words) == meant


# -- talking -------------------------------------------------------------------------------------------------------------

def speech(seconds, seed=0):
    rng, n = np.random.default_rng(seed), int(seconds * RATE)
    return (np.convolve(rng.normal(size=n), np.ones(8) / 8, "same") * (0.6 + 0.4 * np.sin(np.arange(n) / 2500)) * 0.3).astype(np.float32)


def test_both_hear_each_other_and_then_hang_up(two):
    tsiv, fame = two
    connected(tsiv, fame)
    for talks, hears in ((tsiv, fame), (fame, tsiv)):
        playing = hears.speakers[0].playing
        talks.voice.say(speech(0.4))
        soon(lambda playing=playing: playing.count > 0.3 * playing.rate)       # it is there, in the speaker's own rate
        assert np.abs(playing.take(4800)).max() > 0.02
    assert tsiv.calls.handle("hang up", None) == "Call ended."
    soon(lambda: fame.calls.call is None)
    assert tsiv.speakers[0].closed and soon(lambda: fame.speakers[0].closed)
    assert tsiv.voice.passes is None and fame.voice.passes is None
    assert not fame.said[1:] and not fame.quiet


def test_hanging_up_while_it_still_connects_stops_the_ringing_there(two):
    tsiv, fame = two
    dial = tsiv.link.call
    tsiv.link.call = lambda *a: (dial(*a), soon(lambda: fame.calls.call), tsiv.calls.hang_up())[0]     # just after it began to ring there
    assert tsiv.calls.start(tsiv.friend) == "Call ended."
    soon(lambda: fame.calls.call is None)
    assert tsiv.calls.call is None and not tsiv.said


def test_answering_before_the_line_is_there(two, monkeypatch):
    tsiv, fame = two
    connect = Calls._connected
    monkeypatch.setattr(fame.calls, "_connected", lambda call, wire: (soon(lambda: call.state == "talking"), connect(call, wire)))
    connected(tsiv, fame)
    tsiv.voice.say(speech(0.4))
    soon(lambda: fame.speakers[0].playing.count)


def test_a_call_whose_line_breaks_at_once_doesnt_keep_me_busy(two, monkeypatch):
    tsiv, fame = two
    monkeypatch.setattr(calls, "LINKED_IN", 0.1)
    assert fame.calls.ring({"id": "x", "name": "Tsiv"}, {"id": "ab" * 16, "kind": "ring", "video": False})[0] == "ringing"
    soon(lambda: fame.calls.call is None)
    assert fame.quiet == ["You missed a call from Tsiv."] and not fame.said


@pytest.mark.parametrize("how", ["hang up", "decline"])
def test_ending_it_myself_is_not_a_lost_connection(two, how, monkeypatch):
    """The other side closes the line as soon as it hears that it ends, often before I got that far."""
    tsiv, fame = two
    if how == "decline":
        tsiv.calls.start(tsiv.friend)
        soon(lambda: fame.said)
    else:
        connected(tsiv, fame)
    over = fame.calls._over
    monkeypatch.setattr(fame.calls, "_over", lambda *a, **k: (time.sleep(0.2) if a[1] == "" else None, over(*a, **k)))
    fame.calls.handle(how, "somebody")
    soon(lambda: fame.calls.call is None)
    time.sleep(0.1)
    assert not [w for w in fame.said + fame.quiet if "lost" in w or "missed" in w]
    assert not [w for w in tsiv.said if "lost" in w]


@pytest.mark.parametrize("sentence, command", [
    ("Yes, I hear you very well. Hey Cheddar, hang up.", "hang up."), ("Hey Cheddar mute me. Hello my friend. Hey Cheddar, unmute me.", "unmute me."),
    ("I told Cheddar about it.", None)])
def test_a_command_can_come_right_after_what_was_said_to_the_friend(sentence, command):
    asked = []
    store = SimpleNamespace(ghost=False, people=lambda: [])
    assistant = SimpleNamespace(calls=SimpleNamespace(call=object(), expects=lambda s: False), on_forget=[], store=store, pending=None, tools=SimpleNamespace(together=None, room=None),
                                handle=lambda c, voice: asked.append(c) or SimpleNamespace(text="", spoken="", quit=False))
    ears = SimpleNamespace(transcribe=lambda samples: sentence, voiceprint=lambda samples: None)
    Conversation(assistant, ears, lambda words: 0).hear(np.zeros(RATE, np.float32))
    assert asked == ([command] if command else [])


def test_an_answer_is_heard_while_it_still_rings(monkeypatch):
    from cheddar import voice
    open_while_playing = []
    mic = SimpleNamespace(muted=False)
    me = SimpleNamespace(aside=None, output=threading.Lock(), mic=mic, log=print, _flush=lambda: None, ears=SimpleNamespace(reset=lambda: None))
    monkeypatch.setattr(voice, "_sounddevice", lambda: SimpleNamespace(play=lambda s, r: open_while_playing.append(not mic.muted), wait=lambda: None))
    calls = Calls(SimpleNamespace(), voice=lambda: SimpleNamespace(play=lambda *a, **k: voice.LocalVoice.play(me, *a, **k)))
    calls.chime(RING)
    calls.chime(WAIT)
    assert open_while_playing == [True, False] and not mic.muted


def test_muted_means_nothing_is_sent(two):
    tsiv, fame = two
    connected(tsiv, fame)
    assert tsiv.calls.handle("mute me", None) == "You're muted."
    tsiv.voice.say(speech(0.4))
    time.sleep(0.15)
    assert fame.speakers[0].playing.count == 0
    assert tsiv.calls.handle("unmute", None) == "They can hear you."
    tsiv.voice.say(speech(0.4))
    soon(lambda: fame.speakers[0].playing.count)


def test_during_a_call_a_voice_can_only_do_what_belongs_to_the_call(two):
    tsiv, fame = two
    connected(tsiv, fame)
    assert "Not during a call" in fame.calls.handle("turn off the computer", "somebody")
    assert fame.calls.handle("turn off the computer", None) is None     # typed on the page: goes on as usual
    assert fame.calls.handle("louder", "somebody") == "Louder." and fame.speakers[0].playing.volume == 1.5


def test_a_lost_connection_ends_the_call(two):
    tsiv, fame = two
    connected(tsiv, fame)
    fame.calls.call.wire.connection.shutdown(socket.SHUT_RDWR)
    assert "I lost the connection to Fame." in soon(lambda: tsiv.said)
    soon(lambda: tsiv.calls.call is None and fame.calls.call is None)


def test_switching_calls_off_ends_one_that_is_going_on(two, monkeypatch):
    monkeypatch.setattr(calls, "PING", 0.05)
    tsiv, fame = two
    connected(tsiv, fame)
    fame.link.set_sharing(fame.friend["id"], calls=False)
    soon(lambda: fame.calls.call is None and tsiv.calls.call is None)


# -- pictures ----------------------------------------------------------------------------------------------------------------

def test_a_video_call_shows_both_sides(two):
    tsiv, fame = two
    connected(tsiv, fame, video=True)
    for p in two:
        number, jpeg = soon(lambda p=p: p.calls.next_picture(0) if p.calls.call.picture else None)
        assert number >= 1 and jpeg[:3] == b"\xff\xd8\xff" and p.pages == 1
    assert fame.calls.status()["sees"] and fame.calls.status()["camera"]
    assert fame.calls.handle("turn off the camera", "somebody") == "Your camera is off."


def test_a_voice_call_sends_no_pictures(two):
    tsiv, fame = two
    connected(tsiv, fame)
    soon(lambda: tsiv.calls.call.pictures and fame.calls.call.pictures)
    time.sleep(0.3)
    assert tsiv.calls.call.picture is None and fame.calls.call.picture is None and not fame.pages
    assert tsiv.calls.handle("turn on my camera", None) == "Fame can see you now."      # but either can be switched on
    soon(lambda: fame.calls.call.picture)
    assert tsiv.calls.call.picture is None


def test_answering_without_video_and_ghost_mode_show_nothing(two):
    tsiv, fame = two
    tsiv.ghost = True
    tsiv.calls.start(tsiv.friend, True)
    soon(lambda: fame.said)
    assert fame.said[0].startswith("Tsiv is video calling.")
    fame.calls.handle("answer without video", None)
    soon(lambda: tsiv.calls.call.pictures and fame.calls.call.pictures)
    time.sleep(0.3)
    assert tsiv.calls.call.picture is None and fame.calls.call.picture is None


# -- the line ------------------------------------------------------------------------------------------------------------------

def test_nobody_can_change_repeat_or_forge_what_goes_over_the_line():
    key = "ab" * 32

    def pair():
        a, b = socket.socketpair(socket.AF_INET, socket.SOCK_STREAM) if hasattr(socket, "AF_UNIX") is False else tcp_pair()
        return Wire(a, key, True), Wire(b, key, False), a, b

    one, two, a, b = pair()
    one.send(b"A", b"hello")
    two.send(b"E", b"{}")
    assert two.receive() == (b"A", b"hello") and one.receive() == (b"E", b"{}")
    a.sendall(b"A" + (5).to_bytes(4, "big") + bytes(16) + b"hello")
    with pytest.raises(ConnectionError, match="not from my friend"):
        two.receive()
    one, two, a, b = pair()
    message = b"A" + (2).to_bytes(4, "big") + Wire._tag(one.ours, 0, b"A", b"hi") + b"hi"
    a.sendall(message * 2)
    assert two.receive() == (b"A", b"hi")
    with pytest.raises(ConnectionError, match="not from my friend"):       # the same again
        two.receive()
    one, two, a, b = pair()
    a.sendall(b"V" + (1 << 30).to_bytes(4, "big") + bytes(16))
    with pytest.raises(ConnectionError, match="not something I know"):
        two.receive()


def tcp_pair():
    with socket.create_server(("127.0.0.1", 0)) as server:
        a = socket.create_connection(server.getsockname())
        return a, server.accept()[0]


def test_a_stranger_cannot_ring(two):
    _, fame = two
    body = b"0" * 32 + b" " + b"0" * 64 + b'\n{"call": {}}'
    reply = raw(fame, b"POST " + CALL.encode() + b" HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
    assert b"ringing" not in reply and fame.calls.call is None


def test_two_friends_calling_each_other_at_once_is_only_busy(two):
    tsiv, fame = two
    fame.link.set_sharing(fame.friend["id"], calls=True)
    tsiv.link.set_sharing(tsiv.friend["id"], calls=True)
    results = []

    def go(p):
        try:
            results.append(p.calls.start(p.friend))
        except CheddarError as error:
            results.append(str(error))
    threads = [threading.Thread(target=go, args=(p,)) for p in two]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert len(results) == 2 and any("another call" in r or "on a call with" in r for r in results)     # the second depends on who was quicker


# -- the sound -------------------------------------------------------------------------------------------------------------------

def loud(x):
    return 10 * np.log10(np.mean(x ** 2) + 1e-12)


def run_echo(mic, far, block=640):
    echo = Echo()
    out = np.concatenate([echo.clean(mic[i:i + block], far[i:i + block]) for i in range(0, len(mic), block)])
    return np.concatenate([out[2 * STEP:], np.zeros(2 * STEP, np.float32)])


def test_the_friends_voice_is_taken_out_and_yours_is_not():
    far, rng = speech(12, 1), np.random.default_rng(2)
    room = rng.normal(size=RATE // 6) * np.exp(-6.9 * np.arange(RATE // 6) / (RATE // 6)) * 0.1
    room[0] = 1
    echo = 0.6 * np.concatenate([np.zeros(1600), np.convolve(far, room)])[:len(far)]
    near = np.zeros(len(far))
    near[8 * RATE:10 * RATE] = speech(2, 3)
    mic = (echo + near + rng.normal(size=len(far)) * 0.001).astype(np.float32)
    out = run_echo(mic, far)
    assert loud(mic[5 * RATE:8 * RATE]) - loud(out[5 * RATE:8 * RATE]) > 25
    assert abs(loud(out[8 * RATE:10 * RATE]) - loud(near[8 * RATE:10 * RATE])) < 6


def test_nothing_playing_leaves_the_sound_as_it_is():
    mic = speech(3)
    out = run_echo(mic, np.zeros_like(mic))
    assert np.abs(out[1000:-1000] - mic[1000:-1000]).max() < 0.02


def test_playing_smooths_out_what_arrives_and_never_falls_far_behind():
    playing = Playing(1000)
    playing.add(np.ones(50, np.float32))
    assert not playing.take(20).any()           # waits for a little store first
    playing.add(np.ones(50, np.float32))
    assert playing.take(20).all()
    for _ in range(50):
        playing.add(np.ones(40, np.float32))
    assert playing.count <= 0.45 * 1000 + 40
    assert len(playing.just_played()) == 40 and len(playing.just_played()) == 0


def test_level_makes_a_quiet_voice_louder_but_not_the_noise():
    level, quiet = Level(), speech(4) * 0.05
    out = np.concatenate([level(quiet[i:i + 640]) for i in range(0, len(quiet), 640)])
    assert loud(out[-RATE:]) - loud(quiet[-RATE:]) > 8
    assert np.abs(np.concatenate([Level()(np.ones(640, np.float32) * 5) for _ in range(5)])).max() <= 1


def in_step(played_in, seconds=20, latency=800, block=640, faster=0.0):
    """Runs a sound through a pretend speaker and microphone. Returns how much later each heard sample came out than the same played one."""
    n = seconds * RATE
    sound, step, out = np.arange(1, n + RATE, dtype=np.float32), InStep(), []
    told = begin = 5000         # it was already playing for a while
    first = sound[:begin]
    for i, at in enumerate(range(0, n - block, block)):
        now = begin + int((at + block) * (1 + faster))
        upto = max(told, now - played_in(i))
        heard = np.maximum(0, begin + np.arange(at, at + block) * (1 + faster) - latency + 1)      # each sample is its own number
        a, b = step(heard, np.concatenate([first, sound[told:upto]]))
        first, told = sound[:0], upto
        good = (a > 0) & (b > 0)
        out.append((b - a)[good])
    return np.concatenate(out[25:])


def test_what_was_played_stays_in_step_when_it_is_reported_in_fits_and_starts():
    steady = in_step(lambda i: 0)
    assert np.ptp(steady) <= 2 and 700 < steady.mean() < 900
    late = np.random.default_rng(3).integers(0, 1200, 1000)        # up to 75 ms late, each time different
    uneven = in_step(lambda i: late[i])
    assert abs(np.median(uneven) - np.median(uneven[:RATE])) <= 2 and np.percentile(np.abs(uneven - np.median(uneven)), 99) < 2
    assert uneven.min() > 0             # never an echo before its sound


@pytest.mark.parametrize("faster", [3e-4, -3e-4])
def test_two_sound_cards_that_dont_keep_the_same_time(faster):
    delay = in_step(lambda i: (i * 7 % 5) * 100, seconds=400, faster=faster)
    assert delay.min() > 0 and delay.max() < RATE // 5
    assert (np.abs(np.diff(delay)) > 50).sum() < 12         # it learns the room again only now and then


def test_nothing_is_obeyed_that_is_only_left_of_the_friends_voice(two):
    tsiv, fame = two
    connected(tsiv, fame)
    call = fame.calls.call
    soon(lambda: fame.voice.passes)
    voice = speech(1.0)[:RATE // 640 * 640]
    call.echo.clean = lambda heard, played: heard
    call.step = lambda heard, played: (heard, voice[:len(heard)])
    assert not np.any(fame.calls.heard(voice[:640] * 0.01))
    assert np.any(fame.calls.heard(voice[:640] * 0.2))


def test_tones():
    assert 0 < np.abs(tones((440, 0, 880))).max() < 0.3


def test_plain_words_without_accents():
    assert text.bare("Άσε τα φώτα, Φέιμ;") == "ασε τα φωτα φειμ"


def test_the_end_arrives_although_sound_is_still_on_its_way():
    """Whoever hangs up closes the line while the other side still sends. That must neither break their sending nor lose the "end"."""
    a, b = tcp_pair()
    mine, theirs = Wire(a, "ab" * 32, True), Wire(b, "ab" * 32, False)
    for _ in range(5):
        theirs.send(b"A", b"\0" * 2000)      # not read when I hang up
    mine.send(b"E", b'{"event": "end"}')
    mine.finish()
    for _ in range(5):
        time.sleep(0.02)
        theirs.send(b"A", b"\0" * 2000)
    assert theirs.receive() == (b"E", b'{"event": "end"}')
    theirs.close()
    until = time.monotonic() + 5
    while a.fileno() != -1:
        assert time.monotonic() < until, "it stays open"
        time.sleep(0.01)
