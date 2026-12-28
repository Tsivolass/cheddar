"""The page's side of belongings.py: measuring on a photo, a photo from a shop, and the list for the insurance."""

import base64
import math

import cv2
import numpy as np

from . import CheddarError, belongings, measure, text, tools
from .api import Refused, _text, read, write
from .camera import encode_jpeg
from .fitting import SIDES, fits, said
from .insurance import AWAY
from .owned import Owned, cover, faceless
from .records import _picture

tools.LIMITS.update({"/api/fit/card": 12 << 20, "/api/fit/keep": 12 << 20, "/api/owned/look": 12 << 20})
KEPT = 1200         # longest side of a picture that is kept with a size


def _part(app, name):
    found = getattr(app.assistant.tools, name)
    if found is None:
        raise Refused(409, "I can't do that in this mode.")
    return found


def _finite(value, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise Refused(400, "That isn't a size I can use.")
    return float(value)


# -- will it fit? -----------------------------------------------------------------------------------------------------------------


@read("/api/fit")
def sizes(app, query):
    found = app.assistant.tools.sizes
    return {"ready": found is not None, "rows": [{"id": r["id"], "name": text.capitalize(r["name"]), "picture": r["picture"],
                                                  "sides": {s: said(r["sides"][s]) for s in SIDES if s in r["sides"]}} for r in (found.rows() if found else [])]}


def _corners(data, frame):
    given = data.get("corners")
    if not (isinstance(given, list) and len(given) == 4 and all(isinstance(p, list) and len(p) == 2 for p in given)):
        raise Refused(400, "I need the four corners of the card.")
    points = np.array([[_finite(v, -0.5, 1.5) for v in p] for p in given]) * (frame.shape[1], frame.shape[0])
    if cv2.contourArea(cv2.convexHull(points.astype(np.float32))) < 100 or not cv2.isContourConvex(measure.in_order(points).astype(np.int32)):
        raise Refused(400, "Put each of the four dots on its own corner of the card.")
    return points


@write("/api/fit/card")
def card(app, data):
    """Find the card in a photo, or take the corners that they put on it, and give back what the page needs to measure with it. Nothing is kept."""
    _part(app, "sizes")
    frame = _picture(data)
    height, width = frame.shape[:2]
    if "corners" in data:
        corners, exact = measure.placed(frame, _corners(data, frame))
        sure = True
    else:
        best = next(iter(measure.cards(frame)), None)
        if best is None or best.score < 0.6:
            return {"found": False}
        corners, exact, sure = best.corners, True, best.sure
    try:
        head = base64.b64decode(data.get("head") or "", validate=True)
    except (TypeError, ValueError):
        head = b""
    try:
        maps = measure.maps(corners, (width, height), measure.focal(head[:1 << 17], (width, height)), not exact)
    except (np.linalg.LinAlgError, ValueError, ZeroDivisionError, OverflowError, cv2.error):
        raise Refused(400, "I can't measure with a card in that shape. Put the dots on its four corners.") from None
    return {"found": True, "sure": sure, "corners": (corners / (width, height)).tolist(), "maps": maps, "width": width, "height": height,
            "handle": measure.HANDLE, "lens": measure.LENS}


@write("/api/fit/keep")
def keep(app, data):
    """Save sizes under a name. With a photo, the card in it is painted over and faces are hidden first."""
    found, sides = _part(app, "sizes"), data.get("sides")
    name = _text(data, "name", 60)
    if not isinstance(sides, dict) or not sides or any(s not in SIDES or not isinstance(v, dict) for s, v in sides.items()):
        raise Refused(400, "I need a width, a height or a depth.")
    sides = {s: (_finite(v.get("mm"), 0.5, 100_000), max(1.0, _finite(v.get("off", 1), 0, 50_000))) for s, v in sides.items()}
    jpeg = None
    if data.get("photo"):
        frame = _picture(data)
        corners = _corners(data, frame)
        cards = [c.corners for c in measure.cards(frame) if c.score > 0.6]
        try:
            frame = faceless(app.assistant.house, frame)
        except CheddarError:
            frame = None        # the size is worth keeping without the picture
        if frame is not None:
            for quad in [measure.in_order(corners), *cards]:
                cover(frame, quad)
            scale = min(1.0, KEPT / max(frame.shape[:2]))
            jpeg = encode_jpeg(cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA), 80)
    row = found.keep(name, sides, jpeg)
    return {"text": f"Saved. Ask me: will the {name.lower()} fit in the cupboard?" if not belongings.UPRIGHT.search(row["name"]) else f"Saved. Ask me: will the desk fit in {text.the(row['name'])}?"}


