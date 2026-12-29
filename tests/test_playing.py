"""Hints for games, game nights, "two more games", builds at night, and setups of the desk."""

import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from conftest import voice
from nearby_homes import Neighbour, friend, link, soon
from test_api import ok
from test_brain import brain, message, words  # noqa: F401  (brain is a fixture)
from test_records import web  # noqa: F401

from cheddar import CheddarError, counting, desks, gamenight, hints, ingame, nightbuild, pc, playing, tools
from cheddar import link as link_module
from cheddar.actions import Hands
from cheddar.commands import Assistant, normalise
from cheddar.desktop import Window
from cheddar.gaming import Gaming
from cheddar.places import MAXIMISED, MINIMISED, NORMAL, Screen
from cheddar.routines import Routines

on_windows = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
GAME = r"D:\SteamLibrary\steamapps\common\Hollow Knight\hollow_knight.exe"


class Play:
    """A pretended screen with one game on it."""

    def __init__(self):
        self.path, self.whole, self.picture = GAME, False, level(1)
        self.window = Window(7, "hollow_knight", "Hollow Knight", "UnityWndClass", False, (0, 0, 1920, 1080), 1.0, 70)
        self.sight = ingame.Sight(lambda program, title: "Bank" in title, lambda: self.window, lambda: (self.path, self.whole), lambda: [Screen((0, 0, 1920, 1080), (0, 0, 1920, 1040), True, 1.0)],
                                  lambda handle: self.picture)


def level(seed, wide=1280, tall=720):
    """What some place in a game may look like."""
    rng = np.random.default_rng(seed)
    base = cv2.resize(rng.integers(0, 255, (3, 5, 3), np.uint8), (wide, tall), interpolation=cv2.INTER_CUBIC)
    return np.clip(base.astype(int) + rng.integers(-6, 6, (tall, wide, 1)), 0, 255).astype(np.uint8)


@pytest.fixture
def kit(store, tmp_path):
    a = Assistant(store)
    a.said, a.alerts, a.now, a.quiet, a.in_game = [], [], [datetime(2026, 11, 24, 21).timestamp()], [False], [False]
    a._need_owner = lambda *_: None
    k = tools.Kit(lambda w, quiet=False: a.said.append(("quietly: " if quiet else "") + w), lambda w, page="": a.alerts.append(w), lambda: None, lambda page: None,
                  lambda line: None, lambda: a.quiet[0], lambda: a.in_game[0])
    a.hands = Hands(store)
    a.hands.computer = computer = Pc(tmp_path)
    a.computer = computer
    a.routines = Routines(a, None, k.announce)
    a.gaming = Gaming(store, front=lambda: None)
    playing.add(a, k)
    a.play = Play()
    t = a.tools
    t.hints.sight = t.counting.sight = a.play.sight
    for part in (t.hints, t.counting, t.nightbuild, t.gamenight):
        part.clock = lambda: a.now[0]
    return a


class Pc(pc.Computer):
    """A computer with some programs, Unity projects and an editor, that writes down what it starts."""

    def __init__(self, folder):
        super().__init__()
        self.root, self.done, self.names, self.projects = folder, [], ["Valheim", "Discord", "OBS Studio", "Visual Studio Code"], []
        self.editors, self.away, self.plugged = {}, 3600, True

    def programs(self, fresh=False):
        return [pc.Program(n, "address", "steam://rungameid/1") for n in self.names]

    def start(self, program):
        self.done.append(program.name)

    def _hand_over(self, target):
        self.done.append(target)

    def unity_projects(self):
        return self.projects

    def open_unity(self, path, version):
        self.done.append(f"Unity {path}")

    def unity_editor(self, version):
        return self.editors.get(version)

    def idle(self):
        return self.away

    def health(self):
        return {"battery": None, "plugged": self.plugged, "free": 100}


def say(a, words):
    return a.handle(words).text


def meant(sentence):
    """Which functions of mine look at this sentence, going by the words alone."""
    return [f.__name__ for pattern, f in playing.EARLY if pattern.fullmatch(normalise(sentence))]


# -- what is said ------------------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("sentence, function", [
    ("I'm stuck", "_stuck"), ("Hey Cheddar, give me a hint", "_stuck"), ("what do I do here?", "_stuck"), ("how do I beat this boss?", "_stuck"), ("another hint", "_another_hint"),
    ("just tell me", "_solution"), ("tell me the solution", "_solution"), ("two more games", "_more_games"), ("one more match and then I stop", "_more_games"), ("okay, 3 games and then I'm going to bed", "_more_games"),
    ("last game", "_last_game"), ("this is my last game", "_last_game"), ("how many games left?", "_games_left"), ("how many more games?", "_games_left"), ("never mind the games", "_uncounted"),
    ("that was one", "_that_was_one"), ("that wasn't one", "_not_one"), ("plan a game night with Fame", "_plan_night"), ("find an evening for Fame and me to play Valheim", "_find_evening"),
    ("when are we both free?", "_both_free"), ("when is the game night?", "_when_night"), ("cancel the game night", "_cancel_night"), ("start the game night", "_start_night"),
    ("yes to the game night", "_answer_night"), ("build my game tonight", "_build_tonight"), ("build Cheese Game every night", "_build_tonight"), ("did the build work?", "_build_worked"),
    ("stop building at night", "_no_build"), ("remember this desk as Unity setup", "_keep_desk"), ("Unity setup", "_use_desk"), ("set up my desk for streaming", "_use_desk"),
    ("what setups do I have?", "_desks"), ("forget the streaming setup", "_forget_desk")])
def test_what_is_said(sentence, function):
    assert function in meant(sentence)


@pytest.mark.parametrize("sentence", [
    "I'm stuck in traffic", "what do I do with old batteries", "where do I go on holiday", "how do I beat eggs", "tell me the answer to life", "how many games do I have", "two more games in the drawer",
    "one more thing", "last game of thrones episode", "when is the match", "plan my day", "find an evening dress", "when are we going", "cancel the alarm", "build a wall", "build a ship in a bottle",
    "did the plant grow", "set up a timer for 5 minutes", "set up an alarm", "the setup of the new router is hard", "how do I set up my printer", "remember this as my mug", "remember my desk is messy",
    "forget everything", "that was fun", "what is the setup fee", "start the timer", "never mind"])
def test_look_alikes(kit, sentence):
    """None of these does or says anything of mine."""
    kit.play.path, kit.play.window = "C:/Windows/notepad.exe", kit.play.window._replace(box=(0, 0, 500, 500))
    for pattern, f in playing.EARLY:
        match = pattern.fullmatch(normalise(sentence))
        assert match is None or f(kit, None, **match.groupdict()) is None, f.__name__
    assert kit.pending is None


# -- a hint -----------------------------------------------------------------------------------------------------------------------------------------------------


def hint(say, new=False):
    import json
    return message(words(json.dumps({"say": say, "new": new})))


def test_which_window_is_a_game():
    play = Play()
    assert play.sight.game() is play.window
    play.path = "C:/Users/x/Desktop/thing.exe"
    assert play.sight.game() is play.window     # it fills the screen
    play.window = play.window._replace(box=(100, 100, 900, 700))
    assert play.sight.game() is None
    play.whole = True
    assert play.sight.game() is play.window
    for program in ("chrome", "vlc", "POWERPNT", "obs64", "Unity", "Cheddar"):
        play.path, play.whole, play.window = f"C:/x/{program}.exe", False, play.window._replace(program=program, box=(0, 0, 1920, 1080))
        assert play.sight.game() is None, program
    play.path, play.window = GAME, play.window._replace(title="My Bank")
    assert play.sight.game() is None


def test_hints_get_clearer(kit, brain):  # noqa: F811
    kit.brain = kit.tools.hints.brain = brain(hint("Look up."), hint("The bell above the door matters."), hint("Hit the bell with your nail."))
    assert say(kit, "I'm stuck") == "For a hint I send a picture of the game to Claude. Is that okay?" and not kit.brain.server.requests
    assert say(kit, "yes") == "Look up."
    assert say(kit, "another hint") == "The bell above the door matters."
    assert say(kit, "just tell me") == "Hit the bell with your nail."
    first, second, third = (r["messages"][0]["content"][-1]["text"] for r in kit.brain.server.requests)
    assert "Hollow Knight" in first and "nudge" in first and "I'm stuck" in first
    assert "Look up." in second and "clearer" in second and "solution, as exactly" in third
    assert kit.tools.hints.today() == 3


