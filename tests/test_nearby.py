"""Only the nearest of two Cheddars answers."""

import math
import threading
import time

import numpy as np
import pytest

from cheddar import link as link_module
from cheddar import nearest

from nearby_homes import Neighbour, friend, link, soon


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(link_module, "POLL_SECONDS", 0.01)


@pytest.fixture(params=["one is the judge", "the other is the judge"])
def room(tmp_path, request):
    """Two in one room, whose clocks are 40 seconds apart."""
    a, b = Neighbour(tmp_path / "a"), Neighbour(tmp_path / "b", later=40)
    a.store.set_state("link_me", "0" * 32 if request.param.startswith("one") else "f" * 32)
    b.store.set_state("link_me", "7" * 32)
    link(a, b, one=True)
    for home in (a, b):
        home.assistant.tools.together.look()
        assert home.assistant.tools.together.there
    yield a, b
    a.close(), b.close()


def answered(home):
    return bool(home.spoken)


def said(a, b, clear_a, clear_b, words_a="Hey Cheddar.", words_b="Hey Cheddar.", ends=0.1, **how):
    now = time.time()
    threads = [a.hears(words_a, now - 1.5, now - 0.5, clear_a, how.get("slow_a", 0), how.get("late_a", 0)),
               b.hears(words_b, now - 1.45, now - 0.5 + ends, clear_b, how.get("slow_b", 0), how.get("late_b", 0))]
    for t in threads:
        t.join(8)
    return answered(a), answered(b)


@pytest.mark.parametrize("how", [{}, {"slow_a": 0.3}, {"slow_b": 0.3}, {"slow_a": 1.2}, {"slow_b": 1.2}, {"late_a": 0.3}, {"late_b": 0.3}, {"slow_a": 0.2, "slow_b": 0.2}], ids=str)
def test_the_clearer_one_answers(room, how):
    a, b = room
    first = said(a, b, 30, 20, **how)
    assert sum(first) == 1
    if "late_a" not in how:     # what isn't heard yet can't win
        assert first == (True, False)


def test_as_clear_as_each_other(room):
    """Many times at once: always exactly one."""
    a, b = room
    for n in range(25):
        a.spoken.clear(), b.spoken.clear()
        a.conversation.listening_until = b.conversation.listening_until = 0
        assert sum(said(a, b, 25, 25 if n % 2 else 25 + n / 100, slow_a=(n % 4) / 100, slow_b=(n % 3) / 100)) == 1
        a.assistant.tools.together.forget(), b.assistant.tools.together.forget()


def test_the_clearer_one_did_not_understand_it(room):
    a, b = room
    assert said(a, b, 30, 20, words_a="A shed of", slow_a=0.8) == (False, True)


def test_two_different_sentences(room):
    a, b = room
    assert said(a, b, 30, 20, ends=0.9) == (True, True)


def test_who_was_asked_goes_on_with_it(room):
    """After "Yes?" the next sentence belongs to the one that said it, also if the other one hears it better."""
    a, b = room
    b.conversation.listening_until = time.time() + 5
    assert said(a, b, 30, 20) == (False, True)


def test_the_button_always_answers(room):
    a, b = room
    b.conversation.listen_now()
    assert said(a, b, 30, 20, words_a="What time is it?", words_b="What time is it?") == (False, True)


def test_the_other_is_gone(room):
    a, b = room
    b.friends.stop()
    started = time.time()
    a.hears("Hey Cheddar.", started - 1, started, 5).join(5)
    assert answered(a) and time.time() - started < 1.5
    a.spoken.clear()
    started = time.time()
    a.hears("Hey Cheddar.", started - 1, started, 5).join(5)
    assert answered(a) and time.time() - started < 0.2      # it isn't asked again until it was seen


def test_the_other_hangs(room, monkeypatch):
    a, b = room
    b.friends.link.parts["heard"] = lambda friend, what: time.sleep(3) or ("answered", {"answers": "me", "state": "mine"})
    started = time.time()
    a.hears("Hey Cheddar.", started - 1, started, 5).join(5)
    assert answered(a) and time.time() - started < 1


