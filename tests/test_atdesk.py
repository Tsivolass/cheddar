"""What happens on this computer: the week, notes, screen memory, Unity, waiting until something is done, tidying folders."""

import os
import time
from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pytest

from cheddar import CheddarError, desk, jobs, when
from cheddar.commands import Assistant
from cheddar.desk import Desk
from cheddar.jobs import Jobs
from cheddar.screens import Screens
from cheddar.unity import Unity
from cheddar.waiting import Waiting

NOW = datetime(2026, 12, 30, 15, 0)         # a Wednesday


@pytest.mark.parametrize("words, start, end", [
    ("yesterday", datetime(2026, 12, 29), datetime(2026, 12, 30)), ("on tuesday", datetime(2026, 12, 29), datetime(2026, 12, 30)),
    ("on wednesday", datetime(2026, 12, 23), datetime(2026, 12, 24)), ("last week", datetime(2026, 12, 21), datetime(2026, 12, 28)),
    ("this week", datetime(2026, 12, 28), NOW), ("yesterday evening", datetime(2026, 12, 29, 17), datetime(2026, 12, 30)),
    ("two days ago", datetime(2026, 12, 28), datetime(2026, 12, 29)), ("last night", datetime(2026, 12, 29, 20), datetime(2026, 12, 30, 5)),
    ("last month", datetime(2026, 11, 1), datetime(2026, 12, 1)), ("an hour ago", datetime(2026, 12, 30, 13, 30), datetime(2026, 12, 30, 14, 30))])
def test_the_past(words, start, end):
    assert when.past(words, NOW)[:2] == (start, end)


@pytest.mark.parametrize("words, at", [("3 pm", datetime(2026, 12, 30, 15)), ("4 pm", datetime(2026, 12, 29, 16)), ("yesterday at 3 pm", datetime(2026, 12, 29, 15)),
                                       ("half past two", datetime(2026, 12, 30, 14, 30)), ("10 minutes ago", datetime(2026, 12, 30, 14, 50)), ("9 in the morning yesterday", datetime(2026, 12, 29, 9)),
                                       ("my playlist", None), ("off", None)])
def test_a_moment_of_the_past(words, at):
    assert when.past_moment(words, NOW) == at


class Clock:
    def __init__(self, at=None):
        self.now = at or datetime(2026, 12, 30, 12, 0).timestamp()

    def __call__(self):
        return self.now


@pytest.fixture
def at_desk(store):
    clock, screen, said = Clock(), SimpleNamespace(path="", title="", whole=False, idle=0.0), []
    d = Desk(store, None, said.append, front=lambda: (screen.path, screen.whole), title=lambda: screen.title, idle=lambda: screen.idle, clock=clock)

    def spend(minutes, path, title="", idle=0.0):
        screen.path, screen.title, screen.idle = path, title, idle
        for _ in range(int(minutes * 12)):
            clock.now += 5
            d.look()
    return SimpleNamespace(d=d, clock=clock, screen=screen, said=said, spend=spend)


UNITY = r"C:\Unity\Editor\Unity.exe"


def test_the_week_adds_up(store, at_desk):
    d, spend = at_desk.d, at_desk.spend
    spend(5, UNITY, "Cheese Game - Main - Windows - Unity 6000.1")
    assert not store.rows("SELECT * FROM activity")         # off until somebody wants it
    store.set_state("honest week", True)
    spend(60, UNITY, "Cheese Game - Main - Windows - Unity 6000.1")
    spend(30, r"C:\Chrome\chrome.exe", "A video - YouTube - Google Chrome")
    spend(20, UNITY, "Cheese Game - Main - Windows - Unity 6000.1", idle=500)     # nobody is there
    spent = d.spent(at_desk.clock.now - 86400, at_desk.clock.now)
    assert spent["kinds"]["work"] == pytest.approx(3600, abs=30) and spent["kinds"]["video"] == pytest.approx(1800, abs=30)
    assert desk.in_words(spent, "today") == "Today: an hour of work, most of it on Cheese Game; and 30 minutes of videos."
    assert len(store.rows("SELECT * FROM activity")) == 2
    assert len(d.week()) == 7 and d.week()[-1][1]["work"] > 3500


