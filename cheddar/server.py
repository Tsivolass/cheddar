"""The web page: live picture, typed commands, and optionally the browser's own camera and microphone.

Standard library only. By default it listens on this computer alone. Pages on
other websites cannot use it: the Host header is checked (against DNS rebinding)
and every POST must carry a custom header, which browsers refuse to send across sites.
"""

import hmac
import io
import json
import logging
import queue
import secrets
import socket
import sys
import threading
import time
import wave
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from urllib.parse import parse_qs, urlsplit

import cv2
import numpy as np

from . import api, control, everyday, leaked, records, tools  # noqa: F401  (each adds what the pages can ask for)
from . import CheddarError
from .camera import decode_jpeg, encode_jpeg
from .alerts import Alerts
from .detect import FURNITURE
from .phones import qr
from .store import in_view
from .watcher import draw_box

tools.load_pages()
MAX_FPS = 15
TILE = 640       # width of the small pictures
MOST_STILLS = 24
LIMITS = {"/api/frame": 8 << 20, "/api/fridge": 8 << 20, "/api/paper": 12 << 20, "/api/scan/frame": 2 << 20, "/api/audio": 1 << 20, **tools.LIMITS}
# Types are spelled out because Windows takes its guesses from the registry, which is often wrong about .js.
PAGES = {"/": ("index.html", "text/html"), "/memory": ("memory.html", "text/html"), "/settings": ("settings.html", "text/html"),
         "/control": ("control.html", "text/html"), "/control.js": ("control.js", "text/javascript"),
         "/rewind": ("rewind.html", "text/html"), "/rewind.js": ("rewind.js", "text/javascript"), "/records": ("records.html", "text/html"), "/records.js": ("records.js", "text/javascript"),
         "/tools": ("tools.html", "text/html"), "/tools.js": ("tools.js", "text/javascript"),
         **{f"/tools-{name}.js": (f"tools-{name}.js", "text/javascript") for name in tools.MODULES},
         "/phone": ("phone.html", "text/html"), "/phone.js": ("phone.js", "text/javascript"), "/line.js": ("line.js", "text/javascript"),
         "/pocket": ("pocket.html", "text/html"), "/pocket.js": ("pocket.js", "text/javascript"), "/pocket.css": ("pocket.css", "text/css"),
         "/typing.js": ("typing.js", "text/javascript"), "/camera": ("camera.html", "text/html"), "/camera.js": ("camera.js", "text/javascript"),
         "/shared.js": ("shared.js", "text/javascript"), "/memory.js": ("memory.js", "text/javascript"),
         "/settings.js": ("settings.js", "text/javascript"), "/app.js": ("app.js", "text/javascript"),
         "/recorder.js": ("recorder.js", "text/javascript"), "/sw.js": ("sw.js", "text/javascript"),
         "/icon-192.png": ("icon-192.png", "image/png"), "/icon-512.png": ("icon-512.png", "image/png"),
         "/style.css": ("style.css", "text/css")}
LOOPBACK = ("127.0.0.1", "localhost", "::1")


def wav(samples, rate):
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return out.getvalue()


