"""One person, known by every Cheddar that is linked."""

import time

import numpy as np
import pytest
from test_training import homes  # noqa: F401  (a fixture)

from cheddar import shared_faces
from cheddar.commands import Voice
from cheddar.faces import who
from cheddar.shared_faces import SharedFaces


def unit(v):
    return (v / np.linalg.norm(v)).astype(np.float32)


def person(seed):
    """Looks at one person: alike, but not the same."""
    mine, rng = unit(np.random.default_rng(seed).standard_normal(128)), np.random.default_rng(seed + 1000)
    return lambda: unit(mine + 0.6 * unit(rng.standard_normal(128)))


FAME, TSIV, MARIA = person(1), person(2), person(3)


@pytest.fixture
def two(homes, monkeypatch):  # noqa: F811
    tsiv, fame = homes
    for home in homes:
        home.friends.faces = SharedFaces(home.store, home.friends.link, home.house.faces_changed)
        home.learn_faces = lambda home=home: (home.friends.know_faces(home.friend()), home.friends.faces.said.get(home.friend()["id"], ""))[1]
        home.count = lambda home=home: {n: len(v) for n, v in home.store.faces().items()}
    return tsiv, fame


@pytest.fixture
def both(two):
    for home in two:
        home.share(faces=True)
    return two


def add(home, name, look, times):
    for _ in range(times):
        home.store.add_face(name, look())


def test_three_and_five_are_eight_on_both(both):
    tsiv, fame = both
    add(tsiv, "fame", FAME, 3)
    add(fame, "fame", FAME, 5)
    assert tsiv.learn_faces() == "I know 1 person from Fame's Cheddar."
    fame.learn_faces()
    assert tsiv.count() == fame.count() == {"fame": 8}
    assert len(tsiv.store.own_faces()["fame"]) == 3
    assert who(FAME(), tsiv.watcher.known_faces) == "fame" and len(tsiv.watcher.known_faces["fame"]) == 8
    tsiv.learn_faces()
    fame.learn_faces()
    assert tsiv.count() == fame.count() == {"fame": 8}       # what came from there isn't sent back


def test_it_needs_the_switch_on_both_sides(two):
    tsiv, fame = two
    add(fame, "fame", FAME, 5)
    assert tsiv.learn_faces() == "" and not tsiv.count()
    tsiv.share(faces=True)
    assert tsiv.learn_faces() == "Fame hasn't switched on Know the same faces." and not tsiv.count()
    fame.share(faces=True)
    tsiv.learn_faces()
    assert tsiv.count() == {"fame": 5}
    fame.share(faces=False)
    tsiv.learn_faces()
    assert not tsiv.count() and not tsiv.watcher.known_faces


def test_switching_it_off_or_removing_the_friend_deletes_it_here(both):
    tsiv, fame = both
    add(fame, "fame", FAME, 5)
    tsiv.learn_faces()
    tsiv.friends.set_sharing(tsiv.friend()["id"], faces=False)
    assert not tsiv.count() and not tsiv.watcher.known_faces
    tsiv.friends.link.set_sharing(tsiv.friend()["id"], faces=True)
    tsiv.learn_faces()
    assert tsiv.count() == {"fame": 5}
    tsiv.friends.remove(tsiv.friend()["id"])
    assert not tsiv.count()


def test_somebody_left_out_is_neither_sent_nor_taken(both):
    tsiv, fame = both
    for home, times in ((tsiv, 3), (fame, 5)):
        add(home, "fame", FAME, times)
        add(home, "maria", MARIA, times)
    tsiv.learn_faces()
    assert tsiv.count() == {"fame": 8, "maria": 8}
    tsiv.friends.faces.share("Maria", False)
    assert tsiv.count() == {"fame": 8, "maria": 3}
    tsiv.learn_faces()
    fame.learn_faces()
    assert tsiv.count() == {"fame": 8, "maria": 3} and fame.count() == {"fame": 8, "maria": 5}
    tsiv.friends.faces.share("maria", True)
    fame.learn_faces()
    assert fame.count()["maria"] == 8


def test_whoever_is_forgotten_there_is_gone_here(both):
    tsiv, fame = both
    add(fame, "maria", MARIA, 4)
    tsiv.learn_faces()
    assert tsiv.count() == {"maria": 4}
    fame.assistant.forget_face("maria")
    tsiv.learn_faces()
    assert not tsiv.count()


def test_whoever_is_forgotten_here_does_not_come_back(both):
    tsiv, fame = both
    add(fame, "maria", MARIA, 4)
    tsiv.learn_faces()
    assert "forgotten Maria's face" in tsiv.assistant.forget_face("maria")
    tsiv.learn_faces()
    assert not tsiv.count()


def test_two_different_people_with_one_name(both):
    tsiv, fame = both
    add(tsiv, "maria", MARIA, 3)
    add(fame, "maria", person(9), 3)
    said = tsiv.learn_faces()
    assert "somebody called Maria who looks different" in said and tsiv.count() == {"maria": 3}


