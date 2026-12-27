import errno
import json
import socket
import sys
import threading
import time

import pytest

from cheddar import link as link_module
from cheddar.link import ASK, PAIR, Link, LinkError, _read_code, _write_code, clean, clean_answer, clean_question, describe

HOME, DRILL = {"ask": "home"}, {"ask": "thing", "name": "drill"}


class State:
    """Like Store: values go through JSON."""

    def __init__(self):
        self.rows = {}

    def get_state(self, key, default=None):
        return json.loads(self.rows[key]) if key in self.rows else default

    def set_state(self, key, value):
        self.rows[key] = json.dumps(value)


class House:
    def __init__(self, name):
        self.name, self.state, self.questions, self.late = name, State(), [], 0
        self.replies = {"home": {"people": 1, "names": name},
                        "thing": {"name": "blue drill", "place": "on the desk", "source": "seen", "visible": True}}
        self.link = self.new_link()

    def new_link(self, **options):
        options = {"address": "127.0.0.1", "port": 0, **options}
        return Link(self.state, self.answer, clock=lambda: time.time() + self.late, **options)

    def answer(self, friend, question):
        self.questions.append((friend, question))
        reply = self.replies[question["ask"]]
        return reply() if callable(reply) else reply

    def restart(self, **options):
        self.link.stop()
        self.link = self.new_link(**options)
        self.link.start()


@pytest.fixture(autouse=True)
def stop_quickly(monkeypatch):
    monkeypatch.setattr(link_module, "POLL_SECONDS", 0.01)


@pytest.fixture
def houses():
    pair = House("Tsiv"), House("Fame")
    for house in pair:
        house.link.start()
    yield pair
    for house in pair:
        house.link.stop()


@pytest.fixture
def paired(houses):
    tsiv, fame = houses
    fame.link.accept(tsiv.link.invite("Tsiv")["code"], "Fame")
    return houses


def raw(house, data, wait=2):
    status = house.link.status()
    with socket.create_connection((status["address"], status["port"]), timeout=wait) as s:
        got = b""
        try:
            s.sendall(data)
            s.shutdown(socket.SHUT_WR)
            while chunk := s.recv(65536):
                got += chunk
        except OSError:  # systems differ on what happens to unread data
            pass
        return got


def post(house, path, message):
    return raw(house, f"POST {path} HTTP/1.1\r\nContent-Length: {len(message)}\r\n\r\n".encode() + message)


@pytest.fixture
def wire(monkeypatch):
    """Records what is sent, and lets a test change messages and replies on the way."""
    class Wire:
        sent, change, change_reply = [], staticmethod(lambda m: m), staticmethod(lambda r: r)
    wire, real = Wire(), link_module._exchange
    wire.sent = []

    def exchange(own, address, port, path, message):
        message = wire.change(message)
        wire.sent.append((path, message))
        return wire.change_reply(real(own, address, port, path, message))
    monkeypatch.setattr(link_module, "_exchange", exchange)
    return wire


# -- pairing


def test_pairing_and_asking(paired):
    tsiv, fame = paired
    [f], [t] = tsiv.link.friends(), fame.link.friends()
    assert (f["name"], t["name"]) == ("Fame", "Tsiv")
    assert f["port"] == fame.link.status()["port"] and t["port"] == tsiv.link.status()["port"]
    assert f["share"] == t["share"] == {"home": False, "things": False, "training": False, "control": False, "power": False, "calls": False}
    assert "secret" not in f
    assert tsiv.link.ask("fame", {"ask": "ping"})["text"] == "Fame's Cheddar is there."
    assert fame.link.ask("Tsiv", {"ask": "ping"})["status"] == "answered"

    tsiv.link.set_sharing("Fame", home=True, things=True)
    assert fame.link.ask("Tsiv", HOME) == {"friend": "Tsiv", "status": "answered", "answer": {"people": 1, "names": "Tsiv"},
                                           "text": "Tsiv's Cheddar sees Tsiv at home."}
    assert fame.link.ask("Tsiv", DRILL)["text"] == "Tsiv's Cheddar can see the blue drill now, on the desk."
    assert tsiv.questions == [("Fame", HOME), ("Fame", DRILL)]


