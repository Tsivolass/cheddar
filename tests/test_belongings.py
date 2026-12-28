"""Measuring with a card, what fits where, naming parts, having things already, and the insurance list."""

import base64
import re
import time
import zlib
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from conftest import voice
from test_api import ok
from test_records import web  # noqa: F401  (a fixture)

from cheddar import CheddarError, belongings, fitting, insurance, measure, owned
from cheddar.camera import decode_jpeg, encode_jpeg
from cheddar.commands import Assistant, normalise
from cheddar.lending import Lending
from cheddar.pdf import Pdf
from cheddar.store import Store

GUIDE = Path(__file__).parent.parent / "docs" / "parts" / "belongings.md"
FOCAL = 0.72


def scene(tilt=25.0, turn=20.0, card=(150, 40, 30), table=(150, 175, 190), thing=None, size=(1600, 1200), far=420.0, seed=1):
    """(a photo of a table with a card on it, the function from mm on the table to pixels). `thing`: (x, y, width, height, colour) in mm from the card's corner."""
    rng = np.random.default_rng(seed)
    a, b = np.radians([tilt, turn])
    lean = np.array([[1, 0, 0], [0, np.cos(a), -np.sin(a)], [0, np.sin(a), np.cos(a)]])
    spin = np.array([[np.cos(b), -np.sin(b), 0], [np.sin(b), np.cos(b), 0], [0, 0, 1]])
    both, f = lean @ spin, FOCAL * size[0]
    at = np.array([0, 0, far]) - both @ np.array([90, 30, 0])
    h = np.array([[f, 0, size[0] / 2], [0, f, size[1] / 2], [0, 0, 1]]) @ np.column_stack([both[:, 0], both[:, 1], at])
    to = lambda points: cv2.perspectiveTransform(np.array([points], np.float64), h)[0]
    sheet = np.full((1200, 1600, 3), table, np.uint8)           # the table from above, 4 pixels to a mm, and the corner of the card at (120, 120) mm
    sheet = np.clip(sheet + rng.normal(0, 6, sheet.shape), 0, 255).astype(np.uint8)
    paint = lambda x, y, w, h, colour: cv2.rectangle(sheet, (round((x + 120) * 4), round((y + 120) * 4)), (round((x + w + 120) * 4), round((y + h + 120) * 4)), colour, -1)
    face = np.zeros(sheet.shape[:2], np.uint8)
    x, y, w, high, r = 480, 480, round(85.6 * 4), round(53.98 * 4), round(3.18 * 4)
    cv2.rectangle(face, (x + r, y), (x + w - r, y + high), 255, -1)
    cv2.rectangle(face, (x, y + r), (x + w, y + high - r), 255, -1)
    for cx in (x + r, x + w - r):
        for cy in (y + r, y + high - r):
            cv2.circle(face, (cx, cy), r, 255, -1)
    sheet[face > 0] = card
    paint(8, 30, 45, 5, (235, 235, 235))        # where the number is
    if thing:
        paint(*thing)
    m = h @ np.array([[0.25, 0, -120], [0, 0.25, -120], [0, 0, 1]])
    photo = cv2.warpPerspective(sheet, m, size, flags=cv2.INTER_AREA, borderMode=cv2.BORDER_CONSTANT, borderValue=table)
    photo = np.clip(cv2.GaussianBlur(photo, (0, 0), 1.0) + rng.normal(0, 3, photo.shape), 0, 255).astype(np.uint8)
    return photo, to


def photo_of(frame):
    return base64.b64encode(encode_jpeg(frame, 92)).decode()


def send(web, path, **data):  # noqa: F811
    return web.post(path, data)


@pytest.fixture
def home(cheddar):
    belongings.add(cheddar, None)
    return cheddar


def says(a, words, who=None):
    return a.handle(words, who).text


# -- measuring ------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("tilt,turn,card,table", [(0, 5, (150, 40, 30), (150, 175, 190)), (30, 40, (30, 30, 200), (60, 70, 60)), (40, -70, (240, 240, 240), (90, 60, 40)), (20, 120, (40, 170, 240), (200, 200, 205))])
def test_finds_the_card_and_measures(tilt, turn, card, table):
    photo, to = scene(tilt, turn, card, table)
    size = photo.shape[1], photo.shape[0]
    found = measure.cards(photo)[0]
    true = to(measure.WHOLE)
    assert found.sure
    assert min(np.abs(np.roll(found.corners, k, 0) - true).max() for k in (0, 2)) < 3
    for focal in (None, FOCAL):
        maps = measure.maps(found.corners, size, focal)
        for a, b in (([-20, -30], [150, -30]), ([100, -20], [100, 90]), ([-30, 80], [130, -40])):
            mm, off = measure.length(maps, *to([a, b]), size)
            real = np.hypot(b[0] - a[0], b[1] - a[1])
            assert abs(mm - real) <= off and off < 0.08 * real


