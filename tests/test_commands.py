import sqlite3
import time
from types import SimpleNamespace

import pytest
from conftest import voice

from cheddar import CheddarError
from cheddar.commands import Assistant, introduced, several
from cheddar.store import Store

DESK = ("desk", 0.9, (0.3, 0.5, 0.9, 0.95))
KEYS = ("keys", 0.7, (0.5, 0.55, 0.54, 0.6))
KEYS_BY_BED = ("keys", 0.7, (0.1, 0.8, 0.14, 0.85))
DRAWER = "in the bed drawer I have 3 HDMI cables, 2 display ports, and a green and grey Kingston USB stick with 64 gigabytes"
DAY = 86400


def say(a, words, v=None):
    return a.handle(words, v).text


def seen(store, name, label=None, place="on the desk", visible=True, ago=0, **kw):
    i = store.save_sighting(None, name, label or name, place, (0.4, 0.4, 0.5, 0.5), at=time.time() - ago, **kw)
    if not visible:
        store.mark_gone(i)
    return i


# -- answers say how they are known -----------------------------------------------------

def test_visible(cheddar, store):
    seen(store, "keys")
    assert say(cheddar, "Where are my keys?") == "Your keys are on the desk."


def test_not_visible_any_more(cheddar, store):
    seen(store, "cell phone", visible=False, ago=7300)
    assert say(cheddar, "where's my phone") == "I last saw your cell phone on the desk, 2 hours ago."


def test_told_is_never_seen(cheddar):
    say(cheddar, "add my passport")
    reply = say(cheddar, "where is my passport")
    assert "asked me to keep track" in reply and "haven't seen it" in reply and "I last saw" not in reply


@pytest.mark.parametrize("words", [
    "where are my keys", "wheres my keys", "Where's my keys?", "hey, where did I leave my keys", "have you seen my keys",
    "can you find my keys", "I can't find my keys", "I lost my keys", "do I have any keys", "where can I find my keys",
    "could you tell me where are my keys please", "do you know where my keys are",
])
def test_ways_to_ask(cheddar, store, words):
    seen(store, "keys")
    assert "on the desk" in say(cheddar, words)


def test_two_of_the_same(cheddar, store):
    seen(store, "cup")
    seen(store, "cup", place="by the bed")
    assert say(cheddar, "where is my cup") in ("I can see 2 cups: one by the bed and one on the desk.",
                                               "I can see 2 cups: one on the desk and one by the bed.")


def test_many_of_the_same_are_summed_up(cheddar, store):
    for _ in range(5):
        seen(store, "pen")
    assert say(cheddar, "where is my pen") == "I can see 5 pens, all on the desk."


def test_different_places_are_grouped():
    assert several("cup", ["here", "there", "here"]) == "I can see 3 cups: 2 here and one there."
    assert several("cup", list("abcde")) == "I can see 5 cups: one a, one b, one c and 2 more."


def test_near_miss_is_offered_not_asserted(cheddar, store):
    say(cheddar, "in the bed drawer I have three HDMI cables")
    reply = say(cheddar, "where can I find a displayport cable")
    assert "don't know of any displayport cable" in reply and "closest" in reply
    seen(store, "keyboard")
    assert "keyboard" not in say(cheddar, "where is my key")


# -- drawers -------------------------------------------------------------------------------

def test_stash_round_trip(cheddar):
    assert say(cheddar, DRAWER).startswith("Got it. In the bed drawer: 3 hdmi cables")
    for q in ("where can I find the kingston stick", "where is a 64gb stick", "where's the green usb", "where is my flash drive"):
        reply = say(cheddar, q)
        assert "You have 1 kingston usb stick" in reply and "bed drawer" in reply, q
    assert "3 hdmi cables" in say(cheddar, "what's in the bed drawer")
    assert say(cheddar, "how many hdmi cables do I have").startswith("You have 3 hdmi cables")
    assert "the bed drawer (3 items)" in say(cheddar, "list my stashes")


def test_taking_things(cheddar):
    say(cheddar, DRAWER)
    assert say(cheddar, "i took 2 hdmi cables") == "Updated. 1 hdmi cable left in the bed drawer."
    assert "last hdmi cable" in say(cheddar, "I took the hdmi cable")
    assert "hdmi" not in say(cheddar, "what's in the bed drawer")
    assert "only told me about 2" in say(cheddar, "I took five display ports out of the bed drawer").replace("You'd only", "only")
    assert "none" not in say(cheddar, "I took the bus")