def test_the_secret_is_not_in_the_code_or_the_messages(houses, wire):
    tsiv, fame = houses
    code = tsiv.link.invite("Tsiv")["code"]
    fame.link.accept(code, "Fame")
    [secret] = [f["secret"] for f in tsiv.state.get_state("link_friends").values()]
    assert [secret] == [f["secret"] for f in fame.state.get_state("link_friends").values()] and len(secret) == 64
    key = _read_code(code)[2]
    sent = b"".join(message for _, message in wire.sent)
    assert secret.encode() not in sent and key.encode() not in sent
    assert key not in str(tsiv.state.rows)


def test_a_code_survives_chat_apps():
    code = _write_code("100.101.102.103", 8765, "0123456789abcdef" * 2)
    wanted = ("100.101.102.103", 8765, "0123456789abcdef" * 2)
    assert _read_code(code) == wanted
    assert _read_code(f"Here is my Cheddar code: {code.lower()} thanks!") == wanted
    assert _read_code(code.replace("-", "\u2013\n", 3)) == wanted
    wrong = code[:-1] + ("A" if code[-1] != "A" else "B")
    for bad in (wrong, code[:-4], "", "CHEDDAR", None, "CHEDDAR-" * 5000, "\ud800"):
        assert _read_code(bad) is None


def test_a_code_works_once(paired, houses):
    tsiv, fame = houses
    code = tsiv.link.invite("Tsiv")["code"]
    fame.link.accept(code, "Fame")
    with pytest.raises(LinkError, match="works once"):
        fame.link.accept(code, "Mallory")
    assert [f["name"] for f in tsiv.link.friends()] == ["Fame"]


def test_a_code_expires(houses):
    tsiv, fame = houses
    code = tsiv.link.invite("Tsiv")["code"]
    tsiv.late = fame.late = 15 * 60 + 1
    with pytest.raises(LinkError, match="15 minutes"):
        fame.link.accept(code, "Fame")
    assert tsiv.link.friends() == fame.link.friends() == []


def test_a_guessed_code_fails_and_guessing_is_limited(houses):
    tsiv, fame = houses
    good = tsiv.link.invite("Tsiv")["code"]
    here = tsiv.link.status()
    for n in range(link_module.BAD_PER_MINUTE):
        with pytest.raises(LinkError, match="doesn't work"):
            fame.link.accept(_write_code(here["address"], here["port"], f"{n:032x}"), "Fame")
    with pytest.raises(LinkError):
        fame.link.accept(good, "Fame")  # this address has to wait now
    assert tsiv.link.friends() == []


def test_two_people_racing_for_one_code(houses):
    tsiv, _ = houses
    others = [House(f"Guest {n}") for n in range(4)]
    code, worked = tsiv.link.invite("Tsiv")["code"], []

    def try_it(house):
        try:
            worked.append(house.link.accept(code, house.name))
        except LinkError:
            pass
    for house in others:
        house.link.start()
    threads = [threading.Thread(target=try_it, args=(house,)) for house in others]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for house in others:
        house.link.stop()
    assert len(worked) == 1 and len(tsiv.link.friends()) == 1


def test_accepting_goes_wrong_politely(houses):
    tsiv, fame = houses
    code = tsiv.link.invite("Tsiv")["code"]
    with pytest.raises(LinkError, match="your own code"):
        tsiv.link.accept(code, "Tsiv")
    with pytest.raises(LinkError, match="complete invitation code"):
        fame.link.accept(code[:20], "Fame")
    with pytest.raises(LinkError, match="your name"):
        fame.link.accept(code, " \n")
    tsiv.link.stop()
    with pytest.raises(LinkError, match="couldn't reach"):
        fame.link.accept(code, "Fame")
    with pytest.raises(LinkError, match="switched off"):
        tsiv.link.invite("Tsiv")


def test_a_code_cannot_point_outside_tailscale(houses, monkeypatch):
    _, fame = houses
    fame.link.given = None
    monkeypatch.setattr(link_module, "_exchange", lambda *a: pytest.fail("nothing may be sent"))
    with pytest.raises(LinkError):
        fame.link.accept(_write_code("192.168.1.1", 80, "ab" * 16), "Fame")


def test_an_impostor_cannot_answer_a_code(houses, wire):
    tsiv, fame = houses
    wire.change_reply = lambda r: b"0" * 64 + b"\n" + r.partition(b"\n")[2]
    with pytest.raises(LinkError):
        fame.link.accept(tsiv.link.invite("Tsiv")["code"], "Fame")
    assert fame.link.friends() == []


