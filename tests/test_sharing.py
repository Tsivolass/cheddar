"""What two homes do together: the board, and the same film in both."""

import time
from datetime import datetime

import pytest
from nearby_homes import Neighbour, friend, link, soon

from cheddar import CheddarError, sharing
from cheddar.board import FIELDS, Board, checked
from cheddar.commands import normalise

MONDAY = datetime(2026, 12, 28, 12).timestamp()


@pytest.fixture
def make(tmp_path):
    homes = []

    def one(name="tsiv", on=True):
        h = Neighbour(tmp_path / name)
        h.assistant._need_owner = h.assistant._may_change = h.assistant._known_voice = lambda *_: None
        h.kit.quiet = lambda: h.is_quiet
        sharing.add(h.assistant, h.kit)
        h.board = h.assistant.tools.board
        h.now = [MONDAY]
        h.board.clock = lambda: h.now[0]
        h.name = name.capitalize()
        homes.append(h)
        return h
    yield one
    for h in homes:
        h.board.stop()
        h.close()


@pytest.fixture
def two(make):
    tsiv, fame = make("tsiv"), make("fame")
    link(tsiv, fame, together=True)
    return tsiv, fame


def hear(home, said):
    return home.assistant.handle(said).text


def texts(home):
    return sorted((r["kind"], r["text"], r["day"], r["cents"]) for r in home.board.rows())


# -- the board ---------------------------------------------------------------------------------------------------------------


def test_one_board_for_two_homes(two):
    tsiv, fame = two
    assert hear(tsiv, "put the cinema on friday at 8 pm on our board") == "Okay, it's on the board."
    assert hear(tsiv, "I'll bring the chips") == "Okay, you bring the chips."
    assert hear(tsiv, "Fame brings the drinks") == "Okay, Fame brings the drinks."
    assert hear(tsiv, "put that we need new batteries on the board") == "Okay, it's on the board."
    assert not fame.board.rows()
    assert tsiv.board.look(friend(tsiv)) == ""
    assert texts(tsiv) == texts(fame) == [("bring", "chips", "", 0), ("bring", "drinks", "", 0), ("note", "We need new batteries", "", 0), ("plan", "The cinema", "2027-01-01T20:00", 0)]
    assert fame.said == ["Tsiv put 4 things on the board."]
    assert hear(fame, "what's on the board?") == "The cinema on Friday at 8:00 PM. Tsiv brings chips. You bring drinks. We need new batteries."
    assert hear(fame, "what do I have to bring?") == "Drinks." and hear(fame, "what is Tsiv bringing?") == "Chips." and hear(tsiv, "who brings what?") == "You bring chips; Fame brings drinks."
    assert hear(fame, "take the batteries off the board") == "Okay, it's off the board."
    assert fame.board.look(friend(fame)) == "" and len(tsiv.board.rows()) == 3 and texts(tsiv) == texts(fame)
    assert tsiv.said == [], "nobody needs to hear that something was done"
    assert hear(fame, "take the elephant off the board") == "The elephant isn't on the board."


def test_the_later_change_wins_on_both_sides(two):
    tsiv, fame = two
    tsiv.board.add(friend(tsiv)["id"], "pizza")
    tsiv.board.look(friend(tsiv))
    key = tsiv.board.rows()[0]["key"]
    tsiv.board.change(key, text="pasta")            # both change it while they don't see each other
    fame.board.change(key, text="sushi")
    fame.board.change(key, text="soup")
    fame.board.look(friend(fame))
    assert tsiv.board.rows()[0]["text"] == fame.board.rows()[0]["text"] == "soup"
    tsiv.board.change(key, text="a")
    fame.board.change(key, text="b")                # at the very same time
    tsiv.board.look(friend(tsiv))
    assert tsiv.board.rows()[0]["text"] == fame.board.rows()[0]["text"]
    asked = []
    near = tsiv.friends.link.near
    tsiv.friends.link.near = lambda *a, **k: asked.append(a[1]) or near(*a, **k)
    assert tsiv.board.look(friend(tsiv)) == "" and len(asked) == 1, "one small question if nothing is new"


def test_many_long_greek_things(two):
    tsiv, fame = two
    person = friend(tsiv)["id"]
    for i in range(60):
        tsiv.board.add(person, f"{i} " + "Να πάρουμε καινούριες μπαταρίες και κουρτίνες " * 6)
        if i % 3 == 0:
            fame.board.add(friend(fame)["id"], f"fame {i}")
    assert tsiv.board.look(friend(tsiv)) == "" and texts(tsiv) == texts(fame) and len(texts(fame)) == 80


