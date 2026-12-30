"""Sorting out photos: exact copies, pictures that look alike, blurry and dark ones, and old screenshots.

Nothing is deleted by itself. The page shows what was found with ticks, and only exact copies are ticked. All of it happens on
this computer; what was found is kept in memory only, and the small pictures that are compared are deleted when it is done.
"""

import hashlib
import logging
import os
import re
import shutil
import threading
import time
from collections import defaultdict

import cv2
import numpy as np

from . import CheddarError, contents, gather, photolook, recycle, text
from .longpaths import long
from .versions import _background

log = logging.getLogger("cheddar")

FOLDER = "photo folder"
PHOTOS = {"jpg", "jpeg", "png", "webp", "heic", "heif"}
# What belongs to the photo of the same name: the camera's raw file, a Live Photo's video, and notes about edits.
RAW = {"cr2", "cr3", "nef", "arw", "dng", "orf", "rw2", "raf", "srw", "pef"}
VIDEOS, NOTES = {"mov", "mp4"}, {"xmp", "aae"}
CLIP = 20 << 20             # bytes: a longer video with the same name is a video of its own
LARGEST = 60 << 20
MOST = 30_000               # photos
TRY = 8                     # pictures that one is compared with at most
OLD = 90 * 86400
SCREENSHOT = re.compile(r"(?i)screen ?shot|screen_shot|στιγμι[οό]τυπο")


def sha(path):
    h = hashlib.sha256()
    with open(long(path), "rb") as file:
        while part := file.read(1 << 20):
            h.update(part)
    return h.hexdigest()


def find(folder, stop=lambda: False):
    """([photos, each {path, size, mtime, extras: [paths]}], how many are only online, is there more than I take)."""
    out, away, waiting = [], 0, [str(folder)]
    while waiting and not stop() and len(out) < MOST:
        here = waiting.pop()
        try:
            with os.scandir(long(here)) as entries:
                entries = list(entries)
        except OSError:
            continue
        if gather.unity_project({e.name for e in entries}):
            continue            # textures, not photos
        stems = defaultdict(lambda: ([], []))
        for entry in entries:
            path = os.path.join(here, entry.name)
            ending = entry.name.rpartition(".")[2].lower()
            try:
                info = entry.stat(follow_symlinks=False)
                if getattr(info, "st_file_attributes", 0) & gather.AWAY and ending in PHOTOS:
                    away += 1
                if gather.skipped(entry, info):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name != recycle.ASIDE and entry.name.lower() not in gather.NOT_FOLDERS:
                        waiting.append(path)
                    continue
                path.encode()
            except (OSError, UnicodeEncodeError):
                continue
            stem = os.path.splitext(entry.name)[0].casefold()
            if ending in PHOTOS:
                stems[stem][0].append({"path": path, "size": info.st_size, "mtime": info.st_mtime, "ending": ending})
            elif ending in RAW or ending in NOTES or ending in VIDEOS and info.st_size <= CLIP:
                inner = os.path.splitext(stem)
                stems[inner[0] if ending in NOTES and inner[1][1:] in PHOTOS | RAW else stem][1].append(path)      # IMG_1.jpg.xmp too
        for mains, extras in stems.values():
            out += [{**main, "extras": extras} for main in mains]
    return out[:MOST], away, len(out) >= MOST