def test_a_card_that_was_pointed_out_by_hand():
    photo, to = scene()
    true = to(measure.WHOLE)
    corners, exact = measure.placed(photo, true[[2, 0, 3, 1]] + [[5, -4], [-4, 5], [3, 4], [-5, 2]])
    assert exact and min(np.abs(np.roll(corners, k, 0) - true).max() for k in (0, 2)) < 3
    plain = np.full((600, 800, 3), 128, np.uint8)
    corners, exact = measure.placed(plain, [[100, 100], [300, 100], [300, 226], [100, 226]])
    assert not exact
    sure, unsure = (measure.length(measure.maps(corners, (800, 600), by_hand=hand), (400, 300), (700, 300), (800, 600))[1] for hand in (False, True))
    assert unsure > 1.5 * sure


def test_no_card_in_nothing():
    assert measure.cards(np.full((600, 800, 3), 128, np.uint8)) == []
    assert not any(c.sure for c in measure.cards(np.random.default_rng(0).integers(0, 255, (600, 800, 3), np.uint8)))


def test_focal_length_from_the_file():
    entry = lambda tag, kind, value: tag.to_bytes(2, "big") + kind.to_bytes(2, "big") + b"\0\0\0\1" + (value.to_bytes(2, "big") + b"\0\0" if kind == 3 else value.to_bytes(4, "big"))
    head = b"\xff\xd8\xff\xe1\0\x40Exif\0\0MM\0*\0\0\0\x08" + b"\0\1" + entry(0x8769, 4, 26) + b"\0\0\0\0" + b"\0\1" + entry(0xA405, 3, 26)
    assert measure.focal(head, (4000, 3000)) == pytest.approx(26 / 43.27 * 1.25)
    for junk in (b"", b"Exif\0\0", head[:30], head[:50], b"Exif\0\0XX" + b"\0" * 60, b"Exif\0\0II*\0\xff\xff\xff\xff" + b"\xff" * 40):
        assert measure.focal(junk, (4000, 3000)) is None


def test_the_outline_of_the_thing_next_to_the_card():
    photo, _ = scene(thing=(105, -10, 90, 60, (40, 140, 40)))
    size = photo.shape[1], photo.shape[0]
    corners = measure.cards(photo)[0].corners
    maps = measure.maps(corners, size)
    (long, off), (short, _) = measure.size_of(measure.beside(photo, corners, maps), maps, size)
    assert abs(long - 90) < 4 and abs(short - 60) < 4 and off < 8
    alone, _ = scene()
    assert measure.beside(alone, corners, maps) is None


# -- sizes in words -------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("words,sides", [
    ("60 by 30 by 80 centimetres", (600, 800, 300)), ("sixty by thirty by eighty centimeters", (600, 800, 300)), ("a hundred and twenty by sixty cm", (1200, None, 600)),
    ("62 cm wide", (620, None, None)), ("2 metres wide and 60 cm deep", (2000, None, 600)), ("one and a half metres long", (1500, None, None)), ("1,5 m tall", (None, 1500, None)),
    ("12 by 8 inches", (304.8, None, 203.2)), ("1.5 m long and 80 cm wide", (800, None, 1500)), ("60 wide 30 deep and 80 high cm", None), ("half a metre", (500, None, None)),
    ("60 by 30 by 80", (600, 800, 300)), ("6 by 3 by 8", (60, 80, 30)), ("3 by 4", None), ("5 metres away", None), ("60 minutes", None), ("5", None), ("60cm wide and 70cm wide", None), ("900 metres long", None), ("0 cm wide", None)])
def test_told_sizes(words, sides):
    found = fitting.told("shelf", words)
    if sides is None:
        assert found is None
    else:
        assert tuple(found.get(s) for s in fitting.SIDES) == tuple(v and pytest.approx(v) for v in sides)


def row(name, width=None, height=None, depth=None, off=1):
    return {"name": name, "sides": {s: (v, off) for s, v in (("width", width), ("height", height), ("depth", depth)) if v}}


