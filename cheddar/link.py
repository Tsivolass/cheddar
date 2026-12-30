"""Two Cheddars in two homes answering each other's questions, over Tailscale.

This listens apart from the web page, only on this computer's Tailscale address, and understands three questions:
who is home, where is a thing, and are you there. Apart from those, one Cheddar can learn from another what things look
like (`training` decides what that holds), can ask it to do one action from the fixed list in `actions`, such as opening
a program, and can call it (`calls`). Whatever else two Cheddars have to tell each other goes through `near`, for the `parts` that
put themselves on the list (see `nearby`). Nothing is shared and nothing can be done until the owner switches it on for that friend.

Tailscale already encrypts the traffic and proves which computer an address belongs to. On top of that every message
is signed, so another computer on the same Tailscale network can neither ask nor answer:

* An invitation code holds an address and 128 random bits. It works once, for 15 minutes, and is never written to disk.
* Pairing mixes the code with fresh random numbers from both sides into a lasting secret. The code alone, found in the
  chat later, does not lead to that secret.
* A signature covers the method, path, sender, time, a one-time number and the content. A reply's signature also covers
  the request's signature, so it cannot be used to answer anything else.

What a friend's Cheddar sends is data to show or say. Never pass it to `Assistant.handle` or treat it as instructions. The one
exception is an action that `actions.clean` accepts, and only if the switch for its kind is on.
"""

import base64
import errno
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import os
import re
import secrets
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import CheddarError, text

PORT = 8765
INVITE_SECONDS = 15 * 60
CLOCK_TOLERANCE = 5 * 60
RETRY_SECONDS = 30          # how often to look for Tailscale, and to check it is still there
POLL_SECONDS = 0.2          # how long stopping can take
TIMEOUT = 5                 # seconds for a whole question or a whole request, however slowly it trickles
MAX_BODY = 4 << 10
MAX_MESSAGE = 16 << 10      # with headers
MAX_CONNECTIONS = 16
MAX_LOG = 100
BAD_PER_MINUTE = 10         # unsigned or wrongly signed messages, for each address
QUESTIONS_PER_MINUTE = 30   # for each friend
LESSONS_PER_MINUTE = 120
NEAR_PER_MINUTE = 240
LESSON_TIMEOUT = 25         # finding and hiding faces in a few pictures takes a while
MAX_LESSON = 1 << 20
PIECE = 256 << 10           # of a file

TAILNET = ipaddress.ip_network("100.64.0.0/10")
TAILNET6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")

PAIR, ASK, LEARN, DO, CALL, NEAR = "/link/pair", "/link/ask", "/link/learn", "/link/do", "/link/call", "/link/near"
SWITCHES = ("home", "things", "training", "control", "power", "calls", "one", "receive", "keep", "together", "faces")
SHARED_BY = {"home": "home", "thing": "things", "training": "training"}  # question -> the switch that allows it

NO_TAILSCALE = "Tailscale isn't running on this computer, so I can't reach your friends. I'll keep checking for it."
NOT_STARTED = "The link to your friends is switched off."
BAD_CODE = "That isn't a complete invitation code. Copy all of it, starting with CHEDDAR, and try again."
DEAD_CODE = ("That code doesn't work. A code lasts 15 minutes and works once, so ask your friend for a new one. "
             "If they see a new friend they don't recognise, they should remove it.")

log = logging.getLogger("cheddar")


class LinkError(CheddarError):
    """Something about friends that did not work, in a sentence for the owner."""


class TooOld(LinkError):
    """The other Cheddar doesn't know what was asked, or doesn't know us any more."""


class _Untrusted(Exception):
    """The reply was not signed with the secret we share."""


# -- checking what comes from outside -------------------------------------------------------


def clean(value, limit):
    """One short line of ordinary text, or "". Drops control characters and invisible direction marks."""
    if not isinstance(value, str):
        return ""
    kept = (" " if c.isspace() else c for c in value[:limit * 4] if c.isspace() or unicodedata.category(c)[0] != "C")
    return " ".join("".join(kept).split())[:limit].strip()


def _text(limit):
    return lambda value: clean(value, limit) or None


def _number(top):
    def check(value):
        good = isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= top
        return int(value) if good else None
    return check


# Everything an answer may contain. Anything else is dropped, both before sending and after receiving.
FIELDS = {
    "home": {"people": _number(50), "names": _text(120), "seconds_ago": _number(10 * 365 * 86400)},
    "thing": {"name": _text(60), "place": _text(120), "source": lambda v: v if v in ("seen", "told") else None,
              "visible": lambda v: True if v is True else None, "seconds_ago": _number(10 * 365 * 86400)},
}
SAYS_SOMETHING = {"home": {"people", "names"}, "thing": {"place", "visible", "seconds_ago"}}


def clean_answer(ask, answer):
    """The allowed fields of an answer. Empty means "I don't know"."""
    if not isinstance(answer, dict) or ask not in FIELDS:
        return {}
    checked = {name: check(answer.get(name)) for name, check in FIELDS[ask].items()}
    kept = {name: value for name, value in checked.items() if value is not None}
    return kept if SAYS_SOMETHING[ask] & set(kept) else {}


def clean_question(question):
    """One of the three questions, or None."""
    ask = question.get("ask") if isinstance(question, dict) else None
    if ask in ("home", "ping"):
        return {"ask": ask}
    if ask == "thing" and isinstance(question.get("name"), str) and len(question["name"]) <= 60:
        name = clean(question["name"], 60)
        return {"ask": ask, "name": name} if name else None
    return None


def _is_token(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) is not None


def _is_port(value):
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value < 65536


# -- signing --------------------------------------------------------------------------------


def _sign(key, context, body):
    return hmac.new(bytes.fromhex(key), context.encode() + b"\n" + body, hashlib.sha256).hexdigest()


def _verified(key, context, signature, body):
    """The signed JSON object, or None. Nothing is parsed before the signature is checked."""
    if not hmac.compare_digest(signature, _sign(key, context, body).encode()):
        return None
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


# -- invitation codes -------------------------------------------------------------------------


