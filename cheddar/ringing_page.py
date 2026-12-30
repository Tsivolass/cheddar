"""The page's side of ringing.py."""

from urllib.parse import quote

from . import apk, ringing, tools
from .api import Refused, _switch, _text, read, write


def _part(app):
    if app.assistant.tools.phones is None:
        raise Refused(409, "I can't do that in this mode.")
    return app.assistant.tools.phones


@read("/api/ringing")
def state(app, query):
    phones, get = _part(app), app.store.get_state
    return {"phones": phones.lines.rows(), "people": phones.people(), "friends": get(ringing.WITH_FRIENDS, True), "guard": get(ringing.FOR_GUARD, False),
            "pair": f"cheddar://pair?host={quote(app.also)}&key={quote(app.key)}" if app.also else "", "apk": apk.there(), "app": apk.APP}


def _app(app, query):
    if not apk.there():
        raise Refused(404, "The app isn't in this Cheddar. It comes with the installed one.")
    return apk.signed(app.store), "application/vnd.android.package-archive"


tools.FILES["/cheddar.apk"] = _app


@write("/api/ringing/choose")
def choose(app, data):
    for key, kept in (("friends", ringing.WITH_FRIENDS), ("guard", ringing.FOR_GUARD)):
        if data.get(key) is not None:
            app.store.set_state(kept, bool(_switch(data, key)))


@write("/api/ringing/rename")
def rename(app, data):
    _part(app).lines.rename(_text(data, "id"), _text(data, "name", 60))


@write("/api/ringing/remove")
def remove(app, data):
    _part(app).lines.remove(_text(data, "id"))


@write("/api/ringing/test")
def test(app, data):
    return {"text": _part(app).find(only=_text(data, "id"))}