@pytest.mark.parametrize("thing,space,how,answer", [
    (row("desk", 600), row("gap next to the fridge", 620), "next to", "Yes, with 2 cm to spare."),
    (row("desk", 650), row("gap next to the fridge", 620), "next to", "No, it's 3 cm too wide, unless you turn it: I don't know how deep the desk is."),
    (row("desk", 650, None, 700), row("gap next to the fridge", 620), "next to", "No, even turned it's 3 cm too wide."),
    (row("rug", 650), row("door", 620, 2000), "through", "No, it's 3 cm too wide, unless you turn it: I don't know how high the rug is."),
    (row("desk", 1200, None, 600), row("gap next to the fridge", 620), "next to", "Yes, if you turn it, with 2 cm to spare."),
    (row("desk", 618), row("gap next to the fridge", 620), "next to", "Just barely: 2 mm to spare."),
    (row("desk", 615, off=8), row("gap next to the fridge", 620), "next to", "Too close to say: 5 mm to spare, and I can be off by 9 mm."),
    (row("desk", 625, off=8), row("gap next to the fridge", 620), "next to", "Probably not. It looks 5 mm too wide, and I can be off by 9 mm."),
    (row("shoes", 300, 100, 300), row("box", 200, 200, 200), "in", "No, even turned they're 10 cm too wide."),
    (row("tray", 300, 480, 280), row("cupboard", 500, 400, 300), "in", "Yes, if you turn it, with 2 cm to spare."),
    (row("lamp", None, 300), row("cupboard", 500, 400, 300), "in", "The height fits, with 10 cm to spare, but I don't know how wide and deep the lamp is."),
    (row("lamp", None, 300), row("gap next to the fridge", 620), "next to", "I don't know how wide the lamp is."),
    (row("box", 300, 480, 300), row("space under the bed", None, 250), "under", "No, it's 23 cm too high."),        # it may not be laid down
    (row("lamp", 200, 900, 200), row("desk", 1200, 750, 600), "on", "Yes, with 40 cm to spare."),                    # how high the desk is doesn't matter
    (row("couch", 2200, 850, 950), row("door", 800, 2000), "through", "No, even turned it's 5 cm too wide.")])
def test_what_fits(thing, space, how, answer):
    assert fitting.fits(thing, space, how) == answer


def test_sizes_by_voice(home):
    assert says(home, "The shelf is 60 by 30 by 80 centimetres") == "Okay, the shelf is 60 cm wide, 80 cm high and 30 cm deep."
    assert says(home, "the gap next to the fridge is 62 cm wide") == "Okay, the gap next to the fridge is 62 cm wide."
    assert says(home, "My Desk is 1.2 metres wide and 60cm deep") == "Okay, the Desk is 120 cm wide and 60 cm deep."
    assert says(home, "the height of the desk is seventy five centimetres") == "Okay, the Desk is 75 cm high."
    assert says(home, "will the desk fit next to the fridge?") == "Yes, if you turn it, with 2 cm to spare."
    assert says(home, "is the gap beside the fridge wide enough for the shelf") == "Yes, with 2 cm to spare."
    assert says(home, "Will a 70 cm wide dishwasher fit next to the fridge?") == "No, it's 8 cm too wide, unless you turn it: I don't know how deep it is."
    assert says(home, "how wide is the gap next to the fridge?") == "The gap next to the fridge is 62 cm wide."
    assert says(home, "how tall is the gap next to the fridge?") == "I only know that the gap next to the fridge is 62 cm wide."
    assert says(home, "will the desk fit behind the door") == "I don't know how big the space behind the door is. Tell me, or measure it on my Tools page."
    assert says(home, "will the couch fit through the door") == "I don't know how big the couch and the door are. Tell me, or measure it on my Tools page."
    assert says(home, "forget how big the shelf is") == "Forgotten."
    assert home.tools.sizes.find("shelf") is None


LOOK_ALIKES = ["my dad is 1.80 m tall", "my height is 1.8 m", "my tv is 55 inches", "the shop is 5 metres away", "the meeting is at 5 in the kitchen", "the movie is 120 minutes long",
               "the game is 3 by 4", "the answer is 5", "will the bus go through the city", "will it fit in the budget", "does this go in the fridge", "do you fit in the car",
               "how long is the movie", "how big is greece", "how tall are you", "how deep is the sea", "do i already have a meeting tomorrow", "do i already have plans",
               "remember that as my favourite song", "where can i buy tickets for the concert", "do i have everything", "make a list for shopping", "what is this", "what key is this",
               "will the match go on after midnight", "is the pizza big enough for everyone", "my flight is 3 hours long", "my lucky numbers are 3, 4 and 5", "how big is it", "how tall is that", "do i have one", "where can i buy it", "do i have it",
               "which store has the best prices", "do i have a hammer", "do i have a receipt for the desk"]


