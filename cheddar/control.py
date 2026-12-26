"""What the Control page can ask for and change: music, lights, computers, the TV, and the rules."""

import html
import re

from . import CheddarError, actions, music, text
from .api import Refused, _switch, _text, read, write
from .routines import EMPTY_FOR, QUIET


def _hands(app):
    if app.assistant.hands is None or app.assistant.routines is None:
        raise Refused(409, "I can't control anything in this mode.")
    return app.assistant.hands


def _rule(routines, row):
    return {"id": row["id"], "sort": row["sort"], "when": routines.describe(row), "does": routines.does(row), "on": row["on"], "name": row["name"]}


@read("/api/control")
def control(app, query):
    hands, routines = _hands(app), app.assistant.routines
    computers = [{"id": "here", "name": hands.here, "here": True}] + [
        {"id": number, "name": f["called"], "friend": f["name"], "own": f["own"], "wakes": bool(f["macs"])} for number, f in hands.others().items()]
    tv, spotify = hands.tv.known, hands.spotify
    return {
        "computers": computers, "tv": tv and {"address": tv["address"], "wakes": bool(tv.get("macs")), "way": tv.get("youtube", 0) + 1},
        "pairing": hands.tv.pairing, "spotify": {"on": spotify.connected, "client": spotify.client, "back": f"http://127.0.0.1:{app.port}{music.BACK}"},
        "lights": list(hands.lights.known), "rules": [_rule(routines, r) for r in routines.rows()], "off": hands.counting and hands.called(hands.counting),
        "city": routines.weather.city, "quiet": routines.quiet_hours, "empty_for": app.store.get_state("empty_for", EMPTY_FOR)}


@read("/api/lights")
def lights(app, query):
    """Apart from the rest, because a bridge that doesn't answer takes a while."""
    lights = _hands(app).lights
    lamps = lights.all() if lights.known else ()
    return {"lamps": [{"id": lamp.id, "name": lamp.name, "room": lamp.room, "system": lamp.system} for lamp in lamps], "trouble": lights.trouble}


@read("/api/playing")
def playing(app, query):
    try:
        now = _hands(app).spotify.now()
    except (CheddarError, OSError):
        now = None
    return {"now": now}


@write("/api/do")
def do(app, data):
    """Somebody pressed a button. The page asks first if it is a risky one."""
    hands, action = _hands(app), actions.clean(data.get("action"))
    if action is None:
        raise Refused(400, "I can't do that.")
    if actions.risky(action) and data.get("sure") is not True:
        raise Refused(409, f"{text.capitalize(hands.describe(action))}? That needs a yes.")
    return {"text": hands.do(action)}


@write("/api/computer/name")
def computer_name(app, data):
    _hands(app).rename_here(_text(data, "name", 30))
    return {}


# -- devices -----------------------------------------------------------------------------------------------------------


@write("/api/tv/pair")
def tv_pair(app, data):
    return {"text": _hands(app).tv.pair(_text(data, "address", 40, required=False))}


@write("/api/tv/remove")
def tv_remove(app, data):
    _hands(app).tv.remove()
    return {}


@write("/api/tv/youtube")
def tv_youtube(app, data):
    return {"text": f"I'll use way {_hands(app).tv.other_youtube()} of 4 from now on. Try a video."}


@write("/api/spotify/begin")
def spotify_begin(app, data):
    return {"url": _hands(app).spotify.begin(_text(data, "client", 80), app.port)}


@write("/api/spotify/off")
def spotify_off(app, data):
    _hands(app).spotify.disconnect()
    return {}


@write("/api/lights/add")
def lights_add(app, data):
    lights, system = _hands(app).lights, data.get("system")
    address, key = _text(data, "address", 200, required=False), _text(data, "key", 500, required=False)
    if system == "hue":
        return {"text": lights.add_hue(address)}
    if system == "wiz":
        return {"text": lights.add_wiz(key)}
    if system == "assistant":
        return {"text": lights.add_assistant(address, key)}
    raise Refused(400, "I don't know that kind of light.")


@write("/api/lights/remove")
def lights_remove(app, data):
    _hands(app).lights.remove(_text(data, "system"))
    return {}


@write("/api/lights/rename")
def lights_rename(app, data):
    _hands(app).lights.rename(_text(data, "id"), _text(data, "name", 30))
    return {}


# -- rules ----------------------------------------------------------------------------------------------------------------


@write("/api/rule/add")
def rule_add(app, data):
    from .commands import normalise
    _hands(app)
    words = _text(data, "text", 300)
    made = app.assistant.routines.understand(normalise(words))
    if made is None:
        raise Refused(400, "I don't understand that one. Try it like the examples: when something happens, then what to do.")
    return {"text": app.assistant._later(made, None)}


@write("/api/rule/switch")
def rule_switch(app, data):
    _hands(app)
    app.assistant.routines.switch(_text(data, "id"), bool(_switch(data, "on")))
    return {}


@write("/api/rule/remove")
def rule_remove(app, data):
    _hands(app)
    app.assistant.routines.remove(_text(data, "id"))
    return {}


@write("/api/rule/run")
def rule_run(app, data):
    """Try a rule out."""
    _hands(app)
    routines = app.assistant.routines
    row = next((r for r in routines.rows() if r["id"] == data.get("id")), None)
    if row is None:
        raise Refused(404, "I don't have that rule any more.")
    if any(actions.risky(s["act"]) for s in row["steps"] if "act" in s) and data.get("sure") is not True:
        raise Refused(409, "That needs a yes.")
    routines.perform(row["steps"], trusted=row.get("trusted", False))
    return {}


@write("/api/city")
def city(app, data):
    _hands(app)
    found = app.assistant.routines.weather.choose(_text(data, "name", 80, required=False))
    return {"text": f"I'll use {found}." if found else "I won't look up the weather."}


@write("/api/quiet")
def quiet(app, data):
    """When not to speak without being asked."""
    if _switch(data, "on") is False:
        app.store.set_state("quiet", None)
        return {}
    hours = [data.get("from", QUIET[0]), data.get("to", QUIET[1])]
    if not all(isinstance(h, str) and re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", h) for h in hours):
        raise Refused(400, "Those should be times, such as 23:00.")
    app.store.set_state("quiet", hours)
    return {}


@write("/api/empty")
def empty(app, data):
    """After how many minutes without anybody in view everyone counts as gone."""
    minutes = data.get("minutes")
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not 2 <= minutes <= 240:
        raise Refused(400, "That should be between 2 and 240 minutes.")
    app.store.set_state("empty_for", minutes)
    return {}


def spotify_back(app, query):
    """The page that Spotify sends the browser to after the owner said yes."""
    try:
        said = _hands(app).spotify.finish(query)
    except (CheddarError, Refused) as error:
        said = str(error)
    return ("<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'><title>Spotify - Cheddar</title>"
            "<link rel=stylesheet href='/style.css'><div class='page narrow-page'><h1>Cheddar</h1>"
            f"<p>{html.escape(said)}</p><p><a href='/control#connections'>Back to Control</a></p></div>").encode()
