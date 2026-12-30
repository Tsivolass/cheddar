"""The line to a phone: Cheddar's app on it, or its page in a browser. It stays open, so that the phone can ring at once.

Text messages say what happens, each a small JSON with "event". Bytes are sound: 16-bit mono at 16 kHz. `Lines` knows the phones,
and a `Ringing` is one call to them or from one of them. To `calls` it looks like the line to a friend's Cheddar.
"""

import base64
import hashlib
import json
import logging
import queue
import re
import secrets
import struct
import threading
import time
import weakref
from collections import deque

from . import CheddarError, text
from .link import clean

log = logging.getLogger("cheddar")

LONGEST = 64 << 10      # bytes in one message
ALIVE = 120             # seconds between two questions whether the phone is still there. Each wakes it up for a moment
GONE = 300              # seconds without an answer
SILENCE = 12            # the same during a call, in which both sides send something every few seconds
BACK = 20               # seconds in which a phone may come back after its connection broke off, and the call goes on
RING_FOR = 45           # a little more than `calls` waits
RATE = 16000
APPS = ("android", "iphone", "browser")
MOST = 12               # phones


class Socket:
    """The server's half of a WebSocket (RFC 6455), on a connection of the web page."""

    def __init__(self, handler):
        key = handler.headers.get("Sec-WebSocket-Key", "")
        if handler.headers.get("Upgrade", "").lower() != "websocket" or not re.fullmatch(r"[A-Za-z0-9+/]{22}==", key):
            raise CheddarError("This address is for Cheddar's app.")
        self.connection, self.incoming, self.lock = handler.connection, handler.rfile, threading.Lock()
        handler.close_connection = handler.answered = True
        self.connection.settimeout(GONE)
        accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        self.connection.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode())

    def send(self, message):
        """Text as text, bytes as bytes."""
        data = message.encode() if isinstance(message, str) else message
        self._frame(1 if isinstance(message, str) else 2, data)

    def _frame(self, kind, data):
        size = len(data)
        head = bytes([0x80 | kind]) + (bytes([size]) if size < 126 else struct.pack("!BH", 126, size) if size < 65536 else struct.pack("!BQ", 127, size))
        with self.lock:
            self.connection.sendall(head + data)

    def _read(self, count):
        data = self.incoming.read(count)
        if len(data) < count:
            raise ConnectionError("hung up")
        return data

    def receive(self):
        """The next message, str or bytes. An OSError when there won't be another one."""
        kind, whole = None, b""
        while True:
            first, second = self._read(2)
            code, size = first & 15, second & 127
            if first & 0x70 or not second & 0x80:
                raise ConnectionError("not a WebSocket")
            if size > 125:
                size = int.from_bytes(self._read(2 if size == 126 else 8), "big")
            if size + len(whole) > LONGEST:
                raise ConnectionError("too long")
            mask, data = self._read(4), self._read(size)
            data = (int.from_bytes(data, "big") ^ int.from_bytes((mask * (size // 4 + 1))[:size], "big")).to_bytes(size, "big")
            if code == 8:
                raise ConnectionError("hung up")
            if code == 9:
                self._frame(10, data[:125])
            elif code in (1, 2) and kind is None or code == 0 and kind is not None:
                kind, whole = kind or code, whole + data
                if first & 0x80:
                    return whole.decode("utf-8", "replace") if kind == 1 else whole
            elif code != 10:
                raise ConnectionError("not a WebSocket")

    def close(self):
        try:
            self.connection.shutdown(2)     # wakes up whoever is reading from it
        except OSError:
            pass


class Line:
    """One phone that is connected just now."""

    def __init__(self, socket, number, name, app):
        self.socket, self.id, self.name, self.app = socket, number, name, app
        self.call = None        # the Ringing it takes part in
        self.sounds, self.some = deque(maxlen=20), threading.Condition()        # on their way to it. If it can't keep up, the oldest go
        self.gone, self.stays = False, False      # `stays`: it can come back into its call

    def hear(self, sound):
        """Send it some sound. Returns at once, so that a slow phone never holds up a call."""
        with self.some:
            self.sounds.append(sound)
            self.some.notify()

    def pass_on(self):
        """The work of its own thread, until it is gone."""
        try:
            while not self.gone:
                with self.some:
                    if not self.sounds:
                        self.some.wait(1.0)
                    waiting = list(self.sounds)
                    self.sounds.clear()
                for sound in waiting:
                    self.socket.send(sound)
        except OSError:
            self.socket.close()

    def tell(self, event, **more):
        """False if it is gone."""
        try:
            self.socket.send(json.dumps({"event": event, **more}, ensure_ascii=False))
            return True
        except OSError:
            self.socket.close()
            return False


class Ringing:
    """A call with phones. Several may ring, and the first that answers has it. What `calls` needs from a line to a friend is here as well:
    `send(kind, data)`, `receive()`, `finish()` and `close()`."""

    all = weakref.WeakValueDictionary()     # by their id, for a phone that comes back

    def __init__(self, lines, name, words="", state="ringing"):
        """`state`: "ringing" if the phones are called, "calling" if one of them calls. Then "answered" and "talking"."""
        self.id, self.name, self.words, self.state = secrets.token_hex(8), name, words, state
        self.happened, self.lock, self.began = queue.Queue(maxsize=400), threading.RLock(), time.time()
        self.lines, self.line, self.over, self.said = [], None, False, ""       # `line`: the one that somebody talks on
        self.number, self.away = "", None       # the phone that has the call, and since when it isn't connected
        Ringing.all[self.id] = self
        for line in lines:
            self.join(line)

    def join(self, line, loud=False):
        """One more phone rings, such as one that was asleep and has connected just now. `loud`: also if its sound is off."""
        with self.lock:
            if self.over or line.call and not line.call.over or self.state != "ringing":
                return False
            line.call = self
            self.lines.append(line)
        if not line.tell("ring", id=self.id, name=self.name, words=self.words, loud=loud):
            self.left(line)
            return False
        return True

    # -- what comes from a phone ---------------------------------------------------------------------------------------------------

    def event(self, line, event):
        """Something was pressed on a phone."""
        with self.lock:
            if self.over:
                return
            if event == "answer" and self.state == "ringing":
                self.state, self.line, self.number = "answered", line, line.id
                others, self.lines = [n for n in self.lines if n is not line], [line]
                for other in others:
                    other.call = None
            elif event == "decline" and self.state == "ringing":
                others, self.lines = [n for n in self.lines if n is not line], [line]
                for other in others:
                    other.call = None
            elif event == "end":
                others = []
            else:
                return
        for other in others:
            other.tell("stop", id=self.id, text="Answered on another phone." if event == "answer" else "Declined on another phone.")
        self._put(b"E", {"event": event})
        if event != "answer":
            self.close()

    def sound(self, line, data):
        if line is self.line and self.state == "talking" and not len(data) % 2:
            self._put(b"A", data)

    def ping(self):
        self._put(b"E", {"event": "ping"})

    def left(self, line):
        """This phone's connection broke off. It may come back, but in the middle of a call the other side shouldn't wait for long."""
        with self.lock:
            if line not in self.lines:
                return
            self.lines.remove(line)
            if line.id != self.number or self.over:
                return
            self.line = None
            if line.stays:
                self.away = time.time()
        if line.stays:
            self.ping()     # so that `receive` knows
        else:
            self.end()

    def back(self, line):
        """The phone that has this call is connected again. True if the call goes on."""
        with self.lock:
            if self.over or line.id != self.number:
                return False
            for old in self.lines:
                old.call = None
            self.lines, self.away, line.call = [line], None, self
            if self.state != "calling":
                self.line = line
        if self.state == "calling":
            line.tell("calling", id=self.id, name=self.name)
        elif self.state == "talking":
            line.tell("talking", id=self.id)
        self.ping()
        return True

    def end(self):
        self._put(b"E", {"event": "end"})
        self.close()

    def _put(self, kind, data):
        try:
            self.happened.put_nowait((kind, data if isinstance(data, bytes) else json.dumps(data).encode()))
        except queue.Full:
            pass

    # -- the line, as `calls` sees it ------------------------------------------------------------------------------------------------

    def send(self, kind, data):
        if self.over:
            raise ConnectionError("hung up")
        if kind == b"A":
            line = self.line
            if line and self.state == "talking":
                line.hear(data)
        elif kind == b"E":
            event = json.loads(data).get("event")
            if event == "answer":
                self.answered()
            elif event == "decline":
                self.said = "Nobody can talk right now."
            elif event == "end" and self.state == "calling":
                self.said = "Nobody answered."
            elif event == "ping":
                for line in list(self.lines):
                    line.tell("ping")

    def answered(self):
        """Both sides are there: from now on sound goes through."""
        with self.lock:
            if self.state not in ("calling", "answered"):
                return
            self.state, self.line = "talking", self.line or (self.lines[0] if self.lines else None)
        if self.line:
            self.line.tell("talking", id=self.id)

    def receive(self):
        while True:
            talking, away = self.state == "talking", self.away
            wait = SILENCE if talking else self.began + RING_FOR - time.time()
            if away:
                wait = away + BACK - time.time() if talking else min(wait, away + BACK - time.time())
            try:
                kind, data = self.happened.get(timeout=max(0.1, wait))
                break
            except queue.Empty:
                if (self.state == "talking", self.away) != (talking, away):
                    continue
                waits = False
                for line in list(self.lines) if talking else ():
                    line.socket.close()     # whoever is just sending something to it would wait for minutes
                    self.left(line)
                    waits = waits or line.stays
                if not waits:
                    raise ConnectionError("silent") from None
        if kind is None:
            raise ConnectionError("hung up")
        return kind, data

    def skip(self):
        """Forget the sound that has come and wasn't listened to yet."""
        waiting = []
        while not self.happened.empty():
            waiting.append(self.happened.get_nowait())
        for kind, data in waiting:
            if kind != b"A":
                self._put(kind, data)

    def close(self, words=""):
        """The end for all of them. `words`: why, for the phone's screen."""
        with self.lock:
            if self.over:
                return
            self.over, lines, self.lines = True, self.lines, []
            words = words or self.said
        for line in lines:
            line.call = None
            line.tell("stop", id=self.id, text=words)
        while True:
            try:
                self.happened.put_nowait((None, b""))
                return
            except queue.Full:
                self.happened.get_nowait()

    finish = close


class Lines:
    """Every phone that has said hello once, and the lines to those that are there now.

    `dial(line, to)` is called when somebody on a phone calls: "home", "cheddar" or the id of a friend. `people()`: who they can call."""

    def __init__(self, store, dial, people=lambda: []):
        self.store, self.dial, self.people = store, dial, people
        self.lock, self.open = threading.RLock(), {}
        self.heard = {}             # event: function(line, what it said), for what isn't about calls
        self.arrived = lambda line: None    # told when a phone has connected
        self.ringing = None         # the Ringing that a phone which connects now takes part in
        self.stopped = threading.Event()

    # -- what is remembered of them --------------------------------------------------------------------------------------------------

    def known(self):
        """{id: {"name", "app", "since", "at"}}"""
        return self.store.get_state("handsets", {})

    def _keep(self, number, **row):
        with self.lock:
            rows = self.known()
            if number not in rows and len(rows) >= MOST:
                raise CheddarError("That's enough phones. Remove one on the Tools page first.")
            rows[number] = {"since": time.time(), **rows.get(number, {}), **row}
            self.store.set_state("handsets", rows)

    def rows(self):
        return [{"id": i, "name": r["name"], "app": r["app"], "here": i in self.open, "at": r["at"]} for i, r in self.known().items()]

    def rename(self, number, name):
        name = clean(name, 30).replace("\u2019", "'")
        if number not in self.known() or not name:
            raise CheddarError("I don't have that phone any more." if name else "That needs a name.")
        self._keep(number, name=name)
        line = self.open.get(number)
        if line:
            line.name = name
            line.tell("named", name=name)

    def remove(self, number):
        with self.lock:
            rows = self.known()
            rows.pop(number, None)
            self.store.set_state("handsets", rows)
            line = self.open.pop(number, None)
        if line:
            line.tell("removed")
            self._drop(line)

    def forget(self):
        for number in list(self.known()):
            self.remove(number)

    # -- lines -----------------------------------------------------------------------------------------------------------------------

    def start(self):
        threading.Thread(target=self._keep_alive, name="phones", daemon=True).start()

    def stop(self):
        self.stopped.set()
        for line in list(self.open.values()):
            line.socket.close()

    def _keep_alive(self):
        while not self.stopped.wait(ALIVE):
            for line in list(self.open.values()):
                line.tell("ping")

    def here(self, name=None):
        """The lines that are open now: of all phones, or of those with this name."""
        with self.lock:
            return [n for n in self.open.values() if name is None or text.same_exact(n.name, name)]

    def serve(self, handler):
        """Stays with one phone for as long as it is connected."""
        socket = Socket(handler)
        line = None
        try:
            line = self._hello(socket)
            if line:
                self._listen(line)
        except OSError as error:
            if line and line.call:
                log.warning("a phone's line ended during a call: %s %s", type(error).__name__, error)
        except CheddarError as error:
            Line(socket, "", "", "").tell("removed", text=str(error))
        finally:
            socket.close()
            if line:
                line.gone = True
                with self.lock:
                    if self.open.get(line.id) is line:
                        del self.open[line.id]
                if line.call:
                    line.call.left(line)

    @staticmethod
    def _drop(line):
        """End a line from here, and its call. On Windows, the thread that listens to it doesn't notice that."""
        line.gone = True
        line.socket.close()
        if line.call:
            line.call.left(line)

    def _hello(self, socket):
        said = _parsed(socket.receive())
        number, app = said.get("id"), said.get("app")
        if said.get("event") != "hello" or not isinstance(number, str) or not re.fullmatch(r"[0-9a-f]{16,32}", number) or app not in APPS:
            return None
        before = self.known().get(number)
        name = before["name"] if before else clean(said.get("name"), 30).replace("\u2019", "'") or "My phone"
        self._keep(number, name=name, app=app, at=time.time())
        line = Line(socket, number, name, app)
        line.stays = bool(said.get("stays"))
        with self.lock:
            old, self.open[number] = self.open.get(number), line
        threading.Thread(target=line.pass_on, name="phone", daemon=True).start()
        if old:                 # the phone went from Wi-Fi to the mobile network, and the old line hasn't noticed yet
            self._drop(old)
        line.tell("welcome", name=name, people=self.people())
        self.arrived(line)
        mine = said.get("call")
        went_on = False
        for call in list(Ringing.all.values()):
            if call.number == number and not call.over:
                if call.id == mine and call.back(line):
                    went_on = True
                else:           # it was hung up on the phone in the meantime
                    call.end()
        if isinstance(mine, str) and not went_on:
            line.tell("stop", id=mine[:40], text="The connection broke off.")
        call = self.ringing
        if call and not call.over:
            call.join(line)
        return line

    def _listen(self, line):
        while True:
            said = line.socket.receive()
            call = line.call
            if isinstance(said, bytes):
                if call:
                    call.sound(line, said)
                continue
            said = _parsed(said)
            event = said.get("event")
            if event == "dial" and isinstance(said.get("to"), str):
                if call and not call.over:
                    continue
                threading.Thread(target=self._dial, args=(line, said["to"][:80]), name="phone", daemon=True).start()
            elif event == "ping":
                if call:
                    call.ping()
            elif event in self.heard:
                self.heard[event](line, said)
            elif call and said.get("id") == call.id and event in ("answer", "decline", "end"):
                call.event(line, event)

    def _dial(self, line, to):
        try:
            self.dial(line, to)
        except CheddarError as error:
            if line.call:
                line.call.close(str(error))
            else:
                line.tell("stop", id="", text=str(error))
        except Exception:
            log.exception("a call from a phone broke off")
            if line.call:
                line.call.close("That didn't work.")

    def outgoing(self, line, name):
        """A call that this phone makes. It shows `name` and waits."""
        call = Ringing([], name, state="calling")
        with call.lock:
            call.lines, call.number, line.call = [line], line.id, call
        line.tell("calling", id=call.id, name=name)
        return call


def _parsed(message):
    try:
        found = json.loads(message) if isinstance(message, str) else {}
        return found if isinstance(found, dict) else {}
    except (ValueError, RecursionError):
        return {}
