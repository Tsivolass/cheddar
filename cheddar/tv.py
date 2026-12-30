"""An LG TV: on and off, volume, its apps, YouTube, and messages on the screen.

It speaks the TV's own language (SSAP) in the home network. The first time, the TV asks on its screen whether that is all
right, and gives a key. Everything here returns or raises within a few seconds, except `pair` and `on`.
"""

import asyncio
import copy
import json
import re
import threading
import time
import uuid

from . import CheddarError, lan
from .pc import clean_mac, closest, wake

PAIRING_FOR = 75.0       # seconds to answer the question on the TV
REMOTE_FOR = 30         # seconds that the line for buttons stays open after the last one
STARTS_IN = 35.0         # seconds that a TV may take to start
NOT_ON = ("Power Off", "Suspend", "Active Standby")
YOUTUBE = "youtube.leanback.v4"
SETTING = ("On the TV, look in Settings, General, for Turn on via Wi-Fi (also called TV On With Mobile), and switch it on. "
           "If the TV has a network cable, that works best.")

# What the TV is asked to allow. "signed" is the request that LG TVs have accepted for years. Newer ones refuse it and want
# the same without the signature.
_ALLOW = ["LAUNCH", "LAUNCH_WEBAPP", "CLOSE", "TEST_OPEN", "TEST_PROTECTED", "CONTROL_AUDIO", "CONTROL_DISPLAY", "CONTROL_INPUT_JOYSTICK",
          "CONTROL_INPUT_MEDIA_PLAYBACK", "CONTROL_INPUT_TV", "CONTROL_POWER", "CONTROL_TV_SCREEN", "READ_APP_STATUS", "READ_CURRENT_CHANNEL",
          "READ_INPUT_DEVICE_LIST", "READ_NETWORK_STATE", "READ_RUNNING_APPS", "WRITE_NOTIFICATION_TOAST", "READ_POWER_STATE",
          "CONTROL_INPUT_TEXT", "CONTROL_MOUSE_AND_KEYBOARD", "READ_INSTALLED_APPS", "READ_SETTINGS"]
_SIGNED = {
    "appId": "com.lge.test", "created": "20140509", "serial": "2f930e2d2cfe083771f68e4fe7bb07", "vendorId": "com.lge",
    "localizedAppNames": {"": "LG Remote App", "ko-KR": "리모컨 앱", "zxx-XX": "ЛГ Rэмotэ AПП"}, "localizedVendorNames": {"": "LG Electronics"},
    "permissions": ["TEST_SECURE", "CONTROL_INPUT_TEXT", "CONTROL_MOUSE_AND_KEYBOARD", "READ_INSTALLED_APPS", "READ_LGE_SDX", "READ_NOTIFICATIONS",
                    "SEARCH", "WRITE_SETTINGS", "WRITE_NOTIFICATION_ALERT", "CONTROL_POWER", "READ_CURRENT_CHANNEL", "READ_RUNNING_APPS",
                    "READ_UPDATE_INFO", "UPDATE_FROM_REMOTE_APP", "READ_LGE_TV_INPUT_EVENTS", "READ_TV_CURRENT_TIME"]}
_SIGNATURE = (
    "eyJhbGdvcml0aG0iOiJSU0EtU0hBMjU2Iiwia2V5SWQiOiJ0ZXN0LXNpZ25pbmctY2VydCIsInNpZ25hdHVyZVZlcnNpb24iOjF9.hrVRgjCwXVvE2OOSpDZ58hR"
    "+59aFNwYDyjQgKk3auukd7pcegmE2CzPCa0bJ0ZsRAcKkCTJrWo5iDzNhMBWRyaMOv5zWSrthlf7G128qvIlpMT0YNY+n/FaOHE73uLrS/g7swl3/qH/BGFG2Hu4"
    "RlL48eb3lLKqTt2xKHdCs6Cd4RMfJPYnzgvI4BNrFUKsjkcu+WD4OO2A27Pq1n50cMchmcaXadJhGrOqH5YmHdOCj5NSHzJYrsW0HPlpuAx/ECMeIZYDh6RMqaFM"
    "2DXzdKX9NmmyqzJ3o/0lkk/N97gfVRLW5hA29yeAwaCViZNCP8iC9aO0q9fQojoa7NQnAtw==")

