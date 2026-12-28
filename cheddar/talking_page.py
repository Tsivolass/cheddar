"""The page's side of talking.py: the interpreter, notes of calls, and what a call shows in words."""

from datetime import datetime

from . import text
from .api import Refused, _number, _switch, _text, read, write
from .minutes import title


def _room(app):
    room = app.assistant.tools.room
    if room is None:
        raise Refused(409, "I can't do that in this mode.")
    return room


@read("/api/talking")
def talking(app, query):
    room = _room(app)
    rows, taking = room.minutes.search(query.get("q", "")[:100]), room.minutes.room
    return {
        "interpreting": room.interpreter.now is not None, "problem": room.interpreter.problem, "lines": room.interpreter.lines[-30:],
        "key": bool(app.assistant.brain and app.assistant.brain.available), "taking": len(taking.lines) if taking else None, "any": bool(rows or room.minutes.shelf.rows()),
        "notes": [{"id": r["id"], "title": title(r), "when": f"{datetime.fromtimestamp(r['at']):%H:%M}", "minutes": r["minutes"], "gist": r["gist"], "points": r["points"], "todos": r["todos"],
                   "sentences": len(r["lines"]), "friend": r["with"] if _friend(app, r) else "", "sent": bool(r.get("sent"))} for r in rows[:50]]}


def _friend(app, row):
    """The friend that these notes can be sent to."""
    friends = app.assistant.friends
    return row["kind"] == "call" and row["gist"] and not row.get("sent") and friends and friends.on and next((f for f in friends.link.friends() if text.same_exact(f["name"], row["with"])), None)


@write("/api/interpreter")
def interpreter(app, data):
    room, on = _room(app), _switch(data, "on")
    if on:
        listener = app.listener
        if listener is None or listener.talk is None:
            raise Refused(409, "I need a microphone for that. Choose one in Settings, or press Talk on the first page and let this browser listen.")
        room.interpreter.start(listener.talk)
        return {}
    room.interpreter.stop()
    return {}


@write("/api/talking/notes")
def room_notes(app, data):
    """Notes of the room. The page asks first whether everybody agrees."""
    room = _room(app)
    if not _switch(data, "on"):
        return {"text": room.minutes.end() or "I'm not taking notes."}
    if _switch(data, "agreed") is not True:
        raise Refused(400, "Everybody in the room has to agree first.")
    if app.listener is None:
        raise Refused(409, "I need a microphone for that. Choose one in Settings, or press Talk on the first page and let this browser listen.")
    app.assistant.announce(room.minutes.begin())
    return {}


def _row(app, data):
    row = _room(app).minutes.shelf.get(_number(data, "id"))
    if row is None:
        raise Refused(404, "Those notes aren't there any more.")
    return row


@read("/api/talking/note")
def note(app, query):
    number = query.get("id", "")
    return {"text": _room(app).minutes.as_text(_row(app, {"id": int(number) if number.isdecimal() else None}))}


@write("/api/talking/tick")
def tick(app, data):
    _room(app).minutes.tick_off(_number(data, "id"), _number(data, "which"), _switch(data, "on") is True)
    return {}


@write("/api/talking/summary")
def summary(app, data):
    _room(app).minutes.sum_up(_row(app, data)["id"])
    return {"text": "Done."}


@write("/api/talking/send")
def send_notes(app, data):
    from .talking import send
    row = _row(app, data)
    friend = _friend(app, row)
    if not friend:
        raise Refused(409, "I can only send the summary of a call, to the friend it was with.")
    return {"text": send(app.assistant, row, friend)}


@write("/api/talking/remove")
def remove(app, data):
    _room(app).minutes.shelf.remove(_row(app, data)["id"])
    return {"text": "Deleted."}


@read("/api/call/words")
def call_words(app, query):
    """The newest subtitles. The page asks for them a few times a second."""
    return _room(app).oncall.words()


@write("/api/call/words")
def call_words_do(app, data):
    on, way = _room(app).oncall, _text(data, "way")
    ways = {"translate": lambda: on.translate(True), "stop translating": lambda: on.translate(False), "aloud": lambda: on.speak(True), "not aloud": lambda: on.speak(False),
            "take notes": on.take_notes, "stop the notes": on.stop_notes, "yes": lambda: on.answer(True), "no": lambda: on.answer(False)}
    if way not in ways:
        raise Refused(400, "I can't do that.")
    return {"text": ways[way]()}