def test_a_note_comes_back_with_its_project(at_desk):
    d, spend = at_desk.d, at_desk.spend
    title = "Cheese Game - Main - Windows - Unity 6000.1"
    spend(1, UNITY, title)
    assert d.note("the menu needs a sound") == "Cheese Game"
    spend(1, UNITY, title)
    assert at_desk.said == []
    spend(40, r"C:\Games\other.exe", "Other")
    spend(1, UNITY, title)
    assert at_desk.said == ["Your note for Cheese Game: The menu needs a sound."]
    spend(5, UNITY, title)
    assert len(at_desk.said) == 1


def assistant(store, **parts):
    a = Assistant(store)
    a._need_owner = lambda voice, what: None
    for name, part in parts.items():
        setattr(a, name, part)
    return a, lambda words: a.handle(words).text


def test_notes_by_voice(store, at_desk):
    a, say = assistant(store, desk=at_desk.d)
    at_desk.spend(1, UNITY, "Cheese Game - Main - Windows - Unity 6000.1")
    assert say("Note: the menu needs a sound.") == "Noted for Cheese Game."
    assert say("make a note for Dungeon: Fix the Jump") == "Noted for Dungeon."
    assert say("what are my notes") == "The menu needs a sound, for Cheese Game. Fix the Jump, for Dungeon."
    assert say("notes for cheese game") == "The menu needs a sound."
    assert say("delete the note about the jump") == "Deleted." and say("notes for dungeon") == "I have no notes for dungeon."
    assert say("delete the last note") == "Deleted." and say("what are my notes") == "You have no notes."


def test_the_week_by_voice_asks_first(store, at_desk):
    a, say = assistant(store, desk=at_desk.d)
    assert say("how was my week") == "I'm not keeping track of your time. Shall I start?"
    assert say("yes").startswith("Okay.") and at_desk.d.on
    at_desk.clock.now = time.time() - 3700
    at_desk.spend(60, UNITY, "Cheese Game - Main - Windows - Unity 6000.1")
    assert "Cheese Game" in say("how was my week")
    if datetime.now().hour >= 1:
        assert say("how long did I work on cheese game today") in ("An hour on Cheese Game today.", "59 minutes on Cheese Game today.")


# -- screen memory ----------------------------------------------------------------------------------------------------------------


@pytest.fixture
def screen(store):
    now = SimpleNamespace(window=1, title="Desk lamps - Skroutz - Google Chrome", program="chrome", lines=[("skroutz.gr/lamps", (0.1, 0.02, 0.4, 0.05)), ("Desk lamp 24 euros", (0.1, 0.3, 0.4, 0.4))], shade=100)
    clock = Clock(datetime(2026, 12, 29, 18, 0).timestamp())
    s = Screens(store, front=lambda: (now.window, now.title, now.program), grab=lambda w: np.full((900, 1600, 3), now.shade, np.uint8), read=lambda p: now.lines, clock=clock)
    now.s, now.clock = s, clock
    return now


def test_what_was_that_site(store, screen):
    assert not screen.s.look()          # off
    store.set_state("screen memory", True)
    assert screen.s.look()
    screen.clock.now += 20
    assert not screen.s.look()          # the same picture is one row, longer
    screen.title, screen.shade, screen.lines = "Banana bread - Google Chrome", 200, [("akispetretzikis.com/en/banana", (0.1, 0.02, 0.4, 0.05)), ("flour, sugar", (0.1, 0.3, 0.4, 0.4))]
    screen.clock.now += 20
    assert screen.s.look()
    assert [r["site"] for r in screen.s.find("that page about lamps")] == ["skroutz.gr/lamps"]
    assert [r["title"] for r in screen.s.find("sugar")] == ["Banana bread"]
    assert not screen.s.find("dinosaurs")
    assert screen.s.forget() and not screen.s.find("lamps")


@pytest.mark.parametrize("title, program", [("Eurobank e-Banking - Chrome", "chrome"), ("New Tab - Google Chrome (Incognito)", "chrome"), ("Vault - Bitwarden", "Bitwarden"), ("Chat with mum - Viber", "Viber")])
def test_what_is_never_read(store, screen, title, program):
    store.set_state("screen memory", True)
    store.set_state("screen skip", ["viber"])
    screen.title, screen.program = title, program
    screen.s.grab = lambda w: pytest.fail("it looked")
    assert not screen.s.look()


def test_ghost_mode_stops_it(store, screen):
    store.set_state("screen memory", True)
    a = Assistant(store)
    a.handle("ghost mode on")
    assert store.ghost and not screen.s.look()