@pytest.mark.parametrize("change", ["off here", "off there", "ghost here", "ghost there"])
def test_both_have_to_agree(room, change):
    a, b = room
    home = a if "here" in change else b
    if "off" in change:
        home.assistant.tools.together.switch(False)
    else:
        home.store.ghost = True
    assert said(a, b, 30, 20) == said(a, b, 20, 30) == (True, True)


def test_nothing_that_was_said_is_sent(room, monkeypatch):
    a, b = room
    sent, real = [], a.friends.link.near
    monkeypatch.setattr(a.friends.link, "near", lambda f, what, within=5: sent.append(what) or real(f, what, within))
    said(a, b, 30, 20, words_a="Hey Cheddar, where is my passport?")
    asked = [w for w in sent if w["do"] == "heard"]
    assert asked and all(set(w) == {"do", "began", "ended", "clear", "wait"} for w in asked)
    assert not any(isinstance(v, str) for w in asked for k, v in w.items() if k != "do")


@pytest.mark.parametrize("what", [{}, {"began": "1", "ended": 1, "clear": 1}, {"began": True, "ended": 1, "clear": 1}, {"began": 1e9, "ended": 1, "clear": 1},
                                  {"began": math.nan, "ended": 1, "clear": 1}, {"began": 1, "ended": None, "clear": 1}, {"began": [1], "ended": 1, "clear": 1}])
def test_nonsense_from_a_friend(room, what):
    a, b = room
    assert a.friends.link.near(friend(a)["id"], {"do": "heard", **what})[0] == "failed"


def test_without_a_second_cheddar_nobody_waits(tmp_path):
    a = Neighbour(tmp_path / "a")
    together = a.assistant.tools.together
    assert together.hears(a.conversation.ears, None) is None
    now = time.time()
    a.hears("Hey Cheddar.", now - 1, now, 20).join()
    assert answered(a) and time.time() - now < 0.3
    a.close()


def test_switching_by_voice(tmp_path):
    from conftest import voice
    a, b = Neighbour(tmp_path / "a"), Neighbour(tmp_path / "b")
    assert "linked" in a.say("only one of you should answer")
    link(a, b)
    assert a.say("Only one of you should answer.") == "Okay. Tell Fame's Cheddar the same." and friend(a)["share"]["one"]
    assert b.say("Only the nearest of you should answer.") == "Okay, only the nearest of us answers."
    for words in ("Both of you can answer.", "You can both answer."):
        assert a.say(words) == "Okay, I always answer." and not friend(a)["share"]["one"]
    a.store.enroll("Tsiv", "bypass", np.ones(192, np.float32))
    from cheddar.commands import Voice
    assert "recognise" in a.say("only one of you should answer", Voice(np.ones(192, np.float32), "", "")) and not friend(a)["share"]["one"]
    assert voice
    a.close(), b.close()


@pytest.mark.parametrize("words", ["only one of you can win", "both of them can answer", "who should answer the phone", "only one answer is right", "can both of you hear me"])
def test_sentences_about_something_else(words):
    from cheddar import nearby
    from cheddar.commands import normalise
    assert not any(p.fullmatch(normalise(words)) for p, f in nearby.EARLY if f.__name__ in ("_one", "_both"))


def test_it_asks_once(tmp_path, monkeypatch):
    from pathlib import Path

    from cheddar import voice as voice_module
    monkeypatch.setattr(nearest, "SETTLE", 0.05)
    a, b = Neighbour(tmp_path / "a"), Neighbour(tmp_path / "b")
    a.conversation.ears.print = np.load(Path(voice_module.__file__).parent / "voices.npy").astype(np.float32)[3]
    hears = lambda: a.hears("It is ten past four.", 0, 1, 10).join()
    hears()
    assert not a.spoken     # no friend
    link(a, b)
    b.friends.stop()
    hears()
    time.sleep(0.3)
    assert not a.spoken     # nobody there
    b.friends.start()
    b.friends.link.near(friend(b)["id"], {"do": "here"})     # so that it is known where it is now
    together = a.assistant.tools.together
    together.offer_from, a.is_quiet = 0, True
    hears()
    time.sleep(0.3)
    assert not a.spoken     # at night
    together.offer_from, a.is_quiet = 0, False
    hears()
    soon(lambda: a.spoken == [nearest.QUESTION])
    assert not friend(a)["share"]["one"]
    assert a.say("Yes.") == "Okay. Tell Fame's Cheddar the same." and friend(a)["share"]["one"]
    together.offer_from = 0
    together.switch(False)
    hears()
    time.sleep(0.3)
    assert len(a.spoken) == 1
    a.close(), b.close()


