"""The two models that say how close words are to words, and words to pictures."""

import logging
import threading

import numpy as np

from . import models
from .detect import Embedder, _session, cpu_threads
from .pieces import Pieces

log = logging.getLogger("cheddar")

WIDE = 768          # numbers for one piece, from either model
LONGEST = 400       # pieces of one text that are looked at
# What a question of no particular kind looks like. A text that is close to all of these is close to anything, which counts against it.
ANY = {"en": ["a letter", "an invoice", "a recipe", "a contract", "my notes", "a school report", "a manual", "a story", "an article about history", "a list", "a bill",
              "a travel plan", "medical results", "an application form", "a certificate", "a science text", "a sports article", "a film review", "a song", "a business letter"],
       "el": ["ένα γράμμα", "ένα τιμολόγιο", "μια συνταγή", "ένα συμβόλαιο", "οι σημειώσεις μου", "ένας έλεγχος σχολείου", "ένα εγχειρίδιο", "μια ιστορία",
              "ένα άρθρο για την ιστορία", "μια λίστα", "ένας λογαριασμός", "ένα σχέδιο ταξιδιού", "ιατρικά αποτελέσματα", "μια αίτηση", "μια βεβαίωση",
              "ένα επιστημονικό κείμενο", "ένα αθλητικό άρθρο", "μια κριτική ταινίας", "ένα τραγούδι", "μια επαγγελματική επιστολή"]}


def unit(rows):
    return rows / np.maximum(np.linalg.norm(rows, axis=1, keepdims=True), 1e-9)


def session(path):
    """On the graphics card if there is one that can, else on the processor."""
    try:
        return _session(path, cpu_threads())
    except Exception as error:          # some cards' drivers can't do all of a model
        log.warning("that model stays on the processor: %s", type(error).__name__)
        import onnxruntime as ort
        return ort.InferenceSession(path, providers=["CPUExecutionProvider"])


class Models:
    """Each part is loaded when it's first needed. `release` lets go of what is only used while reading files."""

    needed = ("meaning", "picture-words", "embedder", "reader", "letters")

    def __init__(self):
        self.lock = threading.RLock()       # one at a time: DirectML can't do two
        self._text = self._words = self._look = None

    def _fetched(self, name):
        files = models.fetch(name)
        return next(p for f, p in files.items() if f.endswith(".onnx")), next((p for f, p in files.items() if f.endswith(".json")), "")

    def text(self, texts):
        """A row of numbers for each text. Questions start with `question`, documents with `document`."""
        with self.lock:
            if self._text is None:
                model, words = self._fetched("meaning")
                self._text = session(model), Pieces(words)
            run, cut = self._text
            out = []
            for said in texts:
                ids = np.array([[2, *cut(said, LONGEST), 1]], np.int64)
                nothing = np.zeros((0, 512), np.float32)
                out.append(run.run(["sentence_embedding"], {"input_ids": ids, "attention_mask": np.ones_like(ids), "image_features": nothing,
                                                            "video_features": nothing, "audio_features": nothing})[0][0])
            return unit(np.stack(out).astype(np.float32))

    def words(self, texts):
        """The same for words that pictures are to be compared with."""
        with self.lock:
            if self._words is None:
                model, words = self._fetched("picture-words")
                self._words = session(model), Pieces(words)
            run, cut = self._words
            ids = np.zeros((len(texts), 64), np.int64)
            for row, said in zip(ids, texts):
                found = [*cut(said.lower(), 63), 1]
                row[:len(found)] = found
            return unit(run.run(["pooler_output"], {"input_ids": ids})[0])

    def pictures(self, pictures):
        with self.lock:
            if self._look is None:
                self._look = Embedder()
            return self._look(pictures)

    def release(self):
        with self.lock:
            self._look = None


def question(words):
    return f"task: search result | query: {words}"


def document(title, words):
    return f"title: {title} | text: {words}"
