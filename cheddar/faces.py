"""Finding faces, and recognising the ones whose owners agreed to be remembered.

`Faces` finds faces and turns each into a vector, `who` compares one with the
people Cheddar was introduced to, and `Sightings` waits for several looks to
agree before believing it. Everything runs on this computer.

This is a convenience, not a lock: a photograph of somebody passes for them.
Nothing in here saves anything. Only store vectors of people who agreed to it,
and let go of everybody else's as soon as the look is over.
"""

from collections import deque
from dataclasses import dataclass, field

import cv2
import numpy as np

from . import models
from .detect import _session, cpu_threads, iou

UNKNOWN = "unknown"  # seen well, several times, and matches nobody
UNSURE = ""          # can't tell yet

# Measured on Labeled Faces in the Wild, shrunk, blurred, dimmed and saved as JPEG like a
# webcam would, with five clear examples of each of 256 people. "Usable" is how many looks were good
# enough to try; "named" is how many of those then got the right name in one look:
#   face width in pixels   100    60    40    30
#   usable                 97%   95%   86%   61%
#   named                  99%   98%   94%   76%   (three examples, 423 people: 97, 95, 89, 67)
# A stranger was taken for one given person about twice in a million looks. On photos of 31
# people who are not celebrities it was 3 in 10,000, all from one lookalike pair; at 0.50 it
# was 17 in 10,000, hence the stricter limit. Faces learned from one angle are often not
# recognised from another, so examples should include both sides. Relatives were not tested,
# and in a tiny set of 24 people from African countries, with one or two examples each, it
# named only about half of the good looks.
# AuraFace, seven times larger, was worse: at one false match in 10,000 it knew 89% of 40
# pixel faces and 56% of 30 pixel ones, against 98% and 89%.
MATCH = 0.55         # likeness needed to give a face a name
LEAD = 0.10          # and this far ahead of the runner-up, since relatives look alike
STRANGER = 0.25      # below this for everybody known, it is somebody else

# Where the eyes, nose and corners of the mouth must be in the 112 pixel square SFace was trained on.
LANDMARKS = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655], [70.7299, 92.2041]])


@dataclass
class Face:
    box: tuple       # x1, y1, x2, y2 as fractions of the picture
    vector: object   # unit vector, or None when too small, blurred or turned away to say whose it is
    quality: float   # 0 to 1


