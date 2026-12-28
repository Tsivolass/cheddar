"""Real lengths from a photo with a bank card in it.

Every such card is 85.60 by 53.98 mm. So once its four corners are found, everything that lies in the same plane can be measured. How the camera
stood is worked out together with how sure that is, and from that comes the "give or take" of each length. Nothing here keeps a picture.
"""

import math
import struct
from dataclasses import dataclass

import cv2
import numpy as np

CARD = (85.60, 53.98)       # mm, ISO/IEC 7810 ID-1
ROUND = 3.18                # radius of its corners
WHOLE = np.array([[0, 0], [CARD[0], 0], CARD, [0, CARD[1]]], np.float64)
LOOK = 1000                 # longest side of the picture in which it is looked for
SURE = 1.0                  # of photos without a card, 1 in 13 has something that scores as much. Of those with one, 3 in 4
ORDINARY = 0.72       # focal length of an ordinary phone or webcam, as a share of the picture's longest side


# -- finding the card -----------------------------------------------------------------------------------------------------


def _homography(corners):
    return cv2.getPerspectiveTransform(WHOLE.astype(np.float32), np.asarray(corners, np.float32)).astype(np.float64)


def _odd(corners, size):
    """How far these four corners are from anything a card could look like, for the camera that suits them best."""
    width, height = size
    focal = max(size) * np.array([0.5, 0.6, 0.7, 0.8, 1.0, 1.4, 2.0])
    h = _homography(corners)
    one, two = ((h[:, i, None] * np.stack([1 / focal, 1 / focal, np.ones_like(focal)])
                 - h[2, i] * np.stack([width / 2 / focal, height / 2 / focal, np.zeros_like(focal)])) for i in (0, 1))
    a, b = np.linalg.norm(one, axis=0), np.linalg.norm(two, axis=0)
    return float(np.hypot((one * two).sum(0) / (a * b), np.log(a / b)).min())


def in_order(corners):
    """Clockwise."""
    c = np.asarray(corners, np.float64)
    return c[np.argsort(np.arctan2(*(c - c.mean(0)).T[::-1]))]


def _order(corners, size):
    """(how odd, the corners clockwise and beginning with a long side of the card)"""
    c = in_order(corners)
    return min(((_odd(q, size), q) for q in (c, np.roll(c, -1, 0))), key=lambda x: x[0])


def _channels(frame):
    lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
    return [cv2.GaussianBlur(c, (5, 5), 0) for c in cv2.split(lab)]


def _guesses(channels):
    """Shapes with four sides, as arrays of four corners."""
    height, width = channels[0].shape
    out = []
    for n, plane in enumerate(channels):
        for low, high in ((12, 36), (30, 90), (70, 180)) if n == 0 else ((8, 24), (20, 60)):
            edges = cv2.dilate(cv2.Canny(plane, low, high), np.ones((3, 3), np.uint8))
            for contour in cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
                if len(contour) < 4:
                    continue
                hull = cv2.convexHull(contour)
                area = cv2.contourArea(hull)
                if not 0.0015 * width * height < area < 0.7 * width * height or len(hull) < 4:
                    continue
                quad = cv2.approxPolyN(hull, 4, ensure_convex=True).reshape(-1, 2)
                if len(quad) == 4 and area > 0.9 * cv2.contourArea(quad) and not any(np.abs(quad - q).max() < 5 for q in out):
                    out.append(quad.astype(np.float64))
    return out


def _lines(channels):
    """Straight lines in the picture, each as two points."""
    found = [cv2.createLineSegmentDetector().detect(c)[0] for c in channels]
    found = np.concatenate([f.reshape(-1, 2, 2) for f in found if f is not None] or [np.zeros((0, 2, 2))]).astype(np.float64)
    return found[np.linalg.norm(found[:, 0] - found[:, 1], axis=1) > 0.02 * max(channels[0].shape)]


