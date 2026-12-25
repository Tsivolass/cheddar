import threading
import time

import numpy as np
import pytest
from conftest import FakeCamera, FakeDetector, FakeEmbedder

from cheddar.commands import Assistant
from cheddar.house import House
from cheddar.store import NOT_A_THING
from cheddar.watcher import Watcher

MUG, OTHER = (0.40, 0.40, 0.50, 0.55), (0.70, 0.40, 0.80, 0.55)
RED, BLUE, GREEN = (30, 30, 230), (230, 60, 30), (40, 220, 40)


def paint(watcher, box, colour):
    frame = watcher.camera.frame = watcher.camera.frame.copy()
    h, w = frame.shape[:2]
    frame[int(box[1] * h):int(box[3] * h), int(box[0] * w):int(box[2] * w)] = colour


class Rooms:
    def __init__(self, store, names):
        self.said = []
        self.watchers = {n: Watcher(store, FakeCamera(), FakeDetector(), FakeEmbedder(), room=n, announce=self.said.append) for n in names}
        self.house = House(store, self.watchers.values())
        self.store, self.now = store, time.time() - 80
        self.assistant = Assistant(store, self.house, room=names[0])

    def see(self, room, *things, looks=4):
        w = self.watchers[room]
        w.detector.things = list(things)
        for _ in range(looks):
            self.now += 1
            w.look(w.camera.frame, careful=True, now=self.now)

    def names(self, room=None):
        return sorted(r["name"] for r in self.store.objects(room=room))

    def say(self, words):
        return self.assistant.handle(words).text


@pytest.fixture
def one(store):
    return Rooms(store, ["bedroom"])


@pytest.fixture
def two(store):
    return Rooms(store, ["bedroom", "kitchen"])


def test_correcting_a_detection_teaches_it(one, store):
    room = one.watchers["bedroom"]
    paint(room, MUG, RED)
    one.see("bedroom", ("bottle", 0.7, MUG))
    (row,) = store.objects()
    assert one.house.correct(row["id"], "lighter")
    assert one.names() == ["lighter"] and store.known()["lighter"]["one"] == 0  # a sort of thing: there may be several
    example = store.examples("lighter")[0]
    assert store.snapshot_path(example["picture"]) and example["box"]
    # Next time it is right by itself, also for a second one.
    paint(room, OTHER, RED)
    one.see("bedroom", ("bottle", 0.7, MUG), ("cell phone", 0.7, OTHER))
    assert one.names() == ["lighter", "lighter"]


def test_a_name_of_ones_own_means_one_particular_thing(one, store):
    room = one.watchers["bedroom"]
    paint(room, MUG, RED)
    paint(room, OTHER, RED)
    one.see("bedroom", ("cup", 0.7, MUG), ("cup", 0.7, OTHER))
    left = min(store.objects(), key=lambda r: r["box"])
    one.house.correct(left["id"], "Tsiv's mug", category="mug")
    assert store.known()["Tsiv's mug"]["one"] == 1
    one.see("bedroom", ("cup", 0.7, MUG), ("cup", 0.7, OTHER))
    assert one.names() == ["Tsiv's mug", "cup"]


def test_correcting_something_that_is_not_in_view_any_more(one, store):
    room = one.watchers["bedroom"]
    paint(room, MUG, RED)
    one.see("bedroom", ("bottle", 0.7, MUG))
    one.see("bedroom", looks=12)
    (row,) = store.objects()
    assert not row["visible"]
    one.house.correct(row["id"], "lighter")
    assert one.names() == ["lighter"] and store.examples("lighter")[0]["picture"] == row["snapshot"]
    one.see("bedroom", ("bottle", 0.7, MUG))
    assert one.names() == ["lighter"]


def test_not_a_thing_stays_away_until_it_is_undone(one, store):
    room = one.watchers["bedroom"]
    paint(room, MUG, RED)
    paint(room, OTHER, BLUE)
    one.see("bedroom", ("necklace", 0.7, MUG), ("cup", 0.7, OTHER))
    row = next(r for r in store.objects() if r["name"] == "necklace")
    one.house.dismiss(row["id"])
    one.see("bedroom", ("necklace", 0.7, MUG), ("cup", 0.7, OTHER), looks=8)
    assert one.names() == ["cup"]
    one.see("bedroom", looks=12)
    one.see("bedroom", ("necklace", 0.7, MUG), looks=8)
    assert one.names() == ["cup"]
    one.house.remove_example(store.examples(NOT_A_THING)[0]["id"])
    one.see("bedroom", ("necklace", 0.7, MUG))
    assert one.names() == ["cup", "necklace"]


def test_joining_duplicates(one, store):
    room = one.watchers["bedroom"]
    paint(room, MUG, RED)
    paint(room, OTHER, BLUE)
    one.see("bedroom", ("necklace", 0.7, MUG), ("necklace", 0.7, OTHER))
    assert one.names() == ["necklace"] * 2
    assert "joined them into one" in one.say("I only have one necklace")
    assert one.names() == ["necklace"]
    one.see("bedroom", ("necklace", 0.7, MUG), looks=6)
    assert one.names() == ["necklace"]


