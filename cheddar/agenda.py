"""Appointments: the ones in somebody's online calendar, read through its secret address, and the ones they tell Cheddar.

The address is the kind that Google, Apple and Outlook give for "subscribing" to a calendar. Whoever has it can read the calendar,
so it has a file of its own that backups leave out, and it is never shown again. Cheddar only reads; it can't change the calendar.
"""

import logging
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from . import CheddarError, internet, text, when

log = logging.getLogger("cheddar")

LINK_FILE = "calendar-link"
EVERY = 900
BIGGEST = 8 << 20
AHEAD = 400             # days that recurring appointments are worked out for
TRAVEL = 30             # minutes on the way, unless somebody chose something else
SOON = 10               # minutes before one without a place
NOTICE = 20             # minutes before having to leave
DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
VIDEO = re.compile(r"zoom\.us/|teams\.(?:microsoft|live)\.com/|meet\.google\.com/|webex\.com/", re.I)
# Outlook has its own names for time zones.
WINDOWS_ZONES = {"gtb standard time": "Europe/Athens", "e. europe standard time": "Europe/Chisinau", "fle standard time": "Europe/Kiev", "gmt standard time": "Europe/London",
                 "w. europe standard time": "Europe/Berlin", "romance standard time": "Europe/Paris", "central europe standard time": "Europe/Budapest",
                 "central european standard time": "Europe/Warsaw", "turkey standard time": "Europe/Istanbul", "utc": "UTC", "greenwich standard time": "UTC",
                 "eastern standard time": "America/New_York", "central standard time": "America/Chicago", "pacific standard time": "America/Los_Angeles"}


# -- reading a calendar file -------------------------------------------------------------------------------------------

def _lines(words):
    return re.sub(r"\r?\n[ \t]", "", words).splitlines()


def _plain(value):
    return re.sub(r"\s+", " ", re.sub(r"\\(.)", lambda m: " " if m[1] in "nN" else m[1], value)).strip()


def _here(then):
    """The same moment on the clocks here. Windows can't do that before 1970, where many birthdays begin, so those borrow a later year
    with the same days of the week."""
    later = 28 * max(0, -((then.year - 1971) // 28))
    here = then.replace(year=then.year + later).astimezone().replace(tzinfo=None)
    return here.replace(year=here.year - later)


def _moment(value, zone):
    """A date, or a datetime in this computer's time zone (without saying so)."""
    value = value.strip()
    if re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value, "%Y%m%d").date()
    then = datetime.strptime(value[:15], "%Y%m%dT%H%M%S")
    if value.endswith("Z"):
        return _here(then.replace(tzinfo=timezone.utc))
    if zone:
        name = zone.strip('"')
        try:
            return _here(then.replace(tzinfo=ZoneInfo(WINDOWS_ZONES.get(name.lower(), name))))
        except (KeyError, ValueError, OSError):
            pass            # a name nobody knows: most likely it's where the user lives
    return then


def _nth(year, month, day, n):
    """The n-th Tuesday of a month, or the last one for -1. None if there isn't one."""
    first = date(year, month, 1)
    if n > 0:
        found = first + timedelta(days=(day - first.weekday()) % 7 + 7 * (n - 1))
    else:
        last = (date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1))
        found = last - timedelta(days=(last.weekday() - day) % 7 + 7 * (-n - 1))
    return found if found.month == month and found.year == year else None


