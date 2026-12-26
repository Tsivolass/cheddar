"""Finding objects in a picture, and telling individual objects apart.

`Detector` says "there is a cup here". `Embedder` turns a crop into a vector so
that a taught object ("my blue mug") can be told apart from other cups.
Both run on this computer through ONNX Runtime, on the graphics card if `cheddar gpu` set that up.
"""

import os
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from . import graphics, models

PERSON = 1

# Objects365 class number -> what you would call it at home. Classes that make no
# sense in a room (trucks, giraffes, hurdles) are left out so they can never be
# reported by mistake.
NAMES = {
    2: "shoes", 4: "shoes", 23: "shoes", 30: "boots", 46: "slippers", 52: "sandals", 58: "high heels",
    3: "chair", 5: "hat", 7: "lamp", 8: "glasses", 9: "bottle", 10: "desk", 11: "cup", 13: "shelf",
    14: "handbag", 15: "bracelet", 16: "plate", 17: "picture", 18: "helmet", 19: "book", 20: "gloves",
    21: "storage box", 24: "flowers", 25: "bench", 26: "plant", 27: "bowl", 29: "pillow", 31: "vase",
    32: "microphone", 33: "necklace", 34: "ring", 36: "wine glass", 37: "belt", 38: "screen", 39: "backpack",
    40: "umbrella", 42: "speaker", 43: "watch", 44: "tie", 45: "trash can", 47: "bicycle", 48: "stool",
    49: "bucket", 51: "couch", 53: "basket", 54: "drum", 55: "pen", 60: "guitar", 61: "carpet",
    62: "cell phone", 64: "camera", 65: "can", 70: "towel", 71: "stuffed toy", 72: "candle", 74: "laptop",
    76: "bed", 77: "faucet", 80: "mirror", 81: "power outlet", 82: "sink", 83: "apple", 84: "air conditioner",
    85: "knife", 89: "fork", 92: "tripod", 94: "spoon", 95: "clock", 96: "pot", 98: "cake", 99: "table",
    101: "hanger", 102: "whiteboard", 103: "napkin", 105: "orange", 106: "toiletries", 107: "keyboard",
    111: "fan", 113: "banana", 114: "baseball glove", 116: "mouse", 119: "football", 121: "suitcase",
    122: "nightstand", 123: "teapot", 124: "telephone", 126: "headphones", 130: "scooter", 131: "stroller",
    133: "remote", 134: "fridge", 135: "oven", 136: "lemon", 139: "security camera", 141: "jug", 143: "piano",
    146: "skateboard", 150: "stove", 154: "toilet", 157: "ball", 160: "computer", 161: "toilet paper",
    162: "cleaning spray", 163: "chopsticks", 164: "microwave", 167: "cutting board", 168: "coffee table",
    169: "side table", 170: "scissors", 171: "marker", 173: "ladder", 176: "radiator", 178: "basketball",
    185: "violin", 187: "fire extinguisher", 191: "power adapter", 192: "bathtub", 195: "briefcase",
    197: "cigarette", 198: "paint brush", 203: "extension cord", 205: "tennis racket", 206: "folder",
    208: "earphones", 209: "mask", 210: "kettle", 214: "coffee machine", 219: "projector",
    221: "washing machine", 223: "printer", 226: "tissues", 227: "toothbrush", 232: "scale", 233: "trophy",
    236: "blender", 239: "wallet", 243: "tape", 244: "tablet", 245: "cosmetics", 252: "keys", 255: "medal",
    257: "brush", 270: "broom", 276: "router", 277: "playing cards", 278: "toaster", 282: "notes",
    284: "pliers", 285: "CD", 287: "hammer", 291: "flask", 293: "screwdriver", 294: "soap", 295: "recorder",
    300: "ruler", 303: "globe", 304: "chips", 307: "stapler", 315: "rice cooker", 317: "calculator",
    323: "dumbbell", 328: "electric drill", 329: "hair dryer", 333: "lighter", 335: "board game", 336: "mop",
    344: "pencil case", 347: "binoculars", 349: "barbell", 352: "comb", 355: "table tennis paddle",
    356: "makeup brush", 358: "eraser", 362: "lipstick", 363: "makeup mirror",
}

# Big things that stay put. They describe where other things are, and are never
# reported as lost, moved or gathering dust.
FURNITURE = {
    "chair", "desk", "shelf", "bench", "screen", "couch", "carpet", "bed", "mirror", "sink", "air conditioner",
    "table", "whiteboard", "nightstand", "fridge", "oven", "stove", "toilet", "coffee table", "side table",
    "radiator", "bathtub", "washing machine", "microwave", "piano", "power outlet", "faucet", "lamp", "stool",
    "picture", "clock", "trash can", "fan", "plant", "computer", "printer",
}

