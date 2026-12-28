"""Rewind: the last 24 hours of what the cameras saw, on this computer only, to look up when something left or what happened.

It is off until somebody switches it on. Faces of people who didn't agree to be remembered are hidden before a picture is written, everything
older than a day is deleted, ghost mode stops it, and nothing of it is ever sent to a friend. While the guard is on, the last few minutes are kept
even without Rewind, so that a visit by a stranger can be told with a short clip. Those clips are deleted after a week.
"""

import hashlib
import logging
import re
import shutil
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from . import CheddarError, text
from .camera import encode_jpeg
from .store import box_of

log = logging.getLogger("cheddar")

HOURS = 24
BUSY, IDLE = 2.0, 60.0          # seconds between pictures while somebody is there, and while nobody is
WIDE = 960
FULL = 4 << 30                  # bytes for everything
SPARE = 5 << 30                 # bytes that stay free on the disk
GUARD_KEEPS = 600               # seconds, if only the guard is on
CLIPS, CLIP_DAYS, CLIP_LONGEST = 30, 7, 90
GONE_FOR = 8                    # seconds without anybody before a visit is over
ASK_A_DAY = 10                  # clips that Claude describes
FILE = re.compile(r"(?:[0-9a-f]{10}|clip-\d{10}-[0-9a-f]{4})/\d{13}\.jpg")


def folder_of(camera):
    return hashlib.sha256(camera.encode()).hexdigest()[:10]


