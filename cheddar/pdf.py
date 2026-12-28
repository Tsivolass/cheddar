"""Writes PDF files: text in any Latin or Greek letters, pictures, lines. Nothing else is needed for it, on any computer.

The font is in the file, so it looks the same everywhere, and the text can be searched and copied. Lengths are in points (72 to an inch) and are
counted from the top left corner of the page.
"""

import struct
import unicodedata
import zlib
from importlib import resources

from .camera import encode_jpeg

A4 = (595.28, 841.89)


class Font:
    """What has to be known about a TrueType font to write with it."""

    def __init__(self, file):
        self.data = data = resources.files("cheddar").joinpath(file).read_bytes()
        number = lambda at, kind="H": struct.unpack_from(">" + kind, data, at)[0]
        tables = {data[at:at + 4].decode("latin-1"): number(at + 8, "I") for at in range(12, 12 + 16 * number(4), 16)}
        self.name = file.partition(".")[0].title().replace("-", "")
        self.scale = 1000 / number(tables["head"] + 18)
        self.box = [round(v * self.scale) for v in struct.unpack_from(">4h", data, tables["head"] + 36)]
        self.up, self.down = (round(v * self.scale) for v in struct.unpack_from(">2h", data, tables["hhea"] + 4))
        self.glyphs = self._letters(tables["cmap"], number)
        wide, last = tables["hmtx"], number(tables["hhea"] + 34) - 1
        self.widths = {c: number(wide + 4 * min(glyph, last)) * self.scale for c, glyph in self.glyphs.items()}

    @staticmethod
    def _letters(cmap, number):
        """{code of a letter: number of its picture in the font}, from a table in format 4."""
        start = next(cmap + number(cmap + 8 + 8 * i, "I") for i in range(number(cmap + 2)) if number(cmap + number(cmap + 8 + 8 * i, "I")) == 4)
        n, out = number(start + 6) // 2, {}
        for i in range(n):
            end, first = number(start + 14 + 2 * i), number(start + 16 + 2 * (n + i))
            shift, at = number(start + 16 + 2 * (2 * n + i)), start + 16 + 2 * (3 * n + i)
            for c in range(first, min(end, 0xFFFE) + 1):
                glyph = number(at + number(at) + 2 * (c - first)) if number(at) else c
                if glyph:
                    out[c] = (glyph + shift) % 65536
        return out