def test_pairing_again_replaces_the_friend_and_shares_nothing(paired):
    tsiv, fame = paired
    tsiv.link.set_sharing("Fame", home=True)
    old = tsiv.state.get_state("link_friends")
    fame.link.accept(tsiv.link.invite("Tsiv")["code"], "Fame")
    [friend] = tsiv.link.friends()
    assert friend["share"] == {"home": False, "things": False, "training": False, "control": False, "power": False, "calls": False}
    assert tsiv.state.get_state("link_friends") != old
    assert fame.link.ask("Tsiv", HOME)["status"] == "not_shared"


def test_two_friends_with_one_name(paired):
    tsiv, _ = paired
    other = House("Fame")
    other.link.start()
    other.link.accept(tsiv.link.invite("Tsiv")["code"], "fame\u202e\n")
    other.link.stop()
    assert [f["name"] for f in tsiv.link.friends()] == ["Fame", "fame 2"]


# -- sharing and the log


def test_nothing_is_shared_until_switched_on(paired):
    tsiv, fame = paired
    assert fame.link.ask("Tsiv", HOME)["text"] == "Tsiv hasn't shared who is home with you."
    tsiv.link.set_sharing("Fame", home=True)
    assert fame.link.ask("Tsiv", HOME)["status"] == "answered"
    thing = fame.link.ask("Tsiv", DRILL)
    assert thing["status"] == "not_shared" and thing["answer"] == {}
    tsiv.link.set_sharing("Fame", home=False, things=True)
    assert fame.link.ask("Tsiv", HOME)["status"] == "not_shared"
    assert tsiv.questions == [("Fame", HOME)]  # what isn't shared is never even looked up


def test_switching_off_while_the_answer_is_being_found(paired):
    tsiv, fame = paired
    tsiv.link.set_sharing("Fame", home=True)

    def change_mind():
        tsiv.link.set_sharing("Fame", home=False)
        return {"people": 1}
    tsiv.replies["home"] = change_mind
    assert fame.link.ask("Tsiv", HOME)["status"] == "not_shared"

    def remove():
        tsiv.link.remove("Fame")
        return {"people": 1}
    tsiv.link.set_sharing("Fame", home=True)
    tsiv.replies["home"] = remove
    assert "removed" in fame.link.ask("Tsiv", HOME)["text"]


def test_the_owner_sees_what_was_asked(paired, monkeypatch):
    tsiv, fame = paired
    fame.link.ask("Tsiv", HOME)
    tsiv.link.set_sharing("Fame", things=True)
    fame.link.ask("Tsiv", DRILL)
    fame.link.ask("Tsiv", {"ask": "ping"})
    newest, oldest = tsiv.link.asked()
    assert (newest["friend"], newest["what"], newest["answered"]) == ("Fame", "where is: drill", True)
    assert (oldest["what"], oldest["answered"], oldest["status"]) == ("who is home", False, "not_shared")
    monkeypatch.setattr(link_module, "MAX_LOG", 3)
    for _ in range(4):
        fame.link.ask("Tsiv", DRILL)
    assert len(tsiv.link.asked()) == 3
    tsiv.link.forget_asked()
    assert tsiv.link.asked() == []


def test_too_many_questions(paired):
    tsiv, fame = paired
    tsiv.link._asked.most = 3
    assert [fame.link.ask("Tsiv", HOME)["status"] for _ in range(4)] == ["not_shared"] * 3 + ["busy"]


def test_unknown_things_and_broken_answers(paired):
    tsiv, fame = paired
    tsiv.link.set_sharing("Fame", home=True, things=True)
    for reply in ({}, None, "on the desk", {"source": "told"}, {"place": 5}):
        tsiv.replies["thing"] = reply
        got = fame.link.ask("Tsiv", DRILL)
        assert (got["status"], got["text"]) == ("unknown", "Tsiv's Cheddar doesn't know where the drill is.")
    tsiv.replies["thing"] = lambda: 1 / 0
    assert fame.link.ask("Tsiv", DRILL)["status"] == "error"


# -- removal


