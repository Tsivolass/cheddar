"""The page's side of living.py."""

import base64
import binascii
import html
import tempfile
from datetime import datetime
from pathlib import Path

from . import CheddarError, asklife, contents, tools, traveldesk
from .api import Refused, _number, _switch, _text, read, write
from .records import _picture

SHOWN = 30          # lines that a question brings to the page


def _part(app, name):
    part = getattr(app.assistant.tools, name)
    if part is None:
        raise Refused(409, "I can't do that in this mode.")
    return part


# -- ask my life ----------------------------------------------------------------------------------------------------------------


@write("/api/life")
def life(app, data):
    found = asklife.answer(app.assistant, _text(data, "words", 300).lower().strip(" ?.!"))
    if found is None:
        return {"say": asklife.NOT_FOUND, "lines": []}
    return {"say": found.say, "lines": [asklife.shown(x) for x in found.lines[:SHOWN]]}


# -- deciding --------------------------------------------------------------------------------------------------------------------


def _step(said, wanted):
    return {"say": said, "wanted": wanted}


@read("/api/decide")
def decide(app, query):
    d = _part(app, "deciding")
    now = d.now
    question = now["asked"][-1] if now and now["done"] is None and now["asked"] else ""
    done = d.fresh()
    return {"question": question, "done": done["done"] if done else "", "knows": d.knows,
            "waiting": [{"id": r["id"], "question": d.question(r)} for r in d.waiting()],
            "kept": [{"id": r["id"], "choice": r["choice"], "pick": r["pick"], "because": r["because"], "outcome": r["outcome"],
                      "ask": datetime.fromtimestamp(r["check"]).strftime("%Y-%m-%d") if r["check"] else ""} for r in d.shelf.rows()[:30]]}


@write("/api/decide/start")
def start(app, data):
    return _step(*_part(app, "deciding").begin(_text(data, "choice", 200)))


@write("/api/decide/answer")
def answer(app, data):
    return _step(*_part(app, "deciding").answer(_text(data, "words", 300)))


@write("/api/decide/stop")
def stop(app, data):
    _part(app, "deciding").stop()
    return {}


@write("/api/decide/keep")
def keep(app, data):
    """Keep the last one, and with `days` ask how it went."""
    d = _part(app, "deciding")
    days = _number(data, "days") if data.get("days") is not None else 0
    d.keep(d.clock() + min(days, 3660) * 86400 if days else None)
    return {"text": "I'll ask you how it went." if days else "Kept."}


@write("/api/decide/went")
def went(app, data):
    _part(app, "deciding").went(_number(data, "id"), _text(data, "words", 300))
    return {"text": "Noted."}


@write("/api/decide/remove")
def forget_decision(app, data):
    _part(app, "deciding").shelf.remove(_number(data, "id"))
    return {}


@write("/api/decide/knows")
def knows(app, data):
    app.store.set_state("deciding knows", _switch(data, "on") is True)
    return {}


# -- trips --------------------------------------------------------------------------------------------------------------------------


def _day_title(day, today):
    return f"{day:%A} {day.day} {day:%B}" + (f" {day.year}" if day.year != today.year else "")


def _trip(d, trip):
    today = d.today()
    first, last = d.span(trip)
    leave = ""
    _, move = d.find(place=trip["place"])
    if move and traveldesk.timed(move):
        leave = d.when_to_leave(trip, move)
    days = [{"day": _day_title(day, today), "items": [
        {"time": time, "what": what, **({k: b[k] for k in ("id", "kind", "code", "seat", "address")} if b else {})} for time, what, b in items]} for day, items in d.days(trip)]
    when = "" if not first else _day_title(first, today) + (f" to {_day_title(last, today)}" if last != first else "")
    return {"id": trip["id"], "place": trip["place"], "when": when, "days": days, "missing": d.missing(trip), "leave": leave, "checkin": trip["checkin"],
            "flight": any(b["kind"] == "flight" for b in trip["bookings"])}