@pytest.mark.parametrize("words", LOOK_ALIKES)
def test_other_sentences_are_left_alone(home, words, monkeypatch):
    mine = []
    for pattern, function in belongings.EARLY:
        match = pattern.fullmatch(normalise(words))
        if match and function(home, None, **match.groupdict()) is not None:
            mine.append(function.__name__)
    assert mine == [] and home.tools.sizes.rows() == []


def test_who_may_change_sizes(home, store):
    store.enroll("ana", "trusted", voice(seed=5).embedding)
    stranger = voice(seed=9)
    assert "won't change anything" in says(home, "the desk is 60 cm wide", stranger)
    assert says(home, "the desk is 60 cm wide", voice("ana", "trusted")) == "Okay, the desk is 60 cm wide."
    assert "won't change anything" in says(home, "forget how big the desk is", stranger)
    assert says(home, "how wide is the desk", stranger) == "The desk is 60 cm wide."


def test_ghost_mode(home, store):
    says(home, "the desk is 60 cm wide")
    store.ghost = True
    for words in ("the box is 20 cm wide", "how big is this", "what screw is this", "do i have another one of these", "make my insurance list"):
        assert says(home, words).startswith("Ghost mode is on"), words
    assert says(home, "how wide is the desk") == "The desk is 60 cm wide."
    assert [r["name"] for r in home.tools.sizes.rows()] == ["desk"]


def test_sizes_survive_a_restart_and_are_forgotten_with_everything(tmp_path):
    a = Assistant(Store(tmp_path / "x"))
    belongings.add(a, None)
    says(a, "το γραφείο")       # Greek that means nothing here does no harm
    says(a, "my Ψυγείο is 60 cm wide")
    a.store.close()
    b = Assistant(Store(tmp_path / "x"))
    belongings.add(b, None)
    assert says(b, "how wide is the ψυγείο") == "The Ψυγείο is 60 cm wide."
    b.store.forget_everything()
    assert b.tools.sizes.rows() == []
    b.store.close()


def test_how_big_is_this(seeing, watcher, store):
    belongings.add(seeing, None)
    assert says(seeing, "how big is this?") == "Lay a bank card flat next to it, with its back up, and ask me again."
    watcher.camera.frame, _ = scene(thing=(105, -10, 90, 60, (40, 140, 40)))
    said = says(seeing, "how big is this?")
    numbers = [float(n) for n in re.fullmatch(r"About ([\d.]+) by ([\d.]+) cm\.", said).groups()]
    assert abs(numbers[0] - 9) < 0.5 and abs(numbers[1] - 6) < 0.5
    assert says(seeing, "save that as the Box").startswith("Okay, the Box is ")
    assert says(seeing, "the cupboard is 50 by 40 by 30 cm") and says(seeing, "will it fit in the cupboard?") == "The width and depth fit, but I don't know how high it is."
    assert store.rows("SELECT COUNT(*) AS n FROM pictures")[0]["n"] == 0        # the card's picture is nowhere


# -- parts, and what they have ----------------------------------------------------------------------------------------------------------------


class Claude:
    send_pictures = available = True

    def __init__(self, **answer):
        self.answer = {"name": "M4 x 12 mm countersunk screw", "kind": "screw", "alike": "M5 screws", "sure": True, **answer}
        self.pictures, self.requests, self.asked = [], [], []

    def _see(self, frame, request, schema):
        assert set(schema["required"]) == set(self.answer)
        self.pictures.append(frame)
        self.requests.append(request)
        return dict(self.answer)

    def ask(self, question, remember, look, hands=None, about="", style=""):
        assert look() is None and "drawer" not in remember()
        self.asked.append(question)
        return "Praktiker has them for 2,50 euros."


@pytest.fixture
def shown(seeing, watcher):
    """Somebody holds up a green thing next to a card, with a face behind it."""
    belongings.add(seeing, None)
    seeing.house.faces = lambda frame, people: [SimpleNamespace(box=(0.02, 0.02, 0.12, 0.2))]
    frame, to = scene(thing=(105, -10, 90, 60, (40, 140, 40)))
    frame[20:240, 30:190] = np.random.default_rng(2).integers(0, 255, (220, 160, 3), np.uint8)
    corners = to([[105, -10], [195, 50], [195, -10], [105, 50]]) / (1600, 1200)
    box = (*corners.min(0), *corners.max(0))
    watcher.camera.frame, watcher.detector.things = frame, [("green thing", 0.9, box)]
    seeing.brain = Claude()
    seeing.where_the_card_is = to(measure.WHOLE)
    return seeing


