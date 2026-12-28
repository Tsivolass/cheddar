"""Whole jobs on this computer: "clean up my downloads folder". Cheddar makes a plan, starts after a yes, and can put everything back.

It only moves, renames, and puts in a folder: nothing is ever deleted. What is clearly not needed goes into a folder of its own,
"To delete", for you to empty. The plan comes from rules here or from Claude, who gets names and dates of files but not what is in them, and
every step is checked here before anything happens.
"""

import hashlib
import logging
import os
import re
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path, PurePosixPath

from . import CheddarError, text, waiting

log = logging.getLogger("cheddar")

SORTS = {"Pictures": "jpg jpeg png gif webp bmp heic svg tif tiff ico raw cr2", "Documents": "pdf doc docx odt rtf txt md epub mobi", "Spreadsheets": "xls xlsx csv ods",
         "Presentations": "ppt pptx odp", "Videos": "mp4 mov mkv avi webm wmv m4v srt", "Music": "mp3 wav flac ogg m4a aac mid", "Installers": "exe msi msix appx dmg pkg deb iso",
         "Archives": "zip rar 7z tar gz xz", "Projects": "unitypackage blend psd fbx obj ai aseprite stl gltf glb kra", "Code": "py js ts cs cpp h java json xml html css sh ps1 bat ipynb"}
SORT_OF = {ending: name for name, endings in SORTS.items() for ending in endings.split()}
TRASH = "To delete"
MOST = 3000             # files in one job
FOR_CLAUDE = 250        # names that Claude gets to see
OLD_INSTALLER = 30 * 86400
HANDS_OFF = {"desktop.ini", "thumbs.db", ".ds_store"}
FOLDERS = r"(?P<folder>downloads?|desktop|documents?|pictures|videos|music)"
RESERVED = re.compile(r"^(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?$", re.I)


def files_in(folder):
    """Files that lie directly in a folder and that nobody is still writing. Folders in it stay as they are."""
    now, out = time.time(), []
    for file in sorted(Path(folder).iterdir()):
        try:
            if file.is_symlink() or not file.is_file() or file.name.lower() in HANDS_OFF or file.name.startswith(("~$", ".")) or file.suffix.lower() in (*waiting.PARTS, ".tmp"):
                continue
            facts = file.stat()
            if getattr(facts, "st_file_attributes", 0) & 0x6 or now - facts.st_mtime < 60:       # hidden, or belongs to the system
                continue
            out.append((file, facts.st_size, facts.st_mtime))
        except OSError:
            continue
        if len(out) > MOST:
            raise CheddarError(f"There are more than {MOST} files in there. That's too many for one go.")
    return out


def _same(a, b):
    """Do two files have the same content?"""
    def digest(file):
        h = hashlib.sha256()
        with open(file, "rb") as f:
            while part := f.read(1 << 20):
                h.update(part)
        return h.digest()
    try:
        return digest(a) == digest(b)
    except OSError:
        return False


def by_rules(folder, how="sort"):
    """[(file, where it goes, relative to the folder)]"""
    files, steps, seen = files_in(folder), [], defaultdict(list)
    now = time.time()
    for file, size, _ in sorted(files, key=lambda f: (f[2], f[0].name)):        # the oldest of the same files stays
        ending = file.suffix.lower().lstrip(".")
        if size and any(_same(file, other) for other in seen[size]):
            steps.append((file, f"{TRASH}/{file.name}"))
            continue
        seen[size].append(file)
        if how == "date":
            steps.append((file, f"{datetime.fromtimestamp(file.stat().st_mtime):%Y-%m}/{file.name}"))
        elif ending in ("exe", "msi", "msix", "appx") and now - file.stat().st_mtime > OLD_INSTALLER:
            steps.append((file, f"{TRASH}/{file.name}"))
        elif ending in SORT_OF and SORT_OF[ending] != Path(folder).name:
            steps.append((file, f"{SORT_OF[ending]}/{file.name}"))
    return steps


def checked(folder, wanted):
    """Only the steps that are what they should be: a file that lies in the folder, to a place inside the same folder."""
    here = {f.name: f for f, _, _ in files_in(folder)}
    out, taken = [], set()
    for row in wanted if isinstance(wanted, list) else ():
        name, to = (row.get("file"), row.get("to")) if isinstance(row, dict) else (None, None)
        if name not in here or name in taken or not isinstance(to, str) or len(to) > 200:
            continue
        parts = PurePosixPath(to.replace("\\", "/")).parts
        good = 1 <= len(parts) <= 4 and all(p not in (".", "..", "/") and not re.search(r'[<>:"|?*\x00-\x1f]', p) and not RESERVED.match(p) and not p.endswith((".", " ")) and not p.startswith(".") for p in parts)
        if good and to != name and Path(parts[-1]).suffix.lower() == here[name].suffix.lower():     # a picture stays a picture
            out.append((here[name], "/".join(parts)))
            taken.add(name)
    return out


