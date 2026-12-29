"""The page's side of recording.py: clips, bugs, play tests and the devlog."""

import base64
from datetime import datetime
from importlib import resources
from pathlib import Path

from . import CheddarError, playtest, tools
from .api import Refused, _number, _switch, _text, read, write
from .bugs import shown
from .devlog import period, plain
from .handover import there


def _recording(app):
    if app.assistant.tools.recording is None:
        raise Refused(409, "I can't do that in this mode.")
    return app.assistant.tools.recording


def _day(at):
    when = datetime.fromtimestamp(at)
    return f"{when.day} {when:%B, %H:%M}"


def _key(app):
    return bool(app.assistant.brain and app.assistant.brain.available)


def _friends(app, switch=None):
    friends = app.assistant.friends
    rows = friends.link.friends() if friends and friends.on else []
    return [{"id": f["id"], "name": f["name"], "called": there(f) if f["own"] else f["name"]} for f in rows if not switch or f["share"][switch]]


def _friend(app, data):
    wanted = _text(data, "friend")
    friends = app.assistant.friends
    found = next((f for f in friends.link.friends() if f["id"] == wanted), None) if friends and friends.on else None
    if not found:
        raise Refused(404, "That friend isn't there any more.")
    return found


# -- clips ------------------------------------------------------------------------------------------------------------------------


@read("/api/clips")
def clips(app, query):
    r = _recording(app)
    now = r.recorder.take.sight if r.recorder.recording else None
    state = f"Recording {now.name}." if now else r.missing if r.recorder.on else ""
    return {"possible": r.tool.possible, "on": r.recorder.on, "sound": app.store.get_state("recording sound", True), "downloading": r.tool.progress,
            "state": state or ("Waiting for a game or Unity." if r.recorder.on else ""), "bright": bool(now and now.place.bright), "friends": _friends(app),
            "clips": [{"id": c["id"], "name": Path(c["file"]).name, "game": c["game"], "when": _day(c["at"]), "seconds": c["seconds"], "size": max(1, round(c["size"] / 1e6)), "picture": c["picture"]}
                      for c in r.clips.rows()[:100]]}


@write("/api/clips/on")
def clips_on(app, data):
    r = _recording(app)
    if _switch(data, "sound") is not None:
        app.store.set_state("recording sound", data["sound"])
        r.recorder.forget()         # it begins again with or without it
    if _switch(data, "on") is not None:
        r.switch(data["on"])


@write("/api/clips/make")
def clips_make(app, data):
    r = _recording(app)
    if r.missing:
        raise CheddarError(r.missing)
    r.clips.save(30)            # the game isn't in front, since somebody is at this page, but its last minute is still there
    return {"text": "Clipped."}


@write("/api/clips/show")
def clips_show(app, data):
    r = _recording(app)
    r.clips.show(r.clips.get(_number(data, "id")))


@write("/api/clips/send")
def clips_send(app, data):
    r, friend = _recording(app), _friend(app, data)
    if not app.assistant.tools.handover:
        raise Refused(409, "I can't do that in this mode.")
    return {"text": app.assistant.tools.handover.send_file(friend, Path(r.clips.get(_number(data, "id"))["file"]))}


@write("/api/clips/remove")
def clips_remove(app, data):
    r = _recording(app)
    r.clips.delete(r.clips.get(_number(data, "id")))


def _video(app, query):
    try:
        return Path(_recording(app).clips.get(int(query.get("id", "")))["file"]).read_bytes(), "video/mp4"
    except (CheddarError, Refused, ValueError, OSError):
        return b"", "video/mp4"


# -- bugs --------------------------------------------------------------------------------------------------------------------------


@read("/api/bugs")
def bugs(app, query):
    r = _recording(app)
    rows = r.bugs.rows()
    return {"projects": r.bugs.projects(), "open": sum(b["open"] for b in rows), "bugs": [
        {"id": b["id"], "n": b["n"], "project": b["project"], "words": b["words"], "title": shown(b), "open": b["open"], "when": _day(b["at"]), "picture": b["picture"],
         "clip": b["clip"] if r.bugs.video(b) else 0, "errors": [f"{e['where'] + ': ' if e['where'] else ''}{e['words']}" for e in b["errors"]]} for b in rows[:300]]}


@read("/api/bugs/text")
def bugs_text(app, query):
    """One bug, or those that the page shows."""
    r, wanted = _recording(app), {int(n) for n in query.get("ids", "").split(",") if n.isdecimal()}
    return {"text": r.bugs.as_text([b for b in r.bugs.rows() if b["id"] in wanted])}


@write("/api/bugs/add")
def bugs_add(app, data):
    row = _recording(app).add_bug(_text(data, "words", 500))
    return {"text": "Logged." if row["clip"] else "Logged, without a video."}


@write("/api/bugs/change")
def bugs_change(app, data):
    r, number, fixed = _recording(app), _number(data, "id"), _switch(data, "fixed")
    if fixed is not None:
        r.bugs.fix(number, fixed)
    if "words" in data:
        r.bugs.describe(number, _text(data, "words", 500, required=False))


@write("/api/bugs/remove")
def bugs_remove(app, data):
    _recording(app).bugs.delete(_number(data, "id"))


# -- play tests ---------------------------------------------------------------------------------------------------------------------


