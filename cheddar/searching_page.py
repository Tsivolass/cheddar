"""The page's side of searching.py."""

from pathlib import Path

from . import contents, pc, tools
from .api import Refused, _number, _text, read, write
from .camera import encode_jpeg
from .index import ENOUGH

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


# -- files --------------------------------------------------------------------------------------------------------------

SEEN_FOR = 1800         # seconds that what was found stays on the page
NEARLY = 0.04           # how much less close something may be to be shown as "not sure, but closest"


def _row(found):
    return {"id": found.id, "name": found.name, "where": found.project or Path(found.path).parent.name, "line": found.line, "path": found.path,
            "picture": found.kind == "photo" or found.what in ("texture", "sprite"), "at": found.taken}


def _found(files):
    return [_row(f) for f in files.found] if files.clock() - files.at < SEEN_FOR else []


@read("/api/files")
def files(app, query):
    f = _part(app, "files")
    return {**f.status(), "folders": f.chosen_folders() if f.on else [], "assets": f.store.get_state("asset folders", []) if f.on else [],
            "asked": f.asked, "results": _found(f)}


@write("/api/files/find")
def find(app, data):
    f = _part(app, "files")
    words, kind = _text(data, "words", 300), data.get("kind")
    if kind not in ("doc", "photo", "asset"):
        raise Refused(400, "Say what kind of file.")
    if not f.on:
        raise Refused(409, "Switch it on first.")
    sure = bool(f.search(words, kind))
    if not sure and kind == "doc":
        f.search(words, kind, enough=ENOUGH - NEARLY)
    return {"sure": sure, "results": _found(f)}


@write("/api/files/switch")
def files_switch(app, data):
    _part(app, "files").switch(data.get("on") is True)


@write("/api/files/folder")
def folder(app, data):
    """Add one, or take one away."""
    f = _part(app, "files")
    change = f.remove_folder if data.get("remove") is True else f.add_folder
    change(_text(data, "folder", 500), data.get("assets") is True)


@write("/api/files/open")
def files_open(app, data):
    _part(app, "files").open(_number(data, "id"), data.get("folder") is True)


def _picture(app, query):
    """A small picture of a file that was found, or nothing."""
    number = query.get("id", "")
    files = app.assistant.tools.files
    kept = files.index.get(int(number)) if files and number.isdigit() and len(number) < 12 else None
    picture = None
    if kept:
        try:
            picture = contents.blend_picture(kept[0]) if contents.kind_of(kept[0]) == "blend" else contents.picture(kept[0]) if contents.kind_of(kept[0]) in contents.PICTURES else None
        except Exception:       # anything can be wrong with a file
            pass
    return (b"" if picture is None else encode_jpeg(contents.shrunk(picture, 240))), "image/jpeg"


tools.FILES["/files/picture"] = _picture
