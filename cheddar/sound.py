"""Sound for calls: takes the friend's voice out of what the microphone hears, evens out how loud it is, and plays what arrives.

Both people talk through open speakers, so without the first of these everybody would hear themselves a moment later. It learns how
the room turns what is played into what the microphone picks up, takes that away, and turns down what is left over.
"""

import threading
from collections import deque

import numpy as np

RATE = 16000
STEP = 256              # samples worked on at a time, 16 ms
PARTS = 32              # how many of those an echo may take, about half a second with all delays
QUIET = 1e-4            # power below which there is nothing worth learning from


class Echo:
    """`clean(heard, played)`: what the microphone heard, without what the speaker played. Both 16 kHz and in step with each other:
    the echo of a sample in `played` arrives in `heard` at the same place or up to half a second later. Any number of samples goes in;
    what comes out is as long, and two steps late."""

    def __init__(self):
        bins = STEP + 1
        self.learned = np.zeros((PARTS, bins), np.complex64)        # the room, from played to heard
        self.unsure = np.full((PARTS, bins), 0.05, np.float32)      # how far off each of those may be
        self.past = np.zeros((PARTS, bins), np.complex64)           # what was played, newest first
        self.other = np.full(bins, 1e-3, np.float32)                # everything in the microphone that isn't echo
        self.before, self.input = np.zeros(STEP, np.float32), np.zeros((2, 0), np.float32)
        self.output = np.zeros(STEP, np.float32)
        self.window = np.sqrt(np.hanning(2 * STEP + 1)[:-1]).astype(np.float32)
        self.last, self.last_echo, self.tail = (np.zeros(STEP, np.float32) for _ in range(3))
        self.gain = np.ones(bins, np.float32)
        self.left = np.full(bins, 0.3, np.float32)                  # how much of the guessed echo is still there afterwards
        self.loud = 0.0
        self.sure, self.through, self.silent, self.duck = False, 1.0, 0, 1.0

    def clean(self, heard, played):
        self.input = np.concatenate([self.input, np.stack([heard, played]).astype(np.float32)], 1)
        out = [self.output]
        while self.input.shape[1] >= STEP:
            out.append(self._step(self.input[0, :STEP], self.input[1, :STEP]))
            self.input = self.input[:, STEP:]
        out = np.concatenate(out)
        self.output = out[len(heard):]
        return out[:len(heard)]

    def _step(self, heard, played):
        self.past = np.roll(self.past, 1, 0)
        self.past[0] = np.fft.rfft(np.concatenate([self.before, played]))
        self.before = played.copy()
        self.loud = max(float(np.mean(played ** 2)), self.loud * 0.93)
        echo = np.fft.irfft((self.learned * self.past).sum(0))[STEP:].astype(np.float32)
        rest = heard - echo
        if self.loud > QUIET * 0.1:
            self._learn(rest)
        if np.mean(rest ** 2) > 2 * np.mean(heard ** 2) + 1e-9:     # what I learned makes it worse: the room or the volume changed
            self.unsure = np.maximum(self.unsure, 0.02)
            rest, echo = heard.copy(), np.zeros(STEP, np.float32)
        self._judge(float(np.mean(heard ** 2)), float(np.mean(rest ** 2)))
        return self._quieten(rest, echo) * self._ducked()

    def _judge(self, heard, rest):
        """Do I know the room yet? Or is there no echo at all, because of headphones?"""
        if self.loud > QUIET:
            self.through += 0.05 * (min(1.0, rest / (heard + 1e-9)) - self.through)
            self.silent = self.silent + 1 if heard < 0.001 * self.loud else 0
            self.sure = self.sure or self.through < 0.15 or self.silent > 60

    def _ducked(self):
        """Until then, only one side is heard at a time."""
        before, self.duck = self.duck, 0.04 if not self.sure and self.loud > QUIET else 1.0
        return np.linspace(before, self.duck, STEP, dtype=np.float32)

    def _learn(self, rest):
        """Adjust what I know of the room (a Kalman filter for each frequency). When somebody here is talking as well, `other` grows,
        so it learns less from that moment."""
        wrong = np.fft.rfft(np.concatenate([np.zeros(STEP, np.float32), rest]))
        self.other = 0.8 * self.other + 0.2 * np.abs(wrong) ** 2
        size = np.abs(self.past) ** 2
        step = self.unsure / ((size * self.unsure).sum(0) + 2 * self.other + 1e-6)
        change = np.fft.irfft(step * np.conj(self.past) * wrong)
        change[:, STEP:] = 0                                        # an echo can't come before its sound
        self.learned = (self.learned + np.fft.rfft(change)).astype(np.complex64)
        self.unsure = (0.9995 * (1 - 0.5 * step * size) * self.unsure + 0.0005 * np.abs(self.learned) ** 2 + 1e-9).astype(np.float32)

    def _quieten(self, rest, echo):
        """Turn down the parts of the sound in which what is left is mostly echo."""
        now = np.fft.rfft(np.concatenate([self.last, rest]) * self.window)
        guess = np.abs(np.fft.rfft(np.concatenate([self.last_echo, echo]) * self.window)) ** 2
        self.last, self.last_echo = rest.copy(), echo.copy()
        size = np.abs(now) ** 2
        if guess.sum() > 3 * size.sum():        # hardly anything but echo: see how much of it gets through
            self.left = 0.95 * self.left + 0.05 * np.clip(size / (guess + 1e-9), 0.003, 1.0)
        remains = guess * np.maximum(self.left, 0.02) * 4 + (self.loud > QUIET) * 1e-7
        wanted = np.clip(1 - remains / (size + 1e-9), 0.03, 1.0)
        self.gain = np.where(wanted < self.gain, 0.4 * self.gain + 0.6 * wanted, 0.7 * self.gain + 0.3 * wanted)
        sound = np.fft.irfft(now * self.gain) * self.window
        out = self.tail + sound[:STEP]
        self.tail = sound[STEP:]
        return out.astype(np.float32)


