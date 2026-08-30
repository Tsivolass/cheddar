"""
stash.py — "told" memory: drawers, boxes, quantities.

Cameras can't see inside a drawer, so this is the user narrating
inventory: "in the bed drawer I have 3 HDMI cables". Extraction is
delegated to Haiku via claude_router (extraction, not reasoning).
Trigger detection is deliberately conservative — see is_stash_trigger.
"""

import re

import memory

# A place phrase: "in the bed drawer", "in my toolbox".
_PLACE_RE = re.compile(r"\bin (?:the|my) [a-z0-9][a-z0-9 _'-]*")

# A possession phrase: "I have", "I keep", "I've got", "I'm keeping",
# but NOT "I have to" (that's an obligation, not inventory).
_POSSESSION_RE = re.compile(
    r"\bi(?:'ve| have| am| keep| got|'m)\b(?! to\b)"
    r"|\bi have\b(?! to\b)"
)


def is_stash_trigger(text):
    """True only if the sentence has BOTH a place phrase and a
    possession phrase. This keeps "where are my cables", "do I have
    any hdmi cables", "I have a headache", "I have to go out later",
    and "what is in the room" from ever being mistaken for inventory.
    """
    t = text.lower()
    if not _PLACE_RE.search(t):
        return False
    # possession must not be reduced to "i have to ..."
    if re.search(r"\bi have to\b", t) and not re.search(
        r"\bi(?:'ve| keep| got|'m keeping)\b", t
    ):
        return False
    return bool(_POSSESSION_RE.search(t))


def extract_place(text):
    """Best-effort place phrase for callers that need it without Claude."""
    m = _PLACE_RE.search(text.lower())
    if not m:
        return None
    place = m.group(0)[3:]  # strip leading "in "
    place = re.sub(r"^(the|my)\s+", "", place).strip()
    return place


# --------------------------------------------------------------------------
# storage
# --------------------------------------------------------------------------

def _get_or_create_stash(conn, name):
    row = conn.execute("SELECT id FROM stashes WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    cur = conn.execute("INSERT INTO stashes (name) VALUES (?)", (name,))
    conn.commit()
    return cur.lastrowid


def _find_existing_item(conn, stash_id, name):
    """Same-stash duplicate detection: adding 'hdmi cable' twice to the
    same drawer should combine quantities, not create two rows.

    Deliberately exact-name only (not memory.fuzzy_match): its
    shared-word fallback is right for resolving "phone" -> "cell
    phone", but wrong here — "display port cable" and "hdmi cable"
    share the word "cable" and must NOT be merged into one row.
    """
    row = conn.execute(
        "SELECT * FROM stash_items WHERE stash_id = ? AND name = ?", (stash_id, name)
    ).fetchone()
    return row


def add_items(conn, location, items):
    """Record items extracted from a told-memory sentence.

    `items` is a list of {"name", "quantity", "description"} dicts, as
    returned by claude_router.extract_stash_json.
    """
    stash_id = _get_or_create_stash(conn, location)
    ts = memory.now_iso()
    added = []
    for item in items:
        name = item["name"].strip().lower()
        if not name:
            continue
        quantity = int(item.get("quantity", 1))
        description = item.get("description", "")
        existing = _find_existing_item(conn, stash_id, name)
        if existing:
            new_qty = existing["quantity"] + quantity
            conn.execute(
                "UPDATE stash_items SET quantity = ?, description = ?, told_at = ? "
                "WHERE id = ?",
                (new_qty, description or existing["description"], ts, existing["id"]),
            )
            added.append((name, new_qty, description or existing["description"]))
        else:
            conn.execute(
                "INSERT INTO stash_items (stash_id, name, quantity, description, told_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (stash_id, name, quantity, description, ts),
            )
            added.append((name, quantity, description))
    conn.commit()
    return added


def list_stashes(conn):
    return [r["name"] for r in conn.execute("SELECT name FROM stashes ORDER BY name").fetchall()]


def stash_contents(conn, place_query):
    """Fuzzy-match a stash name and return (stash_name, [item rows])."""
    match = memory.fuzzy_match(place_query, list_stashes(conn))
    if not match:
        return None, []
    stash_id = conn.execute("SELECT id FROM stashes WHERE name = ?", (match,)).fetchone()["id"]
    items = conn.execute(
        "SELECT * FROM stash_items WHERE stash_id = ? ORDER BY name", (stash_id,)
    ).fetchall()
    return match, items


def _all_items(conn):
    return conn.execute(
        """
        SELECT stash_items.*, stashes.name AS stash_name
        FROM stash_items JOIN stashes ON stashes.id = stash_items.stash_id
        """
    ).fetchall()


# Generic container/category nouns. On their own they don't distinguish
# one stashed item from another (an "hdmi cable" and a "display port
# cable" both contain the word "cable"), so a query that overlaps a
# stash item ONLY on one of these must not be treated as a strong
# match — see design principle 2 (HDMI vs DisplayPort example).
_GENERIC_TOKENS = {
    "cable", "stick", "drive", "adapter", "charger", "cord", "dongle",
    "case", "box", "unit", "block", "item", "thing",
}


def _singularize(word):
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("es") and len(word) > 4 and word[-3] in "sxzh":
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    return word


def _match_tokens(text):
    return {_singularize(w) for w in memory.tokenize(text)}


def _weight(word):
    return 0.3 if word in _GENERIC_TOKENS else 1.0


def _score(item_tokens, query_tokens):
    """Match-coverage score, not a single yes/no threshold: how much
    of what the user asked for (weighted by how distinguishing each
    word is) is actually covered by this item."""
    if not query_tokens:
        return 0.0
    overlap = item_tokens & query_tokens
    overlap_weight = sum(_weight(w) for w in overlap)
    query_weight = sum(_weight(w) for w in query_tokens)
    return overlap_weight / query_weight if query_weight else 0.0


def find_item(conn, query, min_coverage=0.5):
    """Match on ANY distinguishing word: name, brand, colour, capacity.

    Returns (best_row, score) for the best-covering match, whether or
    not it clears min_coverage — callers decide how to phrase a weak
    match. (None, 0.0) if there is nothing to compare against.
    """
    query_tokens = _match_tokens(query)
    best_row, best_score = None, 0.0
    for row in _all_items(conn):
        haystack = f"{row['name']} {row['description']}"
        item_tokens = _match_tokens(haystack)
        score = _score(item_tokens, query_tokens)
        if score > best_score:
            best_row, best_score = row, score
    return best_row, best_score


def decrement_item(conn, query, quantity_taken):
    """'i took 2 hdmi cables' — reduce quantity, delete row at zero.

    Returns (row_or_None_if_deleted, matched_name, remaining_qty) or
    (None, None, None) if nothing matched.
    """
    row, score = find_item(conn, query)
    if not row or score < 0.34:
        return None, None, None
    remaining = row["quantity"] - quantity_taken
    if remaining <= 0:
        conn.execute("DELETE FROM stash_items WHERE id = ?", (row["id"],))
        conn.commit()
        return None, row["name"], 0
    conn.execute("UPDATE stash_items SET quantity = ? WHERE id = ?", (remaining, row["id"]))
    conn.commit()
    return row, row["name"], remaining
