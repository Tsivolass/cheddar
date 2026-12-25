"""The `cheddar` command."""

import argparse
import logging
import os
import signal
import sys
import threading
import time
from pathlib import Path

from . import CheddarError, __version__


def parser():
    p = argparse.ArgumentParser(prog="cheddar", description="Remembers where your things are.",
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog="""\
commands:
  cheddar                 watch, listen, and serve the web page
  cheddar --text          typing only: no camera, microphone or downloads
  cheddar cameras         list the cameras I can find
  cheddar camtest         try every camera setting and save a picture from each
  cheddar mics            list the microphones I can find
  cheddar mictest         check that the microphone hears you (--save keeps the recording)
  cheddar teach --name "blue mug"      learn an object without the web page
  cheddar look photo.jpg  show what I recognise in a photo
  cheddar download        fetch all the models now""")
    p.add_argument("action", nargs="?", default="run",
                   choices=["run", "cameras", "camtest", "mics", "mictest", "teach", "look", "download"], metavar="command")
    p.add_argument("file", nargs="?", help="for look: the photo")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--text", action="store_true", help="typing only")
    p.add_argument("--camera", default="auto", metavar="SOURCE",
                   help="number, part of a name, web address, video file, browser, none, or for example "
                        "tapo:user:password@192.168.1.20 (default: auto)")
    p.add_argument("--width", type=int)
    p.add_argument("--height", type=int)
    p.add_argument("--format", metavar="FOURCC", help="force a camera format such as MJPG or YUYV")
    p.add_argument("--small", action="store_true", help="use the smaller, faster, less accurate detector")
    p.add_argument("--mic", metavar="MICROPHONE", help="number or part of a name, from: cheddar mics")
    p.add_argument("--no-voice", action="store_true", help="do not use this computer's microphone")
    p.add_argument("--quiet", action="store_true", help="print replies instead of speaking them")
    p.add_argument("--room", default="bedroom", help="what to call the room (default: bedroom)")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to allow other devices; they will need a key")
    p.add_argument("--budget", type=float, default=5.0, help="most to spend on Claude per month, in dollars (default: 5)")
    p.add_argument("--no-cloud-pictures", action="store_true", help="never send a picture to Claude, even when you ask")
    p.add_argument("--data", type=Path, default=None, help="where to keep memory (default: ~/.cheddar)")
    p.add_argument("--debug", action="store_true", help="print everything I see and hear, even what I ignore")
    p.add_argument("--name", help="for teach: what the object is called")
    p.add_argument("--save", action="store_true", help="for mictest: keep what it heard as mictest.wav in this folder")
    p.add_argument("--guess", action="store_true", help="for teach: say what the detector thinks it is, and save nothing")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    if args.format and len(args.format) != 4:
        parser().error("--format takes a four-letter code such as MJPG")
    if bool(args.width) != bool(args.height):
        parser().error("--width and --height go together")
    if hasattr(sys.stdout, "reconfigure"):
        # Piped output should appear as it happens, and never fail over a letter the Windows console lacks.
        sys.stdout.reconfigure(line_buffering=True, errors="replace")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    try:
        return {"run": run, "cameras": cameras, "camtest": camtest, "mics": mics, "mictest": mictest,
                "teach": teach, "look": look, "download": download}[args.action](args) or 0
    except CheddarError as error:
        print(error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print()
        return 130


def data_folder(args):
    return args.data or Path(os.environ.get("CHEDDAR_HOME") or Path.home() / ".cheddar")


def open_store(args):
    from .store import Store
    store = Store(data_folder(args), room=args.room)
    moved = store.import_v1("cheddar_memory.db") if not store.ghost else 0
    if moved:
        print(f"I brought {moved} memories over from the old cheddar_memory.db.")
    return store


def load_models(names):
    from . import models
    for name in names:
        if models.missing([name]):
            print(f"Downloading the {name} model (only the first time)...")
        models.fetch(name)


def make_camera(args):
    from .camera import Camera
    return Camera(args.camera, args.width, args.height, args.format)


# -- the assistant itself --------------------------------------------------------------------


def run(args):
    from .brain import Brain
    from .commands import Assistant
    store = open_store(args)
    brain = Brain(store, budget=args.budget, send_pictures=not args.no_cloud_pictures)
    if args.text:
        store.nothing_visible()
        try:
            return type_loop(Assistant(store, brain=brain, room=args.room).handle)
        finally:
            store.close()

    from . import models
    from .detect import Detector, Embedder
    from .server import App
    from .watcher import Watcher

    done = threading.Event()
    speakers = []

    def announce(message):
        app.note(f"cheddar: {message}")
        print(f"\ncheddar: {message}")
        for speak in speakers:
            threading.Thread(target=speak, args=(message,), daemon=True).start()
        if app.browser_listening:
            threading.Thread(target=app.speak_in_browser, args=(message,), daemon=True).start()

    watcher = None
    if args.camera != "none":
        load_models(["detector-small" if args.small else "detector", "embedder"])
        detector = Detector(small=args.small)
        if args.debug:
            detector = Chatty(detector)
        watcher = Watcher(store, make_camera(args), detector, Embedder(), room=args.room, announce=announce)
    assistant = Assistant(store, watcher, brain, args.room)
    if args.debug:
        from .voice import Conversation
        Conversation.debug = True
    app = App(assistant, args.host, args.port, args.quiet, done.set)
    try:
        app.start()
    except OSError as error:
        raise CheddarError(f"I can't use port {args.port} ({error.strerror}). Is Cheddar already running? "
                           "Try --port 8001.") from None
    print(f"Open {app.url} to see what I see.")
    if store.ghost:
        print("Ghost mode is still on from last time, so I'm not watching. Say ghost mode off to change that.")
    elif watcher:
        watcher.start()

    if not args.no_voice:
        try:
            from .voice import Ears, LocalVoice, Mouth, find_device
            find_device("input", args.mic)
            load_models(models.VOICE)
            voice = LocalVoice(assistant, Ears(), None if args.quiet else Mouth(), args.quiet,
                               lambda line: (app.note(line), print(f"\n{line}")), done.set, args.mic)
            app.mouth = voice.mouth
            voice.start()
            speakers.append(voice.speak)
            print(f"Listening on {voice.mic.name}. Say: hey Cheddar, where are my keys?")
        except CheddarError as error:
            print(f"No voice on this computer: {error}")

    signal.signal(signal.SIGTERM, lambda *_: done.set())
    if sys.stdin and sys.stdin.isatty():
        threading.Thread(target=lambda: (type_loop(app.ask, done), done.set()), daemon=True).start()
    try:
        while not done.wait(0.5):
            pass
        time.sleep(0.5)  # let the last reply reach the web page
    except KeyboardInterrupt:
        print()
    finally:
        if watcher:
            watcher.stop()
        app.stop()
        store.close()
    return 0


def type_loop(handle, done=None):
    print("Type a question, or help, or quit.")
    while not (done and done.is_set()):
        try:
            words = input("> ")
        except EOFError:
            return 0
        if not words.strip():
            continue
        reply = handle(words)
        print(reply.text)
        if reply.quit:
            return 0
    return 0


class Chatty:
    """--debug: prints each look, so "camera broken" and "not confident" can be told apart."""

    def __init__(self, detector):
        self.detector = detector

    def _report(self, kind, found):
        words = ", ".join(f"{d.name} {d.score:.0%}" for d in found if d.score >= 0.15) or "nothing"
        print(f"[{time.strftime('%H:%M:%S')} {kind}] {words}")
        return found

    def quick(self, *args, **kw):
        return self._report("glance", self.detector.quick(*args, **kw))

    def careful(self, *args, **kw):
        return self._report("careful", self.detector.careful(*args, **kw))


# -- stand-alone tools -----------------------------------------------------------------------------


def download(args):
    from . import models
    load_models([n for n in models.MODELS if n != "detector-small" or args.small])
    print(f"Everything is in {models.folder()}.")


def cameras(args):
    from .camera import BRANDS, list_cameras
    found = list_cameras()
    for index, name in found:
        print(f"{index}: {name}")
    if not found:
        print("I can't find a camera attached to this computer.")
        if "microsoft" in os.uname().release.lower() if hasattr(os, "uname") else False:
            print("This is WSL, which hides cameras. Easiest: cheddar --camera browser, then open the page in Windows.")
    print(f"Network cameras: --camera with an rtsp:// or http:// address, or {', '.join(BRANDS)}:user:password@address.")


def camtest(args):
    """Try each combination and save a picture, for cameras that show green or black."""
    import cv2
    from .camera import _open_device, _warm, attempts, list_cameras, looks_broken
    wanted = [int(args.camera)] if args.camera.isdigit() else [i for i, _ in list_cameras()]
    if not wanted:
        raise CheddarError("I can't find a camera on this computer.")
    folder = Path("camtest")
    folder.mkdir(exist_ok=True)
    good = None
    for index in wanted:
        for (backend, code), fourcc, w, h in attempts(args.width, args.height, args.format):
            capture = _open_device(index, w, h, fourcc, code)
            label = f"camera {index}, {backend}, {fourcc or 'default'}, {w}x{h}"
            if capture is None:
                print(f"{label}: would not open")
                continue
            frame = _warm(capture)
            capture.release()
            if frame is None:
                print(f"{label}: no picture")
                continue
            path = folder / f"{index}-{backend.replace(' ', '')}-{fourcc or 'default'}-{w}x{h}.jpg"
            cv2.imwrite(str(path), frame)
            broken = looks_broken(frame)
            print(f"{label}: {'broken (green or black)' if broken else 'good'}, got {frame.shape[1]}x{frame.shape[0]}, saved {path}")
            if not broken and good is None:
                good = f"--camera {index}" + (f" --format {fourcc}" if fourcc else "") + f" --width {w} --height {h}"
    print(f"Best: cheddar {good}" if good else "None of these gave a usable picture. Another program may be using the camera.")
    return 0 if good else 1


def mics(args):
    from .voice import find_device, list_microphones
    find_device("input")  # explains itself if there is none
    for number, name, default in list_microphones():
        print(f"{number}: {name}" + (" (used unless you choose another)" if default else ""))
    print("Choose one with --mic and its number or part of its name, for example: cheddar mictest --mic 1")


def mictest(args):
    import numpy as np
    from . import models
    from .voice import RATE, Ears, Microphone, after_wake, describe_sound
    mic = Microphone(args.mic)
    load_models(models.VOICE[:3])
    ears = Ears()
    blocks, sentences, named = [np.zeros(0, np.float32)], [], 0

    def listen(block):
        nonlocal named
        for sentence in ears.feed(block):
            words = ears.transcribe(sentence)
            sentences.append(sentence)
            command = after_wake(words)
            named += command is not None
            print(f"I heard: {words or '(speech, but no words I could make out)'}")
            print("  but not my name, so I would have ignored it." if command is None else
                  f"  and understood the command: {command or '(just my name)'}")

    with mic:
        print(f"Using {mic.name} at {mic.rate} Hz. From where you usually are, say \"hey Cheddar, where are my keys\" "
              "a few times in the next 15 seconds.")
        until = time.time() + 15
        while time.time() < until:
            block = mic.read()
            if block is not None:
                blocks.append(block)
                listen(block)
    listen(np.zeros(RATE, np.float32))  # finishes a sentence that was still going
    print()
    sound = np.concatenate(blocks)
    for line in describe_sound(sound, sentences):
        print(line)
    if sentences:
        print(f"I recognised my name in {named} of {len(sentences)} sentence{'s' if len(sentences) > 1 else ''}.")
    if args.save:
        from .server import wav
        path = Path("mictest.wav").resolve()
        path.write_bytes(wav(sound, RATE))
        print(f"Saved what I heard as {path}. Play it to hear what the microphone hears, then delete it.")
    else:
        print("I didn't keep the recording. Add --save to keep it as mictest.wav, so you can listen to it.")
    return 0 if named else 1


def teach(args):
    from .detect import Detector, Embedder
    from .store import GhostModeError
    from .watcher import Watcher
    if not args.name and not args.guess:
        raise CheddarError("Give it a name: cheddar teach --name \"blue mug\". Or use --guess to see what I think it is.")
    store = open_store(args)
    load_models(["detector", "embedder"])
    watcher = Watcher(store, make_camera(args), Detector(small=args.small), Embedder(), room=args.room)
    watcher.camera.start()
    try:
        until = time.time() + 20
        while watcher.current() is None:
            if time.time() > until:
                raise CheddarError(f"No picture from the camera: {watcher.camera.status()}")
            time.sleep(0.1)
        if args.guess:
            frame = watcher.current()
            box = watcher.guess_object(frame)
            if box is None:
                print("I can't pick out an object. Hold it nearer the middle of the picture.")
                return 1
            found = max((d for d in watcher.detector.quick(frame, 0.05) if d.box == box), key=lambda d: d.score, default=None)
            print(f"I'd call that {found.name if found else 'nothing I know'}" + (f" ({found.score:.0%} sure)." if found else "."))
            return 0
        learned = watcher.teach(args.name.strip().lower())
        if learned is None:
            print("I couldn't pick out what you're showing me. Hold it nearer the middle of the picture.")
            return 1
        picture = store.save_snapshot(learned[0])
        count = learned[1]
        print(f"Learned {args.name} from {count} picture{'s' if count > 1 else ''}. Check I got the right thing: {store.snapshot_path(picture)}")
        if count < 3:
            print("Turn it a little and run this again; two or three angles work much better than one.")
        return 0
    except GhostModeError:
        raise CheddarError("Ghost mode is on, so I can't learn anything.") from None
    finally:
        watcher.camera.stop()
        store.close()


def look(args):
    import cv2
    from .detect import Detector
    from .watcher import draw_box
    if not args.file:
        raise CheddarError("Which photo? For example: cheddar look desk.jpg")
    frame = cv2.imread(args.file)
    if frame is None:
        raise CheddarError(f"I can't read {args.file} as a picture.")
    load_models(["detector-small" if args.small else "detector"])
    found = [d for d in Detector(small=args.small).careful(frame) if d.score >= (0.15 if args.debug else 0.4)]
    for d in found:
        print(f"{d.score:4.0%}  {d.name}")
        draw_box(frame, d.box, f"{d.name} {d.score:.0%}", (60, 190, 255))
    out = Path(args.file).with_name(Path(args.file).stem + "-seen.jpg")
    cv2.imwrite(str(out), frame)
    print(f"Saved {out}" if found else "I don't recognise anything in that.")