@write("/api/fit/remove")
def remove(app, data):
    number = data.get("id")
    if isinstance(number, bool) or not isinstance(number, int) or not _part(app, "sizes").shelf.remove(number):
        raise Refused(404, "That isn't there any more.")
    return {}


@write("/api/fit/check")
def check(app, data):
    rows = {r["id"]: r for r in _part(app, "sizes").rows()}
    thing, space = (rows.get(data.get(k)) if isinstance(data.get(k), int) else None for k in ("thing", "space"))
    if not thing or not space or thing is space:
        raise Refused(400, "Choose two different ones.")
    return {"text": fits(thing, space, "in")}


# -- do I have this already? ---------------------------------------------------------------------------------------------------------------


@write("/api/owned/look")
def look(app, data):
    """A photo from a shop, or of a part."""
    owned = _part(app, "owned")
    if app.store.ghost:
        raise Refused(409, "Ghost mode is on.")
    seen = owned.look(_picture(data))
    match = owned.find(seen)
    known = bool(seen.name)
    return {"text": Owned.words(match) if known or match else belongings.names_it(seen), "name": seen.name, "what": belongings.names_it(seen) if known else "", "picture": match.picture if match else None}


@write("/api/owned/shops")
def buy(app, data):
    a = app.assistant
    if not a.brain or not a.brain.available:
        raise Refused(409, "I need Claude to look for shops. You can put in a key on the Settings page.")
    return {"text": belongings.shops(a.brain, _text(data, "name", 80))}


# -- the list for the insurance ---------------------------------------------------------------------------------------------------------------


@read("/api/insurance")
def insurance(app, query):
    found = app.assistant.tools.insurance
    if found is None:
        return {"ready": False}
    entries = found.entries() if not found.busy or query.get("all") else None
    return {"ready": True, "busy": found.busy, "step": found.step, "trouble": found.trouble, "faces": bool(app.assistant.house and app.assistant.house.faces),
            "made": {"when": text.humanize(found.pdf[0]), "count": found.pdf[2]} if found.pdf else None,
            "entries": None if entries is None else [
                {"name": e["name"], "room": e["room"], "shown": text.capitalize(e["name"]), "count": e["count"], "where": e["place"], "on": e["on"], "value": e["typed"], "note": e["note"],
                 "private": e["private"], "guess": e["guess"], "receipt": "" if not e["paper"] else f"On the same receipt as {e['with']}" if e["with"] else e["paper"]["price"] or "Has a receipt",
                 "price": e["value"] if e["typed"] is None else None, "away": e["room"] == AWAY} for e in entries]}


@write("/api/insurance/change")
def insurance_change(app, data):
    found, what = _part(app, "insurance"), {}
    name, room = _text(data, "name", 400), _text(data, "room", 100)
    if not any((e["name"], e["room"]) == (name, room) for e in found.entries()):
        raise Refused(404, "I don't know that any more.")
    if "on" in data:
        if not isinstance(data["on"], bool):
            raise Refused(400, "On or off?")
        what["on"] = data["on"]
    if "value" in data:
        what["value"] = None if data["value"] is None else round(_finite(data["value"], 0, 10_000_000), 2)
    if "note" in data:
        what["note"] = _text(data, "note", 300, required=False)
    if what:
        found.change(name, room, **what)
    return {}


@write("/api/insurance/make")
def insurance_make(app, data):
    _part(app, "insurance").start()
    return {}


def _pdf(app, query):
    found = _part(app, "insurance")
    if not found.pdf:
        raise CheddarError("There is no list yet.")
    return found.pdf[1], "application/pdf"


tools.FILES["/insurance.pdf"] = _pdf