def test_asking_what_was_on_the_screen(store, screen):
    a, say = assistant(store, screens=screen.s)
    opened = []
    a.hands = SimpleNamespace(computer=SimpleNamespace(visit=opened.append), counting=False)
    assert say("what was that site I had open yesterday") == "I'm not keeping track of your screen. Shall I start?"
    say("yes")
    screen.clock.now = time.time() - 60
    screen.s.look()
    answer = say("what was that page about lamps")
    assert answer.startswith("Desk lamps") and "skroutz.gr" in answer.lower() or "Skroutz" in answer
    assert answer.endswith("Open it?") and say("yes") == "Okay." and opened[0].startswith("https://skroutz.gr")
    assert say("what was that page about dinosaurs") == "I didn't see anything like that on your screen."


# -- Unity ---------------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def unity(store, tmp_path):
    project = tmp_path / "Cheese Game"
    (project / "Assets").mkdir(parents=True)
    (project / "Assets/PlayerMove.cs").write_text("\n".join(f"line {n}" for n in range(1, 40)))
    file, said, clock = tmp_path / "Editor.log", [], Clock()
    file.write_text(f"Unity Editor\n-projectPath {project}\n")
    u = Unity(store, said.append, file=lambda: file, clock=clock)
    u.tick()

    def more(*lines):
        with open(file, "a") as f:
            f.write("\n".join(lines) + "\n")
    return SimpleNamespace(u=u, more=more, said=said, clock=clock)


ERROR = "Assets/PlayerMove.cs(12,9): error CS0103: The name 'speeed' does not exist in the current context"


def test_which_error_broke_the_build(store, unity):
    a, say = assistant(store, unity=unity.u)
    assert say("any errors in unity") == "I see no errors in Unity."
    unity.more("Starting script compilation", ERROR, ERROR, "Assets/Enemy.cs(3,1): error CS1002: ; expected")
    assert say("what's wrong with the build") == "PlayerMove, line 12: 'speeed' doesn't exist there. It's a typo, or it was never declared. And 1 more."
    assert "12: line 12" in unity.u.code(unity.u.trouble)
    unity.more("Build Finished, Result: Failure.")
    unity.u.tick()
    assert unity.said[-1].startswith("Your Unity build failed. PlayerMove, line 12")
    unity.more("Starting script compilation", "Build Finished, Result: Success.")
    unity.u.tick()
    assert unity.said[-1] == "Your Unity build is done." and not unity.u.errors


def test_a_crash_while_playing(unity):
    unity.more("NullReferenceException: Object reference not set to an instance of an object", "  at PlayerMove.Update () [0x00000] in C:\\x\\Assets\\PlayerMove.cs:7 ", "")
    assert "Something is used that was never set" in unity.u.words() and "line 7" in unity.u.words()


def test_a_path_outside_the_project_is_never_opened(unity):
    unity.more("Assets/../../secret.cs(1,1): error CS1002: ; expected")
    unity.u.read()
    assert unity.u.path(unity.u.trouble) is None


# -- "it's done" ---------------------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def waiting(store, tmp_path):
    clock, said, load = Clock(1000.0), [], SimpleNamespace(used=0.0, running=True)
    w = Waiting(store, lambda words, asked=True: said.append((words, asked)), SimpleNamespace(folder=lambda name: tmp_path / "Downloads"), front=lambda: (1, "scene.blend - Blender", "blender"),
                effort=lambda name: (load.used, load.running), windows=lambda: [(1, "scene.blend - Blender", "blender"), (2, "Notes", "notepad")], steam=lambda: tmp_path / "Steam", clock=clock)
    (tmp_path / "Downloads").mkdir()
    (tmp_path / "Steam/steamapps").mkdir(parents=True)

    def go(seconds, cores=0.0):
        for _ in range(int(seconds / 3)):
            clock.now += 3
            load.used += 3 * cores
            w.tick()
    return SimpleNamespace(w=w, go=go, said=said, load=load, tmp=tmp_path)


def test_a_render(store, waiting):
    a, say = assistant(store, waiting=waiting.w)
    assert say("tell me when the render is done") == "I'll tell you when Blender is done."
    waiting.go(120, 6.0)
    assert waiting.said == []
    waiting.go(30, 0.02)
    assert waiting.said == [("Blender is done.", True)] and not waiting.w.jobs


def test_a_program_that_ends(waiting):
    waiting.w.watch("blender")
    waiting.go(60, 3.0)
    waiting.load.running = False
    waiting.go(6)
    assert waiting.said == [("Blender is done.", True)]


