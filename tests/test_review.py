"""Things an independent review caught, kept so that they stay fixed."""

import threading
import time

import numpy as np
import pytest
from conftest import voice
from test_commands import DESK, KEYS, FakeBrain, say, seen

from cheddar import CheddarError, text
from cheddar.camera import Camera
from cheddar.commands import Assistant

ME = voice("tsiv", "bypass", seed=2)


# -- ghost mode -------------------------------------------------------------------------------

@pytest.mark.parametrize("words", ["activate ghost mode", "go into ghost mode", "enable privacy mode", "go ghost", "ghost mode",
                                   "enter ghost mode", "please turn on ghost mode now"])
def test_asking_for_ghost_mode_never_turns_it_off(cheddar, store, words):
    for _ in range(2):
        say(cheddar, words)
        assert store.ghost


@pytest.mark.parametrize("words", ["ghost mode off", "turn off ghost mode", "stop ghost mode", "disable privacy mode",
                                   "turn ghost mode off"])
def test_ways_to_leave_ghost_mode(cheddar, store, words):
    store.ghost = True
    say(cheddar, words)
    assert not store.ghost


def test_no_picture_leaves_once_ghost_mode_is_on(store):
    from test_brain import FRAME, Server

    import cheddar.brain as brain
    server = Server()
    b = brain.Brain(store, client=object())
    store.ghost = True
    for ask in (lambda: b.identify(FRAME), lambda: b.locate(FRAME, "keys")):
        with pytest.raises(CheddarError, match="[Gg]host mode"):
            ask()
    assert server.requests == []


def test_ghost_mode_during_a_look_is_a_sentence(seeing):
    seeing.brain = FakeBrain()
    real = seeing.watcher.careful_look

    def look():
        out = real()
        seeing.store.ghost = True
        seeing.watcher.camera.stop()
        return out
    seeing.watcher.careful_look = look
    assert "Something went wrong" not in say(seeing, "find my passport")


# -- people ----------------------------------------------------------------------------------------

def test_only_someone_who_says_so_is_enrolled(cheddar, store):
    store.enroll("tsiv", "bypass", ME.embedding)
    say(cheddar, "this is Maria, she's bypass", ME)
    say(cheddar, "what time is it", voice(seed=7))
    assert len(store.people()) == 1
    assert "Nice to meet you, Maria" in say(cheddar, "this is my voice, please remember me", voice(seed=8))


def test_strangers_cannot_introduce_themselves_once_someone_is_known(cheddar, store):
    store.enroll("ana", "trusted", voice(seed=5).embedding)
    say(cheddar, "this is Eve, Eve is bypass", voice(seed=6))
    assert len(store.people()) == 1
    say(cheddar, "this is Ana, Ana is bypass", voice("ana", "trusted", seed=5))
    assert store.people()[0][:2] == ("ana", "bypass")


def test_changing_what_someone_may_do(cheddar, store):
    store.enroll("tsiv", "bypass", ME.embedding)
    store.enroll("maria", "trusted", voice(seed=8).embedding)
    say(cheddar, "Maria is bypass", voice("maria", "trusted", seed=8))
    assert store.people()[1][1] == "trusted"
    say(cheddar, "Maria is bypass", ME)
    assert {n: t for n, t, _ in store.people()} == {"tsiv": "bypass", "maria": "bypass"}
    assert "Paris" in say(Assistant(store, brain=FakeBrain()), "what is bypass", ME)


def test_short_yes_is_asked_again_not_refused(cheddar, store):
    store.enroll("tsiv", "bypass", ME.embedding)
    seen(store, "cup")
    say(cheddar, "forget everything", ME)
    short = voice()
    short.embedding = None
    assert "too short" in say(cheddar, "yes", short) and store.objects()
    assert "forgotten everything" in say(cheddar, "yes, forget everything you know", ME) and not store.objects()


def test_unlearn_needs_bypass(cheddar, store):
    store.teach("blue mug", np.ones(3))
    say(cheddar, "unlearn blue mug", voice())
    assert store.taught()


# -- forgetting ----------------------------------------------------------------------------------------

def test_forgetting_something_somewhere_keeps_the_place(cheddar, store):
    seen(store, "desk")
    seen(store, "shelf")
    seen(store, "keys")
    say(cheddar, "in the bed drawer I have an HDMI cable")
    assert "your keys" in say(cheddar, "remove the keys from the desk")
    say(cheddar, "forget the hdmi cable in the drawer")
    assert sorted(r["name"] for r in store.objects()) == ["desk", "shelf"] and not store.stash_items()


def test_forgetting_names_the_wrong_place(cheddar, store):
    seen(store, "keys")
    say(cheddar, "forget the keys in the kitchen")
    assert len(store.objects()) == 1


def test_question_with_a_place(cheddar, store):
    seen(store, "desk", place="next to the keys")
    seen(store, "keys")
    assert say(cheddar, "where are the keys on the desk").startswith("Your keys are on the desk")


