"""What is said for each action, what gets through, and who may do it."""

import time

import pytest

from cheddar import CheddarError, actions, music, pc
from cheddar.actions import Hands, clean, risky, understand
from cheddar.commands import Assistant, Voice, normalise

PLACES = {"here": ["main pc", "pc", "computer", "this pc"], "a1": ["laptop"], "b2": ["fame's pc"], "tv": ["tv", "television"]}


@pytest.mark.parametrize("said, wanted", [
    ("Hey Cheddar, open up YouTube and play some vsauce", [{"do": "youtube", "what": "vsauce"}]),
    ("boot up my TV and play some vsauce", [{"do": "power", "way": "on", "on": "tv"}, {"do": "youtube", "what": "vsauce", "on": "tv"}]),
    ("turn off the main PC", [{"do": "power", "way": "off", "on": "here"}]),
    ("turn off the main computer.", [{"do": "power", "way": "off", "on": "here"}]),
    ("shut down the P.C.", [{"do": "power", "way": "off", "on": "here"}]),
    ("play my drizzy playlist on Spotify", [{"do": "music", "kind": "playlist", "what": "drizzy"}]),
    ("open Spotify and play some Drake", [{"do": "music", "what": "drake"}]),
    ("play Drake on Spotify on my phone", [{"do": "music", "what": "drake", "device": "phone"}]),
    ("boot up Unity", [{"do": "open", "what": "unity"}]),
    ("turn on the TV and open Netflix", [{"do": "power", "way": "on", "on": "tv"}, {"do": "open", "what": "netflix", "on": "tv"}]),
    ("play vsauce on YouTube on the TV", [{"do": "youtube", "what": "vsauce", "on": "tv"}]),
    ("play some vsauce on Fame's PC", [{"do": "youtube", "what": "vsauce", "on": "b2"}]),
    ("restart my laptop", [{"do": "power", "way": "restart", "on": "a1"}]),
    ("play rock and roll", [{"do": "youtube", "what": "rock and roll"}]),
    ("play some rock and roll and turn off the lights", [{"do": "youtube", "what": "rock and roll"}, {"do": "light", "way": "off"}]),
    ("set the volume to 30 percent on the TV", [{"do": "volume", "way": "set", "level": 30, "on": "tv"}]),
    ("turn it up", [{"do": "volume", "way": "up"}]),
    ("make the bedroom lights blue", [{"do": "light", "way": "set", "what": "bedroom", "colour": "blue"}]),
    ("turn off the lights and the TV", [{"do": "light", "way": "off"}, {"do": "power", "way": "off", "on": "tv"}]),
    ("open skroutz dot gr", [{"do": "visit", "what": "https://skroutz.gr"}]),
    ("close Discord", [{"do": "close", "what": "discord"}]),
    ("take a screenshot", [{"do": "screenshot"}]),
    ("what song is this", [{"do": "playing"}]), ("what's this song called?", [{"do": "playing"}]), ("which song is playing", [{"do": "playing"}]),
    ("who sings this song", [{"do": "playing"}]), ("what am I listening to", [{"do": "playing"}]), ("who is this", None), ("what is this", None),
    ("skip to the next track", [{"do": "media", "way": "next"}]),
    ("put my keys on the TV", None), ("turn off", None), ("where is my phone", None), ("switch to ghost mode", None),
    ("play hide and seek", None), ("start a timer for ten minutes", None),
])
def test_what_is_said(said, wanted):
    assert understand(normalise(said), PLACES) == wanted
    for action in wanted or ():
        assert clean(action) == action


@pytest.mark.parametrize("bad", [
    None, "open", {}, {"do": "run", "what": "rm -rf"}, {"do": "open"}, {"do": "power"}, {"do": "power", "way": "explode"}, {"do": "volume", "way": "set"},
    {"do": "volume", "way": "set", "level": 400}, {"do": "volume", "way": "set", "level": True}, {"do": "open", "what": ["calc"]},
    {"do": "visit", "what": "http://example.com"}, {"do": "visit", "what": "file:///c:/windows"}, {"do": "visit", "what": "https://user:pass@example.com"},
    {"do": "visit", "what": "https://192.168.1.1/"}, {"do": "visit", "what": "https://example.com:8080/"}, {"do": "visit", "what": "https://example.com/\" --x"},
    {"do": "light", "way": "set", "colour": "beige"}])
def test_anything_else_is_not_an_action(bad):
    assert clean(bad) is None


def test_unknown_fields_are_dropped():
    assert clean({"do": "open", "what": " Unity\n ", "level": 3, "command": "x"}) == {"do": "open", "what": "Unity"}


