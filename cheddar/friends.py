"""What this Cheddar tells a friend's, and how questions about a friend's home are asked.

`link` moves questions between two homes and checks who is asking. This decides
what an answer contains. Only text about what was asked, never a picture.
"""

import re
import time

from . import text
from .link import Link
from .store import in_view
from .text import STRONG


class Friends:
    def __init__(self, store, house=None, link=None):
        self.store, self.house = store, house
        self.link = link or Link(store, self.answer)

    @property
    def on(self):
        return bool(self.store.get_state("friends_on", False))

    def start(self):
        if self.on:
            self.link.start()

    def stop(self):
        self.link.stop()

    def switch(self, on):
        self.store.set_state("friends_on", bool(on))
        if on:
            self.link.start()
        else:
            self.link.stop()

    def named(self, name):
        """The friend's name as they spell it, or None."""
        return next((f["name"] for f in self.link.friends() if text.same_exact(f["name"], name)), None)

    # -- answering. Runs on another thread, only for what the owner shares with this friend. ------------------

    def answer(self, friend, question):
        if self.store.ghost:
            return {}  # the same as not knowing: ghost mode is nobody else's business
        return self._home() if question["ask"] == "home" else self._thing(question["name"])

    def _home(self):
        looking = [w for w in self.house.working if not w.dark] if self.house else []
        people = sum(len(w.people) for w in looking)
        if people:
            return {"people": people, "names": text.join(sorted({text.capitalize(n) for w in looking for n in w.recognised})) or None}
        last = next(iter(self.store.visits(limit=1)), None)
        out = {"people": 0} if looking else {}
        if last:
            out.update(names=text.capitalize(last["name"]) if last["name"] else "someone", seconds_ago=time.time() - last["seen"])
        return out

    def _thing(self, name):
        known = self.store.known()
        private = {n for n, k in known.items() if k["private"]}
        if any(text.match_strength(name, n) == STRONG for n in private) and not any(text.same_exact(name, n) for n in known
                                                                                      if n not in private):
            return {}
        hidden = lambda place: any(n and n.lower() in place.lower() for n in private)  # "next to the" something private
        in_category = {n for n, k in known.items() if k["category"] and text.same_exact(k["category"], name)}
        rows = [r for r in self.store.objects() if r["name"] not in private
                and (r["name"] in in_category or text.match_strength(name, r["name"]) == STRONG)]
        if rows:
            row = max(rows, key=lambda r: (text.same_exact(name, r["name"]), in_view(r), r["last_seen"]))
            if row["source"] == "told":
                return {}
            place = row["place"]
            if hidden(place) or place.startswith("on ") and (  # who is home is a question of its own
                    "someone" in place or any(place[3:].lower() == n for n in self.store.faces())):
                place = ""
            where = f"in the {row['room']}"
            return {"name": row["name"], "place": f"{place} {where}".strip(), "source": "seen", "visible": in_view(row) or None,
                    "seconds_ago": max(0.0, time.time() - row["last_seen"])}
        for item in self.store.stash_items():
            if item["name"] not in private and not hidden(item["place"]) and text.match_strength(name, item["name"]) == STRONG:
                return {"name": item["name"], "source": "told",
                        "place": item["place"] if re.match(r"(?:on|under|behind)\b", item["place"]) else f"in the {item['place']}"}
        return {}
