"""What goes off when, from what was told or read on the packet, and what to eat first. For fresh food without a date there is a small table, and
then it is said as "about". Meat and fish that are past their day are never called good."""

import re
import threading
import time
from datetime import date, datetime, timedelta

from . import text, when
from .daily import DATE, day_of

# Days in the fridge after buying it, on the careful side of the usual advice for a home fridge.
TYPICAL = {"mince": 1, "minced meat": 1, "ground beef": 1, "fish": 1, "salmon": 1, "cod": 1, "sea bream": 1, "sea bass": 1, "shrimp": 1, "prawns": 1, "squid": 1, "octopus": 1, "mussels": 1, "chicken": 2,
           "turkey": 2, "chicken breast": 2, "chicken wings": 2, "sausages": 2, "liver": 1, "pork": 3, "beef": 3, "steak": 3, "lamb": 3, "veal": 3, "pork chops": 3, "meat": 2,
           "salad": 3, "lettuce": 5, "spinach": 4, "rocket": 3, "mushrooms": 4, "strawberries": 3, "raspberries": 2, "berries": 3, "leftovers": 3, "bread": 4, "fresh juice": 2,
           "avocado": 3, "avocados": 3, "bananas": 5, "tomatoes": 6, "cucumber": 6, "broccoli": 4, "asparagus": 3, "herbs": 4, "parsley": 5, "feta": 7, "ham": 4, "cream": 4, "milk": 5}
RISKY = re.compile(r"\b(?:chicken|turkey|duck|meat|meatballs|minced?|beef|pork|lamb|veal|steaks?|chops?|sausages?|liver|burgers?|gyros|souvlaki|bacon|ham|fish|salmon|tuna|cod|bream|bass|sardines|"
                   r"anchovies|trout|shrimps?|prawns|squid|calamari|octopus|mussels|seafood|crab|oysters|sushi|κοτόπουλο|κιμάς|κρέας|ψάρι|μοσχάρι|χοιρινό|αρνί)\b", re.I)
SOON = 3                # days
BEFORE_DINNER = 17, 20  # the hours in which it is said by itself, once a day
FORGET = 14             # days after its date something is taken off the list by itself
DAY = (rf"(?:today|tonight|tomorrow|the day after tomorrow|(?:on |by |next |this )*(?:{'|'.join(when.DAYS)})|in (?:{when.N}) (?:days?|weeks?|months?)|(?:on |by )?{DATE}|"
       r"(?:on |by )?\d{1,2}[./-]\d{1,2}(?:[./-]\d{2,4})?|(?:at |by )?the end of (?:the|this) (?:week|month))")


def day_in(words, today):
    """The date meant by "on Friday", "in two weeks", "the 3rd of January" or "3/1", or None."""
    words = re.sub(r"^(?:(?:on|by|at|this) )+", "", words.strip().lower())
    near = {"today": 0, "tonight": 0, "tomorrow": 1, "the day after tomorrow": 2, "the end of the week": 6 - today.weekday(), "the end of this week": 6 - today.weekday()}
    if words in near:
        return today + timedelta(days=near[words])
    if words.startswith("the end of"):
        return (today.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    name = words.removeprefix("next ")
    if name in when.DAYS:
        ahead = (when.DAYS.index(name) - today.weekday()) % 7
        return today + timedelta(days=ahead or (7 if words.startswith("next") else 0))
    span = re.fullmatch(rf"in ({when.N}) (day|week|month)s?", words)
    if span:
        return today + timedelta(days=round(when.count(span[1]) * {"day": 1, "week": 7, "month": 30}[span[2]]))
    numbers = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})(?:[./-](\d{2,4}))?", words)
    try:
        if numbers:
            d, m, y = (int(n) if n else 0 for n in numbers.groups())
            return date(y + 2000 if 0 < y < 100 else y, m, d) if y else _next(today, m, d)
        year = re.search(r"\b20\d\d$", words)
        found = re.fullmatch(DATE, words) and day_of(words[:year.start()].strip(" ,") if year else words)
        if not found:
            return None
        month, day = map(int, found.split("-"))
        return date(int(year[0]), month, day) if year else _next(today, month, day)
    except ValueError:
        return None


def _next(today, month, day):
    """The one that is nearest, and not long ago: "the 3rd of January" in December is next year's."""
    found = date(today.year, month, day)
    return found if found >= today - timedelta(days=60) else date(today.year + 1, month, day)


def said_day(day, today):
    ahead = (day - today).days
    if -7 < ahead < 7:
        return {0: "today", 1: "tomorrow", -1: "yesterday"}.get(ahead) or (f"on {day:%A}" if ahead > 0 else f"last {day:%A}")
    return f"on {day.day} {day:%B}" + (f" {day.year}" if day.year != today.year and ahead > 90 else "")


def name_of(words):
    """"my open packet of Greek yoghurt" -> "Greek yoghurt"."""
    return re.sub(r"^(?:(?:the|my|our|some|a|an|this|that|open(?:ed)?|fresh|more|rest of|(?:\d+|one|two|three) |(?:packet|pack|carton|bottle|tub|box|bag|kilo)s? of)\s+)+", "", words.strip(" .,"), flags=re.I)[:40]