def test_what_part_is_this(shown, store):
    store.add_stash_items("garage drawer", [("screw", 20, "M4 countersunk")])
    said = says(shown, "what screw is this?")
    assert said.startswith("That's an M4 x 12 mm countersunk screw, easily mistaken for M5 screws.")
    assert said.endswith("You have similar ones: 20 screws (M4 countersunk) in the garage drawer.")
    assert re.search(r"measured with a card next to it: about (?:8[6-9]|9[0-4]) by (?:5[7-9]|6[0-4]) mm", shown.brain.requests[0])
    sent, = shown.brain.pictures
    white = (sent.min(2) > 215).mean()
    assert white < 0.0005       # the number on the card was nearly white, and nothing else is
    assert store.rows("SELECT COUNT(*) AS n FROM pictures")[0]["n"] == 0


def test_faces_are_hidden_or_nothing_is_sent(shown):
    clean = owned.faceless(shown.house, shown.watcher.camera.frame)
    assert len(np.unique(clean[30:200, 40:180].reshape(-1, 3), axis=0)) <= 16
    shown.house.faces = None
    assert "look for faces to hide" in says(shown, "what part is this") or not shown.brain.pictures
    assert shown.brain.pictures == []


def test_where_can_i_buy_this(shown):
    assert says(shown, "where can i buy this?") == "Praktiker has them for 2,50 euros."
    assert "M4 x 12 mm countersunk screw" in shown.brain.asked[0] and len(shown.brain.pictures) == 1
    assert says(shown, "where can i buy one of these") == "Praktiker has them for 2,50 euros."
    assert len(shown.brain.pictures) == 1       # I had just seen it
    shown.brain = None
    assert "need Claude" in says(shown, "where can i buy a hammer")


def test_without_a_key(shown):
    shown.brain.available = False
    said = says(shown, "what part is this?")
    assert said.startswith("I think that's ") or said == "I can't tell what that is."
    assert shown.brain.pictures == []


def test_another_one_of_these(shown, watcher, store):
    shown.brain = Claude(name="green thing", kind="green thing", alike="")
    shown.see(*watcher.detector.things)
    assert store.objects()
    assert says(shown, "do i have another one of these?") == "Not that I know of."      # the one in my hand doesn't count
    store.add_stash_items("bed drawer", [("green thing", 2, "")])
    assert says(shown, "do i have more of these?") == "You have 2 green things in the bed drawer."


def add_object(store, name, vector=None, frame=None, room="garage", place="on the shelf", at=None):
    file = store.save_snapshot(encode_jpeg(np.full((300, 400, 3), 90, np.uint8) if frame is None else frame), (0.2, 0.2, 0.8, 0.8), name)
    v = None if vector is None else (np.array(vector, np.float32) / np.linalg.norm(vector)).astype(np.float32).tobytes()
    number = store._write("INSERT INTO objects (room_id, name, label, source, place, box, first_seen, last_seen, snapshot, embedding) VALUES (?, ?, ?, 'seen', ?, ?, ?, ?, ?, ?)",
                          store.room_number(room), name, name, place, "[0.2, 0.2, 0.8, 0.8]", at or time.time(), time.time() - 3 * 86400, file, v).lastrowid
    store._write("UPDATE pictures SET object_id = ? WHERE file = ?", number, file)
    return number


def test_do_i_already_have(home, store):
    add_object(store, "hammer")
    store.add_stash_items("bed drawer", [("HDMI cable", 3, "")])
    said = home.handle("do i already have a hammer?")
    assert said.text.startswith("Yes, a hammer, on the shelf") and said.snapshot
    assert says(home, "do i have an hdmi cable at home") == "You have 3 HDMI cables in the bed drawer."
    assert says(home, "have i already got a drill") == "Not that I know of."


def test_what_was_lent_is_mine_too(home, store):
    home.lending = Lending(store)
    home.lending.lent("drill", "Fame")
    assert says(home, "do i already have a drill?") == "Yes. You lent it to Fame just now."


@pytest.mark.parametrize("vector,name,kind,answer", [
    ([1, 0.1, 0], "claw hammer", "hammer", "a hammer"), ([1, 0.02, 0], "", "", "Yes, a hammer"), ([0, 1, 0], "", "", "Not that I know of."),
    ([1, 0.6, 0], "wrench", "wrench", "Not that I know of."), ([1, 0.0, 0], "gavel", "gavel", "You have one that's similar: a hammer"), ([0, 1, 0], "hammer", "hammer", "Yes, a hammer")])
def test_by_look_and_by_name(home, store, vector, name, kind, answer):
    add_object(store, "hammer", [1, 0, 0])
    v = np.array(vector, np.float32)
    match = home.tools.owned.find(owned.Seen(name=name, kind=kind, vector=v / np.linalg.norm(v)))
    assert answer in owned.Owned.words(match)
    guess = home.tools.owned.find(owned.Seen(name="toothbrush", kind="toothbrush", sure=False, vector=np.array([1, 0.1, 0], np.float32) / np.hypot(1, 0.1)))
    assert owned.Owned.words(guess).startswith("Yes, a hammer")       # my own word for it was only a guess


