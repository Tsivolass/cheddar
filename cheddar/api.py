"""What the web page can ask for and change, apart from the live picture and sound.

Every action takes the App and a dict from the page, and returns a dict. Whoever
can open the page is trusted, like whoever is at the keyboard.
"""

import errno
import logging
import secrets
from collections import Counter

import cv2

from . import CheddarError, __version__, text
from .camera import decode_jpeg, encode_jpeg
from .detect import FURNITURE, NAMES, crop
from .store import NOT_A_THING, GhostModeError, box_of, in_view
from .watcher import draw_box

READS, WRITES = {}, {}


class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def read(path):
    return lambda function: READS.setdefault(path, function)


def write(path):
    return lambda function: WRITES.setdefault(path, function)


def run(table, path, app, data):
    """(status, answer) for a request, always with a sentence if something is wrong."""
    try:
        return 200, table[path](app, data)
    except Refused as error:
        return error.status, {"error": str(error)}
    except GhostModeError:
        return 409, {"error": "Ghost mode is on."}
    except CheddarError as error:
        return 409, {"error": str(error)}
    except Exception as error:  # a full disk, for example
        logging.getLogger("cheddar").error("%s failed: %s: %s", path, type(error).__name__, error)
        why = "The disk is full." if getattr(error, "errno", None) == errno.ENOSPC or "disk is full" in str(error) else "Try again."
        return 500, {"error": f"Something went wrong inside me, so that may not have worked. {why}"}


# -- checking what the page sent ------------------------------------------------------------------


def _text(data, key, longest=60, required=True):
    value = data.get(key)
    value = value.encode("utf-8", "ignore").decode().strip() if isinstance(value, str) else ""
    if required and not value:
        raise Refused(400, "That needs a name." if key == "name" else f"Something is missing: {key}.")
    return value[:longest]


def _name(app, data):
    """The name to file something under."""
    name = app.assistant.stored_name(_text(data, "name"))
    if not name:  # nothing but punctuation; the empty name means "not a thing"
        raise Refused(400, "That needs a name.")
    return name


def _number(data, key):
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 2 ** 63:
        raise Refused(400, f"Something is missing: {key}.")
    return value


def _switch(data, key):
    value = data.get(key)
    if value is not None and not isinstance(value, bool):
        raise Refused(400, f"{key} should be on or off.")
    return value


def _box(data):
    box = data.get("box")
    good = (isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in box)
            and box[2] - box[0] > 0.01 and box[3] - box[1] > 0.01)
    if not good:
        raise Refused(400, "Draw a box around the thing and give it a name.")
    return tuple(map(float, box))


def box_in(words):
    """The box in an address such as ?box=0.1,0.2,0.3,0.4, or None."""
    try:
        return _box({"box": [float(v) for v in words.split(",")]})
    except (ValueError, Refused):
        return None


def _category(app, data):
    if "category" not in data:
        return None
    category = text.singular_phrase(text.tidy_name(_text(data, "category", required=False)))
    return next((c for c in _categories(app) if text.same_exact(c, category)), category) if category else ""


def _thing(app, data):
    row = app.store.object(_number(data, "id"))
    if row is None:
        raise Refused(404, "I don't have that any more.")
    return row


def _house(app):
    if app.house is None:
        raise Refused(409, "I need a camera for that.")
    return app.house


# -- pictures ----------------------------------------------------------------------------------------


@read("/api/live")
def live(app, query):
    """Freeze a room's picture, so that what is drawn on is what gets learned, with what is recognised in it."""
    if app.store.ghost:
        raise GhostModeError
    house = _house(app)
    watcher = house.room(query.get("room")) or house.watchers[0]
    frame = watcher.current()
    if frame is None:
        raise Refused(409, "I need a working camera for that.")
    still = secrets.token_hex(8)
    with app.lock:
        app.stills[still] = (watcher.room, frame)
        while len(app.stills) > 4:
            app.stills.pop(next(iter(app.stills)))
    return {"still": still, "room": watcher.room,
            "boxes": [{"id": i, "name": name, "box": box, "taught": taught} for name, i, box, taught in watcher.boxes()]}


def still_jpeg(app, still):
    found = app.stills.get(still)
    return encode_jpeg(found[1], 85) if found and not app.store.ghost else None


