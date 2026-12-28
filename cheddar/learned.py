"""What was shown to Cheddar once: watching somebody do it, keeping the steps under a name, and doing them again when asked.

The steps and the small pictures around the clicks stay on this computer. Nobody but the owner has them done.
"""

import logging
import re
import threading
import time

from . import CheddarError, desktop, finding, pc, reading, repeating, steps, text
from .camera import decode_jpeg, encode_jpeg
from .store import GhostModeError
from .tools import Shelf

log = logging.getLogger("cheddar")

MOST = 60               # things to remember
NAME = 60               # letters
_POLITE = re.compile(r"^(?:(?:please|now|just|go|and|then) )+|(?: (?:again|for me|please|now|once more|one more time|like i showed you|the way i showed you))+$")
_SMALL = re.compile(r"\b(?:the|a|an|my|your|our|this|that|some)\b")


def key(name):
    """What stays of a name when it's compared: "Export the video." and "export my video" are the same."""
    name = _POLITE.sub("", re.sub(r"[^\w\s]", " ", reading.plain(name)).strip())
    return " ".join(_SMALL.sub(" ", name).split()) or " ".join(name.split())


def words_in(picture):
    """What is written on a button, as far as I can read."""
    lines = reading.reader().lines(picture, min(3 * max(picture.shape[:2]), 1000))
    return re.sub(r"\s+", " ", " ".join(w for w, _ in lines)).strip()[:60]


