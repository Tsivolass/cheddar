""""I lent Fame my drill." Who has what of yours, and what you have of theirs. If they are a friend with a Cheddar of their own, that one is told too,
if it takes messages from you."""

import logging
import re
import secrets
import threading
import time

from . import CheddarError, text

log = logging.getLogger("cheddar")

LONG = 21 * 86400       # after this I bring it up by myself, once
AGAIN = 30              # days


class Lending:
    def __init__(self, store, friends=None):
        self.store, self.friends = store, friends

    def _person(self, name):
        name = re.sub(r"^(?:my friend|my|to) ", "", name.strip())
        return (self.friends.named(name) if self.friends else None) or text.capitalize(name)

    def rows(self, who=None, mine=None):
        return [r for r in self.store.rows("SELECT * FROM loans ORDER BY at") if (who is None or text.same_exact(r["who"], who)) and (mine is None or bool(r["mine"]) == mine)]

    def lent(self, thing, who, mine=True):
        """`mine`: it's the user's and `who` has it. Otherwise the user has something of `who`."""
        who, thing, key = self._person(who), text.strip_article(thing), secrets.token_hex(6)
        if any(text.same_exact(r["thing"], thing) for r in self.rows(who, mine)):
            return "I know."
        self.store.put("INSERT INTO loans (thing, who, mine, key, at) VALUES (?, ?, ?, ?, ?)", thing, who, mine, key, time.time())
        self._pass_on(who, {"do": "loan", "way": "lent" if mine else "borrowed", "what": thing, "key": key})
        return f"Okay, {who} has your {thing}." if mine else f"Okay, you have {who}'s {thing}."

    def back(self, thing, who=None):
        """Something was returned, whichever way. Returns what to say, or None if I don't know about it."""
        rows = [r for r in self.rows(who and self._person(who)) if text.match_strength(thing, r["thing"]) == text.STRONG]
        if not rows:
            return None
        r = rows[0]
        self.store.drop("DELETE FROM loans WHERE id = ?", r["id"])
        self._pass_on(r["who"], {"do": "loan", "way": "back", "what": r["thing"], "key": r["key"]})
        return f"Good, your {r['thing']} is back." if r["mine"] and not text.is_plural(r["thing"]) else f"Good, your {r['thing']} are back." if r["mine"] else f"Okay, you gave it back to {r['who']}."

    def _pass_on(self, who, action):
        friend = next((f for f in self.friends.link.friends() if f["name"] == who), None) if self.friends and self.friends.on else None
        if not friend:
            return

        def work():
            try:
                self.friends.command(friend["id"], action)
            except CheddarError as error:       # off, or an older version. It is remembered here all the same
                log.info("the other Cheddar wasn't told: %s", error)
        threading.Thread(target=work, name="loan", daemon=True).start()

    def told(self, friend, action):
        """A friend's Cheddar says that something was lent or returned. Returns what to say here."""
        name, thing, key = friend["name"], text.strip_article(action["what"]), action.get("key", "")
        if action["way"] == "back":
            gone = self.store.drop("DELETE FROM loans WHERE key = ? AND who = ? AND key != ''", key, name)
            return f"{name} says the {thing} {'are' if text.is_plural(thing) else 'is'} back." if gone else ""
        mine = action["way"] == "borrowed"
        if any(r["key"] == key or text.same_exact(r["thing"], thing) for r in self.rows(name, mine)) or len(self.rows(name)) >= 50:
            return ""
        self.store.put("INSERT INTO loans (thing, who, mine, key, at) VALUES (?, ?, ?, ?, ?)", thing, name, mine, key, time.time())
        return f"{name} says they have your {thing}." if mine else f"{name} lent you their {thing}."

    def with_whom(self, thing):
        """"Fame has it.", if something was lent."""
        r = next((r for r in self.rows(mine=True) if text.match_strength(thing, r["thing"]) == text.STRONG), None)
        return r and f"You lent {'them' if text.is_plural(r['thing']) else 'it'} to {r['who']} {text.humanize(r['at'])}."

    def before_visit(self, who):
        """What to think of before going to somebody. "" if there is nothing."""
        theirs, mine = self.rows(who, True), self.rows(who, False)
        out = []
        if theirs:
            out.append(f"{theirs[0]['who']} still has your {text.join(r['thing'] for r in theirs)}.")
        if mine:
            out.append(f"Take {mine[0]['who']}'s {text.join(r['thing'] for r in mine)} with you.")
        return " ".join(out)

    def in_words(self, who=None, mine=None):
        out = []
        for owned in ([mine] if mine is not None else [True, False]):
            people = {}
            for r in self.rows(who, owned):
                people.setdefault(r["who"], []).append(r["thing"])
            out += [f"{person} has your {text.join(things)}." if owned else f"You have {person}'s {text.join(things)}." for person, things in people.items()]
        return " ".join(out)

    def overdue(self, now=None):
        """One thing that has been away for long, at most every few weeks."""
        now, said = now or time.time(), self.store.get_state("loans said", {})
        for r in self.rows(mine=True):
            if now - r["at"] > LONG and now - said.get(str(r["id"]), 0) > AGAIN * 86400:
                self.store.set_state("loans said", {**{k: v for k, v in said.items() if now - v < 90 * 86400}, str(r["id"]): now})
                return f"{r['who']} has had your {r['thing']} for {round((now - r['at']) / 86400)} days."
        return ""
