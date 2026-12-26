"""Lamps: Philips Hue, WiZ, and any others through Home Assistant.

    lights.all()                       [Lamp(name, room, on, ...)]
    lights.set("bedroom", on=True, level=40, colour="blue")
"""

import base64
import colorsys
import hashlib
import hmac
import json
import re
import socket
import threading
import time
from dataclasses import dataclass
from urllib.parse import quote

from . import CheddarError, lan, text
from .pc import closest

LIST_FOR = 300.0         # seconds that the list of lamps is kept
WIZ_PORT = 38899

# (hue 0-1, saturation 0-1), or a whiteness in kelvin
COLOURS = {"red": (0.0, 1.0), "orange": (0.07, 1.0), "yellow": (0.14, 1.0), "green": (0.33, 1.0), "turquoise": (0.48, 1.0), "cyan": (0.5, 1.0),
           "blue": (0.64, 1.0), "light blue": (0.55, 0.6), "purple": (0.76, 1.0), "violet": (0.76, 1.0), "pink": (0.9, 0.7), "magenta": (0.84, 1.0),
           "white": 4000, "warm white": 2700, "warm": 2700, "warmer": 2700, "colder": 6000, "cooler": 6000, "cosy": 2300, "cozy": 2300, "candlelight": 2200, "cold": 6000, "cool": 6000,
           "cold white": 6000, "cool white": 6000, "daylight": 5500}


@dataclass
class Lamp:
    name: str
    room: str
    system: str     # hue, wiz or assistant
    id: str
    on: bool = False


