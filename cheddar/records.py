"""What the pages can ask for and change about typing, dictation, papers, notes, lending, the week, exercise, scans, Rewind and the picture to draw on."""

import base64
from datetime import datetime

from . import CheddarError, keys, pc, text
from .api import Refused, _number, _switch, _text, read, write
from .camera import decode_jpeg
from .jobs import shown
from .messages import APPS

MOST_PICTURES = 4000


def _part(app, name):
    part = getattr(app.assistant, name)
    if part is None:
        raise Refused(409, "I can't do that in this mode." if name not in ("rewind", "coach") else "I need a camera for that.")
    return part


def _picture(data, key="photo"):
    try:
        frame = decode_jpeg(base64.b64decode(data.get(key) or "", validate=True))
    except (TypeError, ValueError, CheddarError):
        frame = None
    if frame is None:
        raise Refused(400, "I can't read that picture.")
    return frame


# -- settings: this computer ----------------------------------------------------------------------------------------------------


@read("/api/computer")
def computer(app, query):
    a, store = app.assistant, app.store
    writer = a.writer
    if writer is None:
        return {"ready": False}
    apps = [{"key": k, "name": p.name, "jump": keys.shown(p.jump) if p.jump else "", "site": p.site, "ask": p.ask, "own": p.own, "known": k in APPS,
             "sends": "ctrl" in p.send, "down": p.pick[0] == "down" if p.pick else False} for k, p in writer.apps.items()]
    return {
        "ready": True, "types": pc.WINDOWS, "apps": apps, "names": writer.names, "dictation": a.dictation.key if a.dictation.on else "off", "hold": list(keys.HOLD),
        "screen": a.screens.on, "skipped": a.screens.skipped, "seen": store.rows("SELECT COUNT(*) AS n FROM screens")[0]["n"],
        "rewind": bool(a.rewind and a.rewind.on), "camera": a.rewind is not None,
        "week": a.desk.on, "posture": store.get_state("posture", False), "learned": bool(store.get_state("sitting")), "done": a.waiting.on, "unity": store.get_state("unity speaks", False)}


@write("/api/computer")
def computer_change(app, data):
    a, store = app.assistant, app.store
    if "dictation" in data:
        if data["dictation"] not in (*keys.HOLD, "off"):
            raise Refused(400, "I don't know that key.")
        store.set_state("dictation key", data["dictation"])
    if _switch(data, "rewind") is not None:
        _part(app, "rewind").switch(data["rewind"])
    if _switch(data, "posture"):
        return {"text": _part(app, "coach").sitting.learn()}
    if "posture" in data:
        store.set_state("posture", False)
    if "week" in data and _switch(data, "week") is False and a.desk:
        store.drop("DELETE FROM activity")
    for key, state in (("screen", "screen memory"), ("week", "honest week"), ("done", "tell when done"), ("unity", "unity speaks")):
        if _switch(data, key) is not None:
            store.set_state(state, data[key])
    return {}


@write("/api/typing/app")
def typing_app(app, data):
    """Add a program, or change the keys that Cheddar presses in it."""
    writer, name = _part(app, "writer"), _text(data, "name", 30)
    said = _text(data, "jump", 40, required=False)
    jump = keys.combination(said) if said else ()
    if jump is None:
        raise Refused(400, "Write it like Ctrl+K. It needs Ctrl or Alt, or one of F1 to F12, and can't be one that closes things.")
    site = _text(data, "site", 300, required=False)
    if site:
        site = site if "://" in site else pc.address(site) or "https://" + site
    down, ctrl, ask = _switch(data, "down"), _switch(data, "sends"), _switch(data, "ask")
    key = writer.change_app(name, jump=jump, site=site, pick=("down", "enter") if down else ("enter",), send=("ctrl", "enter") if ctrl else ("enter",), ask=ask)
    return {"text": f"Saved. Say: message somebody on {writer.apps[key].name}." if not writer.apps[key].ask else f"Saved. Say: ask {'my ' if key == 'claude' else ''}{writer.apps[key].name}, and your question."}


@write("/api/typing/reset")
def typing_reset(app, data):
    _part(app, "writer").reset_app(_text(data, "key"))
    return {}


