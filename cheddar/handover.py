"""Pages and files that move on to another computer: "continue on my other PC", "send the newest download to Fame's PC".

The other side has to allow it, for each friend. What arrives is never opened by itself, except pages, which open in the browser. Files go into
Downloads under a name that is safe there and never replaces anything, and programs only come from the owner's own computers."""

import hashlib
import ipaddress
import json
import logging
import os
import re
import secrets
import shutil
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

from . import CheddarError, clipboard, desk, keys, pc, text
from .link import PIECE, clean
from .store import GhostModeError
from .waiting import PARTS

log = logging.getLogger("cheddar")

MOST = 500 << 20            # bytes of one file
SPARE = 300 << 20           # that have to stay free on the disk
MOST_TABS = 30
PAGES_PER_MINUTE = 40       # from one friend
AT_ONCE = 2                 # files that arrive at the same time
PROGRESS = 10               # seconds between two lines about it
UNFINISHED = re.compile(r"cheddar-[0-9a-f]{16}\.receiving")

# What Windows, a Mac or Linux would run, or what can bring such a thing along in a wrapping that hides where it came from.
PROGRAMS = set("""exe com scr pif bat cmd ps1 psm1 psd1 ps1xml psc1 vbs vbe vb js jse mjs wsf wsh wsc sct hta msi msp mst msix msixbundle appx appxbundle appinstaller
    application appref-ms gadget lnk url scf reg inf ins isp jar jnlp cpl dll sys drv ocx msc chm hlp diagcab diagpkg library-ms search-ms searchconnector-ms
    settingcontent-ms theme themepack deskthemepack xll wll xlam ppam docm dotm xlsm xltm xlsb pptm potm ppsm sldm ade adp mda mde accde one iso img vhd vhdx wim
    sh bash zsh csh fish run command tool workflow scpt applescript app pkg mpkg dmg deb rpm apk appimage desktop service py pyw pyc pyz rb pl php lua""".split())
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³])(?:\s*\..*)?", re.I)


def safe_name(name):
    """The name that a file from somewhere else gets here. Never a path, and nothing that is something else to Windows."""
    name = unicodedata.normalize("NFC", str(name)[:2000])
    name = "".join(c for c in name if unicodedata.category(c)[0] != "C")      # also the letters that turn "gpj.exe" around
    name = re.sub(r'[<>:"|?*]', "_", re.split(r"[\\/]", name)[-1])
    name = re.sub(r"\s+", " ", name).strip(" .")
    if _RESERVED.fullmatch(name):
        name = "_" + name
    stem, dot, kind = name.rpartition(".")
    if dot and len(kind) <= 16:
        stem = stem.encode()[:149 - len(kind.encode())].decode("utf-8", "ignore").rstrip(" .")       # file systems count bytes, and Greek letters are two
        name = f"{stem or 'file'}.{kind}"
    else:
        name = name.encode()[:150].decode("utf-8", "ignore").rstrip(" .")
    return name or "file"


def there(friend):
    """'the laptop', or "Fame's pc"."""
    return text.the(friend["called"])


def is_program(name):
    return name.rpartition(".")[2].strip().lower() in PROGRAMS and "." in name


def good_page(url, own=False):
    """The address of a page as it may be opened, or None. Others only get to open ordinary sites, not something in this house."""
    try:
        parts = urlsplit(str(url).strip())
        host, port = (parts.hostname or "").encode("idna").decode(), parts.port
    except ValueError:      # UnicodeError is one too
        return None
    if parts.scheme not in ("http", "https") or parts.username is not None or parts.password is not None or not host:
        return None
    try:
        number = ipaddress.ip_address(host)
    except ValueError:
        number = None
    if host == "localhost" or host.endswith(".localhost") or number and (number.is_loopback or number.is_unspecified):
        return None
    usual = number is None and re.fullmatch(r"(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,24}|xn--[a-z0-9-]{2,59})", host)
    if not usual and not (own and re.fullmatch(r"[a-z0-9:][a-z0-9.:_-]*", host)) or port and not own:
        return None
    host = f"[{host}]" if ":" in host else host
    plain = lambda part: quote(part, safe="/:?@!$&()*+,;=~%-._#[]")
    out = urlunsplit((parts.scheme, host + (f":{port}" if port else ""), plain(parts.path), plain(parts.query), plain(parts.fragment)))
    return out if len(out) <= 2000 else None