def _wider(quad, lines, size):
    """The dark stripe on a card can part it in two. So for each side of a shape: the same with that side moved out to another line."""
    out = []
    for i in range(4):
        a, b, before, after = quad[i], quad[(i + 1) % 4], quad[i - 1], quad[(i + 2) % 4]
        along = (b - a) / np.linalg.norm(b - a)
        out_of = np.array([along[1], -along[0]])        # the corners go clockwise, so this points away from the shape
        deep = (a - (before + after) / 2) @ out_of
        far, place = (lines - a) @ out_of, (lines - a) @ along / np.linalg.norm(b - a)
        good = (far.min(1) > 0.05 * deep) & (far.max(1) < 0.9 * deep) & (np.abs(np.diff(far, axis=1)[:, 0]) < 0.15 * np.abs(np.diff((lines - a) @ along, axis=1)[:, 0]))
        good &= (np.minimum(place.max(1), 1.05) - np.maximum(place.min(1), -0.05)) > 0.2
        for line in lines[good][np.argsort(-np.linalg.norm(lines[good][:, 0] - lines[good][:, 1], axis=1))][:12]:
            side = np.array([*(line[1] - line[0]), *line[0]])
            new = [_meet(np.array([*(p - q), *q]), side) for p, q in ((a, before), (b, after))]
            if all(n is not None for n in new):
                wide = quad.copy()
                wide[i], wide[(i + 1) % 4] = new
                out.append(wide)
    return out


