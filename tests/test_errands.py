"""Prices that should drop, and parcels."""

import io
import json
import re
import urllib.error
from datetime import datetime, timedelta

import pytest
from conftest import voice
from test_api import ok
from test_brain import brain, message, words  # noqa: F401  (brain is a fixture)
from test_records import web  # noqa: F401

from cheddar import CheddarError, errands, tools
from cheddar.commands import Assistant
from cheddar.parcels import COURIERS, Parcels, Unreadable, could_be, courier_in, number_in, stage_of
from cheddar.prices import Prices, address, amount, money, read, search

DAY = 86400


class Sites:
    """Pretend websites: {part of the address: text, status or exception}."""

    def __init__(self, **pages):
        self.pages, self.asked = pages, []

    def __call__(self, request, timeout):
        self.asked.append(request)
        page = next((p for part, p in self.pages.items() if part in request.full_url), 404)
        if isinstance(page, int):
            raise urllib.error.HTTPError(request.full_url, page, "no", {}, None)
        if isinstance(page, Exception):
            raise page
        return io.BytesIO((page if isinstance(page, str) else json.dumps(page)).encode())


@pytest.fixture
def kit(store):
    a = Assistant(store)
    a._need_owner = lambda *_: None
    a.said, a.shown = [], []
    k = tools.Kit(lambda w, quiet=False: a.said.append(w), lambda w, page="": None, lambda: None, a.shown.append, lambda line: a.said.append("note: " + line), lambda: False, lambda: False)
    errands.add(a, k)
    a.now = [datetime(2026, 11, 24, 12).timestamp()]
    a.tools.prices.clock = a.tools.parcels.clock = lambda: a.now[0]
    return a


# -- prices ------------------------------------------------------------------------------------------------------------------


def test_amounts():
    for given, meant in {"1.299,00 €": 1299, "1,299.00": 1299, "€ 89,90": 89.9, "189.90": 189.9, "1.299": 1299, "12 499,5 €": 12499.5, "400": 400, 249: 249, "1 299 €": 1299}.items():
        assert amount(given) == meant, given
    assert amount("call us") is None and amount("") is None and amount("0") is None and amount(True) is None
    assert (money(89.9), money(400), money(1)) == ("89.90 euros", "400 euros", "1 euro")


def product(price, **more):
    return f'<html><script type="application/ld+json">{json.dumps({"@context": "https://schema.org", "@graph": [{"@type": "WebSite", "name": "Shop"}, {"@type": ["Product"], "name": "Ακουστικά Sony", "offers": {"@type": "Offer", "price": price, "priceCurrency": "EUR", **more}}]})}</script></html>'


def test_what_a_shops_page_says():
    assert read(product("249,90")) == (249.9, "Ακουστικά Sony")
    assert read(product("249.90", availability="https://schema.org/OutOfStock"))[0] is None
    assert read(product("249.90", priceCurrency="USD"))[0] is None
    many = {"@type": "Product", "name": "x", "offers": {"@type": "AggregateOffer", "lowPrice": 199, "highPrice": 260, "priceCurrency": "EUR"}}
    assert read(f'<script type="application/ld+json">[{json.dumps(many)}]</script>')[0] == 199
    listed = {"@type": "Product", "offers": [{"price": 210, "priceCurrency": "EUR"}, {"priceSpecification": [{"price": "205.5", "priceCurrency": "EUR"}]}]}
    assert read(f"<script type='application/ld+json'>{json.dumps(listed)}</script>")[0] == 205.5
    assert read('<meta property="product:price:amount" content="1.049,00"><meta content="EUR" property="product:price:currency"><meta property="og:title" content="TV">') == (1049, "TV")
    assert read('<span itemprop="price" content="59.90">59,90 €</span>')[0] == 59.9
    assert read('<script type="application/ld+json">{broken</script><p>only 5 €</p>') == (None, "")


def test_only_real_shops():
    assert address("www.plaisio.gr/x?a=1") == "https://www.plaisio.gr/x?a=1"
    for bad in ("file:///etc/passwd", "http://192.168.1.1/", "http://localhost/", "http://router.local/", "https://shop.gr:8443/", "https://a@shop.gr/", "javascript:alert(1)", "shop"):
        with pytest.raises(CheddarError):
            address(bad)