def _write_code(address, port, key):
    raw = b"\x01" + ipaddress.IPv4Address(address).packed + port.to_bytes(2, "big") + bytes.fromhex(key)
    raw += hashlib.sha256(raw).digest()[:2]  # catches a badly copied code
    letters = base64.b32encode(raw).decode()
    return "-".join(["CHEDDAR"] + [letters[i:i + 5] for i in range(0, len(letters), 5)])


def _read_code(pasted):
    """(address, port, key) from a code, even with the rest of the chat message around it. None if there isn't one."""
    for found in re.finditer(r"(?=CHEDDAR((?:[^A-Z0-9]*[A-Z2-7]){40}))", str(pasted)[:2000].upper()):
        raw = base64.b32decode(re.sub(r"[^A-Z2-7]", "", found[1]))
        port = int.from_bytes(raw[5:7], "big")
        if raw[0] == 1 and port and hashlib.sha256(raw[:-2]).digest()[:2] == raw[-2:]:
            return str(ipaddress.IPv4Address(raw[1:5])), port, raw[7:-2].hex()
    return None


def _invite_id(key):
    """Names an invitation without giving it away."""
    return hashlib.sha256(b"invitation" + bytes.fromhex(key)).hexdigest()[:32]


# -- finding Tailscale ------------------------------------------------------------------------


def _in(network, address):
    try:
        return ipaddress.ip_address(address) in network
    except ValueError:
        return False


def _route(family, towards):
    """Our own address on the way to `towards`. Nothing is sent: UDP connect only picks a route."""
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as s:
            s.connect((towards, 53))
            return s.getsockname()[0]
    except OSError:
        return ""


def tailscale_program():
    """Where the `tailscale` command is, or None."""
    places = [shutil.which("tailscale"), r"C:\Program Files\Tailscale\tailscale.exe",
              "/Applications/Tailscale.app/Contents/MacOS/Tailscale"]
    return next((p for p in places if p and os.path.isfile(p)), None)


