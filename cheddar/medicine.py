"""Reminds of medicine, and remembers what somebody said about it.

What was said and what a camera saw are kept apart. A camera can see that a box was picked up, never that something was swallowed, so nothing here
says that somebody took something unless they said so themselves. And nothing here ever says how much to take.
"""

import logging
import re
import threading
from datetime import datetime, timedelta

from . import CheddarError, text, when
from .store import GhostModeError
from .tools import Shelf

log = logging.getLogger("cheddar")

AGAIN = 20 * 60             # seconds after the first reminder
PHONE = 40 * 60             # ...then a message to the phone, and that's all
LATE = 3 * 3600             # so much later I still remind, if I wasn't running
AFTER_BOX = 180             # seconds after the box was moved, I ask
BEFORE = 45 * 60            # the box may have been moved so long before the time
EARLY = 2 * 3600            # so long before the time "I took it" is about the next one
OPEN = 6 * 3600             # so long after it, "I took it" is still about it
QUESTION = 600              # seconds in which "yes" is an answer
DAYS, KEEP = 14, 366        # days that are shown, and that are kept
MOST = 30

KIND = (r"(?:vitamins?|pills?|tablets?|capsules?|medicines?|medications?|medicaments?|meds|antibiotics?|supplements?|minerals?|probiotics?|"
        r"painkillers?|antihistamines?|contraceptives?|drops|syrup|inhaler|insulin|magnesium|calcium|iron|zinc|selenium|folic acid|omega(?: ?3)?|"
        r"fish oil|cod liver oil|creatine|melatonin|ibuprofen|paracetamol|aspirin|statins?|injections?|[a-z]+(?:cillin|mycin|prazole|sartan|statin|"
        r"olol|dipine|formin|thyroxine|setron|triptan|lukast|cetirizine|ratadine))")
MEDICINE = re.compile(rf"\b{KIND}\b")
ANY = re.compile(r"(?:pills?|tablets?|capsules?|medicines?|medications?|meds|it|them|that|this|those|these)")
NOT_ONE = re.compile(r"\b(?:bus|train|metro|tram|taxi|car|plane|dog|cat|kids?|children|son|daughter|shower|bath|nap|walk|break|rest|trash|rubbish|garbage|bins?|"
                     r"photos?|pictures?|notes?|class|classes|lessons?|course|exam|test|coffee|tea|lunch|dinner|breakfast|snack|seat|turn|look|care|"
                     r"time|day off|days off|holiday|vacation|call|calls|elevator|stairs|road|way|money|bike|selfie|part|place|it|them|that|this|him|her)\b")
_UNIT = r"(?:pills?|tablets?|capsules?|drops|puffs?|spoons?|spoonfuls?|teaspoons?|tablespoons?|sachets?|scoops?|units|mg|milligrams?|mcg|micrograms?|ml|millilit(?:er|re)s?|g|grams?|iu)"
_AMOUNT = re.compile(rf"(?:(?P<some>(?:{when.N}|half an?|one)(?: ?{_UNIT})?) (?:of )?)?(?:my |the |our |some )?(?P<name>.+)")
_TIME = rf"\b{when.CLOCK}(?!\w)"
_TIMES = rf"{_TIME}(?:(?:,? and |, )(?:at )?{_TIME})*"
_AT = re.compile(rf"\b(?:at|around) (?P<at>{_TIMES})")
_OFTEN = re.compile(rf",? ?\b(?:{when.SOME_DAYS}|(?:once|twice|{when.N} times) (?:a|per) day|(?:in the|every) (?:morning|evening)s?(?: and (?:the )?evenings?)?|"
                    r"(?:with|after|before) (?:breakfast|lunch|dinner|food|bed|meals|sleep)|before (?:i go to )?(?:bed|sleep)|at (?:night|bedtime))\b")


def is_medicine(name):
    return bool(MEDICINE.search(name.lower()))


def understand(words):
    """What is taken when: {'name', 'amount', 'times': ["09:00"], 'days': [0..6] or [], 'often': was it said that it comes back?} from "two pills
    every day at 8 and 20", or None if that can't be a medicine."""
    at, often = _AT.search(words), _OFTEN.findall(words)
    rest = _OFTEN.sub("", words[:at.start()] + " " + words[at.end():] if at else words)
    rest = re.sub(r"\s+", " ", rest).strip(" ,")
    found = _AMOUNT.fullmatch(rest)
    if not found or NOT_ONE.search(found["name"]) or len(found["name"]) > 60:
        return None
    said = " ".join(often)
    part = next((p for p in ("morning", "evening", "afternoon", "night") if p in said), "")
    times = sorted({t for c in re.split(r",? and (?:at )?|, (?:at )?", at["at"]) if (t := when.usual(c, part))}) if at else []
    return {"name": found["name"], "amount": "" if found["some"] in (None, "a", "an", "one") else found["some"], "times": times, "days": when.days_of(said), "often": bool(often) or len(times) > 1}


