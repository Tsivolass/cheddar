"""The TV, the lamps, Spotify, YouTube and the weather, each against a pretend one that answers as the real one does."""

import asyncio
import datetime
import http.server
import ipaddress
import json
import socket
import ssl
import threading
import urllib.parse

import pytest

from cheddar import CheddarError, lan, lights, music
from cheddar.lights import Lights
from cheddar.music import Spotify
from cheddar.tv import TV, YOUTUBE
from cheddar.weather import Weather


class State(dict):
    def get_state(self, key, default=None):
        return json.loads(self[key]) if key in self else default

    def set_state(self, key, value):
        self[key] = json.dumps(value)


def certificate(folder):
    """A certificate that only vouches for itself, like the ones such devices make."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key, name, now = ec.generate_private_key(ec.SECP256R1()), x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "device")]), datetime.datetime.now(datetime.UTC)
    made = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(1)).not_valid_after(now + datetime.timedelta(9))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False).sign(key, hashes.SHA256()))
    file = folder / "device.pem"
    file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
                     + made.public_bytes(serialization.Encoding.PEM))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(file)
    return context


@pytest.fixture
def at_home(monkeypatch):
    """Let the pretend devices on this computer count as devices at home."""
    monkeypatch.setattr(lan, "home_address", lambda words: words)


# -- the TV ------------------------------------------------------------------------------------------------------------


class PretendTV:
    def __init__(self, folder, refuses_signed=False, says_yes=True):
        self.refuses_signed, self.says_yes, self.on, self.asked, self.keys = refuses_signed, says_yes, True, [], {"known"}
        self.pressed = []
        self.loop, self.port, ready = asyncio.new_event_loop(), 0, threading.Event()

        async def serve():
            from websockets.asyncio.server import serve
            async with serve(self.talk, "127.0.0.1", 0, ssl=certificate(folder)) as server:
                self.port, self.done = server.sockets[0].getsockname()[1], asyncio.Event()
                ready.set()
                await self.done.wait()
        threading.Thread(target=lambda: self.loop.run_until_complete(serve()), daemon=True).start()
        assert ready.wait(10)

    async def talk(self, line):
        async for raw in line:
            if raw.startswith("type:"):         # the line for buttons
                self.pressed.append(raw.split("name:")[1].strip())
                continue
            said = json.loads(raw)
            answers = []
            self.answer(said, lambda payload, kind="response", **more: answers.append({"type": kind, "id": said["id"], "payload": payload, **more}))  # noqa: B023
            for answer in answers:
                await line.send(json.dumps(answer))

    def answer(self, said, answer):
        if said["type"] == "register":
            manifest = said["payload"]["manifest"]
            if self.refuses_signed and "signatures" in manifest:
                answer({}, "error", error="403 invalid signature")
                return
            if said["payload"].get("client-key") not in self.keys:
                answer({"pairingType": "PROMPT", "returnValue": True})
                if not self.says_yes:
                    answer({}, "error", error="403 User denied access")
                    return
            answer({"client-key": "known"}, "registered")
            return
        what = said["uri"].removeprefix("ssap://")
        self.asked.append((what, said["payload"]))
        if what == "tv/getExternalInputList":
            answer({"returnValue": True, "devices": [{"id": "HDMI_1", "label": "PlayStation"}, {"id": "HDMI_2", "label": "HDMI 2"}]})
        elif what.endswith("listLaunchPoints"):
            answer({"returnValue": True, "launchPoints": [{"id": "netflix", "title": "Netflix"}, {"id": YOUTUBE, "title": "YouTube"}, {"id": "ert", "title": "ERTFLIX"}]})
        elif what.endswith("getinfo"):
            answer({"returnValue": True, "wiredInfo": {"macAddress": "a8:23:fe:00:00:01"}, "wifiInfo": {"macAddress": "a8:23:fe:00:00:02"}})
        elif what.endswith("getPointerInputSocket"):
            answer({"returnValue": True, "socketPath": f"wss://127.0.0.1:{self.port}/resources/x/netinput.pointer.sock"})
        elif what.endswith("getPowerState"):
            answer({"returnValue": True, "state": "Active" if self.on else "Active Standby"})
        elif what == "media.controls/play":
            answer({"returnValue": False, "errorText": "nothing is open"})
        else:
            if what == "system/turnOff":
                self.on = False
            answer({"returnValue": True})


@pytest.fixture
def pretend_tv(tmp_path, at_home, monkeypatch):
    made = []

    def make(**how):
        pretend = PretendTV(tmp_path, **how)
        made.append(pretend)
        tv = TV(State(), sleep=lambda s: None)
        tv.ports = (pretend.port, 9)
        monkeypatch.setattr("cheddar.tv.wake", lambda macs, addresses: setattr(pretend, "woken", macs) or setattr(pretend, "on", True))
        return pretend, tv
    yield make
    for pretend in made:
        pretend.loop.call_soon_threadsafe(pretend.done.set)


@pytest.mark.parametrize("refuses_signed", [False, True])
def test_tv(pretend_tv, refuses_signed):
    pretend, tv = pretend_tv(refuses_signed=refuses_signed)
    assert "The TV is added" in tv.pair("127.0.0.1")
    assert tv.known["key"] == "known" and len(tv.known["pin"]) == 64 and tv.known["macs"] == ["a8:23:fe:00:00:01", "a8:23:fe:00:00:02"]
    assert tv.open("netflix") == "Netflix" and tv.open("ert flix") == "ERTFLIX"
    assert tv.input("hdmi 2") == "HDMI 2" and tv.input("playstation") == "PlayStation"
    tv.volume("set", 30)
    tv.youtube("abcdefghijk")
    assert ("audio/setVolume", {"volume": 30}) in pretend.asked
    assert pretend.asked[-1][0] == "system.launcher/launch" and pretend.asked[-1][1]["contentId"] == "v=abcdefghijk"
    with pytest.raises(CheddarError, match="app called tetris"):
        tv.open("tetris")
    with pytest.raises(CheddarError, match="nothing is open"):
        tv.media("play")
    assert tv.off() is True and tv.off() is False and not tv.is_on
    assert tv.on() is True and pretend.woken == tv.known["macs"]
    assert tv.on() is False


def test_the_other_ways_to_start_a_video(pretend_tv):
    pretend, tv = pretend_tv()
    tv.pair("127.0.0.1")
    seen = []
    for _ in range(4):
        tv.youtube("abcdefghijk")
        seen.append(json.dumps({k: v for k, v in pretend.asked[-1][1].items() if k != "params"}))
        tv.other_youtube()
    assert len(set(seen)) == 4 and tv.known["youtube"] == 0


def test_tv_says_no(pretend_tv):
    _, tv = pretend_tv(says_yes=False, refuses_signed=True)
    with pytest.raises(CheddarError, match="said no"):
        tv.pair("127.0.0.1")
    assert tv.known is None


def test_another_device_gets_no_key(pretend_tv):
    pretend, tv = pretend_tv()
    tv.pair("127.0.0.1")
    tv.state.set_state("tv", {**tv.known, "pin": "0" * 64})
    with pytest.raises(CheddarError, match="Another device"):
        tv.volume("up")
    assert not any(a[0].startswith("audio") for a in pretend.asked)


def test_a_tv_that_is_off(at_home):
    tv = TV(State(tv=json.dumps({"address": "127.0.0.1", "key": "k", "macs": []})), sleep=lambda s: None)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        tv.ports = (s.getsockname()[1],) * 2
    assert tv.off() is False
    with pytest.raises(CheddarError, match="probably off"):
        tv.volume("up")
    with pytest.raises(CheddarError, match="don't know how to turn this TV on"):
        tv.on()


# -- lamps --------------------------------------------------------------------------------------------------------------


@pytest.fixture
def web(tmp_path):
    """web(answer, secure) starts a little server; answer(method, path, body, headers) returns (status, json)."""
    servers = []

    def make(answer, secure=False):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                status, said = answer(self.command, self.path, json.loads(body or b"null"), self.headers)
                said = said if isinstance(said, bytes) else json.dumps(said).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(said)))
                self.end_headers()
                self.wfile.write(said)
            do_GET = do_POST = do_PUT = do

            def log_message(self, *_):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        if secure:
            server.socket = certificate(tmp_path).wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server.server_address[1]
    yield make
    for server in servers:
        server.shutdown()
        server.server_close()


def test_hue(web, at_home, monkeypatch):
    changes, pressed = [], []

    def bridge(method, path, body, headers):
        if path == "/api":
            pressed.append(1)
            return 200, [{"success": {"username": "me"}}] if len(pressed) > 2 else [{"error": {"type": 101, "description": "link button not pressed"}}]
        if method == "PUT":
            changes.append((path, body))
            return 200, [{"success": {}}]
        return 200, {"lights": {"1": {"name": "Desk lamp", "state": {"on": True}}, "2": {"name": "Ceiling", "state": {"on": False}}, "3": {"name": "Sink", "state": {"on": False}}},
                     "groups": {"1": {"type": "Room", "name": "Bedroom", "lights": ["1", "2"]}, "2": {"type": "Entertainment", "name": "TV", "lights": ["3"]}}}
    port, ask = web(bridge, secure=True), lan.ask_device
    monkeypatch.setattr(lan, "ask_device", lambda address, method, path, data=None, pin=None: ask(address, method, path, data, pin, port=port))
    mine = Lights(State())
    assert mine.add_hue("127.0.0.1", sleep=lambda s: None) == "I found 3 lamps."
    assert [lamp.name for lamp in mine.set("bedroom", True, 50, "blue")] == ["Desk lamp", "Ceiling"]
    assert changes[0] == ("/api/me/lights/1/state", {"on": True, "bri": 127, "hue": round(0.64 * 65535), "sat": 254})
    mine.set("desk lamp", True, colour="warm white")
    assert changes[-1][1] == {"on": True, "ct": 370}
    mine.set("", on=False)
    assert [c[1] for c in changes[-3:]] == [{"on": False}] * 3
    with pytest.raises(CheddarError, match="light called garage"):
        mine.set("garage", True)
    mine.state.set_state("lights", {"hue": {**mine.known["hue"], "pin": "0" * 64}})
    with pytest.raises(CheddarError, match="Another device"):
        mine.all(fresh=True)
        mine.set("desk lamp", on=False)


def test_home_assistant(web):
    done = []

    def assistant(method, path, body, headers):
        if headers["Authorization"] != "Bearer " + "t" * 30:
            return 401, {}
        if path == "/api/template":
            return 200, b"light.desk|Bedroom\nlight.sink|\n"
        if path == "/api/states":
            return 200, [{"entity_id": "light.desk", "state": "on", "attributes": {"friendly_name": "Desk"}}, {"entity_id": "switch.tv", "state": "on", "attributes": {}},
                         {"entity_id": "light.sink", "state": "off", "attributes": {}}]
        if path != "/api/":
            done.append((path, body))
        return 200, []
    address, mine = f"127.0.0.1:{web(assistant)}", Lights(State())
    with pytest.raises(CheddarError, match="didn't accept"):
        mine.add_assistant(address, "x" * 30)
    assert mine.add_assistant(address, "t" * 30) == "I found 2 lamps."
    mine.set("bedroom", True, change=-25)
    mine.set("desk", on=False)
    assert done == [("/api/services/light/turn_on", {"entity_id": "light.desk", "brightness_step_pct": -25}), ("/api/services/light/turn_off", {"entity_id": "light.desk"})]


def test_wiz(monkeypatch):
    heard = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as lamp:
        lamp.bind(("127.0.0.1", 0))
        monkeypatch.setattr(lights, "WIZ_PORT", lamp.getsockname()[1])

        def answer():
            while True:
                try:
                    raw, whom = lamp.recvfrom(2048)
                except OSError:
                    return
                said = json.loads(raw)
                heard.append(said)
                lamp.sendto(json.dumps({"method": said["method"], "result": {"success": True, "dimming": 40}}).encode(), whom)
        threading.Thread(target=answer, daemon=True).start()
        mine = Lights(State(lights=json.dumps({"wiz": {"key": "ab" * 16, "lamps": {"m1": {"address": "127.0.0.1", "name": "lamp 1"}}}})))
        mine.rename("m1", "Shelf")
        mine.set("shelf", True, change=25)
        assert heard[-1]["params"]["dimming"] == 65 and heard[-1]["env"] == "pro" and len(heard[-1]["hmac"]) == 44
        mine.set("shelf", True, colour="red")
        assert {k: heard[-1]["params"][k] for k in "rgb"} == {"r": 255, "g": 0, "b": 0}


# -- Spotify ---------------------------------------------------------------------------------------------------------------


class PretendSpotify:
    def __init__(self):
        self.calls, self.devices, self.expired, self.premium = [], [{"id": "d1", "name": "MAIN-PC", "type": "Computer"}, {"id": "d2", "name": "My iPhone", "type": "Smartphone"}], False, True

    def fetch(self, url, data=None, headers=None, method=None, timeout=12, proxies=None):
        parts = urllib.parse.urlsplit(url)
        query, path = dict(urllib.parse.parse_qsl(parts.query)), parts.path.removeprefix("/v1")
        if parts.netloc == "accounts.spotify.com":
            form = dict(urllib.parse.parse_qsl(data.decode()))
            self.calls.append(("token", form))
            if self.expired:
                raise lan.Refused(400, b'{"error":"invalid_grant"}')
            return json.dumps({"access_token": "a1", "expires_in": 3600, **({"refresh_token": "r1"} if "code" in form else {})}).encode()
        assert headers["Authorization"] == "Bearer a1"
        self.calls.append((method, path, query, json.loads(data) if data else None))
        if path == "/me/playlists":
            return json.dumps({"items": [{"name": "Drizzy 🔥", "uri": "spotify:playlist:1"}, None, {"name": "Chill Vibes", "uri": "spotify:playlist:2"}], "next": None}).encode()
        if path == "/search":
            kind = query["type"]
            rows = {"artist": [{"name": "Drake", "uri": "spotify:artist:9"}], "track": [{"name": "Hotline Bling", "uri": "spotify:track:7", "artists": [{"name": "Drake"}]}]}
            return json.dumps({kind + "s": {"items": rows.get(kind, [])}}).encode()
        if path == "/me/player/devices":
            return json.dumps({"devices": self.devices}).encode()
        if not self.premium:
            raise lan.Refused(403, b'{"error":{"reason":"PREMIUM_REQUIRED"}}')
        return b"ok, not json"


@pytest.fixture
def spotify(monkeypatch):
    pretend = PretendSpotify()
    monkeypatch.setattr(lan, "fetch", pretend.fetch)
    mine = Spotify(State(), sleep=lambda s: None)
    mine.pretend = pretend
    return mine


def connect(spotify):
    address = spotify.begin("AB" * 16, 8000)
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(address).query))
    assert query["redirect_uri"] == "http://127.0.0.1:8000/spotify" and query["code_challenge_method"] == "S256"
    return spotify.finish({"state": query["state"], "code": "c"})


def test_spotify_sign_in(spotify):
    with pytest.raises(CheddarError, match="32 letters"):
        spotify.begin("my app", 8000)
    assert connect(spotify) == "I'm connected to Spotify." and spotify.connected
    form = spotify.pretend.calls[0][1]
    assert form["grant_type"] == "authorization_code" and len(form["code_verifier"]) >= 43 and "client_secret" not in form
    with pytest.raises(CheddarError, match="no longer going on"):
        spotify.finish({"state": "made up", "code": "c"})


def test_spotify_plays(spotify):
    connect(spotify)
    assert spotify.play("drizzy", "playlist") == "your Drizzy 🔥 playlist"
    assert spotify.pretend.calls[-1] == ("PUT", "/me/player/play", {"device_id": "d1"}, {"context_uri": "spotify:playlist:1"})
    assert spotify.play("drake") == "Drake"
    assert spotify.play("hotline bling", on="phone") == "Hotline Bling by Drake"
    assert spotify.pretend.calls[-1][2:] == ({"device_id": "d2"}, {"uris": ["spotify:track:7"]})
    spotify.media("next")
    assert spotify.pretend.calls[-1][:2] == ("POST", "/me/player/next")


def test_spotify_starts_the_program(spotify):
    connect(spotify)
    there, spotify.pretend.devices = spotify.pretend.devices, []
    spotify.wake_app = lambda: setattr(spotify.pretend, "devices", there)
    assert spotify.play("chill", "playlist") == "your Chill Vibes playlist"


def test_spotify_renews_and_notices_a_lost_sign_in(spotify):
    connect(spotify)
    row = spotify.state.get_state("spotify")
    spotify.state.set_state("spotify", {**row, "until": 0})
    spotify.media("pause")
    assert spotify.state.get_state("spotify")["refresh"] == "r1"        # kept, although no new one came
    spotify.state.set_state("spotify", {**row, "until": 0})
    spotify.pretend.expired = True
    with pytest.raises(CheddarError, match="sign in again"):
        spotify.media("pause")
    assert not spotify.connected and spotify.client == "ab" * 16


def test_spotify_without_premium(spotify):
    connect(spotify)
    spotify.pretend.premium = False
    with pytest.raises(CheddarError, match="only lets me do that with Premium"):
        spotify.play("drake")


# -- YouTube, and the weather -----------------------------------------------------------------------------------------------


def test_reading_youtube_results():
    video = lambda i, title, **more: {"videoRenderer": {"videoId": i, "title": {"runs": [{"text": title}]}, "ownerText": {"runs": [{"text": "Vsauce"}]},
                                                        "lengthText": {"simpleText": "10:01"}, **more}}
    page = "<script>var ytInitialData = " + json.dumps({"contents": [{"adSlotRenderer": {}}, {"list": [video("a" * 11, "One"), video("b" * 11, "Live", lengthText=None),
                                                                                                        video("a" * 11, "One again"), video("c" * 11, "Two")]}]}) + ";</script>"
    assert music.read_results(page) == [("a" * 11, "One again", "Vsauce"), ("c" * 11, "Two", "Vsauce")] or music.read_results(page)[0][1] == "One"
    assert music.read_results("<html>something else</html>") == [] == music.read_results("var ytInitialData = {broken")
    newer = {"lockupViewModel": {"contentId": "d" * 11, "contentType": "LOCKUP_CONTENT_TYPE_VIDEO", "metadata": {"x": {"title": {"content": "Three"}}}}}
    assert music.read_results("window['ytInitialData'] = " + json.dumps([newer])) == [("d" * 11, "Three", "")]


def test_weather(monkeypatch):
    asked = []

    def fetch(url, *_, **__):
        asked.append(url)
        if "geocoding" in url:
            return b"{}" if "Nowhere" in url else json.dumps({"results": [{"name": "Athens", "country": "Greece", "latitude": 37.98376, "longitude": 23.72784}]}).encode()
        return json.dumps({"current": {"temperature_2m": 12.4, "weather_code": 3}, "daily": {
            "weather_code": [61, 0], "temperature_2m_max": [15.2, 17], "temperature_2m_min": [8, 9], "precipitation_probability_max": [70, 0],
            "sunrise": ["2026-12-26T07:38", "2026-12-27T07:38"], "sunset": ["2026-12-26T17:12", "2026-12-27T17:13"]}}).encode()
    monkeypatch.setattr(lan, "fetch", fetch)
    weather = Weather(State())
    with pytest.raises(CheddarError, match="which town"):
        weather.words()
    with pytest.raises(CheddarError, match="can't find a town"):
        weather.choose("Nowhere")
    assert weather.choose(" athens ") == "Athens, Greece"
    assert weather.words() == "In Athens it's 12 degrees, cloudy. Today 8 to 15 degrees, with a 70 percent chance of rain."
    assert weather.words(tomorrow=True) == "Tomorrow in Athens: clear, 9 to 17 degrees."
    assert weather.rain().startswith("Probably.") and weather.sun("sunset").hour == 17
    assert len(asked) == 3 and "latitude=37.98&longitude=23.73" in asked[-1]


def test_only_devices_at_home():
    for bad in ("8.8.8.8", "127.0.0.1", "example.com", "", "192.168.1.999"):
        with pytest.raises(CheddarError):
            lan.home_address(bad)
    assert lan.home_address(" 192.168.1.20 ") == "192.168.1.20"
