"""The small AI on this computer, and sums. A pretend llama-server, started and stopped as the real one."""

import hashlib
import io
import os
import sys
import tarfile
import time
import zipfile

import anthropic
import httpx2 as httpx
import pytest
from conftest import voice
from test_api import ok
from test_brain import brain, message, words  # noqa: F401
from test_records import web  # noqa: F401

from cheddar import CheddarError, internet, offline, ownbrain, tools
from cheddar.commands import Assistant
from cheddar.ownbrain import OwnBrain, relevant

PRETEND = """#!{python}
import json, os, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
args = sys.argv
time.sleep(0.3)
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, code, data):
        self.send_response(code); self.end_headers(); self.wfile.write(json.dumps(data).encode())
    def do_GET(self): self.out(200, {{}})
    def do_POST(self):
        asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers["Authorization"] != "Bearer " + os.environ["LLAMA_API_KEY"]: return self.out(401, {{}})
        said = asked["messages"][-1]["content"]
        with open(os.path.join(os.path.dirname(args[2]), "asked.txt"), "a", encoding="utf-8") as f: f.write(json.dumps([args, asked]) + "\\n")
        if "break" in said: os._exit(3)
        reply = "Привет" if "russian" in said else "ACTION." if "purple" in said else "Turn on the light." if "translate" in asked["messages"][0]["content"] else "Seven **minutes**."
        self.out(200, {{"choices": [{{"message": {{"content": reply}}}}]}})
HTTPServer((args[args.index("--host") + 1], int(args[args.index("--port") + 1])), H).serve_forever()
"""
real = pytest.mark.skipif(sys.platform == "win32", reason="the pretend program is a script")


@pytest.fixture
def own(store, tmp_path):
    o = OwnBrain(store, tmp_path / "own", note=lambda line: o.notes.append(line))
    o.notes = []
    o.program.parent.mkdir(parents=True)
    o.program.write_text(PRETEND.format(python=sys.executable), "utf-8")
    o.program.chmod(0o755)
    o.model.write_bytes(b"model")
    yield o
    o.stop()


def sent(o):
    import json
    return [json.loads(line) for line in (o.folder / "asked.txt").read_text("utf-8").splitlines()]


@real
def test_starts_answers_and_rests(own):
    clock = [0.0]
    own.clock = lambda: clock[0]
    assert own.process is None
    assert own.answer("how long do I boil an egg", "The pot is on the stove.", [("hi", "Hello.")]) == "Seven minutes."
    args, asked = sent(own)[0]
    assert args[args.index("--host") + 1] == "127.0.0.1" and "--offline" in args and "--device" not in args and own.key not in args
    assert [m["role"] for m in asked["messages"]] == ["system", "user", "assistant", "user"] and "The pot is on the stove." in asked["messages"][-1]["content"]
    first = own.process
    assert own.translate("άναψε το φως", "English") == "Turn on the light." and own.process is first
    clock[0] = 500
    own.step()
    assert own.process is first
    clock[0] = 700
    own.step()
    assert own.process is None and first.poll() is not None
    own.playing = lambda: True
    own.answer("again")
    args = sent(own)[-1][0]
    assert args[args.index("--device") + 1] == "none"       # the card belongs to the game
    clock[0] += 30
    own.step()
    assert own.process is None


@real
def test_when_it_breaks(own):
    with pytest.raises(CheddarError, match="didn't manage"):
        own.answer("break")
    assert own.answer("and now") == "Seven minutes." and own.answer("russian") == "I don't know." and own.answer("make it purple") == ownbrain.CANNOT
    own.stop()
    own.stopping.clear()
    own.program.write_text("#!/bin/sh\nexit 1\n")
    start = time.monotonic()
    with pytest.raises(CheddarError, match="doesn't start"):
        own.answer("x")
    assert time.monotonic() - start < 5 and own.process is None


def unreachable(request):
    raise httpx.ConnectError("no internet")


