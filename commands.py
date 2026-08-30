"""
commands.py — every user command, shared verbatim by voice and text.

handle_command(text, ctx) is the single entry point. This file is
kept separate from cheddar.py specifically so voice and text input
cannot drift apart: both call this one handler with the same Context.

Camera/vision/audio capabilities are injected via Context as optional
callables. When one is missing (no camera attached, --text mode,
hardware not present) the relevant commands say so plainly instead of
crashing — see design principle 4 (degrade, don't crash).
"""

import re
from dataclasses import dataclass, field
from typing import Callable, Optional

import ghost as ghost_mod
import memory
import stash as stash_mod
from claude_router import CheddarConfigError

QUIT_WORDS = {"quit", "exit", "bye", "goodbye", "stop"}

_NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "couple": 2,
}

_CONFIDENCE_VERB = {
    "observed": "I observed",
    "remembered": "I remember",
    "estimated": "I estimate",
}


@dataclass
class Context:
    """Everything a command might need. Hardware pieces are optional
    callables so this same dataclass works with nothing attached
    (--text, no camera/mic) and with the full hardware stack."""

    conn: object
    room: str = memory.DEFAULT_ROOM

    # vision/camera, all Optional[Callable]
    get_frame: Optional[Callable] = None            # () -> bytes|ndarray|None (raw frame)
    identify_frame: Optional[Callable] = None        # (frame) -> str description
    find_in_frame: Optional[Callable] = None         # (frame, name) -> str position, or None
    save_snapshot: Optional[Callable] = None         # (frame) -> filename
    snapshot_url: Optional[Callable] = None          # (filename) -> full URL
    is_present: Optional[Callable] = None            # () -> True/False/None (None=unknown)

    ask_claude: Optional[Callable] = field(default=None)     # (text) -> str, defaults to router.ask
    extract_stash: Optional[Callable] = field(default=None)  # (text) -> dict, defaults to router


def _default_ask(text):
    import claude_router
    return claude_router.ask(text)


def _default_extract(text):
    import claude_router
    return claude_router.extract_stash_json(text)


def _ask(ctx, text):
    fn = ctx.ask_claude or _default_ask
    return fn(text)


def _extract(ctx, text):
    fn = ctx.extract_stash or _default_extract
    return fn(text)


# --------------------------------------------------------------------------
# small text helpers
# --------------------------------------------------------------------------

def _strip_article(s):
    return re.sub(r"^(my|the|a|an)\s+", "", s.strip())


def _normalize(text):
    """Fold common voice/typo variants onto their canonical form."""
    t = text.strip().lower()
    t = re.sub(r"[?.!]+$", "", t)
    t = re.sub(r"\bwhat's\b", "what is", t)
    t = re.sub(r"\bwhats\b", "what is", t)
    t = re.sub(r"\bwhere's\b", "where is", t)
    t = re.sub(r"\bwheres\b", "where is", t)
    t = re.sub(r"\bhow's\b", "how is", t)
    t = re.sub(r"\bforget\b", "remove", t)
    t = re.sub(r"\bdelete\b", "remove", t)
    t = re.sub(r"\blook for\b", "find", t)
    t = re.sub(r"\bscan for\b", "find", t)
    return t.strip()


def _word_to_int(word):
    word = word.strip().lower()
    if word.isdigit():
        return int(word)
    return _NUMBER_WORDS.get(word)


def _phrase_confidence(confidence):
    return _CONFIDENCE_VERB.get(confidence, "I'm not certain, but I think")


def _describe_object(row):
    verb = _phrase_confidence(row["confidence"])
    when = memory.humanize(row["last_seen_at"])
    return f"{verb} your {row['name']} was in the {row['room_name']}, {when}."


def _get_frame(ctx):
    if not ctx.get_frame:
        return None
    try:
        return ctx.get_frame()
    except Exception:
        return None


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------