def test_another_place_begins_anew(kit, brain):  # noqa: F811
    kit.store.set_state("hints", True)
    kit.tools.hints.brain = brain(*[hint(str(n)) for n in range(1, 9)])
    steps = lambda: kit.tools.hints.spots["hollow_knight"]["step"]
    say(kit, "I'm stuck")
    turned = np.roll(kit.play.picture, 200, 1)
    kit.play.picture = turned       # the same place, looking a little to the side
    say(kit, "give me a hint")
    assert steps() == 2
    kit.play.picture = level(99)
    say(kit, "I'm stuck")
    assert steps() == 1
    say(kit, "another hint")
    kit.now[0] += hints.SPOT_FOR + 1
    say(kit, "I'm stuck")
    assert steps() == 1
    kit.now[0] += hints.SPOT_FOR + 1
    kit._ask_claude = lambda said, voice: playing.atdesk.Reply("Claude")
    assert say(kit, "just tell me") == "Claude"        # nothing to tell the rest of
    kit.tools.hints.brain = brain(hint("New nudge.", new=True))
    kit.tools.hints.spots["hollow_knight"] = {"step": 2, "said": ["a", "b"], "look": hints.look_of(kit.play.picture), "at": kit.now[0]}
    assert say(kit, "I'm stuck") == "New nudge." and steps() == 1


def test_no_hint_without(kit, brain):  # noqa: F811
    kit._ask_claude = lambda said, voice: playing.atdesk.Reply("Claude")
    kit.store.set_state("hints", True)
    assert "I need Claude" in say(kit, "give me a hint")
    b = kit.tools.hints.brain = brain()
    kit.play.picture = np.zeros((1080, 1920, 3), np.uint8)
    assert say(kit, "I'm stuck") == ingame.NO_PICTURE
    kit.play.picture = None
    assert "picture" in say(kit, "I'm stuck")
    kit.play.picture = level(1)
    kit.store.ghost = True
    assert "Ghost mode" in say(kit, "I'm stuck")
    kit.store.ghost = False
    kit.store.set_state("hinted", ["2026-11-24", hints.A_DAY])
    assert "my limit" in say(kit, "I'm stuck")
    kit.play.path, kit.play.window = "C:/Windows/notepad.exe", kit.play.window._replace(box=(0, 0, 500, 500))
    assert say(kit, "I'm stuck") == "Claude" and say(kit, "another hint") == "Claude"
    assert not b.server.requests
    kit.play = None


def test_no_picture_of_a_match_against_others(kit, brain):  # noqa: F811
    b = kit.tools.hints.brain = brain(message(words("Stay near your team.")))
    kit.play.window = kit.play.window._replace(program="VALORANT-Win64-Shipping", title="VALORANT")
    assert say(kit, "I'm stuck") == "Stay near your team."
    assert "image" not in str(b.server.requests[0])
    for name in ("cs2", "Counter-Strike 2", "League of Legends", "FortniteClient-Win64-Shipping", "Rainbow Six Siege", "RustClient"):
        assert ingame.against_others(kit.play.window._replace(program=name, title=name)), name
    for name in ("Valheim", "Hollow Knight", "Crusty Castle", "Trust No One", "Portal 2"):
        assert not ingame.against_others(kit.play.window._replace(program=name, title=name)), name


def test_a_stranger_gets_no_picture_of_my_game(kit, store):
    del kit._need_owner
    store.add_voice("tsiv", voice("tsiv").vector, "owner") if hasattr(store, "add_voice") else store.set_state("owner", "tsiv")
    store.set_state("owner", "tsiv")
    store.set_state("hints", True)
    assert "I only look at your game for Tsiv" in kit.handle("I'm stuck", voice("", "")).text


# -- two more games --------------------------------------------------------------------------------------------------------------------------------------------


def screen(*lines, seed=1):
    """A game's picture with words on it: (words, x, y, size)."""
    picture = level(seed)
    for said, x, y, size in lines:
        for colour, thick in ((0, 0, 0), 8), ((255, 255, 255), 3):
            cv2.putText(picture, said, (x, y), cv2.FONT_HERSHEY_DUPLEX, size, colour, thick, cv2.LINE_AA)
    return picture


def lines(*said, tall=0.08):
    return [(words, (0.4, 0.4, 0.6, 0.4 + tall)) for words in said]


@pytest.fixture
def games(kit):
    """A game whose words a test chooses. `after(seconds, words)` goes on looking."""
    c = kit.tools.counting
    kit.words = lines("Score 3")
    c.read = lambda picture: kit.words

    def after(seconds, *said):
        kit.words = lines(*said)
        for _ in range(int(seconds / counting.EVERY)):
            kit.now[0] += counting.EVERY
            c.tick()
        spoken, kit.said[:] = list(kit.said), []
        return spoken
    kit.after = after
    return kit


def test_two_more_games(games):
    say(games, "two more games")
    assert say(games, "how many games left?") == "Two."
    assert games.after(12, "Victory", "Press any key") == []       # it was over already when I began
    assert games.after(300, "Score 1") == []
    assert games.after(60, "VICTORY!", "Continue") == ["One left."]
    assert games.after(30, "Loading") == [] and games.after(30, "Match results", "Leave") == []     # still the same end
    assert games.after(400, "Score 0") == []
    assert games.after(30, "Defeat") == ["That was the last one."]
    assert say(games, "how many games left?") == "None. That was the last one."
    assert games.after(counting.AGAIN + 30, "Score 4") == ["You wanted to stop after that one."]
    assert games.after(2000, "Defeat") == [] and "not counting" in say(games, "how many games left?")


def test_that_was_one(games):
    assert say(games, "one more match and then I stop") == "Okay, one more game."
    say(games, "three more games")
    games.after(120, "Health", "Map")
    games.words = lines("Health", "Podium Time", "GG") + lines("small chat line", tall=0.01)
    assert say(games, "that was one") == "Two left."
    assert games.tools.counting.taught("hollow_knight") == [["podium time"]]       # what is there all the time and what is small says nothing
    assert say(games, "that was one") == "I had that one. Two left."
    assert games.after(120, "Podium time") == [] and games.after(200, "Health") == []
    assert games.after(30, "PODIUM TIME", "Health") == ["One left."]
    assert say(games, "that wasn't one") == "Okay, two left."
    assert say(games, "never mind the games") == "Okay."
    assert games.after(600, "Podium time") == []


def test_counting_survives_a_restart_and_ends_without_a_game(games, store):
    say(games, "two more games")
    again = counting.Counting(store, games.play.sight, games.said.append, clock=lambda: games.now[0])
    assert again.left() == 2
    games.play.window = None
    games.after(counting.OVER + 60)
    assert again.left() is None


def test_counting_sees_nothing_in_ghost_mode_or_in_the_dark(games, store):
    store.ghost = True
    assert say(games, "two more games").endswith('Say "that was one" after each.')
    games.tools.counting.read = lambda picture: pytest.fail("I looked")
    games.after(60, "Victory")
    store.ghost = False
    games.play.picture = np.zeros((720, 1280, 3), np.uint8)
    assert "I can't see this game's picture" in say(games, "two more games")
    games.after(60, "Victory")
    assert say(games, "that was one") == "One left."


def test_last_game_needs_a_game(games):
    assert say(games, "last game") == "Okay, one more game."
    say(games, "never mind the games")
    games.play.window = None
    games._ask_claude = lambda said, voice: playing.atdesk.Reply("Claude")
    assert say(games, "last game") == "Claude" and say(games, "one more game") == "Claude" and say(games, "that was one") == "Claude"
    assert say(games, "two more games") == "Okay, two more games."


def test_words_at_the_end():
    for said in ("VICTORY", "Defeat!", "GAME OVER", "Match Results", "You win", "YOU LOSE", "You Won!", "ΝΙΚΗ", "Ήττα", "Τέλος παιχνιδιού", "The winner", "2nd place", "Your team won", "Έχασες"):
        assert counting.ended(counting.shown(lines(said))), said
    for said in ("Victory conditions", "Round 3", "You died", "Winner takes all of it", "Win the game", "Defeat the boss", "Ήττα του", "Results of the vote"):
        assert not counting.ended(counting.shown(lines(said))), said
    assert not counting.ended(counting.shown(lines("Victory", tall=0.01)))      # in the chat


def test_reading_a_real_picture(kit):
    """With the real reader on drawn screens, and how long one look takes."""
    c = kit.tools.counting
    kit.gaming.playing = True
    say(kit, "two more games")
    at = lambda picture: (setattr(kit.play, "picture", cv2.resize(picture, (1920, 1080))), kit.now.__setitem__(0, kit.now[0] + 6), c.tick())
    hud = [("HP 100", 40, 680, 0.9), ("Ammo 24", 1060, 680, 0.9), ("Capture the point", 480, 60, 0.8)]
    for n in range(12):
        at(screen(*hud, seed=n))
    assert kit.said == []
    at(screen(("VICTORY", 440, 330, 3.2), ("Continue", 560, 640, 1.0), seed=3))
    assert kit.said == ["One left."]
    print(f"one look: {c.took * 1000:.0f} ms")


# -- a build at night ---------------------------------------------------------------------------------------------------------------------------------------

