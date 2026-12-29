"""The date on a packet of food, from the writing that reading.py finds on it. As it is printed in Europe: the day comes before the month."""

import re
from dataclasses import dataclass
from datetime import date, timedelta

import cv2

from .reading import plain

BEHIND, AHEAD = 400, 3700       # days: a date on food that is further away than this was misread
TURNS = (None, cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_90_COUNTERCLOCKWISE, cv2.ROTATE_180)


def _any(*words):
    return "|".join(plain(w) for w in words)


# With what the reader makes of some of them.
_MONTHS = ("jan ιαν gen ene lan", "feb φεβ fev", "mar μαρ mrz maa", "apr απρ avr abr", "may μαι mag mei", "jun ιουν giu jui", "jul ιουλ lug", "aug αυγ ago aou aoû",
           "sep σεπ set", "oct οκτ okt ott 0ct 0κτ οστ", "nov νοε", "dec δεκ dez dic déc")
MONTH = {plain(w): n for n, words in enumerate(_MONTHS, 1) for w in words.split()} | {"juil": 7}
# Not after that day, for what spoils. The others say until when it is at its best.
STRICT = r"[ul]se ?by|" + _any("ανάλωση έως", "zu verbrauchen", "verbrauchen bis", "consommer jusqu", "da consumarsi entro", "consumare entro", "fecha de caducidad", "te gebruiken")
UNTIL = rf"{STRICT}|" + _any("best before", "best by", "exp", "expiry", "sell by", "consume", "κατανάλωση", "ανάλωση", "προτίμηση", "πριν από", "λη.η", "έως",
                             "mhd", "ha.?.bar", "consommer", "avant", "entro", "scad", "preferentemente", "caducidad", "houdbaar") + r"|\bbbe?\b|\bbf\b"
MADE = r"pr[o0][d0]|" + _any( "mfg", "mfd", "made", "pack", "pkd", "παραγωγ", "συσκευ", "hergestellt", "abgepackt", "fabri", "lot", "παρτίδα", "batch")
_SIGN = re.compile(f"(?P<until>{UNTIL})|(?P<made>{MADE})")
_LIKE = str.maketrans("oqil|sbz", "00111582")       # letters that a printer's digits are taken for
_D, _TO = r"[\doqil|sbz]", r" ?[./,\-:·' ] ?"
_NAMES = "|".join(sorted(MONTH, key=len, reverse=True))
_FULL = re.compile(rf"(?<![\w.])(?P<d>{_D}{{1,2}}){_TO}(?P<m>{_D}{{1,2}}){_TO}(?P<y>{_D}{{4}}|{_D}{{2}})(?!\w)")
_ISO = re.compile(rf"(?<!\w)(?P<y>20\d\d){_TO}(?P<m>{_D}{{2}}){_TO}(?P<d>{_D}{{2}})(?!\w)")
_NAMED = re.compile(rf"(?:(?<!\w)(?P<d>{_D}{{1,2}})[ ./\-]*)?(?<![^\W\d])(?P<name>{_NAMES})[^\W\d_]*[ ./\-']*(?P<y>20{_D}{{2}}|{_D}{{2}})?(?!\w)")
_MONTH_YEAR = re.compile(rf"(?<![\w.])(?P<m>{_D}{{1,2}}) ?[./\-] ?(?P<y>20{_D}{{2}})(?!\w)")
_SHORT = re.compile(rf"(?<![\w.:/\-])(?P<d>{_D}{{2}}) ?[./\-] ?(?P<m>{_D}{{2}})\.?(?![\w:/\-])")
_SOLID = re.compile(rf"(?<!\w)(?P<d>\d\d)(?:{_TO})?(?P<m>\d\d)(?:{_TO})?(?P<y>20\d\d|\d\d)(?!\w)")


@dataclass
class Found:
    day: date
    month: bool = False     # only the month was printed, so it's the last day of it
    strict: bool = False    # "use by" and not "best before"
    sure: bool = True


def _digits(words):
    """The number, if at least half of it really looks like one."""
    return int(words.translate(_LIKE)) if words and 2 * sum(c.isdigit() for c in words) >= len(words) else None


def last_of(year, month):
    return date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)


def _day(parts, today):
    """(date, only a month?) or None, for the parts that a pattern found."""
    month = MONTH[parts["name"]] if parts.get("name") else _digits(parts.get("m"))
    year, day = _digits(parts.get("y")), _digits(parts.get("d"))
    if month is None or parts.get("d") and day is None or parts.get("y") and year is None:
        return None
    if year is not None and year < 100:
        year += 2000
    if day and month > 12 >= day:
        day, month = month, day
    try:
        if year is None:
            if not day:
                return None
            options = [date(today.year + n, month, day) for n in (-1, 0, 1)]
            found = min((o for o in options if o >= today - timedelta(days=60)), default=options[-1])
        else:
            found = date(year, month, day) if day else last_of(year, month)
    except ValueError:
        return None
    return (found, not day) if today - timedelta(days=BEHIND) <= found <= today + timedelta(days=AHEAD) else None


def _dates(line, today, labelled):
    """[(position, date, only a month?, surely a date?)] in one line. `labelled`: a word such as "best before" is near."""
    out, taken = [], []
    for pattern, certain in ((_ISO, True), (_FULL, True), (_NAMED, True), (_MONTH_YEAR, True), (_SHORT, False), *(((_SOLID, False),) if labelled else ())):
        for m in pattern.finditer(line):
            if any(m.start() < b and a < m.end() for a, b in taken):
                continue
            parts = m.groupdict()
            if pattern is _SHORT and (_digits(parts["m"]) or 0) > 12:       # "03/27" is a month and a year
                parts = {"m": parts["d"], "y": parts["m"]}
            found = _day(parts, today)
            if found:
                out.append((m.start(), *found, certain))
            if found or pattern is _FULL:
                taken.append(m.span())
    return out


def _label(line, at):
    """What the words nearest to a date in its line say about it: the match, or None. What stands before it counts first."""
    signs = list(_SIGN.finditer(line))
    before = [s for s in signs if s.start() < at]
    return before[-1] if before else signs[0] if signs else None


def understand(lines, today):
    """The Found that these lines of a packet say, or None."""
    lines, options = [plain(line) for line in lines], []
    for n, line in enumerate(lines):
        near = [lines[i] for i in (n - 1, n + 1, n - 2) if 0 <= i < len(lines)]
        for at, day, month, certain in _dates(line, today, any(_SIGN.search(x) for x in (line, *near))):
            sign = _label(line, at)
            for other in near if sign is None else ():
                sign = next(iter(reversed(list(_SIGN.finditer(other)))), None)
                if sign:
                    break
            way = 0 if sign is None else 1 if sign["until"] else -1
            strict = way == 1 and bool(re.search(STRICT, " ".join([line, *near[:1]])))
            options.append((way, certain, day, month, strict))
    if not options:
        return None
    way, certain, day, month, strict = max(options, key=lambda o: o[:3])
    alone = len({o[2] for o in options}) == 1
    if way == -1 and certain and len(options) == 1 and day < today:
        return None         # only the day on which it was made
    return Found(day, month, strict, way == 1 or way == 0 and certain and alone and day >= today)


def look(reader, pictures, today):
    """Reads the date in one of these pictures of the same packet, which may be held in any direction."""
    best = None
    for turn in TURNS:
        for picture in pictures:
            found = understand(reader.text(picture if turn is None else cv2.rotate(picture, turn)).split("\n"), today)
            if found and found.sure:
                return found
            best = best or found
    return best