def test_removing_a_friend(paired):
    tsiv, fame = paired
    tsiv.link.set_sharing("Fame", home=True)
    assert tsiv.link.remove("Fame") == "Fame"
    assert tsiv.link.friends() == []
    got = fame.link.ask("Tsiv", HOME)
    assert got["status"] == "error" and "removed" in got["text"]
    assert tsiv.questions == []
    assert "don't have a friend called Fame" in tsiv.link.ask("Fame", HOME)["text"]
    with pytest.raises(LinkError):
        tsiv.link.set_sharing("Fame", home=True)


# -- attacks


def test_tampering_replay_and_reflection(paired, wire):
    tsiv, fame = paired
    tsiv.link.set_sharing("Fame", home=True, things=True)
    fame.link.set_sharing("Tsiv", home=True, things=True)
    fame.link.ask("Tsiv", DRILL)
    [(path, message)] = wire.sent
    refused = b"403 Forbidden"
    assert refused in post(tsiv, path, message)                             # sent again
    assert refused in post(fame, path, message)                             # sent back to its writer
    assert refused in post(tsiv, PAIR, message)                             # sent somewhere else
    assert len(tsiv.questions) == 1 and fame.questions == []

    wire.change = lambda m: m.replace(b"drill", b"money")
    assert fame.link.ask("Tsiv", DRILL)["status"] == "error"
    assert len(tsiv.questions) == 1
    tsiv.restart(port=tsiv.link.status()["port"])                           # a restart doesn't make it new again
    assert refused in post(tsiv, path, message)
    assert len(tsiv.questions) == 1


@pytest.mark.parametrize("forge", [
    lambda r: r.replace(b"desk", b"roof"),
    lambda r: b"0" * 64 + b"\n" + r.partition(b"\n")[2],
    lambda r: b"",
    lambda r: b"\xff" * 5000,
    lambda r: r.partition(b"\n")[2],
])
def test_a_forged_reply(paired, wire, forge):
    tsiv, fame = paired
    tsiv.link.set_sharing("Fame", things=True)
    wire.change_reply = forge
    got = fame.link.ask("Tsiv", DRILL)
    assert got["status"] == "error" and got["answer"] == {}


def test_an_old_reply_does_not_fit_a_new_question(paired, wire):
    tsiv, fame = paired
    tsiv.link.set_sharing("Fame", home=True)
    replies = []
    wire.change_reply = lambda r: replies.append(r) or replies[0]
    assert fame.link.ask("Tsiv", HOME)["status"] == "answered"
    assert fame.link.ask("Tsiv", HOME)["status"] == "error"


@pytest.mark.parametrize("garbage", [
    b"", b"\r\n\r\n", b"\x00\xff" * 500, b"GET / HTTP/1.1\r\n\r\n", b"GET /", b"BREW /link/ask HTTP/9.9\r\n\r\n",
    b"POST /link/ask HTTP/1.1\r\n\r\n",
    b"POST /link/ask HTTP/1.1\r\nContent-Length: -5\r\n\r\nhello",
    b"POST /link/ask HTTP/1.1\r\nContent-Length: \xb2\r\n\r\nhello",
    b"POST /link/ask HTTP/1.1\r\nContent-Length: 99999999999\r\n\r\nhello",
    b"POST /link/ask HTTP/1.1\r\nContent-Length: 500\r\n\r\nshort",
    b"POST /link/ask HTTP/1.1\r\nContent-Length: 5\r\n\r\n\xff\xfe\n\x00\x01",
    b"POST /link/ask HTTP/1.1\r\n" + b"A: " + b"b" * 100_000,
    b"POST /link/ask HTTP/1.1\r\n" + b"A: b\r\n" * 5000 + b"\r\n",
])
def test_garbage(paired, garbage):
    tsiv, fame = paired
    assert b"200 OK" not in raw(tsiv, garbage)
    assert fame.link.ask("Tsiv", {"ask": "ping"})["status"] == "answered"


