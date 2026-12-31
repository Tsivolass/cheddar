"""The same film in two homes, over real local sockets. The players are pretended, but run in real time."""

import re
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from nearby_homes import Neighbour, friend, link, soon

from cheddar import film, players, sharing, tools
from cheddar.commands import normalise
from cheddar.players import Now


class Player:
    """Plays a film of an hour, like a page would: it takes a moment to do things, and somebody may use its own buttons."""

    every = 0.05

    def __init__(self, at=0.0, length=3600.0, movable=True, tells=True, speed=1.0):
        self.playing, self.at, self.length, self.movable, self.tells, self.speed, self.since, self.closed, self.told = True, at, length, movable, tells, speed, time.monotonic(), False, []
        self.lock = threading.RLock()

    def place(self):
        return self.at + (time.monotonic() - self.since) * self.speed * self.playing

    def _set(self, playing=None, at=None):
        with self.lock:
            self.at, self.since = self.place() if at is None else at, time.monotonic()
            self.playing = self.playing if playing is None else playing

    def now(self):
        with self.lock:
            return None if self.closed else Now(self.playing, self.place() if self.tells else None, self.length if self.tells else None, self.movable and self.tells, "Dune")

    def play(self):
        self.told.append("play")
        self._set(True)
        return True

    def pause(self):
        self.told.append("pause")
        self._set(False)
        return True

    def seek(self, at):
        self.told.append("seek")
        if self.movable:
            self._set(at=at)
        return self.movable


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    for name, value in {"LEAD": 0.4, "SETTLE": 0.15, "HEARTBEAT": 0.3, "CLOSED": 0.6, "LOST": 0.8}.items():
        monkeypatch.setattr(film, name, value)


@pytest.fixture
def two(tmp_path, monkeypatch):
    homes = []
    for name in ("Tsiv", "Fame"):
        h = Neighbour(tmp_path / name)
        h.name, h.player = name, Player()
        h.assistant._known_voice = lambda *_: None
        sharing.add(h.assistant, h.kit)
        h.film = h.assistant.tools.film
        h.film.find = lambda on=None, h=h: h.player
        h.pages = []
        h.film.visit = h.pages.append
        h.film.browser = SimpleNamespace(addresses=lambda: ["https://www.example.com/watch/42"])
        homes.append(h)
    monkeypatch.setattr(players, "find", lambda tv=None, on=None: homes[0].player)
    link(*homes, together=True)
    yield homes
    for h in homes:
        h.film.stop()
        h.close()


def hear(home, said):
    return home.assistant.handle(said).text


def apart(two):
    return abs(two[0].player.place() - two[1].player.place())


def begin(two, tsiv=0.0, fame=0.0):
    a, b = two
    a.player._set(at=tsiv)
    assert hear(a, "watch this with Fame") == "I'm asking Fame."
    soon(lambda: b.said)
    assert hear(b, "yes") == "I've opened it. Say ready when you see it."
    soon(lambda: a.said)
    b.player._set(at=fame)
    assert hear(b, "I'm ready") == "Okay. Waiting for Tsiv."
    soon(lambda: a.player.playing and b.player.playing and "Both ready. Here we go." in a.said)
    time.sleep(0.4)


def test_asking_and_starting(two):
    a, b = two
    begin(two, tsiv=600)
    assert b.said[0] == "Tsiv wants to watch Dune with you. Shall we?" and b.pages == ["https://www.example.com/watch/42"]
    assert a.said[0] == "Fame is in. I paused yours until they're ready." and b.said[1:] == ["Here we go."]
    assert apart(two) < 0.5 and 600 <= b.player.place() < 610


def test_one_pauses_and_both_stand_still(two):
    a, b = two
    begin(two)
    b.player._set(False)            # with Fame's own mouse
    soon(lambda: not a.player.playing)
    assert a.said[-1] == "Fame paused." and apart(two) < 0.6
    told = list(b.player.told)
    time.sleep(0.8)
    assert b.player.told == told, "what came from here isn't done here again"
    a.player._set(True)
    soon(lambda: b.player.playing)
    time.sleep(0.5)
    assert apart(two) < 0.6 and a.said[-1] == "Fame paused.", "going on needs no words"