APPS = {"youtube": YOUTUBE, "netflix": "netflix", "prime video": "amazon", "disney plus": "com.disney.disneyplus-prod",
        "spotify": "spotify-beehive", "browser": "com.webos.app.browser", "settings": "com.palm.app.settings", "live tv": "com.webos.app.livetv"}


def _hello(key, signed):
    allow = _ALLOW if signed else sorted({*_ALLOW, *_SIGNED["permissions"]})
    manifest = {"appVersion": "1.1", "manifestVersion": 1, "permissions": allow}
    if signed:
        manifest.update(signed=copy.deepcopy(_SIGNED), signatures=[{"signature": _SIGNATURE, "signatureVersion": 1}])
    return {"type": "register", "id": "register_0",
            "payload": {"forcePairing": False, "pairingType": "PROMPT", "manifest": manifest, **({"client-key": key} if key else {})}}


class _Line:
    """One conversation with the TV."""

    def __init__(self, tv, ports, timeout=4.0):
        """`tv` is {"address", "key", "pin", "signed"}; what the TV gives us is written into it."""
        # Not the library's own version without asyncio: that reads and writes one TLS line from two threads, and now
        # and then an answer gets lost.
        from websockets.asyncio.client import connect
        from websockets.exceptions import WebSocketException
        self.broken = (OSError, WebSocketException)
        self.tv, self.count, self.socket, self.loop = tv, 0, None, asyncio.new_event_loop()
        problem = OSError("no answer")
        for secure, port in ((True, ports[0]), (False, ports[1])):
            if not secure and tv.get("pin"):
                break    # it had a certificate before, so it doesn't get our key without one
            try:
                self.socket = self._wait(self._open(connect, f"{'wss' if secure else 'ws'}://{tv['address']}:{port}", timeout, secure))
                break
            except self.broken as error:
                problem = error
        if self.socket is None:
            self.loop.close()
            raise OSError(str(problem))
        if secure:
            pin = lan.pin_of(self.socket.transport.get_extra_info("ssl_object"))
            if tv.get("pin", pin) != pin:
                self.close()
                raise CheddarError("Another device answered where the TV used to be, so I sent it nothing. If it is the TV after an update, "
                                   "remove it on the Control page and add it again.")
            tv["pin"] = pin

    @staticmethod
    async def _open(connect, address, timeout, secure):
        return await connect(address, ssl=lan.own_certificate() if secure else None, open_timeout=timeout, close_timeout=1, proxy=None,
                             max_size=lan.LARGEST, compression=None, ping_interval=None)

    def _wait(self, work):
        return self.loop.run_until_complete(work)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        try:
            self._wait(self.socket.close())
        except self.broken:
            pass
        finally:
            self.loop.close()

    def _read(self, seconds):
        try:
            said = json.loads(self._wait(asyncio.wait_for(self.socket.recv(), max(0.05, seconds))))
        except (*self.broken, ValueError) as error:
            raise OSError(str(error)) from None
        if not isinstance(said, dict):
            raise OSError("not an answer I understand")
        if not isinstance(said.get("payload"), dict):
            said["payload"] = {}
        return said

    def _send(self, message):
        try:
            self._wait(self.socket.send(json.dumps(message)))
        except self.broken as error:
            raise OSError(str(error)) from None

    def register(self, may_ask, waiting=lambda: None):
        """Say who we are. If the TV doesn't know us and `may_ask`, it puts a question on its screen."""
        until = time.monotonic() + (PAIRING_FOR if may_ask else 8)
        self._send(_hello(self.tv.get("key"), self.tv.get("signed", True)))
        while time.monotonic() < until:
            said = self._read(until - time.monotonic())
            if said.get("type") == "error":
                if self.tv.get("signed", True):
                    self.tv["signed"] = False
                    self._send(_hello(self.tv.get("key"), False))
                    continue
                self.tv.pop("signed", None)
                raise CheddarError("The TV said no. Try again, and choose Accept on its screen." if may_ask else
                                   "The TV doesn't let me in. If this goes on, remove it on the Control page and add it again.")
            if said.get("type") == "registered":
                self.tv["key"] = said["payload"].get("client-key") or self.tv.get("key")
                return self
            if said["payload"].get("pairingType"):
                if not may_ask:
                    raise CheddarError("The TV has forgotten me. Remove it on the Control page and add it again.")
                waiting()
        raise CheddarError("Nobody answered the question on the TV's screen.")

    def ask(self, what, seconds=5.0, **payload):
        self.count += 1
        number, until = f"cheddar_{self.count}", time.monotonic() + seconds
        self._send({"type": "request", "id": number, "uri": "ssap://" + what, "payload": payload})
        while time.monotonic() < until:
            said = self._read(until - time.monotonic())
            if said.get("id") != number:
                continue
            if said.get("type") == "error" or said["payload"].get("returnValue") is False:
                raise lan.Refused(str(said.get("error") or said["payload"].get("errorText") or "refused")[:200], b"")
            return said["payload"]
        raise OSError("no answer")


