"""What happens on this computer: which program is in front and which project it's about. It adds up how long you worked, played
and were on your phone, notices when you get back to a project, and gives your notes for it back to you.

Only on this computer, never sent anywhere, and gone after five weeks. Ghost mode stops it.
"""

import logging
import re
import threading
import time
from collections import Counter
from datetime import datetime, timedelta

from . import keys, pc, text
from .gaming import is_game

log = logging.getLogger("cheddar")

EVERY = 5
KEEP_DAYS = 35
AWAY = 180              # seconds without a key or the mouse before nobody counts as being there
PHONE_AFTER = 45        # seconds without them before a phone in somebody's hand counts
BACK_AFTER = 1800       # seconds without a project before returning to it is worth a word
SHORT = 60              # a break shorter than this belongs to what was before it

WORK = {"code": "Visual Studio Code", "devenv": "Visual Studio", "rider64": "Rider", "unity": "Unity", "blender": "Blender", "cursor": "Cursor", "unrealeditor": "Unreal", "godot": "Godot",
        "photoshop": "Photoshop", "illustrator": "Illustrator", "figma": "Figma", "afterfx": "After Effects", "adobe premiere pro": "Premiere", "resolve": "DaVinci Resolve", "fl64": "FL Studio",
        "winword": "Word", "excel": "Excel", "powerpnt": "PowerPoint", "onenote": "OneNote", "notion": "Notion", "obsidian": "Obsidian", "audacity": "Audacity", "krita": "Krita", "gimp": "GIMP",
        "aseprite": "Aseprite", "substance 3d painter": "Substance Painter", "pycharm64": "PyCharm", "idea64": "IntelliJ", "webstorm64": "WebStorm", "clion64": "CLion", "sublime_text": "Sublime Text",
        "notepad++": "Notepad++", "windowsterminal": "Terminal", "claude": "Claude", "githubdesktop": "GitHub Desktop", "soffice": "LibreOffice", "ableton live": "Ableton", "reaper": "Reaper"}
