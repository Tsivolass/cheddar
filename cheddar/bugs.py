"""Bugs in the owner's own game: what they said, the last half minute as a video, a picture, and the errors that Unity wrote down around then."""

import logging
import re
import time
from datetime import datetime
from pathlib import Path

from . import CheddarError, desk, pc, text, tools, unitylog
from .store import GhostModeError

log = logging.getLogger("cheddar")

BACK = 180              # seconds before a bug in which an error may belong to it
MOST_ERRORS = 12


class Bugs:
    def __init__(self, store, clips, logs, project=lambda: "", clock=time.time):
        """`logs()`: the unitylog.Log of the game or editor in front, or None. `project()`: what is worked on, if nothing of it is in front."""
        self.store, self.clips, self.logs, self.project, self.clock = store, clips, logs, project, clock
        self.shelf = tools.Shelf(store, "bug")

    def add(self, words="", sight=None, picture=None):
        """Keep a bug. `sight`: the game it is in. `picture()`: takes one, in case nothing was recorded. Returns its row."""
        if self.store.ghost:
            raise GhostModeError
        project, log_ = (sight.name if sight else "") or self.project(), self.logs()
        project = next((p for p in self.projects() if desk.same_project(p, project)), project)
        number = max((r["n"] for r in self.shelf.rows() if desk.same_project(r["project"], project) or r["project"] == project), default=0) + 1
        errors = log_.troubles(self.clock() - BACK) if log_ else []
        clip = self._clip(number) if sight else None
        jpeg = self._still(clip) or (picture() if picture else None)
        try:
            return self.shelf.get(self.shelf.add({"n": number, "project": project, "words": tidy(words), "errors": errors[:MOST_ERRORS], "clip": clip["id"] if clip else 0, "open": True, "fixed": 0}, jpeg))
        except GhostModeError:
            if clip:
                self.clips.delete(clip)
            raise

    def _clip(self, number):
        try:
            return self.clips.save(name=f"bug {number}", bug=number)
        except CheddarError as error:       # not recording: the rest is worth keeping all the same
            log.info("a bug without a video: %s", error)
            return None

    def _still(self, clip):
        path = clip and self.store.snapshot_path(clip["picture"])
        return path.read_bytes() if path else None

    def projects(self):
        """Those that have bugs, the one with the newest first."""
        return list(dict.fromkeys(r["project"] for r in self.shelf.rows()))

    def rows(self, project=None, still_open=None):
        """The newest first. `project`: a name, or None for all."""
        return [r for r in self.shelf.rows() if (project is None or r["project"] == project or desk.same_project(r["project"], project)) and (still_open is None or r["open"] == still_open)]

    def get(self, number):
        row = self.shelf.get(number)
        if not row:
            raise CheddarError("That bug isn't there any more.")
        return row

    def describe(self, number, words):
        if self.store.ghost:
            raise GhostModeError
        self.shelf.change(self.get(number)["id"], words=tidy(words))

    def fix(self, number, fixed=True):
        self.shelf.change(self.get(number)["id"], open=not fixed, fixed=self.clock() if fixed else 0)

    def video(self, row):
        """The clip of a bug, or None."""
        try:
            return self.clips.get(row["clip"]) if row["clip"] else None
        except CheddarError:
            return None

    def delete(self, number):
        row = self.get(number)
        clip = self.video(row)
        if clip:
            self.clips.delete(clip)
        self.shelf.remove(row["id"])

    def meant(self, words, project=None, still_open=True):
        """The bugs that somebody means with "door", "3" or "last"."""
        rows, words = self.rows(project, still_open), words.strip()
        if words in ("last", "latest", "newest", ""):
            return rows[:1]
        number = text.value(re.sub(r"^(?:number|no) ", "", words))
        if number is not None:
            return [r for r in rows if r["n"] == number]
        return [r for r in rows if text.coverage(words, r["words"]) >= 0.6]

    def known_project(self, words):
        return pc.closest(words, self.projects(), least=0.7)[0]

    def as_text(self, rows):
        """For GitHub, Trello or a message."""
        return "\n\n".join(self._as_text(r) for r in rows)

    def _as_text(self, row):
        when = datetime.fromtimestamp(row["at"])
        out = [f"- [{' ' if row['open'] else 'x'}] **{shown(row)}** ({row['project'] + ', ' if row['project'] else ''}{when.day} {when:%B %Y, %H:%M})"]
        for e in row["errors"]:
            place, often, what = f" in {e['where']}" if e["where"] else "", f", {e['times']} times" if e["times"] > 1 else "", e["words"].replace("`", "'")
            out.append(f"  - {text.capitalize(e['kind'])}{place}{often}: `{what}`")
        clip = self.video(row)
        return "\n".join(out + ([f"  - Video: {Path(clip['file']).name}"] if clip else []))


def tidy(words):
    return text.capitalize(re.sub(r"\s+", " ", words).strip(" .,:;")[:500])


def shown(row):
    """What to call it when nobody said what happened."""
    return row["words"] or f"Bug {row['n']}"