@write("/api/typing/name")
def typing_name(app, data):
    writer, key = _part(app, "writer"), _text(data, "app")
    if key not in writer.apps:
        raise Refused(404, "I don't know that program any more.")
    writer.name(text.capitalize(_text(data, "who")), key, _text(data, "name", 60, required=False))
    return {}


@write("/api/screen/skip")
def screen_skip(app, data):
    name = _text(data, "name").lower()
    rest = [s for s in app.store.get_state("screen skip", []) if s != name]
    app.store.set_state("screen skip", ([*rest, name] if _switch(data, "on") else rest)[-60:])
    return {}


@write("/api/screen/forget")
def screen_forget(app, data):
    _part(app, "screens").forget()
    return {"text": "Forgotten."}


# -- control: papers, notes, lending, the week, exercise ----------------------------------------------------------------------------------


@read("/api/records")
def records(app, query):
    a, store = app.assistant, app.store
    if a.papers is None:
        return {"ready": False}
    from .papers import spoken
    papers = [{"id": r["id"], "title": text.capitalize(text.strip_article(r["title"])), "picture": r["picture"], "price": r["price"],
               "facts": ", ".join(f"{words} {spoken(r[k])}" for k, words in (("day", "from"), ("until", "good until"), ("deadline", "due")) if r[k])}
              for r in store.rows("SELECT * FROM papers ORDER BY at DESC LIMIT 200")]
    week = [{"day": f"{day:%a}", "date": f"{day.day} {day:%B}", "hours": {k: round(v / 3600, 2) for k, v in kinds.items()}} for day, kinds in a.desk.week()] if a.desk.on else None
    projects = {}
    if a.desk.on:
        now = datetime.now().timestamp()
        projects = a.desk.spent(now - 7 * 86400, now)["projects"]
    workout = a.coach.workout if a.coach else None
    sets = {}
    for r in workout.history() if workout else []:
        sets.setdefault(r["exercise"], []).append(r)
    from .desk import hours
    return {
        "ready": True, "papers": papers, "sees": bool(a.brain and a.brain.available), "ghost": store.ghost,
        "loans": [{"id": r["id"], "thing": text.capitalize(r["thing"]), "who": r["who"], "mine": bool(r["mine"]), "when": text.humanize(r["at"])} for r in a.lending.rows()],
        "notes": [{"id": r["id"], "words": text.capitalize(r["words"]), "project": r["project"], "when": text.humanize(r["at"])} for r in reversed(a.desk.notes())],
        "week": week, "projects": [{"name": n, "time": hours(s)} for n, s in projects.most_common(6) if s >= 300] if projects else [],
        "exercises": [{"name": text.capitalize(n), "best": max(r["reps"] for r in rows), "week": sum(r["reps"] for r in rows if datetime.now().timestamp() - r["at"] < 7 * 86400),
                       "last": text.humanize(rows[0]["at"])} for n, rows in sets.items()],
        "job": text.humanize(a.jobs.last) if a.jobs.last else "", "plan": shown(a.jobs.plan[1]) if a.jobs.plan and a.pending and a.pending[0] == "ask" else []}


@write("/api/paper")
def paper(app, data):
    if app.store.ghost:
        raise Refused(409, "Ghost mode is on.")
    return {"text": _part(app, "papers").keep([_picture(data)], _text(data, "about", 80, required=False))}


@write("/api/paper/remove")
def paper_remove(app, data):
    _part(app, "papers").remove(_number(data, "id"))
    return {}


@write("/api/note/add")
def note_add(app, data):
    _part(app, "desk").note(_text(data, "words", 300), _text(data, "project", required=False))
    return {}


@write("/api/note/remove")
def note_remove(app, data):
    app.store.drop("DELETE FROM notes WHERE id = ?", _number(data, "id"))
    return {}


@write("/api/loan/back")
def loan_back(app, data):
    lending, number = _part(app, "lending"), _number(data, "id")
    row = next((r for r in lending.rows() if r["id"] == number), None)
    return {"text": lending.back(row["thing"], row["who"]) if row else "That one is back already."}


@write("/api/undo")
def undo(app, data):
    return {"text": _part(app, "jobs").undo()}