# Stands for Unity: does what the file plan.txt beside it says, and writes the log that Unity would.
UNITY = """
import pathlib, sys, time
given = sys.argv[1:]
value = lambda name: given[given.index(name) + 1]
here, project, out, log = pathlib.Path(__file__).parent, pathlib.Path(value("-projectPath")), pathlib.Path(value("-buildWindows64Player")), pathlib.Path(value("-logFile"))
assert "-batchmode" in given and "-quit" in given and "-nographics" in given
plan = (here / "plan.txt").read_text()
(here / "asked.txt").write_text(str(project))
(project / "Library").mkdir(exist_ok=True)
if plan == "sleep":
    (here / "pid.txt").write_text("on")
    time.sleep(60)
if plan == "fine":
    out.write_bytes(b"x" * 3_000_000)
    data = out.parent / (out.stem + "_Data"); data.mkdir(); (data / "level0").write_bytes(b"y" * 2_000_000)
    spare = out.parent / "Game_BurstDebugInformation_DoNotShip"; spare.mkdir(); (spare / "big").write_bytes(b"z" * 9_000_000)
    log.write_text("Build Finished, Result: Success.\\n")
    sys.exit(0)
log.write_text(plan)
sys.exit(1)
"""


@pytest.fixture
def studio(kit, tmp_path):
    """A Unity project, an editor that is a script, and the middle of a night."""
    project, unity = tmp_path / "Cheese Game", tmp_path / "editor"
    for name, inside in {"Assets/PlayerController.cs": "class P {}", "Assets/Scenes/Main.unity": "%YAML", "Packages/manifest.json": "{}", "ProjectSettings/ProjectVersion.txt": "m_EditorVersion: 6000.0.23f1\nm_X: 1\n",
                         "ProjectSettings/EditorBuildSettings.asset": "%YAML 1.1\nEditorBuildSettings:\n  m_Scenes:\n  - enabled: 1\n    path: Assets/Scenes/Main.unity\n    guid: 1\n"
                                                                      "  - enabled: 0\n    path: Assets/Scenes/Old.unity\n    guid: 2\n"}.items():
        file = project / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(inside)
    long_ago = datetime(2026, 11, 1).timestamp()
    for file in project.rglob("*.*"):
        os.utime(file, (long_ago, long_ago))
    unity.mkdir()
    (unity / "unity.py").write_text(UNITY)
    (unity / "plan.txt").write_text("fine")
    kit.computer.projects = [("Cheese Game", project, "6000.0.23f1"), ("Other", tmp_path / "Other", "2022.3.1f1")]
    kit.computer.editors = {"6000.0.23f1": unity / "unity.py"}
    b = kit.tools.nightbuild
    b.start_unity, b.wait = lambda command: nightbuild.run([sys.executable, *command]), 0.05
    b.idle = kit.computer.idle
    kit.project, kit.unity_folder, kit.b = project, unity, b
    kit.at = lambda *when: kit.now.__setitem__(0, datetime(*when).timestamp())
    kit.at(2026, 11, 24, 22)
    return kit


def test_build_my_game_tonight(studio, store):
    assert say(studio, "build my game tonight") == "Okay, I'll build Cheese Game tonight after 1:00 AM, when nobody is here. Leave the computer on."
    assert say(studio, "did the build work?") == "I haven't built Cheese Game yet."
    studio.b.tick()
    studio.at(2026, 11, 25, 1, 5)
    for reason, back in ((lambda: setattr(studio.computer, "away", 60), lambda: setattr(studio.computer, "away", 3600)), (lambda: setattr(studio.gaming, "playing", True), lambda: setattr(studio.gaming, "playing", False)),
                         (lambda: setattr(studio.computer, "plugged", False), lambda: setattr(studio.computer, "plugged", True)), (lambda: setattr(store, "ghost", True), lambda: setattr(store, "ghost", False))):
        reason()
        studio.b.tick()
        assert studio.b.results() == []
        back()
    studio.b.tick()
    row = studio.b.results()[0]
    assert row["ok"] and row["scenes"] == ["Main"] and not row["copy"] and os.path.isfile(row["file"]) and "2026-11-25 01-05" in row["folder"]
    assert studio.project not in list(nightbuild.Path(row["folder"]).parents) and studio.b.jobs() == []
    studio.at(2026, 11, 25, 7, 30)
    studio.b.tick()     # nobody is there yet
    assert studio.said == []
    studio.computer.away = 3
    studio.quiet[0] = True
    studio.b.tick()
    assert studio.said == []
    studio.quiet[0] = False
    studio.b.tick()
    studio.b.tick()
    assert studio.said == ["The build of Cheese Game works, 5 MB."]
    assert say(studio, "did the build work?") == studio.said[0]


def test_the_briefing_says_it_once(studio):
    studio.b._add(name="Cheese Game", path="x", ok=True, size=214 << 20)
    studio.routines.clock = lambda: studio.now[0]
    studio.routines.weather = SimpleNamespace(city="")
    assert "The build of Cheese Game works, 214 MB." in studio.routines.briefing()
    assert "build" not in studio.routines.briefing()
    studio.computer.away = 1
    studio.b.tick()
    assert studio.said == []


def test_a_build_that_breaks(studio):
    (studio.unity_folder / "plan.txt").write_text("Refresh\nAssets/PlayerController.cs(42,17): error CS1002: ; expected\nAssets/PlayerController.cs(42,17): error CS1002: ; expected\n"
                                                  "Assets/Enemy.cs(3,1): error CS0103: The name 'speeed' does not exist in the current context\nScripts have compiler errors.\n")
    say(studio, "build Cheese Game every night")
    studio.at(2026, 11, 25, 2)
    studio.b.tick()
    row = studio.b.results()[0]
    assert row["ok"] is False and row["folder"] == "" and len(row["errors"]) == 2 and os.path.isfile(row["log"])
    assert say(studio, "did the build work?") == "The build of Cheese Game broke. PlayerController, line 42: A semicolon is missing. And 1 more."
    studio.b.tick()
    assert len(studio.b.results()) == 1        # once in a night
    (studio.unity_folder / "plan.txt").write_text("No valid Unity Editor license found. Please activate your license.")
    studio.at(2026, 11, 26, 2)
    studio.b.tick()
    assert "Open Unity Hub and sign in." in studio.b.last() and len(studio.b.results()) == 2
    (studio.unity_folder / "plan.txt").write_text("nothing I know")
    studio.at(2026, 11, 27, 2)
    studio.b.tick()
    assert studio.b.last() == "The build of Cheese Game broke. The log does not say why."
    assert say(studio, "stop building at night") == "Okay, no more builds at night." and studio.b.jobs() == []


def test_every_night_only_what_changed_and_three_builds_stay(studio):
    say(studio, "build my game every night")
    for day in range(1, 7):
        studio.at(2026, 12, day, 3)
        if day != 3:
            os.utime(studio.project / "Assets/PlayerController.cs", (studio.now[0] - 3600,) * 2)
        studio.b.tick()
    assert len(studio.b.results()) == 5
    place = studio.b.place("Cheese Game", studio.project)
    assert sorted(f.name for f in place.iterdir() if f.is_dir()) == ["2026-12-04 03-00", "2026-12-05 03-00", "2026-12-06 03-00"]


def test_an_open_project_is_built_from_a_copy(studio):
    lock = studio.project / "Temp/UnityLockfile"
    lock.parent.mkdir()
    lock.write_text("")
    (studio.project / "Library").mkdir()
    (studio.project / "Library/huge").write_text("x")
    before = nightbuild._files(studio.project)
    studio.at(2026, 11, 25, 2)
    row = studio.b.build("Cheese Game", studio.project)
    copy = studio.b.place("Cheese Game", studio.project) / "copy"
    assert row["ok"] and row["copy"] and (studio.unity_folder / "asked.txt").read_text() == str(copy)
    assert nightbuild._files(studio.project) == before      # nothing in the original changed
    assert not (copy / "Temp").exists() and not (copy / "Library/huge").exists()
    (studio.project / "Assets/PlayerController.cs").write_text("class P { int newer; }")
    (studio.project / "Assets/Scenes/Main.unity").unlink()
    (studio.project / "Assets/New.cs").write_text("class N {}")
    (copy / "Library/cache").write_text("kept")
    nightbuild.bring_up_to_date(studio.project, copy)
    for part in nightbuild.PARTS:
        assert {k: v[0] for k, v in nightbuild._files(copy / part).items()} == {k: v[0] for k, v in nightbuild._files(studio.project / part).items()}
    assert (copy / "Library/cache").read_text() == "kept"