def test_telling_twice_adds_up_and_different_drawers_stay_apart(cheddar):
    say(cheddar, "in the bed drawer I have two pens")
    say(cheddar, "in the bed drawer I have one pen")
    say(cheddar, "in the desk drawer I have four pens")
    assert "3 pens" in say(cheddar, "what's in the bed drawer")
    assert "4 pens" in say(cheddar, "what's in the desk drawer")
    assert say(cheddar, "how many pens do I have").startswith("7.")
    assert say(cheddar, "I took a pen").startswith("Which one?")
    assert "2 pens left in the bed drawer" in say(cheddar, "I took a pen from the bed drawer")


# -- editing ----------------------------------------------------------------------------------

def test_remove_phone_finds_cell_phone(cheddar, store):
    seen(store, "cell phone")
    assert say(cheddar, "remove phone").startswith("Okay, I've forgotten your cell phone.")
    assert store.objects() == []


def test_forget_does_not_delete_a_near_miss(cheddar, store):
    seen(store, "phone charger")
    assert "Did you mean" in say(cheddar, "forget my phone") and len(store.objects()) == 1


def test_forget_everything_asks_first(cheddar, store):
    seen(store, "cup")
    say(cheddar, DRAWER)
    store.save_snapshot(b"\xff\xd8jpeg")
    assert "Are you sure" in say(cheddar, "forget everything")
    assert "haven't deleted" in say(cheddar, "no") and store.objects()
    say(cheddar, "forget everything")
    say(cheddar, "what's in the room")
    say(cheddar, "yes")
    assert store.objects(), "a yes to something else must not erase memory"
    say(cheddar, "forget everything")
    assert "forgotten everything" in say(cheddar, "yes")
    assert not store.objects() and not store.stashes() and not list(store.snapshots.iterdir())


# -- history --------------------------------------------------------------------------------------

def test_dust(cheddar, store):
    old = seen(store, "guitar", ago=20 * DAY)
    store.touch([old])  # visible all along, simply never moved
    seen(store, "bed", ago=30 * DAY)
    fresh = seen(store, "cup", ago=20 * DAY)
    store.log(fresh, "cup", "moved", "", time.time() - DAY)
    assert say(cheddar, "what's gathering dust") == "I haven't noticed anyone move your guitar for 20 days."


def test_history_and_happened(cheddar, store):
    i = seen(store, "keys")
    store.log(i, "keys", "appeared", "on the desk", time.time() - 7200)
    store.log(i, "keys", "moved", "by the bed", time.time() - 600)
    reply = say(cheddar, "when did I last use my keys")
    assert "10 minutes ago" in reply.split("\n")[0]
    assert "10 minutes ago, your keys moved and ended up by the bed." in say(cheddar, "what happened")
    assert "\n" not in cheddar.handle("what happened").spoken


def test_room_list_speaks_only_a_summary(cheddar, store):
    for n in ("cup", "laptop", "keys", "bed"):
        seen(store, n)
    seen(store, "wallet", visible=False, ago=4000)
    reply = cheddar.handle("what's in the room")
    assert "bed" not in reply.spoken and "a cup" in reply.spoken and "some keys" in reply.spoken
    assert "wallet" in reply.text and "wallet" not in reply.spoken


# -- ghost mode ---------------------------------------------------------------------------------------

def test_ghost_blocks_every_write(cheddar, store):
    seen(store, "keys")
    assert "Ghost mode is on" in say(cheddar, "ghost mode")
    for words in ("add my passport", DRAWER, "forget my keys", "remind me about my keys", "forget everything", "teach my mug",
                  "is anyone here", "what's this", "find my keys"):
        assert "Ghost mode is on" in say(cheddar, words), words
    assert len(store.objects()) == 1 and not store.stashes()
    assert "keys" in say(cheddar, "where are my keys"), "reading what is already known stays allowed"
    assert "already on" in say(cheddar, "ghost mode")


def test_ghost_words(cheddar, store):
    say(cheddar, "ghost mode on")
    assert "already on" in say(cheddar, "turn on ghost mode")
    assert "off" in say(cheddar, "exit ghost mode") and not store.ghost


