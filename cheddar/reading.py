"""Reads writing in a picture, on this computer: on paper, on the screen. Latin and Greek letters.

PaddleOCR's small models (Apache 2.0): one finds lines of text, the other reads them.
"""

import logging
import re
import threading
import unicodedata

import cv2
import numpy as np

from . import models

log = logging.getLogger("cheddar")

INK, SURE, GROW = 0.3, 0.6, 1.5         # as PaddleOCR uses them
LEAST = 0.6                             # a line that is read less surely than this is left out
MOST = 400                              # lines
MEAN, SPREAD = np.array([0.485, 0.456, 0.406], np.float32), np.array([0.229, 0.224, 0.225], np.float32)


class Reader:
    def __init__(self):
        import onnxruntime as ort
        options = ort.SessionOptions()
        options.intra_op_num_threads, options.log_severity_level = 2, 3
        files = {**models.fetch("reader"), **models.fetch("letters")}
        self.finder, self.reader = (ort.InferenceSession(files[f], options, providers=["CPUExecutionProvider"]) for f in ("text-finder.onnx", "text-reader.onnx"))
        self.letters = ["", *_letters(open(files["text-letters.yml"], encoding="utf-8").read()), " "]
        self.lock = threading.Lock()

    def lines(self, picture, longest=1280, tall=0.0):
        """[(words, box)] from top to bottom. The box is left, top, right, bottom as fractions of the picture. `tall`: leave out what is lower than this part of the picture."""
        with self.lock:
            corners = [c for c in self._find(picture, longest) if np.ptp(c[:, 1]) >= tall * picture.shape[0]]
            words = self._read([_cut(picture, c) for c in corners])
        height, width = picture.shape[:2]
        turns = [np.arctan2(*(c[1] - c[0])[::-1]) for c in corners if np.ptp(c[:, 0]) > 3 * np.ptp(c[[0, 3], 1])]
        turn = float(np.median(turns)) if turns else 0.0       # a page that is held at an angle
        flat = np.array([[np.cos(turn), -np.sin(turn)], [np.sin(turn), np.cos(turn)]], np.float32)
        out = []
        for said, c in zip(words, corners):
            if said:
                (x1, y1), (x2, y2), straight = c.min(0), c.max(0), c @ flat
                out.append((said, (max(0.0, x1 / width), max(0.0, y1 / height), min(1.0, x2 / width), min(1.0, y2 / height)), (*straight.min(0), *straight.max(0))))
        return [line[:2] for row in _rows(out) for line in row]

    def text(self, picture, longest=1280):
        """One line for each row on the page: "Total  12.50"."""
        out, last = [], None
        for words, box in self.lines(picture, longest):
            if last and box[0] > last[0] and (box[1] + box[3]) / 2 < last[3] + 0.5 * (last[3] - last[1]):
                out[-1] += "  " + words
            else:
                out.append(words)
            last = box
        return "\n".join(out)

    def _find(self, picture, longest):
        height, width = picture.shape[:2]
        scale = min(longest / max(height, width), 3.0)
        tall, wide = (max(32, round(v * scale / 32) * 32) for v in (height, width))
        small = cv2.resize(picture, (wide, tall), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
        ink = self.finder.run(None, {"x": ((small.astype(np.float32) / 255 - MEAN) / SPREAD).transpose(2, 0, 1)[None]})[0][0, 0]
        shapes, _ = cv2.findContours((ink > INK).astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        out = []
        for shape in shapes[:MOST * 3]:
            middle, (w, h), turn = cv2.minAreaRect(shape)
            if min(w, h) < 2:
                continue
            x, y, bw, bh = cv2.boundingRect(shape)
            mask = np.zeros((bh, bw), np.uint8)
            cv2.fillPoly(mask, [shape - [x, y]], 1)
            if cv2.mean(ink[y:y + bh, x:x + bw], mask)[0] < SURE:
                continue
            grow = w * h * GROW / (w + h)       # half of what is added to each side
            box = cv2.boxPoints((middle, (w + grow, h + grow), turn)) * [width / wide, height / tall]
            if min(np.linalg.norm(box[0] - box[1]), np.linalg.norm(box[1] - box[2])) >= 5:
                out.append(_upright(box.astype(np.float32)))
        return out[:MOST]

    def _read(self, cuts):
        """The words in each cut-out. Those of about the same length go together."""
        out = [""] * len(cuts)
        order = sorted(range(len(cuts)), key=lambda i: cuts[i].shape[1])
        for start in range(0, len(order), 6):
            some = order[start:start + 6]
            wide = max(64, cuts[some[-1]].shape[1])
            batch = np.zeros((len(some), 3, 48, wide), np.float32)
            for row, i in zip(batch, some):
                row[:, :, :cuts[i].shape[1]] = (cuts[i].astype(np.float32) / 127.5 - 1).transpose(2, 0, 1)
            for i, scores in zip(some, self.reader.run(None, {"x": batch})[0]):
                best = scores.argmax(1)
                keep = (best > 0) & np.r_[True, best[1:] != best[:-1]]
                if keep.any() and scores[keep, best[keep]].mean() >= LEAST:
                    out[i] = one_alphabet("".join(self.letters[b] for b in best[keep]).strip())
        return out


def _letters(words):
    """The list of letters in a model's description, one on each line."""
    out = []
    for line in words.split("character_dict:", 1)[1].splitlines()[1:]:
        if not line.startswith("  - "):
            break
        letter = line[4:]
        out.append(letter[1:-1].replace("''", "'") if letter[:1] == "'" and len(letter) > 2 else letter)
    return out


def _upright(box):
    """Corners from the top left one, clockwise, so that the writing runs from left to right."""
    order = box[np.argsort(box[:, 0], kind="stable")]
    left, right = order[:2][np.argsort(order[:2, 1])], order[2:][np.argsort(order[2:, 1])]
    return np.array([left[0], right[0], right[1], left[1]], np.float32)


def _cut(picture, box):
    wide, tall = np.linalg.norm(box[0] - box[1]), np.linalg.norm(box[0] - box[3])
    if tall > 1.6 * wide:       # writing that runs upwards
        box, wide, tall = np.roll(box, 1, 0), tall, wide
    width = int(np.clip(round(48 * wide / max(tall, 1)), 16, 2400))
    corners = np.array([[0, 0], [width, 0], [width, 48], [0, 48]], np.float32)
    return cv2.warpPerspective(picture, cv2.getPerspectiveTransform(box, corners), (width, 48), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def _same_row(a, b):
    return min(a[3], b[3]) - max(a[1], b[1]) > 0.5 * min(a[3] - a[1], b[3] - b[1])


def _rows(lines):
    """[[what is next to each other], ...] from top to bottom. The third part of a line is its box on a straightened page."""
    out = []
    for line in sorted(lines, key=lambda row: (row[2][1] + row[2][3]) / 2):
        if out and _same_row(out[-1][-1][2], line[2]):
            out[-1].append(line)
        else:
            out.append([line])
    return [sorted(row, key=lambda r: r[2][0]) for row in out]


# Letters that look the same in both alphabets, which the reader mixes up.
GREEK, LATIN = "ΑΒΕΖΗΙΚΜΝΟΡΤΥΧαικνορυχ", "ABEZHIKMNOPTYXaikvopux"
_TO_LATIN, _TO_GREEK = str.maketrans(GREEK, LATIN), str.maketrans(LATIN, GREEK)
_ONLY_GREEK, _ONLY_LATIN = re.compile("(?![%s])[\u0370-\u03ff]" % GREEK), re.compile("(?![%s])[A-Za-z]" % LATIN)


def one_alphabet(words):
    """"CΟΜΡUΤER" with Greek letters in it is "COMPUTER"."""
    def fix(word):
        word = word[0]
        greek, latin = len(_ONLY_GREEK.findall(word)), len(_ONLY_LATIN.findall(word))
        return word.translate(_TO_LATIN) if latin > greek else word.translate(_TO_GREEK) if greek > latin else word
    return re.sub(r"[^\W\d_]{2,}", fix, words)


def plain(words):
    """For searching: small letters without accents, and one alphabet for the letters that both have."""
    words = "".join(c for c in unicodedata.normalize("NFD", words) if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", words.upper().translate(_TO_LATIN).lower().replace("ς", "σ")).strip()


_reader, _making = None, threading.Lock()


def reader():
    """The one that everything shares. Fetched when it's first needed."""
    global _reader
    with _making:
        if _reader is None:
            _reader = Reader()
        return _reader
