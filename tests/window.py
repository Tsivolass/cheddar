"""A real window of another program, and somebody who uses it. For tests on Windows, and for tools/try/screen.py."""

import ctypes
import json
import subprocess
import sys
import time

from cheddar import desktop, keys


def until(what, seconds=8):
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, "that took too long"
        time.sleep(0.01)


PROGRAM = """
import json, sys, tkinter
window = tkinter.Tk()
window.title("Cheddar test window")
window.geometry("520x340+%s+%s" % (sys.argv[1], sys.argv[2]))
window.configure(bg="#f0f0f0")
out = open(sys.argv[3], "a", encoding="utf-8")
def tell(**what):
    out.write(json.dumps(what) + "\\n"); out.flush()
for n, name in enumerate(["Export video", "Export audio", "Cancel"]):
    tkinter.Button(window, text=name, width=18, command=lambda name=name: tell(clicked=name)).place(x=30 + 160 * n, y=30)
field = tkinter.Entry(window, width=40)
field.place(x=30, y=120)
hidden = tkinter.Entry(window, width=40, show="*")
hidden.place(x=30, y=160)
field.bind("<Return>", lambda e: (tell(typed=field.get()), field.delete(0, "end")))
window.bind("<Button-1>", lambda e: tell(pressed=[e.x_root, e.y_root]))
def where():
    tell(boxes={"field": [field.winfo_rootx(), field.winfo_rooty(), field.winfo_width(), field.winfo_height()],
                **{b.cget("text"): [b.winfo_rootx(), b.winfo_rooty(), b.winfo_width(), b.winfo_height()] for b in window.winfo_children() if isinstance(b, tkinter.Button)}})
def moves():
    for line in sys.stdin:
        x, y = line.strip().split(maxsplit=1)
        if x == "drop":
            window.after(0, lambda: ([b.place_forget() for b in window.winfo_children() if b.winfo_class() == "Button" and b.cget("text") == y.strip()], window.after(300, where)))
        else:
            window.after(0, lambda: (window.geometry("+%s+%s" % (x, y)), window.after(300, where)))
import threading, ctypes
threading.Thread(target=moves, daemon=True).start()
window.attributes("-topmost", True); window.after(300, lambda: window.attributes("-topmost", False))
window.after(600, where)
window.mainloop()
"""


class Real:
    """A window of another program on a real desktop."""

    def __init__(self, folder):
        self.file, script = folder / "told.jsonl", folder / "window.py"
        self.file.write_text("", encoding="utf-8")
        script.write_text("import ctypes\nctypes.windll.shcore.SetProcessDpiAwareness(2)\n" + PROGRAM, encoding="utf-8")
        self.process = subprocess.Popen([sys.executable, str(script), "80", "60", str(self.file)], stdin=subprocess.PIPE, text=True)
        self.boxes = self.wait("boxes")

    def told(self, what):
        return [json.loads(line)[what] for line in self.file.read_text(encoding="utf-8").splitlines() if what in json.loads(line)]

    def wait(self, what, count=1):
        until(lambda: len(self.told(what)) >= count, 20)
        return self.told(what)[-1]

    def move(self, x, y):
        """Also move("drop", "Cancel"), which takes a button away."""
        count = len(self.told("boxes")) + 1
        self.process.stdin.write(f"{x} {y}\n")
        self.process.stdin.flush()
        self.boxes = self.wait("boxes", count)

    def middle(self, name):
        x, y, w, h = self.boxes[name]
        return x + w // 2, y + h // 2

    def user(self, *events):
        """Input that doesn't carry my mark, as if from a hand."""
        row = (keys.Input * len(events))()
        for one, event in zip(row, events):
            if isinstance(event, keys.Key):
                one.kind, one.of.key = 1, event
            else:
                one.kind, one.of.mouse = 0, event
        assert ctypes.windll.user32.SendInput(len(events), row, ctypes.sizeof(keys.Input)) == len(events)
        time.sleep(0.03)

    def click(self, name):
        x, y = self.middle(name)
        left, top, right, bottom = desktop.screen()
        self.user(keys.Mouse(desktop.share(x, left, right - left), desktop.share(y, top, bottom - top), 0, 0xC001))
        time.sleep(0.1)
        self.user(keys.Mouse(0, 0, 0, 2))
        time.sleep(0.05)
        self.user(keys.Mouse(0, 0, 0, 4))
        time.sleep(0.8)

    def types(self, words):
        for c in words:
            code = ctypes.windll.user32.VkKeyScanW(ctypes.c_wchar(c)) & 0xFF
            shift = [keys.Key(0x10, 0x2A)] if c.isupper() else []
            self.user(*shift, keys.Key(code, ctypes.windll.user32.MapVirtualKeyW(code, 0)))
            self.user(keys.Key(code, 0, 2), *([keys.Key(0x10, 0x2A, 2)] if shift else []))

    def close(self):
        self.process.kill()
        self.process.wait(10)