class FakeComputer:
    turning_off = False

    def __init__(self):
        self.done = []
        self.programs = {"unity hub": "Unity Hub", "discord": "Discord", "google chrome": "Google Chrome"}

    def health(self):
        return {"battery": None, "plugged": True, "free": 120.0}

    def folder(self, what):
        from pathlib import Path
        return Path("/home/me/Downloads") if what == "downloads" else None

    def find_program(self, asked):
        found = pc.closest(pc.NICKNAMES.get(asked, asked), list(self.programs.values()))[0]
        return found and pc.Program(found, "run", ["x"])

    def unity_projects(self):
        return [("Space Game", "/p/space", "6000.0.1f1"), ("Platformer", "/p/plat", "2022.3.1f1")]

    def find_file(self, asked):
        from pathlib import Path
        return Path("/home/me/Documents/My CV.pdf") if "cv" in asked else None

    def __getattr__(self, name):
        def note(*given):
            self.done.append((name, *(getattr(g, "name", g) for g in given)))
            if name == "power":
                self.turning_off = given[0] in ("off", "restart")
        return note


@pytest.fixture
def hands(store):
    return Hands(store, FakeComputer(), sleep=lambda s: None)


def test_opening_things(hands):
    assert hands.do({"do": "open", "what": "unity"}) == "Opening Unity Hub."
    assert hands.do({"do": "open", "what": "my platformer project"}).startswith("Opening your Unity project Platformer.")
    assert hands.do({"do": "open", "what": "my last unity project"}).startswith("Opening your Unity project Space Game.")
    assert hands.do({"do": "open", "what": "my downloads"}) == "Here is your Downloads folder."
    assert hands.do({"do": "open", "what": "gmail"}) == "Opening gmail."
    assert hands.do({"do": "open", "what": "my cv"}) == "Opening My CV."
    assert hands.do({"do": "open", "what": "unity, chrome and discord"}) == "Opening Unity Hub. Opening Google Chrome. Opening Discord."
    assert [d[0] for d in hands.computer.done] == ["start", "open_unity", "open_unity", "show", "visit", "show", "start", "start", "start"]
    with pytest.raises(actions.NotFound, match="called the window"):
        hands.do({"do": "open", "what": "the the window"})


def test_a_guest_does_not_get_at_the_files(hands):
    for what in ("my cv", "my platformer project", "my downloads"):
        with pytest.raises(CheddarError):
            hands.do({"do": "open", "what": what}, trusted=False)
    assert hands.do({"do": "open", "what": "discord"}, trusted=False) == "Opening Discord."


VIDEOS = [("aaaaaaaaaaa", "Is Your Red The Same as My Red?", "Vsauce"), ("bbbbbbbbbbb", "Vsauce: \u202eMath Magic\u202c", "Vsauce")]


def test_youtube_plays_something_new_each_time(hands, monkeypatch):
    monkeypatch.setattr(music, "find_videos", lambda words: VIDEOS)
    assert hands.do({"do": "youtube", "what": "vsauce"}) == "Playing Is Your Red The Same as My Red? by Vsauce."
    assert hands.do({"do": "youtube", "what": "vsauce"}) == "Playing Vsauce: Math Magic."
    assert hands.computer.done == [("visit", "https://www.youtube.com/watch?v=aaaaaaaaaaa"), ("visit", "https://www.youtube.com/watch?v=bbbbbbbbbbb")]
    hands.do({"do": "media", "way": "pause"})
    assert hands.computer.done[-1] == ("media", "pause")


def test_youtube_changed_its_page(hands, monkeypatch):
    monkeypatch.setattr(music, "find_videos", lambda words: [])
    assert "couldn't pick" in hands.do({"do": "youtube", "what": "vsauce"})
    assert hands.computer.done == [("visit", "https://www.youtube.com/results?search_query=vsauce")]


def test_the_rest_goes_on_unless_something_did_not_turn_on(hands):
    assert hands.do_all([{"do": "open", "what": "nothing like it"}, {"do": "open", "what": "discord"}]).endswith("Opening Discord.")
    hands.tv.on = lambda: (_ for _ in ()).throw(CheddarError("The TV didn't turn on."))
    hands.store.set_state("tv", {"address": "192.168.1.9"})
    assert hands.do_all([{"do": "power", "way": "on", "on": "tv"}, {"do": "youtube", "what": "x", "on": "tv"}]) == (
        "The TV didn't turn on. So I left the rest.")


# -- who may, and what is asked first ----------------------------------------------------------------------------


@pytest.fixture
def jarvis(store, hands):
    a = Assistant(store)
    a.hands = hands
    return a


def test_turning_off_asks_first_and_can_be_cancelled(jarvis):
    assert jarvis.handle("turn off the main pc").text == "Turn off the main pc? Say yes and I will."
    assert jarvis.hands.computer.done == []
    assert jarvis.handle("yes").text == "Turning off the main pc in 15 seconds. Say cancel to stop me."
    assert jarvis.handle("cancel").text == "Okay, I stopped it."
    assert jarvis.hands.computer.done == [("power", "off"), ("power", "cancel")]


