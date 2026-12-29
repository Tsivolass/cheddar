"""The page's side of playing.py."""

import re
from pathlib import Path

from . import desk, hints, nightbuild, pc, text, unity
from .api import Refused, _number, _switch, _text, read, write


def _part(app, name):
    found = getattr(app.assistant.tools, name)
    if found is None:
        raise Refused(409, "I can't do that in this mode.")
    return found


@read("/api/games")
def playing(app, query):
    a = app.assistant
    tips, counting = _part(app, "hints"), _part(app, "counting")
    ready = bool(tips.brain and tips.brain.available and tips.brain.send_pictures)
    screens = a.store.get_state("end screens", {})
    return {"windows": pc.WINDOWS, "hints": {"on": bool(tips.agreed), "ready": ready, "today": tips.today(), "most": hints.A_DAY},
            "games": {"left": counting.left(), "taught": [{"game": g, "name": desk.shown(g + ".exe"), "screens": [", ".join(w) for w in rows]} for g, rows in sorted(screens.items()) if rows]},
            "night": _nights(a), "build": _builds(_part(app, "nightbuild")), "desks": _desks(_part(app, "desks"))}


def _nights(a):
    night = a.tools.gamenight
    if a.friends is None:
        return {"friends": [], "rows": [], "at": night.at}
    return {"at": night.at, "friends": [{"id": f["id"], "name": f["name"], "together": bool(f["share"]["together"])} for f in a.friends.link.friends()],
            "rows": [{"id": r["id"], "words": night.words(r).replace(" Say yes or no.", ""), "ask": r["state"] == "asked" and not r["mine"], "planned": r["state"] == "yes"} for r in night.rows()]}


def _builds(builds):
    jobs = [{"name": j["name"], "path": j["path"], "every": j["every"], "scenes": nightbuild.scenes(j["path"])} for j in builds.jobs()]
    rows = [{"id": r["id"], "words": builds.words(r), "ok": r["ok"], "when": text.humanize(r["at"]), "took": max(1, round(r["took"] / 60)) if r["ok"] is not None else 0, "copy": r["copy"],
             "scenes": r["scenes"], "folder": bool(r["folder"]) and Path(r["folder"]).is_dir(), "log": bool(r["log"]) and Path(r["log"]).is_file(),
             "errors": [f"{unity.where(t)}: {unity.explain(t) or t.words}" for t in (unity.Trouble(*e) for e in r["errors"])]} for r in builds.results()]
    return {"projects": [p[0] for p in builds.computer.unity_projects()], "jobs": jobs, "rows": rows, "now": (builds.now or {}).get("name", ""), "hour": builds.begins, "gives_way": builds.gives_way}


def _desks(desks):
    return [{"id": r["id"], "name": r["name"], "rest": r["rest"], "windows": [{"name": desk.shown(w["program"] + ".exe"), "title": w["title"], "state": w["state"], "address": w["address"],
                                                                             "browser": w["program"].lower() in desk.BROWSERS} for w in r["windows"]]} for r in desks.rows()]


# -- hints and counting ----------------------------------------------------------------------------------------------------------------------


@write("/api/games/hints")
def hints_on(app, data):
    _part(app, "hints")
    app.store.set_state("hints", _switch(data, "on") is True)


@write("/api/games/count")
def games(app, data):
    count, counting = _number(data, "count"), _part(app, "counting")
    if count:
        return {"text": counting.begin(count)}
    counting.end()


@write("/api/games/unlearn")
def unlearn(app, data):
    _part(app, "counting").unlearn(_text(data, "game", 200))


# -- a game night ----------------------------------------------------------------------------------------------------------------------------


def _friend(app, data):
    if app.assistant.friends is None:
        raise Refused(409, "I can't do that in this mode.")
    wanted = _text(data, "friend", 100)
    found = next((f for f in app.assistant.friends.link.friends() if f["id"] == wanted), None)
    if not found:
        raise Refused(404, "I'm not linked with that friend any more.")
    return found


def _night(app, data):
    night = _part(app, "gamenight")
    row = night.shelf.get(_number(data, "id"))
    if not row:
        raise Refused(404, "That game night isn't there any more.")
    return night, row