# -- the list for the insurance ----------------------------------------------------------------------------------------------------------------


def streams(pdf):
    """The unpacked streams of a PDF."""
    out = []
    for head, body in re.findall(rb"<<([^\n]*)/Length \d+>>\nstream\n(.*?)\nendstream", pdf, re.S):
        out.append(zlib.decompress(body) if b"FlateDecode" in head else body)
    return out


def words_of(pdf):
    return "\n".join(bytes.fromhex(t.decode()).decode("utf-16-be") for s in streams(pdf) for t in re.findall(rb"Td <([0-9a-f]*)> Tj", s))


def test_a_pdf_is_sound():
    pdf = Pdf("Λίστα", "el")
    pdf.page()
    pdf.text(50, 50, "Ποδήλατο ΐ (100%) \\ €5")
    pdf.text(50, 70, "bold", bold=True)
    pdf.picture(np.zeros((30, 40, 3), np.uint8), 50, 100, 100, 100)
    pdf.page()
    pdf.text(50, 50, "漢 emoji 🎧 \u200bend")
    data = pdf.bytes()
    at = int(re.search(rb"startxref\n(\d+)", data)[1])
    assert data[at:].startswith(b"xref")
    places = re.findall(rb"(\d{10}) 00000 n ", data[at:])
    assert all(data[int(p):].startswith(b"%d 0 obj" % n) for n, p in enumerate(places, 1))
    assert "Ποδήλατο ΐ (100%) \\ €5" in words_of(data) and "\ufffd emoji \ufffd end" in words_of(data)
    assert b"/ToUnicode" in data and any(b"<03a0> <03a0>" in s for s in streams(data) if b"beginbfchar" in s)       # Π can be searched for
    assert b"/Count 2" in data


def test_long_words_are_wrapped():
    pdf = Pdf("x")
    lines = pdf.wrap("ab " + "W" * 60 + " cd", 100, 10)
    assert all(pdf.width(line, 10) <= 100 for line in lines) and "".join(lines).replace(" ", "") == "ab" + "W" * 60 + "cd"


@pytest.mark.parametrize("words,value", [("129,90 euros", 129.9), ("1.299,00 €", 1299), ("1,299.50", 1299.5), ("€ 45", 45), ("1.500", 1500), ("$20", None), ("", None), ("20 GBP", None), ("free", None)])
def test_amounts(words, value):
    assert insurance.amount(words) == value


@pytest.fixture
def owner(seeing, store, tmp_path):
    belongings.add(seeing, None)
    seeing.house.faces = lambda frame, people: []
    noise = np.random.default_rng(1).integers(0, 255, (600, 800, 3), np.uint8)
    add_object(store, "guitar", frame=noise, room="bedroom", at=time.time() - 90 * 86400)
    add_object(store, "ποδήλατο")
    add_object(store, "diary", room="bedroom")
    store.describe("diary", private=True)
    store.add_stash_items("bed drawer", [("HDMI cable", 3, "")])
    store.put("INSERT INTO papers (kind, title, about, words, day, price, picture, at) VALUES ('receipt', 'receipt for guitar and amplifier', '', 'ΝΑΚΑΣ ΑΕ', '2025-05-03', '450,00 euros', ?, ?)",
              store.save_paper(encode_jpeg(noise)), time.time())
    seeing.folder = tmp_path / "Documents"
    seeing.folder.mkdir()
    seeing.opened, seeing.announced = [], []
    seeing.hands = SimpleNamespace(computer=SimpleNamespace(folder=lambda name: seeing.folder, show=seeing.opened.append), places=dict, counting=False)
    seeing.announce = seeing.announced.append
    return seeing


def test_the_insurance_list(owner, store):
    entries = {e["name"]: e for e in owner.tools.insurance.entries()}
    assert entries["guitar"]["value"] == 450 and entries["guitar"]["on"] and not entries["diary"]["on"]
    owner.tools.insurance.change("ποδήλατο", "garage", value=800.0, note="Αριθμός πλαισίου 42")
    assert says(owner, "make my insurance list") == "On it."
    owner.tools.insurance.thread.join(30)
    path, = owner.folder.iterdir()
    assert owner.opened == [path] and owner.announced == ["Your insurance list is in Documents, with 3 things."]
    words = words_of(path.read_bytes())
    for part in ("Ποδήλατο", "Αριθμός πλαισίου 42", "€800", "Guitar", "€450", "Total value: €1,250  (2 of 3 have a value)", "3 × HDMI cable", "from ΝΑΚΑΣ ΑΕ", "3 May 2025", "Page 1 of 2"):
        assert part in words, part
    assert "iary" not in words
    assert path.read_bytes().count(b"/Subtype /Image") == 3       # two things and the receipt
    says(owner, "make a list for the insurance")
    owner.tools.insurance.thread.join(30)
    assert len(list(owner.folder.iterdir())) == 2


