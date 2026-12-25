"""What the last independent review found."""

import threading
import time

import pytest
from test_house import MUG, OTHER, one, two  # noqa: F401 (fixtures)
from test_lookalikes import LOOKALIKE, REAL, like, room  # noqa: F401
from test_people import LEFT, MARIA, learned, rooms  # noqa: F401


@pytest.fixture
def two_wallets(room, store):  # noqa: F811
    room.show(("wallet", MUG, REAL))
    room.house.correct(store.objects()[0]["id"], "wallet", one=True)
    room.show()
    room.show(("wallet", OTHER, LOOKALIKE))
    return room


def test_the_taught_one_beats_a_lookalike_that_came_first(two_wallets, store):
    two_wallets.looks.by_blue[LOOKALIKE] = like(0.1)
    two_wallets.show(("wallet", OTHER, LOOKALIKE), ("wallet", MUG, REAL))
    tracks = two_wallets.watchers["bedroom"].world.confirmed()
    assert [t.box for t in tracks if t.name == "wallet"] == [MUG]
    assert two_wallets.names().count("wallet") == 1 and two_wallets.thing("wallet")["visible"]


def test_a_bad_first_look_is_looked_at_again(room, store):  # noqa: F811
    room.show(("wallet", MUG, REAL))
    room.house.correct(store.objects()[0]["id"], "wallet", one=True)
    room.show()
    room.looks.by_blue[REAL], room.looks.by_blue[LOOKALIKE] = like(0.1), like(0.1, 2)
    room.show(("wallet", OTHER, LOOKALIKE), ("wallet", MUG, REAL))
    room.looks.by_blue[REAL] = like(1)
    for _ in range(10):
        room.see("bedroom", ("wallet", 0.7, OTHER), ("wallet", 0.7, MUG), looks=4)
    assert [t.box for t in room.watchers["bedroom"].world.confirmed() if t.name == "wallet"] == [MUG]


@pytest.mark.parametrize("remark", ["that's today's news", "that's god's will", "that's maria's phone ringing", "that's nobody's business", "that's let's go"])
def test_remarks_teach_nothing(one, store, remark):  # noqa: F811
    one.see("bedroom", ("cup", 0.7, MUG))
    one.say(remark)
    assert one.names() == ["cup"] and not store.examples()


def test_saying_where_something_is_does_not_make_more_of_it(one, store):  # noqa: F811
    def told():
        return sorted((i["name"], i["quantity"], i["place"]) for i in store.stash_items())
    one.say("my wallet is in the safe")
    one.say("my wallet is in the safe")
    assert told() == [("wallet", 1, "safe")]
    one.say("in the bed drawer I have 5 batteries")
    one.say("my batteries are in the bed drawer")
    assert ("battery", 5, "bed drawer") in told()
    assert "not in the bed drawer any more" in one.say("my batteries are in the closet")
    assert ("battery", 5, "closet") in told() and len(told()) == 2
    one.say("my umbrella is in the car")
    one.say("my umbrella is in the closet")
    assert ("umbrella", 1, "closet") in told() and len(told()) == 3
    one.say("in the closet I have 2 batteries")
    assert ("battery", 7, "closet") in told()


@pytest.mark.parametrize("remark", ["my uncle is in the hospital", "my cat is in the box", "my kids are in the car", "my baby is in the bedroom",
                                    "my head is in the clouds", "my shoulder is in the worst shape", "my partner is in the kitchen"])
def test_people_and_idioms_are_not_stored(one, store, remark):  # noqa: F811
    one.say(remark)
    assert not store.stash_items()


@pytest.mark.parametrize("said, refused", [("no", True), ("don't remember my face", True), ("no thanks", True), ("no, don't do that", True),
                                           ("stop", True), ("stop watching me", False), ("no, where are my keys", False)])
def test_no_to_a_face_does_not_swallow_the_next_request(rooms, store, said, refused):  # noqa: F811
    rooms.say("remember Anna's face")
    assert ("won't remember Anna" in rooms.say(said)) == refused
    assert rooms.assistant.pending is None and not store.faces()
    assert store.ghost == (said == "stop watching me")


def test_how_many_counts_what_was_told_too(one, store):  # noqa: F811
    one.say("in the bed drawer I have 3 hdmi cables")
    store.describe("Tsiv's cable", category="cable")
    answer = one.say("how many cables do I have")
    assert "Tsiv's cable" in answer and "3 hdmi cables" in answer


@pytest.mark.parametrize("talk", ["see you later", "can you see what I'm holding", "I'm looking for a new job", "looking for advice"])
def test_small_talk_is_not_a_search(one, talk):  # noqa: F811
    assert "I can't see your" not in one.say(talk) and "I haven't seen your" not in one.say(talk)


def test_life_is_not_a_vape(one, store):  # noqa: F811
    store.describe("Tsiv's mod", category="vape")
    assert "know your life" not in one.say("life is a vape")
    assert "teach blue pod" in one.say("my blue pod is a vape")


def test_which_room_somebody_is_in(rooms, store):  # noqa: F811
    learned(rooms, store, ("maria", MARIA))
    rooms.people("bedroom", {LEFT: MARIA})
    for question in ("which room is Maria in", "can you see Maria"):
        assert rooms.say(question).startswith("Maria is here")


def test_a_face_forgotten_while_old_pictures_are_being_done_gets_its_own_round(rooms, store, monkeypatch):  # noqa: F811
    learned(rooms, store, ("maria", MARIA))
    house, rounds, inside, go = rooms.house, [], threading.Event(), threading.Event()
    monkeypatch.setattr(type(store.snapshots), "glob", lambda *_: rounds.append(1) or inside.set() or go.wait(10) and [])
    house._hide_faces()
    inside.wait(10)
    store.set_state("faces_to_hide", True)
    house._hide_faces()
    go.set()
    deadline = time.time() + 10
    while store.get_state("faces_to_hide") and time.time() < deadline:
        time.sleep(0.01)
    assert len(rounds) == 2 and store.get_state("faces_to_hide") is False


def test_other_ways_to_ask_and_tell_still_work(rooms, store):  # noqa: F811
    learned(rooms, store, ("maria", MARIA))
    rooms.people("bedroom", {LEFT: MARIA}, ("keys", 0.7, MUG))
    assert "I can see them" in rooms.say("see if my keys are there") or "Found them" in rooms.say("see if my keys are there")
    assert rooms.say("I'm looking for Maria").startswith("Maria is here")
    assert "I haven't seen Maria's mug" in rooms.say("I'm looking for Maria's mug")
    rooms.say("my umbrella is on the floor again")
    rooms.say("my passport is in the car I think")
    assert sorted(i["place"] for i in store.stash_items()) == ["car", "on the floor"]
