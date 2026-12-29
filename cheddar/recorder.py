"""The last minute of a game or of Unity, with its sound, in memory only. When you ask, a part of it becomes a video. Otherwise it is thrown away.

ffmpeg writes a stream of small packets. They are put together to whole pictures here, kept for a minute, and cut where a picture begins that needs none
before it. So nothing is ever encoded twice, and what isn't asked for never reaches the disk.
"""

import logging
import threading
import time
import wave
from collections import deque, namedtuple
from dataclasses import replace

import numpy as np

from . import CheddarError, ffmpeg
from .loopback import RATE, Sound
from .store import GhostModeError

log = logging.getLogger("cheddar")

KEEP = 66               # seconds
MOST = 300 << 20        # bytes, whatever happens
AFTER = 120             # seconds that the last minute stays when the game isn't in front any more
FIRST = 10              # seconds until the first picture has to be there
DELAY = 0.03            # seconds from a picture on the screen until I have it, about
PACKET, CLOCK = 188, 90000

Picture = namedtuple("Picture", "take time whole data came")       # which recording, its time in it, does it need no other before it?, packets, when I got it


class Pictures:
    """Takes a stream of packets apart into pictures."""

    def __init__(self, take):
        self.take, self.rest, self.head = take, b"", {}     # head: the packets that say what is in the stream
        self.open, self.last = None, 0.0

    def feed(self, data, now):
        """The pictures that are complete now."""
        data = self.rest + data
        size = len(data) // PACKET * PACKET
        data, self.rest = data[:size], data[size:]
        if not size:
            return []
        heads, done, place = np.frombuffer(data, np.uint8).reshape(-1, PACKET)[:, :4], [], 0
        if (heads[:, 0] != 0x47).any():
            raise ValueError("this isn't a stream of packets")
        for n in np.flatnonzero(heads[:, 1] & 0x40).tolist():
            at = n * PACKET
            if self.open and at > place:
                self.open[3] += data[place:at]
            place = at + PACKET
            packet, number = data[at:place], (data[at + 1] & 0x1F) << 8 | data[at + 2]
            if number != 0x100:
                self.head[number] = packet
                continue
            if self.open:
                done.append(self._closed())
            begin = 4 + (1 + packet[4] if packet[3] & 0x20 else 0)
            whole = bool(packet[3] & 0x20 and packet[4] and packet[5] & 0x40)
            self.last = _time(packet, begin + 9) / CLOCK
            self.open = [self.last, whole, now, bytearray(packet)]
        if self.open and size > place:
            self.open[3] += data[place:]
        return done

    def _closed(self):
        at, whole, came, data = self.open
        return Picture(self.take, at, whole, bytes(data), came)


def _time(data, at):
    """The 33 bits of a time, which are spread over five bytes."""
    a, b, c, d, e = data[at:at + 5]
    return (a >> 1 & 7) << 30 | b << 22 | (c >> 1) << 15 | d << 7 | e >> 1


def _set_time(data, at, value):
    data[at:at + 5] = (data[at] & 0xF1 | (value >> 30 & 7) << 1, value >> 22 & 0xFF, value >> 14 & 0xFE | 1, value >> 7 & 0xFF, value << 1 & 0xFE | 1)


def moved(data, seconds):
    """A picture with other times in it."""
    data, by = bytearray(data), round(seconds * CLOCK)
    if data[3] & 0x20 and data[4] >= 7 and data[5] & 0x10:      # the clock of the stream
        clock = (int.from_bytes(data[6:10], "big") << 1 | data[10] >> 7) + by & 0x1FFFFFFFF
        data[6:11] = (clock >> 1).to_bytes(4, "big") + bytes([(clock & 1) << 7 | data[10] & 0x7F])
    begin = 4 + (1 + data[4] if data[3] & 0x20 else 0)
    for flag, at in ((0x80, begin + 9), (0x40, begin + 14)):
        if data[begin + 7] & flag:
            _set_time(data, at, _time(data, at) + by & 0x1FFFFFFFF)
    return bytes(data)


class Take:
    """One recording by ffmpeg, from its start until it ended for whatever reason."""

    def __init__(self, sight, way, fps):
        self.sight, self.way, self.step = sight, way, 1 / fps
        self.zero = None        # the moment, on my clock, at which its time was 0
        self.head = {}

    @property
    def alike(self):
        """What has to be the same for two of them to go into one video."""
        return self.sight.name, self.sight.path, self.way, self.sight.place.size