def test_a_receipt_for_two_things_counts_once(owner, store):
    add_object(store, "amplifier", room="bedroom")
    entries = {e["name"]: e for e in owner.tools.insurance.entries()}
    assert entries["guitar"]["value"] == 450 and entries["amplifier"]["value"] is None and entries["amplifier"]["with"] == "guitar"


def test_the_insurance_list_is_for_the_owner(owner, store):
    store.enroll("ana", "trusted", voice(seed=5).embedding)
    assert "only make the insurance list" in says(owner, "make my insurance list", voice(seed=9))
    assert owner.tools.insurance.thread is None


def test_no_faces_no_pictures(owner):
    owner.house.faces = None
    says(owner, "make my insurance list")
    owner.tools.insurance.thread.join(30)
    path, = owner.folder.iterdir()
    assert b"/Subtype /Image" not in path.read_bytes() and "Guitar" in words_of(path.read_bytes())


def test_nothing_to_list(home):
    assert says(home, "make my insurance list").startswith("There is nothing to put on it yet.")


def test_the_list_in_greek(owner, store):
    owner.tools.insurance.start()
    owner.tools.insurance.thread.join(30)
    words = words_of(owner.tools.insurance.make([e for e in owner.tools.insurance.entries() if e["on"]], "el"))
    assert insurance.euros(1299.5, "el") == "€1.299,50" and insurance.euros(1299.5) == "€1,299.50"
    assert "Συνολική αξία: €450" in words and "Απόδειξη 1 από ΝΑΚΑΣ ΑΕ" in words


# -- the page ------------------------------------------------------------------------------------------------------------------------------------


def test_measuring_on_the_page(web):  # noqa: F811
    web.a.house.faces = lambda frame, people: []
    photo, to = scene()
    found = ok(send(web, "/api/fit/card", photo=photo_of(photo)))
    assert found["found"] and found["sure"] and len(found["maps"]) == 16
    mm, off = measure.length([(w, m) for w, m in found["maps"]], *to([[-20, -30], [150, -30]]), (found["width"], found["height"]))
    assert abs(mm - 170) < off
    corners = found["corners"]
    ok(send(web, "/api/fit/keep", name="gap next to the fridge", sides={"width": {"mm": mm, "off": off}}, photo=photo_of(photo), corners=corners))
    kept, = ok(web("GET", "/api/fit"))["rows"]
    picture = decode_jpeg(web.store.snapshot_path(kept["picture"]).read_bytes())
    scale = picture.shape[1] / 1600
    x, y = (to([[30, 32]])[0] * scale).round().astype(int)
    assert np.abs(picture[y, x].astype(int) - 128).max() < 12       # the card is painted over
    assert (picture.min(2) > 215).mean() < 0.0005
    ok(send(web, "/api/fit/keep", name="desk", sides={"width": {"mm": 120}}))
    rows = {r["name"]: r["id"] for r in ok(web("GET", "/api/fit"))["rows"]}
    assert ok(send(web, "/api/fit/check", thing=rows["Desk"], space=rows["Gap next to the fridge"]))["text"].startswith("Yes, with 5 cm to spare.")
    ok(send(web, "/api/fit/remove", id=rows["Desk"]))
    ok(send(web, "/api/fit/remove", id=rows["Gap next to the fridge"]))
    assert web.store.snapshot_path(kept["picture"]) is None


def test_a_photo_is_only_kept_without_faces(web):  # noqa: F811
    photo, _ = scene()
    corners = ok(send(web, "/api/fit/card", photo=photo_of(photo)))["corners"]
    ok(send(web, "/api/fit/keep", name="gap", sides={"width": {"mm": 100, "off": 2}}, photo=photo_of(photo), corners=corners))     # I have no way to look for faces here
    assert ok(web("GET", "/api/fit"))["rows"][0]["picture"] == ""