def test_forgetting_one_of_two(cheddar, store):
    seen(store, "cup")
    seen(store, "cup", place="by the bed")
    assert "2 cups" in say(cheddar, "forget my cup") and len(store.objects()) == 2
    say(cheddar, "forget the cup by the bed")
    assert [r["place"] for r in store.objects()] == ["on the desk"]
    seen(store, "cup")
    say(cheddar, "forget all my cups")
    assert not store.objects()


def test_forgotten_means_gone_from_the_disk(seeing, store):
    name = store.save_snapshot(b"\xff\xd8wallet")
    i = seen(store, "zebrawallet", snapshot=name)
    store.save_snapshot(b"\xff\xd8an older picture of it")
    store.log(i, "zebrawallet", "appeared", "on the desk")
    store.teach("zebrawallet", np.ones(3))
    seeing.brain = FakeBrain()
    seeing.brain.turns = [(time.time(), "where is my zebrawallet", "on the desk")]
    say(seeing, "forget my zebrawallet")
    assert not store.taught() and not store.events() and not list(store.snapshots.iterdir()) and not seeing.brain.turns
    for file in store.folder.glob("cheddar.db*"):
        assert b"zebrawallet" not in file.read_bytes(), file.name


def test_forget_everything_is_gone_from_the_disk(cheddar, store):
    for _ in range(50):
        store.log(seen(store, "zebracup"), "zebracup", "appeared", "on the desk")
    say(cheddar, "forget everything")
    say(cheddar, "yes")
    for file in store.folder.glob("cheddar.db*"):
        assert b"zebracup" not in file.read_bytes(), file.name


def test_forget_everything_waits_for_a_look_to_finish(seeing, store):
    seeing.see(DESK, KEYS, looks=2)  # so that the next look is the one that records them
    started, real = threading.Event(), seeing.watcher.world.update

    def slow(*a):
        events = real(*a)
        started.set()
        time.sleep(0.4)
        return events
    seeing.watcher.world.update = slow
    look = threading.Thread(target=seeing.watcher.look, args=(seeing.watcher.camera.frame, True))
    look.start()
    started.wait()
    say(seeing, "forget everything")
    say(seeing, "yes")
    look.join()
    assert not store.objects() and not store.events()


# -- wrong but confident -------------------------------------------------------------------------------------

def test_old_sightings_are_not_in_view(cheddar, store):
    seen(store, "cup", ago=36000)
    seen(store, "cup", ago=36000)
    for words in ("where is my cup", "how many cups do I have", "what's on the desk", "what can you see"):
        assert "I can see 2" not in say(cheddar, words) and "on the desk. I can see" not in say(cheddar, words), words
    assert "in view now" not in cheddar.memory_text().replace("not in view now", "")


def test_being_seen_again_repairs_the_flag(seeing, store):
    seeing.see(DESK, KEYS)
    store.nothing_visible()  # what a second Cheddar process does when it starts
    seeing.see(DESK, KEYS)
    assert len(store.objects(visible=True)) == 2


def test_a_phone_charger_is_not_a_phone(cheddar, store):
    say(cheddar, "in the bed drawer I have a phone charger")
    assert "don't know of any phone" in say(cheddar, "where is my phone")
    say(cheddar, "forget my phone")
    say(cheddar, "I took my phone")
    assert len(store.stash_items()) == 1
    assert "You have 1 phone charger" in say(cheddar, "where is my phone charger")


@pytest.mark.parametrize("words", [
    "there are no batteries in the bed drawer", "there's nothing in the bed drawer", "there's someone at the door",
    "on Monday I have a dentist appointment", "I have a meeting at 5", "I have an appointment at 5 pm", "I have work on friday",
])
def test_not_inventory(cheddar, store, words):
    say(cheddar, words)
    assert not store.stash_items()


def test_adding_to_a_drawer_says_the_total(cheddar):
    say(cheddar, "in the bed drawer I have 3 hdmi cables")
    assert "6 hdmi cables" in say(cheddar, "in the bed drawer I have 3 hdmi cables")


def test_took(cheddar, store):
    say(cheddar, "in the bed drawer I have a passport")
    say(cheddar, "in the bed drawer I have 3 hdmi cables")
    for words in ("I used to have a passport", "I need to take my passport"):
        say(cheddar, words)
        assert len(store.stash_items()) == 2, words
    assert "How many" in say(cheddar, "I took the hdmi cables")
    assert "2 hdmi cables left" in say(cheddar, "I took an hdmi cable")
    assert "last" in say(cheddar, "I took all the hdmi cables") and len(store.stash_items()) == 1


