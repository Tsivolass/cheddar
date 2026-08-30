#!/usr/bin/env python3
"""
cheddar.py — entrypoint: arg parsing, threads, wiring.

Only stdlib-safe modules (memory, ghost, commands, stash, claude_router)
are imported at module scope. claude_router itself defers importing the
anthropic SDK until a Claude call is actually made. That combination is
what lets `--help` and every offline command work with no camera, no
mic, no API key, and no anthropic package installed.

Hardware modules (camera.py, voice_io.py, stream.py, frames.py,
scan.py, presence.py) are being built next; this entrypoint already
parses every flag the finished tool will use, but for now the vision
and voice paths say plainly that they aren't wired up yet and point
you at --text, rather than pretending to start a camera or mic that
isn't there.
"""

import argparse
import sys

import commands
import ghost
import memory

MODE_HELP = """
python cheddar.py              vision + voice + feed, spoken replies
python cheddar.py --text       text only, no camera or mic
python cheddar.py --no-voice   vision + feed, typed input
python cheddar.py --no-vision  voice only
python cheddar.py --quiet      print instead of speak
python cheddar.py --debug      show everything YOLO sees
""".strip()


def build_arg_parser():
    parser = argparse.ArgumentParser(
        prog="cheddar.py",
        description="Cheddar — a locally-hosted home assistant.",
        epilog=MODE_HELP,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--text", action="store_true", help="text only, no camera or mic")
    parser.add_argument("--no-voice", action="store_true", help="vision + feed, typed input")
    parser.add_argument("--no-vision", action="store_true", help="voice only, no camera")
    parser.add_argument("--quiet", action="store_true", help="print replies instead of speaking")
    parser.add_argument("--debug", action="store_true", help="show everything YOLO sees")
    parser.add_argument("--camera", type=int, default=0, help="camera index")
    parser.add_argument(
        "--format", choices=["MJPG", "YUYV", "H264", "auto"], default="MJPG",
        help="camera pixel format",
    )
    parser.add_argument("--width", type=int, default=1280, help="camera capture width")
    parser.add_argument("--height", type=int, default=720, help="camera capture height")
    parser.add_argument("--room", default=memory.DEFAULT_ROOM, help="room name (single-room build)")
    parser.add_argument("--db", default=memory.DB_PATH, help="path to the SQLite memory file")
    return parser


# --------------------------------------------------------------------------
# text mode
# --------------------------------------------------------------------------

def run_text_mode(conn, args):
    ctx = commands.Context(conn=conn, room=args.room)
    print("Cheddar (text mode) — no camera, no mic. Type 'help' for commands, 'quit' to exit.")
    while True:
        try:
            line = input("> ")
        except (EOFError, KeyboardInterrupt):
            print()
            print("Bye.")
            return
        line = line.strip()
        if not line:
            continue
        reply = commands.handle_command(line, ctx)
        print(_first_line_if_quiet(reply, args))
        if line.strip().lower() in commands.QUIT_WORDS:
            return


def _first_line_if_quiet(reply, args):
    # In --text mode everything is printed in full; --quiet only changes
    # behavior for the voice path (speak-first-line-only becomes
    # print-first-line-only there). Kept as a single hook so both paths
    # can share the truncation logic once voice_io.py exists.
    return reply


# --------------------------------------------------------------------------
# vision/voice modes (hardware not wired up yet)
# --------------------------------------------------------------------------

def run_hardware_mode(conn, args):
    needs_vision = not args.no_vision
    needs_voice = not args.no_voice

    missing = []
    if needs_vision:
        missing.append("camera.py/frames.py/stream.py (vision + live feed)")
    if needs_voice:
        missing.append("voice_io.py (speech in/out)")

    print(
        "This build has the core (memory, commands, reasoning) working, but "
        f"the hardware modules this mode needs aren't wired up yet: {', '.join(missing)}.\n"
        "Run `python cheddar.py --text` to use everything else right now."
    )
    sys.exit(1)


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main(argv=None):
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    conn = memory.get_connection(args.db)

    try:
        if args.text:
            run_text_mode(conn, args)
        else:
            run_hardware_mode(conn, args)
    except KeyboardInterrupt:
        print("\nBye.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
