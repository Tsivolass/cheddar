"""Setups of the desk: which programs are open and where each window is, remembered under a name and brought back later.

Of a browser only the window is kept and never which page it shows, unless a page's address was given on the Tools page. Windows that `screens`
skips are left out altogether.
"""

import logging
import re
import threading
import time

from . import CheddarError, desk, pc, places, steps, text
from .places import MAXIMISED, MINIMISED, NORMAL, near
from .tools import Shelf

log = logging.getLogger("cheddar")

MOST = 30               # windows in one setup
SETUPS = 30
PATIENCE = 90           # seconds for a program to open its window
UNITY = 300             # the same for Unity
SETTLE = 1.0            # seconds a new window has to be there before it's put in its place: some show a small one first
LOOK_AGAIN = 3.0        # seconds after which I look whether a new window stayed there: some remember their own place
STAYS = 25              # seconds until a new window counts as the real one, and not as one that says "updating" and goes away
AT_HAND = 20            # seconds within which the window that was in front is brought there again
SMALL = 90              # pixels: what is smaller isn't a window somebody arranges

FRAME = "applicationframehost"      # the program that shows the windows of apps from the Store. Which app it is stands in the title


_SETUP = r"(?:setup|set[ -]up|layout)"
_FOR = re.compile(rf"(?:set up|setup|get|prepare) (?:my |the )?(?:desk(?:top)?|windows|screens?)(?: ready)? for (?:my |the )?(?P<name>.+?)(?: {_SETUP})?")
_CALLED = re.compile(rf"(?:(?:start|open|load|use|restore|bring back|switch to|change to|go to|put back|show me|give me|do|activate|launch|run) )?(?:my |the )?(?P<name>.+?) (?:desk )?{_SETUP}")


def key(name):
    """What two names have in common if they are the same one to somebody who speaks."""
    return re.sub(r"\W", "", text.bare(name))


# -- which screen, and where on it. Nothing here needs Windows. ------------------------------------------------------------------------------------


def _size(box):
    return box[2] - box[0], box[3] - box[1]


def _common(a, b):
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def screen_of(box, boxes):
    """The number of the screen that has most of this window."""
    return max(range(len(boxes)), key=lambda n: _common(box, boxes[n]))


def same_screen(old, old_all, now):
    """Which of the screens there are `now` is this one of before? None if it's missing. Each is {"box", "main", "scale"}, the main one first."""
    size, exact = _size(old["box"]), [s for s in now if tuple(s["box"]) == tuple(old["box"])]
    if exact:
        return exact[0]
    if old["main"]:
        return next((s for s in now if s["main"]), None)
    side = lambda s, everything: tuple((a > b) - (a < b) for a, b in zip(s["box"][:2], next((o["box"] for o in everything if o["main"]), (0, 0))))
    others = [s for s in now if not s["main"] and not any(tuple(o["box"]) == tuple(s["box"]) for o in old_all)]     # not one that is another one of before
    alike = [s for s in others if _size(s["box"]) == size]
    for some in ([s for s in alike if side(s, now) == side(old, old_all)], alike, [s for s in others if side(s, now) == side(old, old_all)], others):
        if some:
            return some[0]
    return None


def place(row, before, now):
    """(state, box) for a window of a setup on the screens there are now. `before`: those of when it was remembered."""
    old = before[row["screen"]]
    here = same_screen(old, before, now)
    screen = here or next((s for s in now if s["main"]), now[0])
    left, top, right, bottom = screen["box"]
    if row["state"] == MAXIMISED:
        across, down = (right - left) // 8, (bottom - top) // 8
        return MAXIMISED, (left + across, top + down, right - across, bottom - down)
    if here and _size(screen["box"]) == _size(old["box"]):      # to the pixel, wherever that screen stands now
        dx, dy = left - old["box"][0], top - old["box"][1]
        a, b, c, d = row["box"]
        return row["state"], (a + dx, b + dy, c + dx, d + dy)
    was, free = old["work"], screen["work"]
    wide, tall = _size(was)
    width, height = _size(free)
    part = [(row["box"][n] - was[n % 2]) / (wide, tall)[n % 2] for n in range(4)]
    w, h = (min(1.0, part[n + 2] - part[n]) for n in (0, 1))
    x, y = min(max(0.0, part[0]), 1 - w), min(max(0.0, part[1]), 1 - h)
    return row["state"], tuple(round(v) for v in (free[0] + x * width, free[1] + y * height, free[0] + (x + w) * width, free[1] + (y + h) * height))


