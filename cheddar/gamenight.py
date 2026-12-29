"""A game night with a friend: both Cheddars look for an evening that is free, ask the other person, write it down, and start it when it's time.

Over the link go only the evenings that are free from beginning to end, never what is on the others. All moments go as seconds since 1970, so
different time zones don't matter. What the friend's Cheddar sends is checked and only shown.
"""

import logging
import re
import secrets
import threading
import time
from datetime import datetime, timedelta

from . import CheddarError, atdesk, pc, text
from .commands import normalise
from .link import TooOld, clean
from .store import GhostModeError
from .tools import Shelf

log = logging.getLogger("cheddar")

EVERY = 30
BEGIN, END = (19, 0), (23, 30)      # an evening
AT = "21:00"            # when to play, unless somebody chose something else
DAYS = 14
LONG = 2 * 3600         # seconds that both have to have in common
BEFORE = 2 * 3600       # seconds before it to look whether the game needs an update
LATE = 1800             # seconds after the beginning in which I still offer to start it
OVER = 4 * 3600         # seconds after the beginning until it's forgotten
AGAIN = 4 * 3600        # seconds until I ask once more, if nobody answered
A_DAY = 6               # questions from one friend
LET_THEM = 8            # seconds: who planned it calls first
DOWNLOADS = "steam://open/downloads"


# -- time -----------------------------------------------------------------------------------------------------------------------------------------


def said_when(at, now):
    """"tomorrow at 9:00 PM", "on Friday at 9:00 PM", "on Friday 9 January at 9:00 PM"."""
    then, today = datetime.fromtimestamp(at), datetime.fromtimestamp(now).date()
    away = (then.date() - today).days
    day = {0: "today", 1: "tomorrow"}.get(away) or f"on {then:%A}" + ("" if 0 < away < 7 else f" {then.day} {then:%B}")
    return f"{day} at {text.clock(then)}"


def common(mine, theirs, least=LONG):
    """What two lists of (start, end) have in common, if it's long enough."""
    return sorted((max(a, c), min(b, d)) for a, b in mine for c, d in theirs if min(b, d) - max(a, c) >= least)


def spans(value, now):
    """The free evenings that another Cheddar sent, checked, or None if that isn't what it is."""
    if not isinstance(value, list) or len(value) > 40:
        return None
    good = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
    out = [(float(a), float(b)) for a, b in (v for v in value if isinstance(v, list) and len(v) == 2 and all(map(good, v)))]
    return [(a, b) for a, b in out if now - 86400 < a < b < now + (DAYS + 2) * 86400 and b - a < 86400]


# -- Steam -----------------------------------------------------------------------------------------------------------------------------------------------


def steam_needs(game, manifests=None):
    """(name, bytes that are still to be fetched) if Steam has to update this game first, else None. The bytes are 0 if it doesn't say."""
    rows = []
    for words in manifests if manifests is not None else pc.steam_manifests():
        get = lambda key, words=words: (re.search(rf'"{key}"\s+"([^"]*)"', words, re.I) or ("", ""))[1]
        if get("name") and get("StateFlags").isdigit():
            rows.append((get("name"), int(get("StateFlags")), *(int(v) if v.isdigit() else 0 for v in (get("BytesToDownload"), get("BytesDownloaded")))))
    found = pc.closest(game, rows, lambda r: r[0], least=0.75)[0] if game else None
    if not found:
        return None
    name, flags, wanted, have = found
    left = max(0, wanted - have)
    return (name, left) if left or flags & 2 or not flags & 4 else None      # 2: needs an update. 4: all there


def said_size(size):
    return f"{size / (1 << 30):.1f} GB".replace(".0 GB", " GB") if size >= 1 << 30 else f"{max(1, round(size / (1 << 20)))} MB"