def _ask_tailscale():
    program = tailscale_program()
    if not program:
        return ""
    try:
        done = subprocess.run([program, "ip", "-4"], capture_output=True, text=True, timeout=5,
                              stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""
    return next(iter(done.stdout.split()), "") if done.returncode == 0 else ""


def tailscale_address():
    """This computer's Tailscale address, or None."""
    address = _route(socket.AF_INET, "100.100.100.100")
    # Some internet providers hand out 100.64.x.x addresses too. Only Tailscale uses this IPv6 range.
    if _in(TAILNET, address) and _in(TAILNET6, _route(socket.AF_INET6, "fd7a:115c:a1e0::53")):
        return address
    address = _ask_tailscale()
    return address if _in(TAILNET, address) else None


def _have_address(address):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind((address, 0))
            return True
    except OSError:
        return False


# -- sending and receiving bytes ------------------------------------------------------------------


class _Limited(io.RawIOBase):
    """Reads a socket up to a total size and a total time, so a slow or endless sender cannot hold us up."""

    def __init__(self, connection, deadline, most=MAX_MESSAGE):
        self.connection, self.deadline, self.left = connection, deadline, most

    def readable(self):
        return True

    def readinto(self, buffer):
        seconds = self.deadline - time.monotonic()
        if seconds <= 0 or self.left <= 0:
            raise TimeoutError("too slow or too long")
        self.connection.settimeout(seconds)
        count = self.connection.recv_into(memoryview(buffer)[:self.left])
        self.left -= count
        return count


def _exchange(own, address, port, path, message, within=None):
    """POST and return the reply's body. A plain socket: no proxies and no redirects."""
    deadline = time.monotonic() + (within or (LESSON_TIMEOUT if path in (LEARN, DO) else TIMEOUT))
    # Sending from our Tailscale address means that nothing leaves by another route when Tailscale is off.
    with socket.create_connection((address, port), min(TIMEOUT, within or TIMEOUT), source_address=(own, 0)) as s:
        s.sendall(f"POST {path} HTTP/1.1\r\nHost: {address}:{port}\r\nContent-Length: {len(message)}\r\n"
                  "Connection: close\r\n\r\n".encode() + message)
        with io.BufferedReader(_Limited(s, deadline, MAX_LESSON if path == LEARN else MAX_MESSAGE)) as reader:
            return reader.read().partition(b"\r\n\r\n")[2]


def _dial(own, address, port, path, message):
    """The same for a call: (the connection, which stays open, and the reply's body)."""
    s = socket.create_connection((address, port), TIMEOUT, source_address=(own, 0))
    try:
        s.sendall(f"POST {path} HTTP/1.1\r\nHost: {address}:{port}\r\nContent-Length: {len(message)}\r\n\r\n".encode() + message)
        reader, head, body = _Limited(s, time.monotonic() + TIMEOUT), b"", b""
        while b"\r\n\r\n" not in head:          # one at a time: what follows the reply belongs to the call
            letter = reader.read(1)
            if not letter:
                raise ConnectionError("hung up")
            head += letter
        length = re.search(rb"Content-Length: (\d{1,5})\r\n", head)
        while length and len(body) < int(length[1]):
            part = reader.read(int(length[1]) - len(body))
            if not part:
                raise ConnectionError("hung up")
            body += part
        return s, body
    except BaseException:
        s.close()
        raise


class Wire:
    """A connection that stays open for a call. Every message is signed with a key made for this connection, and numbered, so that
    nothing can be changed, repeated or put in between."""

    MOST = {b"A": 64 << 10, b"V": 400 << 10, b"E": 2 << 10, b"B": 900 << 10}     # sound, a picture, something that happened, a picture to draw on
    HEAR_OUT = 3        # seconds that the other side has to close after I'm done
    SILENCE = 12        # seconds without anything at all before the other side counts as gone

    def __init__(self, connection, key, calling):
        self.connection, self.lock = connection, threading.Lock()
        self.ours, self.theirs = (hmac.new(bytes.fromhex(key), way, hashlib.sha256).digest() for way in ((b"out", b"in") if calling else (b"in", b"out")))
        self.sent = self.received = 0
        connection.settimeout(self.SILENCE)
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    @staticmethod
    def _tag(key, number, kind, data):
        return hmac.new(key, number.to_bytes(8, "big") + kind + data, hashlib.sha256).digest()[:16]

    def _wrap(self, kind, data):
        return data

    def _unwrap(self, kind, data):
        return data

    def send(self, kind, data):
        with self.lock:
            data = self._wrap(kind, data)
            tag = self._tag(self.ours, self.sent, kind, data)
            self.sent += 1
            self.connection.sendall(kind + len(data).to_bytes(4, "big") + tag + data)

    def _read(self, count):
        out = bytearray()
        while len(out) < count:
            part = self.connection.recv(min(count - len(out), 64 << 10))
            if not part:
                raise ConnectionError("hung up")
            out += part
        return bytes(out)

    def receive(self):
        """(kind, data) of the next message. An OSError when there won't be another one."""
        head = self._read(21)
        kind, length = head[:1], int.from_bytes(head[1:5], "big")
        if length > self.MOST.get(kind, -1):
            raise ConnectionError("not something I know")
        data = self._read(length)
        if not hmac.compare_digest(head[5:], self._tag(self.theirs, self.received, kind, data)):
            raise ConnectionError("not from my friend")
        data = self._unwrap(kind, data)
        self.received += 1
        return kind, data

    def finish(self):
        """Say nothing more, but hear them out until they close as well. Closed at once while something of theirs is still on its way, the
        network answers them with a reset, and then Windows throws away what they haven't read yet: the "end" that I just sent."""
        try:
            self.connection.shutdown(socket.SHUT_WR)
        except OSError:
            return self.close()

        def rest():
            until = time.monotonic() + self.HEAR_OUT
            try:
                self.connection.settimeout(1)
                while time.monotonic() < until and self.connection.recv(64 << 10):
                    pass
            except OSError:
                pass
            self.close()
        threading.Thread(target=rest, name="hanging up", daemon=True).start()

    def close(self):
        try:
            self.connection.shutdown(socket.SHUT_RDWR)      # wakes up whoever is reading from it
        except OSError:
            pass
        self.connection.close()


class Sealed(Wire):
    """The same for files and copies, which are encrypted as well: nobody but the two Cheddars can read them, whatever carries them."""

    MOST = {b"P": PIECE + 16, b"E": 8 << 10}        # a piece, something to say about it

    def _wrap(self, kind, data):
        return AESGCM(self.ours).encrypt(self.sent.to_bytes(12, "big"), data, kind)

    def _unwrap(self, kind, data):
        try:
            return AESGCM(self.theirs).decrypt(self.received.to_bytes(12, "big"), data, kind)
        except InvalidTag:
            raise ConnectionError("not from my friend") from None

    def tell(self, **what):
        self.send(b"E", json.dumps(what).encode())

    def told(self):
        """What the other side has to say, when it is its turn."""
        kind, data = self.receive()
        try:
            what = json.loads(data) if kind == b"E" else None
        except (ValueError, RecursionError):
            what = None
        if not isinstance(what, dict):
            raise ConnectionError("not something I know")
        return what


class _Stay(bytes):
    """A reply after which the connection stays open. `then(connection)` takes over from there."""
    then = None


class _Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.rfile.close()
        self.rfile = io.BufferedReader(_Limited(self.connection, time.monotonic() + TIMEOUT))

    def log_message(self, *args):
        pass

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except OSError:  # includes timeouts and closed connections
            self.close_connection = True

    def _reply(self, status, body=b""):
        self.close_connection = True
        self.connection.settimeout(LESSON_TIMEOUT if len(body) > MAX_MESSAGE else TIMEOUT)
        self.wfile.write(f"HTTP/1.1 {status}\r\nContent-Type: application/octet-stream\r\nContent-Length: {len(body)}\r\n"
                         "Connection: close\r\n\r\n".encode() + body)

    def send_error(self, *args, **kwargs):
        """Strangers get the same empty reply whatever they did wrong."""
        self._reply("403 Forbidden")

    def do_POST(self):
        length = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,5}", length) or int(length) > MAX_BODY:
            return self.send_error()
        reply = self.server.link._receive(self.path, self.client_address[0], self.rfile.read(int(length)))
        if reply is None:
            return self.send_error()
        self._reply("200 OK", reply)
        if isinstance(reply, _Stay):
            reply.then(self.connection)


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    request_queue_size = MAX_CONNECTIONS
    # On Windows "reuse" would let another program share the port.
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, where, link):
        self.link = link
        self.slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        super().__init__(where, _Handler)

    def server_bind(self):
        if sys.platform == "win32":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def verify_request(self, request, client_address):
        # Some systems accept packets for the Tailscale address from the ordinary network as well.
        return self.link._may_talk_to(client_address[0])

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)
        except BaseException:  # no thread was started, so none will give the slot back
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        log.debug("a link request failed", exc_info=True)


class _Limiter:
    """Counts events in the last minute for each key."""

    def __init__(self, most):
        self.most, self.lock, self.times = most, threading.Lock(), {}

    def full(self, key):
        with self.lock:
            cutoff = time.monotonic() - 60
            self.times = {k: kept for k, times in self.times.items() if (kept := [t for t in times if t > cutoff])}
            return len(self.times.get(key, ())) >= self.most

    def add(self, key):
        with self.lock:
            self.times.setdefault(key, []).append(time.monotonic())


# -- the link itself ----------------------------------------------------------------------------


