"""A picture of furniture, put into a photo of a room at its real size. All of it on this computer: nothing is generated.

The room's scale comes from something of a known size that the user points out in the photo:

    a sheet of paper or a bank card flat on the floor   four corners
    the same on a wall                                  four corners, and where the wall meets the floor under it
    a door, seen at any angle                           its four corners and its height
    a door, with a phone that was held straight         its top and bottom and its height

From that follows where the camera is above the floor, so that a thing at any place on the floor gets the size that it would have there:
smaller further back. A piece stands upright and faces the camera, with the angle of its own photo, so it shows size and colour, not the
exact view from where the room was taken.

Millimetres throughout. The camera looks along z, x is to the right and y down.
"""

import re
import urllib.request

import cv2
import numpy as np

from . import CheddarError, internet, measure, prices
from .camera import encode_jpeg
from .gist import _Near
from .store import GhostModeError
from .tools import Shelf

SHEETS = {"a4": (297.0, 210.0), "card": measure.CARD}
DOOR = 2050.0
SMALL = 40              # pixels of the short side of a marked thing, below which it says too little
MOST_PIECES = 8
WIDE = 1600             # longest side of the pictures that are kept
BIG_PAGE, BIG_PICTURE = 3_000_000, 12_000_000
NOT_THERE = "Put it lower in the picture: that isn't on the floor."
NO_PICTURE = "I couldn't get a picture from that page. Save the picture of the furniture on your phone or computer and upload it here."


# -- the room -------------------------------------------------------------------------------------------------------------------


def _camera(size, focal):
    f = (focal or measure.ORDINARY) * max(size)
    return np.array([[f, 0, size[0] / 2], [0, f, size[1] / 2], [0, 0, 1.0]])


def _ray(k, point):
    return np.linalg.solve(k, [point[0], point[1], 1.0])


def _clockwise_from_top(corners):
    """Clockwise, beginning with the two that make the top edge."""
    c = measure.in_order(corners)
    return np.roll(c, -min(range(4), key=lambda i: c[i][1] + c[(i + 1) % 4][1]), 0)


def _pose(corners, wide, high, k):
    """[(how badly it fits, turn, at)] of a rectangle of that size whose corners are seen there."""
    flat = np.array([[0, 0, 0], [wide, 0, 0], [wide, high, 0], [0, high, 0]], np.float64) - (wide / 2, high / 2, 0)
    _, turns, moves, errors = cv2.solvePnPGeneric(flat, corners, k, None, flags=cv2.SOLVEPNP_IPPE)
    return [(float(e[0]), cv2.Rodrigues(r)[0], t.ravel()) for r, t, e in zip(turns, moves, errors)]


def _towards_me(normal, point):
    return normal if normal @ point < 0 else -normal


def sheet_on_floor(corners, size, which="a4", focal=None):
    """The floor from a sheet that lies on it: {"normal", "height" of the camera above it, "focal"}."""
    k, c = _camera(size, focal), _clockwise_from_top(corners)
    long, short = SHEETS[which]
    found = [p for wide, high in ((long, short), (short, long)) for p in _pose(c, wide, high, k)]
    best = min(found, key=lambda p: p[0])
    # Seen from afar, two leanings look alike: of those that fit about as well, the floor whose up is most up.
    _, turn, at = min((p for p in found if p[0] < best[0] * 1.5 + 0.3), key=lambda p: _towards_me(p[1][:, 2], p[2])[1])
    normal = _towards_me(turn[:, 2], at)
    return _floor(normal, at, size, k)


def upright(corners, size, foot=None, which="a4", door=None, focal=None):
    """The floor from something on a wall: a sheet and the `foot` of the wall under it, or a door of the height `door`."""
    k, c = _camera(size, focal), _clockwise_from_top(corners)
    if door:
        columns = np.linalg.solve(k, cv2.getPerspectiveTransform(np.float32([[0, 0], [1, 0], [1, 1], [0, 1]]), np.float32(c)))
        sizes = [(door * float(np.linalg.norm(columns[:, 0]) / np.linalg.norm(columns[:, 1])), door)]
        foot = (c[2] + c[3]) / 2
    else:
        sizes = [SHEETS[which], SHEETS[which][::-1]]
    _, turn, at = min((p for wide, high in sizes for p in _pose(c, wide, high, k)), key=lambda p: p[0])
    wall = _towards_me(turn[:, 2], at)
    up = min((sign * turn[:, i] for i in (0, 1) for sign in (1, -1)), key=lambda v: v[1])
    ray = _ray(k, foot)
    spot = ray * (wall @ at) / (wall @ ray)
    return _floor(up, spot, size, k)