def claude(store, handler):
    from cheddar.brain import Brain
    return Brain(store, client=anthropic.Anthropic(api_key="test", max_retries=0, base_url="http://claude.test", http_client=anthropic.DefaultHttpxClient(transport=httpx.MockTransport(handler))))


@real
def test_takes_over_when_claude_is_gone(store, own):
    calls = []
    b = claude(store, lambda r: calls.append(1) or unreachable(r))
    b.spare = own
    assert b.ask("how long do I boil an egg", lambda: "", lambda: None) == "Seven minutes."
    assert b.translate("άναψε το φως", "English") == "Turn on the light."
    assert len(calls) == 1 and own.notes == ["I can't reach Claude right now. Everything offline still works. My own brain answers for now."]
    b.ask("and an ostrich egg", lambda: "", lambda: None)
    assert sent(own)[-1][1]["messages"][1]["content"] == "how long do I boil an egg"
    b.down = 0
    b.ask("later", lambda: "", lambda: None)
    assert len(calls) == 2
    store.set_state("own brain", "off")
    b.down = 0
    with pytest.raises(CheddarError, match="can't reach Claude"):
        b.ask("x", lambda: "", lambda: None)


@real
def test_only_itself_if_wanted(store, own, brain):  # noqa: F811
    b = brain(message(words("Paris.")))
    b.spare = own
    assert b.ask("capital of France", lambda: "", lambda: None) == "Paris."
    store.set_state("own brain", "always")
    assert b.ask("capital of France", lambda: "", lambda: None) == "Seven minutes." and len(b.server.requests) == 1