@read("/api/playtests")
def playtests(app, query):
    t = _recording(app).tests
    test, request = t.test, t.request
    return {"key": _key(app), "friends": _friends(app, "together"), "running": {"game": test.game, "waiting": not test.sight, "words": test.words} if test else None,
            "asked": {"name": request["friend"]["name"], "game": request["game"]} if request else None, "tests": [
                {"id": r["id"], "title": f"{r['report']['game'] or 'A game'}{', played by ' + r['who'] if r['who'] else ''}", "when": _day(r["at"]), "words": playtest.in_words(r["report"], r["who"]),
                 "mine": r["mine"], "sent": r["sent"], "friend": r["friend"], "summary": r["summary"], "exact": r["report"]["exact"],
                 "scenes": [f"{s['name']}: {playtest.length(s['seconds'])}{', died ' + str(s['deaths']) + ' times' if s['deaths'] > 1 else ', died once' if s['deaths'] else ''}" for s in r["report"]["scenes"]],
                 "stills": [playtest.clock(s["t"]) for s in r["report"]["stills"]],
                 "lines": [{"at": playtest.clock(e["t"]), "kind": e["kind"], "words": playtest.spoken(e)} for e in r["report"]["lines"]]} for r in t.shelf.rows()[:50]]}


@write("/api/playtest/start")
def playtest_start(app, data):
    r = _recording(app)
    r.tests.begin(_text(data, "game", 60, required=False))
    app.assistant.pending = None            # the page asks about the words itself
    r.tests.test.words = bool(_switch(data, "words"))
    r.wake.set()
    return {"text": "Start the game now."}


@write("/api/playtest/stop")
def playtest_stop(app, data):
    return {"text": _recording(app).tests.stop() or "No play test is running."}


@write("/api/playtest/ask")
def playtest_ask(app, data):
    r = _recording(app)
    return {"text": r.tests.ask(_friend(app, data), _text(data, "game", 60))}


@write("/api/playtest/answer")
def playtest_answer(app, data):
    r, yes = _recording(app), _switch(data, "yes")
    said = r.tests.answer(bool(yes))
    app.assistant.pending = None
    if yes:
        r.tests.test.words = bool(_switch(data, "words"))
        r.wake.set()
    return {"text": "Start the game now." if yes else said}


@write("/api/playtest/send")
def playtest_send(app, data):
    return {"text": _recording(app).tests.send(_number(data, "id"), _friend(app, data)["id"])}


@write("/api/playtest/line")
def playtest_line(app, data):
    """Take one line out. `words` has to be what stands there, in case the page is old."""
    t, number, line = _recording(app).tests, _number(data, "id"), _number(data, "line")
    lines = t.get(number)["report"]["lines"]
    if not line < len(lines) or playtest.spoken(lines[line]) != data.get("words"):
        raise Refused(409, "That line isn't there any more.")
    t.without(number, line)


@write("/api/playtest/summary")
def playtest_summary(app, data):
    _recording(app).tests.sum_up(_number(data, "id"))


@write("/api/playtest/remove")
def playtest_remove(app, data):
    _recording(app).tests.shelf.remove(_number(data, "id"))


@read("/api/playtest/text")
def playtest_text(app, query):
    row = _recording(app).tests.get(int(query["id"]) if query.get("id", "").isdecimal() else 0)
    return {"text": playtest.as_text(row["report"], row["who"], row["summary"])}


def _still(app, query):
    try:
        row = _recording(app).tests.get(int(query.get("id", "")))
        return base64.b64decode(row["report"]["stills"][max(0, int(query.get("n", "")))]["jpeg"]), "image/jpeg"
    except (CheddarError, Refused, ValueError, IndexError):
        return b"", "image/jpeg"


# -- the devlog ------------------------------------------------------------------------------------------------------------------------


@read("/api/devlogs")
def devlogs(app, query):
    r = _recording(app)
    clips_ = {c["id"]: c for c in r.clips.rows()}
    return {"key": _key(app), "busy": r.devlogs.busy.locked(), "projects": [p for p in r.devlogs.projects() if p], "language": app.store.get_state("devlog language", "English"), "devlogs": [
        {"id": d["id"], "title": d["title"], "text": d["text"], "draft": d["draft"], "when": _day(d["at"]), "facts": plain(d["facts"]),
         "clips": [{"id": n, "name": Path(clips_[n]["file"]).name} for n in d["facts"]["clips"] if n in clips_]} for d in r.devlogs.shelf.rows()[:30]]}


@write("/api/devlog/write")
def devlog_write(app, data):
    r, language, days = _recording(app), _text(data, "language"), _text(data, "days")
    if language not in ("English", "Greek") or days not in ("this week", "this month", "last week", "last month"):
        raise Refused(400, "Choose one from the list.")
    app.store.set_state("devlog language", language)
    r.devlogs.write(r.devlogs.project(_text(data, "project", 100)), *period(days), language)


@write("/api/devlog/change")
def devlog_change(app, data):
    _recording(app).devlogs.change(_number(data, "id"), _text(data, "title", 120), _text(data, "text", 8000))


@write("/api/devlog/remove")
def devlog_remove(app, data):
    _recording(app).devlogs.shelf.remove(_number(data, "id"))


def _script(app, query):
    return resources.files("cheddar").joinpath("web", "CheddarPlaytest.cs").read_bytes(), "text/plain; charset=utf-8"


tools.FILES.update({"/clip.mp4": _video, "/playtest.jpg": _still, "/CheddarPlaytest.cs": _script})
