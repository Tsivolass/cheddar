"""The page's side of going.py: what to take along, and where to."""

from .api import Refused, read, write


@read("/api/going")
def going(app, query):
    part = app.assistant.tools.going
    return {"rows": [{"id": str(r["id"]), "place": r["place"], "words": part.said([r]), "once": bool(r.get("once"))} for r in part._all()]}


@write("/api/going/remove")
def remove(app, data):
    part = app.assistant.tools.going
    rows = [r for r in part._all() if str(r["id"]) == str(data.get("id"))]
    if not rows:
        raise Refused(404, "That reminder is gone already.")
    part._drop(rows)
