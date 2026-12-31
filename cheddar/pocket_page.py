"""The app's own page (/pocket), and what its widgets ask for."""

import base64
import binascii
import re

from . import text, tools, whereabouts
from .api import Refused, _box, _name, _number, _switch, _text, read, write
from .records import _picture

tools.LIMITS.update({"/api/pocket/photo": 12 << 20, "/api/onthego/file": 28 << 20})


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


@write("/api/places/link")
def save_link(app, data):
    """A place that nobody has to be at: from a link to a map."""
    return {"text": _part(app, "whereabouts").save_link(_text(data, "name", 40), _text(data, "link", 3000))}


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


# -- on the way: tasks at places, the car, SOS, notes from without internet, what is shared, the remote -----------------------------------------


@read("/api/onthego")
def onthego(app, query):
    return _part(app, "onthego").state(query.get("phone", ""))


@write("/api/onthego/task/remove")
def remove_task(app, data):
    _part(app, "onthego").tasks.remove(_number(data, "id"))
    return {}


@write("/api/onthego/park")
def park(app, data):
    """The car is where this phone is, or `forget` where it was."""
    part = _part(app, "onthego")
    if data.get("forget") is not None:
        part.parked.remove(_number(data, "forget"))
        return {}
    number = _phone(app, data)
    if number not in part.places.sharing():
        raise Refused(409, "Switch on GPS first.")
    if not part.park(number):
        raise Refused(409, "I can't tell where your phone is right now.")
    return {"text": "Okay, I know where the car is."}


@write("/api/onthego/car")
def car(app, data):
    _part(app, "onthego").choose_car(_text(data, "name", 60), bool(_switch(data, "on")))
    return {}


@write("/api/onthego/sos")
def sos(app, data):
    words, friend = _part(app, "onthego").sos(_phone(app, data) or "")
    app.note(f"cheddar: SOS. {words}")
    return {"text": words, "id": friend}


@write("/api/onthego/sos/who")
def sos_who(app, data):
    part, number = _part(app, "onthego"), _text(data, "id", 100, required=False)
    if number and number not in {f["id"] for f in part.state()["friends"]}:
        raise Refused(404, "I don't know that friend any more.")
    return {"text": part.choose_sos(number)}


@write("/api/onthego/late")
def late(app, data):
    at = data.get("at")
    return {"text": _part(app, "onthego").late(_text(data, "text", 1000), at if isinstance(at, (int, float)) and not isinstance(at, bool) else None)}


@write("/api/onthego/share")
def share(app, data):
    """`do`: open, copy or note some text or a link from another app."""
    if data.get("do") not in ("open", "copy", "note"):
        raise Refused(400, "What should I do with it?")
    return {"text": _part(app, "onthego").take(data["do"], _text(data, "text", 5000))}


@write("/api/onthego/file")
def file(app, data):
    raw = data.get("data")
    if not isinstance(raw, str):
        raise Refused(400, "There is no file.")
    try:
        found = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise Refused(400, "That file didn't arrive whole.") from None
    words = _part(app, "onthego").keep_file(_text(data, "name", 200, required=False) or "file", found)
    app.note(f"cheddar: {words}")
    return {"text": words}


@write("/api/onthego/remote")
def remote(app, data):
    part = _part(app, "onthego")
    if data.get("to") == "tv":
        if not app.assistant.hands or not isinstance(data.get("key"), str):
            raise Refused(400, "Which button?")
        app.assistant.hands.tv.button(data["key"])
    else:
        part.remote(data.get("do"), data)
    return {}
