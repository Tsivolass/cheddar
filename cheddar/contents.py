"""Takes the words out of documents, and pictures out of files, for finding them later.

Files come from anywhere, so nothing in them is trusted: every kind has a limit on how much of it is unpacked and read, and
searching.py only uses this in a process of its own, which it stops when a file takes too long. Raises CheddarError or ValueError
if a file is broken, or whatever the reader for PDFs raises.
"""

import re
import struct
import zipfile
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from xml.parsers import expat

import cv2
import numpy as np

from . import CheddarError

LETTERS = 24_000                # of one document. That is about ten pages, and enough to know what it is about
UNPACKED = 40 << 20             # bytes of one part of a Word file or its like
PAGES = 40
SCANNED = 3                     # pages of a scanned document that are read as pictures
SIDE = 1280                     # pictures are made this small before anything looks at them
PIXELS = 120_000_000            # a picture larger than this is left alone

OFFICE = {"docx": r"word/document\.xml", "pptx": r"ppt/slides/slide\d+\.xml", "xlsx": r"xl/(?:workbook|sharedStrings|worksheets/sheet\d+)\.xml",
          "odt": r"content\.xml", "ods": r"content\.xml", "odp": r"content\.xml"}
PLAIN = {"txt", "md", "csv"}
DOCUMENTS = {"pdf", "rtf", "html", "htm", *PLAIN, *OFFICE}
PICTURES = {"jpg", "jpeg", "png", "webp", "bmp", "tif", "tiff", "gif", "tga", "psd"}


def kind_of(path):
    return Path(path).suffix[1:].lower()


class Enough(Exception):
    """There are enough words."""


# -- documents -----------------------------------------------------------------------------------------------------


def words(path, read=None):
    """The words of a document, or "" if there are none in it. `read(picture)` reads the pages of one that was scanned."""
    kind = kind_of(path)
    if kind == "pdf":
        found = _pdf(path, read)
    elif kind in OFFICE:
        found = _office(path, OFFICE[kind])
    else:
        with open(path, "rb") as file:
            found = _letters(file.read(LETTERS * 40 if kind != "txt" else LETTERS * 4))
        found = _html(found) if kind in ("html", "htm") else _rtf(found) if kind == "rtf" else found
    lines = (re.sub(r"[^\S\n]+", " ", line).strip() for line in found.replace("\0", "").splitlines())
    return "\n".join(line for line in lines if line)[:LETTERS]


def _letters(data):
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        if error.start > len(data) - 4:     # only cut off in the middle of a letter
            return data.decode("utf-8-sig", "ignore")
    greek = data.decode("cp1253", "replace")        # what Greek Windows wrote before
    return greek if len(re.findall("[α-ωά-ώ]{3}", greek)) > 3 else data.decode("cp1252", "replace")


def _office(path, wanted):
    """Word, PowerPoint, Excel and OpenDocument files are zip files with XML in them."""
    said, room = [], LETTERS
    with zipfile.ZipFile(path) as packed:
        names = [i for i in packed.infolist() if re.fullmatch(wanted, i.filename)]
        names.sort(key=lambda i: ("sheets/" in i.filename, *map(int, re.findall(r"\d+", i.filename))))
        for part in names[:PAGES * 2]:
            with packed.open(part) as stream:
                found = _xml(stream, room)
            said.append(found)
            room -= len(found)
            if room <= 0:
                break
    return "\n".join(said)


def _xml(stream, room):
    """The words that somebody typed. XML that explains its own rules is refused: no office program writes that, only an attack."""
    parser, out, inside, size = expat.ParserCreate(namespace_separator=" "), [], [], 0

    def begin(name, given):
        name = name.rpartition(" ")[2]
        inside.append(name)
        if name in ("tab", "br", "s"):
            out.append(" ")
        elif name == "sheet":
            out.append(given.get("name", "") + "\n")

    def end(name):
        if inside.pop() in ("p", "h", "si", "is"):
            out.append("\n")

    def letters(data):
        nonlocal size
        # Word and Excel put what was typed in <t>, OpenDocument straight into its paragraphs. The rest is for the program.
        if inside[-1] == "t" or ("body" in inside and "document-content" in inside):
            out.append(data)
            size += len(data)
            if size > room:
                raise Enough

    def rules(*_):
        raise ValueError("it has rules of its own")
    parser.StartElementHandler, parser.EndElementHandler, parser.CharacterDataHandler, parser.StartDoctypeDeclHandler = begin, end, letters, rules
    unpacked = 0
    try:
        while data := stream.read(1 << 16):
            parser.Parse(data)
            unpacked += len(data)
            if unpacked > UNPACKED:
                break
    except Enough:
        pass
    except expat.ExpatError as error:
        if not out:
            raise ValueError(str(error)) from None
    return "".join(out)[:room]