class Rewind:
    def __init__(self, store, house, brain=None, alert=lambda kind, words, page="": None, note=lambda words: None, slower=lambda: 1.0):
        self.store, self.house, self.brain, self.alert, self.note, self.slower = store, house, brain, alert, note, slower
        self.folder = store.folder / "tape"
        self.last, self.sizes = {}, 0
        self.visits = {}                # room: (since when, name of the camera, when somebody was last seen)
        self.lock = threading.Lock()
        self.stopping, self.thread = threading.Event(), None

    @property
    def on(self):
        return self.store.get_state("rewind", False)

    def switch(self, on):
        self.store.set_state("rewind", bool(on))
        if not on:
            self.erase(clips=False)

    @property
    def guarding(self):
        return self.store.get_state("guard", False)

    # -- recording ----------------------------------------------------------------------------------------------------------

    def tick(self, now=None):
        now = now or time.time()
        if not self.store.ghost and (self.on or self.guarding):
            for w in self.house.working:
                every = BUSY * self.slower() if w.people or w.shared.people else IDLE
                if now - self.last.get(w.name, 0) >= every and not w.dark:
                    self._keep(w, now)
        self._guard(now)

    def _keep(self, w, now):
        frame = w.current()
        if frame is None:
            return
        self.last[w.name] = now
        clean = w.hide_strangers(frame, w.people)
        scale = min(1.0, WIDE / clean.shape[1])
        jpeg = encode_jpeg(cv2.resize(clean, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else clean, 70)
        folder = self.folder / folder_of(w.name)
        with self.lock:
            if self.store.ghost or not (self.on or self.guarding):      # it may have been switched off meanwhile
                return
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{int(now * 1000)}.jpg").write_bytes(jpeg)

    def times(self, folder, start=0, end=9e9):
        """When there are pictures, in milliseconds."""
        try:
            return sorted(n for f in (self.folder / folder).glob("*.jpg") if f.stem.isdigit() and start * 1000 <= (n := int(f.stem)) <= end * 1000)
        except OSError:
            return []

    def tidy(self, now=None):
        """Delete what is too old, and the oldest if it has become too much."""
        now = now or time.time()
        oldest = now - (HOURS * 3600 if self.on else GUARD_KEEPS if self.guarding else 0)
        files = []
        with self.lock:
            for folder in [f for f in self.folder.glob("*") if f.is_dir()] if self.folder.is_dir() else []:
                if folder.name.startswith("clip-"):
                    if now - int(folder.name[5:15]) > CLIP_DAYS * 86400:
                        shutil.rmtree(folder, ignore_errors=True)
                    continue
                for f in folder.glob("*.jpg"):
                    if not f.stem.isdigit() or int(f.stem) < oldest * 1000:
                        f.unlink(missing_ok=True)
                    else:
                        files.append((int(f.stem), f.stat().st_size, f))
            total, free = sum(size for _, size, _ in files), shutil.disk_usage(self.store.folder).free
            for _, size, f in sorted(files, key=lambda x: x[0]):
                if total <= FULL and free >= SPARE:
                    break
                f.unlink(missing_ok=True)
                total, free = total - size, free + size
            for old in self.clips()[CLIPS:]:
                shutil.rmtree(self.folder / old["id"], ignore_errors=True)

    def erase(self, clips=True):
        with self.lock:
            for folder in [f for f in self.folder.glob("*") if f.is_dir()] if self.folder.is_dir() else []:
                if clips or not folder.name.startswith("clip-"):
                    shutil.rmtree(folder, ignore_errors=True)
        self.last.clear()

    def erase_clip(self, name):
        if FILE.fullmatch(f"{name}/0000000000000.jpg") and name.startswith("clip-"):
            with self.lock:
                shutil.rmtree(self.folder / name, ignore_errors=True)

    # -- looking back ---------------------------------------------------------------------------------------------------------

    def cameras(self):
        """[(name, folder)] that there are pictures of."""
        return [(w.name, folder_of(w.name)) for w in self.house.watchers if (self.folder / folder_of(w.name)).is_dir()]

    def picture(self, path):
        """The bytes of a picture, or None. The strict pattern is what stops '../'."""
        file = self.folder / path
        return file.read_bytes() if FILE.fullmatch(path) and file.is_file() else None

    def moment(self, event):
        """(name of the camera, second) at which something left its spot. The event itself is only noted once it's certain, so look for the
        picture from which on the spot looks different."""
        names = [event["camera"]] if event["camera"] else [w.name for w in self.house.watchers if w.room == event["room"]]
        about = event["since"] or event["at"]
        if not event["box"]:
            return names[0] if names else "", about
        box = box_of(event)
        for name in names:
            folder = folder_of(name)
            times = self.times(folder, about - 90, event["at"] + 5)
            patches = [self._patch(folder, t, box) for t in times]
            kept = [(t, p) for t, p in zip(times, patches) if p is not None]
            if len(kept) < 3:
                continue
            first, last = np.median([p for _, p in kept[:3]], axis=0), kept[-1][1]
            if np.abs(first - last).mean() < 5:
                return name, about
            new = [np.abs(p - last).mean() < np.abs(p - first).mean() for _, p in kept]
            changed = next((i for i in range(len(new)) if new[i] and sum(not n for n in new[i:]) <= len(new[i:]) // 5), len(new) - 1)
            return name, kept[changed][0] / 1000
        return names[0] if names else "", about

    def _patch(self, folder, t, box):
        image = cv2.imread(str(self.folder / folder / f"{t}.jpg"), cv2.IMREAD_GRAYSCALE)
        if image is None:
            return None
        h, w = image.shape
        x1, y1, x2, y2 = int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)
        part = image[max(0, y1):max(y1 + 4, y2), max(0, x1):max(x1 + 4, x2)]
        return cv2.resize(part, (24, 24), interpolation=cv2.INTER_AREA).astype(np.float32) if part.size else None

    # -- a visit while the guard is on -----------------------------------------------------------------------------------------------

    def came(self, watcher, now):
        """The guard saw somebody come in."""
        self.visits.setdefault(watcher.room, (now, watcher.name, now))

    def _guard(self, now):
        for room, (since, camera, seen) in list(self.visits.items()):
            there = next((r for r in self.house.rooms if r.name == room), None)
            if there and there.people and now - since < CLIP_LONGEST:
                self.visits[room] = since, camera, now
            elif now - seen >= GONE_FOR or now - since >= CLIP_LONGEST:
                del self.visits[room]
                still = bool(there and there.people)
                threading.Thread(target=self._tell_visit, args=(room, camera, since, seen, still), name="visit", daemon=True).start()

    def _tell_visit(self, room, camera, since, until, still):
        try:
            clip = self.keep_clip(camera, since - 6, until + 4)
            words = self.describe(room, clip, since, until, still)
            if clip:
                (self.folder / clip / "about.txt").write_text(words, "utf-8")
            self.note(words)
            self.alert("guard", words, f"/rewind#{clip}" if clip else "")
        except Exception:
            log.exception("could not tell about the visit")

    def keep_clip(self, camera, start, end):
        """Copy those pictures to a folder of their own. Returns its name, or "" if there are none."""
        folder = folder_of(camera)
        times = self.times(folder, start, end)
        if not times:
            return ""
        name = f"clip-{int(start):010d}-{folder[:4]}"
        with self.lock:
            (self.folder / name).mkdir(parents=True, exist_ok=True)
            for t in times:
                shutil.copyfile(self.folder / folder / f"{t}.jpg", self.folder / name / f"{t}.jpg")
        return name

    def clips(self):
        """The newest first."""
        out = []
        for folder in sorted(self.folder.glob("clip-*"), reverse=True) if self.folder.is_dir() else []:
            about = folder / "about.txt"
            out.append({"id": folder.name, "at": int(folder.name[5:15]), "about": about.read_text("utf-8") if about.is_file() else ""})
        return out

    def describe(self, room, clip, since, until, still):
        """What somebody did, in a sentence: by Claude from a few pictures, or from what appeared and went."""
        frames = [cv2.imread(str(self.folder / clip / f"{t}.jpg")) for t in self._few(self.times(clip), 6)] if clip else []
        today = time.strftime("%Y-%m-%d")
        day, asked = self.store.get_state("visits told", ["", 0])
        asked = asked if day == today else 0
        said = ""
        if frames and self.brain and self.brain.available and asked < ASK_A_DAY:
            self.store.set_state("visits told", [today, asked + 1])
            try:
                said = self.brain.visit([f for f in frames if f is not None])
            except CheddarError as error:
                log.info("no description of the visit: %s", error)
        rows = [e for e in self.store.events(60) if e["room"] == room and since - 5 <= e["at"] <= until + 40]
        gone = sorted({e["name"] for e in rows if e["kind"] == "gone"})
        new = sorted({e["name"] for e in rows if e["kind"] == "appeared"} - set(gone))
        if not said:
            went = "is still in" if still else f"was in the {room} for {text.pluralize(max(1, round(until - since)), 'second')} and left. That was"
            said = f"Someone {went} the {room}." if still else f"Someone {went} {text.humanize(since)}."
            said += f" New there: {text.join(new[:4])}." if new else ""
        elif still:
            said += " They're still there."
        return said + (f" Gone: {text.join(gone[:4])}." if gone else "")

    @staticmethod
    def _few(times, n):
        return times if len(times) <= n else [times[round(i * (len(times) - 1) / (n - 1))] for i in range(n)]

    # -- running --------------------------------------------------------------------------------------------------------------------------

    def start(self):
        self.thread = threading.Thread(target=self._run, name="rewind", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        tidied = failed = 0
        while not self.stopping.wait(0.5):
            try:
                self.tick()
                if time.time() - tidied > 120:
                    tidied = time.time()
                    self.tidy()
            except Exception:
                failed += 1
                if failed == 1:
                    log.exception("keeping the last day failed")
                self.stopping.wait(30)


# -- the best guess: where something usually turns up ----------------------------------------------------------------------------------------


def usual(events, now=None, but=""):
    """[(place, room, share)], the most likely first, from where a thing was found before. Lately counts more than long ago."""
    now, score = now or time.time(), {}
    for e in events:
        if e["kind"] in ("appeared", "moved") and e["place"] and not re.search(r"\b(?:someone|picture)\b", e["place"]):
            key = e["place"], e["room"]
            score[key] = score.get(key, 0) + 0.5 ** ((now - e["at"]) / (21 * 86400))
    total = sum(score.values())
    if sum(e["kind"] in ("appeared", "moved") for e in events) < 3 or not total:
        return []
    ranked = sorted(score.items(), key=lambda x: -x[1])
    return [(place, room, s / total) for (place, room), s in ranked if place != but][:3]


def folder_size(folder):
    return sum(f.stat().st_size for f in Path(folder).rglob("*.jpg")) if Path(folder).is_dir() else 0
