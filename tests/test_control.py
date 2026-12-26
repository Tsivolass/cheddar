import pytest
from test_actions import FakeComputer
from test_api import ok
from test_server import Client

from cheddar import server
from cheddar.actions import Hands
from cheddar.commands import Assistant
from cheddar.routines import Routines
from cheddar.weather import Weather


@pytest.fixture
def web(store):
    assistant = Assistant(store)
    assistant.hands = Hands(store, FakeComputer(), sleep=lambda s: None)
    assistant.routines = Routines(assistant, Weather(store))
    app = server.App(assistant, port=0, quiet=True)
    app.start()
    client = Client(app)
    client.hands, client.routines = assistant.hands, assistant.routines
    yield client
    app.stop()


def test_the_remote(web):
    assert ok(web("GET", "/api/control"))["computers"] == [{"id": "here", "name": "main pc", "here": True}]
    ok(web.post("/api/do", {"action": {"do": "media", "way": "next"}}))
    ok(web.post("/api/do", {"action": {"do": "volume", "way": "up"}}))
    assert len(web.hands.computer.done) == 2
    ok(web.post("/api/computer/name", {"name": "The Tower"}))
    assert ok(web("GET", "/api/control"))["computers"][0]["name"].lower() == "tower"


def test_risky_buttons_need_a_yes(web):
    action = {"do": "power", "way": "off"}
    status, reply = web.post("/api/do", {"action": action})
    assert status == 409 and "Turn off the main pc?" in reply["error"] and web.hands.computer.done == []
    ok(web.post("/api/do", {"action": action, "sure": True}))
    assert web.hands.computer.done


@pytest.mark.parametrize("action", [None, "open discord", {"do": "run", "what": "x"}, {"do": "light"}, {"do": "volume", "way": "set"}])
def test_other_things_are_refused(web, action):
    assert web.post("/api/do", {"action": action, "sure": True})[0] == 400 and web.hands.computer.done == []


def test_rules_from_the_page(web):
    said = ok(web.post("/api/rule/add", {"text": "Every weekday at 8, open Discord."}))["text"]
    assert "On weekdays at 8:00 AM" in said
    (rule,) = ok(web("GET", "/api/control"))["rules"]
    assert (rule["when"], rule["does"], rule["on"]) == ("On weekdays at 8:00 AM", "open discord", True)
    ok(web.post("/api/rule/switch", {"id": rule["id"], "on": False}))
    assert not web.routines.rows()[0]["on"]
    ok(web.post("/api/rule/run", {"id": rule["id"]}))
    ok(web.post("/api/rule/remove", {"id": rule["id"]}))
    assert ok(web("GET", "/api/control"))["rules"] == []
    assert web.post("/api/rule/run", {"id": rule["id"]})[0] == 404
    assert "don't understand" in web.post("/api/rule/add", {"text": "purple monkey dishwasher"})[1]["error"]


def test_trying_a_risky_rule_needs_a_yes(web):
    ok(web.post("/api/rule/add", {"text": "every day at 1 am turn off the main pc"}))
    number = web.routines.rows()[0]["id"]
    assert web.post("/api/rule/run", {"id": number})[0] == 409 and web.hands.computer.done == []


def test_quiet_hours_and_when_everyone_is_gone(web):
    ok(web.post("/api/quiet", {"on": True, "from": "22:30", "to": "07:00"}))
    ok(web.post("/api/empty", {"minutes": 25}))
    now = ok(web("GET", "/api/control"))
    assert now["quiet"] == ["22:30", "07:00"] and now["empty_for"] == 25
    ok(web.post("/api/quiet", {"on": False}))
    assert ok(web("GET", "/api/control"))["quiet"] is None and not web.routines.quiet()
    for path, bad in [("/api/quiet", {"on": True, "from": "25:00", "to": "07:00"}), ("/api/quiet", {"on": True, "from": 3, "to": "07:00"}),
                      ("/api/empty", {"minutes": 1}), ("/api/empty", {"minutes": "5"}), ("/api/asking", {"limit": 5000}), ("/api/lights/add", {"system": "x"})]:
        assert web.post(path, bad)[0] == 400, (path, bad)


def test_the_owner_and_the_daily_limit(web, store):
    assert web.post("/api/owner", {"name": "nobody"})[0] == 404
    ok(web.post("/api/owner/voice", {"on": True}))
    ok(web.post("/api/asking", {"limit": 5}))
    settings = ok(web("GET", "/api/settings"))
    assert (settings["owner"], settings["voice_enough"], settings["asking"]["limit"]) == ("", True, 5)


def test_coming_back_from_spotify(web, monkeypatch):
    client = "0123456789abcdef" * 2
    url = ok(web.post("/api/spotify/begin", {"client": client}))["url"]
    assert url.startswith("https://accounts.spotify.com/authorize?") and f"127.0.0.1%3A{web.app.port}%2Fspotify" in url
    status, page = web("GET", "/spotify?state=wrong&code=abc")
    assert status == 200 and b"no longer going on" in page
    status, page = web("GET", "/spotify?state=<script>&error=<b>")
    assert b"<script>" not in page and b"<b>" not in page
    assert not web.hands.spotify.connected


def test_secrets_never_reach_the_page(web, store):
    store.set_state("spotify", {"client": "c", "refresh": "SECRET1"})
    store.set_state("lights", {"wiz": {"lamps": {}, "key": "SECRET2"}})
    store.set_state("tv", {"address": "192.168.1.5", "macs": [], "key": "SECRET3"})
    assert "SECRET" not in str(ok(web("GET", "/api/control"))) + str(ok(web("GET", "/api/lights"))) + str(ok(web("GET", "/api/settings")))