def test_a_price_that_drops(kit):
    p = kit.tools.prices
    p.fetch = Sites(plaisio=product(260), public=403)
    p.add("the Sony headphones", "250", "https://www.plaisio.gr/sony")
    p.step()
    assert kit.said == [] and p.shelf.rows()[0]["price"] == 260
    p.fetch.pages["plaisio"] = product(239.9)
    p.step()                                    # too soon to look again
    assert kit.said == []
    kit.now[0] += DAY
    p.step()
    assert kit.said == ["Sony headphones cost 239.90 euros at plaisio.gr."]
    kit.now[0] += DAY
    p.step()
    assert len(kit.said) == 1                   # the same price isn't news
    p.fetch.pages["plaisio"] = product(199)
    kit.now[0] += DAY
    p.step()
    assert len(kit.said) == 2
    p.fetch.pages["plaisio"] = product(20)      # a monthly rate or a spare part
    kit.now[0] += DAY
    p.step()
    assert len(kit.said) == 2 and "can't be right" in p.shelf.rows()[0]["trouble"]
    p.fetch.pages["plaisio"] = product(300)
    kit.now[0] += DAY
    p.step()
    p.fetch.pages["plaisio"] = product(240)
    kit.now[0] += DAY
    p.step()
    assert len(kit.said) == 3                   # it went up and came down again


def test_claude_finds_the_shops_once(kit, brain):  # noqa: F811
    b = brain(message(words("https://www.plaisio.gr/ps5 | 449.90\nhttps://www.public.gr/ps5 | 439,00\nhttp://10.0.0.1/x | 1")))
    p = kit.tools.prices
    p.brain, p.fetch = b, Sites(plaisio=product(449.9), public=403)
    p.add("PlayStation 5", "445")
    p.step()
    assert kit.said == ["PlayStation 5 costs 439 euros at public.gr."]
    assert p.shelf.rows()[0]["links"] == ["https://www.public.gr/ps5", "https://www.plaisio.gr/ps5"]
    kit.now[0] += DAY
    p.step()                                    # now it reads the pages by itself: a second question would fail here
    assert len(b.server.requests) == 1 and p.shelf.rows()[0]["shop"] == "plaisio.gr"
    sent = b.server.requests[0]
    assert sent["tools"][0]["name"] == "web_search" and "<thing>PlayStation 5</thing>" in sent["messages"][0]["content"]


def test_claude_is_asked_only_now_and_then(kit, brain):  # noqa: F811
    b = brain(*[message(words("none"))] * 20)
    p = kit.tools.prices
    p.brain, p.fetch = b, Sites()
    for n in range(6):
        p.add(f"rare thing number {n}", "50")
    p.step()
    assert len(b.server.requests) == 4
    kit.now[0] += DAY
    p.step()
    assert len(b.server.requests) == 6          # the two that had to wait. The others wait for three days
    assert p.shelf.rows()[0]["trouble"] == "I couldn't find a shop that has it."
    assert search(b, "x") == []


def test_prices_by_voice(kit):
    p = kit.tools.prices
    p.brain = type("Claude", (), {"available": True})()
    say = lambda words: kit.handle(words).text
    for sentence, thing, under in (
            ("Hey Cheddar, tell me when the PlayStation 5 drops below 400 euros.", "PlayStation 5", 400), ("let me know if the Sony headphones get cheaper than 199,90", "Sony headphones", 199.9),
            ("tell me when the PS5 Pro drops below six hundred and fifty euros", "PS5 Pro", 650), ("tell me if a Steam Deck costs less than 350 €", "Steam Deck", 350), ("watch the price of the RTX 5070 and tell me when it's under 550 euros", "RTX 5070", 550),
            ("watch the price of AirPods for me under 150", "AirPods", 150), ("track the price of the desk lamp under 30 euros", "desk lamp", 30)):
        assert say(sentence) == "Okay, I'll keep an eye on it.", sentence
        row = p.shelf.rows()[0]
        assert (row["thing"].removesuffix(" for me"), row["under"]) == (thing, under)
    assert say("watch the price of the coffee machine") == "Under how many euros?"
    assert say("A hundred and twenty euros.") == "Okay, I'll keep an eye on it."
    assert p.shelf.rows()[0]["under"] == 120
    assert say("what prices are you watching?").startswith("I'm watching coffee machine, desk lamp")
    p.shelf.change(p.shelf.rows()[0]["id"], price=130.0, shop="public.gr")
    assert say("has the coffee machine dropped yet?") == "Coffee machine: 130 euros at public.gr. You want it under 120 euros."
    assert say("stop watching the price of the coffee machine") == "Okay, I stopped watching the price of coffee machine."