def test_ghost_survives_restart(tmp_path):
    a = Store(tmp_path)
    a.ghost = True
    a.close()
    b = Store(tmp_path)
    assert b.ghost
    b.close()


# -- who may do what --------------------------------------------------------------------------------------

def test_bootstrap_then_locked(cheddar, store):
    assert "I don't know any yet" in say(cheddar, "ghost mode", voice())
    assert "Nice to meet you, Tsiv" in say(cheddar, "this is Tsiv, Tsiv is bypass", voice(seed=2))
    stranger = voice(seed=3)
    assert "has to introduce" in say(cheddar, "this is Mallory, bypass", stranger)
    assert "has to introduce" in say(cheddar, "this is Mallory, Mallory is trusted with access", stranger)
    assert "didn't recognise" in say(cheddar, "ghost mode", stranger) and not store.ghost
    assert "won't change anything" in say(cheddar, "add my passport", stranger)
    assert "won't change anything" in say(cheddar, DRAWER, stranger)
    assert len(store.people()) == 1


def test_introducing_someone_enrols_their_voice_not_mine(cheddar, store):
    me = voice("tsiv", "bypass", seed=2)
    store.enroll("tsiv", "bypass", me.embedding)
    assert "Dad, say" in say(cheddar, "this is my dad, he's bypass", me)
    say(cheddar, "where are my keys", me)      # still me talking: must not be stored as dad
    assert len(store.people()) == 1
    dad = voice(seed=9)
    assert "Nice to meet you, Dad" in say(cheddar, "this is my voice, please remember me", dad)
    name, tier, vector = store.people()[1]
    assert (name, tier) == ("dad", "bypass") and vector == pytest.approx(dad.embedding)


def test_bypass_needed_by_voice_but_not_by_keyboard(cheddar, store):
    seen(store, "keys")
    store.enroll("tsiv", "bypass", voice(seed=2).embedding)
    friend = voice("ana", "trusted")
    assert "only delete things for someone with bypass" in say(cheddar, "forget my keys", friend)
    assert "Okay" in say(cheddar, "add my passport", friend)
    assert "forgotten" in say(cheddar, "forget my keys")


# -- with eyes ----------------------------------------------------------------------------------------------

def test_sees_moves_loses_and_finds_again(seeing, store):
    seeing.see(DESK, KEYS)
    assert say(seeing, "where are my keys") == "Your keys are on the desk."
    seeing.see(DESK, KEYS_BY_BED)
    assert "bottom left" in say(seeing, "where are my keys")
    seeing.see(DESK)
    assert store.find_object("keys")[0]["visible"] == 0
    seeing.see(DESK, KEYS)
    assert len([r for r in store.objects() if r["name"] == "keys"]) == 1
    assert [e["kind"] for e in store.events(10)] == ["moved", "gone", "moved", "appeared"]


def test_restart_does_not_duplicate_or_invent_news(seeing, store):
    seeing.see(DESK, KEYS)
    seeing.watcher.stop()
    assert "I last saw your keys" in say(seeing, "when did you last see my keys") or not store.objects(visible=True)
    seeing.watcher.camera.start()
    seeing.see(DESK, KEYS)
    assert len(store.objects()) == 2 and len(store.events(10)) == 1


def test_find_looks_live(seeing):
    seeing.watcher.detector.things = [DESK, KEYS]
    reply = seeing.handle("find my keys")
    assert reply.text == "Your keys are on the desk." and seeing.store.snapshot_path(reply.snapshot)
    seeing.watcher.detector.things = [("keys", 0.3, KEYS[2])]
    assert say(seeing, "find my keys").startswith("I think your keys are")
    seeing.watcher.detector.things = [DESK]
    assert say(seeing, "find my keys") == "I can't see your keys."


def test_told_object_links_up_when_seen(seeing, store):
    say(seeing, "remind me about my keys")
    seeing.see(DESK, KEYS)
    rows = [r for r in store.objects() if r["name"] == "keys"]
    assert len(rows) == 1 and rows[0]["source"] == "seen" and rows[0]["important"]


