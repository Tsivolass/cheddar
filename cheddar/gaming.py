"""Gaming mode: while a game runs, Cheddar needs less of the graphics card and doesn't talk over it.

Alarms, timers and calls still come through. Everything else that it would say by itself is only written down.
"""

import logging
import re
import threading
import time

from . import pc

log = logging.getLogger("cheddar")

EVERY = 5
ENDS = 40       # seconds without the game in front before it counts as over: somebody may just look something up
FOLDERS = re.compile(r"[\\/](?:steamapps[\\/]common|epic games|riot games|xboxgames|gog games|gog galaxy[\\/]games|ubisoft game launcher[\\/]games|ea games|origin games|"
                     r"rockstar games|battle\.net games|overwatch|world of warcraft|\.minecraft|roblox)[\\/]", re.I)
NOT_GAMES = re.compile(r"(?:launcher|steamwebhelper|crash|setup|install|redist|wallpaper(?:32|64|engine)|riotclient\w*|epicwebhelper|soundpad|obs64|unity|unityhub|unrealeditor|godot|blender)", re.I)


def is_game(path, whole_screen=False):
    """Is the program at this path a game?"""
    program = re.split(r"[\\/]", path or "")[-1]
    if not program or NOT_GAMES.search(program):
        return False
    return bool(FOLDERS.search(path)) or whole_screen


class Gaming:
    def __init__(self, store, on_change=lambda on: None, front=pc.in_front, clock=time.time):
        self.store, self.on_change, self.front, self.clock = store, on_change, front, clock
        self.forced = None          # somebody said on or off, until the next game starts or ends
        self.playing, self.seen = False, 0.0
        self.stopping, self.thread = threading.Event(), None

    @property
    def by_itself(self):
        return self.store.get_state("gaming by itself", True)

    @property
    def on(self):
        return self.forced if self.forced is not None else self.playing and self.by_itself

    def switch(self, on):
        before, self.forced = self.on, on
        if before != on:
            self.on_change(on)

    def tick(self):
        now, before, found = self.clock(), self.on, self.front()
        game = bool(found) and is_game(*found)
        if game:
            self.seen = now
        playing = game or self.playing and now - self.seen < ENDS
        if playing != self.playing:
            self.playing, self.forced = playing, None
        if self.on != before:
            self.on_change(self.on)

    def start(self):
        self.thread = threading.Thread(target=self._run, name="gaming", daemon=True)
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
                log.exception("I couldn't tell whether a game is running")
                self.stopping.wait(300)
