"""Finds a button on the screen again by the small picture that was taken when it was clicked.

It would rather find nothing than the wrong thing. Lines are compared first, since they stay when the colours change. What looks right is
then checked piece by piece, so that "Export audio" isn't taken for "Export video". Of several that look the same, the surroundings decide.
"""

from collections import namedtuple

import cv2
import numpy as np

# picture: what was around the click. core: the part of it that has to be there (left, top, right, bottom). at: the click, in the picture.
Look = namedtuple("Look", "picture core at")
Place = namedtuple("Place", "x y scale around")     # around: how much of the surroundings is the same, 0 to 1
NOTHING, SEVERAL = "nothing", "several"

AROUND = 120, 70        # how much is kept on each side of a click
ROW = 420, 22           # the same if there are several like it, as in a list: what tells them apart is in the same row
CORE = 48, 18           # what counts as the thing itself, if nobody tells its size
WIDEST = 110, 40        # half of the largest control that is taken as a whole
PIECE = 16              # pixels
SAME, MOSTLY = 0.6, 0.88     # how alike every piece has to be, and at least half of them. The wrong button got 0.56 and 0.65 at best
SCALES = (0.8, 1.25, 0.67, 1.5, 0.75, 1.33, 2.0, 0.5, 0.9, 1.1)     # another screen, or a browser that was zoomed


def look(picture, x, y, control=None, reach=AROUND):
    """What to keep of a click at x, y. `control`: the box of the button, if Windows knows it."""
    height, width = picture.shape[:2]
    x, y = min(max(int(x), 0), width - 1), min(max(int(y), 0), height - 1)
    left, top, right, bottom = max(0, x - reach[0]), max(0, y - reach[1]), min(width, x + reach[0]), min(height, y + reach[1])
    core = x - CORE[0], y - CORE[1], x + CORE[0], y + CORE[1]
    if control and control[0] <= x <= control[2] and control[1] <= y <= control[3] and control[2] - control[0] >= 12 and control[3] - control[1] >= 10:
        core = max(control[0] - 2, x - WIDEST[0]), max(control[1] - 2, y - WIDEST[1]), min(control[2] + 2, x + WIDEST[0]), min(control[3] + 2, y + WIDEST[1])
    core = max(core[0], left) - left, max(core[1], top) - top, min(core[2], right) - left, min(core[3], bottom) - top
    return Look(picture[top:bottom, left:right].copy(), tuple(map(int, core)), (x - left, y - top))


def scaled(what, scale):
    if scale == 1:
        return what
    picture = cv2.resize(what.picture, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
    height, width = picture.shape[:2]
    core = [round(v * scale) for v in what.core]
    return Look(picture, (core[0], core[1], min(core[2], width), min(core[3], height)), (round(what.at[0] * scale), round(what.at[1] * scale)))


def _grey(picture):
    return cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY).astype(np.float32)


def _lines(grey):
    """Where something begins and ends, whatever its colour. The root makes faint and strong lines count alike."""
    return cv2.GaussianBlur(np.sqrt(cv2.magnitude(cv2.Sobel(grey, cv2.CV_32F, 1, 0), cv2.Sobel(grey, cv2.CV_32F, 0, 1))), (3, 3), 0)


def _half(a):
    """Four times as fast to search, and good enough to see where to look closer."""
    return cv2.resize(a, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)


def _part(a, box):
    return a[box[1]:box[3], box[0]:box[2]]


def thing(what):
    """Only the picture of the button itself."""
    return _part(what.picture, what.core)


def around(screen, what, x, y, scale=1.0):
    """What is on the screen where that button would be if the click was at x, y. None if that is over the edge."""
    left, top, right, bottom = (round((v - what.at[n % 2]) * scale) + (x, y)[n % 2] for n, v in enumerate(what.core))
    return screen[top:bottom, left:right] if left >= 0 and top >= 0 and right <= screen.shape[1] and bottom <= screen.shape[0] else None


def blank(grey):
    """Is there nothing in it that could be recognised?"""
    return float(np.ptp(grey)) < 14 or float(_lines(grey).std()) < 0.8


