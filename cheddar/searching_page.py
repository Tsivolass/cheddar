"""The page's side of searching.py."""

from . import pc
from .api import Refused, _number, _text, read, write

SHOWN = 100         # rows of the copy history that are sent at once
LONG = 300          # letters of each of them


def _part(app, name):
    part = getattr(app.assistant.tools, name)
    if part is None:
        raise Refused(409, "I can't do that in this mode.")
    return part


@read("/api/copied")
def copied(app, query):
    c = _part(app, "copied")
    about = _text(query, "about", 100, required=False)
    rows = c.rows(about)[:SHOWN] if c.on else []
    return {"on": c.on, "works": pc.WINDOWS, "rows": [{"id": r["id"], "words": r["words"][:LONG] + ("..." if len(r["words"]) > LONG else ""), "kind": r["kind"], "program": r["program"], "at": r["at"]} for r in rows]}


@write("/api/copied/switch")
def copied_switch(app, data):
    _part(app, "copied").switch(data.get("on") is True)


@write("/api/copied/copy")
def copied_copy(app, data):
    c = _part(app, "copied")
    row = c.get(_number(data, "id"))
    if not row:
        raise Refused(404, "That is gone.")
    c.copy(row)


@write("/api/copied/remove")
def copied_remove(app, data):
    """One of them, or all."""
    _part(app, "copied").remove(_number(data, "id") if data.get("id") is not None else None)
