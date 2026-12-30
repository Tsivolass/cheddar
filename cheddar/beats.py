"""Where the beats of a piece of music are: how fast it is and where the first one falls, with numpy only.

First the "onsets": how much new sound starts in each small step of time, from how the spectrum grows. Their likeness to themselves a while later
says how fast the music is. Then the comb of beats that falls on the most onsets says exactly how far apart they are and where they begin.
"""

import numpy as np

from . import CheddarError

RATE = 22050
HOP, WINDOW = 128, 1024
LATE = 0.14 * WINDOW / RATE     # the onsets show a sound this much before it starts (measured with clicks)
SLOWEST, FASTEST = 60, 200      # beats a minute
LONGEST = 5 * 60                # seconds of a song that are looked through


def onsets(samples):
    """How much starts at each step of `HOP` samples."""
    padded = np.r_[np.zeros(WINDOW), samples[:LONGEST * RATE], np.zeros(WINDOW)].astype(np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(padded, WINDOW)[::HOP]
    window, before, out = np.hanning(WINDOW).astype(np.float32), None, []
    for start in range(0, len(frames), 2048):       # in pieces, or a long song takes all the memory
        spectrum = np.log1p(100 * np.abs(np.fft.rfft(frames[start:start + 2048] * window, axis=1))).astype(np.float32)
        out.append(np.maximum(0, np.diff(spectrum, axis=0, prepend=spectrum[:1] if before is None else before)).sum(axis=1))
        before = spectrum[-1:]
    return np.concatenate(out)


def find(samples):
    """(seconds between two beats, seconds of the first one) of mono sound at `RATE`."""
    env = onsets(samples)
    if len(samples) < 3 * RATE or env.max() <= 0:
        raise CheddarError("I can't hear a beat in that music.")
    env = np.maximum(0, env - np.convolve(env, np.ones(65) / 65, "same"))
    step = HOP / RATE
    size = 1 << int(np.ceil(np.log2(2 * len(env))))
    likeness = np.fft.irfft(np.abs(np.fft.rfft(env - env.mean(), size)) ** 2)[:len(env)]
    lags = np.arange(int(60 / FASTEST / step), min(int(60 / SLOWEST / step) + 1, len(env) // 2))
    usual = np.exp(-0.5 * (np.log2(60 / (lags * step) / 120) / 0.9) ** 2)       # of two that fit, the one nearer to 120
    wider = np.maximum.reduce([likeness[lags - 1], likeness[lags], likeness[lags + 1]])
    rough = lags[int(np.argmax(wider * usual))] * step
    times = np.arange(len(env)) * step
    best = (-1.0, rough, 0.0)
    for period in rough * np.linspace(0.98, 1.02, 161):
        phases = np.arange(0, period, step)
        beats = phases[:, None] + np.arange(int(times[-1] / period)) * period
        score = np.interp(beats, times, env).mean(axis=1)
        n = int(np.argmax(score))
        if score[n] > best[0]:
            best = (float(score[n]), float(period), float(phases[n]))
    _, period, phase = best
    return period, (phase - LATE) % period


def loud(samples, period, first):
    """How loud each beat is, from the first one on."""
    size = period * RATE
    edges = np.arange(first * RATE, len(samples) - size / 2, size).astype(int)
    return np.array([float(np.sqrt(np.mean(samples[a:a + int(size)].astype(np.float64) ** 2))) for a in edges])