def test_by_voice(two):
    a, b = two
    begin(two, tsiv=600, fame=600)
    assert hear(a, "pause") == "Okay."
    soon(lambda: not a.player.playing and not b.player.playing)
    assert hear(b, "go back 5 minutes") == "Okay."
    soon(lambda: a.player.place() < 310 and b.player.place() < 310)
    assert a.said[-1] == "Fame went back 5 minutes." and not a.player.playing
    assert hear(b, "go on") == "Okay."
    soon(lambda: a.player.playing and b.player.playing)
    assert hear(a, "jump to 50:00") == "Okay."
    soon(lambda: b.player.place() >= 2999)
    assert "Tsiv went ahead" in b.said[-1]
    time.sleep(1.5)
    assert apart(two) < 0.6 and a.player.playing and b.player.playing
    assert hear(a, "stop watching together") == "Okay, I told Fame. Yours isn't tied to theirs any more."
    soon(lambda: not b.film.evening)
    assert b.said[-1] == "Tsiv stopped watching together." and b.player.playing


def test_stop_means_what_rings(two):
    a, _ = two
    begin(two)
    a.assistant.routines.ringing = {"kind": "timer"}
    a.assistant._said = "stop"
    assert sharing._pause(a.assistant, None) is None and a.player.playing
    a.assistant.routines.ringing = None
    assert sharing._pause(a.assistant, None) == "Okay."


def test_somebody_jumps_with_the_mouse(two):
    a, b = two
    begin(two)
    b.player._set(at=1200)
    soon(lambda: a.player.place() > 1199)
    assert a.said[-1] == "Fame went ahead 20 minutes."
    time.sleep(0.5)
    assert apart(two) < 0.6


def test_running_apart(two):
    a, b = two
    b.player.speed = 1.9            # it runs ahead
    begin(two)
    for _ in range(12):
        time.sleep(0.15)
        assert apart(two) < 2.5
    assert b.player.told.count("pause") > 1 and len(a.said) == 2, "nobody has to hear about that"


def test_a_film_that_i_cannot_move(two):
    """Netflix: it can only be paused and started."""
    a, b = two
    b.player.movable = False
    begin(two, tsiv=0, fame=100)
    assert 100 <= a.player.place() < 110 and "seek" not in b.player.told, "the one that can, goes to the other"
    a.player._set(at=700)
    soon(lambda: any("Go there too" in s for s in b.said))
    assert re.fullmatch(r"Tsiv is at 11:4\d\. Go there too, and then say ready\.", b.said[-1]) and not b.player.playing
    soon(lambda: "Fame has to find the place by hand. I'm waiting for them." in a.said)
    soon(lambda: not a.player.playing)
    assert "waiting" in hear(a, "play") and not a.player.playing
    b.player._set(at=698)
    assert hear(b, "ready") == "Okay, here we go."
    soon(lambda: a.player.playing and b.player.playing)
    time.sleep(0.5)
    assert apart(two) < 0.6
    with pytest.raises(AssertionError):
        soon(lambda: "seek" in b.player.told, 0.3)
    assert hear(a, "go back 30 seconds") == "I can't move the film in both homes. Move it yourself, and I'll wait for you."


def test_an_ad_in_one_home(two):
    a, b = two
    begin(two, tsiv=300, fame=300)
    b.player.length, was = 20.0, b.player.place()
    b.player._set(at=0)
    soon(lambda: not a.player.playing)
    assert a.said[-1] == "Fame has an ad. I'm waiting for them." and b.player.playing
    b.player.length = 3600.0
    b.player._set(at=was)
    soon(lambda: a.player.playing)
    time.sleep(0.4)
    assert apart(two) < 0.6


def test_a_tv_that_only_starts_and_stops(two):
    a, b = two
    b.player.tells = False
    begin(two)
    a.player._set(False)
    soon(lambda: not b.player.playing)
    b.player._set(True)
    soon(lambda: a.player.playing)
    assert "seek" not in a.player.told + b.player.told
    assert hear(a, "go back 30 seconds") == "I can't move this one."


def test_the_end(two):
    a, b = two
    begin(two, tsiv=3595, fame=3595)
    a.player._set(at=3599)
    soon(lambda: not a.film.evening and not b.film.evening)
    assert "stopped" not in str(a.said + b.said)


def test_the_end_comes_a_moment_earlier_over_there(two):
    a, b = two
    begin(two, tsiv=3595, fame=3595)
    a.film.over(a.film.evening)         # and b only hears it by asking
    soon(lambda: not b.film.evening)
    assert "stopped" not in str(b.said)


def test_closing_it(two):
    a, b = two
    begin(two)
    a.player.closed = True
    soon(lambda: not a.film.evening and not b.film.evening)
    assert a.said[-1] == "The film is closed, so I stopped watching together." and b.said[-1] == "Tsiv stopped watching together."