def test_whats_this_is_about_the_thing_held_up(seeing):
    frame = seeing.watcher.camera.frame
    frame[100:160, 100:160] = (200, 40, 40)
    mug = ("cup", 0.8, (100 / 1280, 100 / 720, 160 / 1280, 160 / 720))
    seeing.house.teach("blue mug", mug[2])
    frame[250:500, 500:800] = (40, 200, 40)
    seeing.watcher.detector.things = [mug, ("scissors", 0.8, (500 / 1280, 250 / 720, 800 / 1280, 500 / 720))]
    assert "scissors" in say(seeing, "what's this")


@pytest.mark.parametrize("words", ["teach me spanish", "that's my favourite song", "add milk to my shopping list",
                                   "watch a movie with me", "this is my voice, please remember me", "learn to dance", "add 2 and 3"])
def test_ordinary_speech_is_not_a_command(seeing, store, words):
    seeing.brain = FakeBrain()
    seeing.watcher.detector.things = [("cup", 0.8, (0.4, 0.4, 0.6, 0.6))]
    say(seeing, words)
    assert not store.taught() and not store.objects()


@pytest.mark.parametrize("words", ["find a recipe for pancakes", "find out what the weather is", "look for flights to Paris",
                                   "find me a cheap hotel", "search for the best laptop"])
def test_web_questions_do_not_send_the_room(seeing, words):
    seeing.brain = FakeBrain()
    seeing.brain.locate = lambda *a: pytest.fail("sent a picture")
    assert say(seeing, words) == "Paris."


def test_dark_room_is_not_an_empty_room(seeing):
    seeing.watcher.dark = True
    assert "too dark" in say(seeing, "is anyone here")


# -- threads and machines ---------------------------------------------------------------------------------------

def test_camera_survives_a_crash_inside_opencv(monkeypatch):
    cam = Camera("0")
    tries = []

    def broken():
        tries.append(1)
        raise RuntimeError("driver exploded")
    monkeypatch.setattr(cam, "_open", broken)
    cam.start()
    until = time.time() + 4
    while len(tries) < 2 and time.time() < until:
        time.sleep(0.05)
    assert len(tries) >= 2 and "driver exploded" in cam.status()
    cam.stop()


def test_page_types_do_not_depend_on_the_computer(monkeypatch, cheddar):
    import http.client
    import mimetypes

    from cheddar.server import App
    monkeypatch.setattr(mimetypes, "guess_type", lambda *a, **k: ("text/plain", None))
    app = App(cheddar, port=0)
    app.start()
    c = http.client.HTTPConnection("127.0.0.1", app.port, timeout=5)
    c.request("GET", "/app.js")
    assert "javascript" in c.getresponse().headers["Content-Type"]
    app.stop()


def test_printed_address_works_from_elsewhere(cheddar):
    from cheddar.server import App
    assert "0.0.0.0" not in App(cheddar, host="0.0.0.0").url


def test_whole_words_only():
    assert text.coverage("green usb", "kingston usb stick green and grey") == 1.0


def test_places_keep_their_preposition(cheddar, store):
    assert say(cheddar, "there is a spare key under the plant") == "Got it. Under the plant: 1 spare key."
    assert "1 spare key under the plant" in say(cheddar, "where is the spare key")
    assert "spare key" in say(cheddar, "what's under the plant")
    seen(store, "cup", place="by the bed")
    assert "cup" not in say(cheddar, "what's on the bed")


def test_forget_it_is_a_figure_of_speech(cheddar):
    assert say(cheddar, "forget it") == say(cheddar, "forget about it") == "Okay."


def test_cities_are_not_belongings(store):
    assert say(Assistant(store, brain=FakeBrain()), "where is Paris") == "Paris."


def test_telling_it_you_moved_something(seeing, store):
    seeing.brain = FakeBrain()
    seeing.watcher.detector.things = []
    assert "Where to?" in say(seeing, "i moved my necklaces")
    assert say(seeing, "I moved my necklaces to the bed drawer").startswith("How many?")
    assert store.stash_items() == []
    assert say(seeing, "I moved both my necklaces to the bed drawer") == "Got it. I've noted your 2 necklaces in the bed drawer."
    assert say(seeing, "I've moved my necklaces from the bed drawer to under the bed") == \
        "Got it. I've noted your 2 necklaces under the bed."
    assert [(i["name"], i["quantity"], i["place"]) for i in store.stash_items()] == [("necklace", 2, "under the bed")]
    seeing.watcher.detector.things = [DESK, ("necklace", 0.8, KEYS[2])]
    assert say(seeing, "i moved my necklace") == "Thanks for telling me. Your necklace is on the desk."


def test_moving_takes_it_out_of_the_old_place(cheddar, store):
    say(cheddar, "in the bed drawer I have 3 hdmi cables")
    say(cheddar, "I moved two hdmi cables to the desk")
    assert {i["place"]: i["quantity"] for i in store.stash_items()} == {"bed drawer": 1, "on the desk": 2}
    assert say(Assistant(store, brain=FakeBrain()), "I moved to Athens") == "Paris."
