"""Tries on a real Windows desktop what can't be tested elsewhere: watching, doing it again, and drawing on the screen. Prints what happened.

    python tools/try/screen.py

It moves the mouse and types, so leave the computer alone for two minutes. It is not part of the tests, because some of it depends on the computer.
"""

import ctypes
import os
import platform
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import numpy as np  # noqa: E402
from window import Real, until  # noqa: E402

from cheddar import desktop, keys, learned, pc, pointing, steps  # noqa: E402
from cheddar.store import Store  # noqa: E402

results = []
said = []


def attempt(function):
    print(f"\n== {function.__doc__}", flush=True)
    began = time.monotonic()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        store = Store(Path(folder) / "data")
        said.clear()
        try:
            function(Path(folder), store)
            results.append((True, function.__doc__))
        except BaseException:
            traceback.print_exc(file=sys.stdout)
            results.append((False, function.__doc__))
        finally:
            store.close()
    print(f"   {'fine' if results[-1][0] else 'FAILED'}, {time.monotonic() - began:.1f} s", flush=True)


def learner(store, read=lambda picture: ""):
    return learned.Learned(store, pc.Computer(), lambda program, title: bool(steps.screens.NEVER.search(title)), said.append, read=read)


def tell(row, more=""):
    for s in row["steps"] if row else ():
        print("  ", steps.described(s), "|", {k: v for k, v in s.items() if k in ("text", "codes", "ask", "password", "name", "control", "twin", "words", "wait", "over", "x", "y")}, "|", s["window"]["program"], s["window"]["title"][:50], s["window"]["kind"])
    print("   also said:", repr(more))


def timed(what, work):
    began = time.perf_counter()
    out = work()
    print(f"   {what}: {(time.perf_counter() - began) * 1000:.0f} ms")
    return out


def this_computer(folder, store):
    """What is there"""
    print("  ", platform.platform(), sys.version.split()[0], "screen", desktop.screen(), "admin", ctypes.windll.shell32.IsUserAnAdmin(), "caps", desktop.caps_lock())
    front = timed("the window in front", desktop.front)
    print("  ", front)
    for w in timed("all windows", desktop.windows):
        print("  ", w.program, "|", w.title[:60], "|", w.kind, w.box, w.scale, "out of reach:", desktop.out_of_reach(w))
    picture, corner = timed("a picture of everything", lambda: desktop.picture(desktop.screen()))
    print("  ", None if picture is None else (picture.shape, float(picture.mean())), corner)
    assert picture is not None


def hooks(folder, store):
    """Hearing the mouse and the keyboard, theirs and mine"""
    real, events = Real(folder), []
    listener = desktop.Listener(events.append, pictures=True)
    try:
        real.click("Cancel")
        real.types("aB1")
        desktop.move(*real.middle("Cancel"))
        desktop.button("left", True)
        desktop.button("left", False)
        desktop.wheel(-2)
        keys.press("f7")
        time.sleep(0.5)
    finally:
        listener.stop()
        real.close()
    for e in events:
        print("  ", e.kind, (e.x, e.y), e.code, "mine" if e.mine else "theirs", e.window and e.window.title[:30], e.picture is not None and e.picture.shape, "layout", hex(e.layout or 0), "secret" if e.secret else "",
              repr(desktop.letter(e)) if e.kind == "key" else "")
    assert [e.mine for e in events if e.kind == "press"] == [False, True] and [e.code for e in events if e.kind == "wheel"] == [-2.0]