def test_what_only_sounds_like_a_price(kit):
    for sentence in ("tell me when the battery drops below 20", "tell me when it's done", "tell me when the timer is over", "what is the price of bitcoin", "tell me when Blender is done",
                     "when is my appointment", "has the mail come", "what's the price of milk", "when is the washing machine done", "track my workout", "follow Fame", "where is my order book",
                     "what time does the delivery place open", "where is my phone", "did I get a message", "i got my keys"):
        assert kit.route_of(sentence) not in {f.__name__ for _, f in errands.EARLY} or kit_none(kit, sentence), sentence


def kit_none(a, sentence):
    """Matched, but then given up in favour of what comes after."""
    from cheddar.commands import normalise
    t = normalise(sentence)
    return all(f(a, None, **m.groupdict()) is None for p, f in errands.EARLY if (m := p.fullmatch(t)))


# -- parcels -------------------------------------------------------------------------------------------------------------------


def elta(number, *lines):
    return {"status": 1, "result": {number: {"status": 1, "result": [{"date": "24-11-2026", "time": "09:00", "place": "ΑΘΗΝΑ", "status": x} for x in lines]}}}


def test_stages():
    for line, stage in {"Αποστολή παραδόθηκε σε": "delivered", "Σε διανομέα": "close", "Η αποστολή παρελήφθη": "moving", "Δημιουργία ΣΥ.ΔΕ.ΤΑ.": "ordered", "ΕΞΑΓΩΓΉ ΑΠΌ Δ/Κ": "moving",
                        "Απουσία παραλήπτη": "failed", "Δεν παραδόθηκε": "failed", "Επιστροφή στον αποστολέα": "back", "final-destination": "ready", "in-depot": "moving", "Out for delivery": "close",
                        "Not delivered": "failed", "κάτι άλλο": None}.items():
        assert stage_of(line) == stage, line


def test_numbers_and_couriers():
    assert number_in("one two 3 4 56 oh 8 nine 0") == "1234560890" and number_in("el 123 456 789 gr") == "EL123456789GR"
    assert could_be("EL123456789GR")[0] == "elta" and could_be("1234567890") == ["acs", "geniki", "boxnow", "center"] and could_be("123456789012")[0] == "speedex"
    assert courier_in("ACS") == "acs" and courier_in("speed ex") == "speedex" and courier_in("Γενική Ταχυδρομική") == "geniki" and courier_in("the postman") == ""


ACS = '<div publictoken="abc&amp;1"></div>'
CASES = {
    "elta": ("EL123456789GR", {"track.php": elta("EL123456789GR", "Αποστολή σε διανομέα", "Δημιουργία ΣΥ.ΔΕ.ΤΑ.")}, "close"),
    "acs": ("1234567890", {"/el/myacs/": ACS, "api.acscourier": {"items": [{"isDelivered": False, "expectedDeliveryDate": "2026-11-26T00:00:00", "statusHistory": [
        {"controlPointDate": "2026-11-23T10:00:00", "description": "", "controlPoint": "Παραλαβή αποστολής"}, {"controlPointDate": "2026-11-24T08:00:00", "description": "", "controlPoint": "Στο κέντρο διαλογής Αθήνα"},
        {"controlPointDate": None, "controlPoint": "Παραδόθηκε"}]}]}}, "moving"),
    "speedex": ("123456789012", {"speedex": '<style>.delivered-speedex{}</style><div class="timeline-card card"><h4 class="card-title">ΕΞΑΓΩΓΗ ΑΠΌ Δ/Κ</h4><span>23/11/2026 στις 10:00</span></div>'
                 '<div class="timeline-card card delivered-speedex"><h4 class="card-title delivered-title">\n Η ΑΠΟΣΤΟΛΗ ΠΑΡΑΔΟΘΗΚΕ</h4><span>24/11/2026 στις 11:30</span></div>'}, "delivered"),
    "geniki": ("12345678901", {"taxydromiki": {"12345678901": {"TrackAndTraceResult": {"Checkpoints": {"Checkpoint": [{"Status": "ΠΑΡΑΛΑΒΗ", "StatusCode": "C_W3"}, {"Status": "ΑΠΟΥΣΙΑ ΠΑΡΑΛΗΠΤΗ", "StatusCode": "C_EA_AP"}]}}}}}, "failed"),
    "boxnow": ("1234567890", {"boxnow": {"data": [{"state": "final-destination", "etaDate": "2026-11-25T04:00:00Z", "events": []}]}}, "ready"),
    "center": ("013700000001", {"courier.gr": '<div class="status"><strong>Κατάσταση:</strong> <span>(20) OutForDelivery</span></div>'}, "close"),
    "skroutz": ("E8GYRRONRYKL9", {"sendx": {"status": "picked_up", "statusTextEn": "In transit", "trackingDetails": [{"createdAt": "2026-11-23", "description_en": "Picked up"}]}}, "moving"),
}


