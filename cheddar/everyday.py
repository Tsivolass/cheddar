"""What the pages can ask for and change about calls, the calendar, the kitchen, and how Cheddar sounds and behaves."""

import base64
from datetime import datetime, timedelta

from . import CheddarError, daily, text
from .api import Refused, _friends, _number, _switch, _text, read, write
from .camera import decode_jpeg

LANGUAGES = ("en", "el")


def _calls(app):
    if app.assistant.calls is None:
        raise Refused(409, "I can't make calls in this mode.")
    return app.assistant.calls


def _agenda(app):
    if app.assistant.agenda is None:
        raise Refused(409, "I have no calendar in this mode.")
    return app.assistant.agenda


# -- calls -----------------------------------------------------------------------------------------------------------------


@write("/api/call/start")
def call_start(app, data):
    friend = next((f for f in _friends(app).link.friends() if f["id"] == data.get("friend")), None)
    if friend is None:
        raise Refused(404, "We aren't connected any more.")
    return {"text": _calls(app).start(friend, bool(_switch(data, "video")))}


@write("/api/call/do")
def call_do(app, data):
    calls = _calls(app)
    ways = {"answer": lambda: calls.answer(), "answer without camera": lambda: calls.answer(video=False), "decline": lambda: calls.decline(), "hang up": lambda: calls.hang_up(),
            "mute": lambda: calls.mute(True), "unmute": lambda: calls.mute(False), "camera on": lambda: calls.film(True), "camera off": lambda: calls.film(False),
            "next camera": lambda: calls.next_camera()}
    way = data.get("way")
    if way not in ways:
        raise Refused(400, "I can't do that.")
    ways[way]()
    return {}


# -- calendar, kitchen and habits ----------------------------------------------------------------------------------------------


@read("/api/everyday")
def everyday(app, query):
    a, store, now = app.assistant, app.store, datetime.now()
    fridge = store.get_state("fridge")
    coming = a.agenda.between(now.timestamp(), (now + timedelta(days=14)).timestamp())[:12] if a.agenda else []
    return {
        "friends": [{"id": f["id"], "name": f["name"]} for f in a.friends.link.friends()] if a.friends and a.calls else [],
        "shopping": daily.shopping(store), "fridge": fridge and {"when": text.humanize(fridge["at"]), "items": fridge["items"]},
        "sees": bool(a.brain and a.brain.available),
        "coming": [{"title": e["title"], "place": e["place"], "when": _moment(e, now), "own": e.get("id")} for e in coming],
        "habits": [{"n": n, "words": a.daily.habit_words(a, action, at)} for n, (action, at) in enumerate(a.habits.found())] if a.habits else []}


def _moment(event, now):
    at = datetime.fromtimestamp(event["start"])
    day = {0: "today", 1: "tomorrow"}.get((at.date() - now.date()).days) or (f"{at:%A}, {at:%B} {at.day}")
    return day if event["all_day"] else "now" if at <= now else f"{day} at {text.clock(at)}"


@write("/api/shopping/add")
def shopping_add(app, data):
    if app.store.ghost:
        raise Refused(409, "Ghost mode is on.")
    names = daily._foods(_text(data, "name", 200).lower())
    if not names:
        raise Refused(400, "That needs a name.")
    daily.buy(app.store, names)
    return {}


@write("/api/shopping/remove")
def shopping_remove(app, data):
    name = _text(data, "name")
    app.store.set_state("shopping", [n for n in daily.shopping(app.store) if n != name])
    return {}


@write("/api/fridge")
def fridge(app, data):
    """A photo from the page, as base64."""
    if app.store.ghost:
        raise Refused(409, "Ghost mode is on.")
    try:
        frame = decode_jpeg(base64.b64decode(data.get("photo") or "", validate=True))
    except (TypeError, ValueError, CheddarError):
        frame = None
    if frame is None:
        raise Refused(400, "I can't read that picture.")
    return {"text": daily.stock(app.assistant, [frame]).split("\n")[0], "ask": bool(app.assistant.pending and app.assistant.pending[0] == "buy")}


@write("/api/habit")
def habit(app, data):
    """Yes or no to something that I noticed they do every day."""
    if app.assistant.habits is None:
        raise Refused(409, "I can't do that in this mode.")
    found, n = app.assistant.habits.found(), _number(data, "n")
    if n >= len(found) or app.assistant.daily.habit_words(app.assistant, *found[n]) != data.get("words"):
        raise Refused(409, "That changed just now. Look again.")
    app.assistant.habits.answer(*found[n], bool(_switch(data, "yes")))
    return {"text": "Okay. It's one of my rules now." if data.get("yes") else "Okay, I won't ask again."}


@write("/api/calendar")
def calendar(app, data):
    address = _text(data, "address", 2000, required=False)
    _agenda(app).connect(address)
    return {"text": "Connected." if address else "Disconnected."}


@write("/api/calendar/travel")
def travel(app, data):
    minutes = _number(data, "minutes")
    if minutes > 240:
        raise Refused(400, "That should be between 0 and 240 minutes.")
    app.store.set_state("travel", minutes)
    return {}


@write("/api/calendar/remove")
def calendar_remove(app, data):
    _agenda(app).remove(_text(data, "id"))
    return {}


# -- what I know about you, and how I am ------------------------------------------------------------------------------------------


@write("/api/fact/remove")
def fact_remove(app, data):
    app.store.remove_facts([_number(data, "id")])
    return {}


def manner(app):
    """For the settings page."""
    a, store = app.assistant, app.store
    return {
        "style": a.style, "styles": list(daily.STYLES), "voice": store.get_state("voice number", 0), "language": store.get_state("language", "en"),
        "gestures": store.get_state("gestures", True), "gaming": store.get_state("gaming by itself", True), "playing": bool(a.gaming and a.gaming.on),
        "calendar": a.agenda and {"on": bool(a.agenda.link), "problem": a.agenda.problem, "travel": a.agenda.travel}}


@write("/api/manner")
def manner_change(app, data):
    store = app.store
    if "style" in data:
        if data["style"] not in daily.STYLES:
            raise Refused(400, "I don't know that one.")
        store.set_state("style", data["style"])
    if "voice" in data:
        if _number(data, "voice") > 9:
            raise Refused(400, "I have ten voices.")
        store.set_state("voice number", data["voice"])
        app.assistant.announce(f"This is voice {data['voice'] + 1}.")
    if "language" in data:
        if data["language"] not in LANGUAGES:
            raise Refused(400, "I don't know that one.")
        store.set_state("language", data["language"])
    for key, state in (("gestures", "gestures"), ("gaming", "gaming by itself")):
        if _switch(data, key) is not None:
            store.set_state(state, data[key])
    return {}