BROWSERS = {"chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "opera": "Opera", "brave": "Brave", "vivaldi": "Vivaldi", "arc": "Arc", "zen": "Zen"}
CHATS = {"discord", "viber", "whatsapp", "whatsapp.root", "telegram", "signal", "slack", "teams", "ms-teams", "zoom"}
WATCHING = re.compile(r"\b(?:youtube|netflix|twitch|disney\+|prime video|ertflix|hbo max|crunchyroll)\b", re.I)
KINDS = {"work": "working", "game": "gaming", "video": "watching videos", "chat": "chatting", "web": "in the browser", "phone": "on your phone", "other": "on other things"}


def kind_of(path, title, whole_screen=False):
    program = re.split(r"[\\/]", path or "")[-1].rpartition(".")[0].lower()
    if program in WORK or re.match(r"adobe|blender|unity", program):
        return "work"
    if program in BROWSERS:
        return "video" if WATCHING.search(title) else "web"
    if program in CHATS:
        return "chat"
    if program in ("vlc", "mpc-hc64", "netflix", "spotify", "stremio"):
        return "video" if program != "spotify" else "other"
    return "game" if is_game(path, whole_screen) else "other"


def shown(path):
    """What to call a program."""
    program = re.split(r"[\\/]", path or "")[-1].rpartition(".")[0]
    return WORK.get(program.lower()) or BROWSERS.get(program.lower()) or text.capitalize(re.sub(r"(?:-win64-shipping|64|_x64)$", "", program, flags=re.I))


_BAR = r"\s+[-–—]\s+"


def project_of(path, title):
    """What a window's title says about the project that is open, or ""."""
    program = re.split(r"[\\/]", path or "")[-1].rpartition(".")[0].lower()
    title = re.sub(r"^[●*•]\s*|\s*[●*•]$", "", title.strip())
    parts = [p.strip(" *●") for p in re.split(_BAR, title) if p.strip()]
    if program == "unity":
        return parts[0] if len(parts) > 2 else ""
    if program in ("code", "cursor") and len(parts) >= 3:
        return re.sub(r" \((?:workspace|git|ssh|wsl).*$", "", parts[-2], flags=re.I)
    if program == "devenv" and len(parts) >= 2:
        return parts[0]
    if program in ("rider64", "pycharm64", "idea64", "webstorm64", "clion64") and parts:
        return re.sub(r" \[.*$", "", parts[0])
    file = re.search(r"([^\\/:*?\"<>|]+)\.(?:blend|psd|psb|aep|prproj|flp|als|kra|xcf|ai|aseprite|spp|docx?|xlsx?|pptx?|drp|rpp)\b", title, re.I)
    return re.sub(r"\s*[\[(].*$", "", file[1]).strip() if file else ""


def same_project(a, b):
    flat = lambda words: re.sub(r"[\W_]+", "", words.lower())
    return bool(a) and flat(a) == flat(b)


class Desk:
    def __init__(self, store, house=None, announce=lambda words: None, front=pc.in_front, title=lambda: keys.front()[1], idle=None, clock=time.time):
        self.store, self.house, self.announce, self.front, self.title, self.clock = store, house, announce, front, title, clock
        self.idle = idle or pc.Computer().idle
        self.now = None                 # (kind, program, project) of the moment
        self.row, self.at = None, 0.0   # what is being added to
        self.project, self.project_at = "", 0.0
        self.last = {}                  # project: when it was last open
        self.stopping, self.thread = threading.Event(), None

    @property
    def on(self):
        return self.store.get_state("honest week", False)

    # -- looking ---------------------------------------------------------------------------------------------------

    def phone(self):
        """Is somebody holding a phone, as far as the cameras see?"""
        for w in self.house.working if self.house else ():
            if w.people and any(t.label == "cell phone" and t.carried and w.last_look - t.last < 30 for t in list(w.world.tracks)):
                return True
        return False

    def look(self):
        now, found = self.clock(), self.front()
        if not found or self.store.ghost:
            self.row = self.now = None
            return
        (path, whole), title, idle = found, self.title(), self.idle() or 0.0
        kind, project = kind_of(path, title, whole), project_of(path, title)
        if idle > PHONE_AFTER and self.phone():
            kind, program, project = "phone", "", ""
        elif idle > AWAY and kind not in ("video", "game") or idle > 3 * 3600:
            self.row = self.now = None
            return
        else:
            program = shown(path)
        self.now = kind, program, project
        if project:
            self._project(project, now)
        if self.on:
            self._add(now)

    def _add(self, now):
        if self.row and self.row[1] == self.now and now - self.at < SHORT:
            self.store.put("UPDATE activity SET until = ? WHERE id = ?", now, self.row[0])
        else:
            start = self.at if self.row and now - self.at < SHORT else now
            self.row = self.store.put("INSERT INTO activity (kind, program, project, start, until) VALUES (?, ?, ?, ?, ?)", *self.now, start, now).lastrowid, self.now
        self.at = now

    def _project(self, name, now):
        before = next((at for known, at in self.last.items() if same_project(known, name)), None)
        self.last[name], self.project, self.project_at = now, name, now
        if before is None or now - before > BACK_AFTER:
            notes = self.notes(name)
            if notes:
                said = " Also: ".join(f"{text.capitalize(n['words'])}." for n in notes[-3:])
                self.announce(f"Your note for {name}: {said}" if len(notes) == 1 else f"You left yourself {len(notes)} notes for {name}: {said}")

    # -- notes that come back -------------------------------------------------------------------------------------------

    def current(self):
        """The project that is open, or was a moment ago."""
        return self.project if self.clock() - self.project_at < BACK_AFTER else ""

    def note(self, words, project=None):
        project = self.current() if project is None else project
        self.store.put("INSERT INTO notes (project, words, at) VALUES (?, ?, ?)", project, words, self.clock())
        return project

    def notes(self, project=None):
        rows = self.store.rows("SELECT * FROM notes ORDER BY at")
        return rows if project is None else [r for r in rows if same_project(r["project"], project) or not project and not r["project"]]

    def known_project(self, words):
        """The project somebody means by its name."""
        names = [r["project"] for r in self.store.rows("SELECT DISTINCT project FROM activity WHERE project != ''")] + [r["project"] for r in self.notes() if r["project"]] + list(self.last)
        return pc.closest(words, list(dict.fromkeys(names)), least=0.75)[0]

    # -- how the time went ----------------------------------------------------------------------------------------------------

    def spent(self, start, until):
        """{"kinds": {kind: seconds}, "projects": {name: seconds}, "games": {...}, "programs": {...}}"""
        kinds, projects, games, programs = Counter(), Counter(), Counter(), Counter()
        for r in self.store.rows("SELECT * FROM activity WHERE until > ? AND start < ?", start, until):
            seconds = min(r["until"], until) - max(r["start"], start)
            kinds[r["kind"]] += seconds
            if r["kind"] == "game":
                games[r["program"]] += seconds
            elif r["program"]:
                programs[r["program"]] += seconds
            if r["project"]:
                name = next((p for p in projects if same_project(p, r["project"])), r["project"])
                projects[name] += seconds
        return {"kinds": kinds, "projects": projects, "games": games, "programs": programs}

    def week(self, days=7):
        """For the page: [(day, {kind: seconds})], today last."""
        today = datetime.fromtimestamp(self.clock()).replace(hour=0, minute=0, second=0, microsecond=0)
        out = []
        for back in range(days - 1, -1, -1):
            day = today - timedelta(days=back)
            out.append((day, self.spent(day.timestamp(), (day + timedelta(days=1)).timestamp())["kinds"]))
        return out

    # -- running -----------------------------------------------------------------------------------------------------------------

    def tidy(self):
        self.store.drop("DELETE FROM activity WHERE until < ?", self.clock() - KEEP_DAYS * 86400)

    def start(self):
        self.tidy()
        self.thread = threading.Thread(target=self._run, name="desk", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        looks = 0
        while not self.stopping.wait(EVERY):
            try:
                self.look()
                looks += 1
                if looks % 720 == 0:
                    self.tidy()
            except Exception:
                log.exception("looking at what is open failed")
                self.stopping.wait(60)


def hours(seconds):
    """"2 and a half hours", "40 minutes"."""
    minutes = round(seconds / 60)
    if minutes < 60:
        return text.pluralize(max(1, minutes), "minute")
    whole, half = divmod(round(minutes / 30), 2)
    return "an hour and a half" if whole == 1 and half else "an hour" if whole == 1 else f"{whole} and a half hours" if half else f"{whole} hours"


def in_words(spent, when):
    """"This week: 14 hours of work, most of it on Cheese Game, 9 hours of games, and 3 on your phone."."""
    kinds = spent["kinds"]
    if sum(kinds.values()) < 60:
        return f"I didn't see you at this computer {when}."
    out = []
    if kinds["work"] >= 60:
        top = spent["projects"].most_common(1)
        out.append(f"{hours(kinds['work'])} of work" + (f", most of it on {top[0][0]}" if top and top[0][1] > kinds["work"] / 2 else ""))
    if kinds["game"] >= 60:
        top = spent["games"].most_common(1)[0]
        out.append(f"{hours(kinds['game'])} of games" + (f", mostly {top[0]}" if len(spent["games"]) > 1 and top[1] > kinds["game"] / 2 else ""))
    if kinds["phone"] >= 60:
        out.append(f"about {hours(kinds['phone'])} on your phone")
    rest = kinds["web"] + kinds["video"] + kinds["chat"] + kinds["other"]
    if kinds["video"] >= 1800:
        out.append(f"{hours(kinds['video'])} of videos")
        rest -= kinds["video"]
    if rest >= 60:
        out.append(f"{hours(rest)} on other things")
    return f"{text.capitalize(when)}: " + (out[0] if len(out) == 1 else "; ".join(out[:-1]) + "; and " + out[-1]) + "."
