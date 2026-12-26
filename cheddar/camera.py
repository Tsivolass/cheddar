"""Getting pictures from whatever camera there is.

Sources: a USB or built-in webcam, a network camera (RTSP or HTTP), a video or
photo file, or the browser page sending its own camera. All of them end up as one
background thread that always holds the newest frame.
"""

import os
import re
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote

import cv2
import numpy as np

from . import CheddarError

# Must be set before the first network capture is opened. UDP drops packets on
# Wi-Fi, which shows up as smeared frames.
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")

WARMUP_FRAMES = 8
WARMUP_SECONDS = 1.5
FIRST_WARMUP_SECONDS = 6.0  # an app that pretends to be a camera may stay black until it notices that somebody is watching
STALE_AFTER = 5.0  # seconds without a new frame before we stop trusting the picture

# `--camera tapo:user:password@192.168.1.20` is easier than remembering these.
BRANDS = {
    "tapo": "rtsp://{auth}{host}:554/stream1",
    "reolink": "rtsp://{auth}{host}:554/h264Preview_01_main",
    "hikvision": "rtsp://{auth}{host}:554/Streaming/Channels/101",
    "dahua": "rtsp://{auth}{host}:554/cam/realmonitor?channel=1&subtype=0",
    "amcrest": "rtsp://{auth}{host}:554/cam/realmonitor?channel=1&subtype=0",
    "eufy": "rtsp://{auth}{host}:554/live0",
}


def expand(source):
    """Turn a brand shorthand into its full address; leave anything else alone."""
    brand, _, rest = source.partition(":")
    if brand.lower() not in BRANDS or not rest:
        return source
    login, _, host = rest.rpartition("@")
    user, _, password = login.partition(":")
    auth = f"{quote(user, safe='')}:{quote(password, safe='')}@" if login else ""
    return BRANDS[brand.lower()].format(auth=auth, host=host)


def redact(source):
    """Camera addresses contain passwords; never print them."""
    return re.sub(r"(://|^\w+:)[^/@]*@", r"\1***@", str(source))


def looks_broken(frame):
    """True for the pictures a misconfigured camera produces: solid green, or black."""
    if frame is None or frame.size == 0:
        return True
    b, g, r = (float(v) for v in frame.reshape(-1, 3).mean(axis=0))
    return (g > (b + r) * 1.4 and g > 40) or max(b, g, r) < 3


def _backends():
    if sys.platform == "win32":
        return [("Media Foundation", cv2.CAP_MSMF), ("DirectShow", cv2.CAP_DSHOW)]
    if sys.platform == "darwin":
        return [("AVFoundation", cv2.CAP_AVFOUNDATION)]
    return [("V4L2", cv2.CAP_V4L2)]


def _names(code):
    """{index: name} of the cameras one backend knows, or None if that can't be told."""
    try:
        from cv2_enumerate_cameras import enumerate_cameras
        return {info.index: info.name or f"camera {info.index}" for info in enumerate_cameras(code)}
    except Exception:  # an optional nicety: without it there is plain probing
        return None


def _ways(number):
    """[(backend, code, index)] to reach the camera with this number. Windows has two systems that each count
    for themselves, and apps that pretend to be a camera, such as Camo or OBS, may exist only in the older one,
    DirectShow. Those have numbers from 700 on, which is how OpenCV writes it too."""
    ways = [(name, code, number) for name, code in _backends()]
    if len(ways) == 1:
        return ways
    if number >= cv2.CAP_DSHOW:
        return [("DirectShow", cv2.CAP_DSHOW, number - cv2.CAP_DSHOW)]
    new, old = _names(cv2.CAP_MSMF), _names(cv2.CAP_DSHOW)
    if not new or old is None or number not in new:
        return ways
    nth = [i for i in sorted(new) if new[i] == new[number]].index(number)  # two of the same kind
    same = [i for i in sorted(old) if old[i] == new[number]]
    return ways[:1] + [("DirectShow", cv2.CAP_DSHOW, i) for i in same[nth:nth + 1]]