class Level:
    """Makes a quiet microphone loud enough and a loud one bearable, without turning up the noise between words."""

    def __init__(self, wanted=0.12, most=16.0):
        self.wanted, self.most, self.gain, self.noise = wanted, most, 2.0, 1e-3

    def __call__(self, sound):
        if not len(sound):
            return sound
        loud, before = float(np.sqrt(np.mean(sound ** 2))), self.gain
        self.noise = min(loud, self.noise * 1.02) if loud < self.noise * 4 else self.noise * 1.005
        self.noise = max(self.noise, 1e-5)
        if loud > 4 * self.noise and loud > 5e-4:
            aim = min(self.most, max(0.2, self.wanted / loud))
            self.gain += (aim - self.gain) * (0.5 if aim < self.gain else 0.08)
        ramp = np.linspace(before, self.gain, len(sound), dtype=np.float32)
        return np.tanh(sound * ramp)


class Playing:
    """What arrives from a friend, on its way to the speaker. It smooths out that it arrives in fits and starts.
    `take(n)` is called by the speaker, `add(sound)` by the network, `heard_by_all(n)` by the microphone's side."""

    START, MOST = 0.08, 0.45    # seconds kept in store

    def __init__(self, rate):
        self.rate, self.lock = rate, threading.Lock()
        self.waiting, self.count, self.flowing = deque(), 0, False
        self.played, self.played_count = deque(), 0
        self.volume, self.aside = 1.0, np.zeros(0, np.float32)

    def mix(self, sound):
        """Play this as well, along with the friend's voice."""
        with self.lock:
            self.aside = np.concatenate([self.aside, sound])

    def add(self, sound):
        with self.lock:
            self.waiting.append(sound)
            self.count += len(sound)
            while self.count > self.MOST * self.rate and len(self.waiting) > 1:     # fallen behind: skip, or it stays behind
                self.count -= len(self.waiting.popleft())

    def take(self, n):
        out = np.zeros(n, np.float32)
        with self.lock:
            if not self.flowing and self.count >= self.START * self.rate:
                self.flowing = True
            at = 0
            while self.flowing and at < n and self.waiting:
                piece = self.waiting.popleft()
                used = piece[:n - at]
                out[at:at + len(used)] = used
                at += len(used)
                if len(used) < len(piece):
                    self.waiting.appendleft(piece[len(used):])
            self.count -= at
            if at < n:
                self.flowing = False
            out *= self.volume
            mine, self.aside = self.aside[:n], self.aside[n:]
            out[:len(mine)] += mine
            self.played.append(out.copy())
            self.played_count += n
            while self.played_count > 2 * self.rate:
                self.played_count -= len(self.played.popleft())
        return out

    def just_played(self):
        """Everything played since the last time this was asked."""
        with self.lock:
            out, self.played_count = np.concatenate([*self.played, np.zeros(0, np.float32)]), 0
            self.played.clear()
        return out


class InStep:
    """Hands out what was played in pieces as long as what was heard, so that `Echo` can compare them."""

    def __init__(self):
        self.store = np.zeros(0, np.float32)

    def __call__(self, played, n):
        self.store = np.concatenate([self.store, played])
        if len(self.store) > n + RATE // 4:         # the two sound cards don't keep the same time
            self.store = self.store[-(n + RATE // 10):]
        out, self.store = self.store[:n], self.store[n:]
        return np.concatenate([out, np.zeros(n - len(out), np.float32)])


def tones(notes, rate=RATE, each=0.22, loud=0.12):
    """A few soft notes, for ringing. Each is a frequency, or 0 for silence."""
    t = np.arange(int(each * rate)) / rate
    shape = np.minimum(1, t / 0.01) * np.exp(-t * 7)
    return np.concatenate([(np.sin(2 * np.pi * f * t) + 0.35 * np.sin(4 * np.pi * f * t)) * shape * loud if f else 0 * t for f in notes]).astype(np.float32)


RING = (659, 880, 659, 880)         # somebody calls you
WAIT = (440, 0, 0, 0)               # you are calling somebody
BYE = (660, 440)