def test_stopping_a_build(studio, store):
    (studio.unity_folder / "plan.txt").write_text("sleep")
    say(studio, "build my game tonight")
    studio.at(2026, 11, 25, 2)

    def building():
        (studio.unity_folder / "pid.txt").unlink(missing_ok=True)
        t = threading.Thread(target=studio.b.tick, daemon=True)
        t.start()
        soon((studio.unity_folder / "pid.txt").exists)
        assert studio.b.last() == "I'm still building Cheese Game."
        return t
    t = building()
    studio.computer.away = 1        # somebody is back, and it goes on, as nobody chose anything else
    time.sleep(0.3)
    assert studio.b.now
    store.set_state("night build gives way", True)
    t.join(10)
    assert studio.b.now is None and studio.b.last() == "I didn't build Cheese Game. Somebody came back, so I stopped."
    assert not [f for f in studio.b.place("Cheese Game", studio.project).iterdir()]
    studio.computer.away = 3600
    say(studio, "build my game tonight")
    t = building()
    studio.at(2026, 11, 25, 7, 1)
    t.join(10)
    assert "so I stopped" in studio.b.last() and "minutes" in studio.b.last()
    studio.at(2026, 11, 26, 2)
    say(studio, "build my game tonight")
    t = building()
    assert say(studio, "stop the build") == "Okay, no more builds at night."
    t.join(10)
    assert studio.b.now is None and len(studio.b.results()) == 2
    say(studio, "build my game tonight")
    t = building()
    studio.b.stop()     # I'm closed. After the restart it begins again
    t.join(10)
    assert studio.b.jobs() and len(studio.b.results()) == 2


def test_a_night_without_a_build(studio):
    say(studio, "build my game tonight")
    studio.computer.away = 5
    studio.at(2026, 11, 25, 3)
    studio.b.tick()
    studio.quiet[0] = True
    studio.at(2026, 11, 25, 7, 5)
    studio.b.tick()
    assert studio.b.last() == f"I didn't build Cheese Game. {nightbuild.NOBODY}" and studio.b.jobs() == []
    say(studio, "build my game every night")
    for day in (26, 27, 28):
        studio.at(2026, 11, day, 12)
        studio.b.tick()
    assert len(studio.b.results()) == 1 and studio.b.jobs()        # not the same words every morning


def test_what_a_build_needs(studio, monkeypatch):
    assert "needs Unity" in say(studio, "build Other tonight")
    settings = studio.project / "ProjectSettings/EditorBuildSettings.asset"
    settings.write_text("%YAML 1.1\nEditorBuildSettings:\n  m_Scenes: []\n")
    assert "no scenes to build" in say(studio, "build my game tonight")
    settings.write_bytes(b"\x00\x01binary")
    assert nightbuild.scenes(studio.project) is None and "I'll build" in say(studio, "build my game tonight")
    monkeypatch.setattr(nightbuild.shutil, "disk_usage", lambda f: SimpleNamespace(free=1 << 30))
    with pytest.raises(CheddarError, match="The disk is too full: I need 3.0 GB, and 1.0 GB are free"):
        studio.b.build("Cheese Game", studio.project)
    studio.computer.projects = []
    assert "Unity Hub" in say(studio, "build my game tonight")


def test_the_right_editor(tmp_path, monkeypatch):
    """Where Unity Hub puts them, on every system."""
    monkeypatch.setattr(pc.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    file = tmp_path / ("Unity/Hub/Editor/6000.0.23f1/Editor/" + ("Unity.exe" if pc.WINDOWS else "Unity"))
    if pc.MAC:
        pytest.skip("Applications can't be pretended")
    file.parent.mkdir(parents=True)
    file.write_text("")
    computer = pc.Computer()
    assert computer.unity_editor("6000.0.23f1") == file and computer.unity_editor("1.2") is None and computer.unity_editor("..") is None and computer.unity_editor("") is None
    monkeypatch.setattr(pc, "WINDOWS", True)
    other = tmp_path / "D/2022.3.1f1/Editor/Unity.exe"
    other.parent.mkdir(parents=True)
    other.write_text("")
    (tmp_path / "UnityHub").mkdir()
    (tmp_path / "UnityHub/secondaryInstallPath.json").write_text(__import__("json").dumps(str(tmp_path / "D")))
    assert computer.unity_editor("2022.3.1f1") == other


# -- a game night ---------------------------------------------------------------------------------------------------------------------------------------------

DAY = 86400


class Diary:
    """A calendar that is connected, with what a test puts on it."""

    def __init__(self, home):
        from cheddar.agenda import Agenda
        self.agenda = Agenda(home.store, clock=home.clock)
        self.agenda._file.write_text("https://calendar.test/x.ics", "utf-8")
        home.assistant.agenda = self.agenda

    def on(self, day, hour, title="Dentist", hours=1):
        start = (datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=day)).replace(hour=hour).timestamp()
        self.agenda.online = [*self.agenda.online, {"title": title, "place": "", "start": start, "end": start + hours * 3600, "all_day": hours >= 24}]


@pytest.fixture
def two_homes(tmp_path, monkeypatch):
    monkeypatch.setattr(link_module, "POLL_SECONDS", 0.01)
    homes = []
    for n, name in enumerate(("Tsiv", "Fame")):
        h = Neighbour(tmp_path / str(n))
        h.name, h.off = name, 0.0
        h.clock = lambda h=h: time.time() + h.off
        a = h.assistant
        a._need_owner = lambda *_: None
        h.parts += playing.add(a, h.kit)
        h.night = a.tools.gamenight
        h.night.clock, h.night.needs, h.night.let_them = h.clock, lambda game: None, 0.0
        h.desk.programs = lambda fresh=False: [pc.Program("Valheim", "address", "steam://rungameid/892970")]
        h.diary = Diary(h)
        h.say = lambda words, a=a: a.handle(words).text
        homes.append(h)
    link(*homes, together=True)
    yield homes
    for h in homes:
        h.close()


def day_name(n):
    return f"{datetime.now() + timedelta(days=n):%A}"


def test_a_game_night(two_homes):
    tsiv, fame = two_homes
    tsiv.diary.on(1, 20, "Secret date")
    fame.diary.on(2, 19, "Doctor")
    seen = []
    real = fame.friends.link.parts["evenings"]
    fame.friends.link.parts["evenings"] = lambda who, what: seen.append((what, real(who, what))) or seen[-1][1]
    question = tsiv.say("plan a game night with Fame to play Valheim")
    assert question in (f"On {day_name(3)} at 9:00 PM? Then I ask Fame.", "Today at 9:00 PM? Then I ask Fame.")
    if question.startswith("Today"):
        question = tsiv.say("no")
    assert question == f"On {day_name(3)} at 9:00 PM? Then I ask Fame."
    assert tsiv.say("no") == f"On {day_name(4)} at 9:00 PM? Then I ask Fame."
    assert tsiv.say("yes") == "I asked Fame. I'll tell you the answer."
    what, (status, answer) = seen[0]
    assert what == {"do": "evenings", "step": "free"} and status == "answered" and set(answer) == {"free"} and "Doctor" not in str(answer)
    assert all(b - a == 4.5 * 3600 for a, b in answer["free"])
    assert "wants to play Valheim" in fame.alerts[0] and tsiv.say("when is the game night") == f"Fame hasn't answered yet: Valheim on {day_name(4)} at 9:00 PM."
    fame.is_playing = True
    fame.night.tick()
    assert fame.said == []        # not in a game. It asks later
    fame.is_playing = False
    fame.night.tick()
    assert fame.said == [f"Tsiv wants to play Valheim on {day_name(4)} at 9:00 PM. Say yes or no."]
    assert fame.say("yes") == f"Okay, on {day_name(4)} at 9:00 PM. I'll tell Tsiv."
    fame.night.tick()
    soon(lambda: tsiv.said)
    assert tsiv.said == [f"Fame says yes. Valheim with Fame is on {day_name(4)} at 9:00 PM."]
    for home, title in ((tsiv, "Valheim with Fame"), (fame, "Valheim with Tsiv")):
        entry, = [e for e in home.diary.agenda.between(time.time(), time.time() + 9 * DAY) if e["title"].startswith("Valheim")]
        assert entry["title"] == title and datetime.fromtimestamp(entry["start"]).hour == 21
    assert "planned already" in tsiv.say("plan a game night with Fame")
    assert tsiv.say("cancel the game night") == "Okay, cancelled. I'll tell Fame."
    tsiv.night.tick()
    soon(lambda: "cancelled" in str(fame.said))
    for home in two_homes:
        assert not [e for e in home.diary.agenda.between(time.time(), time.time() + 9 * DAY) if "Valheim" in e["title"]]
        assert home.say("when is the game night") == "There is no game night planned."


