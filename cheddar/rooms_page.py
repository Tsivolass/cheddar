"""The page's side of rooms.py: the places to look, the furniture in the photo, and the evening while you are away."""

import base64
import math
from datetime import date, datetime

from . import CheddarError, furnish, measure, text, tools
from .api import Refused, _number, _switch, _text, read, write
from .pretend import TV
from .records import _picture
from .store import GhostModeError

tools.LIMITS.update({"/api/furnish/room": 12 << 20, "/api/furnish/piece": 16 << 20, "/api/furnish/look": 16 << 20})


def _part(app, name):
    found = getattr(app.assistant.tools, name)
    if found is None:
        raise Refused(409, "I can't do that in this mode.")
    return found


def _no_ghost(app):
    if app.store.ghost:
        raise GhostModeError


# -- a lost thing ------------------------------------------------------------------------------------------------------------------


@read("/api/hunt")
def hunt_now(app, query):
    hunt = app.assistant.tools.hunt
    if not hunt:
        return {"ready": False}
    search = hunt.current()
    out = {"ready": True, "claude": bool(app.assistant.brain and app.assistant.brain.available), "search": None}
    if search:
        out["search"] = {"name": search["name"], "asked": search["claude"], "seen": search["seen"],
                         "places": [{"place": p["place"], "room": p["room"], "why": [p["why"], *p["also"]], "picture": p["picture"] if app.store.snapshot_path(p["picture"]) else "",
                                     "link": p["link"], "no": p["no"], "now": n == search["at_place"]} for n, p in enumerate(search["places"])]}
    return out


def _search(app):
    hunt = _part(app, "hunt")
    search = hunt.current()
    if not search:
        raise Refused(409, "That search is over.")
    return hunt, search


@write("/api/hunt")
def hunt_start(app, data):
    hunt = _part(app, "hunt")
    _no_ghost(app)
    name = app.assistant._proper(text.strip_article(_text(data, "name", 40)))
    search, seen = hunt.begin(name)
    return {"text": seen[0] if seen else hunt.suggest(search)}


@write("/api/hunt/not")
def hunt_not_there(app, data):
    hunt, search = _search(app)
    number = _number(data, "id")
    if number >= len(search["places"]):
        raise Refused(404, "I don't have that any more.")
    hunt.shelf.change(search["id"], at_place=number)
    return {"text": hunt.not_there(hunt.current())}


@write("/api/hunt/found")
def hunt_found(app, data):
    hunt, search = _search(app)
    number, place, room = data.get("id"), _text(data, "place", 80, required=False), ""
    if number is not None:
        if _number(data, "id") >= len(search["places"]):
            raise Refused(404, "I don't have that any more.")
        place, room = search["places"][number]["place"], search["places"][number]["room"]
    elif not place:
        place, room = search["seen_at"]
    hunt.end(search, place, room)
    return {"text": "Good. I'll remember that." if place else "Good."}


@write("/api/hunt/claude")
def hunt_claude(app, data):
    hunt, search = _search(app)
    _no_ghost(app)
    if not app.assistant.brain or not app.assistant.brain.available:
        raise Refused(409, "I need Claude for that. You can put in a key on the Settings page.")
    return {"text": hunt.ask_claude(search)[0]}


# -- furniture ----------------------------------------------------------------------------------------------------------------------


@read("/api/furnish")
def furnished(app, query):
    found = app.assistant.tools.furnish
    if not found:
        return {"ready": False}
    room = found.room()
    house = app.assistant.house
    return {"ready": True, "room": room["id"] if room else 0, "measured": bool(room and room["floor"]),
            "version": repr((room and (room["id"], room["floor"]), [(p["id"], p["spot"]) for p in found.pieces.rows()])),
            "cameras": [w.name for w in house.working] if house and not app.store.ghost else [],
            "pieces": [{"id": p["id"], "name": p["name"], "w": round(p["w"] / 10), "h": round(p["h"] / 10), "d": round(p["d"] / 10)} for p in reversed(found.pieces.rows())]}


@write("/api/furnish/room")
def furnish_room(app, data):
    found = _part(app, "furnish")
    _no_ghost(app)
    name = _text(data, "camera", 60, required=False)
    if name:
        house = app.assistant.house
        watcher = next((w for w in (house.working if house else []) if w.name == name), None)
        frame = watcher.current() if watcher else None
        if frame is None:
            raise Refused(409, "That camera isn't working.")
        found.set_room(frame)
    else:
        frame = _picture(data)
        try:
            head = base64.b64decode(data.get("head") or "", validate=True)
        except (TypeError, ValueError):
            head = b""
        found.set_room(frame, measure.focal(head[:1 << 17], (frame.shape[1], frame.shape[0])))
    return {}


