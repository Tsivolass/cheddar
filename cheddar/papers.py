"""Paper memory: receipts, warranties, letters and bills that somebody held up to a camera, or took a photo of with a phone.

The words are read on this computer. With a Claude key Claude also looks at the picture, to tell what the paper is about and until when it counts;
without one, dates and the total are found by simple rules. The picture is kept in the memory like any other, and never sent to a friend.
"""

import logging
import re
import threading
import time
from calendar import monthrange
from datetime import date, datetime, timedelta

from . import CheddarError, greek, reading, text
from .camera import encode_jpeg

log = logging.getLogger("cheddar")


def _rule(pattern):
    """The rules are matched with `reading.plain` words, so the Greek in them has to be plain too."""
    return re.compile(re.sub(r"[\u0370-\u03ff]+", lambda m: reading.plain(m[0]), pattern))


KINDS = ("receipt", "warranty", "letter", "bill", "ticket", "other")
BEFORE = {"until": 21, "deadline": 4}       # days ahead that I say something, and again on the last but one
MONTH = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
MONTH_EL = [reading.plain(m) for m in ("ιαν", "φεβ", "μαρ", "απρ", "μαι", "ιουν", "ιουλ", "αυγ", "σεπ", "οκτ", "νοε", "δεκ")]
_DATE = _rule(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b|\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})\b|\b(\d{1,2})(?:st|nd|rd|th|η|ης)? ([^\W\d_]{3,12})\.? (\d{4})\b")
_TOTAL = _rule(r"(?:\btotal\b|amount due|συνολο|πληρωτεο|πληρωμη|αξια)[^\d\n]{0,25}(\d{1,6}(?:[.,]\d{3})*[.,]\d{2})")
_LASTS = _rule(r"(\d{1,2}|two|three|five|ενα|δυο|τρια|πεντε)[ -]*(year|yr|month|ετη|ετος|ετων|χρονια|μηνες|μηνων)")
_WARRANTY = _rule(r"warrant|guarantee|εγγυησ")
_DUE = _rule(r"(?:due|pay by|payable by|deadline|no later than|until|ληξη|εως|μεχρι|προθεσμια)[^\d\n]{0,30}")
_COUNT = {reading.plain(w): n for w, n in {"two": 2, "three": 3, "five": 5, "ενα": 1, "δυο": 2, "τρια": 3, "πεντε": 5}.items()}
_RECEIPT, _SUM = _rule(r"receipt|αποδειξη|invoice|τιμολογιο"), _rule("συνολο")


def _day(match):
    y, m, d, d2, m2, y2, d3, name, y3 = match.groups()
    try:
        if y:
            return date(int(y), int(m), int(d))
        if d2:
            return date(int(y2) + (2000 if len(y2) == 2 else 0), int(m2), int(d2))
        name = reading.plain(name)
        month = next((n % 12 + 1 for n, short in enumerate(MONTH + MONTH_EL) if name.startswith(short)), 0)
        return date(int(y3), month, int(d3))
    except ValueError:
        return None


def later(day, months):
    year, month = divmod(day.month - 1 + months, 12)
    return date(day.year + year, month + 1, min(day.day, monthrange(day.year + year, month + 1)[1]))


def by_rules(words):
    """What simple rules find in the words of a paper."""
    t = reading.plain(words)
    days = [d for d in map(_day, _DATE.finditer(t)) if d and 2000 <= d.year <= date.today().year + 30]
    past = [d for d in days if d <= date.today()]
    day = past[0] if past else None
    out = {"kind": "other", "title": "", "about": "", "day": day.isoformat() if day else "", "until": "", "deadline": "", "price": "", "todo": ""}
    total = _TOTAL.findall(t)
    if total:
        out["price"] = total[-1] + (" euros" if "€" in words or "eur" in t or _SUM.search(t) else "")
    if _WARRANTY.search(t):
        out["kind"] = "warranty"
        lasts = _LASTS.search(t)
        if lasts and day:
            n = int(lasts[1]) if lasts[1].isdigit() else _COUNT[lasts[1]]
            out["until"] = later(day, n * (1 if lasts[2].startswith(("month", reading.plain("μην"))) else 12)).isoformat()
    elif total or _RECEIPT.search(t):
        out["kind"] = "receipt"
    due = _DUE.search(t)
    found = due and _DATE.match(t[due.end():].lstrip())
    if found and _day(found):
        out["until" if out["kind"] == "warranty" else "deadline"] = _day(found).isoformat()
        out["kind"] = "bill" if out["kind"] == "receipt" else out["kind"]
    first = next((line.strip() for line in words.split("\n") if len(re.findall(r"[^\W\d_]", line)) >= 4), "")
    out["title"] = f"{out['kind'] if out['kind'] != 'other' else 'paper'}{' from ' + first[:40] if first else ''}"
    return out


