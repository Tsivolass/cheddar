"""Parcels on their way: what the Greek couriers' own tracking pages say, and a box that turns up while one is due.

The couriers publish no way in for programs, so this asks what their tracking pages ask. How those answers look was learned from two open projects
(MIT): github.com/thanasis00/greek-courier-tracker-hacs and github.com/eliac7/Greek-Parcel-CLI. When a page changes, I say that I can't read it.
"""

import html
import json
import logging
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime

from . import CheddarError, internet, text

log = logging.getLogger("cheddar")

EVERY = 2 * 3600                # seconds between looks at one parcel
AWAY = 12 * 3600                # after a courier refused me
KEEP = 7                        # days that one stays in the list once it has arrived
GIVE_UP = 45                    # days without news
MOST = 20
STAGES = ("unknown", "ordered", "moving", "close", "ready", "failed", "back", "delivered")
BOXES = re.compile(r"(?:(?:cardboard|delivery|shipping|brown|small|big|large) )?(?:box|package|parcel|carton)|padded envelope")

# What a line means, the first that fits. Written without accents.
MEANS = [(re.compile(p), stage) for p, stage in (
    (r"επιστρ|προς αποστολεα|return|ακυρω|cancel|expired", "back"),
    (r"ανεπιτυχ|αποτυχ|δεν παραδοθηκε|δεν ηταν δυνατη|αδυναμια|απουσια|απων παραληπτ|κλειστ|αρνηση|failed|not delivered|unsuccessful|ελλιπ|ανεπαρκ|λανθασμεν", "failed"),
    (r"δυνατοτητα παραλαβης|βρισκεται στο καταστημα|διαθεσιμ|(?:ready|available|awaiting) (?:for )?pick|final destination", "ready"),
    (r"παραδοθηκε|επιτυχης παραδοση|\bdelivered", "delivered"),
    (r"σε διανομ|προς παραδοση|out for delivery", "close"),
    (r"συ\.δε\.τα|αναμονη αναθεσης|δημιουργ|created|^new\b", "ordered"),
    (r"μεταφορ|διαλογ|αφιξη|αναχωρ|παραλαβη|παρεληφθη|εισαγωγη|εξαγωγη|δ/κ|καταστημα|transit|hub|picked up|depot|locker|load", "moving"))]


class Unreadable(Exception):
    """The courier didn't answer, or not in a way that I know."""

    def __init__(self, words, refused=False):
        super().__init__(words)
        self.refused = refused


def _bare(words):
    """Small letters without accents."""
    return "".join(c for c in unicodedata.normalize("NFD", str(words).lower()) if not unicodedata.combining(c)).replace("ς", "σ").strip()


def stage_of(words):
    words = re.sub(r"[-_\s]+", " ", _bare(words))
    return next((stage for pattern, stage in MEANS if pattern.search(words)), None)


def furthest(lines):
    """Where a parcel is, from what was written about it, the newest first."""
    stages = [stage_of(line) for line in lines]
    if "back" in stages:
        return "back"       # whatever comes after is the way back
    return next(filter(None, stages), "moving" if len(lines) > 1 else "ordered")


def _get(url, data=None, headers=None, fetch=None):
    site = urllib.parse.urlsplit(url).hostname
    request = urllib.request.Request(url, data, {"User-Agent": "Mozilla/5.0 (compatible; Cheddar home assistant)", "Accept-Language": "el-GR,en;q=0.8", **(headers or {})})
    try:
        with (fetch or internet.opened)(request, 25) as answer:
            return answer.read(3_000_000).decode("utf-8-sig", "replace")
    except urllib.error.HTTPError as error:
        raise Unreadable(f"{site} answered {error.code}", error.code in (403, 429, 503)) from error
    except (OSError, ValueError) as error:
        raise Unreadable(internet.why(error, site)) from error


def _json(*args, **more):
    try:
        found = json.loads(_get(*args, **more))
    except ValueError as error:
        raise Unreadable("that wasn't an answer I know") from error
    if not isinstance(found, dict):
        raise Unreadable("that wasn't an answer I know")
    return found


def _tidy(markup):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", markup)).split())


# Each gives (stage, last line, day it is expected or ""), or None if the courier doesn't know the number.


def elta(number, fetch=None):
    found = _json("https://www.elta-courier.gr/track.php", f"number={number}&s=0".encode(),
                  {"Referer": f"https://www.elta-courier.gr/search?br={number}", "Origin": "https://www.elta-courier.gr"}, fetch)
    result = found.get("result")
    mine = result.get(number) if isinstance(result, dict) else None
    if not isinstance(mine, dict) or mine.get("status") != 1 or not mine.get("result"):
        return None
    lines = [e.get("status", "") for e in mine["result"]]
    return furthest(lines), lines[0], ""