def test_a_named_day_and_a_no(two_homes):
    tsiv, fame = two_homes
    assert tsiv.say("plan a game night with Fame on Friday at 9").startswith("I asked Fame")
    row, = fame.night.rows()
    then = datetime.fromtimestamp(row["when"])
    assert (then.weekday(), then.hour, then.minute, row["game"]) == (4, 21, 0, "")
    fame.night.tick()
    assert "wants to play " in fame.said[0] and fame.say("no") == "Okay, I'll tell Tsiv."
    fame.night.tick()
    soon(lambda: tsiv.said)
    assert tsiv.said[0].startswith("Fame can't") and tsiv.night.rows() == []
    fame.night.tick()
    assert fame.night.shelf.rows() == []


def test_when_are_we_both_free(two_homes):
    tsiv, fame = two_homes
    for n in range(14):
        if n not in (3, 5):
            tsiv.diary.on(n, 21)
    assert tsiv.say("when are we both free?") == f"You're both free on {day_name(3)} and {day_name(5)}."
    fame.diary.on(3, 0, "Birthday", 24)       # leaves the evening free
    fame.diary.on(5, 0, "Journey", 72)
    assert tsiv.say("when are Fame and I both free") == f"You're both free on {day_name(3)}."
    fame.diary.on(3, 19)
    assert "no evening in common" in tsiv.say("find an evening for Fame and me to play Valheim")


def test_without_a_calendar_nobody_counts_as_free(two_homes):
    tsiv, fame = two_homes
    fame.diary.agenda._file.unlink()
    said = tsiv.say("plan a game night with Fame")
    assert said.startswith("Fame's Cheddar has no calendar, so I only know when you are free.") and said.endswith("Then I ask Fame.")
    assert tsiv.say("never mind") == "Okay."
    assert fame.night.rows() == []
    tsiv.diary.agenda._file.unlink()
    assert "Neither of us has a calendar" in tsiv.say("plan a game night with Fame")
    fame.diary = Diary(fame)
    assert tsiv.say("plan a game night with Fame").startswith("You haven't connected a calendar")


def test_a_game_night_needs_the_switch_on_both_sides(two_homes):
    tsiv, fame = two_homes
    fame.friends.link.set_sharing("Tsiv", together=False)
    assert "Fame has to switch on Do things together" in tsiv.say("when are we both free")
    tsiv.friends.link.set_sharing("Fame", together=False)
    assert "switch on Do things together for Fame first" in tsiv.say("plan a game night with Fame on friday")
    link_of = fame.friends.link.parts["evenings"]
    me = friend(fame)
    assert link_of(me, {"step": "free"}) == ("not_shared", {})
    fame.friends.link.set_sharing("Tsiv", together=True)
    fame.store.ghost = True
    assert link_of(friend(fame), {"step": "free"}) == ("not_shared", {})
    fame.store.ghost = False
    del fame.friends.link.parts["evenings"]
    tsiv.friends.link.set_sharing("Fame", together=True)
    assert tsiv.say("when are we both free") == "Fame needs a newer Cheddar."
    assert "not linked with a Cheddar of Bob" in tsiv.say("plan a game night with Bob")


def test_what_a_friend_sends_is_checked(two_homes):
    tsiv, fame = two_homes
    heard, me, now = fame.night._heard, friend(fame), time.time()
    key = "0" * 32
    for bad in ({"step": "ask", "key": "x", "at": now + 99}, {"step": "ask", "key": key, "at": "soon"}, {"step": "ask", "key": key, "at": now - 5}, {"step": "ask", "key": key, "at": now + 99 * DAY},
                {"step": "ask", "key": key, "at": True}, {"step": "ask", "key": key}, {}):
        assert heard(me, bad)[0] == "failed", bad
    assert heard(me, {"step": "ask", "key": key, "at": now + DAY, "game": "Val\u202eheim\n" + "x" * 90})[0] == "answered"
    row, = fame.night.rows()
    assert row["game"].startswith("Valheim x") and len(row["game"]) <= 40
    assert heard(me, {"step": "answer", "key": key, "yes": True}) == ("answered", {}) and fame.night.rows()[0]["state"] == "asked"     # they can't say yes for me
    assert heard({**me, "id": "f" * 32}, {"step": "cancel", "key": key}) and fame.night.rows()
    for n in range(1, 9):
        heard(me, {"step": "ask", "key": f"{n:032x}", "at": now + DAY})
    assert len(fame.night.rows()) == 1 and int(fame.night.rows()[0]["key"], 16) == gamenight.A_DAY - 1
    assert gamenight.spans([[now, now + 7200], ["a", 2], [5, 6], [now + 9, now], [now, now + 9 * DAY], 3, [True, now]], now) == [(now, now + 7200)] and gamenight.spans("x", now) is None


def test_time_zones_and_a_friend_who_is_away(two_homes):
    now = time.time()
    mine, theirs = [(now, now + 16200)], [(now + 3600, now + 3600 + 16200)]
    assert gamenight.common(mine, theirs) == [(now + 3600, now + 16200)] and gamenight.common(mine, [(now + 10000, now + 20000)]) == []
    tsiv, fame = two_homes
    tsiv.say("plan a game night with Fame tomorrow at 9")
    fame.night.tick()
    fame.say("yes")
    real, fame.friends.link.near = fame.friends.link.near, lambda *a: (_ for _ in ()).throw(CheddarError("away"))
    fame.night.tick()
    assert fame.night.shelf.rows()[0]["send"]
    fame.friends.link.near = real
    fame.night.tick()
    assert not fame.night.shelf.rows()[0]["send"] and tsiv.night.rows()[0]["state"] == "yes"


def test_when_it_is_time(two_homes, monkeypatch):
    tsiv, fame = two_homes
    tsiv.say("plan a game night with Fame to play valheim tomorrow at 9")
    fame.night.tick()
    fame.say("yes")
    fame.night.tick()
    soon(lambda: tsiv.night.rows()[0]["state"] == "yes")
    at = tsiv.night.rows()[0]["when"]
    rang = []
    for home in two_homes:
        home.said.clear()
        home.alerts.clear()
        monkeypatch.setattr(home.assistant.calls, "start", lambda who, home=home: rang.append((home.name, who["name"])))
    tsiv.night.needs = lambda game: ("Valheim", 4 << 30)
    tsiv.off = at - 7000 - time.time()
    tsiv.night.tick()
    tsiv.night.tick()
    assert tsiv.said == ["Valheim still needs an update of 4 GB, and you play it with Fame at 9:00 PM. Shall I open Steam's downloads?"]
    tsiv.say("yes")
    assert tsiv.desk.opened == ["steam://open/downloads"]
    tsiv.said.clear()
    tsiv.off = at + 5 - time.time()
    tsiv.night.tick()
    tsiv.night.tick()
    assert tsiv.said == ["It's time for Valheim with Fame. Shall I start Valheim and call Fame?"] and "It's time for Valheim with Fame." in tsiv.alerts
    assert tsiv.say("start") == "Starting Valheim and calling Fame." and tsiv.desk.opened[-1] == "steam://rungameid/892970"
    soon(lambda: rang)
    assert rang == [("Tsiv", "Fame")]
    monkeypatch.setattr(fame.assistant.calls, "stop", lambda: None)
    fame.off = at + 5 - time.time()
    answered = []
    fame.assistant.calls.call = SimpleNamespace(friend={"id": friend(fame)["id"]}, state="ringing")
    monkeypatch.setattr(fame.assistant.calls, "answer", lambda: answered.append(True))
    monkeypatch.setattr(fame.assistant.calls, "handle", lambda t, voice: None)
    assert fame.say("start the game night") == "Starting Valheim and calling Tsiv."
    soon(lambda: answered)
    fame.assistant.calls.call = None
    assert rang == [("Tsiv", "Fame")]
    tsiv.off = at + gamenight.OVER + 60 - time.time()
    tsiv.night.tick()
    assert tsiv.night.shelf.rows() == []


def test_does_steam_want_to_update_it(tmp_path):
    def manifest(name, state, wanted=0, have=0):
        return f'"AppState"\n{{\n\t"appid"\t\t"1"\n\t"name"\t\t"{name}"\n\t"StateFlags"\t\t"{state}"\n\t"BytesToDownload"\t\t"{wanted}"\n\t"BytesDownloaded"\t\t"{have}"\n}}'
    rows = [manifest("Valheim", 1026, 5 << 30, 1 << 30), manifest("Portal 2", 4, 100, 100), manifest("Hades", 6)]
    assert gamenight.steam_needs("valheim", rows) == ("Valheim", 4 << 30)
    assert gamenight.steam_needs("portal 2", rows) is None and gamenight.steam_needs("Hades", rows) == ("Hades", 0)
    assert gamenight.steam_needs("chess", rows) is None and gamenight.steam_needs("", rows) is None
    second = tmp_path / "second library"
    for folder, name, words_ in ((tmp_path, "1", rows[1]), (second, "2", rows[0])):
        (folder / "steamapps").mkdir(parents=True)
        (folder / f"steamapps/appmanifest_{name}.acf").write_text(words_)
    escaped = str(second).replace("\\", "\\\\")
    (tmp_path / "steamapps/libraryfolders.vdf").write_text(f'"libraryfolders"\n{{\n"1"\n{{\n"path"\t\t"{escaped}"\n}}\n}}')
    assert gamenight.steam_needs("Valheim", pc.steam_manifests(tmp_path)) == ("Valheim", 4 << 30)
    assert {p.name for p in pc.steam_games(tmp_path)} == {"Valheim", "Portal 2"}
    assert (gamenight.said_size(4 << 30), gamenight.said_size(int(2.5 * (1 << 30))), gamenight.said_size(5000)) == ("4 GB", "2.5 GB", "1 MB")