# A person wears one of these at a time, so a second one on the same person is the same one seen twice.
WORN_ONCE = {"necklace", "glasses", "hat", "helmet", "tie", "belt", "headphones", "mask", "backpack", "medal", "watch"}

# Names the detector mixes up with each other. A track may flip between these
# without being treated as a different object.
CONFUSABLE = [
    {"desk", "table", "coffee table", "side table", "nightstand", "shelf"},
    {"cell phone", "remote", "tablet", "telephone", "power adapter", "calculator", "recorder"},
    {"cup", "bowl", "wine glass", "vase", "can", "bottle", "jug", "flask", "bucket", "pot"},
    {"wallet", "handbag", "briefcase", "backpack", "storage box", "folder", "pencil case", "book", "notes"},
    {"shoes", "slippers", "sandals", "boots", "high heels"},
    {"screen", "laptop", "picture", "mirror", "whiteboard", "tablet"},
    {"pen", "marker", "screwdriver", "brush", "comb", "toothbrush", "lighter", "makeup brush", "lipstick"},
    {"headphones", "earphones", "keys", "watch", "bracelet", "necklace", "ring", "glasses"},
    {"toiletries", "cosmetics", "bottle", "soap", "cleaning spray", "can"},
    {"pillow", "stuffed toy", "towel", "hat", "gloves", "napkin", "tissues"},
    {"chair", "stool", "bench", "couch"},
]


def confusable(a, b):
    return a == b or any(a in group and b in group for group in CONFUSABLE)


@dataclass
class Detection:
    name: str       # home name, or "person"
    score: float
    box: tuple      # x1, y1, x2, y2 as fractions of the picture
    taught: str = ""  # set when it was recognised as something the user taught


