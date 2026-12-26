import time

import pytest
from test_house import BLUE, MUG, OTHER, RED, Rooms, paint

from cheddar import training
from cheddar.asking import SecondLook
from cheddar.store import NOT_A_THING


class Claude:
    send_pictures = available = True

    def __init__(self, **answer):
        self.answer, self.asked = {"thing": True, "same": False, "name": "", "sure": True, **answer}, []

    def second_look(self, cut, examples, words):
        self.asked.append((cut.shape, len(examples), words))
        return self.answer


@pytest.fixture
def one(store, monkeypatch):
    rooms = Rooms(store, ["bedroom"])
    # The pretend rooms have no face finder, without which nothing is ever sent.
    monkeypatch.setattr(type(rooms.house), "all_faces", lambda self, frame: [], raising=False)
    rooms.house.faces = object()
    return rooms


def unsure(rooms, guess="lighter", other=""):
    paint(rooms.watchers["bedroom"], MUG, RED)
    rooms.see("bedroom", ("bottle", 0.7, MUG))
    (row,) = [r for r in rooms.house.store.objects() if r["name"] == "bottle"]
    rooms.house.store.wonder(row["id"], guess, other)
    return row


def test_a_better_word_is_believed(one, store):
    row, claude, said = unsure(one), Claude(name="spray can"), []
    look = SecondLook(store, one.house, claude, said.append)
    assert look.once() and not look.once()
    assert store.object(row["id"])["name"] == "spray can" and not store.known()["spray can"]["one"]
    assert store.examples("spray can")[0]["by"] == "claude" and store.asked_today() == 1 and store.doubts() == []
    assert said and "asked Claude about the bottle" in said[0] and "a spray can" in said[0]
    assert claude.asked[0][2] == ["lighter"]
    one.see("bedroom", ("bottle", 0.7, MUG))
    assert one.names() == ["spray can"]


def test_only_the_cut_out_is_sent(one, store):
    unsure(one)
    claude = Claude(name="lighter")
    SecondLook(store, one.house, claude).once()
    height, width = claude.asked[0][0][:2]
    assert max(height, width) <= training.CUT


def test_what_claude_said_is_never_shared_as_training(one, store):
    unsure(one)
    SecondLook(store, one.house, Claude(name="spray can")).once()
    assert training.index(store)["names"] == []


def test_the_same_particular_thing(one, store):
    room = one.watchers["bedroom"]
    paint(room, OTHER, BLUE)
    one.see("bedroom", ("cup", 0.7, OTHER))
    one.house.correct(store.objects()[0]["id"], "Tsiv's mug")
    one.see("bedroom", looks=12)
    row, claude = unsure(one, "Tsiv's mug"), Claude(same=True, name="mug")
    SecondLook(store, one.house, claude).once()
    assert claude.asked[0][1:] == (1, [])       # its picture is sent, its name isn't
    assert any(r["name"] == "Tsiv's mug" and r["visible"] for r in store.objects()) and "bottle" not in one.names()
    assert row


def test_a_ghost_is_ignored_from_then_on(one, store):
    unsure(one)
    SecondLook(store, one.house, Claude(thing=False)).once()
    assert store.examples(NOT_A_THING)[0]["by"] == "claude"
    one.see("bedroom", ("bottle", 0.7, MUG), looks=6)
    assert one.names() == []


def test_not_sure_either_leaves_it_to_the_owner(one, store):
    row = unsure(one)
    assert SecondLook(store, one.house, Claude(name="spray can", sure=False)).once()
    assert store.object(row["id"])["name"] == "bottle" and store.doubts()[0]["asked"] and store.examples() == []


def test_the_limit(one, store):
    unsure(one)
    store.set_state("ask_limit", 0)
    claude = Claude(name="lighter")
    assert not SecondLook(store, one.house, claude).once()
    store.set_state("ask_limit", 1)
    store.set_state("asked", {"day": time.strftime("%Y-%m-%d"), "count": 1})
    assert not SecondLook(store, one.house, claude).once() and claude.asked == []
    store.set_state("asked", {"day": "2020-01-01", "count": 99})
    assert SecondLook(store, one.house, claude).once()


def test_when_nothing_may_be_sent(one, store):
    row, claude = unsure(one), Claude(name="lighter")
    look = SecondLook(store, one.house, claude)
    store.describe("lighter", private=True)
    assert not look.once()
    store.describe("lighter", private=False)
    store.ghost = True
    assert not look.once()
    store.ghost = False
    claude.send_pictures = False
    assert not look.once()
    claude.send_pictures = True
    one.house.faces = None      # then faces can't be hidden
    assert not look.once() and claude.asked == [] and store.object(row["id"])["name"] == "bottle"