def _side(channels, a, b, reach):
    """(a point and a direction, how much of it is there) of the edge near the line from a to b."""
    length = np.linalg.norm(b - a)
    along = (b - a) / length
    across = np.array([-along[1], along[0]])
    steps = np.arange(-reach, reach + 0.01, 0.5)
    at = a + along * (np.linspace(0.1, 0.9, 48) * length)[:, None]
    points = (at[:, None] + across * steps[None, :, None]).astype(np.float32)
    change = sum(np.abs(np.gradient(cv2.remap(c, points[..., 0], points[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(np.float32), axis=1)) for c in channels)
    change = cv2.GaussianBlur(change, (5, 1), 0) * (1 - 0.5 * np.abs(steps) / reach)       # the nearest of several edges
    best = change.argmax(1)
    found = at + across * steps[best][:, None]
    strong = change[np.arange(len(at)), best] > 2.0
    if strong.sum() < 8:
        return None
    keep, line = found[strong], None
    for _ in range(4):
        x, y, *_ = line = cv2.fitLine(keep.astype(np.float32), cv2.DIST_HUBER, 0, 0.01, 0.01).ravel()
        off = np.abs((found - line[2:]) @ np.array([-y, x]))
        near = strong & (off < max(1.0, 0.004 * length))
        if near.sum() < 8:
            return None
        keep = found[near]
    return line, near.mean()


def _meet(one, two):
    a = np.array([[one[0], -two[0]], [one[1], -two[1]]], np.float64)
    if abs(np.linalg.det(a)) < 1e-3:
        return None
    return one[2:] + one[:2] * np.linalg.solve(a, two[2:] - one[2:])[0]


def _settle(channels, corners):
    """The corners where the straight sides near these would meet, and how much of the weakest side is there."""
    c = np.asarray(corners, np.float64)
    short = min(np.linalg.norm(c - np.roll(c, -1, 0), axis=1))
    for reach in (max(4, 0.055 * short), max(2.5, 0.025 * short)):
        sides = [_side(channels, c[i], c[(i + 1) % 4], reach) for i in range(4)]
        if None in sides:
            return None, 0.0
        new = [_meet(sides[i - 1][0], sides[i][0]) for i in range(4)]
        if any(p is None or np.linalg.norm(p - q) > 0.2 * short for p, q in zip(new, c)):
            return None, 0.0
        c = np.array(new)
    return c, min(s[1] for s in sides)


def _rounded(channels, corners):
    """How much the four tips look like what is around the card and not like the card itself, -1 to 1."""
    h = _homography(corners)
    score = []
    for x, y, dx, dy in ((0, 0, 1, 1), (CARD[0], 0, -1, 1), (*CARD, -1, -1), (0, CARD[1], 1, -1)):
        spots = np.array([[[x + dx * d, y + dy * d] for d in (0.35, -1.6, 2.4)]], np.float32)
        x_, y_ = cv2.perspectiveTransform(spots, h)[0].T
        tip, out, inside = np.stack([cv2.remap(c, x_[None], y_[None], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)[0] for c in channels], 1).astype(float)
        a, b = np.linalg.norm(tip - inside), np.linalg.norm(tip - out)
        score.append((a - b) / (a + b + 4))
    return float(np.mean(score))


@dataclass
class Card:
    corners: np.ndarray     # where its sides would meet, in pixels, clockwise from the start of a long side
    score: float
    odd: float = 0.0
    there: float = 0.0
    rounded: float = 0.0

    @property
    def sure(self):
        return bool(self.score >= SURE)


def _inside(small, large):
    """Is the smaller one a part of the larger one, with two corners in the same place? Then it ends at the stripe on the card."""
    far = np.linalg.norm(small.corners[:, None] - large.corners[None], axis=2).min(1) / np.linalg.norm(large.corners[0] - large.corners[1])
    hull = large.corners.astype(np.float32)
    return (far < 0.03).sum() == 2 and (far > 0.05).sum() == 2 and large.odd < small.odd + 0.015 and all(cv2.pointPolygonTest(hull, tuple(map(float, p)), True) > -4 for p in small.corners)


def cards(frame):
    """Everything in the picture that may be a card, the best first."""
    scale = min(1.0, LOOK / max(frame.shape[:2]))
    small = _channels(cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else frame)
    large = _channels(frame) if scale < 1 else small
    little, size, found = (small[0].shape[1], small[0].shape[0]), (frame.shape[1], frame.shape[0]), []
    guesses, lines = [_order(q, little)[1] for q in _guesses(small)], _lines(small)
    for quad in guesses + [w for q in guesses for w in _wider(q, lines, little)]:
        odd, quad = _order(quad, little)
        side = np.linalg.norm(quad[0] - quad[1])
        if odd > 0.12 + 6 / side:
            continue
        settled, there = _settle(large, (quad + 0.5) / scale - 0.5)
        if settled is None or there < 0.5 or any(np.abs(settled - f.corners).max() < 4 for f in found):
            continue
        odd, settled = _order(settled, size)
        if odd < 0.05 + 2 / side:
            found.append(Card(settled, 0.0, odd, there, _rounded(large, settled)))
    for f in found:
        f.score = f.there - 5 * f.odd + 0.5 * f.rounded - 0.4 * any(_inside(f, g) for g in found if g is not f)
    return sorted(found, key=lambda f: -f.score)


def placed(frame, corners):
    """(corners, whether they were put exactly on edges that are there) for a card that somebody pointed out by hand."""
    size = frame.shape[1], frame.shape[0]
    corners = _order(corners, size)[1]
    settled, there = _settle(_channels(frame), corners)
    if settled is not None and there > 0.6 and _order(settled, size)[0] < 0.08:
        return _order(settled, size)[1], True
    return corners, False


# -- from the card to lengths -----------------------------------------------------------------------------------------------------


def _project(p, size):
    """The table of nine that takes a place on the card's plane, in mm, to a pixel. `p`: logarithm of the focal length, how the plane is turned, where it is."""
    turn = cv2.Rodrigues(p[1:4])[0]
    camera = np.array([[np.exp(p[0]), 0, size[0] / 2], [0, np.exp(p[0]), size[1] / 2], [0, 0, 1]])
    return camera @ np.column_stack([turn[:, 0], turn[:, 1], p[4:7]])


def focal(head, size):
    """The focal length as a share of the longest side, from the start of a photo's file, or None. Phones write it there as if it was a camera with film,
    whose picture has a diagonal of 43.27 mm. Nothing else in there is looked at."""
    at = head.find(b"Exif\0\0")
    try:
        t = head[at + 6:] if at >= 0 else b""
        order = {b"II": "<", b"MM": ">"}[t[:2]]

        def tags(start):
            many, = struct.unpack_from(order + "H", t, start)
            return {tag: (value if kind == 4 else value_ if kind == 3 else None)
                    for i in range(min(many, 200)) for tag, kind, _, value in [struct.unpack_from(order + "HHII", t, start + 2 + 12 * i)]
                    for value_ in struct.unpack_from(order + "H", t, start + 10 + 12 * i)}
        film = tags(tags(struct.unpack_from(order + "I", t, 4)[0])[0x8769])[0xA405]
    except (KeyError, struct.error, TypeError):
        return None
    return film / 43.27 * math.hypot(*size) / max(size) if film and 10 <= film <= 300 else None


def _pose(h, focal, size):
    k = np.array([[1 / focal, 0, -size[0] / 2 / focal], [0, 1 / focal, -size[1] / 2 / focal], [0, 0, 1]])
    a, b, t = (k @ h).T
    much = 2 / (np.linalg.norm(a) + np.linalg.norm(b))
    u, _, v = np.linalg.svd(np.column_stack([a * much, b * much, np.cross(a, b) * much ** 2]))
    turn = u @ np.diag([1, 1, np.linalg.det(u @ v)]) @ v
    return turn, t * much


def _fit(p, corners, size, off, focal, spread):
    """(how well it fits, the numbers, their covariance)"""
    def wrong(p):
        seen = cv2.perspectiveTransform(WHOLE[None], _project(p, size))[0]
        return np.concatenate([((seen - corners) / off).ravel(), [(p[0] - math.log(focal)) / spread]])
    step, lean, r = np.array([1e-4] * 4 + [1e-2] * 3), 1e-3, wrong(p)
    for _ in range(40):
        j = np.column_stack([(wrong(p + d) - wrong(p - d)) / (2 * d.max()) for d in np.diag(step)])
        both = j.T @ j
        move = np.linalg.solve(both + lean * np.diag(np.diag(both)), -j.T @ r)
        new = wrong(p + move)
        if new @ new < r @ r:
            done = r @ r - new @ new < 1e-6
            p, r, lean = p + move, new, lean / 5
            if done:
                break
        else:
            lean *= 6
            if lean > 1e8:
                break
    return r @ r, p, np.linalg.pinv(both)


def maps(corners, size, focal=None, by_hand=False):
    """[(weight, nine numbers that take a pixel to mm on the card's plane)]. The first is the best one, the others are what it could be as well:
    how much a length differs between them tells how sure it is. `focal`: of the lens, as a share of the longest side, if the photo says it."""
    corners, longest = np.asarray(corners, np.float64), max(size)
    side = np.linalg.norm(corners - np.roll(corners, 1, 0), axis=1).mean()
    off = 1.5 + 0.006 * side if by_hand else 0.5 + 0.0015 * side
    guess, spread = (focal, 0.05) if focal else (ORDINARY, 0.15)
    fits = []
    for focal_, spread_ in ((guess, spread), (guess, 0.7)):
        turn, at = _pose(_homography(corners), focal_ * longest, size)
        # Seen from afar, a card that leans away looks much like one that leans towards the camera.
        away = at / np.linalg.norm(at)
        normal = turn[:, 2]
        other = 2 * (normal @ away) * away - normal
        axis = np.cross(normal, other)
        fits = [_fit(np.concatenate([[math.log(focal_ * longest)], cv2.Rodrigues(t)[0].ravel(), at]), corners, size, off, focal_ * longest, spread_)
                for t in (turn, cv2.Rodrigues(axis / max(np.linalg.norm(axis), 1e-9) * math.acos(np.clip(normal @ other, -1, 1)))[0] @ turn)]
        fits.sort(key=lambda f: f[0])
        if fits[0][0] < 12:     # otherwise it was cropped, or another lens
            break
    (best, p, unsure), (second, q, _) = fits
    back = lambda p: np.linalg.inv(_project(p, size)).ravel().tolist()
    chance = 1 / (1 + math.exp(min(50, (second - best) / 2)))
    values, axes = np.linalg.eigh(unsure)
    out = [(0.0, back(p)), (chance, back(q))]
    for value, axis in zip(values, axes.T):
        out += [(0.5, back(p + sign * math.sqrt(max(value, 0)) * axis)) for sign in (1, -1)]
    return out


HANDLE = 0.0015     # how exactly somebody can point, as a share of the longest side
LENS = 0.006        # lenses bend straight lines a little


def length(maps, a, b, size):
    """(mm, give or take) between two pixels."""
    def far(m, a, b):
        x, y = cv2.perspectiveTransform(np.array([[a, b]], np.float64), np.reshape(m, (3, 3)))[0]
        return float(np.linalg.norm(x - y))
    a, b = np.asarray(a, np.float64), np.asarray(b, np.float64)
    mm = far(maps[0][1], a, b)
    along = (b - a) / max(np.linalg.norm(b - a), 1e-9) * HANDLE * max(size)
    spread = sum(w * (far(m, a, b) - mm) ** 2 for w, m in maps) + sum((far(maps[0][1], *e) - mm) ** 2 for e in ((a + along, b), (a, b + along))) + (LENS * mm) ** 2
    return mm, 2 * math.sqrt(spread)


# -- the thing next to the card ------------------------------------------------------------------------------------------------------


def _plane(maps, points):
    return cv2.perspectiveTransform(np.asarray(points, np.float64).reshape(1, -1, 2), np.reshape(maps[0][1], (3, 3)))[0]


def beside(frame, corners, maps):
    """The outline, in pixels, of the thing that lies next to the card, or None if it doesn't stand out from what both lie on."""
    height, width = frame.shape[:2]
    lab = cv2.GaussianBlur(cv2.cvtColor(frame, cv2.COLOR_BGR2LAB), (0, 0), 1.5).astype(np.float32)
    to_picture = np.linalg.inv(np.reshape(maps[0][1], (3, 3)))
    around = lambda mm: cv2.perspectiveTransform((WHOLE + np.array([[-mm, -mm], [mm, -mm], [mm, mm], [-mm, mm]]))[None], to_picture)[0].astype(np.int32)
    card, ring = np.zeros((2, height, width), np.uint8)
    cv2.fillPoly(card, [around(3)], 1)
    cv2.fillPoly(ring, [around(22)], 1)
    ring &= 1 - card
    colours = lab[ring > 0]
    if len(colours) < 200:
        return None
    # What both lie on is the colour that there is most of right around the card, with its grain and shadows.
    _, which, middles = cv2.kmeans(colours, 4, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 0.5), 2, cv2.KMEANS_PP_CENTERS)
    share = np.bincount(which.ravel(), minlength=4) / len(which)
    main = middles[share.argmax()]
    ground = [m for m, s in zip(middles, share) if s > 0.08 and np.linalg.norm((m - main) * (0.5, 1, 1)) < 22]
    grain = np.sqrt(np.mean(np.min([((colours - g) ** 2).sum(1) for g in ground], axis=0).clip(0, 400)))
    other = np.min([np.sqrt((((lab - g) * (0.7, 1.4, 1.4)) ** 2).sum(2)) for g in ground], axis=0)
    pixel = np.linalg.norm(corners[0] - corners[1]) / CARD[0]      # to a mm
    kernel = lambda mm: cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * max(1, round(mm * pixel / 2)) + 1,) * 2)
    stands_out = (other > max(14, 2.5 * grain)).astype(np.uint8) & (1 - card)
    best, most = None, 0.0
    for thin in (0.8, 3, 5):        # wider and wider lines between tiles and planks are left out
        mask = cv2.morphologyEx(cv2.morphologyEx(stands_out, cv2.MORPH_OPEN, kernel(thin)), cv2.MORPH_CLOSE, kernel(3)) & (1 - card)
        for outline in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]:
            x, y, w, h = cv2.boundingRect(outline)
            goes_on = x <= 1 or y <= 1 or x + w >= width - 1 or y + h >= height - 1
            if len(outline) < 12 or goes_on and thin < 5:
                continue
            flat = _plane(maps, outline).astype(np.float32)
            area = cv2.contourArea(flat)
            gap = max(0.0, -max(cv2.pointPolygonTest(WHOLE.astype(np.float32), tuple(map(float, p)), True) for p in flat[::4]))
            if area > 30 and gap < 150 and min(cv2.minAreaRect(flat)[1]) > 3 and area / (gap + 20) ** 2 > 1.5 * most:
                best, most = None if goes_on else outline, area / (gap + 20) ** 2
    return None if best is None else _sharper(best, other, kernel)