def own_address():
    """This computer's address on the local network. Nothing is sent: UDP connect only picks a route."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
        except OSError:
            return socket.gethostname()


class Feed:
    """Encodes each camera frame at most once, however many pages are watching."""

    def __init__(self, store, watcher):
        self.store, self.watcher = store, watcher
        self.lock = threading.Lock()
        self.key, self.jpeg = None, None
        self.tile_lock, self.tile_key, self.tile_jpeg = threading.Lock(), None, None

    def tile(self):
        """A small picture as it is now, for pages that show all cameras side by side. None if there is none."""
        frame, sequence = self.watcher.camera.latest()
        if frame is None or self.store.ghost:
            return None
        with self.tile_lock:
            if sequence != self.tile_key:
                self.tile_key, self.tile_jpeg = sequence, self._draw(frame, TILE, 70)
            return self.tile_jpeg

    def _placeholder(self, words):
        frame = np.zeros((540, 960, 3), np.uint8)
        if words:
            (w, _), _ = cv2.getTextSize(words, cv2.FONT_HERSHEY_SIMPLEX, 0.8, 1)
            cv2.putText(frame, words, ((960 - w) // 2, 275), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (150, 150, 150), 1, cv2.LINE_AA)
        return encode_jpeg(frame)

    def next(self, after):
        """(key, jpeg): waits briefly for something newer than `after`."""
        if self.store.ghost:
            time.sleep(0.5)
            return self._cached("ghost", lambda: self._placeholder("ghost mode"))
        if not self.watcher:
            time.sleep(0.5)
            return self._cached("none", lambda: self._placeholder("no camera"))
        frame, sequence = self.watcher.camera.wait(after if isinstance(after, int) else -1, 1.0)
        if frame is None or self.store.ghost:
            return self._cached("waiting", lambda: self._placeholder("" if self.store.ghost else "waiting for the camera"))
        return self._cached(sequence, lambda: self._draw(frame))

    def _cached(self, key, make):
        with self.lock:
            if key != self.key:
                self.key, self.jpeg = key, make()
            return key, self.jpeg

    def _draw(self, frame, widest=1280, quality=75):
        width = frame.shape[1]
        scale = min(1.0, widest / width)
        image = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else frame.copy()
        for name, _, box, taught in self.watcher.boxes():
            if name in FURNITURE:
                continue
            draw_box(image, box, name, (90, 200, 120) if taught else (180, 180, 180) if name == "person" else (60, 190, 255))
        return encode_jpeg(image, quality)


class BrowserVoice(threading.Thread):
    """Wake phrase and replies for sound that arrives from the web page."""

    def __init__(self, app):
        super().__init__(name="browser-voice", daemon=True)
        self.app = app
        self.blocks = queue.Queue(maxsize=200)
        self.problem = None
        self.talk = None    # until the models are loaded

    @property
    def level(self):
        """How loud the microphone is just now, 0 to 1."""
        return self.talk.ears.level if self.talk else 0.0

    @property
    def last_heard(self):
        """The last sentence ignored for not having my name in it. Kept in memory only."""
        return self.talk.last_heard if self.talk else ""

    def listen_now(self, seconds=8):
        """Take the next sentence as a command without "hey Cheddar". False if I'm not ready to listen yet."""
        if self.talk:
            self.talk.listen_now(seconds)
        return self.talk is not None

    def push(self, samples, rate):
        try:
            self.blocks.put_nowait((samples, rate))
        except queue.Full:
            pass

    def run(self):
        from . import models
        from .voice import Conversation, Ears, Resampler
        try:
            if models.missing(models.VOICE):
                self.app.note("cheddar: I'm downloading what I need to hear and speak. It's about 850 MB, only this once.")
                for name in models.VOICE:
                    models.fetch(name)
                self.app.note("cheddar: Ready. Say: hey Cheddar, then your question.")
            ears = Ears()
        except Exception as error:
            self.problem = str(error)
            return
        talk = self.talk = Conversation(self.app.assistant, ears, self.app.speak_in_browser, self.app.note)
        talk.behind = lambda: not self.blocks.empty()
        convert, converts_from = None, None
        while True:
            samples, rate = self.blocks.get()
            try:
                if rate != converts_from:
                    convert, converts_from = Resampler(rate), rate
                for sentence in ears.feed(convert(samples)):
                    talk.hear(sentence)
                if talk.quit:
                    self.app.on_quit()
            except Exception as error:  # one bad sentence must not make Cheddar deaf
                self.problem = f"{type(error).__name__}: {error}"