class Link:
    """Friends, and the questions that go back and forth.

    `state` has get_state(key, default) and set_state(key, value), like Store.
    `answer(friend_name, question)` is called from another thread, only for questions the owner shares with that friend,
    and returns the fields in FIELDS it knows. {} or None means "I don't know".
    `teach(ids)` returns what may be learned from us: an index if ids is None, else those looks. Also only if shared.
    `obey(friend, action)` does an action here and returns what to say about it. `needs(action)` is the switch it needs, or None
    if it isn't an action. `about(friend)` is what another computer has to know about this one: its name, and how to wake it.
    `address` replaces looking for Tailscale. It has to be one real IPv4 address of this computer.
    """

    def __init__(self, state, answer, address=None, port=PORT, clock=time.time, teach=lambda ids: {},
                 obey=None, needs=lambda action: None, about=lambda friend: {}):
        if address is not None and ipaddress.IPv4Address(address).is_unspecified:
            raise ValueError("the link needs one address, not every address")
        self.state, self.answer, self.given, self.port, self.clock = state, answer, address, port, clock
        self.teach, self.obey, self.needs, self.about = teach, obey, needs, about
        self.parts = {}     # "file": function(friend, what) that answers `near` for a friend: (status, answer) or (status, answer, what goes on with the Sealed)
        self.ring = None    # ring(friend, call) -> (status, None or what goes on with the Wire): somebody calls. Set by `calls`
        self._lock = threading.RLock()      # around every change to what is stored
        self._running = threading.Lock()    # around start and stop
        self._invites = {}                  # id -> (key, expires, the owner's name)
        self._bad, self._asked = _Limiter(BAD_PER_MINUTE), _Limiter(QUESTIONS_PER_MINUTE)
        self._lessons, self._near_asked = _Limiter(LESSONS_PER_MINUTE), _Limiter(NEAR_PER_MINUTE)
        self._server = self._thread = self._stopping = None
        self._problem = NOT_STARTED

    # -- running ----------------------------------------------------------------------------

    def start(self):
        """Listen for friends, now or as soon as Tailscale is up."""
        with self._running:
            if self._thread:
                return
            self._stopping, tried = threading.Event(), threading.Event()
            self._thread = threading.Thread(target=self._keep_listening, args=(self._stopping, tried), name="link", daemon=True)
            self._thread.start()
            tried.wait(1)

    def stop(self):
        with self._running:
            if self._thread:
                self._stopping.set()
                self._thread.join()
                self._thread = None

    def status(self):
        """{"listening", "address", "port", "text"}: for the settings page."""
        server = self._server
        if server is None:
            return {"listening": False, "address": None, "port": None, "text": self._problem}
        address, port = server.server_address
        return {"listening": True, "address": address, "port": port, "text": "Ready for your friends' questions."}

    def _keep_listening(self, stopping, tried):
        while not stopping.is_set():
            try:
                self._listen()
            except Exception:  # try again later rather than never
                log.exception("the link could not start")
            tried.set()
            stopping.wait(RETRY_SECONDS)
        self._close()
        self._problem = NOT_STARTED

    def _listen(self):
        if self._server:
            if _have_address(self._server.server_address[0]):
                return
            self._close()  # Tailscale stopped, or gave this computer another address
        address = self.given or tailscale_address()
        if not address:
            self._problem = NO_TAILSCALE
            return
        try:
            server = _Server((address, self.port), self)
        except OSError as error:
            self._problem = NO_TAILSCALE if error.errno == errno.EADDRNOTAVAIL else (
                f"Another program is using port {self.port}, so friends can't reach me. Is Cheddar running twice?")
            return
        threading.Thread(target=server.serve_forever, args=(POLL_SECONDS,), name="link-server", daemon=True).start()
        self._server = server

    def _close(self):
        server, self._server = self._server, None
        if server:
            self._problem = NO_TAILSCALE
            server.shutdown()
            server.server_close()

    def _here(self):
        """Our own (address, port), or a LinkError that says why friends can't be reached."""
        server = self._server
        if server is None:
            raise LinkError(self._problem)
        if not _have_address(server.server_address[0]):
            raise LinkError(NO_TAILSCALE)
        return server.server_address

    def _may_talk_to(self, address):
        return self.given is not None or _in(TAILNET, address)

    # -- friends ------------------------------------------------------------------------------

    def _friends(self):
        return self.state.get_state("link_friends", {})

    @property
    def me(self):
        return self._me()

    def _me(self):
        """A random name for this installation, so that a message cannot be sent back to whoever wrote it."""
        with self._lock:
            me = self.state.get_state("link_me", None)
            if me is None:
                me = secrets.token_hex(16)
                self.state.set_state("link_me", me)
            return me

    @staticmethod
    def _public(friend_id, friend):
        return {"id": friend_id, **{k: friend[k] for k in ("name", "address", "port", "since")},
                "share": {s: friend["share"].get(s) is True for s in SWITCHES},
                "learn": friend.get("learn") is True, "own": friend.get("own") is True, "macs": friend.get("macs", []), "lan": friend.get("lan", ""),
                "called": friend.get("called") or friend.get("own") is True and friend.get("computer") or f"{friend['name']}'s pc"}

    def friends(self):
        """[{"id", "name", "address", "port", "since", "share": {a switch: on}, "learn", "own", "called", "macs", "lan"}]
        `learn`: do we use what they share of their training. `own`: is it another computer of the same person.
        `called`: what the owner calls that computer. `macs` and `lan`: how to wake it, if it told us."""
        return [self._public(*item) for item in self._friends().items()]

    def _find(self, friend):
        """(id, friend) for an id or a name."""
        wanted = str(friend).strip().lower()
        for friend_id, row in self._friends().items():
            if wanted in (friend_id, row["name"].lower()):
                return friend_id, row
        raise LinkError(f"I don't have a friend called {clean(str(friend), 40) or 'that'}. You can add one in Settings, Friends.")

    def remove(self, friend):
        """Forget a friend. Their secret stops working at once."""
        with self._lock:
            friend_id, row = self._find(friend)
            friends = self._friends()
            del friends[friend_id]
            self.state.set_state("link_friends", friends)
            return row["name"]

    def set_sharing(self, friend, learn=None, own=None, called=None, **switches):
        """Choose what this friend may ask, and whether to learn from them. None leaves a switch as it is."""
        with self._lock:
            friend_id, _ = self._find(friend)
            friends = self._friends()
            row = friends[friend_id]
            for switch in SWITCHES:
                if switches.get(switch) is not None:
                    row["share"][switch] = switches[switch] is True
            if called is not None:
                row["called"] = clean(called, 30).lower()
            for switch, on in (("learn", learn), ("own", own)):
                if on is not None:
                    row[switch] = on is True
            self.state.set_state("link_friends", friends)
            return self._public(friend_id, row)

    def _add_friend(self, friend_id, name, address, port, secret):
        with self._lock:
            friends = self._friends()
            friends.pop(friend_id, None)  # paired before: start afresh, sharing nothing
            taken = {row["name"].lower() for row in friends.values()}
            first, number = name, 2
            while name.lower() in taken:
                name, number = f"{first} {number}", number + 1
            friends[friend_id] = {"name": name, "address": address, "port": port, "secret": secret,
                                  "share": dict.fromkeys(SWITCHES, False), "learn": False, "own": False, "since": self.clock()}
            self.state.set_state("link_friends", friends)
            return self._public(friend_id, friends[friend_id])

    # -- the log of what friends asked -----------------------------------------------------------

    def asked(self):
        """The last questions friends asked, newest first: [{"at", "friend", "what", "status", "answered"}]"""
        return self.state.get_state("link_log", [])[::-1]

    def forget_asked(self):
        with self._lock:
            self.state.set_state("link_log", [])

    def _log(self, friend_name, question, status):
        what = {"home": "who is home", "training": "what things look like"}.get(question["ask"]) or (
            question["what"] if question["ask"] == "do" else f"where is: {question['name']}")
        entry = {"at": self.clock(), "friend": friend_name, "what": what, "status": status, "answered": status == "answered"}
        with self._lock:
            self.state.set_state("link_log", (self.state.get_state("link_log", []) + [entry])[-MAX_LOG:])

    # -- pairing -----------------------------------------------------------------------------------

    def invite(self, my_name):
        """A code to send to one friend: {"code", "expires"}. A restart cancels it."""
        name = self._own_name(my_name)
        address, port = self._here()
        key, expires = secrets.token_hex(16), self.clock() + INVITE_SECONDS
        with self._lock:
            self._invites[_invite_id(key)] = (key, expires, name)
        return {"code": _write_code(address, port, key), "expires": expires}

    def accept(self, code, my_name):
        """Use a friend's code. Returns the new friend, as in `friends`."""
        name = self._own_name(my_name)
        found = _read_code(code)
        if not found or not self._may_talk_to(found[0]):
            raise LinkError(BAD_CODE)
        address, port, key = found
        _, own_port = self._here()
        if _invite_id(key) in self._invites:
            raise LinkError("That's your own code. Send it to your friend, and they enter it in their Cheddar.")
        nonce = secrets.token_hex(16)
        try:
            reply = self._request(address, port, PAIR, _invite_id(key), key, "your friend",
                                  {"id": self._me(), "name": name, "port": own_port, "nonce": nonce})
        except _Untrusted:
            raise LinkError(DEAD_CODE) from None
        except OSError:
            raise LinkError("I couldn't reach your friend's Cheddar. Check that it is running, that Tailscale is on for both of "
                            "you, and that each of you has shared their computer with the other in Tailscale.") from None
        their_id, their_name = reply.get("id"), clean(reply.get("name"), 30)
        if not _is_token(their_id) or their_id == self._me() or not _is_token(reply.get("nonce")) or not their_name:
            raise LinkError(DEAD_CODE)
        return self._add_friend(their_id, their_name, address, port, self._lasting_secret(key, nonce, reply["nonce"]))

    @staticmethod
    def _own_name(name):
        name = clean(name, 30)
        if not name:
            raise LinkError("Tell me your name first, so that your friend can see who it is.")
        return name

    @staticmethod
    def _lasting_secret(key, their_nonce, our_nonce):
        return _sign(key, "friends", f"{their_nonce} {our_nonce}".encode())

    def _pair(self, who, signature, body, address):
        """Somebody is using one of our codes."""
        with self._lock:
            now = self.clock()
            self._invites = {i: invite for i, invite in self._invites.items() if invite[1] > now}
            invite = self._invites.get(who)
        if invite is None:
            return None
        key, _, my_name = invite
        request = _verified(key, f"POST {PAIR} {who}", signature, body)
        if request is None:
            return None
        if not self._on_time(request):
            return self._signed_reply(key, signature, {"status": "clock", "now": self.clock()})
        their_id, name, port, nonce = request.get("id"), clean(request.get("name"), 30), request.get("port"), request.get("nonce")
        if not (_is_token(their_id) and their_id != self._me() and name and _is_port(port) and _is_token(nonce)):
            return None
        with self._lock:
            if self._invites.pop(who, None) is None:
                return None  # two attempts at once: only the first counts
            ours = secrets.token_hex(16)
            self._add_friend(their_id, name, address, port, self._lasting_secret(key, nonce, ours))
        return self._signed_reply(key, signature, {"status": "paired", "id": self._me(), "name": my_name, "nonce": ours})

    # -- asking ----------------------------------------------------------------------------------------

    def ask(self, friend, question):
        """Ask a friend's Cheddar. Never raises, and gives up after about 5 seconds.

        Returns {"friend", "status", "answer", "text"}. `text` is always a sentence to show or say. `status` is answered,
        unknown, not_shared, busy, unreachable, or error. `answer` holds the checked fields when status is answered.
        """
        name = clean(str(friend), 40)
        try:
            friend_id, row = self._find(friend)
            name = row["name"]
            question = clean_question(question)
            if question is None:
                raise LinkError("I can only ask a friend who is home, or where one thing is.")
            _, own_port = self._here()
            reply = self._request(row["address"], row["port"], ASK, self._me(), row["secret"], name,
                                  {"port": own_port, "nonce": secrets.token_hex(16), "question": question})
        except LinkError as error:
            return self._result(name, "error", str(error))
        except _Untrusted:
            return self._result(name, "error", f"{name}'s Cheddar doesn't recognise mine. They may have removed you as a friend. "
                                               "If they didn't, pair again with a new code.")
        except OSError:
            return self._result(name, "unreachable", f"{name}'s Cheddar isn't answering. It may be switched off, "
                                                     "or Tailscale may be off on one side.")
        return self._read_reply(name, question, reply)

    def learn(self, friend, ids=None):
        """What a friend's Cheddar knows of how things look: an index of it, or the looks with these ids.
        Returns (status, answer). The answer is unchecked; see `training`. Raises LinkError with a sentence."""
        _, row = self._find(friend)
        _, own_port = self._here()
        try:
            reply = self._request(row["address"], row["port"], LEARN, self._me(), row["secret"], row["name"],
                                  {"port": own_port, "nonce": secrets.token_hex(16), "ids": ids})
        except _Untrusted:
            raise LinkError(f"{row['name']}'s Cheddar doesn't know this kind of question. It may need to be updated, or they may have "
                            "removed you as a friend.") from None
        except OSError:
            raise LinkError(f"{row['name']}'s Cheddar isn't answering. It may be switched off, or Tailscale may be off on one side.") from None
        return reply.get("status"), reply.get("answer") if isinstance(reply.get("answer"), dict) else {}

    def do(self, friend, action):
        """Ask a friend's Cheddar to do an action on its computer, or with {"do": "hello"} to tell about it.
        Returns (status, words). Raises LinkError with a sentence."""
        friend_id, row = self._find(friend)
        _, own_port = self._here()
        try:
            reply = self._request(row["address"], row["port"], DO, self._me(), row["secret"], row["name"],
                                  {"port": own_port, "nonce": secrets.token_hex(16), "action": action})
        except _Untrusted:
            raise LinkError(f"{row['name']}'s Cheddar doesn't know this kind of request. It may need to be updated, or they may have "
                            "removed you as a friend.") from None
        except OSError:
            raise LinkError(f"{row['name']}'s Cheddar isn't answering. That computer may be off, or Tailscale may be off on one side.") from None
        answer = reply.get("answer") if isinstance(reply.get("answer"), dict) else {}
        if action.get("do") == "hello" and reply.get("status") == "answered":
            self._note_computer(friend_id, answer)
        return reply.get("status"), clean(answer.get("text"), 300)

    def call(self, friend, call):
        """Ring a friend's Cheddar, or add pictures to a call. Returns (status, Wire or None). Raises LinkError with a sentence."""
        _, row = self._find(friend)
        own, own_port = self._here()
        message, signature = self._signed(CALL, self._me(), row["secret"], {"port": own_port, "nonce": secrets.token_hex(16), "call": call})
        try:
            connection, raw = _dial(own, row["address"], row["port"], CALL, message)
        except OSError:
            raise LinkError(f"{row['name']}'s Cheddar isn't answering. That computer may be off, or Tailscale may be off on one side.") from None
        try:
            reply = self._opened(raw, signature, row["secret"], row["name"])
        except _Untrusted:
            connection.close()
            raise LinkError(f"{row['name']}'s Cheddar doesn't know calls yet. It may need to be updated, or they may have removed you as a friend.") from None
        except LinkError:
            connection.close()
            raise
        if reply.get("status") != "ringing":
            connection.close()
            return reply.get("status"), None
        return "ringing", Wire(connection, self._call_key(row["secret"], signature, raw), calling=True)

    def near(self, friend, what, within=TIMEOUT):
        """Ask a friend's Cheddar something that one of its `parts` answers. Returns (status, answer), unchecked. Raises LinkError with a sentence."""
        _, row = self._find(friend)
        payload = {"port": self._here()[1], "nonce": secrets.token_hex(16), "what": what}
        try:
            reply = self._request(row["address"], row["port"], NEAR, self._me(), row["secret"], row["name"], payload, within)
        except _Untrusted:
            raise self._too_old(row["name"]) from None
        except OSError:
            raise self._away(row["name"]) from None
        return self._near_reply(row["name"], reply)

    def open(self, friend, what):
        """The same with a connection that stays open, for something large: (status, answer, Sealed or None)."""
        _, row = self._find(friend)
        own, own_port = self._here()
        message, signature = self._signed(NEAR, self._me(), row["secret"], {"port": own_port, "nonce": secrets.token_hex(16), "what": what})
        try:
            connection, raw = _dial(own, row["address"], row["port"], NEAR, message)
        except OSError:
            raise self._away(row["name"]) from None
        try:
            status, answer = self._near_reply(row["name"], self._opened(raw, signature, row["secret"], row["name"]))
        except _Untrusted:
            connection.close()
            raise self._too_old(row["name"]) from None
        except LinkError:
            connection.close()
            raise
        if status != "go on":
            connection.close()
            return status, answer, None
        return status, answer, Sealed(connection, self._call_key(row["secret"], signature, raw), calling=True)

    @staticmethod
    def _too_old(name):
        return TooOld(f"{name}'s Cheddar doesn't know this kind of request. It may need to be updated, or they may have removed you as a friend.")

    @staticmethod
    def _away(name):
        return LinkError(f"{name}'s Cheddar isn't answering. That computer may be off, or Tailscale may be off on one side.")

    def _near_reply(self, name, reply):
        status, answer = reply.get("status"), reply.get("answer")
        if status == "error":
            raise self._too_old(name)
        return status if isinstance(status, str) else "", answer if isinstance(answer, dict) else {}

    @staticmethod
    def _call_key(secret, signature, reply):
        """Both sides know the signatures of the question and of its answer, and nobody else can make a key of them."""
        return _sign(secret, "call", signature.encode() + reply.partition(b"\n")[0])

    def _note_computer(self, friend_id, answer):
        """Remember the name of that computer, and how to wake it."""
        from .pc import clean_mac
        macs = answer.get("macs") if isinstance(answer.get("macs"), list) else []
        try:
            lan = str(ipaddress.IPv4Address(answer.get("lan"))) if ipaddress.IPv4Address(answer.get("lan")).is_private else ""
        except ValueError:
            lan = ""
        with self._lock:
            friends = self._friends()
            row = friends.get(friend_id)
            if row is None:
                return
            new = {"computer": text.clean_name(clean(answer.get("computer"), 30)), "macs": [m for m in map(clean_mac, macs[:4]) if m], "lan": lan}
            if any(row.get(k) != v for k, v in new.items()):
                row.update(new)
                self.state.set_state("link_friends", friends)

    @staticmethod
    def _result(name, status, words, answer=None):
        return {"friend": name, "status": status, "answer": answer or {}, "text": words}

    def _read_reply(self, name, question, reply):
        ask, status = question["ask"], reply.get("status")
        if status == "answered" and ask == "ping":
            return self._result(name, status, f"{name}'s Cheddar is there.")
        if status in ("answered", "unknown"):
            answer = clean_answer(ask, reply.get("answer")) if status == "answered" else {}
            return self._result(name, "answered" if answer else "unknown", describe(name, question, answer, self.clock()), answer)
        if status == "not_shared":
            what = "who is home" if ask == "home" else "where their things are"
            return self._result(name, status, f"{name} hasn't shared {what} with you.")
        if status == "busy":
            return self._result(name, status, f"{name}'s Cheddar has had a lot of questions from you. Try again in a minute.")
        return self._result(name, "error", f"{name}'s Cheddar had a problem with that question.")

    def _request(self, address, port, path, who, key, name, payload, within=None):
        """Send a signed request. Returns the reply, once its signature is checked."""
        message, signature = self._signed(path, who, key, payload)
        return self._opened(_exchange(self._here()[0], address, port, path, message, *([within] if within else [])), signature, key, name)

    def _signed(self, path, who, key, payload):
        """(message, signature)"""
        body = json.dumps({**payload, "at": self.clock()}).encode()
        signature = _sign(key, f"POST {path} {who}", body)
        return f"{who} {signature}\n".encode() + body, signature

    def _opened(self, raw, signature, key, name):
        reply_signature, _, reply_body = raw.partition(b"\n")
        reply = _verified(key, f"reply {signature}", reply_signature, reply_body)
        if reply is None:
            raise _Untrusted
        if reply.get("status") == "clock":
            theirs = _number(10 ** 11)(reply.get("now"))
            apart = "" if theirs is None else f" by about {text.pluralize(max(1, round(abs(theirs - self.clock()) / 60)), 'minute')}"
            raise LinkError(f"The clocks on your computer and {name}'s computer disagree{apart}. "
                            "Set both to get the time automatically, then try again.")
        return reply

    # -- answering --------------------------------------------------------------------------------------

    def _receive(self, path, address, message):
        """The reply to one request, or None to turn it away. Runs in the listener's threads."""
        if self._bad.full(address):
            return None
        action = {PAIR: self._pair, ASK: self._answer, LEARN: self._teach, DO: self._do, CALL: self._ring, NEAR: self._near}.get(path)
        first, _, body = message.partition(b"\n")
        who, _, signature = first.partition(b" ")
        reply = None
        if action and _is_token(who.decode("ascii", "replace")):
            try:
                reply = action(who.decode(), signature, body, address)
            except Exception:
                log.exception("a friend's question failed")
                return None
        if reply is None:
            self._bad.add(address)
        return reply

    def _on_time(self, request):
        at = _number(10 ** 11)(request.get("at"))
        return at is not None and abs(self.clock() - at) <= CLOCK_TOLERANCE

    @staticmethod
    def _signed_reply(key, request_signature, payload):
        body = json.dumps(payload).encode()
        return _sign(key, f"reply {request_signature.decode()}", body).encode() + b"\n" + body

    def _first_time(self, nonce):
        """False for a repeated message. Stored, so that a restart does not make old messages new again."""
        with self._lock:
            now = self.clock()
            seen = {n: until for n, until in self.state.get_state("link_seen", {}).items() if until > now}
            if nonce in seen:
                return False
            seen[nonce] = now + 2 * CLOCK_TOLERANCE + 60
            self.state.set_state("link_seen", seen)
            return True

    def _open(self, path, limiter, who, signature, body, address):
        """(friend, request, reply) for a message that really is from a friend, new and in time. Without a request,
        `reply` is all there is to say, or None to turn it away."""
        nothing = None, None, None
        friend = self._friends().get(who)
        if friend is None:
            return nothing
        request = _verified(friend["secret"], f"POST {path} {who}", signature, body)
        if request is None:
            return nothing
        reply = lambda payload: self._signed_reply(friend["secret"], signature, payload)
        if not self._on_time(request):
            return friend, None, reply({"status": "clock", "now": self.clock()})
        if limiter.full(who):
            return friend, None, reply({"status": "busy"})
        limiter.add(who)
        if not _is_token(request.get("nonce")) or not self._first_time(request["nonce"]):
            return nothing
        self._note_address(who, friend["secret"], address, request.get("port"))
        return friend, request, reply

    def _teach(self, who, signature, body, address):
        """A friend's Cheddar wants to know what things look like."""
        friend, request, reply = self._open(LEARN, self._lessons, who, signature, body, address)
        if request is None:
            return reply
        ids, question = request.get("ids"), {"ask": "training"}
        if ids is not None and not (isinstance(ids, list) and 0 < len(ids) <= 20 and all(isinstance(i, str) for i in ids)):
            return reply({"status": "error"})
        status, answer = "not_shared", {}
        if self._shares(who, friend["secret"], question):
            try:
                answer = self.teach(ids)
                status = "answered" if answer else "unknown"
            except Exception:
                log.exception("could not teach a friend")
                status = "error"
            if not self._shares(who, friend["secret"], question):
                status, answer = "not_shared", {}
        if ids is None:
            self._log(friend["name"], question, status)
        if not self._still_friends(who, friend["secret"]):
            return None
        return reply({"status": status, "answer": answer} if answer else {"status": status})

    def _do(self, who, signature, body, address):
        """A friend's Cheddar asks for something to be done on this computer."""
        friend, request, reply = self._open(DO, self._asked, who, signature, body, address)
        if request is None:
            return reply
        action = request.get("action")
        allowed = lambda switch: self._still_friends(who, friend["secret"]) and self._friends()[who]["share"].get(switch) is True
        if isinstance(action, dict) and action.get("do") == "hello":
            if not (allowed("control") or allowed("power")):
                return reply({"status": "not_shared"})
            return reply({"status": "answered", "answer": self.about(allowed("power"))})
        switch = self.needs(action)
        if switch is None or self.obey is None:
            return reply({"status": "error"})
        status, answer, asked = "not_shared", {}, {"ask": "do", "what": clean(" ".join(str(v) for k, v in action.items() if k != "text"), 80)}
        if allowed(switch):
            try:
                status, answer = "answered", {"text": clean(self.obey(self._public(who, friend), action), 300)}
            except CheddarError as error:
                status, answer = "failed", {"text": clean(str(error), 300)}
            except Exception:
                log.exception("could not do what a friend asked")
                status = "error"
        self._log(friend["name"], asked, status)
        return reply({"status": status, "answer": answer})

    def _ring(self, who, signature, body, address):
        """A friend's Cheddar calls."""
        friend, request, reply = self._open(CALL, self._asked, who, signature, body, address)
        if request is None:
            return reply
        call = request.get("call")
        if self.ring is None or not isinstance(call, dict) or not _is_token(call.get("id")) or call.get("kind") not in ("ring", "video"):
            return reply({"status": "error"})
        if friend["share"].get("calls") is not True:
            self._log(friend["name"], {"ask": "do", "what": "call you"}, "not_shared")
            return reply({"status": "not_shared"})
        status, then = self.ring(self._public(who, friend), {"id": call["id"], "kind": call["kind"], "video": call.get("video") is True})
        if call["kind"] == "ring":
            self._log(friend["name"], {"ask": "do", "what": "call you"}, "answered" if then else status)
        signed = reply({"status": status})
        if then:
            signed = _Stay(signed)
            signed.then = lambda connection: then(Wire(connection, self._call_key(friend["secret"], signature.decode(), signed), calling=False))
        return signed

    def _near(self, who, signature, body, address):
        """A friend's Cheddar has something for one of the `parts`, which checks for itself what this friend may do."""
        friend, request, reply = self._open(NEAR, self._near_asked, who, signature, body, address)
        if request is None:
            return reply
        what = request.get("what")
        part = self.parts.get(what["do"]) if isinstance(what, dict) and isinstance(what.get("do"), str) else None
        if part is None:
            return reply({"status": "error"})
        try:
            status, answer, *then = part(self._public(who, friend), what)
        except CheddarError as error:
            status, answer, then = "failed", {"text": clean(str(error), 300)}, []
        except Exception:
            log.exception("could not do what a friend asked")
            status, answer, then = "failed", {"text": "Something went wrong there."}, []
        signed = reply({"status": status, "answer": answer})
        if then:
            signed = _Stay(signed)
            signed.then = lambda connection: self._go_on(then[0], Sealed(connection, self._call_key(friend["secret"], signature.decode(), signed), calling=False))
        return signed

    @staticmethod
    def _go_on(then, wire):
        try:
            then(wire)
        except OSError:
            log.debug("a connection broke off", exc_info=True)
        finally:
            wire.close()

    def note_asked(self, friend_name, what, status="answered"):
        """For the list of what friends asked."""
        self._log(friend_name, {"ask": "do", "what": what}, status)

    def _answer(self, who, signature, body, address):
        friend, request, reply = self._open(ASK, self._asked, who, signature, body, address)
        if request is None:
            return reply
        question = clean_question(request.get("question"))
        if question is None:
            return reply({"status": "error"})
        if question["ask"] == "ping":
            return reply({"status": "answered"})

        status, answer = "not_shared", {}
        if self._shares(who, friend["secret"], question):
            try:
                answer = clean_answer(question["ask"], self.answer(friend["name"], dict(question)))
                status = "answered" if answer else "unknown"
            except Exception:
                log.exception("could not answer a friend")
                status = "error"
            # The owner may have changed their mind while we were looking.
            if not self._shares(who, friend["secret"], question):
                status, answer = "not_shared", {}
        self._log(friend["name"], question, status)
        if not self._still_friends(who, friend["secret"]):
            return None
        return reply({"status": status, "answer": answer} if answer else {"status": status})

    def _still_friends(self, who, secret):
        return self._friends().get(who, {}).get("secret") == secret

    def _shares(self, who, secret, question):
        friend = self._friends().get(who)
        return bool(friend) and friend["secret"] == secret and friend["share"].get(SHARED_BY[question["ask"]]) is True

    def _note_address(self, who, secret, address, port):
        """A friend wrote from a new address: remember it."""
        with self._lock:
            friends = self._friends()
            row = friends.get(who)
            if row and row["secret"] == secret and _is_port(port) and (row["address"], row["port"]) != (address, port):
                row["address"], row["port"] = address, port
                self.state.set_state("link_friends", friends)