class GameNight:
    """`offer(question, yes, no, raw)` asks something aloud, and returns False if this is a bad moment. `aloud(words)` also speaks during a game."""

    def __init__(self, a, kit, offer, aloud, clock=time.time, needs=steam_needs, let_them=LET_THEM):
        self.a, self.kit, self.offer, self.aloud, self.clock, self.needs, self.let_them = a, kit, offer, aloud, clock, needs, let_them
        self.store, self.shelf = a.store, Shelf(a.store, "game night")
        self.lock = threading.RLock()
        self.asked_today = {}       # {friend id: when they asked}
        self.stopping, self.soon, self.thread = threading.Event(), threading.Event(), None
        if a.friends:
            a.friends.link.parts["evenings"] = self._heard

    @property
    def link(self):
        return self.a.friends.link

    # -- which evenings are free ----------------------------------------------------------------------------------------------------------------------

    @property
    def at(self):
        return self.store.get_state("game night at", AT)

    def evenings(self):
        """[(start, end)] of the coming evenings without anything on them, or None without a calendar that I can read."""
        agenda, now = self.a.agenda, self.clock()
        if not agenda or not agenda.link or agenda.problem and not agenda.online:
            return None
        out, today = [], datetime.fromtimestamp(now).replace(second=0, microsecond=0)
        for n in range(DAYS):
            day = today + timedelta(days=n)
            start, end = (day.replace(hour=h, minute=m).timestamp() for h, m in (BEGIN, END))
            # A birthday lasts all day and leaves the evening free. A journey of several days doesn't.
            if start > now and not any(not e["all_day"] or e["end"] - e["start"] > 1.5 * 86400 for e in agenda.between(start, end)):
                out.append((start, end))
        return out

    def _allowed(self, friend):
        if self.store.ghost:
            raise GhostModeError
        if not friend["share"]["together"]:
            raise CheddarError(f"For that, switch on Do things together for {friend['name']} first. It's on the Settings page, under Friends.")

    def _ask_theirs(self, friend, what, within=6):
        try:
            status, answer = self.link.near(friend["id"], {"do": "evenings", **what}, within)
        except TooOld:
            raise CheddarError(f"{friend['name']} needs a newer Cheddar.") from None
        if status == "not_shared":
            raise CheddarError(f"{friend['name']} has to switch on Do things together for you first. It's on their Settings page, under Friends.")
        return status, answer

    def look(self, friend):
        """([(start, end)] when both can, a sentence about a calendar that is missing or "")."""
        self._allowed(friend)
        status, answer = self._ask_theirs(friend, {"step": "free"})
        theirs = spans(answer.get("free"), self.clock()) if status == "answered" else None
        mine = self.evenings()
        if mine is None and theirs is None:
            raise CheddarError(f"Neither of us has a calendar to look at. Say a day, for example: plan a game night with {friend['name']} on Friday at 9.")
        if theirs is None:
            return mine, f"{friend['name']}'s Cheddar has no calendar, so I only know when you are free."
        if mine is None:
            return theirs, f"You haven't connected a calendar, so I only know when {friend['name']} is free."
        return common(mine, theirs), ""

    def moment(self, slot):
        """When to begin on such an evening."""
        hour, minute = map(int, self.at.split(":"))
        wanted = datetime.fromtimestamp(slot[0]).replace(hour=hour, minute=minute).timestamp()
        return min(max(wanted, slot[0]), slot[1] - LONG)

    # -- planning one, on my side ----------------------------------------------------------------------------------------------------------------------------

    def both_free(self, friend):
        slots, missing = self.look(friend)
        if not slots:
            return f"You have no evening in common in the next {DAYS} days."
        days = text.join(said_when(s, self.clock()).rsplit(" at ", 1)[0].removeprefix("on ") for s, _ in slots[:4])
        return f"{missing} {text.capitalize(days)}.".strip() if missing else f"You're both free {days if days.startswith(('today', 'tomorrow')) else 'on ' + days}."

    def plan(self, friend, game="", at=None):
        """Suggest an evening, or ask the friend about the one that was named. Returns a sentence or a Reply that waits for a yes."""
        there = self.next(friend["id"])
        if there and there["state"] == "yes":
            raise CheddarError(f"{self.title(there)} is planned already, {said_when(there['when'], self.clock())}. You can cancel the game night first.")
        if at is not None:
            if not self.clock() < at < self.clock() + 60 * 86400:
                raise CheddarError("I can plan up to two months ahead.")
            self._allowed(friend)
            return self.propose(friend, game, at)
        slots, missing = self.look(friend)
        if not slots:
            return f"You have no evening in common in the next {DAYS} days. Say a day yourself, and I ask {friend['name']}."
        return self._suggest(friend, game, [self.moment(s) for s in slots[:3]], missing)

    def _suggest(self, friend, game, moments, first):
        when, rest = said_when(moments[0], self.clock()), moments[1:]

        def no():
            return self._suggest(friend, game, rest, "") if rest else f"Okay. Say a day yourself, for example: plan a game night with {friend['name']} on Friday at 9."

        def raw(said):
            if not re.fullmatch(r"(?:stop|cancel|never mind|forget it|no game night)(?: it)?", normalise(said)):
                return None
            self.a.pending = None
            return "Okay."
        return atdesk.ask(self.a, f"{first} {text.capitalize(when)}? Then I ask {friend['name']}.".strip(), lambda: self.propose(friend, game, moments[0]), no, raw=raw)

    def propose(self, friend, game, at):
        """Send the question to the friend. Returns what to say."""
        row = {"key": secrets.token_hex(16), "friend": friend["id"], "name": friend["name"], "game": game[:40], "when": at, "mine": True, "state": "asked", "entry": "", "send": None, "ready": False,
               "begun": False}
        status, _ = self._ask_theirs(friend, {"step": "ask", "key": row["key"], "game": row["game"], "at": at})
        if status != "answered":
            raise CheddarError(f"{friend['name']}'s Cheddar didn't take the question.")
        with self.lock:
            for old in self._open(friend["id"]):
                self.shelf.remove(old["id"])
            self.shelf.add(row)
        return f"I asked {friend['name']}. I'll tell you the answer."

    # -- the plans ------------------------------------------------------------------------------------------------------------------------------------------------

    def rows(self):
        """All that aren't over, the soonest first."""
        return sorted((r for r in self.shelf.rows() if r["when"] > self.clock() - OVER and r["state"] in ("asked", "yes")), key=lambda r: r["when"])

    def _open(self, friend):
        return [r for r in self.rows() if r["friend"] == friend and r["state"] == "asked"]

    def next(self, friend=None):
        return next((r for r in self.rows() if friend in (None, r["friend"])), None)

    @staticmethod
    def title(row):
        return f"{row['game'] or 'Game night'} with {row['name']}"

    def said(self, at):
        return said_when(at, self.clock())

    def words(self, row):
        when = said_when(row["when"], self.clock())
        if row["state"] == "yes":
            return f"{self.title(row)} is {when}."
        return f"{row['name']} hasn't answered yet: {row['game'] or 'a game night'} {when}." if row["mine"] else self.question(row)

    def question(self, row):
        return f"{row['name']} wants to play{' ' + row['game'] if row['game'] else ''} {said_when(row['when'], self.clock())}. Say yes or no."

    def cancel(self, row):
        """Returns what to say."""
        with self.lock:
            self._off_the_calendar(row)
            self.shelf.change(row["id"], state="cancelled", entry="", send={"step": "cancel", "key": row["key"]})
        self.soon.set()
        return f"Okay, cancelled. I'll tell {row['name']}."

    def answer(self, row, yes):
        """My owner's answer to a friend's question. Returns what to say."""
        now = self.shelf.get(row["id"])
        if not now or now["state"] != "asked" or now["when"] < self.clock():
            raise CheddarError("That question isn't open any more.")
        with self.lock:
            self.shelf.change(row["id"], state="yes" if yes else "no", entry=self._on_the_calendar(row) if yes else "", send={"step": "answer", "key": row["key"], "yes": yes})
        self.soon.set()
        return f"Okay, {said_when(row['when'], self.clock())}. I'll tell {row['name']}." if yes else f"Okay, I'll tell {row['name']}."

    def _on_the_calendar(self, row):
        return self.a.agenda.add(self.title(row), row["when"])["id"] if self.a.agenda else ""

    def _off_the_calendar(self, row):
        if row["entry"] and self.a.agenda:
            self.a.agenda.remove(row["entry"])

    # -- a friend's Cheddar asks. On a thread of the link. -------------------------------------------------------------------------------------------------------------

    def _heard(self, friend, what):
        if not friend["share"]["together"] or self.store.ghost:
            return "not_shared", {}
        step = what.get("step")
        if step == "free":
            free = self.evenings()
            self.link.note_asked(friend["name"], "which evenings are free")
            return ("no_calendar", {}) if free is None else ("answered", {"free": [[round(a), round(b)] for a, b in free]})
        key, at = what.get("key"), what.get("at")
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{32}", key):
            return "failed", {}
        if step == "ask":
            return self._they_ask(friend, key, at, clean(what.get("game"), 40)), {}
        with self.lock:
            row = next((r for r in self.shelf.rows() if r["key"] == key and r["friend"] == friend["id"]), None)
            if step == "answer" and row and row["mine"] and row["state"] == "asked":
                yes = what.get("yes") is True
                self.shelf.change(row["id"], state="yes" if yes else "no", entry=self._on_the_calendar(row) if yes else "")
                self._news(f"{row['name']} says yes. {self.title(row)} is {said_when(row['when'], self.clock())}." if yes else f"{row['name']} can't {said_when(row['when'], self.clock())}.")
            elif step == "cancel" and row and row["state"] in ("asked", "yes"):
                self._off_the_calendar(row)
                self.shelf.remove(row["id"])
                self._news(f"{row['name']} cancelled the game night {said_when(row['when'], self.clock())}.")
        return "answered", {}

    def _they_ask(self, friend, key, at, game):
        now = self.clock()
        if not isinstance(at, (int, float)) or isinstance(at, bool) or not now < at < now + 61 * 86400:
            return "failed"
        with self.lock:
            asked = [t for t in self.asked_today.get(friend["id"], []) if now - t < 86400]
            if len(asked) >= A_DAY:
                return "failed"
            self.asked_today[friend["id"]] = [*asked, now]
            for old in self._open(friend["id"]):
                self.shelf.remove(old["id"])        # the new question is instead of the old one
            row = {"key": key, "friend": friend["id"], "name": friend["name"], "game": game, "when": float(at), "mine": False, "state": "asked", "entry": "", "send": None, "ready": False,
                   "begun": False, "spoken": 0, "times": 0}
            self.shelf.add(row)
        self.link.note_asked(friend["name"], "a game night")
        self.kit.alert(self.question(row).replace(" Say yes or no.", " Answer on the Tools page."), "tools#game-night")
        self.soon.set()
        return "answered"

    def _news(self, words):
        """For the owner, on a thread of its own: the friend's Cheddar waits for my reply."""
        def work():
            self.kit.announce(words, quiet=self.kit.quiet())
            self.kit.alert(words, "tools#game-night")
        threading.Thread(target=work, name="gamenight", daemon=True).start()

    # -- by itself --------------------------------------------------------------------------------------------------------------------------------------------------------------

    def tick(self):
        if self.store.ghost:
            return
        now = self.clock()
        for row in self.shelf.rows():
            if row["send"]:
                self._deliver(row, now)
            elif row["state"] in ("no", "cancelled") or now > row["when"] + (OVER if row["state"] == "yes" else 0):
                self.shelf.remove(row["id"])
            elif row["state"] == "asked" and not row["mine"]:
                self._ask_mine(row, now)
            elif row["state"] == "yes" and now >= row["when"]:
                self._time_for_it(row, now)
            elif row["state"] == "yes" and not row["ready"] and now >= row["when"] - BEFORE:
                self._get_ready(row)

    def _deliver(self, row, now):
        """What the friend's Cheddar doesn't know yet, for as long as it matters to them."""
        try:
            self.link.near(row["friend"], {"do": "evenings", **row["send"]}, 6)
        except CheddarError:
            if now < row["when"]:
                return          # they are away. Later again
        self.shelf.change(row["id"], send=None)

    def _ask_mine(self, row, now):
        if row["times"] >= 2 or now - row["spoken"] < AGAIN:
            return

        def answer(yes):
            if self.a._stranger:
                raise CheddarError("I don't recognise your voice, so I won't answer for somebody else.")
            return self.answer(row, yes)
        if self.offer(self.question(row), lambda: answer(True), lambda: answer(False)):
            self.shelf.change(row["id"], spoken=now, times=row["times"] + 1)

    def _get_ready(self, row):
        """Two hours before: does Steam have to update the game first?"""
        self.shelf.change(row["id"], ready=True)
        need = self.needs(row["game"])
        if not need:
            return
        words = f"{need[0]} still needs an update{' of ' + said_size(need[1]) if need[1] else ''}, and you play it with {row['name']} at {text.clock(datetime.fromtimestamp(row['when']))}."

        def show():
            self.downloads()
            return "Okay."
        if not self.offer(f"{words} Shall I open Steam's downloads?", show):
            self.kit.announce(words, quiet=True)
        self.kit.alert(words, "tools#game-night")

    def downloads(self):
        """Opens Steam where one can see and start its updates. There is no documented way to start one from outside."""
        self.a.hands.computer._hand_over(DOWNLOADS)

    def _time_for_it(self, row, now):
        if row["begun"] or now > row["when"] + LATE:
            return
        words = f"It's time for {self.title(row)}."
        if not row.get("rang"):
            self.shelf.change(row["id"], rang=True)
            self.kit.alert(words)

        def raw(said):
            if not re.fullmatch(r"(?:yes,? )?(?:start|let(?:'s| us) (?:go|play)|call (?:him|her|them))(?: it| the game)?", normalise(said)):
                return None
            self.a.pending = None
            return go()

        def go():
            if self.a._stranger:
                raise CheddarError("I don't recognise your voice, so I won't start it.")
            return self.begin(row)
        if self.offer(f"{words} Shall I start{' ' + row['game'] if row['game'] else ''} and call {row['name']}?" if row["game"] else f"{words} Shall I call {row['name']}?", go, raw=raw):
            self.shelf.change(row["id"], begun=True)

    def begin(self, row):
        """Open the game and call the friend. Returns what to say."""
        self.shelf.change(row["id"], begun=True)
        computer, said = self.a.hands and self.a.hands.computer, ""
        if row["game"] and computer:
            program = computer.find_program(row["game"])
            if program and pc.likeness(row["game"], program.name) >= 0.75:
                computer.start(program)
                said = f"Starting {program.name}"
            else:
                said = f"I can't find {row['game']} here"
        threading.Thread(target=self._call, args=(row,), name="gamenight", daemon=True).start()
        return f"{said}{' and calling' if said.startswith('Starting') else '. Calling' if said else 'Calling'} {row['name']}."

    def _call(self, row):
        """Both may say yes at the same time. Then the one who planned it calls, and the other one answers."""
        calls, friend = self.a.calls, next((f for f in self.link.friends() if f["id"] == row["friend"]), None)
        if not calls or not friend or self.stopping.wait(2 if row["mine"] else self.let_them):
            return
        try:
            call = calls.call
            if call is None:
                calls.start(friend)
            elif call.friend["id"] == friend["id"] and call.state == "ringing":
                calls.answer()
        except CheddarError as error:
            self.aloud(str(error))

    # -- running ----------------------------------------------------------------------------------------------------------------------------------------------------------------------

    def start(self):
        self.thread = threading.Thread(target=self._run, name="gamenight", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.soon.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        while not self.stopping.is_set():
            self.soon.wait(EVERY)
            self.soon.clear()
            if self.stopping.is_set():
                return
            try:
                self.tick()
            except Exception:
                log.exception("the game night failed")
                self.stopping.wait(60)