class EatFirst:
    """`tell(words)` returns False if this is a bad moment."""

    def __init__(self, shelf, store, tell, clock=time.time):
        self.shelf, self.store, self.tell, self.clock = shelf, store, tell, clock
        self.lock = threading.RLock()

    @property
    def today(self):
        return date.fromtimestamp(self.clock())

    def rows(self):
        """What there is, with the first to go off in front."""
        return sorted(({**r, "day": date.fromisoformat(r["until"])} for r in self.shelf.rows()), key=lambda r: (r["until"], r["name"].lower()))

    def keep(self, name, day, about=False, strict=False):
        """Remember a date. A new packet of the same thing takes the place of the old one."""
        with self.lock:
            for r in self.shelf.rows():
                if text.same_exact(r["name"], name):
                    self.shelf.remove(r["id"])
            self.shelf.add({"name": name, "until": day.isoformat(), "about": about, "strict": strict or bool(RISKY.search(name))})

    def bought(self, names):
        """For those that have no long life. Returns the rows."""
        for name in names:
            days = TYPICAL.get(text.bare(name)) or TYPICAL.get(text.singular_phrase(name.lower())) or TYPICAL.get(text.pluralize(2, text.singular_phrase(name.lower())).removeprefix("2 "))
            if days:
                self.keep(name, self.today + timedelta(days=days), about=True)
        return [r for r in self.rows() if any(text.same_exact(r["name"], n) for n in names) and r["about"]]

    def find(self, name):
        rows = self.rows()
        exact = [r for r in rows if text.same_exact(r["name"], name)]
        asked = set(text.tokens(name))
        close = [r for r in rows if asked and (asked <= set(text.tokens(r["name"])) or text.match_strength(name, r["name"]) == text.STRONG)]
        return exact[0] if exact else close[0] if close else None

    def gone(self, name):
        """Eaten or thrown away. Returns its name, or None if I didn't know it."""
        with self.lock:
            row = self.find(name)
            if row:
                self.shelf.remove(row["id"])
            return row and row["name"]

    # -- what to say -------------------------------------------------------------------------------------------------------------------

    def about(self, row):
        """'The milk, by Friday.' For what is past its day, what that means."""
        if row["day"] < self.today:
            return self.past(row)
        return f"{text.capitalize(text.the(row['name']))}, {self._by(row)}."

    def _by(self, row):
        return f"by {'about ' if row['about'] else ''}{said_day(row['day'], self.today).removeprefix('on ')}"

    def past(self, row):
        name, day = text.the(row["name"]), said_day(row["day"], self.today).removeprefix("on ")
        warning = f" Don't eat {'them' if text.is_plural(row['name']) else 'it'}." if row["strict"] else ""
        return (f"{text.capitalize(name)} should have been eaten by about {day}." if row["about"] else f"The date on {name} was {day}.") + warning

    def soon(self, days=SOON):
        rows = [r for r in self.rows() if (r["day"] - self.today).days <= days]
        if not rows:
            rows = self.rows()[:1]
            return self.about(rows[0]) if rows else "I don't know of anything."
        fresh = [r for r in rows if r["day"] >= self.today]
        said = [self.past(r) for r in rows if r["day"] < self.today][:3]
        if fresh:
            parts = {}
            for r in fresh:
                parts.setdefault(self._by(r), []).append(text.the(r["name"]))
            said.append(text.capitalize(", ".join(f"{text.join(names)} {day}" for day, names in parts.items())) + ".")
        return " ".join(said)

    def first(self):
        """What to eat first."""
        rows = [r for r in self.rows() if not (r["strict"] and r["day"] < self.today)]
        bad = [r for r in self.rows() if r["strict"] and r["day"] < self.today][:2]
        said = [self.past(r) for r in bad]
        if rows:
            said.append(self.about(rows[0]))
        return " ".join(said) or "I don't know of anything that goes off."

    def for_cooking(self):
        """The names to use up first, for Claude's idea of a meal. Never something that shouldn't be eaten any more."""
        return [r["name"] for r in self.rows() if (r["day"] - self.today).days <= SOON and not (r["strict"] and r["day"] < self.today)]

    # -- once a day --------------------------------------------------------------------------------------------------------------------

    @property
    def on(self):
        return self.store.get_state("eat first", True)

    def tick(self, here=True):
        now, today = datetime.fromtimestamp(self.clock()), self.today
        for r in self.rows():
            if (today - r["day"]).days > FORGET:
                self.shelf.remove(r["id"])
        if not self.on or not here or not BEFORE_DINNER[0] <= now.hour < BEFORE_DINNER[1] or self.store.get_state("eat first said", "") == today.isoformat():
            return
        due = [r for r in self.rows() if r["day"] == today]
        if due and self.tell(f"{text.capitalize(text.join(text.the(r['name']) for r in due[:3]))} should go today."):
            self.store.set_state("eat first said", today.isoformat())
