"""The weather, from Open-Meteo, which is free and needs no account. It is asked about the place the user typed, never
about where this computer is."""

import time
from datetime import datetime
from urllib.parse import urlencode

from . import CheddarError
from .lan import fetch_json

FRESH = 1800
SKY = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "foggy", 48: "foggy", 51: "drizzling", 53: "drizzling", 55: "drizzling",
       56: "icy drizzle", 57: "icy drizzle", 61: "raining lightly", 63: "raining", 65: "raining hard", 66: "freezing rain", 67: "freezing rain",
       71: "snowing lightly", 73: "snowing", 75: "snowing hard", 77: "snowing", 80: "showers", 81: "showers", 82: "heavy showers",
       85: "snow showers", 86: "snow showers", 95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with hail"}
DAY = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "fog", 48: "fog", 51: "drizzle", 53: "drizzle", 55: "drizzle", 56: "icy drizzle",
       57: "icy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain", 71: "light snow", 73: "snow",
       75: "heavy snow", 77: "snow", 80: "showers", 81: "showers", 82: "heavy showers", 85: "snow showers", 86: "snow showers", 95: "thunderstorms",
       96: "thunderstorms with hail", 99: "thunderstorms with hail"}
NO_PLACE = "I don't know which town you want the weather for. Say: my city is, and its name. Or type it on the Control page."


class Weather:
    def __init__(self, state, clock=time.time):
        self.state, self.clock = state, clock
        self._kept = None   # (when, answer)

    @property
    def city(self):
        return self.state.get_state("city", {}).get("name", "")

    def choose(self, name):
        """Remember a town. Returns its full name."""
        name = " ".join(str(name).split())[:80]
        if not name:
            self.state.set_state("city", {})
            self._kept = None
            return ""
        try:
            found = (fetch_json("https://geocoding-api.open-meteo.com/v1/search?" + urlencode({"name": name, "count": 1})) or {}).get("results")
        except OSError:
            raise CheddarError("I can't reach the weather service. Is this computer online?") from None
        if not found:
            raise CheddarError(f"I can't find a town called {name}.")
        try:
            place = {"name": str(found[0]["name"])[:60], "country": str(found[0].get("country", ""))[:60],
                     "at": [round(float(found[0]["latitude"]), 2), round(float(found[0]["longitude"]), 2)]}
        except (KeyError, TypeError, ValueError):
            raise CheddarError("The weather service gave an answer I don't understand.") from None
        self.state.set_state("city", place)
        self._kept = None
        return ", ".join(p for p in (place["name"], place["country"]) if p)

    def _now(self):
        place = self.state.get_state("city", {})
        if not place:
            raise CheddarError(NO_PLACE)
        if self._kept and self.clock() - self._kept[0] < FRESH:
            return self._kept[1]
        ask = {"latitude": place["at"][0], "longitude": place["at"][1], "timezone": "auto", "forecast_days": 2,
               "current": "temperature_2m,weather_code",
               "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset"}
        try:
            answer = fetch_json("https://api.open-meteo.com/v1/forecast?" + urlencode(ask))
            days = answer["daily"]
            out = {"now": (round(answer["current"]["temperature_2m"]), int(answer["current"]["weather_code"])), "days": [
                {"sky": int(days["weather_code"][i]), "high": round(days["temperature_2m_max"][i]), "low": round(days["temperature_2m_min"][i]),
                 "rain": int(days["precipitation_probability_max"][i] or 0), "sunrise": datetime.fromisoformat(days["sunrise"][i]),
                 "sunset": datetime.fromisoformat(days["sunset"][i])} for i in range(2)]}
        except OSError:
            raise CheddarError("I can't reach the weather service. Is this computer online?") from None
        except (KeyError, TypeError, ValueError, IndexError):
            raise CheddarError("The weather service gave an answer I don't understand.") from None
        self._kept = self.clock(), out
        return out

    def words(self, tomorrow=False):
        """'In Athens it's 12 degrees and cloudy. Today up to 15, with a 60 percent chance of rain.'"""
        now = self._now()
        day = now["days"][tomorrow]
        rain = f", with a {day['rain']} percent chance of rain" if day["rain"] >= 30 else ""
        if tomorrow:
            return f"Tomorrow in {self.city}: {DAY.get(day['sky'], 'mixed')}, {day['low']} to {day['high']} degrees{rain}."
        degrees, sky = now["now"]
        return f"In {self.city} it's {degrees} degrees, {SKY.get(sky, 'mixed')}. Today {day['low']} to {day['high']} degrees{rain}."

    def rain(self, tomorrow=False):
        day = self._now()["days"][tomorrow]
        when = "tomorrow" if tomorrow else "today"
        sure = "Probably" if day["rain"] >= 60 else "Maybe" if day["rain"] >= 30 else "Probably not"
        return f"{sure}. The chance of rain {when} in {self.city} is {day['rain']} percent."

    def sun(self, way):
        """Today's "sunrise" or "sunset" as a datetime, or None if that isn't known."""
        try:
            return self._now()["days"][0][way]
        except CheddarError:
            return None
