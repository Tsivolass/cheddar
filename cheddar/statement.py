"""Reads the file with payments that a bank lets you save, and finds what comes back in it. Every bank writes it differently, so the columns
are told by their names, or by what is in them. All of it happens on this computer, and only what comes back is kept."""

import csv
import io
import re
import statistics
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from xml.etree import ElementTree

from . import CheddarError
from .prices import amount
from .reading import plain

MOST = 12 << 20             # bytes, also of what is inside an Excel file
MOST_ROWS = 60_000
WRONG = "I can't find payments in that file. At your bank, save them as CSV or Excel."


@dataclass(frozen=True)
class Payment:
    day: date
    price: float            # what left the account
    to: str


# -- the cells of a file -----------------------------------------------------------------------------------------------------


class _Table(HTMLParser):
    """What many banks call an Excel file is a web page."""

    def __init__(self):
        super().__init__()
        self.rows, self.inside = [], False

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th") and self.rows:
            self.rows[-1].append("")
        self.inside = tag in ("td", "th") or self.inside and tag != "tr"

    def handle_endtag(self, tag):
        if tag in ("td", "th", "tr"):
            self.inside = False

    def handle_data(self, data):
        if self.inside and self.rows and self.rows[-1]:
            self.rows[-1][-1] += data


def _excel(data):
    space = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

    def part(name):
        info = book.getinfo(name)
        if info.file_size > MOST:
            raise CheddarError("That file is too large.")
        content = book.read(info)
        if b"<!DOCTYPE" in content[:2000]:
            raise CheddarError(WRONG)
        return ElementTree.fromstring(content)
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as book:
            names = book.namelist()
            shared = ["".join(t.text or "" for t in item.iter(space + "t")) for item in part("xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in names else []
            rows = []
            for name in sorted(n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))[:5]:
                for row in part(name).iter(space + "row"):
                    cells = {}
                    for i, c in enumerate(row.iter(space + "c")):
                        letters = re.match(r"[A-Z]+", c.get("r") or "")
                        column = i
                        if letters:
                            column = 0
                            for letter in letters[0]:
                                column = column * 26 + ord(letter) - 64
                            column -= 1
                        kind, value = c.get("t"), c.findtext(space + "v") or ""
                        if kind == "s":
                            value = shared[int(value)]
                        elif kind == "inlineStr":
                            value = "".join(t.text or "" for t in c.iter(space + "t"))
                        elif re.fullmatch(r"-?[\d.]+(?:E[+-]?\d+)?", value) and kind != "str":
                            value = f"{float(value):.2f}"
                        if column < 100:
                            cells[column] = value
                    rows.append([cells.get(i, "") for i in range(max(cells, default=-1) + 1)])
            return rows
    except (zipfile.BadZipFile, KeyError, IndexError, ValueError, ElementTree.ParseError, NotImplementedError, RuntimeError):
        raise CheddarError(WRONG) from None


def cells(data):
    """The rows of a file, each a list of words."""
    if len(data) > MOST:
        raise CheddarError("That file is too large.")
    if data[:2] == b"PK":
        return _excel(data)
    if data[:4] == b"\xd0\xcf\x11\xe0":
        raise CheddarError("That's an old kind of Excel file. Open it, save it as CSV or xlsx, and try again.")
    if data[:4] == b"%PDF":
        raise CheddarError("I can't read payments from a PDF. At your bank, save them as CSV or Excel.")
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        words = data.decode("utf-16", "replace")
    else:
        try:
            words = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            words = data.decode("cp1253", "replace")
    if re.search(r"(?i)<t(?:able|r)\b", words[:200_000]):
        table = _Table()
        table.feed(words)
        return table.rows
    words = words.replace("\0", "")
    best = []
    for separator in ";,\t|":
        try:
            rows = list(csv.reader(io.StringIO(words, newline=""), delimiter=separator))[:MOST_ROWS]
        except csv.Error:
            continue
        wide = Counter(len(r) for r in rows if len(r) > 1).most_common(1)
        if wide and (not best or wide[0][1] * min(wide[0][0], 4) > best[0]):
            best = [wide[0][1] * min(wide[0][0], 4), rows]
    return best[1] if best else []


# -- which column is what ----------------------------------------------------------------------------------------------------


def _names(*words):
    return re.compile("|".join(re.sub(r"[\u0370-\u03ff]+", lambda m: plain(m[0]), w) for w in words))


_DATE = _names(r"\bdate", "ημερομηνια", "ημ/νια", r"\bημ\b")
_OUT = _names("debit", "money out", "paid out", "withdrawal", "χρεωση", "αναληψ")
_IN = _names("credit(?! card)", "money in", "paid in", "deposit", "πιστωση", "καταθεσ")
_MONEY = _names("amount", "ποσο", r"\bαξια\b", "sum")
_SIGN = _names(r"^χ/?π$", r"^π/?χ$", "προσημο", r"^d/?c$", r"^dr/?cr$", "debit ?/ ?credit", "χρεωση ?/ ?πιστωση", "credit/debit", "ειδος κινησης", "sign")
_WHAT = _names("description", "περιγραφη", "αιτιολογια", "merchant", "payee", "details", "counterpart", "αντισυμβαλλομενο", "επωνυμια", r"\bname\b", "reason", "narrative")
_NOT_MONEY = _names("balance", "υπολοιπο", "fee", "προμηθεια", "currency", "νομισμα")
_STATE, _CURRENCY = _names(r"^state$", r"^status$", "κατασταση"), _names("currency", "νομισμα")
_LEAVES, _COMES = _names(r"^(?:χ|d|dr|dbit|debit|χρεωση|-)\b", "^-"), _names(r"^(?:π|c|cr|crdt|credit|πιστωση)\b", r"^\+")
_MONTHS = {name: n % 12 + 1 for n, name in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
                                                     *map(plain, ("ιαν", "φεβ", "μαρ", "απρ", "μαι", "ιουν", "ιουλ", "αυγ", "σεπ", "οκτ", "νοε", "δεκ"))])}