def acs(number, fetch=None):
    site = "https://www.acscourier.net"
    token = re.search(r"""publicToken["']?\s*[:=]\s*["']([^"']+)""", _get(f"{site}/el/myacs/anafores-apostolwn/anazitisi-apostolwn/", fetch=fetch), re.I)
    if not token:
        raise Unreadable("the page of ACS has changed")
    found = _json(f"https://api.acscourier.net/api/parcels/search/{number}", None, {
        "Accept": "application/json", "Origin": site, "Referer": site + "/", "X-Country": "GR", "X-Encrypted-Key": html.unescape(token[1])}, fetch)
    parcel = next(iter(found.get("items") or []), None) or {}
    steps = parcel.get("statusHistory") or []
    if not steps:
        return None
    done = sorted((s for s in steps if s.get("controlPointDate")), key=lambda s: s["controlPointDate"], reverse=True)
    lines = [(s.get("description") or s.get("controlPoint") or "").strip() for s in done]
    stage = "back" if parcel.get("isReturned") else "delivered" if parcel.get("isDelivered") else furthest(lines) if lines else "ordered"
    return stage, lines[0] if lines else "", str(parcel.get("expectedDeliveryDate") or "")[:10]


def speedex(number, fetch=None):
    page = re.sub(r"(?s)<(style|script)\b.*?</\1>", " ", _get(f"https://www.speedex.gr/speedex/NewTrackAndTrace.aspx?number={number}", fetch=fetch))
    cards = re.split(r'(?=<div[^>]*class="[^"]*timeline-card)', page)[1:]
    if not cards:
        if "alert-warning" in page:
            return None
        raise Unreadable("the page of Speedex has changed")
    steps = []
    for card in cards:
        title, day = re.search(r"(?s)<h4[^>]*>(.*?)</h4>", card), re.search(r"(\d{1,2}/\d{1,2}/\d{4})(?:\s*στις\s*(\d{1,2}:\d{2}))?", _tidy(card))
        when = datetime.strptime(f"{day[1]} {day[2] or '00:00'}", "%d/%m/%Y %H:%M") if day else datetime.min
        steps.append((when, _tidy(title[1]) if title else ""))
    lines = [words for _, words in sorted(reversed(steps), key=lambda s: s[0], reverse=True)]
    return "delivered" if re.search(r'class="[^"]*delivered-speedex', page) and furthest(lines) != "back" else furthest(lines), lines[0], ""


def boxnow(number, fetch=None):
    found = _json("https://api-production.boxnow.gr/api/v1/parcels:track", json.dumps({"parcelId": number}).encode(),
                  {"Content-Type": "application/json", "Accept": "application/json", "Origin": "https://boxnow.gr", "Referer": "https://boxnow.gr/"}, fetch)
    parcel = next(iter(found.get("data") or []), None)
    if not parcel:
        return None
    state = parcel.get("state") or next((e.get("type", "") for e in sorted(parcel.get("events") or [], key=lambda e: e.get("createTime", ""), reverse=True)), "")
    return stage_of(state) or "moving", state.replace("-", " "), str(parcel.get("etaDate") or "")[:10]


def geniki(number, fetch=None):
    found = _json("https://taxydromiki.com/external_scripts/track-site.php", json.dumps({"lang": "el", "voucherNo": number}).encode(),
                  {"Content-Type": "application/x-www-form-urlencoded", "Origin": "https://taxydromiki.com", "Referer": f"https://taxydromiki.com/track/{number}/"}, fetch)
    steps = (((found.get(number) or {}).get("TrackAndTraceResult") or {}).get("Checkpoints") or {}).get("Checkpoint") or []
    steps = [steps] if isinstance(steps, dict) else steps
    if not steps:
        return None
    last, lines = steps[-1], [s.get("Status") or "" for s in reversed(steps)]
    code = last.get("StatusCode") or ""
    return "delivered" if code in ("C_W2", "C_P1", "C_S2") else "failed" if code.startswith("C_EA_") else furthest(lines), lines[0], ""


def skroutz(number, fetch=None):
    try:
        found = _json(f"https://api.sendx.gr/user/hp/{number}?skroutztracking=1", None,
                      {"Accept": "application/json", "Origin": "https://www.skroutz.gr", "Referer": "https://www.skroutz.gr/"}, fetch)
    except Unreadable as error:
        if re.search(r"answered 40[04]", str(error)):
            return None
        raise
    if "status" not in found:
        return None
    steps = sorted(found.get("trackingDetails") or [], key=lambda s: s.get("createdAt") or "", reverse=True)
    lines = [found.get("statusTextEn") or found.get("status") or "", *(s.get("description_en") or s.get("description_gr") or "" for s in steps)]
    stage = "delivered" if found.get("deliveredAt") or found["status"] == "delivered" else "back" if found.get("isCompleteCancelled") else furthest(lines)
    return stage, lines[0], str((found.get("eta") or {}).get("startTime") or found.get("expectedDayOfDelivery") or "")[:10]


