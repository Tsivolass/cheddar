"""The page's side of undoing.py: old versions of files, and sorting photos."""

import os

import cv2
import numpy as np

from . import photolook, tools
from .api import Refused, _number, _switch, _text, read, write
from .longpaths import long
from .undoing import moment
from .versions import midnight

MOST_SHOWN = 120            # photos at a time


def _versions(app):
    if app.assistant.tools.versions is None:
        raise Refused(409, "I can't do that in this mode.")
    return app.assistant.tools.versions


def _sorter(app):
    if app.assistant.tools.sorter is None:
        raise Refused(409, "I can't do that in this mode.")
    return app.assistant.tools.sorter


def _id(query):
    value = query.get("id", "")
    return int(value) if value.isdecimal() else -1


def _place(path):
    return os.path.basename(os.path.dirname(path))


@read("/api/undo")
def undo(app, query):
    v = _versions(app)
    now = v.clock()
    words = str(query.get("words") or "")[:100].strip()
    if words:
        rows = [{"id": f.id, "name": f.name, "where": _place(f.path), "path": f.path, "line": "deleted" if f.gone else ""} for f in v.named(words)[:30]]
    else:
        today = v.changed(now - 86400 * 14 if query.get("all") else midnight(now), now)[:100]
        rows = [{"id": f.id, "name": f.name, "where": _place(f.path), "path": f.path,
                 "line": ", ".join(filter(None, [moment(at, now), {"changed": "", "renamed": f"was {old}"}.get(what, what),
                                                 f"{lines} {'line' if lines == 1 else 'lines'}" if lines else ""]))} for f, what, at, lines, old in today]
    return {"on": v.on, "state": "off" if not v.on else v.state, "done": v.done, "total": v.total, "full": v.full, "trouble": v.trouble if v.on else "",
            "folders": v.folders(), "limit": v.limit, "bytes": v.used(), "count": v.count(), "days": 14, "rows": rows}


@read("/api/undo/versions")
def versions_of(app, query):
    v = _versions(app)
    file = v.file(_id(query))
    if not file:
        raise Refused(404, "I don't have that file any more.")
    now, current = v.clock(), v.current(file)
    return {"name": file.name, "rows": [{"id": x.id, "when": moment(x.at, now), "size": x.size, "current": x.sha == current} for x in reversed(v.versions(file.id))]}


@read("/api/undo/diff")
def difference(app, query):
    return {"lines": _versions(app).difference(_id(query))}


@write("/api/undo/switch")
def switch(app, data):
    _versions(app).switch(bool(_switch(data, "on")))


@write("/api/undo/folder")
def folder(app, data):
    v = _versions(app)
    (v.remove_folder if data.get("remove") is True else v.add_folder)(_text(data, "folder", 1000))


@write("/api/undo/limit")
def limit(app, data):
    _versions(app).set_limit(_number(data, "gb"))


@write("/api/undo/restore")
def restore(app, data):
    file = _versions(app).restore(_number(data, "id"))
    return {"name": file.name}


@write("/api/undo/open")
def open_copy(app, data):
    v = _versions(app)
    v.computer.show(v.open_copy(_number(data, "id")))


@write("/api/undo/clear")
def clear(app, data):
    v = _versions(app)
    v.stop()
    v.clear()
    v.start()


# -- photos ----------------------------------------------------------------------------------------------------------------------


@read("/api/photos")
def photos(app, query):
    s = _sorter(app)
    groups, shown = [], 0
    with s.lock:
        for group in s.groups:
            if shown >= MOST_SHOWN:
                break
            rows = group["photos"][:MOST_SHOWN - shown]
            shown += len(rows)
            groups.append({"kind": group["kind"], "why": group["why"], "total": len(group["photos"]), "photos": [
                {"id": p["id"], "name": os.path.basename(p["path"]), "where": _place(p["path"]), "bytes": p["size"],
                 "size": f"{p['w']} x {p['h']}" if "w" in p else "", "when": moment(p["taken"], s.clock()), "tick": "twin" in p,
                 "extras": [os.path.basename(e) for e in p["extras"]]} for p in rows]})
        total = sum(len(g["photos"]) for g in s.groups)
    return {"busy": s.busy(), "words": s.in_words() if s.state not in ("idle", "stopped") else "", "done": s.done, "total": s.total, "number": s.number,
            "folder": s.folder, "full": s.full, "away": s.away, "groups": groups, "more": total - shown}


@write("/api/photos/scan")
def scan(app, data):
    s = _sorter(app)
    s.begin(s.folder_named(_text(data, "folder", 1000, required=False)))


@write("/api/photos/stop")
def stop(app, data):
    _sorter(app).stop()


@write("/api/photos/delete")
def delete(app, data):
    ids = data.get("ids")
    if not isinstance(ids, list) or not ids or not all(type(i) is int for i in ids):
        raise Refused(400, "Tick the photos first.")
    gone, where, left = _sorter(app).delete(_number(data, "number"), ids)
    words = f"{gone} {'photo' if gone == 1 else 'photos'} {where}." if gone else "I couldn't remove any of them."
    return {"words": words + (f" {left} stayed where they were." if left and gone else "")}


def _picture(app, query):
    """A small picture of one of the photos that were found, read from the file when the page asks."""
    sorter = app.assistant.tools.sorter
    photo = sorter and sorter.get(_id(query))
    small = None
    if photo:
        try:
            picture = cv2.imdecode(np.fromfile(long(photo["path"]), np.uint8), cv2.IMREAD_COLOR)
            if picture is not None:
                small = photolook.shrunk(picture, 320)
        except (OSError, cv2.error):
            pass
    if small is None:       # a plain square: its name is next to it on the page
        small = np.full((8, 8), 200, np.uint8)
    return cv2.imencode(".jpg", small)[1].tobytes(), "image/jpeg"


tools.FILES["/photos/small"] = _picture
tools.LIMITS["/api/photos/delete"] = 1 << 20
