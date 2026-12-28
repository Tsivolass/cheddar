"""The real Anthropic SDK against a pretend server, so the requests are the real requests."""

import json

import anthropic
import httpx2 as httpx
import numpy as np
import pytest

from cheddar import CheddarError
from cheddar.brain import CHAT_MODEL, KEY_FILE, VISION_MODEL, Brain, save_key, saved_key, speakable

FRAME = np.full((1080, 1920, 3), 90, np.uint8)


def message(*content, stop="end_turn", **usage):
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "m", "content": list(content), "stop_reason": stop,
            "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 100, **usage}}


def words(text):
    return {"type": "text", "text": text}


class Server:
    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []

    def __call__(self, request):
        self.requests.append(json.loads(request.content or b"{}"))
        self.requests[-1]["_beta"] = request.headers.get("anthropic-beta", "")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        status, body = reply if isinstance(reply, tuple) else (200, reply)
        return httpx.Response(status, json=body)


@pytest.fixture
def brain(store):
    def make(*replies, **kw):
        server = Server(*replies)
        client = anthropic.Anthropic(api_key="test", max_retries=0, base_url="http://claude.test",
                                     http_client=anthropic.DefaultHttpxClient(transport=httpx.MockTransport(server)))
        b = Brain(store, client=client, **kw)
        b.server = server
        return b
    return make


def ask(b, question="what is the capital of France", look=lambda: FRAME):
    return b.ask(question, lambda: "TOLD: 3 hdmi cables in the bed drawer", look)


def test_plain_answer(brain, store):
    b = brain(message(words("**Paris**, of course.")))
    assert ask(b) == "Paris, of course."
    sent = b.server.requests[0]
    assert sent["model"] == CHAT_MODEL and sent["max_tokens"] >= 1024
    assert not {"temperature", "tool_choice", "fallbacks"} & set(sent)
    search = next(t for t in sent["tools"] if t["name"] == "web_search")
    assert "user_location" not in search and "thread" not in sent
    assert search["allowed_callers"] == ["direct"]
    assert {t["name"] for t in sent["tools"]} == {"memory", "look_at_room", "web_search"}
    assert store.spend() == pytest.approx(0.00015)


def test_uses_memory_and_eyes(brain):
    calls = [{"type": "tool_use", "id": "a", "name": "memory", "input": {}}, {"type": "tool_use", "id": "b", "name": "look_at_room", "input": {}}]
    b = brain(message(*calls, stop="tool_use"), message(words("You told me about three cables.")))
    assert ask(b) == "You told me about three cables."
    results = b.server.requests[1]["messages"][-1]["content"]
    assert "hdmi" in json.dumps(results[0]) and results[1]["content"][0]["type"] == "image"


def test_no_pictures_when_told_not_to(brain):
    b = brain(message(words("Okay.")), send_pictures=False)
    ask(b)
    assert "look_at_room" not in json.dumps(b.server.requests[0])
    with pytest.raises(CheddarError, match="set not to send"):
        b.identify(FRAME)
    assert len(b.server.requests) == 1


def test_remembers_the_last_question(brain):
    b = brain(message(words("Paris.")), message(words("Two million.")))
    ask(b)
    ask(b, "how many people live there")
    assert [m["role"] for m in b.server.requests[1]["messages"]] == ["user", "assistant", "user"]


def test_identify_and_locate(brain):
    b = brain(message(words('{"name": "passport", "sure": true, "detail": "It is Greek."}')),
              message(words('{"found": true, "sure": true, "where": "on the desk.", "box": [140, 0, 280, 400]}')),
              message(words('{"found": true, "sure": true, "where": "on the desk", "box": [9, 9, 5, 5]}')))
    assert b.identify(FRAME)["name"] == "passport"
    found = b.locate(FRAME, "keys")
    assert found["where"] == "on the desk" and found["box"] == pytest.approx((0.1, 0, 0.2, 400 / 788), abs=0.01)
    assert b.locate(FRAME, "keys")["box"] is None
    sent = b.server.requests[0]
    assert sent["model"] == VISION_MODEL and sent["fallbacks"] == "default" and "server-side-fallback" in sent["_beta"]