@pytest.mark.parametrize("words, rest, day, hour", [("fame on friday at 9", "fame", 4, 21), ("fame on friday", "fame", 4, 21), ("fame to play valheim friday at 8 pm", "fame to play valheim", 4, 20),
                                                    ("fame tomorrow at 10 am", "fame", None, 10), ("fame on saturday at 20:30", "fame", 5, 20), ("fame tonight", "fame", None, 21)])
def test_nine_is_in_the_evening(words, rest, day, hour):
    found, at = playing._timed(words, "21:00")
    then = datetime.fromtimestamp(at)
    assert (found, then.hour) == (rest, hour) and day in (None, then.weekday()) and at > time.time() - 86400
    assert playing._timed("fame to play valheim", "21:00") == ("fame to play valheim", None)


# -- setups of the desk -----------------------------------------------------------------------------------------------------------------------------------------------

LEFT, MAIN = Screen((-1920, 0, 0, 1080), (-1920, 0, 0, 1040), False, 1.0), Screen((0, 0, 2560, 1440), (0, 0, 2560, 1392), True, 1.0)


class Room:
    """Stands for the module `places`: screens, and windows that programs open and somebody moves."""

    def __init__(self):
        self.all, self.places, self.there, self.number, self.high, self.front = [], {}, [MAIN, LEFT], 0, set(), None

    def open(self, program, title, box=(100, 100, 900, 700), state=NORMAL, kind="Main", owned=False):
        self.number += 1
        self.all.append(Window(self.number, program, title, kind, owned, box, 1.0, 1000 + self.number))
        self.places[self.number] = state, box
        return self.number

    def shut(self, handle):
        self.all = [w for w in self.all if w.handle != handle]

    def windows(self):
        return list(self.all)

    def screens(self):
        return self.there

    def where(self, handle):
        return self.places.get(handle) if any(w.handle == handle for w in self.all) else None

    def put(self, handle, state, box):
        if state == MAXIMISED:
            box = max(self.there, key=lambda s: desks._common(s.box, box)).work
        self.places[handle] = state, box or self.places[handle][1]
        return True

    def path(self, process):
        return ""

    def out_of_reach(self, window):
        return window.program in self.high

    def bring(self, window):
        self.front = window.handle


@pytest.fixture
def desk(kit):
    d = kit.tools.desks
    d.windows, d.wait = Room(), 0.005
    kit.room, kit.opens, kit.d = d.windows, {}, d

    def start(program):
        kit.computer.done.append(program.name)
        kit.opens.get(program.name, lambda: None)()
    kit.computer.start = start

    def back(words):
        said = say(kit, words)
        d.thread.join(20)
        return said
    kit.back = back
    kit.monkey = pytest.MonkeyPatch()
    for name, value in (("SETTLE", 0.0), ("LOOK_AGAIN", 0.05), ("STAYS", 0.4), ("PATIENCE", 0.6), ("UNITY", 0.6)):
        kit.monkey.setattr(desks, name, value)
    yield kit
    d.stop()
    kit.monkey.undo()


def test_a_setup_comes_back(desk):
    room = desk.room
    code = room.open("Code", "game.py - cheddar - Visual Studio Code", (0, 0, 1280, 1392))
    talk = room.open("Discord", "Discord", (-1920, 0, -960, 1040))
    film = room.open("chrome", "My private page - Google Chrome", LEFT.work, MAXIMISED)
    notes = room.open("Notepad", "list - Notepad", (1300, 100, 2000, 700), MINIMISED)
    room.open("explorer", "", kind="Shell_TrayWnd")
    room.open("KeePass", "Passwords - KeePass")
    room.open("Code", "Save as", owned=True)
    assert say(desk, "remember this desk as streaming setup") == "Got it, 4 windows. Say streaming setup to get them back."
    row, = desk.d.rows()
    assert row["name"] == "streaming" and "private" not in str(row) and "KeePass" not in str(row)
    kept = dict(room.places)
    for handle in (code, talk, film, notes):
        room.places[handle] = NORMAL, (5, 5, 400, 400)
    other = room.open("Spotify", "Spotify")
    assert desk.back("streaming setup") == "Here is your streaming setup."
    assert {h: room.places[h] for h in (code, talk, notes)} == {h: kept[h] for h in (code, talk, notes)} and room.places[film] == (MAXIMISED, LEFT.work)
    assert room.places[other][0] == NORMAL and room.front == code and desk.computer.done == [] and desk.said == []
    desk.d.change(row["id"], rest=True)
    desk.back("set up my desk for streaming")
    assert room.places[other][0] == MINIMISED


def test_what_is_closed_is_opened(desk):
    room = desk.room
    room.open("obs64", "OBS 30.1", (0, 0, 800, 600))
    talk = room.open("Discord", "general - Discord", (1000, 0, 2000, 900))
    say(desk, "remember this desk as streaming")
    room.all = []
    small = []

    def discord():
        small.append(room.open("Discord", "Discord Updater", (1100, 500, 1400, 850)))      # first a small one, which goes away again
        threading.Timer(0.15, lambda: (room.shut(small[0]), small.append(room.open("Discord", "general - Discord", (0, 0, 500, 500))))).start()
    desk.opens["Discord"] = discord
    desk.back("streaming setup")
    assert room.places[small[1]] == (NORMAL, (1000, 0, 2000, 900)) and talk != small[1]
    assert desk.computer.done == ["Discord"] and desk.said == ["I can't find Obs on this computer."]


def test_a_program_that_moves_itself_back_is_put_again(desk):
    room = desk.room
    room.open("Discord", "Discord", (1000, 0, 2000, 900))
    say(desk, "remember this desk as chat setup")
    room.all, tries = [], []
    real = room.put

    def put(handle, state, box):
        real(handle, state, box)
        tries.append(box)
        if len(tries) == 1:     # it remembers its own place
            room.places[handle] = NORMAL, (7, 7, 500, 500)
    room.put = put
    desk.opens["Discord"] = lambda: room.open("Discord", "Discord")
    desk.back("chat setup")
    assert len(tries) == 2 and list(room.places.values())[-1] == (NORMAL, (1000, 0, 2000, 900))


def test_two_windows_of_one_program(desk):
    room = desk.room
    room.open("notepad", "shopping - Notepad", (0, 0, 500, 500))
    room.open("notepad", "taxes - Notepad", (600, 0, 1100, 500))
    say(desk, "remember this desk as paper setup")
    room.all = []
    taxes, shopping = room.open("notepad", "taxes - Notepad"), room.open("notepad", "*shopping - Notepad")
    desk.back("paper setup")
    assert room.places[shopping][1] == (0, 0, 500, 500) and room.places[taxes][1] == (600, 0, 1100, 500)
    room.shut(shopping)
    desk.computer.names.append("Notepad")
    desk.back("paper setup")
    assert desk.said == ["Notepad opened fewer windows than before."]


def test_a_unity_project_and_a_browser_page(desk):
    room, project = desk.room, desk.computer.root / "Cheese Game"
    desk.computer.projects = [("Cheese Game", project, "6000.0.23f1")]
    room.open("Unity", "Cheese Game - Main - Windows, Mac, Linux - Unity 6.0 <DX12>", (0, 0, 2000, 1300))
    room.open("chrome", "Inbox - Google Chrome", (0, 0, 700, 700))
    say(desk, "remember this desk as Unity setup")
    row, = desk.d.rows()
    with pytest.raises(CheddarError, match="ordinary web addresses"):
        desk.d.change(row["id"], 1, address="javascript:alert(1)")
    with pytest.raises(CheddarError, match="Only a browser"):
        desk.d.change(row["id"], 0, address="docs.unity3d.com")
    desk.d.change(row["id"], 1, address="docs.unity3d.com/Manual")
    room.all = []
    room.open("Unity", "Other - Main - Windows - Unity 6.0")        # another project isn't it
    mail = room.open("chrome", "Inbox - Google Chrome", (9, 9, 600, 600))
    desk.back("Unity setup")
    assert desk.computer.done == [f"Unity {project}", "https://docs.unity3d.com/Manual"] or desk.computer.done == ["https://docs.unity3d.com/Manual", f"Unity {project}"]
    assert room.places[mail][1] == (9, 9, 600, 600)
    assert "Unity" in desk.said[0] and "didn't open" in desk.said[0]
    page = room.open("chrome", "Unity 3D docs: docs.unity3d.com - Google Chrome", (9, 9, 600, 600))
    desk.back("Unity setup")
    assert room.places[page][1] == (0, 0, 700, 700)
    assert say(desk, "remember this desk as Unity setup") and desk.d.rows()[0]["windows"][1]["address"]     # it stays when the desk is remembered again


