"""Remembers what was on this computer's screen, as words: "what was that site I had open on Tuesday?"

It starts switched off. No pictures are kept, only the title of the window and the words that could be read, and those are deleted
after two weeks. Nothing of it is ever sent anywhere, not to Claude either. It skips private windows, password managers, banks and
whatever else you name. Ghost mode stops it.
"""

import logging
import re
import threading
import time

import cv2
import numpy as np

from . import desk, keys, pc, reading, text

log = logging.getLogger("cheddar")

EVERY = 20
KEEP_DAYS = 14
MOST = 6000             # letters of one screen
SAME = 0.985            # how much of the picture has to be the same for nothing to have happened
NEVER = re.compile(r"\b(?:inprivate|incognito|private browsing|private window|ανώνυμη|ιδιωτική|tor browser|password|κωδικ\w+|bitwarden|1password|keepass\w*|lastpass|dashlane|proton pass|"
                   r"e-?banking|net ?banking|[\w ]*bank|τράπεζα\w*|eurobank|piraeus|winbank|revolut|paypal|taxisnet|gov\.gr|authenticator)\b", re.I)
_SITE = re.compile(r"\b((?:[a-z0-9-]+\.)+(?:com|gr|org|net|io|eu|co\.uk|dev|app|ai|tv|me|gg|edu|gov|info|xyz|de|fr|it|es|uk|shop|store))(/[^\s]*)?", re.I)
_STOP = set("a an the that this it i was were had have open on in at of for with about what which site page website where when did do my me is are be to from and or some one thing something look looking looked see "
            "saw seen read reading watch watching visit visited yesterday today morning evening afternoon night last week ago show find video article".split())


def search_words(words):
    return [w for w in re.findall(r"\w+", reading.plain(words)) if w not in _STOP and len(w) > 1]


def _site(lines):
    """The address in a browser's bar, at the top of the window."""
    for words, box in lines:
        if box[3] < 0.14:
            found = _SITE.search(re.sub(r"^https?://|\s", "", words))
            if found:
                return re.sub(r"^www\.", "", found[0].lower())[:200]
    return ""


class Screens:
    def __init__(self, store, front=keys.front, grab=keys.grab, read=None, busy=lambda: False, clock=time.time):
        self.store, self.front, self.grab, self.busy, self.clock = store, front, grab, busy, clock
        self.read = read or (lambda picture: reading.reader().lines(picture, 1920))
        self.before, self.row = None, None
        self.stopping, self.thread = threading.Event(), None

    @property
    def on(self):
        return self.store.get_state("screen memory", False)

    @property
    def skipped(self):
        """Programs and words that the owner added."""
        return self.store.get_state("screen skip", [])

    def private(self, program, title):
        mine = (reading.plain(s) for s in self.skipped)
        where = reading.plain(f"{program} {desk.shown(program + '.exe')} {title}")
        return bool(NEVER.search(title) or NEVER.search(program)) or any(s and s in where for s in mine)

    def look(self):
        """One look at the window in front. True if something new was kept."""
        if not self.on or self.store.ghost or self.busy():
            self.before = self.row = None
            return False
        window, title, program = self.front()
        if not window or not title or self.private(program, title):
            self.before = self.row = None
            return False
        picture, now = self.grab(window), self.clock()
        if picture is None or self.front()[:2] != (window, title):       # it changed meanwhile, perhaps to something private
            return False
        small = cv2.cvtColor(cv2.resize(picture, (160, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY).astype(np.int16)
        still = self.before and self.before[0] == (window, title) and (np.abs(small - self.before[1]) < 12).mean() > SAME
        self.before = (window, title), small
        if still and self.row:
            self.store.put("UPDATE screens SET until = ? WHERE id = ?", now, self.row)
            return False
        lines = self.read(picture)
        site = _site(lines) if program.lower() in desk.BROWSERS else ""
        words = "\n".join(w for w, _ in lines)[:MOST]
        if self.private(program, site):
            self.before = self.row = None
            return False
        # Scrolling through one page gives one row for each part of it, which is what makes it findable.
        self.row = self.store.put("INSERT INTO screens (program, title, site, words, at, until) VALUES (?, ?, ?, ?, ?, ?)",
                                  desk.shown(program + ".exe"), _title(title, program), site, words, now, now).lastrowid
        return True

    def find(self, words="", since=0.0, until=None, sites=False, limit=8):
        """The rows that fit best, one for each page. With no words: what was open longest."""
        wanted, best = search_words(words), {}
        for r in self.store.rows("SELECT * FROM screens WHERE until >= ? AND at <= ? ORDER BY at", since, until or self.clock()):
            if sites and not r["site"] and r["program"] not in desk.BROWSERS.values():
                continue
            title, body = reading.plain(f"{r['title']} {r['site']} {r['program']}"), reading.plain(r["words"])
            hits = sum(3 if w in title else 1 if w in body else 0 for w in wanted)
            if wanted and sum(w in title or w in body for w in wanted) < max(1, round(len(wanted) * 0.6)):
                continue
            key = r["program"], r["title"]
            score, seconds, _ = best.get(key, (0, 0.0, None))
            best[key] = max(score, hits), seconds + r["until"] - r["at"] + EVERY, r
        ranked = sorted(best.values(), key=lambda b: (b[0], b[1] if not wanted else 0, b[2]["at"]), reverse=True)
        return [r for _, _, r in ranked[:limit]]

    def forget(self, since=0.0):
        self.before = self.row = None
        return self.store.drop("DELETE FROM screens WHERE until >= ?", since)

    def tidy(self):
        self.store.drop("DELETE FROM screens WHERE until < ?", self.clock() - KEEP_DAYS * 86400)

    def start(self):
        self.tidy()
        self.thread = threading.Thread(target=self._run, name="screens", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(10)

    def _run(self):
        looks = 0
        while not self.stopping.wait(EVERY):
            try:
                if self.on and pc.WINDOWS:
                    self.look()
                    looks += 1
                    if looks % 180 == 0:
                        self.tidy()
            except Exception as error:      # what was on the screen stays out of the log
                log.error("reading the screen failed: %s", type(error).__name__)
                self.stopping.wait(120)


def _title(title, program):
    """Without the number of messages in front and the name of the program behind."""
    title = re.sub(r"^\(\d+\)\s*", "", title)
    name = desk.BROWSERS.get(program.lower())
    if name:
        title = re.sub(rf"(?: and \d+ more pages?)?(?:\s+[-–—]\s+[^-–—]{{1,30}})?\s+[-–—]\s+[^-–—]*{name}[^-–—]*$" if name == "Edge" else rf"\s+[-–—]\s+[^-–—]*{name}[^-–—]*$", "", title)
    return title.strip()[:200]


def said(row, now=None):
    """How to name one: "Skroutz, headphones, on skroutz.gr"."""
    title = re.sub(r"\s+", " ", re.sub(r"[^\w\s.,:;!?'&/()%+€$-]", " ", row["title"])).strip()
    title = title if len(title) <= 80 else title[:80].rsplit(" ", 1)[0]
    site = row["site"].split("/")[0]
    where = f", on {site}" if site and site.split(".")[0] not in title.lower() else "" if site else f", in {row['program']}" if row["program"].lower() not in title.lower() else ""
    return f"{title or row['program']}{where}, {text.humanize(row['at'], now)}" if now else f"{title or row['program']}{where}, {text.humanize(row['at'])}"
