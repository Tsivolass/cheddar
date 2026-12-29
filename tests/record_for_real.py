"""Tries the recording on a real Windows computer: python tests/record_for_real.py [folder]

Downloads the ffmpeg that Cheddar uses, records a window that changes its colour with every way that works here, makes a clip of it, and checks its length,
its colours and that its end is the newest. Also that ffmpeg ends when its owner is killed, and that the sound code copes without a sound device.
"""

import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cheddar import desktop, ffmpeg, loopback, monitors, recorder  # noqa: E402

COLOURS = {"red": (0, 0, 255), "green": (0, 255, 0), "blue": (255, 0, 0)}      # as OpenCV has them: blue, green, red
LAST = (255, 0, 255)
WINDOW = """
import ctypes, itertools, sys, time, tkinter
ctypes.windll.shcore.SetProcessDpiAwareness(2)
window = tkinter.Tk()
window.title("Cheddar records this")
window.geometry("640x480+60+60")
window.attributes("-topmost", True)
colours, until = itertools.cycle(["#ff0000", "#00ff00", "#0000ff"]), time.monotonic() + float(sys.argv[1])
def change():
    late = time.monotonic() > until
    window.configure(bg="#ff00ff" if late else next(colours))
    if late:
        print("last", flush=True)
    else:
        window.after(700, change)
change()
window.update()
print(window.winfo_id(), flush=True)
window.after(60000, window.destroy)
window.mainloop()
"""
OWNER = """
import sys, time
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from cheddar import ffmpeg
tool = ffmpeg.Tool(Path(sys.argv[2]))
p = tool.run(["-re", "-f", "lavfi", "-i", "testsrc", "-f", "null", "-"])
print(p.pid, flush=True)
time.sleep(60)
"""


def frames(file):
    video, out = cv2.VideoCapture(str(file)), []
    while True:
        there, frame = video.read()
        if not there:
            return out, video.get(cv2.CAP_PROP_FPS)
        out.append(frame)


def like(frame, colour):
    """Is the middle of the picture this colour? Generously, since a graphics card may count colours differently."""
    height, width = frame.shape[:2]
    middle = frame[height // 2 - 20:height // 2 + 20, width // 2 - 20:width // 2 + 20].reshape(-1, 3).mean(0)
    return np.abs(middle - np.array(colour)).max() < 70


def record(tool, way, folder):
    """One recording of the window with this way only, or None if it doesn't work here."""
    store = SimpleNamespace(ghost=False, get_state=lambda key, default=None: True)
    window = subprocess.Popen([sys.executable, "-c", WINDOW, "7"], stdout=subprocess.PIPE, text=True)
    r = recorder.Recorder(store, tool, ways=lambda place: [w for w in ffmpeg.ways(place) if w[0] == way], listen=loopback.Loopback)
    try:
        inner = int(window.stdout.readline())
        api = desktop._windows_functions()
        shown = desktop.window(api.GetAncestor(inner, 2))
        time.sleep(0.5)
        place = monitors.place_of(shown.box, shown.handle)
        assert place, "the window is on no screen that I know"
        sight, begun = monitors.Sight("Colours", "colours.exe", window=shown.handle, process=1, place=place), time.monotonic()
        while time.monotonic() - begun < 11:
            r.step(sight)
            time.sleep(0.2)
            if r.trouble:
                print(f"  {way}: not here. {r.trouble}")
                return None
        if not r.recording:
            print(f"  {way}: nothing came")
            return None
        file, begun = folder / f"{way}.mp4", time.monotonic()
        cut = r.cut(8)
        cut.save(tool, file)
        took = time.monotonic() - begun
    finally:
        r.stop()
        window.kill()
        window.wait()
        window.stdout.close()
    got, fps = frames(file)
    seen = [name for name, colour in COLOURS.items() if any(like(f, colour) for f in got)]
    length = len(got) / fps
    print(f"  {way}: {cut.seconds:.1f} s, {len(got)} pictures of {got[0].shape[1]}x{got[0].shape[0]}, colours {seen}, {r.sound and file.stat().st_size // 1024} KB, saved in {took:.1f} s")
    assert abs(length - cut.seconds) < 1 and 7.5 <= cut.seconds <= 11.5, f"{way}: the length is wrong"
    assert len(seen) == 3, f"{way}: colours are missing"
    assert like(got[-1], LAST), f"{way}: the end isn't the newest"
    return file


def ends_with_its_owner(tool):
    """ffmpeg has to be gone when Cheddar is killed."""
    owner = subprocess.Popen([sys.executable, "-c", OWNER, str(Path(__file__).resolve().parents[1]), str(tool.folder)], stdout=subprocess.PIPE, text=True)
    process = int(owner.stdout.readline())
    assert monitors.running(process)
    owner.kill()
    owner.wait()
    owner.stdout.close()
    until = time.monotonic() + 10
    while monitors.running(process):
        assert time.monotonic() < until, "ffmpeg is still running"
        time.sleep(0.1)


def main(folder):
    assert sys.platform == "win32", "this is for Windows"
    tool = ffmpeg.Tool(Path(folder) / "ffmpeg")
    if not tool.installed:
        tool.fetch()
    print("ffmpeg:", tool.result(["-version"]).splitlines()[0].decode())
    print("screens:", monitors.screens())
    ends_with_its_owner(tool)
    print("ffmpeg ends with its owner")
    ears = loopback.Loopback(loopback.Sound(5))
    time.sleep(2)
    ears.stop()
    assert not ears.thread.is_alive()
    print("sound:", ears.trouble or f"{len(ears.sound.pieces)} pieces")
    done = [way for way in ("nvidia", "amd", "intel", "windows", "processor", "slow") if record(tool, way, Path(folder))]
    print("works here:", done)
    assert "slow" in done, "not even the simplest way works"


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp())
