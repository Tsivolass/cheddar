"""Where a link to a map points to: Google Maps, Apple Maps, or just "37.97153, 23.72575". A short link has to be asked where it leads,
which is the only thing that goes out for it, and only to Google or Apple. A position that isn't certain isn't used."""

import html
import logging
import re
import urllib.error
import urllib.request
from urllib.parse import parse_qs, unquote_plus, urljoin, urlsplit

from . import CheddarError, internet

log = logging.getLogger("cheddar")

HOPS = 6                # how often a link may send me on
CLOSE = 17              # from this zoom on, the middle of the map is as good as a place
_HOSTS = re.compile(r"(?:(?:[\w-]+\.)*google\.(?:com(?:\.[a-z]{2})?|co\.[a-z]{2}|[a-z]{2})|(?:maps\.app\.)?goo\.gl|g\.co|maps\.apple\.com|maps\.apple)")
_N = r"-?\d{1,3}\.\d{3,}"
PAIR = rf"{_N}°?\s*[ns]?\s*[,;\s]\s*{_N}°?\s*[ew]?"
_PAIR = re.compile(rf"({_N})°?\s*([NS])?\s*[,;\s]\s*({_N})°?\s*([EW])?(?![\d.])", re.I)
_DEGREES = re.compile(r"(\d{1,2})°\s*(\d{1,2})['′’]\s*([\d.]+)[\"″”]\s*([NS])[,\s]*(\d{1,3})°\s*(\d{1,2})['′’]\s*([\d.]+)[\"″”]\s*([EW])", re.I)
_PIN = re.compile(rf"!3d({_N})!4d({_N})")
_WAY = re.compile(rf"!1d({_N})!2d({_N})")
_VIEW = re.compile(rf"/@({_N}),({_N}),([\d.]+)z")

NOT_A_MAP = "That's no link to a map. In Google Maps, open the place, press Share and copy the link."
NO_SPOT = "That link doesn't say exactly where it is. In Google Maps, hold your finger on the spot until a pin appears, and give me the two numbers it shows, like 37.97153, 23.72575."


def link_in(words):
    """The link in what was pasted: phones put the name in front of it."""
    found = re.search(r"https?://[^\s<>\"]+|(?<![\w.@/])(?:maps\.app\.goo\.gl|goo\.gl/maps|maps\.apple(?:\.com)?|(?:www\.|maps\.)?google\.[a-z.]{2,6}/maps)/?[^\s<>\"]*", words, re.I)
    link = found[0].rstrip(".,!)") if found else ""
    return link if not link or "://" in link else "https://" + link


def is_map(link):
    try:
        parts = urlsplit(link)
        host = (parts.hostname or "").lower()
        return parts.scheme in ("http", "https") and parts.port in (None, 80, 443) and not parts.username and bool(_HOSTS.fullmatch(host))
    except ValueError:
        return False


def _good(lat, lon):
    lat, lon = float(lat), float(lon)
    return (lat, lon) if abs(lat) <= 90 and abs(lon) <= 180 and (lat, lon) != (0, 0) else None


def pair(words):
    """(latitude, longitude) if that is all there is in these words, except for a label behind it."""
    words = re.sub(r"^\s*(?:loc|geo):", "", words, flags=re.I).strip()
    m = _DEGREES.match(words)
    if m:
        lat, lon = (int(m[i]) + int(m[i + 1]) / 60 + float(m[i + 2]) / 3600 for i in (1, 5))
        return _good(-lat if m[4].upper() == "S" else lat, -lon if m[8].upper() == "W" else lon)
    m = _PAIR.match(words)
    if not m:
        return None
    lat, lon = float(m[1]), float(m[3])
    return _good(-lat if (m[2] or "").upper() == "S" else lat, -lon if (m[4] or "").upper() == "W" else lon)


def in_link(link):
    """(latitude, longitude) that a link says itself, or None."""
    parts = urlsplit(link)
    path, asked = unquote_plus(parts.path), parse_qs(parts.query)
    whole = path + "?" + unquote_plus(parts.query)
    way = "/dir/" in path
    if way:         # the last one is where it goes to
        found = _WAY.findall(whole)
        if found:
            return _good(found[-1][1], found[-1][0])
        stops = [p for p in path.split("/dir/", 1)[1].split("/") if p and not p.startswith(("@", "data="))]
        there = pair(stops[-1]) if len(stops) > 1 else None
        if there:
            return there
    else:
        found = set(_PIN.findall(whole))
        if len(found) == 1:
            return _good(*found.pop())
    for key in ("destination", "daddr") if way else ("query", "q", "coordinate", "ll", "destination", "daddr"):
        there = pair(asked[key][0]) if key in asked else None
        if there:
            return there
    if way:
        return None
    for piece in path.split("/"):
        there = None if piece.startswith("@") else pair(piece)
        if there:
            return there
    for sent in asked.get("continue", []):      # Google first asks about cookies
        if is_map(sent) and "continue=" not in sent:
            return in_link(sent)
    view = _VIEW.search(path)
    return _good(view[1], view[2]) if view and float(view[3]) >= CLOSE else None


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def _ask(link):
    """(where it sends me, the page), one of which is empty."""
    request = urllib.request.Request(link, headers={"User-Agent": "Mozilla/5.0 (compatible; Cheddar home assistant)", "Accept": "text/html"})
    try:
        with internet.opened(request, 12, _Stay()) as answer:
            return "", answer.read(3_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        with error:
            if error.code in (301, 302, 303, 307, 308) and error.headers.get("Location"):
                return urljoin(link, error.headers["Location"]), ""
        raise


def where(words, ask=None):
    """(latitude, longitude) of a pasted link or of coordinates. A CheddarError says what to paste instead."""
    link = link_in(words)
    if not link:
        there = pair(words)
        if there:
            return there
        raise CheddarError(NOT_A_MAP)
    for _ in range(HOPS):
        if not is_map(link):
            raise CheddarError(NOT_A_MAP)
        there = in_link(link)
        if there:
            return there
        try:
            onward, page = (ask or _ask)("https://" + link.split("://", 1)[1])
        except urllib.error.HTTPError as error:
            log.info("a map link answered with %s", error.code)
            raise CheddarError("That link doesn't work any more. Copy it again." if error.code in (404, 410) else NO_SPOT) from None
        except (OSError, ValueError) as error:
            raise CheddarError(internet.why(error, urlsplit(link).hostname)) from None
        if not onward:
            found = set(_PIN.findall(unquote_plus(html.unescape(page))))
            there = _good(*found.pop()) if len(found) == 1 else None
            if there:
                return there
            break
        link = onward
    raise CheddarError(NO_SPOT)