def list_cameras():
    """[(number, name)] of cameras attached to this computer."""
    found = _names(_backends()[0][1]) or {}
    if sys.platform == "win32":
        known = list(found.values())
        for index, name in (_names(cv2.CAP_DSHOW) or {}).items():
            if name in known:
                known.remove(name)
            else:
                found[cv2.CAP_DSHOW + index] = name
    if found:
        return sorted(found.items())
    if sys.platform.startswith("linux"):
        return [(int(p.name[5:]), "camera") for p in sorted(Path("/dev").glob("video*")) if p.name[5:].isdigit()]
    return [(i, "camera") for i in range(4)]


def _open_device(index, width, height, fourcc, backend):
    capture = cv2.VideoCapture(index, backend)
    if not capture.isOpened():
        capture.release()
        return None
    if fourcc:
        # The order matters: many webcams only offer HD once they are in MJPG.
        capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter.fourcc(*fourcc))
    if width:
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return capture


def _warm(capture, seconds=None):
    """The newest picture, once there is a believable one or time is up."""
    frame, reads, until = None, 0, time.time() + (WARMUP_SECONDS if seconds is None else seconds)
    while reads < WARMUP_FRAMES or frame is not None and looks_broken(frame) and time.time() < until:
        ok, latest = capture.read()
        reads += 1
        if ok:
            frame = latest
        elif reads >= WARMUP_FRAMES:
            break
    return frame


def attempts(number, width=None, height=None, fourcc=None):
    """Every ((backend, code, index), format, width, height) worth trying, best first. What was asked for
    comes first, but a picture in another format or size beats a green one."""
    ways = _ways(number)
    usual = [(1920, 1080), (1280, 720), (640, 480)]
    sizes = [(width, height)] if width and height else usual
    formats = [fourcc] if fourcc else ["MJPG", "YUYV", None]
    asked = [(way, f, w, h) for way in ways for w, h in sizes for f in formats]
    # Last: exactly as the camera offers itself, and the format most pretend cameras use.
    others = [(way, f, w, h) for way in ways for f, w, h in
              [*((f, w, h) for w, h in dict.fromkeys(sizes + usual) for f in ("MJPG", "YUYV", None)), (None, None, None), ("NV12", 1920, 1080), ("NV12", 1280, 720)]]
    return list(dict.fromkeys(asked + others))


def open_webcam(number, width=None, height=None, fourcc=None):
    """The first combination that produces a believable picture, or None."""
    seen = set()
    for (_, backend, index), f, w, h in attempts(number, width, height, fourcc):
        capture = _open_device(index, w, h, f, backend)
        if capture is None:
            continue
        patience = WARMUP_SECONDS if backend in seen else FIRST_WARMUP_SECONDS
        seen.add(backend)
        if not looks_broken(_warm(capture, patience)):
            return capture
        capture.release()
    return None


def _open_url(url):
    capture = cv2.VideoCapture()
    capture.open(url, cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 8000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 8000])
    if not capture.isOpened():
        capture.release()
        return None
    capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return capture