def test_garbage_from_a_friend(paired):
    """Signed properly, but not by a well-behaved Cheddar."""
    tsiv, fame = paired
    tsiv.link.set_sharing("Fame", home=True, things=True)
    [secret] = [f["secret"] for f in fame.state.get_state("link_friends").values()]
    me, now = fame.link._me(), time.time()
    nonce = iter(f"{n:032x}" for n in range(100))
    bodies = [b"[" * 4000, b"{}", b"[]", b"null", b"\xff", b'{"at": NaN}', b'{"at": 1' + b"0" * 3000 + b"}"]
    bodies += [json.dumps({"at": now, "nonce": next(nonce), "port": port, "question": question}).encode() for port, question in [
        (1, None), (-1, {"ask": "secrets"}), ("x", {"ask": "thing"}), (True, {"ask": "thing", "name": "x" * 61}),
        (None, {"ask": ["home"]}), (2 ** 70, {"ask": "thing", "name": "\u0000"})]]
    for body in bodies:
        tsiv.link._bad.times.clear()
        signature = link_module._sign(secret, f"POST {ASK} {me}", body)
        assert b'"answered"' not in post(tsiv, ASK, f"{me} {signature}\n".encode() + body)
    assert tsiv.questions == []
    fame.link.ask("Tsiv", {"ask": "ping"})
    assert tsiv.link.friends()[0]["port"] == fame.link.status()["port"]


def test_a_slow_sender_is_cut_off(paired, monkeypatch):
    tsiv, _ = paired
    monkeypatch.setattr(link_module, "TIMEOUT", 0.3)
    where = tsiv.link.status()
    started = time.monotonic()
    with socket.create_connection((where["address"], where["port"]), timeout=3) as s:
        with pytest.raises(OSError):
            while True:
                s.sendall(b"P")
                time.sleep(0.05)
                assert time.monotonic() - started < 3
    monkeypatch.undo()


def test_a_slow_friend_does_not_hold_us_up(paired, monkeypatch):
    tsiv, fame = paired
    tsiv.link.set_sharing("Fame", home=True)
    release = threading.Event()
    tsiv.replies["home"] = lambda: release.wait(5) and {}
    monkeypatch.setattr(link_module, "TIMEOUT", 0.3)
    got = fame.link.ask("Tsiv", HOME)
    release.set()
    assert got["status"] == "unreachable" and "isn't answering" in got["text"]


def test_many_connections_at_once(paired, monkeypatch):
    tsiv, fame = paired
    where = tsiv.link.status()
    before = threading.active_count()
    idle = [socket.create_connection((where["address"], where["port"])) for _ in range(link_module.MAX_CONNECTIONS + 4)]
    time.sleep(0.1)
    assert threading.active_count() - before <= link_module.MAX_CONNECTIONS
    for s in idle:
        s.close()
    deadline = time.monotonic() + 3
    while fame.link.ask("Tsiv", {"ask": "ping"})["status"] != "answered":
        assert time.monotonic() < deadline
        time.sleep(0.05)


# -- what a friend's Cheddar says is only data


def test_answers_are_checked_on_both_sides(paired, wire):
    tsiv, fame = paired
    replies = []
    wire.change_reply = lambda r: replies.append(r) or r
    tsiv.link.set_sharing("Fame", things=True)
    nasty = {"place": "on the\ndesk\x1b[31m\u202e" + "x" * 500, "visible": "yes", "seconds_ago": -4, "picture": "abc",
             "name": {"a": 1}, "source": "magic"}
    tsiv.replies["thing"] = nasty
    got = fame.link.ask("Tsiv", DRILL)["answer"]
    assert set(got) == {"place"} and got["place"].startswith("on the desk[31mxxx") and len(got["place"]) == 120

    assert json.loads(replies[0].partition(b"\n")[2])["answer"] == got  # the rest never left the house

    # A friend whose Cheddar has been changed to send anything it likes.
    tsiv.link._signed_reply = lambda key, signature, payload: Link._signed_reply(key, signature, {**payload, "answer": nasty})
    assert fame.link.ask("Tsiv", DRILL)["answer"] == got
    tsiv.link._signed_reply = lambda key, signature, payload: Link._signed_reply(key, signature, {"status": ["x"], "answer": 5})
    assert fame.link.ask("Tsiv", DRILL)["status"] == "error"


def test_cleaning():
    assert clean("  a\t b\u0000\u200b\u2028c ", 60) == "a b c"
    assert clean(5, 10) == clean(None, 10) == clean("\ud800", 10) == ""
    assert clean_question({"ask": "thing", "name": " my drill ", "extra": 1}) == {"ask": "thing", "name": "my drill"}
    for bad in (None, [], {}, {"ask": "run"}, {"ask": "thing"}, {"ask": "thing", "name": "x" * 61}, {"ask": {}}):
        assert clean_question(bad) is None
    assert clean_answer("home", {"people": True, "names": ""}) == {}
    assert clean_answer("home", {"people": float("nan")}) == clean_answer("home", {"people": 10 ** 400}) == {}
    assert clean_answer("home", {"people": 0}) == {"people": 0}
    assert clean_answer("ping", {"people": 0}) == {}


