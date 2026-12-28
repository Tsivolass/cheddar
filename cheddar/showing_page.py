"""The page's side of showing.py."""

from . import pc, pointing, steps, text
from .api import Refused, _number, _switch, _text, read, write


def _learned(app):
    showing = app.assistant.tools.showing
    if showing is None:
        raise Refused(409, "I can't do that in this mode.")
    return showing.learned


@read("/api/showing")
def showing(app, query):
    """Without what was typed: that is only sent for one step, after somebody asked to see it."""
    learned, points = _learned(app), app.assistant.tools.pointing
    rows = [{"id": r["id"], "name": r["name"], "when": text.humanize(r["at"]), "runs": r["runs"], "asks": learned.questions(r), "risks": learned.dangers(r),
             "steps": [{"n": s["n"], "say": steps.described(s), "picture": s.get("picture", ""), "write": s["do"] == "write" and not s.get("password"), "ask": s.get("ask", False)} for s in r["steps"]]}
            for r in learned.rows()]
    return {"windows": pc.WINDOWS, "watching": learned.watching is not None, "doing": learned.doing if learned.player else "", "rows": rows,
            "pointing": {"on": points.agreed is not False, "ready": points.ready, "today": points.today(), "most": pointing.A_DAY}}


@write("/api/showing/watch")
def watch(app, data):
    name = _text(data, "name", required=False)
    _learned(app)
    return {"text": app.assistant.tools.showing.watch(None, name)}


@write("/api/showing/finish")
def finish(app, data):
    if _learned(app).watching is None:
        return {}
    said = app.assistant.tools.showing.finished()
    return {"text": said, "unnamed": (app.assistant.tools.showing.naming or (None,))[0]}


@write("/api/showing/cancel")
def cancel(app, data):
    _learned(app).cancel()
    return {"text": "Okay, I forgot what I saw."}


@write("/api/showing/run")
def run(app, data):
    learned = _learned(app)
    row, given = _row(app, data), data.get("answers") or {}
    if not isinstance(given, dict):
        raise Refused(400, "Something is missing: answers.")
    answers = {n: _text(given, str(n), steps.LETTERS, required=False) for n in learned.questions(row)}
    if not all(answers.values()):
        raise Refused(400, "I need to know what to type.")
    if learned.dangers(row) and data.get("sure") is not True:
        raise Refused(409, "That needs a yes.")
    learned.begin(row, answers)
    return {"text": "Okay. Don't touch the mouse or the keyboard until I'm done."}


@write("/api/showing/stop")
def stop(app, data):
    return {"text": "Stopped."} if _learned(app).stop_all() else {}


def _row(app, data):
    row = _learned(app).shelf.get(_number(data, "id"))
    if row is None:
        raise Refused(404, "I don't have that any more.")
    return row


@write("/api/showing/name")
def rename(app, data):
    row, name = _row(app, data), _text(data, "name")
    problem = app.assistant.tools.showing.taken(name)
    if problem:
        raise Refused(409, problem)
    app.assistant.tools.showing.naming = None
    return {"text": f"Okay. Say {_learned(app).rename(row['id'], name)}, and I'll do it."}


@write("/api/showing/remove")
def remove(app, data):
    _learned(app).remove(_row(app, data)["id"])
    return {}


@write("/api/showing/text")
def typed(app, data):
    """What was typed in one step."""
    step = _learned(app).step(_row(app, data), _number(data, "step"))
    if step["do"] != "write" or step.get("password"):
        raise Refused(409, "There is no text in that step.")
    return {"words": step["text"]}


@write("/api/showing/step")
def change(app, data):
    row = _row(app, data)
    what = {"ask": _switch(data, "ask"), "delete": _switch(data, "delete")}
    if "text" in data:
        value = data["text"]
        if not isinstance(value, str) or not value or len(value) > steps.LETTERS:
            raise Refused(400, f"The text has to have between 1 and {steps.LETTERS} letters.")
        what["text"] = value.encode("utf-8", "ignore").decode()
    _learned(app).change(row["id"], _number(data, "step"), **what)
    return {}


@write("/api/pointing")
def points(app, data):
    _learned(app)
    app.store.set_state("pointing", True if _switch(data, "on") else False)
    return {}
