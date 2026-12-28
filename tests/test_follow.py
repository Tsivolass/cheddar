"""Music, timers and calls that come along to another room or computer."""

import json
import time
import urllib.parse
from types import SimpleNamespace

import numpy as np
import pytest

from cheddar import lan, nearby
from cheddar import link as link_module
from cheddar.commands import Voice, normalise
from cheddar.sound import RATE

from nearby_homes import Neighbour, link, soon
from test_calls import FakeVoice


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(link_module, "POLL_SECONDS", 0.01)


class Room:
    def __init__(self, name):
        self.name, self.people, self.names, self.recognised_at = name, 0, [], {}


class Player:
    """Spotify's side: three devices, and music on one of them."""

    def __init__(self):
        self.on, self.playing, self.moved = "Echo Dot", True, []
        self.devices = [{"id": "1", "name": "Echo Dot", "type": "Speaker"}, {"id": "2", "name": "Bedroom Sonos", "type": "Speaker"}, {"id": "3", "name": "MAIN-PC", "type": "Computer"}]

    def fetch(self, url, data=None, headers=None, method=None, timeout=12, proxies=None):
        path = urllib.parse.urlsplit(url).path.removeprefix("/v1")
        if path == "/me/player/devices":
            return json.dumps({"devices": self.devices}).encode()
        assert path == "/me/player"
        if method == "PUT":
            asked = json.loads(data)
            self.on = next(d["name"] for d in self.devices if [d["id"]] == asked["device_ids"])
            self.moved.append(self.on)
            return b""
        return json.dumps({"is_playing": self.playing, "item": {"name": "Hotline Bling", "artists": []}, "device": {"name": self.on, "volume_percent": 30}}).encode()


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Somebody with cameras in two rooms, and Spotify."""
    h = Neighbour(tmp_path / "a")
    h.player, h.now = Player(), [time.time()]
    monkeypatch.setattr(lan, "fetch", h.player.fetch)
    h.kitchen, h.bedroom = Room("kitchen"), Room("bedroom")
    a = h.assistant
    a.house = SimpleNamespace(rooms=[h.kitchen, h.bedroom], watchers=[], seen_lately=lambda name: True)
    h.store.set_state("owner", "tsiv")
    h.store.set_state("spotify", {"client": "c", "refresh": "r", "access": "a", "until": time.time() + 9999})
    h.follow = a.tools.follow
    h.follow.clock = lambda: h.now[0]
    h.say("My kitchen speaker is called Echo Dot."), h.say("my bedroom speaker is called Sonos")
    h.follow.switch(True)

    def spend(room, seconds, left=0):
        for r in (h.kitchen, h.bedroom):
            r.people, r.names = (1, ["tsiv"]) if r is room else (left, [])
        for _ in range(seconds):
            h.now[0] += 1
            if room:
                room.recognised_at["tsiv"] = h.now[0]
            h.follow.tick()
    h.spend = spend
    yield h
    h.close()


# -- music


def test_music_comes_along(home):
    home.spend(home.kitchen, 5)
    home.spend(home.bedroom, 6)
    assert home.player.moved == []      # perhaps only fetching something
    home.spend(home.kitchen, 20)
    assert home.player.moved == []
    home.spend(home.bedroom, 12)
    assert home.player.moved == ["Bedroom Sonos"] and home.noted[-1] == "The music moved to the bedroom."
    home.spend(home.kitchen, 12)
    assert home.player.moved == ["Bedroom Sonos", "Echo Dot"]


def test_not_while_somebody_is_left(home):
    home.spend(home.kitchen, 5)
    home.spend(home.bedroom, 60, left=1)
    assert home.player.moved == []
    home.spend(home.bedroom, 6)
    assert home.player.moved == ["Bedroom Sonos"]


@pytest.mark.parametrize("change", ["off", "paused", "elsewhere", "no speaker", "no face", "ghost", "no owner"])
def test_music_stays(home, change):
    home.spend(home.kitchen, 5)
    if change == "paused":
        home.player.playing = False
    elif change == "elsewhere":
        home.player.on = "MAIN-PC"      # somebody plays on another device
    elif change == "no speaker":
        home.follow.set("room speakers", "bedroom", "")
    elif change == "ghost":
        home.store.ghost = True
    elif change == "no owner":
        home.store.set_state("owner", "maria")
    elif change == "off":
        home.follow.switch(False)
        assert not home.follow.on
        return
    home.spend(None if change == "no face" else home.bedroom, 40)
    assert home.player.moved == []


@pytest.mark.parametrize("words, room, device", [
    ("Play it in the bedroom instead.", "bedroom", "Bedroom Sonos"), ("move the music to the bedroom", "bedroom", "Bedroom Sonos"), ("continue the music in the bedroom", "bedroom", "Bedroom Sonos"),
    ("play this in the bedroom", "bedroom", "Bedroom Sonos"), ("switch the music to the bedroom speaker", "bedroom", "Bedroom Sonos")])
def test_moving_it_by_asking(home, words, room, device):
    home.follow.switch(False)
    assert home.say(words) == f"It plays in the {room}." and home.player.moved == [device]


@pytest.mark.parametrize("words", ["Move the music here.", "play it here", "bring the music with me"])
def test_moving_it_here(home, words):
    home.spend(home.bedroom, 1)
    assert home.say(words) == "It plays in the bedroom." and home.player.on == "Bedroom Sonos"


def test_it_stays_where_they_wanted_it(home):
    home.spend(home.kitchen, 5)
    home.say("play it in the bedroom instead")
    home.spend(home.kitchen, 60)
    assert home.player.moved == ["Bedroom Sonos"]
    home.spend(home.bedroom, 20)
    home.spend(home.kitchen, 20)
    assert home.player.moved == ["Bedroom Sonos", "Echo Dot"]


def test_what_stands_in_the_way(home):
    assert "I don't know the speaker in the office" in home.say("play it in the office")
    home.player.devices = home.player.devices[:1]
    assert home.say("play it in the bedroom") == "Spotify doesn't see Sonos right now. Is it switched on?"
    home.store.set_state("spotify", {})
    assert "isn't connected" in home.say("move the music to the bedroom")


def test_this_computer_as_a_speaker(home, monkeypatch):
    monkeypatch.setattr("platform.node", lambda: "main-pc")
    assert home.say("My office speaker is this computer.") == "Okay, this computer plays in the office."
    assert home.say("play it in the office") == "It plays in the office." and home.player.on == "MAIN-PC"


@pytest.mark.parametrize("words", ["my bluetooth speaker is on the desk", "my new speaker is called jbl", "my kitchen speaker is broken", "put it in the kitchen", "move it to the bedroom", "play it on the tv", "play it again",
                                   "play it louder", "bring the music sheet to school", "my bedroom computer is slow", "the computer in the office is broken", "move the call to tomorrow", "follow me on instagram", "stop the music",
                                   "play music in the shower", "send the song to Maria", "the music is too loud", "call the office", "switch the music off"])
def test_sentences_about_something_else(home, words):
    home.assistant._said = words
    for pattern, function in nearby.EARLY:
        found = pattern.fullmatch(normalise(words))
        assert not found or function(home.assistant, None, **found.groupdict()) is None, function


def test_switching_by_voice(home):
    for words in ("Follow me.", "turn on follow me", "let the music follow me", "follow me around"):
        home.follow.switch(False)
        assert home.say(words) == "Okay, music and timers come with you." and home.follow.on
    for words in ("Stop following me.", "turn follow me off", "don't let the music follow me"):
        home.follow.switch(True)
        assert home.say(words) == "Okay, everything stays where it is." and not home.follow.on
    home.store.enroll("Tsiv", "bypass", np.ones(192, np.float32))
    assert "recognise" in home.say("follow me", Voice(np.ones(192, np.float32), "", "")) and not home.follow.on


def test_what_was_said_survives(home):
    from cheddar.store import Store
    again = Store(home.store.folder)
    assert again.get_state("room speakers") == {"kitchen": "Echo Dot", "bedroom": "Sonos"} and again.get_state("follow me")
    again.close()


# -- between two own computers


@pytest.fixture
def pair(home, tmp_path):
    """The PC in the kitchen and bedroom, and a laptop with its own camera in the living room."""
    b = Neighbour(tmp_path / "b")
    link(home, b)
    home.friends.link.set_sharing("Fame", own=True, called="laptop")
    b.friends.link.set_sharing("Tsiv", own=True, called="main pc")
    b.store.set_state("owner", "tsiv")
    b.living = Room("living room")
    b.assistant.house = SimpleNamespace(rooms=[b.living], watchers=[], seen_lately=lambda name: True)
    b.follow = b.assistant.tools.follow
    b.follow.switch(True)
    b.follow.clock = home.follow.clock
    yield home, b
    b.close()


def stand(b, here=True):
    b.living.people, b.living.names = int(here), ["tsiv"] if here else []
    b.living.recognised_at = {"tsiv": b.follow.clock()}


def rings(home):
    home.assistant.routines.ringing = {"id": 1, "say": "The pasta is ready.", "next": 0, "left": 5}
    home.assistant.routines._ring(time.time())


def test_a_timer_is_said_where_the_owner_is(pair):
    a, b = pair
    a.spend(a.kitchen, 3)
    rings(a)
    assert a.said == ["The pasta is ready."] and not b.said
    a.spend(None, 1)
    stand(b)
    a.spend(None, 6)
    assert a.follow.at[0] == "living room"
    rings(a)
    soon(lambda: b.said and "The pasta is ready." in a.noted)
    assert b.said == ["The pasta is ready."] and len(a.said) == 1
    assert b.say("Stop.") == "Okay."        # said to the laptop, it stops the alarm of the other one
    assert a.assistant.routines.ringing is None and b.say("stop") != "Okay."


def test_a_room_whose_computer_is_another_one(pair):
    a, b = pair
    assert a.say("My bedroom computer is my laptop.") == "Okay, in the bedroom the laptop speaks."
    a.spend(a.bedroom, 2)
    rings(a)
    soon(lambda: b.said)
    assert not a.said


@pytest.mark.parametrize("change", ["off here", "off there", "gone", "not own", "quiet"])
def test_a_timer_is_never_lost(pair, change):
    a, b = pair
    a.say("my bedroom computer is my laptop")
    a.spend(a.bedroom, 2)
    if change == "off here":
        a.follow.switch(False)
    elif change == "off there":
        b.follow.switch(False)
    elif change == "gone":
        b.friends.stop()
    elif change == "not own":
        b.friends.link.set_sharing("Tsiv", own=False)
    if change == "quiet":
        a.assistant.routines.tell("I was off.", quiet=True)
        assert a.noted[-1] == "I was off." and not a.said
    else:
        rings(a)
        soon(lambda: a.said == ["The pasta is ready."])
    assert not b.said


def test_music_from_a_room_with_another_computer(pair):
    a, b = pair
    a.say("my living room speaker is called Main-PC")
    a.player.on = "MAIN-PC"
    stand(b)
    a.spend(None, 3)
    b.living.people, b.living.names = 1, []     # somebody else stays
    a.spend(a.bedroom, 20)
    assert a.player.moved == []
    b.living.people = 0
    a.spend(a.bedroom, 8)
    assert a.player.moved == ["Bedroom Sonos"]


def test_friends_learn_nothing_and_cannot_talk(pair):
    a, b = pair
    b.friends.link.set_sharing("Tsiv", own=False, home=True, calls=True)
    stand(b)
    number = a.friends.link.friends()[0]["id"]
    for what in ({"do": "with you"}, {"do": "speak", "words": "hello"}, {"do": "hush"}, {"do": "take call", "friend": "x"}, {"do": "give call"}):
        assert a.friends.link.near(number, what) == ("not_shared", {})
    assert not b.said


# -- calls


@pytest.fixture
def three(pair, tmp_path):
    """Both computers of Tsiv are linked with Maria, who allows calls from both."""
    a, b = pair
    m = Neighbour(tmp_path / "m")
    for home, name in ((a, "Tsiv"), (b, "Tsiv 2")):
        m.friends.link.accept(home.friends.link.invite(name)["code"], "Maria")
        m.friends.link.set_sharing(name, calls=True)
    for home in (a, b, m):
        home.microphone = FakeVoice()
    a.assistant.calls.start(next(f for f in a.friends.link.friends() if f["name"] == "Maria"))
    soon(lambda: m.assistant.calls.call)
    m.assistant.calls.answer()
    soon(lambda: a.assistant.calls.call.state == "talking")
    yield a, b, m
    m.close()


def talking(home, name):
    call = home.assistant.calls.call
    return call and call.state == "talking" and call.name == name


@pytest.mark.parametrize("way", ["there", "here"])
def test_a_call_moves(three, way):
    a, b, m = three
    if way == "there":
        assert a.say("Move the call to my laptop.") == "Maria is being called from the laptop."
    else:
        assert b.say("Move the call here.") == "One moment."
    soon(lambda: talking(b, "Maria") and talking(m, "Tsiv 2"))
    assert not a.assistant.calls.call
    soon(lambda: "Tsiv 2 goes on from another computer." in m.said)
    b.microphone.say(np.full(RATE, 0.2, np.float32))
    soon(lambda: m.assistant.calls.call.speaker.playing.count)


def test_a_call_to_an_older_cheddar_rings_there(three):
    a, b, m = three
    m.assistant.calls._happened, real = lambda call, data: None if b"moving" in data else real(call, data), m.assistant.calls._happened
    a.say("move the call to my laptop")
    soon(lambda: m.assistant.calls.call and m.assistant.calls.call.state == "ringing" and m.assistant.calls.call.name == "Tsiv 2")


def test_what_keeps_a_call_where_it_is(three):
    a, b, m = three
    b.microphone = None
    assert a.say("move the call to my laptop") == "That computer has no microphone." and talking(a, "Maria")
    b.follow.switch(False)
    assert "Follow me" in a.say("move the call to my laptop") and talking(a, "Maria")
    b.follow.switch(True)
    b.friends.link.remove("Maria")
    assert "isn't linked with that friend" in a.say("move the call to my laptop") and talking(a, "Maria")
    assert "Not during a call" in a.say("what time is it", Voice(None, "", ""))


def test_no_call_to_move(pair):
    a, b = pair
    assert a.say("move the call to my laptop") == "There is no call." and b.say("move the call here") == "There is no call to move."


def test_after_hanging_up_nobody_gets_in(three):
    """Whoever says that they go on elsewhere can't get back in when the friend hung up themselves."""
    a, b, m = three
    calls = a.assistant.calls
    calls.moving(calls.call, b.friends.link.me)
    soon(lambda: m.assistant.calls.awaited[0])
    m.assistant.calls.hang_up()
    soon(lambda: not calls.call)
    b.assistant.calls.start(next(f for f in b.friends.link.friends() if f["name"] == "Maria"))
    soon(lambda: m.assistant.calls.call)
    time.sleep(0.3)
    assert m.assistant.calls.call.state == "ringing"


def test_it_starts_and_stops(home, monkeypatch):
    home.follow.start()
    started = time.time()
    home.follow.stop()
    assert time.time() - started < 1.5