class Cut:
    """A part of what is kept: pictures of one or more takes, one after the other."""

    def __init__(self, pictures, sound):
        self.pictures, self.sight, self.parts = pictures, pictures[-1].take.sight, []
        length = 0.0
        for p in pictures:
            if not self.parts or self.parts[-1][0] is not p.take:
                self.parts.append([p.take, p.time, p.time, length])
            self.parts[-1][2] = p.time
            length = self.parts[-1][3] + p.time - self.parts[-1][1] + p.take.step
        self.seconds = length
        self.sound = None
        if sound:
            rows = [sound.cut(take.zero + first - DELAY, take.zero + last - DELAY + take.step) for take, first, last, _ in self.parts]
            rows = np.concatenate(rows)
            self.sound = rows if rows.any() else None

    @property
    def began(self):
        """When it begins, on my clock."""
        take, first, _, _ = self.parts[0]
        return take.zero + first

    def packets(self):
        """The stream again, with times that go on from one take to the next."""
        begins = {id(take): begin - first for take, first, _, begin in self.parts}
        head = self.pictures[0].take.head
        yield b"".join(head[n] for n in sorted(head))
        for p in self.pictures:
            yield moved(p.data, begins[id(p.take)])

    def save(self, tool, target):
        """Write it as a video that plays everywhere. Never leaves half of one."""
        part, spoken = target.with_name(target.stem + ".part.mp4"), target.with_name(target.stem + ".part.wav")
        try:
            more, way = [], ["-c:v", "copy"]
            if self.sound is not None:
                with wave.open(str(spoken), "wb") as out:
                    out.setnchannels(2)
                    out.setsampwidth(2)
                    out.setframerate(RATE)
                    out.writeframes(self.sound.tobytes())
                more, way = ["-i", str(spoken)], [*way, "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "160k"]
            tool.result(["-f", "mpegts", "-i", "pipe:0", *more, *way, "-movflags", "+faststart", "-f", "mp4", "-y", str(part)], self.packets())
            part.replace(target)
        finally:
            for left in (part, spoken):
                left.unlink(missing_ok=True)


class Recorder:
    """Keeps the last minute while a game is in front. `step(sight)` is called a few times a second with the Sight that is in front, or None.

    `ways(place)` are the ways to record that can be tried, `listen(sound)` begins to take in what the speakers play, or is None."""

    def __init__(self, store, tool, private=lambda program, title: False, ways=ffmpeg.ways, listen=None, clock=time.perf_counter):
        self.store, self.tool, self.private, self.ways, self.listen, self.clock = store, tool, private, ways, listen, clock
        self.lock = threading.Lock()            # around what is kept
        self.changing = threading.RLock()       # around starting and stopping
        self.pictures, self.size = deque(), 0
        self.sound, self.ears = Sound(KEEP + 5), None
        self.take = self.running = None         # what is being recorded now
        self.good = 0.0                         # up to when it is certain that nothing else was in front
        self.left = 0.0                         # when the game was in front last
        self.trouble = ""
        self._way, self._whose, self._tries, self._again, self._since = 0, None, 0, 0.0, 0.0      # number of the way that is tried, and for which program

    @property
    def on(self):
        return self.store.get_state("recording", False)

    @property
    def wanted(self):
        return self.on and self.tool.installed and not self.store.ghost

    @property
    def recording(self):
        return self.running is not None and self.take.zero is not None

    # -- keeping it going -----------------------------------------------------------------------------------------------------

    def step(self, sight, now=None):
        """`now`: the moment just before it was looked at what is in front."""
        with self.changing:
            self._step(sight, self.clock() if now is None else now)

    def _step(self, sight, now):
        if self.store.ghost or not self.on:
            self.forget()
            return
        if not self.wanted or sight and (not sight.place or self.private(sight.path, sight.title)):
            sight = None
        if self.running and not self._still(sight):
            self._end()
        if sight is None:
            self._tries, self._again = 0, 0.0
            if self.pictures and now - self.left > AFTER:
                self.forget()
            return
        self.left = now
        if self.running:
            self.good = now
            if not self.running.alive or self.take.zero is None and now - self._since > FIRST:
                self._failed(now)
            elif self.take.zero is not None and now - self._since > 20:
                self._tries = 0
        if not self.running and now >= self._again:
            self._begin(sight, now)

    def _still(self, sight):
        """Is what is recorded still what is in front? A small window of the same program in front of its big one doesn't change that."""
        if sight is None:
            return False
        a, b = self.take.sight, sight
        if a.path != b.path or a.process != b.process:
            return False
        p, q = a.place, b.place
        same = replace(p, bright=q.bright) == q
        within = a.window != b.window and (p.adapter, p.output) == (q.adapter, q.output) and p.left <= q.left and p.top <= q.top and p.left + p.size[0] >= q.left + q.size[0] and p.top + p.size[1] >= q.top + q.size[1]
        return same or within

    def _begin(self, sight, now):
        place = sight.place
        ways, whose = self.ways(place), (sight.path, sight.process, place.adapter)
        if self._way >= len(ways) or self._whose != whose:      # each game gets the best way again: the last one may only have been busy with something
            self._way, self._whose = 0, whose
        name, arguments = ways[self._way]
        known = next((p.take.sight.name for p in reversed(self.pictures) if p.take.sight.path == sight.path and p.take.sight.process == sight.process), "")
        self.take = take = Take(replace(sight, name=known or sight.name), name, 60 if place.fast else 30)
        pictures = Pictures(take)

        def heard(data, when):
            found = pictures.feed(data, when)
            if found and take is self.take:
                self._keep(take, pictures, found, when)
        self.good = self._since = now
        try:
            self.tool.folder.mkdir(parents=True, exist_ok=True)
            self.running = ffmpeg.Running(self.tool, arguments, heard, self.tool.folder / "last-start.txt", self.clock)
        except OSError as error:
            log.warning("ffmpeg doesn't start: %s", error)
            self.trouble, self._again = "The program that records doesn't start.", now + 60
            return
        if self.listen and self.store.get_state("recording sound", True):
            self.ears = self.listen(self.sound)

    def _keep(self, take, pictures, found, when):
        with self.lock:
            begin = min(p.came - p.time for p in found)
            if take.zero is None:
                take.head = dict(pictures.head)
                self.trouble = ""
                log.info("recording with %s", take.way)
            take.zero = begin if take.zero is None else min(take.zero, begin)
            self.pictures.extend(found)
            self.size += sum(len(p.data) for p in found)
            while self.pictures and (when - self.pictures[0].came > KEEP or self.size > MOST):
                self.size -= len(self.pictures.popleft().data)

    def _failed(self, now):
        """It ended by itself, or nothing comes. The way that worked before gets a few chances: a game that changes the resolution ends it too."""
        take, why = self.take, self.running.why()
        worked = take.zero is not None
        self._end()
        self._tries += 1
        if worked and self._tries < 4:
            self._again = now + (0 if self._tries == 1 else 1)
            return
        log.info("recording with %s doesn't work here: %s", take.way, why)
        self._way, self._tries = self._way + 1, 0
        if self._way >= len(self.ways(take.sight.place)):
            self.trouble, self._again = "I can't record this screen. I'll try again in a minute.", now + 60

    def _end(self):
        """Stop, and throw away what came after the last moment at which the right thing was in front."""
        running, ears, self.running, self.ears = self.running, self.ears, None, None
        if running:
            running.stop()
        if ears:
            ears.stop()
        with self.lock:
            while self.pictures and self.pictures[-1].came > self.good:
                self.size -= len(self.pictures.pop().data)
        self.sound.drop(self.good)

    def forget(self):
        """Stop, and keep nothing."""
        with self.changing:
            self._end()
            with self.lock:
                self.pictures.clear()
                self.size = 0
            self.sound.drop()

    stop = forget

    # -- taking a part of it ------------------------------------------------------------------------------------------------------

    @property
    def seconds(self):
        """How much there is of the game that was in front last."""
        with self.lock:
            rows = self._usable()
        return Cut(rows, None).seconds if rows else 0

    def _usable(self):
        """The pictures of the newest game that fit together. With the lock."""
        rows = [p for p in self.pictures if p.came <= self.good]
        return [p for p in rows if p.take.alike == rows[-1].take.alike] if rows else []

    def cut(self, seconds):
        """The last seconds as a Cut."""
        if self.store.ghost:
            raise GhostModeError
        with self.lock:
            rows = self._usable()
            first = next((n for n, p in enumerate(rows) if p.whole), len(rows))
            length, begin = 0.0, first
            for n in range(len(rows) - 1, first - 1, -1):
                same = n + 1 < len(rows) and rows[n + 1].take is rows[n].take
                length += min(rows[n + 1].time - rows[n].time, 1.0) if same else rows[n].take.step
                if rows[n].whole:
                    begin = n
                    if length >= seconds - 0.05:
                        break
            rows = rows[begin:]
        if not rows or length < 1:
            raise CheddarError("I've only just started recording." if self.running else "There is nothing to save.")
        return Cut(rows, self.sound)
