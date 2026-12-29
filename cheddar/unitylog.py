"""What a Unity game writes down while it runs: errors, warnings, and the lines of my small script for play tests. From the editor's log or the game's own."""

import os
import re
import time
from collections import deque, namedtuple
from pathlib import Path

from . import monitors, pc, unity

Line = namedtuple("Line", "at kind words where")        # kind: error, warning or cheddar. where: "Door, line 12" or ""
OURS = re.compile(r"^\[cheddar\] (scene|at|died|event)\b ?(.*)$")
RECENT = 10 * 60            # seconds that lines are kept


def player_log(path):
    """The log of a game that was built with Unity, if I can tell where it is."""
    data = monitors.built_with_unity(path)
    made = data and monitors.maker(data)
    if not made:
        return None
    if pc.WINDOWS:
        root = Path(os.environ.get("USERPROFILE") or Path.home()) / "AppData/LocalLow"
    else:
        root = Path.home() / ("Library/Logs" if pc.MAC else ".config/unity3d")
    safe = [re.sub(r'[<>:"/\\|?*]', "_", part) for part in made]
    return root.joinpath(*safe, "Player.log") if not {".", ".."} & set(safe) else None


class Log:
    """Follows one log file. It begins with what is new: what was there before belongs to another time."""

    def __init__(self, file, clock=time.time, whole=False):
        self.file, self.clock = Path(file), clock
        self.place, self.rest = 0 if whole else self._size(), ""
        self.lines, self.block = deque(maxlen=2000), []

    def _size(self):
        try:
            return self.file.stat().st_size
        except OSError:
            return 0

    def read(self):
        """Takes in what is new and returns that."""
        size = self._size()
        if size < self.place:       # the game was started again
            self.place, self.rest, self.block = 0, "", []
        fresh = []
        if size > self.place:
            try:
                with open(self.file, "rb") as f:
                    f.seek(self.place)
                    data = f.read(4_000_000)
            except OSError:
                return []
            self.place += len(data)
            lines = (self.rest + data.decode("utf-8", "replace")).split("\n")
            self.rest = lines.pop()[-20_000:]
            for line in lines:
                fresh += self._line(line.strip("\r"))
        now = self.clock()
        self.lines.extend(fresh)
        while self.lines and now - self.lines[0].at > RECENT:
            self.lines.popleft()
        return fresh

    def _line(self, line):
        """The Lines that are complete with this one. A message stands above the names of the functions that led to it, and an empty line ends it."""
        ours, compiler = OURS.match(line), unity.COMPILER.match(line)
        if ours:
            return [*self._ended(), Line(self.clock(), "cheddar", line[len("[cheddar] "):].strip()[:200], "")]
        if compiler:
            return [*self._ended(), Line(self.clock(), "error", f"{compiler[3]}: {compiler[4]}"[:300], _where(compiler[1], compiler[2]))]
        if not line.strip():
            return self._ended()
        if unity.EXCEPTION.match(line):
            out, self.block = self._ended(), [line]
            return out
        self.block = [*self.block[:1], *self.block[1:][-60:], line]
        return []

    def _ended(self):
        block, self.block = self.block, []
        return self._meaning(block)

    def _meaning(self, block):
        if not block:
            return []
        trace = "\n".join(block[1:])
        kind = "error" if unity.EXCEPTION.match(block[0]) or re.search(r"UnityEngine\.Debug:Log(?:Error|Exception|Assertion)", trace) else "warning" if "UnityEngine.Debug:LogWarning" in trace else ""
        if not kind:
            return []
        names = next((n for n, line in enumerate(block) if n and line.startswith("UnityEngine.")), 1)       # above them can be messages without any
        words = block[0] if unity.EXCEPTION.match(block[0]) else block[names - 1]
        place = unity.AT.search(trace)
        return [Line(self.clock(), kind, words.strip()[:300], _where(place[1] or place[3], place[2] or place[4]) if place else "")]

    def troubles(self, since=0.0):
        """[{"kind", "words", "where", "times"}] of the errors and warnings, each once, errors first."""
        found = {}
        for line in [*self.lines, *self._meaning(self.block)]:      # the last one may not have ended yet
            if line.kind != "cheddar" and line.at >= since:
                row = found.setdefault((line.kind, line.words, line.where), {"kind": line.kind, "words": line.words, "where": line.where, "times": 0})
                row["times"] += 1
        return sorted(found.values(), key=lambda r: r["kind"] != "error")


def _where(file, line):
    return f"{Path(file.replace(chr(92), '/')).stem}, line {line}"


def before(file, most=200_000):
    """The errors at the end of a log that nobody followed."""
    log = Log(file, whole=True)
    log.place = max(0, log._size() - most)
    log.read()
    return log.troubles()