def test_money(two):
    tsiv, fame = two
    assert hear(tsiv, "Fame owes me 20 euros for the pizza") == "Okay. Fame owes you 20 euros."
    assert hear(tsiv, "I paid 45 euros for the tickets, split it with Fame") == "Okay. Fame owes you 42.50 euros."
    tsiv.board.look(friend(tsiv))
    assert fame.said == ["Tsiv put 2 things on the board."]
    assert hear(fame, "how much do I owe Tsiv?") == "You owe Tsiv 42.50 euros." == hear(fame, "who owes who?")
    assert hear(fame, "Tsiv owes me 12 euros and 50 cents for the bus") == "Okay. You owe Tsiv 30 euros."
    fame.board.look(friend(fame))
    assert tsiv.said == ["Fame says you owe them 12.50 euros for bus."]
    assert hear(fame, "I paid Tsiv back 10 euros") == "Okay. You owe Tsiv 20 euros."
    fame.board.look(friend(fame))
    assert tsiv.said[1:] == ["Fame wrote down that 10 euros were paid back."]
    assert hear(tsiv, "Fame paid me back") == "Okay. You and Fame are even."
    tsiv.board.look(friend(tsiv))
    assert hear(fame, "who owes whom") == "Nobody owes anybody anything."
    assert hear(fame, "I borrowed 5 euros from Tsiv") == "Okay. You owe Tsiv 5 euros."
    assert hear(fame, "we're even") == "Okay. You and Tsiv are even."


def test_what_is_planned_for_today(two):
    tsiv, fame = two
    hear(tsiv, "put dinner tomorrow at 9 pm on the board")
    tsiv.board.step()
    assert tsiv.said == []
    for h in two:
        h.now[0] += 86400
    fame.is_quiet = True
    tsiv.board.step(), tsiv.board.step(), fame.board.step()
    assert tsiv.said == ["Don't forget: Dinner today at 9:00 PM, with Fame."] and "Don't forget" not in str(fame.said)
    for h in two:
        h.now[0] += 86400
    assert hear(tsiv, "what's on our board") == "The board is empty."


def test_only_with_a_yes_on_both_sides(two):
    tsiv, fame = two
    tsiv.board.add(friend(tsiv)["id"], "secret plan")
    fame.friends.link.set_sharing("Tsiv", together=False)
    assert tsiv.board.look(friend(tsiv)) == "Fame hasn't switched on Do things together yet."
    assert not fame.board.rows() and hear(fame, "put milk on the board") == "First switch on Do things together for Tsiv, on the Settings page."
    assert not fame.board.partners()
    fame.friends.link.set_sharing("Tsiv", together=True)
    fame.store.ghost = True
    assert tsiv.board.look(friend(tsiv)) == "Fame's Cheddar is busy." and not fame.store.rows("SELECT * FROM shelf")
    fame.store.ghost = False
    assert tsiv.board.look(friend(tsiv)) == "" and len(fame.board.rows()) == 1
    fame.friends.stop()
    assert "isn't answering" in tsiv.board.look(friend(tsiv))


def test_a_third_friend_sees_nothing_of_it(two, make):
    tsiv, fame = two
    maria = make("maria")
    link(tsiv, maria, together=True)
    by = {f["name"]: f for f in tsiv.friends.link.friends()}
    tsiv.board.add(by["Fame"]["id"], "a present for Maria")
    tsiv.board.add(by["Maria"]["id"], "coffee")
    for f in by.values():
        assert tsiv.board.look(f) == ""
    assert [r["text"] for r in maria.board.rows()] == ["coffee"] and [r["text"] for r in fame.board.rows()] == ["a present for Maria"]
    assert hear(tsiv, "put milk on the board") == "With whom, Fame or Maria?"
    assert hear(tsiv, "put milk on our board with Fame") == "Okay, it's on the board."
    assert hear(tsiv, "Maria owes me 3 euros") == "Okay. Maria owes you 3 euros." and hear(tsiv, "does Fame owe me anything") == "You and Fame are even."
    # Maria tries to change what isn't hers, and to write in Fame's name
    theirs = {k: tsiv.board.rows(by["Fame"]["id"])[0][k] for k in FIELDS}
    maria.friends.link.near("Tsiv", {"do": "board", "items": [{**theirs, "text": "nothing", "rev": 99, "ed": "x"}, {**theirs, "key": "0" * 16}]})
    assert "a present for Maria" in [r["text"] for r in tsiv.board.rows()] and len(tsiv.board.rows(by["Fame"]["id"])) == 2


