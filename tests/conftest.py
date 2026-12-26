import os
import time

import cv2
import numpy as np
import pytest

from cheddar.commands import Assistant, Voice
from cheddar.detect import Detection
from cheddar.house import House
from cheddar.store import Store

os.environ["CHEDDAR_KEPT"] = str(os.getppid())      # `cheddar` runs right here, not in a process of its own


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "data")
    yield s
    s.close()


@pytest.fixture
def cheddar(store):
    return Assistant(store)


class FakeCamera:
    def __init__(self):
        self.frame, self.running = np.full((720, 1280, 3), 120, np.uint8), True

    is_browser, given, using = False, "0", None

    def start(self):
        self.running = True

    def stop(self):
        self.running = False

    def latest(self):
        return (self.frame if self.running else None), 1

    def wait(self, after, timeout):
        time.sleep(0.01)
        return self.latest()

    def status(self):
        return "working" if self.running and self.frame is not None else "unplugged"


class FakeDetector:
    """Returns whatever the test put in `.things`."""

    def __init__(self):
        self.things = []

    def quick(self, frame, minimum=0.15):
        return [Detection(*t) for t in self.things if t[1] >= minimum]

    def careful(self, frame, minimum=0.15, between=None):
        return self.quick(frame, minimum)


class FakeEmbedder:
    """Mean colour of the crop, so differently coloured patches look different."""

    def __call__(self, crops):
        v = np.stack([cv2.resize(c, (8, 8), interpolation=cv2.INTER_AREA).reshape(-1, 3).mean(0) - 119.0 for c in crops])
        return (v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-6)).astype(np.float32)


@pytest.fixture
def watcher(store):
    from cheddar.watcher import Watcher
    said = []
    w = Watcher(store, FakeCamera(), FakeDetector(), FakeEmbedder(), announce=said.append)
    w.said = said
    yield w
    w.stop()


@pytest.fixture
def seeing(store, watcher):
    """An assistant whose camera works; `.see(...)` runs enough looks to settle."""
    a = Assistant(store, House(store, [watcher]))
    a.watcher = watcher
    a.now = time.time() - 60

    def see(*things, looks=4, step=3.0):
        watcher.detector.things = list(things)
        for _ in range(looks):
            a.now += step
            watcher.look(watcher.camera.frame, careful=True, now=a.now)
    a.see = see
    return a


def voice(name="", tier="", seed=1):
    v = np.random.default_rng(seed).standard_normal(192).astype(np.float32)
    return Voice(v / np.linalg.norm(v), name, tier)