class Faces:
    WHOLE = (960, 540)
    CLOSE = (320, 320)
    MIN_SCORE = 0.7
    # The length of SFace's vector before scaling it to 1 turns out to say how good a
    # look it got, better than the size or sharpness of the face does. It also weeds out
    # things that are not faces: of 43 found in 1122 photos of objects, it trusted one.
    WORST, BEST = 6.0, 14.0
    GOOD_ENOUGH = 0.5

    def __init__(self):
        paths = models.fetch("faces")
        self.finders = {size: cv2.FaceDetectorYN.create(paths["face-finder.onnx"], "", size, self.MIN_SCORE, 0.3, 50)
                        for size in (self.WHOLE, self.CLOSE)}
        self.session = _session(paths["face-vector.onnx"], cpu_threads())

    def __call__(self, bgr, people=()):
        """Every face in the picture. `people` are boxes to look at closely, which is how far-away faces get found."""
        height, width = bgr.shape[:2]
        rows = self._find(bgr, self.WHOLE)
        for x1, y1, x2, y2 in people:
            x1, y1, x2, y2 = x1 * width, y1 * height, x2 * width, y2 * height
            margin = (x2 - x1) * 0.1
            y2 = y1 + max((y2 - y1) / 2, min(x2 - x1, y2 - y1))  # the upper body, or all of someone lying down
            left, top = int(max(0, x1 - margin)), int(max(0, y1 - margin))
            part = bgr[top:int(y2 + margin) + 1, left:int(x2 + margin) + 1]
            if min(part.shape[:2]) >= 16:
                rows += [row + np.tile([left, top], 7) for row in self._find(part, self.CLOSE)]
        found = []
        for row in rows[::-1]:  # close-ups first: they place the eyes and mouth more exactly
            box = tuple(min(1.0, max(0.0, float(v))) for v in row[:4] / [width, height, width, height])
            if all(iou(box, face.box) < 0.3 for face in found):
                found.append(Face(box, *self._identify(bgr, row[4:].reshape(5, 2))))
        return found

    def _find(self, bgr, size):
        """Rows of seven x, y pairs in pixels of `bgr`: two corners of the face, then its five landmarks."""
        scale = min(size[0] / bgr.shape[1], size[1] / bgr.shape[0])
        fitted = cv2.resize(bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
        fitted = fitted[:size[1], :size[0]]
        canvas = np.zeros((size[1], size[0], 3), np.uint8)
        canvas[:fitted.shape[0], :fitted.shape[1]] = fitted
        rows = self.finders[size].detect(canvas)[1]
        if rows is None:
            return []
        rows = rows[:, :14].astype(float) / scale
        rows[:, 2:4] += rows[:, :2]  # the corner instead of the width and height
        return list(rows)

    def _identify(self, bgr, landmarks):
        """(vector or None, quality) for the face with these landmarks."""
        square = straighten(bgr, landmarks)
        rgb = cv2.cvtColor(square, cv2.COLOR_BGR2RGB).astype(np.float32).transpose(2, 0, 1)[None]
        vector = self.session.run(None, {"data": rgb})[0][0]
        length = float(np.linalg.norm(vector))
        quality = min(1.0, max(0.0, (length - self.WORST) / (self.BEST - self.WORST)))
        return (vector / length if quality >= self.GOOD_ENOUGH else None), quality


def straighten(bgr, landmarks):
    """The face turned upright and scaled, so that its landmarks land on LANDMARKS."""
    x, y = landmarks[:, 0], landmarks[:, 1]
    one, zero = np.ones(5), np.zeros(5)
    equations = np.concatenate([np.stack([x, -y, one, zero], 1), np.stack([y, x, zero, one], 1)])
    a, b, dx, dy = np.linalg.lstsq(equations, LANDMARKS.T.reshape(-1), rcond=None)[0]
    return cv2.warpAffine(bgr, np.array([[a, -b, dx], [b, a, dy]]), (112, 112), flags=cv2.INTER_LINEAR)


def _compare(vector, known):
    """[(likeness, name)] for everybody known, best first."""
    out = []
    for name, examples in known.items():
        middle = np.atleast_2d(examples).mean(axis=0)
        out.append((float(middle @ vector / max(np.linalg.norm(middle), 1e-6)), name))
    return sorted(out, reverse=True)


def _judge(vector, known):
    """(name, UNKNOWN or UNSURE, likeness to the closest person) from a single look."""
    if vector is None:
        return UNSURE, 0.0
    scores = _compare(vector, known)
    if not scores or scores[0][0] < STRANGER:
        return UNKNOWN, 0.0
    best, name = scores[0]
    if best < MATCH or len(scores) > 1 and best - scores[1][0] < LEAD:
        return UNSURE, best
    return name, best


def who(vector, known):
    """The name of the person in `known` ({name: matrix of example vectors}) this is, or "" when not sure."""
    name, _ = _judge(vector, known)
    return UNSURE if name == UNKNOWN else name


@dataclass
class _Person:
    box: tuple
    last: float
    name: str = UNSURE
    looks: deque = field(default_factory=lambda: deque(maxlen=5))  # what each recent good look said
    proof: tuple = (0.0, 0.0)  # when a look last said `name`, and how sure it was


class Sightings:
    """Steady names for the people in view, from single looks that are sometimes wrong.

    A face that is turned away or blurred counts for nothing either way, so
    someone already named keeps the name while they stay in view.
    """

    NAME_LOOKS = 3      # looks that must agree on a name, among the last five good ones
    UNKNOWN_LOOKS = 4   # likewise for calling somebody a stranger
    GAP = 5.0           # seconds out of view after which it might be somebody else

    def __init__(self):
        self.people = []

    def update(self, faces, people, known, now):
        """Fold in one look. Returns a name, UNKNOWN or UNSURE for each box in `people`, in order."""
        self.people = [p for p in self.people if 0 <= now - p.last <= self.GAP]
        tracks = self._follow(people, now)
        owners = _owners(faces, people)
        said = [_judge(faces[owners[i]].vector, known) if i in owners and faces[owners[i]].vector is not None else None
                for i in range(len(people))]
        for i, track in enumerate(tracks):
            self._forget_strays(track, known)
            if said[i] is None:
                continue
            name, likeness = said[i]
            # Nobody is in two places at once: only the closest likeness gets the name.
            if name in known and any(s and s[0] == name and (s[1], -j) > (likeness, -i) for j, s in enumerate(said)):
                name = UNSURE
            track.looks.append(name)
            self._decide(track)
            if name and name == track.name:
                track.proof = (now, likeness)
        for name in known:
            claims = sorted((p for p in tracks if p.name == name), key=lambda p: p.proof)
            for track in claims[:-1]:
                track.name = UNSURE
                track.looks.clear()
        return [track.name for track in tracks]

    def told(self, name):
        """The user said who the one person here is. Two good looks that say otherwise still take it back."""
        for track in self.people:
            track.name = name
            track.looks.extend([name] * self.NAME_LOOKS)

    def _follow(self, people, now):
        """The track for each box: whoever was in nearly the same place a moment ago, or somebody new."""
        pairs = sorted(((iou(p.box, box), i, j) for i, p in enumerate(self.people) for j, box in enumerate(people)),
                       reverse=True)
        track_of, used = {}, set()
        for closeness, i, j in pairs:
            if closeness >= 0.3 and i not in used and j not in track_of:
                track_of[j] = self.people[i]
                used.add(i)
        for j, box in enumerate(people):
            if j not in track_of:
                track_of[j] = _Person(box, now)
                self.people.append(track_of[j])
            track_of[j].box, track_of[j].last = box, now
        return [track_of[j] for j in range(len(people))]

    @staticmethod
    def _forget_strays(track, known):
        """Somebody asked to be forgotten: their name must go at once."""
        allowed = {UNKNOWN, UNSURE, *known}
        if track.name not in allowed or any(look not in allowed for look in track.looks):
            track.name = UNSURE
            track.looks.clear()

    def _decide(self, track):
        looks = list(track.looks)
        names = {look for look in looks if look not in (UNKNOWN, UNSURE)}
        if len(names) == 1 and looks.count(*names) >= self.NAME_LOOKS and looks.count(UNKNOWN) <= 1:
            track.name = names.pop()
        elif not names and looks.count(UNKNOWN) >= self.UNKNOWN_LOOKS:
            track.name = UNKNOWN
        elif len(looks) > 1 and all(look and look != track.name for look in looks[-2:]):
            track.name = UNSURE  # two looks in a row said otherwise


def _owners(faces, people):
    """{person index: face index}. Where boxes overlap, a face goes to the person whose head should be there."""
    pairs = []
    for f, face in enumerate(faces):
        x, y = (face.box[0] + face.box[2]) / 2, (face.box[1] + face.box[3]) / 2
        for p, (x1, y1, x2, y2) in enumerate(people):
            if x1 <= x <= x2 and y1 <= y <= y2:
                pairs.append((abs(x - (x1 + x2) / 2) / (x2 - x1) + (y - y1) / (y2 - y1), p, f))
    owners = {}
    for _, p, f in sorted(pairs):
        if p not in owners and f not in owners.values():
            owners[p] = f
    return owners


def blur(bgr, box):
    """Hide a face for good, in place: what is left is sixteen flat squares, too little to tell who it was."""
    height, width = bgr.shape[:2]
    mx, my = (box[2] - box[0]) * 0.3, (box[3] - box[1]) * 0.3
    x1, x2 = int(max(0, box[0] - mx) * width), int(np.ceil(min(1, box[2] + mx) * width))
    y1, y2 = int(max(0, box[1] - my) * height), int(np.ceil(min(1, box[3] + my) * height))
    if x2 > x1 and y2 > y1:
        part = bgr[y1:y2, x1:x2]
        tiny = cv2.resize(part, (4, 4), interpolation=cv2.INTER_AREA)
        part[:] = cv2.resize(tiny, (x2 - x1, y2 - y1), interpolation=cv2.INTER_NEAREST)