def test_my_second_computer(two, make):
    """It isn't linked with Fame, and still has the same board."""
    tsiv, fame = two
    laptop = make("laptop")
    link(tsiv, laptop, together=True)
    tsiv.friends.set_sharing("Laptop", own=True)
    laptop.friends.set_sharing("Tsiv", own=True)
    by = {f["name"]: f for f in tsiv.friends.link.friends()}
    hear(tsiv, "put milk on the board")
    assert tsiv.board.look(by["Laptop"]) == "" and [r["text"] for r in laptop.board.rows()] == ["Milk"]
    assert laptop.said == [] and list(laptop.board.people().values()) == ["Fame"]
    assert hear(laptop, "put cheese on the board") == "Okay, it's on the board." and hear(laptop, "I owe Fame 5 euros") == "Okay. You owe Fame 5 euros."
    laptop.board.look(friend(laptop))
    assert tsiv.said == [] and tsiv.board.look(by["Fame"]) == ""
    assert hear(fame, "what's on the board") == "Milk. Cheese. Tsiv owes you 5 euros."


def test_by_itself_and_after_a_restart(two):
    tsiv, fame = two
    for h in two:
        h.board.start()
    hear(tsiv, "put milk on the board")
    soon(lambda: fame.board.rows())
    hear(fame, "take milk off the board")
    soon(lambda: not tsiv.board.rows())
    again = Board(tsiv.board.shelf, tsiv.friends)
    assert not again.rows() and len(again.rows(gone=True)) == 1


def test_what_was_taken_off_is_forgotten_after_months(two):
    tsiv, fame = two
    hear(tsiv, "put milk on the board")
    tsiv.board.look(friend(tsiv))
    hear(tsiv, "take milk off the board")
    tsiv.board.look(friend(tsiv))
    tsiv.now[0] += 130 * 86400
    tsiv.board.step()
    assert not tsiv.board.rows(gone=True) and fame.board.rows(gone=True)
    hear(tsiv, "put cheese on the board")
    assert tsiv.board.look(friend(tsiv)) == "" and not tsiv.board.rows()[1:], "Fame's memory of it doesn't bring it back"


def test_forget_everything(two):
    tsiv, fame = two
    hear(tsiv, "put milk on the board")
    tsiv.board.look(friend(tsiv))
    tsiv.store.forget_everything()
    sharing.forget(tsiv.assistant)
    fame.board.look(friend(fame))
    assert not tsiv.board.rows() and not tsiv.board.partners()


GOOD = {"key": "0123456789abcdef", "pair": ["a", "b"], "kind": "note", "text": "x", "day": "", "who": "", "cents": 0, "by": "a", "gone": False, "rev": 1, "ed": "a"}


@pytest.mark.parametrize("wrong", [{"key": "../../x"}, {"pair": ["b", "a"]}, {"pair": ["a", "a"]}, {"pair": "ab"}, {"kind": "virus"}, {"rev": -1}, {"rev": True}, {"rev": 1e300}, {"cents": -5}, {"cents": "5"}, {"by": "c"}, {"who": "c"},
                                   {"day": "2026-99-99"}, {"day": "soon"}, {"pair": [1, 2]}, {"rev": None}])
def test_what_a_friend_sends_is_checked(wrong):
    assert checked(GOOD) == GOOD and checked({**GOOD, **wrong}) is None and checked("x") is None
    assert checked({**GOOD, "text": "a\nb\u202e<b>" + "x" * 900})["text"] == ("a b<b>" + "x" * 900)[:200]


@pytest.mark.parametrize("said", ["bring me my keys", "bring it back", "who brings the mail", "Maria brings the cake", "what do I need", "put the keys on the desk", "put milk on the shopping list", "take the cup off the desk",
                                  "I paid attention", "I gave Fame my drill", "I lent Fame my drill", "Fame lent me their book", "I paid the electricity bill", "what is on the desk", "what is on TV", "I owe you one", "my dad owes me money",
                                  "Maria owes me 20 euros", "clear the table", "I gave the dog a treat", "I paid 20 euros for the pizza", "what did we eat", "read the board game rules", "we are even later", "I bring it"])
def test_not_about_the_board(two, said):
    tsiv, _ = two
    t = normalise(said)
    tsiv.assistant._said = said
    for pattern, function in sharing.EARLY:
        found = pattern.fullmatch(t)
        try:
            assert not found or function(tsiv.assistant, None, **found.groupdict()) is None, (said, function.__name__)
        except CheddarError as error:
            raise AssertionError((said, function.__name__, str(error))) from None


def test_without_a_friend(make):
    home = make("tsiv")
    assert hear(home, "put milk on the board") == "For that I have to be linked with another Cheddar first. That's on the Settings page, under Friends."
    assert time.time() and home.board.in_words() == "The board is empty."
