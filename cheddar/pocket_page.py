"""The app's own page (/pocket), and what its widgets ask for."""

import re

from . import text, tools, whereabouts
from .api import Refused, _box, _name, _number, _switch, _text, read, write
from .records import _picture

tools.LIMITS.update({"/api/pocket/photo": 12 << 20})


def _part(app, name="pocket"):
    found = getattr(app.assistant.tools, name)
    if found is None:
        raise Refused(409, "I can't do that in this mode.")
    return found


def _phone(app, data):
    """The id of the phone that asks, if it is one of mine."""
    number = data.get("phone")
    phones = app.assistant.tools.phones
    return number if isinstance(number, str) and phones and number in phones.lines.known() else None


@read("/api/pocket")
def state(app, query):
    return _part(app).glance()


@read("/api/pocket/photos")
def photos(app, query):
    return {"photos": [{"id": p["id"], "picture": p["picture"], "words": text.capitalize(p["note"] or p["name"] or "Photo"), "place": text.capitalize(whereabouts.to(p["place"])) if p["place"] else "",
                        "ago": text.humanize(p["at"])} for p in _part(app).photos.rows()]}


@write("/api/pocket/photo")
def photo(app, data):
    """`do`: what, remember or learn. For learn: `still` and the `box` that it found, to be sent to /api/pocket/learn with a name."""
    part, do = _part(app), data.get("do")
    if do not in ("what", "remember", "learn"):
        raise Refused(400, "What should I do with it?")
    frame, note = _picture(data), _text(data, "note", 200, required=False)
    if do == "learn":
        still, box = part.begin(frame)
        return {"still": still, "box": box}
    if do == "remember":
        words = part.remember(frame, note, _phone(app, data))
        app.note(f"cheddar: {words}")
        return {"text": words}
    words, name, mine = part.look(frame, note)
    app.note(f"cheddar: {words}")
    return {"text": words, "name": name, "mine": mine}


@write("/api/pocket/learn")
def learn(app, data):
    name = _name(app, data)
    words, file = _part(app).learn(_text(data, "still"), name, _box(data))
    app.note(f"cheddar: {words}", file)
    return {"text": words}


@write("/api/pocket/photos/remove")
def remove(app, data):
    _part(app).photos.remove(_number(data, "id"))
    return {}


@write("/api/pocket/buttons")
def buttons(app, data):
    said = data.get("buttons")
    if not isinstance(said, list) or not all(isinstance(s, str) for s in said):
        raise Refused(400, "Which buttons?")
    _part(app).choose([" ".join(s.split())[:80] for s in said if s.strip()])
    return {"buttons": _part(app).buttons()}


# -- places ------------------------------------------------------------------------------------------------------------------------------


@read("/api/places")
def places(app, query):
    return _part(app, "whereabouts").state()


@write("/api/places/save")
def save(app, data):
    part, name = _part(app, "whereabouts"), _text(data, "name", 40)
    number = _phone(app, data)
    if number and number not in part.sharing():
        raise Refused(409, "Switch on GPS first.")
    if number:
        part._ask(number)
    return {"text": part.save(name, number=number)}


@write("/api/places/remove")
def remove_place(app, data):
    part = _part(app, "whereabouts")
    row = part.places.get(_number(data, "id"))
    if not row:
        raise Refused(404, "I don't know that place any more.")
    part.forget_place(row)
    return {}


@write("/api/places/say")
def say(app, data):
    """Going somewhere, or being there at a time, from the buttons of a place."""
    row = _part(app, "whereabouts").places.get(_number(data, "id"))
    if not row:
        raise Refused(404, "I don't know that place any more.")
    part, clock = _part(app, "whereabouts"), data.get("clock")
    if clock is None:
        return {"text": part.going(row["name"])}
    found = whereabouts._moment(part, f"at {clock}") if isinstance(clock, str) and re.fullmatch(r"\d\d:\d\d", clock) else None
    if not found:
        raise Refused(400, "At what time?")
    days = data.get("days") or []
    if not isinstance(days, list) or not all(isinstance(d, int) and 0 <= d <= 6 for d in days):
        raise Refused(400, "On which days?")
    return {"text": part.plan(row["name"], found[0] if not days else None, clock if days else None, tuple(days))}


@write("/api/places/plan/remove")
def remove_plan(app, data):
    _part(app, "whereabouts").plans.remove(_number(data, "id"))
    return {}


@write("/api/places/switch")
def switch(app, data):
    which = data.get("which")
    if which not in whereabouts.SWITCHES:
        raise Refused(400, "Which switch?")
    _part(app, "whereabouts").switch(which, bool(_switch(data, "on")))
    return {}
