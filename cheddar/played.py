"""Which game is being played, since when, and when it was played last. Looked at only while something needs to know: the pictures for
"where was I", or the save keeper. A game is over when its program has ended, or when it wasn't in front for ten minutes.
"""

import time

from . import monitors, pc, text

GONE = 600          # seconds behind other windows until a game that still runs counts as over
KEPT = 100          # games in the history


def key_of(name):
    """The same game however it is written: "ELDEN RING™" and "Elden Ring"."""
    return "".join(c for c in text.bare(name) if c.isalnum())


class Played:
    """`sight`: an ingame.Sight. `front()`: (path, whole screen) of the program in front. `began(game, last)`: `last` is when it was played before."""

    def __init__(self, store, sight, front=pc.in_front, running=monitors.running, clock=time.time, began=lambda game, last: None):
        self.store, self.sight, self.front, self.running, self.clock, self.began = store, sight, front, running, clock, began
        self.now = None         # {"key", "name", "path", "process", "seen", "window"} of the game that is being played

    @property
    def history(self):
        """{key: {"name", "path", "at"}}: what was played, and when last."""
        return self.store.get_state("games played", {})

    def front_game(self):
        """The game in front right now, or None. It remembers nothing."""
        window = self.sight.game()
        found = window and self.front()
        if not found:
            return None
        name = monitors.called(found[0], window.title)
        return {"key": key_of(name), "name": name, "path": found[0], "process": window.process, "window": window} if key_of(name) else None

    def meant(self):
        """The game that somebody means: in front, or the one that is being played, or the one played last."""
        game = self.front_game() or self.now
        if game:
            return game
        rows = self.history
        if not rows:
            return None
        key = max(rows, key=lambda k: rows[k]["at"])
        return {"key": key, **rows[key]} if self.clock() - rows[key]["at"] < 3600 else None

    def tick(self):
        if self.store.ghost:
            self.now = None
            return None
        game, now = self.front_game(), self.clock()
        if self.now and (game and game["key"] != self.now["key"] or not game and (not self.running(self.now["process"]) or now - self.now["seen"] > GONE)):
            self._write(self.now, self.now["seen"])
            self.now = None
        if not game:
            return None
        if not self.now:
            last = self.history.get(game["key"], {}).get("at")
            self._write(game, now)
            self.now = {**game, "seen": now}
            self.began(self.now, last)
        self.now.update(seen=now, window=game["window"])
        return self.now

    def _write(self, game, at):
        rows = {**self.history, game["key"]: {"name": game["name"], "path": game["path"], "at": at}}
        self.store.set_state("games played", dict(sorted(rows.items(), key=lambda kv: -kv[1]["at"])[:KEPT]))