def describe(friend, question, answer, now=None):
    """A checked answer as a sentence that says whose Cheddar it came from."""
    now = time.time() if now is None else now
    ago = text.humanize(now - answer["seconds_ago"], now) if "seconds_ago" in answer else ""
    if question["ask"] == "home":
        if not answer:
            return f"{friend}'s Cheddar doesn't know who is home."
        people, names = answer.get("people"), answer.get("names")
        if people == 0:
            return f"{friend}'s Cheddar doesn't see anyone at home." + (f" It last saw {names or 'someone'} {ago}." if ago else "")
        who = names or ("someone" if people in (None, 1) else f"{people} people")
        return f"{friend}'s Cheddar saw {who} at home {ago}." if ago else f"{friend}'s Cheddar sees {who} at home."
    name = text.strip_article(answer.get("name") or question["name"])
    thing = text.the(name)
    be, place = text.be(name), answer.get("place", "")
    if not answer:
        return f"{friend}'s Cheddar doesn't know where {thing} {be}."
    if answer.get("visible"):
        return f"{friend}'s Cheddar can see {thing} now{', ' + place if place else ''}."
    if answer.get("source") == "told" and place:
        return f"{friend}'s Cheddar was told {thing} {be} {place}."
    return f"{friend}'s Cheddar last saw {' '.join(filter(None, [thing, place]))}{', ' + ago if ago else ''}."