# -- which window ------------------------------------------------------------------------------------------------------------------------------------


def fits(row, window, project=""):
    """How well a window fits one of a setup: None if it can't be that one, else more is better. `project`: the one it shows, for Unity."""
    if window.program.lower() != row["program"].lower():
        return None
    if row.get("address"):      # by the site's name in the title, since that is all a browser tells
        name = pc.site_of(row["address"]).rsplit(".", 1)[0].split(".")[-1]
        return 2.0 if name in window.title.lower().replace(" ", "") else None
    if row.get("project"):
        return 2.0 if key(project) == key(row["project"]) else None
    ours, theirs = set(text.tokens(row["title"])), set(text.tokens(window.title))
    alike = len(ours & theirs) / len(ours | theirs) if ours and theirs else 0.0
    return None if row["program"].lower() == FRAME and alike < 0.5 else alike


def pair(rows, windows):
    """{number of the row: window}, the best fits first, each window once. `rows`: {number: row}."""
    found, out, taken = [], {}, set()
    for n, row in rows.items():
        for m, w in enumerate(windows):
            how = fits(row, w, desk.project_of(w.program + ".exe", w.title) if row.get("project") else "")
            if how is not None:
                found.append((-how, abs(n - m), n, m))
    for _, _, n, m in sorted(found):
        if n not in out and m not in taken:
            out[n] = windows[m]
            taken.add(m)
    return out


def called(row):
    """What to call a window: "Unity", "Calculator"."""
    return row["title"] if row["program"].lower() == FRAME else desk.shown(row["program"] + ".exe")


# -- setups --------------------------------------------------------------------------------------------------------------------------------------------