def test_a_program_that_never_did_anything(waiting):
    waiting.w.watch("")
    waiting.go(300, 0.01)
    assert waiting.said == []


def test_downloads(waiting):
    folder = waiting.tmp / "Downloads"
    (folder / "old.txt").write_text("x")
    (folder / "Unconfirmed 123.crdownload").write_text("x")
    waiting.go(60)
    (folder / "Unconfirmed 123.crdownload").rename(folder / "big_file-1.2.zip")
    waiting.go(3)
    assert waiting.said == [("The download of big file-1.2 is done.", False)]
    (folder / "small.zip.part").write_text("x")
    waiting.go(6)
    (folder / "small.zip.part").rename(folder / "small.zip")
    waiting.go(3)
    assert len(waiting.said) == 1       # too quick to be worth a word


def test_steam(waiting):
    file = waiting.tmp / "Steam/steamapps/appmanifest_1.acf"
    row = '"AppState"\n{{\n"name"  "Cheese Quest"\n"StateFlags"  "{}"\n}}'
    file.write_text(row.format(1026))
    waiting.go(90)
    file.write_text(row.format(4))
    waiting.go(3)
    assert waiting.said == [("Cheese Quest is installed.", False)]


def test_a_rule_is_still_a_rule(store, waiting):
    a, say = assistant(store, waiting=waiting.w)
    say("when Blender is done, turn off the lights")
    assert not waiting.w.jobs


# -- tidying ------------------------------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def messy(tmp_path):
    folder = tmp_path / "Downloads"
    folder.mkdir()
    for name in ("cat.jpg", "dog.png", "song.mp3", "bill.pdf", "setup.exe", "half.crdownload", "desktop.ini"):
        (folder / name).write_text(name)
        os.utime(folder / name, (time.time() - 90 * 86400,) * 2)
    (folder / "just now.txt").write_text("x")
    (folder / "Project").mkdir()
    (folder / "Project/keep.txt").write_text("x")
    return folder


def listing(folder):
    return sorted(str(f.relative_to(folder)).replace("\\", "/") for f in folder.rglob("*") if f.is_file())


def test_a_plan_then_a_yes_then_everything_back(store, messy):
    before = listing(messy)
    a, say = assistant(store, jobs=Jobs(store, SimpleNamespace(folder=lambda name: messy if name == "downloads" else None)))
    question = say("clean up my downloads folder")
    assert question.startswith("I'd move 5 files in Downloads") and question.endswith("Shall I?") and listing(messy) == before
    assert say("no") == "Okay, nothing moved." and listing(messy) == before
    say("clean up my downloads folder")
    assert say("yes").startswith("Done. 5 files moved")
    after = listing(messy)
    assert after != before and {"Project/keep.txt", "just now.txt", "half.crdownload", "desktop.ini"} <= set(after) and len(after) == len(before)
    assert say("put everything back") == "I put 5 files back." and listing(messy) == before
    assert sorted(p.name for p in messy.iterdir() if p.is_dir()) == ["Project"]


def test_what_claude_plans_stays_in_the_folder(messy):
    wanted = [{"file": "cat.jpg", "to": "../../cat.jpg"}, {"file": "dog.png", "to": "/etc/dog.png"}, {"file": "song.mp3", "to": "Music/song.exe"}, {"file": "nothing.txt", "to": "a/nothing.txt"},
              {"file": "bill.pdf", "to": "Bills/2026/electricity.pdf"}, {"file": "setup.exe", "to": "con/setup.exe"}, "junk", {"file": "bill.pdf", "to": "x/bill.pdf"}]
    assert [(f.name, to) for f, to in jobs.checked(messy, wanted)] == [("bill.pdf", "Bills/2026/electricity.pdf")]


def test_two_files_of_one_name(store, messy):
    (messy / "Pictures").mkdir()
    j = Jobs(store, SimpleNamespace(folder=lambda name: messy))
    j.make("downloads")
    target = next(to for f, to in j.plan[1] if f.name == "cat.jpg")
    (messy / target).parent.mkdir(exist_ok=True)
    (messy / target).write_text("another cat")
    j.do()
    assert (messy / target).read_text() == "another cat" and sum("cat.jpg" == f.read_text() for f in messy.rglob("cat*")) == 1


def test_nothing_to_tidy(store, tmp_path):
    with pytest.raises(CheddarError, match="tidy already"):
        Jobs(store, SimpleNamespace(folder=lambda name: tmp_path)).make("downloads")
