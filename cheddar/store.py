"""Everything Cheddar remembers, in one SQLite file.

`source` says how a fact was learned and is never upgraded by accident:
  'seen'  a camera observed it
  'told'  the user said so
Snapshots are ordinary JPEGs in a folder beside the database.
"""

import json
import os
import re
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
CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    tier TEXT NOT NULL CHECK (tier IN ('trusted', 'bypass')),
    embedding BLOB NOT NULL,
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS spend (month TEXT PRIMARY KEY, usd REAL NOT NULL);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

MAX_SNAPSHOTS = 60
FRESH = 90  # seconds; after this, a sighting no longer counts as "I can see it"
KEEP_EVENTS_DAYS = 365


class GhostModeError(Exception):
    """Raised when something tries to record while ghost mode is on."""


def in_view(row):
    """Seen a moment ago. The visible flag alone goes stale if the camera dies."""
    return bool(row["visible"]) and time.time() - row["last_seen"] < FRESH


def _blob(vector):
    return None if vector is None else np.asarray(vector, np.float32).tobytes()


def _vector(blob):
    return None if blob is None else np.frombuffer(blob, np.float32)


class Store:
    """Thread-safe: vision, voice and web threads share one instance."""

    def __init__(self, folder, room="bedroom"):
        self.folder = Path(folder)
        self.snapshots = self.folder / "snapshots"
        self.snapshots.mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            os.chmod(self.folder, 0o700)  # pictures of someone's bedroom
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.folder / "cheddar.db", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA secure_delete = ON")
        with self.db:
            self.db.executescript(SCHEMA)
            self.db.execute("INSERT OR IGNORE INTO rooms (name) VALUES (?)", (room,))
            self.db.execute("DELETE FROM events WHERE at < ?", (time.time() - KEEP_EVENTS_DAYS * 86400,))
        self.room = room
        self.room_id = self._one("SELECT id FROM rooms WHERE name = ?", room)["id"]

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
            with self.db:
                return self.db.execute(sql, args)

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

    def objects(self, visible=None):
        rows = self._all("SELECT * FROM objects WHERE room_id = ? ORDER BY last_seen DESC", self.room_id)
        return [r for r in rows if visible is None or bool(r["visible"]) == visible]

    def object(self, object_id):
        return self._one("SELECT * FROM objects WHERE id = ?", object_id)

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

    def save_sighting(self, object_id, name, label, place, box, snapshot=None, embedding=None, at=None):
        """Record that the camera sees something. Returns the object id."""
        at = at or time.time()
        box_json = json.dumps([round(float(v), 4) for v in box])
        if object_id is None:
            return self._write(
                "INSERT INTO objects (room_id, name, label, source, place, box, visible, first_seen, last_seen, snapshot, embedding)"
                " VALUES (?, ?, ?, 'seen', ?, ?, 1, ?, ?, ?, ?)",
                self.room_id, name, label, place, box_json, at, at, snapshot, _blob(embedding)).lastrowid
        self._write(
            "UPDATE objects SET name = ?, label = ?, source = 'seen', place = ?, box = ?, visible = 1, last_seen = ?,"
            " snapshot = COALESCE(?, snapshot), embedding = COALESCE(?, embedding) WHERE id = ?",
            name, label, place, box_json, at, snapshot, _blob(embedding), object_id)
        return object_id

    def set_place(self, object_id, place):
        self._write("UPDATE objects SET place = ? WHERE id = ?", place, object_id)

    def touch(self, object_ids, at=None):
        if object_ids:
            marks = ",".join("?" * len(object_ids))
            self._write(f"UPDATE objects SET last_seen = ?, visible = 1 WHERE id IN ({marks})", at or time.time(), *object_ids)

    def mark_gone(self, object_id):
        self._write("UPDATE objects SET visible = 0 WHERE id = ?", object_id)

    def nothing_visible(self):
        """On start-up we have not looked yet, so nothing can be claimed as in view."""
        with self.lock, self.db:
            self.db.execute("UPDATE objects SET visible = 0")

    def set_important(self, object_id, flag=True):
        self._write("UPDATE objects SET important = ? WHERE id = ?", int(flag), object_id)

    def rename_object(self, object_id, name):
        self._write("UPDATE objects SET name = ? WHERE id = ?", name, object_id)

    def remove_object(self, object_id):
        """Forget a thing, its history and its pictures."""
        with self.lock:
            row = self.object(object_id)
            if row is None:
                return None
            self._write("DELETE FROM objects WHERE id = ?", object_id)
            self._write("DELETE FROM events WHERE object_id = ?", object_id)
            if not any(r["name"] == row["name"] for r in self.objects()):
                self._write("DELETE FROM events WHERE name = ?", row["name"])
            # Older pictures don't record what they were taken for, so keep only those in use.
            in_use = {r["snapshot"] for r in self._all("SELECT snapshot FROM objects")}
            for path in self.snapshots.glob("*.jpg"):
                if path.name not in in_use:
                    path.unlink(missing_ok=True)
            self._flush()
            return row

    def _flush(self):
        """Deleted text otherwise lingers in SQLite's write-ahead log."""
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()

    @staticmethod
    def embedding(row):
        return _vector(row["embedding"])

    # -- events ----------------------------------------------------------------

    def log(self, object_id, name, kind, place="", at=None):
        self._write("INSERT INTO events (object_id, name, kind, place, at) VALUES (?, ?, ?, ?, ?)",
                    object_id, name, kind, place, at or time.time())

    def events(self, limit=10, object_id=None, name=None):
        if object_id is not None:
            return self._all("SELECT * FROM events WHERE object_id = ? OR name = ? ORDER BY at DESC, id DESC LIMIT ?",
                             object_id, name, limit)
        return self._all("SELECT * FROM events ORDER BY at DESC, id DESC LIMIT ?", limit)

    def log_presence(self, state, at=None):
        self._write("INSERT INTO presence (state, at) VALUES (?, ?)", state, at or time.time())

    def last_presence(self):
        return self._one("SELECT * FROM presence ORDER BY at DESC, id DESC LIMIT 1")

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

    # -- taught objects and known voices ------------------------------------------

    def teach(self, name, embedding):
        self._write("INSERT INTO taught (name, embedding, at) VALUES (?, ?, ?)", name, _blob(embedding), time.time())

    def taught(self):
        """{name: matrix of example embeddings}"""
        out = {}
        for row in self._all("SELECT * FROM taught ORDER BY id"):
            out.setdefault(row["name"], []).append(_vector(row["embedding"]))
        return {name: np.stack(vectors) for name, vectors in out.items()}

    def forget_taught(self, name):
        with self.lock:
            count = self._write("DELETE FROM taught WHERE name = ?", name).rowcount
            self._flush()
            return count

    def enroll(self, name, tier, embedding):
        with self.lock:
            self._write("DELETE FROM people WHERE name = ?", name)
            self._write("INSERT INTO people (name, tier, embedding, at) VALUES (?, ?, ?, ?)",
                        name, tier, _blob(embedding), time.time())

    def people(self):
        return [(r["name"], r["tier"], _vector(r["embedding"])) for r in self._all("SELECT * FROM people ORDER BY id")]

    def remove_person(self, name):
        return self._write("DELETE FROM people WHERE LOWER(name) = LOWER(?)", name).rowcount

    # -- snapshots --------------------------------------------------------------------

    def save_snapshot(self, jpeg):
        with self.lock:
            if self.ghost:
                raise GhostModeError
            name = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.jpg"
            (self.snapshots / name).write_bytes(jpeg)
            files = sorted(self.snapshots.glob("*.jpg"), key=lambda p: p.stat().st_mtime)
            for old in files[:-MAX_SNAPSHOTS]:
                old.unlink(missing_ok=True)
            return name

    def snapshot_path(self, name):
        """The file for a snapshot name, or None. The strict pattern is what stops '../'."""
        if not name or not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}\.jpg", name):
            return None
        path = self.snapshots / name
        return path if path.is_file() else None

    def forget_everything(self):
        with self.lock:
            with self.db:
                for table in ("objects", "events", "presence", "stash_items", "stashes", "taught"):
                    self.db.execute(f"DELETE FROM {table}")
            for path in self.snapshots.glob("*.jpg"):
                path.unlink(missing_ok=True)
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