def _finite(value, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise Refused(400, "That isn't a number I can use.")
    return float(value)


def _points(data, count):
    given = data.get("points")
    if not (isinstance(given, list) and len(given) == count and all(isinstance(p, list) and len(p) == 2 for p in given)):
        raise Refused(400, "Put all the dots on the photo.")
    return [[_finite(v, -0.2, 1.2) for v in p] for p in given]


@write("/api/furnish/measure")
def furnish_measure(app, data):
    found, how = _part(app, "furnish"), _text(data, "how", 20)
    needed = {"floor": 4, "wall": 5, "door": 4, "door_straight": 2}.get(how)
    if not needed:
        raise Refused(400, "I don't know that way of measuring.")
    sheet = "card" if data.get("sheet") == "card" else "a4"
    door = _finite(data.get("door", 205), 100, 350) * 10
    try:
        return {"warning": found.measure(how, _points(data, needed), door, sheet)}
    except (ValueError, ZeroDivisionError, OverflowError, furnish.np.linalg.LinAlgError, furnish.cv2.error):
        raise Refused(400, "I can't measure with dots like that. Check that each one is on its corner.") from None


def _file(data):
    try:
        picture = furnish.decode(base64.b64decode(data.get("file") or "", validate=True))
    except (TypeError, ValueError, furnish.cv2.error):
        picture = None
    if picture is None:
        raise Refused(400, "I can't read that picture. A JPEG or a PNG works.")
    return picture


@write("/api/furnish/look")
def furnish_look(app, data):
    """A picture of furniture from a shop's page, with the sizes that the page says. Nothing is kept yet."""
    found = _part(app, "furnish")
    picture, sizes, title = furnish.from_shop(_text(data, "link", 1500))
    picture = found.faceless(picture)
    ok, png = furnish.cv2.imencode(".png", picture)
    return {"file": base64.b64encode(png.tobytes()).decode(), "name": title[:60], "sizes": {k: round(v / 10) for k, v in sizes.items()}}


@write("/api/furnish/piece")
def furnish_piece(app, data):
    found = _part(app, "furnish")
    _no_ghost(app)
    sides = {k: _finite(data.get(k), 1, 600) * 10 for k in "whd"}
    box = data.get("box")
    if box is not None:
        if not (isinstance(box, list) and len(box) == 4):
            raise Refused(400, "Draw a box around the furniture.")
        box = [_finite(v, 0, 1) for v in box]
    cutout = furnish.cut_out(_file(data), box)
    found.add_piece(cutout, _text(data, "name", 40, required=False) or "piece", sides["w"], sides["h"], sides["d"])
    return {}


@write("/api/furnish/move")
def furnish_move(app, data):
    _part(app, "furnish").move(_number(data, "id"), _finite(data.get("x"), -0.2, 1.2), _finite(data.get("y"), 0, 1.2))


@write("/api/furnish/fit")
def furnish_fit(app, data):
    a, b = _points(data, 2)
    return {"text": _part(app, "furnish").fit(a, b, _number(data, "id"))}


@write("/api/furnish/remove")
def furnish_remove(app, data):
    _part(app, "furnish").pieces.remove(_number(data, "id"))


@write("/api/furnish/clear")
def furnish_clear(app, data):
    _part(app, "furnish").clear()


def _furnished_picture(app, query):
    jpeg = _part(app, "furnish").picture()
    if not jpeg:
        raise CheddarError("There is no photo of the room yet.")
    return jpeg, "image/jpeg"


tools.FILES["/furnish.jpg"] = _furnished_picture


# -- while you are away -----------------------------------------------------------------------------------------------------------------


@read("/api/pretend")
def pretending(app, query):
    p = app.assistant.tools.pretend
    if not p:
        return {"ready": False}
    state, chosen = p.state, app.store.get_state("pretend lamps", [])
    clock = lambda m: text.clock(datetime(2000, 1, 1, m // 60 % 24, m % 60))
    return {"ready": True, "on": bool(state), "started": bool(state.get("started")), "learn": p.learning, "evenings": len(app.store.get_state("pretend days", {})),
            "until": f"{date.fromtimestamp(state['until']):%A} {date.fromtimestamp(state['until']).day} {date.fromtimestamp(state['until']):%B}" if state else "",
            "lamps": [{"name": lamp.name, "chosen": not chosen or lamp.name in chosen} for lamp in (p.lights.all() if p.lights else [])],
            "tv": app.store.get_state("pretend tv", False), "tv_there": bool(app.assistant.hands and app.assistant.hands.tv.known),
            "tonight": [f"{'The TV' if name == TV else text.capitalize(name)}: {clock(start)} to {clock(end)}" for name, start, end in sorted(p.plan(), key=lambda r: r[1])]}


@write("/api/pretend")
def pretend_switch(app, data):
    p = _part(app, "pretend")
    if not _switch(data, "on"):
        p.end()
        return {}
    _no_ghost(app)
    last = _text(data, "until", 10, required=False)
    try:
        moment = datetime.combine(date.fromisoformat(last), datetime.max.time().replace(microsecond=0)) if last else None
    except ValueError:
        raise Refused(400, "That isn't a date.") from None
    if moment and moment < datetime.fromtimestamp(p.clock()):
        raise Refused(400, "That day is already over.")
    p.begin(moment)
    return {}


@write("/api/pretend/set")
def pretend_set(app, data):
    p = _part(app, "pretend")
    learn, tv = _switch(data, "learn"), _switch(data, "tv")
    if learn is not None:
        p.learn(learn)
    if tv is not None:
        app.store.set_state("pretend tv", tv)
    lamps = data.get("lamps")
    if lamps is not None:
        if not isinstance(lamps, list) or not all(isinstance(n, str) for n in lamps):
            raise Refused(400, "That isn't a list of lamps.")
        app.store.set_state("pretend lamps", [n[:80] for n in lamps][:60])
    return {}
