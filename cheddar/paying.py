"""What comes off your account again and again, and free trials that would begin to. I know it from you, from the file of a bank (`statement`), or from
a receipt or mail that you show me. Nobody else hears of it, Claude neither."""

import re
import time
from datetime import date, datetime, timedelta

from . import CheddarError, papers, statement, text
from .prices import amount, money
from .reading import plain
from .statement import KINDS, PERIODS, after, monthly

TRIAL_DAYS, RENEWAL_DAYS = 2, 7     # days ahead that I say something about a trial, and about what is paid once a year or half a year
MOST = 200
EVERY = {"week": "a week", "two weeks": "every two weeks", "month": "a month", "two months": "every two months", "three months": "every three months",
         "four months": "every four months", "half year": "every half year", "year": "a year"}
_NOW = papers._rule(r"subscription|συνδρομη|renew|ανανεωσ|free trial|δωρεαν δοκιμ|δοκιμαστικ|recurring|billed (?:monthly|annually|yearly)")
_TRIAL = papers._rule(r"trial|δοκιμαστικ|δωρεαν δοκιμ|\d+ (?:days|ημερες) (?:free|δωρεαν)")
_PRICE = papers._rule(r"(?:€|\beur\b)\s?(\d[\d.,]*\d|\d)|(\d[\d.,]*\d|\d)\s?(?:€|eur\b|euros?\b|ευρω)")
_YEAR = papers._rule(r"(?:per|a|/|each|every) ?(?:year|yr|annum)|annual|yearly|ετησι|ετοσ|(?:τον|το|ανα) (?:χρονο|ετοσ)")
_IN_DAYS = papers._rule(r"\b(\d{1,3})[ -]?(day|week|month|ημερ|εβδομαδ|μην)")
_DAY_MONTH = papers._rule(r"\b(\d{1,2})(?:st|nd|rd|th|η|ης)? ([^\W\d_]{3,12})\b|\b([a-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?\b(?:,? (\d{4}))?")


def coming_day(words, today):
    """The date in "in two weeks", "on friday", "on 5 january" or "the 5th", or None."""
    from . import daily, when
    t = re.sub(r"^(?:on|by|at|until|till|this|next|coming) ", "", words.strip().lower())
    if t in ("today", "tomorrow", "tonight"):
        return today + timedelta(days=t == "tomorrow")
    if found := re.fullmatch(rf"(?:in |after )?({when.N}|another) (day|week|month|year)s?(?: from now)?|(?:next )?(week|month|year)", t):
        n = when.count(found[1]) if found[1] and found[1] != "another" else 1
        unit = found[2] or found[3]
        return today + timedelta(days=n * (7 if unit == "week" else 1)) if unit in ("day", "week") else papers.later(today, n * (12 if unit == "year" else 1))
    if t in when.DAYS:
        return today + timedelta(days=(when.DAYS.index(t) - today.weekday()) % 7 or 7)
    if re.fullmatch(daily.DATE, t):
        day, year = daily.day_of(t), re.search(r"\b20\d\d\b", t)
        if not day:
            return None
        for y in [int(year[0])] if year else [today.year, today.year + 1]:
            try:
                found = date(y, int(day[:2]), int(day[3:]))
            except ValueError:      # 29 February
                continue
            if year or found >= today:
                return found
        return None
    if found := re.fullmatch(r"(?:the )?(\d{1,2})(?:st|nd|rd|th)", t):
        for month in range(3):
            start = papers.later(today.replace(day=1), month)
            try:
                if (day := start.replace(day=int(found[1]))) >= today:
                    return day
            except ValueError:
                continue
    return None


def _last_day(words, today):
    """The date in the words of a mail on which a trial ends, or None."""
    t = plain(words)
    days = [papers._day(d) for d in papers._DATE.finditer(t)]
    for d in _DAY_MONTH.finditer(t):
        name, number = d[2] or d[3], d[1] or d[4]
        month = next((n % 12 + 1 for n, short in enumerate(papers.MONTH + papers.MONTH_EL) if name.startswith(short)), 0)
        if month:
            for year in [int(d[5])] if d[5] else [today.year, today.year + 1]:
                try:
                    days.append(date(year, month, int(number)))
                except ValueError:
                    pass
    coming = [d for d in days if d and today <= d <= today + timedelta(days=400)]
    if coming:
        return min(coming)
    ago = _IN_DAYS.search(t)
    return coming_day(f"{ago[1]} {'day' if ago[2] in ('day', plain('ημερ')) else 'week' if ago[2] in ('week', plain('εβδομαδ')) else 'month'}s", today) if ago else None


