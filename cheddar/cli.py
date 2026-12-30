"""The `cheddar` command."""

import argparse
import logging
import os
import re
import signal
import sqlite3
import sys
import threading
import time
from pathlib import Path

from . import CheddarError, __version__, text

ACTIONS = ("cameras", "camtest", "mics", "mictest", "teach", "look", "download", "doctor", "autostart", "backup", "restore", "phones", "gpu", "update")


def parser():
    p = argparse.ArgumentParser(prog="cheddar", description="Remembers where your things are.",
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog="""\
commands:
  cheddar                 watch, listen, and serve the web page
  cheddar --text          typing only: no camera, microphone or downloads
  cheddar --save ...      the same, and use these options from now on (alone: forget them all, cameras too)
  cheddar phones          let phones and other devices open my page, through Tailscale
  cheddar doctor          check that everything I need is there
  cheddar autostart on    start by myself when you sign in (or: off)
  cheddar backup          put everything I remember into one file (or: restore FILE)
  cheddar cameras         list the cameras I can find
  cheddar camtest         try every camera setting and save a picture from each
  cheddar mics            list the microphones I can find
  cheddar mictest         check that the microphone hears you (--keep saves the recording)
  cheddar teach --name "blue mug"      learn an object without the web page
  cheddar look photo.jpg  show what I recognise in a photo
  cheddar download        fetch all the models now
  cheddar gpu             use the graphics card, for better recognition (gpu off: use the processor again)
  cheddar update          get the newest version (or press the button on the Settings page)""")
    p.add_argument("action", nargs="?", default="run",
                   choices=["run", *ACTIONS], metavar="command")
    p.add_argument("file", nargs="?", help="for look, backup and restore: the file; for autostart and gpu: on or off")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--text", action="store_true", help="typing only")
    p.add_argument("--camera", action="append", metavar="[ROOM[/NAME]=]SOURCE",
                   help="number, part of a name, web address, video file, none, or for example "
                        "tapo:user:password@192.168.1.20 (default: auto). For more cameras, repeat it: "
                        "--camera bedroom/desk=0 --camera bedroom/door=1 --camera kitchen=2. With browser, only phones and other "
                        "devices are cameras. All of this is easier on the Settings page")
    p.add_argument("--width", type=int)
    p.add_argument("--height", type=int)
    p.add_argument("--format", metavar="FOURCC", help="force a camera format such as MJPG or YUYV")
    p.add_argument("--small", action="store_true", help="use the smaller, faster, less accurate detector")
    p.add_argument("--mic", metavar="MICROPHONE", help="number or part of a name, from: cheddar mics")
    p.add_argument("--no-voice", action="store_true", help="do not use this computer's microphone")
    p.add_argument("--quiet", action="store_true", help="print replies instead of speaking them")
    p.add_argument("--room", default="bedroom", help="what to call the room of a camera without a name (default: bedroom)")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--host", default="127.0.0.1", help="use 0.0.0.0 to allow other devices; they will need a key")
    p.add_argument("--address", metavar="NAME", help="another name my page is opened by, such as the one tailscale serve gives")
    p.add_argument("--save", action="store_true", help="remember the options given now, and use them from now on")
    p.add_argument("--budget", type=float, default=5.0, help="most to spend on Claude per month, in dollars (default: 5)")
    p.add_argument("--no-cloud-pictures", action="store_true", help="never send a picture to Claude, even when you ask")
    p.add_argument("--data", type=Path, default=None, help="where to keep memory (default: ~/.cheddar)")
    p.add_argument("--debug", action="store_true", help="print everything I see and hear, even what I ignore")
    p.add_argument("--name", help="for teach: what the object is called")
    p.add_argument("--keep", action="store_true", help="for mictest: keep what it heard as mictest.wav in this folder")
    p.add_argument("--guess", action="store_true", help="for teach: say what the detector thinks it is, and save nothing")
    return p