def summary(steps):
    """"12 pictures to Pictures, 5 installers to To delete"."""
    places = Counter(to.split("/")[0] for _, to in steps if "/" in to)
    renamed = sum("/" not in to for _, to in steps)
    parts = [f"{n} into {place}" for place, n in places.most_common(4)]
    rest = sum(places.values()) - sum(n for _, n in places.most_common(4))
    if rest:
        parts.append(f"{rest} into other folders")
    if renamed:
        parts.append(f"{text.pluralize(renamed, 'file')} renamed")
    return text.join(parts)


class Jobs:
    def __init__(self, store, computer, brain=None):
        self.store, self.computer, self.brain = store, computer, brain
        self.plan = None        # (folder, steps, words)

    def make(self, name, wish=""):
        """Plan a job on one of the usual folders. `wish`: anything special they want, which only Claude understands."""
        folder = self.computer.folder(name)
        if not folder or not Path(folder).is_dir():
            raise CheddarError(f"I can't find your {name} folder.")
        folder = Path(folder).resolve()
        if re.fullmatch(r"(?:by|per) (?:date|month|year)", wish):
            steps = by_rules(folder, "date")
        elif wish:
            if not self.brain or not self.brain.available:
                raise CheddarError("I need my Claude key for that. Without it I can sort by kind or by date.")
            files = files_in(folder)
            if not files:
                raise CheddarError(f"There are no loose files in {folder.name}.")
            rows = [f"{f.name} | {size / 1e6:.1f} MB | {datetime.fromtimestamp(at):%Y-%m-%d}" for f, size, at in files[:FOR_CLAUDE]]
            steps = checked(folder, self.brain.plan(folder.name, rows, wish))
        else:
            steps = by_rules(folder)
        if not steps:
            raise CheddarError(f"{folder.name} is tidy already." if not wish else "I couldn't make a plan out of that.")
        self.plan = folder, steps
        return f"I'd move {text.pluralize(len(steps), 'file')} in {folder.name}: {summary(steps)}. Shall I?"

    def do(self):
        """Carry out the plan. What was moved is written down first, so that it can be put back even after a crash."""
        folder, steps = self.plan or (None, [])
        self.plan = None
        if not steps:
            raise CheddarError("I don't have a plan.")
        moves = []
        for file, to in steps:
            target = _free(folder / to, {m[1] for m in moves})
            moves.append((str(file), str(target)))
        jobs = self.store.get_state("jobs", [])
        self.store.set_state("jobs", [*jobs[-4:], {"folder": str(folder), "at": time.time(), "moves": moves}])
        done = 0
        for was, now in moves:
            try:
                Path(now).parent.mkdir(parents=True, exist_ok=True)
                if folder not in Path(now).resolve().parents:       # a folder in it that leads somewhere else
                    continue
                if not Path(now).exists():
                    os.rename(was, now)
                    done += 1
            except OSError as error:
                log.info("a file stayed where it was: %s", type(error).__name__)
        left = len(moves) - done
        trash = any(Path(m[1]).parent.name == TRASH for m in moves)
        return (f"Done. {text.pluralize(done, 'file')} moved" + (f", {left} wouldn't budge" if left else "") + "."
                + (f' Look through "{TRASH}" and empty it yourself.' if trash else "") + " Say undo that if you don't like it.")

    def undo(self):
        """Put back what the last job moved."""
        jobs = self.store.get_state("jobs", [])
        if not jobs:
            return "There is nothing to undo."
        job, back, stuck = jobs[-1], 0, 0
        for was, now in reversed(job["moves"]):
            was, now = Path(was), Path(now)
            if not now.is_file():
                stuck += not was.is_file()      # it never moved, or somebody has it elsewhere by now
                continue
            try:
                if was.exists():
                    stuck += 1
                    continue
                os.rename(now, was)
                back += 1
                now.parent.rmdir()              # only works if it is empty
            except OSError:
                pass
        self.store.set_state("jobs", jobs[:-1])
        return f"I put {text.pluralize(back, 'file')} back." + (f" {stuck} weren't where I left them." if stuck else "")

    @property
    def last(self):
        """When the last job was, or 0."""
        jobs = self.store.get_state("jobs", [])
        return jobs[-1]["at"] if jobs else 0


def _free(target, taken):
    """The same name with a number if there is a file of that name already."""
    n, first = 2, target
    while target.exists() or str(target) in taken:
        target = first.with_name(f"{first.stem} ({n}){first.suffix}")
        n += 1
    return target


def shown(steps, most=200):
    """For the page."""
    return [{"file": f.name, "to": to} for f, to in steps[:most]]
