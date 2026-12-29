"""The page's side of sharing.py: the board of two homes and the film in both."""

from datetime import datetime

from . import CheddarError, text
from .api import Refused, _text, read, write
from .prices import amount, money


def _board(app):
    if app.assistant.tools.board is None:
        raise Refused(409, "I can't do that in this mode.")
    return app.assistant.tools.board


def _try(work, *args, **more):
    try:
        return work(*args, **more)
    except CheddarError as error:
        raise Refused(409, str(error)) from None


@read("/api/board")
def board(app, query):
    b = _board(app)
    mine, met = b.mine(), b.met
    today = datetime.fromtimestamp(b.clock()).date().isoformat()

    def shown(person, r):
        if r["kind"] == "owe":
            back, theirs = r["text"] == "paid back", r["who"] == person         # `who` gets the money, and has given it if it was paid back
            giver, getter = ("You", name) if theirs != back else (name, "you")
            words = f"{giver} paid {getter} back {money(r['cents'] / 100)}" if back else f"{giver} owe{'s' * (giver != 'You')} {getter} {money(r['cents'] / 100)}" + (f" for {r['text']}" if r["text"] else "")
            hint = f"from {'you' if r['by'] in mine else name}"
        else:
            words, hint = text.capitalize(b.line(r)), f"from {'you' if r['by'] in mine else name}"
        return {"key": r["key"], "kind": r["kind"], "words": words, "hint": hint, "over": bool(r["day"]) and r["day"][:10] < today}
    out = []
    partners = {f["id"] for f in b.partners()}
    for person, name in b.people().items():
        rows = sorted(b.rows(person), key=lambda r: (r["kind"] == "owe", r["day"] or "9"))
        out.append({"id": person, "name": name, "rows": [shown(person, r) for r in rows], "balance": b.owes(person) if any(r["kind"] == "owe" for r in rows) else "", "even": not b.balance(person),
                    "trouble": met.get(person, "") if person in partners else ""})
    return {"boards": out, "why": "" if out else _why(b)}


def _why(b):
    try:
        b.person()
    except CheddarError as error:
        return str(error)
    return ""


@write("/api/board")
def add(app, data):
    b = _board(app)
    person, kind, day = _text(data, "person", 80), _text(data, "kind", 10), _text(data, "day", 16, required=False)
    if person not in b.people():
        raise Refused(404, "I don't share a board with them.")
    cents = 0
    if kind == "owe":
        cents = round(100 * (amount(_text(data, "price", 20)) or 0))
        if not cents:
            raise Refused(400, "How much is it?")
    who = _text(data, "who", 4, required=False)
    _try(b.add, person, _text(data, "words", 200, required=kind != "owe"), "plan" if kind == "note" and day else kind, day if kind == "note" else "", who if kind in ("owe", "bring") else "", cents)
    return {}


@write("/api/board/off")
def off(app, data):
    _try(_board(app).take_off, _text(data, "key", 16))
    return {}


@write("/api/board/even")
def even(app, data):
    b, person = _board(app), _text(data, "person", 80)
    if person not in b.people():
        raise Refused(404, "I don't share a board with them.")
    b.paid_back(person, by="them" if b.balance(person) > 0 else "me")
    return {}


# -- the film -------------------------------------------------------------------------------------------------------------------


def _film(app):
    if app.assistant.tools.film is None:
        raise Refused(409, "I can't do that in this mode.")
    return app.assistant.tools.film


@read("/api/film")
def film(app, query):
    f = _film(app)
    return {"now": f.shown(), "friends": [{"id": x["id"], "name": x["name"]} for x in f.friends.link.friends() if x["share"]["together"]] if f.friends.on else []}


@write("/api/film/ask")
def ask(app, data):
    f, who = _film(app), _text(data, "friend", 80)
    friend = next((x for x in f.friends.link.friends() if x["id"] == who), None)
    if not friend:
        raise Refused(404, "I'm not linked with them any more.")
    return {"words": _try(f.invite, friend, _text(data, "title", 80, required=False), _text(data, "page", 2000, required=False))}


@write("/api/film/do")
def do(app, data):
    f, what = _film(app), _text(data, "what", 10)
    if what == "ready":
        return {"words": _try(f.ready)}
    if what == "stop":
        f.leave()
        return {}
    if what in ("play", "pause"):
        _try(f.order, playing=what == "play")
    elif what == "jump":
        by = data.get("by")
        if by not in (-600, -60, -30, -10, 10, 30, 60, 600):
            raise Refused(400, "How far?")
        _try(f.order, by=by)
    else:
        raise Refused(400, "I don't know that.")
    return {}
