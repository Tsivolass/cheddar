"""Homes with a Cheddar that are linked over real local sockets, for the tests of nearby and what belongs to it."""

import threading
import time
from types import SimpleNamespace

import numpy as np

from cheddar import nearby
from cheddar.actions import Hands
from cheddar.calls import Calls
from cheddar.pc import Computer
from cheddar.routines import Routines
from cheddar.tools import Kit
from cheddar.voice import RATE, Conversation

from test_calls import FakeSpeaker
from test_friends import Home


def soon(check, seconds=8):
    until = time.time() + seconds
    while time.time() < until:
        found = check()
        if found:
            return found
        time.sleep(0.01)
    raise AssertionError("it didn't happen")


class Ears:
    """Hears what a test says, a little late if the computer is slow."""

    def __init__(self):
        self.sentence, self.slow, self.when, self.print = "", 0, None, None

    def transcribe(self, samples):
        time.sleep(self.slow)
        return self.sentence

    def voiceprint(self, samples):
        return self.print

    def moment(self, samples):
        return self.when

    def reset(self):
        pass


class Desk(Computer):
    """A computer whose folders are in a test's folder, and that writes down what it opens."""

    def __init__(self, folder):
        super().__init__()
        self.root, self.opened = folder / "user", []
        for name in ("Downloads", "Desktop", "Documents"):
            (self.root / name).mkdir(parents=True)

    def _folder(self, name):
        return self.root / name

    def _hand_over(self, target):
        self.opened.append(target)

    def idle(self):
        return None         # not what the real computer says, on which this runs


class Neighbour(Home):
    """A home that has the parts of `nearby`."""

    def __init__(self, folder, later=0.0):
        super().__init__(folder)
        self.said, self.noted, self.alerts, self.shown, self.is_quiet, self.is_playing = [], [], [], [], False, False
        a = self.assistant
        self.desk = Desk(folder)
        a.hands = Hands(self.store, self.desk, self.friends)
        self.kit = Kit(lambda words, quiet=False: (self.noted if quiet else self.said).append(words), lambda words, page="": self.alerts.append(words), lambda: None,
                       self.shown.append, self.noted.append, lambda: self.is_quiet, lambda: self.is_playing)
        self.microphone = None
        a.calls = Calls(self.friends.link, None, lambda: self.microphone, self.kit.announce, speaker=FakeSpeaker, ghost=lambda: self.store.ghost)
        a.routines = Routines(a, None, self.kit.announce)
        self.clock = lambda: time.time() + later        # computers' clocks differ
        self.parts = nearby.add(a, self.kit)
        a.tools.together.clock = self.clock
        self.spoken = []
        self.conversation = Conversation(a, Ears(), self.spoken.append)

    def hears(self, sentence, began, ended, clear, slow=0.0, late=0.0):
        """`began` and `ended` in true time. On a thread of its own, like the real one."""
        def work():
            time.sleep(late)
            ears = self.conversation.ears
            ears.sentence, ears.slow, off = sentence, slow, self.clock() - time.time()
            ears.when = began + off, ended + off, clear
            self.conversation.hear(np.zeros(RATE, np.float32))
        t = threading.Thread(target=work, daemon=True)
        t.start()
        return t

    def close(self):
        for p in self.parts:
            p.stop()
        self.assistant.calls.stop()
        self.friends.stop()
        self.store.close()


def link(first, second, **switches):
    """They become friends, and both allow the same."""
    names = getattr(first, "name", "Tsiv"), getattr(second, "name", "Fame")
    second.friends.link.accept(first.friends.link.invite(names[0])["code"], names[1])
    if switches:
        first.friends.link.set_sharing(names[1], **switches)
        second.friends.link.set_sharing(names[0], **switches)


def friend(home):
    return home.friends.link.friends()[0]


def says(words):
    return SimpleNamespace(text=words, spoken=words, quit=False)