def pieces(a, b, size=PIECE):
    """How alike two pictures of the same size are, piece by piece: 1 is the same, also with light and dark swapped. Empty pieces are left out."""
    height, width = a.shape
    a, b = a - a.mean(), b - b.mean()
    rows, columns = (np.arange(n) * long // n for n, long in ((max(1, round(height / size)), height), (max(1, round(width / size)), width)))
    mean = lambda v: np.add.reduceat(np.add.reduceat(v, rows, 0), columns, 1) / np.outer(np.diff([*rows, height]), np.diff([*columns, width]))
    ma, mb = mean(a), mean(b)
    sa, sb = (np.sqrt(np.maximum(mean(v * v) - m * m, 0)) for v, m in ((a, ma), (b, mb)))
    alike = (mean(a * b) - ma * mb) / np.maximum(sa * sb, 1.0) * (-1.0 if float((a * b).mean()) < 0 else 1.0)
    full = np.maximum(sa, sb * a.std() / max(float(b.std()), 1.0)) >= max(0.35 * float(a.std()), 1.5)
    return alike[full] if full.any() else np.zeros(1)


def _peaks(lines, core, most=16):
    """[(x, y)] of the places whose lines look like these, the best first."""
    if core.shape[0] > lines.shape[0] or core.shape[1] > lines.shape[1]:
        return []
    fits = cv2.matchTemplate(lines, core, cv2.TM_CCOEFF_NORMED)
    height, width = core.shape
    corner = {"ddepth": cv2.CV_32F, "ksize": (width, height), "anchor": (0, 0), "borderType": cv2.BORDER_CONSTANT}
    mean, square = (cv2.boxFilter(v, **corner)[:fits.shape[0], :fits.shape[1]] for v in (lines, lines * lines))
    fits[square - mean * mean < (0.4 * core.std()) ** 2] = 0        # an empty place fits anything
    out = []
    while len(out) < most:
        _, best, _, (x, y) = cv2.minMaxLoc(fits)
        if best < 0.5:
            break
        out.append((x, y))
        fits[max(0, y - height // 3):y + height // 3 + 1, max(0, x - 4):x + 5] = 0
    return out


def _settle(grey, core, x, y):
    """The place within a few pixels where it fits best: (x, y), or None at the edge of the screen."""
    height, width = core.shape
    left, top = max(0, x - 3), max(0, y - 3)
    field = grey[top:y + height + 3, left:x + width + 3]
    if field.shape[0] < height or field.shape[1] < width:
        return None
    fits = cv2.matchTemplate(field, core, cv2.TM_CCOEFF_NORMED)
    dy, dx = np.unravel_index(np.abs(fits).argmax(), fits.shape)
    return left + int(dx), top + int(dy)


def _around(grey, picture, left, top):
    """How much of the whole kept picture is there too, if its corner is at left, top."""
    height, width = picture.shape
    a, b = (max(0, -left), max(0, -top)), (min(width, grey.shape[1] - left), min(height, grey.shape[0] - top))
    if b[0] - a[0] < PIECE or b[1] - a[1] < PIECE:
        return 0.0
    return float((pieces(picture[a[1]:b[1], a[0]:b[0]], grey[top + a[1]:top + b[1], left + a[0]:left + b[0]]) >= 0.7).mean())


def places(grey, what, scale=1.0, known=None):
    """Every place where it is, the best fit first. `known(x, y)`: does Windows or the writing say that it's the right one? True, False, or None."""
    what = scaled(what, scale)
    picture = _grey(what.picture)
    whole = blank(_part(picture, what.core))        # a text field, for example: only what is around it tells where it is
    if whole and blank(picture):
        return []
    core = (0, 0, picture.shape[1], picture.shape[0]) if whole else what.core
    mine, out, unsure = _part(picture, core), [], []
    trim = 1 if min(mine.shape) > 12 else 0
    lines = _lines(mine)[trim:mine.shape[0] - trim, trim:mine.shape[1] - trim]
    for x, y in _peaks(_half(_lines(grey)), _half(lines)):
        spot = _settle(grey, mine, 2 * x - trim, 2 * y - trim)
        if spot is None:
            continue
        x, y = spot
        there = grey[y:y + mine.shape[0], x:x + mine.shape[1]]
        fit = pieces(mine, there)
        left, top = x - core[0], y - core[1]
        at = left + what.at[0], top + what.at[1]
        if not (0 <= at[0] < grey.shape[1] and 0 <= at[1] < grey.shape[0]) or any(abs(at[0] - p.x) < 6 and abs(at[1] - p.y) < 6 for p in out):
            continue
        around = _around(grey, picture, left, top)
        if np.median(fit) >= MOSTLY and (fit >= SAME).mean() >= (0.7 if whole else 1):
            out.append(Place(*at, scale, around))
        elif known and np.median(fit) >= 0.5:
            unsure.append(Place(*at, scale, around))
    for p in unsure:        # the same button often fits at two places close to each other
        if not any(abs(p.x - o.x) < mine.shape[1] / 2 and abs(p.y - o.y) < mine.shape[0] / 2 for o in out) and known(p.x, p.y):
            out.append(p)
    return out


def _exact(grey, what, expected):
    """The Place where it was, if everything around it looks as it did. An empty field has nothing in it that says how far left or right it is."""
    picture, (left, top, right, bottom) = _grey(what.picture), what.core
    x, y = expected[0] - what.at[0], expected[1] - what.at[1]
    there, mine = grey[max(0, y + top):y + bottom, max(0, x + left):x + right], _part(picture, what.core)
    if there.shape != mine.shape or not mine.size or blank(mine):
        return None
    fit, same = pieces(mine, there), _around(grey, picture, x, y)
    return Place(*expected, 1.0, same) if np.median(fit) >= MOSTLY and (fit >= SAME).mean() >= 0.7 and same >= 0.9 else None


def twins(screen, what, x, y):
    """Is there something else that looks the same as what was clicked at x, y? Then its surroundings matter."""
    return any(abs(p.x - x) > 6 or abs(p.y - y) > 6 for p in places(_grey(screen), what))


def find(screen, what, expected=None, scale=1.0, twin=False, known=None, thorough=False):
    """Where it is on the screen now: a Place, NOTHING or SEVERAL.

    `expected`: (x, y) where it was, if the window still has the same size. `scale`: how much larger things are on this screen than then.
    `twin`: there were others like it. `thorough`: also try other sizes."""
    grey = _grey(screen)
    if blank(_grey(what.picture)):      # an empty place in an empty area: only right where it was
        return Place(*expected, 1.0, 1.0) if expected and _still_blank(grey, what, expected) else NOTHING
    for size in (scale, *(s * scale for s in SCALES)) if thorough else (scale,):
        found = [p for p in places(grey, what, size, known) if not twin or p.around >= 0.9]
        exact = _exact(grey, what, expected) if expected and size == 1 else None
        if exact:
            found = [exact, *(p for p in found if abs(p.y - exact.y) > 4 or abs(p.x - exact.x) > 60)]
        if not found:
            continue
        here = [p for p in found if expected and abs(p.x - expected[0]) <= 4 and abs(p.y - expected[1]) <= 4]
        found.sort(key=lambda p: -p.around)
        if len(found) == 1 or found[0].around >= 0.6 and found[0].around - found[1].around >= 0.12:
            return found[0]
        return here[0] if here and here[0].around >= found[0].around - 0.05 else SEVERAL
    return NOTHING


def _still_blank(grey, what, expected):
    left, top = expected[0] - what.at[0], expected[1] - what.at[1]
    there = grey[max(0, top):top + what.picture.shape[0], max(0, left):left + what.picture.shape[1]]
    return there.size > 0 and blank(there)


def still_there(picture, what, x, y, scale=1.0):
    """Is it still at x, y of this picture, now that the mouse is on it? Its colour may have changed because of that."""
    what = scaled(what, scale)
    mine = _part(_grey(what.picture), what.core)
    if blank(mine):
        return True
    left, top = max(0, x - what.at[0] + what.core[0] - 4), max(0, y - what.at[1] + what.core[1] - 4)
    grey = _grey(picture)[top:top + mine.shape[0] + 8, left:left + mine.shape[1] + 8]
    if mine.shape[0] > grey.shape[0] or mine.shape[1] > grey.shape[1]:
        return False
    fits = cv2.matchTemplate(_lines(grey), _lines(mine), cv2.TM_CCOEFF_NORMED)
    return float(fits.max()) >= 0.6
