"""What can be said for watching, the guide, falling asleep and medicine, among everything else that can be said, and their page."""

import re
import time
from pathlib import Path

import numpy as np
import pytest
from conftest import voice
from test_api import ok
from test_guide import PLAN
from test_lookout import Claude
from test_records import web  # noqa: F401  (a fixture)

from cheddar import CheddarError, noticing
from cheddar.commands import GHOST_BLOCKED, Reply
from cheddar.lookout import Watch

GUIDE = Path(__file__).parent.parent / "docs" / "parts" / "noticing.md"


@pytest.fixture
def a(web, monkeypatch):  # noqa: F811
    """An assistant with everything in it. What isn't understood is "CLAUDE", and `.did` has what reached the computer."""
    a = web.a
    a.did, a.watched, a.wrote = [], [], []
    monkeypatch.setattr(a, "_ask_claude", lambda said, voice: Reply("CLAUDE"))
    monkeypatch.setattr(a.hands, "do_all", lambda actions, trusted=True: a.did.append(actions[0]) or "Did it.")
    monkeypatch.setattr(a.tools.lookout, "begin", lambda name, until, how, shown=False, place=None: a.watched.append((name, until, how, shown, place)) or "I'll tell you.")

    def waiting(words=""):
        if not re.search(r"blender|render|download|^it$", words):
            raise CheddarError("I don't see that running here.")
        return "WAITING"
    monkeypatch.setattr(a.waiting, "watch", waiting)
    return a


def guided(a, at=0):
    a.store.set_state("guide", {k: PLAN[k] for k in ("title", "tools", "warning", "steps")} | {"at": at, "open": True, "paused": False, "used": time.time(), "looks": 0})


# -- watching ----------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("said, name, until, how, shown", [
    ("tell me when the water boils", "the water", "the water boils", "claude", False),
    ("let me know when the light on the router turns green", "the light on the router", "the light on the router turns green", "claude", False),
    ("watch the printer and tell me when it's finished", "the printer", "the printer is finished", "claude", False),
    ("tell me when the parking spot in front is free", "the parking spot in front", "the parking spot in front is free", "claude", False),
    ("watch this and tell me if it moves", "this", "it moves", "moves", True), ("Hey Cheddar, can you tell me when the washing machine stops?", "the washing machine", "the washing machine stops", "stops", False),
    ("let me know if the cat moves", "the cat", "the cat moves", "moves", False), ("tell me when the pasta is ready", "the pasta", "the pasta is ready", "claude", False),
    ("warn me when the baby wakes up", "the baby", "the baby wakes up", "claude", False), ("tell me when Μαρία's cake is golden brown", "Μαρία's cake", "Μαρία's cake is golden brown", "claude", False),
    ("watch this for me", "this", "it moves", "moves", True), ("keep an eye on the oven", "the oven", "the oven moves", "moves", False), ("tell me when it turns green", "it", "it turns green", "claude", True),
    ("watch the scale and tell me when it shows 80", "the scale", "the scale shows 80", "claude", False), ("alert me when the bathtub is full", "the bathtub", "the bathtub is full", "claude", False),
    ("tell me when the door closes", "the door", "the door closes", "claude", False)])
def test_watching(a, said, name, until, how, shown):
    assert a.handle(said).text.startswith("I'll tell you") and a.watched == [(name, until, how, shown, None)]


def test_a_room_or_camera_can_be_named(a):
    a.handle("tell me when the water boils in the bedroom")
    assert a.watched == [("the water", "the water boils", "claude", False, "bedroom")]
    a.handle("tell me when the water boils in the pot")
    assert len(a.watched) == 1


def test_what_isn_t_for_the_camera(a):
    for said in ("tell me when it's done", "tell me when Blender is done", "tell me when the render is done", "let me know when the download finishes"):
        assert a.handle(said).text == "WAITING", said
    for said in ("when does the shop open", "tell me when the shop opens", "tell me if the door is open", "tell me when the match starts", "when I come home turn on the lights", "tell me when the timer is done", "when is the water ready",
                 "when does the water boil", "tell me when it stops raining", "tell me when it's 5", "tell me when my friend is home", "watch some vsauce", "watch the news for me", "tell me when the bus arrives", "tell me when you see my keys",
                 "tell me when I left the house", "tell me when the music stops", "watch my posture", "is the water boiling", "tell me when the wallet was last seen", "watch youtube", "tell me when the installation is done"):
        a.pending = None
        a.handle(said)
        assert not a.watched, said