def main(argv=None):
    os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")  # its warnings mean nothing to anybody but its authors
    args = parser().parse_args(argv)
    keep = args.action == "run" and not args.text and not os.environ.get("CHEDDAR_KEPT")
    try:
        if not keep and args.action in ("run", "mictest", "teach", "doctor", "restore", "phones", "gpu", "update"):
            args = with_saved(args, argv)
    except OSError as error:
        print(f"I can't use the folder {data_folder(args)} ({error.strerror}).", file=sys.stderr)
        return 1
    if args.format and len(args.format) != 4:
        parser().error("--format takes a four-letter code such as MJPG")
    if bool(args.width) != bool(args.height):
        parser().error("--width and --height go together")
    if hasattr(sys.stdout, "reconfigure"):
        # Piped output should appear as it happens, and never fail over a letter the Windows console lacks.
        sys.stdout.reconfigure(line_buffering=True, errors="replace")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    try:
        if keep:    # the real one runs in a process of its own, so that it can be updated and started again
            from . import computer, keeper
            folder = data_folder(args)
            port = computer.load_settings(folder).get("port", args.port) if args.port == parser().get_default("port") else args.port
            return keeper.keep(sys.argv[1:] if argv is None else argv, folder, port)
        args.cameras = cameras_given(args)
        return globals()[args.action](args) or 0
    except CheddarError as error:
        print(error, file=sys.stderr)
        return 1
    except sqlite3.OperationalError as error:
        print(f"I can't use my memory in {data_folder(args)} ({error}). Another program may be using it, or the disk may be full.",
              file=sys.stderr)
        return 1
    except sqlite3.DatabaseError as error:
        print(f"My memory in {data_folder(args)} is damaged ({error}). If you have a backup: cheddar restore FILE", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"That didn't work: {error.strerror or error}{f' ({error.filename})' if error.filename else ''}.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print()
        return 130


# Options that make sense to keep. The others are about one run.
KEPT = ("camera", "width", "height", "format", "small", "no_voice", "quiet", "room", "port", "host", "address", "budget",
        "no_cloud_pictures", "mic")


def with_saved(args, argv):
    """Fill in what was saved, or save what was given."""
    from . import computer
    folder = data_folder(args)
    if args.save and args.action == "run":
        p = parser()
        p.set_defaults(**{k: KEPT for k in KEPT if k != "camera"})
        chosen = {k: v for k, v in vars(p.parse_args(argv)).items() if k in KEPT and v is not KEPT and v is not None}
        if chosen:
            before = computer.load_settings(folder)
            if "camera" in chosen:  # phones and other devices were added on the page, and are not what this is about
                chosen["camera"] = [*chosen["camera"], *(c for c in _list(before.get("camera")) if "device:" in c)]
            chosen = {**before, **chosen}
        computer.save_settings(folder, chosen)
        print("From now on I'll use: " + " ".join(f"--{k.replace('_', '-')}" for k in chosen) + "." if chosen else
              "I'm back to my usual options.")
    saved = {k: v for k, v in computer.load_settings(folder).items() if k in KEPT and type(v) in (str, int, float, bool, list)}
    p = parser()
    p.set_defaults(**{k: v for k, v in saved.items() if k != "camera"})
    args = p.parse_args(argv)
    if args.save or not args.camera:
        args.camera = _list(saved.get("camera"))
    return args


def _list(cameras):
    return [c for c in cameras if isinstance(c, str)] if isinstance(cameras, list) else []


def cameras_given(args):
    """[(room, name, source)] from the --camera options."""
    out, named = [], r"\w[\w '-]*"
    for given in args.camera or ["auto"]:
        where, equals, source = given.partition("=")
        if not equals or not re.fullmatch(f"{named}(/{named})?", where):  # an address can have = in it too
            where, source = args.room, given
        if source in ("none", "browser"):
            continue
        if any(source == s for *_, s in out):
            raise CheddarError(f"I can't use the same camera twice ({redact(source)}).")
        room, _, name = where.partition("/")
        room = text.clean_name(room)
        name, taken = text.clean_name(name) or room, {n for _, n, _ in out}
        out.append((room, next(n for n in (name, *(f"{name} {i}" for i in range(2, 99))) if n not in taken), source))
    return out


def camera_option(watcher):
    """The --camera option that brings back a camera as it is now."""
    where = watcher.room if watcher.name == watcher.room else f"{watcher.room}/{watcher.name}"
    return f"{where}={watcher.camera.given}"


def data_folder(args):
    return Path(args.data or os.environ.get("CHEDDAR_HOME") or Path.home() / ".cheddar").expanduser().resolve()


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


def redact(source):
    from .camera import redact
    return redact(source)


def make_camera(args, source):
    from .camera import Camera
    return Camera(source, args.width, args.height, args.format)


def the_camera(args):
    """The first camera, for the tools that use one."""
    if not args.cameras:
        raise CheddarError("I need a camera for that.")
    room, _, source = args.cameras[0]
    return room, source


# -- the assistant itself --------------------------------------------------------------------


def microphone_chooser(app, assistant, speakers, quiet, on_quit):
    """A function that changes this computer's microphone while everything else goes on."""
    from . import models
    switching = threading.Lock()

    def listen_with(wanted):
        """Listen on this microphone from now on, or on none if it is None. "" is the computer's usual one."""
        from .voice import Ears, LocalVoice, Mouth, find_device
        old = app.local_voice
        if wanted is not None:
            find_device("input", wanted)
            if old is None:
                load_models(models.VOICE)
        if old:
            app.local_voice = None
            speakers.clear()
            old.stop()

        def begin(microphone):
            ears, mouth = (old.ears, old.mouth) if old else (Ears(), None if quiet else app.mouth or Mouth())
            voice = LocalVoice(assistant, ears, mouth, quiet, lambda line: (app.note(line), print(f"\n{line}")), on_quit, microphone)
            app.mouth = app.mouth or mouth
            voice.start()
            speakers.append(voice.speak)
            app.local_voice = voice
            return voice.mic.name
        if wanted is None:
            return None
        try:
            return begin(wanted)
        except CheddarError:
            if old:
                begin(old.wanted)
            raise

    def one_at_a_time(wanted):
        with switching:
            return listen_with(wanted)
    return one_at_a_time


def run(args):
    from .brain import Brain, saved_key
    from .commands import Assistant
    store = open_store(args)
    brain = Brain(store, budget=args.budget, send_pictures=not args.no_cloud_pictures, key=saved_key(store.folder))
    from .actions import Hands
    from .routines import Routines
    from .weather import Weather
    if args.text:
        from .agenda import Agenda
        store.nothing_visible()
        assistant = Assistant(store, brain=brain, room=args.room)
        say = lambda message, quiet=False: print(f"\ncheddar: {message}")
        assistant.hands, assistant.announce = Hands(store), say
        assistant.routines = Routines(assistant, Weather(store), say)
        assistant.agenda = Agenda(store, say, quiet=assistant.routines.quiet)
        from . import more
        extra = more.add(assistant, say, note=say)[:4]      # not what needs a microphone, or would look at a screen full of tests
        assistant.routines.start()
        assistant.agenda.start()
        for part in extra:
            part.start()
        try:
            return type_loop(assistant.handle)
        finally:
            more.stop(extra)
            assistant.agenda.stop()
            assistant.routines.stop()
            store.close()

    from . import graphics
    from .detect import Detector, Embedder, Words, best_size
    from .faces import Faces
    from .house import House
    from .alerts import Alerts
    from .server import App
    from .watcher import Turns, Watcher

    done, again, started = threading.Event(), threading.Event(), threading.Event()
    speakers = []
    reader, terminal = None, terminal_state()

    def until_quit():
        """Cheddar.exe started us, and closes this when somebody chooses Quit."""
        sys.stdin.read()
        done.set()
        if not started.is_set():    # still downloading, perhaps. Nothing is lost
            os._exit(0)
    if os.environ.get("CHEDDAR_WINDOW"):
        reader = threading.Thread(target=until_quit, daemon=True)
        reader.start()

    def announce(message, quiet=False):
        """Say something that nobody asked for just now, or only write it down if `quiet`."""
        message = assistant.in_my_language(message)
        app.note(f"cheddar: {message}")
        print(f"\ncheddar: {message}")
        if assistant.tools.meeting and assistant.tools.meeting.holds(message):
            return
        if quiet or assistant.gaming and assistant.gaming.on and not (assistant.calls.call or assistant.routines.ringing):
            return
        for speak in speakers:
            threading.Thread(target=speak, args=(message,), daemon=True).start()
        if app.browser_listening:
            threading.Thread(target=app.speak_in_browser, args=(message,), daemon=True).start()

    house, folder, saving = None, data_folder(args), threading.Lock()

    def remember(**changes):
        """Keep what was chosen on the Settings page."""
        from . import computer
        with saving:
            computer.save_settings(folder, {k: v for k, v in {**computer.load_settings(folder), **changes}.items() if v is not None})

    alerts = Alerts(store)
    if args.camera != ["none"]:
        size = "small" if args.small else None
        load_models([Detector.FILES[size or best_size()], "embedder", "faces"])
        detector = Detector(size)
        print(f"I find things with the {detector.size} detector, on the {'graphics card' if graphics.on_card(detector.session) else 'processor'}.")
        if args.debug:
            detector = Chatty(detector)
        embedder, words, one_at_a_time = Embedder(), Words(), Turns()

        def make(source, room, name):
            return Watcher(store, make_camera(args, source), detector, embedder, room=room, announce=announce,
                           model_lock=one_at_a_time, name=name, alert=alerts, words=words)
        house = House(store, [make(source, room, name) for room, name, source in args.cameras], Faces(), make,
                      lambda: remember(camera=[camera_option(w) for w in house.watchers] or ["browser"]))
        alerts.house = house
    assistant = Assistant(store, house, brain, args.cameras[0][0] if args.cameras else args.room)
    if args.debug:
        from .voice import Conversation
        Conversation.debug = True
    from .friends import Friends
    assistant.friends = Friends(store, house)
    assistant.hands, assistant.announce = Hands(store, friends=assistant.friends), announce
    assistant.friends.hands, assistant.friends.tell = assistant.hands, announce
    assistant.routines = Routines(assistant, Weather(store), announce, lambda message: alerts("rules", message))
    from .agenda import Agenda
    from .changes import Scenes
    from .habits import Habits, Outings
    routines, push = assistant.routines, lambda message: alerts("rules", message)
    assistant.agenda = Agenda(store, announce, push, routines.quiet)
    assistant.habits = Habits(store, routines)
    from .gaming import Gaming
    from .watcher import RESTFUL
    assistant.gaming = Gaming(store, routines.gaming)
    Watcher.slower = staticmethod(lambda: RESTFUL if assistant.gaming.on else 1.0)
    from .voice import Ears, Mouth
    Ears.language, Mouth.choice = staticmethod(lambda: store.get_state("language", "en")), staticmethod(lambda: store.get_state("voice number", 0))
    from .gestures import Gestures
    gestures = Gestures(assistant, lambda line: app.note(line))
    if house:
        assistant.outings, assistant.scenes = Outings(store, house, assistant._spot), Scenes(store, house)
    from .calls import AWAKE, Calls
    asleep = lambda: assistant.routines.quiet() and time.time() - assistant.routines.last_person > AWAKE
    assistant.friends.asleep = asleep
    assistant.calls = Calls(assistant.friends.link, house, lambda: app.local_voice, announce, lambda message: alerts("rules", message),
                            lambda: not asleep(), lambda: app.show("call"), ghost=lambda: store.ghost)
    from .asking import SecondLook
    second_look = SecondLook(store, house, brain, lambda line: app.note(f"cheddar: {line}"))
    app = App(assistant, args.host, args.port, args.quiet, done.set, also=args.address, remember=remember, alerts=alerts)
    from . import more
    extra = more.add(assistant, announce, alerts, lambda: app.local_voice, app.show, lambda line: app.note(f"cheddar: {line}"))
    from .update import AGAIN, Updates, say_up, told
    updates = assistant.updates = app.updates = Updates(folder, lambda: (again.set(), done.set()), assistant.routines.busy)
    try:
        app.start()
    except OSError as error:
        raise CheddarError(f"I can't use port {args.port} ({error.strerror}). Is Cheddar already running? "
                           "Try --port 8001.") from None
    print(f"Open {app.url} to see what I see.")
    if app.other_url:
        print(f"From elsewhere: {app.other_url} (keep that address to yourself)")
    if store.ghost:
        print("Ghost mode is still on from last time, so I'm not watching. Say ghost mode off to change that.")
    elif house:
        house.start()

    assistant.friends.start()
    assistant.routines.start()
    assistant.agenda.start()
    assistant.gaming.start()
    if house:
        gestures.start()
    if assistant.scenes:
        assistant.scenes.start()
    second_look.start()
    for part in extra:
        part.start()

    app.listen_with = listen_with = microphone_chooser(app, assistant, speakers, args.quiet, done.set)

    if house and graphics.advice():
        print(graphics.advice())
    if not args.no_voice:
        try:
            print(f"Listening on {listen_with(args.mic or '')}. Say: hey Cheddar, where are my keys?")
        except CheddarError as error:
            print(f"No voice on this computer: {error} You can choose another microphone on the Settings page.")

    say_up(folder)
    updates.start()
    news = told(folder)
    if news:
        app.note(f"cheddar: {news}")
        print(news)
    from .keeper import left_alone
    alone = left_alone()
    signal.signal(signal.SIGTERM, lambda *_: done.set())
    if reader is None and sys.stdin and sys.stdin.isatty():
        reader = threading.Thread(target=lambda: (type_loop(app.ask, done), done.set()), daemon=True)
        reader.start()
    started.set()
    try:
        while not done.wait(0.5) and not alone():
            pass
        time.sleep(1)  # let the last reply reach the web page
    except KeyboardInterrupt:
        print()
    finally:
        updates.stop()
        second_look.stop()
        more.stop(extra)
        assistant.routines.stop()
        assistant.agenda.stop()
        assistant.gaming.stop()
        gestures.stop()
        if assistant.scenes:
            assistant.scenes.stop()
        assistant.calls.stop()
        assistant.friends.stop()
        if house:
            house.stop()
        app.stop()
        store.close()
    code = AGAIN if again.is_set() else 0
    if reader and reader.is_alive():    # it waits for a line, and Python would wait for it before it ends
        terminal_state(terminal)
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)
    return code