def once_and_again(folder, store):
    """Shown once in a small window, then done again: moved, from behind another window, and with a button missing"""
    real, part = Real(folder), learner(store)
    try:
        print("  ", part.watch("export it"), "sign shown:", part.recorder.sign.shown)
        width = ctypes.windll.user32.GetSystemMetrics(0)
        time.sleep(0.3)
        top, _ = desktop.picture((width // 2 - 200, 0, width // 2 + 200, 40))
        print("   red pixels of the sign in a picture, should be 0:", int((np.abs(top.astype(int) - desktop.RED).max(2) < 30).sum()))
        real.click("Export audio")
        real.click("field")
        real.types("Hello World")
        real.user(keys.Key(0x0D, 0x1C))
        real.user(keys.Key(0x0D, 0x1C, 2))
        row, more = timed("finishing", part.finish)
        tell(row, more)
        print("   the program got:", real.told("clicked"), real.told("typed"))
        for s in row["steps"]:
            if s["do"] == "write" and s["ask"]:
                part.change(row["id"], s["n"], text="Hello World", ask=False)
        row = part.get(row["id"])
        real.move(400, 330)
        timed("doing it again after the window moved", lambda: part.run(row))
        time.sleep(0.5)
        print("   the program got:", real.told("clicked"), real.told("typed"))
        assert real.told("clicked") == ["Export audio"] * 2 and len(real.told("typed")) == 2
        cover = subprocess.Popen(["notepad.exe"])
        time.sleep(4)
        print("   in front now:", desktop.front().title)
        timed("doing it again from behind", lambda: part.run(row))
        subprocess.run(["taskkill", "/f", "/pid", str(cover.pid)], capture_output=True)
        assert len(real.told("clicked")) == 3, real.told("clicked")
        real.move("drop", "Export audio")
        try:
            timed("a button that is gone", lambda: part.run(row))
            raise AssertionError("it did something")
        except learned.CheddarError as error:
            print("   it said:", error)
        assert len(real.told("clicked")) == 3, real.told("clicked")
    finally:
        part.stop()
        real.close()


def the_ring(folder, store):
    """The ring around a button, and clicks that go through it"""
    real = Real(folder)
    try:
        x, y, w, h = real.boxes["Export video"]
        area = x - 60, y - 40, x + w + 120, y + h + 120
        ring = timed("drawing it", lambda: desktop.Drawing(*desktop.ring((x, y, x + w, y + h), desktop.screen()), seconds=20))
        time.sleep(0.4)
        picture, corner = desktop.picture(area)
        rows, columns = np.nonzero(np.abs(picture.astype(int) - desktop.RING).max(2) < 12)
        print("   shown:", ring.shown, "orange pixels:", len(rows), "from", rows.size and (int(columns.min() + corner[0]), int(rows.min() + corner[1])), "wanted about", (x - 12, y - 12))
        print("   under the ring:", desktop.under(x - 10, y + h // 2))
        real.click("Export video")
        print("   the program got:", real.told("clicked"))
        ring.close()
        time.sleep(0.2)
        left = int((np.abs(desktop.picture(area)[0].astype(int) - desktop.RING).max(2) < 12).sum())
        print("   orange pixels after it closed:", left)
        assert len(rows) > 300 and real.told("clicked") == ["Export video"] and left < 20
    finally:
        real.close()


def pointing_at_it(folder, store):
    """Pointing, with somebody who stands for Claude: two steps, and a click by me"""
    real, asked = Real(folder), []

    def see(picture, request, schema):
        asked.append(picture.shape)
        name = ("Export audio", "Cancel")[len(asked) - 1]
        window = desktop.window(points.now.window.handle)
        scale = picture.shape[1] / (window.box[2] - window.box[0])
        x, y, w, h = real.boxes[name]
        return {"about": True, "done": False, "say": f"Click {name}.", "label": name, "more": len(asked) < 2,
                "box": [round(v * scale) for v in (x - window.box[0], y - window.box[1], x + w - window.box[0], y + h - window.box[1])]}
    points = pointing.Pointing(store, SimpleNamespace(available=True, send_pictures=True, _see=see), lambda program, title: False, said.append)
    try:
        time.sleep(0.5)
        window = next(w for w in desktop.windows() if w.title == "Cheddar test window")
        print("  ", timed("the first step", lambda: points.ask("how do I export this", window)), "box", points.now.box, "wanted", real.boxes["Export audio"], "ring shown:", points.now.ring.shown)
        real.click("Export audio")
        until(lambda: said)
        print("   then:", said, "box", points.now.box, "wanted", real.boxes["Cancel"])
        timed("clicking it myself", points.click)
        until(lambda: len(real.told("clicked")) == 2)
        until(lambda: points.now is None)
        print("   the program got:", real.told("clicked"))
        assert real.told("clicked") == ["Export audio", "Cancel"]
    finally:
        points.stop()
        real.close()


def a_page(folder, store):
    """A page in Edge with a field for a name and one for a password"""
    page = folder / "page.html"
    page.write_text("<title>Sign in here</title><body style='font:20px sans-serif;margin:40px'><p><input id=n autofocus size=30 aria-label=Name></p><p><input type=password size=30 aria-label=Secret></p><p><button onclick=\"document.title='Pressed '+n.value\">Continue</button></p>"
                    "<script>document.title += ' [' + [...document.querySelectorAll('input,button')].map(e => e.getBoundingClientRect()).map(r => [r.x, r.y, r.width, r.height].map(Math.round)).join(';') + ']'</script>", encoding="utf-8")
    edge = next((p for base in ("ProgramFiles(x86)", "ProgramFiles") for p in [Path(os.environ.get(base, "")) / "Microsoft/Edge/Application/msedge.exe"] if p.is_file()), None)
    if edge is None:
        print("   there is no Edge")
        return
    process, part = subprocess.Popen([str(edge), f"--user-data-dir={folder / 'profile'}", "--no-first-run", "--no-default-browser-check", "--window-position=40,40", "--window-size=900,600", page.as_uri()]), learner(store)
    hand = Real.__new__(Real)
    try:
        until(lambda: any("Sign in here" in w.title for w in desktop.windows()), 40)
        window = next(w for w in desktop.windows() if "Sign in here" in w.title)
        desktop.bring(window)
        time.sleep(3)
        print("  ", window)
        controls = desktop.Controls()
        print("   focused:", controls.focused(5))
        page_of = lambda: next((c for y in range(window.box[1] + 60, window.box[3], 40) for c in [controls.at(window.box[0] + 90, y, 3)] if c and c.kind == 50030), None)
        timed("until the browser tells about the page", lambda: until(page_of, 20))
        area = page_of()
        places = [list(map(int, one.split(","))) for one in next(w for w in desktop.windows() if "Sign in here" in w.title).title.split("[")[1].split("]")[0].split(";")]
        hand.boxes = {n: (area.box[0] + x, area.box[1] + y, w, h) for n, (x, y, w, h) in zip(("Name", "Secret", "Continue"), places)}
        for n in hand.boxes:
            for _ in range(3):
                print("   at", n, hand.middle(n), controls.at(*hand.middle(n), 3))
                time.sleep(0.4)
        part.watch("sign in")
        hand.click("Name")
        print("   focused:", controls.focused(3))
        hand.types("maria")
        hand.click("Secret")
        print("   focused:", controls.focused(3))
        hand.types("hunter")
        hand.click("Continue")
        row, more = part.finish()
        tell(row, more)
        assert "hunter" not in repr(row) and [s["do"] for s in row["steps"]] == ["click", "write", "click", "write", "click"]
        try:
            part.run(row)
            raise AssertionError("it went past the password")
        except learned.CheddarError as error:
            print("   it said:", error)
            assert "password" in str(error)
        window = next(w for w in desktop.windows() if w.program == "msedge" and w.title)
        print("   by name:", timed("asking for one by its name", lambda: controls.named(window.handle, "Name", 5)), len(controls.named(window.handle, "nothing like it", 5)))
        part.watch("only the name")
        hand.click("Name")
        hand.types("anna")
        hand.click("Continue")
        row, more = part.finish()
        tell(row, more)
        title = next(w.title for w in desktop.windows() if w.title.startswith("Pressed"))
        timed("doing it again", lambda: part.run(row))
        time.sleep(1)
        after = next(w.title for w in desktop.windows() if w.title.startswith("Pressed"))
        print("  ", title, "->", after)
        assert after.split(" - ")[0].count("anna") == title.split(" - ")[0].count("anna") + 1
    finally:
        part.stop()
        subprocess.run(["taskkill", "/f", "/t", "/pid", str(process.pid)], capture_output=True)


def a_program(folder, store):
    """Notepad: typing into it, closing it, and having it started again"""
    part, hand = learner(store), Real.__new__(Real)
    subprocess.Popen(["notepad.exe"])
    try:
        until(lambda: any(w.program.lower() == "notepad" for w in desktop.windows()), 20)
        time.sleep(2)
        window = next(w for w in desktop.windows() if w.program.lower() == "notepad")
        desktop.bring(window)
        print("  ", window, "focused:", desktop.Controls().focused(5))
        part.watch("write it down")
        hand.types("Hello there")
        row, more = part.finish()
        tell(row, more)
        subprocess.run(["taskkill", "/f", "/im", "notepad.exe"], capture_output=True)
        time.sleep(2)
        if row["steps"][0]["ask"]:
            part.change(row["id"], 0, text="Hello there", ask=False)
            row = part.get(row["id"])
        print("   what starts it:", part.computer.find_program("Notepad"))
        timed("doing it again with the program closed", lambda: part.run(row))
        print("   in front:", desktop.front().title, "focused:", desktop.Controls().focused(5))
    finally:
        part.stop()
        subprocess.run(["taskkill", "/f", "/im", "notepad.exe"], capture_output=True)


def reading_a_button(folder, store):
    """Reading what is written on a button, if the files for that can be fetched"""
    real = Real(folder)
    try:
        time.sleep(0.5)
        x, y, w, h = real.boxes["Export video"]
        picture, _ = desktop.picture((x, y, x + w, y + h))
        print("   it reads:", repr(learned.words_in(picture)))
    except (learned.CheddarError, OSError) as error:
        print("   not possible here:", error)
    finally:
        real.close()


if __name__ == "__main__":
    if not pc.WINDOWS:
        sys.exit("This is for Windows.")
    assert ctypes.sizeof(ctypes.c_void_p) == 8
    for one in (this_computer, hooks, once_and_again, the_ring, pointing_at_it, a_page, a_program, reading_a_button):
        attempt(one)
    print("\n" + "\n".join(f"{'fine  ' if good else 'FAILED'} {what}" for good, what in results))
    sys.exit(not all(good for good, _ in results))