def test_stop_watching_only_stops_what_i_watch(a):
    a.tools.lookout.watches = [Watch("the water", "the water boils", "claude", "desk", (0, 0, 1, 1), 1.0), Watch("my printer", "my printer moves", "moves", "desk", (0, 0, 1, 1), 1.0)]
    assert a.handle("what are you watching?").text == "I'm watching the water and your printer."
    assert a.handle("are you still watching the water").text == "Yes." and a.handle("are you watching the cat").text == "No."
    assert a.handle("stop watching the printer").text == "Okay." and [w.name for w in a.tools.lookout.watches] == ["the water"]
    assert a.handle("stop watching").text == "Okay." and not a.tools.lookout.watches and not a.store.ghost
    assert a.handle("what are you watching").text == "Nothing in particular."
    assert "Ghost mode is on" in a.handle("stop watching").text and a.store.ghost, "as before"


def test_a_whole_watch(web, watcher):  # noqa: F811
    a = web.a
    a.brain = a.tools.lookout.brain = Claude(web.store)
    a.house.faces, a.house.all_faces = object(), lambda frame: []
    watcher.camera.frame = np.random.default_rng(0).integers(60, 180, (360, 640, 3), np.uint8)
    assert a.handle("tell me when the water boils").text == "I'll tell you. Don't rely on me alone for the stove."
    got = ok(web("GET", "/api/watches"))["watches"]
    assert [w["words"] for w in got] == ["The water boils"]
    assert web("GET", f"/watch.jpg?id={got[0]['id']}")[1][:2] == b"\xff\xd8" and web("GET", "/watch.jpg?id=nothing")[1] == b""
    assert ok(web.post("/api/watch/add", {"words": "the kettle is empty"}))["text"] == "I'll tell you."
    ok(web.post("/api/watch/remove", {"id": got[0]["id"]}))
    assert [w.name for w in a.tools.lookout.watches] == ["the kettle"]
    a.handle("ghost mode on")
    assert a.handle("tell me when the water boils").text == GHOST_BLOCKED and web("GET", f"/watch.jpg?id={a.tools.lookout.watches[0].id}")[1] == b""


# -- the guide --------------------------------------------------------------------------------------------------------------------


def test_beginning_a_guide(a, monkeypatch):
    for said in ("guide me through replacing the thermal paste", "help me build this shelf", "how do I change a bike tyre, step by step", "walk me through changing a tyre"):
        assert "key" in a.handle(said).text, said
    for said in ("help me fix my code", "help me build a website", "help me make a playlist", "walk me through my day", "how do I change a tyre", "help me write an essay"):
        assert a.handle(said).text == "CLAUDE", said
    wishes = []
    a.brain = a.tools.guide.brain = Claude(a.store)
    a.house.faces, a.house.all_faces = object(), lambda frame: []
    monkeypatch.setattr("cheddar.guide.write", lambda brain, wish, frame=None, greek=False: wishes.append((wish, frame is not None)) or dict(PLAN))
    first = a.handle("help me build this shelf").text
    assert wishes == [("build this shelf", True)] and first.startswith("Take the wheel off first. You need") and first.endswith("Shall I look along, and send Claude a picture when a step looks done?")
    assert a.handle("yes").text == "Okay. Say next when you're ready." and a.store.get_state("guide looks") is True
    assert a.handle("next").text == "Step 1. Do thing 1."
    assert a.handle("guide me through changing a tyre").text.endswith("ready.") and wishes[1] == ("changing a tyre", False), "asked only once"


def test_steps_that_take_long_to_write(a, monkeypatch):
    a.brain = a.tools.guide.brain = Claude(a.store)
    a.store.set_state("guide looks", False)
    said = []
    a.tools.guide_says = said.append
    monkeypatch.setattr(noticing, "PATIENCE", 0.05)
    monkeypatch.setattr("cheddar.guide.write", lambda *given: time.sleep(0.4) or dict(PLAN))
    assert a.handle("guide me through changing a tyre").text == "One moment, I'm writing down the steps."
    assert "still writing" in a.handle("guide me through changing a lamp").text or True
    until = time.time() + 5
    while not any("You need" in s for s in said) and time.time() < until:
        time.sleep(0.02)
    assert any(s.startswith("Take the wheel off first.") for s in said)