class _Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.hidden = [], 0

    def handle_starttag(self, tag, given):
        self.hidden += tag in ("script", "style")
        if tag in ("p", "br", "div", "li", "tr", "h1", "h2", "h3", "td", "title"):
            self.out.append("\n")

    def handle_endtag(self, tag):
        self.hidden = max(0, self.hidden - (tag in ("script", "style")))

    def handle_data(self, data):
        if not self.hidden:
            self.out.append(data)


def _html(page):
    reader = _Page()
    reader.feed(page)
    return "".join(reader.out)


_RTF = re.compile(r"\\u(-?\d{1,5}) ?\??|\\'([0-9a-f]{2})|\\(par|line|tab)\b ?|\\[a-z]+-?\d* ?|\\[^a-z]|[{}]|[\r\n]+", re.I)
_RTF_REST = re.compile(r"\{\\\*[^{}]*\}|\{\\(?:fonttbl|colortbl|stylesheet|info|pict)\b(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}")


def _rtf(said):
    page = re.search(r"\\ansicpg(\d+)", said)
    code = f"cp{page[1]}" if page and page[1] in ("1250", "1251", "1252", "1253", "1254", "1257", "437", "850") else "cp1252"

    def fix(m):
        if m[1]:
            return chr(int(m[1]) % 65536)
        if m[2]:
            return bytes.fromhex(m[2]).decode(code, "replace")
        return "\n" if (m[3] or "").lower() in ("par", "line") else " " if m[3] else ""
    return _RTF.sub(fix, _RTF_REST.sub("", said)).encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def _pdf(path, read):
    try:
        import logging

        import pypdf
    except ImportError:
        raise CheddarError("I need the package pypdf to read PDFs.") from None
    logging.getLogger("pypdf").setLevel(logging.CRITICAL)       # it says a lot about files that aren't quite right
    document = pypdf.PdfReader(path)
    if document.is_encrypted and not document.decrypt(""):
        return ""
    said, room = [], LETTERS
    for number, page in enumerate(document.pages):
        if number >= PAGES or room <= 0:
            break
        said.append(page.extract_text() or "")
        room -= len(said[-1])
    if read and sum(map(len, said)) < 40 * len(said):       # scanned: there is a picture on every page, and no words
        for number, page in enumerate(document.pages):
            if number >= SCANNED:
                break
            picture = _page_picture(page)
            if picture is not None:
                said.append(read(picture))
    return "\n".join(said)


def _page_picture(page):
    """The largest picture on a page, if it is of a kind that needs no other program."""
    best = None
    things = page.get("/Resources", {}).get_object().get("/XObject", {}).get_object()
    for name in list(things)[:20]:
        thing = things[name].get_object()
        if thing.get("/Subtype") != "/Image":
            continue
        wide, tall = int(thing.get("/Width", 0)), int(thing.get("/Height", 0))
        if wide * tall < 200_000 or wide * tall > PIXELS or best is not None and best.size >= wide * tall * 3:
            continue
        ways = thing.get("/Filter", "")
        ways = [str(w) for w in ways] if isinstance(ways, list) else [str(ways)]
        if ways[-1] == "/DCTDecode" and len(ways) == 1:
            picture = shrunk(cv2.imdecode(np.frombuffer(thing._data, np.uint8), cv2.IMREAD_COLOR), 2 * SIDE)
        elif ways == ["/FlateDecode"] and int(thing.get("/BitsPerComponent", 0)) == 8:
            data = np.frombuffer(thing.get_data(), np.uint8)
            deep = data.size // (wide * tall)
            if deep not in (1, 3):
                continue
            picture = data[:wide * tall * deep].reshape(tall, wide, deep)
            picture = shrunk(cv2.cvtColor(picture, cv2.COLOR_RGB2BGR if deep == 3 else cv2.COLOR_GRAY2BGR), 2 * SIDE)
        else:
            continue
        best = picture if picture is not None else best
    return best


