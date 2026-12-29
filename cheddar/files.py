"""Finding files by what is in them: what is switched on, where to look, and what was found last."""

import os
import re
import subprocess
import time
from pathlib import Path

from . import CheddarError, gather, meaning, pc
from .index import ENOUGH, Index
from .indexer import Indexer

STATE, FOLDERS, ASSET_FOLDERS = "file search", "file folders", "asset folders"
FRESH = 180         # seconds for which "open it" means what was just found
DOWNLOAD = "about 510 MB"      # words for pictures and texts; the rest the cameras have already


class Files:
    def __init__(self, store, computer, playing=lambda: False, models=None, reader=None, clock=time.time, idle=None):
        self.store, self.computer, self.clock = store, computer, clock
        self.idle = idle or computer.idle
        self.index = Index(store.folder)
        self.models = models or meaning.Models()
        self.indexer = Indexer(self.index, self.folders, self.models, reader, on=lambda: self.on and not store.ghost, rest=playing, using=self._using)
        self.found, self.chosen, self.at, self.asked = [], 0, 0.0, ""
        self._usual = {}

    @property
    def on(self):
        return self.store.get_state(STATE, False)

    def _using(self):
        idle = self.idle()
        return idle is not None and idle < 60

    def switch(self, on):
        self.store.set_state(STATE, bool(on))
        if on:
            self.indexer.next = 0.0
            self.start()
            self.indexer.wake.set()
        else:
            self.stop()
            self.clear()

    def clear(self):
        """Everything that was read from the files. The files themselves aren't touched."""
        self.found, self.asked = [], ""
        self.index.delete()

    def start(self):
        if self.on and not (self.indexer.thread and self.indexer.thread.is_alive()):
            self.indexer.start()

    def stop(self):
        self.indexer.stop()
        self.index.close()

    # -- where to look ------------------------------------------------------------------------------------------------

    def chosen_folders(self):
        kept = self.store.get_state(FOLDERS, None)
        return gather.usual_folders(self.computer) if kept is None else kept

    def folders(self):
        """[(folder, is it for assets?, project)]"""
        out = [(f, False, "") for f in self.chosen_folders()]
        out += [(str(Path(where) / "Assets"), True, name) for name, where, _ in self.computer.unity_projects()]
        return out + [(f, True, Path(f).name) for f in self.store.get_state(ASSET_FOLDERS, [])]

    def add_folder(self, asked, assets=False):
        folder = Path(os.path.expanduser(asked.strip().strip('"')))
        if not folder.is_absolute() or not folder.is_dir():
            raise CheddarError("I can't find that folder. Give its whole path, like C:\\Users\\you\\Pictures.")
        if folder == Path(folder.anchor):
            raise CheddarError("That is a whole drive. Pick a folder on it.")
        kept = self.store.get_state(ASSET_FOLDERS, []) if assets else self.chosen_folders()
        self.store.set_state(ASSET_FOLDERS if assets else FOLDERS, list(dict.fromkeys([*kept, str(folder)])))
        self._changed()

    def remove_folder(self, folder, assets=False):
        kept = self.store.get_state(ASSET_FOLDERS, []) if assets else self.chosen_folders()
        self.store.set_state(ASSET_FOLDERS if assets else FOLDERS, [f for f in kept if f != folder])
        self._changed()

    def _changed(self):
        self.indexer.next = 0.0
        self.indexer.wake.set()

    # -- finding ------------------------------------------------------------------------------------------------------

    def _meaning(self, words):
        """What the text model makes of a question, and of questions of no particular kind in its language."""
        language = "el" if re.search("[α-ωΑ-Ω]", words) else "en"
        if language not in self._usual:
            self._usual[language] = self.models.text([meaning.question(w) for w in meaning.ANY[language]]).mean(0)
        return self.models.text([meaning.question(words)])[0], self._usual[language]

    def search(self, words, kind="doc", types=(), since=0.0, until=float("inf"), enough=ENOUGH, also=""):
        """kind: "doc", "photo" or "asset". `types` are endings of files, or of assets what they are.

        `also` is the same question in Greek, if it was asked so: what is written in Greek is found more surely with it."""
        words = words.strip()[:300]
        if not self.index.count():
            found = []
        elif kind == "photo":
            found = self.index.photos(words, self.models.words([words])[0] if words else None, since, until)
        elif kind == "asset":
            vector, usual = self._meaning(words) if words else (None, None)
            found = self.index.assets(words, types, vector, usual, self.models.words([words])[0] if words else None)
        else:
            best = {}
            for said in filter(None, (words, also.strip()[:300])):
                for f in self.index.documents(said, *self._meaning(said), types, since, until, enough=enough):
                    best[f.id] = max(f, best.get(f.id, f), key=lambda found: found.score)
            found = sorted(best.values(), key=lambda f: -f.score)[:8] if words else []
        self.found, self.chosen, self.at, self.asked = found, 0, self.clock(), words
        return found

    def busy(self):
        """Is there still something to read?"""
        return self.indexer.state in ("waiting", "downloading", "reading", "resting") and not (self.index.count() and self.indexer.done >= self.indexer.total)

    def recent(self):
        return self.found if self.clock() - self.at < FRESH else []

    # -- opening ------------------------------------------------------------------------------------------------------

    def open(self, number, folder=False):
        kept = self.index.get(number)
        if not kept or not os.path.isfile(kept[0]):
            raise CheddarError("That file isn't there any more.")
        path = kept[0]
        if not folder:
            self.computer.show(path)
        elif pc.WINDOWS:
            subprocess.Popen(f'explorer /select,"{path}"')      # a name on Windows can't have a quote in it
        else:
            self.computer.show(os.path.dirname(path))

    def status(self):
        return {"on": self.on, "state": self.indexer.state if self.on else "off", "done": self.indexer.done, "total": self.indexer.total,
                "trouble": self.indexer.trouble if self.on else "", "count": self.index.count(), "bytes": self.index.size(), "full": self.indexer.full, "download": DOWNLOAD}