def door_straight(top, bottom, size, door=DOOR, focal=None):
    """The floor from a door's top and bottom, if the camera was held straight: not tilted up or down."""
    k = _camera(size, focal)
    top, bottom = np.asarray(top, np.float64), np.asarray(bottom, np.float64)
    tall = np.linalg.norm(top - bottom)
    if tall < 40 or top[1] >= bottom[1]:
        raise CheddarError("Put the first dot on the top of the door and the second on its bottom.")
    up = np.array([*(top - bottom) / tall, 0.0])
    foot = _ray(k, bottom) * door * k[0, 0] / tall
    return _floor(up, foot, size, k)


def _floor(normal, point, size, k):
    height = -float(normal @ point)
    if not 250 < height < 6000 or normal[1] > -0.3 or not np.isfinite(height):
        raise CheddarError("That doesn't make sense as a floor. Check the dots. With a door's top and bottom only, the phone has to be held straight.")
    return {"normal": [float(v) for v in normal], "height": height, "focal": float(k[0, 0]) / max(size), "size": [int(size[0]), int(size[1])]}


def on_floor(floor, point):
    """Where on the floor that pixel is, in mm from the camera."""
    k, normal = _camera(floor["size"], floor["focal"]), np.array(floor["normal"])
    ray = _ray(k, point)
    down = float(normal @ ray)
    if down > -0.02:
        raise CheddarError(NOT_THERE)
    return ray * (-floor["height"] / down)


def place(floor, point, wide, high, deep):
    """(corners of the upright picture, corners of what it covers on the floor), in pixels, for a piece whose front middle is there."""
    foot, normal = on_floor(floor, point), np.array(floor["normal"])
    right = np.array([1.0, 0, 0]) - normal[0] * normal
    right /= np.linalg.norm(right)
    back = np.cross(normal, right)
    left, far = foot - right * wide / 2, foot + right * wide / 2
    front = [left + normal * high, far + normal * high, far, left]
    ground = [left, far, far + back * deep, left + back * deep]
    k = _camera(floor["size"], floor["focal"])

    def seen(points):
        p = np.array(points) @ k.T
        if (p[:, 2] < 100).any():
            raise CheddarError(NOT_THERE)
        return p[:, :2] / p[:, 2:]
    return seen(front), seen(ground)


def between(floor, a, b):
    """mm between two places on the floor."""
    return float(np.linalg.norm(on_floor(floor, a) - on_floor(floor, b)))


def fit_words(space, wide, name):
    """"It fits: ..." A photo is right to about one part in twenty, so what is closer than that isn't decided."""
    room = max(20.0, 0.05 * space)
    are = f"the space is about {space / 10:.0f} cm and the {name} {wide / 10:.0f} cm wide"
    if wide <= space - room:
        return f"It fits: {are}."
    if wide >= space + room:
        return f"It doesn't fit: {are}."
    return f"Too close to say from a photo: {are}. Measure the space with a tape."


# -- the furniture ----------------------------------------------------------------------------------------------------------------


def decode(data):
    """A picture from a file, with its see-through part if it has one, or None."""
    raw = np.frombuffer(data, np.uint8)
    see_through = data[:8] == b"\x89PNG\r\n\x1a\n" or data[8:12] == b"WEBP"
    picture = cv2.imdecode(raw, cv2.IMREAD_UNCHANGED if see_through else cv2.IMREAD_COLOR) if len(raw) else None
    if picture is None or picture.dtype != np.uint8 or min(picture.shape[:2]) < 40:
        return None
    if picture.ndim == 2:
        picture = cv2.cvtColor(picture, cv2.COLOR_GRAY2BGR)
    return _smaller(picture)