def _numbers(cell):
    """(year or None, first, second) of a date, before anybody knows whether the month or the day comes first."""
    cell = cell.strip()
    if found := re.match(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", cell):
        return int(found[1]), int(found[3]), int(found[2])
    if found := re.match(r"(\d{1,2})[-/. ](\d{1,2})[-/. ](\d{4}|\d{2})(?!\d)", cell):
        return int(found[3]) + (2000 if len(found[3]) == 2 else 0), int(found[1]), int(found[2])
    if found := re.match(r"(\d{1,2})[-/. ]?([^\W\d_]{3,12})\.?[-/., ]*(\d{4}|\d{2})(?!\d)", cell):
        month = next((n for name, n in _MONTHS.items() if plain(found[2]).startswith(name)), 0)
        return (int(found[3]) + (2000 if len(found[3]) == 2 else 0), int(found[1]), month) if month else None
    if re.fullmatch(r"[345]\d{4}(?:\.\d+)?", cell):       # Excel counts days
        day = date(1899, 12, 30) + timedelta(days=int(float(cell)))
        return day.year, day.day, day.month
    return None


def _price(cell):
    """-12.99 for "12,99-", "(12.99)" and "−12,99 €". None if it isn't money."""
    cell = cell.strip().replace("\u2212", "-")
    if not re.fullmatch(r"\(?[-+]?\s*(?:€|eur)?\s*[-+]?\d[\d.,\s\xa0]*(?:€|eur)?\s*\)?\s*[-+]?", cell, re.I):
        return None
    if re.fullmatch(r"[^\d]*0+(?:[.,]0+)?[^\d]*", cell):
        return 0.0
    found = amount(cell)
    return found and (-found if "-" in cell or cell.startswith("(") else found)


def _columns(rows):
    """(number of the row with the names, {what: column}). By what is in them if no row has names."""
    for n, row in enumerate(rows[:60]):
        named = [plain(c) for c in row]
        found = {}
        for i, name in enumerate(named):
            if not name or len(name) > 60:
                continue
            for what, pattern in (("sign", _SIGN), ("day", _DATE), ("state", _STATE), ("currency", _CURRENCY), ("out", _OUT), ("in", _IN), ("money", _MONEY), ("to", _WHAT)):
                if pattern.search(name) and not (what in ("out", "in", "money") and _NOT_MONEY.search(name)):
                    if what == "to":
                        found.setdefault("to", []).append(i)
                    else:
                        found.setdefault(what, i)
                    break
        if "day" in found and "to" in found and ("money" in found or "out" in found):
            return n, found
    wide = max(map(len, rows), default=0)
    some, count = [r + [""] * (wide - len(r)) for r in rows[:300]], {}
    for i in range(wide):
        column = [r[i] for r in some if r[i].strip()]
        count[i] = (sum(bool(_numbers(c)) for c in column), sum(_price(c) is not None and not _numbers(c) for c in column),
                    sum(len(re.findall(r"[^\W\d_]", c)) for c in column))
    best = lambda k, without=(): max((i for i in count if i not in without), key=lambda i: count[i][k], default=None)
    day = best(0)
    money = best(1, (day,))
    to = best(2, (day, money))
    if day is None or money is None or to is None or min(count[day][0], count[money][1]) < max(3, len(some) * 0.6) or not count[to][2]:
        raise CheddarError(WRONG)
    return -1, {"day": day, "money": money, "to": [to]}


def payments(data):
    """What left the account, the oldest first."""
    rows = [[re.sub(r"\s+", " ", c).strip() for c in r] for r in cells(data) if any(c.strip() for c in r)]
    top, at = _columns(rows)
    found = []
    get = lambda row, what: row[at[what]] if what in at and at[what] < len(row) else ""
    for row in rows[top + 1:]:
        day = _numbers(get(row, "day"))
        if not day or re.search(r"(?i)revert|declin|pending|fail|cancel", get(row, "state")) or get(row, "currency") and not re.search(r"(?i)eur|€", get(row, "currency")):
            continue
        out = _price(get(row, "out"))
        price = -abs(out) if out else None
        if price is None and "money" in at:
            price = _price(get(row, "money"))
            sign = plain(get(row, "sign"))
            if price and sign and _LEAVES.search(sign):
                price = -abs(price)
            elif price and sign and _COMES.search(sign):
                price = abs(price)
        if price:
            found.append((day, price, " ".join(dict.fromkeys(row[i] for i in at["to"] if i < len(row) and row[i]))))
    signs = any(price < 0 for _, price, _ in found)     # the statement of a card has only payments, without a minus
    month_first = any(second > 12 for (_, _, second), _, _ in found) and not any(first > 12 for (_, first, _), _, _ in found)
    out = []
    for (year, first, second), price, to in found:
        try:
            day = date(year, first, second) if month_first else date(year, second, first)
        except ValueError:
            continue
        if to and (price < 0 or not signs):
            out.append(Payment(day, abs(price), to))
    if not out:
        raise CheddarError(WRONG)
    return sorted(out, key=lambda p: p.day)


# -- what comes back ------------------------------------------------------------------------------------------------------------

# What is certainly paid for again and again: name, how a bank writes it, and whether one payment is enough to know it.
SERVICES = [(name, _names(pattern), sure) for name, pattern, sure in (
    ("Netflix", "netflix", True), ("Spotify", "spotify", True), ("Disney+", r"disney ?(?:\+|plus)", True), ("HBO Max", r"hbo ?max|\bmax\.com|help\.max", True),
    ("YouTube Premium", r"youtube ?prem|google ?\*? ?youtube", True), ("Amazon Prime", r"amazon ?prime|prime ?video|amzn ?prime", True), ("Google One", r"google ?\*? ?(?:one|storage)", True),
    ("iCloud+", "icloud", True), ("Microsoft 365", r"microsoft ?\*? ?(?:365|office)|office ?365", True), ("Xbox Game Pass", r"game ?pass", True),
    ("PlayStation Plus", r"playstation ?(?:plus|\+)|ps ?plus", True), ("Nintendo Switch Online", "nintendo switch online", True), ("EA Play", r"\bea play", True),
    ("Adobe", r"\badobe", True), ("Canva", r"\bcanva", True), ("Dropbox", "dropbox", True), ("NordVPN", r"nord ?vpn|nord ?security", True), ("ExpressVPN", "express ?vpn", True),
    ("ChatGPT", r"chatgpt|openai", False), ("Claude", r"claude\.ai|anthropic", False), ("GitHub", "github", True), ("Notion", r"notion ?labs|notion\.so", True),
    ("Unity", r"unity (?:technologies|pro|plus|asset)", False), ("Midjourney", "midjourney", True), ("Discord Nitro", "discord", True), ("Twitch", "twitch", False),
    ("Patreon", "patreon", False), ("Audible", "audible", True), ("Kindle Unlimited", "kindle unl", True), ("LinkedIn Premium", "linkedin", True), ("Duolingo", "duolingo", True),
    ("Crunchyroll", "crunchyroll", True), ("DAZN", r"\bdazn", True), ("Tinder", "tinder", True), ("Bumble", "bumble", True), ("Strava", "strava", True), ("Skroutz Plus", r"skroutz ?plus", True),
    ("efood pro", r"e-?food ?pro", True), ("Wolt+", r"wolt ?\+|wolt ?plus", True), ("ANT1+", r"ant1 ?\+|antenna ?plus", True), ("Ertflix", "ertflix", True), ("Cinobo", "cinobo", True))]
_BILL = _names(r"\bδεη\b", r"\bdei\b|ppc ", "cosmote", "vodafone", r"\bnova\b|wind hellas|forthnet", "ευδαπ|eydap", "ευαθ|eyath", "ηρων|heron ", "protergia", "elpedison", "zenith", "φυσικο αεριο", "fysiko aerio",
               "ασφαλ", "insurance|asfal", "ενοικιο|enoikio", r"\brent\b", "κοινοχρηστα|koinoxrista", r"\bδανειο|\bloan\b", "efka|εφκα", "αιγεαν|volton|watt ?\\+?volt|nrg ")
_NEVER = _names(r"\batm\b", "αναληψη|analipsi", "cash withdrawal", "εξοδα|τελη χαρτ", r"\bfees?\b", "προμηθεια", "top-?up", "μεταφορα σε λογ")
_NOISE = _names(r"\b(?:purchase|card|payment|visa|mastercard|debit|credit|pos|e-?commerce|recurring|subscription|online|www|https?|com|gr|eu|net|ltd|inc|gmbh|bv|sa|ae|llc|eur|to|from|at|the|"
                r"αγορα|αγορες|πληρωμη|πληρωμης|καρτα|καρτας|καρτασ|χρεωση|παγια|εντολη|μεσω|σε|απο|με|του|τησ|της|ae|αε|εε|οε|ike|ικε)\b")
KINDS = ("subscription", "bill")
PERIODS = {"week": (7, 6, 8), "two weeks": (14, 13, 15), "month": (30.44, 26, 36), "two months": (60.9, 55, 68), "three months": (91.3, 84, 98), "four months": (121.8, 115, 128),
           "half year": (182.6, 174, 192), "year": (365.25, 353, 378)}


def known(words):
    """(name, is one payment enough) of a service, or None."""
    t = plain(words)
    return next(((name, sure) for name, pattern, sure in SERVICES if pattern.search(t)), None)


def _who(to):
    """What stays the same in how a bank writes the same shop, without its numbers and codes."""
    words = re.sub(r"\S*\d\S*|[*#_/\\.,:;()'\"+-]+", " ", plain(to))
    return " ".join(re.sub(r"\s+", " ", _NOISE.sub(" ", words)).split()[:3])


def _label(to):
    """How to call somebody that a bank names "ΑΓΟΡΑ ALTERLIFE GYM 0412"."""
    words = re.sub(r"\S*\d\S*|[*#_/\\]+", " ", to).split()
    words = [w for w in words if not _NOISE.fullmatch(plain(w).strip(".,-"))] or words
    return " ".join(w.capitalize() if w.isascii() else w for w in words[:3]).strip(" .,-")


def _period(days):
    """How often these days come, or None. One may be missing in between."""
    gaps = [(b - a).days for a, b in zip(days, days[1:])]
    if not gaps:
        return None
    usual = statistics.median(gaps)
    name = next((n for n, (_, low, high) in PERIODS.items() if low <= usual <= high), None)
    if not name:
        return None
    length, low, high = PERIODS[name]
    fits = sum(low <= gap <= high or 2 * length * 0.93 <= gap <= 2 * length * 1.07 for gap in gaps)
    return name if fits >= max(1, len(gaps) - len(gaps) // 6) else None


def _believable(group, period, name, sure):
    """Is this really a payment that comes back, and not a shop that somebody happens to like?"""
    if not period:
        return False
    prices = [p.price for p in group]
    usual = statistics.median(prices)
    if name:
        return len(group) >= 2
    same = max(prices) - min(prices) < 0.01
    if period in ("week", "two weeks"):
        return same and len(group) >= 4
    if period in ("half year", "year"):
        return max(prices) <= usual * 1.4 and min(prices) >= usual * 0.7
    steady = max(prices) <= usual * 1.35 and min(prices) >= usual * 0.7
    return len(group) >= 3 and (steady or bool(_BILL.search(plain(group[0].to))))


def _joined(series):
    """A price that went up ends one row of equal payments and begins another, of which there may be only one so far."""
    series = sorted(series, key=lambda s: s[0].day)
    newest = max(p.day for s in series for p in s)
    out = []
    for s in series:
        before = next((o for o in out if len(o) > 1 and (len(s) > 1 or s[-1].day == newest) and o[-1].day < s[0].day and _period([o[-1].day, s[0].day]) and _period([p.day for p in o + s]) and 0.6 < s[0].price / o[-1].price < 1.7), None)
        if before:
            before += s
        else:
            out.append(list(s))
    return out


def regular(found, until=None):
    """[{"name", "key", "kind", "price", "was", "every", "last", "sure"}] of what comes back and hasn't stopped, among some payments."""
    if not found:
        return []
    until = until or max(p.day for p in found)
    groups = defaultdict(list)
    for p in found:
        service, t = known(p.to), plain(p.to)
        if not service and _NEVER.search(t):
            continue
        key = service[0] if service else _who(p.to)
        if key:
            groups[key].append(p)
    out = []
    for key, group in groups.items():
        service = known(group[0].to)
        name, sure = service or ("", False)
        a_day = list({p.day: p for p in group}.values())
        if _believable(a_day, _period([p.day for p in a_day]), name, sure):
            series = [a_day]
        else:       # one shop can take several: an app store
            equal = defaultdict(list)
            for p in group:
                equal[round(p.price * 100)].append(p)
            series = [s for s in _joined(equal.values()) if _believable(s, _period([p.day for p in s]), name, sure)]
            if not series and sure:
                series = [group[-1:]]
        for s in series:
            every = _period([p.day for p in s]) or "month"
            if (until - s[-1].day).days > PERIODS[every][0] * 1.6:
                continue
            prices = [p.price for p in s]
            former = next((p for p in reversed(prices) if abs(p - prices[-1]) >= 0.01), None)
            steady = former and prices[:-1].count(former) >= 2 and prices[-1] > former
            kind = "bill" if _BILL.search(plain(s[0].to)) else "subscription"
            price = prices[-1] if kind == "subscription" else round(statistics.median(prices[-6:]), 2)
            out.append({"name": name or _label(s[-1].to) or key, "key": f"{key} {price:.2f}" if len(series) > 1 else key, "kind": kind, "price": price, "was": former if steady and kind == "subscription" else None,
                        "every": every, "last": s[-1].day.isoformat(), "sure": len(s) > 1})
    return sorted(out, key=lambda r: -monthly(r["price"], r["every"]))


def monthly(price, every):
    return price * 30.44 / PERIODS[every][0]


def after(day, every, today):
    """The next day it is paid: the first one that isn't over."""
    from .papers import later
    months = {"month": 1, "two months": 2, "three months": 3, "four months": 4, "half year": 6, "year": 12}.get(every)
    start = day if isinstance(day, date) and not isinstance(day, datetime) else date.fromisoformat(day)
    for n in range(1, 2000):
        due = later(start, n * months) if months else start + timedelta(days=n * PERIODS[every][0])
        if due >= today:
            return due
    return today
