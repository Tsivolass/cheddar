"""Opens files for searching.py, in a process of its own: a file that takes too long, or takes the program down, costs only this process.

It is started as `python -m cheddar.filereader`. Each line on its input is {"path": ..., "picture": bool}. For each it answers with one line of JSON,
{"words": ..., "size": bytes of the picture that follows}, and then the picture as a PNG.
"""

import json
import os
import sys

import cv2

from . import contents, models, pc


def _read_words(picture):
    """The writing in a picture, if the models for that are here. They are never fetched from here."""
    if models.missing(("reader", "letters")):
        return ""
    from . import reading
    return reading.reader().text(picture)


def read(path, picture):
    """(words, picture or None)."""
    kind = contents.kind_of(path)
    if kind in contents.DOCUMENTS:
        return contents.words(path, _read_words), None
    found = contents.blend_picture(path) if kind == "blend" else contents.picture(path)
    if found is None:
        return "", None
    return _read_words(found)[:contents.LETTERS] if picture else "", contents.shrunk(found, 384)


def main():
    out = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)           # whatever a library prints mustn't get into the answers
    if pc.WINDOWS:
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)       # below normal
    else:
        os.nice(10)
    cv2.setNumThreads(1)
    for line in sys.stdin.buffer:
        asked = json.loads(line)
        try:
            words, picture = read(asked["path"], asked.get("picture", True))
            data = b"" if picture is None else cv2.imencode(".png", picture)[1].tobytes()
            answer = {"words": words, "size": len(data)}
        except Exception as error:      # anything can be wrong with a file
            answer, data = {"error": type(error).__name__, "size": 0}, b""
        out.write(json.dumps(answer).encode() + b"\n" + data)
        out.flush()


if __name__ == "__main__":
    main()