def spoken(day, today=None):
    """"3 May", with the year if it isn't this one."""
    d = date.fromisoformat(day)
    return f"{d.day} {d:%B}" + (f" {d.year}" if d.year != (today or date.today()).year else "")


def _iso(value):
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        return ""


class Papers:
    def __init__(self, store, brain=None, tell=lambda words: None, quiet=lambda: False, read=None):
        self.store, self.brain, self.tell, self.quiet = store, brain, tell, quiet
        self.read = read or (lambda frame: reading.reader().text(frame, 1920))
        self.also = []          # functions that give one more reminder, or ""
        self.stopping, self.thread = threading.Event(), None

    # -- keeping -------------------------------------------------------------------------------------------------------

    def keep(self, frames, about="", kind=""):
        """Remember a paper from a few pictures of it. `about`: what they said it's for. Returns what to say."""
        words = max((self.read(f) for f in frames), key=len, default="")
        found, seen = by_rules(words), False
        if self.brain and self.brain.available:
            try:
                answer = self.brain.paper(frames[:3], date.today().isoformat())
                if answer.pop("readable", True):
                    found, seen = {**found, **{k: v for k, v in answer.items() if v}}, True
            except CheddarError as error:
                log.info("Claude didn't look at the paper: %s", error)
        if not seen and len(re.findall(r"\w{2,}", words)) < 4:
            raise CheddarError("I can't read it. Hold it closer to the camera, flat and well lit, or take a photo with your phone on my Records page.")
        kind = kind if kind in KINDS else found["kind"] if found["kind"] in KINDS else "other"
        days = {k: _iso(found[k]) for k in ("day", "until", "deadline")}
        title = (f"{kind if kind != 'other' else 'paper'} for {about}" if about else found["title"] or kind)[:80]
        about = ", ".join(x for x in (about, found["about"], found["todo"]) if x)[:300]
        self.put(frames, kind, title, about, words, days, found["price"])
        said = f"Got it: {text.strip_article(title)}."
        if days["until"]:
            said += f" It's good until {spoken(days['until'])}." if days["until"] >= date.today().isoformat() else f" It ran out on {spoken(days['until'])}."
        elif days["deadline"]:
            said += f" {text.capitalize(found['todo'] or 'due')} by {spoken(days['deadline'])}. I'll remind you."
        return said

    def put(self, frames, kind, title, about, words, days, price=""):
        """Into the memory, with the sharpest picture. `days`: {"day", "until", "deadline"}, each like "2026-05-03" or ""."""
        best = max(frames, key=lambda f: f.shape[0] * f.shape[1])
        with self.store.lock:
            file = self.store.save_paper(encode_jpeg(best, 88))
            return self.store.put("INSERT INTO papers (kind, title, about, words, day, until, deadline, price, picture, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                  kind, title, about, words[:8000], days["day"], days["until"], days["deadline"], price[:30], file, time.time()).lastrowid

    # -- finding -------------------------------------------------------------------------------------------------------------

    def find(self, name, kinds=()):
        """Papers about something, the best match first."""
        wanted = [w for w in reading.plain(name).split() if len(w) > 1 and w not in ("the", "for", "my", "from", "of", "to", "and")]
        if not wanted:
            return []
        scored = []
        for r in self.store.rows("SELECT * FROM papers ORDER BY at DESC"):
            named = f"{r['title']} {r['about']}"
            top, all_ = reading.plain(f"{named} {greek.latin(named)}"), reading.plain(r["words"])       # "the DEI bill" is the one from ΔΕΗ
            has = lambda w, t: re.search(rf"\b{re.escape(w[:-1] if len(w) > 4 and w.endswith('s') else w)}", t) is not None
            score = sum(2 if has(w, top) else 1 if has(w, all_) else 0 for w in wanted) / (2 * len(wanted))
            if score >= 0.5:
                scored.append((score + (0.3 if r["kind"] in kinds else 0), r))
        return [r for _, r in sorted(scored, key=lambda x: -x[0])]

    def warranty(self, name):
        """(what to say about the warranty of something, the paper) or (None, None)."""
        rows = self.find(name, ("warranty",))
        row = next((r for r in rows if r["until"]), None)
        today = date.today().isoformat()
        if row:
            return (f"Yes, until {spoken(row['until'])}." if row["until"] >= today else f"No, it ran out on {spoken(row['until'])}."), row
        row = next((r for r in rows if r["day"] and r["kind"] in ("receipt", "warranty")), None)
        if row:     # the law in Greece and the EU: two years for things bought new from a shop
            end = later(date.fromisoformat(row["day"]), 24).isoformat()
            return (f"You bought it on {spoken(row['day'])}, so the two years by law {'run' if end >= today else 'ran'} until {spoken(end)}. "
                    "The paper itself doesn't say."), row
        return ("I have a paper about it, but it doesn't say until when.", rows[0]) if rows else (None, None)

    def remove(self, number):
        self.store.drop("DELETE FROM papers WHERE id = ?", number)
        self.store._sweep()

    # -- what is open --------------------------------------------------------------------------------------------------------------

    def open(self):
        """Papers with something still to pay or to answer, the most urgent first."""
        return self.store.rows("SELECT * FROM papers WHERE deadline != '' ORDER BY deadline")

    def settle(self, number, done=True):
        """It was paid or answered, so its deadline doesn't count any more. False puts it back."""
        self.store.drop("UPDATE papers SET done = deadline, deadline = '' WHERE id = ? AND deadline != ''" if done else
                        "UPDATE papers SET deadline = done, done = '' WHERE id = ? AND done != ''", number)

    # -- deadlines -------------------------------------------------------------------------------------------------------------------

    def due(self, today=None):
        """What has to be said today, once for each paper and time: [(words, key)]"""
        today, out, said = today or date.today(), [], self.store.get_state("papers said", [])
        for r in self.store.rows("SELECT * FROM papers WHERE until != '' OR deadline != ''"):
            for field, ahead in BEFORE.items():
                if not r[field]:
                    continue
                left = (date.fromisoformat(r[field]) - today).days
                step = "last" if 0 <= left <= 1 else "first" if 1 < left <= ahead else ""
                if step == "first" and field == "until" and datetime.fromtimestamp(r["at"]).date() >= today - timedelta(days=2):
                    continue        # they have just shown it to me
                key = f"{r['id']} {field} {step}"
                if step and key not in said:
                    when = {0: "today", 1: "tomorrow"}.get(left, f"in {left} days")
                    title = text.strip_article(r["title"])
                    what = f"The {re.sub(r'^warranty for ', 'warranty on your ', title)} runs out {when}." if field == "until" else f"Your {title} is due {when}."
                    out.append((what, key))
        return out

    def tick(self, now=None):
        now = now or datetime.now()
        if self.store.ghost or now.hour < 9 or self.quiet():
            return
        for words, key in self.due(now.date()):
            self.store.set_state("papers said", [*self.store.get_state("papers said", [])[-200:], key])
            self.tell(words)
        for words in filter(None, [more() for more in self.also]):
            self.tell(words)

    def start(self):
        self.thread = threading.Thread(target=self._run, name="papers", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        self.stopping.wait(60)
        while not self.stopping.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("looking for deadlines failed")
            self.stopping.wait(600)
