"""Phones and other computers as cameras: a private https address for the web page, through Tailscale.

Browsers only lend their camera to a page that came over https. `tailscale serve` gives the page
such an address, which only the owner's own devices (and computers shared with them) can reach.
The page asks for a key on top of that.
"""

import json
import subprocess
import threading

from . import CheddarError
from .link import tailscale_program

NO_PROGRAM = "Tailscale isn't installed on this computer. Get it from https://tailscale.com/download, sign in, and try again."
NOT_ON = "Tailscale is installed but not connected. Open it, sign in, and try again."
QUIET = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run(program, *words, timeout=10):
    try:
        done = subprocess.run([program, *words], capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
                              stdin=subprocess.DEVNULL, creationflags=QUIET)
    except (OSError, subprocess.SubprocessError) as error:
        raise CheddarError(f"Tailscale didn't answer ({type(error).__name__}). Try again in a moment.") from None
    return done.returncode, done.stdout


def _parsed(words):
    try:
        found = json.loads(words or "{}")
        return found if isinstance(found, dict) else {}
    except ValueError:
        return {}


def own_name(program):
    """What this computer is called on the owner's Tailscale network, such as laptop.tail1234.ts.net."""
    state = _parsed(_run(program, "status", "--json")[1])
    name = str((state.get("Self") or {}).get("DNSName") or "").rstrip(".").lower()
    if state.get("BackendState") != "Running" or not name:
        raise CheddarError(NOT_ON)
    return name


def _serves(program, name):
    """What the address is used for now: a local address, or None."""
    web = _parsed(_run(program, "serve", "status", "--json")[1]).get("Web") or {}
    handlers = (web.get(f"{name}:443") or {}).get("Handlers") or {}
    return (handlers.get("/") or {}).get("Proxy") or (str(handlers["/"]) if "/" in handlers else None)


def open_to_phones(port, patience=20):
    """Give the page on `port` its https address. Returns the name to use as --address."""
    program = tailscale_program()
    if not program:
        raise CheddarError(NO_PROGRAM)
    name, wanted = own_name(program), (f"http://127.0.0.1:{port}", f"http://localhost:{port}")
    now = _serves(program, name)
    if now in wanted:
        return name
    if now:
        raise CheddarError(f"This computer's Tailscale address is already used for something else ({now}), so I left it alone. "
                           "To free it: tailscale serve reset")
    said = []
    try:
        serve = subprocess.Popen([program, "serve", "--bg", str(port)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace", creationflags=QUIET)
    except OSError:
        raise CheddarError(NO_PROGRAM) from None
    reader = threading.Thread(target=lambda: said.extend(serve.stdout), daemon=True)
    reader.start()
    try:
        # It waits for as long as https is not allowed yet, after saying where to allow it.
        failed = serve.wait(patience)
    except subprocess.TimeoutExpired:
        serve.kill()
        serve.wait()
        failed = True
    reader.join(2)
    if not failed and _serves(program, name) in wanted:
        return name
    words = " ".join("".join(said).split())
    link = next((w for w in words.split() if w.startswith("https://login.tailscale.com/")), None)
    if link:
        raise CheddarError(f"Tailscale wants your permission first. Open {link} and allow it, then press the button again.")
    raise CheddarError(f"Tailscale wouldn't do it: {words[:200] or 'it gave no reason'}")


def qr(words):
    """A PNG of a QR code, to point a phone's camera at."""
    import cv2
    code = cv2.QRCodeEncoder.create().encode(words)
    code = cv2.copyMakeBorder(code, 2, 2, 2, 2, cv2.BORDER_CONSTANT, value=255)
    return cv2.imencode(".png", cv2.resize(code, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST))[1].tobytes()