class Camera:
    """Keeps the newest frame available. `source` is one of:

    "auto"       the first attached camera that gives a good picture
    "2"          that camera number
    "logitech"   an attached camera whose name contains this
    a URL, brand shorthand, or a video/photo file
    "device:x"   pictures sent by the web page on another device, which calls itself x
    """

    def __init__(self, source="auto", width=None, height=None, fourcc=None):
        self.given, self.source = str(source), expand(str(source))
        self.using = None  # the number of the attached camera that was opened
        self.options = (width, height, fourcc)
        self.frame, self.sequence, self.at = None, 0, 0.0
        self.problem = None
        self.new_frame = threading.Condition()
        self._stop = threading.Event()
        self._thread = None

    @property
    def is_browser(self):
        return self.source.startswith("device:")

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        if not self.is_browser:
            self._thread = threading.Thread(target=self._run, name="camera", daemon=True)
            self._thread.start()

    def stop(self):
        """Really let go of the device, so its light goes off."""
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=10)
        self._thread = None
        with self.new_frame:
            self.frame = None
            self.new_frame.notify_all()

    def push(self, frame):
        with self.new_frame:
            if self._stop.is_set():
                return
            self.frame, self.at = frame, time.time()
            self.sequence += 1
            self.problem = None
            self.new_frame.notify_all()

    def latest(self):
        """(frame, sequence), with frame None if there is nothing recent."""
        with self.new_frame:
            if self.frame is None or time.time() - self.at > STALE_AFTER:
                return None, self.sequence
            return self.frame, self.sequence

    def wait(self, after, timeout=1.0):
        with self.new_frame:
            self.new_frame.wait_for(lambda: self.sequence != after or self._stop.is_set(), timeout)
        return self.latest()

    def status(self):
        if self.latest()[0] is not None:
            return "working"
        if self.is_browser:
            return "not sending pictures. Open my page on that device and press Use this device"
        return self.problem or "starting"

    # -- the capture thread ------------------------------------------------------

    def _open(self):
        if "://" in self.source:
            capture = _open_url(self.source)
            if capture is None:
                raise CheddarError(f"I can't reach the network camera at {redact(self.source)}.")
            return capture
        if Path(self.source).suffix and Path(self.source).is_file():
            capture = cv2.VideoCapture(self.source)
            if not capture.isOpened():
                raise CheddarError(f"I can't read {self.source} as a video or a photo.")
            return capture
        cameras = list_cameras()
        if self.source.isdigit():
            wanted = [int(self.source)]
        elif self.source == "auto":
            wanted = [index for index, _ in cameras]
        else:
            called = self.source.lower()
            wanted = ([index for index, name in cameras if called == name.lower()]
                      or [index for index, name in cameras if called in name.lower()])
            if not wanted:
                raise CheddarError(f"I can't find a camera called {self.source}.")
        for index in wanted:
            capture = open_webcam(index, *self.options)
            if capture is not None:
                self.using = index
                return capture
        if not wanted:
            raise CheddarError("I can't find a camera on this computer.")
        raise CheddarError("I found a camera but it only gives me a black or green picture, or none. Another program may be using it. "
                           "If it is an app such as Camo, open the app first and check that it shows a picture.")

    def _run(self):
        delay = 1.0
        photo = Path(self.source).suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp", ".webp")
        while not self._stop.is_set():
            if photo:
                frame = cv2.imread(self.source)
                if frame is None:
                    self.problem = f"I can't read {self.source}."
                else:
                    self.push(frame)
                self._stop.wait(0.5)
                continue
            try:
                capture = self._open()
            except Exception as error:  # drivers fail in many ways; keep trying
                self.problem = str(error) if isinstance(error, CheddarError) else f"The camera failed ({error})."
                self._stop.wait(delay)
                delay = min(30.0, delay * 2)
                continue
            try:
                self._pump(capture)
                delay = 1.0
            except Exception as error:
                self.problem = f"The camera failed ({error})."
                self._stop.wait(delay)
                delay = min(30.0, delay * 2)
            finally:
                capture.release()

    def _pump(self, capture):
        is_file = "://" not in self.source and Path(self.source).is_file()
        pause = 1 / (capture.get(cv2.CAP_PROP_FPS) or 25) if is_file else 0
        failures = 0
        while not self._stop.is_set():
            ok, frame = capture.read()
            if not ok or frame is None:
                if is_file:
                    capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                failures += 1
                if failures > 20:
                    self.problem = "The camera stopped sending pictures. I'm trying to reconnect."
                    return
                self._stop.wait(0.05)
                continue
            failures = 0
            if frame.ndim == 2:  # infrared night mode on some cameras
                frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
            self.push(frame)
            if pause:
                self._stop.wait(pause)


def decode_jpeg(data, limit=4096):
    """A picture from the browser, or None if it is not a sane one."""
    if not data or data[:2] != b"\xff\xd8":
        return None
    frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    return None if frame is None or max(frame.shape) > limit else frame


def encode_jpeg(frame, quality=80):
    return cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()
