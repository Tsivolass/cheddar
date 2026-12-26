"""A second look by Claude at things that Cheddar isn't sure about.

Only the part inside the box is sent, never the room. Faces in it are hidden first, and if that can't be made sure of
nothing is sent. Private things are left out, names that were taught are never mentioned, and there is a daily limit.
"""

import logging
import re
import threading

from . import CheddarError, text, training
from .camera import decode_jpeg
from .store import NO_IDEA, NOT_A_THING

log = logging.getLogger("cheddar")

MOST_ASKED = 20      # a day, unless the owner chose another number
EVERY = 45.0         # seconds between two questions
AFTER_TROUBLE = 1800.0


class SecondLook:
    def __init__(self, store, house, brain, note=lambda line: None):
        self.store, self.house, self.brain, self.note = store, house, brain, note
        self._stop, self._thread = threading.Event(), None

    def start(self):
        if self.house and self.brain:
            self._thread = threading.Thread(target=self._run, name="second look", daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        wait = EVERY
        while not self._stop.wait(wait):
            wait = EVERY
            try:
                self.once()
            except CheddarError as error:       # no login, no connection, or the budget is used up
                log.info("second look: %s", error)
                wait = AFTER_TROUBLE
            except Exception:
                log.exception("the second look had a problem")
                wait = AFTER_TROUBLE

    @property
    def limit(self):
        return self.store.get_state("ask_limit", MOST_ASKED)

    def _next(self):
        """(object, guess, other word) that nobody has looked at yet, or None."""
        known = self.store.known()
        private = {n for n, k in known.items() if k["private"]} | {k["category"] for k in known.values() if k["private"] and k["category"]}
        hidden = lambda n: n in private or n in known and known[n]["category"] in private
        for doubt in self.store.doubts():
            row = self.store.object(doubt["object_id"])
            if doubt["asked"] or row is None or any(hidden(n) for n in (row["name"], row["label"], doubt["guess"], doubt["other"]) if n):
                continue
            return row, doubt["guess"], doubt["other"].replace(NO_IDEA, "")
        return None

    def once(self):
        """Ask about one thing, if there is one and today's limit allows it. Returns whether it asked."""
        if self.store.ghost or self.store.asked_today() >= self.limit or not self.brain.send_pictures:
            return False
        waiting = self._next()
        if waiting is None:
            return False
        row, guess, other = waiting
        kept = self.store.picture(row["snapshot"])
        jpeg = kept and training.cut_out(self.store, self.house, {"picture": row["snapshot"], "box": kept["box"]})
        if not jpeg:
            self.store.asked_about(row["id"])
            return False
        shown = [training.cut_out(self.store, self.house, e) for e in self.store.examples(guess)[-2:]]
        shown = [decode_jpeg(s) for s in shown if s]
        words = [] if self.store.examples(guess) else [n for n in (guess, other) if n and not self.store.examples(n)]
        # Counted before it is sent, so that nothing can go wrong in a way that asks again and again.
        self.store.asked_about(row["id"])
        self._believe(row, guess, shown, self.brain.second_look(decode_jpeg(jpeg), shown, words))
        return True

    def _believe(self, row, guess, shown, answer):
        now = self.store.object(row["id"])
        if self.store.ghost or now is None or now["name"] != row["name"] or not answer["sure"]:
            return      # not sure either, so it stays on the page for the owner
        where = f" {row['place']}" if row["place"] else ""
        if not answer["thing"]:
            self.house.dismiss(row["id"], by="claude")
            self.note(f"I asked Claude about the {row['name']}{where}. It isn't a thing, so I'll ignore it from now on.")
            return
        if answer["same"] and shown:
            self.house.correct(row["id"], guess, by="claude")
            self.note(f"I asked Claude about the {row['name']}{where}. It is {text.the(guess)}.")
            return
        name = text.tidy_name(" ".join(re.sub(r"[^\w' -]", " ", answer["name"]).split()[:4]))[:40]
        if name in ("", NOT_A_THING) or self.store.examples(name) and self.store.known()[name]["one"]:
            return      # a word can't tell that it is that one mug
        if text.same_exact(name, row["name"]):
            self.store.settle_doubt(row["id"])
            return
        self.house.correct(row["id"], name, one=False, by="claude")
        self.note(f"I asked Claude about the {row['name']}{where}. It says {text.a(name)}, so I'll call it that.")