def iou(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def overlap(inner, outer):
    """Fraction of `inner` that is covered by `outer`."""
    w = min(inner[2], outer[2]) - max(inner[0], outer[0])
    h = min(inner[3], outer[3]) - max(inner[1], outer[1])
    area = (inner[2] - inner[0]) * (inner[3] - inner[1])
    return max(0.0, w) * max(0.0, h) / area if area > 0 else 0.0


def suppress(detections, threshold=0.6):
    """Keep the best of each cluster of overlapping boxes, whatever the names."""
    kept = []
    for d in sorted(detections, key=lambda d: -d.score):
        if all(iou(d.box, k.box) < (threshold if confusable(d.name, k.name) else 0.85) for k in kept):
            kept.append(d)
    return kept


def _session(path, threads):
    import onnxruntime as ort
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    options.log_severity_level = 3
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")  # do not burn CPU between frames
    providers = graphics.providers()
    if providers[0] == "DmlExecutionProvider":
        options.enable_mem_pattern = False  # DirectML can't have it
    return ort.InferenceSession(path, options, providers=providers)


def best_size():
    """The detector that this computer is fast enough for."""
    return "medium" if graphics.providers()[0] == "CPUExecutionProvider" else "large"


def cpu_threads():
    return max(1, min(4, (os.cpu_count() or 2) - 1))


class Detector:
    SIZE = 640

    FILES = {"small": "detector-small", "medium": "detector", "large": "detector-large"}

    def __init__(self, size=None):
        """`size`: small, medium or large. None is large on a graphics card and medium on a processor, which would take a second for a picture."""
        self.size = size or best_size()
        self.session = self._load()
        if size is None and self.size == "large" and not graphics.on_card(self.session):
            self.size = "medium"
            self.session = self._load()
        self.classes = np.array([PERSON, *NAMES])
        self.names = ["person", *NAMES.values()]

    def _load(self):
        return _session(next(iter(models.fetch(self.FILES[self.size]).values())), cpu_threads())

    def _run(self, bgr, minimum):
        x = cv2.resize(bgr, (self.SIZE, self.SIZE), interpolation=cv2.INTER_LINEAR)
        x = cv2.cvtColor(x, cv2.COLOR_BGR2RGB).astype(np.float32).transpose(2, 0, 1)[None] / 255
        logits, boxes = self.session.run(["logits", "pred_boxes"], {"pixel_values": x})
        scores = 1 / (1 + np.exp(-logits[0][:, self.classes]))
        best = scores.argmax(1)
        out = []
        for i in np.flatnonzero(scores.max(1) >= minimum):
            cx, cy, w, h = map(float, boxes[0][i])
            box = tuple(min(1.0, max(0.0, v)) for v in (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2))
            if box[2] - box[0] > 0.002 and box[3] - box[1] > 0.002:
                out.append(Detection(self.names[best[i]], float(scores[i, best[i]]), box))
        return out

    def quick(self, bgr, minimum=0.15):
        """One look at the whole picture."""
        return suppress(self._run(bgr, minimum))

    def careful(self, bgr, minimum=0.15, grid=2, margin=0.2, between=lambda: None):
        """The whole picture plus overlapping close-ups, which is how small things get found.
        `between` is called before each close-up."""
        height, width = bgr.shape[:2]
        found = self._run(bgr, minimum)
        tile_w = int(width / (grid - (grid - 1) * margin))
        tile_h = int(height / (grid - (grid - 1) * margin))
        for row in range(grid):
            for col in range(grid):
                x = col * (width - tile_w) // (grid - 1)
                y = row * (height - tile_h) // (grid - 1)
                between()
                for d in self._run(bgr[y:y + tile_h, x:x + tile_w], minimum):
                    x1, y1, x2, y2 = d.box
                    # Half an object at the edge of a close-up looks like something else.
                    cut = ((x1 < 0.01 and x > 0) or (y1 < 0.01 and y > 0)
                           or (x2 > 0.99 and x + tile_w < width - 1) or (y2 > 0.99 and y + tile_h < height - 1))
                    if cut or (x2 - x1) * (y2 - y1) > 0.35:
                        continue
                    d.box = ((x + x1 * tile_w) / width, (y + y1 * tile_h) / height,
                             (x + x2 * tile_w) / width, (y + y2 * tile_h) / height)
                    found.append(d)
        return suppress(found)


def crop(bgr, box, margin=0.08):
    height, width = bgr.shape[:2]
    mx, my = (box[2] - box[0]) * margin, (box[3] - box[1]) * margin
    x1, x2 = int(max(0, box[0] - mx) * width), int(np.ceil(min(1, box[2] + mx) * width))
    y1, y2 = int(max(0, box[1] - my) * height), int(np.ceil(min(1, box[3] + my) * height))
    return bgr[y1:max(y2, y1 + 1), x1:max(x2, x1 + 1)]


class Words:
    """A second opinion about what the detector calls something, from the model that compares pictures.

    On its own it is the worse of the two, so it never changes a name. But when it disagrees, there is good reason for doubt.
    Measured on 767 things (no furniture) in 213 photos of homes, where the detector's word was right for 86 in 100: this doubts
    74 in 100 of the wrong ones and 18 in 100 of the right ones, and of those that it doesn't doubt 95 in 100 are right.
    The limit was chosen on half of the photos, and did as well on the other half.
    """

    LEAD = 0.08     # how far ahead another word may be of the detector's: this much for each point it is surer than 0.4

    # Words that people use for the same thing don't count as disagreeing.
    SAME = [{"shelf", "cabinet", "drawer", "storage box"}, {"bottle", "water bottle", "jar", "protein shaker"},
            {"glasses", "sunglasses"}, {"clock", "alarm clock"}, {"handbag", "bag", "tote bag", "shopping bag"},
            {"book", "magazine", "newspaper"}, {"stuffed toy", "toy", "doll"}]

    def __init__(self):
        with np.load(Path(__file__).parent / "words.npz") as kept:
            self.words, self.vectors = kept["words"].tolist(), kept["vectors"].astype(np.float32)

    def doubt(self, name, vector, score):
        """Does another word suit this crop better than `name`, which the detector gave it with this score? Which one is
        no use: that is the right word for only 1 in 10."""
        if vector is None or name not in self.words or len(vector) != self.vectors.shape[1]:
            return False
        fits = self.vectors @ vector
        same = {w for group in self.SAME if name in group for w in group} | {name}
        best = max(fit for fit, w in zip(fits, self.words) if w not in same)
        return bool(best - fits[self.words.index(name)] > self.LEAD * (score - 0.4))


class Embedder:
    SIZE = 256

    def __init__(self):
        self.session = _session(models.fetch("embedder")["embedder.onnx"], cpu_threads())

    def __call__(self, crops):
        """Unit vectors, one row per crop; compare them with a dot product."""
        batch = []
        for image in crops:
            height, width = image.shape[:2]
            side = max(height, width)
            square = np.full((side, side, 3), 124, np.uint8)
            y, x = (side - height) // 2, (side - width) // 2
            square[y:y + height, x:x + width] = image
            method = cv2.INTER_AREA if side > self.SIZE else cv2.INTER_CUBIC
            rgb = cv2.cvtColor(cv2.resize(square, (self.SIZE, self.SIZE), interpolation=method), cv2.COLOR_BGR2RGB)
            batch.append((rgb.astype(np.float32) / 127.5 - 1).transpose(2, 0, 1))
        vectors = self.session.run(["pooler_output"], {"pixel_values": np.stack(batch)})[0]
        return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)
