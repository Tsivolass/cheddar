"""An encrypted copy of the memory at a friend's, over a real link."""

import hashlib
import io
import json
import re
import secrets
import shutil
import sqlite3
import time
import zipfile
from types import SimpleNamespace

import numpy as np
import pytest

from cheddar import CheddarError, computer, keeper, recoverywords, safecopy, update
from cheddar import link as link_module
from cheddar.safecopy import PIECE, KEY_FILE, pack, read_key, seal, unseal
from cheddar.store import Store

from nearby_homes import Neighbour, friend, link, soon

BOX, VECTOR = (0, 0, 1, 1), np.ones(3, np.float32)


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(link_module, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(safecopy, "SPARE", 0)


@pytest.fixture
def two(tmp_path):
    """Tsiv, whose copy Fame keeps."""
    a, b = Neighbour(tmp_path / "a"), Neighbour(tmp_path / "b")
    link(a, b)
    b.friends.link.set_sharing("Tsiv", keep=True)
    remember(a)
    yield a, b
    a.close(), b.close()


def remember(home):
    store = home.store
    home.say("Remember that my passport is in the red folder.")
    store.save_sighting(None, "drill", "drill", "on the desk", BOX, None, VECTOR, room="living room")
    store.set_state("spotify", {"refresh": "SPOTIFY-SECRET"})
    store.set_state("something new", {"token": "ANOTHER-SECRET"})
    store.set_state("city", "Αθήνα")
    (store.folder / "claude-key").write_text("CLAUDE-SECRET")
    (store.folder / "settings.json").write_text('{"cameras": ["rtsp://me:CAMERA-SECRET@10.0.0.5"]}')
    (store.folder / "snapshots").mkdir(exist_ok=True)
    (store.folder / "snapshots/20260101-101010-abcdef.jpg").write_bytes(b"\xff\xd8\xff mine")
    (store.folder / "snapshots/20260101-101010-000000.jpg").write_bytes(b"\xff\xd8\xff BORROWED")
    store.put("INSERT INTO borrowed (friend, remote, theirs, name, embedding, picture, at) VALUES ('f', 'r', 't', 'BORROWED-NAME', x'00', '20260101-101010-000000.jpg', 1)")


def turned_on(a, b):
    """The page's way to start. Returns the words."""
    copy = a.assistant.tools.safecopy
    words = copy.begin(friend(a)["id"])
    copy.confirm(words[2], words[23])
    return " ".join(words)


def kept(b):
    return sorted((f for f in (b.store.folder / "kept").rglob("*") if f.is_file() and re.fullmatch(r"[0-9a-f]{32}", f.name)), key=lambda f: f.stat().st_mtime)


# -- the words


def test_the_words_are_the_key():
    for _ in range(300):
        key = secrets.token_bytes(32)
        words = recoverywords.write(key)
        assert len(words) == 24 and recoverywords.read(" ".join(words)) == key
    listed = "\n".join(f"{n + 1}. {w.upper()}," for n, w in enumerate(words))
    assert recoverywords.read(listed) == key


def test_the_list_never_changes():
    """Somebody has them on paper."""
    assert len(set(recoverywords.WORDS)) == 2048 and hashlib.sha256(" ".join(recoverywords.WORDS).encode()).hexdigest() == "7009a2732f7580f9c0fe44b238ed17e0ca28ad93463d1f51f9d0caf306781b25"
    assert recoverywords.write(bytes(32))[:23] == [recoverywords.WORDS[0]] * 23


def test_slips_in_the_words():
    key = bytes(range(32))
    words = recoverywords.write(key)
    slip = next(n for n, w in enumerate(words) if len(w) > 6)
    assert recoverywords.read(" ".join([*words[:slip], words[slip][:-2] + words[slip][-1], *words[slip + 1:]])) == key
    for wrong, why in ((words[:-1], "24 words, and these are 23"), ([*words[:-1], "qqqqqq"], "Word 24"), ([words[1], words[0], *words[2:]], "isn't right"), ([], "these are 0")):
        with pytest.raises(CheddarError, match=why):
            recoverywords.read(" ".join(wrong))


# -- what is in a copy


def test_nothing_that_opens_other_things_is_in_it(two, tmp_path):
    a, _ = two
    a.store.set_state("web_key", "PAGE-SECRET")
    pack(a.store, tmp_path / "out.zip")
    with zipfile.ZipFile(tmp_path / "out.zip") as z:
        assert sorted(z.namelist()) == ["cheddar.db", "snapshots/20260101-101010-abcdef.jpg"]
        db = z.read("cheddar.db")
    raw = (tmp_path / "out.zip").read_bytes() + db
    link_secret = json.loads(a.store.rows("SELECT value FROM state WHERE key = 'link_friends'")[0]["value"])
    secret = next(iter(link_secret.values()))["secret"]
    for word in ("SPOTIFY-SECRET", "ANOTHER-SECRET", "CLAUDE-SECRET", "CAMERA-SECRET", "PAGE-SECRET", "BORROWED", secret, a.friends.link.me):
        assert word.encode() not in raw, word
    assert b"red folder" in db and a.store.get_state("spotify") and a.store.rows("SELECT * FROM borrowed")      # here nothing has changed


@pytest.mark.parametrize("size", [0, 1, safecopy.PART - 1, safecopy.PART, safecopy.PART + 1, 3 * safecopy.PART + 77])
def test_sealing(tmp_path, size):
    key, plain = secrets.token_bytes(32), secrets.token_bytes(size)
    (tmp_path / "a").write_bytes(plain)
    row = seal(key, tmp_path / "a", tmp_path / "b", 1.8e9)
    assert row == safecopy.read_row(row) and row["size"] == (tmp_path / "b").stat().st_size
    unseal(key, row, tmp_path / "b", tmp_path / "c")
    assert (tmp_path / "c").read_bytes() == plain and (size < 20 or plain not in (tmp_path / "b").read_bytes())


def test_a_copy_that_somebody_changed(tmp_path):
    key = secrets.token_bytes(32)
    (tmp_path / "a").write_bytes(secrets.token_bytes(3 * safecopy.PART + 5))
    row, other = seal(key, tmp_path / "a", tmp_path / "b", 1.8e9), seal(key, tmp_path / "a", tmp_path / "b2", 1.8e9)
    whole, second = (tmp_path / "b").read_bytes(), (tmp_path / "b2").read_bytes()
    p = [whole[n * PIECE:(n + 1) * PIECE] for n in range(4)]
    tricks = {"a bit": (row, whole[:99] + bytes([whole[99] ^ 1]) + whole[100:]), "swapped": (row, p[1] + p[0] + p[2] + p[3]), "cut": (row, p[0] + p[1]), "cut and said so": ({**row, "count": 2, "size": 2 * PIECE}, p[0] + p[1]),
              "twice": (row, p[0] + p[0] + p[2] + p[3]), "from another copy": (row, p[0] + second[PIECE:2 * PIECE] + p[2] + p[3]), "as another copy": ({**row, "id": other["id"]}, whole),
              "newer than it is": ({**row, "made": row["made"] + 86400}, whole), "longer": (row, whole + b"x")}
    for name, (about, data) in tricks.items():
        (tmp_path / "bad").write_bytes(data)
        with pytest.raises(CheddarError, match="damaged"):
            unseal(key, about, tmp_path / "bad", tmp_path / "c")
        assert not (tmp_path / "c").exists(), name
    with pytest.raises(CheddarError, match="damaged"):
        unseal(secrets.token_bytes(32), row, tmp_path / "b", tmp_path / "c")


# -- over there


def test_a_copy_goes_over_and_cannot_be_read_there(two):
    a, b = two
    words = turned_on(a, b)
    copy = a.assistant.tools.safecopy
    assert a.say("Is my safe copy up to date?") == "The first one is on its way."
    copy.tick()
    assert copy.problem == "" and len(kept(b)) == 1
    there = b"".join(f.read_bytes() for f in (b.store.folder / "kept").rglob("*") if f.is_file())
    assert b"red folder" not in there and b"cheddar.db" not in there and read_key(a.store.folder).hex().encode() not in there and b"SQLite" not in there
    assert a.say("is my safe copy up to date") == f"Yes, the last one is from {safecopy.day(time.time())}, at Fame's."
    assert [r["name"] for r in b.assistant.tools.keeper.rows()] == ["Tsiv"]
    assert not copy.folder.exists() and words not in json.dumps([dict(r) for r in a.store.rows("SELECT * FROM state")])
    assert oct((a.store.folder / KEY_FILE).stat().st_mode & 0o777) == "0o600" or computer.sys.platform == "win32"


def test_weekly_and_only_the_newest_two(two):
    a, b = two
    turned_on(a, b)
    copy, now = a.assistant.tools.safecopy, [time.time()]
    copy.clock, idle = lambda: now[0], [None]
    a.assistant.hands.computer.idle = lambda: idle[0]
    copy.tick()
    made = [copy.row["last"]["id"]]
    now[0] += 6 * 86400
    copy.tick()
    assert copy.row["last"]["id"] == made[0]
    now[0] += 1.1 * 86400
    for idle[0] in (None, 5):
        copy.tick()
        assert copy.row["last"]["id"] == made[0]        # that isn't known, or somebody is busy at the computer
    a.is_quiet = True
    copy.tick()
    made.append(copy.row["last"]["id"])
    a.is_quiet = False
    now[0] += 9.5 * 86400       # too long to wait for a quiet moment
    a.is_playing = True
    copy.tick()
    assert copy.row["last"]["id"] == made[1]
    a.is_playing = False
    copy.tick()
    made.append(copy.row["last"]["id"])
    assert len(set(made)) == 3 and {f.name for f in kept(b)} == set(made[1:])
    now[0], idle[0] = now[0] + 7.1 * 86400, 900         # nobody has touched it for a while
    copy.tick()
    assert copy.row["last"]["id"] not in made


def test_it_goes_on_where_it_broke_off(two, monkeypatch):
    a, b = two
    (a.store.folder / "snapshots/20260102-101010-abcdef.jpg").write_bytes(b"\xff\xd8\xff" + secrets.token_bytes(6 * PIECE))
    turned_on(a, b)
    copy, sent, real = a.assistant.tools.safecopy, [], link_module.Sealed.send

    def send(self, kind, data):
        if kind == b"P":
            sent.append(len(data))
            if len(sent) == 4:
                self.connection.close()
        real(self, kind, data)
    monkeypatch.setattr(link_module.Sealed, "send", send)
    copy.tick()
    assert "broke off" in copy.problem and not kept(b) and copy.row["waiting"]
    soon(lambda: not b.assistant.tools.keeper.busy)
    before = len(sent)
    again = safecopy.SafeCopy(a.assistant, a.kit)       # after a restart
    assert not again.due()          # an hour has to pass
    again._set(tried=0)
    again.tick()
    assert again.problem == "" and len(kept(b)) == 1 and len(sent) - before == again.row["last"]["count"] - 3
    assert hashlib.sha256(kept(b)[0].read_bytes()).hexdigest() and again.row["last"]["size"] == kept(b)[0].stat().st_size


@pytest.mark.parametrize("change, why", [("switch off", "doesn't keep a safe copy for you yet"), ("too big", "only room for"), ("no room", "enough room"), ("ghost there", "later"), ("gone", "isn't answering"), ("old", "updated")])
def test_why_there_is_no_copy(two, monkeypatch, change, why):
    a, b = two
    turned_on(a, b)
    if change == "switch off":
        b.friends.link.set_sharing("Tsiv", keep=False)
    elif change == "too big":
        b.store.set_state("safe copy limit", 0)
    elif change == "no room":
        monkeypatch.setattr(safecopy, "SPARE", 1 << 60)
    elif change == "ghost there":
        b.store.ghost = True
    elif change == "gone":
        b.friends.stop()
    else:
        receive = b.friends.link._receive
        b.friends.link._receive = lambda path, *more: None if path == link_module.NEAR else receive(path, *more)
    copy = a.assistant.tools.safecopy
    a.say("make a safe copy")
    copy.tick()
    assert why in copy.problem and a.said == [copy.problem] and not kept(b)
    assert a.say("is my safe copy up to date") == copy.problem


def test_ghost_mode_sends_nothing(two):
    a, b = two
    turned_on(a, b)
    a.store.ghost = True
    a.assistant.tools.safecopy.wanted = True
    a.assistant.tools.safecopy.tick()
    assert not kept(b) and "ghost" in a.said[0].lower()


def test_the_words_have_to_be_written_down_first(two):
    a, b = two
    copy = a.assistant.tools.safecopy
    words = copy.begin(friend(a)["id"])
    with pytest.raises(CheddarError, match="paper"):
        copy.confirm(words[2], words[5])
    assert not copy.on and not (a.store.folder / KEY_FILE).exists()
    copy.tick()
    assert not kept(b)
    copy.confirm(f" {words[2].upper()} ", words[23])
    assert copy.on
    with pytest.raises(CheddarError, match="Start again"):
        copy.confirm(words[2], words[23])


# -- somebody with bad intentions


def ask(a, b, want, key, sign=None, **more):
    """What Fame's Cheddar says to a request with a proof by `sign`."""
    status, answer, wire = a.friends.link.open(friend(a)["id"], {"do": "safe copy", "want": want, "verifier": safecopy.verifier(key)})
    if wire is None:
        return status
    nonce = wire.told()["nonce"]
    claim = safecopy._claim(nonce, a.friends.link.me, friend(a)["id"], want)
    wire.tell(proof=(sign or (lambda c: safecopy.proof_key(key).sign(c).hex()))(claim), **more)
    return wire


def test_only_with_the_words(two, tmp_path):
    a, b = two
    turned_on(a, b)
    a.assistant.tools.safecopy.tick()
    key, row = read_key(a.store.folder), a.assistant.tools.safecopy.row["last"]
    m = Neighbour(tmp_path / "m")       # another friend of Fame's, who has seen the public half
    m.friends.link.accept(b.friends.link.invite("Fame")["code"], "Maria")
    signed = []
    wire = ask(a, b, "get", key, lambda claim: signed.append(safecopy.proof_key(key).sign(claim).hex()) or signed[0], id=row["id"], have=0)
    assert wire.told()["id"] == row["id"]
    for proof in (lambda c: "", lambda c: "00" * 64, lambda c: "x", lambda c: signed[0], lambda c: None, lambda c: safecopy.proof_key(bytes(32)).sign(c).hex()):
        for want in ("get", "list", "forget"):
            assert ask(m, b, want, key, proof, id=row["id"], have=0).told() == {"problem": "These aren't the right words."}
    assert ask(m, b, "list", secrets.token_bytes(32)).told()["copies"] == []
    assert ask(m, b, "put", key) == "not_shared" and len(kept(b)) == 1
    m.close()


@pytest.mark.parametrize("what", [{}, {"want": "put"}, {"want": "_put", "verifier": "0" * 64}, {"want": "list", "verifier": "../../x"}, {"want": "list", "verifier": "zz" * 32}, {"want": ["get"], "verifier": "0" * 64}])
def test_requests_that_make_no_sense(two, what):
    assert two[0].friends.link.open(friend(two[0])["id"], {"do": "safe copy", **what})[0] == "failed"


@pytest.mark.parametrize("row", [{"id": "../../../evil"}, {"id": "a" * 31 + "/"}, {"count": 0}, {"count": 10 ** 9}, {"size": 1 << 44}, {"size": -1}, {"made": "today"}, {"count": True}])
def test_rows_that_make_no_sense(two, row):
    a, b = two
    good = {"id": "a" * 32, "made": 1_800_000_000, "count": 1, "size": 100}
    before = sorted(b.store.folder.parent.rglob("*"))
    assert "problem" in ask(a, b, "put", secrets.token_bytes(32), **{**good, **row}).told()
    assert sorted(b.store.folder.parent.rglob("*")) == before


@pytest.mark.parametrize("trick", ["short", "long", "wrong sum", "out of order"])
def test_pieces_that_are_not_right(two, trick):
    a, b = two
    data = [secrets.token_bytes(PIECE), secrets.token_bytes(500)]
    wire = ask(a, b, "put", secrets.token_bytes(32), id="a" * 32, made=1_800_000_000, count=2, size=PIECE + 500)
    assert wire.told() == {"have": 0}
    try:
        for piece in {"short": [data[0][:-1], data[1]], "long": [data[0], data[1] + b"x"], "out of order": data[::-1]}.get(trick, data):
            wire.send(b"P", piece)
        wire.tell(sha256="0" * 64)
        assert "damaged" in wire.told()["problem"]
    except OSError:
        assert trick != "wrong sum"
    wire.close()
    soon(lambda: not b.assistant.tools.keeper.busy)
    assert not kept(b)


# -- keeping it for somebody


def test_what_the_keeper_can_do(two):
    a, b = two
    turned_on(a, b)
    a.assistant.tools.safecopy.tick()
    assert b.say("Stop keeping a safe copy for Tsiv.") == "Okay. Delete the copy that is here as well?" and not friend(b)["share"]["keep"]
    assert b.say("no") == "Okay, it stays." and kept(b)
    assert b.say("Keep a safe copy for Tsiv.") == "Okay, up to 1000 megabytes. I can't read what is in it." and friend(b)["share"]["keep"]
    b.say("stop keeping a safe copy for Tsiv")
    assert b.say("yes") == "Deleted." and not kept(b) and not b.assistant.tools.keeper.rows()


def test_stopping_deletes_it_over_there(two):
    a, b = two
    turned_on(a, b)
    copy = a.assistant.tools.safecopy
    copy.tick()
    b.friends.stop()
    copy.stop_keeping()
    copy.tick()
    assert kept(b) and copy.row["forget"] and not copy.on       # tried again until it works
    b.friends.start()
    b.friends.link.near(friend(b)["id"], {"do": "here"})
    copy.tick()
    assert not kept(b) and copy.row == {} and not (a.store.folder / KEY_FILE).exists()


def test_forget_everything(two):
    a, b = two
    turned_on(a, b)

    a.assistant.tools.safecopy.tick()
    a.say("forget everything")
    a.say("yes, forget everything")
    a.assistant.tools.safecopy.tick()
    assert not kept(b) and not a.assistant.tools.safecopy.on


# -- bringing it back


def test_on_a_new_computer(two, tmp_path, monkeypatch):
    """Everything is gone but the paper. A new Cheddar with a new link, on the same Fame."""
    a, b = two
    words = turned_on(a, b)
    a.assistant.tools.safecopy.tick()
    a.close()
    c = Neighbour(tmp_path / "c")
    c.name = "Tsiv again"
    c.friends.link.accept(b.friends.link.invite("Fame")["code"], "Tsiv again")
    (c.store.folder / "claude-key").write_text("NEW-KEY")
    (c.store.folder / "settings.json").write_text('{"room": "office"}')
    c.store.set_state("spotify", {"refresh": "NEW"})
    copy, number = c.assistant.tools.safecopy, friend(c)["id"]
    assert "Tools page" in c.say("bring back my memory") and c.shown == ["tools"]
    with pytest.raises(CheddarError, match="no copy for these words"):
        copy.look(number, " ".join(recoverywords.write(secrets.token_bytes(32))))
    again = []
    c.assistant.updates = SimpleNamespace(kept=True, again=lambda: again.append(1))
    copy.bring_back(number, words)
    soon(lambda: again or copy.problem)
    assert copy.problem == ""
    me = c.friends.link.me
    c.close()
    assert keeper._do(c.store.folder, update.take_job(c.store.folder)) is None      # what the other process does then
    assert "My memory is back, as it was on" in update.told(c.store.folder)
    assert (c.store.folder / "snapshots/20260101-101010-abcdef.jpg").is_file()
    store = Store(c.store.folder)
    assert "red folder" in str([dict(r) for r in store.rows("SELECT * FROM facts")]) + str([dict(r) for r in store.stash_items()])
    assert store.get_state("city") == "Αθήνα" and store.get_state("spotify") == {"refresh": "NEW"} and store.get_state("link_me") == me
    assert (c.store.folder / "claude-key").read_text() == "NEW-KEY" and "office" in (c.store.folder / "settings.json").read_text()
    assert read_key(c.store.folder) == recoverywords.read(words)
    assert store.get_state("safe copy")["friend"] == number         # and it goes on from here
    assert not list(tmp_path.rglob("safe copy/*"))
    store.close()


def test_a_damaged_copy_changes_nothing(two, monkeypatch):
    a, b = two
    words = turned_on(a, b)
    copy = a.assistant.tools.safecopy
    copy.tick()
    file = kept(b)[0]
    data = bytearray(file.read_bytes())
    data[len(data) // 2] ^= 1
    file.write_bytes(data)
    again = []
    a.assistant.updates = SimpleNamespace(kept=True, again=lambda: again.append(1))
    copy.bring_back(friend(a)["id"], words)
    soon(lambda: copy.problem)
    assert "damaged" in copy.problem and not again and update.take_job(a.store.folder) == {}


@pytest.mark.parametrize("copies", [5, "abc", {"id": 1}, [5, None, {"id": "x"}], None])
def test_a_list_that_makes_no_sense(two, monkeypatch, copies):
    a, b = two
    words = turned_on(a, b)
    monkeypatch.setattr(b.assistant.tools.keeper, "_list", lambda friend, place, given, wire: wire.tell(copies=copies))
    with pytest.raises(CheddarError, match="has no copy for these words"):
        a.assistant.tools.safecopy.look(friend(a)["id"], words)


def test_only_the_copy_that_was_chosen(two):
    a, b = two
    words = turned_on(a, b)
    a.assistant.tools.safecopy.copy()
    with pytest.raises(CheddarError, match="isn't there any more"):
        a.assistant.tools.safecopy.bring_back(friend(a)["id"], words, "0" * 32)
    assert not a.assistant.tools.safecopy.doing


def test_without_a_keeper_it_says_what_to_do(two):
    a, b = two
    words = turned_on(a, b)
    copy = a.assistant.tools.safecopy
    copy.tick()
    copy.bring_back(friend(a)["id"], words)
    said = soon(lambda: next((n for n in a.noted if "cheddar restore" in n), None))
    file = re.search(r'"(.+)"', said)[1]
    assert zipfile.is_zipfile(file)
    shutil.copy(file, a.store.folder.parent / "x.zip")
    a.close()
    old = computer.restore(a.store.folder, a.store.folder.parent / "x.zip")
    assert old and (a.store.folder / KEY_FILE).is_file() and (a.store.folder / "claude-key").read_text() == "CLAUDE-SECRET"
    db = sqlite3.connect(a.store.folder / "cheddar.db")
    assert "SPOTIFY-SECRET" in db.execute("SELECT value FROM state WHERE key = 'spotify'").fetchone()[0]
    db.close()


def test_the_friends_copies_survive_a_restore(two):
    a, b = two
    turned_on(a, b)
    a.assistant.tools.safecopy.tick()
    made = computer.backup(b.store.folder, b.store.folder.parent / "b.zip")
    b.close()
    computer.restore(b.store.folder, made)
    assert kept(b)


# -- by voice


@pytest.mark.parametrize("words", ["make a copy of the key", "is the copy ready", "bring back the drill", "keep a copy of the receipt", "do you have a copy", "save a copy for Maria", "refresh my memory", "restore the window", "copy that",
                                   "keep it safe for me", "is my car safe"])
def test_sentences_about_something_else(two, words):
    from cheddar import nearby
    from cheddar.commands import normalise
    names = ("_copy_date", "_copy_now", "_copy_where", "_keep_for", "_bring_back")
    assert not any(p.fullmatch(normalise(words)) and f(two[0].assistant, None, **p.fullmatch(normalise(words)).groupdict()) for p, f in nearby.EARLY if f.__name__ in names)


def test_by_voice(two):
    from cheddar.commands import Voice
    a, b = two
    assert a.say("Do I have a safe copy?") == "There is no safe copy yet. You can start one on my Tools page."
    assert "words to write down first" in a.say("Keep my safe copy at Fame's.") and a.shown == ["tools"]
    a.store.enroll("Tsiv", "bypass", np.ones(192, np.float32))
    stranger = Voice(np.ones(192, np.float32), "", "")
    for words in ("is my safe copy up to date", "make a safe copy", "keep a safe copy for Fame", "bring back my memory", "keep my safe copy at Fame's"):
        assert "recognise" in a.say(words, stranger) or "only" in a.say(words, stranger)
    assert not friend(a)["share"]["keep"] and io
