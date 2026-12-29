"""What this computer plays, as it goes to the speakers, for the clips. Never the microphone: this asks Windows for the sound of the speakers only.

Everything has the time at which it was heard, on the same clock as `time.perf_counter`, so that it can be put under the picture.
"""

import ctypes
import logging
import threading
import time
from collections import deque

import numpy as np

from . import desktop

log = logging.getLogger("cheddar")

RATE = 48000                # of what comes out of `Sound.cut`
JOINED = 0.04               # seconds that a piece may be early or late and still belong to the one before
SECOND = 10_000_000         # Windows counts time in tenths of a microsecond
_PCM, _FLOAT = 1, 3


class Sound:
    """The last stretch of sound, in pieces without a gap: [begin, rate, [blocks]]. Two channels of 16 bits."""

    def __init__(self, seconds):
        self.seconds, self.pieces, self.lock = seconds, deque(), threading.Lock()

    def add(self, at, rate, block):
        """`block`: rows of (left, right). `at`: when its first row was heard."""
        if not len(block):
            return
        with self.lock:
            last = self.pieces[-1] if self.pieces else None
            if last and last[1] == rate and abs(last[0] + last[3] / rate - at) < JOINED and last[3] < rate * 10:
                last[2].append(block)
                last[3] += len(block)
            else:
                self.pieces.append([at, rate, [block], len(block)])
            while self.pieces and self.pieces[0][0] + self.pieces[0][3] / self.pieces[0][1] < at - self.seconds:
                self.pieces.popleft()

    def cut(self, begin, end):
        """Rows of (left, right) from one moment to another. Silence where there was nothing."""
        out = np.zeros((max(0, round((end - begin) * RATE)), 2), np.int16)
        with self.lock:
            pieces = [(at, rate, list(blocks)) for at, rate, blocks, _ in self.pieces]
        for at, rate, blocks in pieces:
            rows = np.concatenate(blocks)
            if at > end or at + len(rows) / rate < begin:
                continue
            if rate != RATE:
                where = np.arange(int(len(rows) * RATE / rate)) * rate / RATE
                rows = np.stack([np.interp(where, np.arange(len(rows)), rows[:, c]) for c in (0, 1)], 1).astype(np.int16)
            start = round((at - begin) * RATE)
            rows, start = rows[max(0, -start):], max(0, start)
            rows = rows[:len(out) - start]
            out[start:start + len(rows)] = rows
        return out

    def drop(self, after=None):
        """Forget all of it, or what was heard after a moment. Only whole seconds need to go, since nobody cuts there."""
        with self.lock:
            if after is None:
                self.pieces.clear()
            while self.pieces and self.pieces[-1][0] >= after:
                self.pieces.pop()


def rows_of(data, channels, kind, bits):
    """What Windows gives, as rows of (left, right) in 16 bits. None for a kind that I don't know."""
    if kind == _FLOAT and bits == 32:
        rows = np.frombuffer(data, "<f4").reshape(-1, channels)
    elif kind == _PCM and bits == 16:
        rows = np.frombuffer(data, "<i2").reshape(-1, channels).astype(np.float32) / 32768
    elif kind == _PCM and bits == 32:
        rows = np.frombuffer(data, "<i4").reshape(-1, channels).astype(np.float32) / 2147483648
    else:
        return None
    if channels == 1:
        both = np.repeat(rows, 2, 1)
    else:       # left, right, middle, bass, left behind, right behind, and left and right at the side
        both = rows[:, :2].copy()
        if channels >= 6:
            both += 0.7 * rows[:, 2:3]
            for c in range(4, channels):
                both[:, c % 2] += 0.5 * rows[:, c]
    return (np.nan_to_num(both).clip(-1, 1) * 32767).astype(np.int16)