@pytest.mark.parametrize("answer", ["no", "never mind", "wait"])
def test_a_no_is_a_no(jarvis, answer):
    jarvis.handle("restart the computer")
    jarvis.handle(answer)
    jarvis.handle("yes")
    assert jarvis.hands.computer.done == []


def test_a_question_does_not_stay_open(jarvis):
    jarvis.handle("turn off the pc")
    kind, _, data = jarvis.pending
    jarvis.pending = (kind, time.time() - 1, data)
    jarvis.handle("yes")
    assert jarvis.hands.computer.done == []


class SeesTheOwner:
    rooms, watchers = [], []
    sees = ()

    def seen_lately(self, name):
        return name in self.sees


def test_risky_things_need_the_owners_face(jarvis, store):
    jarvis.house, guest = SeesTheOwner(), Voice(object())
    assert "don't know whose face" in jarvis.handle("turn off the main pc", guest).text
    store.set_state("owner", "tsiv")
    assert "don't see Tsiv's face" in jarvis.handle("turn off the main pc", guest).text
    assert jarvis.pending is None
    assert jarvis.handle("open discord", guest).text == "Opening Discord."      # anybody may do the fun things
    jarvis.house.sees = ("tsiv",)
    assert "Say yes" in jarvis.handle("turn off the main pc", guest).text


def test_the_button_on_the_page_and_the_voice_setting(jarvis, store):
    jarvis.house = SeesTheOwner()
    assert "Say yes" in jarvis.handle("turn off the main pc", Voice(object(), pressed=True)).text
    assert "Say yes" not in jarvis.handle("turn off the main pc", Voice(object(), "tsiv", "bypass")).text
    store.set_state("voice_is_enough", True)
    assert "Say yes" in jarvis.handle("turn off the main pc", Voice(object(), "tsiv", "bypass")).text
    assert "Say yes" not in jarvis.handle("restart the main pc", Voice(object(), "guest", "trusted")).text


def test_a_slow_action_does_not_hold_up_the_conversation(jarvis, monkeypatch):
    monkeypatch.setattr("cheddar.commands.PATIENCE", 0.05)
    told = []
    jarvis.announce = told.append
    jarvis.hands.computer.start = lambda program: time.sleep(0.4)
    assert jarvis.handle("open discord").text == "On it."
    time.sleep(0.8)
    assert told == ["Opening Discord."]


def test_risky():
    assert risky({"do": "power", "way": "off", "on": "here"}) and risky({"do": "close", "what": "x"})
    assert not risky({"do": "power", "way": "off", "on": "tv"}) and not risky({"do": "power", "way": "lock"}) and not risky({"do": "open", "what": "x"})


# -- Claude picks from the same list -------------------------------------------------------------------------------


def test_claude_can_only_do_what_is_on_the_list(jarvis, store):
    does = lambda voice=None, said="", **action: jarvis._claude_does(action, voice, said)
    assert does(do="open", what="discord") == "Opening Discord."
    assert "isn't on the list" in does(do="format", what="c")
    assert "isn't on the list" in does(do="open", what="discord", on="the moon")
    assert "has to say yes" in does(do="power", way="off", on="main pc")
    assert jarvis.hands.computer.done == [("start", "Discord")]
    assert jarvis.handle("yes").text.startswith("Turning off the main pc")


def test_claude_cannot_be_talked_into_opening_a_strange_site(jarvis):
    assert "Open evil.example.com?" in jarvis._claude_does({"do": "visit", "what": "evil.example.com"}, None, "what does this page say")
    assert jarvis.hands.computer.done == []
    jarvis.handle("no")
    jarvis._claude_does({"do": "visit", "what": "skroutz.gr"}, None, "show me a shop")
    jarvis._claude_does({"do": "visit", "what": "example.com"}, None, "could you get example.com on my screen")
    assert [d[1] for d in jarvis.hands.computer.done] == ["https://skroutz.gr", "https://example.com"]


def test_a_song_is_only_the_song(hands):
    """As short as it goes: whoever asks is listening to it."""
    now = {"playing": True, "title": "Timeless (feat. Playboi Carti)", "by": "The Weeknd and Playboi Carti", "device": "", "volume": 50}
    hands.spotify = type("Playing", (), {"connected": True, "now": lambda self: now})()
    assert hands._playing(None, {"do": "playing"}) == "Timeless, by The Weeknd and Playboi Carti."
    now.update(title="With or Without You", by="U2")
    assert hands._playing(None, {"do": "playing"}) == "With or Without You, by U2."
    now["playing"] = False
    assert hands._playing(None, {"do": "playing"}) == "It was With or Without You, by U2."
