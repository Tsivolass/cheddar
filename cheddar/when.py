"""Times as people say them: "in half an hour", "tomorrow at half past seven", "every weekday at 8".

`split(t, now)` takes such a time off the front or the end of a sentence.
"""

import re
from datetime import datetime, timedelta

_SMALL = ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split()
_WORDS = {w: i for i, w in enumerate(_SMALL, 1)} | {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "ninety": 90, "an": 1, "a": 1,
                                                  "a couple of": 2, "a couple": 2, "a few": 3}
_WORDS |= {f"{t}{j}{s}": _WORDS[t] + _WORDS[s] for t in ("twenty", "thirty", "forty", "fifty") for s in _SMALL[:9] for j in (" ", "-")}
N = r"(?:\d+|" + "|".join(sorted(map(re.escape, _WORDS), key=len, reverse=True)) + ")"
UNIT = r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)"
SPAN = rf"(?:half an hour|half a minute|{N}(?: and a half| point five)? {UNIT}(?: and a half|(?: and)? {N} {UNIT})?)"
PART = r"(?: (?:in the (?:morning|afternoon|evening)|at night|tonight|this (?:morning|afternoon|evening)))?"
CLOCK = rf"(?:noon|midday|midnight|(?:half past|quarter past|quarter to|{N} (?:minutes )?(?:past|to)|a quarter (?:past|to)) {N}(?: ?[ap]\.?m\.?)?|{N}(?:[:.]\d\d| {N}| oh {N})?(?: ?[ap]\.?m\b\.?| o'?clock)?){PART}"
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_DAY = "(?:" + "|".join(DAYS) + ")"
SOME_DAYS = rf"(?:every ?day|each day|daily|every (?:morning|afternoon|evening|night)|(?:every|on) week ?days?|(?:every|on(?: the)?) week ?ends?|(?:every {_DAY}|on {_DAY}s)(?:(?:,| and|, and) (?:every |on )?{_DAY}s?)*)"
ONE_DAY = rf"(?:today|tomorrow|tonight|(?:on |next |this )?{_DAY})"
# A time that comes once, and one that comes back.
ONCE = rf"(?:(?:in|after) {SPAN}|{SPAN} from now|(?:{ONE_DAY} )?(?:at|by) {CLOCK}(?: {ONE_DAY})?|{ONE_DAY}(?: {CLOCK})?)"
OFTEN = rf"(?:{SOME_DAYS}(?:,? (?:at|by) {CLOCK}|,? (?:at |around )?(?:sunset|sunrise))?|(?:at|by) {CLOCK} {SOME_DAYS}|(?:at |around )?(?:sunset|sunrise)(?: {SOME_DAYS})?)"


def count(words):
    return int(words) if words.isdigit() else _WORDS[words]


def span(words):
    """Seconds in 'an hour and 20 minutes'."""
    if words.startswith("half a"):
        return 1800 if "hour" in words else 30
    size = lambda unit: {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit[0]]
    total = 0.0
    found = re.match(rf"({N})( and a half| point five)? ({UNIT})(?:( and a half)|(?: and)? ({N}) ({UNIT}))?$", words)
    n, half, unit, later, more, small = found.groups()
    total = count(n) * size(unit) + (size(unit) / 2 if half or later else 0)
    return total + (count(more) * size(small) if more else 0)


def clock(words):
    """(hour, minute, certain) for a time of day. If it isn't certain, 12 hours later may be meant. None if there is no such time."""
    words = words.strip()
    late = re.search(r" (?:in the (?:afternoon|evening)|at night|tonight|this (?:afternoon|evening))$", words)
    early = re.search(r" (?:in|this) (?:the )?morning$", words)
    night = late and "ight" in late[0]
    words = re.sub(PART + "$", "", words) if late or early else words
    words = re.sub(r"^a quarter", "quarter", words)
    half = re.search(r" ?([ap])\.?m\.?$", words)
    words = re.sub(r"(?: ?[ap]\.?m\.?| o'?clock)$", "", words)
    if words in ("noon", "midday", "midnight"):
        return 0 if words == "midnight" else 12, 0, True
    found = re.fullmatch(rf"(half|quarter|{N})(?: minutes)? (past|to) ({N})", words)
    if found:
        away = {"half": 30, "quarter": 15}.get(found[1]) or count(found[1])
        hour, minute = count(found[3]), away
        if found[2] == "to":
            hour, minute = hour - 1, 60 - away
            hour = 12 if hour == 0 else hour
    else:
        found = re.fullmatch(rf"({N})(?:[:.](\d\d)| (?:oh )?({N}))?", words)
        if not found:
            return None
        hour, minute = count(found[1]), int(found[2]) if found[2] else count(found[3]) if found[3] else 0
        if found[1].isdigit() and len(found[1]) in (3, 4) and not (found[2] or found[3]):    # "730"
            hour, minute = divmod(int(found[1]), 100)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    if hour > 12 or hour == 0:
        return hour, minute, True
    if half or early or late:
        after = half[1] == "p" if half else bool(late) and not (night and (hour == 12 or hour < 5))
        return hour % 12 + (12 if after else 0), minute, True
    return hour % 12, minute, False


