"""What can be told from one photo, and from two side by side. No Claude: only numbers from the pixels."""

import re

import cv2
import numpy as np

from .longpaths import long

SEEN_AT = 1024          # the long side at which sharpness is judged: about what a screen shows
COMPARED_AT = 360       # and at which two photos are compared
BLURRY = 0.23           # how much of a step an edge takes in one pixel. Sharp pictures have about 0.4, a soft focus or a shake 0.2 and less
NEAR_BITS = 20          # of 64: how different two fingerprints may be for the pictures to be compared at all
TOGETHER = 6.0          # seconds: photos taken this close are compared whatever their fingerprints say
EXIF_DATE = re.compile(rb"(?:19|20)\d\d:[01]\d:[0-3]\d [0-2]\d:[0-5]\d:[0-5]\d\0")


def read(path):
    """The picture in grey, turned as the camera said it should be. None if it can't be read."""
    try:
        data = np.fromfile(long(path), np.uint8)
        return cv2.imdecode(data, cv2.IMREAD_GRAYSCALE) if data.size else None
    except (OSError, cv2.error, MemoryError):
        return None


def shrunk(grey, side):
    scale = side / max(grey.shape)
    return grey if scale >= 1 else cv2.resize(grey, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)


def sharpness(grey):
    """The sharpest edges, for each direction of edge, in the weakest direction: shaking blurs one way only, and a soft background
    around a sharp face leaves the face's edges. Measured against the edge's own contrast, so that dim light doesn't count.
    None if the picture has too few edges to tell."""
    g = cv2.GaussianBlur(shrunk(grey, SEEN_AT).astype(np.float32), (0, 0), 0.6)     # so that grain doesn't pass for detail
    gx, gy = cv2.Sobel(g, cv2.CV_32F, 1, 0) / 8, cv2.Sobel(g, cv2.CV_32F, 0, 1) / 8
    steep = cv2.magnitude(gx, gy)
    around = np.ones((9, 9), np.uint8)
    step = cv2.dilate(g, around) - cv2.erode(g, around)
    edge = (step > 30) & (steep > 3) & (steep >= cv2.dilate(steep, np.ones((3, 3), np.uint8)) * 0.98)
    if edge.sum() < 100:
        return None
    ratio = steep[edge] / step[edge]
    way = ((np.degrees(np.arctan2(gy[edge], gx[edge])) % 180 + 22.5) % 180 // 45).astype(np.uint8)
    each = [np.percentile(ratio[way == w], 98) for w in range(4) if (way == w).sum() >= max(50, edge.sum() // 20)]
    return float(min(each)) if each else None


def fingerprint(grey):
    """64 bits that stay about the same when a picture is made smaller or saved again."""
    small = cv2.resize(grey, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    low = cv2.dct(small)[:8, :8].flatten()
    return int.from_bytes(np.packbits(low > np.median(low[1:])).tobytes(), "big")


def middle(grey):
    """The same of the middle of it, which finds a copy with its edges cut off."""
    h, w = grey.shape
    return fingerprint(grey[h // 16:h - h // 16, w // 16:w - w // 16])


def look(path, ending):
    """{w, h, sharp, dark, empty, mark, centre, camera, grey (small, for comparing)} of one photo, or None."""
    grey = read(path)
    if grey is None:
        return None
    small = shrunk(grey, 256)
    low, high = np.percentile(small, (1, 99))
    camera = False
    if ending in ("jpg", "jpeg", "heic"):
        try:
            with open(long(path), "rb") as file:
                camera = bool(EXIF_DATE.search(file.read(1 << 16)))
        except OSError:
            pass
    return {"w": grey.shape[1], "h": grey.shape[0], "sharp": sharpness(grey), "dark": bool(small.mean() < 25 and high < 70),
            "empty": bool(high - low < 12), "mark": fingerprint(grey), "centre": middle(grey), "camera": camera, "grey": shrunk(grey, COMPARED_AT)}


def _blocks(a, b, seen, exact):
    """Do two pictures that lie on each other show the same, in nearly every part?"""
    there = seen > 0.98
    if not there.any():
        return False
    # a brighter or flatter copy is still a copy
    gain = np.clip((a[there].std() + 1) / (b[there].std() + 1), 0.8, 1.25)
    b = (b - b[there].mean()) * gain + a[there].mean()
    a, b = cv2.GaussianBlur(a, (0, 0), 1.2), cv2.GaussianBlur(b.astype(np.float32), (0, 0), 1.2)
    size = 24
    busy, same_busy, flat, same_flat = 0, 0, 0, 0
    for y in range(0, a.shape[0] - size + 1, size):
        for x in range(0, a.shape[1] - size + 1, size):
            if seen[y:y + size, x:x + size].mean() < 0.98:
                continue
            p, q = a[y:y + size, x:x + size], b[y:y + size, x:x + size]
            ps, qs, apart = p.std(), q.std(), np.abs(p - q).mean()
            if max(ps, qs) < 7:
                flat += 1
                same_flat += apart < 14
            else:
                busy += 1
                like = ((p - p.mean()) * (q - q.mean())).mean() / (ps * qs + 1e-3)
                same_busy += like > 0.6 and apart < 25
    if busy + flat < 8:
        return False
    need = 0.97 if exact else 0.86
    return same_flat >= need * flat and (busy < 4 or same_busy >= need * busy)


def alike(first, second, screenshot=False):
    """Are these two the same picture: smaller, saved again, a little cut off, or taken a moment later? Both in grey.

    `screenshot`: they are pictures of a screen, where a few other words are another picture."""
    a, b = shrunk(first, COMPARED_AT).astype(np.float32), shrunk(second, COMPARED_AT).astype(np.float32)
    if abs(a.shape[1] / a.shape[0] - b.shape[1] / b.shape[0]) < 0.02:
        resized = cv2.resize(b, (a.shape[1], a.shape[0]), interpolation=cv2.INTER_AREA)
        if _blocks(a, resized, np.ones(a.shape, np.float32), screenshot):
            return True
    orb = cv2.ORB_create(600, fastThreshold=8)
    ka, da = orb.detectAndCompute(a.astype(np.uint8), None)
    kb, db = orb.detectAndCompute(b.astype(np.uint8), None)
    if da is None or db is None or len(kb) < 2 or len(ka) < 2:
        return False
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(db, da, k=2)
    good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.8 * p[1].distance]
    if len(good) < 12:
        return False
    move, inliers = cv2.estimateAffinePartial2D(np.float32([kb[m.queryIdx].pt for m in good]), np.float32([ka[m.trainIdx].pt for m in good]),
                                                ransacReprojThreshold=2.5)
    if move is None or inliers.sum() < max(12, len(good) // 3):
        return False
    scale, turn = np.hypot(*move[0, :2]), np.degrees(np.arctan2(move[1, 0], move[0, 0]))
    if not 0.6 < scale < 1.7 or abs(turn) > 8:
        return False
    there = (a.shape[1], a.shape[0])
    seen = cv2.warpAffine(np.ones(b.shape, np.float32), move, there)
    if seen.mean() < 0.55:
        return False
    return _blocks(a, cv2.warpAffine(b, move, there), seen, screenshot)
