"""The list of everything Cheddar can do: it is complete, its examples work, and it tells what is ready here."""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_actions import FakeComputer
from test_api import ok
from test_control import web  # noqa: F401

from cheddar import abilities, commands, features, messages, pc, tools
from cheddar.abilities import FEATURES, HOW, NEEDS, TOPICS
from cheddar.actions import Hands
from cheddar.commands import Assistant, Voice, normalise
from cheddar.routines import Routines
from cheddar.weather import Weather

ROOT = Path(__file__).parent.parent
PLACES = {"here": ["main pc", "pc", "computer"], "laptop": ["laptop"], "tv": ["tv"]}
SHOWN_ONCE = {"that's it", "export the video"}       # only while Cheddar is watching, and after that


@pytest.fixture
def able(store):
    a = Assistant(store)
    a.hands = Hands(store, FakeComputer(), sleep=lambda s: None)
    a.routines = Routines(a, Weather(store))
    a.shown = []
    a.tools.features = a.shown.append
    return a


@pytest.mark.parametrize("said", [s for f in FEATURES for s in f.say if s])
def test_every_example_is_understood(able, monkeypatch, said):
    monkeypatch.setattr(able.hands, "places", lambda: PLACES)
    monkeypatch.setattr(able.routines, "_where", lambda words: words)       # there is a camera that knows the desk
    known = able.means_something(said) or able.routines.understand(normalise(said)) or messages.understand(said) or said in SHOWN_ONCE or said == "good night"
    assert known, f"nothing understands {said!r}"


def test_every_feature_can_be_found_again():
    names = [f.name for f in FEATURES]
    assert len(names) == len(set(names)) and set(features.ALSO) == set(TOPICS)
    for f in FEATURES:
        assert f.does.endswith((".", "?")) and set(f.needs) <= set(NEEDS) == set(HOW), f.name
        assert not f.switch or f.switch[1] or f.switch[2], f"{f.name}: how is it switched on?"


def test_the_switches_are_the_real_ones():
    """A switch that was renamed would show as off for ever."""
    code = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "cheddar").glob("*.py") if p.name not in ("abilities.py", "features.py"))
    for f in FEATURES:
        if f.switch:
            state, start, _ = f.switch
            assert f'"{state}"' in code, f.name
            starts = set(re.findall(rf'get_state\("{re.escape(state)}", (True|False)\)', code))
            assert starts <= {str(start)}, f.name


def test_every_part_is_in_the_list():
    """A new part of Cheddar without a line here: which of its sentences does somebody read about?"""
    examples = [normalise(s) for f in FEATURES for s in f.say if s]
    for module in tools.load():
        assert any(p.fullmatch(e) for p, _ in module.EARLY for e in examples), module.__name__


def test_the_page_in_docs_is_up_to_date():
    assert (ROOT / "docs" / "features.md").read_text(encoding="utf-8") == abilities.page(), "run: python -m cheddar.abilities > docs/features.md"


ASKED = ["which features are currently available", "Which features are available?", "what features are currently available", "what features do you have", "list all features", "list all your features",
         "show me all your features", "show me every feature", "tell me all the features", "what are your features", "what are all your features", "which features do you have right now", "give me a list of all features",
         "give me a list of your features", "all features", "what can you do", "what else can you do", "what can I say", "help", "commands", "list your commands", "which features are available right now", "what features are there",
         "what are you capable of", "show me the features"]


@pytest.mark.parametrize("said", ASKED)
def test_asking_for_all_of_them(able, said):
    reply = able.handle(said)
    assert reply.spoken.startswith(f"I can do {len(FEATURES)} things, and ") and "on the screen" in reply.spoken, reply.text
    assert len(reply.spoken) < 90 and able.shown == ["tools#features"]
    for f in FEATURES:
        assert f.name in reply.text


@pytest.mark.parametrize("said", ["which features are off", "which features are not ready", "what features need something", "which features still need setup", "which of your features are switched off", "what do you still need"])
def test_what_is_missing(able, said):
    reply = able.handle(said)
    assert "off or need something" in reply.spoken and "LG TV: Needs your LG TV. Connect it on the Control page." in reply.text and able.shown == ["tools#features"]
    assert "\nShopping list" not in reply.text


def test_without_the_page_it_prints_everything(store):
    a = Assistant(store)
    a.tools.features = None
    said = a.handle("which features are currently available").text
    assert said == commands.HELP and all(f.name in said for f in FEATURES)


def states(a):
    return {f.name: (state, how) for _, rows in features.look(a) for f, state, how, _ in rows}