def _sharper(outline, other, kernel):
    """The edge of a thing is where the colour is halfway, and not where it begins to change."""
    whole = cv2.drawContours(np.zeros(other.shape, np.uint8), [outline], -1, 1, -1)
    rim = (whole > 0) & (cv2.erode(whole, kernel(4)) == 0)
    half = ((other > 0.5 * np.median(other[rim])) & (whole > 0)).astype(np.uint8)
    found = cv2.findContours(cv2.morphologyEx(half, cv2.MORPH_CLOSE, kernel(3)), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0]
    largest = max(found, key=cv2.contourArea, default=outline)
    return (largest if cv2.contourArea(largest) > 0.6 * cv2.contourArea(outline) else outline).reshape(-1, 2)


def size_of(outline, maps, size):
    """((long side, give or take), (short side, give or take)) of an outline, in mm."""
    corners = cv2.boxPoints(cv2.minAreaRect(_plane(maps, outline).astype(np.float32)))
    back = cv2.perspectiveTransform(corners[None].astype(np.float64), np.linalg.inv(np.reshape(maps[0][1], (3, 3))))[0]
    sides = [length(maps, back[i], back[i + 1], size) for i in (0, 1)]
    return tuple(sorted(((mm, math.hypot(off, 2)) for mm, off in sides), reverse=True))        # an outline is right to about 2 mm
