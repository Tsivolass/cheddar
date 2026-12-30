"""A title as a picture: white letters of my own font on black, drawn from their outlines. So Greek works, and ffmpeg needs no text part."""

import struct

import cv2
import numpy as np

from .pdf import Font

WIDE, HIGH = 1920, 1080


class Letters(Font):
    """The outlines in a TrueType font: for each picture of a letter a list of closed lines."""

    def __init__(self, file="print-bold.ttf"):
        super().__init__(file)
        data = self.data
        self.tables = {data[at:at + 4].decode("latin-1"): struct.unpack_from(">I", data, at + 8)[0] for at in range(12, 12 + 16 * struct.unpack_from(">H", data, 4)[0], 16)}
        self.units = 1000 / self.scale
        self.long = struct.unpack_from(">h", data, self.tables["head"] + 50)[0]

    def outline(self, glyph, deep=0):
        """[points as (x, y)] of each closed line, in the font's own units."""
        data, loca = self.data, self.tables["loca"]
        start, end = (struct.unpack_from(">2I", data, loca + 4 * glyph) if self.long else (2 * v for v in struct.unpack_from(">2H", data, loca + 2 * glyph)))
        if end <= start or deep > 3:
            return []
        at = self.tables["glyf"] + start
        lines = struct.unpack_from(">h", data, at)[0]
        at += 10
        return self._composed(at, deep) if lines < 0 else self._simple(at, lines)

    def _composed(self, at, deep):
        """A letter made of others, such as one with an accent."""
        data, out, flags = self.data, [], 0x20
        while flags & 0x20:
            flags, glyph = struct.unpack_from(">2H", data, at)
            at += 4
            kind = (">2h" if flags & 2 else ">2H") if flags & 1 else (">2b" if flags & 2 else ">2B")
            x, y = struct.unpack_from(kind, data, at)
            at += struct.calcsize(kind)
            at += 2 if flags & 8 else 4 if flags & 0x40 else 8 if flags & 0x80 else 0
            x, y = (x, y) if flags & 2 else (0, 0)
            out += [[(px + x, py + y) for px, py in line] for line in self.outline(glyph, deep + 1)]
        return out

    def _simple(self, at, count):
        data = self.data
        ends = struct.unpack_from(f">{count}H", data, at)
        total = ends[-1] + 1 if count else 0
        at += 2 * count
        at += 2 + struct.unpack_from(">H", data, at)[0]       # hinting, which I don't need
        flags = []
        while len(flags) < total:
            flag = data[at]
            at += 1
            more = 1
            if flag & 8:
                more, at = more + data[at], at + 1
            flags += [flag] * more
        places = []
        for short, same in ((2, 16), (4, 32)):
            value, found = 0, []
            for flag in flags:
                if flag & short:
                    value += data[at] if flag & same else -data[at]
                    at += 1
                elif not flag & same:
                    value += struct.unpack_from(">h", data, at)[0]
                    at += 2
                found.append(value)
            places.append(found)
        points = [(x, y, flag & 1) for x, y, flag in zip(*places, flags)]
        return [_curve(points[a:b + 1]) for a, b in zip((0, *(e + 1 for e in ends)), ends)]


def _curve(points):
    """The points of one closed line. Between two that aren't on the line lies one that is, and each that isn't bends it."""
    whole = []
    for n, (x, y, on) in enumerate(points):
        px, py, was = points[n - 1]
        if not on and not was:
            whole.append(((x + px) / 2, (y + py) / 2, 1))
        whole.append((x, y, on))
    first = next((n for n, p in enumerate(whole) if p[2]), 0)
    whole = whole[first:] + whole[:first + 1]
    out, n = [whole[0][:2]], 1
    while n < len(whole):
        x, y, on = whole[n]
        if on:
            out.append((x, y))
            n += 1
            continue
        (ax, ay), (bx, by) = out[-1], whole[min(n + 1, len(whole) - 1)][:2]
        out += [((1 - t) ** 2 * ax + 2 * t * (1 - t) * x + t * t * bx, (1 - t) ** 2 * ay + 2 * t * (1 - t) * y + t * t * by) for t in np.linspace(0.125, 1, 8)]
        n += 2
    return out


def picture(words, tallest=130):
    """A 1920x1080 picture with these words in its middle, in at most two lines."""
    font = Letters()
    words = " ".join("".join(c for c in words if ord(c) in font.glyphs or c.isspace()).split())[:80]
    wide = lambda line: sum(font.widths.get(ord(c), 250) for c in line) / 1000
    lines = [words]
    if wide(words) * tallest > WIDE * 0.85 and " " in words:
        parts = words.split()
        lines = min(([" ".join(parts[:n]), " ".join(parts[n:])] for n in range(1, len(parts))), key=lambda two: max(map(wide, two)))
    size = min(tallest, WIDE * 0.85 / max(0.001, *map(wide, lines)))
    out = np.zeros((HIGH, WIDE, 3), np.uint8)
    for row, line in enumerate(lines):
        x, base = (WIDE - wide(line) * size) / 2, HIGH / 2 + size * 0.35 + (row - (len(lines) - 1) / 2) * size * 1.25
        shapes = []
        for c in line:
            for one in font.outline(font.glyphs.get(ord(c), 0)) if not c.isspace() else ():
                shapes.append(np.round(np.array([(x + px / font.units * size, base - py / font.units * size) for px, py in one]) * 16).astype(np.int32))
            x += font.widths.get(ord(c), 250) * size / 1000
        if shapes:
            cv2.fillPoly(out, shapes, (255, 255, 255), cv2.LINE_AA, 4)
    return out