@pytest.mark.parametrize("key", CASES)
def test_reading_each_courier(key):
    number, pages, stage = CASES[key]
    sites = Sites(**pages)
    assert COURIERS[key][2](number, sites)[0] == stage
    if key == "acs":
        assert sites.asked[1].headers["X-encrypted-key"] == "abc&1" and COURIERS[key][2](number, Sites(**pages))[2] == "2026-11-26"


@pytest.mark.parametrize("key", CASES)
def test_couriers_that_dont_know_or_dont_answer(key):
    nothing = {"elta": {"track.php": {"status": 1, "result": {CASES["elta"][0]: {"status": 0}}}}, "acs": {"/el/myacs/": ACS, "api.acscourier": {"items": [{"statusHistory": []}]}},
               "speedex": {"speedex": '<div class="alert alert-warning">Δεν βρέθηκαν αποτελέσματα.</div>'}, "geniki": {"taxydromiki": {CASES["geniki"][0]: {"TrackAndTraceResult": {"Checkpoints": {}}}}},
               "boxnow": {"boxnow": {"data": []}}, "center": {"courier.gr": '<h4 class="error">Υπήρξε πρόβλημα</h4>'}, "skroutz": {"sendx": 400}}[key]
    number = CASES[key][0]
    assert COURIERS[key][2](number, Sites(**nothing)) is None
    for wrong in (403, "<html>We are improving our page", TimeoutError("slow")):
        try:
            assert COURIERS[key][2](number, Sites(**{"http": wrong})) is None and key == "center"
        except Unreadable as error:
            assert error.refused == (wrong == 403)


def test_a_parcel_from_start_to_end(kit):
    p = kit.tools.parcels
    number = "EL123456789GR"
    sites = p.fetch = Sites(**{"track.php": {"status": 1, "result": {number: {"status": 0}}}})
    say = lambda words: kit.handle(words).text
    assert say("track parcel EL 123 456 789 GR for the headphones") == "Okay, I'll follow it."
    p.step()
    assert say("where are my parcels?") == "No courier knows your headphones yet."
    for lines, said in ((["Αποστολή βρίσκεται σε στάδιο μεταφοράς"], "note: Your headphones are on the way."), (["Σε διανομέα", "x"], "Your headphones are out for delivery."),
                        (["Αποστολή παραδόθηκε", "y"], "Your headphones were delivered.")):
        sites.pages["track.php"] = elta(number, *lines)
        kit.now[0] += 3 * 3600
        p.step()
        p.step()
        assert kit.said[-1] == said
    assert len(kit.said) == 3 and say("where is my parcel") is not None and p.coming() == []
    asked = len(sites.asked)
    kit.now[0] += 5 * 3600
    p.step()
    assert len(sites.asked) == asked        # it's here, so nobody is asked again
    kit.now[0] += 8 * DAY
    p.step()
    assert p.shelf.rows() == []


def test_a_box_that_turns_up(kit, store):
    p = kit.tools.parcels
    p.shelf.add({"number": "1234567890", "name": "", "courier": "acs", "stage": "close", "line": "", "due": "", "looked": kit.now[0], "since": kit.now[0] - 60, "trouble": ""})
    old = {"id": 1, "visible": 1, "first_seen": kit.now[0] - DAY, "name": "box", "room": "hall"}
    p.seen = lambda: [old, {**old, "id": 2, "first_seen": kit.now[0], "name": "mug"}, {**old, "id": 3, "first_seen": kit.now[0], "name": "cardboard box"}]
    p.step()
    p.step()
    assert kit.said == ["I think your parcel arrived. There's a cardboard box in the hall."]
    assert kit.handle("my parcel arrived").text == "Good." and p.coming() == []


def test_a_courier_that_refuses_is_left_alone(kit):
    p = kit.tools.parcels
    p.fetch = Sites(**{"http": 403})
    p.add("1234567890")
    p.step()
    assert len(p.fetch.asked) == 4 and p.where() == "I can't read the page of ACS just now."
    kit.now[0] += 3 * 3600
    p.step()
    assert len(p.fetch.asked) == 4 or p.fetch.asked[4].host == "www.courier.gr"