def _smaller(picture, most=WIDE):
    scale = most / max(picture.shape[:2])
    return cv2.resize(picture, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else picture


def cut_out(picture, box=None):
    """The furniture without what is behind it, as four channels, cut to its edges. `box`: (x1, y1, x2, y2) as parts of the picture.

    A plain background is taken away from the edges inwards, with soft borders. Anything else needs the box, and GrabCut."""
    if picture.shape[2] == 4 and (picture[..., 3] < 128).mean() > 0.02:
        return _trim(picture)
    picture = picture[..., :3]
    height, width = picture.shape[:2]
    lab = cv2.cvtColor(picture, cv2.COLOR_BGR2LAB).astype(np.float32)
    edge = np.concatenate([lab[:4].reshape(-1, 3), lab[-4:].reshape(-1, 3), lab[:, :4].reshape(-1, 3), lab[:, -4:].reshape(-1, 3)])
    far = np.linalg.norm(lab - np.median(edge, axis=0), axis=2)
    if not box and (np.linalg.norm(edge - np.median(edge, axis=0), axis=1) < 16).mean() > 0.85:
        like = (far < 22).astype(np.uint8)
        _, parts = cv2.connectedComponents(like, connectivity=4)
        outside = np.unique(np.concatenate([parts[0], parts[-1], parts[:, 0], parts[:, -1]]))
        behind = np.isin(parts, outside[outside > 0]) & (like > 0)
        alpha = np.where(behind, np.clip((far - 8) / 14, 0, 1) * 255, 255).astype(np.uint8)
    elif box:
        x1, y1, x2, y2 = (int(v * s) for v, s in zip(box, (width, height, width, height)))
        rect = max(0, x1), max(0, y1), min(width, x2) - max(0, x1), min(height, y2) - max(0, y1)
        if rect[2] < 20 or rect[3] < 20:
            raise CheddarError("Draw a box around the furniture.")
        mask = np.zeros((height, width), np.uint8)
        cv2.setRNGSeed(1)
        cv2.grabCut(picture, mask, rect, np.zeros((1, 65)), np.zeros((1, 65)), 5, cv2.GC_INIT_WITH_RECT)
        alpha = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
        alpha = cv2.GaussianBlur(alpha, (5, 5), 0)
    else:
        raise CheddarError("The background isn't plain, so draw a box around the furniture.")
    return _trim(np.dstack([picture, alpha]))


def _trim(picture):
    rows, cols = np.nonzero(picture[..., 3] > 60)
    if len(rows) < 400 or np.ptp(rows) < 20 or np.ptp(cols) < 20:
        raise CheddarError("I couldn't cut the furniture out. Draw a box around it, or use a picture with a plain background.")
    return picture[rows.min():rows.max() + 1, cols.min():cols.max() + 1].copy()


_UNIT = r"(mm|cm|εκ|m\b)?"
_NUMBER = r"(\d{1,4}(?:[.,]\d{1,2})?)"
_LABELS = {"w": r"width|πλάτος|μήκος|length", "d": r"depth|βάθος", "h": r"height|ύψος"}


def sizes_in(words):
    """{"w", "h", "d"} in mm as far as a shop's page says them. Labelled ones win over "200 x 90 x 80", which I read as width, depth, height."""
    def mm(number, unit):
        value = float(number.replace(",", ".")) * {"mm": 1, "m": 1000}.get((unit or "cm").lower(), 10)
        return value if 50 <= value <= 6000 else None
    out = {}
    for side, label in _LABELS.items():
        found = re.search(rf"(?i)\b(?:{label})\b\s*(?:\((mm|cm|εκ|m)\))?\s*[:=]?\s*{_NUMBER}\s*{_UNIT}", words)
        value = found and mm(found[2], found[3] or found[1])
        if value:
            out[side] = value
    three = re.search(rf"(?i){_NUMBER}\s*[x×*]\s*{_NUMBER}\s*[x×*]\s*{_NUMBER}\s*{_UNIT}", words)
    if three:
        for side, number in zip("wdh", three.groups()[:3]):
            if side not in out and mm(number, three[4]):
                out[side] = mm(number, three[4])
    return out


def _get(link, opened, most, kind):
    request = urllib.request.Request(prices.address(link), headers={"User-Agent": "Mozilla/5.0 (compatible; Cheddar home assistant)", "Accept": kind, "Accept-Language": "el-GR,en;q=0.8"})
    try:
        with (opened(request, 20) if opened else internet.opened(request, 20, _Near())) as answer:
            return answer.read(most)
    except (OSError, ValueError):
        raise CheddarError(NO_PICTURE) from None


def from_shop(link, opened=None):
    """(the main picture, sizes, title) of a shop's page."""
    page = _get(link, opened, BIG_PAGE, "text/html").decode("utf-8", "replace")
    title = prices.read(page)[1]
    found = []
    for tag in re.findall(r"(?is)<(?:meta|link)\b[^>]*>", page):
        a = prices._attributes(tag)
        if (a.get("property") or a.get("name") or a.get("itemprop") or "").lower() in ("og:image", "og:image:secure_url", "twitter:image", "image"):
            found.append(a.get("content") or a.get("href") or "")
    found += [m.replace("\\/", "/") for m in re.findall(r'"image"\s*:\s*\[?\s*"([^"]+)"', page)]
    text = re.sub(r"(?s)<(script|style)\b.*?</\1>|<[^>]*>", " ", page)
    for picture_link in [f for f in found if f][:4]:
        try:
            picture = decode(_get(urllib.request.urljoin(prices.address(link), picture_link), opened, BIG_PICTURE, "image/*"))
        except CheddarError:
            continue
        if picture is not None and min(picture.shape[:2]) >= 150:
            return picture, sizes_in(re.sub(r"\s+", " ", text)), title
    raise CheddarError(NO_PICTURE)


# -- putting them in --------------------------------------------------------------------------------------------------------------


def compose(room, floor, pieces):
    """The room with the pieces in it: [(cutout, (x, y) of the front middle in pixels, wide, high, deep)]. The far ones first."""
    out = room.astype(np.float32)
    height, width = room.shape[:2]
    light = float(cv2.cvtColor(room, cv2.COLOR_BGR2GRAY).mean())
    gain = min(1.1, max(0.6, 0.5 + light / 256))
    for cutout, point, wide, high, deep in sorted(pieces, key=lambda p: -on_floor(floor, p[1])[2]):
        front, ground = place(floor, point, wide, high, deep)
        shadow = np.zeros((height, width), np.float32)
        cv2.fillPoly(shadow, [np.int32(ground)], 1.0)
        soft = max(3.0, float(np.linalg.norm(front[2] - front[3])) / 30)
        shadow = cv2.GaussianBlur(shadow, (0, 0), soft)
        contact = np.zeros_like(shadow)
        cv2.line(contact, tuple(np.int32(front[3])), tuple(np.int32(front[2])), 1.0, max(2, int(soft)))
        out *= (1 - 0.4 * shadow - 0.25 * cv2.GaussianBlur(contact, (0, 0), soft / 2))[..., None]
        h, w = cutout.shape[:2]
        # Made smaller first, so that thin legs don't turn into dots.
        small = max(1.0, w / max(1.0, float(np.linalg.norm(front[1] - front[0]))))
        picture = cutout.astype(np.float32)
        picture[..., :3] *= picture[..., 3:] / 255
        picture = cv2.resize(picture, None, fx=1 / small, fy=1 / small, interpolation=cv2.INTER_AREA)
        h, w = picture.shape[:2]
        turn = cv2.getPerspectiveTransform(np.float32([[0, 0], [w, 0], [w, h], [0, h]]), np.float32(front))
        there = cv2.warpPerspective(picture, turn, (width, height))
        alpha = there[..., 3:] / 255
        out = out * (1 - alpha) + np.minimum(there[..., :3] * gain, 255 * alpha)
    return np.clip(out, 0, 255).astype(np.uint8)


class Furnish:
    """The one room that is being furnished and its pieces, kept until they are removed."""

    def __init__(self, store, house=None):
        self.store, self.house = store, house
        self.rooms, self.pieces = Shelf(store, "furnish room"), Shelf(store, "furnish piece")

    def room(self):
        return next(iter(self.rooms.rows()), None)

    def _read(self, row):
        path = row and self.store.snapshot_path(row["picture"])
        return cv2.imread(str(path)) if path else None

    def faceless(self, picture):
        from .owned import faceless
        clean = faceless(self.house, picture[..., :3])
        return np.dstack([clean, picture[..., 3]]) if picture.shape[2] == 4 else clean

    def set_room(self, frame, focal=None):
        """A new photo of the room. Faces are hidden before it is kept. The pieces stay, to be placed again."""
        if self.store.ghost:
            raise GhostModeError
        frame = self.faceless(_smaller(frame))
        with self.store.lock:
            self.rooms.remove()
            self.rooms.add({"floor": None, "space": None, "focal": focal}, encode_jpeg(frame, 90))
            for piece in self.pieces.rows():
                self.pieces.change(piece["id"], spot=None)

    def measure(self, how, points, door=DOOR, which="a4"):
        """The scale. `points`: as parts of the picture. Returns a warning or ""."""
        row = self.room()
        frame = self._read(row)
        if frame is None:
            raise CheddarError("Add a photo of the room first.")
        size = frame.shape[1], frame.shape[0]
        points = np.array(points, np.float64) * size
        if how == "door_straight":
            floor = door_straight(points[0], points[1], size, door, row["focal"])
        else:
            corners = points[:4]
            if cv2.contourArea(np.float32(measure.in_order(corners))) < 100 or not cv2.isContourConvex(measure.in_order(corners).astype(np.int32)):
                raise CheddarError("Put the four dots on the four corners.")
            corners = self._settled(frame, corners)
            if how == "floor":
                floor = sheet_on_floor(corners, size, which, row["focal"])
            elif how == "wall":
                floor = upright(corners, size, points[4], which, focal=row["focal"])
            else:
                floor = upright(corners, size, door=door, focal=row["focal"])
        self.rooms.change(row["id"], floor=floor, space=None)
        for piece in self.pieces.rows():
            self.pieces.change(piece["id"], spot=None)      # the places were on the old scale
        short = min(np.linalg.norm(points[i] - points[(i + 1) % 4]) for i in range(4)) if how in ("floor", "wall") else SMALL
        return "" if short >= SMALL else "The paper is small in this photo, so the sizes may be well off. Take it from closer, or use a larger sheet."

    @staticmethod
    def _settled(frame, corners):
        """The dots moved onto the edges that are there, if they are close."""
        found, there = measure._settle(measure._channels(frame), measure.in_order(corners))
        return found if found is not None and there > 0.6 else corners

    def add_piece(self, cutout, name, wide, high, deep):
        if self.store.ghost:
            raise GhostModeError
        if len(self.pieces.rows()) >= MOST_PIECES:
            raise CheddarError("Remove one of the pieces first.")
        cutout = _smaller(self.faceless(cutout), 900)
        both = np.hstack([cutout[..., :3], cv2.cvtColor(cutout[..., 3], cv2.COLOR_GRAY2BGR)])
        return self.pieces.add({"name": name, "w": wide, "h": high, "d": deep, "spot": None}, encode_jpeg(both, 92))

    def cutout(self, row):
        both = self._read(row)
        if both is None:
            return None
        half = both.shape[1] // 2
        return np.dstack([both[:, :half], both[:, half:, 0]])

    def _spot(self, floor, row, index):
        """Where a piece stands, in pixels: where it was put, else somewhere on the floor near the front."""
        width, height = floor["size"]
        if row["spot"]:
            return row["spot"][0] * width, row["spot"][1] * height
        x = width * (0.5 + 0.18 * ((index + 1) // 2) * (-1) ** index)
        for share in (0.82, 0.9, 0.97):
            try:
                on_floor(floor, (x, share * height))
                return x, share * height
            except CheddarError:
                pass
        return x, height * 0.99

    def move(self, number, x, y):
        room = self.room()
        row = self.pieces.get(number)
        if not row or not room or not room["floor"]:
            raise CheddarError("I don't have that any more.")
        width, height = room["floor"]["size"]
        place(room["floor"], (x * width, y * height), row["w"], row["h"], row["d"])     # not above the floor
        self.pieces.change(number, spot=[x, y])

    def fit(self, a, b, number):
        """Is the space between these two places wide enough for that piece?"""
        room, row = self.room(), self.pieces.get(number)
        if not row or not room or not room["floor"]:
            raise CheddarError("Set the scale and add a piece first.")
        size = np.array(room["floor"]["size"])
        space = between(room["floor"], size * a, size * b)
        self.rooms.change(room["id"], space=[list(a), list(b)])
        return fit_words(space, row["w"], row["name"])

    def picture(self):
        """The room with everything in it, as a JPEG, or None without a room."""
        room = self.room()
        frame = self._read(room)
        if frame is None:
            return None
        floor, pieces = room["floor"], []
        if floor:
            for n, row in enumerate(reversed(self.pieces.rows())):
                cutout, spot = self.cutout(row), self._spot(floor, row, n)
                try:
                    place(floor, spot, row["w"], row["h"], row["d"])
                except CheddarError:        # a tall piece that doesn't go there; the others are still shown
                    continue
                if cutout is not None:
                    pieces.append((cutout, spot, row["w"], row["h"], row["d"]))
        return encode_jpeg(compose(frame, floor, pieces) if pieces else frame, 90)

    def clear(self):
        self.rooms.remove()
        self.pieces.remove()
