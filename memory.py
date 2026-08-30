"""
memory.py — Cheddar's core data layer.

Owns the single SQLite schema (rooms, objects, events, presence,
stashes, custom_objects, trusted_people, ghost_state) so there is
exactly one place that creates tables. Every other module that
touches cheddar_memory.db goes through get_connection() defined here.

Also owns the two things almost every command needs: fuzzy name
resolution (so "remove phone" finds a stored "cell phone") and human
timestamps (so replies never read out an ISO string).
"""

import re
import sqlite3
from datetime import datetime

DB_PATH = "cheddar_memory.db"
DEFAULT_ROOM = "bedroom"

SCHEMA = """
CREATE TABLE IF NOT EXISTS rooms (
    id   INTEGER PRIMARY KEY,
    name TEXT UNIQUE NOT NULL
);

CREATE TABLE IF NOT EXISTS objects (
    id           INTEGER PRIMARY KEY,
    name         TEXT UNIQUE NOT NULL,
    room_id      INTEGER NOT NULL REFERENCES rooms(id),
    last_seen_at TEXT NOT NULL,
    confidence   TEXT NOT NULL CHECK (confidence IN ('observed', 'remembered', 'estimated')),
    snapshot     TEXT,
    important    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY,
    object_name TEXT NOT NULL,
    room_name   TEXT NOT NULL,
    event_type  TEXT NOT NULL CHECK (event_type IN ('seen', 'removed', 'added')),
    timestamp   TEXT NOT NULL,
    note        TEXT
);

CREATE TABLE IF NOT EXISTS presence (
    id        INTEGER PRIMARY KEY,
    state     TEXT NOT NULL CHECK (state IN ('arrived', 'left')),
    timestamp TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stashes (
    id   INTEGER PRIMARY KEY,
    name TEXT UNIQUE NOT NULL
);

CREATE TABLE IF NOT EXISTS stash_items (
    id          INTEGER PRIMARY KEY,
    stash_id    INTEGER NOT NULL REFERENCES stashes(id),
    name        TEXT NOT NULL,
    quantity    INTEGER NOT NULL DEFAULT 1,
    description TEXT,
    told_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS custom_objects (
    id         INTEGER PRIMARY KEY,
    label      TEXT NOT NULL,
    embedding  BLOB NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trusted_people (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    tier       TEXT NOT NULL CHECK (tier IN ('trusted', 'bypass')),
    embedding  BLOB NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ghost_state (
    id     INTEGER PRIMARY KEY CHECK (id = 1),
    active INTEGER NOT NULL DEFAULT 0
);
"""

FILLER_WORDS = {
    "a", "an", "the", "my", "of", "is", "are", "was", "were", "in", "on",
    "at", "to", "for", "and", "or", "i", "it", "this", "that", "some",
    "any", "please", "do", "does", "did", "have", "has", "had", "got",
}


# --------------------------------------------------------------------------
# connection / schema
# --------------------------------------------------------------------------