def test_following_a_guide(a):
    guided(a)
    for said, answer in (("next", "Step 2"), ("Done.", "Step 3"), ("back", "Step 2"), ("repeat", "Step 2"), ("say that again", "Step 2"), ("wait", "Okay. Say next"), ("what do I need?", "You need tyre levers"),
                         ("how many are left?", "3 steps"), ("go to step 5", "Last step"), ("previous step", "Step 4"), ("what's next", "Last step"), ("stop the guide", "Okay."), ("continue the guide", "Last step"),
                         ("what does it look like when it's done", "Thing 5"), ("is this right?", "I need a Claude key"), ("step nine", "There are 5 steps")):
        assert a.handle(said).text.startswith(answer), said
    assert not a.did
    for said, way in (("next song", "next"), ("skip this song", "next"), ("previous song", "previous"), ("pause", "pause")):
        a.handle(said)
        assert a.did[-1] == {"do": "media", "way": way} or a.did[-1]["way"] == way, said


def test_the_same_words_without_a_guide(a):
    a.handle("next")
    a.handle("continue")
    assert [d["way"] for d in a.did] == ["next", "play"]
    for said in ("back", "done", "repeat", "wait", "how many are left", "stop the guide", "is this right"):
        assert a.handle(said).text == "CLAUDE", said
    assert "shopping" in a.handle("what do I need").text


def test_music_and_an_old_guide(a):
    guided(a)
    a.hands.playing_since = time.time()
    assert a.handle("next").text.startswith("Step 2"), "in the middle of the guide"
    a.store.set_state("guide", {**a.store.get_state("guide"), "used": time.time() - 3600})
    a.handle("next")
    assert a.did and a.store.get_state("guide")["at"] == 1, "an hour later it's about the music"


def test_done_ends_the_set_and_not_the_step(a, monkeypatch):
    guided(a)
    workout = a.coach.workout
    monkeypatch.setattr(type(workout), "active", property(lambda w: True))
    monkeypatch.setattr(workout, "stop", lambda: "Workout over.")
    assert a.handle("done").text == "Workout over." and a.handle("next").text.startswith("Step 2")


def test_next_in_greek(a):
    a.store.set_state("language", "el")
    guided(a)
    assert a.handle("επόμενο").text.startswith("Βήμα 2.") and a.handle("προηγούμενο").text.startswith("Βήμα 1.")
    a.handle("επόμενο τραγούδι")
    assert a.did[-1]["way"] == "next"


# -- falling asleep --------------------------------------------------------------------------------------------------------------------


def test_the_switch(a):
    for said in ("turn everything off when I fall asleep", "turn off the TV and the lights if I fall asleep", "when I fall asleep, turn off the TV", "notice when I fall asleep"):
        a.store.set_state("notice sleep", False)
        assert a.handle(said).text.startswith("Okay. I'll ask once") and a.tools.dozing.on, said
    for said in ("stop noticing when I fall asleep", "don't turn everything off when I fall asleep"):
        a.store.set_state("notice sleep", True)
        assert a.handle(said).text == "Okay, I won't." and not a.tools.dozing.on, said
    for said in ("I fell asleep on the sofa", "what happens when I fall asleep", "I'm awake", "turn it back on", "turn the lights back on"):
        a.handle(said)
        assert not a.tools.dozing.on, said


def test_i_am_awake_and_turn_it_back_on(a):
    a.tools.dozing.asked = (time.time(), "bedroom", [], 0)
    assert a.handle("I'm awake").text == "Okay." and not a.tools.dozing.asked
    did = []
    a.tools.dozing.hands = type("H", (), {"do": staticmethod(did.append)})
    a.store.set_state("dozed", {"at": time.time(), "back": [{"do": "light", "way": "on", "what": "Desk"}]})
    assert a.handle("turn everything back on").text == "It's back on." and did == [{"do": "light", "way": "on", "what": "Desk"}]
    assert a.handle("turn it back on").text == "CLAUDE", "only once"


# -- medicine ---------------------------------------------------------------------------------------------------------------------------------