def test_ready_off_and_needs(able, store, monkeypatch):
    monkeypatch.setattr(pc, "WINDOWS", False)
    now = states(able)
    assert now["Shopping list"] == ("ready", "")
    assert now["Where is it"] == ("needs", "Needs a camera. Add a camera on the Settings page.")
    assert now["Find a file"] == ("off", "Say: switch on file search.")
    assert now["Clip that"] == ("needs", "This only works on Windows.")
    assert now["Weather"][0] == "needs"
    store.set_state("city", {"name": "Athens"})
    store.set_state("file search", True)
    able.house = SimpleNamespace(watchers=[1], rooms=[])
    able.brain = SimpleNamespace(available=True)
    able.friends = SimpleNamespace(on=True, link=SimpleNamespace(friends=lambda: [{"name": "Fame", "own": False}]))
    able.agenda = None
    now = states(able)
    assert {now[n][0] for n in ("Where is it", "Find a file", "Weather", "Calls", "Is this a scam")} == {"ready"}
    able.friends.on = False
    assert states(able)["Calls"][0] == "needs"


@pytest.mark.parametrize("said, expected", [
    ("is there a feature for parcels", "Yes, Parcels."), ("do you have a feature for medicine", "Yes, Medicine."), ("which features do you have for packing", "Yes, Packing."),
    ("what features do you have for games", "Games: Gaming mode, Clip that"), ("what can you do in the kitchen", "At home: "), ("what can you do with my friend", "You and a friend: "),
    ("is there a feature for flying to the moon", "I have no feature for that."), ("do you have a feature to translate a call", "Yes, Translate a call.")])
def test_a_feature_for_something(able, said, expected):
    assert able.handle(said).text.startswith(expected)


def test_a_question_for_claude_stays_one(able):
    asked = []
    able.brain = SimpleNamespace(available=True, ask=lambda words, *a, **k: asked.append(words) or "Drink some water.", forget=lambda: None)
    for said in ("what can you do for a headache", "what can you do about climate change"):
        assert "feature" not in able.handle(said).text
    assert len(asked) == 2


def test_in_greek_only_the_answer_is_translated(able, store):
    store.set_state("language", "el")
    able.brain = SimpleNamespace(available=True, translate=lambda *a: pytest.fail("the whole list went to Claude"))
    reply = able.handle("Τι μπορείς να κάνεις;")
    assert reply.spoken.startswith(f"Μπορώ να κάνω {len(FEATURES)} πράγματα, και ") and "Eat this first" in reply.text


def test_a_file(able, tmp_path, monkeypatch):
    monkeypatch.setattr(pc.Computer, "_folder", staticmethod(lambda name: tmp_path / name))
    mine = tmp_path / "Downloads" / "Cheddar features.txt"
    assert able.handle("save the features as a file").text == "It's in Downloads, called Cheddar features.txt."
    words = mine.read_text(encoding="utf-8")
    assert all(f.name in words and f.does in words for f in FEATURES) and "NOT READY HERE YET" in words
    assert able.handle("give me a file with every feature").text.endswith("Cheddar features.txt.")        # its own one is replaced
    mine.write_text("something of the user's", encoding="utf-8")
    assert able.handle("make a file with all features").text.endswith("Cheddar features 2.txt.")
    assert mine.read_text(encoding="utf-8") == "something of the user's"


def test_a_stranger_hears_no_names(able, store):
    store.enroll("tsiv", "bypass", [1.0, 0.0])
    assert able.handle("which features are currently available", Voice(object())).spoken.startswith("I can do")


def test_the_page_and_the_file_there(web):  # noqa: F811
    got = ok(web("GET", "/api/features"))
    assert got["all"] == len(FEATURES) and sum(len(t["rows"]) for t in got["topics"]) == got["all"] and 0 < got["ready"] < got["all"]
    status, body = web("GET", "/features.txt")
    assert status == 200


def test_other_sentences_stay_what_they_were(able):
    for said in ("what can I cook", "which brain are you using", "what is on the shopping list", "what are my notes", "what can I eat", "what are my rules", "what needs to be done", "show me the desk"):
        assert able.route_of(said) not in ("_features", "_not_ready", "_about", "_file") or said == "x", said


def test_every_jump_lands_somewhere():
    """A button of the list leads to a section that is really on that page."""
    from cheddar.abilities import AT
    names, folder = {f.name for f in FEATURES}, ROOT / "cheddar/web"
    for name, address in AT.items():
        page, _, part = address.partition("#")
        html = (folder / f"{page}.html").read_text(encoding="utf-8")
        ids = {part, f"{part}-view", f"tab-{part}"}
        assert name in names and (not part or ids & set(re.findall(r'id="([^"]+)"', html))), f"{name}: {address}"
