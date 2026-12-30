"""The page's side of jointly.py: what I show a friend, what a friend shows me, and the music of both."""

from . import CheddarError, tools
from .api import Refused, _text, read, write
from .myscreen import Private


def _part(app, name):
    part = getattr(app.assistant.tools, name)
    if part is None:
        raise Refused(409, "I can't do that in this mode.")
    return part


def _try(work, *args, **more):
    try:
        return work(*args, **more)
    except CheddarError as error:
        raise Refused(409, str(error)) from None


def _friends(app):
    a = app.assistant
    return [f for f in a.friends.link.friends() if not f["own"] and f["share"]["together"]] if a.friends and a.friends.on else []


def _friend(app, data):
    who = _text(data, "friend", 80)
    friend = next((f for f in _friends(app) if f["id"] == who), None)
    if not friend:
        raise Refused(404, "Switch on Do things together for them first, on the Settings page.")
    return friend


@read("/api/screen")
def screen(app, query):
    mine, theirs = _part(app, "myscreen"), _part(app, "theirscreen")
    return {"mine": mine.shown(), "theirs": theirs.shown(), "windows": mine.windows.ready, "friends": [{"id": f["id"], "name": f["name"]} for f in _friends(app)]}


@read("/api/screen/choices")
def choices(app, query):
    """The screens and windows of this computer, asked for only when the list is opened."""
    return {"choices": [{"key": key, "words": words} for key, words in _try(_part(app, "myscreen").choices)]}


@write("/api/screen/show")
def show(app, data):
    mine, friend = _part(app, "myscreen"), _friend(app, data)
    kind, _, number = _text(data, "what", 40).partition(":")
    if kind not in ("screen", "window") or not number.isdecimal():
        raise Refused(400, "Choose what to show.")
    try:
        return {"words": mine.offer(friend, kind, int(number), sure=data.get("sure") is True)}
    except Private:
        return {"private": True}
    except CheddarError as error:
        raise Refused(409, str(error)) from None


@write("/api/screen/stop")
def stop(app, data):
    _part(app, "myscreen").end()
    _part(app, "theirscreen").end()
    return {}


@write("/api/screen/answer")
def answer(app, data):
    words = _part(app, "theirscreen").answer(data.get("yes") is True)
    if words is None:
        raise Refused(409, "Nobody is asking.")
    return {"words": words}


@write("/api/screen/point")
def point(app, data):
    x, y = data.get("x"), data.get("y")
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1 for v in (x, y)):
        raise Refused(400, "Where?")
    if not _part(app, "theirscreen").point(x, y):
        raise Refused(409, "There is nothing to point at just now.")
    return {}


def picture(app, query):
    """The next picture of a friend's screen: eight digits that number it, then the JPEG. Only the digits if there is nothing new yet."""
    theirs = app.assistant.tools.theirscreen
    after = query.get("after", "")
    number, jpeg = theirs.picture(int(after) if after.isdecimal() else 0) if theirs else (0, b"")
    return b"%08d" % (number % 100_000_000) + jpeg, "application/octet-stream"


tools.FILES["/screen.jpg"] = picture


@read("/api/our-music")
def our_music(app, query):
    music = _part(app, "ourmusic")
    spotify = app.assistant.hands and app.assistant.hands.spotify
    return {"now": music.shown(), "connected": bool(spotify and spotify.connected), "friends": [{"id": f["id"], "name": f["name"]} for f in _friends(app)]}


@write("/api/our-music/ask")
def ask(app, data):
    return {"words": _try(_part(app, "ourmusic").invite, _friend(app, data), _text(data, "song", 100, required=False))}


@write("/api/our-music/add")
def add(app, data):
    music = _part(app, "ourmusic")
    words = _try(music.add, _text(data, "song", 100), now=data.get("now") is True)
    if words is None:
        raise Refused(409, "You aren't listening together.")
    return {"words": words}


@write("/api/our-music/do")
def do(app, data):
    music, what = _part(app, "ourmusic"), _text(data, "what", 10)
    if what == "stop":
        music.leave()
        return {}
    if what not in ("play", "pause", "skip"):
        raise Refused(400, "I don't know that.")
    words = _try(music.order, what)
    if words is None:
        raise Refused(409, "You aren't listening together.")
    return {"words": "" if words == "Okay." else words}