class Learned:
    """`ended()` is called when F9 or the time ended the watching. `private(program, title)`: is that window nobody's business?"""

    def __init__(self, store, computer, private, announce=lambda words: None, playing=lambda: False, windows=desktop, read=words_in):
        self.store, self.computer, self.private, self.announce, self.gaming, self.windows, self.read = store, computer, private, announce, playing, windows, read
        self.shelf, self.clicks = Shelf(store, "learned"), Shelf(store, "learned click")
        self.lock = threading.RLock()
        self.recorder, self.name, self.player, self.doing = None, "", None, ""
        self.ended, self.controls, self.thread = lambda: None, None, None

    # -- what there is ------------------------------------------------------------------------------------------------------------------------------

    def rows(self):
        return self.shelf.rows()

    def get(self, number):
        row = self.shelf.get(number)
        if row is None:
            raise CheddarError("I don't have that any more.")
        return row

    def meant(self, said):
        """The row that somebody asks for with "export the video", "do the export" or "run export the video", or None."""
        rows = self.rows()
        if not rows:
            return None
        found = re.fullmatch(r"(?:(do|run|repeat|start|perform|play|redo) )?(.+)", _POLITE.sub("", reading.plain(said).strip(" .,!?")))
        if not found:
            return None
        how, what = found.groups()
        for asked in (f"{how} {what}" if how else what, what):
            found = next((r for r in rows if key(r["name"]) == key(asked)), None)
            if found:
                return found
        # "do the export" is "export the video", but "run blender" isn't "export from blender".
        asked = set(key(what).split())
        close = [r for r in rows if asked and asked <= set(key(r["name"]).split())] if how in ("do", "repeat", "redo") else []
        return close[0] if len(close) == 1 else None

    def rename(self, number, name):
        name = re.sub(r"\s+", " ", name).strip(" .,!?\"'")[:NAME]
        if not key(name):
            raise CheddarError("That needs a name.")
        other = next((r for r in self.rows() if key(r["name"]) == key(name) and r["id"] != number), None)
        if other:
            raise CheddarError(f"There is one called {other['name']} already.")
        self.get(number)
        self.shelf.change(number, name=name, named=True)
        return name

    def remove(self, number):
        with self.store.lock:
            for step in (self.shelf.get(number) or {"steps": []})["steps"]:
                self._drop(step)
            return self.shelf.remove(number)

    def _drop(self, step):
        if step.get("click"):
            self.clicks.remove(step["click"])

    def step(self, row, n):
        found = next((s for s in row["steps"] if s["n"] == n), None)
        if found is None:
            raise CheddarError("I don't have that step any more.")
        return found

    def change(self, number, n, **what):
        """Another text for a step, or whether to ask for it each time. With delete=True the step goes."""
        with self.store.lock:
            row = self.get(number)
            step = self.step(row, n)
            if what.get("delete"):
                row["steps"].remove(step)
                self._drop(step)
            elif step["do"] != "write" or step.get("password"):
                raise CheddarError("There is no text in that step.")
            else:
                if what.get("text") is not None:
                    step.update(text=re.sub(r"[\x00-\x1f\x7f]", " ", what["text"])[:steps.LETTERS], codes=[], ask=False)
                if what.get("ask") is not None:
                    step["ask"] = what["ask"]
            self.shelf.change(number, steps=row["steps"])

    # -- watching -------------------------------------------------------------------------------------------------------------------------------------

    @property
    def watching(self):
        """Seconds since I started to watch, or None."""
        recorder = self.recorder
        return time.monotonic() - recorder.began if recorder else None

    def watch(self, name=""):
        if self.store.ghost:
            raise GhostModeError
        if not pc.WINDOWS and self.windows is desktop:
            raise CheddarError("I can only learn that on Windows.")
        with self.lock:
            if self.player:
                raise CheddarError("I'm just doing something myself. Say stop first.")
            if self.recorder:
                return "I'm watching already. Say done when you're finished."
            if len(self.rows()) >= MOST:
                raise CheddarError("That's enough for me to remember. Delete something on my Tools page first.")
            self.name = name.strip()[:NAME]
            self.recorder = steps.Recorder(self.windows, self.private, lambda: self.store.ghost, lambda: self.ended(), self.read, self._names())
        return "Okay, I'm watching. Press F9 or say done when you're finished."

    def _names(self):
        """What asks Windows for the names of buttons. One for all, since it has a thread of its own."""
        self.controls = self.controls or self.windows.Controls()
        return self.controls

    def finish(self):
        """Stop watching and keep the steps. (the row or None if nothing was done, what else to say)"""
        with self.lock:
            recorder, self.recorder, name = self.recorder, None, self.name
        if recorder is None:
            return None, ""
        rows, left_out = recorder.stop(), sorted(recorder.taking.left_out)
        notes = (["That was 5 minutes, so I stopped."] if time.monotonic() - recorder.began >= steps.LONGEST else []) + ([f"I left out what you did in {text.join(left_out)}."] if left_out else []) + (
            [f"{text.join(sorted(recorder.blocked))} runs as administrator, so Windows didn't let me see what you did there."] if recorder.blocked else [])
        if not rows:
            return None, " ".join(notes)
        with self.store.lock:
            before = next((r for r in self.rows() if name and key(r["name"]) == key(name)), None)
            for n, step in enumerate(rows):
                step["n"] = n       # stays, also when others are deleted
                look = step.pop("look", None)
                if look:
                    step["click"] = self.clicks.add({}, encode_jpeg(look.picture, 95))
                    step.update(picture=self.clicks.get(step["click"])["picture"], core=list(look.core), at=list(look.at))
            number = self.shelf.add({"name": name or time.strftime("What you did on %A at %H:%M"), "named": bool(name), "steps": rows, "runs": 0, "last": 0})
            if before:      # shown again, because something changed
                self.remove(before["id"])
        return self.get(number), " ".join(notes)

    # -- doing it again --------------------------------------------------------------------------------------------------------------------------------

    def dangers(self, row):
        """What it does that can't be taken back, in words."""
        return list(dict.fromkeys(filter(None, map(steps.danger, row["steps"]))))

    def questions(self, row):
        """The numbers of the steps for which somebody has to say what to type."""
        return [s["n"] for s in row["steps"] if s["do"] == "write" and s["ask"] and not s.get("password")]

    def run(self, row, answers=None, patient=False):
        """Do it now, and return when it's done. Raises a CheddarError that says what went wrong. `answers`: {number of the step: what to type}"""
        if self.store.ghost:
            raise GhostModeError
        if not pc.WINDOWS and self.windows is desktop:
            raise CheddarError("I can only do that on Windows.")
        rows = [self._ready(step, (answers or {}).get(step["n"])) for step in row["steps"]]
        with self.lock:
            if self.recorder:
                raise CheddarError("I'm watching you just now. Say done first.")
            if self.player:
                raise CheddarError(f"I'm still busy with this: {self.doing}. Say stop first.")
            self.player, self.doing = repeating.Player(self.windows, self._start, self.read, self._names()), row["name"]
        try:
            self.player.play(rows, patient)
        finally:
            self.player = None
        self.shelf.change(row["id"], runs=row["runs"] + 1, last=time.time())

    def _ready(self, step, answer):
        step = dict(step)
        if answer is not None:
            step.update(text=answer[:steps.LETTERS], codes=[], ask=False)
        if step["do"] == "click":
            path = self.store.snapshot_path(step["picture"])
            if path is None:
                raise CheddarError("The pictures of the buttons are gone, so you have to show me again.")
            step["look"] = finding.Look(decode_jpeg(path.read_bytes()), tuple(step["core"]), tuple(step["at"]))
        return step

    def _start(self, name):
        program = self.computer.find_program(name)
        if program is None or pc.likeness(pc.NICKNAMES.get(name.lower(), name), program.name) < 0.75:
            raise CheddarError(f"I can't find {name} on this computer. Open it and ask me again")
        self.computer.start(program)

    def begin(self, row, answers=None):
        """The same on a thread of its own. How it went is announced."""
        def work():
            try:
                self.run(row, answers)
                self.announce(f"Done: {row['name']}.")
            except GhostModeError:
                self.announce("Ghost mode is on, so I left it.")
            except CheddarError as error:
                if str(error):          # else somebody said stop, and has an answer
                    self.announce(str(error))
            except Exception as error:      # what is on the screen stays out of the log
                log.error("doing it again failed: %s", type(error).__name__)
                self.announce(f"Something went wrong inside me, so I stopped ({type(error).__name__}).")
        self.thread = threading.Thread(target=work, name="repeating", daemon=True)
        self.thread.start()

    def by_rule(self, name, trusted):
        """For a rule: nobody is there to answer, so nothing that needs a question."""
        row = self.meant(name)
        if row is None:
            raise CheddarError(f"I don't know how to {name} any more. Show me again, or delete that rule.")
        if not trusted:
            raise CheddarError(f"I only {name} for my owner.")
        self.fit_for_a_rule(row)
        if self.store.ghost:
            raise CheddarError(f"Ghost mode was on, so I didn't do this: {row['name']}.")
        if self.gaming():
            raise CheddarError(f"You were in a game, so I didn't do this: {row['name']}.")
        try:
            self.run(row, patient=True)
        except repeating.Stopped as error:
            raise CheddarError(str(error) or f"I stopped in the middle of this: {row['name']}.") from None

    def fit_for_a_rule(self, row):
        dangers = self.dangers(row)
        if dangers:
            raise CheddarError(f"That one {dangers[0]}, so I only do it when you ask me yourself.")
        if any(s.get("password") for s in row["steps"]):
            raise CheddarError("That one needs a password, so I can't do it by myself.")
        if self.questions(row):
            raise CheddarError("I have to ask you what to type for that one, so I only do it when you ask me yourself.")

    def stop_all(self):
        """Stop doing something. Returns whether there was something."""
        player = self.player
        if player:
            player.stop()
        return bool(player)

    def cancel(self):
        """Stop watching and forget it."""
        with self.lock:
            recorder, self.recorder = self.recorder, None
        if recorder:
            recorder.cancel()

    # a part that is stopped with the others

    def start(self):
        pass

    def stop(self):
        self.stop_all()
        self.cancel()
        if self.thread:
            self.thread.join(3)