def terminal_state(put_back=None):
    """How the terminal behaves now, or put it back to how it was. Nothing on Windows, or without a terminal."""
    try:
        import termios
        if put_back is None:
            return termios.tcgetattr(sys.stdin)
        termios.tcsetattr(sys.stdin, termios.TCSANOW, put_back)
    except Exception:   # termios has an error of its own, and doesn't exist on Windows
        return None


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
    from .detect import Detector, best_size
    unused = set(Detector.FILES.values()) - {Detector.FILES["small" if args.small else best_size()]} | set(models.WHEN_ON)
    load_models([n for n in models.MODELS if n not in unused])
    print(f"Everything is in {models.folder()}.")


def doctor(args):
    from . import computer
    bad = 0
    for fine, sentence in computer.checkup(data_folder(args), args.port, [s for *_, s in args.cameras] or args.camera or ["none"]):
        print(("ok       " if fine else "optional " if fine is None else "PROBLEM  ") + sentence)
        bad += fine is False
    print("Everything I need is here." if not bad else f"{text.pluralize(bad, 'problem')} to fix.")
    return 1 if bad else 0


def gpu(args):
    from . import computer, graphics
    if args.file not in (None, "on", "off"):
        raise CheddarError("Say: cheddar gpu, or: cheddar gpu off")
    if computer.running(args.port):
        raise CheddarError("I'm running at the moment. Stop me first (Ctrl and C in my window), then try again.")
    print(graphics.switch(args.file != "off"))


