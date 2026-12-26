import pytest

from cheddar.visits import Visits


@pytest.fixture
def visits(store):
    return Visits(store, "bedroom")


def test_a_visit_survives_a_turned_back(visits, store):
    assert visits.update(["maria"], 1, 100) == ["maria"]
    for now in range(103, 200, 3):
        assert visits.update([], 1, now) == []  # somebody is there, face not visible
    assert visits.names == ["maria"]
    visits.update([], 0, 210)
    assert visits.names == ["maria"]
    visits.update([], 0, 230)
    (row,) = store.visits()
    assert visits.names == [] and (row["name"], row["came"], row["seen"], row["gone"]) == ("maria", 100, 199, 1)


def test_one_leaves_and_one_stays(visits, store):
    visits.update(["maria", "tsiv"], 2, 0)
    for now in range(3, 40, 3):
        visits.update(["tsiv"], 1, now)
    assert visits.names == ["tsiv"]


def test_strangers_are_only_counted(visits, store):
    assert visits.update(["", ""], 2, 0) == [""]
    assert visits.stranger and visits.names == []
    assert visits.update(["", "maria"], 2, 3) == ["maria"]
    assert {v["name"] for v in store.visits()} == {"", "maria"}


def test_closing_says_nobody_is_here(visits, store):
    visits.update(["maria"], 1, 0)
    visits.close()
    assert store.visits()[0]["gone"] == 1 and visits.names == []
    visits.update(["maria"], 1, 50)
    store.ghost = True
    visits.close()  # must not write, and must not fail
    assert visits.names == []