def handle_command(text, ctx):
    raw = (text or "").strip()
    if not raw:
        return "I didn't catch that."

    norm = _normalize(raw)

    # Ghost mode toggle and meta commands always work, even in ghost mode.
    if re.fullmatch(r"ghost mode", norm):
        return _cmd_ghost_mode(ctx)
    if norm in {"help", "help me"}:
        return _cmd_help()
    if norm in QUIT_WORDS:
        return "Bye."

    if ghost_mod.is_active(ctx.conn):
        return (
            "Ghost mode is on, so I'm not observing or recording anything "
            "right now. Say ghost mode to turn it back off."
        )

    return _dispatch(raw, norm, ctx)


def _dispatch(raw, norm, ctx):
    # --- told memory (stash) trigger: checked before generic "what's in"
    if stash_mod.is_stash_trigger(raw):
        return _cmd_record_stash(raw, ctx)

    m = re.match(r"^i (?:took|used|removed|grabbed)\s+(.+)$", norm)
    if m:
        return _cmd_take_stash(m.group(1), ctx)

    m = re.match(r"^list (?:my )?stashes$", norm) or re.match(r"^what stashes(?: do i have)?$", norm)
    if m:
        return _cmd_list_stashes(ctx)

    m = re.match(r"^where can i find (?:the |a |an |my )?(.+)$", norm)
    if m:
        return _cmd_where_can_i_find(m.group(1), ctx)

    m = re.match(r"^what is in (?:the |my )?(.+)$", norm)
    if m:
        return _cmd_whats_in(m.group(1), ctx)

    m = re.match(r"^where is (?:my |the )?(.+)$", norm)
    if m:
        return _cmd_where_is(m.group(1), ctx)

    m = re.match(r"^show me (?:my |the )?(.+)$", norm)
    if m:
        return _cmd_show_me(m.group(1), ctx)

    if norm in {"what is this", "what's this"}:
        return _cmd_whats_this(ctx)

    m = re.match(r"^find (?:my |the )?(.+)$", norm)
    if m:
        return _cmd_find(m.group(1), ctx)

    m = re.match(r"^add (?:my |the |a |an )?(.+)$", norm)
    if m:
        return _cmd_add(m.group(1), ctx)

    m = re.match(r"^remove (?:my |the )?(.+)$", norm)
    if m:
        return _cmd_remove(m.group(1), ctx)

    if norm in {"what is in the room", "what is in my room", "what is tracked"}:
        return _cmd_room_contents(ctx)

    m = re.match(r"^when did i last use (?:my |the )?(.+)$", norm)
    if m:
        return _cmd_history(m.group(1), ctx)

    if norm in {"what is gathering dust", "what's gathering dust"}:
        return _cmd_gathering_dust(ctx)

    m = re.match(r"^remind me about (?:my |the )?(.+)$", norm)
    if m:
        return _cmd_remind(m.group(1), ctx)

    if norm in {"is anyone here", "is someone here", "anyone home", "is anyone home"}:
        return _cmd_presence(ctx)

    if norm in {"what happened", "what happened recently"}:
        return _cmd_what_happened(ctx)

    # Fallback: general reasoning via Claude.
    return _cmd_ask_claude(raw, ctx)


# --------------------------------------------------------------------------
# ghost / help
# --------------------------------------------------------------------------

def _cmd_ghost_mode(ctx):
    new_state = ghost_mod.toggle(ctx.conn)
    return "Ghost mode is on. I'm not observing or recording anything." if new_state \
        else "Ghost mode is off. I'm back to normal."


def _cmd_help():
    return (
        "You can say things like: what's this, find my keys, where is my "
        "wallet, add scooter, remove phone, what's in the room, when did I "
        "last use the soldering iron, what's gathering dust, remind me "
        "about my wallet, is anyone here, what happened, in the bed drawer "
        "I have three hdmi cables, where can I find the kingston stick, "
        "what's in the bed drawer, I took two hdmi cables, list my "
        "stashes, ghost mode, or quit."
    )


# --------------------------------------------------------------------------
# stash commands
# --------------------------------------------------------------------------