def _repeats(start, rule, until_day):
    """The days on which it comes back, from the first one on, for the rules that people really use."""
    parts = dict(p.split("=", 1) for p in rule.upper().split(";") if "=" in p)
    every, count = max(1, int(parts.get("INTERVAL", 1))), int(parts.get("COUNT", 0))
    first = start.date() if isinstance(start, datetime) else start
    until = parts.get("UNTIL")
    if until:
        end = _moment(until if isinstance(start, datetime) else until[:8], None)
        if isinstance(end, datetime):       # the last one may begin at this moment, not just on this day
            end = end.date() - timedelta(days=start.time() > end.time())
        until_day = min(until_day, end)
    by_day = [(int(m[1] or 0), DAYS.index(m[2])) for m in re.finditer(r"([+-]?\d+)?(MO|TU|WE|TH|FR|SA|SU)", parts.get("BYDAY", ""))]
    by_date = [int(d) for d in parts.get("BYMONTHDAY", "").split(",") if d]
    months = [int(m) for m in parts.get("BYMONTH", "").split(",") if m]
    how, out, step = parts.get("FREQ"), [], 0
    while len(out) < 4000 and step < 4000:
        if how == "DAILY":
            days = [first + timedelta(days=every * step)]
            days = [d for d in days if not by_day or d.weekday() in [w for _, w in by_day]]
            period = first + timedelta(days=every * step)
        elif how == "WEEKLY":
            period = first - timedelta(days=first.weekday()) + timedelta(weeks=every * step)
            days = [period + timedelta(days=w) for w in sorted({w for _, w in by_day} or {first.weekday()})]
        elif how in ("MONTHLY", "YEARLY"):
            index = first.year * 12 + first.month - 1 + every * step * (12 if how == "YEARLY" else 1)
            days = []
            for month in months if how == "YEARLY" and months else [index % 12 + 1]:
                year = index // 12
                if by_day:
                    chosen = [d for n, w in by_day for d in ([_nth(year, month, w, n)] if n else [_nth(year, month, w, k) for k in range(1, 6)]) if d]
                    at = [int(p) for p in parts.get("BYSETPOS", "").split(",") if p]
                    chosen.sort()
                    days += [chosen[p - 1 if p > 0 else p] for p in at if abs(p) <= len(chosen)] if at else chosen
                else:
                    for d in by_date or [first.day]:
                        try:
                            days.append(date(year, month, d) if d > 0 else _nth(year, month, 0, 1) and (date(year + month // 12, month % 12 + 1, 1) + timedelta(days=d)))
                        except ValueError:      # the 31st of a month that has none
                            continue
            period = date(index // 12, index % 12 + 1, 1)
        else:
            return [first]
        if months and how != "YEARLY":
            days = [d for d in days if d.month in months]
        if period > until_day:
            break
        for d in sorted(days):
            if d < first or d > until_day:
                continue
            out.append(d)
            if count and len(out) >= count:
                return out
        step += 1
    return out


def read(words, now):
    """[{"title", "place", "start", "end", "all_day"}] from a month ago until a year from now, soonest first."""
    events, current, depth = [], None, 0
    for line in _lines(words):
        name, _, value = line.partition(":")
        key, *options = name.split(";")
        key = key.upper()
        if key == "BEGIN":
            if value.upper() == "VEVENT":
                current, depth = {"EXDATE": []}, 0
            elif current is not None:
                depth += 1      # an alarm inside it
        elif key == "END":
            if value.upper() == "VEVENT" and current is not None:
                events.append(current)
                current = None
            elif depth:
                depth -= 1
        elif current is not None and not depth:
            zone = next((o[5:] for o in options if o.upper().startswith("TZID=")), None)
            if key == "EXDATE":
                current[key] += [(v, zone) for v in value.split(",")]
            else:
                current[key] = (value, zone)
    changed, out, horizon = set(), [], (now + timedelta(days=AHEAD)).date()
    for e in events:
        if "RECURRENCE-ID" in e:
            try:
                changed.add((e.get("UID", ("",))[0], _moment(*e["RECURRENCE-ID"])))
            except (ValueError, OSError, OverflowError):
                continue
    for e in events:
        try:
            out += _occurrences(e, changed, horizon, now)
        except (ValueError, KeyError, IndexError, OverflowError, OSError):
            continue            # one that nobody can read must not hide the others
    return sorted(out, key=lambda e: e["start"])


def _occurrences(e, changed, horizon, now):
    if e.get("STATUS", ("",))[0].upper() == "CANCELLED":
        return []
    start = _moment(*e["DTSTART"])
    all_day = not isinstance(start, datetime)
    end = _moment(*e["DTEND"]) if "DTEND" in e else start + (timedelta(days=1) if all_day else timedelta(0))
    days = _repeats(start, e["RRULE"][0], horizon) if "RRULE" in e else [start.date() if not all_day else start]
    skip = {_moment(*x) for x in e["EXDATE"]}
    out = []
    for day in days:
        then = day if all_day else datetime.combine(day, start.time())
        if "RRULE" in e and (then in skip or (e.get("UID", ("",))[0], then) in changed):
            continue
        begins = datetime.combine(then, datetime.min.time()) if all_day else then
        ends = begins + (end - start)
        if ends < now - timedelta(days=31):
            continue
        out.append({"title": _plain(e.get("SUMMARY", ("something",))[0])[:120] or "something", "place": _plain(e.get("LOCATION", ("",))[0])[:120],
                    "start": begins.timestamp(), "end": ends.timestamp(), "all_day": all_day,
                    "video": any(VIDEO.search(e.get(k, ("",))[0]) for k in ("LOCATION", "DESCRIPTION", "URL", "X-GOOGLE-CONFERENCE"))})
    return out


class _Secure(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, address):
        if not address.startswith("https://"):
            raise urllib.error.URLError("it isn't a safe address")
        return super().redirect_request(request, response, code, message, headers, address)


def _fetch(address):
    with internet.opened(urllib.request.Request(address, headers={"User-Agent": "Cheddar"}), 20, _Secure) as answer:
        raw = answer.read(BIGGEST + 1)
    if len(raw) > BIGGEST:
        raise ValueError("too big")
    return raw.decode("utf-8", "replace")


# -- the calendar --------------------------------------------------------------------------------------------------------------

class Agenda:
    def __init__(self, store, tell=lambda words, quiet=False: None, alert=lambda words: None, quiet=lambda: False, clock=time.time, fetch=_fetch):
        self.store, self.tell, self.alert, self.quiet, self.clock, self.fetch = store, tell, alert, quiet, clock, fetch
        self.online, self.problem, self.checked = [], "", 0.0
        self.told = set()
        self.stopping, self.wake, self.thread = threading.Event(), threading.Event(), None

    # -- where it comes from

    @property
    def _file(self):
        return self.store.folder / LINK_FILE

    @property
    def link(self):
        try:
            return self._file.read_text("utf-8").strip()
        except (OSError, ValueError):
            return ""

    def connect(self, address):
        """Use this calendar from now on, after reading it once. "" disconnects it."""
        address = re.sub(r"^webcal://", "https://", address.strip())
        if not address:
            self._file.unlink(missing_ok=True)
            self.online, self.problem = [], ""
            return
        parts = urlsplit(address)
        if parts.scheme != "https" or not parts.hostname:
            raise CheddarError("That isn't a calendar address. It starts with https and usually ends in .ics.")
        self.online = self._read(address)
        self.checked, self.problem = self.clock(), ""
        part = self._file.with_name(LINK_FILE + ".part")
        part.unlink(missing_ok=True)
        part.touch(mode=0o600)
        part.write_text(address, "utf-8")
        part.replace(self._file)

    def _read(self, address):
        try:
            words = self.fetch(address)
        except urllib.error.HTTPError as error:
            raise CheddarError(f"The calendar's address says no (error {error.code}). Copy it again: it has to be the secret one.") from None
        except (OSError, ValueError):
            raise CheddarError("I couldn't reach that calendar.") from None
        if "BEGIN:VCALENDAR" not in words[:2000].upper():
            raise CheddarError("There is no calendar at that address. You need the one in iCal format, and not the address of the page.")
        return read(words, datetime.fromtimestamp(self.clock()))

    def refresh(self):
        address = self.link
        if not address:
            return
        self.checked = self.clock()
        try:
            self.online, self.problem = self._read(address), ""
        except CheddarError as error:
            self.problem = str(error)

    # -- your own entries

    def add(self, title, at, place="", all_day=False):
        row = {"id": secrets.token_hex(4), "title": title, "at": at, "place": place, "all_day": all_day}
        old = self.clock() - 370 * 86400        # so that "when did I last see the dentist" has an answer
        self.store.set_state("entries", [*(r for r in self.store.get_state("entries", []) if r["at"] > old), row][-1000:])
        return row

    def remove(self, number):
        rows = self.store.get_state("entries", [])
        self.store.set_state("entries", [r for r in rows if r["id"] != number])

    # -- asking

    def between(self, start, end):
        """Everything that is on between two moments, soonest first."""
        own = [{"title": r["title"], "place": r["place"], "start": r["at"], "end": r["at"] + (86400 if r["all_day"] else 3600), "all_day": r["all_day"], "id": r["id"], "video": bool(VIDEO.search(r["place"]))}
               for r in self.store.get_state("entries", [])]
        return sorted((e for e in [*self.online, *own] if e["start"] < end and (e["start"] >= start or e["end"] > start)), key=lambda e: (e["start"], not e["all_day"]))

    def day(self, moment):
        begin = moment.replace(hour=0, minute=0, second=0, microsecond=0)
        return self.between(begin.timestamp(), (begin + timedelta(days=1)).timestamp())

    def find(self, words):
        """The next one called that, or None."""
        now = self.clock()
        asked = set(text.tokens(words))
        return next((e for e in self.between(now, now + AHEAD * 86400) if asked and asked <= set(text.tokens(e["title"]))), None)

    @staticmethod
    def words(event):
        """'dentist at 5:00 PM', 'Maria's birthday, all day'."""
        return event["title"] if event["all_day"] else f"{event['title']} at {text.clock(datetime.fromtimestamp(event['start']))}"

    way = staticmethod(lambda event: None)      # set by the program: minutes to a place that it knows
    extra = staticmethod(lambda event: "")      # set by the program: what to take along, for example

    # -- speaking up in time

    @property
    def travel(self):
        return self.store.get_state("travel", TRAVEL)

    def tick(self):
        now = self.clock()
        for e in self.between(now, now + 86400):
            if e["all_day"] or e["start"] < now:
                continue
            away = e["place"] and not re.search(r"https?:|zoom|teams|meet\b|online|skype", e["place"], re.I)
            known = self.way(e)
            away, travel = away if known is None else known > 0, known or self.travel
            moment = e["start"] - (travel + NOTICE if away else SOON) * 60
            key = (e["title"], e["start"])
            if now < moment or key in self.told:
                continue
            self.told.add(key)
            left = round((e["start"] - now) / 60)
            if away and left > travel:
                said = f"You have to leave in {text.pluralize(left - travel, 'minute')}: {self.words(e)}."
            elif away and left > 5 and left >= travel - 10:
                said = f"Time to leave: {self.words(e)}."
            elif left < 1:
                continue
            else:
                said = f"{text.capitalize(e['title'])} in {text.pluralize(left, 'minute')}."
            said = f"{said} {self.extra(e)}".strip()
            self.tell(said, quiet=self.quiet())
            self.alert(said)

    def start(self):
        self.thread = threading.Thread(target=self._run, name="agenda", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        self.refresh()
        while not self.stopping.wait(20):
            try:
                if self.clock() - self.checked > EVERY:
                    self.refresh()
                self.tick()
            except Exception:
                log.exception("the calendar had a problem")


def span(words, now):
    """(start, end, how to say it) for 'tomorrow', 'on friday', 'this week'. None if it isn't a day."""
    begin = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if words in ("today", "tonight", ""):
        return now if words != "tonight" else begin.replace(hour=17), begin + timedelta(days=1), words or "today"
    if words == "tomorrow":
        return begin + timedelta(days=1), begin + timedelta(days=2), "tomorrow"
    if words in ("this week", "the rest of the week"):
        return now, begin + timedelta(days=7 - now.weekday()), "this week"
    if words == "next week":
        monday = begin + timedelta(days=7 - now.weekday())
        return monday, monday + timedelta(days=7), "next week"
    if words in ("this weekend", "the weekend", "at the weekend", "on the weekend"):
        saturday = begin + timedelta(days=(5 - now.weekday()) % 7 if now.weekday() < 5 else 0)
        return saturday, begin + timedelta(days=7 - now.weekday()), "this weekend"
    day = re.fullmatch(r"(?:on |this |next )?(" + "|".join(when.DAYS) + ")", words)
    if day:
        then = begin + timedelta(days=(when.DAYS.index(day[1]) - now.weekday()) % 7 or 7)
        return then, then + timedelta(days=1), f"on {text.capitalize(day[1])}"
    return None
