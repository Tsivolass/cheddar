"""One board for two homes: plans, who brings what, and who owes whom. Each home has all of it, so that both can read and change it while the other
computer is off, and they even it out as soon as they see each other. The later change to a thing wins, on both sides alike.

A thing belongs to two Cheddars, its `pair`. Only those two get it, and other computers of the same person that take part: these pass it on.
"""

import hashlib
import json
import logging
import re
import secrets
import threading
import time
from datetime import datetime

from . import CheddarError, papers, text
from .link import clean
from .prices import money

log = logging.getLogger("cheddar")

KINDS = ("plan", "bring", "owe", "note")
MOST = 300              # things on it
LONGEST = 200           # letters
PIECE = 2600            # bytes of things in one message. The link takes 4 kB
EVERY = 120             # seconds between looks at the other side
KEPT = 120 * 86400      # that something was taken off is remembered this long, so that it doesn't come back from a computer that was off
FIELDS = ("key", "pair", "kind", "text", "day", "who", "cents", "by", "gone", "rev", "ed")


def checked(item):
    """A thing as another Cheddar sent it, or None if it isn't one."""
    if not isinstance(item, dict):
        return None
    get = lambda k: item.get(k) if isinstance(item.get(k), str) else ""
    pair = item.get("pair")
    number = lambda v, most: isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= most
    if not (re.fullmatch(r"[0-9a-f]{16}", get("key")) and isinstance(pair, list) and len(pair) == 2 and all(isinstance(p, str) and 0 < len(p) <= 80 for p in pair) and pair == sorted(set(pair))
            and get("kind") in KINDS and number(item.get("rev"), 2 ** 40) and number(item.get("cents"), 10 ** 9) and get("by") in pair and get("who") in ("", *pair)
            and re.fullmatch(r"(?:\d{4}-\d\d-\d\d(?:T\d\d:\d\d)?)?", get("day"))):
        return None
    try:
        get("day") and datetime.fromisoformat(get("day"))
    except ValueError:
        return None
    return {"key": get("key"), "pair": pair, "kind": get("kind"), "text": clean(get("text"), LONGEST), "day": get("day"), "who": get("who"), "cents": item["cents"], "by": get("by"),
            "gone": item.get("gone") is True, "rev": item["rev"], "ed": get("ed")[:80]}


