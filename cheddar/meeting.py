"""Meeting mode: music pauses, I keep quiet, the windows that are nobody else's business get out of the way, and the notes open.

What I hid and what I paused is kept, so that "meeting is over" puts back exactly that, also after a restart. Windows has no supported
way to switch its own notifications off (Do not disturb is closed to other programs), so I leave those alone.
"""

import logging
import re
import threading
import time
from datetime import datetime

from . import CheddarError, desk, keys, pc, players, reading

log = logging.getLogger("cheddar")

EVERY = 20
BEGINS = 600            # seconds after its start in which an appointment still starts meeting mode by itself
OVER = 1800             # seconds after its end from which it is over, unless a meeting is still in front
MOST = 40               # programs and words on the private list
SUGGESTED = ("Discord", "WhatsApp", "Viber", "Steam", "Netflix")
NUMBERS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
PROGRAMS = re.compile(r"zoom|teams|ms-teams|webex|webexmta|ciscocollabhost|atmgr", re.I)
TITLES = re.compile(r"\bzoom (?:meeting|webinar)\b|\bmicrosoft teams\b|\bwebex\b|^meet\b|google meet|meet\.google\.com", re.I)


def in_a_meeting(program, title):
    """Is this the window of a video meeting?"""
    return bool(PROGRAMS.fullmatch(program or "") or TITLES.search(title or ""))


class Screen:
    """The windows of this computer. Elsewhere than on Windows there are none that I can move."""

    def windows(self):
        if not pc.WINDOWS:
            return []
        from . import desktop
        return desktop.windows()

    def window(self, handle):
        from . import desktop
        return desktop.window(handle) if pc.WINDOWS else None

    def front(self):
        _, title, program = keys.front()
        return program, title

    @staticmethod
    def _user32():
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32")
        user32.IsIconic.argtypes, user32.ShowWindowAsync.argtypes = [wintypes.HWND], [wintypes.HWND, ctypes.c_int]
        return user32

    def minimised(self, handle):
        return bool(self._user32().IsIconic(handle))

    def minimise(self, handle):
        self._user32().ShowWindowAsync(handle, 7)       # without taking the focus. Async: a program that hangs doesn't hang me

    def restore(self, handle):
        self._user32().ShowWindowAsync(handle, 9)


class Music:
    """Whatever plays on this computer, as far as Windows knows of it."""

    def __init__(self, player=None):
        self.player = player

    def _player(self):
        if self.player is None and pc.WINDOWS:
            self.player = players.Windows()
        return self.player

    def pause(self):
        """What was playing and is paused now. The meeting itself is left alone."""
        paused = []
        try:
            player = self._player()
            for session in player._sessions() if player else []:
                player.app = session.source_app_user_model_id
                now = player.now()
                if now and now.playing and not in_a_meeting("", now.title) and not PROGRAMS.search(player.app) and player.pause():
                    paused.append(player.app)
        except (ImportError, OSError, CheddarError) as error:
            log.info("I couldn't pause what plays: %s", type(error).__name__)
        return paused

    def play(self, apps):
        try:
            player = self._player()
            for app in apps if player else []:
                player.app = app
                now = player.now()
                if now and now.playing is False:
                    player.play()
        except (ImportError, OSError, CheddarError) as error:
            log.info("I couldn't go on with what played: %s", type(error).__name__)