def near(photos, small, stop=lambda: False, step=lambda: None):
    """[[index, ...]] of the photos that show the same picture. `small(i)` is the small grey picture of one."""
    seen = [i for i, p in enumerate(photos) if "mark" in p and not p["empty"]]      # a plain surface is like any other
    marks = np.array([photos[i]["mark"] for i in seen], np.uint64)
    centres = np.array([photos[i]["centre"] for i in seen], np.uint64)
    parent = list(range(len(photos)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    moments = sorted((photos[i]["taken"], os.path.dirname(photos[i]["path"]), i) for i in seen if photos[i]["camera"])
    together = defaultdict(set)
    for n, (at, folder, i) in enumerate(moments):
        for later, other, j in moments[n + 1:n + 4]:
            if later - at <= photolook.TOGETHER and other == folder:
                together[min(i, j)].add(max(i, j))
    for n, i in enumerate(seen):
        if stop():
            break
        step()
        apart = np.minimum(np.minimum(np.bitwise_count(marks[n + 1:] ^ marks[n]), np.bitwise_count(marks[n + 1:] ^ centres[n])),
                           np.bitwise_count(centres[n + 1:] ^ marks[n]))
        close = np.flatnonzero(apart <= photolook.NEAR_BITS)
        close = close[np.argsort(apart[close], kind="stable")][:TRY]
        for j in [*(seen[n + 1 + k] for k in close), *together[i]]:
            if root(i) != root(j):
                a, b = small(i), small(j)
                if a is not None and b is not None and photolook.alike(a, b, photos[i]["screen"] and photos[j]["screen"]):
                    parent[root(j)] = root(i)
    groups = defaultdict(list)
    for i in range(len(photos)):
        groups[root(i)].append(i)
    return list(groups.values())


CRITERIA = (("it is the largest", lambda p: p.get("w", 0) * p.get("h", 0)), ("it is the sharpest", lambda p: round((p.get("sharp") or 0) / 0.04)),
            ("it has the camera's data", lambda p: p.get("camera", False)), ("it comes with its raw file or video", lambda p: len(p["extras"])),
            ("it is the oldest", lambda p: -round(p["taken"])), ("it is the largest file", lambda p: p["size"]), ("it has the plainest name", lambda p: -len(p["path"])))


def best(group):
    """(them, the one to keep first; why that one)."""
    ranked = sorted(group, key=lambda p: tuple(measure(p) for _, measure in CRITERIA), reverse=True)
    why = next((words for words, measure in CRITERIA if len(ranked) > 1 and measure(ranked[0]) > measure(ranked[1])), "")
    return ranked, why


class Sorter:
    def __init__(self, store, computer, tell=lambda words: None, playing=lambda: False, clock=time.time):
        self.store, self.computer, self.tell, self.playing, self.clock = store, computer, tell, playing, clock
        self.stopping, self.thread = threading.Event(), None
        self.lock = threading.RLock()
        self.number = 0             # of the list that was found, so that ticks of an older one are not taken
        self.forget()

    def forget(self):
        self.stop()
        with self.lock:
            self.photos, self.groups, self.done_once = [], [], False
            self.state, self.done, self.total, self.unread, self.away, self.full, self.folder = "idle", 0, 0, 0, 0, False, ""

    def busy(self):
        return bool(self.thread and self.thread.is_alive())

    def folder_named(self, words):
        """The folder for "downloads" or a whole path; without either, the one of last time, or Pictures."""
        if words:
            path = os.path.expanduser(words.strip().strip('"'))
            folder = path if os.path.isabs(path) else self.computer.folder(words)
        else:
            folder = self.store.get_state(FOLDER, None) or self.computer.folder("pictures")
        if not folder or not os.path.isdir(folder):
            raise CheddarError("I can't find that folder.")
        folder = os.path.realpath(folder)
        if os.path.dirname(folder) == folder:
            raise CheddarError("That is a whole drive. Pick a folder on it.")
        return folder

    def start(self):
        shutil.rmtree(self.store.folder / "photo-compare", ignore_errors=True)        # left by a crash

    def begin(self, folder):
        if self.busy():
            raise CheddarError("I'm already looking through photos.")
        self.forget()
        self.folder, self.state = folder, "looking"
        self.store.set_state(FOLDER, folder)
        self.stopping.clear()
        self.thread = threading.Thread(target=self._run, name="photo sorter", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(10)

    def halted(self):
        while self.playing() and not self.stopping.wait(1):       # a game has the computer to itself
            pass
        return self.stopping.is_set()

    def _run(self):
        _background()
        spare = self.store.folder / "photo-compare"
        try:
            shutil.rmtree(spare, ignore_errors=True)
            spare.mkdir(mode=0o700)
            self._sort(spare)
        except Exception as error:      # the names of files stay out of the log
            log.error("sorting photos failed: %s", type(error).__name__)
            self.state = "failed"
            self.tell(self.in_words())
        finally:
            shutil.rmtree(spare, ignore_errors=True)

    def _sort(self, spare):
        photos, self.away, self.full = find(self.folder, self.halted)
        self.total = len(photos)
        for i, p in enumerate(photos):
            if self.halted():
                break
            p["id"], p["screen"] = i, bool(SCREENSHOT.search(p["path"]))
            p["taken"] = contents.taken(p["path"], p["mtime"])
            seen = photolook.look(p["path"], p["ending"]) if p["size"] <= LARGEST else None
            if seen:
                grey = seen.pop("grey")
                cv2.imencode(".png", grey)[1].tofile(long(spare / f"{i}.png"))
                p.update(seen)
            else:
                self.unread += 1
            self.done = i + 1
        self.state = "comparing"
        sizes = defaultdict(list)
        for p in photos[:self.done]:
            sizes[p["size"]].append(p)
        for same in sizes.values():
            for p in same if len(same) > 1 else ():
                if not self.halted():
                    try:
                        p["sha"] = sha(p["path"])
                    except OSError:
                        pass
        twins = defaultdict(list)           # one of each content stands for all of them when pictures are compared
        for p in photos[:self.done]:
            twins[p.get("sha") or p["id"]].append(p)
        heads = [best(t)[0][0] for t in twins.values()]
        small = lambda i: photolook.read(spare / f"{heads[i]['id']}.png")
        groups = []
        for members in near(heads, small, self.halted):
            group = [p for i in members for p in twins[heads[i].get("sha") or heads[i]["id"]]]
            if len(group) > 1:
                groups.append(self._group(group))
        if self.stopping.is_set():
            self.state = "stopped"
            return
        grouped = {p["id"] for g in groups for p in g["photos"]}
        rest = [p for p in photos[:self.done] if p["id"] not in grouped and "mark" in p]
        lists = {"blurry": [p for p in rest if not p["dark"] and not p["empty"] and not p["screen"] and p["sharp"] is not None and p["sharp"] < photolook.BLURRY],
                 "dark": [p for p in rest if p["dark"]], "empty": [p for p in rest if p["empty"] and not p["dark"]],
                 "screenshots": [p for p in rest if p["screen"] and self.clock() - p["taken"] > OLD]}
        groups.sort(key=lambda g: (not g["exact"], -sum(p["size"] for p in g["photos"])))
        groups += [{"kind": kind, "exact": 0, "why": "", "photos": rows} for kind, rows in lists.items() if rows]
        with self.lock:
            self.photos, self.groups = photos, groups
            self.number += 1
            self.state, self.done_once = "done", True
        self.tell(f"{self.in_words()} Pick on the screen." if groups else self.in_words())

    def _group(self, group):
        """One set of pictures that are the same, the one to keep first, and which of the others are exact copies of a kept one."""
        ordered, why = best(group)
        kept, exact = {}, 0
        for p in ordered:
            p.pop("twin", None)
            first = kept.setdefault(p.get("sha") or p["id"], p)
            # a copy with a raw file or a video of its own, which the kept one hasn't, is for the user to decide
            if first is not p and self._covered(p, first):
                p["twin"] = first["id"]
                exact += 1
        return {"kind": "same", "exact": exact, "why": why, "photos": ordered}

    @staticmethod
    def _covered(copy, kept):
        if not copy["extras"] or copy["extras"] == kept["extras"]:
            return True
        try:
            return {sha(e) for e in copy["extras"]} <= {sha(e) for e in kept["extras"]}
        except OSError:
            return False

    # -- what was found ---------------------------------------------------------------------------------------------------

    def get(self, number):
        with self.lock:
            return self.photos[number] if 0 <= number < len(self.photos) else None

    def ticked(self):
        """([ids of the exact copies], their bytes)."""
        with self.lock:
            rows = [p for g in self.groups for p in g["photos"] if "twin" in p]
        return [p["id"] for p in rows], sum(p["size"] for p in rows)

    def in_words(self):
        if self.state in ("looking", "comparing"):
            return (f"I've looked at {self.done:,} of {self.total:,} photos." if self.state == "looking" and self.total else
                    "I'm comparing them now." if self.state == "comparing" else "I'm looking for your photos.")
        if self.state == "failed":
            return "I couldn't finish looking through your photos."
        if not self.done_once:
            return "I haven't looked through your photos yet. Say: sort my photos."
        with self.lock:
            copies = len(self.ticked()[0])
            count = {g["kind"]: len(g["photos"]) for g in self.groups if g["kind"] != "same"}
            alike = sum(g["kind"] == "same" and g["exact"] < len(g["photos"]) - 1 for g in self.groups)
        found = [text.pluralize(copies, "exact copy") if copies else "",
                 f"{alike} {'set' if alike == 1 else 'sets'} of look-alikes" if alike else "",
                 *(f"{count[kind]} {words}" for kind, words in (("blurry", "blurry"), ("dark", "very dark"), ("empty", "empty")) if count.get(kind)),
                 text.pluralize(count["screenshots"], "old screenshot") if count.get("screenshots") else ""]
        words = f"I found {text.join(f for f in found if f)}." if any(found) else "I found nothing to clear out." if self.total else "I found no photos there."
        return words + (f" I couldn't read {self.unread} of them." if self.unread else "")

    # -- taking away ------------------------------------------------------------------------------------------------------

    def delete(self, number, ids):
        """Take away these photos of list `number`. Returns (how many, "are in ...", how many stayed)."""
        with self.lock:
            if number != self.number or self.busy():
                raise CheddarError("That list is out of date. Look at it again.")
            chosen = [p for p in map(self.get, dict.fromkeys(ids)) if p and not p.get("gone")]
            wanted = {p["id"] for p in chosen}
            gone, places = [], set()
            for p in chosen:
                twin = self.photos[p["twin"]] if "twin" in p else None
                # a copy only goes while the one it is a copy of is still there, unless that one was ticked too
                if not _unchanged(p) or twin and twin["id"] not in wanted and not _unchanged(twin):
                    continue
                if place := recycle.take(p["path"]):
                    p["gone"] = True
                    gone.append(p)
                    places.add(place)
            for p in gone:          # what belongs to a photo goes with the last photo of its name
                stem = os.path.splitext(p["path"])[0].casefold()
                if any(os.path.splitext(o["path"])[0].casefold() == stem and not o.get("gone") for o in self.photos):
                    continue
                for extra in p["extras"]:
                    if os.path.lexists(long(extra)):
                        recycle.take(extra)
            for g in self.groups:
                g["photos"] = [p for p in g["photos"] if not p.get("gone")]
                if g["kind"] == "same" and len(g["photos"]) > 1:
                    g.update(self._group(g["photos"]))      # which one is kept, if that one went
            self.groups = [g for g in self.groups if len(g["photos"]) > (g["kind"] == "same")]
        verb = "is" if len(gone) == 1 else "are"
        where = f"{verb} in the recycle bin" if places == {"bin"} else f"{verb} in a folder called {recycle.ASIDE}"
        return len(gone), where, len(chosen) - len(gone)


def _unchanged(p):
    try:
        info = os.stat(long(p["path"]), follow_symlinks=False)
        return (info.st_size, info.st_mtime) == (p["size"], p["mtime"])
    except OSError:
        return False
