"""The page's side of household.py."""

from datetime import date

from . import text, tools, when
from .api import Refused, _box, _house, _number, _still, _switch, _text, read, write
from .eatfirst import name_of, said_day
from .household import _show_me, date_on
from .packing import is_bag
from .records import _picture

PHOTO = 8 * 1024 * 1024


def _part(app, name):
    part = getattr(app.assistant.tools, name)
    if part is None:
        raise Refused(409, "I can't do that in this mode.")
    return part


def _awake(app):
    if app.store.ghost:
        raise Refused(409, "Ghost mode is on.")


# -- packing --------------------------------------------------------------------------------------------------------------------


@read("/api/packing")
def packing(app, query):
    part, brain = _part(app, "packing"), app.assistant.brain
    row = part.row()
    bags = []
    if row and app.house and not app.store.ghost:
        for w in app.house.working:
            with w.lock:
                bags += [{"camera": w.name, "id": t.object_id, "name": t.name, "chosen": bool(row["bag"]) and row["bag"].get("object") == t.object_id} for t in w.world.confirmed() if not t.misses and is_bag(t)]
    return {"open": row and {"place": row["place"], "day": row["day"] and said_day(date.fromisoformat(row["day"]), date.today()), "bag": bool(row["bag"]),
                             "items": [{"name": i["name"], "n": i["n"], "packed": i["packed"], "seen": i["seen"], "extra": bool(i.get("extra"))} for i in row["items"]]},
            "bags": bags, "pictures": part.asks, "claude": bool(brain and brain.available), "camera": app.house is not None,
            "old": [{"id": r["id"], "place": r["place"], "at": text.humanize(r["at"]), "items": [f"{i['n']} {i['name']}" if i["n"] > 1 else i["name"] for i in r["items"] if not i.get("extra")]} for r in part.old()]}


@write("/api/packing/begin")
def packing_begin(app, data):
    part, place = _part(app, "packing"), _text(data, "place", 40, required=False)
    part.close()
    part.begin(place)
    return {}


@write("/api/packing/add")
def packing_add(app, data):
    _part(app, "packing").write_down(_text(data, "words", 400))
    return {}


@write("/api/packing/tick")
def packing_tick(app, data):
    """One more is in the bag, or with `off` none is."""
    part, name = _part(app, "packing"), _text(data, "name")
    if _switch(data, "off"):
        part.out(name)
    elif part.tick(name, 1) is None:
        raise Refused(404, "That isn't on the list any more.")
    return {}


@write("/api/packing/remove")
def packing_remove(app, data):
    _part(app, "packing").cross_out(_text(data, "name"))
    return {}


@write("/api/packing/close")
def packing_close(app, data):
    _part(app, "packing").close()
    return {}


@write("/api/packing/reuse")
def packing_reuse(app, data):
    if _part(app, "packing").reuse(_number(data, "id")) is None:
        raise Refused(404, "I don't have that list any more.")
    return {}


@write("/api/packing/delete")
def packing_delete(app, data):
    _part(app, "packing").shelf.remove(_number(data, "id"))
    return {}


@write("/api/packing/bag")
def packing_bag(app, data):
    """A bag that a camera sees, or a box that was drawn around it."""
    _awake(app)
    part = _part(app, "packing")
    if part.row() is None:
        raise Refused(409, "Start a list first.")
    if data.get("still"):
        part.choose(_still(app, data["still"])[0], box=_box(data))
        return {}
    number = _number(data, "id")
    for w in _house(app).watchers:
        with w.lock:
            track = next((t for t in w.world.confirmed() if t.object_id == number), None)
        if track:
            part.choose(w, track=track)
            return {}
    raise Refused(404, "I don't see that bag any more.")


@write("/api/packing/pictures")
def packing_pictures(app, data):
    app.store.set_state("packing pictures", bool(_switch(data, "on")))
    return {}


# -- laundry ---------------------------------------------------------------------------------------------------------------------


@read("/api/laundry")
def laundry(app, query):
    part = _part(app, "laundry")
    return {"minutes": part.minutes, "words": part.in_words() if part.loads() else "", "old": [
        {"id": r["id"], "things": r["things"], "since": text.humanize(r["since"])} for r in part.shelf.rows() if r["over"] and r["things"]][:10]}


@write("/api/laundry/on")
def laundry_on(app, data):
    _part(app, "laundry").put_on(_text(data, "things", 400, required=False))
    return {}


@write("/api/laundry/out")
def laundry_out(app, data):
    _part(app, "laundry").out()
    return {}


@write("/api/laundry/minutes")
def laundry_minutes(app, data):
    minutes = _number(data, "minutes")
    if not 10 <= minutes <= 480:
        raise Refused(400, "Between 10 minutes and 8 hours.")
    _part(app, "laundry").takes(minutes)
    return {}


@write("/api/laundry/remove")
def laundry_remove(app, data):
    _part(app, "laundry").shelf.remove(_number(data, "id"))
    return {}


# -- what goes off ---------------------------------------------------------------------------------------------------------------------


