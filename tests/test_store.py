import sqlite3
import time

import numpy as np
import pytest

from cheddar.store import LOOSE_PICTURES, NOT_A_THING, PER_OBJECT, GhostModeError, Store, box_of

VECTOR = np.array([1.0, 0.0], np.float32)
BOX = (0.1, 0.2, 0.3, 0.4)

# The tables as the first release made them.
FIRST_RELEASE = """
CREATE TABLE rooms (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE objects (id INTEGER PRIMARY KEY, room_id INTEGER NOT NULL REFERENCES rooms(id), name TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '', source TEXT NOT NULL CHECK (source IN ('seen', 'told')), place TEXT NOT NULL DEFAULT '',
    box TEXT, visible INTEGER NOT NULL DEFAULT 0, important INTEGER NOT NULL DEFAULT 0, first_seen REAL NOT NULL,
    last_seen REAL NOT NULL, snapshot TEXT, embedding BLOB);
CREATE TABLE events (id INTEGER PRIMARY KEY, object_id INTEGER, name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('appeared', 'moved', 'gone', 'added', 'removed')), place TEXT NOT NULL DEFAULT '',
    at REAL NOT NULL);
CREATE TABLE presence (id INTEGER PRIMARY KEY, state TEXT NOT NULL CHECK (state IN ('arrived', 'left')), at REAL NOT NULL);
CREATE TABLE stashes (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE stash_items (id INTEGER PRIMARY KEY, stash_id INTEGER NOT NULL REFERENCES stashes(id) ON DELETE CASCADE,
    name TEXT NOT NULL, quantity INTEGER NOT NULL, description TEXT NOT NULL DEFAULT '', told_at REAL NOT NULL);
CREATE TABLE taught (id INTEGER PRIMARY KEY, name TEXT NOT NULL, embedding BLOB NOT NULL, at REAL NOT NULL);
CREATE TABLE people (id INTEGER PRIMARY KEY, name TEXT NOT NULL, tier TEXT NOT NULL CHECK (tier IN ('trusted', 'bypass')),
    embedding BLOB NOT NULL, at REAL NOT NULL);
CREATE TABLE spend (month TEXT PRIMARY KEY, usd REAL NOT NULL);
CREATE TABLE state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def test_a_memory_from_the_first_release_is_kept(tmp_path):
    folder, now = tmp_path / "old", time.time()
    (folder / "snapshots").mkdir(parents=True)
    file = "20261224-120000-abcdef.jpg"
    (folder / "snapshots" / file).write_bytes(b"picture")
    db = sqlite3.connect(folder / "cheddar.db")
    db.executescript(FIRST_RELEASE)
    db.execute("INSERT INTO rooms VALUES (1, 'bedroom')")
    db.execute("INSERT INTO objects VALUES (7, 1, 'blue mug', 'cup', 'seen', 'on the desk', '[0,0,1,1]', 0, 1, ?, ?, ?, ?)",
               (now, now, file, VECTOR.tobytes()))
    db.execute("INSERT INTO events VALUES (1, 7, 'blue mug', 'appeared', 'on the desk', ?)", (now,))
    db.execute("INSERT INTO presence VALUES (1, 'left', ?)", (now,))
    db.execute("INSERT INTO taught VALUES (1, 'blue mug', ?, ?)", (VECTOR.tobytes(), now))
    db.commit()
    db.close()
    for _ in range(2):  # and opening it again changes nothing
        store = Store(folder)
        assert [(r["name"], r["room"], r["important"]) for r in store.objects()] == [("blue mug", "bedroom", 1)]
        assert (store.events()[0]["room"], store.last_presence()["room"]) == ("bedroom", "bedroom")
        assert store.known()["blue mug"]["one"] == 1 and list(store.taught()) == ["blue mug"]
        assert [p["file"] for p in store.pictures(7)] == [file] and store.snapshot_path(file)
        store.teach("blue mug", VECTOR)
        store.remove_example(store.examples()[-1]["id"])
        store.close()


def sight(store, name="cup", **kw):
    file = store.save_snapshot(b"jpeg", BOX, name)
    return store.save_sighting(kw.pop("object_id", None), name, name, "on the desk", BOX, file, VECTOR, **kw)


def test_every_sighting_keeps_its_picture_up_to_a_limit(store):
    one = sight(store)
    for _ in range(PER_OBJECT + 5):
        sight(store, object_id=one)
    pictures = store.pictures(one)
    assert len(pictures) == PER_OBJECT and box_of(pictures[0]) == BOX
    assert store.object(one)["snapshot"] == pictures[0]["file"]
    for _ in range(LOOSE_PICTURES + 5):
        store.save_snapshot(b"jpeg")
    assert len(list(store.snapshots.glob("*.jpg"))) == PER_OBJECT + LOOSE_PICTURES
    assert len(store.pictures(one)) == PER_OBJECT  # answers in the conversation never push out memories


def test_pictures_used_for_training_outlive_the_thing(store):
    thing = sight(store)
    file = store.object(thing)["snapshot"]
    store.teach("cup", VECTOR, file, BOX)
    store.remove_object(thing)
    assert store.snapshot_path(file)
    store.forget_taught("cup")
    assert not store.snapshot_path(file)


def test_a_deleted_picture_is_really_gone(store):
    thing = sight(store)
    first = store.object(thing)["snapshot"]
    sight(store, object_id=thing)
    last = store.object(thing)["snapshot"]
    store.teach("cup", VECTOR, last, BOX)
    store.remove_picture(last)
    assert not store.snapshot_path(last) and store.object(thing)["snapshot"] == first
    assert store.examples()[0]["picture"] is None and "cup" in store.taught()


def test_merging_keeps_everything_and_the_newest_place(store):
    old, new = sight(store, at=time.time() - 100), sight(store, at=time.time())
    store.set_important(old)
    store.log(old, "cup", "appeared", "on the desk")
    store.log(new, "cup", "moved", "by the bed")
    store.set_place(new, "by the bed")
    store.merge_objects(old, [new])
    (row,) = store.objects()
    assert (row["id"], row["place"], row["important"], row["visible"]) == (old, "by the bed", 1, 1)
    assert len(store.pictures(old)) == 2 and len(store.events(9, old)) == 2


def test_renaming_carries_settings_and_history(store):
    store.teach("vape", VECTOR)
    store.describe("vape", category="vape", one=False, private=True)
    thing = sight(store, "vape")
    store.log(thing, "vape", "appeared")
    store.rename("vape", "Tsiv's mod")
    settings = store.known()["Tsiv's mod"]
    assert (settings["one"], settings["private"]) == (0, 1) and "vape" not in store.known()
    assert store.object(thing)["name"] == store.events()[0]["name"] == "Tsiv's mod" and "Tsiv's mod" in store.taught()


def test_ghost_mode_stops_every_new_kind_of_record(store):
    capture = store.add_capture("b", store.save_snapshot(b"jpeg"))
    store.ghost = True
    for write in (lambda: store.add_capture("b", "x"), lambda: store.add_face("maria", VECTOR), lambda: store.start_visit("", "bedroom", 1.0),
                  lambda: store.describe("cup", "x"), lambda: store.teach(NOT_A_THING, VECTOR), lambda: store.save_snapshot(b"x"),
                  lambda: store.remove_captures([capture])):
        with pytest.raises(GhostModeError):
            write()


def test_forget_everything_leaves_only_who_people_are(store):
    sight(store)
    store.add_capture("b", store.save_snapshot(b"jpeg"))
    store.teach("cup", VECTOR)
    store.start_visit("maria", "bedroom", time.time())
    store.add_face("Maria", VECTOR)
    store.forget_everything()
    assert not store.objects() and not store.captures() and not store.taught() and not store.known() and not store.visits()
    assert list(store.faces()) == ["maria"] and not list(store.snapshots.iterdir())


def test_forgetting_a_face_takes_the_name_off_the_visits(store):
    store.add_face("Maria", VECTOR)
    store.start_visit("maria", "bedroom", time.time())
    assert store.remove_face("MARIA") == 1
    assert [v["name"] for v in store.visits()] == [""] and not store.faces()


def test_rooms_go_missing_one_at_a_time(store):
    a, b = sight(store, room="bedroom"), sight(store, room="kitchen")
    store.nothing_visible("kitchen")
    assert store.object(a)["visible"] and not store.object(b)["visible"]
    assert [r["id"] for r in store.objects(room="kitchen")] == [b]