def test_the_same_person_under_two_names_gets_the_one_used_here(both):
    tsiv, fame = both
    add(tsiv, "jimmy", MARIA, 3)
    add(fame, "dimitris", MARIA, 4)
    tsiv.learn_faces()
    assert tsiv.count() == {"jimmy": 7}


def test_nobody_becomes_the_owner_by_sending_a_name(both):
    """The owner's name with another face, or before the owner's face is known here."""
    tsiv, fame = both
    tsiv.store.set_state("owner", "tsiv")
    add(fame, "tsiv", FAME, 5)
    tsiv.learn_faces()
    assert not tsiv.count()
    add(tsiv, "tsiv", TSIV, 3)
    tsiv.learn_faces()
    assert tsiv.count() == {"tsiv": 3} and who(FAME(), tsiv.watcher.known_faces) != "tsiv"


def test_many_people_come_in_several_messages(both):
    tsiv, fame = both
    for n in range(12):
        add(fame, f"p{n}", person(100 + n), 10)
    tsiv.learn_faces()
    assert tsiv.count() == {f"p{n}": 10 for n in range(12)}
    asked = []
    near = tsiv.friends.link.near
    tsiv.friends.link.near = lambda *a, **k: (asked.append(a), near(*a, **k))[1]
    tsiv.learn_faces()
    assert len(asked) == 1      # nothing new, so only the list


@pytest.mark.parametrize("answer", [{}, {"model": "x", "people": []}, {"model": shared_faces._model(), "people": "no"}])
def test_another_version_or_nonsense_changes_nothing(both, answer):
    tsiv, fame = both
    add(fame, "fame", FAME, 5)
    tsiv.learn_faces()
    tsiv.friends.link.near = lambda *a, **k: ("answered", answer)
    assert "another version" in tsiv.learn_faces() and tsiv.count() == {"fame": 5}


def test_broken_numbers_are_left_out(both):
    tsiv, _ = both
    good = "a" * 12
    import base64
    pack = lambda v: base64.b64encode(np.asarray(v, "<f2").tobytes()).decode()
    rows = [{"id": good, "numbers": pack(FAME())}, {"id": "b" * 12, "numbers": pack([1.0] * 9)}, {"id": "c" * 12, "numbers": pack([float("nan")] * 128)},
            {"id": "d" * 12, "numbers": "%%"}, {"id": "e" * 12, "numbers": pack([0.0] * 128)}, 7, {"id": "f" * 12, "numbers": pack(FAME())}]
    assert list(SharedFaces._looks({"looks": rows}, [good, *(x * 12 for x in "bcde")])) == [good]


def test_ghost_mode_neither_tells_nor_learns(both):
    tsiv, fame = both
    add(fame, "fame", FAME, 5)
    fame.store.ghost = True
    assert "can't answer that just now" in tsiv.learn_faces()
    fame.store.ghost = False
    tsiv.store.ghost = True
    tsiv.learn_faces()
    assert not tsiv.count()


def test_by_voice_and_only_the_owner(both):
    tsiv, fame = both
    add(tsiv, "maria", MARIA, 3)
    add(tsiv, "tsiv", TSIV, 3)
    tsiv.store.set_state("owner", "tsiv")
    ask = tsiv.assistant.handle
    assert ask("don't share Maria's face").text == "Okay. Maria's face stays on this computer."
    fame.learn_faces()
    assert fame.count() == {"tsiv": 3}
    assert ask("share Maria's face").text == "Okay. Cheddars that share faces with this one may know Maria too."
    assert ask("don't share my face").text == "Okay. Tsiv's face stays on this computer."
    assert "Only Tsiv" in ask("share my face", Voice(object())).text
    assert ask("share Bob's face").text == "I don't know Bob's face."


def test_what_the_settings_page_shows(both):
    from test_server import Client

    from cheddar.server import App
    tsiv, fame = both
    add(tsiv, "fame", FAME, 3)
    add(fame, "fame", FAME, 5)
    tsiv.learn_faces()
    app = App(tsiv.assistant, port=0, quiet=True)
    app.start()
    try:
        web = Client(app)
        state = web("GET", "/api/settings")[1]
        face, friend = state["faces"][0], state["friends"]["friends"][0]
        assert (face["looks"], face["own"], face["from"], face["shared"]) == (8, 3, ["Fame"], True)
        assert friend["share"]["faces"] and friend["faces_said"] == "I know 1 person from Fame's Cheddar."
        web.post("/api/face/share", {"name": "fame", "on": False})
        face = web("GET", "/api/settings")[1]["faces"][0]
        assert (face["looks"], face["shared"]) == (3, False)
    finally:
        app.stop()


def test_it_happens_by_itself_when_it_is_switched_on(two):
    tsiv, fame = two
    add(fame, "fame", FAME, 5)
    fame.share(faces=True)
    tsiv.friends.set_sharing(tsiv.friend()["id"], faces=True)
    until = time.time() + 10
    while not tsiv.count() and time.time() < until:
        time.sleep(0.05)
    assert tsiv.count() == {"fame": 5}