# -- pictures ------------------------------------------------------------------------------------------------------


def shrunk(picture, longest=SIDE):
    if picture is None:
        return None
    scale = longest / max(picture.shape[:2])
    return picture if scale >= 1 else cv2.resize(picture, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)


def size_of(head):
    """(width, height) from the first bytes of a picture, before anything unpacks it. (0, 0) if I can't tell."""
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", head[16:24])
    if head[:3] == b"GIF":
        return struct.unpack("<HH", head[6:10])
    if head[:2] == b"BM":
        wide, tall = struct.unpack("<ii", head[18:26])
        return abs(wide), abs(tall)
    if head[:4] == b"8BPS":
        tall, wide = struct.unpack(">II", head[14:22])
        return wide, tall
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        if head[12:16] == b"VP8X":
            return int.from_bytes(head[24:27], "little") + 1, int.from_bytes(head[27:30], "little") + 1
        if head[12:16] == b"VP8 ":
            wide, tall = struct.unpack("<HH", head[26:30])
            return wide & 0x3FFF, tall & 0x3FFF
        bits = int.from_bytes(head[21:25], "little")
        return (bits & 0x3FFF) + 1, (bits >> 14 & 0x3FFF) + 1
    if head[:2] == b"\xff\xd8":
        at = 2
        while at + 9 < len(head) and head[at] == 0xFF:
            mark = head[at + 1]
            if 0xC0 <= mark <= 0xCF and mark not in (0xC4, 0xC8, 0xCC):
                tall, wide = struct.unpack(">HH", head[at + 5:at + 9])
                return wide, tall
            at += 2 + int.from_bytes(head[at + 2:at + 4], "big")
    if head[:2] in (b"II", b"MM"):
        order = "<" if head[:2] == b"II" else ">"
        at = struct.unpack(order + "I", head[4:8])[0]
        if at + 2 <= len(head):
            sides = {}
            for n in range(struct.unpack(order + "H", head[at:at + 2])[0]):
                row = head[at + 2 + n * 12:at + 14 + n * 12]
                if len(row) == 12:
                    tag, form = struct.unpack(order + "HH", row[:4])
                    sides[tag] = struct.unpack(order + ("H" if form == 3 else "I"), row[8:10] if form == 3 else row[8:])[0]
            return sides.get(256, 0), sides.get(257, 0)
    return 0, 0


def picture(path):
    """A picture in blue, green, red, not larger than it has to be."""
    data = Path(path).read_bytes()
    kind = kind_of(path)
    if kind == "tga":
        found = _tga(data)
    else:
        try:
            wide, tall = size_of(data[:1 << 20])
        except (struct.error, IndexError):
            wide = tall = 0
        if not wide or not tall and data[:2] not in (b"II", b"MM"):
            raise ValueError("it doesn't say how large it is")
        if wide * tall > PIXELS:
            raise CheddarError("That picture is too large.")
        if data[:4] == b"8BPS":
            found = _psd(data, wide, tall)
        else:
            small = wide * tall > 4 * SIDE * SIDE
            found = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_REDUCED_COLOR_2 if small else cv2.IMREAD_COLOR)
    if found is None:
        raise ValueError("it isn't a picture that I can open")
    return shrunk(found)


def _tga(data):
    """Targa, which Unity projects are full of and OpenCV doesn't know."""
    if len(data) < 18:
        raise ValueError("cut off")
    kind, bits, flip = data[2], data[16], data[17] & 0x20
    wide, tall = struct.unpack("<HH", data[12:16])
    deep = bits // 8
    if kind not in (2, 3, 10, 11) or deep not in (1, 3, 4) or data[1] or wide * tall > PIXELS:
        raise ValueError("a kind of Targa that I don't know")
    body = memoryview(data)[18 + data[0]:]
    need = wide * tall * deep
    if kind > 3:
        out, at = bytearray(), 0
        while len(out) < need and at < len(body):
            count = (body[at] & 127) + 1
            if body[at] & 128:
                out += bytes(body[at + 1:at + 1 + deep]) * count
                at += 1 + deep
            else:
                out += body[at + 1:at + 1 + deep * count]
                at += 1 + deep * count
        body = out
    if len(body) < need:
        raise ValueError("cut off")
    found = np.frombuffer(body, np.uint8, need).reshape(tall, wide, deep)
    return _coloured(found if flip else found[::-1])


