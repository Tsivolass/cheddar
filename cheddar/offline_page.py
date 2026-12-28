"""What the page can ask for and change about the small AI on this computer."""

from .api import Refused, read, write
from .ownbrain import SIZE, supported


def _own(app):
    if app.assistant.tools.own is None:
        raise Refused(409, "I can't do that in this mode.")
    return app.assistant.tools.own


@read("/api/own")
def own(app, query):
    o = _own(app)
    return {"supported": supported(), "installed": o.installed, "progress": o.progress, "trouble": o.trouble, "size": SIZE, "running": o.process is not None,
            "when": app.store.get_state("own brain", "spare")}


@write("/api/own")
def own_change(app, data):
    o = _own(app)
    if "when" in data:
        if data["when"] not in ("spare", "always", "off"):
            raise Refused(400, "I don't know that choice.")
        app.store.set_state("own brain", data["when"])
    if data.get("do") == "install":
        o.install()
    elif data.get("do") == "cancel":
        o.cancel()
    elif data.get("do") == "remove":
        o.remove()
