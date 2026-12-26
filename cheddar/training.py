"""What things look like, from one Cheddar to another: the names, the recognition numbers and the cut-outs.

Only ever sent: things taught here by name, not marked private, with the part of the picture inside the box that was
drawn, and every face in it hidden. Only ever accepted: short names, 768 numbers and a small JPEG, which is taken apart
and written again before it is kept.
"""

import base64
import binascii
import hashlib
import re

import cv2
import numpy as np

from . import models, text
from .camera import decode_jpeg, encode_jpeg
from .detect import crop
from .faces import blur
from .link import clean
from .store import NOT_A_THING, box_of

NUMBERS = 768               # in one look at a thing
MOST_NAMES, MOST_LOOKS = 500, 2000
BATCH = 8                   # looks in one message
CUT = 240                   # longest side of a cut-out, in pixels
MOST_BYTES = 48 << 10       # in a cut-out
OWNED = re.compile(r"[^\W\d]+'s? .")


def model():
    """Numbers from another model mean nothing to this one."""
    return models.MODELS["embedder"][1][:12]


# -- sending ----------------------------------------------------------------------------------------


def _id(row):
    return hashlib.sha256(row["embedding"]).hexdigest()[:16]


def _offered(store):
    """{name: {id: row}} of everything that may be shared."""
    known, out = store.known(), {}
    for e in store.examples():
        settings = known.get(e["name"])
        if e["name"] != NOT_A_THING and not e["by"] and settings is not None and not settings["private"]:
            row = store.example(e["id"])
            out.setdefault(e["name"], {})[_id(row)] = row
    return out


def index(store):
    known = store.known()
    private = {n.lower() for n, k in known.items() if k["private"]}
    category = lambda n: "" if known[n]["category"].lower() in private else known[n]["category"]
    return {"model": model(), "names": [{"name": n, "category": category(n), "one": bool(known[n]["one"]), "ids": list(rows)}
                                        for n, rows in _offered(store).items()]}


def looks(store, house, wanted):
    """The numbers and cut-outs for these ids."""
    rows = {i: row for found in _offered(store).values() for i, row in found.items()}
    out = []
    for i in wanted[:BATCH]:
        if i in rows:
            vector = store.embedding(rows[i]).astype("<f2").tobytes()
            cut = cut_out(store, house, rows[i])
            out.append({"id": i, "numbers": base64.b64encode(vector).decode(), "cut": base64.b64encode(cut).decode() if cut else ""})
    return {"looks": out}


def cut_out(store, house, row):
    """The part inside the box as a small JPEG without faces, or None if that can't be made sure of."""
    path, box = store.snapshot_path(row["picture"]), box_of(row)
    if path is None or box is None or house is None or house.faces is None:
        return None
    try:
        frame = decode_jpeg(path.read_bytes())
    except OSError:
        return None
    if frame is None:
        return None
    for face in house.all_faces(frame):
        blur(frame, face)
    part = crop(frame, box, 0)
    scale = min(1.0, CUT / max(part.shape[:2]))
    if scale < 1:
        part = cv2.resize(part, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    jpeg = encode_jpeg(part, 82)
    return jpeg if len(jpeg) <= MOST_BYTES else None


# -- receiving. Nothing here is trusted. ------------------------------------------------------------------


def is_id(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{16}", value) is not None


def read_index(answer):
    """[(name, category, one, [ids])] from what a friend sent, or None if their numbers would mean nothing here."""
    if answer.get("model") != model():
        return None
    out, left, seen = [], MOST_LOOKS, set()
    for entry in answer["names"][:MOST_NAMES] if isinstance(answer.get("names"), list) else ():
        if not isinstance(entry, dict):
            continue
        name = text.tidy_name(clean(entry.get("name"), 60))
        ids = [i for i in entry["ids"] if is_id(i)] if isinstance(entry.get("ids"), list) else []
        ids = [i for i in dict.fromkeys(ids) if i not in seen][:left]
        if not name or name.lower() == "person" or not ids or not text.tokens(name):
            continue
        seen.update(ids)
        left -= len(ids)
        out.append((name, clean(entry.get("category"), 60), entry.get("one") is True, ids))
    return out


def read_looks(answer, asked):
    """{id: (vector, jpeg or None)} for the ones that were asked for and make sense."""
    out = {}
    for entry in answer["looks"][:BATCH] if isinstance(answer.get("looks"), list) else ():
        if isinstance(entry, dict) and entry.get("id") in asked:
            vector = _vector(entry.get("numbers"))
            if vector is not None:
                out[entry["id"]] = vector, _picture(entry.get("cut"))
    return out


def _bytes(value, most):
    if not isinstance(value, str) or len(value) > most * 4 // 3 + 4:
        return b""
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return b""


def _vector(value):
    raw = _bytes(value, NUMBERS * 2)
    if len(raw) != NUMBERS * 2:
        return None
    vector = np.frombuffer(raw, "<f2").astype(np.float32)
    length = float(np.linalg.norm(vector)) if np.isfinite(vector).all() else 0.0
    return vector / length if 0.9 < length < 1.1 else None


def _picture(value):
    raw = _bytes(value, MOST_BYTES)
    width, height = _jpeg_size(raw)
    if not 0 < width <= 2 * CUT or not 0 < height <= 2 * CUT:  # before unpacking: a small file can hold a huge picture
        return None
    try:
        frame = decode_jpeg(raw)
    except cv2.error:
        return None
    return None if frame is None else encode_jpeg(frame, 85)


def _jpeg_size(raw):
    """(width, height) as written in a JPEG's header, or (0, 0)."""
    at = 2
    while raw[:2] == b"\xff\xd8" and at + 9 <= len(raw) and raw[at] == 0xFF:
        kind, length = raw[at + 1], int.from_bytes(raw[at + 2:at + 4], "big")
        if kind in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(raw[at + 7:at + 9], "big"), int.from_bytes(raw[at + 5:at + 7], "big")
        if length < 2 or kind == 0xDA:
            break
        at += 2 + length
    return 0, 0


def our_name(store, friend, own, name, one):
    """What to call here what a friend calls `name`, or None to leave it out. Their "wallet" is not my wallet."""
    if own:
        return name  # another computer of the same person means the same things
    if one:
        return name if OWNED.match(name) else text.tidy_name(f"{friend}'s {name}")[:60]
    mine = store.known().get(name)
    return None if mine and mine["one"] and store.examples(name) else name  # a sort of thing for them, one thing for me
