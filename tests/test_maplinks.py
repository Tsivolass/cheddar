"""Places from a link to a map. The place is the Parthenon, and nothing here asks Google."""

import urllib.error

import pytest
from test_whereabouts import w  # noqa: F401  (a fixture)

from cheddar import CheddarError, maplinks

THERE = (37.9715, 23.7257)
PLACE = "https://www.google.com/maps/place/Parthenon/@37.9800,23.7000,17z/data=!3m1!4b1!4m6!3m5!1s0x14a1:0x3e!8m2!3d37.9715!4d23.7257!16zL20?entry=ttu"
SHORT = "https://maps.app.goo.gl/AbCdEf123"


def never(link):
    raise AssertionError(f"asked for {link}")


@pytest.mark.parametrize("words", [
    PLACE, f"Parthenon\n{PLACE}", "37.9715, 23.7257", "37.9715° N, 23.7257° E", "https://www.google.com/maps/search/?api=1&query=37.9715%2C23.7257",
    "https://maps.google.com/?q=37.9715,23.7257&z=17", "https://maps.google.com/maps?q=loc:37.9715+23.7257", "maps.google.com/maps?ll=37.9715,23.7257", "https://www.google.gr/maps/@37.9715,23.7257,18z",
    "https://www.google.com/maps/search/37.9715,+23.7257?entry=tts", "https://www.google.com/maps/dir/?api=1&destination=37.9715,23.7257", "https://www.google.com/maps/dir/38.1000,23.1000/37.9715,23.7257/@38.0,23.5,11z",
    "https://www.google.com/maps/dir/A/B/@38.0,23.5,11z/data=!4m14!4m13!1m5!2m2!1d23.1000!2d38.1000!1m5!2m2!1d23.7257!2d37.9715!3e0", "https://maps.apple.com/?ll=37.9715,23.7257&q=Parthenon",
    "https://maps.apple.com/place?coordinate=37.9715,23.7257&name=Parthenon", "https://consent.google.com/ml?continue=https://www.google.com/maps/place/P/data%3D!3d37.9715!4d23.7257&gl=GR",
    "https://www.google.com/maps/place/37%C2%B058'17.4%22N+23%C2%B043'32.5%22E/"])
def test_what_a_link_says(words):
    assert maplinks.where(words, never) == pytest.approx(THERE, abs=1e-4)


def test_a_short_link_leads_there():
    asked = []

    def ask(link):
        asked.append(link)
        return ("https://maps.google.com/maps?ftid=1" if link == SHORT else PLACE), ""
    assert maplinks.where(SHORT, ask) == THERE and asked == [SHORT, "https://maps.google.com/maps?ftid=1"]
    assert maplinks.where(SHORT, lambda link: ("", "x !3d37.9715!4d23.7257 y !3d37.9715!4d23.7257")) == THERE


@pytest.mark.parametrize("answer", [("", "nothing"), ("", "!3d37.9715!4d23.7257 !3d38.1000!4d23.1000"), (SHORT, "")])
def test_what_is_not_certain_is_not_used(answer):
    with pytest.raises(CheddarError, match="doesn't say exactly"):
        maplinks.where(SHORT, lambda link: answer)


@pytest.mark.parametrize("link", ["https://www.google.com/maps/@37.9715,23.7257,12z", "https://maps.google.com/?q=Parthenon,+Athens&ftid=0x14:0x3e", "https://www.google.com/maps/dir/A/B/@37.9715,23.7257,18z"])
def test_an_area_is_no_place(link):
    with pytest.raises(CheddarError, match="doesn't say exactly"):
        maplinks.where(link, lambda link: ("", ""))


@pytest.mark.parametrize("link", ["https://example.com/@37.9715,23.7257,18z", "https://google.com.evil.example/maps?q=37.9715,23.7257", "https://google.com@192.168.1.1/maps", "http://192.168.1.1/", "the studio", "12, 45",
                                  "https://www.google.com:8443/maps", "https://[bad"])
def test_only_maps(link):
    with pytest.raises(CheddarError, match="no link to a map"):
        maplinks.where(link, never)
    with pytest.raises(CheddarError, match="no link to a map"):
        maplinks.where(SHORT, lambda asked: (link if "://" in link else "https://nowhere.example/", ""))


def test_when_it_cannot_be_asked():
    def gone(link):
        raise urllib.error.HTTPError(link, 404, "no", {}, None)

    def offline(link):
        raise TimeoutError
    with pytest.raises(CheddarError, match="Copy it again"):
        maplinks.where(SHORT, gone)
    with pytest.raises(CheddarError, match="too long"):
        maplinks.where(SHORT, offline)


def test_real_redirects(monkeypatch):
    """The way through urllib: a redirect is told and not followed."""
    import http.server
    import threading

    class Sends(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.end_headers()

        def log_message(self, *_):
            pass
    with http.server.HTTPServer(("127.0.0.1", 0), Sends) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        monkeypatch.setenv("no_proxy", "127.0.0.1")
        base = f"http://127.0.0.1:{server.server_port}"
        assert maplinks._ask(base + "/x") == (base + "/elsewhere", "")
        server.shutdown()


def test_saying_it(w):  # noqa: F811
    assert w.say(f"the studio is at {PLACE}") == "Okay, I know where the studio is."
    assert w.say("Fame's house is at 37.9800, 23.7300") == "Okay, I know where Fame's is."
    assert w.say(f"save {PLACE} as the gym") == "This is where the studio is already."
    assert w.say("save 38.0000, 23.8000 as home") == "Okay, I know where home is."
    assert w.say("the studio: 37.9700, 23.7200").endswith("kilometres from home.")
    rows = {r["name"]: (r["lat"], r["lon"]) for r in w.places.rows()}
    assert rows == {"studio": (37.97, 23.72), "Fame's": (37.98, 23.73), "home": (38.0, 23.8)}


def test_it_knows_that_you_arrived(w):  # noqa: F811
    w.home()
    w.say("the studio is at 0.0000, 0.0500")
    w.say("I'm going to the studio")
    w.go((0.0, 0.01))
    w.now.t += 15 * 60
    w.go((0.0, 0.05), 0)
    w.go((0.0, 0.05), 5)
    assert w.sent[-1].startswith("You got to the studio in ") and w.say("where am I").lower().startswith("you're at the studio")


def test_a_link_to_something_else(w):  # noqa: F811
    for words in ("what is https://example.com", "the recipe is at https://example.com/soup", "open https://maps.app.goo.gl/x"):
        w.say(words)
    assert w.places.rows() == []
