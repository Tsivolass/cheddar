"""The page's side of nearby.py."""

from . import pc, safecopy
from .api import Refused, _switch, _text, read, write
from .follow import HERE
from .handover import there


def _part(app, name):
    part = getattr(app.assistant.tools, name)
    if part is None:
        raise Refused(409, "I can't do that in this mode.")
    return part


def _friend(app, data, key="friend", own=False):
    number = data.get(key)
    found = next((f for f in app.assistant.friends.link.friends() if f["id"] == number and (f["own"] or not own)), None)
    if not found:
        raise Refused(404, "I'm not linked with that computer any more.")
    return found


@read("/api/nearby")
def nearby(app, query):
    a = app.assistant
    if a.tools.together is None:
        return {"ready": False}
    copy, keeper, follow, hand = a.tools.safecopy, a.tools.keeper, a.tools.follow, a.tools.handover
    friends = [{"id": f["id"], "name": f["name"], "called": f["called"], "own": f["own"], **{s: f["share"][s] for s in ("one", "receive", "keep")}, "agreed": a.tools.together.agreed.get(f["id"])}
               for f in a.friends.link.friends()]
    where, sending = copy.friend(), hand.sending
    return {
        "ready": True, "on": a.friends.on, "friends": friends, "tabs": pc.WINDOWS,
        "sending": sending and {"name": sending["name"], "to": sending["to"], "percent": sending["sent"] * 100 // max(1, sending["size"])},
        "follow": {"on": follow.on, "owner": bool(app.store.get_state("owner", "")), "spotify": bool(a.hands and a.hands.spotify.connected),
                   "rooms": [{"name": r, "speaker": follow._of(follow.speakers(), r) or "", "voice": follow._of(follow.voices(), r) or HERE} for r in follow.rooms()],
                   "call": a.calls.call.name if a.calls and a.calls.call and a.calls.call.state == "talking" else ""},
        "copy": {"on": copy.on, "friend": where["called"] if where else "", "words": copy.in_words(), "doing": copy.doing, "problem": copy.problem},
        "kept": [{"key": r["key"], "name": r["name"] or "somebody", "made": safecopy.day(r["made"]) if r["made"] else "", "size": max(1, r["size"] >> 20)} for r in keeper.rows()],
        "limit": keeper.limit, "sizes": safecopy.SIZES}


@write("/api/nearby/share")
def share(app, data):
    """Switches for one friend."""
    friend, together = _friend(app, data), _part(app, "together")
    if _switch(data, "one") is not None:
        together.switch(data["one"], friend["id"])
    others = {k: data[k] for k in ("receive", "keep") if _switch(data, k) is not None}
    if others:
        app.assistant.friends.set_sharing(friend["id"], **others)
    return {}


@write("/api/nearby/page")
def page(app, data):
    """Send an address that was typed or pasted, or the pages in this computer's browser."""
    hand, friend = _part(app, "handover"), _friend(app, data)
    if _switch(data, "tabs"):
        return {"text": hand.send_tabs(friend)}
    url = _text(data, "url", 2000)
    hand.send_page(friend, url if "://" in url else "https://" + url)
    return {"text": f"It's open on {there(friend)}."}


@write("/api/nearby/file")
def file(app, data):
    """First says which file it would be. The page asks, and sends the same again with `sure`."""
    hand, friend = _part(app, "handover"), _friend(app, data)
    name = _text(data, "name", 200, required=False)
    path = hand.find(name) if name else hand.newest_download()
    if not path:
        raise Refused(404, f"I can't find a file called {name}." if name else "There is nothing in Downloads.")
    if data.get("sure") != path.name:
        hand.check(friend, path)
        return {"file": path.name}
    return {"text": hand.send_file(friend, path)}


@write("/api/nearby/stop")
def stop(app, data):
    _part(app, "handover").cancel()
    return {}


@read("/api/nearby/speakers")
def speakers(app, query):
    """What Spotify sees right now."""
    spotify = app.assistant.hands.spotify if app.assistant.hands else None
    return {"speakers": [d["name"] for d in spotify.devices() if d.get("name")] if spotify and spotify.connected else []}


@write("/api/nearby/follow")
def follow(app, data):
    part = _part(app, "follow")
    if _switch(data, "on") is not None:
        part.switch(data["on"])
    if "room" in data:
        room = _text(data, "room", 40).lower()
        if "speaker" in data:
            part.set("room speakers", room, _text(data, "speaker", 60, required=False))
        if "voice" in data:
            part.set("room voices", room, "" if data["voice"] == HERE else _friend(app, data, "voice", own=True)["id"])
    return {}


@write("/api/nearby/music")
def music(app, data):
    return {"text": _part(app, "follow").music_to(_text(data, "room", 40).lower())}


@write("/api/nearby/call")
def call(app, data):
    part = _part(app, "follow")
    return {"text": part.call_here() if data.get("to") == HERE else part.move_call(_friend(app, data, "to", own=True))}


@write("/api/nearby/copy")
def copy(app, data):
    """`do`: begin, confirm, now, stop, look or back."""
    part, do = _part(app, "safecopy"), data.get("do")
    if do == "begin":
        return {"words": part.begin(_friend(app, data)["id"])}
    if do == "confirm":
        part.confirm(_text(data, "third", 20), _text(data, "last", 20))
    elif do == "now":
        part.make_now()
    elif do == "stop":
        part.stop_keeping()
    elif do == "look":
        rows = part.look(_friend(app, data)["id"], _text(data, "words", 1000))
        return {"copies": [{"id": r["id"], "made": safecopy.day(r["made"]), "size": max(1, r["size"] >> 20)} for r in rows]}
    elif do == "back":
        part.bring_back(_friend(app, data)["id"], _text(data, "words", 1000), _text(data, "id", 32))
    else:
        raise Refused(400, "I don't know what to do with the safe copy.")
    return {}


@write("/api/nearby/kept")
def kept(app, data):
    """Copies of others that are here: how big they may be, or delete one."""
    keeper = _part(app, "keeper")
    if "limit" in data:
        if data["limit"] not in safecopy.SIZES or isinstance(data["limit"], bool):
            raise Refused(400, "Choose one of the sizes.")
        app.store.set_state("safe copy limit", data["limit"])
    if "remove" in data and not keeper.drop(key=_text(data, "remove", 40)):
        raise Refused(404, "That copy isn't here any more.")
    return {}