def get_connection(db_path=DB_PATH):
    """Open (creating if needed) the Cheddar database and ensure schema."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    init_db(conn)
    return conn


def init_db(conn):
    conn.executescript(SCHEMA)
    conn.commit()
    _ensure_default_room(conn)
    _ensure_ghost_row(conn)


def _ensure_default_room(conn):
    conn.execute("INSERT OR IGNORE INTO rooms (name) VALUES (?)", (DEFAULT_ROOM,))
    conn.commit()


def _ensure_ghost_row(conn):
    conn.execute("INSERT OR IGNORE INTO ghost_state (id, active) VALUES (1, 0)")
    conn.commit()


def now_iso():
    return datetime.now().isoformat(timespec="seconds")


# --------------------------------------------------------------------------
# timestamps
# --------------------------------------------------------------------------

def _clock(dt):
    """12-hour clock, no leading zero: '8:17 PM'."""
    text = dt.strftime("%I:%M %p")
    return text.lstrip("0") or "0"


def humanize(iso_str, now=None):
    """Turn a stored ISO timestamp into a spoken-friendly phrase."""
    ts = datetime.fromisoformat(iso_str)
    now = now or datetime.now()
    delta = now - ts
    seconds = delta.total_seconds()

    if seconds < 0:
        seconds = 0

    if seconds < 45:
        return "just now"

    minutes = seconds / 60
    if minutes < 1.5:
        return "a minute ago"
    if minutes < 60:
        return f"{round(minutes)} minutes ago"

    hours = minutes / 60
    if hours < 1.5:
        return "an hour ago"
    if hours < 24:
        return f"{round(hours)} hours ago"

    day_diff = (now.date() - ts.date()).days
    clock = _clock(ts)
    if day_diff == 1:
        return f"yesterday at {clock}"
    if 0 < day_diff < 7:
        return f"{ts.strftime('%A')} at {clock}"
    return f"on {ts.strftime('%b')} {ts.day} at {clock}"


def pluralize(n, singular, plural=None):
    plural = plural or f"{singular}s"
    return f"{n} {singular if n == 1 else plural}"


# --------------------------------------------------------------------------
# fuzzy name resolution
# --------------------------------------------------------------------------

def fuzzy_match(query, candidates):
    """Resolve a spoken/typed name against known candidate names.

    Order: exact match -> substring either direction -> shared word.
    Ties are broken by preferring the shortest candidate. Returns None
    rather than guessing when nothing plausibly matches.
    """
    if not query or not candidates:
        return None

    q = query.strip().lower()
    if not q:
        return None

    pairs = [(c, c.strip().lower()) for c in candidates if c]

    exact = [c for c, cl in pairs if cl == q]
    if exact:
        return min(exact, key=len)

    substr = [c for c, cl in pairs if q in cl or cl in q]
    if substr:
        return min(substr, key=len)

    q_words = set(q.split())
    shared = [c for c, cl in pairs if q_words & set(cl.split())]
    if shared:
        return min(shared, key=len)

    return None


def tokenize(text):
    """Lowercase, strip punctuation, split, drop filler words."""
    text = re.sub(r"[^\w\s]", " ", text.lower())
    words = text.split()
    return [w for w in words if w not in FILLER_WORDS]


# --------------------------------------------------------------------------
# rooms
# --------------------------------------------------------------------------

def get_or_create_room(conn, name):
    row = conn.execute("SELECT id FROM rooms WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    cur = conn.execute("INSERT INTO rooms (name) VALUES (?)", (name,))
    conn.commit()
    return cur.lastrowid


# --------------------------------------------------------------------------
# objects
# --------------------------------------------------------------------------

def _object_names(conn):
    return [r["name"] for r in conn.execute("SELECT name FROM objects").fetchall()]


def _get_object_row(conn, name):
    return conn.execute(
        """
        SELECT objects.*, rooms.name AS room_name
        FROM objects JOIN rooms ON rooms.id = objects.room_id
        WHERE objects.name = ?
        """,
        (name,),
    ).fetchone()


def upsert_object(conn, name, room=DEFAULT_ROOM, confidence="remembered", snapshot=None):
    """Add or update an object. Used for manual adds and camera sightings."""
    room_id = get_or_create_room(conn, room)
    ts = now_iso()
    existing = conn.execute("SELECT snapshot FROM objects WHERE name = ?", (name,)).fetchone()
    if existing:
        conn.execute(
            """
            UPDATE objects
            SET room_id = ?, last_seen_at = ?, confidence = ?,
                snapshot = COALESCE(?, snapshot)
            WHERE name = ?
            """,
            (room_id, ts, confidence, snapshot, name),
        )
    else:
        conn.execute(
            """
            INSERT INTO objects (name, room_id, last_seen_at, confidence, snapshot, important)
            VALUES (?, ?, ?, ?, ?, 0)
            """,
            (name, room_id, ts, confidence, snapshot),
        )
    conn.commit()
    return _get_object_row(conn, name)


def record_observation(conn, name, room=DEFAULT_ROOM, snapshot=None):
    """Camera saw `name`. Always 'observed' confidence."""
    row = upsert_object(conn, name, room=room, confidence="observed", snapshot=snapshot)
    log_event(conn, name, room, "seen")
    return row


def add_object(conn, name, room=DEFAULT_ROOM):
    """User manually added `name`. 'remembered' confidence."""
    row = upsert_object(conn, name, room=room, confidence="remembered")
    log_event(conn, name, room, "added")
    return row


def find_object(conn, query):
    """Fuzzy-resolve query to a tracked object row, or None."""
    match = fuzzy_match(query, _object_names(conn))
    if not match:
        return None
    return _get_object_row(conn, match)


def remove_object(conn, query):
    """Fuzzy-remove a tracked object. Returns the removed row, or None."""
    row = find_object(conn, query)
    if not row:
        return None
    conn.execute("DELETE FROM objects WHERE id = ?", (row["id"],))
    conn.commit()
    log_event(conn, row["name"], row["room_name"], "removed")
    return row


def set_important(conn, query, flag=True):
    row = find_object(conn, query)
    if not row:
        return None
    conn.execute("UPDATE objects SET important = ? WHERE id = ?", (int(flag), row["id"]))
    conn.commit()
    return row


def list_objects(conn, room=None):
    if room:
        return conn.execute(
            """
            SELECT objects.*, rooms.name AS room_name
            FROM objects JOIN rooms ON rooms.id = objects.room_id
            WHERE rooms.name = ?
            ORDER BY objects.name
            """,
            (room,),
        ).fetchall()
    return conn.execute(
        """
        SELECT objects.*, rooms.name AS room_name
        FROM objects JOIN rooms ON rooms.id = objects.room_id
        ORDER BY objects.name
        """
    ).fetchall()


def important_objects(conn, room=None):
    rows = list_objects(conn, room=room)
    return [r for r in rows if r["important"]]


def stale_objects(conn, days=14):
    cutoff = datetime.now().timestamp() - days * 86400
    rows = list_objects(conn)
    out = []
    for r in rows:
        seen = datetime.fromisoformat(r["last_seen_at"]).timestamp()
        if seen < cutoff:
            out.append(r)
    out.sort(key=lambda r: r["last_seen_at"])
    return out


# --------------------------------------------------------------------------
# events
# --------------------------------------------------------------------------

def log_event(conn, object_name, room_name, event_type, note=None):
    conn.execute(
        "INSERT INTO events (object_name, room_name, event_type, timestamp, note) "
        "VALUES (?, ?, ?, ?, ?)",
        (object_name, room_name, event_type, now_iso(), note),
    )
    conn.commit()


def events_for_object(conn, object_name, limit=None):
    q = "SELECT * FROM events WHERE object_name = ? ORDER BY timestamp DESC"
    if limit:
        q += f" LIMIT {int(limit)}"
    return conn.execute(q, (object_name,)).fetchall()


def recent_events(conn, limit=10):
    return conn.execute(
        "SELECT * FROM events ORDER BY timestamp DESC LIMIT ?", (limit,)
    ).fetchall()


# --------------------------------------------------------------------------
# presence
# --------------------------------------------------------------------------

def log_presence(conn, state):
    conn.execute(
        "INSERT INTO presence (state, timestamp) VALUES (?, ?)", (state, now_iso())
    )
    conn.commit()


def last_presence(conn):
    return conn.execute(
        "SELECT * FROM presence ORDER BY timestamp DESC LIMIT 1"
    ).fetchone()