def test_it_runs_and_stops_quickly(room):
    a, b = room
    together = a.assistant.tools.together
    together.there.clear()
    together.start()
    soon(lambda: together.there)
    started = time.time()
    together.stop()
    assert time.time() - started < 1 and not [t for t in threading.enumerate() if t is together.thread and t.is_alive()]


# -- with the real ears


def test_two_microphones_agree_about_a_sentence():
    """The same words, near one microphone and far from the other, which is turned up a lot."""
    from cheddar import models
    if models.missing(("ears", "vad", "speaker-id", "mouth")):
        pytest.skip("models not downloaded")
    from cheddar.voice import RATE, Ears, Mouth, resample
    samples, rate = Mouth(voice=3).say("Hey Cheddar, where are my keys?")
    speech = resample(samples, rate) / np.abs(samples).max()
    noise = np.random.default_rng(0)
    heard = []
    for loud, turned_up in ((0.1, 0.5), (0.03, 8.0)):
        sound = np.concatenate([np.zeros(3 * RATE, np.float32), speech * loud, np.zeros(2 * RATE, np.float32)])
        sound = ((sound + noise.standard_normal(len(sound)) * 0.0005) * turned_up).astype(np.float32)
        ears, sentences = Ears(), []
        for i in range(0, len(sound), 1600):
            ears.at = 1000 + (i + 1600) / RATE
            sentences += ears.feed(sound[i:i + 1600])
        assert len(sentences) == 1
        heard.append(ears.moment(sentences[0]))
    (begin, end, near), (begin2, end2, far) = heard
    assert abs(begin - begin2) < nearest.SAME and abs(end - end2) < nearest.SAME and near > far + 3
    assert abs(begin - 1003) < 0.5 and abs(end - 1003 - len(speech) / RATE) < 0.8


# -- the page and the guide


@pytest.fixture
def web(tmp_path):
    """Client for the page of a home that is linked with Fame, who allows everything."""
    from test_server import Client

    from cheddar import more, server
    from cheddar.tools import Tools
    a, b = Neighbour(tmp_path / "a"), Neighbour(tmp_path / "b")
    link(a, b)
    b.friends.link.set_sharing("Tsiv", receive=True, keep=True, one=True)
    a.assistant.tools = Tools()
    app = server.App(a.assistant, port=0, quiet=True)
    more.add(a.assistant, a.kit.announce, show=a.shown.append, note=a.noted.append)
    app.start()
    client = Client(app)
    client.a, client.b, client.friend = a, b, friend(a)["id"]
    yield client
    app.stop()
    a.close(), b.close()


def test_the_page_shows_and_changes(web):
    status, now = web("GET", "/api/nearby")
    assert status == 200 and now["ready"] and now["friends"][0]["name"] == "Fame" and not now["follow"]["on"] and not now["copy"]["on"]
    assert not any(now["friends"][0][s] for s in ("one", "receive", "keep"))
    for switch in ("one", "receive", "keep"):
        assert web.post("/api/nearby/share", {"friend": web.friend, switch: True})[0] == 200
        assert friend(web.a)["share"][switch]
    assert web.post("/api/nearby/page", {"friend": web.friend, "url": "example.com/a"})[1]["text"] == "It's open on Fame's pc." and web.b.desk.opened == ["https://example.com/a"]
    assert web.post("/api/nearby/follow", {"on": True, "room": "Kitchen", "speaker": "Echo Dot"})[0] == 200
    now = web("GET", "/api/nearby")[1]
    assert now["follow"]["on"] and {"name": "kitchen", "speaker": "Echo Dot", "voice": "here"} in now["follow"]["rooms"]
    assert web("GET", "/api/nearby/speakers") == (200, {"speakers": []})


def test_a_file_from_the_page(web):
    (web.a.desk.root / "Downloads/a.pdf").write_bytes(b"words")
    assert web.post("/api/nearby/file", {"friend": web.friend}) == (200, {"file": "a.pdf"}) and not list((web.b.desk.root / "Downloads").iterdir())
    assert web.post("/api/nearby/file", {"friend": web.friend, "sure": "a.pdf"})[1]["text"] == "Sending a.pdf to Fame's pc."
    soon(lambda: (web.b.desk.root / "Downloads/a.pdf").is_file())