def test_capture_now_and_name_it_later(one, store):
    room = one.watchers["bedroom"]
    paint(room, MUG, RED)
    room.detector.things = [("cup", 0.7, MUG)]
    batch = one.house.capture("vape", shots=1)
    (shot,) = store.captures()
    assert (shot["batch"], shot["note"], shot["room"]) == (batch, "vape", "bedroom") and shot["box"]
    assert one.house.teach_from(shot["file"], MUG, "Tsiv's mod", category="vape") == 1
    store.remove_captures([shot["id"]])
    assert store.snapshot_path(store.examples("Tsiv's mod")[0]["picture"])  # now it belongs to the training
    one.see("bedroom", ("bottle", 0.7, MUG))
    assert one.names() == ["Tsiv's mod"]
    assert "Tsiv's mod" in one.say("where are my vapes")


def test_captures_come_from_the_rooms_with_people(two, store):
    two.see("kitchen", ("person", 0.9, (0.2, 0.1, 0.5, 0.9)))
    two.house.capture(shots=1)
    assert [c["room"] for c in store.captures()] == ["kitchen"]
    store.remove_captures([c["id"] for c in store.captures()])
    two.see("kitchen", looks=2)
    two.house.capture(shots=1)
    assert sorted(c["room"] for c in store.captures()) == ["bedroom", "kitchen"]


def test_a_taught_thing_is_followed_from_room_to_room(two, store):
    paint(two.watchers["bedroom"], MUG, RED)
    two.house.teach("Tsiv's mug", MUG, "bedroom")
    two.see("bedroom", ("cup", 0.7, MUG))
    assert two.say("where is Tsiv's mug").startswith("Tsiv's mug is")
    # A lookalike in the kitchen while the real one is in view here is just a cup.
    paint(two.watchers["kitchen"], MUG, RED)
    two.see("kitchen", ("cup", 0.7, MUG))
    assert (two.names("bedroom"), two.names("kitchen")) == (["Tsiv's mug"], ["cup"])
    # Gone here: then the one there is it after all.
    two.see("bedroom", looks=12)
    two.see("kitchen", ("cup", 0.7, MUG), looks=70)
    assert (two.names("bedroom"), two.names("kitchen")) == ([], ["Tsiv's mug"])
    assert "in the kitchen" in two.say("where is Tsiv's mug")


def test_the_same_sort_of_thing_in_two_rooms_is_two_things(two, store):
    for room in ("bedroom", "kitchen"):
        paint(two.watchers[room], MUG, RED)
        two.see(room, ("cup", 0.7, MUG))
    assert (two.names("bedroom"), two.names("kitchen")) == (["cup"], ["cup"])
    answer = two.say("where is my cup")
    assert "bedroom" in answer and "kitchen" in answer
    assert "kitchen" in two.say("what can you see") and "bedroom" not in two.say("what is in the kitchen")


def test_someone_close_by_probably_took_it(one, store):
    room = one.watchers["bedroom"]
    paint(room, MUG, RED)
    one.see("bedroom", ("cup", 0.7, MUG))
    one.see("bedroom", ("cup", 0.7, MUG), ("person", 0.9, (0.3, 0.1, 0.7, 1.0)), looks=2)
    one.see("bedroom", looks=12)
    assert store.events()[0]["who"] == "someone"
    assert "probably took it" in one.say("where is my cup")
    store.log_presence("left", store.events()[0]["at"] + 20, "bedroom")
    assert "left the room just after" in one.say("where is my cup")
    paint(room, OTHER, BLUE)
    one.see("bedroom", ("remote", 0.7, OTHER))
    one.see("bedroom", looks=12)
    assert store.events()[0]["who"] == "" and "took" not in one.say("where is the remote")


def test_forgetting_everything_reaches_every_room(two, store):
    for room in ("bedroom", "kitchen"):
        paint(two.watchers[room], MUG, RED)
        two.see(room, ("cup", 0.7, MUG))
    two.house.teach("Tsiv's mug", MUG, "bedroom")
    two.house.forget_everything()
    assert not two.names() and not any(w.taught or w.world.tracks for w in two.house.watchers)


def test_one_broken_camera_does_not_hide_the_other(two):
    two.watchers["bedroom"].camera.frame = None
    status = two.say("status")
    assert "The bedroom camera isn't working" in status and "The kitchen camera is working" in status
    paint(two.watchers["kitchen"], MUG, RED)
    assert two.house.teach("Tsiv's mug", MUG)[1] == 1


def test_words_for_putting_things_right(one, store):
    room = one.watchers["bedroom"]
    paint(room, MUG, RED)
    one.see("bedroom", ("bottle", 0.7, MUG))
    assert "I'll call that a lighter" in one.say("that's not a bottle, it's a lighter")
    assert one.names() == ["lighter"]
    assert "I'll call that Tsiv's lighter" in one.say("that lighter is actually Tsiv's lighter")
    assert one.names() == ["Tsiv's lighter"]
    assert "Tsiv's zippo" in one.say("rename Tsiv's lighter to Tsiv's zippo")
    assert "filed under lighter" in one.say("Tsiv's zippo is a lighter")
    assert store.known()["Tsiv's zippo"]["category"] == "lighter"
    assert "1 lighter" in one.say("what lighters do I have")
    assert "ignore things that look like it" in one.say("that's not a zippo")
    one.see("bedroom", ("bottle", 0.7, MUG), looks=6)
    assert one.names() == []