def test_parcels_by_voice(kit):
    say = lambda words: kit.handle(words).text
    assert say("track my parcel") == "Put its number on my Tools page." and kit.shown == ["/tools#parcels"]
    assert say("where is my parcel?") != "Your parcel" and say("any parcels coming?") == "I'm not following a parcel."
    assert say("follow package 1 2 3 4 5 6 7 8 9 0 with ACS for the lamp") == "Okay, I'll follow it."
    row = kit.tools.parcels.shelf.rows()[0]
    assert (row["number"], row["courier"], row["name"]) == ("1234567890", "acs", "lamp")
    kit.tools.parcels.shelf.change(row["id"], stage="moving", due=str(datetime.fromtimestamp(kit.now[0]).date() + timedelta(days=1)))
    for sentence in ("where is my parcel", "when is my parcel coming", "when will my lamp parcel arrive", "is my package here yet", "what parcels are coming", "are any packages coming today"):
        assert say(sentence) == "Your lamp is on the way with ACS, expected tomorrow.", sentence
    assert kit.route_of("where is my order book") != "_where_parcel"
    assert say("stop following my parcel") == "Okay, I stopped following it."
    with pytest.raises(CheddarError):
        kit.tools.parcels.add("12")


def test_a_strangers_voice_and_ghost_mode(kit, store):
    kit.tools.parcels.add("1234567890", "ring")
    store.add_person("Tsiv", "owner", [0.1] * 4) if hasattr(store, "add_person") else None
    if store.people():
        assert "recognise your voice" in kit.handle("where is my parcel", voice()).text
        assert "recognise your voice" in kit.handle("tell me when the ring drops below 5 euros", voice()).text
    store.ghost = True
    assert "host mode" in kit.handle("follow package 1234567899").text


# -- the page --------------------------------------------------------------------------------------------------------------------


def test_the_page(web):  # noqa: F811
    t, post = web.a.tools, web.post
    t.prices.fetch = t.parcels.fetch = Sites()
    ok(post("/api/price", {"thing": "Ποδήλατο", "under": "300,50", "link": "https://shop.gr/bike"}))
    ok(post("/api/parcel", {"number": "EL 123456789 GR", "name": "", "courier": ""}))
    got = ok(web("GET", "/api/errands"))
    assert got["prices"][0]["under"] == "300.50 euros" and got["parcels"][0]["number"] == "EL123456789GR" and len(got["couriers"]) == 7
    ok(post("/api/parcel/arrived", {"id": got["parcels"][0]["id"]}))
    assert ok(web("GET", "/api/errands"))["parcels"][0]["stage"] == "delivered"
    for path, data in (("/api/price", {"thing": "x", "under": "cheap"}), ("/api/price", {"thing": "x", "under": "5", "link": "http://127.0.0.1/"}), ("/api/price", {"thing": "x", "under": "5"}),
                       ("/api/parcel", {"number": "12"}), ("/api/parcel", {"number": "EL123456789GR"}), ("/api/parcel", {"number": "1234567890", "courier": "pigeon"})):
        status, body = post(path, data)
        assert status in (400, 409) and re.search(r"[a-z]", str(body)), path
    ok(post("/api/price/remove", {"id": got["prices"][0]["id"]}))
    ok(post("/api/parcel/remove", {"id": got["parcels"][0]["id"]}))
    assert Parcels(t.parcels.shelf, print).where() == "I'm not following a parcel." and Prices(t.prices.shelf, print).in_words() == "I'm not watching any prices."


def test_asked_for_by_name_alone(kit):
    """Without the words price or parcel, only what I really watch or follow is meant."""
    say = lambda words: kit.handle(words).text
    assert say("where is my keyboard?") == "I haven't seen your keyboard."
    kit.tools.parcels.add("1234567890", "keyboard", "acs")
    assert say("where is my keyboard?") == "No courier knows your keyboard yet."
    assert "wallet" in say("where is my wallet?")
    assert say("the keyboard arrived") == "Good." and not kit.tools.parcels.coming()
    assert say("where is my keyboard?") == "I haven't seen your keyboard."
    kit.tools.prices.add("Steam Deck", 300, "https://shop.example/deck")
    assert say("what prices are you watching?") == "I'm watching Steam Deck."
    assert say("stop watching the Steam Deck") == "Okay, I stopped watching the price of Steam Deck."
    assert not kit.tools.prices.shelf.rows()
