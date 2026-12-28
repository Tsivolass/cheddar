"""The guide: written by the real SDK against a pretend server, then followed by voice and by camera."""

import json
import time

import numpy as np
import pytest
from test_brain import brain, message, words  # noqa: F401  (brain is a fixture)

from cheddar import CheddarError
from cheddar.brain import VISION_MODEL
from cheddar.guide import LOOKS, LOOKS_A_DAY, Guide, look, write

STEPS = [{"do": f"Do thing {n}.", "done": f"thing {n} is done", "warning": "It's sharp." if n == 3 else ""} for n in range(1, 6)]
PLAN = {"title": "Change a tyre", "refuse": "", "tools": ["tyre levers", "a pump"], "warning": "Take the wheel off first.", "steps": STEPS}


def streamed(text, stop="end_turn"):
    """The same answer the way it arrives when it is streamed."""
    whole = message(stop=stop)
    events = [{"type": "message_start", "message": {**whole, "stop_reason": None}},
              {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
              {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}}, {"type": "content_block_stop", "index": 0},
              {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 500}}, {"type": "message_stop"}]
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


@pytest.fixture
def stream(brain):  # noqa: F811
    """A Brain whose server streams what it is given."""
    import httpx2 as httpx

    def make(*replies):
        b = brain(*replies)
        serve = b.server.__call__

        def reply(request):
            body = b.server.replies[0]
            if isinstance(body, str):
                b.server.replies[0] = {}
                serve(request)
                return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})
            return serve(request)
        b._client._client._transport.handler = reply
        return b
    return make


def test_the_steps_are_asked_for_once(stream):
    b = stream(streamed(json.dumps(PLAN)))
    found = write(b, "change a tyre")
    assert found["steps"][2] == STEPS[2] and found["tools"] == ["tyre levers", "a pump"]
    sent = b.server.requests[0]
    assert sent["model"] == VISION_MODEL and sent["output_config"]["format"]["type"] == "json_schema" and len(sent["messages"][0]["content"]) == 1
    assert b.store.spend() > 0


def test_a_picture_goes_along_and_not_in_ghost_mode(stream):
    b = stream(streamed(json.dumps(PLAN)))
    write(b, "fix this", np.full((720, 1280, 3), 90, np.uint8), greek=True)
    assert [c["type"] for c in b.server.requests[0]["messages"][0]["content"]] == ["image", "text"] and "in Greek" in str(b.server.requests[0])
    b.store.ghost = True
    with pytest.raises(CheddarError, match="Ghost mode"):
        write(b, "fix this", np.full((720, 1280, 3), 90, np.uint8))


def test_half_a_plan_is_none(stream):
    with pytest.raises(CheddarError, match="couldn't make steps"):
        write(stream(streamed('{"title": "Cha', "max_tokens")), "change a tyre")


def test_a_look(brain):  # noqa: F811
    b = brain(message(words(json.dumps({"state": "wrong", "sure": True, "say": "**Turn** the lever round."}))))
    assert look(b, np.zeros((400, 600, 3), np.uint8), "Change a tyre", STEPS[0]) == {"state": "wrong", "sure": True, "say": "Turn the lever round."}
    assert "Do thing 1." in str(b.server.requests[0])


# -- following it --------------------------------------------------------------------------------------------------------------------


class Pretend:
    available = True

    def __init__(self, store):
        self.store, self.answers, self.seen = store, [], []

    def _see(self, frame, request, schema):
        self.seen.append(frame)
        state, sure, *say = self.answers.pop(0)
        return {"state": state, "sure": sure, "say": say[0] if say else ""}


@pytest.fixture
def guide(seeing, store, monkeypatch):
    monkeypatch.setattr("cheddar.guide.write", lambda brain, wish, frame=None, greek=False: dict(PLAN))
    house, now, said, asked = seeing.house, [1.8e9], [], []
    house.faces, house.all_faces = object(), lambda frame: []
    g = Guide(store, house, Pretend(store), said.append, lambda q, yes, no: asked.append((q, yes, no)), clock=lambda: now[0], aside=lambda work: work())
    g.now, g.said, g.asked_them, g.watcher = now, said, asked, seeing.watcher
    r = np.random.default_rng(0)

    def go(seconds, moving, people=((0.3, 0.1, 0.7, 1.0),)):
        for _ in range(int(seconds / 0.5)):
            now[0] += 0.5
            frame = np.full((180, 320, 3), 120, np.uint8)
            if moving:
                x, y = r.integers(110, 175), r.integers(50, 125)
                frame[y:y + 30, x:x + 30] = 240
            g.watcher.camera.frame, g.watcher.people = frame, list(people)
            g.tick()
    g.go_on = go
    return g