def test_correcting_a_lookalike_leaves_the_real_one_alone(one, store):
    room = one.watchers["bedroom"]
    paint(room, MUG, RED)
    one.see("bedroom", ("cup", 0.7, MUG))
    one.house.correct(store.objects()[0]["id"], "Tsiv's mod", category="vape")
    real = store.objects()[0]
    one.see("bedroom", looks=12)
    room.camera.frame[:] = 120
    paint(room, OTHER, (90, 30, 230))  # nearly the same colour
    one.see("bedroom", ("cup", 0.7, OTHER))
    (row,) = store.objects()
    assert (row["name"], row["id"]) == ("Tsiv's mod", real["id"]) and "right" in row["place"]
    one.house.correct(row["id"], "father's blu pod", category="vape")
    rows = {r["name"]: r for r in store.objects()}
    assert set(rows) == {"Tsiv's mod", "father's blu pod"}
    assert rows["Tsiv's mod"]["place"] == real["place"] and not rows["Tsiv's mod"]["visible"]
    assert rows["father's blu pod"]["visible"] and "right" in rows["father's blu pod"]["place"]
    assert len(store.examples("Tsiv's mod")) == len(store.examples("father's blu pod")) == 1


def test_changing_ones_mind_leaves_no_wrong_example(one, store):
    paint(one.watchers["bedroom"], MUG, RED)
    one.see("bedroom", ("bottle", 0.7, MUG))
    one.house.correct(store.objects()[0]["id"], "vape")
    one.house.correct(store.objects()[0]["id"], "Tsiv's mod")
    assert {e["name"] for e in store.examples()} == {"Tsiv's mod"} and one.names() == ["Tsiv's mod"]


def test_embeddings_of_the_fake_are_what_the_tests_think():
    e = FakeEmbedder()([np.full((9, 9, 3), c, np.uint8) for c in (RED, BLUE, GREEN)])
    assert abs(e[0] @ e[1]) < 0.7 and abs(e[0] @ e[2]) < 0.7


def test_a_question_goes_before_the_watching():
    from cheddar.watcher import Turns
    turns, order, ready = Turns(), [], threading.Event()

    def wait_for_turn(who, patient):
        turns.patient.yes = patient
        ready.set()
        with turns:
            order.append(who)

    turns.__enter__()
    threads = []
    for who, patient in (("bedroom", True), ("kitchen", True), ("question", False)):
        ready.clear()
        threads.append(threading.Thread(target=wait_for_turn, args=(who, patient)))
        threads[-1].start()
        ready.wait()
        time.sleep(0.05)
    turns.__exit__()
    for t in threads:
        t.join(5)
    assert order[0] == "question" and len(order) == 3 and not turns.busy and not turns.asked


def test_places_and_replies_say_names_properly(one):
    paint(one.watchers["bedroom"], MUG, RED)
    one.see("bedroom", ("cup", 0.7, MUG), ("remote", 0.7, (0.41, 0.5, 0.47, 0.6)))
    one.say("that's not a cup, it's tsiv's mod")
    one.see("bedroom", ("cup", 0.7, MUG), ("remote", 0.7, (0.41, 0.5, 0.47, 0.6)), looks=8)
    assert "next to Tsiv's mod" in one.say("where is my remote")
    assert one.say("where is tsiv's veev pod").startswith("I haven't seen Tsiv's veev pod")


def test_a_question_does_not_wait_for_a_whole_close_look():
    from cheddar.watcher import Turns
    turns, order = Turns(), []
    started = threading.Event()

    def watching():
        turns.patient.yes = True
        with turns:
            for i in range(3):
                started.set()
                deadline = time.time() + 5
                while not turns.asked and "question" not in order and time.time() < deadline:
                    time.sleep(0.005)
                order.append(i)
                turns.give_way()

    def question():
        with turns:
            turns.give_way()  # only watching gives way
            order.append("question")

    threads = [threading.Thread(target=watching), threading.Thread(target=question)]
    threads[0].start()
    started.wait(5)
    threads[1].start()
    for t in threads:
        t.join(10)
    assert order == [0, "question", 1, 2] and not turns.busy


def test_typed_capitals_after_the_owner_stay(one, store):
    from cheddar.text import tidy_name
    assert tidy_name("my tsiv's Veev pod") == "Tsiv's Veev pod" and tidy_name("Blue Mug") == "blue mug"
    paint(one.watchers["bedroom"], MUG, RED)
    one.see("bedroom", ("cup", 0.7, MUG))
    one.house.correct(store.objects()[0]["id"], tidy_name("Tsiv's Veev pod"))
    assert one.say("where is tsiv's veev pod").startswith("Tsiv's Veev pod is")
