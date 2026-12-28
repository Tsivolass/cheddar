"""The list for the insurance: everything that I know they have, by room, with a picture, when it was first seen, and what it cost if there is a receipt
or they typed it. A PDF, made here. Nothing of it goes anywhere, and faces in the pictures are hidden."""

import logging
import re
import threading
import time
from datetime import date, datetime

import cv2

from . import CheddarError, inventory, papers, scan, text
from .camera import decode_jpeg
from .detect import FURNITURE, crop
from .owned import faceless
from .pdf import A4, Pdf
from .store import box_of
from .tools import Shelf

log = logging.getLogger("cheddar")

EDGE = 48               # points of white around the page
ROW = 78                # how high the space of one thing is
AWAY = "Put away"       # the heading for what I was told is in a drawer or box
WORDS = {"en": {"title": "What I own", "made": "Made on {}", "things": "{} things", "total": "Total value", "valued": "{} of {} have a value", "seen": "First seen {}",
                "told": "Written down {}", "receipt": "Receipt {}", "same": "On the same receipt as {}", "from": "from {}", "page": "Page {} of {}", AWAY: AWAY},
         "el": {"title": "Τι έχω στο σπίτι", "made": "Έγινε στις {}", "things": "{} πράγματα", "total": "Συνολική αξία", "valued": "{} από {} έχουν αξία", "seen": "Πρώτη φορά στις {}",
                "told": "Σημειώθηκε στις {}", "receipt": "Απόδειξη {}", "same": "Στην ίδια απόδειξη με {}", "from": "από {}", "page": "Σελίδα {} από {}", AWAY: "Φυλαγμένα"}}


def amount(words):
    """129.9 for "129,90 euros", or None if it isn't in euros or isn't a number."""
    if re.search(r"[$£¥]|\b(?:usd|gbp|dollars?|pounds?|chf|lei|leva)\b", words, re.I):
        return None
    found = re.search(r"\d[\d.,]*", words)
    if not found:
        return None
    whole, _, cents = re.fullmatch(r"(.*?)([.,](\d{1,2}))?", found[0].rstrip(".,")).groups()
    return round(int(re.sub(r"\D", "", whole) or 0) + int((cents or "").ljust(2, "0")) / 100, 2)


def euros(value, language="en"):
    """'€1,299.50', or '€1.299,50' in Greek"""
    shown = f"€{value:,.2f}".removesuffix(".00")
    return shown.translate({44: ".", 46: ","}) if language == "el" else shown


def _shop(paper):
    """Where a receipt is from, if it says so."""
    found = re.search(r"\bfrom (.{2,40})$", paper["title"])
    if found:
        return found[1].strip()
    return next((line.strip()[:40] for line in paper["words"].split("\n") if len(re.findall(r"[^\W\d_]", line)) >= 4), "")


