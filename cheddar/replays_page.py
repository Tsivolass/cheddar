"""The page's side of replays.py: the trailer, coaching, where you were, and the copies of saves."""

from pathlib import Path

from . import CheddarError, tools
from .api import Refused, _number, _switch, _text, read, write
from .coach import clock
from .played import key_of
from .saves import said_when
from .trailer import LENGTH, LONGEST, SHORTEST


def _replays(app):
    if app.assistant.tools.replays is None:
        raise Refused(409, "I can't do that in this mode.")
    return app.assistant.tools.replays


def _claude(app):
    return bool(app.assistant.brain and app.assistant.brain.available)


# -- the trailer ------------------------------------------------------------------------------------------------------------------


@read("/api/trailer")
def trailer(app, query):
    t = _replays(app).trailer
    tool, how = t.tool(), t.settings
    return {"possible": tool.possible, "progress": t.progress, "doing": t.doing, "trouble": t.trouble, "made": Path(t.made).name if t.made else "", "clips": len(t.videos()),
            "files": how["files"], "music": how["music"], "title": how["title"], "length": how["length"], "fps": how["fps"], "usual": LENGTH, "shortest": SHORTEST, "longest": LONGEST,
            "moments": [{"id": m["id"], "name": m["name"], "at": clock(m["at"]), "on": m["on"], "still": m["id"] in t.stills} for m in t.found]}


@write("/api/trailer/set")
def trailer_set(app, data):
    changes = {key: _text(data, key, 500, False) for key in ("title", "music") if key in data}
    changes.update({key: _number(data, key) for key in ("length", "fps") if key in data})
    _replays(app).trailer.set(**changes)


@write("/api/trailer/file")
def trailer_file(app, data):
    _replays(app).trailer.add_file(_text(data, "path", 500))


@write("/api/trailer/file/remove")
def trailer_file_remove(app, data):
    _replays(app).trailer.remove_file(_text(data, "path", 500))


@write("/api/trailer/find")
def trailer_find(app, data):
    _replays(app).trailer.find()


@write("/api/trailer/arrange")
def trailer_arrange(app, data):
    order = data.get("order")
    if not isinstance(order, list) or not all(isinstance(row, list) and len(row) == 2 and type(row[0]) is int for row in order):
        raise Refused(400, "I don't understand that order.")
    _replays(app).trailer.arrange([(n, on is True) for n, on in order])


@write("/api/trailer/make")
def trailer_make(app, data):
    _replays(app).trailer.make()


@write("/api/trailer/stop")
def trailer_stop(app, data):
    _replays(app).trailer.stop_work()


@write("/api/trailer/show")
def trailer_show(app, data):
    r = _replays(app)
    r.coach.clips.computer.show(r.coach.clips.folder)


def _still(app, query):
    t = app.assistant.tools.replays
    try:
        return t.trailer.stills[int(query.get("id", ""))], "image/jpeg"
    except (AttributeError, KeyError, ValueError):
        return b"", "image/jpeg"


tools.FILES["/trailer-still.jpg"] = _still


# -- coaching ---------------------------------------------------------------------------------------------------------------------


@read("/api/coach")
def coach(app, query):
    c = _replays(app).coach
    reviews = {}
    for r in sorted(c.shelf.rows(), key=lambda r: (-r["review"], r["n"])):
        reviews.setdefault(r["review"], {"game": r["game"], "when": said_when(r["review"], c.clock()), "mistakes": []})["mistakes"].append(
            {"clip": r["clip"], "seconds": r["seconds"], "at": clock(r["seconds"]), "what": r["what"], "instead": r["instead"], "picture": r["picture"]})
    return {"claude": _claude(app), "busy": c.busy.locked(), "trouble": c.trouble, "habit": c.again() or "", "reviews": list(reviews.values())[:10],
            "clips": [{"id": r["id"], "name": f"{r['game']}, {said_when(r['at'], c.clock())}"} for r in c.clips.rows() if not r.get("bug")][:30]}


@write("/api/coach/look")
def coach_look(app, data):
    _replays(app).coach.review(_number(data, "id") if "id" in data else None)


@write("/api/coach/forget")
def coach_forget(app, data):
    _replays(app).coach.shelf.remove()


# -- where was I ------------------------------------------------------------------------------------------------------------------


@read("/api/wherewas")
def wherewas(app, query):
    w = _replays(app).wherewas
    return {"on": w.on, "claude": _claude(app), "trouble": w.trouble,
            "games": [{"key": key, "name": name, "notes": [r["words"] for r in w.rows(key, "note")], "pictures": [r["picture"] for r in w.rows(key, "picture")]} for key, name in w.games().items()]}


@write("/api/wherewas/on")
def wherewas_on(app, data):
    _replays(app).wherewas.switch(bool(_switch(data, "on")))


@write("/api/wherewas/note")
def wherewas_note(app, data):
    name = _text(data, "game", 80)
    if not key_of(name):
        raise Refused(400, "Which game?")
    _replays(app).wherewas.note({"key": key_of(name), "name": name}, _text(data, "words", 300))


@write("/api/wherewas/remove")
def wherewas_remove(app, data):
    _replays(app).wherewas.remove(_text(data, "key", 200))


# -- the saves ------------------------------------------------------------------------------------------------------------------


@read("/api/saves")
def saves(app, query):
    s = _replays(app).saves
    rows = []
    for key, game in s.games().items():
        copies = s.copies(game["name"])
        if game["folder"] or copies:
            rows.append({"key": key, "name": game["name"], "folder": str(game["folder"] or ""), "on": s.on(key), "trouble": s.trouble.get(key, ""),
                         "copies": [{"file": path.name, "when": said_when(at, s.clock())} for at, path in copies]})
    return {"all": s.settings["all"], "where": str(s.root), "games": sorted(rows, key=lambda r: r["name"].casefold())}


def _game(s, data):
    key = _text(data, "key", 200)
    game = s.games().get(key)
    if not game:
        raise Refused(404, "I don't know that game.")
    return key, game


@write("/api/saves/on")
def saves_on(app, data):
    s = _replays(app).saves
    on = bool(_switch(data, "on"))
    if "key" in data:
        key, game = _game(s, data)
        s.set(key, name=game["name"], on=on)
    else:
        s.set(all=on, games={k: {**g, "on": None} for k, g in s.settings["games"].items()})


@write("/api/saves/folder")
def saves_folder(app, data):
    _replays(app).saves.choose(_text(data, "name", 80), _text(data, "folder", 500))


@write("/api/saves/copy")
def saves_copy(app, data):
    r = _replays(app)
    key, game = _game(r.saves, data)
    if _switch(data, "big"):
        r.saves.set(key, name=game["name"], big=True)
    r.back_up([key])
    return {"text": "Copying."}


@write("/api/saves/restore")
def saves_restore(app, data):
    s = _replays(app).saves
    key, game = _game(s, data)
    name = _text(data, "file", 100)
    copy = next((path for _, path in s.copies(game["name"]) if path.name == name), None)
    if not copy:
        raise CheddarError("That copy isn't there any more.")
    s.restore(key, copy)
    return {"text": "It's back."}