@pytest.mark.parametrize("question,answer,words", [
    (HOME, {}, "Fame's Cheddar doesn't know who is home."),
    (HOME, {"people": 0}, "Fame's Cheddar doesn't see anyone at home."),
    (HOME, {"people": 0, "seconds_ago": 600}, "Fame's Cheddar doesn't see anyone at home. It last saw someone 10 minutes ago."),
    (HOME, {"people": 2}, "Fame's Cheddar sees 2 people at home."),
    (HOME, {"people": 1, "seconds_ago": 600}, "Fame's Cheddar saw someone at home 10 minutes ago."),
    (DRILL, {"place": "on the desk", "seconds_ago": 600}, "Fame's Cheddar last saw the drill on the desk, 10 minutes ago."),
    (DRILL, {"seconds_ago": 600}, "Fame's Cheddar last saw the drill, 10 minutes ago."),
    (DRILL, {"visible": True}, "Fame's Cheddar can see the drill now."),
    ({"ask": "thing", "name": "my keys"}, {"place": "in the drawer", "source": "told"},
     "Fame's Cheddar was told the keys are in the drawer."),
])
def test_sentences(question, answer, words):
    assert describe("Fame", question, answer) == words


# -- clocks, restarts and new addresses


def test_clocks(paired):
    tsiv, fame = paired
    tsiv.late = 4 * 60
    assert fame.link.ask("Tsiv", {"ask": "ping"})["status"] == "answered"
    tsiv.late = -47 * 60
    got = fame.link.ask("Tsiv", HOME)
    assert got["status"] == "error" and "Tsiv's computer disagree by about 47 minutes" in got["text"]


def test_bad_clocks_do_not_use_up_a_code(houses):
    tsiv, fame = houses
    code = tsiv.link.invite("Tsiv")["code"]
    fame.late = 3600
    with pytest.raises(LinkError, match="60 minutes"):
        fame.link.accept(code, "Fame")
    fame.late = 0
    assert fame.link.accept(code, "Fame")["name"] == "Tsiv"


def test_stop_and_restart(paired):
    tsiv, fame = paired
    tsiv.link.set_sharing("Fame", home=True)
    port = tsiv.link.status()["port"]
    tsiv.link.stop()
    tsiv.link.stop()
    assert not tsiv.link.status()["listening"]
    got = fame.link.ask("Tsiv", HOME)
    assert got["status"] == "unreachable" and got["text"] == (
        "Tsiv's Cheddar isn't answering. It may be switched off, or Tailscale may be off on one side.")
    assert "switched off" in tsiv.link.ask("Fame", HOME)["text"]
    tsiv.link.port = port
    tsiv.link.start()
    tsiv.link.start()
    assert fame.link.ask("Tsiv", HOME)["status"] == "answered"
    tsiv.restart(port=port)
    assert fame.link.ask("Tsiv", HOME)["status"] == "answered"


def test_a_friend_moves(paired):
    tsiv, fame = paired
    before = fame.link.friends()[0]["port"]
    for _ in range(5):  # the system may hand out the same free port again
        tsiv.restart()
        if tsiv.link.status()["port"] != before:
            break
    assert fame.link.ask("Tsiv", {"ask": "ping"})["status"] == "unreachable"
    assert tsiv.link.ask("Fame", {"ask": "ping"})["status"] == "answered"
    assert fame.link.friends()[0]["port"] == tsiv.link.status()["port"]
    assert fame.link.ask("Tsiv", {"ask": "ping"})["status"] == "answered"


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS has only one loopback address")
def test_a_friend_gets_another_address(paired):
    tsiv, fame = paired
    tsiv.restart(address="127.0.0.2")
    assert fame.link.ask("Tsiv", {"ask": "ping"})["status"] == "unreachable"
    tsiv.link.ask("Fame", {"ask": "ping"})
    assert fame.link.friends()[0]["address"] == "127.0.0.2"
    assert fame.link.ask("Tsiv", {"ask": "ping"})["status"] == "answered"


def test_a_stranger_cannot_move_a_friend(paired):
    tsiv, fame = paired
    before = tsiv.link.friends()
    body = json.dumps({"at": time.time(), "nonce": "0" * 32, "port": 1, "question": {"ask": "ping"}}).encode()
    assert b"403" in post(tsiv, ASK, f"{fame.link._me()} {'0' * 64}\n".encode() + body)
    assert tsiv.link.friends() == before


