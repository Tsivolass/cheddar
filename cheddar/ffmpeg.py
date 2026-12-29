"""ffmpeg, the program that records the screen: getting it, how it is asked for each kind of graphics card, and running it.

It is the build of the Jellyfin project, whose versions stay where they are. It is free software (GPL 3) and runs as a program of its own.
Fetched when somebody switches the recording on, and started only while a game is in front.
"""

import hashlib
import http.client
import logging
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile

from . import CheddarError, internet, models
from .ownbrain import _tie, supported

log = logging.getLogger("cheddar")

BUILD = ("https://github.com/jellyfin/jellyfin-ffmpeg/releases/download/v7.1.1-7/jellyfin-ffmpeg_7.1.1-7_portable_win64-clang-gpl.zip",
         "6a5904b518d8aa96c999742559ea93207af2a0da883fdbad6a2af49ab6098fd9", 60044232)
ROOM = 400 << 20            # bytes that have to be free before the download
MOST_BITS = 20_000_000      # per second: a minute is 170 MB of memory at most
WIDEST = 4096               # pixels that the H.264 part of a graphics card takes
SMALL = 1280                # width of what the processor has to encode


class Tool:
    """The program itself. `program`: the path of one that is here already, for tests."""

    def __init__(self, folder=None, program=None, note=lambda line: None):
        self.folder, self.given, self.note = folder or models.folder() / "ffmpeg", program, note
        self.progress, self.trouble = None, ""      # of the download: 0 to 100, or None
        self.stopping, self.thread, self.lock = threading.Event(), None, threading.Lock()

    @property
    def path(self):
        return self.given or self.folder / "ffmpeg.exe"

    @property
    def installed(self):
        return bool(self.given) or self.path.is_file()

    @property
    def possible(self):
        return bool(self.given) or sys.platform == "win32" and supported()

    def install(self):
        """Fetches it in the background, if it isn't here."""
        if not self.possible:
            raise CheddarError("I can only record games on Windows.")
        with self.lock:
            if self.installed or self.progress is not None:
                return
            self.folder.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(self.folder).free < ROOM:
                raise CheddarError("There isn't enough space on the disk. I need 400 MB.")
            self.progress, self.trouble = 0, ""
            self.thread = threading.Thread(target=self._install, name="ffmpeg download", daemon=True)
            self.thread.start()

    def _install(self):
        try:
            self.fetch()
            self.note("I can record your games now.")
        except CheddarError as error:
            self.trouble = str(error)
        except (OSError, zipfile.BadZipFile, KeyError) as error:
            log.warning("ffmpeg couldn't be installed: %s", error)
            self.trouble = "I couldn't save the program that records. Is the disk full?"
        finally:
            self.progress = None
        if self.trouble and not self.stopping.is_set():
            self.note(self.trouble)

    def fetch(self):
        """Downloads it, checks that it is exactly the file I know, and takes the one program out of it that I need."""
        address, sha256, size = BUILD
        self.folder.mkdir(parents=True, exist_ok=True)
        packed, fresh = self.folder / "ffmpeg.part", self.folder / "ffmpeg.new"
        try:
            for attempt in range(4):
                try:
                    digest, done = hashlib.sha256(), 0
                    with internet.opened(urllib.request.Request(address), 60) as answer, open(packed, "wb") as out:
                        while chunk := answer.read(1 << 18):
                            if self.stopping.is_set():
                                raise CheddarError("I stopped the download.")
                            out.write(chunk)
                            digest.update(chunk)
                            done += len(chunk)
                            self.progress = min(99, done * 100 // size)
                    if done >= size:
                        break
                    raise ConnectionError("it broke off")
                except (OSError, http.client.HTTPException) as error:
                    if attempt == 3 or getattr(error, "errno", None) == 28:
                        raise CheddarError(internet.why(error, "the site with the program that records")) from error
                    self.stopping.wait(2 ** attempt)
            if digest.hexdigest() != sha256:
                raise CheddarError("The program that records arrived damaged, so I threw it away. Try again.")
            with zipfile.ZipFile(packed) as archive, archive.open("ffmpeg.exe") as inside, open(fresh, "wb") as out:
                shutil.copyfileobj(inside, out, 1 << 20)
            fresh.replace(self.path)
        finally:
            packed.unlink(missing_ok=True)
            fresh.unlink(missing_ok=True)

    def remove(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(2)

    def run(self, arguments, **how):
        """Start it. On Windows it can't outlive me: it ends with the job that it belongs to. Elsewhere it ends when nobody reads from it."""
        process = subprocess.Popen([str(self.path), "-hide_banner", "-loglevel", "error", *arguments], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **how)
        process.job = _tie(process)
        return process

    def result(self, arguments, feed=(), seconds=60):
        """What it writes, for a short piece of work. `feed`: pieces of bytes that it gets to read."""
        process = self.run(arguments, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, late = {}, threading.Timer(seconds, process.kill)
        readers = [threading.Thread(target=lambda name=name, pipe=pipe: out.update({name: pipe.read()}), daemon=True) for name, pipe in (("out", process.stdout), ("err", process.stderr))]
        late.start()
        try:
            for r in readers:
                r.start()
            try:
                for piece in feed:
                    process.stdin.write(piece)
                process.stdin.close()
            except OSError:         # it ended before it had read everything, and its answer says why
                pass
            for r in readers:
                r.join()
            if process.wait():
                log.warning("ffmpeg didn't manage that: %s", out["err"][-500:].decode("utf-8", "replace").strip())
                raise CheddarError("I couldn't make the video.")
            return out["out"]
        finally:
            late.cancel()
            if process.poll() is None:
                process.kill()
                process.wait(5)
            for pipe in (process.stdin, process.stdout, process.stderr):
                try:
                    pipe.close()
                except OSError:
                    pass


def even(n):
    return max(2, int(n) // 2 * 2)


def shrunk(size, widest):
    width, height = size
    scale = min(1.0, widest / width)
    return even(width * scale), even(height * scale)


def bits(size, fps):
    return int(min(MOST_BITS, max(2_000_000, size[0] * size[1] * fps * 0.1)))


def ways(place):
    """[(name, arguments)] to record a place on the screen (`monitors.Place`), what costs a game the least first. Whoever has the card in question
    gets it. The others fail at once, so they are simply tried.

    The picture stays on the graphics card where that is possible. It comes out as one MPEG transport stream with a whole picture every second."""
    fps, size = 60 if place.fast else 30, place.size
    end = lambda fps: ["-g", str(fps), "-bf", "0", "-an", "-flush_packets", "1", "-muxdelay", "0", "-muxpreload", "0", "-f", "mpegts", "pipe:1"]
    rate = lambda size, fps: ["-b:v", str(bits(size, fps)), "-maxrate", str(bits(size, fps)), "-bufsize", str(bits(size, fps))]
    device = ["-init_hw_device", f"d3d11va=dx:{place.adapter}", "-filter_hw_device", "dx"]
    part = "" if place.whole else f":offset_x={place.left}:offset_y={place.top}:video_size={size[0]}x{size[1]}"
    grab = lambda fps: f"ddagrab=output_idx={place.output}:framerate={fps}{part}"
    colours = "out_color_matrix=bt709:out_range=tv"
    named = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
    down = lambda to, kind: f"hwdownload,format=bgra,scale={to[0]}:{to[1]}:flags=fast_bilinear:{colours},format={kind}"
    small, middle = shrunk(size, SMALL), shrunk(size, 1920)
    nvidia = ["-c:v", "h264_nvenc", "-preset", "p2", "-tune", "ll", "-rc", "vbr", "-zerolatency", "1", "-delay", "0", "-forced-idr", "1"]
    amd = ["-c:v", "h264_amf", "-usage", "lowlatency", "-quality", "speed", "-rc", "vbr_latency"]
    by_hand = ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-threads", "2", "-pix_fmt", "yuv420p", *named]
    out = []
    if not place.turned:
        if size[0] <= WIDEST:
            out += [("nvidia", [*device, "-filter_complex", grab(fps), *nvidia, *rate(size, fps), *end(fps)]),
                    ("amd", [*device, "-filter_complex", grab(fps), *amd, *rate(size, fps), *end(fps)]),
                    ("intel", [*device, "-filter_complex", f"{grab(fps)},hwmap=derive_device=qsv,format=qsv,vpp_qsv=format=nv12", "-c:v", "h264_qsv", "-preset", "veryfast",
                               "-async_depth", "1", *rate(size, fps), *end(fps)])]
        else:       # a very wide screen: made smaller first
            out += [(name, [*device, "-filter_complex", f"{grab(30)},{down(middle, 'nv12')}", *card, *named, *rate(middle, 30), *end(30)]) for name, card in (("nvidia", nvidia), ("amd", amd))]
        out += [("windows", [*device, "-filter_complex", f"{grab(30)},{down(middle, 'nv12')}", "-c:v", "h264_mf", "-hw_encoding", "1", *named, *rate(middle, 30), *end(30)]),
                ("processor", [*device, "-filter_complex", f"{grab(30)},{down(small, 'yuv420p')}", *by_hand, *rate(small, 30), *end(30)])]
    x, y = place.corner
    out.append(("slow", ["-f", "gdigrab", "-framerate", "20", "-offset_x", str(x), "-offset_y", str(y), "-video_size", f"{size[0]}x{size[1]}", "-i", "desktop",
                         "-vf", f"scale={small[0]}:{small[1]}:flags=fast_bilinear:{colours}", *by_hand, *rate(small, 20), *end(20)]))
    return out


class Running:
    """One recording that is going on. `heard(bytes, when)` gets what it writes, on a thread of its own."""

    def __init__(self, tool, arguments, heard, said, clock=time.perf_counter):
        self.heard, self.clock, self.said = heard, clock, said
        with open(said, "wb") as errors:
            self.process = tool.run(["-nostdin", *arguments], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors, bufsize=0)
        self.thread = threading.Thread(target=self._read, name="recorder", daemon=True)
        self.thread.start()

    @property
    def alive(self):
        return self.process.poll() is None and self.thread.is_alive()

    def _read(self):
        try:
            while data := self.process.stdout.read(1 << 18):
                self.heard(data, self.clock())
        except Exception as error:      # what comes isn't a video, or the pipe was closed
            log.warning("reading from ffmpeg failed: %r", error)
            self.process.kill()

    def why(self):
        """What it complained about last, for the log."""
        try:
            return self.said.read_text("utf-8", "replace").strip()[-400:]
        except OSError:
            return ""

    def stop(self):
        if self.process.poll() is None:
            self.process.kill()         # there is nothing to finish, and a game may be waiting for its card
        self.process.wait(5)
        self.thread.join(5)
        self.process.stdout.close()