def test_a_safe_copy_from_the_page(web):
    words = web.post("/api/nearby/copy", {"do": "begin", "friend": web.friend})[1]["words"]
    assert len(words) == 24 and not web("GET", "/api/nearby")[1]["copy"]["on"]
    assert web.post("/api/nearby/copy", {"do": "confirm", "third": "x", "last": "y"})[0] == 409
    assert web.post("/api/nearby/copy", {"do": "confirm", "third": words[2], "last": words[23]})[0] == 200
    web.a.assistant.tools.safecopy.tick()
    now = web("GET", "/api/nearby")[1]["copy"]
    assert now["on"] and now["words"].startswith("Yes")
    assert not any(f"{a} {b}" in str(now) for a, b in zip(words, words[1:], strict=False))      # two in a row: a single one can be "last" or "one"
    assert len(web.post("/api/nearby/copy", {"do": "look", "friend": web.friend, "words": " ".join(words)})[1]["copies"]) == 1
    assert web.post("/api/nearby/copy", {"do": "look", "friend": web.friend, "words": "one two"})[1]["error"].startswith("That has to be 24 words")


@pytest.mark.parametrize("path, data", [
    ("share", {}), ("share", {"friend": "FRIEND", "one": "yes"}), ("share", {"friend": ["x"]}), ("page", {"friend": "FRIEND"}), ("page", {"friend": "FRIEND", "url": "file:///etc/passwd"}), ("page", {"friend": "FRIEND", "url": "javascript://x"}),
    ("page", {"friend": "FRIEND", "url": 5}), ("file", {"friend": "FRIEND", "name": "nothing like that"}), ("file", {"friend": "nobody"}), ("follow", {"on": 1}), ("follow", {"room": ""}), ("follow", {"room": "x", "voice": "FRIEND"}),
    ("music", {"room": "x"}), ("music", {}), ("call", {}), ("call", {"to": "here"}), ("copy", {}), ("copy", {"do": "confirm"}), ("copy", {"do": "begin"}), ("copy", {"do": "back", "friend": "FRIEND", "words": "x", "id": "y"}), ("kept", {"limit": 7}),
    ("kept", {"limit": True}), ("kept", {"limit": [200]}), ("kept", {"remove": "../../a"})])
def test_wrong_input_gets_a_sentence(web, path, data):
    data = {k: web.friend if v == "FRIEND" else v for k, v in data.items()}
    status, answer = web.post(f"/api/nearby/{path}", data)
    assert 400 <= status < 500 and answer["error"].endswith(".")


def said_in(text):
    import re
    return [w.rstrip("?.,") for w in re.findall(r'"([^"]+)"', text)]


def test_every_sentence_of_the_guide_and_the_page_is_understood():
    """Without Claude. The names are those of the guide."""
    import re
    from pathlib import Path

    from cheddar import nearby
    from cheddar.commands import normalise
    root = Path(nearby.__file__).parent
    page = (root / "web/tools.html").read_text("utf-8").split("<!-- nearby -->")[1].split("<!-- end of nearby -->")[0]
    guide = (root.parent / "docs/nearby.md").read_text("utf-8")
    sentences = [line[2:] for line in guide.splitlines() if line.startswith("- \"")]
    words = [w for line in sentences for w in said_in(line)] + ["take files from Tsiv", "let Tsiv send me files", "don't let Tsiv send me files", "keep a safe copy for Tsiv", "stop"]
    words += [w for p in re.findall(r"<p>(.*?)</p>", page) for w in said_in(p) if w != "hey Cheddar"]
    assert len(words) > 30
    for w in words:
        assert any(p.fullmatch(normalise(w)) for p, _ in nearby.EARLY), w


def test_without_friends_everything_says_so(cheddar):
    from cheddar import nearby
    from cheddar.tools import Kit
    assert nearby.add(cheddar, Kit(*[lambda *a: None] * 7)) == []
    for words in ("only one of you should answer", "follow me", "send this page to my laptop", "is my safe copy up to date", "move the call here", "stop"):
        assert "went wrong" not in cheddar.handle(words).text
