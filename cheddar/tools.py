"""What came with 3.1.6 and later, in parts that don't know each other. Each part is a module here in MODULES with

  EARLY            what can be said for it, filled by its own `early` (from `sentences()`), and `ROUTES[:0] = EARLY` as its last line
  add(a, kit)      gives the assistant what the part needs, as a.tools.NAME = ..., and returns what has to be started and stopped
  forget(a)        optional: deletes everything that the part keeps ("forget everything")

A module NAME_page.py next to it answers its page (web/tools-NAME.js and a section of web/tools.html).
"""

import importlib
import json
import re
import time
from dataclasses import dataclass, replace
from typing import Callable

MODULES = ("nearby", "talking", "noticing", "belongings", "showing", "errands", "offline",
           "recording", "playing", "searching", "explaining", "household", "costs", "sharing",
           "making", "replays", "working", "undoing", "cooking", "rooms", "living", "jointly", "ringing", "unlocking", "pocket", "going", "features")

LIMITS = {}     # "/api/...": how many bytes the page may send there, if more than usual. Filled by the page modules
FILES = {}      # "/name.pdf": function(app, query) that returns (bytes, content type), for what isn't JSON


class Tools:
    """a.tools.prices is None until the part that has it was added, as when Cheddar runs as text or in a test."""

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)


class Shelf:
    """Keeps the rows of one part: each is a dict, with a picture if it has one. "Forget everything" empties all of them, and backups have them.

    What was measured, seen or told belongs here, and raises GhostModeError in ghost mode. Switches and choices belong in store.set_state."""

    def __init__(self, store, kind):
        self.store, self.kind = store, kind

    def add(self, data, jpeg=None):
        """Returns the id."""
        with self.store.lock:
            picture = self.store.save_paper(jpeg) if jpeg else ""
            return self.store.put("INSERT INTO shelf (kind, data, picture, at) VALUES (?, ?, ?, ?)", self.kind, json.dumps(data), picture, time.time()).lastrowid

    def rows(self):
        """The newest first: each is what was added, with id, picture ("" or a file name for store.snapshot_path) and at."""
        return [{**json.loads(r["data"]), "id": r["id"], "picture": r["picture"], "at": r["at"]}
                for r in self.store.rows("SELECT * FROM shelf WHERE kind = ? ORDER BY at DESC, id DESC", self.kind)]

    def get(self, number):
        return next((r for r in self.rows() if r["id"] == number), None)

    def change(self, number, **changes):
        with self.store.lock:
            row = self.get(number)
            if row:
                data = {k: v for k, v in {**row, **changes}.items() if k not in ("id", "picture", "at")}
                self.store.put("UPDATE shelf SET data = ? WHERE id = ? AND kind = ?", json.dumps(data), number, self.kind)
            return bool(row)

    def remove(self, number=None):
        """One of them, or all. Also in ghost mode. Returns how many."""
        with self.store.lock:
            n = self.store.drop("DELETE FROM shelf WHERE kind = ?" + (" AND id = ?" if number is not None else ""), self.kind, *([number] if number is not None else []))
            if n:
                self.store._sweep()
            return n


AWAKE = 600     # seconds


@dataclass
class Kit:
    announce: Callable      # announce(words, quiet=False): says something that nobody asked for just now, or only writes it down
    alert: Callable         # alert(words, page=""): a message to the owner's phone
    voice: Callable         # voice(): the LocalVoice of this computer, or None
    show: Callable          # show(page): opens one of my pages on this computer's screen
    note: Callable          # note(line): writes it in the conversation on the page, nothing is said
    quiet: Callable         # quiet(): is it a time at which nobody wants to hear me?
    playing: Callable       # playing(): is somebody in a game?


def awake(a, kit):
    """The same kit for what a friend starts: in the quiet hours it also speaks up if somebody here used the computer or talked to me in the last ten minutes."""
    def quiet():
        if not kit.quiet():
            return False
        if a.routines and a.routines.clock() - a.routines.last_asked < AWAKE:
            return False
        idle = a.hands.computer.idle() if a.hands else None
        return idle is None or idle >= AWAKE
    return replace(kit, quiet=quiet)


def offer(a, kit, question, yes, no="Okay.", seconds=60, raw=None):
    """Ask something that nobody asked me to, and listen for the answer without my name. As `atdesk.ask`, but False if this is a bad moment for it."""
    from . import atdesk
    if kit.quiet() or kit.playing() or a.calls and a.calls.call or a.pending and time.time() < a.pending[1]:
        return False
    atdesk.ask(a, question, yes, no, seconds, raw)
    kit.announce(question)
    voice = kit.voice()
    if voice and not voice.quiet:
        voice.talk.expect(a.in_my_language(question))
    return True


def sentences():
    """(list, decorator) for the sentences of one module. The patterns are matched against `normalise(said)`: small letters, no full stop."""
    from . import daily, atdesk, athome      # noqa: F401, I001  (first, in this order: what is imported later goes before it in ROUTES)
    found = []

    def early(*patterns, claude=False):
        def register(function):
            found.extend((re.compile(p), function) for p in patterns)
            if claude:
                atdesk.ALLOWED.add(function.__name__)
            return function
        return register
    return found, early


def load():
    return [importlib.import_module(f".{name}", __package__) for name in MODULES]


def load_pages():
    for name in MODULES:
        importlib.import_module(f".{name}_page", __package__)


def add(assistant, kit):
    parts = []
    for module in load():
        parts += module.add(assistant, kit) or []
    return parts


def forget(assistant):
    for module in load():
        if hasattr(module, "forget"):
            module.forget(assistant)