def test_the_other_cheddar_is_gone(two):
    a, b = two
    begin(two)
    b.friends.stop()
    soon(lambda: not a.film.evening, 20)
    assert a.said[-1] == "I lost Fame's Cheddar, so yours goes on alone." and a.player.playing


def test_no_thanks(two, monkeypatch):
    a, b = two
    assert hear(a, "watch Dune with Fame") == "I'm asking Fame."
    soon(lambda: b.said)
    assert hear(a, "watch Alien with Fame") == "You're already watching with Fame. Say: stop watching together."
    assert hear(b, "no") == "Okay."
    soon(lambda: not a.film.evening)
    assert a.said == ["Fame can't right now."] and not b.pages
    monkeypatch.setattr(film, "ANSWER", 0.3)
    hear(a, "watch Dune with Fame")
    soon(lambda: not a.film.evening)
    assert a.said[-1] == "Fame didn't answer." and hear(b, "yes") == "That's no longer going on."


def test_not_now_and_not_allowed(two):
    a, b = two
    b.is_quiet = True
    assert hear(a, "watch Dune with Fame") == "Fame's Cheddar can't ask right now." and not a.film.evening and not b.said
    b.is_quiet = False
    b.friends.link.set_sharing("Tsiv", together=False)
    assert hear(a, "watch Dune with Fame") == "Fame hasn't switched on Do things together yet."
    a.friends.link.set_sharing("Fame", together=False)
    assert hear(a, "watch Dune with Fame") == "First switch on Do things together for Fame, on the Settings page."


def test_nonsense_from_the_other_side(two):
    a, b = two
    near = lambda **what: b.friends.link.near("Tsiv", {"do": "film", **what})
    assert near(step="now", id="0" * 16) == ("answered", {"over": True})
    assert near(step="now", id=5)[0] == "failed"
    begin(two)
    code, agreed = a.film.evening.id, a.film.evening.agreed
    for wrong in ({"n": 1e300}, {"by": "x"}, {"playing": 1}, {"since": float(10 ** 9)}, {"since": "now"}):
        near(step="now", id=code, agreed={"n": 99, "by": b.friends.link.me, "playing": False, "at": 1.0, "since": 0.0, "why": "", **wrong})
        assert a.film.evening.agreed.n <= agreed.n + 1 < 99
    assert friend(b) and b.friends.link.near("Tsiv", {"do": "film", "step": "ask", "id": "1" * 16, "title": "x", "page": "file:///etc/passwd"})[0] == "busy"


@pytest.mark.parametrize("said", ["pause", "play", "go on", "stop", "ready", "I'm ready", "go back 5 minutes", "watch the door with the camera", "stop watching together", "go to 12:30", "it's on", "wait"])
def test_nothing_changes_without_a_film(two, said):
    a, _ = two
    a.assistant._said = said
    for pattern, function in sharing.EARLY:
        found = pattern.fullmatch(normalise(said))
        assert not found or function(a.assistant, None, **found.groupdict()) is None


def test_words():
    assert [film.place(s) for s in (5, 754, 3725)] == ["0:05", "12:34", "1:02:05"]
    assert [film.lasting(s) for s in (1, -30, 99, 1200)] == ["1 second", "30 seconds", "99 seconds", "20 minutes"]
    assert tools.offer


# -- players --------------------------------------------------------------------------------------------------------------------------


def test_the_tv_as_a_player():
    from cheddar import CheddarError
    states, told = ["playing"], []

    def playing():
        if states[0] is None:
            raise CheddarError("off")
        return states[0]
    tv = SimpleNamespace(known=True, playing=playing, media=told.append)
    player = players.find(tv, "tv")
    assert player.now() == Now(True) and player.pause() and player.play() and not player.seek(5) and told == ["pause", "play"]
    for state, now in (("paused", Now(False)), ("loaded", Now(None)), ("", None), (None, None)):
        states[0] = state
        assert player.now() == now
    with pytest.raises(CheddarError, match="on the TV"):
        players.find(tv, "tv")


def test_windows_only_waits_on_some_threads(monkeypatch):
    """"wait() cannot block a single-threaded apartment": then another thread waits."""
    here = threading.get_ident()

    class Work:
        def wait(self, seconds):
            if threading.get_ident() == here:
                raise RuntimeError("wait() cannot block a single-threaded apartment")
            return 1

        def get_results(self):
            return "found"
    monkeypatch.setitem(sys.modules, "winrt.windows.foundation", SimpleNamespace(AsyncStatus=SimpleNamespace(COMPLETED=1)))
    for name in ("winrt", "winrt.windows"):
        monkeypatch.setitem(sys.modules, name, SimpleNamespace())
    assert players.Windows._done(Work()) == "found"