class Browser:
    """Reads the addresses out of the browser as a person would: click into the address, copy, leave."""

    def __init__(self, keyboard=keys, board=clipboard, sleep=time.sleep, windows=None):
        self.keys, self.board, self.sleep = keyboard, board, sleep
        self.windows = windows or (lambda: pc._windows() if pc.WINDOWS else [])

    def _in_front(self):
        """Bring the browser that was used last to the front. Returns the window that was there before, if it was another one."""
        handle, _, program = self.keys.front()
        if program.lower() in desk.BROWSERS:
            return None
        browser = next((h for h, _, p in self.windows() if p.lower().removesuffix(".exe") in desk.BROWSERS), None)
        if not browser:
            raise CheddarError("I see no browser window.")
        self.keys.focus(browser)
        return handle

    def _address(self):
        """What stands in the address bar of the tab in front, or ""."""
        self.board.clear()
        self.keys.press("ctrl", "l")
        self.sleep(0.12)
        self.keys.press("ctrl", "c")
        found = ""
        for _ in range(10):
            self.sleep(0.05)
            found = self.board.words().strip()
            if found:
                break
        self.keys.press("escape")
        self.keys.press("escape")
        return found

    def addresses(self, every=False):
        """Of the tab in front of the user, or of all in that window."""
        if not pc.WINDOWS and self.keys is keys:
            raise CheddarError("I can only read the address of a page on Windows.")
        self.keys.let_go()
        before = self._in_front()
        try:
            with self.board.kept():
                return self._all() if every else [self._address()]
        finally:
            if before:
                self.keys.focus(before)

    def _all(self):
        """Walk through the tabs until it starts again. Two in a row have to be as at the start, since the same page can be open twice."""
        seen, back = [], 0
        while len(seen) < MOST_TABS + 2:
            seen.append(self._address())
            if len(seen) >= 3 and seen[-2:] == seen[:2]:
                back, seen = 1, seen[:-2]
                break
            self.keys.press("ctrl", "pagedown")
            self.sleep(0.15)
        else:
            back, seen = len(seen), seen[:MOST_TABS]
        for _ in range(back):       # to where the user was
            self.keys.press("ctrl", "pageup")
            self.sleep(0.03)
        return list(dict.fromkeys(seen))