class _Remote:
    """The TV's line for buttons."""

    def __init__(self, line):
        from urllib.parse import urlsplit

        from websockets.asyncio.client import connect
        self.line, self.socket = line, None
        try:
            address = str(line.ask("com.webos.service.networkinput/getPointerInputSocket").get("socketPath") or "")
            parts = urlsplit(address)
            if parts.scheme not in ("ws", "wss") or parts.hostname != line.tv["address"] or parts.scheme == "ws" and line.tv.get("pin"):
                raise OSError("a strange address")
            self.socket = line._wait(line._open(connect, address, 4.0, parts.scheme == "wss"))
            if parts.scheme == "wss" and lan.pin_of(self.socket.transport.get_extra_info("ssl_object")) != line.tv.get("pin"):
                raise OSError("another device")
        except line.broken as error:
            self.close()
            raise OSError(str(error)) from None
        except lan.Refused:
            self.close()
            raise

    def press(self, name):
        try:
            self.line._wait(self.socket.send(f"type:button\nname:{name}\n\n"))
        except self.line.broken as error:
            raise OSError(str(error)) from None

    def close(self):
        try:
            if self.socket:
                self.line._wait(self.socket.close())
        except self.line.broken:
            pass
        finally:
            self.line.close()


class TV:
    """`state` has get_state and set_state, like Store."""

    ports = (3001, 3000)

    def __init__(self, state, clock=time.time, sleep=time.sleep):
        self.state, self.clock, self.sleep = state, clock, sleep
        self.pairing = ""        # what is going on while a TV is added, for the page
        self._lock = threading.Lock()
        self._remote, self._pressed = None, 0.0

    # -- adding one ---------------------------------------------------------------------------------------

    @property
    def known(self):
        return self.state.get_state("tv", None)

    @staticmethod
    def find():
        """Addresses of LG TVs that are on."""
        return list(lan.discover("urn:lge-com:service:webos-second-screen:1"))

    def pair(self, address=""):
        """Add the TV at this address, or the one there is. Waits for the answer on the TV. Returns a sentence."""
        if not self._lock.acquire(blocking=False):
            raise CheddarError("I'm already adding a TV.")
        try:
            if address:
                address = lan.home_address(address)
            else:
                self.pairing = "Looking for the TV"
                found = self.find()
                if not found:
                    raise CheddarError("I can't find an LG TV. It has to be on, and in the same network as this computer. If it is, type its "
                                       "address: on the TV it is under Settings, Network.")
                address = found[0]
            tv = {"address": address}
            self.pairing = "Asking the TV"
            try:
                with _Line(tv, self.ports) as line:
                    line.register(True, lambda: setattr(self, "pairing", "Look at the TV and choose Accept"))
                    tv["macs"] = self._macs(line)
            except OSError:
                raise CheddarError(f"No LG TV answers at {address}. Is it on, and in the same network as this computer?") from None
            self.state.set_state("tv", tv)
            return "The TV is added. " + ("" if tv["macs"] else "It didn't tell me how to turn it on, so I can only turn it off. ") + SETTING
        finally:
            self.pairing = ""
            self._lock.release()

    @staticmethod
    def _macs(line):
        try:
            about = line.ask("com.webos.service.connectionmanager/getinfo")
        except OSError:
            return []
        cards = [about.get(k) for k in ("wiredInfo", "wifiInfo")]
        return [m for m in (clean_mac(c.get("macAddress", "")) for c in cards if isinstance(c, dict)) if m]

    def remove(self):
        self.state.set_state("tv", None)

    # -- using it ---------------------------------------------------------------------------------------------

    def _tv(self):
        tv = self.known
        if not tv:
            raise CheddarError("I don't have a TV yet. You can add your LG TV on the Control page.")
        return tv

    def _line(self, timeout=4.0):
        tv = self._tv()
        before = dict(tv)
        line = _Line(tv, self.ports, timeout)
        try:
            line.register(False)
        except BaseException:
            line.close()
            raise
        if tv != before and self.known:
            self.state.set_state("tv", tv)
        return line

    def _do(self, work, off="The TV doesn't answer. It is probably off."):
        try:
            with self._line() as line:
                return work(line)
        except lan.Refused as error:
            raise CheddarError(f"The TV wouldn't do that ({error.status}).") from None
        except OSError:
            raise CheddarError(off) from None

    @staticmethod
    def _awake(line):
        """Is the picture on? A TV that is off can still answer."""
        try:
            now = line.ask("com.webos.service.tvpower/power/getPowerState")
        except lan.Refused:
            return True          # an older one, which answers only while it is on
        if now.get("state") == "Screen Off":
            line.ask("com.webos.service.tvpower/power/turnOnScreen")
            return True
        going = str(now.get("processing") or "").lower()
        return now.get("state") not in NOT_ON and "power off" not in going and "suspend" not in going and "standby" not in going

    @property
    def is_on(self):
        try:
            with self._line(2.0) as line:
                return self._awake(line)
        except (OSError, CheddarError):
            return False

    def on(self):
        """Turn it on and wait until it listens. Returns whether it was off."""
        tv = self._tv()
        if self.is_on:
            return False
        if not tv.get("macs"):
            raise CheddarError("I don't know how to turn this TV on. Turn it on yourself, then add it again on the Control page.")
        until = self.clock() + STARTS_IN
        while self.clock() < until:
            wake(tv["macs"], [tv["address"]])
            self.sleep(1.5)
            if self.is_on:
                self.sleep(1.5)     # it answers a little before it can start an app
                return True
        raise CheddarError("The TV didn't turn on. " + SETTING)

    def off(self):
        """Returns whether it was on."""
        try:
            with self._line() as line:
                if not self._awake(line):
                    return False
                try:
                    line.ask("system/turnOff", 2.0)
                except lan.Refused:
                    raise
                except OSError:
                    pass             # it can go before it has answered
                return True
        except lan.Refused as error:
            raise CheddarError(f"The TV wouldn't turn off ({error.status}).") from None
        except OSError:
            return False

    def volume(self, way, level=None):
        def work(line):
            if way == "set":
                line.ask("audio/setVolume", volume=int(level))
            elif way in ("mute", "unmute"):
                line.ask("audio/setMute", mute=way == "mute")
            else:
                for _ in range(3):
                    line.ask("audio/volumeUp" if way == "up" else "audio/volumeDown")
        self._do(work)

    # -- the arrows, from the app. The TV has a line of its own for them, which stays open while they are used.

    BUTTONS = ("UP", "DOWN", "LEFT", "RIGHT", "ENTER", "BACK", "HOME", "EXIT", "MENU", "VOLUMEUP", "VOLUMEDOWN", "MUTE", "CHANNELUP", "CHANNELDOWN", "PLAY", "PAUSE")

    def button(self, name):
        if name not in self.BUTTONS:
            raise CheddarError("The TV has no such button.")
        with self._lock:
            for again in (False, True):
                try:
                    if self._remote is None:
                        self._remote = _Remote(self._line())
                    self._remote.press(name)
                    break
                except (OSError, lan.Refused):      # it was switched off meanwhile, or a line of a minute ago is gone
                    old, self._remote = self._remote, None
                    if old:
                        old.close()
                    if again or old is None:
                        raise CheddarError("The TV doesn't answer. It is probably off.") from None
            self._pressed = time.monotonic()
        timer = threading.Timer(REMOTE_FOR + 1, self._let_go)
        timer.daemon = True
        timer.start()

    def _let_go(self):
        with self._lock:
            if self._remote and time.monotonic() - self._pressed >= REMOTE_FOR:
                self._remote.close()
                self._remote = None

    def media(self, way):
        if way in ("next", "previous"):
            raise CheddarError("I can't skip on the TV.")
        self._do(lambda line: line.ask("media.controls/" + way))

    def playing(self):
        """"playing", "paused" or another word for what the app in front does, or "" if it shows no film."""
        rows = self._do(lambda line: line.ask("com.webos.media/getForegroundAppInfo")).get("foregroundAppInfo")
        states = [r["playState"] for r in rows if isinstance(r, dict) and isinstance(r.get("playState"), str)] if isinstance(rows, list) else []
        return next((s for s in states if s in ("playing", "paused")), states[0] if states and states[0] != "unloaded" else "")

    def open(self, asked):
        """Start an app by its name. Returns the name the TV has for it."""
        def work(line):
            rows = [r for r in line.ask("com.webos.applicationManager/listLaunchPoints").get("launchPoints", ())
                    if isinstance(r, dict) and r.get("id") and r.get("title")]
            wanted = APPS.get(asked.lower())
            app = next((r for r in rows if r["id"] == wanted), None) or closest(asked, rows, lambda r: r["title"], least=0.7)[0]
            if not app:
                raise CheddarError(f"I don't see an app called {asked} on the TV.")
            line.ask("system.launcher/launch", id=app["id"])
            return app["title"]
        return self._do(work)

    def youtube(self, video):
        """Play a video. TVs differ in how they want to be told, so the page can choose another way."""
        if not re.fullmatch(r"[\w-]{11}", video):
            raise CheddarError("That isn't a video.")
        link = f"https://www.youtube.com/tv?v={video}"
        ways = ({"contentId": f"v={video}", "params": {"contentId": f"v={video}&pairingCode={uuid.uuid4()}&t=0.0", "contentTarget": link}},
                {"params": {"contentTarget": link}}, {"contentId": link}, {"contentId": video})
        way = ways[self._tv().get("youtube", 0) % len(ways)]
        self._do(lambda line: line.ask("system.launcher/launch", id=YOUTUBE, **way))

    def other_youtube(self):
        """Tell it another way from now on. Returns which."""
        tv = self._tv()
        tv["youtube"] = (tv.get("youtube", 0) + 1) % 4
        self.state.set_state("tv", tv)
        return tv["youtube"] + 1

    def input(self, asked):
        """Show what is plugged in: "hdmi 2", or the name it has on the TV."""
        def work(line):
            rows = [r for r in line.ask("tv/getExternalInputList").get("devices", ()) if isinstance(r, dict) and r.get("id")]
            plain = lambda words: re.sub(r"[\W_]+", "", str(words).lower())
            found = next((r for r in rows if plain(asked) in (plain(r["id"]), plain(r.get("label", "")))), None)
            found = found or closest(asked, rows, lambda r: str(r.get("label") or r["id"]))[0]
            if not found:
                raise CheddarError(f"I don't see {asked} on the TV.")
            line.ask("tv/switchInput", inputId=found["id"])
            return str(found.get("label") or found["id"])
        return self._do(work)

    def show(self, words):
        """A message in the corner of the screen."""
        self._do(lambda line: line.ask("system.notifications/createToast", message=words[:200]))