class App:
    """State shared by all requests."""

    def __init__(self, assistant, host="127.0.0.1", port=8000, quiet=False, on_quit=lambda: None, mouth=None,
                 also=None, remember=lambda **changes: None, alerts=None):
        """`also` is another name this page is reached by, such as the one `tailscale serve` gives. It needs the key."""
        self.assistant, self.store, self.house = assistant, assistant.store, assistant.house
        self.host, self.port, self.quiet, self.on_quit = host, port, quiet, on_quit
        self.remember = remember        # keeps an option for the next start
        self.alerts = alerts or Alerts(self.store, self.house)
        self.listen_with = None         # changes this computer's microphone
        self.updates = None             # new versions
        self.card = None                # the graphics card, once somebody wanted to know
        self.boot = secrets.token_hex(4)    # tells a page that I was started again
        self.feeds = {}                 # Watcher: Feed
        self.no_feed = Feed(self.store, None)
        self.stills = {}                # pictures frozen while somebody draws on them
        self.lines = deque(maxlen=60)
        self.line_number = 0
        self.lock = threading.Lock()
        self.ask_lock = threading.Lock()
        self.outbox = deque(maxlen=8)   # speech the browser has not collected yet
        self.speech = {}
        self.mouth = mouth              # made on first use
        self.mouth_lock = threading.Lock()
        self.voice = None               # listens to the browser's microphone
        self.local_voice = None         # listens to this computer's
        self.browser_seen = 0.0
        self.listening_device = None   # which browser that microphone belongs to
        self.key = self.also = None
        if host not in LOOPBACK:
            self._need_key()
        if also:
            self.open_at(also)
        self.server = None
        assistant.on_forget.append(self.forget)

    def _need_key(self):
        self.key = self.store.get_state("web_key")
        if not self.key:
            self.key = secrets.token_urlsafe(16)
            self.store.set_state("web_key", self.key)

    def open_at(self, name):
        """Also answer to this name, for whoever has the key."""
        self._need_key()
        self.also = name.lower()

    def feed(self, camera=None, room=None):
        """The Feed of a camera, or of the first one in a room, or of the first one."""
        cameras = self.house.watchers if self.house else []
        watcher = next((w for w in cameras if w.name == camera), None) or next((w for w in cameras if w.room == room), None)
        watcher = watcher or next(iter(cameras), None)
        if watcher is None:
            return self.no_feed
        self.feeds = {w: f for w, f in list(self.feeds.items()) if w in cameras}
        return self.feeds.setdefault(watcher, Feed(self.store, watcher))

    def freeze(self, pictures):
        """Keep {camera: frame} for as long as somebody is drawing on them. Returns {camera: number}."""
        with self.lock:
            numbers = {}
            for watcher, frame in pictures.items():
                numbers[watcher] = secrets.token_hex(8)
                self.stills[numbers[watcher]] = (watcher.name, frame)
            while len(self.stills) > MOST_STILLS:
                self.stills.pop(next(iter(self.stills)))
            return numbers

    def forget(self):
        with self.lock:
            self.stills.clear()
            self.lines.clear()
            self.speech.clear()
            self.outbox.clear()

    # -- running ---------------------------------------------------------------------

    def start(self):
        app = self
        if self.assistant.tools.phones:
            self.assistant.tools.phones.connect(self)

        class Handler(_Handler):
            pass
        Handler.app = app

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            address_family = socket.AF_INET6 if ":" in app.host else socket.AF_INET
            # On Windows "reuse" would let two Cheddars share the port.
            allow_reuse_address = sys.platform != "win32"
        self.server = Server((self.host, self.port), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.1,), name="web", daemon=True).start()

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()

    @property
    def url(self):
        if self.host in ("0.0.0.0", "::"):
            host = own_address()
        else:
            host = "localhost" if self.host in ("127.0.0.1", "localhost") else f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}/" + (f"?key={self.key}" if self.key and self.host not in LOOPBACK else "")

    def show(self, part=""):
        """Open my page on this computer's screen: "call" is a part of the first page, "rewind#..." another page."""
        page, _, part = part.lstrip("/").rpartition("#")
        from .pc import Computer
        host = "localhost" if self.host in ("127.0.0.1", "localhost", "0.0.0.0", "::") else self.host
        Computer._hand_over(f"http://{host}:{self.port}/{page}" + (f"?key={self.key}" if self.key and self.host not in LOOPBACK else "") + (f"#{part}" if part else ""))

    @property
    def other_url(self):
        """The address for elsewhere, if there is one."""
        return f"https://{self.also}/?key={self.key}" if self.also else None

    # -- conversation -------------------------------------------------------------------

    def note(self, line, snapshot=None):
        with self.lock:
            self.line_number += 1
            self.lines.append({"n": self.line_number, "text": line, "snapshot": snapshot})

    def ask(self, words):
        with self.ask_lock:
            self.note(f"you: {leaked.hidden(words)}")
            reply = self.assistant.handle(words)
            self.note(f"cheddar: {reply.text}", reply.snapshot)
        if reply.quit:
            self.on_quit()
        return reply

    @property
    def browser_listening(self):
        return time.time() - self.browser_seen < 3

    def sound_of(self, words):
        """(samples, rate) of my voice saying this."""
        with self.mouth_lock:
            if self.mouth is None:
                from .voice import Mouth
                self.mouth = Mouth()
            return self.mouth.say(words)

    def speak_in_browser(self, words):
        """Queue speech for the page. Returns its length in seconds."""
        if self.quiet:
            return 0.0
        samples, rate = self.sound_of(words)
        name = secrets.token_hex(8)
        with self.lock:
            self.speech[name] = wav(samples, rate)
            self.outbox.append(name)
            for old in list(self.speech)[:-8]:
                del self.speech[old]
        return len(samples) / rate

    def collect(self):
        with self.lock:
            waiting = list(self.outbox)
            self.outbox.clear()
        return waiting

    @property
    def listener(self):
        """Whichever microphone is in use, or None."""
        return self.voice if self.browser_listening else self.local_voice

    def state(self, after):
        ghost = self.store.ghost
        if ghost:
            self.stills.clear()
        things, furniture, known = [], [], self.store.known()
        for r in self.store.objects():
            if r["name"] in FURNITURE:
                if in_view(r):
                    furniture.append(r["name"])
            else:
                things.append(api.thing_dict(self, r, known))
        with self.lock:
            lines = [entry for entry in self.lines if entry["n"] > after]
        cameras = [{"name": w.name, "room": w.room, "status": "off" if ghost else w.camera_status(), "device": w.camera.is_browser,
                    "dark": w.dark} for w in (self.house.watchers if self.house else ())]
        rooms = [{"name": r.name, "people": r.people} for r in (self.house.rooms if self.house else ())]
        ears = self.listener
        problems = [w.problem for w in self.house.watchers] if self.house else []
        return {
            "ghost": ghost, "cameras": cameras, "rooms": rooms, "can_join": bool(self.house and self.house.make),
            "things": things, "furniture": sorted(set(furniture)), "lines": lines,
            "problem": next(filter(None, [*problems, self.voice.problem if self.voice else None]), None), **api.summary(self),
            "call": self.assistant.calls.status() if self.assistant.calls else None, "gaming": bool(self.assistant.gaming and self.assistant.gaming.on),
            "voice": ears and {"level": round(float(ears.level), 2), "heard": ears.last_heard, "addressed": False},
        }