# -- filming a drawer or a shelf ----------------------------------------------------------------------------------------------------------------


@write("/api/scan/start")
def scan_start(app, data):
    return {"id": _part(app, "scans").start(_text(data, "place"))}


@write("/api/scan/frame")
def scan_frame(app, data):
    _part(app, "scans").add(_text(data, "id"), _picture(data))
    return {}


@write("/api/scan/finish")
def scan_finish(app, data):
    place, items = _part(app, "scans").finish(_text(data, "id"))
    return {"place": place, "items": items}


@write("/api/scan/keep")
def scan_keep(app, data):
    rows, items = data.get("items"), []
    for i in rows[:300] if isinstance(rows, list) else []:
        if not isinstance(i, dict):
            raise Refused(400, "I can't read that list.")
        name = app.assistant.stored_name(_text(i, "name"))
        if name:
            items.append({"name": name, "where": _text(i, "where", 40, required=False).lower(), "count": max(1, min(999, _number(i, "count")))})
    if not items:
        raise Refused(400, "There is nothing on the list.")
    return {"text": _part(app, "scans").keep(_text(data, "place"), items)}


# -- Rewind ----------------------------------------------------------------------------------------------------------------------------------------


@read("/api/rewind")
def rewind(app, query):
    r = app.assistant.rewind
    if r is None:
        return {"on": False, "camera": False, "cameras": [], "clips": []}
    cameras = []
    for name, folder in r.cameras():
        times = r.times(folder)
        if times:
            cameras.append({"name": name, "id": folder, "from": times[0], "to": times[-1]})
    said = {"gone": "left", "moved": "moved", "appeared": "turned up"}
    since = datetime.now().timestamp() - 86400
    events = [{"name": e["name"], "how": said[e["kind"]], "at": int(e["at"] * 1000), "id": e["id"]} for e in app.store.events(120) if e["kind"] in said and e["at"] > since]
    return {"on": r.on, "camera": True, "cameras": cameras, "events": events,
            "clips": [{**c, "when": text.capitalize(text.humanize(c["at"])), "frames": len(r.times(c["id"]))} for c in r.clips()]}


@read("/api/rewind/frames")
def rewind_frames(app, query):
    """The moments of all pictures of a camera or a clip, thinned out where there are too many to choose from."""
    times = _part(app, "rewind").times(_text(query, "id"))
    around = query.get("around", "")
    if len(times) > MOST_PICTURES:
        step = len(times) // MOST_PICTURES + 1
        middle = int(around) if around.isdecimal() else times[-1]
        times = [t for i, t in enumerate(times) if i % step == 0 or abs(t - middle) < 600_000]
    return {"times": times}


@read("/api/rewind/moment")
def rewind_moment(app, query):
    number = query.get("event", "")
    event = next((e for e in app.store.events(400) if str(e["id"]) == number), None)
    if event is None:
        raise Refused(404, "I don't remember that any more.")
    from .rewind import folder_of
    camera, at = _part(app, "rewind").moment(event)
    return {"id": folder_of(camera), "at": int((at - 8) * 1000)}


@write("/api/rewind/erase")
def rewind_erase(app, data):
    r, clip = _part(app, "rewind"), _text(data, "clip", required=False)
    r.erase_clip(clip) if clip else r.erase()
    return {"text": "Deleted."}


# -- the picture that both draw on during a call ----------------------------------------------------------------------------------------------------------


@read("/api/call/board")
def board(app, query):
    calls = app.assistant.calls
    after, wiped = query.get("after", ""), query.get("wiped", "")
    return {"board": calls.board(int(after) if after.isdecimal() else 0, int(wiped) if wiped.isdecimal() else -1) if calls else None}


@write("/api/call/board")
def board_do(app, data):
    calls, way = _part(app, "calls"), data.get("way")
    if way == "draw":
        calls.draw(_text(data, "id"), data.get("points"))
        return {}
    ways = {"freeze mine": lambda: calls.freeze(True), "freeze theirs": lambda: calls.freeze(False), "wipe": calls.wipe, "thaw": calls.thaw}
    if way not in ways:
        raise Refused(400, "I can't do that.")
    ways[way]()
    return {}