def _cmd_record_stash(raw, ctx):
    try:
        data = _extract(ctx, raw)
    except CheddarConfigError as e:
        return str(e)
    except Exception:
        return "I heard that as inventory but couldn't parse the items. Try again more simply."

    location = (data.get("location") or "").strip().lower()
    items = data.get("items") or []
    if not location or not items:
        return "I heard that as inventory but couldn't tell what or where. Try again more simply."

    added = stash_mod.add_items(ctx.conn, location, items)
    names = ", ".join(memory.pluralize(qty, name) for name, qty, _ in added)
    return f"Got it - {names} in the {location}."


def _cmd_take_stash(rest, ctx):
    m = re.match(r"^(\d+|" + "|".join(_NUMBER_WORDS) + r")\s+(.+)$", rest.strip())
    if not m:
        return "How many, and of what? Try: I took 2 hdmi cables."
    qty = _word_to_int(m.group(1))
    item_query = _strip_article(m.group(2))
    if not qty:
        return "How many, and of what? Try: I took 2 hdmi cables."

    row, matched_name, remaining = stash_mod.decrement_item(ctx.conn, item_query, qty)
    if matched_name is None:
        return f"I don't have {item_query} noted in any stash."
    if remaining == 0:
        return f"Updated - no {matched_name} left."
    return f"Updated - {memory.pluralize(remaining, matched_name)} left in the {row['stash_name']}."


def _cmd_list_stashes(ctx):
    names = stash_mod.list_stashes(ctx.conn)
    if not names:
        return "You haven't told me about any stashes yet."
    return "Your stashes are: " + ", ".join(names) + "."


def _cmd_whats_in(place_raw, ctx):
    place = _strip_article(place_raw)
    if place in {"room", "here"}:
        return _cmd_room_contents(ctx)

    stash_name, items = stash_mod.stash_contents(ctx.conn, place)
    if not stash_name:
        return f"I don't have a stash called {place}."
    if not items:
        return f"The {stash_name} is empty, as far as I know."
    parts = []
    for it in items:
        desc = f" ({it['description']})" if it["description"] else ""
        parts.append(f"{memory.pluralize(it['quantity'], it['name'])}{desc}")
    return f"You told me you have {', '.join(parts)} in the {stash_name}."


def _cmd_where_can_i_find(query_raw, ctx):
    query = _strip_article(query_raw)

    row, score = stash_mod.find_item(ctx.conn, query)
    if row and score >= 0.5:
        when = memory.humanize(row["told_at"])
        desc = f" ({row['description']})" if row["description"] else ""
        return (
            f"You told me you have {memory.pluralize(row['quantity'], row['name'])}"
            f"{desc} in the {row['stash_name']}, {when}."
        )

    obj = memory.find_object(ctx.conn, query)
    if obj:
        return _describe_object(obj)

    if row and score > 0:
        desc = f" ({row['description']})" if row["description"] else ""
        return (
            f"I don't have {query} noted anywhere. The closest thing is "
            f"{memory.pluralize(row['quantity'], row['name'])}{desc} in the {row['stash_name']}."
        )

    return f"I don't have {query} noted anywhere, seen or told."


def _cmd_where_is(query_raw, ctx):
    query = _strip_article(query_raw)
    obj = memory.find_object(ctx.conn, query)
    if obj:
        return _describe_object(obj)

    row, score = stash_mod.find_item(ctx.conn, query)
    if row and score >= 0.5:
        desc = f" ({row['description']})" if row["description"] else ""
        when = memory.humanize(row["told_at"])
        return (
            f"You told me you have {memory.pluralize(row['quantity'], row['name'])}"
            f"{desc} in the {row['stash_name']}, {when}."
        )
    if row and score > 0:
        return (
            f"I don't have {query} noted anywhere. The closest thing is "
            f"{memory.pluralize(row['quantity'], row['name'])} in the {row['stash_name']}."
        )
    return f"I don't have {query} noted anywhere."


def _cmd_show_me(query_raw, ctx):
    query = _strip_article(query_raw)
    obj = memory.find_object(ctx.conn, query)
    if not obj or not obj["snapshot"]:
        return f"I don't have a picture of {query}."
    if ctx.snapshot_url:
        return f"Here's the frame I based that on: {ctx.snapshot_url(obj['snapshot'])}"
    return f"Here's the frame I based that on: /snapshot/{obj['snapshot']}"