class Loopback:
    """Listens to what the speakers play, until `stop()`. If there is nothing to listen to, `trouble` says so, and it goes on trying."""

    def __init__(self, sound):
        self.sound, self.trouble = sound, ""
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._run, name="loopback", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.thread.join(3)

    def _run(self):
        try:
            api = desktop._windows_functions()
            started = api.CoInitializeEx(None, 0) >= 0
        except Exception as error:
            self.trouble = f"no sound here: {error}"
            return
        while not self.stopping.is_set():
            try:
                self._listen(api)
            except Exception as error:      # a headset that was pulled out, for example
                if not self.trouble:
                    log.info("the sound of this computer can't be recorded just now: %s", error)
                self.trouble = str(error)
            self.stopping.wait(2)
        if started:
            uninitialize = ctypes.WinDLL("ole32").CoUninitialize
            uninitialize.restype, uninitialize.argtypes = None, []
            uninitialize()

    def _listen(self, api):
        """Until the speakers change, which is looked at every two seconds."""
        held = []

        def get(thing, number, *kinds_and_values):
            """Call a function whose last argument is where it puts another object."""
            kinds, values = [k for k, _ in kinds_and_values], [v for _, v in kinds_and_values]
            found = ctypes.c_void_p()
            _check(desktop._method(thing, number, *kinds, ctypes.POINTER(ctypes.c_void_p))(thing, *values, ctypes.byref(found)))
            held.append(found)
            return found
        try:
            speakers = ctypes.c_void_p()
            _check(api.CoCreateInstance(desktop._number("bcde0395-e52f-467c-8e3d-c4579291692e"), None, 23, desktop._number("a95664d2-9614-4f35-a746-de8db63617e6"), ctypes.byref(speakers)))
            held.append(speakers)
            device = get(speakers, 4, (ctypes.c_int, 0), (ctypes.c_int, 0))        # GetDefaultAudioEndpoint: what plays, for ordinary sound
            name = _name(device)
            client = get(device, 3, (ctypes.c_void_p, desktop._number("1cb9ad4c-dbfa-4c32-b178-c2f568a703b2")), (ctypes.c_uint32, 23), (ctypes.c_void_p, None))      # Activate
            shape = ctypes.c_void_p()
            _check(desktop._method(client, 8, ctypes.POINTER(ctypes.c_void_p))(client, ctypes.byref(shape)))       # GetMixFormat
            try:
                kind, channels, rate, _, size, bits, more = Shape.from_address(shape.value).values()
                if kind == 0xFFFE and more >= 22:
                    kind = ctypes.c_uint16.from_address(shape.value + 24).value     # the first part of the identity in WAVEFORMATEXTENSIBLE
                # Initialize: shared with everybody, a copy of what is played (0x20000), up to one second waiting
                _check(desktop._method(client, 3, ctypes.c_int, ctypes.c_uint32, ctypes.c_int64, ctypes.c_int64, ctypes.c_void_p, ctypes.c_void_p)(client, 0, 0x20000, SECOND, 0, shape, None))
            finally:
                free = ctypes.WinDLL("ole32").CoTaskMemFree
                free.restype, free.argtypes = None, [ctypes.c_void_p]
                free(shape)
            if rows_of(b"", channels, kind, bits) is None:
                raise OSError(f"sound of kind {kind} with {bits} bits")
            capture = get(client, 14, (ctypes.c_void_p, desktop._number("c8adbd64-e71e-48a0-a4de-185c395cd317")))      # GetService
            _check(desktop._method(client, 10)(client))      # Start
            try:
                self.trouble, looked = "", time.monotonic()
                while not self.stopping.wait(0.05):
                    self._take(capture, channels, rate, size, kind, bits)
                    if time.monotonic() - looked > 2:
                        looked = time.monotonic()
                        now = get(speakers, 4, (ctypes.c_int, 0), (ctypes.c_int, 0))
                        same = _name(now) == name
                        held.remove(now)
                        _release(now)
                        if not same:
                            return
            finally:
                desktop._method(client, 11)(client)
        finally:
            for thing in reversed(held):
                _release(thing)

    def _take(self, capture, channels, rate, size, kind, bits):
        """Everything that is waiting."""
        P = ctypes.POINTER
        while not self.stopping.is_set():
            data, count, flags, at = ctypes.c_void_p(), ctypes.c_uint32(), ctypes.c_uint32(), ctypes.c_uint64()
            # GetBuffer: 0 if there is something, a positive number if not
            if _check(desktop._method(capture, 3, P(ctypes.c_void_p), P(ctypes.c_uint32), P(ctypes.c_uint32), ctypes.c_void_p, P(ctypes.c_uint64))(
                    capture, ctypes.byref(data), ctypes.byref(count), ctypes.byref(flags), None, ctypes.byref(at))) or not count.value:
                return
            rows = np.zeros((count.value, 2), np.int16) if flags.value & 2 or not data else rows_of(ctypes.string_at(data.value, count.value * size), channels, kind, bits)
            _check(desktop._method(capture, 4, ctypes.c_uint32)(capture, count.value))        # ReleaseBuffer
            now, heard = time.perf_counter(), at.value / SECOND
            self.sound.add(heard if not flags.value & 4 and -0.1 < now - heard < 3 else now - count.value / rate, rate, rows)


class Shape(ctypes.Structure):          # WAVEFORMATEX, without gaps between the numbers
    _pack_ = 1
    _fields_ = [("kind", ctypes.c_uint16), ("channels", ctypes.c_uint16), ("rate", ctypes.c_uint32), ("speed", ctypes.c_uint32), ("size", ctypes.c_uint16), ("bits", ctypes.c_uint16), ("more", ctypes.c_uint16)]

    def values(self):
        return [getattr(self, name) for name, _ in self._fields_]


def _name(device):
    """The identity of a device, to see whether it is still the same."""
    words = ctypes.c_void_p()
    _check(desktop._method(device, 5, ctypes.POINTER(ctypes.c_void_p))(device, ctypes.byref(words)))
    try:
        return ctypes.wstring_at(words.value)
    finally:
        free = ctypes.WinDLL("ole32").CoTaskMemFree
        free.restype, free.argtypes = None, [ctypes.c_void_p]
        free(words)


def _check(result):
    if result < 0:
        raise OSError(f"Windows answered {result & 0xFFFFFFFF:#x}")
    return result


def _release(thing):
    desktop._method(thing, 2)(thing)
