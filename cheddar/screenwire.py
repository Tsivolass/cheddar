"""A picture of a screen over a line: only the parts that changed, as small JPEG pictures, and checked again before they are opened.

The picture is cut into a grid of squares. What changed goes as rectangles of squares, each with its corner in front of it.
"""

import struct

import cv2
import numpy as np

BLOCK = 128
WIDEST = 1920
TALLEST = 2400
PIECE = 200 << 10       # bytes of one JPEG: the line takes 256 KB in one message
STILL = 80              # the quality of what stands still, so that text can be read
_HEAD = struct.Struct(">HH")


def fit(picture):
    """No wider than WIDEST and no taller than TALLEST."""
    height, width = picture.shape[:2]
    scale = min(1.0, WIDEST / width, TALLEST / height)
    return picture if scale == 1 else cv2.resize(picture, (max(1, round(width * scale)), max(1, round(height * scale))), interpolation=cv2.INTER_AREA)


def grid(picture):
    return (picture.shape[0] + BLOCK - 1) // BLOCK, (picture.shape[1] + BLOCK - 1) // BLOCK


def changed(before, now):
    """Which squares differ, as a grid of True and False. Everything if the size changed."""
    if before is None or before.shape != now.shape:
        return np.ones(grid(now), bool)
    rows, columns = grid(now)
    squares = [[cv2.norm(before[y:y + BLOCK, x:x + BLOCK], now[y:y + BLOCK, x:x + BLOCK], cv2.NORM_INF) > 0 for x in range(0, columns * BLOCK, BLOCK)]
               for y in range(0, rows * BLOCK, BLOCK)]
    return np.array(squares)


def rectangles(squares):
    """The True squares as few rectangles: (column, row, columns, rows)."""
    found, open_ = [], {}       # open_: (first column, length) -> the rectangle that may still grow downwards
    for row, line in enumerate(squares):
        runs, column = [], 0
        while column < len(line):
            if line[column]:
                end = column
                while end < len(line) and line[end]:
                    end += 1
                runs.append((column, end - column))
                column = end
            else:
                column += 1
        for run in [r for r in open_ if r not in runs]:
            found.append(tuple(open_.pop(run)))
        for run in runs:
            if run in open_:
                open_[run][3] += 1
            else:
                open_[run] = [run[0], row, run[1], 1]
    return found + [tuple(r) for r in open_.values()]


def encode(picture, rectangle, quality):
    """The messages for one rectangle of squares: more than one if it is too big for the line."""
    column, row, columns, rows = rectangle
    x, y = column * BLOCK, row * BLOCK
    cut = picture[y:y + rows * BLOCK, x:x + columns * BLOCK]
    good, jpeg = cv2.imencode(".jpg", cut, [cv2.IMWRITE_JPEG_QUALITY, quality, cv2.IMWRITE_JPEG_SAMPLING_FACTOR,
                                            cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444 if quality >= STILL else cv2.IMWRITE_JPEG_SAMPLING_FACTOR_420])
    if good and len(jpeg) <= PIECE:
        return [_HEAD.pack(x, y) + jpeg.tobytes()]
    half = columns // 2 if columns >= rows else 0
    if half:
        return encode(picture, (column, row, half, rows), quality) + encode(picture, (column + half, row, columns - half, rows), quality)
    if rows > 1:
        return encode(picture, (column, row, columns, rows // 2), quality) + encode(picture, (column, row + rows // 2, columns, rows - rows // 2), quality)
    return encode(picture, rectangle, quality - 15) if quality > 20 else []


def jpeg_size(data):
    """(width, height) as the start of a JPEG says it, without opening it. None if it isn't one."""
    if data[:2] != b"\xff\xd8":
        return None
    at = 2
    while at + 9 <= len(data) and data[at] == 0xFF:
        marker, length = data[at + 1], int.from_bytes(data[at + 2:at + 4], "big")
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = int.from_bytes(data[at + 5:at + 7], "big"), int.from_bytes(data[at + 7:at + 9], "big")
            return width, height
        if marker == 0xDA or length < 2:
            return None
        at += 2 + length
    return None


def size_of(width, height):
    """A frame size from the other side, or None."""
    good = all(isinstance(v, int) and not isinstance(v, bool) for v in (width, height)) and 16 <= width <= WIDEST and 16 <= height <= TALLEST
    return (width, height) if good else None


def paint(canvas, message):
    """Put one rectangle that came in on the canvas. False if it isn't a JPEG that fits there, and then nothing was opened."""
    if len(message) <= _HEAD.size:
        return False
    x, y = _HEAD.unpack_from(message)
    jpeg = message[_HEAD.size:]
    size = jpeg_size(jpeg)
    if not size or x % BLOCK or y % BLOCK or not (0 < size[0] <= canvas.shape[1] - x and 0 < size[1] <= canvas.shape[0] - y):
        return False
    cut = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if cut is None or cut.shape[1::-1] != size:
        return False
    canvas[y:y + size[1], x:x + size[0]] = cut
    return True