def _cmd_whats_this(ctx):
    if not ctx.identify_frame:
        return "I don't have a camera connected, so I can't tell you what's in front of it."
    frame = _get_frame(ctx)
    if frame is None:
        return "The camera isn't giving me a frame right now."
    try:
        description = ctx.identify_frame(frame)
    except CheddarConfigError as e:
        return str(e)
    return f"{description} Say 'add' with a name to track it, or 'teach' if I got it wrong."


def _cmd_find(query_raw, ctx):
    query = _strip_article(query_raw)
    if not ctx.find_in_frame:
        return "I don't have a camera connected, so I can't scan for anything right now."
    frame = _get_frame(ctx)
    if frame is None:
        return "The camera isn't giving me a frame right now."
    position = ctx.find_in_frame(frame, query)
    if not position:
        return f"I couldn't find {query} in the current frame."
    return f"I found {query} {position}."


# --------------------------------------------------------------------------
# object memory commands
# --------------------------------------------------------------------------

def _cmd_add(name_raw, ctx):
    name = _strip_article(name_raw).lower()
    memory.add_object(ctx.conn, name, room=ctx.room)
    return f"Added {name} to the {ctx.room}."


def _cmd_remove(name_raw, ctx):
    name = _strip_article(name_raw).lower()
    row = memory.remove_object(ctx.conn, name)
    if not row:
        return f"I don't have {name} noted anywhere."
    return f"Removed {row['name']}."


def _cmd_room_contents(ctx):
    rows = memory.list_objects(ctx.conn, room=ctx.room)
    if not rows:
        return f"I don't have anything tracked in the {ctx.room}."
    parts = [f"your {r['name']} ({_phrase_confidence(r['confidence']).lower()})" for r in rows]
    return f"In the {ctx.room} I have " + ", ".join(parts) + "."


def _cmd_history(name_raw, ctx):
    name = _strip_article(name_raw).lower()
    obj = memory.find_object(ctx.conn, name)
    target = obj["name"] if obj else name
    events = memory.events_for_object(ctx.conn, target)
    if not events:
        return f"I don't have any history for {name}."
    total = len(events)
    recent = events[:2]
    when_parts = [memory.humanize(e["timestamp"]) for e in recent]
    return (
        f"I last saw your {target} {when_parts[0]}"
        + (f", and before that {when_parts[1]}" if len(when_parts) > 1 else "")
        + f". That's {memory.pluralize(total, 'sighting')} total."
    )


def _cmd_gathering_dust(ctx):
    rows = memory.stale_objects(ctx.conn, days=14)
    if not rows:
        return "Nothing has been gathering dust for 14 days or more."
    parts = [f"your {r['name']} ({memory.humanize(r['last_seen_at'])})" for r in rows]
    return "These haven't been seen in 14 days or more: " + ", ".join(parts) + "."


def _cmd_remind(name_raw, ctx):
    name = _strip_article(name_raw).lower()
    row = memory.set_important(ctx.conn, name)
    if not row:
        return f"I don't have {name} tracked yet, so I can't flag it."
    return f"Okay, I'll remind you about your {row['name']} when you leave."


def _cmd_presence(ctx):
    if not ctx.is_present:
        return "I don't have a camera connected, so I can't tell who's in the room."
    present = ctx.is_present()
    if present is None:
        return "I can't tell right now."
    return "Yes, someone's here." if present else "No, the room looks empty."


def _cmd_what_happened(ctx):
    events = memory.recent_events(ctx.conn, limit=5)
    if not events:
        return "Nothing has happened yet."
    verb = {"seen": "saw", "added": "added", "removed": "removed"}
    parts = [
        f"{verb.get(e['event_type'], e['event_type'])} your {e['object_name']} "
        f"({memory.humanize(e['timestamp'])})"
        for e in events
    ]
    return "Recently I " + ", ".join(parts) + "."


# --------------------------------------------------------------------------
# fallback: general reasoning
# --------------------------------------------------------------------------

def _cmd_ask_claude(raw, ctx):
    try:
        return _ask(ctx, raw)
    except CheddarConfigError as e:
        return str(e)
