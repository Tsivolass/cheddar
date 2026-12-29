"""The page's side of costs.py: what is paid again and again, the file of a bank, and trials."""

import base64
import binascii
from datetime import date

from . import paying as money_words
from . import statement, tools
from .api import Refused, _number, _text, read, write
from .prices import money

tools.LIMITS["/api/paying/file"] = 17 << 20


def _paying(app):
    if app.assistant.tools.paying is None:
        raise Refused(409, "I can't do that in this mode.")
    return app.assistant.tools.paying


@read("/api/paying")
def paying(app, query):
    p = _paying(app)
    today = p.today()

    def shown(r):
        due = p.next(r)
        return {"id": r["id"], "name": r["name"], "kind": r["kind"], "price": f"{r['price']:.2f}" if r["price"] else "", "every": r["every"], "trial": r["trial"], "over": bool(r["trial"]) and r["trial"] < today.isoformat(),
                "costs": f"{money(r['price'])} {money_words.EVERY[r['every']]}" if r["price"] else "", "was": money(r["was"]) if r["was"] else "", "sure": r["sure"],
                "words": f"The trial ends {money_words.spoken_day(date.fromisoformat(r['trial']), today)}" if r["trial"] else f"Next {money_words.spoken_day(due, today)}" if due else ""}
    rows = p.rows()
    return {"rows": [shown(r) for r in rows], "subscriptions": money(round(p.total("subscription"), 2)) if p.total("subscription") else "", "bills": money(round(p.total("bill"), 2)) if p.total("bill") else "",
            "year": money(round(12 * p.total())) if p.total() else "", "hints": p.hints(), "every": list(statement.PERIODS)}


def _day(data):
    try:
        return date.fromisoformat(data["trial"]) if data.get("trial") else None
    except (TypeError, ValueError):
        raise Refused(400, "Pick the day the trial ends.") from None


@write("/api/paying")
def keep(app, data):
    p = _paying(app)
    price = str(data.get("price") or "")[:20]
    if price and not money_words.amount(price):
        raise Refused(400, "I don't understand that price.")
    paper = data.get("paper")
    more = {"last": str(data["last"])} if paper is not None and money_words.papers._iso(data.get("last")) else {}
    p.add(_text(data, "name", 60), price, str(data.get("every") or "month"), _day(data), str(data.get("kind") or "subscription"), number=_number(data, "id") if data.get("id") is not None else None, **more)
    if paper is not None:
        p.answered(_number(data, "paper"))


@write("/api/paying/file")
def take(app, data):
    try:
        content = base64.b64decode(data.get("file") or "", validate=True)
    except (binascii.Error, ValueError, TypeError):
        raise Refused(400, "That file didn't arrive.") from None
    return {"words": _paying(app).take(content)}


@write("/api/paying/words")
def words(app, data):
    """What a mail says, for the form. Nothing is kept."""
    return money_words.from_words(_text(data, "words", 20_000), _paying(app).today())


@write("/api/paying/stopped")
def stopped(app, data):
    _paying(app).stop(_number(data, "id"))


@write("/api/paying/remove")
def remove(app, data):
    _paying(app).remove(_number(data, "id"))


@write("/api/paying/no")
def no(app, data):
    _paying(app).answered(_number(data, "paper"))
