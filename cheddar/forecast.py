"""The weather somewhere else, and whether it rains here soon. From Open-Meteo like weather.py, which only knows the home town."""

import re
from datetime import date
from urllib.parse import urlencode

from . import text
from .lan import fetch_json

FURTHEST = 15           # days ahead that there is a forecast for
FAMOUS = 200_000        # people. A smaller place in another country is said with its country, because another one may be meant
# Islands and regions that the search only knows as small towns elsewhere: where on them the weather is asked for.
REGIONS = {"crete": ("Heraklion", "GR"), "kreta": ("Heraklion", "GR"), "peloponnese": ("Tripoli", "GR"), "cyprus": ("Nicosia", "CY"), "santorini": ("Thira", "GR"),
           "halkidiki": ("Polygyros", "GR"), "chalkidiki": ("Polygyros", "GR"), "pelion": ("Volos", "GR"), "euboea": ("Chalkida", "GR"), "evia": ("Chalkida", "GR"),
           "κρήτη": ("Heraklion", "GR"), "πελοπόννησος": ("Tripoli", "GR"), "κύπρος": ("Nicosia", "CY"), "σαντορίνη": ("Thira", "GR"), "χαλκιδική": ("Polygyros", "GR"),
           "πήλιο": ("Volos", "GR"), "εύβοια": ("Chalkida", "GR")}
# "I'm packing for ..." with one of these isn't about a place on the map.
NO_PLACE = re.compile(r"(?:the|a|an|my|our|your|his|her|their|this|next)\b.*|.*\b(?:work|trips?|holidays?|vacations?|gym|weekend|school|beach|camping|hiking|skiing|training|moving|"
                      r"tomorrow|today|tonight|days?|weeks?|nights?|uni|university|hospital|wedding|festival|exams?|practice|football|basketball|swimming|picnic|lunch|two|three|four)\b.*", re.I)


def _find(name, home, fetch):
    """(what to call it, latitude, longitude) or None. `home`: the country of the home town."""
    wanted, country = REGIONS.get(name.lower(), (name, ""))
    found = (fetch("https://geocoding-api.open-meteo.com/v1/search?" + urlencode({"name": wanted, "count": 10})) or {}).get("results") or []
    if country:
        found = [r for r in found if r.get("country_code") == country]
    elif home:
        found.sort(key=lambda r: r.get("country") != home)
    if not found:
        return None
    best = found[0]
    abroad = not country and best.get("country") not in (home, None) and int(best.get("population") or 0) < FAMOUS and not text.same_exact(best["name"], best["country"])
    return f"{name}, {best['country']}" if abroad else name, float(best["latitude"]), float(best["longitude"])


def there(name, day, home=None, today=None, fetch=fetch_json):
    """'It will be 24 degrees and dry in Crete.', or None if that can't be known. `home`: the state "city", which is meant if there is no name."""
    home, ahead = home or {}, (day - (today or date.today())).days
    if not 0 <= ahead <= FURTHEST:
        return None
    try:
        if name:
            if NO_PLACE.fullmatch(name):
                return None
            place = _find(name, home.get("country"), fetch)
        else:
            place = (home["name"], *home["at"]) if home else None
        if place is None:
            return None
        ask = {"latitude": round(place[1], 2), "longitude": round(place[2], 2), "timezone": "auto", "start_date": day.isoformat(), "end_date": day.isoformat(),
               "daily": "temperature_2m_max,precipitation_probability_max,snowfall_sum"}
        days = fetch("https://api.open-meteo.com/v1/forecast?" + urlencode(ask))["daily"]
        warm, wet, snow = round(days["temperature_2m_max"][0]), int(days["precipitation_probability_max"][0] or 0), float((days.get("snowfall_sum") or [0])[0] or 0)
    except (OSError, KeyError, TypeError, ValueError, IndexError):
        return None         # nobody asked for it, so there is nothing to say about it either
    sky = "snowy" if snow >= 1 else "rainy" if wet >= 60 else "maybe rainy" if wet >= 30 else "dry"
    return f"It will be {warm} {'degree' if abs(warm) == 1 else 'degrees'} and {sky} in {place[0]}."


def rain_soon(at, fetch=fetch_json):
    """Is it likely to rain at this place in the next two hours?"""
    try:
        ask = {"latitude": at[0], "longitude": at[1], "timezone": "auto", "forecast_hours": 3, "hourly": "precipitation_probability,precipitation"}
        hours = fetch("https://api.open-meteo.com/v1/forecast?" + urlencode(ask))["hourly"]
        return any((p or 0) >= 60 and (mm or 0) >= 0.2 for p, mm in zip(hours["precipitation_probability"], hours["precipitation"]))
    except (OSError, KeyError, TypeError, ValueError, IndexError):
        return False