class Insurance:
    def __init__(self, store, house=None):
        self.store, self.house = store, house
        self.shelf = Shelf(store, "insurance")      # what was typed about a thing: value, note, whether it goes in
        self.lock = threading.Lock()
        self.thread, self.step, self.pdf, self.trouble = None, (0, 0), None, ""     # pdf: (when, bytes, how many things)

    # -- what goes in -----------------------------------------------------------------------------------------------------------------

    def entries(self):
        """Everything that could be on it, by room and name. What is private, only a guess, or somebody else's is left out until it's chosen."""
        private, typed, found = {n for n, k in self.store.known().items() if k["private"]}, {(r["name"], r["room"]): r for r in self.shelf.rows()}, {}
        theirs = [r["thing"] for r in self.store.rows("SELECT thing FROM loans WHERE NOT mine")]
        for r in self.store.objects():
            if r["source"] != "seen" or inventory._BEINGS.search(r["name"]):
                continue
            e = found.setdefault((r["name"], r["room"]), {"name": r["name"], "room": r["room"], "count": 0, "at": r["first_seen"], "ids": [], "place": "", "told": False,
                                                          "guess": True, "private": r["name"] in private, "furniture": r["name"] in FURNITURE})
            e["count"] += 1
            e["ids"].append(r["id"])
            e["at"], e["guess"] = min(e["at"], r["first_seen"]), e["guess"] and self.store.unsure_of(r)
        for i in self.store.stash_items():
            name = f"{i['name']} ({i['description']})" if i["description"] else i["name"]
            e = found.setdefault((name, AWAY), {"name": name, "room": AWAY, "count": 0, "at": i["told_at"], "ids": [], "place": inventory.spot(i["place"]), "told": True,
                                                "guess": False, "private": i["name"] in private, "furniture": False})
            e["count"] += i["quantity"]
        out = sorted(found.values(), key=lambda e: (e["room"] == AWAY, e["room"], e["name"].lower()))
        for e in out:
            mine = typed.get((e["name"], e["room"]), {})
            lent = any(text.same_exact(e["name"], t) for t in theirs)
            e["on"] = mine["on"] if mine.get("on") is not None else not (e["private"] or e["guess"] or lent)
            e["typed"], e["note"] = mine.get("value"), mine.get("note", "")
        self._receipts(out)
        return out

    def _receipts(self, entries):
        """Give each thing its receipt, if one names all of its words. What a receipt for several things says it cost counts once."""
        rows = [(r, set(text.tokens(f"{r['title']} {r['about']}"))) for r in self.store.rows("SELECT * FROM papers WHERE kind IN ('receipt', 'warranty') ORDER BY kind, at DESC")]
        first = {}
        for e in entries:
            words = set(text.tokens(e["name"]))
            e["paper"] = next((r for r, has in rows if words and words <= has), None)
        named = lambda e: text.tokens(f"{e['paper']['title']} {e['paper']['about']}").index(text.tokens(e["name"])[0]) if e["paper"] else 0
        for e in sorted(entries, key=lambda e: (not e["on"], named(e))):        # it counts for the one that is named first
            paper = e["paper"]
            other = first.setdefault(paper["id"], e["name"]) if paper else ""
            e["with"] = other if other != e["name"] else ""
            price = amount(paper["price"]) if paper and not e["with"] else None
            e["value"] = e["typed"] if e["typed"] is not None else price

    def change(self, name, room, **what):
        """value (None for none), note, on"""
        row = next((r for r in self.shelf.rows() if (r["name"], r["room"]) == (name, room)), None)
        if row:
            self.shelf.change(row["id"], **what)
        else:
            self.shelf.add({"name": name, "room": room, "value": None, "note": "", "on": None, **what})

    # -- making it -------------------------------------------------------------------------------------------------------------------------

    @property
    def busy(self):
        return bool(self.thread and self.thread.is_alive())

    def start(self, then=lambda: None):
        """Make it, which takes a while with many pictures. `then()` is called when it's done, or when it failed: see `trouble`."""
        with self.lock:
            if self.busy:
                raise CheddarError("I'm still working on it.")
            chosen = [e for e in self.entries() if e["on"]]
            if not chosen:
                raise CheddarError("There is nothing to put on it yet. I list what my cameras saw and what you told me is in your drawers.")
            self.step, self.trouble = (0, len(chosen)), ""
            self.thread = threading.Thread(target=self._work, args=(chosen, then), name="insurance", daemon=True)
            self.thread.start()

    def _work(self, chosen, then):
        try:
            self.pdf = (time.time(), self.make(chosen, self.store.get_state("language", "en")), len(chosen))
        except CheddarError as error:
            self.trouble = str(error)
        except Exception:
            log.exception("making the insurance list failed")
            self.trouble = "Something went wrong while I made the list. Try again."
        then()

    def forget(self):
        self.pdf = None

    def _frame(self, file):
        path = self.store.snapshot_path(file) if file else None
        try:
            return decode_jpeg(path.read_bytes()) if path else None
        except (OSError, CheddarError):
            return None

    def _clean(self, frame):
        """Without faces, or None if I can't make sure of that."""
        try:
            if self.house:
                self.house.be_patient()
            return faceless(self.house, frame)
        except CheddarError:
            return None

    def picture(self, ids):
        """The clearest of the newest pictures of a thing, cut out."""
        best, most = None, -1.0
        for p in [p for number in ids[:3] for p in self.store.pictures(number)[:4]]:
            frame, box = self._frame(p["file"]), box_of(p)
            if frame is None or box is None:
                continue
            part = crop(frame, box, 0)
            score = scan.sharpness(part) ** 0.5 * min(part.shape[0] * part.shape[1], 90_000)
            if score > most:
                best, most = (frame, box), score
        clean = best and self._clean(best[0])
        return None if clean is None else crop(clean, best[1], 0.12)

    def make(self, chosen, language="en"):
        """The PDF, as bytes."""
        say = WORDS[language if language in WORDS else "en"]
        pdf = Pdf(say["title"], language)
        right, y, receipts, room = A4[0] - EDGE, EDGE + 26, {}, None
        pdf.page()
        pdf.text(EDGE, y, say["title"], 24, True)
        pdf.text(right, y, say["made"].format(_day(date.today(), language)), 10, grey=0.35, right=True)
        valued = [e["value"] for e in chosen if e["value"]]
        pdf.text(EDGE, y + 24, say["things"].format(len(chosen)), 11, grey=0.35)
        if valued:
            pdf.text(right, y + 24, f"{say['total']}: {euros(sum(valued), language)}  ({say['valued'].format(len(valued), len(chosen))})", 11, True, right=True)
        y += 44
        for e in chosen:
            lines = self._about(e, say, language, receipts)
            wrapped = [line for words in lines for line in pdf.wrap(words, right - EDGE - 118 - 90, 9)]
            name = pdf.wrap(f"{e['count']} × {text.capitalize(e['name'])}" if e["count"] > 1 else text.capitalize(e["name"]), right - EDGE - 118 - 90, 12, True)
            tall = max(ROW if e["ids"] else 34, 16 * len(name) + 12 * len(wrapped) + 16)
            if y + tall + (40 if e["room"] != room else 0) > A4[1] - EDGE - 14:
                pdf.page()
                y, room = EDGE, None
            if e["room"] != room:
                room = e["room"]
                pdf.text(EDGE, y + 22, text.capitalize(say.get(room, room)), 15, True)
                y += 32
            pdf.line(EDGE, y, right, y)
            frame = self.picture(e["ids"])
            if frame is not None:
                pdf.picture(_smaller(frame, 420), EDGE, y + 6, 104, tall - 12)
            at = y + 18
            for line in name:
                pdf.text(EDGE + 118, at, line, 12, True)
                at += 16
            for line in wrapped:
                pdf.text(EDGE + 118, at - 2, line, 9, grey=0.3)
                at += 12
            if e["value"]:
                pdf.text(right, y + 18, euros(e["value"], language), 12, True, right=True)
            y += tall
            self.step = (self.step[0] + 1, self.step[1])
        for paper, number in receipts.values():
            frame = self._frame(paper["picture"])
            frame = None if frame is None else self._clean(frame)
            if frame is not None:
                pdf.page()
                pdf.text(EDGE, EDGE + 16, f"{say['receipt'].format(number)}: {text.capitalize(text.strip_article(paper['title']))}", 13, True)
                pdf.picture(_smaller(frame, 1700), EDGE, EDGE + 30, right - EDGE, A4[1] - 2 * EDGE - 50, 85)
        for n in range(len(pdf.pages)):
            pdf.turn_to(n)
            pdf.text(right, A4[1] - EDGE + 14, say["page"].format(n + 1, len(pdf.pages)), 8, grey=0.35, right=True)
        return pdf.bytes()

    @staticmethod
    def _about(e, say, language, receipts):
        """The small lines under a name."""
        out = [f"{say['told' if e['told'] else 'seen'].format(_day(e['at'], language))}{', ' + e['place'] if e['place'] else ''}"]
        paper = e["paper"]
        if paper and e["with"]:
            out.append(say["same"].format(e["with"]))
        elif paper:
            number = receipts.setdefault(paper["id"], (paper, len(receipts) + 1))[1]
            shop = _shop(paper)
            out.append(", ".join(filter(None, [say["receipt"].format(number) + (" " + say["from"].format(shop) if shop else ""),
                                               _day(date.fromisoformat(paper["day"]), language) if paper["day"] else "", paper["price"]])))
        return out + ([e["note"]] if e["note"] else [])


def _day(at, language="en"):
    d = at if isinstance(at, date) else datetime.fromtimestamp(at)
    return f"{d.day}/{d.month}/{d.year}" if language == "el" else f"{d.day} {papers.MONTH[d.month - 1].capitalize()} {d.year}"


def _smaller(frame, longest):
    scale = min(1.0, longest / max(frame.shape[:2]))
    return cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else frame


def save(pdf, folder):
    """Write it into a folder, never over another file. Returns the path."""
    for n in range(1, 100):
        path = folder / f"Insurance list {date.today().isoformat()}{f' ({n})' if n > 1 else ''}.pdf"
        try:
            with open(path, "xb") as file:
                file.write(pdf)
            return path
        except FileExistsError:
            continue
        except OSError as error:
            raise CheddarError(f"I couldn't save it in {folder.name} ({error.strerror}).") from None
    raise CheddarError("There are too many insurance lists of today already.")
