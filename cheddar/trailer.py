"""A trailer from the best moments of the clips, cut on the beat of a piece of music that the user chooses.

The moments are found by themselves and can be unticked and moved on the page. Each becomes a small video of exactly so many pictures, the small
videos are joined without encoding them again, and then the sound is mixed: the game quiet under the music. It runs on a thread with low priority,
waits while a game runs, and writes a new file next to the clips.
"""

import logging
import os
import subprocess
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from . import CheddarError, beats, moments, pc, titles
from .camera import encode_jpeg
from .store import GhostModeError

log = logging.getLogger("cheddar")

LENGTH, SHORTEST, LONGEST = 45, 10, 180         # seconds
TITLE = 2.5             # seconds of a title without music
EVEN = 3.0              # seconds of a moment without music
APART = 4.0             # seconds between two moments of one video
MOST = 60               # moments to choose from, which fill the longest trailer
VIDEOS = (".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".ts")
MUSIC = (".mp3", ".wav", ".m4a", ".flac", ".ogg", ".opus", ".aac", ".wma")


class Stopped(Exception):
    pass


def plan(found, lengths, total, music=None, title=False):
    """[(moment or None for the title, where it begins in its video, from, until)]. The last two are seconds of the trailer.

    `found`: the moments in their order. `lengths`: {file: seconds}. `music`: (seconds between beats, the first beat, how loud each beat is)."""
    def beat(t):
        period, first, _ = music
        return first + round((t - first) / period) * period

    parts, used, t = [], {}, 0.0
    last = total - (TITLE if title else 0)
    if music:
        last = beat(last)
    if title:
        period, first, _ = music or (TITLE, 0, None)
        t = first + int(np.ceil((2.0 - first) / period)) * period if music else TITLE
        parts.append((None, 0.0, 0.0, t))
    for m in found:
        if last - t < 0.4:
            break
        if music:
            period, first, loud = music
            k = round((t - first) / period)
            count = 2 if loud[min(max(k, 0), len(loud) - 1)] >= np.median(loud) else 4       # short ones where the music is loud
            while count * period < 0.9:
                count *= 2
            while count * period > 5 and count > 1:
                count //= 2
            end = first + (k + count) * period
        else:
            end = t + EVEN
        end = last if last - end < 0.8 else end
        long = end - t
        if lengths[m["file"]] < long:
            continue
        start = min(max(m["at"] - 0.6 * long, 0.0), lengths[m["file"]] - long)
        if any(start < b and start + long > a for a, b in used.get(m["file"], ())):
            continue            # it would show a second that is in it already
        used.setdefault(m["file"], []).append((start, start + long))
        parts.append((m, start, t, end))
        t = end
    if title and parts[-1][0]:
        parts.append((None, 0.0, t, t + TITLE))
    return parts


def fill(found, lengths, total, music=None, title=False):
    """The plan with the strongest moments that it takes to fill the length, in the order in which they are. `found`: see `plan`."""
    strongest = sorted(found, key=lambda m: -m["score"])
    for count in range(1, len(found) + 1):
        best = {m["id"] for m in strongest[:count]}
        parts = plan([m for m in found if m["id"] in best], lengths, total, music, title)
        if parts and parts[-1][3] >= total - 1:
            break
    return parts


def _lower(process):
    """Let everything else on the computer go first."""
    try:
        if pc.WINDOWS:
            import ctypes
            ctypes.windll.kernel32.SetPriorityClass(int(process._handle), 0x4000)
        else:
            os.setpriority(os.PRIO_PROCESS, process.pid, 10)
    except OSError:
        pass


def chosen(path, kinds, what):
    """The path of a file that the user typed in, checked."""
    path = str(path).strip().strip('"').strip()
    file = Path(path)
    if not path or not file.is_absolute() or file.suffix.lower() not in kinds or not file.is_file():
        raise CheddarError(f"I don't find that {what}. Give the whole path, for example C:\\Users\\you\\Videos\\file{kinds[0]}.")
    return str(file)


class Trailers:
    """`tool()`: the ffmpeg of the recording. `tell(words)`: says that it is ready. `playing()`: is a game running?"""

    def __init__(self, store, tool, clips, tell, playing=lambda: False, clock=time.time):
        self.store, self.tool, self.clips, self.tell, self.playing, self.clock = store, tool, clips, tell, playing, clock
        self.stopping, self.thread, self.lock = threading.Event(), None, threading.Lock()
        self.found, self.stills = [], {}        # the moments, and a small picture of each
        self.progress, self.doing, self.trouble, self.made = None, "", "", ""

    # -- what the user chose --------------------------------------------------------------------------------------------

    @property
    def settings(self):
        return {"files": [], "music": "", "title": "", "length": LENGTH, "fps": 0, **self.store.get_state("trailer", {})}

    def set(self, **changes):
        if self.store.ghost:
            raise GhostModeError
        if "music" in changes and changes["music"]:
            changes["music"] = chosen(changes["music"], MUSIC, "music")
        if "length" in changes:
            changes["length"] = min(LONGEST, max(SHORTEST, int(changes["length"])))
        if "fps" in changes and changes["fps"] not in (0, 30, 60):
            raise CheddarError("A trailer has 30 or 60 pictures a second.")
        if "title" in changes:
            changes["title"] = changes["title"].strip()[:80]
        self.store.set_state("trailer", {**self.settings, **changes})

    def add_file(self, path):
        path = chosen(path, VIDEOS, "video")
        if path not in self.settings["files"]:
            self.set(files=[*self.settings["files"], path][-40:])
            self.found, self.stills = [], {}

    def remove_file(self, path):
        self.set(files=[f for f in self.settings["files"] if f != path])
        self.found, self.stills = [], {}

    def videos(self):
        clips = [r["file"] for r in reversed(self.clips.rows()) if not r.get("bug")]
        return list(dict.fromkeys([*clips, *(f for f in self.settings["files"] if Path(f).is_file())]))

    def arrange(self, order):
        """The moments as the page has them now: [(id, ticked)] in their new order."""
        rows = {m["id"]: m for m in self.found}
        if sorted(n for n, _ in order) != sorted(rows):
            raise CheddarError("The moments have changed. Look at them again.")
        self.found = [{**rows[n], "on": bool(on)} for n, on in order]

    # -- the work -----------------------------------------------------------------------------------------------------

    def find(self):
        self._begin(self._find)

    def make(self, length=None):
        if length:
            self.set(length=length)
        self._begin(self._make)

    def _begin(self, work):
        if self.store.ghost:
            raise CheddarError("Ghost mode is on, so I don't make videos.")
        if self.playing():
            raise CheddarError("Not while a game runs. Ask me after.")
        tool = self.tool()
        if not tool.installed:
            if not tool.possible:
                raise CheddarError("I can only make trailers on Windows.")
            tool.install()
            raise CheddarError("I'm downloading what I need for that first. Ask again in a few minutes.")
        if not self.videos():
            raise CheddarError("There are no clips yet. Say clip that while you play, or add a video on my Tools page.")
        with self.lock:
            if self.progress is not None:
                raise CheddarError("I'm still working on the trailer.")
            self.progress, self.trouble, self.made = 0, "", ""
            self.stopping.clear()
            self.thread = threading.Thread(target=self._work, args=(work, tool), name="trailer", daemon=True)
            self.thread.start()

    def _work(self, work, tool):
        try:
            work(tool)
        except Stopped:
            pass
        except (CheddarError, GhostModeError) as error:
            self.trouble = str(error) or "Ghost mode is on, so I stopped."
        except Exception:
            log.exception("the trailer failed")
            self.trouble = "I couldn't make the trailer. Is the disk full?"
        finally:
            self.progress, self.doing = None, ""
        if self.trouble and not self.stopping.is_set():
            self.tell(self.trouble)

    def _wait(self):
        """Between two steps: not while a game runs, and not on once somebody said stop."""
        while self.playing() and not self.stopping.is_set():
            self.doing = "Waiting until your game is over."
            self.stopping.wait(2)
        if self.stopping.is_set():
            raise Stopped
        if self.store.ghost:
            raise GhostModeError

    def stop_work(self):
        """True if there was something to stop."""
        busy = self.progress is not None
        self.stopping.set()
        return busy

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _find(self, tool):
        videos, found = self.videos(), []
        for n, file in enumerate(videos):
            self._wait()
            self.doing, self.progress = "Looking for the best moments.", 40 * n // len(videos)
            try:
                info = moments.probe(tool, file)
                for at, score in moments.pick(*moments.measure(tool, file, info), MOST, APART):
                    found.append({"file": file, "name": Path(file).name, "at": round(at, 2), "score": score, "order": (n, at), "long": info["seconds"], "fps": info["fps"]})
            except CheddarError as error:
                log.warning("a video couldn't be looked through: %s", error)
        if not found:
            raise CheddarError("I couldn't read any of the videos.")
        best = sorted(found, key=lambda m: -m["score"])[:MOST]
        order = sorted(best, key=lambda m: m["order"])
        order.append(order.pop(order.index(best[0])))       # the strongest one last
        stills = {}
        for n, m in enumerate(order, 1):
            self._wait()
            self.progress = 40 + 10 * n // len(order)
            picture = moments.frame_at(tool, m["file"], m["at"], 240)
            if picture is not None:
                stills[n] = encode_jpeg(picture, 75)
            m.update(id=n, on=True)
        self.found, self.stills = order, stills

    def _music(self, tool, file):
        heard = tool.result([*moments.source(file), "-t", str(beats.LONGEST), "-vn", "-ac", "1", "-ar", str(beats.RATE), "-f", "f32le", "pipe:1"], seconds=300)
        samples = np.frombuffer(heard[:len(heard) // 4 * 4], np.float32)
        period, first = beats.find(samples)
        return (period, first, beats.loud(samples, period, first)), len(samples) / beats.RATE

    def _make(self, tool):
        if not self.found or any(not Path(m["file"]).is_file() for m in self.found):
            self._find(tool)
        found = [m for m in self.found if m["on"]]
        if not found:
            raise CheddarError("Tick at least one moment.")
        how = self.settings
        fps = how["fps"] or (60 if all(m["fps"] > 50 for m in found) else 30)
        with tempfile.TemporaryDirectory(prefix="cheddar-trailer-") as folder:
            folder = Path(folder)
            music, total = None, how["length"]
            if how["music"]:
                self.doing = "Listening to the music."
                music, long = self._music(tool, chosen(how["music"], MUSIC, "music"))
                total = min(total, long)
            parts = fill(found, {m["file"]: m["long"] for m in found}, total, music, bool(how["title"]))
            if not any(m for m, *_ in parts):
                raise CheddarError("The videos are too short for a trailer.")
            if how["title"]:
                (folder / "title.png").write_bytes(cv2.imencode(".png", titles.picture(how["title"]))[1].tobytes())
            for n, (m, start, begin, end) in enumerate(parts):
                self._wait()
                self.doing, self.progress = "Cutting.", 50 + 40 * n // len(parts)
                self._cut(tool, folder, f"part{n}.mov", m, start, round(end * fps) - round(begin * fps), fps, n == 0, n == len(parts) - 1)
            self._wait()
            self.doing, self.progress = "Mixing the sound.", 90
            self.made = str(self._join(tool, folder, len(parts), parts[-1][3], how["music"]))
        self.tell("The trailer is ready, next to your clips.")

    def _cut(self, tool, folder, name, m, start, frames, fps, first, last):
        """One part as its own video: exactly so many pictures, and sound of the same length."""
        long = frames / fps
        fades = (",fade=t=in:d=0.5" if first and m is None else "") + (f",fade=t=out:st={max(0.0, long - 1):.3f}:d=1" if last else "")
        silence = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        if m is None:
            inputs, sound = ["-loop", "1", "-framerate", str(fps), "-i", "title.png", *silence], "[1:a]"
        else:
            heard = moments.probe(tool, m["file"])["audio"]
            inputs = ["-ss", f"{start:.3f}", "-t", f"{long + 0.5:.3f}", *moments.source(m["file"]), *([] if heard else silence)]
            sound = "[0:a:0]" if heard else "[1:a]"
        picture = (f"[0:v:0]setpts=PTS-STARTPTS,fps={fps},scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,"
                   f"tpad=stop_mode=clone:stop_duration=2{fades}[v]")
        self._run(tool, [*inputs, "-filter_complex", f"{picture};{sound}aresample=48000,aformat=channel_layouts=stereo,apad[a]", "-map", "[v]", "-map", "[a]",
                         "-frames:v", str(frames), "-t", f"{long:.6f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-c:a", "pcm_s16le", name], folder)

    def _join(self, tool, folder, count, total, music):
        (folder / "parts.txt").write_text("".join(f"file 'part{n}.mov'\n" for n in range(count)), encoding="utf-8")
        inputs, mix = ["-f", "concat", "-i", "parts.txt"], "[0:a]anull[x]"
        if music:
            inputs += ["-t", f"{total:.3f}", *moments.source(music)]
            mix = "[0:a]volume=0.25[g];[1:a:0]aresample=48000,aformat=channel_layouts=stereo,apad[m];[g][m]amix=inputs=2:duration=first:normalize=0[x]"
        mix += f";[x]loudnorm=I=-16:TP=-1.5,afade=t=out:st={max(0.0, total - 2):.3f}:d=2[a]"
        self.clips.folder.mkdir(parents=True, exist_ok=True)
        day = datetime.fromtimestamp(self.clock())
        stem = f"Trailer {day.day} {day:%b}"
        part = self.clips.folder / f"{stem}.part.mp4"
        try:
            self._run(tool, [*inputs, "-filter_complex", mix, "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                             "-t", f"{total:.6f}", "-movflags", "+faststart", "-f", "mp4", str(part)], folder)
            target = next(p for p in (self.clips.folder / f"{stem}{n}.mp4" for n in ("", *(f" ({n})" for n in range(2, 1000)))) if not p.exists())
            part.rename(target)
            return target
        finally:
            part.unlink(missing_ok=True)

    def _run(self, tool, arguments, folder):
        said = folder / "ffmpeg.txt"
        with open(said, "wb") as errors:
            process = tool.run(["-nostdin", "-y", *arguments], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors, cwd=folder)
            try:
                _lower(process)
                late = time.monotonic() + 1200
                while process.poll() is None and time.monotonic() < late:
                    if self.stopping.wait(0.1):
                        raise Stopped
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(5)
        if process.returncode:
            log.warning("ffmpeg didn't manage that: %s", said.read_text("utf-8", "replace")[-500:].strip())
            raise CheddarError("I couldn't make the video.")