class Handover:
    def __init__(self, assistant, kit, browser=None, clock=time.time):
        self.assistant, self.kit, self.browser, self.clock = assistant, kit, browser or Browser(), clock
        self.friends, self.store = assistant.friends, assistant.store
        self.computer = assistant.hands.computer if assistant.hands else pc.Computer()
        self.lock = threading.Lock()
        self.sending = None                 # {"name", "to", "size", "sent"} while a file is on its way
        self.stopped = threading.Event()
        self.pages, self.arriving = {}, threading.BoundedSemaphore(AT_ONCE)     # friend id: when they opened something here
        self.friends.link.parts.update({"page": self._page, "file": self._file})

    def start(self):
        """What was left behind when this computer went off in the middle of a file."""
        for left in self.downloads.glob("cheddar-*.receiving") if self.downloads.is_dir() else ():
            if UNFINISHED.fullmatch(left.name):
                left.unlink(missing_ok=True)

    def stop(self):
        self.stopped.set()

    @property
    def downloads(self):
        return Path(self.computer._folder("Downloads"))

    def _refused(self, friend, status):
        return CheddarError({
            "not_shared": f"{text.capitalize(there(friend))} doesn't take pages and files from here yet. Switch that on there, on Cheddar's Tools page.",
            "busy": f"{text.capitalize(there(friend))} can't take more just now. Try again in a minute."}.get(status, f"{text.capitalize(there(friend))} couldn't do that."))

    # -- pages, from here -----------------------------------------------------------------------------------------------

    def send_page(self, friend, url):
        """Open a page over there."""
        if self.store.ghost:
            raise GhostModeError
        page = good_page(url, friend["own"])
        if not page:
            raise CheddarError("That page is only on this computer." if re.match(r"https?://(?:localhost|127\.|\[::1)", str(url)) else "I can only send ordinary web pages.")
        status, answer = self.friends.link.near(friend["id"], {"do": "page", "url": page})
        if status == "failed":
            raise CheddarError(_words(answer) or f"{text.capitalize(there(friend))} couldn't open that.")
        if status != "answered":
            raise self._refused(friend, status)
        return page

    def continue_there(self, friend):
        """The page in front of the user goes on over there."""
        if self.store.ghost:
            raise GhostModeError
        found = self.browser.addresses()[0]
        if not found:
            raise CheddarError("I couldn't read the address of that page.")
        return f"{pc.site_of(self.send_page(friend, found))} is open on {there(friend)}."

    def send_tabs(self, friend):
        """All of them, on a thread, since that takes a few seconds."""
        if self.store.ghost:
            raise GhostModeError

        def work():
            pages = [p for p in (good_page(a, friend["own"]) for a in self.browser.addresses(every=True)) if p]
            if not pages:
                raise CheddarError("I found no pages to send.")
            for page in pages:
                self.send_page(friend, page)
            return f"{text.pluralize(len(pages), 'page')} opened on {there(friend)}."
        self._later(work)
        return "One moment. Don't touch the keyboard."

    def _later(self, work):
        def run():
            try:
                said = work()
            except GhostModeError:
                said = "Ghost mode is on, so I stopped."
            except CheddarError as error:
                said = str(error)
            except Exception:
                log.exception("sending something failed")
                said = "Something went wrong while sending that."
            if said:
                self.kit.announce(said)
        threading.Thread(target=run, name="handover", daemon=True).start()

    # -- files, from here -------------------------------------------------------------------------------------------------

    def newest_download(self):
        folder = self.downloads
        found = [f for f in folder.iterdir() if f.is_file() and not f.name.startswith((".", "~")) and f.name.lower() != "desktop.ini"
                 and f.suffix.lower() not in (*PARTS, ".tmp", ".receiving")] if folder.is_dir() else []
        return max(found, key=lambda f: f.stat().st_mtime, default=None)

    def find(self, name, folder=None):
        """The file that is meant, or None. `folder`: "desktop" and so on, if that was said."""
        where = self.computer.folder(folder) if folder else None
        if where:
            files = [f for f in Path(where).iterdir() if f.is_file() and not f.name.startswith((".", "~"))] if Path(where).is_dir() else []
            exact = next((f for f in files if f.name.lower() == name.strip().lower()), None)
            return exact or pc.closest(name, files, lambda f: f.stem, least=0.7)[0]
        return self.computer.find_file(name)

    def check(self, friend, path):
        """Raises a sentence if this file can't go there."""
        if self.store.ghost:
            raise GhostModeError
        if is_program(path.name) and not friend["own"]:
            raise CheddarError("Programs only go to your own computers.")
        if path.stat().st_size > MOST:
            raise CheddarError(f"{path.name} is too big. Up to {MOST >> 20} megabytes is fine.")

    def send_file(self, friend, path):
        self.check(friend, path)
        row = {"name": path.name, "to": there(friend), "size": path.stat().st_size, "sent": 0}
        with self.lock:
            if self.sending:
                raise CheddarError(f"I'm still sending {self.sending['name']}.")
            self.sending = row
            self.stopped.clear()

        def work():
            try:
                return self._send(friend, path, row)
            finally:
                self.sending = None
        self._later(work)
        return f"Sending {path.name} to {there(friend)}."

    def cancel(self):
        """Returns False if nothing was on its way."""
        self.stopped.set()
        return self.sending is not None

    def _send(self, friend, path, row):
        status, answer, wire = self.friends.link.open(friend["id"], {"do": "file", "name": path.name[-300:], "size": row["size"]})
        if wire is None:
            raise CheddarError(_words(answer)) if status == "failed" and _words(answer) else self._refused(friend, status)
        whole, said, answer = hashlib.sha256(), time.monotonic(), {}
        try:
            with open(path, "rb") as f:
                while piece := f.read(PIECE):
                    if self.stopped.is_set():
                        return "Okay, I stopped sending."
                    if self.store.ghost:
                        raise GhostModeError
                    whole.update(piece)
                    wire.send(b"P", piece)
                    row["sent"] += len(piece)
                    if time.monotonic() - said > PROGRESS:
                        said = time.monotonic()
                        self.kit.note(f"{path.name}: {row['sent'] * 100 // max(1, row['size'])} percent is on {there(friend)}.")
            wire.tell(done=whole.hexdigest())
            answer = wire.told()
        except PermissionError:
            raise CheddarError(f"I can't read {path.name}. Another program may be using it.") from None
        except OSError:
            try:
                answer = wire.told()        # perhaps it said why
            except OSError:
                pass
        finally:
            wire.close()
        if answer.get("saved") is not True:
            raise CheddarError(_words(answer) or f"The connection to {there(friend)} broke off, so {path.name} didn't arrive.")
        return f"{path.name} is on {there(friend)}."

    # -- from somewhere else. On a thread of the link. ----------------------------------------------------------------------

    def _allowed(self, friend):
        return "not_shared" if not friend["share"]["receive"] else "busy" if self.store.ghost else ""

    def _page(self, friend, what):
        refused = self._allowed(friend)
        if refused:
            return refused, {}
        page = good_page(what.get("url"), friend["own"]) if isinstance(what.get("url"), str) else None
        if not page:
            raise CheddarError("That Cheddar only opens ordinary web pages.")
        with self.lock:
            now = self.clock()
            before = [t for t in self.pages.get(friend["id"], []) if now - t < 60]
            if len(before) >= PAGES_PER_MINUTE:
                return "busy", {}
            self.pages[friend["id"]] = [*before, now]
        try:
            self.computer._hand_over(page)
        except OSError:
            raise CheddarError("The browser there didn't open.") from None
        if not friend["own"]:
            self.friends.link.note_asked(friend["name"], f"open {pc.site_of(page)}")
            self.kit.announce(f"{friend['name']} sent you a page from {pc.site_of(page)}.", quiet=bool(before) or self._hush())
        return "answered", {}

    def _hush(self):
        return bool(self.kit.quiet() or self.kit.playing())

    def _file(self, friend, what):
        refused = self._allowed(friend)
        if refused:
            return refused, {}
        size, name = what.get("size"), what.get("name")
        if not isinstance(name, str) or type(size) is not int or size < 0:
            raise CheddarError("I didn't understand which file that is.")
        name = safe_name(name)
        if size > MOST:
            raise CheddarError(f"That file is too big. Up to {MOST >> 20} megabytes is fine.")
        if is_program(name) and not friend["own"]:
            raise CheddarError("That Cheddar doesn't take programs from friends.")
        folder = self.downloads
        if not folder.is_dir():
            raise CheddarError("That computer has no Downloads folder.")
        if shutil.disk_usage(folder).free < size + SPARE:
            raise CheddarError("There isn't enough room for it on that computer.")
        return "go on", {}, lambda wire: self._take(friend, folder, name, size, wire)

    def _take(self, friend, folder, name, size, wire):
        if not self.arriving.acquire(blocking=False):
            wire.tell(text="Other files are still arriving there. Try again in a minute.")
            return
        part = folder / f"cheddar-{secrets.token_hex(8)}.receiving"
        try:
            whole, got = hashlib.sha256(), 0
            with open(part, "xb") as f:
                while True:
                    kind, data = wire.receive()
                    if kind == b"E":
                        break
                    got += len(data)
                    if got > size:
                        raise ConnectionError("more than was said")
                    whole.update(data)
                    f.write(data)
            if got != size or not _is_done(data, whole.hexdigest()):
                wire.tell(text="The file changed on the way. Send it again.")
                return
            if self.store.ghost or not any(f["id"] == friend["id"] and f["share"]["receive"] for f in self.friends.link.friends()):
                wire.tell(text="That was switched off there in the meantime.")
                return
            if pc.WINDOWS and not friend["own"]:
                self._mark(part)
            saved = self._put(part, folder, name)
            wire.tell(saved=True)
        except ConnectionError:
            raise
        except OSError as error:
            log.warning("could not save a file from a friend: %s", error)
            wire.tell(text="That computer couldn't save it.")
            return
        finally:
            part.unlink(missing_ok=True)
            self.arriving.release()
        self.friends.link.note_asked(friend["name"], f"send you {saved.name}")
        who = text.capitalize(there(friend)) if friend["own"] else friend["name"]
        self.kit.announce(f"{who} sent you {saved.name}. It's in Downloads.", quiet=self._hush())

    @staticmethod
    def _mark(path):
        """Windows warns before it opens something that came from the internet, if it is marked like this."""
        try:
            Path(f"{path}:Zone.Identifier").write_text("[ZoneTransfer]\r\nZoneId=3\r\n", "ascii", newline="")
        except OSError:     # some disks can't
            pass

    @staticmethod
    def _put(part, folder, name):
        """Give it its name, or "name (2)" if there is one already."""
        stem, dot, kind = name.rpartition(".")
        if not stem:
            stem, dot, kind = name, "", ""
        for n in range(1, 1000):
            target = folder / (name if n == 1 else f"{stem} ({n}){dot}{kind}")
            try:
                open(target, "xb").close()      # now nobody else can take that name
            except FileExistsError:
                continue
            try:
                os.replace(part, target)
            except OSError:
                target.unlink(missing_ok=True)
                raise
            return target
        raise FileExistsError(name)


def _words(answer):
    return clean(answer.get("text"), 200)


def _is_done(data, expected):
    try:
        said = json.loads(data)
    except (ValueError, RecursionError):
        return False
    return isinstance(said, dict) and said.get("done") == expected