def update(args):
    from . import computer
    from . import update as new
    folder = data_folder(args)
    if computer.running(args.port):
        raise CheddarError("I'm running at the moment. Press Update on my Settings page, or stop me first.")
    if new.impossible():
        raise CheddarError(new.impossible())
    found, here = new.look(), new.current()[0]
    if new.number(found["version"]) <= new.number(here):
        print(f"Version {here} is the newest.")
        return
    print(f"Updating from version {here} to {found['version']}.")
    new.install(folder, new.fetch(found, folder / "update"), found["version"])
    new.tidy(folder)
    print("Done.")


def autostart(args):
    from . import computer
    if args.file not in (None, "on", "off"):
        raise CheddarError("Say: cheddar autostart on, or: cheddar autostart off")
    print(computer.autostart(data_folder(args), args.file))


def backup(args):
    from . import computer
    print(f"Everything I remember is in {computer.backup(data_folder(args), args.file)}. "
          "Anyone who has that file can read it, so keep it somewhere private.")


def restore(args):
    from . import computer
    if not args.file:
        raise CheddarError("Which backup? For example: cheddar restore cheddar-backup.zip")
    if computer.running(args.port):
        raise CheddarError("Stop Cheddar first, then restore.")
    old = computer.restore(data_folder(args), args.file)
    print("The backup is back in place." + (f" What was here before is in {old}." if old else ""))