def saved(*screens):
    return [{"box": s.box, "work": s.work, "main": s.main, "scale": s.scale} for s in screens]


def test_other_screens():
    before = saved(MAIN, LEFT)
    on_left = {"screen": 1, "state": NORMAL, "box": (-1920, 0, -960, 1040)}
    assert desks.place(on_left, before, before) == (NORMAL, (-1920, 0, -960, 1040))
    right = Screen((2560, 0, 4480, 1080), (2560, 0, 4480, 1040), False, 1.0)
    assert desks.place(on_left, before, saved(MAIN, right)) == (NORMAL, (2560, 0, 3520, 1040))        # it stands on the other side now
    assert desks.place(on_left, before, saved(MAIN)) == (NORMAL, (0, 0, 1280, 1392))      # it's gone: the same part of the main one
    assert desks.place({**on_left, "state": MAXIMISED}, before, saved(MAIN)) == (MAXIMISED, (320, 180, 2240, 1260))
    small = Screen((0, 0, 1920, 1080), (0, 0, 1920, 1040), True, 1.5)
    state, box = desks.place({"screen": 0, "state": NORMAL, "box": (1280, 0, 2560, 1392)}, before, saved(small))
    assert box == (960, 0, 1920, 1040)
    outside = desks.place({"screen": 0, "state": NORMAL, "box": (2400, 1300, 3000, 1900)}, before, saved(small))[1]
    assert outside[2] <= 1920 and outside[3] <= 1040 and outside[0] >= 0
    third = Screen((2560, 0, 4480, 1080), (2560, 0, 4480, 1040), False, 1.0)
    three = saved(MAIN, LEFT, third)
    assert desks.same_screen(three[2], three, saved(MAIN, LEFT)) is None        # the left one is still the left one
    assert desks.same_screen(three[1], three, saved(MAIN, third)) is None


def test_windows_of_programs_with_more_rights(desk):
    room = desk.room
    high = room.open("Taskmgr", "Task Manager", (0, 0, 500, 500))
    say(desk, "remember this desk as admin setup")
    room.places[high] = NORMAL, (50, 50, 550, 550)
    room.high = {"Taskmgr"}
    desk.back("admin setup")
    desk.back("admin setup")
    assert desk.said == ["Windows doesn't let me move Taskmgr, because it runs as administrator."] and room.places[high][1] == (50, 50, 550, 550)


def test_names_of_setups(desk, store):
    assert say(desk, "what setups do I have?").startswith("None yet.") and "I don't know a setup called streaming" in say(desk, "set up my desk for streaming")
    assert "don't see any windows" in say(desk, "remember this desk as Unity setup")
    desk.room.open("Discord", "Discord")
    assert say(desk, "remember this desk") == "What shall I call it?" and say(desk, "My streaming setup").startswith("Got it, 1 window.")
    say(desk, "remember this as my Σχολή setup")
    assert say(desk, "what setups do I have?") == "Σχολή and streaming."
    assert not any(desk.means_something(w) for w in ("get the mail", "prepare dinner"))
    assert desk.d.meant("unity setup") is None and desk.d.meant("open the streaming setup") and desk.d.meant("stream ing layout")
    assert "I know Σχολή and streaming" in say(desk, "set up my desk for work") and say(desk, "set up my desk") == "Which one: Σχολή or streaming?"
    say(desk, "remember this desk as streaming setup")
    assert len(desk.d.rows()) == 2
    assert say(desk, "forget the streaming setup") == "Forget the streaming setup?" and say(desk, "yes") == "Okay, I forgot it."
    assert [r["name"] for r in desk.d.rows()] == ["Σχολή"]
    store.ghost = True
    assert "Ghost mode" in say(desk, "remember this desk as night setup") or "ghost" in say(desk, "remember this desk as night setup").lower()
    store.ghost = False
    store.forget_everything()
    playing.forget(desk)
    assert desk.d.rows() == []


def test_a_setup_in_a_rule(desk, store):
    desk.room.open("Discord", "Discord")
    say(desk, "remember this desk as Unity setup")
    routines = desk.routines
    said = say(desk, "when I say it's cheese time, Unity setup")
    rule, = routines.rows()
    assert rule["steps"] == [{"desk": "Unity"}] and "bring back your Unity setup" in routines.does(rule), said
    begun = []
    desk.d.begin = lambda row: begun.append(row["name"])
    routines.perform(rule["steps"], False, True)
    assert begun == ["Unity"]
    routines.perform(rule["steps"], False, False)
    assert begun == ["Unity"] and "only set up the desk for my owner" in desk.said[-1]
    desk._need_owner = lambda voice, what: (_ for _ in ()).throw(CheddarError(f"not you: {what}"))
    assert say(desk, "it's cheese time").startswith("not you")
    assert "not you" in say(desk, "Unity setup") and "not you" in say(desk, "remember this desk as x setup")


# -- the guide --------------------------------------------------------------------------------------------------------------------------------------------------------------


def test_the_sentences_in_the_guide_are_understood(desk, store):
    """Each one reaches a part of `playing`, or makes a rule. Claude isn't asked."""
    guide = (Path(__file__).parents[1] / "docs/playing.md").read_text(encoding="utf-8")
    lines_ = [line_.split('":')[0] + '"' if '":' in line_ else line_ for line_ in guide.splitlines() if line_.startswith("- ")]
    said = [s for line_ in lines_ for s in re.findall(r'"([^"]+)"', line_)]
    assert len(said) > 30
    desk.room.open("Discord", "Discord")
    for name in ("Unity", "streaming"):
        desk.d.remember(name)
    for words_ in said:
        if words_.startswith("when I say"):
            say(desk, words_)
            assert desk.routines.rows()[-1]["steps"] == [{"desk": "streaming"}]
        else:
            assert meant(words_), words_


# -- the page ---------------------------------------------------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def page(web, tmp_path):  # noqa: F811
    t = web.a.tools
    t.desks.windows, t.desks.wait = Room(), 0.005
    t.desks.computer = t.nightbuild.computer = web.a.hands.computer = Pc(tmp_path)
    web.room = t.desks.windows
    return web


def ask(page_, path, /, **data):
    return page_.post("/api/games" + path, data)


def test_the_page(page, tmp_path):
    def state():
        return ok(page("GET", "/api/games"))
    assert state()["hints"] == {"on": False, "ready": False, "today": 0, "most": hints.A_DAY} and state()["desks"] == [] and state()["games"]["left"] is None
    ok(ask(page, "/hints", on=True))
    assert state()["hints"]["on"]
    assert ok(ask(page, "/count", count=2))["text"].startswith("Okay, two more games.") and state()["games"]["left"] == 2
    ok(ask(page, "/count", count=0))
    assert state()["games"]["left"] is None
    page.store.set_state("end screens", {"brawl": [["knockout", "play again"]]})
    assert state()["games"]["taught"] == [{"game": "brawl", "name": "Brawl", "screens": ["knockout, play again"]}]
    ok(ask(page, "/unlearn", game="brawl"))
    assert state()["games"]["taught"] == []
    page.room.open("chrome", "Secret - Google Chrome")
    page.room.open("Discord", "Discord")
    assert ok(ask(page, "/desk", name="streaming"))["text"].startswith("Got it, 2 windows")
    setup, = state()["desks"]
    assert [w["browser"] for w in setup["windows"]] == [True, False] and "Secret" not in str(setup)
    ok(ask(page, "/desk/change", id=setup["id"], window=0, address="youtube.com"))
    ok(ask(page, "/desk/change", id=setup["id"], rest=True))
    ok(ask(page, "/desk/change", id=setup["id"], window=1, drop=True))
    setup, = state()["desks"]
    assert setup["rest"] and [w["address"] for w in setup["windows"]] == ["https://youtube.com"]
    assert ok(ask(page, "/desk/use", id=setup["id"]))["text"] == "Here is your streaming setup."
    page.a.tools.desks.stop()
    ok(ask(page, "/desk/remove", id=setup["id"]))
    assert state()["desks"] == []


