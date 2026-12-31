"""What the web page can ask for and change, apart from the live picture and sound.

Every action takes the App and a dict from the page, and returns a dict. Whoever
can open the page is trusted, like whoever is at the keyboard.
"""

import errno
import logging
import re
import time
from collections import Counter

import cv2

from . import CheddarError, __version__, text
from .asking import MOST_ASKED
from .brain import save_key
from .camera import decode_jpeg, encode_jpeg, redact
from .detect import FURNITURE, NAMES, crop
from .link import SWITCHES
from .shared_faces import APART
from .store import NO_IDEA, NOT_A_THING, GhostModeError, box_of, in_view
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
    """Freeze a camera's picture, so that what is drawn on is what gets learned, with what is recognised in it.
    The other cameras in the room are frozen at the same moment."""
    if app.store.ghost:
        raise GhostModeError
    house = _house(app)
    watcher = house.camera(query.get("camera")) or house.room(query.get("room")) or next(iter(house.watchers), None)
    if watcher is None or watcher.current() is None:
        raise Refused(409, "I need a working camera for that.")
    stills = _freeze(app, watcher)
    return {"still": stills.pop(watcher), "camera": watcher.name, "room": watcher.room,
            "others": [{"camera": w.name, "still": still} for w, still in stills.items()],
            "boxes": [{"id": i, "name": name, "box": box, "taught": taught,
                       "cameras": len(watcher.shared.holders(i)) if i else 1} for name, i, box, taught in watcher.boxes()]}


def _freeze(app, watcher):
    frames = {w: w.current() for w in [watcher, *(w for w in watcher.shared.cameras if w is not watcher)]}
    return app.freeze({w: frame for w, frame in frames.items() if frame is not None})


@write("/api/angles")
def angles(app, data):
    """Where one thing is in the pictures of all cameras in the room, to be checked before it is learned. With `still`
    and `box`, it was marked in one picture already; `others` are the pictures frozen with that one."""
    if app.store.ghost:
        raise GhostModeError
    house = _house(app)
    if data.get("still"):
        stills = [data["still"], *(data.get("others") if isinstance(data.get("others"), list) else [])]
        found = [_still(app, s) for s in stills]
        views = house.views(found[0][0], {w: frame for w, frame in found}, _box(data))
        numbers = {w: s for (w, _), s in zip(found, stills)}
    else:
        first = house.camera(data.get("camera")) or house.in_front_of()
        if first is None or first.current() is None:
            raise Refused(409, "I need a working camera for that.")
        numbers = _freeze(app, first)
        views = house.views(first, {_still(app, s)[0]: _still(app, s)[1] for s in numbers.values()})
    if not views:
        raise Refused(409, "I need a working camera for that.")
    return {"views": [{"camera": w.name, "still": numbers[w], "box": box, "sure": sure} for w, _, box, sure in views]}


def _still(app, number):
    """(camera, frame) of a frozen picture. Never another picture than the one the box was drawn on."""
    name, frame = app.stills.get(str(number), (None, None))
    if frame is None:
        raise Refused(409, "That picture is too old by now. Open it again and draw the box once more.")
    watcher = _house(app).camera(name)
    if watcher is None:
        raise Refused(404, "I don't have that camera any more.")
    return watcher, frame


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


def _borrowed(app, known):
    """What I know from friends' Cheddars."""
    friends = {f["id"]: f["name"] for f in app.assistant.friends.link.friends()} if app.assistant.friends else {}
    out = {}
    for r in app.store.borrowed():
        entry = out.setdefault(r["name"], {"name": r["name"], "from": friends.get(r["friend"], "a friend"), "looks": 0, "pictures": [],
                                           "category": known[r["name"]]["category"], "one": bool(known[r["name"]]["one"])})
        entry["looks"] += 1
        if r["picture"] and app.store.snapshot_path(r["picture"]):
            entry["pictures"].append(r["picture"])
    return list(out.values())