def phones(args):
    from . import computer
    from .phones import open_to_phones
    name = open_to_phones(args.port)
    folder = data_folder(args)
    computer.save_settings(folder, {**computer.load_settings(folder), "address": name})
    print(f"Done: https://{name} now leads to my page, for your own devices only. Start me (again), then open Settings, Phones on "
          "my page: it has a code to scan with each phone.")


def cameras(args):
    from .camera import BRANDS, list_cameras
    found = list_cameras()
    for index, name in found:
        print(f"{index}: {name}")
    if not found:
        print("I can't find a camera attached to this computer.")
        if "microsoft" in os.uname().release.lower() if hasattr(os, "uname") else False:
            print("This is WSL, which hides cameras. Easiest: cheddar --camera browser, then open the page in Windows and press Use this device.")
    print(f"Network cameras: --camera with an rtsp:// or http:// address, or {', '.join(BRANDS)}:user:password@address.")


def camtest(args):
    """Try each combination and save a picture, for cameras that show green or black."""
    import cv2
    from .camera import FIRST_WARMUP_SECONDS, _open_device, _warm, attempts, list_cameras, looks_broken
    numbers = [int(source) for *_, source in args.cameras if source.isdigit()]
    wanted = numbers or [i for i, _ in list_cameras()]
    if not wanted:
        raise CheddarError("I can't find a camera on this computer.")
    folder = Path("camtest")
    folder.mkdir(exist_ok=True)
    good = None
    names, seen = dict(list_cameras()), set()
    for number in wanted:
        print(f"-- {number}: {names.get(number, 'camera')}")
        for (backend, code, index), fourcc, w, h in attempts(number, args.width, args.height, args.format):
            capture = _open_device(index, w, h, fourcc, code)
            size = f"{w}x{h}" if w else "own size"
            label = f"camera {number}, {backend}, {fourcc or 'default'}, {size}"
            if capture is None:
                print(f"{label}: would not open")
                continue
            frame = _warm(capture, None if (number, code) in seen else FIRST_WARMUP_SECONDS)
            seen.add((number, code))
            capture.release()
            if frame is None:
                print(f"{label}: no picture")
                continue
            path = folder / f"{number}-{backend.replace(' ', '')}-{fourcc or 'default'}-{size.replace(' ', '')}.jpg"
            cv2.imwrite(str(path), frame)
            broken = looks_broken(frame)
            print(f"{label}: {'broken (green or black)' if broken else 'good'}, got {frame.shape[1]}x{frame.shape[0]}, saved {path}")
            if not broken and good is None:
                good = f"--camera {number}" + (f" --format {fourcc}" if fourcc else "") + (f" --width {w} --height {h}" if w else "")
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
    if args.keep:
        from .server import wav
        path = Path("mictest.wav").resolve()
        path.write_bytes(wav(sound, RATE))
        print(f"Saved what I heard as {path}. Play it to hear what the microphone hears, then delete it.")
    else:
        print("I didn't keep the recording. Add --keep to keep it as mictest.wav, so you can listen to it.")
    return 0 if named else 1


