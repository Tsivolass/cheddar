"""The page's side of noticing.py."""

from . import CheddarError, text, tools
from .api import Refused, _number, _switch, _text, read, write
from .medicine import spoken, understand
from .noticing import begin_typed
from .papers import spoken as spoken_day
from .when import DAYS


def _part(app, name):
    part = getattr(app.assistant.tools, name)
    if part is None:
        raise Refused(409, "I can't do that in this mode.")
    return part


# -- watches ------------------------------------------------------------------------------------------------------------------


@read("/api/watches")
def watches(app, query):
    lookout = _part(app, "lookout")
    return {"ghost": app.store.ghost, "camera": bool(app.house and app.house.working), "watches": [
        {"id": w.id, "words": text.capitalize(w.until), "camera": w.camera, "since": text.humanize(w.began), "asks": w.how == "claude"} for w in lookout.watches]}


@write("/api/watch/add")
def watch_add(app, data):
    _part(app, "lookout")
    return {"text": begin_typed(app.assistant, _text(data, "words", 120))}


@write("/api/watch/remove")
def watch_remove(app, data):
    _part(app, "lookout").stop_watching(_text(data, "id"))
    return {}


def _picture(app, query):
    try:
        jpeg = _part(app, "lookout").picture(query.get("id"))
    except (CheddarError, Refused):
        jpeg = None
    return jpeg or b"", "image/jpeg"


tools.FILES["/watch.jpg"] = _picture


# -- the guide -----------------------------------------------------------------------------------------------------------------


@read("/api/guide")
def guide(app, query):
    g, brain = _part(app, "guide"), app.assistant.brain
    row = g.row
    out = {"claude": bool(brain and brain.available), "camera": app.house is not None, "look": bool(g.looking), "writing": g.writing, "guide": None}
    if row:
        at, steps = row["at"], row["steps"]
        out["guide"] = {"title": text.capitalize(row["title"]), "open": row["open"], "at": at, "steps": len(steps), "tools": row["tools"], "first": row["warning"],
                        **(steps[at] if at >= 0 else {"do": "", "done": "", "warning": ""})}
    return out


@write("/api/guide/start")
def guide_start(app, data):
    _part(app, "guide").begin(_text(data, "wish", 200))
    return {}


@write("/api/guide/go")
def guide_go(app, data):
    g, way = _part(app, "guide"), _text(data, "way")
    if way not in ("next", "back", "stop", "open"):
        raise Refused(400, "I don't know that button.")
    if way != "open" and not (g.row and g.row["open"]):
        raise Refused(409, "There is no guide right now.")
    {"next": g.go, "back": lambda: g.go(-1), "stop": g.close, "open": g.reopen}[way]()
    return {}


@write("/api/guide/look")
def guide_look(app, data):
    _part(app, "guide")
    app.store.set_state("guide looks", bool(_switch(data, "on")))
    return {}


# -- falling asleep ------------------------------------------------------------------------------------------------------------------


@read("/api/asleep")
def asleep(app, query):
    return {"on": _part(app, "dozing").on}


@write("/api/asleep")
def asleep_set(app, data):
    _part(app, "dozing")
    app.store.set_state("notice sleep", bool(_switch(data, "on")))
    return {}


# -- medicine ------------------------------------------------------------------------------------------------------------------------------


@read("/api/medicine")
def medicine(app, query):
    m = _part(app, "medicine")
    return {"things": sorted({r["name"] for r in app.store.objects()})[:300], "medicines": [
        {"id": r["id"], "name": r["name"], "title": text.capitalize(f"{r['amount']} {r['name']}".strip()), "who": r["who"], "thing": r["thing"], "times": spoken(r["times"]),
         "days": text.join([DAYS[d].capitalize() for d in r["days"]]),
         "history": [{**h, "date": spoken_day(h["day"])} for h in m.history(r)]} for r in m.rows()]}


@write("/api/medicine/add")
def medicine_add(app, data):
    found = understand("x at " + _text(data, "times").lower())
    if not found or not found["times"]:
        raise Refused(400, "Type the time like this: 9:00, or 8:00 and 20:00.")
    name = text.clean_name(_text(data, "name"))
    if not name:
        raise Refused(400, "That needs a name.")
    return {"text": _part(app, "medicine").add(name, found["times"], _text(data, "amount", 30, required=False), thing=_text(data, "thing", required=False))}


@write("/api/medicine/thing")
def medicine_thing(app, data):
    """Which box or bottle belongs to it."""
    if not _part(app, "medicine").shelf.change(_number(data, "id"), thing=_text(data, "thing", required=False)):
        raise Refused(404, "I don't have that any more.")
    return {}


@write("/api/medicine/remove")
def medicine_remove(app, data):
    _part(app, "medicine").remove(_number(data, "id"))
    return {}


@write("/api/medicine/mark")
def medicine_mark(app, data):
    how = _text(data, "how", required=False)
    if how not in ("", "taken", "skipped"):
        raise Refused(400, "Say taken, skipped or not known.")
    _part(app, "medicine").mark(_number(data, "id"), _text(data, "day"), _text(data, "time"), how)
    return {}