class Board:
    def __init__(self, shelf, friends, tell=lambda words: None, note=lambda words: None, quiet=lambda: False, clock=time.time):
        self.shelf, self.store, self.friends, self.link = shelf, shelf.store, friends, friends.link
        self.tell, self.note, self.quiet, self.clock = tell, note, quiet, clock
        self.lock = threading.RLock()
        self.met = {}           # friend id: how the last look at them went. For the page
        self.wake, self.stopping, self.thread = threading.Event(), threading.Event(), None
        self.link.parts["board"] = self._asked

    # -- who ----------------------------------------------------------------------------------------------------------------------

    def mine(self):
        """My computers, among those that things can belong to."""
        return {self.link.me, *(f["id"] for f in self.link.friends() if f["own"])}

    def partners(self):
        return [f for f in self.link.friends() if f["share"]["together"]] if self.friends.on else []

    def people(self):
        """{id: name} of everybody with whom there is a board."""
        out = {f["id"]: f["name"] for f in self.partners() if not f["own"]}
        names, mine = self.store.get_state("board names", {}), self.mine()
        for r in self.rows():
            out.update({p: names.get(p, "Someone") for p in r["pair"] if p not in mine and p not in out})
        return out

    def person(self, name=None):
        """The id of the one that somebody means. With one board there is no need to say whose. Raises CheddarError with what to do."""
        people = self.people()
        if name:
            found = next((p for p, n in people.items() if text.same_exact(n, name)), None)
            if found:
                return found
            friend = next((f for f in self.link.friends() if text.same_exact(f["name"], name)), None) if self.friends.on else None
            raise CheddarError(f"First switch on Do things together for {friend['name']}, on the Settings page." if friend else f"I'm not linked with {text.capitalize(name)}'s Cheddar.")
        if len(people) == 1:
            return next(iter(people))
        if people:
            raise CheddarError(f"With whom, {text.join(people.values())}?".replace(" and ", " or "))
        linked = self.friends.on and [f["name"] for f in self.link.friends() if not f["own"]]
        raise CheddarError(f"First switch on Do things together for {linked[0]}, on the Settings page." if linked else
                           "For that I have to be linked with another Cheddar first. That's on the Settings page, under Friends.")

    # -- what is on it -------------------------------------------------------------------------------------------------------------------

    def rows(self, person=None, kind=None, gone=False):
        """In the order in which they were written."""
        return [r for r in reversed(self.shelf.rows()) if (gone or not r["gone"]) and person in (None, *r["pair"]) and kind in (None, r["kind"])]

    def _pair(self, person):
        """The one that things with this person have already, whichever of my computers began it."""
        mine = self.mine()
        found = sorted(r["pair"] for r in self.rows(gone=True) if person in r["pair"] and mine & set(r["pair"]))
        return found[0] if found else sorted((self.link.me, person))

    def _me(self, pair):
        return next(p for p in pair if p in self.mine())

    def add(self, person, words="", kind="note", day="", who="", cents=0):
        """`who`: "me", "them" or "": who brings it, or who gets the money."""
        words = clean(words, LONGEST)
        if kind not in KINDS or not (words or cents) or not 0 <= cents <= 10 ** 9 or kind == "owe" and not (cents and who in ("me", "them")) or kind == "bring" and who not in ("me", "them"):
            raise CheddarError("Something is missing.")
        with self.lock:
            if len(self.rows()) >= MOST:
                raise CheddarError("The board is full. Take something off first.")
            pair = self._pair(person)
            me = self._me(pair)
            row = {"key": secrets.token_hex(8), "pair": pair, "kind": kind, "text": words, "day": day, "who": {"me": me, "them": person}.get(who, ""), "cents": cents, "by": me, "gone": False,
                   "rev": self._later(), "ed": self.link.me}
            if checked(row) is None:
                raise CheddarError("I can't write that on the board.")
            self.shelf.add({**row, "said": False, "since": self.clock()})
        self.wake.set()
        return row["key"]

    def change(self, key, **changes):
        with self.lock:
            row = next((r for r in self.rows() if r["key"] == key), None)
            if not row:
                raise CheddarError("That isn't on the board any more.")
            if checked({k: {**row, **changes}[k] for k in FIELDS}) is None:
                raise CheddarError("I can't write that on the board.")
            self.shelf.change(row["id"], **changes, rev=self._later(), ed=self.link.me, since=self.clock(), said=row["said"] and "day" not in changes)
        self.wake.set()

    def take_off(self, key):
        self.change(key, gone=True, text="", day="", cents=0)

    def _later(self):
        return max((r["rev"] for r in self.shelf.rows()), default=0) + 1

    # -- money ---------------------------------------------------------------------------------------------------------------------------------

    def balance(self, person):
        """Cents that this person owes me. Less than nothing: I owe them."""
        return sum(r["cents"] * (1 if r["who"] != person else -1) for r in self.rows(person, "owe"))

    def owe(self, person, cents, who, words=""):
        self.add(person, words, "owe", who=who, cents=cents)
        return self.owes(person)

    def paid_back(self, person, cents=None, by="them"):
        """Money went back. Without a sum it was all of it. Returns what to say, or None if nothing was owed in that direction."""
        left = self.balance(person) * (1 if by == "them" else -1)
        if left <= 0 or cents == 0:
            return None
        self.add(person, "paid back", "owe", who="them" if by == "them" else "me", cents=cents or left)     # as if it was lent the other way round
        return self.owes(person)

    def owes(self, person):
        name, cents = self.people().get(person, "Someone"), self.balance(person)
        return f"You and {name} are even." if not cents else f"{name} owes you {money(cents / 100)}." if cents > 0 else f"You owe {name} {money(-cents / 100)}."

    # -- in words -------------------------------------------------------------------------------------------------------------------------------------

    def line(self, row):
        """One thing, as it's read out."""
        what = row["text"]
        if row["kind"] == "bring":
            name = self.people().get(row["who"])
            return f"{name} brings {what}" if name else f"you bring {what}"
        if row["day"]:
            at = datetime.fromisoformat(row["day"])
            days = (at.date() - datetime.fromtimestamp(self.clock()).date()).days
            what += {0: " today", 1: " tomorrow"}.get(days, f" on {at:%A}" if 1 < days < 7 else f" on {papers.spoken(at.date().isoformat())}") + (f" at {text.clock(at)}" if "T" in row["day"] else "")
        return what

    def in_words(self, person=None):
        today = datetime.fromtimestamp(self.clock()).date().isoformat()
        rows = [r for r in self.rows(person) if r["kind"] != "owe" and not (r["day"] and r["day"][:10] < today)]
        money_words = [self.owes(p) for p in self.people() if person in (None, p) and self.balance(p)]
        rows.sort(key=lambda r: r["day"] or "9")
        said = text.capitalize(". ".join(text.capitalize(self.line(r)) for r in rows[:6])) + ("." if rows else "")
        if len(rows) > 6:
            said += f" And {len(rows) - 6} more."
        return " ".join([*([said] if said else []), *money_words]) or "The board is empty."

    def find(self, words, person=None):
        return text.best_match(words, [r for r in self.rows(person) if r["text"]], name=lambda r: r["text"])[0]

    # -- evening it out ---------------------------------------------------------------------------------------------------------------------------------

    def _for(self, friend):
        """What this Cheddar gets to see, as it is sent."""
        return [{k: r[k] for k in FIELDS} for r in self.rows(gone=True) if friend["own"] or friend["id"] in r["pair"]]

    def _names(self, friend):
        """My other computers may not be linked with everybody."""
        return dict(list(self.people().items())[:8]) if friend["own"] else {}

    @staticmethod
    def _print(items):
        """The same on both sides if they have the same. What was taken off doesn't count: one side may have forgotten it already."""
        return hashlib.sha256(json.dumps(sorted([i["key"], i["rev"], i["ed"]] for i in items if not i["gone"])).encode()).hexdigest()[:32]

    @staticmethod
    def _pieces(items, size=PIECE):
        piece, used = [], 0
        for item in items:
            n = len(json.dumps(item)) + 2
            if piece and used + n > size:
                yield piece
                piece, used = [], 0
            piece.append(item)
            used += n
        if piece:
            yield piece

    def look(self, friend):
        """Even it out with one other Cheddar. Returns "" or why it didn't work."""
        ask = lambda **what: self.link.near(friend["id"], {"do": "board", **what})
        try:
            status, answer = ask(print=self._print(self._for(friend)))
            if status == "answered" and answer.get("same") is not True:
                for piece in self._pieces(self._for(friend)):
                    status, _ = ask(items=piece, names=self._names(friend))
                    if status != "answered":
                        break
                at, seen = 0, []
                while status == "answered" and isinstance(at, int) and len(seen) < 2 * MOST:
                    status, answer = ask(at=at)
                    items = answer.get("items") if isinstance(answer.get("items"), list) else []
                    seen += items
                    if not items:
                        break
                    at += len(items)
                self._merge(friend, seen, answer.get("names"))
        except CheddarError as error:
            return str(error)
        return {"answered": "", "not_shared": f"{friend['name']} hasn't switched on Do things together yet."}.get(status, f"{friend['name']}'s Cheddar is busy.")

    def _asked(self, friend, what):
        """Another Cheddar brings its things, or wants to see mine."""
        if not friend["share"]["together"]:
            return "not_shared", {}
        if self.store.ghost:
            return "busy", {}
        if isinstance(what.get("items"), list):
            self._merge(friend, what["items"][:50], what.get("names"))
            return "answered", {}
        items = self._for(friend)
        if isinstance(what.get("at"), int):
            return "answered", {"items": next(self._pieces(items[max(0, what["at"]):], 2 * PIECE), []), "names": self._names(friend)}
        return "answered", {"same": what.get("print") == self._print(items)}

    def _merge(self, friend, items, names=None):
        mine, new, changed = self.mine(), [], False
        if friend["own"] and isinstance(names, dict):
            known = self.store.get_state("board names", {})
            more = {k[:80]: clean(v, 30) for k, v in names.items() if isinstance(v, str) and k not in mine}
            if any(known.get(k) != v for k, v in more.items()):
                self.store.set_state("board names", dict([*known.items(), *more.items()][-30:]))
        with self.lock:
            have = {r["key"]: r for r in self.shelf.rows()}
            for item in filter(None, map(checked, items)):
                if not mine & set(item["pair"]) or not friend["own"] and friend["id"] not in item["pair"]:
                    continue            # it isn't theirs to change
                old = have.get(item["key"])
                if old is None:
                    if item["gone"] or sum(not r["gone"] for r in have.values()) >= 2 * MOST:
                        continue
                    self.shelf.add({**item, "said": False, "since": self.clock()})
                    have[item["key"]] = item
                    if item["by"] not in mine:
                        new.append(item)
                elif old["pair"] == item["pair"] and (item["rev"], item["ed"]) > (old["rev"], old["ed"]):
                    self.shelf.change(old["id"], **item, since=self.clock())
                    have[item["key"]] = {**old, **item}
                else:
                    continue
                changed = True
        if not friend["own"]:
            self._announce(friend, new)
        if changed:
            self.wake.set()             # my other computers want to know too

    def _announce(self, friend, new):
        name = friend["name"]
        if not new:
            return
        if len(new) == 1:
            r = new[0]
            what = f" for {r['text']}" if r["text"] else ""
            if r["kind"] == "owe" and r["text"] == "paid back":
                words = f"{name} wrote down that {money(r['cents'] / 100)} {'were' if r['cents'] != 100 else 'was'} paid back."
            elif r["kind"] == "owe":
                words = f"{name} says they owe you {money(r['cents'] / 100)}{what}." if r["who"] != friend["id"] else f"{name} says you owe them {money(r['cents'] / 100)}{what}."
            elif r["kind"] == "bring":
                words = f"{name} brings {r['text']}." if r["who"] == friend["id"] else f"{name} asks you to bring {r['text']}."
            else:
                words = f"{name} put this on the board: {self.line(r)}."
        else:
            words = f"{name} put {len(new)} things on the board."
        self.tell(words)

    # -- running ----------------------------------------------------------------------------------------------------------------------------------------

    def step(self):
        """Look at everybody, say what is planned for today, and forget what has long been taken off."""
        for friend in self.partners():
            if self.stopping.is_set():
                return
            self.met[friend["id"]] = self.look(friend)
        now = datetime.fromtimestamp(self.clock())
        people, known = self.people(), self.store.get_state("board names", {})
        if any(known.get(p) != name for p, name in people.items()):     # so that it's still known when they aren't linked any more
            self.store.set_state("board names", dict([*known.items(), *people.items()][-30:]))
        for r in self.shelf.rows():
            if r["gone"] and self.clock() - r["since"] > KEPT:
                self.shelf.remove(r["id"])
            elif not r["gone"] and r["kind"] == "plan" and not r["said"] and r["day"][:10] == now.date().isoformat() and now.hour >= 9 and self.link.me in r["pair"] and not self.quiet():
                self.shelf.change(r["id"], said=True)
                if "T" not in r["day"] or datetime.fromisoformat(r["day"]) > now:
                    other = next((people[p] for p in r["pair"] if p in people), "")
                    self.tell(f"Don't forget: {self.line(r)}{f', with {other}' if other else ''}.")

    def start(self):
        self.thread = threading.Thread(target=self._run, name="board", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.wake.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        while not self.stopping.is_set():
            self.wake.clear()
            if not self.store.ghost and self.friends.on:
                try:
                    self.step()
                except Exception:
                    log.exception("the shared board went wrong")
            self.wake.wait(EVERY)