def teach(args):
    from .detect import Detector, Embedder
    from .faces import Faces
    from .house import House
    from .store import GhostModeError
    from .watcher import Watcher
    if not args.name and not args.guess:
        raise CheddarError("Give it a name: cheddar teach --name \"blue mug\". Or use --guess to see what I think it is.")
    store = open_store(args)
    load_models(["detector", "embedder", "faces"])  # faces, to hide them in the picture that is kept
    room, source = the_camera(args)
    watcher = Watcher(store, make_camera(args, source), Detector("small" if args.small else None), Embedder(), room=room)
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
        learned = House(store, [watcher], Faces()).teach(text.tidy_name(args.name))
        if learned is None:
            print("I couldn't pick out what you're showing me. Hold it nearer the middle of the picture.")
            return 1
        picture, count = learned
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
    found = [d for d in Detector("small" if args.small else None).careful(frame) if d.score >= (0.15 if args.debug else 0.4)]
    for d in found:
        print(f"{d.score:4.0%}  {d.name}")
        draw_box(frame, d.box, f"{d.name} {d.score:.0%}", (60, 190, 255))
    out = Path(args.file).with_name(Path(args.file).stem + "-seen.jpg")
    cv2.imwrite(str(out), frame)
    print(f"Saved {out}" if found else "I don't recognise anything in that.")
