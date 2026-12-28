"""What the page can ask for and change about prices and parcels."""

from datetime import datetime

from .api import Refused, _number, _text, read, write
from .parcels import COURIERS
from .prices import money


def _errands(app):
    if app.assistant.tools.errands is None:
        raise Refused(409, "I can't do that in this mode.")
    return app.assistant.tools


def _when(at):
    return datetime.fromtimestamp(at).strftime("%d/%m %H:%M") if at else ""


@read("/api/errands")
def errands(app, query):
    t = _errands(app)
    return {
        "claude": bool(app.assistant.brain and app.assistant.brain.available),
        "couriers": [{"key": k, "name": c[0]} for k, c in COURIERS.items()],
        "prices": [{"id": r["id"], "thing": r["thing"], "under": money(r["under"]), "price": r["price"] and money(r["price"]), "low": bool(r["price"] and r["price"] <= r["under"]),
                    "shop": r["shop"], "link": r["link"], "trouble": r["trouble"], "looked": _when(r["looked"])} for r in t.prices.shelf.rows()],
        "parcels": [{"id": r["id"], "name": r["name"], "number": r["number"], "stage": r["stage"], "words": t.parcels.where_is(r), "line": r["line"], "looked": _when(r["looked"]),
                     "courier": COURIERS[r["courier"]][0] if r["courier"] else "", "link": COURIERS[r["courier"]][3].format(r["number"]) if r["courier"] else ""} for r in t.parcels.shelf.rows()]}


@write("/api/price")
def add_price(app, data):
    t = _errands(app)
    t.prices.add(_text(data, "thing", 100), _text(data, "under", 20), str(data.get("link") or "")[:1500])
    t.errands.soon()


@write("/api/price/remove")
def remove_price(app, data):
    _errands(app).prices.shelf.remove(_number(data, "id"))


@write("/api/parcel")
def add_parcel(app, data):
    t = _errands(app)
    courier = str(data.get("courier") or "")
    if courier and courier not in COURIERS:
        raise Refused(400, "I don't know that courier.")
    t.parcels.add(_text(data, "number", 60), str(data.get("name") or "")[:60], courier)
    t.errands.soon()


@write("/api/parcel/arrived")
def parcel_arrived(app, data):
    p = _errands(app).parcels
    p.shelf.change(_number(data, "id"), stage="delivered", since=p.clock())


@write("/api/parcel/remove")
def remove_parcel(app, data):
    _errands(app).parcels.shelf.remove(_number(data, "id"))