@read("/api/memory")
def memory(app, query):
    """Everything, for the Memory page."""
    store = app.store
    known = store.known()
    only_theirs = {r["name"] for r in store.borrowed()}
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
                    "examples": examples.get(n, [])} for n, k in known.items() if n not in only_theirs or n in examples],
        "borrowed": _borrowed(app, known),
        "facts": [{"id": f["id"], "words": f["words"], "when": text.humanize(f["at"])} for f in store.facts()],
        "ignored": examples.get(NOT_A_THING, []),
        "sorts": sorted(set(NAMES.values())),
        "cameras": [w.name for w in (app.house.watchers if app.house else ())],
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
    """Learn what is in a box, drawn on the live picture (`still`), on several (`views`), or on any kept picture (`file`)."""
    views = data.get("views")
    if views is not None and not (isinstance(views, list) and 0 < len(views) <= 20 and all(isinstance(v, dict) for v in views)):
        raise Refused(400, "Tick at least one picture.")
    box = None if views else _box(data)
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
    elif views or data.get("still"):
        marked = [(*_still(app, v.get("still")), _box(v)) for v in views or [data]]
        file, count = house.teach_views(name, marked, one, category)
    else:
        if data.get("room") is not None and house.room(data["room"]) is None:
            raise Refused(404, "I don't have a camera in that room.")
        learned = house.teach(name, box, data.get("room"), None, one, category)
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
    return {"captures": len({c["batch"] for c in app.store.captures()}), "doubts": len(app.store.doubts()),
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


# -- what I'm not sure about, and what I mix up -------------------------------------------------------


@read("/api/doubts")
def doubts(app, query):
    known, out = app.store.known(), []
    for d in app.store.doubts():
        row = app.store.object(d["object_id"])
        if row is not None and app.store.snapshot_path(row["snapshot"]):
            out.append({**thing_dict(app, row, known), "guess": d["guess"], "other": d["other"].replace(NO_IDEA, ""), "asked": bool(d["asked"])})
    return {"doubts": out}


@write("/api/doubt")
def settle_doubt(app, data):
    """`name`: what it is. Without one: don't ask again."""
    row = _thing(app, data)
    if data.get("name"):
        return correct(app, {"id": row["id"], "name": data["name"]})
    app.store.settle_doubt(row["id"])
    return {}


@read("/api/mixups")
def mixups(app, query):
    from .world import Taught
    taught = Taught.load(app.store)
    pictures = {}
    for e in [*app.store.examples(), *app.store.borrowed()]:
        if e["picture"] and app.store.snapshot_path(e["picture"]):
            pictures.setdefault(e["name"], e["picture"])
    return {"names": [{**m, "mixed": [{"name": n, "likeness": round(s, 2), "picture": pictures.get(n)} for n, s in m["mixed"]],
                       "picture": pictures.get(m["name"]), "borrowed": m["name"] in taught.borrowed} for m in taught.mixups()]}


# -- cameras, microphones and phones -------------------------------------------------------------------


@write("/api/join")
def join(app, data):
    """A phone or another computer offers its camera. It keeps its name and room until somebody changes them."""
    token = _text(data, "token", 64)
    if not re.fullmatch(r"[\w-]{16,64}", token):
        raise Refused(400, "Something is missing: token.")
    house, source = _house(app), "device:" + token
    watcher = next((w for w in house.watchers if w.camera.given == source), None)
    if watcher is None:
        watcher = house.add_camera(source, _text(data, "room", required=False) or app.assistant.room, _text(data, "name", required=False))
        app.note(f"cheddar: {watcher.name} is a camera in the {watcher.room} now.")
    elif data.get("name") or data.get("room"):
        watcher = house.change_camera(watcher.name, _text(data, "name", required=False), _text(data, "room", required=False))
    return {"name": watcher.name, "room": watcher.room}


@read("/api/devices")
def devices(app, query):
    """What is attached to this computer. Slow: it asks the system."""
    from .camera import list_cameras
    from .voice import list_microphones
    used = {w.camera.using for w in app.house.watchers} if app.house else set()
    found = list_cameras()
    names = Counter(name.lower() for _, name in found)
    cameras = [{"name": name, "used": number in used,  # a name still fits after unplugging something else, a number may not
                "source": name if names[name.lower()] == 1 and name != "camera" and not name.isdigit() else str(number)}
               for number, name in found]
    try:
        microphones = [{"name": name, "usual": usual} for _, name, usual in list_microphones()]
    except CheddarError:
        microphones = []
    return {"cameras": cameras, "microphones": microphones, "microphone": app.local_voice.mic.name if app.local_voice else None}


@write("/api/camera/add")
def add_camera(app, data):
    watcher = _house(app).add_camera(_text(data, "source", 300), _text(data, "room"), _text(data, "name", required=False))
    return {"name": watcher.name}


@write("/api/camera/change")
def change_camera(app, data):
    watcher = _house(app).change_camera(_text(data, "camera"), _text(data, "name", required=False), _text(data, "room", required=False))
    return {"name": watcher.name, "room": watcher.room}


@write("/api/camera/remove")
def remove_camera(app, data):
    _house(app).remove_camera(_text(data, "camera"))
    return {}


@write("/api/separate")
def separate(app, data):
    _house(app).separate(_thing(app, data)["id"], _text(data, "camera"))
    return {"text": "Okay, those are two different things."}


@read("/api/conversation")
def conversation(app, query):
    return {"on": app.store.get_state("conversation", True), "window": app.store.get_state("claude window", False)}


@write("/api/conversation")
def set_conversation(app, data):
    """Going on without "hey Cheddar" after an answer, and pictures of the window in front for Claude."""
    for key, state in (("on", "conversation"), ("window", "claude window")):
        if key in data:
            app.store.set_state(state, _switch(data, key))
    return conversation(app, {})


@write("/api/microphone")
def microphone(app, data):
    """`name` as in /api/devices, "" for the computer's usual one, or `off`."""
    if app.listen_with is None:
        raise Refused(409, "I can't change the microphone in this mode.")
    if _switch(data, "off"):
        app.listen_with(None)
        app.remember(no_voice=True)
        return {"text": "I'm not listening on this computer any more."}
    wanted = _text(data, "name", 200, required=False)
    using = app.listen_with(wanted)
    app.remember(mic=wanted or None, no_voice=None)
    return {"text": f"Listening on {using}."}


@write("/api/phones")
def phones(app, data):
    """Let the owner's phones open this page, through Tailscale."""
    from .phones import open_to_phones
    app.open_at(open_to_phones(app.port))
    app.remember(address=app.also)
    return {"address": app.also}


@write("/api/alerts/add")
def alerts_add(app, data):
    """A phone wants messages. `endpoint`, `key` and `secret` are what its browser gave it."""
    number = app.alerts.add(_text(data, "name"), _text(data, "endpoint", 1000), _text(data, "key", 100), _text(data, "secret", 40))
    return {"id": number}


@write("/api/alerts/choose")
def alerts_choose(app, data):
    app.alerts.choose(_text(data, "id"), guard=_switch(data, "guard"), left=_switch(data, "left"), rules=_switch(data, "rules"))
    return {}


@write("/api/alerts/remove")
def alerts_remove(app, data):
    app.alerts.remove(_text(data, "id"))
    return {}


@write("/api/alerts/test")
def alerts_test(app, data):
    problem = app.alerts.send(_text(data, "id"), "This is a test. Your messages will look like this.")
    if problem:
        raise Refused(409, problem)
    return {"text": "Sent. It should be there in a few seconds."}


# -- settings ------------------------------------------------------------------------------------------------------------


@read("/api/settings")
def settings(app, query):
    from .everyday import manner
    faces, friends, brain, bypassed = app.store.faces(), app.assistant.friends, app.assistant.brain, app.assistant.bypassed()
    own, kept_apart, names = app.store.own_faces(), set(app.store.get_state(APART, [])), {f["id"]: f["name"] for f in friends.link.friends()} if friends else {}
    elsewhere = {}
    for r in app.store.shared_faces():
        elsewhere.setdefault(r["name"], set()).add(names.get(r["friend"], "a friend"))
    link = {"on": False, "text": "", "listening": False, "friends": [], "asked": []}
    if friends:
        status = friends.link.status()
        link = {
            "on": friends.on, "text": status["text"], "listening": status["listening"],
            "friends": [{"id": f["id"], "name": f["name"], "share": f["share"], "since": text.humanize(f["since"]),
                         "faces_said": friends.faces.said.get(f["id"], ""), "learn": f["learn"], "own": f["own"], "called": f["called"], "lesson": friends.lessons.get(f["id"], "")}
                        for f in friends.link.friends()],
            "asked": [{"friend": a["friend"], "what": a["what"], "when": text.humanize(a["at"]), "answered": a["answered"]}
                      for a in friends.link.asked()]}
    return {
        "faces": [{"name": text.capitalize(n), "looks": len(v), "own": len(own.get(n, ())), "from": sorted(elsewhere.get(n, ())), "shared": n not in kept_apart, "bypass": n in bypassed, "until": app.assistant._until(bypassed[n]) if bypassed.get(n) else ""} for n, v in faces.items()],
        "faces_ready": bool(app.house and app.house.faces), "guard": bool(app.store.get_state("guard", False)),
        "friends": link, "voice": app.local_voice is not None, "version": __version__, "folder": str(app.store.folder.resolve()),
        "rooms": [r.name for r in app.house.rooms] if app.house else [],
        "cameras": [{"name": w.name, "room": w.room, "device": w.camera.is_browser, "status": "off" if app.store.ghost else w.camera_status(),
                     "source": "" if w.camera.is_browser else redact(w.camera.given)} for w in (app.house.watchers if app.house else ())],
        "alerts": {"key": app.alerts.public_key, "phones": [{**p, "since": text.humanize(p["since"])} for p in app.alerts.phones()]},
        "owner": text.capitalize(app.store.get_state("owner", "")), "voice_enough": app.store.get_state("voice_is_enough", False),
        "asking": {"limit": app.store.get_state("ask_limit", MOST_ASKED), "today": app.store.asked_today(),
                   "ready": bool(brain and brain.send_pictures and brain.available)},
        "claude": brain and {"key": brain.key[-4:], "ready": brain.available, "spent": round(app.store.spend(), 2), "budget": brain.budget},
        "can_add": bool(app.house and app.house.make), "address": app.also, "url": app.other_url, "boot": app.boot, "update": _update(app),
        "manner": manner(app)}


# -- new versions, and other things about the program itself ---------------------------------------------------------


def _update(app):
    from . import computer, graphics, update
    if app.updates is None:
        return None
    if app.card is None:
        app.card = graphics.card() or {}
    u = app.updates
    return {
        "found": u.found and {"version": u.found["version"], "notes": u.found["notes"]}, "problem": u.problem, "why_not": u.why_not(),
        "checked": text.humanize(u.checked) if u.checked else "", "auto": update.automatic(u.folder), "news": update.news(u.folder).get("text", ""),
        "autostart": computer.starts_itself(), "card": app.card.get("name", ""),
        "card_used": any(name != graphics.USUAL for name, _ in graphics.installed())}


def _updates(app):
    if app.updates is None:
        raise Refused(409, "I can't do that in this mode.")
    return app.updates


@write("/api/update/check")
def update_check(app, data):
    _updates(app).look()
    return {}


@write("/api/update")
def update_now(app, data):
    return {"text": _updates(app).go()}


@write("/api/update/auto")
def update_auto(app, data):
    app.remember(auto_update=bool(_switch(data, "on")))
    return {}


@write("/api/gpu")
def gpu(app, data):
    return {"text": _updates(app).use_card(_switch(data, "on") is not False)}


@write("/api/autostart")
def autostart(app, data):
    from . import computer
    return {"text": computer.autostart(app.store.folder, "on" if _switch(data, "on") else "off")}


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
    said = app.assistant.learn_face(name, data.get("room") or None)
    if data.get("mine") is True and name in app.store.faces():
        app.store.set_state("owner", name)
    return {"text": said}


@write("/api/face/forget")
def forget_face(app, data):
    return {"text": app.assistant.forget_face(_text(data, "name"))}


@write("/api/face/share")
def share_face(app, data):
    """May the other Cheddars know this person too, and this one learn about them from the others?"""
    if app.assistant.friends is None:
        raise Refused(409, "I can't do that in this mode.")
    app.assistant.friends.faces.share(_text(data, "name"), bool(_switch(data, "on")))
    return {}


@write("/api/face/bypass")
def face_bypass(app, data):
    """Whose face counts as the owner's too. For so many hours, or until it is taken away."""
    name, hours = _text(data, "name").lower(), data.get("hours") or 0
    if name not in app.store.faces():
        raise Refused(404, "I don't know that face.")
    if _switch(data, "on") is None:
        raise Refused(400, "on should be on or off.")
    if isinstance(hours, bool) or not isinstance(hours, int) or not 0 <= hours <= 24 * 30:
        raise Refused(400, "That isn't a number of hours.")
    app.assistant.set_bypass(name, data["on"], time.time() + hours * 3600 if hours else 0)
    return {}


@write("/api/owner")
def owner(app, data):
    """Whose face may turn things off."""
    name = _text(data, "name", required=False).lower()
    if name and name not in app.store.faces():
        raise Refused(404, "I don't know that face.")
    app.store.set_state("owner", name)
    return {}


@write("/api/owner/voice")
def owner_voice(app, data):
    app.store.set_state("voice_is_enough", bool(_switch(data, "on")))
    return {}


@write("/api/claude/key")
def claude_key(app, data):
    """An API key for Claude, or "" to remove it. It is never given out again, not even to the page."""
    brain, key = app.assistant.brain, _text(data, "key", 400, required=False)
    if brain is None:
        raise Refused(409, "I can't do that in this mode.")
    if key and not re.fullmatch(r"[\x21-\x7e]{20,300}", key):
        raise Refused(400, "That doesn't look like a key. It is one long word that starts with sk-ant.")
    brain.use_key(key)
    save_key(app.store.folder, key)
    return {"text": "Claude accepts it. I'll use it from now on." if key else "I've removed the key."}


@write("/api/asking")
def asking(app, data):
    """How many cut-outs a day may go to Claude."""
    limit = data.get("limit")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 0 <= limit <= 200:
        raise Refused(400, "That should be between 0 and 200.")
    app.store.set_state("ask_limit", limit)
    return {}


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
    switches = {s: _switch(data, s) for s in (*SWITCHES, "learn", "own")}
    if "called" in data:
        switches["called"] = _text(data, "called", 30, required=False)
    _friends(app).set_sharing(_text(data, "friend"), **{s: on for s, on in switches.items() if on is not None})
    return {}


@write("/api/friends/learn")
def friends_learn(app, data):
    """Fetch what a friend's Cheddar learned since the last time."""
    row = next((f for f in _friends(app).link.friends() if f["id"] == data.get("friend") and f["learn"]), None)
    if row is None:
        raise Refused(404, "I'm not learning from them.")
    app.assistant.friends.learn_soon(row["id"])
    return {}


@write("/api/friends/remove")
def friends_remove(app, data):
    _friends(app).remove(_text(data, "friend"))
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