def test_builds_on_the_page(page, tmp_path):
    computer, builds = page.a.tools.nightbuild.computer, page.a.tools.nightbuild
    project = tmp_path / "Cheese Game"
    (project / "ProjectSettings").mkdir(parents=True)
    (project / "ProjectSettings/ProjectVersion.txt").write_text("m_EditorVersion: 6000.0.23f1\n")
    computer.projects, computer.editors = [("Cheese Game", project, "6000.0.23f1")], {"6000.0.23f1": project}
    assert "I'll build Cheese Game every night" in ok(ask(page, "/build", project=0, name="Cheese Game", every=True))["text"]
    assert ask(page, "/build", project=0, name="Another", every=True)[0] == 409 and ask(page, "/build", project=7, name="Cheese Game")[0] == 409
    ok(ask(page, "/build/when", hour=23, gives_way=True))
    log = tmp_path / "x.log"
    log.write_text("words")
    builds._add(name="Cheese Game", path=str(project), ok=False, errors=[["Assets/A.cs", 4, "CS1002", "; expected"]], log=str(log), folder=str(tmp_path / "gone"))
    build = ok(page("GET", "/api/games"))["build"]
    row, = build["rows"]
    assert (build["hour"], build["gives_way"], build["jobs"][0]["every"], build["jobs"][0]["scenes"]) == (23, True, True, None)
    assert row["errors"] == ["A, line 4: A semicolon is missing."] and row["log"] and not row["folder"]
    ok(ask(page, "/build/show", id=row["id"], what="log"))
    assert ask(page, "/build/show", id=row["id"], what="folder")[0] == 404 and ask(page, "/build/show", id=row["id"], what="path")[0] == 404
    ok(ask(page, "/build/stop", path=str(project)))
    assert ok(page("GET", "/api/games"))["build"]["jobs"] == []


@pytest.mark.parametrize("path, data", [("/hints", {"on": 3}), ("/count", {}), ("/count", {"count": 99}), ("/count", {"count": "2"}), ("/unlearn", {}), ("/night", {"at": "soon"}), ("/night", {"at": 1e10}), ("/night", {"at": True}),
                                        ("/evenings", {"friend": "x"}), ("/night/answer", {"id": 1, "yes": True}), ("/night/cancel", {"id": 1}), ("/night/usual", {"at": "03:00"}), ("/night/usual", {"at": "21:45"}),
                                        ("/build", {"project": 0, "name": "x"}), ("/build/when", {"hour": 12}), ("/build/when", {"hour": "1"}), ("/build/when", {"gives_way": 1}), ("/build/when", {"hour": []}),
                                        ("/build/stop", {}), ("/build/show", {"id": [], "what": "folder"}), ("/desk", {"name": ""}), ("/desk/use", {"id": 5}), ("/desk/change", {"id": 5}), ("/desk/change", {"id": "5"})])
def test_wrong_input_on_the_page(page, path, data):
    status, answer = ask(page, path, **data)
    assert 400 <= status < 500 and answer["error"].endswith((".", "?")), answer


def test_a_game_night_on_the_page(two_homes):
    from cheddar import playing_page
    tsiv, fame = two_homes
    app = {h.name: SimpleNamespace(assistant=h.assistant, store=h.store) for h in two_homes}
    who = {"friend": friend(tsiv)["id"]}
    fame.diary.on(1, 21)
    found = playing_page.evenings(app["Tsiv"], who)
    assert found["missing"] == "" and "Tomorrow at 9:00 PM" not in [e["words"] for e in found["evenings"]] and len(found["evenings"]) >= 12
    playing_page.usual_time(app["Tsiv"], {"at": "20:00"})
    first = playing_page.evenings(app["Tsiv"], who)["evenings"][-1]
    assert first["words"].endswith("8:00 PM")
    assert playing_page.plan_night(app["Tsiv"], {**who, "game": "Valheim", "at": first["at"]})["text"].startswith("I asked Fame")
    row, = playing_page.playing(app["Fame"], {})["night"]["rows"]
    assert row["ask"] and row["words"].startswith("Tsiv wants to play Valheim") and "yes or no" not in row["words"]
    assert playing_page.answer_night(app["Fame"], {"id": row["id"], "yes": True})["text"].endswith("I'll tell Tsiv.")
    fame.night.tick()
    row, = playing_page.playing(app["Tsiv"], {})["night"]["rows"]
    assert row["planned"] and playing_page.cancel_night(app["Tsiv"], {"id": row["id"]}) and playing_page.playing(app["Tsiv"], {})["night"]["rows"] == []


# -- on the real Windows ---------------------------------------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def real(tmp_path):
    from window import Real
    open_, wait = [], time.sleep

    def make(name="one"):
        folder = tmp_path / name
        folder.mkdir()
        open_.append(Real(folder))
        wait(0.3)
        return open_[-1]
    yield make
    for one in open_:
        one.close()


def only_ours():
    """The real `places`, which sees no windows but those of these tests."""
    from cheddar import places
    return SimpleNamespace(screens=places.screens, where=places.where, put=places.put, path=places.path, out_of_reach=places.out_of_reach, bring=places.bring,
                           windows=lambda: [w for w in places.windows() if w.title == "Cheddar test window"])


@on_windows
def test_windows_screens():
    from cheddar import places
    screens = places.screens()
    assert screens[0].main and all(s.box[2] - s.box[0] >= 640 and s.scale >= 1 and desks._common(s.box, s.work) for s in screens)


@on_windows
def test_windows_come_back_to_their_place(store, tmp_path, real):
    from cheddar import places
    window, layer = real(), only_ours()
    d = desks.Desks(store, Pc(tmp_path), lambda *_: False, windows=layer)
    handle = layer.windows()[0].handle
    assert places.put(handle, NORMAL, (200, 120, 700, 480)) and places.near(places.where(handle)[1], (200, 120, 700, 480))
    d.remember("test")
    row = d.named("test")
    assert row["windows"][0]["path"].lower().endswith(".exe") and places.near(row["windows"][0]["box"], (200, 120, 700, 480))

    def moved():
        window.move(20, 10)

    def large():
        assert places.put(handle, MAXIMISED, (100, 100, 400, 400)) and places.where(handle)[0] == MAXIMISED

    def small():
        assert places.put(handle, MINIMISED, None) and places.where(handle)[0] == MINIMISED

    def small_after_large():
        large()
        small()
    for change in (moved, large, small, small_after_large):
        change()
        assert not places.near(places.where(handle)[1], (200, 120, 700, 480)) or places.where(handle)[0] != NORMAL
        assert d.bring_back(row, threading.Event()) == ""
        state, box = places.where(handle)
        assert state == NORMAL and places.near(box, (200, 120, 700, 480)), change.__name__
    large()
    d.remember("large")
    moved_back = places.put(handle, NORMAL, (200, 120, 700, 480))
    assert moved_back and d.bring_back(d.named("large"), threading.Event()) == "" and places.where(handle)[0] == MAXIMISED


@on_windows
def test_windows_opens_what_is_closed(store, tmp_path, real, monkeypatch):
    from cheddar import places
    monkeypatch.setattr(desks, "STAYS", 4.0)
    window, layer, computer = real(), only_ours(), Pc(tmp_path)
    d = desks.Desks(store, computer, lambda *_: False, windows=layer)
    places.put(layer.windows()[0].handle, NORMAL, (150, 90, 660, 450))
    program = layer.windows()[0].program
    d.remember("test")
    window.close()
    soon(lambda: not layer.windows())
    computer.names = [program]
    computer.start = lambda program: real("two")
    assert d.bring_back(d.named("test"), threading.Event()) == ""
    state, box = places.where(layer.windows()[0].handle)
    assert state == NORMAL and places.near(box, (150, 90, 660, 450))


@on_windows
def test_windows_picture_of_a_game(real):
    from cheddar import desktop
    window = real()
    ours = only_ours().windows()[0]
    desktop.bring(ours)
    sight = ingame.Sight(lambda *_: False, front=lambda: (GAME, False))
    game = sight.game()
    assert game.handle == ours.handle
    began = time.perf_counter()
    picture = sight.picture(game)
    print(f"a picture of {picture.shape[1]} by {picture.shape[0]} pixels: {(time.perf_counter() - began) * 1000:.0f} ms")
    assert abs(picture.shape[1] - (game.box[2] - game.box[0])) <= 2 and not ingame.black(picture) and picture.mean() > 60
    window.close()
    assert sight.picture(game) is None


@on_windows
def test_windows_ends_a_build_with_all_it_started(tmp_path):
    child = "import time; time.sleep(60)"
    process = nightbuild.run([sys.executable, "-c", f"import subprocess, sys, pathlib; p = subprocess.Popen([sys.executable, '-c', {child!r}]); pathlib.Path({str(tmp_path / 'n')!r}).write_text(str(p.pid)); p.wait()"])
    soon(lambda: (tmp_path / "n").exists() and (tmp_path / "n").read_text(), 20)
    number = int((tmp_path / "n").read_text())
    from cheddar.waiting import _seconds
    assert _seconds(number) is not None
    nightbuild.awake(True)
    nightbuild.awake(False)
    nightbuild.kill(process)
    assert process.poll() is not None
    soon(lambda: _seconds(number) is None)