@pytest.mark.parametrize("path,data", [
    ("/api/fit/card", {}), ("/api/fit/card", {"photo": "xx"}), ("/api/fit/card", {"photo": "PHOTO", "corners": [[0, 0]]}), ("/api/fit/card", {"photo": "PHOTO", "corners": [[0, 0]] * 4}),
    ("/api/fit/card", {"photo": "PHOTO", "corners": [[0, 0], [1, 0], [0.2, 0.1], [0, 1]]}), ("/api/fit/card", {"photo": "PHOTO", "corners": [["a", 0]] * 4}),
    ("/api/fit/keep", {"name": "x"}), ("/api/fit/keep", {"name": "x", "sides": {"size": {"mm": 5}}}), ("/api/fit/keep", {"name": "x", "sides": {"width": {"mm": -5}}}),
    ("/api/fit/keep", {"name": "x", "sides": {"width": {"mm": 1e99}}}), ("/api/fit/keep", {"name": "", "sides": {"width": {"mm": 5}}}), ("/api/fit/keep", {"name": "x", "sides": {"width": {"mm": True}}}),
    ("/api/fit/keep", {"name": "x", "sides": {"width": {"mm": 50}}, "photo": "PHOTO"}), ("/api/fit/remove", {"id": 99}), ("/api/fit/remove", {}), ("/api/fit/check", {"thing": 1, "space": 1}),
    ("/api/fit/check", {"thing": [], "space": {}}), ("/api/owned/look", {"photo": 5}), ("/api/owned/shops", {"name": "x"}), ("/api/insurance/change", {"name": "x", "room": "y", "on": True}),
    ("/api/insurance/make", {})])
def test_wrong_input(web, path, data):  # noqa: F811
    photo = photo_of(np.random.default_rng(0).integers(0, 255, (300, 400, 3), np.uint8))
    status, body = send(web, path, **{k: photo if v == "PHOTO" else v for k, v in data.items()})
    assert status in (400, 404, 409) and body["error"]
    assert web.a.tools.sizes.rows() == []


def test_the_list_on_the_page(web):  # noqa: F811
    add_object(web.store, "guitar", room="bedroom")
    assert web("GET", "/insurance.pdf")[0] != 200
    ok(send(web, "/api/insurance/change", name="guitar", room="bedroom", value=99.5, note="blue"))
    for wrong in ({"value": "5"}, {"value": -1}, {"on": 3}):
        assert send(web, "/api/insurance/change", name="guitar", room="bedroom", **wrong)[0] == 400
    entry, = ok(web("GET", "/api/insurance"))["entries"]
    assert (entry["value"], entry["note"], entry["on"]) == (99.5, "blue", True)
    ok(send(web, "/api/insurance/make"))
    web.a.tools.insurance.thread.join(30)
    assert ok(web("GET", "/api/insurance"))["made"]["count"] == 1
    status, body = web("GET", "/insurance.pdf")
    assert status == 200 and body.startswith(b"%PDF") and "€99.50" in words_of(body)
    ok(send(web, "/api/insurance/change", name="guitar", room="bedroom", on=False))
    assert send(web, "/api/insurance/make")[0] == 409


def test_a_photo_from_a_shop(web):  # noqa: F811
    web.a.house.faces = lambda frame, people: []
    web.a.brain = Claude(name="claw hammer", kind="hammer", alike="")
    add_object(web.store, "hammer")
    photo = photo_of(np.random.default_rng(0).integers(0, 255, (300, 400, 3), np.uint8))
    found = ok(send(web, "/api/owned/look", photo=photo))
    assert "a hammer" in found["text"] and found["picture"] and found["what"] == "That's a claw hammer."
    assert ok(send(web, "/api/owned/shops", name=found["name"]))["text"].startswith("Praktiker")
    web.store.ghost = True
    assert send(web, "/api/owned/look", photo=photo)[0] == 409


# -- the guide -------------------------------------------------------------------------------------------------------------------------------------


def test_every_example_in_the_guide_is_understood(home):
    examples = re.findall(r'"([A-Z][^"]+?)"', GUIDE.read_text(encoding="utf-8"))
    asked = [e for e in examples if not re.match(r"Yes|No,|Just|Not that", e)]
    assert len(asked) > 15
    for words in asked:
        assert any(p.fullmatch(normalise(words)) for p, _ in belongings.EARLY), words


def test_forgetting_everything(home, store):
    says(home, "the desk is 60 cm wide")
    home.tools.sizes.last = home.tools.insurance.pdf = 1
    belongings.forget(home)
    assert home.tools.sizes.last is None and home.tools.insurance.pdf is None
    belongings.forget(Assistant(store))         # where these parts were never added


def test_problems_are_sentences(home):
    with pytest.raises(CheddarError):
        home.tools.sizes.keep("the", {"width": (5, 1)})
    home.tools.sizes = None
    assert says(home, "the desk is 60 cm wide")