def courier_center(number, fetch=None):
    page = _get(f"https://www.courier.gr/track/result?tracknr={number}", fetch=fetch)
    state = re.search(r'(?s)<div[^>]*class="status"[^>]*>.*?<span[^>]*>(.*?)</span>', page)
    if not state:
        return None
    code = re.sub(r"^\(\d+\)\s*", "", _tidy(state[1]))
    return {"DeliveryCompleted": "delivered", "OutForDelivery": "close", "ReturnBackToShipper": "back", "NewShipment": "ordered", "None": "ordered"}.get(code, "moving"), code, ""


# key: (name, what its numbers look like, how to ask, the page for people)
COURIERS = {
    "elta": ("ELTA Courier", r"[A-Z]{2}\d{9}GR|GR\d{9}[A-Z]{2}", elta, "https://www.elta-courier.gr/search?br={}"),
    "acs": ("ACS", r"\d{10}", acs, "https://www.acscourier.net/el/myacs/anafores-apostolwn/anazitisi-apostolwn/?trackingNumber={}"),
    "speedex": ("Speedex", r"\d{12}|\d{9}[A-Z]{2}", speedex, "https://www.speedex.gr/isapohi.asp?voucher_code={}"),
    "geniki": ("Geniki Taxydromiki", r"\d{10,12}", geniki, "https://taxydromiki.com/track/{}/"),
    "boxnow": ("Box Now", r"\d{10}", boxnow, "https://boxnow.gr/?track={}"),
    "center": ("Courier Center", r"\d{10,12}", courier_center, "https://www.courier.gr/track/result?tracknr={}"),
    "skroutz": ("Skroutz Last Mile", r"[A-Z0-9]{13}", skroutz, "https://www.skroutz.gr/track/{}"),
}
CALLED = {"elta": r"elta|ελτα", "acs": r"acs|a c s", "speedex": r"speed ?ex", "geniki": r"(?:geniki|general)(?: taxydromiki| post\w*)?|γενικη.*", "boxnow": r"box ?now",
          "center": r"courier center", "skroutz": r"skroutz(?: last mile)?"}
_DIGITS = {w: str(n) for n, w in enumerate("zero one two three four five six seven eight nine".split())} | {"oh": "0"}


def number_in(words):
    """"one two 3 4 56 78 90" is 1234567890."""
    return re.sub(r"[^A-Z0-9]", "", "".join(_DIGITS.get(w, w) for w in words.lower().split()).upper())


def courier_in(words):
    """The key of the courier with this name, or ""."""
    return next((k for k, p in CALLED.items() if re.fullmatch(p, _bare(words))), "")


def could_be(number):
    return [k for k, c in COURIERS.items() if re.fullmatch(c[1], number)]