class Desks:
    """`private(program, title)`: is that window nobody's business? `tell(words)`: says what didn't work, since that is only known later. `playing()`: is somebody in a game?"""

    def __init__(self, store, computer, private, tell=lambda words: None, playing=lambda: False, windows=places, clock=time.monotonic, wait=0.3):
        self.shelf, self.store, self.computer, self.private, self.tell = Shelf(store, "desk"), store, computer, private, tell
        self.playing, self.windows, self.clock, self.wait = playing, windows, clock, wait
        self.lock = threading.Lock()
        self.stopping, self.thread = threading.Event(), None

    # -- the names ---------------------------------------------------------------------------------------------------------------------------------

    def rows(self):
        return self.shelf.rows()

    def named(self, name):
        """The setup that is called this, or None."""
        wanted = key(name)
        return next((r for r in self.rows() if wanted and key(r["name"]) == wanted), None)

    def meant(self, t):
        """The setup that a sentence asks for, or None: "unity setup", "set up my desk for streaming". Only names that I know, so that nothing else sounds like one."""
        found = _FOR.fullmatch(t) or _CALLED.fullmatch(t)
        return self.named(found["name"]) if found else None

    def need(self, name):
        row = self.named(name)
        if not row:
            have = text.join(r["name"] for r in self.rows()[:6])
            raise CheddarError(f"I don't know a setup called {name}. " + (f"I know {have}." if have else f"Put your windows where you want them and say: remember this desk as {name} setup."))
        return row

    # -- remembering ---------------------------------------------------------------------------------------------------------------------------------

    def _all(self):
        """The windows that somebody arranges, the one in front first."""
        return [w for w in self.windows.windows() if w.program and w.title and not w.owned and not steps.shell(w)]

    def _screens(self):
        return [{"box": s.box, "work": s.work, "main": s.main, "scale": s.scale} for s in self.windows.screens()]

    def remember(self, name):
        """Keep how the desk is now. Returns what to say."""
        name = re.sub(r"\s+", " ", name).strip(" .,!?")
        if len(key(name)) < 2 or len(name) > 40:
            raise CheddarError("Give it a short name, such as streaming.")
        before = self.named(name)
        if not before and len(self.rows()) >= SETUPS:
            raise CheddarError(f"I know {SETUPS} setups already. Forget one first.")
        screens, rows = self._screens(), []
        for w in self._all()[:MOST * 2]:
            if self.private(w.program, w.title):
                continue
            state, box = self.windows.where(w.handle) or (None, None)
            if state is None or min(_size(box)) < SMALL:
                continue
            browser = w.program.lower() in desk.BROWSERS
            rows.append({"program": w.program, "title": "" if browser else w.title[:160], "path": self.windows.path(w.process), "state": state, "box": box, "address": "",
                         "project": desk.project_of(w.program + ".exe", w.title) if w.program.lower() == "unity" else "", "screen": screen_of(box, [s["box"] for s in screens])})
        rows = rows[:MOST]
        if not rows:
            raise CheddarError("I don't see any windows to remember.")
        if before:      # the addresses were typed in, so they stay
            for old in before["windows"]:
                new = next((r for r in rows if old["address"] and r["program"] == old["program"] and not r["address"]), None)
                if new:
                    new["address"] = old["address"]
            self.shelf.change(before["id"], windows=rows, screens=screens)
        else:
            self.shelf.add({"name": name, "windows": rows, "screens": screens, "rest": False})
        return f"Got it, {text.pluralize(len(rows), 'window')}. Say {name} setup to get them back."

    def change(self, number, window=None, address=None, drop=False, rest=None):
        """From the page: a page's address for a browser window, leaving one window out, or what to do with all others."""
        row = self.shelf.get(number)
        if not row:
            raise CheddarError("That setup isn't there any more.")
        rows = row["windows"]
        if window is not None:
            if not 0 <= window < len(rows):
                raise CheddarError("That window isn't in there any more.")
            if address is not None:
                if rows[window]["program"].lower() not in desk.BROWSERS:
                    raise CheddarError("Only a browser can open a page.")
                if address and not re.match(r"https?://", address):
                    address = "https://" + address
                if address and not pc.safe_address(address):
                    raise CheddarError("I only open ordinary web addresses, such as https://www.youtube.com.")
                rows[window]["address"] = address
            if drop:
                rows.pop(window)
        self.shelf.change(number, windows=rows, **({} if rest is None else {"rest": bool(rest)}))

    def by_rule(self, name, trusted):
        if not trusted:
            raise CheddarError("I only set up the desk for my owner.")
        if self.playing():
            raise CheddarError(f"You were in a game, so I left your windows alone and didn't bring back your {name} setup.")
        self.begin(self.need(name))

    # -- bringing it back ----------------------------------------------------------------------------------------------------------------------------------

    def begin(self, row):
        """Starts it. What opens slowly gets its place later."""
        if not row["windows"]:
            raise CheddarError("There are no windows in that setup.")
        self.windows.screens()      # says so if this isn't Windows
        with self.lock:
            self._halt()
            self.stopping = stopping = threading.Event()
            self.thread = threading.Thread(target=self._run, args=(row, stopping), name="desks", daemon=True)
            self.thread.start()

    def _run(self, row, stopping):
        try:
            words = self.bring_back(row, stopping)
            if words and not stopping.is_set():
                self.tell(words)
        except CheddarError as error:
            self.tell(str(error))
        except Exception:
            log.exception("setting up the desk failed")

    def bring_back(self, row, stopping):
        """Returns what didn't work, or ""."""
        before, begun = row["screens"], self.clock()
        now = self._screens()
        waiting, placed, problems, refused = dict(enumerate(row["windows"])), {}, [], set()
        first = self._all()
        old = {w.handle for w in first}
        already = pair(waiting, first)
        if row.get("rest"):
            mine = {w.handle for w in already.values()}
            for w in first:
                if w.handle not in mine and not steps.own(w) and (self.windows.where(w.handle) or (MINIMISED,))[0] != MINIMISED:
                    self.windows.put(w.handle, MINIMISED, None)
        for n, window in already.items():
            self._put(window, place(waiting[n], before, now), refused)
            placed[n] = window.handle
            del waiting[n]
        opened = set()
        for n, wanted in list(waiting.items()):
            which = (wanted["program"].lower(), wanted["address"] or wanted["project"] or (wanted["title"] if wanted["program"].lower() in (FRAME, "explorer") else ""))
            if which in opened:
                continue        # it opens the rest of its windows itself, or not at all
            opened.add(which)
            try:
                self._open(wanted)
            except CheddarError as error:
                problems.append(str(error))
                del waiting[n]
        seen, new, again, brought = {}, {}, set(), False      # new: {number: when it got its place}, for windows that opened just now
        while True:
            if not waiting and not brought:
                brought = True
                if 0 in placed and self.clock() - begun < AT_HAND and row["windows"][0]["state"] != MINIMISED:
                    self._bring(placed[0])
            if not waiting and not new or stopping.wait(self.wait):
                break
            passed = self.clock() - begun
            there = {w.handle: w for w in self._all() if w.handle not in old}
            for n, at in list(new.items()):
                if placed[n] not in there:      # that was the small one that some programs show while they start
                    waiting[n] = row["windows"][n]
                    del placed[n], new[n]
                elif self.clock() - at > LOOK_AGAIN and n not in again:
                    again.add(n)
                    self._put(there[placed[n]], place(row["windows"][n], before, now), refused)
                elif self.clock() - at > STAYS:
                    del new[n]
            waiting = {n: r for n, r in waiting.items() if passed < (UNITY if r["project"] else PATIENCE)}
            for handle in there:
                seen.setdefault(handle, self.clock())
            free = [w for w in there.values() if w.handle not in placed.values() and self.clock() - seen[w.handle] >= SETTLE]
            for n, window in pair({n: {**r, "address": ""} for n, r in waiting.items()}, free).items():
                self._put(window, place(waiting[n], before, now), refused)
                placed[n], new[n] = window.handle, self.clock()
                again.discard(n)
                del waiting[n]
        if stopping.is_set():
            return ""
        came = {called(row["windows"][n]) for n in placed}
        missing = list(dict.fromkeys(called(r) for n, r in enumerate(row["windows"]) if n not in placed and not any(called(r) in p for p in problems)))
        none, some = [m for m in missing if m not in came], [m for m in missing if m in came]
        if none:
            problems.append(f"{text.join(none[:3])} didn't open.")
        if some:
            problems.append(f"{text.join(some[:3])} opened fewer windows than before.")
        return " ".join([*dict.fromkeys(problems), self._too_high(refused)]).strip()

    def _put(self, window, spot, refused):
        """Move one window, unless it's there already."""
        state, box = spot
        now = self.windows.where(window.handle)
        if now is None or now[0] == state == MINIMISED or now[0] == state == NORMAL and near(now[1], box):
            return
        if now[0] == state == MAXIMISED and _common(now[1], box) >= 0.9 * _size(box)[0] * _size(box)[1]:
            return
        if self.windows.out_of_reach(window):
            refused.add(desk.shown(window.program + ".exe"))
            return
        self.windows.put(window.handle, state, box)

    def _bring(self, handle):
        window = next((w for w in self._all() if w.handle == handle), None)
        if window:
            try:
                self.windows.bring(window)
            except CheddarError:
                pass        # Windows doesn't always let me, and everything is in its place

    def _too_high(self, refused):
        """Said once for each program, and never again."""
        told = self.store.get_state("desk out of reach", [])
        new = sorted(refused - set(told))
        if not new:
            return ""
        self.store.set_state("desk out of reach", [*told, *new][-50:])
        return f"Windows doesn't let me move {text.join(new)}, because {'they run' if len(new) > 1 else 'it runs'} as administrator."

    def _open(self, row):
        """Start what isn't there."""
        program, computer = row["program"].lower(), self.computer
        if row["address"]:
            flag = "-new-window" if program in ("firefox", "zen") else "--new-window"
            if not self._runs(row) or not pc.safe_address(row["address"]):
                return computer.visit(row["address"])
            return self._start([row["path"], flag, row["address"]], row)
        if row["project"]:
            project = pc.closest(row["project"], computer.unity_projects(), lambda p: p[0], least=0.9)[0]
            if not project:
                raise CheddarError(f"I can't find the Unity project {row['project']}.")
            return computer.open_unity(project[1], project[2])
        if program == "cheddar":
            return None
        folder = program == "explorer" and computer.folder(row["title"].lower())
        if folder:
            return computer.show(folder)
        found = pc.closest(called(row), computer.programs(), lambda p: p.name, least=0.85)[0]
        if found:       # the way the Start menu does it, which also finds a program that has moved
            return computer.start(found)
        if self._runs(row):
            return self._start([row["path"]], row)
        raise CheddarError(f"I can't find {called(row)} on this computer.")

    @staticmethod
    def _runs(row):
        """Can its file be started? What comes from the Store can't."""
        return bool(row["path"]) and "windowsapps" not in row["path"].lower() and pc.Path(row["path"]).is_file()

    @staticmethod
    def _start(command, row):
        try:
            pc._start(command)
        except OSError as error:
            raise CheddarError(f"I couldn't start {called(row)} ({error.strerror}).") from None

    # -- the end -----------------------------------------------------------------------------------------------------------------------------------------------

    def start(self):
        """Nothing runs until somebody asks for a setup."""

    def _halt(self):
        self.stopping.set()
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(5)

    def stop(self):
        self._halt()