@read("/api/trips")
def trips(app, query):
    d = _part(app, "travel")
    brain = app.assistant.brain
    return {"trips": [_trip(d, t) for t in d.rows()], "old": [{"id": t["id"], "place": t["place"]} for t in d.rows(done=True)[:20]],
            "claude": bool(brain and brain.available), "travel": app.store.get_state("travel to", {}), "buffers": {k: d.buffer(k) for k in traveldesk.BUFFERS}}


def _ticket_words(data):
    """The words of a PDF that the page sent."""
    try:
        content = base64.b64decode(data.get("file") or "", validate=True)
    except (binascii.Error, ValueError, TypeError):
        raise Refused(400, "That file didn't arrive.") from None
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "ticket.pdf"
        path.write_bytes(content)
        try:
            words = contents.words(path)
        except CheddarError:
            raise
        except Exception:       # anything can be wrong with a file
            words = ""
    if not words:
        raise Refused(400, "I can't read any words in that PDF. Take a photo or a screenshot of it instead.")
    return words


@write("/api/trips/read")
def read_ticket(app, data):
    """A photo, a PDF or pasted words, for Claude to read."""
    d = _part(app, "travel")
    if data.get("photo"):
        return {"text": d.keep_ticket([_picture(data)])}
    return {"text": d.keep_ticket(words=_ticket_words(data) if data.get("file") else _text(data, "words", 20_000))}


@write("/api/trips/add")
def add_booking(app, data):
    """Typed in."""
    d = _part(app, "travel")
    found = {k: _text(data, k, 200, required=False) for k in traveldesk.FIELDS}
    trip, _ = d.add(found)
    return {"text": f"Added to your trip to {trip['place']}."}


@write("/api/trips/remove")
def remove_trip(app, data):
    """A whole trip, or one booking of it."""
    if not _part(app, "travel").remove(_number(data, "id"), _text(data, "booking", 20, required=False) or None):
        raise Refused(404, "That is gone.")
    return {}


@write("/api/trips/travel")
def travel_time(app, data):
    _part(app, "travel").set_travel(_text(data, "place", 60), _number(data, "minutes"))
    return {}


@write("/api/trips/buffer")
def buffer(app, data):
    _part(app, "travel").set_buffer(_text(data, "kind", 10), _number(data, "minutes"))
    return {}


@write("/api/trips/checkin")
def checkin(app, data):
    d = _part(app, "travel")
    if not d.shelf.change(_number(data, "id"), checkin=_switch(data, "on") is True):
        raise Refused(404, "That is gone.")
    return {}


def _copy(app, query):
    """The trips as one page without scripts, which a phone keeps for when it has no connection."""
    d = app.assistant.tools.travel
    out = ['<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>My trips - Cheddar</title>'
           '<link rel="stylesheet" href="/style.css"></head><body><div class="page narrow-page"><section class="panel"><h1>My trips</h1>']
    now = datetime.now()
    out.append(f'<p class="hint">As it was on {now.day} {now:%B} at {now:%H:%M}. It doesn\'t change by itself, and I don\'t know about gates or delays.</p></section>')
    for trip in d.rows() if d else ():
        shown = _trip(d, trip)
        out.append(f'<section class="panel"><h2>{html.escape(shown["place"])}</h2>')
        for day in shown["days"]:
            out.append(f'<h3>{html.escape(day["day"])}</h3><ul class="lines">')
            for item in day["items"]:
                extra = "".join(f'<p class="big-answer">{html.escape(item[k])}</p>' if k == "code" else f"<p>{label}{html.escape(item[k])}</p>"
                                for k, label in (("code", ""), ("seat", "Seat "), ("address", "")) if item.get(k))
                out.append(f'<li><div><strong>{html.escape((item["time"] + " " + item["what"]).strip())}</strong>{extra}</div></li>')
            out.append("</ul>")
        out.append("</section>")
    out.append("</div></body></html>")
    return "".join(out).encode("utf-8", "replace"), "text/html; charset=utf-8"


tools.FILES["/trip.html"] = _copy
tools.LIMITS["/api/trips/read"] = 17 << 20
