"""The page's side of features.py: everything Cheddar can do, and what works here right now."""

from . import features, tools
from .abilities import AT, FEATURES
from .api import read


@read("/api/features")
def everything(app, query):
    rows = [{"topic": topic, "rows": [{"name": f.name, "does": f.does, "better": f.better, "say": [s for s in f.say if s], "state": state, "how": how, "page": page, "at": AT.get(f.name, "")} for f, state, how, page in found]}
            for topic, found in features.look(app.assistant)]
    return {"topics": rows, "all": len(FEATURES), "ready": sum(r["state"] == "ready" for t in rows for r in t["rows"])}


tools.FILES["/features.txt"] = lambda app, query: (features.as_file(app.assistant).encode(), "text/plain; charset=utf-8")