class Parcels:
    def __init__(self, shelf, tell, note=lambda line: None, seen=lambda: [], fetch=None, clock=time.time):
        """`tell(words)`: say it, and send it to the phone. `seen()`: the things that the cameras know."""
        self.shelf, self.tell, self.note, self.seen, self.fetch, self.clock = shelf, tell, note, seen, fetch, clock
        self.away = {}          # courier: until when I leave it alone
        self.lock = threading.Lock()

    # -- the list ------------------------------------------------------------------------------------------------------------

    def add(self, number, name="", courier=""):
        number = number_in(number)
        if not 8 <= len(number) <= 30 or not re.search(r"\d{4}", number):
            raise CheddarError("That doesn't look like a tracking number.")
        if any(r["number"] == number for r in self.shelf.rows()):
            raise CheddarError("I'm already following that one.")
        if len(self.shelf.rows()) >= MOST:
            raise CheddarError(f"I follow {MOST} parcels at most. Delete one first.")
        return self.shelf.add({"number": number, "name": text.strip_article(name.strip()), "courier": courier, "stage": "unknown", "line": "", "due": "", "looked": 0, "since": self.clock(), "trouble": ""})

    def coming(self):
        return [r for r in self.shelf.rows() if r["stage"] not in ("delivered", "back")]

    def called(self, name):
        """The parcels that are meant: all that are coming without a name."""
        rows = self.coming()
        return [r for r in rows if r["name"] and text.match_strength(name, r["name"])] if name else rows

    def arrived(self, name=""):
        rows = self.called(name)
        for r in rows if name or len(rows) == 1 else []:
            self.shelf.change(r["id"], stage="delivered", since=self.clock())
        return rows

    # -- looking -------------------------------------------------------------------------------------------------------------

    def look(self, row):
        """Ask the courier about one. Says so when there is something worth knowing."""
        now, trouble, found, courier = self.clock(), "", None, row["courier"]
        for key in [courier] if courier else could_be(row["number"]):
            if self.away.get(key, 0) > now:
                trouble = trouble or f"{COURIERS[key][0]} doesn't let me look just now."
                continue
            try:
                found = COURIERS[key][2](row["number"], self.fetch)
            except Unreadable as error:
                log.info("couldn't follow a parcel with %s: %s", key, error)
                if error.refused:
                    self.away[key] = now + AWAY
                trouble = trouble or f"I can't read the page of {COURIERS[key][0]} just now."
            except (AttributeError, KeyError, TypeError, ValueError, IndexError) as error:     # an answer that looks different from what I know
                log.info("the answer of %s has changed: %r", key, error)
                trouble = trouble or f"{COURIERS[key][0]} changed its page, so I can't read it."
            if found:
                courier, trouble = key, ""
                break
        if not found:
            self.shelf.change(row["id"], looked=now, trouble=trouble)
            return
        stage, line, due = found
        moved = stage != row["stage"]
        if not self.shelf.change(row["id"], looked=now, trouble="", courier=courier, stage=stage, line=line[:200], due=due if re.fullmatch(r"\d{4}-\d\d-\d\d", due) else "",
                                 since=now if moved else row["since"]):
            return          # deleted while I looked
        if moved and row["stage"] != "delivered":
            words = self._news(row["name"], stage)
            if words:
                self.tell(words)
            elif stage == "moving":
                self.note(f"{_your(row['name'])} {text.be(row['name'])} on the way.")

    def _news(self, name, stage):
        return {"close": f"{_your(name)} {text.be(name)} out for delivery.", "ready": f"{_your(name)} {text.be(name)} ready to pick up.", "delivered": f"{_your(name)} {_was(name)} delivered.",
                "failed": f"The courier couldn't deliver {_your(name).lower()}.", "back": f"{_your(name)} {text.be(name)} going back to the sender."}.get(stage)

    def step(self):
        """Whatever is due. Called every minute or so."""
        now, hour = self.clock(), datetime.fromtimestamp(self.clock()).hour
        for r in self.shelf.rows():
            days = (now - r["since"]) / 86400
            if days > (KEEP if r["stage"] in ("delivered", "back") else GIVE_UP):
                self.shelf.remove(r["id"])
            elif r["stage"] not in ("delivered", "back") and now - r["looked"] >= EVERY and (7 <= hour < 23 or not r["looked"]) and (r["courier"] or could_be(r["number"])):
                self.look(r)
        self._box()

    def _box(self):
        """Did a box turn up while one was out for delivery?"""
        due = [r for r in self.coming() if r["stage"] == "close"]
        if not due:
            return
        start = min(r["since"] for r in due)
        box = next((o for o in self.seen() if o["visible"] and o["first_seen"] > start and BOXES.fullmatch((o["name"] or "").lower())), None)
        if box is None:
            return
        told = self.shelf.store.get_state("boxes told", [])
        if box["id"] in told:
            return
        self.shelf.store.set_state("boxes told", [*told, box["id"]][-20:])
        what = _your(due[0]["name"]) if len(due) == 1 else "One of your parcels"
        self.tell(f"I think {what[0].lower()}{what[1:]} arrived. There's a {box['name']} in the {box['room']}." if box["room"] else f"I think {what[0].lower()}{what[1:]} arrived. I see a {box['name']}.")

    # -- in words -------------------------------------------------------------------------------------------------------------

    def where(self, name=""):
        rows = self.called(name)
        if not rows:
            return "I'm not following a parcel." if not name else f"I'm not following a parcel with {text.strip_article(name)}."
        return " ".join(self.where_is(r) for r in rows[:4])

    def where_is(self, r):
        name, by = r["name"], f" with {COURIERS[r['courier']][0]}" if r["courier"] else ""
        when = ""
        if r["due"] and r["stage"] in ("ordered", "moving"):
            days = (date.fromisoformat(r["due"]) - datetime.fromtimestamp(self.clock()).date()).days
            when = "" if days < 0 else f", expected {'today' if not days else 'tomorrow' if days == 1 else date.fromisoformat(r['due']).strftime('on %A' if days < 7 else 'on %d %B').replace(' 0', ' ')}"
        if r["trouble"]:
            return r["trouble"]
        return {"unknown": f"No courier knows {_your(name).lower()} yet.", "ordered": f"{_your(name)} {_has(name)}n't been handed over yet{when}.", "moving": f"{_your(name)} {text.be(name)} on the way{by}{when}.",
                "failed": f"The courier couldn't deliver {_your(name).lower()}."}.get(r["stage"]) or self._news(name, r["stage"])


def _your(name):
    return f"Your {name}" if name else "Your parcel"


def _was(name):
    return "were" if text.is_plural(name) else "was"


def _has(name):
    return "have" if text.is_plural(name) else "has"