class _Handler(BaseHTTPRequestHandler):
    app = None
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "Cheddar", ""
    timeout = 30

    def log_message(self, *args):
        pass

    # -- who is asking --------------------------------------------------------------------

    def _allowed(self, query):
        try:
            host = urlsplit("//" + self.headers.get("Host", "")).hostname or ""
        except ValueError:
            return False
        if self.app.host in LOOPBACK:
            passed_on = any(h.lower().startswith(("x-forwarded", "x-real-ip", "forwarded", "via", "cf-")) for h in self.headers)
            if host in LOOPBACK and not passed_on:
                return True  # somebody at this computer
            if self.app.also is None or host != self.app.also:
                return False
        # Not http.cookies: that gives up on all of them if another program on this computer has set an odd one.
        jar = dict(c.strip().partition("=")[::2] for c in self.headers.get("Cookie", "").split(";"))
        given = query.get("key", [jar.get("key", "")])[0]
        return hmac.compare_digest(given.encode(), self.app.key.encode())

    # -- replies ------------------------------------------------------------------------------

    def _headers(self, status, kind, length=None, extra=()):
        self.answered = True
        self.send_response(status)
        self.send_header("Content-Type", kind)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; frame-ancestors 'none'")
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()

    def _send(self, body, kind="application/json", status=200, extra=()):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self._headers(status, kind, len(body), extra)
        self.wfile.write(body)

    def _error(self, status, message):
        self.close_connection = True
        self._send({"error": message}, status=status)

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (ConnectionError, TimeoutError):
            self.close_connection = True  # the page was closed

    # -- GET -------------------------------------------------------------------------------------

    def do_GET(self):
        self._answer(self._get)

    def do_POST(self):
        self._answer(self._post)

    def _answer(self, work):
        self.answered = False
        try:
            work()
        except (ConnectionError, TimeoutError):
            raise
        except Exception as error:  # the page needs a sentence, not silence
            logging.getLogger("cheddar").error("web page: %s: %s", type(error).__name__, error)
            self.close_connection = True
            if not self.answered:
                self._error(500, "Something went wrong inside me. Try again.")

    def _get(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        if not self._allowed(query):
            return self._error(403, "Open the exact address Cheddar printed when it started.")
        path = url.path
        if path == "/api/line":
            return self._line()
        if path in PAGES:
            extra = []
            if "key" in query:
                extra.append(("Set-Cookie", f"key={self.app.key}; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000"))
            file, kind = PAGES[path]
            body = resources.files("cheddar").joinpath("web", file).read_bytes()
            return self._send(body, kind + ("; charset=utf-8" if kind.startswith("text") else ""), extra=extra)
        if path == "/manifest.json":
            # An iPhone keeps the page on its Home Screen apart from Safari, so that one needs the key again.
            icons = [{"src": f"/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png"} for n in (192, 512)]
            return self._send({"name": "Cheddar", "short_name": "Cheddar", "display": "standalone", "icons": icons, "id": "/",
                               "start_url": "/" + (f"?key={self.app.key}" if self.app.key else ""), "scope": "/",
                               "background_color": "#f6f4ef", "theme_color": "#f6f4ef"}, "application/manifest+json")
        first = {k: v[0] for k, v in query.items()}
        if path in tools.FILES:
            try:
                body, kind = tools.FILES[path](self.app, first)
            except api.Refused as error:
                return self._error(error.status, str(error))
            return self._send(body, kind)
        if path == "/spotify":
            return self._send(control.spotify_back(self.app, first), "text/html; charset=utf-8")
        if path == "/stream":
            return self._stream(self.app.feed(first.get("camera"), first.get("room")))
        if path == "/call.jpg":
            return self._call_pictures()
        if path == "/board.jpg":
            calls = self.app.assistant.calls
            jpeg = calls.still(first.get("id")) if calls else None
            return self._send(jpeg, "image/jpeg") if jpeg else self._error(404, "That picture isn't there any more.")
        if path.startswith("/tape/"):
            jpeg = self.app.assistant.rewind and self.app.assistant.rewind.picture(path[len("/tape/"):])
            return self._send(jpeg, "image/jpeg") if jpeg else self._error(404, "I don't have that picture any more.")
        if path == "/view":
            feed = self.app.feed(first.get("camera"))
            jpeg = feed.tile() if feed.watcher else None
            return self._send(jpeg, "image/jpeg") if jpeg else self._error(404, "No picture just now.")
        if path == "/phones.png":
            if not self.app.other_url:
                return self._error(404, "Phones can't open my page yet.")
            return self._send(qr(self.app.other_url), "image/png")
        if path == "/api/state":
            after = query.get("after", ["0"])[0]
            return self._send(self.app.state(int(after) if after.isdecimal() else 0))
        if path in api.READS:
            status, answer = api.run(api.READS, path, self.app, first)
            return self._send(answer, status=status)
        if path.startswith("/snapshot/"):
            jpeg = api.picture(self.app, path[len("/snapshot/"):], first.get("as", "marked"), api.box_in(first.get("box", "")))
            return self._send(jpeg, "image/jpeg") if jpeg else self._error(404, "No such picture.")
        if path.startswith("/api/still/"):
            jpeg = api.still_jpeg(self.app, path[len("/api/still/"):])
            return self._send(jpeg, "image/jpeg") if jpeg else self._error(404, "That picture is gone. Try again.")
        if path.startswith("/api/speech/"):
            sound = self.app.speech.get(path[len("/api/speech/"):])
            return self._send(sound, "audio/wav") if sound else self._error(404, "No such sound.")
        self._error(404, "There is nothing here.")

    def _stream(self, feed):
        self._headers(200, "multipart/x-mixed-replace; boundary=frame", extra=[("Connection", "close")])
        self.close_connection = True
        key = None
        while True:
            started = time.time()
            key, jpeg = feed.next(key)
            self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpeg) + jpeg + b"\r\n")
            time.sleep(max(0.0, 1 / MAX_FPS - (time.time() - started)))

    def _call_pictures(self):
        """What the friend's camera sees, for as long as the call lasts."""
        calls = self.app.assistant.calls
        number, jpeg = calls.next_picture(0) if calls else (0, None)
        if jpeg is None:
            return self._error(404, "There are no pictures.")
        self._headers(200, "multipart/x-mixed-replace; boundary=frame", extra=[("Connection", "close")])
        self.close_connection = True
        while jpeg:
            self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpeg) + jpeg + b"\r\n")
            number, jpeg = calls.next_picture(number)

    # -- POST --------------------------------------------------------------------------------------

    def _post(self):
        url = urlsplit(self.path)
        if not self._allowed(parse_qs(url.query)) or self.headers.get("X-Cheddar") != "1":
            return self._error(403, "Not allowed.")
        length = self.headers.get("Content-Length", "")
        if not length.isdecimal() or int(length) > LIMITS.get(url.path, 64 << 10):
            # Hanging up on somebody who is still sending would lose the answer, so listen to a reasonable amount of it.
            left = min(int(length), 16 << 20) if length.isdecimal() else 0
            while left > 0 and (part := self.rfile.read(min(left, 64 << 10))):
                left -= len(part)
            return self._error(413, "That is too big.")
        body = self.rfile.read(int(length))
        if url.path in api.WRITES:
            status, answer = api.run(api.WRITES, url.path, self.app, self._json(body))
            return self._send(answer, status=status)
        action = {"/api/frame": self._frame, "/api/audio": self._audio, "/api/say": self._say}.get(url.path)
        if action is None:
            return self._error(404, "There is nothing here.")
        action(body)

    def _line(self):
        """A phone that stays connected, so that it can ring (handset.py)."""
        origin = self.headers.get("Origin")
        if origin and urlsplit(origin).netloc != self.headers.get("Host"):      # some other website, in a browser at this computer
            return self._error(403, "Not allowed.")
        phones = self.app.assistant.tools.phones
        if phones is None:
            return self._error(409, "I can't do that in this mode.")
        try:
            phones.lines.serve(self)
        except CheddarError as error:
            self._error(400, str(error))

    def _json(self, body):
        try:
            data = json.loads(body)
            return data if isinstance(data, dict) else {}
        except (ValueError, RecursionError):
            return {}

    def _frame(self, body):
        app = self.app
        if app.store.ghost:
            return self._send({"ghost": True})
        source = "device:" + self.headers.get("X-Device", "")
        camera = next((w.camera for w in (app.house.watchers if app.house else ()) if w.camera.given == source), None)
        if camera is None:
            return self._error(409, "This device isn't one of my cameras any more. Press Use this device to add it again.")
        frame = decode_jpeg(body)
        if frame is None:
            return self._error(400, "That isn't a picture I can read.")
        camera.push(frame)
        self._send({"ghost": False})

    def _audio(self, body):
        app = self.app
        rate = self.headers.get("X-Rate", "")
        if not rate.isdecimal() or not 8000 <= int(rate) <= 192000 or len(body) % 2:
            return self._error(400, "That isn't sound I can read.")
        with app.lock:
            device = self.headers.get("X-Device", "")
            if app.browser_listening and device != app.listening_device:  # two microphones in one stream are noise
                return self._send({"say": [], "taken": True})
            app.listening_device = device
            if app.voice is None:
                app.voice = BrowserVoice(app)
                app.voice.start()
        app.browser_seen = time.time()
        if body:
            app.voice.push(np.frombuffer(body, "<i2").astype(np.float32) / 32768, int(rate))
        self._send({"say": app.collect()})

    def _say(self, body):
        words = self._json(body).get("text")
        if not isinstance(words, str) or not words.strip():
            return self._error(400, "Say something.")
        reply = self.app.ask(words.strip()[:1000])
        self._send({"text": reply.text, "snapshot": reply.snapshot})
