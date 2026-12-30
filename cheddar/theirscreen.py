"""What a friend shows from their screen, to be seen on my page. See `myscreen`.

Everything that arrives is checked before it is opened, and kept only while it is shown. It is never written to disk.
"""

import json
import logging
import threading
import time
from dataclasses import dataclass, field

import numpy as np

from . import screenwire
from .agreement import ask_here
from .camera import encode_jpeg
from .link import clean

log = logging.getLogger("cheddar")

LONGEST = 2 * 3600.0 + 60
WAIT = 5.0              # seconds that the page's request for the next picture is held
STATES = ("", "minimised", "hidden")


@dataclass
class View:
    id: str
    friend: dict
    kind: str
    began: float
    yes: object = None
    no: object = None
    waiting: object = None          # the question in a.pending
    title: str = ""
    phase: str = "asked"            # then "yes", "live"
    state: str = ""
    canvas: object = None
    number: int = 0
    jpeg: tuple = (0, b"")
    wire: object = None
    news: threading.Condition = field(default_factory=threading.Condition)
    over: threading.Event = field(default_factory=threading.Event)


class TheirScreen:
    def __init__(self, a, kit, clock=time.monotonic):
        self.a, self.kit, self.clock = a, kit, clock
        self.lock = threading.RLock()
        self.view = None

    # -- the question -----------------------------------------------------------------------------------------------------------

    def asked(self, friend, what):
        """A friend wants to show something. On a thread of the link."""
        name, code, kind = friend["name"], what.get("id"), "screen" if what.get("kind") == "screen" else "window"
        with self.lock:
            old = self.view
            if self.a.store.ghost or old and (old.phase == "live" or self.clock() - old.began < 80):
                return "busy", {}
            if old:
                self.end(old, tell=False)       # theirs never came
            v = View(code, friend, kind, self.clock())

            def yes():
                with self.lock:
                    if self.view is not v or v.over.is_set() or v.phase != "asked":
                        return "That's no longer going on."
                    v.phase = "yes"
                self._tell(v, "yes")
                self.kit.show("tools#screen")
                return "Okay."

            def no():
                self.end(v, tell=False)
                self._tell(v, "no")
                return "Okay."
            v.yes, v.no = yes, no
            self.view = v
        question = f"{name} wants to show you a {kind}. Say yes or no."
        v.waiting = ask_here(self.a, self.kit, name, question, yes, no)
        if not v.waiting:
            self.end(v, tell=False)
            return "busy", {}
        self.kit.alert(question, "tools#screen")
        return "answered", {}

    def answer(self, yes):
        """The same from the page."""
        v = self.view
        if not v or v.phase != "asked":
            return None
        if self.a.pending is v.waiting:
            self.a.pending = None
        return v.yes() if yes else v.no()

    def _tell(self, v, step):
        def work():
            try:
                self.a.friends.link.near(v.friend["id"], {"do": "screen", "step": step, "id": v.id})
            except Exception as error:      # they notice by themselves
                log.debug("couldn't answer about a screen: %s", error)
        threading.Thread(target=work, name="screen", daemon=True).start()

    # -- looking ---------------------------------------------------------------------------------------------------------------------

    def coming(self, friend, what):
        """The connection for the pictures."""
        v = self.view
        if not v or v.id != what.get("id") or v.friend["id"] != friend["id"] or v.phase != "yes":
            return "failed", {}
        v.phase, v.title = "live", clean(what.get("title"), 120)
        return "go on", {}, lambda wire: self._take(v, wire)

    def _take(self, v, wire):
        v.wire, frame, rectangles = wire, 0, 0
        name = v.friend["name"]
        try:
            while not v.over.is_set():
                kind, data = wire.receive()
                if self.a.store.ghost or not self._allowed(v) or self.clock() - v.began > LONGEST:
                    break
                if kind == b"P":
                    rectangles += 1
                    with v.news:
                        if v.canvas is not None and rectangles <= 1000:
                            screenwire.paint(v.canvas, data)
                    continue
                try:
                    what = json.loads(data)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(what, dict):
                    continue
                if "f" in what:
                    size = screenwire.size_of(what.get("w"), what.get("h"))
                    frame, rectangles = what["f"] if size else 0, 0
                    with v.news:
                        if size and (v.canvas is None or v.canvas.shape[1::-1] != size):
                            v.canvas = np.zeros((size[1], size[0], 3), np.uint8)
                elif "done" in what and what["done"] == frame and v.canvas is not None:
                    with v.news:
                        v.number += 1
                        v.news.notify_all()
                    wire.send(b"E", json.dumps({"got": frame}).encode())
                elif what.get("state") in STATES:
                    v.state = what["state"]
                    with v.news:
                        v.news.notify_all()
                elif "ping" in what:
                    wire.send(b"E", b'{"pong": 1}')
                elif "end" in what:
                    self.end(v, f"{name} stopped showing.", tell=False)
            self.end(v)
        except OSError:
            self.end(v, f"I lost {name}'s Cheddar.", tell=False)
        except Exception:
            log.exception("a friend's screen broke off")
            self.end(v)
        self._hear_out(wire)

    @staticmethod
    def _hear_out(wire):
        """Closed while something of theirs is on its way, their side would take it for a broken line."""
        until = time.monotonic() + 3
        try:
            wire.connection.settimeout(1)
            while time.monotonic() < until and wire.connection.recv(64 << 10):
                pass
        except OSError:
            pass

    def _allowed(self, v):
        return any(f["id"] == v.friend["id"] and f["share"]["together"] for f in self.a.friends.link.friends())

    def point(self, x, y):
        """Show them where, on their own screen."""
        v = self.view
        if v and v.phase == "live" and v.wire and not v.state:
            try:
                v.wire.send(b"E", json.dumps({"point": [x, y]}).encode())
                return True
            except OSError:
                pass
        return False

    def end(self, v=None, words=None, tell=True):
        with self.lock:
            v = v or self.view
            if v is None or v.over.is_set():
                return None
            v.over.set()
            if self.view is v:
                self.view = None
        with v.news:
            v.canvas, v.jpeg = None, (0, b"")
            v.news.notify_all()
        if v.waiting and self.a.pending is v.waiting:
            self.a.pending = None
        if tell and v.wire:
            try:
                v.wire.send(b"E", b'{"end": 1}')
            except OSError:
                pass
        if words:
            self.kit.announce(words, quiet=self.kit.quiet() or self.kit.playing())
        return v

    def start(self):
        pass        # nothing runs until a friend shows something

    def stop(self):
        self.end()

    # -- for the page -------------------------------------------------------------------------------------------------------------------

    def shown(self):
        v = self.view
        return v and {"id": v.id, "name": v.friend["name"], "kind": v.kind, "title": v.title, "phase": v.phase, "state": v.state}

    def picture(self, after):
        """(number, jpeg) once there is one that isn't `after`, or (after, b"")."""
        v = self.view
        if not v:
            return after, b""
        with v.news:
            v.news.wait_for(lambda: v.over.is_set() or v.canvas is not None and v.number not in (0, after), WAIT)
            if v.over.is_set() or v.canvas is None or v.number in (0, after):
                return after, b""
            if v.jpeg[0] != v.number:
                v.jpeg = v.number, encode_jpeg(v.canvas, 85)
            return v.jpeg