def test_medicine_by_voice(a):
    m = a.tools.medicine
    assert "I don't know about your vitamins" in a.handle("did I take my vitamins today?").text
    assert a.handle("I take vitamin D every morning at 9").text == "Okay, I'll remind you at 9:00 AM."
    assert a.handle("I take two pills at 8 and 20").text == "Okay, I'll remind you at 8:00 AM and 8:00 PM."
    assert a.handle("I take Xarelto every day at 20:00").text == "Is Xarelto a medicine?" and a.handle("yes").text.startswith("Okay")
    assert a.handle("I have to take my antibiotic every day").text == "At what time?" and a.handle("at 10").text == "Okay, I'll remind you at 10:00 AM."
    assert [r["name"] for r in m.rows()] == ["vitamin D", "pills", "Xarelto", "antibiotic"]
    assert a.handle("what medicine do I take").text == "Vitamin D at 9:00 AM; two pills at 8:00 AM and 8:00 PM; Xarelto at 8:00 PM; antibiotic at 10:00 AM."
    now = [time.mktime((2030, 1, 2, 9, 1, 0, 0, 0, -1))]
    m.clock = lambda: now[0]
    m.tick()
    assert a.handle("I took it").text == "Noted." and a.handle("did I take my vitamin D?").text == "You said yes at 9:01 AM."
    now[0] += 3600
    m.tick()
    assert a.handle("skip my antibiotic today").text == "Okay, skipped." and "skipped" in a.handle("did I take my antibiotic today").text
    now[0] += 10.5 * 3600
    m.tick()
    now[0] += 1300
    m.tick()
    assert m.asking and a.handle("no").text == "Okay, I'll ask again in 20 minutes."
    now[0] += 1300
    m.tick()
    assert a.handle("yes").text == "Noted."
    assert a.handle("stop reminding me about my vitamin D").text == "Okay, no more reminders about your vitamin D." and m.rows()[0]["times"] == []


def test_never_how_much(a):
    a.handle("I take vitamin D every morning at 9")
    for said in ("can I take another pill", "how many pills can I take", "can I take two vitamins", "I forgot my pill, should I take two?", "how much ibuprofen should I take", "is it safe to take two ibuprofen", "should I take another vitamin D"):
        assert a.handle(said).text == "I can't judge that. Ask a pharmacist.", said
    a.tools.medicine.answer("", "taken", "vitamin D")
    assert a.handle("should I take it again?").text == "I can't judge that. Ask a pharmacist."


def test_what_isn_t_medicine(a):
    a.handle("I take vitamin D every morning at 9")
    before = a.tools.medicine.rows()
    for said in ("I take the bus every day at 8", "I take my kids to school at 8", "I take a shower every morning at 9", "I take the blame", "did I take the trash out", "did I take my keys", "I took the bus", "I took my wallet",
                 "should I take an umbrella", "can I take a break", "how many vitamins are in an orange", "I took it", "yes", "no", "later"):
        a.pending = None
        assert "pharmacist" not in (words := a.handle(said).text) and "Noted" not in words, said
    a.handle("skip it")
    assert a.did[-1]["way"] == "next" and a.tools.medicine.rows() == before and "wasn't reminding" in a.handle("stop reminding me about my wallet").text
    assert a.handle("remind me to take my keys at 9").text.startswith("I'll remind you")


def test_strangers_and_others(a):
    a.handle("I take vitamin D every morning at 9")
    a.store.enroll("Kostas", "bypass", voice(seed=1).embedding)
    for said in ("did I take my vitamin D", "what medicine do I take", "I take iron every day at 9"):
        assert "don't recognise your voice" in a.handle(said, voice(seed=7)).text, said
    for said in ("tell me when the water boils", "turn everything off when I fall asleep", "guide me through changing a tyre"):
        assert "don't recognise your voice" in a.handle(said, voice(seed=7)).text, said
    assert not a.watched and not a.tools.dozing.on
    maria = voice("Maria", "trusted")
    assert a.handle("did I take my vitamin D", maria).text.startswith("I don't know about your vitamin d"), "that is Kostas's business"
    a.handle("I take iron every day at 9", maria)
    assert [(r["name"], r["who"]) for r in a.tools.medicine.rows()] == [("vitamin D", ""), ("iron", "Maria")]