def test_half_a_job_isnt_done_twice(store, own):
    replies = [{"id": "m", "type": "message", "role": "assistant", "model": "m", "content": [{"type": "tool_use", "id": "a", "name": "control", "input": {"do": "light", "way": "off"}}],
                "stop_reason": "tool_use", "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}]
    b = claude(store, lambda r: httpx.Response(200, json=replies.pop()) if replies else unreachable(r))
    b.spare, done = own, []
    with pytest.raises(CheddarError, match="can't reach Claude"):
        b.ask("it's too bright", lambda: "", lambda: None, {"places": {}, "do": lambda action: done.append(action) or "Done."})
    assert len(done) == 1 and own.process is None


def archive(kind):
    out = io.BytesIO()
    if kind == "zip":
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("llama-server.exe", "x")
            z.writestr("ggml.dll", "y")
    else:
        with tarfile.open(fileobj=out, mode="w:gz") as t:
            for name in ("llama-b1/llama-server", "llama-b1/libggml.so"):
                info = tarfile.TarInfo(name)
                info.size, info.mode = 1, 0o755
                t.addfile(info, io.BytesIO(b"x"))
    return out.getvalue()


class Answer(io.BytesIO):
    status = 200


@pytest.mark.parametrize("system", ["win32", "linux"])
def test_the_download(store, tmp_path, monkeypatch, system):
    monkeypatch.setattr(sys, "platform", system)
    monkeypatch.setenv("PROCESSOR_ARCHITECTURE", "AMD64")
    packed, model, asked = archive("zip" if system == "win32" else "tar"), os.urandom(3_000_000), []
    monkeypatch.setitem(ownbrain.PROGRAMS, system, ("http://x/program", hashlib.sha256(packed).hexdigest(), len(packed)))
    monkeypatch.setattr(ownbrain, "MODEL", ("http://x/model", hashlib.sha256(model).hexdigest(), len(model)))

    def opened(request, timeout, *_):
        asked.append((request.full_url, request.headers.get("Range")))
        if "program" in request.full_url:
            return Answer(packed)
        start = int((request.headers.get("Range") or "bytes=0-")[6:-1])
        answer = Answer(model[start:start + 2_000_000])         # the connection ends early once
        answer.status = 206 if start else 200
        return answer
    monkeypatch.setattr(internet, "opened", opened)
    o = OwnBrain(store, tmp_path / "own")
    o.folder.mkdir()
    notes = []
    o.note = notes.append
    o.progress = 0
    o._install()
    assert notes == ["My own brain is ready."] and o.installed and o.model.read_bytes() == model and o.progress is None
    assert [r for _, r in asked] == [None, None, "bytes=2000000-"]
    assert sorted(p.name for p in o.folder.iterdir()) == ["gemma-4-e4b.gguf", "program"]
    o.remove()
    assert not o.installed and not o.folder.exists()
    monkeypatch.setattr(ownbrain, "MODEL", ("http://x/model", "0" * 64, len(model)))
    o.folder.mkdir()
    o.progress, o._cancel = 0, False
    o._install()
    assert "damaged" in o.trouble and not o.model.exists() and not list(o.folder.glob("model*"))


def test_relevant_lines():
    memory = "\n".join([f"thing {i} is in drawer {i}" for i in range(400)] + ["The passport is in the safe."])
    short = relevant(memory, "Where is my passport?")
    assert "passport" in short and len(short) <= 5001 and short.startswith("thing 0") and relevant("a", "b") == "a"


@pytest.fixture
def kit(store, own):
    a = Assistant(store)
    k = tools.Kit(lambda *_, **__: None, lambda *_: None, lambda: None, print, own.notes.append, lambda: False, lambda: False)
    offline.add(a, k)
    a.tools.own = own
    a.started = []
    own.install = lambda: a.started.append(1)
    return a


def test_by_voice(kit, store, own):
    say = lambda s, v=None: kit.handle(s, v).text
    assert say("are you offline?") == "My own brain, on this computer."
    for sentence in ("use only your own brain", "stop using Claude", "work offline"):
        store.set_state("own brain", "spare")
        assert say(sentence) == "Okay, I'll answer everything by myself." and own.first
    assert say("use Claude again") == "Okay, I'll ask Claude." and not own.first and own.ready
    assert say("delete your own brain").startswith("Shall I delete") and say("yes") == "It's gone." and not own.installed
    assert say("install the offline brain") == "That's a download of 4.2 GB. Shall I?" and not kit.started
    assert say("yes").startswith("Okay") and kit.started == [1]
    store.add_person("tsiv", "owner", [0.1] * 4) if hasattr(store, "add_person") else None
    if store.people():
        assert say("install the offline brain", voice()) != "That's a download of 4.2 GB. Shall I?"


def test_sums(kit):
    for sentence, answer in {"What's 17 percent of 240?": "40.8.", "what is seventeen percent of two hundred and forty": "40.8.", "how much is 20% off 89,90 euros": "71.92 euros.", "12 times 12": "144.",
                             "what's 1,250.50 plus 10": "1,260.5.", "calculate 10 divided by 4": "2.5.", "a hundred minus 1": "99.", "what's 5 divided by 0": "Nothing can be divided by zero.",
                             "what is 1000000 * 3": "3,000,000.", "how much is 15 percent of 80 €": "12 euros."}.items():
        assert kit.handle(sentence).text == answer, sentence
    for sentence in ("what is 24", "add 5 apples", "one plus", "what is the time", "set the volume to 20 percent", "two and a half men"):
        assert kit.route_of(sentence) not in ("_sum", "_percent"), sentence


def test_the_page(web, own):  # noqa: F811
    web.a.tools.own = own
    assert ok(web("GET", "/api/own")) == {"supported": sys.platform != "darwin", "installed": True, "progress": None, "trouble": "", "size": "4.2 GB", "running": False, "when": "spare"}
    ok(web.post("/api/own", {"when": "always"}))
    assert own.first and web.post("/api/own", {"when": "sometimes"})[0] == 400 and web.post("/api/own", {"do": "install"})[0] == 409
    ok(web.post("/api/own", {"do": "remove"}))
    assert not own.installed