def _psd(data, wide, tall):
    """The finished picture that Photoshop keeps next to the layers."""
    deep, bits, mode = struct.unpack(">H", data[12:14])[0], *struct.unpack(">HH", data[22:26])
    at = 26
    for _ in range(3):      # colours, settings, layers
        at += 4 + struct.unpack(">I", data[at:at + 4])[0]
    packed = struct.unpack(">H", data[at:at + 2])[0]
    at += 2
    use = 3 if mode == 3 else 1
    if bits != 8 or mode not in (1, 3) or deep < use or packed > 1:
        raise ValueError("a kind of Photoshop file that I don't know")
    if packed == 0:
        flat = np.frombuffer(data, np.uint8, wide * tall * use, at)
    else:
        rows = np.frombuffer(data, ">u2", tall * deep, at)[:tall * use]
        at += 2 * tall * deep
        out = bytearray()
        for size in rows:
            row, stop = bytearray(), at + int(size)
            while at < stop:
                n = data[at]
                if n < 128:
                    row += data[at + 1:at + 2 + n]
                    at += 2 + n
                elif n > 128:
                    row += data[at + 1:at + 2] * (257 - n)
                    at += 2
                else:
                    at += 1
            at = stop
            out += row[:wide].ljust(wide, b"\0")
        flat = np.frombuffer(bytes(out), np.uint8)
    return _coloured(flat.reshape(use, tall, wide).transpose(1, 2, 0)[:, :, ::-1])


def _coloured(found):
    found = np.ascontiguousarray(found)
    return cv2.cvtColor(found, cv2.COLOR_GRAY2BGR) if found.shape[2] == 1 else found[:, :, :3].copy()


def blend_picture(path):
    """The small picture that Blender keeps in a .blend file, or None. New files are packed in a way that needs another program."""
    with open(path, "rb") as file:
        data = file.read(1 << 20)
    if data[:7] != b"BLENDER":
        return None
    wide, order, at = (8 if data[7:8] == b"-" else 4), "<" if data[8:9] == b"v" else ">", 12
    while at + 16 + wide <= len(data):
        size = struct.unpack(order + "I", data[at + 4:at + 8])[0]
        body = at + 16 + wide
        if data[at:at + 4] == b"TEST":
            across, up = struct.unpack(order + "II", data[body:body + 8])
            if not 0 < across * up * 4 <= size - 8 or body + size > len(data):
                return None
            found = np.frombuffer(data, np.uint8, across * up * 4, body + 8).reshape(up, across, 4)[::-1]
            solid = found[:, :, 3:].astype(np.float32) / 255        # what is see-through becomes grey
            return (found[:, :, 2::-1] * solid + 90 * (1 - solid)).astype(np.uint8)
        if data[at:at + 4] not in (b"REND", b"GLOB"):
            return None
        at = body + size
    return None


# -- when a photo was taken ------------------------------------------------------------------------------------------


def taken(path, changed):
    """When a photo was taken: what the camera wrote in it, else the date in its name, else when the file was changed."""
    try:
        with open(path, "rb") as file:
            head = file.read(1 << 16)
    except OSError:
        return changed
    if kind_of(path) in ("jpg", "jpeg", "tif", "tiff", "webp", "png"):
        for found in re.finditer(rb"((?:19|20)\d\d):([01]\d):([0-3]\d) ([0-2]\d):([0-5]\d):([0-5]\d)\0", head):
            try:
                return datetime(*(int(part) for part in found.groups())).timestamp()
            except (ValueError, OverflowError, OSError):
                pass
    found = re.search(r"(?<!\d)(20[0-4]\d)[-_.]?([01]\d)[-_.]?([0-3]\d)(?!\d)", Path(path).stem)
    if found:
        try:
            return datetime(*map(int, found.groups()), 12).timestamp()
        except ValueError:
            pass
    return changed