def next_time(words, now, day=None):
    """The next moment it is that time. `day`: 'tomorrow', 'today', 'tonight' or a day of the week."""
    at = clock(words)
    if at is None:
        return None
    hour, minute, certain = at
    base = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if day == "tonight" and not certain:
        hour, certain = hour + 12 if hour >= 5 else hour, True
        if hour < 5:
            base += timedelta(days=1)
    elif day == "tomorrow":
        base += timedelta(days=1)
        hour, certain = hour if certain or hour >= 6 else hour + 12, True
    elif day and day not in ("today", "tonight"):
        base += timedelta(days=(DAYS.index(re.sub(r"^(?:on|next|this) ", "", day)) - now.weekday()) % 7 or 7)
        hour, certain = hour if certain or hour >= 6 else hour + 12, True
    options = [base.replace(hour=h, minute=minute) for h in ([hour] if certain else [hour, hour + 12])]
    if day in (None, "tonight"):
        options += [o + timedelta(days=1) for o in options]
    return next((o for o in options if o > now), None)


def usual(words, part=""):
    """'HH:MM' for something that comes back. Without am or pm the likely one: 8 is the morning, 3 the afternoon."""
    at = clock(words)
    if at is None:
        return None
    hour, minute, certain = at
    if not certain:
        if part in ("evening", "night", "afternoon"):
            hour = hour + 12 if hour >= (5 if part == "night" else 1) else hour
        elif part != "morning" and hour < 6:
            hour += 12
    return f"{hour:02d}:{minute:02d}"


def days_of(words):
    """[0..6] with 0 for Monday, or [] for every day."""
    if re.search(r"week ?day", words):
        return [0, 1, 2, 3, 4]
    if re.search(r"week ?end", words):
        return [5, 6]
    return [i for i, d in enumerate(DAYS) if d in words]


def _once(words, now):
    if re.match(r"(?:in|after) ", words) or words.endswith(" from now"):
        return now + timedelta(seconds=span(re.sub(r"^(?:in|after) | from now$", "", words)))
    day = re.search(rf"\b{ONE_DAY}\b", words)
    rest = words
    if day:
        rest = (words[:day.start()] + words[day.end():]).strip()
    day = day and day[0]
    rest = re.sub(r"^(?:at|by) ", "", rest.strip())
    if not rest:
        return None if day == "today" else next_time("8 pm" if day == "tonight" else "9 am", now, day)
    return next_time(rest, now, day)


def _often(words):
    days, part = days_of(words), (re.search(r"every (morning|afternoon|evening|night)", words) or ["", ""])[1]
    sun = re.search(r"sunset|sunrise", words)
    if sun:
        return {"kind": "sun", "way": sun[0], "days": days}
    at = re.search(rf"\b(?:at|by) ({CLOCK})", words)
    if at:
        time = usual(at[1], part)
        return time and {"kind": "time", "at": time, "days": days}
    if part == "morning":
        return {"kind": "first", "who": "me", "days": days}
    usually = {"afternoon": "14:00", "evening": "19:00", "night": "22:00"}.get(part)
    return {"kind": "time", "at": usually, "days": days} if usually else None


def split(t, now=None):
    """[(when, rest)]: every way to take a time off the front or the end of a sentence, the longest first.
    `when` is a datetime for once, or a trigger such as {"kind": "time", "at": "09:00", "days": []}."""
    now, out = now or datetime.now(), []
    for pattern, read in ((OFTEN, _often), (ONCE, lambda words: _once(words, now))):
        for found in (re.match(rf"(?P<when>{pattern})[, ]+(?P<rest>.+)$", t), re.search(rf"^(?P<rest>.+?)[, ]+(?P<when>{pattern})$", t)):
            when = found and read(found["when"])
            if when:
                out.append((when, found["rest"].strip(" ,")))
    return out