# -- Tailscale


def test_waits_for_tailscale_and_follows_it(monkeypatch):
    now = {"address": None}
    monkeypatch.setattr(link_module, "tailscale_address", lambda: now["address"])
    monkeypatch.setattr(link_module, "_have_address", lambda a: a == now["address"])
    monkeypatch.setattr(link_module, "RETRY_SECONDS", 0.02)
    house = House("Tsiv")
    link = house.link = house.new_link(address=None)

    def wait_for(listening):
        deadline = time.monotonic() + 3
        while link.status()["listening"] != listening:
            assert time.monotonic() < deadline
            time.sleep(0.01)
    try:
        link.start()
        assert "Tailscale isn't running" in link.status()["text"]
        with pytest.raises(LinkError, match="Tailscale isn't running"):
            link.invite("Tsiv")
        now["address"] = "127.0.0.1"
        wait_for(True)
        assert raw(house, b"GET / HTTP/1.1\r\n\r\n") == b""  # we are not on Tailscale, so we are ignored
        now["address"] = None
        assert "Tailscale" in link.ask("Fame", HOME)["text"] or link.friends() == []
        wait_for(False)
        now["address"] = "127.0.0.1"
        wait_for(True)
    finally:
        link.stop()


def test_a_port_in_use(houses):
    tsiv, fame = houses
    fame.restart(port=tsiv.link.status()["port"])
    assert "Another program is using port" in fame.link.status()["text"]


def test_address_that_is_not_ours(monkeypatch):
    def refuse(*args):
        raise OSError(errno.EADDRNOTAVAIL, "no such address")
    monkeypatch.setattr(link_module, "_Server", refuse)
    house = House("Tsiv")
    house.link.start()
    assert "Tailscale isn't running" in house.link.status()["text"]
    house.link.stop()


@pytest.mark.parametrize("address", ["0.0.0.0", "", "::", "example.com"])
def test_never_listens_everywhere(address):
    with pytest.raises(ValueError):
        Link(State(), None, address=address)


def test_finding_tailscale(monkeypatch):
    routes = {socket.AF_INET: "100.101.102.103", socket.AF_INET6: "fd7a:115c:a1e0::1"}
    monkeypatch.setattr(link_module, "_route", lambda family, towards: routes[family])
    monkeypatch.setattr(link_module, "_ask_tailscale", lambda: "")
    assert link_module.tailscale_address() == "100.101.102.103"
    routes[socket.AF_INET6] = "2001:db8::1"  # an internet provider that uses the same range
    assert link_module.tailscale_address() is None
    monkeypatch.setattr(link_module, "_ask_tailscale", lambda: "100.64.0.7")
    assert link_module.tailscale_address() == "100.64.0.7"
    monkeypatch.setattr(link_module, "_ask_tailscale", lambda: "no")
    assert link_module.tailscale_address() is None


def test_asking_the_tailscale_program(monkeypatch, tmp_path):
    monkeypatch.setattr(link_module.shutil, "which", lambda name: sys.executable)
    done = link_module.subprocess.CompletedProcess([], 0, "100.64.0.7\n", "")
    monkeypatch.setattr(link_module.subprocess, "run", lambda *a, **k: done)
    assert link_module._ask_tailscale() == "100.64.0.7"
    done.returncode = 1
    assert link_module._ask_tailscale() == ""

    def hang(*args, **kwargs):
        raise link_module.subprocess.TimeoutExpired("tailscale", 5)
    monkeypatch.setattr(link_module.subprocess, "run", hang)
    assert link_module._ask_tailscale() == ""


def test_works_with_the_real_store(store):
    link = Link(store, lambda friend, question: {}, address="127.0.0.1", port=0)
    link.start()
    other = House("Fame")
    other.link.start()
    other.link.accept(link.invite("Tsiv")["code"], "Fame")
    assert link.set_sharing("Fame", things=True)["share"] == {"home": False, "things": True, "training": False, "control": False, "power": False, "calls": False}
    assert other.link.ask("Tsiv", DRILL)["status"] == "unknown"
    assert link.ask("Fame", HOME)["status"] == "not_shared"
    other.link.stop()
    link.stop()