class Lights:
    """`state` has get_state and set_state, like Store."""

    def __init__(self, state):
        self.state = state
        self._lamps, self._listed, self._lock = [], 0.0, threading.RLock()
        self.trouble = ""       # what went wrong when listing them

    # -- adding them ----------------------------------------------------------------------------------------

    @property
    def known(self):
        """{"hue": {...}, "wiz": {...}, "assistant": {...}} of what was added."""
        return self.state.get_state("lights", {})

    def _keep(self, system, what):
        with self._lock:
            rows = self.known
            rows.pop(system, None)
            if what is not None:
                rows[system] = what
            self.state.set_state("lights", rows)
            self._listed = 0.0

    def add_hue(self, address="", waits=30, sleep=time.sleep):
        """Somebody has to press the button on the bridge. Returns a sentence."""
        if address:
            found = [lan.home_address(address)]
        else:
            found = [a for a, about in lan.discover("upnp:rootdevice").items() if "hue-bridgeid" in about]
            if not found:
                raise CheddarError("I can't find a Hue bridge. Type its address: in the Hue app it is under Settings, My Hue system.")
        for attempt in range(waits):
            try:
                answer, pin = lan.ask_device(found[0], "POST", "/api", {"devicetype": "cheddar#home"})
            except OSError:
                raise CheddarError(f"No Hue bridge answers at {found[0]}.") from None
            row = answer[0] if isinstance(answer, list) and answer and isinstance(answer[0], dict) else {}
            if "success" in row:
                self._keep("hue", {"address": found[0], "key": row["success"]["username"], "pin": pin})
                return self._count("hue")
            if row.get("error", {}).get("type") != 101:
                raise CheddarError("The bridge didn't let me in.")
            if attempt < waits - 1:
                sleep(1)
        raise CheddarError("Press the round button on the Hue bridge, then press Add again within half a minute.")

    def add_wiz(self, key=""):
        """Find WiZ lamps. `key` is what the newest ones want: udp_signing_key from the WiZ app's local integration export."""
        key = key.strip().lower()
        if key and not re.fullmatch(r"[0-9a-f]{32}", key):
            raise CheddarError("That key should have 32 letters and digits.")
        found = {}
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.settimeout(0.4)
            for _ in range(4):
                try:
                    s.sendto(b'{"method":"getPilot","params":{}}', ("255.255.255.255", WIZ_PORT))
                except OSError:
                    break
                until = time.monotonic() + 1
                while time.monotonic() < until:
                    try:
                        said, (address, _) = s.recvfrom(4096)
                        mac = json.loads(said)["result"]["mac"]
                    except (OSError, ValueError, KeyError, TypeError):
                        continue
                    found[str(mac)] = address
        if not found:
            raise CheddarError("I can't find any WiZ lamps. They have to be on at the switch, in the same network as this computer, and Allow "
                               "local communication has to be on in the WiZ app, under Settings, Security.")
        names = (self.known.get("wiz") or {}).get("lamps", {})
        lamps = {mac: {"address": a, "name": names.get(mac, {}).get("name") or f"lamp {n}"} for n, (mac, a) in enumerate(sorted(found.items()), 1)}
        self._keep("wiz", {"lamps": lamps, **({"key": key} if key else {})})
        return self._count("wiz") + " You can give them names below."

    def add_assistant(self, address, token):
        """Home Assistant, with a long-lived access token from its profile page."""
        address, token = lan.base_address(address), token.strip()
        if not re.fullmatch(r"[\w.-]{20,400}", token):
            raise CheddarError("That doesn't look like a token. In Home Assistant, press your name, then Security, then Create token.")
        row = {"address": address, "token": token}
        try:
            self._assistant(row, "GET", "/api/")
        except lan.Refused as error:
            raise CheddarError("Home Assistant didn't accept that token." if error.status in (401, 403) else
                               f"Home Assistant answered with error {error.status}.") from None
        except OSError:
            raise CheddarError(f"No Home Assistant answers at {address}.") from None
        self._keep("assistant", row)
        return self._count("assistant")

    def _count(self, system):
        count = sum(lamp.system == system for lamp in self.all(fresh=True))
        return f"I found {text.pluralize(count, 'lamp')}." if count else "That worked, but there are no lamps in it yet."

    def remove(self, system):
        self._keep(system, None)

    def rename(self, lamp_id, name):
        """WiZ lamps don't tell their name, so they get one here."""
        rows, name = self.known, text.clean_name(name)
        lamp = (rows.get("wiz") or {}).get("lamps", {}).get(lamp_id)
        if not lamp or not name:
            raise CheddarError("That needs a name.")
        lamp["name"] = name
        self._keep("wiz", rows["wiz"])

    # -- the lamps there are -----------------------------------------------------------------------------------

    def all(self, fresh=False):
        with self._lock:
            if fresh or time.monotonic() - self._listed > LIST_FOR or not self._listed:
                lamps, self.trouble = [], ""
                for system, row in self.known.items():
                    try:
                        lamps += getattr(self, f"_list_{system}")(row)
                    except (OSError, CheddarError, KeyError, TypeError, AttributeError) as error:
                        name = {"hue": "the Hue bridge", "wiz": "the WiZ lamps", "assistant": "Home Assistant"}[system]
                        self.trouble = str(error) if isinstance(error, CheddarError) else f"I can't reach {name} right now."
                self._lamps, self._listed = lamps, time.monotonic()
            return self._lamps

    def _list_hue(self, row):
        about = self._hue(row, "GET", "")
        rooms = {n: g["name"] for g in about["groups"].values() if g.get("type") in ("Room", "Zone") for n in g["lights"]}
        return [Lamp(lamp["name"], rooms.get(n, ""), "hue", n, bool(lamp["state"].get("on"))) for n, lamp in about["lights"].items()]

    @staticmethod
    def _list_wiz(row):
        return [Lamp(lamp["name"], "", "wiz", mac) for mac, lamp in row["lamps"].items()]

    def _list_assistant(self, row):
        rooms = {}
        try:   # which lamp is in which room is only told through a template
            words = self._assistant(row, "POST", "/api/template", {
                "template": "{% for s in states.light %}{{ s.entity_id }}|{{ area_name(s.entity_id) or '' }}\n{% endfor %}"}, raw=True)
            rooms = dict(line.split("|", 1) for line in words.decode("utf-8", "replace").splitlines() if "|" in line)
        except OSError:
            pass
        return [Lamp(str(s["attributes"].get("friendly_name") or s["entity_id"]), rooms.get(s["entity_id"], ""), "assistant", s["entity_id"],
                     s["state"] == "on") for s in self._assistant(row, "GET", "/api/states") if s["entity_id"].startswith("light.")]

    def _hue(self, row, method, path, data=None):
        answer, _ = lan.ask_device(row["address"], method, f"/api/{row['key']}{path}", data, row["pin"])
        if isinstance(answer, list) and answer and isinstance(answer[0], dict) and "error" in answer[0]:
            raise CheddarError("The Hue bridge doesn't know me any more. Add it again." if answer[0]["error"].get("type") == 1 else
                               f"The Hue bridge said: {str(answer[0]['error'].get('description'))[:120]}.")
        return answer

    @staticmethod
    def _assistant(row, method, path, data=None, raw=False):
        body = json.dumps(data).encode() if data is not None else None
        headers = {"Authorization": f"Bearer {row['token']}", "Content-Type": "application/json"}
        return (lan.fetch if raw else lan.fetch_json)(row["address"] + path, body, headers, method, 8, proxies={})

    # -- changing them --------------------------------------------------------------------------------------------

    def choose(self, asked):
        """The lamps that are meant by "", "bedroom" or "desk lamp"."""
        lamps = self.all()
        if not lamps:
            raise CheddarError(self.trouble or "I don't have any lights yet. You can add them on the Control page.")
        asked = re.sub(r"^(?:the|my|all|all the|every)\s+|\s+(?:room)$", "", asked.strip().lower())
        if asked in ("", "all", "every", "everything"):
            return lamps
        rooms = sorted({lamp.room for lamp in lamps if lamp.room})
        room, how_well = closest(asked, rooms, least=0.75)
        one, better = closest(asked, lamps, lambda lamp: lamp.name, least=0.7)
        if room and how_well >= better:
            return [lamp for lamp in lamps if lamp.room == room]
        if one:
            return [one]
        raise CheddarError(f"I don't have a light called {asked}. I know " + text.join([*rooms, *(lamp.name for lamp in lamps)][:8]) + ".")

    def set(self, asked="", on=None, level=None, colour=None, change=0):
        """Returns the lamps that were changed. `change` makes them brighter or dimmer than they are."""
        lamps, failed = self.choose(asked), []
        for lamp in lamps:
            try:
                getattr(self, f"_set_{lamp.system}")(self.known[lamp.system], lamp, on, level, COLOURS.get(colour), change)
                lamp.on = on is not False
            except (OSError, KeyError) as error:
                failed.append((lamp, error))
        if len(failed) == len(lamps):
            why = failed[0][1]
            raise CheddarError(f"{text.capitalize(failed[0][0].name)} doesn't answer. Is it on at the switch?" if not isinstance(why, lan.Refused) else
                               "The lamp refused. " + str(why.body.decode("utf-8", "replace"))[:120])
        return [lamp for lamp in lamps if lamp not in [f for f, _ in failed]]

    def _set_hue(self, row, lamp, on, level, colour, change):
        state = {"on": on is not False}
        if on is not False:
            if level is not None:
                state["bri"] = max(1, round(level * 2.54))
            if change:
                state["bri_inc"] = round(change * 2.54)
            if isinstance(colour, tuple):
                state.update(hue=round(colour[0] * 65535), sat=round(colour[1] * 254))
            elif colour:
                state["ct"] = min(500, max(153, round(1e6 / colour)))
        answer = lan.ask_device(row["address"], "PUT", f"/api/{row['key']}/lights/{quote(lamp.id, safe='')}/state", state, row["pin"])[0]
        errors = [r["error"] for r in answer or () if isinstance(r, dict) and "error" in r]
        if errors and len(errors) == len(answer):
            raise lan.Refused(400, str(errors[0].get("description", "")).encode())

    def _set_assistant(self, row, lamp, on, level, colour, change):
        data = {"entity_id": lamp.id}
        if on is not False:
            if level is not None:
                data["brightness_pct"] = level
            if change:
                data["brightness_step_pct"] = change
            if isinstance(colour, tuple):
                data["hs_color"] = [round(colour[0] * 360), round(colour[1] * 100)]
            elif colour:
                data["color_temp_kelvin"] = colour
        self._assistant(row, "POST", f"/api/services/light/turn_{'off' if on is False else 'on'}", data)

    def _set_wiz(self, row, lamp, on, level, colour, change):
        address, params = row["lamps"][lamp.id]["address"], {"state": on is not False}
        if on is not False:
            if change:
                now = self._wiz(address, "getPilot", {}).get("dimming")
                level = min(100, max(10, (now if isinstance(now, int) else 50) + change))
            if level is not None:
                params["dimming"] = max(10, level)
            if isinstance(colour, tuple):
                params.update(zip("rgb", (round(255 * part) for part in colorsys.hsv_to_rgb(*colour, 1.0))))
            elif colour:
                params["temp"] = colour
        self._wiz(address, "setPilot", params, row.get("key"))

    @staticmethod
    def _wiz(address, method, params, key=None):
        message = {"method": method, "params": params}
        if key:
            params = {**params, "sigTs": int(time.time())}
            signature = hmac.new(bytes.fromhex(key), json.dumps(params, separators=(",", ":")).encode(), hashlib.sha256).digest()
            message = {"method": method, "env": "pro", "params": params, "hmac": base64.b64encode(signature).decode()}
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.7)
            s.connect((address, WIZ_PORT))
            for _ in range(3):   # these can get lost
                s.send(json.dumps(message, separators=(",", ":")).encode())
                try:
                    said = json.loads(s.recv(4096))
                except (OSError, ValueError):
                    continue
                if isinstance(said, dict) and said.get("method") == method:
                    if "error" in said:
                        raise lan.Refused(400, b"" if key else b"Newer WiZ lamps want a key from the WiZ app. You can type it on the Control page.")
                    return said.get("result") or {}
        raise OSError("no answer")
