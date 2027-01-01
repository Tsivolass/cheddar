"""Everything Cheddar remembers, in one SQLite file.

`source` says how a fact was learned and is never upgraded by accident:
  'seen'  a camera observed it
  'told'  the user said so
Snapshots are ordinary JPEGs in a folder beside the database.
"""

import contextlib
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from pathlib import Path

import numpy as np

from . import text

SCHEMA = """
CREATE TABLE IF NOT EXISTS rooms (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS objects (
    id INTEGER PRIMARY KEY,
    room_id INTEGER NOT NULL REFERENCES rooms(id),
    name TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL CHECK (source IN ('seen', 'told')),
    place TEXT NOT NULL DEFAULT '',
    box TEXT,
    visible INTEGER NOT NULL DEFAULT 0,
    important INTEGER NOT NULL DEFAULT 0,
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL,
    snapshot TEXT,
    embedding BLOB
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    object_id INTEGER,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('appeared', 'moved', 'gone', 'added', 'removed')),
    place TEXT NOT NULL DEFAULT '',
    at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS events_at ON events(at);
CREATE TABLE IF NOT EXISTS presence (
    id INTEGER PRIMARY KEY,
    state TEXT NOT NULL CHECK (state IN ('arrived', 'left')),
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS stashes (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS stash_items (
    id INTEGER PRIMARY KEY,
    stash_id INTEGER NOT NULL REFERENCES stashes(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    told_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS taught (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    embedding BLOB NOT NULL,
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS known (
    name TEXT PRIMARY KEY,
    category TEXT NOT NULL DEFAULT '',
    one INTEGER NOT NULL DEFAULT 1,
    private INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS pictures (
    file TEXT PRIMARY KEY,
    object_id INTEGER,
    name TEXT NOT NULL DEFAULT '',
    box TEXT,
    place TEXT NOT NULL DEFAULT '',
    at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS pictures_object ON pictures(object_id);
CREATE TABLE IF NOT EXISTS captures (
    id INTEGER PRIMARY KEY,
    batch TEXT NOT NULL,
    file TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    box TEXT,
    room TEXT NOT NULL DEFAULT '',
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS faces (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    vector BLOB NOT NULL,
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS visits (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    room TEXT NOT NULL,
    came REAL NOT NULL,
    seen REAL NOT NULL,
    gone INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    tier TEXT NOT NULL CHECK (tier IN ('trusted', 'bypass')),
    embedding BLOB NOT NULL,
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS doubts (
    object_id INTEGER PRIMARY KEY REFERENCES objects(id) ON DELETE CASCADE,
    guess TEXT NOT NULL,
    other TEXT NOT NULL DEFAULT '',
    at REAL NOT NULL,
    answered INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS borrowed (
    friend TEXT NOT NULL,
    remote TEXT NOT NULL,
    theirs TEXT NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    one INTEGER NOT NULL DEFAULT 1,
    embedding BLOB NOT NULL,
    picture TEXT,
    at REAL NOT NULL,
    PRIMARY KEY (friend, remote)
);
CREATE TABLE IF NOT EXISTS shared_faces (
    friend TEXT NOT NULL,
    remote TEXT NOT NULL,
    theirs TEXT NOT NULL,
    name TEXT NOT NULL,
    vector BLOB NOT NULL,
    PRIMARY KEY (friend, remote)
);
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY,
    words TEXT NOT NULL,
    who TEXT NOT NULL DEFAULT '',
    day TEXT NOT NULL DEFAULT '',
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS scenes (file TEXT PRIMARY KEY, camera TEXT NOT NULL, room TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS activity (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, program TEXT NOT NULL, project TEXT NOT NULL, start REAL NOT NULL, until REAL NOT NULL);
CREATE INDEX IF NOT EXISTS activity_until ON activity(until);
CREATE TABLE IF NOT EXISTS screens (
    id INTEGER PRIMARY KEY, program TEXT NOT NULL, title TEXT NOT NULL, site TEXT NOT NULL, words TEXT NOT NULL, at REAL NOT NULL, until REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS papers (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, about TEXT NOT NULL, words TEXT NOT NULL, day TEXT NOT NULL DEFAULT '',
    until TEXT NOT NULL DEFAULT '', deadline TEXT NOT NULL DEFAULT '', price TEXT NOT NULL DEFAULT '', picture TEXT, at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, project TEXT NOT NULL, words TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS loans (
    id INTEGER PRIMARY KEY, thing TEXT NOT NULL, who TEXT NOT NULL, mine INTEGER NOT NULL, key TEXT NOT NULL DEFAULT '', at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS workouts (id INTEGER PRIMARY KEY, exercise TEXT NOT NULL, reps INTEGER NOT NULL, seconds REAL NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS shelf (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, data TEXT NOT NULL, picture TEXT NOT NULL, at REAL NOT NULL);     -- see tools.Shelf
CREATE TABLE IF NOT EXISTS spend (month TEXT PRIMARY KEY, usd REAL NOT NULL);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

SCENE_DAYS = 3
LEARNED = ("outings", "always take", "never take", "done", "habits said", "fridge", "shopping", "entries", "sitting", "message names", "papers said", "loans said", "workout goal", "owner", "bypass")    # state that is a memory and not a setting

# Columns added after the first release. (table, column, definition)
ADDED = [("taught", "picture", "TEXT"), ("taught", "box", "TEXT"), ("taught", "by", "TEXT NOT NULL DEFAULT ''"),
         ("doubts", "asked", "INTEGER NOT NULL DEFAULT 0"),
         ("events", "room", "TEXT NOT NULL DEFAULT ''"), ("events", "who", "TEXT NOT NULL DEFAULT ''"),
         ("presence", "room", "TEXT NOT NULL DEFAULT ''"),
         ("events", "camera", "TEXT NOT NULL DEFAULT ''"), ("events", "box", "TEXT"), ("events", "since", "REAL"),
         ("papers", "done", "TEXT NOT NULL DEFAULT ''")]        # the deadline of what was paid or answered

NOT_A_THING = ""      # the name under which crops the user said are nothing are filed
NO_IDEA = "?"     # in doubts: no second guess
LOOSE_PICTURES = 60   # pictures that only back up an answer in the conversation
PER_OBJECT = 20       # newest pictures kept for each thing
MAX_PICTURES = 3000   # about 500 MB
FRESH = 90  # seconds; after this, a sighting no longer counts as "I can see it"
KEEP_EVENTS_DAYS = 365


class GhostModeError(Exception):
    """Raised when something tries to record while ghost mode is on."""


def in_view(row):
    """Seen a moment ago. The visible flag alone goes stale if the camera dies."""
    return bool(row["visible"]) and time.time() - row["last_seen"] < FRESH


def _box(box):
    return None if box is None else json.dumps([round(float(v), 4) for v in box])


def box_of(row):
    """The box stored with a row, as a tuple, or None."""
    return tuple(json.loads(row["box"])) if row["box"] else None


def _blob(vector):
    return None if vector is None else np.asarray(vector, np.float32).tobytes()


def _vector(blob):
    return None if blob is None else np.frombuffer(blob, np.float32)


def _delete(path):
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass  # on Windows, while something is reading it. The next sweep gets it


class Store:
    """Thread-safe: vision, voice and web threads share one instance."""

    def __init__(self, folder, room="bedroom"):
        self.folder = Path(folder)
        self.snapshots = self.folder / "snapshots"
        self.snapshots.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            os.chmod(self.folder, 0o700)  # pictures of someone's bedroom
        self.lock = threading.RLock()
        self._joined = False
        self.db = sqlite3.connect(self.folder / "cheddar.db", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA secure_delete = ON")
        with self.db:
            self.db.executescript(SCHEMA)
            self._upgrade(room)
            old = time.time() - KEEP_EVENTS_DAYS * 86400
            self.db.execute("DELETE FROM events WHERE at < ?", (old,))
            self.db.execute("DELETE FROM presence WHERE at < ?", (old,))
            self.db.execute("DELETE FROM visits WHERE seen < ?", (old,))
            self.db.execute("UPDATE visits SET gone = 1")  # whoever was here when we stopped may have left since
        self.room = room
        self.room_id = self.room_number(room)
        self._sweep()

    def _upgrade(self, room):
        """Bring a database from an earlier version up to date, keeping everything in it."""
        for table, column, definition in ADDED:
            if column not in {c["name"] for c in self.db.execute(f"PRAGMA table_info({table})")}:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
                if column == "room":
                    self.db.execute(f"UPDATE {table} SET room = ?", (room,))
        self.db.execute("INSERT OR IGNORE INTO known (name) SELECT DISTINCT name FROM taught WHERE name != ''")
        # Pictures from before this table existed have the box drawn into them already.
        self.db.execute("INSERT OR IGNORE INTO pictures (file, object_id, name, place, at)"
                        " SELECT snapshot, id, name, place, last_seen FROM objects WHERE snapshot IS NOT NULL")

    def room_number(self, name):
        with self.lock, self.db:
            self.db.execute("INSERT OR IGNORE INTO rooms (name) VALUES (?)", (name,))
            return self._one("SELECT id FROM rooms WHERE name = ?", name)["id"]

    def close(self):
        with self.lock:
            self.db.close()

    def _all(self, sql, *args):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def _one(self, sql, *args):
        with self.lock:
            return self.db.execute(sql, args).fetchone()

    def _write(self, sql, *args):
        """Every write of an observation or fact goes through here, so ghost mode
        cannot be bypassed by a caller that forgot to check."""
        with self.lock:
            if self.ghost:
                raise GhostModeError
            if self._joined:
                return self.db.execute(sql, args)
            with self.db:
                return self.db.execute(sql, args)

    @contextlib.contextmanager
    def _together(self):
        """Several writes that only make sense as a whole: all of them happen, or none."""
        with self.lock:
            if self._joined:
                yield
                return
            self._joined = True
            try:
                with self.db:
                    yield
            finally:
                self._joined = False
            if self._to_flush:
                self._to_flush = False
                self._flush()

    _to_flush = False

    def rows(self, sql, *args):
        return self._all(sql, *args)

    def put(self, sql, *args):
        """Something new to remember. Not in ghost mode."""
        return self._write(sql, *args)

    def drop(self, sql, *args):
        """Delete something, also in ghost mode."""
        with self.lock, self.db if not self._joined else contextlib.nullcontext():
            return self.db.execute(sql, args).rowcount

    # -- small persistent settings ------------------------------------------

    def get_state(self, key, default=None):
        row = self._one("SELECT value FROM state WHERE key = ?", key)
        return json.loads(row["value"]) if row else default

    def set_state(self, key, value):
        with self.lock, self.db:
            self.db.execute("INSERT INTO state VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                            (key, json.dumps(value)))

    @property
    def ghost(self):
        return bool(self.get_state("ghost", False))

    @ghost.setter
    def ghost(self, on):
        self.set_state("ghost", bool(on))

    def add_spend(self, usd):
        with self.lock, self.db:
            self.db.execute("INSERT INTO spend VALUES (?, ?) ON CONFLICT(month) DO UPDATE SET usd = usd + excluded.usd",
                            (time.strftime("%Y-%m"), usd))

    def spend(self):
        row = self._one("SELECT usd FROM spend WHERE month = ?", time.strftime("%Y-%m"))
        return row["usd"] if row else 0.0

    # -- objects -------------------------------------------------------------

    def objects(self, visible=None, room=None):
        """Everything known, newest first, with the name of the room in `room`."""
        rows = self._all("SELECT o.*, r.name AS room FROM objects o JOIN rooms r ON r.id = o.room_id ORDER BY last_seen DESC")
        return [r for r in rows if (visible is None or bool(r["visible"]) == visible) and (room is None or r["room"] == room)]

    def object(self, object_id):
        return self._one("SELECT o.*, r.name AS room FROM objects o JOIN rooms r ON r.id = o.room_id WHERE o.id = ?", object_id)

    def in_view(self):
        return [r for r in self.objects() if in_view(r)]

    def find_object(self, query, place=None):
        """(row, strength). Things in view beat things that are gone, then most recent.
        With a place, only things whose last known place mentions it."""
        rows = self.objects()
        if place:
            wanted = set(text.tokens(place))
            rows = [r for r in rows if wanted and wanted <= set(text.tokens(r["place"]))]
        best, strength = text.best_match(query, rows, name=lambda r: r["name"])
        if best is None:
            return None, text.NONE
        same = [r for r in rows if r["name"] == best["name"]]
        same.sort(key=lambda r: (not r["visible"], -r["last_seen"]))
        return same[0], strength

    def add_told_object(self, name):
        now = time.time()
        existing = next((r for r in self.objects() if text.same_exact(r["name"], name)), None)
        if existing:
            return existing, False
        cur = self._write("INSERT INTO objects (room_id, name, source, first_seen, last_seen) VALUES (?, ?, 'told', ?, ?)",
                          self.room_id, name, now, now)
        self.log(cur.lastrowid, name, "added")
        return self.object(cur.lastrowid), True

    def save_sighting(self, object_id, name, label, place, box, snapshot=None, embedding=None, at=None, room=None):
        """Record that the camera sees something. Returns the object id."""
        at = at or time.time()
        room_id = self.room_id if room is None else self.room_number(room)
        if object_id is None:
            object_id = self._write(
                "INSERT INTO objects (room_id, name, label, source, place, box, visible, first_seen, last_seen, snapshot, embedding)"
                " VALUES (?, ?, ?, 'seen', ?, ?, 1, ?, ?, ?, ?)",
                room_id, name, label, place, _box(box), at, at, snapshot, _blob(embedding)).lastrowid
        else:
            self._write(
                "UPDATE objects SET room_id = ?, name = ?, label = ?, source = 'seen', place = ?, box = ?, visible = 1,"
                " last_seen = ?, snapshot = COALESCE(?, snapshot), embedding = COALESCE(?, embedding) WHERE id = ?",
                room_id, name, label, place, _box(box), at, snapshot, _blob(embedding), object_id)
        if snapshot:
            self._write("UPDATE pictures SET object_id = ?, name = ?, place = ?, at = ? WHERE file = ?",
                        object_id, name, place, at, snapshot)
            self._prune()
        return object_id

    def set_place(self, object_id, place):
        self._write("UPDATE objects SET place = ? WHERE id = ?", place, object_id)

    def touch(self, object_ids, at=None):
        if object_ids:
            marks = ",".join("?" * len(object_ids))
            self._write(f"UPDATE objects SET last_seen = ?, visible = 1 WHERE id IN ({marks})", at or time.time(), *object_ids)

    def mark_gone(self, object_id):
        self._write("UPDATE objects SET visible = 0 WHERE id = ?", object_id)

    def not_visible(self, object_ids):
        """The camera that saw these was switched off. Nothing new is recorded, so this holds in ghost mode too."""
        with self.lock, self.db:
            self.db.executemany("UPDATE objects SET visible = 0 WHERE id = ?", [(i,) for i in object_ids])

    def nothing_visible(self, room=None):
        """On start-up we have not looked yet, so nothing can be claimed as in view."""
        with self.lock, self.db:
            if room is None:
                self.db.execute("UPDATE objects SET visible = 0")
            else:
                self.db.execute("UPDATE objects SET visible = 0 WHERE room_id = (SELECT id FROM rooms WHERE name = ?)", (room,))

    def set_important(self, object_id, flag=True):
        self._write("UPDATE objects SET important = ? WHERE id = ?", int(flag), object_id)

    def rename_object(self, object_id, name):
        with self._together():
            self._write("UPDATE objects SET name = ? WHERE id = ?", name, object_id)
            self._write("UPDATE events SET name = ? WHERE object_id = ?", name, object_id)
            self._write("UPDATE pictures SET name = ? WHERE object_id = ?", name, object_id)

    def remove_object(self, object_id):
        """Forget a thing, its history and its pictures."""
        with self.lock:
            row = self.object(object_id)
            if row is None:
                return None
            self._write("DELETE FROM objects WHERE id = ?", object_id)
            self._write("DELETE FROM events WHERE object_id = ?", object_id)
            self._write("DELETE FROM pictures WHERE object_id = ?", object_id)
            if not any(r["name"] == row["name"] for r in self.objects()):
                self._write("DELETE FROM events WHERE name = ?", row["name"])
            # Pictures shown in the conversation could have it in them, so none of those stay.
            self._write("DELETE FROM pictures WHERE object_id IS NULL")
            self._sweep()
            self._flush()
            return row

    def split_object(self, object_id, since, name):
        """What has gone by this record since a certain time was something else. The new thing gets
        that part of the history, and the old one goes back to where it really was last seen."""
        with self._together():
            row = self.object(object_id)
            new = self._write("INSERT INTO objects (room_id, name, label, source, place, box, visible, first_seen, last_seen,"
                              " snapshot, embedding) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", row["room_id"], name, row["label"],
                              row["source"], row["place"], row["box"], row["visible"], since, row["last_seen"], row["snapshot"],
                              row["embedding"]).lastrowid
            self._write("UPDATE pictures SET object_id = ?, name = ? WHERE object_id = ? AND at >= ?", new, name, object_id, since)
            # Being asked to keep track of it was always about the real one.
            self._write("UPDATE events SET object_id = ?, name = ? WHERE object_id = ? AND at >= ? AND kind != 'added'",
                        new, name, object_id, since)
            before = self.pictures(object_id)
            if before:
                self._write("UPDATE objects SET visible = 0, place = ?, last_seen = ?, snapshot = ?, box = ? WHERE id = ?",
                            before[0]["place"], before[0]["at"], before[0]["file"], before[0]["box"], object_id)
            elif last := self._one("SELECT * FROM events WHERE object_id = ? ORDER BY at DESC, id DESC LIMIT 1", object_id):
                self._write("UPDATE objects SET visible = 0, source = ?, place = ?, last_seen = ?, snapshot = NULL, box = NULL WHERE id = ?",
                            "told" if last["kind"] == "added" else "seen", last["place"], last["at"], object_id)
            else:
                self._write("DELETE FROM objects WHERE id = ?", object_id)
            return new

    def attach_picture(self, file, object_id):
        self._write("UPDATE pictures SET object_id = o.id, place = o.place, at = o.last_seen"
                    " FROM (SELECT id, place, last_seen FROM objects WHERE id = ?) AS o WHERE file = ?", object_id, file)

    def merge_objects(self, keep, others):
        """Several records turned out to be one thing: keep one, with everybody's history and pictures."""
        with self._together():
            rows = [r for r in map(self.object, {keep, *others}) if r]
            kept = self.object(keep)
            if kept is None:
                return
            # Having been told about it later says nothing about where it was seen.
            newest = max(rows, key=lambda r: (r["source"] == "seen", r["visible"], r["last_seen"]))
            self._write("UPDATE objects SET first_seen = ?, last_seen = ?, visible = ?, place = ?, box = ?, room_id = ?,"
                        " snapshot = ?, important = ?, source = ?, label = ?, embedding = ? WHERE id = ?",
                        min(r["first_seen"] for r in rows), newest["last_seen"], newest["visible"], newest["place"], newest["box"],
                        newest["room_id"], newest["snapshot"], max(r["important"] for r in rows), newest["source"],
                        newest["label"], newest["embedding"], keep)
            for r in rows:
                if r["id"] != keep:
                    self._write("UPDATE events SET object_id = ?, name = ? WHERE object_id = ?", keep, kept["name"], r["id"])
                    self._write("UPDATE pictures SET object_id = ?, name = ? WHERE object_id = ?", keep, kept["name"], r["id"])
                    self._write("DELETE FROM objects WHERE id = ?", r["id"])
        self._prune()

    def _flush(self):
        """Deleted text otherwise lingers in SQLite's write-ahead log."""
        if self._joined:        # not in the middle of something. `_together` does it at the end
            self._to_flush = True
            return
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()

    @staticmethod
    def embedding(row):
        return _vector(row["embedding"])

    # -- events ----------------------------------------------------------------

    def log(self, object_id, name, kind, place="", at=None, room=None, who="", camera="", box=None, since=None):
        """`who` is who was next to a thing when it disappeared, if anyone was. `box`: where in the picture of `camera` it was until then, or where
        it turned up. `since`: from when on it wasn't seen there, if that is known better than `at`."""
        self._write("INSERT INTO events (object_id, name, kind, place, at, room, who, camera, box, since) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    object_id, name, kind, place, at or time.time(), room or self.room, who, camera, _box(box), since)

    def events(self, limit=10, object_id=None, name=None):
        if object_id is not None:
            return self._all("SELECT * FROM events WHERE object_id = ? OR name = ? ORDER BY at DESC, id DESC LIMIT ?",
                             object_id, name, limit)
        return self._all("SELECT * FROM events ORDER BY at DESC, id DESC LIMIT ?", limit)

    def log_presence(self, state, at=None, room=None):
        self._write("INSERT INTO presence (state, at, room) VALUES (?, ?, ?)", state, at or time.time(), room or self.room)

    def last_presence(self, room=None):
        return self._one("SELECT * FROM presence WHERE room = COALESCE(?, room) ORDER BY at DESC, id DESC LIMIT 1", room)

    def emptied(self, room, since, within):
        """When a room emptied, if it did so soon after a certain time."""
        row = self._one("SELECT at FROM presence WHERE room = ? AND state = 'left' AND at BETWEEN ? AND ? ORDER BY at LIMIT 1",
                        room, since, since + within)
        return row and row["at"]

    # -- who was here. The name "" is somebody whose face is not known; nothing else is kept about them.

    def start_visit(self, name, room, at):
        return self._write("INSERT INTO visits (name, room, came, seen) VALUES (?, ?, ?, ?)", name, room, at, at).lastrowid

    def update_visit(self, visit_id, seen, gone=False):
        self._write("UPDATE visits SET seen = ?, gone = ? WHERE id = ?", seen, int(gone), visit_id)

    def end_visits(self, numbers):
        """Nobody is watching any more. This holds in ghost mode too: it records nothing new."""
        with self.lock, self.db:
            self.db.executemany("UPDATE visits SET gone = 1 WHERE id = ?", [(n,) for n in numbers])

    def visits(self, name=None, since=0.0, limit=50):
        """Newest first."""
        return self._all("SELECT * FROM visits WHERE name = COALESCE(?, name) AND seen >= ? ORDER BY seen DESC, id DESC LIMIT ?",
                         name, since, limit)

    # -- stashes: things the user told us about ---------------------------------

    def stashes(self):
        return self._all("SELECT s.*, COUNT(i.id) AS kinds FROM stashes s LEFT JOIN stash_items i ON i.stash_id = s.id"
                         " GROUP BY s.id ORDER BY s.name")

    def stash_items(self, stash_id=None):
        sql = "SELECT i.*, s.name AS place FROM stash_items i JOIN stashes s ON s.id = i.stash_id"
        if stash_id is None:
            return self._all(sql + " ORDER BY i.told_at DESC, i.id")
        return self._all(sql + " WHERE i.stash_id = ? ORDER BY i.id", stash_id)

    def add_stash_items(self, place, items):
        """items: [(name, quantity, description)]. Same name and description adds to the count."""
        place = place.strip().lower()
        now, saved = time.time(), []
        with self.lock:
            # Reuse "bed drawer" for "bed drawers", but never merge two different drawers.
            existing = next((s for s in self.stashes() if text.same_exact(s["name"], place)), None)
            stash_id = existing["id"] if existing else self._write(
                "INSERT INTO stashes (name) VALUES (?)", place).lastrowid
            for name, quantity, description in items:
                same = next((i for i in self.stash_items(stash_id)
                             if text.same_exact(i["name"], name)
                             and sorted(text.tokens(i["description"])) == sorted(text.tokens(description))), None)
                if same:
                    self._write("UPDATE stash_items SET quantity = quantity + ?, told_at = ? WHERE id = ?",
                                quantity, now, same["id"])
                    saved.append((same["id"], quantity))
                else:
                    cur = self._write("INSERT INTO stash_items (stash_id, name, quantity, description, told_at)"
                                      " VALUES (?, ?, ?, ?, ?)", stash_id, name, quantity, description, now)
                    saved.append((cur.lastrowid, quantity))
        return saved

    def take_stash_item(self, item_id, quantity):
        """Lower a count, deleting the row at zero. Returns how many are left."""
        with self.lock:
            row = self._one("SELECT * FROM stash_items WHERE id = ?", item_id)
            if row is None:
                return 0
            left = max(0, row["quantity"] - quantity)
            if left:
                self._write("UPDATE stash_items SET quantity = ? WHERE id = ?", left, item_id)
            else:
                self._write("DELETE FROM stash_items WHERE id = ?", item_id)
                self._write("DELETE FROM stashes WHERE id = ? AND NOT EXISTS"
                            " (SELECT 1 FROM stash_items WHERE stash_id = stashes.id)", row["stash_id"])
                self._flush()
            return left

    # -- things taught by example ------------------------------------------------------

    def teach(self, name, embedding, picture=None, box=None, by=""):
        """`by`: who said so, if it wasn't the user."""
        with self.lock:
            if name != NOT_A_THING:
                self._write("INSERT OR IGNORE INTO known (name) VALUES (?)", name)
            return self._write('INSERT INTO taught (name, embedding, at, picture, box, "by") VALUES (?, ?, ?, ?, ?, ?)',
                               name, _blob(embedding), time.time(), picture, _box(box), by).lastrowid

    def taught(self):
        """{name: matrix of example embeddings}. Under NOT_A_THING: what to ignore."""
        out = {}
        for row in self._all("SELECT * FROM taught ORDER BY id"):
            out.setdefault(row["name"], []).append(_vector(row["embedding"]))
        return {name: np.stack(vectors) for name, vectors in out.items()}

    def examples(self, name=None):
        return self._all('SELECT id, name, at, picture, box, "by" FROM taught WHERE name = COALESCE(?, name) ORDER BY id', name)

    def example(self, example_id):
        return self._one("SELECT * FROM taught WHERE id = ?", example_id)

    def move_example(self, example_id, name):
        with self.lock:
            if name != NOT_A_THING:
                self._write("INSERT OR IGNORE INTO known (name) VALUES (?)", name)
            self._write("UPDATE taught SET name = ? WHERE id = ?", name, example_id)

    def remove_example(self, example_id):
        with self.lock:
            self._write("DELETE FROM taught WHERE id = ?", example_id)
            self._sweep()
            self._flush()

    def forget_taught(self, name):
        with self.lock:
            count = self._write("DELETE FROM taught WHERE name = ?", name).rowcount
            self._write("DELETE FROM known WHERE name = ?", name)
            unwanted = {(r["friend"], r["theirs"]) for r in self._all("SELECT friend, theirs FROM borrowed WHERE name = ?", name)}
            if unwanted:
                refused = {tuple(r) for r in self.get_state("not_borrowed", [])} | unwanted
                self.set_state("not_borrowed", sorted(refused))
                count += self._write("DELETE FROM borrowed WHERE name = ?", name).rowcount
            self._sweep()
            self._flush()
            return count

    def known(self):
        """{name: row with category, one, private}. `one` is 1 for one particular object, 0 for a sort of thing.
        Names that only a friend's Cheddar taught us are in it as well."""
        rows = self._all("SELECT name, category, one, private FROM known UNION ALL SELECT name, MAX(category), MAX(one), 0"
                         " FROM borrowed WHERE name NOT IN (SELECT name FROM known) GROUP BY name ORDER BY category, name")
        return {r["name"]: r for r in rows}

    def describe(self, name, category=None, one=None, private=None):
        """Set what is known about a name. None leaves a setting as it is. A name never heard of
        is a sort of thing: one private cup doesn't mean there is only one cup."""
        one, private = (None if v is None else int(v) for v in (one, private))
        with self.lock:
            before = self.known().get(name)
            if before:  # it may be known only from a friend
                self._write("INSERT OR IGNORE INTO known (name, category, one) VALUES (?, ?, ?)", name, before["category"], before["one"])
            self._write("INSERT OR IGNORE INTO known (name, one) VALUES (?, EXISTS (SELECT 1 FROM taught WHERE name = ?))", name, name)
            self._write("UPDATE known SET category = COALESCE(?, category), one = COALESCE(?, one),"
                        " private = COALESCE(?, private) WHERE name = ?", category, one, private, name)

    def rename(self, old, new):
        """Use another name for something everywhere it appears."""
        if old == new:
            return
        with self._together():
            settings = self.known().get(old)
            if settings:
                self._write("INSERT OR IGNORE INTO known (name, category, one, private) VALUES (?, ?, ?, ?)",
                            new, settings["category"], settings["one"], settings["private"])
                self._write("DELETE FROM known WHERE name = ?", old)
            self._write("UPDATE known SET category = ? WHERE category = ?", new, old)
            for table in ("taught", "objects", "events", "pictures", "borrowed"):
                self._write(f"UPDATE {table} SET name = ? WHERE name = ?", new, old)

    # -- learned from a friend's Cheddar. Kept apart from what was taught here, so that it can follow every change there.

    def borrowed(self, friend=None):
        return self._all("SELECT rowid AS id, * FROM borrowed WHERE friend = COALESCE(?, friend) ORDER BY rowid", friend)

    def borrow(self, friend, names, examples):
        """Make what is borrowed from a friend match what they share now. `names`: [(their name, our name for it,
        category, one, [remote ids])]. `examples`: {remote id: (vector, jpeg or None)} for the ones we don't have yet."""
        kept = {i for *_, ids in names for i in ids}
        with self.lock:
            if self.ghost:
                raise GhostModeError
            pictures = {i: self._keep_picture(jpeg) for i, (_, jpeg) in examples.items() if jpeg and i in kept}
            with self._together():
                self._drop_borrowed([r["remote"] for r in self.borrowed(friend) if r["remote"] not in kept], friend)
                for theirs, name, category, one, ids in names:
                    for i in ids:
                        if i in examples:
                            self._write("INSERT OR REPLACE INTO borrowed (friend, remote, theirs, name, embedding, picture, at)"
                                        " VALUES (?, ?, ?, ?, ?, ?, ?)", friend, i, theirs, name, _blob(examples[i][0]),
                                        pictures.get(i), time.time())
                        self._write("UPDATE borrowed SET theirs = ?, name = ?, category = ?, one = ? WHERE friend = ? AND remote = ?",
                                    theirs, name, category, int(one), friend, i)
            self._sweep()

    def _drop_borrowed(self, remotes, friend):
        for i in remotes:
            self._write("DELETE FROM borrowed WHERE friend = ? AND remote = ?", friend, i)

    def give_back(self, friend):
        """Forget everything that came from a friend."""
        with self.lock, self.db:  # not a new record of anything, so this works in ghost mode too
            count = self.db.execute("DELETE FROM borrowed WHERE friend = ?", (friend,)).rowcount
            refused = [r for r in self.get_state("not_borrowed", []) if r[0] != friend]
        self.set_state("not_borrowed", refused)
        self._sweep()
        self._flush()
        return count

    # -- facts about people, as they told them ----------------------------------------------------------

    def facts(self):
        return self._all("SELECT * FROM facts ORDER BY at, id")

    def add_fact(self, words, who="", day=""):
        """`who` and `day` ("05-03") are for birthdays: a new one replaces the old one."""
        with self._together():
            self._write("DELETE FROM facts WHERE lower(words) = lower(?) OR day != '' AND ? != '' AND lower(who) = lower(?)", words, day, who)
            return self._write("INSERT INTO facts (words, who, day, at) VALUES (?, ?, ?, ?)", words, who, day, time.time()).lastrowid

    def remove_facts(self, ids):
        for number in ids:
            self._write("DELETE FROM facts WHERE id = ?", number)
        self._flush()

    # -- what each camera saw through the day, to compare with later -------------------------------------------

    def keep_scene(self, jpeg, camera, room, at=None):
        at = at or time.time()
        with self.lock:
            if self.ghost:
                raise GhostModeError
            file = self._keep_picture(jpeg)
            self._write("INSERT INTO scenes VALUES (?, ?, ?, ?)", file, camera, room, at)
            self.drop_scenes(at - SCENE_DAYS * 86400)

    def scenes(self, camera=None):
        return self._all("SELECT * FROM scenes WHERE ? IS NULL OR camera = ? ORDER BY at", camera, camera)

    def drop_scenes(self, before=None):
        """Delete those from before a time, or all of them."""
        with self.lock:
            old = [r["file"] for r in self._all("SELECT file FROM scenes WHERE ? IS NULL OR at < ?", before, before)]
            with self.db if not self._joined else contextlib.nullcontext():
                self.db.executemany("DELETE FROM scenes WHERE file = ?", [(f,) for f in old])
            if old:
                self._sweep(old)

    def _keep_picture(self, jpeg):
        file = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.jpg"
        (self.snapshots / file).write_bytes(jpeg)
        return file

    # -- what I was not sure about ---------------------------------------------------------------

    def wonder(self, object_id, guess, other=""):
        """Ask about a thing once for each guess. `other` is the second guess, or NO_IDEA if only the first is in doubt."""
        self._write("INSERT INTO doubts (object_id, guess, other, at) VALUES (?, ?, ?, ?) ON CONFLICT(object_id) DO UPDATE SET"
                    " guess = excluded.guess, other = excluded.other, at = excluded.at, answered = 0, asked = 0"
                    " WHERE guess != excluded.guess AND NOT (answered AND other = excluded.guess)", object_id, guess, other, time.time())

    def doubts(self):
        """Open questions, newest first."""
        return self._all("SELECT d.*, o.name FROM doubts d JOIN objects o ON o.id = d.object_id WHERE NOT d.answered"
                         " AND (d.guess != o.name OR d.other != '') AND o.snapshot IS NOT NULL ORDER BY d.at DESC LIMIT 60")

    def unsure_of(self, row):
        """Whether the word for this thing is only a guess, which nobody has confirmed yet."""
        return self._one("SELECT 1 FROM doubts WHERE object_id = ? AND guess = ? AND NOT answered", row["id"], row["name"]) is not None

    def asked_about(self, object_id):
        """Claude was asked about this one. Counts towards today."""
        with self.lock:
            self._write("UPDATE doubts SET asked = 1 WHERE object_id = ?", object_id)
            self.set_state("asked", {"day": time.strftime("%Y-%m-%d"), "count": self.asked_today() + 1})

    def asked_today(self):
        asked = self.get_state("asked", {})
        return asked.get("count", 0) if asked.get("day") == time.strftime("%Y-%m-%d") else 0

    def settle_doubt(self, object_id):
        self._write("UPDATE doubts SET answered = 1 WHERE object_id = ?", object_id)

    # -- pictures taken now, to be named later ----------------------------------------------

    def add_capture(self, batch, file, note="", box=None, room="", at=None):
        return self._write("INSERT INTO captures (batch, file, note, box, room, at) VALUES (?, ?, ?, ?, ?, ?)",
                           batch, file, note, _box(box), room, at or time.time()).lastrowid

    def captures(self):
        return self._all("SELECT * FROM captures ORDER BY at DESC, id DESC")

    def capture(self, capture_id):
        return self._one("SELECT * FROM captures WHERE id = ?", capture_id)

    def remove_captures(self, ids):
        with self.lock:
            for i in ids:
                self._write("DELETE FROM captures WHERE id = ?", i)
            self._sweep()

    # -- known voices and faces ----------------------------------------------------------------

    def enroll(self, name, tier, embedding):
        with self.lock:
            self._write("DELETE FROM people WHERE name = ?", name)
            self._write("INSERT INTO people (name, tier, embedding, at) VALUES (?, ?, ?, ?)",
                        name, tier, _blob(embedding), time.time())

    def hear_voice(self, name, embedding):
        """Another sentence of somebody whose voice is known. What I compare with is an average of the latest: one sentence alone is a poor picture of a voice."""
        with self.lock:
            row = next(iter(self._all("SELECT embedding FROM people WHERE name = ?", name)), None)
            if row:
                average = 0.75 * _vector(row["embedding"]) + 0.25 * embedding
                self._write("UPDATE people SET embedding = ? WHERE name = ?", _blob(average / (np.linalg.norm(average) or 1)), name)

    def people(self):
        return [(r["name"], r["tier"], _vector(r["embedding"])) for r in self._all("SELECT * FROM people ORDER BY id")]

    def remove_person(self, name):
        with self.lock:
            count = self._write("DELETE FROM people WHERE LOWER(name) = LOWER(?)", name).rowcount
            self._flush()
            return count

    def add_face(self, name, vector):
        self._write("INSERT INTO faces (name, vector, at) VALUES (?, ?, ?)", name.lower(), _blob(vector), time.time())

    def swap_face(self, name, vector):
        """Like `add_face`, for somebody with many looks already: it takes the place of the one that is most like another."""
        with self.lock:
            rows = self._all("SELECT id, vector FROM faces WHERE name = ? ORDER BY id", name.lower())
            looks = np.stack([_vector(r["vector"]) for r in rows])
            alike = looks @ looks.T - 2 * np.eye(len(rows))
            self._write("DELETE FROM faces WHERE id = ?", rows[int(np.argmax(alike.max(axis=1)))]["id"])
            self.add_face(name, vector)

    @staticmethod
    def _by_name(rows):
        out = {}
        for row in rows:
            out.setdefault(row["name"], []).append(_vector(row["vector"]))
        return {name: np.stack(vectors) for name, vectors in out.items()}

    def own_faces(self):
        """{name: matrix of example vectors}, only what was learned here."""
        return self._by_name(self._all("SELECT name, vector FROM faces ORDER BY id"))

    def faces(self, without=""):
        """The same with what other Cheddars know. `without`: leave this one's out."""
        with self.lock:
            return self._by_name([*self._all("SELECT name, vector FROM faces ORDER BY id"),
                                  *self._all("SELECT name, vector FROM shared_faces WHERE friend != ? ORDER BY rowid", without)])

    def shared_faces(self, friend=None):
        """[{"friend", "remote", "theirs", "name", "vector"}] that came from another Cheddar."""
        return [{**dict(r), "vector": _vector(r["vector"])} for r in self._all("SELECT * FROM shared_faces WHERE friend = COALESCE(?, friend) ORDER BY rowid", friend)]

    def keep_shared_faces(self, friend, rows):
        """All that is known from this friend: [(their id, their name, the name here, vector)]."""
        with self._together():
            self._write("DELETE FROM shared_faces WHERE friend = ?", friend)
            for remote, theirs, name, vector in rows:
                self._write("INSERT OR REPLACE INTO shared_faces (friend, remote, theirs, name, vector) VALUES (?, ?, ?, ?, ?)", friend, remote, theirs, name, _blob(vector))
        self._flush()

    def drop_faces(self, friend=None, name=None):
        with self.lock:
            count = self.drop("DELETE FROM shared_faces WHERE friend = COALESCE(?, friend) AND name = COALESCE(?, name)", friend, name)
            self._flush()
            return count

    def remove_face(self, name):
        with self.lock:
            count = self._write("DELETE FROM faces WHERE name = ?", name.lower()).rowcount
            elsewhere = self._write("DELETE FROM shared_faces WHERE name = ?", name.lower()).rowcount
            if elsewhere:       # or the next look at that other Cheddar brings them back
                self.set_state("faces kept apart", sorted({*self.get_state("faces kept apart", []), name.lower()}))
                count += elsewhere
            self._write("UPDATE visits SET name = '' WHERE name = ?", name.lower())
            shutil.rmtree(self.folder / "tape", ignore_errors=True)      # Rewind hides only faces that nobody taught me, so theirs is in there
            self._flush()
            return count

    # -- pictures ---------------------------------------------------------------------

    def save_snapshot(self, jpeg, box=None, name=""):
        """Keep a picture of the scene and, separately, where in it the thing is. Returns its file name."""
        with self.lock:
            if self.ghost:
                raise GhostModeError
            file = self._keep_picture(jpeg)
            self._write("INSERT INTO pictures (file, name, box, at) VALUES (?, ?, ?, ?)", file, name, _box(box), time.time())
            self._prune()
            return file

    def save_paper(self, jpeg):
        """The picture of a receipt or a letter. It stays for as long as the row that names it, so add that under the same lock."""
        with self.lock:
            if self.ghost:
                raise GhostModeError
            return self._keep_picture(jpeg)

    def picture(self, file):
        return self._one("SELECT * FROM pictures WHERE file = ?", file)

    def pictures(self, object_id):
        return self._all("SELECT * FROM pictures WHERE object_id = ? ORDER BY at DESC, file DESC", object_id)

    def picture_counts(self):
        return dict(tuple(r) for r in self._all("SELECT object_id, COUNT(*) FROM pictures WHERE object_id IS NOT NULL GROUP BY object_id"))

    def remove_picture(self, file):
        with self.lock:
            self._write("DELETE FROM pictures WHERE file = ?", file)
            self._write("DELETE FROM captures WHERE file = ?", file)
            self._write("UPDATE taught SET picture = NULL, box = NULL WHERE picture = ?", file)  # what was learned stays
            self._write("UPDATE objects SET snapshot = (SELECT file FROM pictures WHERE object_id = objects.id"
                        " ORDER BY at DESC LIMIT 1) WHERE snapshot = ?", file)
            self._sweep()

    def _prune(self):
        """Keep the newest pictures of each thing, and only the last few that belong to nothing."""
        doomed = [r["file"] for r in self._all(
            "SELECT file FROM (SELECT file, object_id, ROW_NUMBER() OVER (PARTITION BY object_id ORDER BY at DESC, rowid DESC) AS n,"
            " ROW_NUMBER() OVER (ORDER BY at DESC, rowid DESC) AS total FROM pictures)"
            " WHERE n > CASE WHEN object_id IS NULL THEN ? ELSE ? END OR total > ?", LOOSE_PICTURES, PER_OBJECT, MAX_PICTURES)]
        for file in doomed:
            self._write("DELETE FROM pictures WHERE file = ?", file)
        if doomed:
            self._sweep(doomed)

    def _sweep(self, files=None):
        """Delete picture files that nothing refers to any more."""
        used = {r[0] for r in self._all("SELECT file FROM pictures UNION SELECT file FROM captures"
                                        " UNION SELECT picture FROM taught UNION SELECT snapshot FROM objects"
                                        " UNION SELECT picture FROM borrowed UNION SELECT file FROM scenes UNION SELECT picture FROM papers UNION SELECT picture FROM shelf")}
        for path in (self.snapshots.glob("*.jpg") if files is None else [self.snapshots / f for f in files]):
            if path.name not in used:
                _delete(path)

    def replace_snapshot(self, file, jpeg):
        """Put a changed picture in the place of a kept one. False if it can't be done just now."""
        path = self.snapshot_path(file)
        with self.lock:
            if path is None:
                return True
            new = path.with_suffix(".new")
            try:
                new.write_bytes(jpeg)
                os.replace(new, path)
            except OSError:  # on Windows, while something is reading it
                _delete(new)
                return False
            return True

    def snapshot_path(self, name):
        """The file for a snapshot name, or None. The strict pattern is what stops '../'."""
        if not name or not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}\.jpg", name):
            return None
        path = self.snapshots / name
        return path if path.is_file() else None

    def forget_everything(self):
        with self.lock:
            with self.db:
                for table in ("objects", "events", "presence", "visits", "stash_items", "stashes", "taught", "known",
                              "pictures", "captures", "faces", "shared_faces", "doubts", "borrowed", "facts", "scenes",
                              "activity", "screens", "papers", "notes", "loans", "workouts", "shelf"):
                    self.db.execute(f"DELETE FROM {table}")
            self.set_state("apart", [])
            for key in LEARNED:
                self.db.execute("DELETE FROM state WHERE key = ?", (key,))
            self.db.commit()
            for path in self.snapshots.glob("*.jpg"):
                _delete(path)
            shutil.rmtree(self.folder / "tape", ignore_errors=True)     # Rewind
            self.db.execute("VACUUM")
            self._flush()

    # -- carrying over a version 1 database ------------------------------------------------

    def import_v1(self, path):
        """Copy told objects and stashes from the old cheddar_memory.db, once."""
        path = Path(path)
        if not path.is_file() or self.get_state("imported_v1"):
            return 0
        from datetime import datetime
        old = sqlite3.connect(path)
        old.row_factory = sqlite3.Row
        stamp = lambda iso: datetime.fromisoformat(iso).timestamp()
        count = 0
        try:
            for r in old.execute("SELECT * FROM objects"):
                seen = stamp(r["last_seen_at"])
                self._write("INSERT INTO objects (room_id, name, source, important, first_seen, last_seen)"
                            " VALUES (?, ?, ?, ?, ?, ?)", self.room_id, r["name"],
                            "seen" if r["confidence"] == "observed" else "told", r["important"], seen, seen)
                count += 1
            for r in old.execute("SELECT i.*, s.name AS place FROM stash_items i JOIN stashes s ON s.id = i.stash_id"):
                saved = self.add_stash_items(r["place"], [(r["name"], r["quantity"], r["description"] or "")])
                self._write("UPDATE stash_items SET told_at = ? WHERE id = ?", stamp(r["told_at"]), saved[0][0])
                count += 1
        except sqlite3.DatabaseError:
            return count
        finally:
            old.close()
        self.set_state("imported_v1", True)
        return count