class Meeting:
    def __init__(self, store, computer, tell=lambda words: None, note=lambda line: None, agenda=lambda: None, screen=None, music=None, clock=time.time):
        self.store, self.computer, self.tell, self.note, self.agenda, self.clock = store, computer, tell, note, agenda, clock
        self.screen, self.music = screen or Screen(), music or Music()
        self.lock = threading.RLock()
        self.said = set()           # what I held back, so that an alarm that rings five times counts once. Never written down
        self.stopping, self.thread = threading.Event(), None

    # -- what the user chose

    @property
    def private(self):
        return self.store.get_state("meeting private", [])

    def hide_too(self, name):
        name = " ".join(name.split())[:40]
        if len(name) < 3:
            raise CheddarError("That's too short, it would hide nearly everything.")
        rows = [r for r in self.private if r.lower() != name.lower()]
        self.store.set_state("meeting private", [*rows, name][-MOST:])

    def show_again(self, name):
        rows = [r for r in self.private if reading.plain(r) != reading.plain(name)]
        found = len(rows) < len(self.private)
        self.store.set_state("meeting private", rows)
        return found

    @property
    def notes(self):
        """"" for a new text file, "none", a web address or the name of a program."""
        return self.store.get_state("meeting notes", "")

    def choose_notes(self, choice):
        choice = choice.strip()
        if re.match(r"https?://|www\.", choice, re.I) or pc.address(choice):
            address = choice if choice.startswith("https://") else pc.address(choice)
            if not address or not pc.safe_address(address):
                raise CheddarError("I only open ordinary web addresses, the ones that start with https.")
            choice = address
        self.store.set_state("meeting notes", choice[:300])

    @property
    def by_itself(self):
        return self.store.get_state("meeting by itself", False)

    @property
    def state(self):
        return self.store.get_state("meeting")

    @property
    def on(self):
        return bool(self.state)

    @property
    def writes_only(self):
        return self.on and self.store.get_state("meeting writes only", True)

    # -- beginning and ending

    def _hides(self, window):
        if in_a_meeting(window.program, window.title):
            return False
        where = reading.plain(f"{window.program} {desk.shown(window.program + '.exe')} {window.title}")
        return any(re.search(rf"\b{re.escape(reading.plain(name))}", where) for name in self.private)

    def begin(self, until=0):
        """`until`: when the appointment ends that started it, or 0 if somebody asked. False if it was on already."""
        with self.lock:
            if self.on:
                return False
            hidden = []
            for window in self.screen.windows():
                if self._hides(window) and not self.screen.minimised(window.handle):
                    self.screen.minimise(window.handle)
                    hidden.append([window.handle, window.process])
            self.said = set()
            self.store.set_state("meeting", {"until": until, "hidden": hidden, "music": self.music.pause(), "held": 0})
        try:
            self._open_notes()
        except (CheddarError, OSError) as error:
            self.note(f"cheddar: I couldn't open your notes. {error}")
        return True

    def _open_notes(self):
        choice = self.notes
        if choice.startswith("https://"):
            self.computer.visit(choice)
        elif choice and choice != "none":
            program = self.computer.find_program(choice)
            if not program:
                raise CheddarError(f"I don't find a program called {choice}.")
            self.computer.start(program)
        elif not choice and not self.store.ghost:
            now = datetime.fromtimestamp(self.clock())
            folder = self.computer._folder("Documents") / "Cheddar" / "Notes"
            folder.mkdir(parents=True, exist_ok=True)
            file = folder / f"Meeting {now.day} {now:%b %H.%M}.txt"
            file.touch(exist_ok=True)
            self.computer._hand_over(str(file))

    def end(self):
        """What to say, or None if it wasn't on. Only what I hid comes back, if it still exists and is still out of the way."""
        with self.lock:
            row = self.state
            if not row:
                return None
            self.store.set_state("meeting", None)
            for handle, process in reversed(row["hidden"]):     # the one that was in front comes last, so that it ends on top
                window = self.screen.window(handle)
                if window and window.process == process and self.screen.minimised(handle):
                    self.screen.restore(handle)
            self.music.play(row["music"])
        n = row["held"]
        if not n:
            return "Meeting mode is off."
        count = NUMBERS[n].capitalize() if n < len(NUMBERS) else str(n)
        return f"{count} message{'s' if n > 1 else ''} meanwhile."

    def holds(self, words):
        """Something wants to be said. True during a meeting: it has been written down, and that's enough."""
        with self.lock:
            row = self.state
            if not row:
                return False
            if words not in self.said:
                self.said.add(words)
                self.store.set_state("meeting", {**row, "held": row["held"] + 1})
            return True

    # -- by itself

    def _begun(self):
        """The video meeting of the calendar that has just begun and that I haven't taken note of, or None."""
        agenda, now = self.agenda(), self.clock()
        if not agenda or not self.by_itself:
            return None
        seen = self.store.get_state("meeting seen", [])
        for event in agenda.between(now - BEGINS, now + 1):
            key = [event["title"], event["start"]]
            if event.get("video") and not event["all_day"] and event["start"] <= now < event["start"] + BEGINS and key not in seen:
                self.store.set_state("meeting seen", [*seen, key][-20:])
                return event
        return None

    def tick(self):
        if self.store.ghost:
            return
        event, row = self._begun(), self.state
        until = event and max(event["end"], event["start"])
        if not row:
            if event:
                self.begin(until)
                self.note("cheddar: Meeting mode, because an appointment with a video link has begun.")
        elif row["until"]:          # one that began by itself. What somebody asked for, only they end
            if event:               # the next one follows on
                with self.lock:
                    if self.on:
                        self.store.set_state("meeting", {**self.state, "until": max(until, row["until"])})
            elif self.clock() >= row["until"] + OVER and not in_a_meeting(*self.screen.front()):
                self.tell(self.end())

    def forget(self):
        self.end()
        for key in ("meeting", "meeting private", "meeting notes", "meeting by itself", "meeting writes only", "meeting seen"):
            self.store.drop("DELETE FROM state WHERE key = ?", key)

    def start(self):
        self.thread = threading.Thread(target=self._run, name="meeting", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        while not self.stopping.wait(EVERY):
            try:
                self.tick()
            except Exception:
                log.exception("meeting mode had a problem")
                self.stopping.wait(300)
