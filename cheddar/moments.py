"""The moments of a video that matter: where much moves and where it is loud. And single pictures out of it, with the faces hidden.

Videos that the user added are read as plain files only (`protocol_whitelist`), so that none can make ffmpeg fetch something.
"""

import re
import subprocess

import numpy as np

from . import CheddarError
from .camera import decode_jpeg
from .faces import blur
from .owned import faceless

STEP = 0.25             # seconds between two measures
LONGEST = 20 * 60       # seconds of one video that are looked through
RATE = 8000             # of the sound, for how loud it is

_faces = None           # my own face finder, when there are no cameras


def source(path):
    """The arguments to read a file."""
    return ["-protocol_whitelist", "file,pipe", "-i", f"file:{path}"]


def probe(tool, path):
    """{"seconds", "width", "height", "fps", "audio"} of a video or a piece of music."""
    process = tool.run(["-loglevel", "info", *source(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        said = process.communicate(timeout=30)[1].decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        said = ""
    length = re.search(r"Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?)", said)
    if not length:
        raise CheddarError("I can't read that file.")
    picture = re.search(r"Stream #.*Video: (?!mjpeg|png).*?, (\d{2,5})x(\d{2,5})\b.*", said)
    rate = picture and re.search(r"([\d.]+) fps", picture[0])
    return {"seconds": int(length[1]) * 3600 + int(length[2]) * 60 + float(length[3]), "width": int(picture[1]) if picture else 0,
            "height": int(picture[2]) if picture else 0, "fps": float(rate[1]) if rate else 30.0, "audio": bool(re.search(r"Stream #.*Audio:", said))}


def measure(tool, path, info):
    """(motion, loudness): one number for every `STEP` of the video."""
    seen = tool.result([*source(path), "-t", str(LONGEST), "-an", "-vf", f"fps={1 / STEP:g},scale=64:36,format=gray", "-f", "rawvideo", "pipe:1"], seconds=600)
    frames = np.frombuffer(seen[:len(seen) // (64 * 36) * 64 * 36], np.uint8).reshape(-1, 36, 64).astype(np.int16)
    if not len(frames):
        raise CheddarError("There is no picture in that video.")
    motion = np.r_[0.0, np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2))]
    loud = np.zeros(len(motion))
    if info["audio"]:
        heard = tool.result([*source(path), "-t", str(LONGEST), "-vn", "-ac", "1", "-ar", str(RATE), "-f", "f32le", "pipe:1"], seconds=600)
        sound, part = np.frombuffer(heard[:len(heard) // 4 * 4], np.float32), int(RATE * STEP)
        found = np.sqrt((sound[:len(sound) // part * part].reshape(-1, part).astype(np.float64) ** 2).mean(axis=1))[:len(loud)]
        loud[:len(found)] = found
    return motion, loud


def pick(motion, loud, most, apart):
    """[(seconds, score)] of the strongest moments, the best first, at least `apart` seconds from each other."""
    even = lambda values: np.minimum(values / max(float(np.percentile(values, 95)), 1e-6), 1.5)
    score = np.convolve(even(motion) + even(loud), np.ones(3) / 3, "same")[:len(motion)]
    found = []
    for n in np.argsort(-score, kind="stable"):
        at = float(n * STEP)
        if len(found) < most and all(abs(at - other) >= apart for other, _ in found):
            found.append((at, float(score[n])))
    return found


def frame_at(tool, path, seconds, width):
    """The picture at that time, or None."""
    try:
        jpeg = tool.result(["-ss", f"{max(0.0, seconds):.2f}", *source(path), "-frames:v", "1", "-vf", f"scale='min({width},iw)':-2", "-q:v", "4", "-f", "mjpeg", "pipe:1"], seconds=30)
    except CheddarError:
        return None
    return decode_jpeg(jpeg) if jpeg else None


def hide_faces(a, frame):
    """A copy with every face hidden. A CheddarError if I can't make sure of that."""
    global _faces
    if a.house is not None and a.house.faces is not None:
        return faceless(a.house, frame)
    if _faces is None:
        from .faces import Faces
        try:
            _faces = Faces()
        except Exception as error:      # the model can't be fetched or started
            raise CheddarError("I can't look for faces to hide right now, so I leave the picture alone.") from error
    frame = frame.copy()
    for face in _faces(frame):
        blur(frame, face.box)
    return frame