def from_words(words, today):
    """What a receipt or a mail says about a subscription: {"name", "price", "every", "trial"}, each "" if it isn't there. For the user to check."""
    t, service = plain(words), statement.known(words)
    prices = [p for p in (amount(a or b) for a, b in _PRICE.findall(t)) if p]
    trial = _last_day(words, today) if _TRIAL.search(t) else None
    return {"name": service[0] if service else "", "price": f"{prices[0]:.2f}" if prices else "", "every": "year" if _YEAR.search(t) else "month", "trial": trial.isoformat() if trial else ""}


def spoken_day(day, today):
    left = (day - today).days
    return "today" if left == 0 else "tomorrow" if left == 1 else f"on {day:%A}" if 1 < left < 7 else f"on {papers.spoken(day.isoformat(), today)}"


class Paying:
    """A row is something that is paid again and again (it has a price), or a trial (it has the day it ends), or both: a trial that is paid for afterwards."""

    def __init__(self, shelf, tell=lambda words: None, quiet=lambda: False, clock=time.time):
        self.shelf, self.store, self.tell, self.quiet, self.clock = shelf, shelf.store, tell, quiet, clock

    def today(self):
        return datetime.fromtimestamp(self.clock()).date()

    def rows(self):
        """Without what has stopped, the dearest first."""
        return sorted((r for r in self.shelf.rows() if not r["stopped"]), key=lambda r: -(monthly(r["price"], r["every"]) if r["price"] else 0))

    def called(self, name):
        name = re.sub(r"^(?:my|the) | (?:subscription|membership|trial|bill|account)$", "", name.strip().lower())
        return text.best_match(name, self.shelf.rows(), name=lambda r: r["name"])[0] if name else None

    def add(self, name, price=None, every="month", trial=None, kind="subscription", source="told", number=None, **more):
        """Something new, or what is new about something that I know."""
        name = re.sub(r"\s+", " ", name).strip()[:60]
        price = amount(price) if price not in (None, "") else None
        if not name or every not in PERIODS or kind not in KINDS or not (price or trial):
            raise CheddarError("I need its name, and what it costs or when the trial ends.")
        if price and price > 100_000:
            raise CheddarError("That price can't be right.")
        row = self.shelf.get(number) if number is not None else next((r for r in self.shelf.rows() if text.same_exact(r["name"], name)), None)
        new = {"name": name, "price": price, "every": every, "trial": trial.isoformat() if trial else "", "kind": kind, "stopped": False, **more}
        if row:
            if price and row["price"] and price > row["price"] and source == "told" and every == row["every"]:
                new["was"] = row["price"]
            self.shelf.change(row["id"], **{k: v for k, v in new.items() if v not in (None, "") or number is not None})
            return row["id"]
        if len(self.shelf.rows()) >= MOST:
            raise CheddarError("That's more than I can keep. Remove some first.")
        return self.shelf.add({"key": "", "was": None, "last": "", "sure": True, "said": [], "source": source, **new})

    def stop(self, number):
        """It was cancelled. What a file said about it isn't believed again until it's paid after that."""
        return self.shelf.change(number, stopped=True, trial="", until=self.today().isoformat())

    def remove(self, number):
        """That isn't one. If a file said so, it isn't brought up by the next file either."""
        row = self.shelf.get(number)
        if row and row["key"]:
            self.store.set_state("costs no", [*self.store.get_state("costs no", [])[-300:], row["key"]])
        self.shelf.remove(number)

    def take(self, data):
        """The file of a bank. Returns what to say about it. Nothing of the file is kept but what comes back."""
        found = statement.payments(data)
        back = [r for r in statement.regular(found) if r["key"] not in self.store.get_state("costs no", [])]
        rows, new, up = self.shelf.rows(), 0, []
        for r in back:
            row = next((o for o in rows if o["key"] == r["key"]), None) or next((o for o in rows if text.same_exact(o["name"], r["name"]) and not o["key"]), None)
            if row and row["stopped"] and r["last"] <= row.get("until", ""):
                continue
            if row:
                self.shelf.change(row["id"], **{**r, "name": row["name"], "kind": row["kind"], "was": r["was"] or (row["price"] if r["kind"] == "subscription" and row["price"] and r["price"] > row["price"] + 0.005 else row["was"]),
                                                "stopped": False, "trial": ""})
            else:
                self.shelf.add({**r, "trial": "", "stopped": False, "said": [], "source": "file"})
                new += 1
            if r["was"]:
                up.append(f"{r['name']} went up from {r['was']:.2f} to {r['price']:.2f}.")
        first, last = found[0].day.isoformat(), found[-1].day.isoformat()
        for row in rows:        # they were in an older file, and are missing in this one
            if row["key"] and not row["stopped"] and row["last"] < last and row["key"] not in [r["key"] for r in back] and row["last"] and row["last"] >= first:
                self.shelf.change(row["id"], stopped=True, until=last)
        n = len(back)
        return " ".join([f"I read {len(found)} payments and found {n} that {'comes' if n == 1 else 'come'} back" + (f", {new} of them new." if n and new < n else "."), *up])

    # -- in words ----------------------------------------------------------------------------------------------------------------

    def total(self, kind=None):
        return sum(monthly(r["price"], r["every"]) for r in self.rows() if r["price"] and not r["trial"] and kind in (None, r["kind"]))

    def in_words(self):
        rows = [r for r in self.rows() if r["price"] and not r["trial"]]
        subs, bills = ([r for r in rows if r["kind"] == k] for k in KINDS)
        trials = [r for r in self.rows() if r["trial"]]
        if not rows and not trials:
            return "I don't know yet. Give me a file from your bank on my Tools page, or tell me."
        out = []
        for some, word in ((subs, "subscription"), (bills, "bill")):
            if some:
                out.append(f"{len(some)} {word}{'s' * (len(some) != 1)}, about {self.rounded(sum(monthly(r['price'], r['every']) for r in some))} a month")
        said = (text.capitalize(" and ".join(out)) + ".") if out else ""
        if len(subs) > 1:
            said += f" The biggest is {subs[0]['name']}, {money(subs[0]['price'])} {EVERY[subs[0]['every']]}."
        if trials:
            said += " " + self.about(min(trials, key=lambda r: r["trial"]))
        return said.strip()

    @staticmethod
    def rounded(price):
        return money(round(price) if price >= 10 else round(price, 1))

    def about(self, row):
        """One of them in a sentence."""
        today = self.today()
        if row["stopped"]:
            return f"You stopped {row['name']}."
        costs = f"{money(row['price'])} {EVERY[row['every']]}" if row["price"] else ""
        if row["trial"]:
            day = date.fromisoformat(row["trial"])
            if day < today:
                return f"The {row['name']} trial has ended."
            return f"The {row['name']} trial ends {spoken_day(day, today)}" + (f", then it's {costs}." if costs else ".")
        due = self.next(row)
        return f"{row['name']} is {costs}" + (f", next {spoken_day(due, today)}." if due else ".")

    def next(self, row):
        """The day it is paid next, if I know when it was paid last."""
        return after(row["last"], row["every"], self.today()) if row["last"] and row["price"] else None

    # -- reminders ----------------------------------------------------------------------------------------------------------------

    def due(self):
        """[(row, what to remember that it was said, the sentence)]"""
        today, out = self.today(), []
        for r in self.shelf.rows():
            if r["stopped"]:
                continue
            if r["trial"]:
                left = (date.fromisoformat(r["trial"]) - today).days
                if 0 <= left <= TRIAL_DAYS:
                    step = f"trial {r['trial']} {'last' if left == 0 else 'first'}"
                    out.append((r, step, self.about(r) + " Cancel it if you don't want it."))
            elif r["price"] and r["every"] in ("half year", "year") and (day := self.next(r)) and (day - today).days <= RENEWAL_DAYS:
                out.append((r, f"renews {day}", f"{r['name']} renews {spoken_day(day, today)}, {money(r['price'])}."))
        return [(r, step, said) for r, step, said in out if step not in r["said"]]

    def step(self):
        if datetime.fromtimestamp(self.clock()).hour < 10 or self.quiet():
            return
        for row, step, said in self.due():
            self.shelf.change(row["id"], said=[*row["said"][-6:], step])
            self.tell(said)

    # -- receipts that I already have ------------------------------------------------------------------------------------------------

    def hints(self):
        """Subscriptions that the papers I keep speak of, and that I don't know yet: for the user to say yes or no."""
        no, out = self.store.get_state("costs papers", []), []
        for r in self.store.rows("SELECT id, title, about, words, day FROM papers ORDER BY at DESC LIMIT 300"):
            words = "\n".join((r["title"], r["about"], r["words"]))
            if r["id"] in no or not _NOW.search(plain(words)):
                continue
            found = from_words(words, date.fromisoformat(r["day"]) if r["day"] else self.today())
            found["name"] = found["name"] or text.capitalize(r["title"])
            if found["trial"] and found["trial"] < self.today().isoformat():
                found["trial"] = ""
            if (found["price"] or found["trial"]) and not any(text.same_exact(o["name"], found["name"]) for o in [*out, *self.shelf.rows()]):
                out.append({**found, "paper": r["id"], "last": r["day"]})
        return out[:10]

    def answered(self, paper):
        """The user said yes or no to what a paper says."""
        self.store.set_state("costs papers", [*self.store.get_state("costs papers", [])[-500:], paper])
