"""Videos of the last moments of a game: saving, finding, playing and deleting them. They are ordinary files in Videos/Cheddar."""

import logging
import threading
import time
from datetime import datetime
from pathlib import Path

from . import CheddarError, text, tools
from .handover import safe_name
from .store import GhostModeError

log = logging.getLogger("cheddar")

USUAL = 30              # seconds, if nobody says how many


class Clips:
    def __init__(self, store, recorder, computer, clock=time.time):
        self.store, self.recorder, self.computer, self.clock = store, recorder, computer, clock
        self.shelf = tools.Shelf(store, "clip")
        self.lock = threading.Lock()

    @property
    def folder(self):
        return Path(self.computer._folder("Videos")) / "Cheddar"

    def save(self, seconds=USUAL, name="", **more):
        """Make a video of the last seconds. Returns its row. `name`: what to put after the name of the game."""
        if self.store.ghost:
            raise GhostModeError
        cut = self.recorder.cut(seconds)
        with self.lock:
            game, when = cut.sight.name or "Game", datetime.fromtimestamp(self.clock())
            stem = safe_name(f"{game} {name}".strip())[:80].rstrip(" .") + f" {when:%Y-%m-%d %H.%M.%S}"
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                target = next(p for p in (self.folder / f"{stem}{n}.mp4" for n in ("", *(f" ({n})" for n in range(2, 100)))) if not p.exists())
                cut.save(self.recorder.tool, target)
                size = target.stat().st_size
            except OSError as error:
                log.warning("a clip couldn't be saved: %s", error)
                raise CheddarError("I couldn't save the video. Is the disk full?") from None
            try:
                return self.shelf.get(self.shelf.add({"file": str(target), "game": game, "seconds": round(cut.seconds), "size": size, **more}, self.still(target)))
            except GhostModeError:
                target.unlink(missing_ok=True)
                raise

    def still(self, file):
        """A picture from the end of a video, or None."""
        try:
            return self.recorder.tool.result(["-sseof", "-0.5", "-i", str(file), "-frames:v", "1", "-vf", "scale='min(960,iw)':-2", "-q:v", "4", "-f", "mjpeg", "pipe:1"], seconds=20) or None
        except CheddarError:
            return None

    def rows(self):
        """Those whose file is still there, the newest first."""
        return [r for r in self.shelf.rows() if Path(r["file"]).is_file()]

    def get(self, number):
        row = self.shelf.get(number)
        if not row or not Path(row["file"]).is_file():
            raise CheddarError("That video isn't there any more.")
        return row

    def last(self):
        rows = self.rows()
        if not rows:
            raise CheddarError("There are no clips yet.")
        return rows[0]

    def play(self, row):
        self.computer.show(row["file"])

    def show(self, row):
        self.computer.show(Path(row["file"]).parent)

    def delete(self, row):
        try:
            Path(row["file"]).unlink(missing_ok=True)
        except OSError:
            raise CheddarError("I can't delete that video while something is using it.") from None
        self.shelf.remove(row["id"])

    def tidy(self):
        """Forget those that somebody deleted by hand. Not if the whole folder is away, as on a disk that isn't plugged in."""
        if self.folder.is_dir():
            for row in self.shelf.rows():
                if not Path(row["file"]).is_file():
                    self.shelf.remove(row["id"])

    def in_words(self):
        rows = self.rows()
        if not rows:
            return "There are no clips yet."
        first = rows[0]
        return f"{text.capitalize(text.pluralize(len(rows), 'clip'))}. The last one is from {first['game']}, {text.humanize(first['at'])}."
