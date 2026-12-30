"""The page's side of unlocking.py."""

from . import unlocking
from .api import Refused, _switch, _text, read, write
from .computer import WINDOWS


def _part(app):
    if app.assistant.tools.unlock is None:
        raise Refused(409, "I can't do that in this mode.")
    return app.assistant.tools.unlock


@read("/api/unlock")
def state(app, query):
    return {"windows": WINDOWS, "state": _part(app).state() if WINDOWS else "none", "voice": app.store.get_state(unlocking.BY_VOICE, False)}


@write("/api/unlock")
def now(app, data):
    _part(app)
    place = _text(data, "place", 80) if data.get("place") not in (None, "here") else None
    there = next((f for f in app.assistant.friends.link.friends() if f["id"] == place), None) if place and app.assistant.friends else None
    if place and not there:
        raise Refused(404, "I don't know that computer.")
    return {"text": unlocking.unlock(app.assistant, there)}


@write("/api/unlock/setup")
def setup(app, data):
    _part(app).setup(away=bool(data.get("away")))


@write("/api/unlock/voice")
def by_voice(app, data):
    app.store.set_state(unlocking.BY_VOICE, bool(_switch(data, "on")))
