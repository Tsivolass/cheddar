"""What is kept about the files, in a file of its own that no backup has, and finding things in it.

A file has pieces, and a piece is a row of numbers: "text" for what is written in a file or what it is called, "look" for what
a picture shows. A question gets numbers of the same kind, and the closest pieces win.
"""

import os
import re
import sqlite3
import threading
from pathlib import Path
from typing import NamedTuple

import numpy as np

from . import meaning, reading, screens

SPACES = ("text", "look")
USUAL = 0.8         # how much of being close to any question at all is taken off, see meaning.ANY
# A document has to be this close, after that is taken off. Of 92 questions per language about 40 documents among 600 other texts, and 23
# about documents that aren't there, this let 1 in 10 of the latter get an answer.
ENOUGH = 0.233
SURE = 0.02         # the first has to be this far before the second, or both are shown
SEEN = 0.10         # for what a picture shows. Of 200 photos, 9 questions in 10 about something that isn't in any stayed below it
NAMED = 0.02        # for a word of the question in the name of the file, if few files have it
TEXTURE = 0.09      # for the look of a texture, after the names found nothing
CLOSE_NAME = 0.30   # for the name of an asset that means the same without having the same word
_NOT = set("file files document documents doc paper papers pdf photo photos picture pictures image images pic pics screenshot scan scanned texture textures sprite sprites "
           "material materials model models sound sounds prefab prefabs asset assets project projects game one some any computer pc folder called named says about "
           "get got find show open word words with from that this".split())


class Found(NamedTuple):
    id: int
    path: str
    kind: str       # doc, photo or asset
    what: str       # of an asset: texture, sprite, material, model, sound or prefab
    project: str
    taken: float
    score: float
    line: str

    @property
    def name(self):
        stem = Path(self.path).stem
        return stem if self.kind == "asset" else re.sub(r"[_]+|(?<=\S)-(?=\S)", " ", stem).strip()


def split_name(name):
    """"stone_moss01" and "StoneMoss" -> "stone moss 01"."""
    return " ".join(re.findall(r"[^\W\d_]+?(?=(?<=[a-zα-ω])[A-ZΑ-Ω]|(?<=[A-ZΑ-Ω])[A-ZΑ-Ω][a-zα-ω]|\d|_|\b)|\d+", name.replace("_", " ")))


def wanted(question):
    """The words of a question that say something about what is looked for, cut so that endings don't matter."""
    return [w if len(w) < 5 or re.search(r"\d", w) else w[:max(4, len(w) - 2)] for w in screens.search_words(question) if w not in _NOT]


def has(word, plain):
    """Does a word in it begin like this?"""
    return re.search(rf"\b{re.escape(word)}", plain) is not None


def line_of(words, ask):
    """The line that shows best why a file was found."""
    lines = words.split("\n")[:400]
    best = max(lines, key=lambda line: sum(has(w, reading.plain(line)) for w in ask), default="")
    return best[:140]