@pytest.mark.parametrize("reply, expected", [
    ((401, {"type": "error", "error": {"type": "authentication_error", "message": "x"}}), "doesn't accept my key any more"),
    ((429, {"type": "error", "error": {"type": "rate_limit_error", "message": "x"}}), "Try again in a minute"),
    ((400, {"type": "error", "error": {"type": "invalid_request_error", "message": "Your credit balance is too low"}}), "out of credit"),
    ((529, {"type": "error", "error": {"type": "overloaded_error", "message": "x"}}), "error 529"),
    (httpx.ConnectError("no network"), "can't reach Claude"),
    (httpx.ReadTimeout("slow"), "took too long"),
    (message(stop="refusal"), "can't help with that"),
    (message(stop="max_tokens"), "didn't manage"),
])
def test_every_failure_is_a_sentence(brain, reply, expected):
    with pytest.raises(CheddarError, match=expected):
        ask(brain(reply))


def bad(reason):
    return 400, {"type": "error", "error": {"type": "invalid_request_error", "message": reason}}


def test_answers_without_search_if_search_is_refused(brain, capsys):
    b = brain(bad("web search is not enabled"), message(words("Paris.")), message(words("Rome.")))
    assert ask(b) == "Paris." and "web search is not enabled" in capsys.readouterr().out
    assert ask(b, "and Italy") == "Rome."
    assert ["web_search" in json.dumps(r["tools"]) for r in b.server.requests] == [True, False, False]


def test_a_refused_request_says_why(brain):
    b = brain(bad("first"), bad("messages: something is wrong"))
    with pytest.raises(CheddarError, match="refused my request: messages: something is wrong"):
        ask(b)
    assert b.can_search


@pytest.mark.parametrize("reply", [message(words('{"name": "pa'), stop="max_tokens"), message(words("{}x"), stop="schema_enforcement_failed"),
                                   message(words("not json"))])
def test_half_an_answer_about_a_picture_is_refused(brain, reply):
    with pytest.raises(CheddarError, match="couldn't make sense"):
        brain(reply).identify(FRAME)


def test_budget_stops_spending(brain, store):
    store.add_spend(5.0)
    b = brain()
    with pytest.raises(CheddarError, match="budget"):
        ask(b)
    assert b.server.requests == []


def test_no_login(store, monkeypatch, tmp_path):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    b = Brain(store)
    assert not b.available
    with pytest.raises(CheddarError, match="Settings page"):
        ask(b)


def test_speakable():
    assert speakable("## Hi\n- **one** [link](http://x.y)\n- two https://a.b/c") == "Hi one link two"


def error(status, words):
    return status, {"type": "error", "error": {"type": "invalid_request_error", "message": words}}


def test_a_key_is_tried_before_it_is_used(brain):
    page = {"data": [], "has_more": False, "first_id": None, "last_id": None}
    b = brain(page, error(401, "invalid x-api-key"), error(400, "anthropic-workspace-id header is required"), error(400, "something else"))
    client = b._client
    b.use_key("sk-ant-good", client)
    assert b.key == "sk-ant-good" and b.store.spend() == 0
    for wanted in ("doesn't accept", "with a workspace as its scope", "something else"):
        with pytest.raises(CheddarError, match=wanted):
            b.use_key("sk-ant-other", client)
    assert b.key == "sk-ant-good"


def test_the_key_wins_and_can_be_removed(store, monkeypatch, tmp_path):
    for name in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-of-the-computer")
    assert Brain(store, key="sk-mine")._connect().api_key == "sk-mine"
    b = Brain(store, key="sk-mine")
    b.use_key("")
    assert b._connect().api_key == "sk-of-the-computer"


def test_where_the_key_is_kept(tmp_path):
    import os
    assert saved_key(tmp_path) == ""
    save_key(tmp_path, "sk-ant-one")
    save_key(tmp_path, "sk-ant-two")
    assert saved_key(tmp_path) == "sk-ant-two" and [f.name for f in tmp_path.iterdir()] == [KEY_FILE]
    assert os.name == "nt" or (tmp_path / KEY_FILE).stat().st_mode & 0o777 == 0o600
    save_key(tmp_path, "")
    assert saved_key(tmp_path) == "" and not list(tmp_path.iterdir())


def test_never_answers_in_another_language(brain):
    b = brain(message(words("Какой компьютер обновить?")), message(words("Το ρολόι σου είναι στο γραφείο, it's 12 °C.")))
    assert ask(b, "Update") == "Say that again?" and not b.turns, "and it isn't what the next question is about"
    assert ask(b).startswith("Το ρολόι")
    assert "English, or Greek" in str(b.server.requests[0]["system"])