def spoken(times):
    return text.join([text.clock(datetime.strptime(t, "%H:%M")) for t in times])


class Medicine:
    """`say(words)` speaks by itself. `alert(words)` sends it to the phone. `away()`: would nobody hear me here?"""

    def __init__(self, store, say, alert, away=lambda: False, clock=None):
        self.store, self.say, self.alert, self.away = store, say, alert, away
        self.clock = clock or (lambda: datetime.now().timestamp())
        self.shelf, self.taken = Shelf(store, "medicine"), Shelf(store, "medicine taken")
        self.lock = threading.RLock()
        self.doses = {}             # (medicine, day, time): what is known about it, also while ghost mode keeps it from being written down
        self.question = 0.0, []     # (when, keys) of what I asked about last, as far as nobody answered
        self.reminded = 0.0, []     # the same for the last reminder: what "it" is
        self.read = False
        self.stopping, self.thread = threading.Event(), None

    # -- what is taken when -----------------------------------------------------------------------------------------------

    def rows(self, who=None):
        return [m for m in reversed(self.shelf.rows()) if who is None or m["who"] == who]

    def named(self, name, who):
        """Those that are meant by "my pills", "it" or "vitamin D"."""
        mine, name = self.rows(who), text.strip_article(name.lower())
        exact = [m for m in mine if text.same_exact(name, m["name"])]
        if exact or not name:
            return exact or mine
        meant = [m for m in mine if text.match_strength(name, m["name"]) == text.STRONG or text.coverage(name, m["name"]) == 1]
        return meant or (mine if ANY.fullmatch(name) else [])

    def add(self, name, times, amount="", days=(), who="", thing=""):
        """Returns what to say."""
        with self.lock:
            now = self.clock()
            row = next((m for m in self.rows(who) if text.same_exact(m["name"], name)), None)
            if row:
                self.shelf.change(row["id"], times=times, amount=amount or row["amount"], days=list(days), since=now)
            elif len(self.rows()) >= MOST:
                raise CheddarError(f"I can remember {MOST} medicines at most. Remove one on my Tools page first.")
            else:
                self.shelf.add({"name": name, "amount": amount, "times": times, "days": list(days), "who": who, "thing": thing, "since": now})
        return f"Okay, I'll remind you at {spoken(times)}."

    def remove(self, number):
        """With what was said about it."""
        with self.lock:
            for r in self.taken.rows():
                if r["medicine"] == number:
                    self.taken.remove(r["id"])
            self.doses = {k: d for k, d in self.doses.items() if k[0] != number}
            return self.shelf.remove(number)

    def forget(self):
        with self.lock:
            self.doses, self.question, self.reminded = {}, (0.0, []), (0.0, [])
            self.shelf.remove()
            self.taken.remove()

    # -- each time that something is due -------------------------------------------------------------------------------------

    def _load(self):
        """What was written down in the last days, so that a restart asks nothing twice."""
        self.read = True
        oldest = (datetime.fromtimestamp(self.clock()) - timedelta(days=KEEP)).date().isoformat()
        for r in self.taken.rows():
            if r["day"] < oldest:
                self.taken.remove(r["id"])
            else:
                self.doses[r["medicine"], r["day"], r["time"]] = r
        for m in self.rows():       # the days on which I wasn't running
            for back in range(DAYS, 0, -1):
                self._of_day(m, self._day(back))

    def _day(self, back=0):
        return (datetime.fromtimestamp(self.clock()) - timedelta(days=back)).date()

    def _of_day(self, m, day):
        """The doses of one day, made if they aren't there yet."""
        out = []
        for t in m["times"] if not m["days"] or day.weekday() in m["days"] else ():
            key, due = (m["id"], day.isoformat(), t), datetime.combine(day, datetime.strptime(t, "%H:%M").time()).timestamp()
            if key not in self.doses and due < m["since"]:
                continue
            out.append(self.doses.setdefault(key, self._dose(*key, due)))
        return out + [d for k, d in self.doses.items() if k[:2] == (m["id"], day.isoformat()) and d["how"] and d not in out]    # and at other times

    @staticmethod
    def _dose(medicine, day, time, due):
        return {"medicine": medicine, "day": day, "time": time, "due": due, "how": "", "said": 0.0, "asked": 0, "asked_at": 0.0}

    def _keep(self, dose, **changes):
        """In ghost mode it is only known until the program ends, or ghost mode does."""
        dose.update(changes)
        try:
            if "id" in dose:
                self.taken.change(dose["id"], **{k: v for k, v in dose.items() if k not in ("id", "picture", "at", "unsaved")})
            else:
                dose["id"] = self.taken.add({k: v for k, v in dose.items() if k != "unsaved"})
            dose.pop("unsaved", None)
        except GhostModeError:
            dose["unsaved"] = True

    def seen(self, m, start, end):
        """(when, who) the box or bottle was last picked up or put down, or None."""
        names = {n for n in (m["thing"], m["name"]) if n}
        for e in self.store.events(80):
            if e["kind"] in ("gone", "moved", "appeared") and start <= e["at"] <= end and any(text.same_exact(e["name"], n) for n in names):
                return e["at"], e["who"] or "someone"
        return None

    def tick(self):
        """Remind of what is due. All that is due at one time is said in one sentence."""
        with self.lock:
            if not self.read:
                self._load()
            now, first, ask, last = self.clock(), [], [], []
            for m in self.rows():
                for dose in self._of_day(m, self._day(1)) + self._of_day(m, self._day()):
                    if dose.get("unsaved") and not self.store.ghost:
                        self._keep(dose)
                    if dose["how"] or not 0 <= now - dose["due"] <= LATE + PHONE or dose["asked"] >= 3:
                        continue
                    if not dose["asked"]:
                        if now - dose["due"] <= LATE:
                            handled = self.seen(m, dose["due"] - BEFORE, now)
                            (ask if handled else first).append((m, dose))
                        continue
                    since = now - dose["asked_at"]
                    if dose["asked"] == 1:
                        handled = self.seen(m, dose["asked_at"], now)
                        if since >= AGAIN or handled and now - handled[0] >= AFTER_BOX:
                            ask.append((m, dose))
                    elif since >= PHONE - AGAIN:
                        last.append((m, dose))
            for m, dose in first + ask + last:
                self._keep(dose, asked=max(dose["asked"] + 1, 2 if (m, dose) in ask else 1), asked_at=now)
            if ask or first:
                self.reminded = now, [(d["medicine"], d["day"], d["time"]) for _, d in ask or first]
                self.question = self.reminded if ask else self.question
        for due, words in ((first, "Time for {}."), (ask, "Did you take {}?")):
            for who in sorted({m["who"] for m, _ in due}):
                said = words.format(text.join([self.called(m) for m, _ in due if m["who"] == who]))
                self._tell(f"{who}, {said[:1].lower()}{said[1:]}" if who else said)
        if last:
            self.alert(f"I don't know whether {text.join([self._owned(m) for m, _ in last])} {'was' if len(last) == 1 else 'were'} taken. Nobody said.")

    def _tell(self, words):
        if self.away():
            self.alert(words)
        else:
            self.say(words)

    @staticmethod
    def called(m):
        """"your two pills", "your vitamin D"."""
        some = m["amount"]
        return f"your {some}{' of' if re.search(_UNIT + '$', some) else ''} {m['name']}" if some else f"your {m['name']}"

    @staticmethod
    def _owned(m):
        return f"{m['who']}'s {m['name']}" if m["who"] else f"your {m['name']}"

    # -- what they say about it --------------------------------------------------------------------------------------------------

    def _open(self, who, name="", asked=False):
        """The doses that "I took it" can be about: those I asked about, or are due and unanswered, or else the next one if it is due soon."""
        now = self.clock()
        meant = self.named(name, who) if name else self.rows(who)
        at, keys = self.question if self.asking else (0.0, []) if asked else self.reminded
        if now - at < OPEN and (asked or not name or ANY.fullmatch(name)):
            doses = [self.doses[k] for k in keys if k in self.doses and k[0] in {m["id"] for m in meant} and not self.doses[k]["how"]]
            if doses:
                return doses
        if asked:
            return []
        near = [d for m in meant for d in self._of_day(m, self._day(1)) + self._of_day(m, self._day()) + self._of_day(m, self._day(-1)) if not d["how"]]
        due = [d for d in near if 0 <= now - d["due"] < OPEN]
        soon = [d for d in near if 0 < d["due"] - now < EARLY]
        both = due or soon
        if name and not ANY.fullmatch(name):
            return both[-1:] if len(meant) == 1 else both
        newest = max((d["due"] for d in both), default=0) if due else min((d["due"] for d in both), default=0)
        return [d for d in both if d["due"] == newest]

    def answer(self, who, how, name="", asked=False):
        """`how`: "taken" or "skipped". Returns what to say, or None if there is nothing it can be about."""
        with self.lock:
            if not self.read:
                self._load()
            doses = self._open(who, name, asked)
            if not doses and how == "skipped" and name and not asked:
                doses = [d for m in self.named(name, who) for d in self._of_day(m, self._day()) if not d["how"] and d["due"] > self.clock()][:1]
            for dose in doses:
                self._keep(dose, how=how, said=self.clock())
            if doses:
                self._answered(doses)
                return "Noted." if how == "taken" else "Okay, skipped."
            meant = self.named(name, who) if name else []
            if asked or ANY.fullmatch(name) and (len(meant) > 1 or not self.lately):
                return None
            if how == "skipped" or not meant or any(d["how"] and 0 <= self.clock() - d["said"] < OPEN for m in meant for d in self._of_day(m, self._day())):
                return self.today(who, name) or None
            now = datetime.fromtimestamp(self.clock())
            for m in meant:     # at another time than usual
                key = m["id"], now.date().isoformat(), now.strftime("%H:%M")
                self.doses[key] = self._dose(*key, self.clock())
                self._keep(self.doses[key], how=how, said=self.clock())
            return "Noted."

    def _answered(self, doses):
        done = [(d["medicine"], d["day"], d["time"]) for d in doses]
        self.question = self.question[0], [k for k in self.question[1] if k not in done]

    def not_yet(self, who):
        """They said no: I ask once more later."""
        with self.lock:
            doses = self._open(who, asked=True)
            for dose in doses:
                self._keep(dose, asked=1, asked_at=self.clock())
            self._answered(doses)
        return "Okay, I'll ask again in 20 minutes." if doses else None

    def about(self, dose, m):
        """One dose in words. What was said, or else what was seen."""
        clock = lambda t: text.clock(datetime.fromtimestamp(t))
        if dose["how"]:
            then = f"at {clock(dose['said'])}" if dose["said"] - dose["due"] < 86400 else "afterwards"
            return f"you said {'yes' if dose['how'] == 'taken' else 'you skipped it'} {then}"
        if dose["due"] > self.clock():
            return f"it's due at {spoken([dose['time']])}"
        handled = self.seen(m, dose["due"] - BEFORE, dose["due"] + OPEN)
        if handled:
            at, who = handled
            owner = self.store.get_state("owner", "")
            person = "you" if who and text.same_exact(who, m["who"] or owner or "?") else "somebody"
            return f"I saw {person} with it at {clock(at)}, but you didn't say"
        return f"you didn't say about {spoken([dose['time']])}"

    def today(self, who, name):
        """The answer to "did I take it today?"."""
        with self.lock:
            if not self.read:
                self._load()
            meant, now = self.named(name, who), self.clock()
            out = []
            for m in meant:
                doses = self._of_day(m, self._day())
                if datetime.fromtimestamp(now).hour < 4:
                    doses = [d for d in self._of_day(m, self._day(1)) if now - d["due"] < OPEN] + [d for d in doses if d["how"] or d["due"] <= now]
                told = [d for d in doses if d["due"] <= now or d["how"]] or doses[:1]
                words = text.join([self.about(d, m) for d in told]) or "it isn't due today"
                out.append(f"{text.capitalize(m['name'])}: {words}." if len(meant) > 1 else f"{text.capitalize(words)}.")
        return " ".join(out)

    @property
    def asking(self):
        """Is "yes" an answer to what I asked?"""
        return bool(self.question[1]) and self.clock() - self.question[0] < QUESTION

    @property
    def lately(self):
        """Was any of it about medicine in the last hours?"""
        return self.asking or any(self.clock() - max(d["said"], d["asked_at"]) < EARLY for d in list(self.doses.values()))

    def mark(self, medicine, day, time, how):
        """From the page. `how` can also be "" for not known."""
        with self.lock:
            if not self.read:
                self._load()
            dose = self.doses.get((medicine, day, time))
            if not dose:
                raise CheddarError("I don't have that any more.")
            self._keep(dose, how=how, said=self.clock() if how else 0.0)

    def history(self, m):
        """[{'day', 'time', 'how', 'words'}] of the last days, the newest first, up to what is due today."""
        with self.lock:
            if not self.read:
                self._load()
            self._of_day(m, self._day())
            oldest = self._day(DAYS).isoformat()
            mine = [d for k, d in self.doses.items() if k[0] == m["id"] and d["day"] >= oldest and (d["how"] or d["due"] <= self.clock() or d["day"] == self._day().isoformat())]
            return [{"day": d["day"], "time": d["time"], "how": d["how"], "words": text.capitalize(self.about(d, m))} for d in sorted(mine, key=lambda d: -d["due"])]

    # -- running ------------------------------------------------------------------------------------------------------------------------

    def start(self):
        self.thread = threading.Thread(target=self._run, name="medicine", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        while not self.stopping.wait(15):
            try:
                self.tick()
            except Exception:
                log.exception("the medicine reminders had a problem")
                self.stopping.wait(60)