def picture(app, file, how, box=None):
    """A kept picture: as "clean" as it was taken, a "crop" of the thing itself (or of `box`), or with the thing marked."""
    path = app.store.snapshot_path(file)
    if path is None:
        return None
    raw = path.read_bytes()
    row = app.store.picture(file)
    box = box or (box_of(row) if row else None)
    name = row["name"] if row else ""
    if box is None:
        kept = next((r for r in [*app.store.examples(), *app.store.captures()]
                     if (r["picture"] if "picture" in r.keys() else r["file"]) == file), None)
        box = box_of(kept) if kept else None
    if how == "clean" or box is None and how != "crop":
        return raw
    frame = decode_jpeg(raw)
    if frame is None:
        return raw
    if how == "crop":
        cut = crop(frame, box, 0.25) if box else frame
        scale = min(1.0, 320 / max(cut.shape[:2]))
        return encode_jpeg(cv2.resize(cut, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else cut, 85)
    draw_box(frame, box, name, (60, 190, 255))
    return encode_jpeg(frame, 85)


# -- what is remembered -----------------------------------------------------------------------------------


def _categories(app):
    return sorted({k["category"] for k in app.store.known().values() if k["category"]})


def thing_dict(app, r, known):
    settings = known.get(r["name"])
    return {
        "id": r["id"], "name": r["name"], "label": r["label"], "place": r["place"], "room": r["room"],
        "when": text.humanize(r["last_seen"]), "since": text.humanize(r["first_seen"]), "visible": in_view(r),
        "told": r["source"] == "told", "important": bool(r["important"]), "furniture": r["name"] in FURNITURE,
        "category": settings["category"] if settings else "", "one": bool(settings["one"]) if settings else False,
        "private": bool(settings["private"]) if settings else False,
        "snapshot": r["snapshot"] if app.store.snapshot_path(r["snapshot"]) else None}


def _example(r):
    return {"id": r["id"], "picture": r["picture"], "box": box_of(r), "when": text.humanize(r["at"])}


@read("/api/memory")
def memory(app, query):
    """Everything, for the Memory page."""
    store = app.store
    known = store.known()
    examples = {}
    for e in store.examples():
        examples.setdefault(e["name"], []).append(_example(e))
    kept = store.picture_counts()
    things = [{**thing_dict(app, r, known), "pictures": kept.get(r["id"], 0), "examples": len(examples.get(r["name"], []))}
              for r in store.objects()]
    stashes = [{"id": s["id"], "place": s["name"], "items": [
        {"id": i["id"], "name": i["name"], "quantity": i["quantity"], "description": i["description"],
         "when": text.humanize(i["told_at"])} for i in store.stash_items(s["id"])]} for s in store.stashes()]
    batches = {}
    for c in store.captures():
        batch = batches.setdefault(c["batch"], {"batch": c["batch"], "note": c["note"], "room": c["room"],
                                                "when": text.humanize(c["at"]), "shots": []})
        batch["shots"].insert(0, {"id": c["id"], "file": c["file"], "box": box_of(c), "room": c["room"]})
    return {
        "things": things, "stashes": stashes, "captures": list(batches.values()), "categories": _categories(app),
        "taught": [{"name": n, "category": k["category"], "one": bool(k["one"]), "private": bool(k["private"]),
                    "examples": examples.get(n, [])} for n, k in known.items()],
        "ignored": examples.get(NOT_A_THING, []),
        "sorts": sorted(set(NAMES.values())),
        "rooms": sorted({r["room"] for r in store.objects()} | {w.room for w in (app.house.watchers if app.house else ())}),
    }


@read("/api/thing")
def thing(app, query):
    """One thing with all its pictures and its history."""
    row = _thing(app, {"id": int(query["id"]) if query.get("id", "").isdecimal() else None})
    store = app.store
    words = {"appeared": "Turned up", "moved": "Moved", "gone": "Disappeared", "added": "You asked me to track it", "removed": "Forgotten"}
    return {
        **thing_dict(app, row, store.known()),
        "pictures": [{"file": p["file"], "place": p["place"], "when": text.humanize(p["at"]), "box": box_of(p)}
                     for p in store.pictures(row["id"]) if store.snapshot_path(p["file"])],
        "history": [{"what": words[e["kind"]], "place": e["place"], "room": e["room"], "who": e["who"],
                     "when": text.humanize(e["at"])} for e in store.events(50, row["id"], row["name"])],
        "examples": [_example(e) for e in store.examples(row["name"])],
    }


# -- teaching and putting right --------------------------------------------------------------------------------


@write("/api/teach")
def teach(app, data):
    """Learn what is in a box, drawn on the live picture (`still`), or on any kept picture (`file`)."""
    box = _box(data)
    name = _name(app, data)
    one, category = _switch(data, "one"), _category(app, data)
    house = _house(app)
    if app.store.ghost:
        raise GhostModeError
    if data.get("file"):
        file = _text(data, "file")
        count = house.teach_from(file, box, name, one, category)
        if count is None:
            raise Refused(404, "I don't have that picture any more.")
    else:
        room, frame = app.stills.get(str(data["still"]), (None, None)) if data.get("still") else (data.get("room"), None)
        if data.get("still") and frame is None:  # never learn from another picture than the one the box was drawn on
            raise Refused(409, "That picture is too old by now. Open it again and draw the box once more.")
        if room is not None and house.room(room) is None:
            raise Refused(404, "I don't have a camera in that room.")
        learned = house.teach(name, box, room or house.watchers[0].room, frame, one, category)
        if learned is None:
            raise Refused(409, "I need a working camera for that.")
        file, count = learned
    message = app.assistant.taught_sentence(name, count)
    app.note(f"cheddar: {message}", file)
    return {"text": message, "snapshot": file, "name": name, "examples": count}


@write("/api/correct")
def correct(app, data):
    """Say what a detection really is. Cheddar learns from it."""
    row, name = _thing(app, data), _name(app, data)
    if app.store.ghost:
        raise GhostModeError
    one, category = _switch(data, "one"), _category(app, data)
    if app.house and row["source"] == "seen":
        app.house.correct(row["id"], name, one, category)
    else:
        app.store.rename_object(row["id"], name)
        app.store.describe(name, category, one)
    return {"text": f"Okay, that's {name}.", "name": name}


@write("/api/dismiss")
def dismiss(app, data):
    """Not a thing at all: forget it and ignore whatever looks like it."""
    row = _thing(app, data)
    _house(app).dismiss(row["id"])
    app.assistant._forgotten()
    return {"text": f"Okay, I'll ignore things that look like that {row['name']}."}


@write("/api/forget")
def forget(app, data):
    row = _thing(app, data)
    app.assistant._drop(row["id"])
    app.assistant._forgotten()
    return {"text": f"Okay, I've forgotten that {row['name']}. If I see it again I'll start over."}


@write("/api/merge")
def merge(app, data):
    others = data.get("others")
    if not isinstance(others, list) or not others or not all(isinstance(i, int) for i in others):
        raise Refused(400, "Pick at least two things that are really one.")
    keep = _thing(app, {"id": data.get("keep")})
    _house(app).merge(keep["id"], others, bool(_switch(data, "one")))
    return {"text": f"Okay, I've joined them into one: {keep['name']}."}


@write("/api/remind")
def remind(app, data):
    row = _thing(app, data)
    app.store.set_important(row["id"], bool(_switch(data, "on")))
    return {}


@write("/api/describe")
def describe(app, data):
    """Change the category of a name, whether it is one particular thing, or whether it is private."""
    name = _text(data, "name")
    app.store.describe(name, _category(app, data), _switch(data, "one"), _switch(data, "private"))
    if app.house:
        app.house.refresh()
    return {}


@write("/api/rename")
def rename(app, data):
    old = _text(data, "old")
    _name(app, data)
    new = app.assistant.new_name(old, _text(data, "name"))
    (app.house or app.store).rename(old, new)
    return {"name": new}


@write("/api/unlearn")
def unlearn(app, data):
    """Forget everything taught about a name."""
    (app.house or app.store).forget_taught(_text(data, "name"))
    app.assistant._forgotten()
    return {}


def _known_example(app, data):
    number = _number(data, "id")
    if app.store.example(number) is None:
        raise Refused(404, "I don't have that example any more.")
    return number


@write("/api/example/remove")
def remove_example(app, data):
    (app.house or app.store).remove_example(_known_example(app, data))
    return {}


@write("/api/example/move")
def move_example(app, data):
    """This picture was filed under the wrong name."""
    (app.house or app.store).move_example(_known_example(app, data), _name(app, data))
    return {}


@write("/api/picture/remove")
def remove_picture(app, data):
    app.store.remove_picture(_text(data, "file"))
    return {}


# -- pictures now, a name later -----------------------------------------------------------------------------------


@write("/api/capture")
def capture(app, data):
    if app.store.ghost:
        raise GhostModeError
    note = app.assistant.stored_name(_text(data, "note", required=False)) if data.get("note") else ""
    batch = _house(app).capture(note)
    if batch is None:
        raise Refused(409, "I need a working camera for that.")
    return {"batch": batch, "text": "Got it. Turn it slowly while I take two more pictures."}


@write("/api/capture/remove")
def remove_capture(app, data):
    """Done with a set of pictures (`batch`), or with one of them (`id`)."""
    batch, one = data.get("batch"), data.get("id")
    app.store.remove_captures([c["id"] for c in app.store.captures() if c["id"] == one or batch and c["batch"] == batch])
    return {}


# -- drawers and boxes ------------------------------------------------------------------------------------------------


@write("/api/stash/add")
def stash_add(app, data):
    quantity = _number(data, "quantity")
    if not 1 <= quantity <= 9999:
        raise Refused(400, "How many?")
    app.store.add_stash_items(text.strip_article(_text(data, "place")),
                              [(text.singular_phrase(text.tidy_name(_text(data, "name"))), quantity,
                                _text(data, "description", required=False))])
    return {}


@write("/api/stash/take")
def stash_take(app, data):
    app.store.take_stash_item(_number(data, "id"), _number(data, "quantity"))
    return {}


def summary(app):
    """Small counts for the main page."""
    return {"captures": len({c["batch"] for c in app.store.captures()}),
            "twins": [n for n, c in Counter(r["name"] for r in app.store.objects() if r["name"] not in FURNITURE).items() if c > 1]}


def expire_stills(app):
    """Frozen pictures are not kept when ghost mode comes on."""
    with app.lock:
        app.stills.clear()


@write("/api/listen")
def listen(app, data):
    """Push to talk: take the next sentence without "hey Cheddar"."""
    if app.listener is None:
        raise Refused(409, "I have no microphone. Press Use this device to lend me this one.")
    if app.listener.listen_now(8) is False:
        raise Refused(409, "I'm still getting ready to listen. Try again in a moment.")
    return {"seconds": 8}


# -- settings ------------------------------------------------------------------------------------------------------------


@read("/api/settings")
def settings(app, query):
    faces, friends = app.store.faces(), app.assistant.friends
    link = {"on": False, "text": "", "listening": False, "friends": [], "asked": []}
    if friends:
        status = friends.link.status()
        link = {
            "on": friends.on, "text": status["text"], "listening": status["listening"],
            "friends": [{"id": f["id"], "name": f["name"], "share": f["share"], "since": text.humanize(f["since"])}
                        for f in friends.link.friends()],
            "asked": [{"friend": a["friend"], "what": a["what"], "when": text.humanize(a["at"]), "answered": a["answered"]}
                      for a in friends.link.asked()]}
    return {
        "faces": [{"name": text.capitalize(n), "looks": len(v)} for n, v in faces.items()],
        "faces_ready": bool(app.house and app.house.faces), "guard": bool(app.store.get_state("guard", False)),
        "friends": link, "voice": app.local_voice is not None, "version": __version__, "folder": str(app.store.folder.resolve()),
        "rooms": [w.room for w in app.house.watchers] if app.house else []}


@write("/api/guard")
def guard(app, data):
    return {"text": app.assistant._guard(None, "on" if _switch(data, "on") else "off")}


@write("/api/face/learn")
def learn_face(app, data):
    """Only for somebody who agreed; the page asks for that."""
    name = _text(data, "name").lower()
    if data.get("agreed") is not True:
        raise Refused(400, "I only learn the face of somebody who agreed to it.")
    if app.store.ghost:
        raise GhostModeError
    return {"text": app.assistant.learn_face(name, data.get("room") or None)}


@write("/api/face/forget")
def forget_face(app, data):
    return {"text": app.assistant.forget_face(_text(data, "name"))}


def _friends(app):
    if app.assistant.friends is None:
        raise Refused(409, "Friends aren't available in this mode.")
    return app.assistant.friends


@write("/api/friends/on")
def friends_on(app, data):
    _friends(app).switch(bool(_switch(data, "on")))
    return {}


@write("/api/friends/invite")
def friends_invite(app, data):
    made = _friends(app).link.invite(_text(data, "name", 40))
    return {"code": made["code"], "minutes": 15}


@write("/api/friends/accept")
def friends_accept(app, data):
    friend = _friends(app).link.accept(_text(data, "code", 400), _text(data, "name", 40))
    return {"friend": friend["name"]}


@write("/api/friends/share")
def friends_share(app, data):
    _friends(app).link.set_sharing(_text(data, "friend"), _switch(data, "home"), _switch(data, "things"))
    return {}


@write("/api/friends/remove")
def friends_remove(app, data):
    _friends(app).link.remove(_text(data, "friend"))
    return {}


@write("/api/friends/ask")
def friends_ask(app, data):
    question = {"ask": "home"} if data.get("ask") == "home" else {"ask": "thing", "name": _text(data, "name")}
    return {"text": _friends(app).link.ask(_text(data, "friend"), question)["text"]}


@write("/api/backup")
def backup(app, data):
    from . import computer
    file = computer.backup(app.store.folder)
    return {"text": f"Everything I remember is in {file}. Anyone who has that file can read it, so keep it somewhere private."}
