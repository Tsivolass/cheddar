"""Reads the files, one at a time, when the computer has nothing better to do."""

import json
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from . import CheddarError, contents, copied, gather, meaning, models
from .index import split_name

log = logging.getLogger("cheddar")

AGAIN = 600             # seconds between two looks for what has changed
PATIENCE = 90           # seconds for one file
EASY = 1.5              # seconds between two files while somebody is using the computer
PIECE, PIECES = 1500, 8     # letters of one piece of a document, and pieces of one document


def pieces_of(words):
    """A document in parts of about a page, cut where a line ends."""
    out, part = [], ""
    for line in (long[i:i + PIECE] for long in words.split("\n") for i in range(0, len(long), PIECE)):
        if part and len(part) + len(line) > PIECE:
            out.append(part)
            part = ""
        part += line + " "
        if len(out) == PIECES:
            break
    return [p.strip() for p in [*out, part] if p.strip()][:PIECES]


class Reading:
    """The process that opens files (filereader.py). A file that takes too long ends it, and the next one starts a new one."""

    def __init__(self, patience=PATIENCE):
        self.patience, self.process = patience, None
        self.answers = None

    def _start(self):
        package = Path(__file__).resolve().parent.parent
        self.process = subprocess.Popen([sys.executable, "-m", "cheddar.filereader"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        env={**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(package), os.environ.get("PYTHONPATH")]))},
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.answers = queue.Queue()

        def listen(out, answers):
            while line := out.readline():
                try:
                    said = json.loads(line)
                    answers.put((said, out.read(said["size"])))
                except (ValueError, KeyError, OSError):
                    break
            answers.put(None)
        threading.Thread(target=listen, args=(self.process.stdout, self.answers), name="file reader", daemon=True).start()

    def __call__(self, path, picture=True):
        """(words, picture or None). ValueError if the file can't be read, or takes too long."""
        if self.process is None or self.process.poll() is not None:
            self._start()
        process, answers = self.process, self.answers       # `stop` may be called meanwhile
        try:
            process.stdin.write(json.dumps({"path": path, "picture": picture}).encode() + b"\n")
            process.stdin.flush()
            found = answers.get(timeout=self.patience)
        except (AttributeError, OSError, ValueError, queue.Empty):
            found = None
        if found is None or "error" in found[0]:
            if found is None:
                self.stop()
            raise ValueError("that file can't be read")
        said, data = found
        return said["words"], cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data else None

    def stop(self):
        process, self.process = self.process, None
        if process:
            process.kill()
            try:
                process.communicate(timeout=10)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass


def _clean(words):
    """Lines that give away a password or a key are not kept."""
    return "\n".join(line for line in words.split("\n") if not copied.gives_away(line))


class Indexer:
    """`folders()` gives [(folder, is it for assets?, name of the project)]."""

    def __init__(self, index, folders, models_=None, reader=None, on=lambda: True, rest=lambda: False, using=lambda: False):
        self.index, self.folders, self.on, self.rest, self.using = index, folders, on, rest, using
        self.models = models_ or meaning.Models()
        self.read = reader or Reading()
        self.state, self.done, self.total, self.trouble, self.full = "waiting", 0, 0, "", False
        self.wake, self.stopping, self.thread = threading.Event(), threading.Event(), None
        self.next = 0.0

    def halted(self):
        return self.stopping.is_set() or not self.on() or self.rest()

    def look(self):
        """Which files are new or changed, and forget those that are gone."""
        found, away = {}, []
        for folder, assets, project in self.folders():
            if not os.path.isdir(folder):
                away.append(os.path.join(folder, ""))       # a drive that isn't plugged in keeps what is known about it
                continue
            for path, size, mtime, kind, what in gather.walk(folder, assets, self.halted):
                if len(found) >= gather.MOST:
                    break
                found.setdefault(path, (size, mtime, kind, what, project))
        if self.halted():
            return []
        self.full = len(found) >= gather.MOST
        known = self.index.known()
        self.index.drop([p for p in known if p not in found and not p.startswith(tuple(away))])
        self.total, self.done = len(found), len(found)
        changed = [(p, *f) for p, f in found.items() if known.get(p) != f[:2]]
        self.done -= len(changed)
        return changed

    def one(self, path, size, mtime, kind, what, project):
        """Read one file and keep what matters. One that can't be opened is kept by its name, and tried again when it changes."""
        title = Path(path).stem
        words, picture, pieces, taken = "", None, [], mtime
        if kind != "asset" or what in ("texture", "sprite"):
            try:
                words, picture = self.read(path, kind == "photo")
            except (ValueError, OSError, cv2.error):
                pass
            words = _clean(words)
        if self.stopping.is_set() or not self.on():
            return              # nothing is kept in ghost mode, and a file that was cut off is read again later
        if picture is not None:
            pieces.append(("look", "", self.models.pictures([picture])[0]))
        if kind == "doc":
            name = re.sub(r"[_-]+", " ", title)
            for part in pieces_of(words) or [name]:
                pieces.append(("text", "", self.models.text([meaning.document(name, part)])[0]))
        elif kind == "photo":
            taken = contents.taken(path, mtime)
            if len(words) > 30:         # there is writing in it, enough to be asked about
                pieces.append(("text", "", self.models.text([meaning.document(title, words[:PIECE])])[0]))
        else:
            named = f"{split_name(title)}, {what} in {split_name(project or os.path.basename(os.path.dirname(path)))}"
            pieces.append(("text", "", self.models.text([meaning.document(split_name(title), named)])[0]))
        self.index.put(path, size, mtime, kind, what, project, taken, words, pieces)

    def pass_(self):
        """Once through everything."""
        changed = self.look()
        if changed:
            self.state = "reading"
            if models.missing(self.models.needed):
                self.fetch()
        for item in changed:
            if self.halted():
                return False
            self.one(*item)
            self.done += 1
            if self.using():
                self.stopping.wait(EASY)
        return not self.halted()

    def fetch(self):
        self.state = "downloading"
        for name in self.models.needed:
            models.fetch(name)
        self.state = "reading"

    def step(self):
        """What the thread does each time it wakes up."""
        asked = self.wake.is_set()
        self.wake.clear()
        if not self.on():
            self.state = "off"
        elif self.rest():
            self.state = "resting"
        elif asked or time.monotonic() >= self.next:
            try:
                if models.missing(self.models.needed):
                    self.fetch()
                if self.pass_():
                    self.next, self.state, self.trouble = time.monotonic() + AGAIN, "ready", ""
                    self.read.stop()
                    self.models.release()
            except CheddarError as error:
                self.trouble, self.state, self.next = str(error), "waiting", time.monotonic() + AGAIN
            except Exception as error:      # the names of files stay out of the log
                log.error("reading your files failed: %s", type(error).__name__)
                self.trouble, self.state, self.next = "Something went wrong while I read your files.", "waiting", time.monotonic() + AGAIN

    def start(self):
        self.stopping.clear()       # one that was still downloading when it was told to stop carries on
        if self.thread and self.thread.is_alive():
            return
        self.thread = threading.Thread(target=self._run, name="file index", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.wake.set()
        self.read.stop()
        if self.thread:
            self.thread.join(10)

    def _run(self):
        while not self.stopping.is_set():
            self.wake.wait(5)
            if not self.stopping.is_set():
                self.step()