@write("/api/games/evenings")
def evenings(app, data):
    """Evenings that both have free. The friend's Cheddar is asked."""
    night = _part(app, "gamenight")
    slots, missing = night.look(_friend(app, data))
    return {"missing": missing, "evenings": [{"at": at, "words": text.capitalize(night.said(at))} for at in map(night.moment, slots)]}


@write("/api/games/night")
def plan_night(app, data):
    at = data.get("at")
    if isinstance(at, bool) or not isinstance(at, (int, float)) or not 0 < at < 1e11:
        raise Refused(400, "Choose a day and a time.")
    return {"text": _part(app, "gamenight").plan(_friend(app, data), _text(data, "game", 40, required=False), at)}


@write("/api/games/night/answer")
def answer_night(app, data):
    night, row = _night(app, data)
    yes = _switch(data, "yes")
    if yes is None:
        raise Refused(400, "Yes or no?")
    return {"text": night.answer(row, yes)}


@write("/api/games/night/cancel")
def cancel_night(app, data):
    night, row = _night(app, data)
    return {"text": night.cancel(row)}


@write("/api/games/night/usual")
def usual_time(app, data):
    _part(app, "gamenight")
    at = _text(data, "at", 5)
    if not re.fullmatch(r"(?:19|2[01]):[0-5]\d", at) or at > "21:30":       # two hours before the end of an evening, at the latest
        raise Refused(400, "Choose a time between 7 and 9:30 in the evening.")
    app.store.set_state("game night at", at)


@write("/api/games/night/downloads")
def downloads(app, data):
    _part(app, "gamenight").downloads()


# -- a build at night --------------------------------------------------------------------------------------------------------------------------


@write("/api/games/build")
def build(app, data):
    builds, number = _part(app, "nightbuild"), _number(data, "project")
    projects = builds.computer.unity_projects()
    if number >= len(projects) or projects[number][0] != _text(data, "name", 200):      # the list changed meanwhile
        raise Refused(409, "Choose the project again.")
    return {"text": builds.plan(projects[number][0], projects[number][1], _switch(data, "every") is True)}


@write("/api/games/build/stop")
def stop_build(app, data):
    _part(app, "nightbuild").cancel(_text(data, "path", 1000))


@write("/api/games/build/when")
def build_when(app, data):
    builds, hour = _part(app, "nightbuild"), data.get("hour")
    if hour is not None:
        if isinstance(hour, bool) or hour not in (22, 23, 0, 1, 2, 3, 4):
            raise Refused(400, "Choose an hour of the night.")
        builds.store.set_state("night build hour", hour)
    gives_way = _switch(data, "gives_way")
    if gives_way is not None:
        builds.store.set_state("night build gives way", gives_way)


@write("/api/games/build/show")
def show_build(app, data):
    """Open the folder of a build, or its log, on this computer."""
    builds, what = _part(app, "nightbuild"), _text(data, "what", 10)
    row = next((r for r in builds.results() if r["id"] == data.get("id")), None)
    if not row or what not in ("folder", "log") or not row[what] or not Path(row[what]).exists():
        raise Refused(404, "That isn't there any more.")
    builds.computer.show(row[what])


# -- setups of the desk --------------------------------------------------------------------------------------------------------------------------


@write("/api/games/desk")
def keep_desk(app, data):
    return {"text": _part(app, "desks").remember(_text(data, "name", 40))}


@write("/api/games/desk/use")
def use_desk(app, data):
    desks = _part(app, "desks")
    row = desks.shelf.get(_number(data, "id"))
    if not row:
        raise Refused(404, "That setup isn't there any more.")
    desks.begin(row)
    return {"text": f"Here is your {row['name']} setup."}


@write("/api/games/desk/change")
def change_desk(app, data):
    address = data.get("address")
    _part(app, "desks").change(_number(data, "id"), _number(data, "window") if "window" in data else None, None if address is None else _text(data, "address", 2000, required=False),
                               _switch(data, "drop") is True, _switch(data, "rest"))


@write("/api/games/desk/remove")
def remove_desk(app, data):
    _part(app, "desks").shelf.remove(_number(data, "id"))