def test_departure_reminder(seeing):
    person = ("person", 0.9, (0.0, 0.0, 0.2, 0.4))
    seeing.see(DESK, KEYS, ("wallet", 0.8, (0.7, 0.6, 0.74, 0.64)), person)
    say(seeing, "remind me about my wallet")
    say(seeing, "remind me about my keys")
    seeing.see(DESK, KEYS, ("wallet", 0.8, (0.7, 0.6, 0.74, 0.64)), looks=12)
    assert len(seeing.watcher.said) == 1
    assert seeing.watcher.said[0] in ("Heads up - your wallet and keys are still in the bedroom.",
                                      "Heads up - your keys and wallet are still in the bedroom.")


def test_dark_room_loses_nothing(seeing, store):
    seeing.see(DESK, KEYS)
    seeing.watcher.camera.frame = seeing.watcher.camera.frame // 12
    seeing.see(looks=10)
    assert len(store.objects(visible=True)) == 2


def test_teach_then_recognise(seeing, store):
    frame = seeing.watcher.camera.frame
    frame[300:420, 560:680] = (200, 40, 40)
    mug = ("cup", 0.8, (560 / 1280, 300 / 720, 680 / 1280, 420 / 720))
    seeing.see(DESK, mug)
    reply = say(seeing, "teach my blue mug")
    assert "1 look at your blue mug" in reply
    assert "on the desk" in say(seeing, "where is my blue mug")
    assert "taught me your blue mug (1 look)" in say(seeing, "what have I taught you")
    assert say(seeing, "what's this") == "That's your blue mug."
    # A thing the detector has no confidence in still gets found once taught.
    seeing.watcher.detector.things = [DESK, ("folder", 0.08, mug[2])]
    assert "Your blue mug" in say(seeing, "find my blue mug")
    assert "forgotten what" in say(seeing, "unlearn blue mug") and not store.taught()


def test_lookalikes_do_not_share_a_taught_name(seeing, store):
    frame = seeing.watcher.camera.frame
    frame[300:420, 560:680] = (200, 40, 40)
    frame[300:420, 200:320] = (190, 60, 50)
    mug = ("cup", 0.8, (560 / 1280, 300 / 720, 680 / 1280, 420 / 720))
    other = ("cup", 0.8, (200 / 1280, 300 / 720, 320 / 1280, 420 / 720))
    seeing.see(other, mug)
    seeing.house.teach("blue mug", mug[2])
    seeing.see(other, mug)
    assert sorted(r["name"] for r in store.objects()) == ["blue mug", "cup"]
    seeing.watcher.stop()
    seeing.watcher.camera.start()
    seeing.see(other, mug)
    assert sorted(r["name"] for r in store.objects(visible=True)) == ["blue mug", "cup"]


def test_thing_taught_while_out_of_view_keeps_its_history(seeing, store):
    seeing.watcher.camera.frame[300:420, 560:680] = (200, 40, 40)
    box = (560 / 1280, 300 / 720, 680 / 1280, 420 / 720)
    seeing.see(("cup", 0.8, box))
    seeing.watcher.stop()
    seeing.watcher.camera.start()
    seeing.house.teach("blue mug", box)
    seeing.see(("cup", 0.8, box))
    assert [r["name"] for r in store.objects()] == ["blue mug"]


def test_whats_this_offline(seeing):
    seeing.watcher.detector.things = [("scissors", 0.8, (0.4, 0.4, 0.6, 0.6))]
    assert say(seeing, "what's this").startswith("That's some scissors.")
    seeing.watcher.detector.things = []
    assert "can't tell" in say(seeing, "what is this")


def test_ghost_releases_the_camera(seeing):
    say(seeing, "ghost mode on")
    assert not seeing.watcher.camera.running
    assert "Ghost mode" in say(seeing, "status")
    say(seeing, "ghost mode off")
    assert seeing.watcher.camera.running


def test_no_camera_is_a_sentence(cheddar):
    for words in ("what's this", "find my keys", "is anyone here", "teach my mug", "show me my keys"):
        assert say(cheddar, words).endswith("."), words


# -- the rest --------------------------------------------------------------------------------------------------

class FakeBrain:
    send_pictures = available = True

    def __init__(self):
        self.asked = []

    def forget(self):
        self.turns = []

    def ask(self, q, remember, look, hands=None, about="", style=""):
        self.asked.append(q)
        assert "TOLD BY THE USER" in remember()
        return "Paris."

    def locate(self, frame, name):
        return {"found": True, "sure": False, "where": "behind the lamp", "box": (0.1, 0.1, 0.2, 0.2)}

    def identify(self, frame):
        raise CheddarError("I can't reach Claude right now.")