def test_by_voice(guide):
    assert guide.begin("change a tyre") == "Take the wheel off first. You need tyre levers and a pump. Say next when you're ready."
    assert guide.active and guide.left() == "5 steps."
    assert guide.go() == "Step 1. Do thing 1." and guide.go() == "Step 2. Do thing 2."
    assert guide.go() == "Step 3. It's sharp. Do thing 3." and guide.repeat() == guide.words() and guide.left() == "2 steps after this one."
    assert guide.go(-1) == "Step 2. Do thing 2." and guide.finished_looks_like() == "Thing 2 is done."
    assert guide.go(to=4) == "Last step. Do thing 5." and guide.left() == "This is the last one."
    assert guide.go() == "That was the last step. You're done." and not guide.active
    assert guide.reopen() == "Last step. Do thing 5."
    guide.go(to=0)
    assert guide.go(-1).startswith("You need") and guide.go(-1).startswith("You need") and guide.go() == "Step 1. Do thing 1."


def test_it_survives_a_restart_and_gets_old(guide, store):
    guide.begin("change a tyre")
    guide.go()
    again = Guide(store, None, None, None, None, clock=guide.clock)
    assert again.active and again.go() == "Step 2. Do thing 2."
    guide.now[0] += 2 * 3600
    assert again.active and not again.fresh
    guide.now[0] += 2 * 3600
    assert not again.active
    again.forget()
    with pytest.raises(CheddarError, match="no guide"):
        again.reopen()


def test_refused_and_without_a_key(guide, monkeypatch):
    monkeypatch.setattr("cheddar.guide.write", lambda *a: {**PLAN, "steps": [], "refuse": "Work on gas pipes needs a gas fitter."})
    with pytest.raises(CheddarError, match="gas fitter"):
        guide.begin("move my gas pipe")
    assert not guide.active
    guide.brain = None
    with pytest.raises(CheddarError, match="key"):
        guide.begin("change a tyre")


def begun(guide, look=True):
    guide.begin("change a tyre")
    guide.go()
    guide.store.set_state("guide looks", look)


def test_it_goes_on_by_itself_when_the_hands_rest(guide):
    begun(guide)
    guide.go_on(20, False)
    assert not guide.brain.seen, "nothing was done yet"
    guide.brain.answers = [("finished", True)]
    guide.go_on(10, True)
    assert not guide.brain.seen, "still at it"
    guide.go_on(8, False)
    assert guide.said == ["Step 2. Do thing 2."] and len(guide.brain.seen) == 1


def test_leaving_counts_as_rest(guide):
    begun(guide)
    guide.brain.answers = [("not yet", True)]
    guide.go_on(10, True)
    guide.go_on(8, False, people=())
    assert len(guide.brain.seen) == 1 and not guide.said and guide.row["at"] == 0


def test_mistakes_and_doubts(guide):
    begun(guide)
    guide.brain.answers = [("wrong", True, "The lever is upside down."), ("unclear", False), ("finished", True)]
    guide.go_on(10, True)
    guide.go_on(20, False)
    assert guide.said == ["The lever is upside down."] and guide.row["at"] == 0
    guide.go_on(10, True)
    guide.go_on(20, False)
    (question, yes, no), = guide.asked_them
    assert question == "Finished?" and no == "Okay." and yes() == "Step 2. Do thing 2."


def test_a_dangerous_step_waits_for_a_word(guide):
    begun(guide)
    guide.go(to=2)
    guide.brain.answers = [("finished", True)]
    guide.go_on(10, True)
    guide.go_on(8, False)
    assert not guide.said and guide.asked_them[0][0] == "Finished?" and guide.row["at"] == 2


def test_it_looks_only_so_often_and_only_if_allowed(guide, store):
    begun(guide)
    guide.brain.answers = [("not yet", True)] * 20
    for _ in range(8):
        guide.go_on(10, True)
        guide.go_on(20, False)
    assert len(guide.brain.seen) == LOOKS
    guide.go()
    for change in ({"guide looks": False}, {"guide looked": [time.strftime("%Y-%m-%d", time.localtime(guide.now[0])), LOOKS_A_DAY], "guide looks": True}):
        for key, value in change.items():
            store.set_state(key, value)
        guide.go_on(10, True)
        guide.go_on(20, False)
    guide.go()
    guide.wait()
    store.set_state("guide looked", None)
    store.set_state("guide looked", ["", 0])
    guide.go_on(10, True)
    guide.go_on(20, False)
    assert len(guide.brain.seen) == LOOKS
    store.ghost = True
    guide.repeat()
    guide.go()
    guide.go_on(10, True)
    guide.go_on(20, False)
    assert len(guide.brain.seen) == LOOKS


def test_asking_whether_it_is_right(guide):
    begun(guide, look=False)
    guide.go_on(1, False)
    guide.brain.answers = [("finished", True), ("wrong", False, "The nut is loose."), ("unclear", False)]
    assert [guide.look_now() for _ in range(3)] == ["That looks right.", "I think the nut is loose.", "I can't see it well enough."]


def test_said_next_while_claude_was_looking(guide):
    begun(guide)
    guide.brain.answers = [("finished", True)]
    guide.aside = lambda work: (guide.go(), work())
    guide.go_on(10, True)
    guide.go_on(6, False)
    assert guide.row["at"] == 1 and not guide.said, "one step, not two"