class Pdf:
    def __init__(self, title, language="en"):
        self.title, self.language = title, language
        self.fonts = {False: Font("print.ttf"), True: Font("print-bold.ttf")}
        self.used = {False: set(), True: set()}
        self.pages, self.pictures = [], []

    # -- drawing on the last page ----------------------------------------------------------------------------------------------

    def page(self):
        self.current = []
        self.pages.append(self.current)

    def turn_to(self, number):
        """Go on drawing on an earlier page, counted from 0."""
        self.current = self.pages[number]

    def _draw(self, *words):
        self.current.append(" ".join(f"{w:.2f}" if isinstance(w, float) else str(w) for w in words))

    def _written(self, words, bold):
        """The same text with only letters that the font has."""
        there = self.fonts[bold].glyphs
        return "".join(c if ord(c) in there else " " if c.isspace() else "\ufffd" for c in unicodedata.normalize("NFC", words) if unicodedata.category(c) not in ("Cf", "Mn", "Cs"))

    def width(self, words, size, bold=False):
        return sum(self.fonts[bold].widths[ord(c)] for c in self._written(words, bold)) * size / 1000

    def wrap(self, words, width, size, bold=False):
        """The lines that these words need."""
        lines = []
        for part in words.split("\n"):
            line = ""
            for word in part.split():
                longer = f"{line} {word}".strip()
                if self.width(longer, size, bold) > width and line:
                    lines.append(line)
                    longer = word
                while self.width(longer, size, bold) > width and len(longer) > 1:       # one word that is wider than the line
                    fits = next(n for n in range(len(longer) - 1, 0, -1) if n == 1 or self.width(longer[:n], size, bold) <= width)
                    lines.append(longer[:fits])
                    longer = longer[fits:]
                line = longer
            lines.append(line)
        return lines

    def text(self, x, y, words, size=10, bold=False, grey=0.0, right=False):
        """`y` is the line on which the letters stand. `right`: `x` is where the text ends."""
        written = self._written(words, bold)
        self.used[bold].update(map(ord, written))
        x = x - self.width(words, size, bold) if right else x
        self._draw("BT", float(grey), "g", "/F2" if bold else "/F1", float(size), "Tf", float(x), A4[1] - y, "Td", f"<{written.encode('utf-16-be').hex()}>", "Tj ET")

    def line(self, x1, y1, x2, y2, grey=0.8, thick=0.6):
        self._draw(float(grey), "G", float(thick), "w", float(x1), A4[1] - y1, "m", float(x2), A4[1] - y2, "l S")

    def picture(self, frame, x, y, width, height, quality=82):
        """As large as fits into this space, in the middle of it."""
        tall, wide = frame.shape[:2]
        scale = min(width / wide, height / tall)
        self.pictures.append((encode_jpeg(frame, quality), wide, tall))
        self._draw("q", wide * scale, "0 0", tall * scale, x + (width - wide * scale) / 2, A4[1] - y - (height + tall * scale) / 2, "cm", f"/P{len(self.pictures)}", "Do Q")

    # -- the file --------------------------------------------------------------------------------------------------------------------

    def bytes(self):
        out, places = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"), []

        def add(words, stream=None, packed=False):
            """One object of the file. Returns the way to refer to it."""
            places.append(len(out))
            out.extend(f"{len(places)} 0 obj\n".encode())
            if stream is None:
                out.extend(f"<<{words}>>\nendobj\n".encode())
            else:
                stream = stream if packed else zlib.compress(stream, 9)
                out.extend(f"<<{words}{'' if packed else ' /Filter /FlateDecode'} /Length {len(stream)}>>\nstream\n".encode())
                out.extend(stream)
                out.extend(b"\nendstream\nendobj\n")
            return f"{len(places)} 0 R"

        written = lambda words: f"<{(chr(0xFEFF) + words).encode('utf-16-be').hex()}>"
        fonts = " ".join(f"/F{2 if bold else 1} {self._font(add, bold)}" for bold in (False, True) if self.used[bold])
        pictures = " ".join(f"/P{n} " + add(f"/Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode", jpeg, True)
                            for n, (jpeg, w, h) in enumerate(self.pictures, 1))
        contents = [add("", "\n".join(page).encode()) for page in self.pages]
        parent = f"{len(places) + len(contents) + 1} 0 R"
        pages = [add(f"/Type /Page /Parent {parent} /MediaBox [0 0 {A4[0]} {A4[1]}] /Resources <</Font <<{fonts}>> /XObject <<{pictures}>>>> /Contents {c}") for c in contents]
        add(f"/Type /Pages /Kids [{' '.join(pages)}] /Count {len(pages)}")
        root = add(f"/Type /Catalog /Pages {parent} /Lang ({self.language}) /ViewerPreferences <</DisplayDocTitle true>>")
        info = add(f"/Title {written(self.title)} /Producer (Cheddar)")
        start = len(out)
        out.extend(f"xref\n0 {len(places) + 1}\n0000000000 65535 f \n".encode())
        out.extend("".join(f"{at:010d} 00000 n \n" for at in places).encode())
        out.extend(f"trailer\n<</Size {len(places) + 1} /Root {root} /Info {info}>>\nstartxref\n{start}\n%%EOF\n".encode())
        return bytes(out)

    def _font(self, add, bold):
        """A letter goes by its Unicode number in the text, so that looking for words works. One table says which picture of the font that is."""
        font, used = self.fonts[bold], sorted(self.used[bold])
        file = add(f"/Length1 {len(font.data)}", font.data)
        about = add(f"/Type /FontDescriptor /FontName /{font.name} /Flags 32 /FontBBox [{' '.join(map(str, font.box))}] /ItalicAngle 0 /Ascent {font.up} /Descent {font.down} "
                    f"/CapHeight 729 /StemV {140 if bold else 80} /FontFile2 {file}")
        glyphs = bytearray(2 * (max(font.glyphs) + 1))
        for c, glyph in font.glyphs.items():
            struct.pack_into(">H", glyphs, 2 * c, glyph)
        table = add("", bytes(glyphs))
        widths = " ".join(f"{c} [{font.widths[c]:.0f}]" for c in used)
        letters = add(f"/Type /Font /Subtype /CIDFontType2 /BaseFont /{font.name} /CIDSystemInfo <</Registry (Adobe) /Ordering (Identity) /Supplement 0>> /FontDescriptor {about} "
                      f"/CIDToGIDMap {table} /DW 600 /W [{widths}]")
        rows = [f"<{c:04x}> <{c:04x}>" for c in used]
        same = "\n".join(f"{len(rows[i:i + 100])} beginbfchar\n" + "\n".join(rows[i:i + 100]) + "\nendbfchar" for i in range(0, len(rows), 100))
        unicode = add("", ("/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CIDSystemInfo <</Registry (Adobe) /Ordering (UCS) /Supplement 0>> def "
                           "/CMapName /Adobe-Identity-UCS def /CMapType 2 def\n1 begincodespacerange\n<0000> <ffff>\nendcodespacerange\n"
                           f"{same}\nendcmap CMapName currentdict /CMap defineresource pop end end").encode())
        return add(f"/Type /Font /Subtype /Type0 /BaseFont /{font.name} /Encoding /Identity-H /DescendantFonts [{letters}] /ToUnicode {unicode}")