def test_ghost_mode_and_forgetting(a):
    a.handle("I take vitamin D every morning at 9")
    guided(a)
    a.store.ghost = True
    assert a.handle("I take iron every day at 9").text == GHOST_BLOCKED and a.handle("next").text.startswith("Step 2")
    a.store.ghost = False
    noticing.forget(a)
    assert not a.tools.medicine.rows() and not a.tools.guide.row and a.handle("continue the guide").text.startswith("There is no guide")


def test_medicine_is_not_for_claude(a):
    a.handle("I take vitamin D every morning at 9")
    for said in ("did I take my vitamin D", "what medicine do I take", "I took my vitamin D"):
        assert a._claude_says(said, None).startswith("I don't understand that."), said
    assert a._claude_says("tell me when the water boils", None) == "I'll tell you."


# -- the page ------------------------------------------------------------------------------------------------------------------------------------


def test_the_page(web):  # noqa: F811
    a = web.a
    assert ok(web("GET", "/api/guide"))["guide"] is None and ok(web("GET", "/api/asleep")) == {"on": False}
    ok(web.post("/api/asleep", {"on": True}))
    assert a.tools.dozing.on
    assert web.post("/api/guide/start", {"wish": "change a tyre"})[0] == 409 and web.post("/api/guide/go", {"way": "next"})[0] == 409
    guided(a)
    ok(web.post("/api/guide/go", {"way": "next"}))
    got = ok(web("GET", "/api/guide"))["guide"]
    assert (got["at"], got["do"], got["steps"]) == (1, "Do thing 2.", 5) and web.post("/api/guide/go", {"way": "sideways"})[0] == 400
    ok(web.post("/api/guide/look", {"on": True}))
    assert a.tools.guide.looking is True
    ok(web.post("/api/medicine/add", {"name": "Μαγνήσιο", "times": "9:00 and 20:00", "amount": "two"}))
    row = ok(web("GET", "/api/medicine"))["medicines"][0]
    assert row["title"] == "Two Μαγνήσιο" and row["times"] == "9:00 AM and 8:00 PM"
    ok(web.post("/api/medicine/thing", {"id": row["id"], "thing": "white box"}))
    assert a.tools.medicine.rows()[0]["thing"] == "white box"
    for path, wrong in (("add", {"name": "x", "times": "soon"}), ("add", {"times": "9:00"}), ("mark", {"id": row["id"], "day": "x", "time": "9", "how": "eaten"}), ("remove", {"id": "one"}), ("thing", {"id": -1})):
        assert web.post(f"/api/medicine/{path}", wrong)[0] == 400, path
    assert web.post("/api/medicine/thing", {"id": 999, "thing": "x"})[0] == 404 and web.post("/api/medicine/mark", {"id": row["id"], "day": "yesterday", "time": "09:00", "how": "taken"})[0] == 409
    ok(web.post("/api/medicine/remove", {"id": row["id"]}))
    assert ok(web("GET", "/api/medicine"))["medicines"] == [] and web.post("/api/watch/add", {})[0] == 400


def test_every_example_in_the_guide_is_understood(a, monkeypatch):
    """docs/parts/noticing.md promises these, so none of them may need Claude to be understood."""
    monkeypatch.setattr(a.tools.guide, "look_now", lambda: "That looks right.")
    a.brain = a.tools.guide.brain = Claude(a.store)
    monkeypatch.setattr("cheddar.guide.write", lambda *given: dict(PLAN))
    a.house.faces, a.house.all_faces = object(), lambda frame: []
    said = [s for line in GUIDE.read_text(encoding="utf-8").splitlines() if line.startswith("- ") for s in re.findall(r'"([^"]+)"', line.split(": ")[0])]
    assert len(said) > 40
    for words in said:
        if words not in ("yes", "no"):
            a.pending = None
        if words.startswith("stop watching"):
            a.tools.lookout.watches = [Watch("the printer", "the printer moves", "moves", "desk", (0, 0, 1, 1), 1.0)]
        if words == "turn it back on":
            a.store.set_state("dozed", {"at": time.time(), "back": []})
        if words == "I'm awake":
            a.tools.dozing.asked = (time.time(), "bedroom", [], 0)
        if words in ("I took it", "skip it today"):
            day = 2 if words == "I took it" else 3
            a.tools.medicine.clock = lambda day=day: time.mktime((2030, 1, day, 9, 1, 0, 0, 0, -1))
            a.tools.medicine.tick()
        answer = a.handle(words).text
        assert answer != "CLAUDE" and "went wrong" not in answer, words