class Index:
    def __init__(self, folder):
        self.file = Path(folder) / "files.db"
        self.lock = threading.RLock()
        self._db = None
        self._loaded = None         # {space: (numbers, numbers of the files)} and the facts of each file

    def _open(self):
        if self._db is None:
            self._db = sqlite3.connect(self.file, timeout=20, check_same_thread=False)
            self._db.executescript("""PRAGMA journal_mode = WAL; PRAGMA synchronous = NORMAL; PRAGMA secure_delete = ON;
                CREATE TABLE IF NOT EXISTS files (id INTEGER PRIMARY KEY, path TEXT UNIQUE, size INTEGER, mtime REAL, kind TEXT, what TEXT, project TEXT, taken REAL, words TEXT);
                CREATE TABLE IF NOT EXISTS pieces (file INTEGER, space TEXT, words TEXT, vector BLOB);
                CREATE INDEX IF NOT EXISTS of_file ON pieces (file);""")
        return self._db

    def close(self):
        with self.lock:
            if self._db is not None:
                self._db.close()
            self._db = self._loaded = None

    def delete(self):
        with self.lock:
            self.close()
            for end in ("", "-wal", "-shm"):
                Path(f"{self.file}{end}").unlink(missing_ok=True)

    def size(self):
        """Bytes on the disk."""
        return sum(os.path.getsize(f"{self.file}{end}") for end in ("", "-wal") if os.path.exists(f"{self.file}{end}"))

    def known(self):
        """{path: (size, when it changed)}"""
        if not self.file.exists():
            return {}
        with self.lock:
            return {p: (s, m) for p, s, m in self._open().execute("SELECT path, size, mtime FROM files")}

    def count(self):
        if not self.file.exists():
            return 0
        with self.lock:
            return self._open().execute("SELECT COUNT(*) FROM files").fetchone()[0]

    def put(self, path, size, mtime, kind, what="", project="", taken=0.0, words="", pieces=()):
        """One file, with [(space, words of the piece, numbers)]. All of it or nothing, so that stopping at any moment is fine."""
        with self.lock, self._open() as db:
            self._drop(db, path)
            number = db.execute("INSERT INTO files (path, size, mtime, kind, what, project, taken, words) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                (path, size, mtime, kind, what, project, taken or mtime, words)).lastrowid
            db.executemany("INSERT INTO pieces (file, space, words, vector) VALUES (?, ?, ?, ?)",
                           [(number, space, said, np.clip(np.rint(v * 127), -127, 127).astype(np.int8).tobytes()) for space, said, v in pieces])
            self._loaded = None

    def _drop(self, db, path):
        for number, in db.execute("SELECT id FROM files WHERE path = ?", (path,)).fetchall():
            db.execute("DELETE FROM pieces WHERE file = ?", (number,))
            db.execute("DELETE FROM files WHERE id = ?", (number,))

    def drop(self, paths):
        if paths:
            with self.lock, self._open() as db:
                for path in paths:
                    self._drop(db, path)
                self._loaded = None

    def get(self, number):
        """(path, kind) or None."""
        if not self.file.exists():
            return None
        with self.lock:
            return self._open().execute("SELECT path, kind FROM files WHERE id = ?", (number,)).fetchone()

    # -- finding ------------------------------------------------------------------------------------------------------

    def _load(self):
        """Everything that a search compares, read once after something changed."""
        with self.lock:
            if self._loaded is None:
                db = self._open()
                facts = {n: (p, k, w, pr, t, reading.plain(split_name(Path(p).stem))) for n, p, k, w, pr, t in
                         db.execute("SELECT id, path, kind, what, project, taken FROM files")}
                spaces = {}
                for space in SPACES:
                    rows = db.execute("SELECT file, rowid, vector FROM pieces WHERE space = ?", (space,)).fetchall()
                    numbers = np.frombuffer(b"".join(r[2] for r in rows), np.int8).reshape(len(rows), meaning.WIDE)
                    spaces[space] = numbers, np.array([r[0] for r in rows], np.int64), np.array([r[1] for r in rows], np.int64)
                self._loaded = facts, spaces
            return self._loaded

    def _best(self, space, ask, less=None):
        """{file: (score, piece)}: how close its closest piece is."""
        numbers, files, pieces = self._load()[1][space]
        if not len(files):
            return {}
        mine = (ask - USUAL * less) if less is not None else ask
        # For rows of length one, (d·q) - a·(d·g) is d·(q - a·g). A few thousand at a time, so that it doesn't need much memory.
        scores = np.concatenate([numbers[i:i + 8192].astype(np.float32) @ mine for i in range(0, len(files), 8192)]) / 127
        order = np.argsort(scores)          # the best of each file comes last and stays
        return {int(f): (float(s), int(p)) for f, s, p in zip(files[order], scores[order], pieces[order])}

    def _found(self, scored, ask, most):
        facts = self._load()[0]
        out = []
        for number, score in sorted(scored.items(), key=lambda s: -s[1])[:most]:
            path, kind, what, project, taken, _ = facts[number]
            with self.lock:
                words = self._open().execute("SELECT words FROM files WHERE id = ?", (number,)).fetchone()
            out.append(Found(number, path, kind, what, project, taken, score, line_of(words[0] if words else "", ask)))
        return out

    def _named(self, ask, allowed):
        """The files that have a word of the question in their name, if only a few have it."""
        facts = self._load()[0]
        out = set()
        for word in (w for w in ask if len(w) >= 4):
            with_it = [n for n in allowed if has(word, facts[n][5])]
            if len(with_it) <= 3:
                out |= set(with_it)
        return out

    def _coded(self, ask):
        """The files in which a booking code, a number plate or the like that was said is written: meaning tells nothing about those."""
        out = set()
        for code in (w for w in ask if len(w) >= 4 and re.search(r"\d", w) and re.search(r"[a-z]", w)):
            with_it = [n for n, in self._open().execute("SELECT id FROM files WHERE words LIKE ? LIMIT 4", (f"%{code}%",))]
            out |= set(with_it) if len(with_it) <= 3 else set()
        return out

    def _fits(self, number, types, since, until):
        path, _, _, _, taken, _ = self._load()[0][number]
        return (not types or path.rpartition(".")[2].lower() in types) and since <= taken <= until

    def documents(self, question, vector, usual, types=(), since=0.0, until=float("inf"), most=8, enough=ENOUGH):
        """What is written in them answers the question. `vector` and `usual` come from meaning's text model."""
        with self.lock:
            facts, ask = self._load()[0], wanted(question)
            scored = {n: s for n, (s, _) in self._best("text", vector, usual).items() if facts[n][1] != "asset" and self._fits(n, types, since, until)}
            for number in self._named(ask, scored):
                scored[number] += NAMED
            for number in self._coded(ask):
                if number in scored:
                    scored[number] = max(scored[number], ENOUGH) + 0.1
            return self._found({n: s for n, s in scored.items() if s >= enough}, ask, most)

    def photos(self, question, vector, since=0.0, until=float("inf"), most=8):
        """What they show answers the question, or what is written in them. `vector` comes from meaning's words for pictures; None: any."""
        with self.lock:
            facts, ask = self._load()[0], wanted(question)
            every = [n for n, f in facts.items() if f[1] == "photo" and self._fits(n, (), since, until)]
            if vector is None or not ask:
                return self._found({n: facts[n][4] for n in every}, ask, most)      # the newest
            looks = self._best("look", vector)
            scored = {n: looks[n][0] for n in every if n in looks and looks[n][0] >= SEEN}
            with self.lock:
                db = self._open()
                for number in every:
                    written = reading.plain(db.execute("SELECT words FROM files WHERE id = ?", (number,)).fetchone()[0])
                    if written and all(has(w, written) for w in ask):
                        scored[number] = max(scored.get(number, 0), SEEN) + 0.05
            return self._found(scored, ask, most)

    def assets(self, question, types=(), vector=None, usual=None, look=None, most=8):
        """Textures, sounds and the like: first those whose names have the words, then those that look like it, then names that mean it."""
        with self.lock:
            facts, ask = self._load()[0], wanted(question)
            every = [n for n, f in facts.items() if f[1] == "asset" and (not types or f[2] in types)]
            if not ask:
                return self._found({n: facts[n][4] for n in every}, ask, most) if types else []
            looks = self._best("look", look) if look is not None else {}
            folders = {}        # of the textures next to a model or a material
            for number, (score, _) in looks.items():
                folder = os.path.dirname(facts[number][0])
                folders[folder] = max(folders.get(folder, 0), score)
            seen = lambda n: looks[n][0] if n in looks else 0.9 * folders.get(os.path.dirname(facts[n][0]), 0) if facts[n][2] in ("model", "material") else 0.0
            scored = {}
            for n in every:
                path, project = facts[n][0], facts[n][3]
                name, around = facts[n][5], reading.plain(split_name(f"{os.path.basename(os.path.dirname(path))} {project}"))
                in_name = sum(has(w, name) for w in ask)
                hits = sum(has(w, name) or has(w, around) for w in ask)
                if in_name and hits >= max(1, round(len(ask) * 0.6)):
                    scored[n] = 2 + hits / len(ask) + 0.1 * in_name / max(1, len(name.split())) + seen(n)
            if len(scored) < most:
                for n in every:
                    if n not in scored and seen(n) >= TEXTURE:
                        scored[n] = 1 + seen(n)
            if not scored and vector is not None:
                close = self._best("text", vector, usual)
                scored = {n: close[n][0] for n in every if n in close and close[n][0] >= CLOSE_NAME}
            return self._found(scored, ask, most)