@read("/api/fresh")
def fresh(app, query):
    part = _part(app, "fresh")
    return {"on": part.on, "food": [{"id": r["id"], "name": text.capitalize(r["name"]), "about": r["about"], "day": said_day(r["day"], part.today).removeprefix("on "),
                                     "past": r["day"] < part.today, "today": r["day"] == part.today, "dont": r["strict"] and r["day"] < part.today} for r in part.rows()]}


@write("/api/fresh/add")
def fresh_add(app, data):
    part, name = _part(app, "fresh"), name_of(_text(data, "name", 40))
    try:
        day = date.fromisoformat(_text(data, "day", 10))
    except ValueError:
        raise Refused(400, "Choose a day.") from None
    if not name:
        raise Refused(400, "That needs a name.")
    if abs((day - part.today).days) > 3700:
        raise Refused(400, "That day can't be right.")
    part.keep(name, day)
    return {}


@write("/api/fresh/photo")
def fresh_photo(app, data):
    """Only reads it. Whoever took the photo sees the date and adds it."""
    _awake(app)
    return {"day": date_on(app.assistant, [_picture(data)]).day.isoformat()}


@write("/api/fresh/remove")
def fresh_remove(app, data):
    _part(app, "fresh").shelf.remove(_number(data, "id"))
    return {}


@write("/api/fresh/say")
def fresh_say(app, data):
    app.store.set_state("eat first", bool(_switch(data, "on")))
    return {}


tools.LIMITS["/api/fresh/photo"] = PHOTO


# -- open or closed -----------------------------------------------------------------------------------------------------------------------


@read("/api/openings")
def openings(app, query):
    part, out = _part(app, "openings"), []
    words = {"open": "Open", "closed": "Closed", "dark": "Too dark to see", "hidden": "Somebody is in front of it", "camera": "The camera isn't working", "unsure": "I can't tell"}
    for p in part.rows():
        closed, opened = part.shown(p["id"])
        out.append({"id": p["id"], "name": text.capitalize(p["name"]), "camera": p["camera"], "closed": len(closed), "open": len(opened), "watch": p["watch"], "at": p["clock"],
                    "state": "" if app.store.ghost else words.get(part.look(p).state, "")})
    return {"places": out, "ghost": app.store.ghost, "cameras": [w.name for w in app.house.watchers] if app.house else []}


@write("/api/opening/add")
def opening_add(app, data):
    _awake(app)
    part, name = _part(app, "openings"), text.strip_article(_text(data, "name", 40).lower())
    if not name:
        raise Refused(400, "That needs a name.")
    place = part.shelf.get(part.add(name, _still(app, data.get("still"))[0].name, _box(data)))
    return {"text": _show_me(part, place).removeprefix("Okay. ")}


def _place(app, data):
    row = _part(app, "openings").shelf.get(_number(data, "id"))
    if row is None:
        raise Refused(404, "I don't have that place any more.")
    return row


@write("/api/opening/teach")
def opening_teach(app, data):
    _awake(app)
    return {"text": _part(app, "openings").teach(_place(app, data), bool(_switch(data, "open")))}


@write("/api/opening/watch")
def opening_watch(app, data):
    part, row, at = _part(app, "openings"), _place(app, data), when.clock(_text(data, "at", 5, required=False) or "23:00")
    if at is None:
        raise Refused(400, "I need a time, such as 23:00.")
    part.shelf.change(row["id"], watch=bool(_switch(data, "on")), clock=f"{at[0]:02d}:{at[1]:02d}")
    return {}


@write("/api/opening/remove")
def opening_remove(app, data):
    _part(app, "openings").remove(_number(data, "id"))
    return {}


# -- tidy ----------------------------------------------------------------------------------------------------------------------------------


@read("/api/tidy")
def tidy(app, query):
    part = _part(app, "tidy")
    return {"rooms": [{"room": r, "since": text.humanize(max(k["at"] for k in part.shelf.rows() if k["room"] == r)), "points": [{"day": h["day"], "points": h["points"]} for h in part.history() if h["room"] == r][-60:]}
                      for r in part.rooms()], "weekly": bool(app.store.get_state("tidy weekly", False)), "choices": sorted({w.room for w in app.house.watchers}) if app.house else [], "ghost": app.store.ghost}


def _room(app, data):
    room = _text(data, "room", 60)
    if room not in {w.room for w in _house(app).watchers}:
        raise Refused(404, "I don't have a camera there.")
    return room


@write("/api/tidy/keep")
def tidy_keep(app, data):
    _part(app, "tidy").keep(_room(app, data))
    return {"text": f"That's tidy for the {data['room']}."}


@write("/api/tidy/rate")
def tidy_rate(app, data):
    return {"text": _part(app, "tidy").rate(_room(app, data))}


@write("/api/tidy/forget")
def tidy_forget(app, data):
    part, room = _part(app, "tidy"), _text(data, "room", 60)
    for shelf in (part.shelf, part.scores):
        for r in shelf.rows():
            if r["room"] == room:
                shelf.remove(r["id"])
    return {}


@write("/api/tidy/weekly")
def tidy_weekly(app, data):
    app.store.set_state("tidy weekly", bool(_switch(data, "on")))
    return {}