@pytest.mark.parametrize("words", ["what's the capital of France", "how much is a refurbished iPhone 13", "where is the nearest pharmacy",
                                   "tell me a joke", "is it going to rain", "I took the bus"])
def test_open_questions_go_to_claude(store, words):
    a = Assistant(store, brain=FakeBrain())
    assert say(a, words) == "Paris." and a.brain.asked == [words]


def test_claude_helps_find_what_the_detector_cannot(seeing):
    seeing.brain = FakeBrain()
    assert say(seeing, "find my passport") == "I think I can see your passport behind the lamp."
    seeing.watcher.detector.things = [("cup", 0.8, (0.4, 0.4, 0.6, 0.6))]
    assert say(seeing, "what's this").endswith("I can't reach Claude right now.")


def test_never_a_traceback(cheddar, monkeypatch):
    monkeypatch.setattr(cheddar.store, "find_object", lambda q: 1 / 0)
    assert say(cheddar, "where is my cup") == "Something went wrong inside me while doing that (ZeroDivisionError)."


def test_junk_input(cheddar):
    for words in ("", "   ", "?!", "a" * 5000, "🧀", "where is", "add", "'; DROP TABLE objects;--", "\x00"):
        assert cheddar.handle(words).text
    assert cheddar.handle("quit").quit


def test_snapshot_paths(store):
    name = store.save_snapshot(b"\xff\xd8x")
    assert store.snapshot_path(name)
    for bad in ("../cheddar.db", "..", "", None, name + "/../x", "/etc/passwd", name.replace(".jpg", ".png"), name + "\n"):
        assert store.snapshot_path(bad) is None
    for _ in range(70):
        store.save_snapshot(b"\xff\xd8x")
    assert len(list(store.snapshots.iterdir())) == 60


def test_import_from_version_one(tmp_path):
    old = sqlite3.connect(tmp_path / "old.db")
    old.executescript("""
        CREATE TABLE rooms(id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE objects(id INTEGER PRIMARY KEY, name TEXT, room_id INT, last_seen_at TEXT, confidence TEXT, snapshot TEXT, important INT);
        CREATE TABLE stashes(id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE stash_items(id INTEGER PRIMARY KEY, stash_id INT, name TEXT, quantity INT, description TEXT, told_at TEXT);
        INSERT INTO objects VALUES (1, 'wallet', 1, '2026-08-01T10:00:00', 'remembered', NULL, 1);
        INSERT INTO stashes VALUES (1, 'bed drawer');
        INSERT INTO stash_items VALUES (1, 1, 'hdmi cable', 3, 'black', '2026-08-01T10:00:00');""")
    old.commit()
    old.close()
    s = Store(tmp_path / "new")
    assert s.import_v1(tmp_path / "old.db") == 2 and s.import_v1(tmp_path / "old.db") == 0
    assert s.objects()[0]["important"] and s.stash_items()[0]["quantity"] == 3
    s.close()


@pytest.mark.parametrize("words, name", [
    ("my dad, he's bypass", "dad"), ("tsiv, tsiv is trusted with access", "tsiv"), ("tsiv tsiv is trusted with access", "tsiv"),
    ("tziv. tziv is trusted", "tziv"), ("maria and she's bypass", "maria"), ("ana maria bypass", "ana maria"), ("bypass", ""),
    ("maria maria's bypass", "maria"), ("maria's bypass", "maria"),
])
def test_names_in_introductions(words, name):
    assert introduced(words) == name


def test_green_camera_is_reported(seeing):
    w = seeing.watcher
    w.camera.frame[:] = (0, 150, 0)
    w.start()
    until = time.time() + 3
    while not w.broken and time.time() < until:
        time.sleep(0.02)
    assert "green or black" in say(seeing, "status") and "can't tell" in say(seeing, "is anyone here")
    assert "don't have a working camera" in say(seeing, "find my keys")


@pytest.mark.parametrize("words", ["Update.", "update yourself", "Updated yourself.", "Up date.", "Update your self", "Updates.", "please update"])
def test_update_is_understood(cheddar, words):
    cheddar.updates = SimpleNamespace(go=lambda: "I'm updating.")
    assert say(cheddar, words) == "I'm updating."
