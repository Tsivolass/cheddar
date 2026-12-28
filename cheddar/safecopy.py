"""An encrypted copy of my memory on a friend's computer, or another one of the owner's, that nobody there can open.

One random key, which the owner has on paper as 24 words, opens everything. From it come a key for each copy and a signing key. The friend's
Cheddar only has the public half of that one: it hands a copy to whoever proves that they have the words, so that it also works after a new start
on another computer, and can't open anything itself.

A copy is a backup without the keys to other things, cut into pieces. Each is encrypted together with its number, how many there are, which copy
it belongs to and when that was made, so none can be changed, left out, swapped or taken from another copy without me noticing."""

import hashlib
import hmac
import json
import logging
import re
import secrets
import shutil
import sqlite3
import threading
import time
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import CheddarError, computer, recoverywords, text, update
from .handover import there
from .link import PIECE, clean
from .store import GhostModeError

log = logging.getLogger("cheddar")

KEY_FILE = "safe-copy-key"      # in the data folder, by itself: backups leave it out
WEEK = 7 * 86400
LATE = 2 * 86400                # after this it doesn't wait for a quiet moment any more
TRY_AGAIN = 3600
WORRY = 21 * 86400
LOOK_EVERY = 300
IDLE = 600                      # seconds without the keyboard that make a quiet moment
PART = PIECE - 16               # bytes of a piece before it is encrypted
KEPT = 2                        # copies of each friend
SIZES = (200, 500, 1000, 2000, 5000)    # megabytes a friend may use here
USUAL = 1000
SPARE = 1 << 30                 # bytes that stay free on the disk
AT_ONCE = 2

# What opens other things or belongs to one computer. It stays where it is, also when a copy is brought back.
OWN = ("link_friends", "link_me", "link_seen", "link_log", "friends_on", "web_key", "push_key", "phones", "spotify", "tv", "lights", "safe copy", "safe copy limit", "ghost", "computer_name")
_SECRET = re.compile(r'"(?:key|token|secret|password|refresh|access|psk|pin)"\s*:')
_ID = re.compile(r"[0-9a-f]{32}")


# -- from the words to a copy and back ----------------------------------------------------------------------------------


def _derived(key, what):
    return hmac.new(key, what, hashlib.sha256).digest()


def proof_key(key):
    return Ed25519PrivateKey.from_private_bytes(_derived(key, b"cheddar proof"))


def verifier(key):
    """What the friend's Cheddar gets to know, in hex. It can check a proof with it, and nothing else."""
    return proof_key(key).public_key().public_bytes_raw().hex()


def _claim(nonce, me, them, want):
    return b"\n".join((b"cheddar safe copy", nonce.encode(), me.encode(), them.encode(), want.encode()))


def _about(number, index, count, made):
    return b"cheddar copy 1" + bytes.fromhex(number) + index.to_bytes(8, "big") + count.to_bytes(8, "big") + int(made).to_bytes(8, "big")


def seal(key, source, target, made):
    """Encrypt a file. Returns what has to be known about the copy: {"id", "made", "count", "size"}."""
    number, size = secrets.token_hex(16), source.stat().st_size
    count, box = max(1, -(-size // PART)), AESGCM(_derived(key, b"cheddar copy" + bytes.fromhex(number)))
    with open(source, "rb") as f, open(target, "wb") as out:
        for n in range(count):
            out.write(box.encrypt(n.to_bytes(12, "big"), f.read(PART), _about(number, n, count, made)))
    return {"id": number, "made": int(made), "count": count, "size": target.stat().st_size}


def unseal(key, row, source, target):
    """The opposite. Raises a sentence if anything about it isn't as it was made."""
    box = AESGCM(_derived(key, b"cheddar copy" + bytes.fromhex(row["id"])))
    try:
        with open(source, "rb") as f, open(target, "wb") as out:
            for n in range(row["count"]):
                out.write(box.decrypt(n.to_bytes(12, "big"), f.read(PIECE), _about(row["id"], n, row["count"], row["made"])))
            if f.read(1):
                raise InvalidTag
    except (InvalidTag, OverflowError, ValueError):
        Path(target).unlink(missing_ok=True)
        raise CheddarError("That copy is damaged, so I didn't use it. Nothing here has changed.") from None


def read_row(given):
    """What the other side says about a copy, checked, or None."""
    if not isinstance(given, dict) or not isinstance(given.get("id"), str) or not _ID.fullmatch(given["id"]):
        return None
    count, size, made = (given.get(k) for k in ("count", "size", "made"))
    if not all(type(n) is int and 0 < n < 1 << 45 for n in (count, size, made)) or not (count - 1) * PIECE < size <= count * PIECE:
        return None
    return {"id": given["id"], "made": made, "count": count, "size": size}


def pack(store, target):
    """My memory as a zip file, without what opens other things."""
    whole, spare = target.with_name("whole.zip"), target.with_name("memory.db")
    try:
        computer.backup(store.folder, whole)
        with zipfile.ZipFile(whole) as archive:
            with archive.open("cheddar.db") as packed, open(spare, "wb") as out:
                shutil.copyfileobj(packed, out)
            with closing(sqlite3.connect(spare)) as db:
                borrowed = {row[0] for row in db.execute("SELECT picture FROM borrowed WHERE picture IS NOT NULL")}     # those belong to friends
                db.execute("PRAGMA secure_delete = ON")
                db.execute("DELETE FROM borrowed")
                for name, value in db.execute("SELECT key, value FROM state").fetchall():
                    if name in OWN or _SECRET.search(value):
                        db.execute("DELETE FROM state WHERE key = ?", (name,))
                db.commit()
                db.execute("VACUUM")
            with zipfile.ZipFile(target, "w") as out:
                out.write(spare, "cheddar.db", zipfile.ZIP_DEFLATED)
                for name in archive.namelist():
                    if name.startswith("snapshots/") and name.removeprefix("snapshots/") not in borrowed:
                        out.writestr(name, archive.read(name))
    finally:
        whole.unlink(missing_ok=True)
        spare.unlink(missing_ok=True)


def merge(store, source, target, more):
    """A copy that can be put in place on this computer: with its own links, keys and cameras. `more`: {state: value}."""
    spare = target.with_name("memory.db")
    try:
        with zipfile.ZipFile(source) as archive:
            with archive.open("cheddar.db") as packed, open(spare, "wb") as out:
                shutil.copyfileobj(packed, out)
            with closing(sqlite3.connect(spare)) as db:
                mine = {r["key"]: r["value"] for r in store.rows("SELECT key, value FROM state") if r["key"] in OWN or _SECRET.search(r["value"])}
                for name, value in {**mine, **{k: json.dumps(v) for k, v in more.items()}}.items():
                    db.execute("INSERT INTO state (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value", (name, value))
                db.commit()
            with zipfile.ZipFile(target, "w") as out:
                out.write(spare, "cheddar.db", zipfile.ZIP_DEFLATED)
                if (store.folder / "settings.json").is_file():
                    out.write(store.folder / "settings.json", "settings.json")
                for name in archive.namelist():
                    if name.startswith("snapshots/"):
                        out.writestr(name, archive.read(name))
    except (KeyError, zipfile.BadZipFile, sqlite3.DatabaseError):
        raise CheddarError("That copy is damaged, so I didn't use it. Nothing here has changed.") from None
    finally:
        spare.unlink(missing_ok=True)


def read_key(folder):
    try:
        key = bytes.fromhex((folder / KEY_FILE).read_text("ascii").strip())
        return key if len(key) == 32 else None
    except (OSError, ValueError):
        return None


def save_key(folder, key):
    """Readable only by whoever runs Cheddar. None removes it."""
    if key is None:
        return (folder / KEY_FILE).unlink(missing_ok=True)
    part = folder / (KEY_FILE + ".part")
    part.unlink(missing_ok=True)
    part.touch(mode=0o600)
    part.write_text(key.hex(), "ascii")
    part.replace(folder / KEY_FILE)


def day(at):
    d = datetime.fromtimestamp(at)
    return f"{d.day} {d:%B}" + (f" {d.year}" if d.year != datetime.now().year else "")


# -- what I keep for others ----------------------------------------------------------------------------------------------


class Keeper:
    """Copies of friends. A folder for each public key, since a friend who starts anew has another number, but the same words."""

    def __init__(self, assistant, clock=time.time):
        self.friends, self.store, self.clock = assistant.friends, assistant.store, clock
        self.folder = self.store.folder / "kept"
        self.lock, self.busy, self.slots = threading.Lock(), set(), threading.BoundedSemaphore(AT_ONCE)
        self.friends.link.parts["safe copy"] = self._asked

    @property
    def limit(self):
        """Megabytes for each friend."""
        return self.store.get_state("safe copy limit", USUAL)

    def _read(self, place):
        try:
            row = json.loads((place / "about.json").read_text("utf-8"))
            copies = [r for r in map(read_row, row["copies"]) if r and (place / r["id"]).is_file()]
            return {"friend": str(row["friend"]), "name": str(row["name"]), "copies": sorted(copies, key=lambda r: -r["made"])}
        except (OSError, ValueError, KeyError, TypeError):
            return {"friend": "", "name": "", "copies": []}

    @staticmethod
    def _write(place, row):
        place.mkdir(parents=True, exist_ok=True)
        part = place / "about.part"
        part.write_text(json.dumps(row), "utf-8")
        part.replace(place / "about.json")

    def rows(self):
        """[{"key", "name", "made", "size"}] for the page."""
        out = []
        for place in sorted(self.folder.iterdir()) if self.folder.is_dir() else ():
            row = self._read(place)
            size = sum(f.stat().st_size for f in place.iterdir() if f.is_file())
            out.append({"key": place.name, "name": row["name"], "made": row["copies"][0]["made"] if row["copies"] else None, "size": size})
        return out

    def drop(self, key=None, friend=None):
        """Delete what I keep for somebody. Returns whether there was something."""
        found = [p for p in (self.folder.iterdir() if self.folder.is_dir() else ()) if p.name == key or friend and self._read(p)["friend"] == friend]
        for place in found:
            shutil.rmtree(place, ignore_errors=True)
        return bool(found)

    def _asked(self, friend, what):
        want, key = what.get("want"), what.get("verifier")
        if want not in ("put", "list", "get", "forget") or not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
            raise CheddarError("I didn't understand what to do with that copy.")
        if want == "put" and not friend["share"]["keep"]:
            return "not_shared", {}
        if self.store.ghost:
            return "busy", {}
        return "go on", {}, lambda wire: self._serve(friend, want, key, wire)

    def _serve(self, friend, want, key, wire):
        nonce = secrets.token_hex(32)
        wire.tell(nonce=nonce)
        given = wire.told()
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(bytes.fromhex(str(given.get("proof"))), _claim(nonce, friend["id"], self.friends.link.me, want))
        except (InvalidSignature, ValueError):
            return wire.tell(problem="These aren't the right words.")
        with self.lock:
            free = key not in self.busy and self.slots.acquire(blocking=False)
            if free:
                self.busy.add(key)
        if not free:
            return wire.tell(problem="That Cheddar is busy with another copy. Try again in a few minutes.")
        try:
            getattr(self, f"_{want}")(friend, self.folder / hashlib.sha256(bytes.fromhex(key)).hexdigest()[:32], given, wire)
        except ConnectionError:
            raise
        except OSError as error:
            log.warning("could not keep a copy: %s", error)
            wire.tell(problem="That computer couldn't save it.")
        finally:
            with self.lock:
                self.busy.discard(key)
                self.slots.release()

    def _list(self, friend, place, given, wire):
        wire.tell(copies=self._read(place)["copies"], limit=self.limit)

    def _forget(self, friend, place, given, wire):
        shutil.rmtree(place, ignore_errors=True)
        wire.tell(gone=not place.exists())

    def _put(self, friend, place, given, wire):
        row, limit = read_row(given), (self.limit << 20) // KEPT
        if not row:
            return wire.tell(problem="I didn't understand what to do with that copy.")
        if row["size"] > limit:
            return wire.tell(problem=f"The copy has {row['size'] >> 20} megabytes, and there is only room for {limit >> 20} there. More can be allowed on its Tools page.")
        place.mkdir(parents=True, exist_ok=True)
        part = place / f"{row['id']}.part"
        for left in place.glob("*.part"):       # of a copy that nobody finished
            if left != part:
                left.unlink(missing_ok=True)
        if shutil.disk_usage(place).free < row["size"] + SPARE:
            return wire.tell(problem="There isn't enough room on that computer.")
        have = min(part.stat().st_size // PIECE if part.exists() else 0, row["count"] - 1)
        wire.tell(have=have)
        with open(part, "r+b" if part.exists() else "wb") as f:
            f.truncate(have * PIECE)
            f.seek(have * PIECE)
            for n in range(have, row["count"]):
                kind, data = wire.receive()
                if kind != b"P" or len(data) != (PIECE if n < row["count"] - 1 else row["size"] - n * PIECE):
                    raise ConnectionError("not the piece that was announced")
                f.write(data)
        if wire.told().get("sha256") != _sum(part):
            part.unlink()
            return wire.tell(problem="The copy arrived damaged. I'll send it again later.")
        if not any(f["id"] == friend["id"] and f["share"]["keep"] for f in self.friends.link.friends()):
            shutil.rmtree(place, ignore_errors=True)
            return wire.tell(problem="That was switched off there in the meantime.")
        with self.lock:
            part.replace(place / row["id"])
            copies = sorted([r for r in self._read(place)["copies"] if r["id"] != row["id"]] + [row], key=lambda r: -r["made"])
            self._write(place, {"friend": friend["id"], "name": friend["called"] if friend["own"] else friend["name"], "copies": copies[:KEPT]})
            for old in copies[KEPT:]:
                (place / old["id"]).unlink(missing_ok=True)
        wire.tell(saved=True)

    def _get(self, friend, place, given, wire):
        row = next((r for r in self._read(place)["copies"] if r["id"] == given.get("id")), None)
        have = given.get("have")
        if not row or type(have) is not int or not 0 <= have <= row["count"]:
            return wire.tell(problem="That copy isn't there any more.")
        wire.tell(**row)
        with open(place / row["id"], "rb") as f:
            f.seek(have * PIECE)
            while piece := f.read(PIECE):
                wire.send(b"P", piece)


def _sum(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


# -- my own copy ------------------------------------------------------------------------------------------------------------


class SafeCopy:
    def __init__(self, assistant, kit, clock=time.time):
        self.assistant, self.kit, self.clock = assistant, kit, clock
        self.friends, self.store = assistant.friends, assistant.store
        self.folder = self.store.folder / "safe copy"
        self.new = None             # (key, friend id) that was just made: its words are on the page, and nothing is kept yet
        self.doing, self.problem = "", ""       # for the page
        self.wanted = False         # did they ask for one just now?
        self.lock, self.stopping, self.soon, self.thread = threading.Lock(), threading.Event(), threading.Event(), None

    @property
    def row(self):
        """{"friend", "last": what is over there or None, "waiting": one that isn't there yet, "tried", "forget"} or {}."""
        return self.store.get_state("safe copy", {})

    def _set(self, **changes):
        self.store.set_state("safe copy", {**self.row, **changes})

    @property
    def on(self):
        return bool(self.row.get("friend")) and not self.row.get("forget") and read_key(self.store.folder) is not None

    def friend(self, number=None):
        return next((f for f in self.friends.link.friends() if f["id"] == (number or self.row.get("friend"))), None)

    # -- talking to the friend's Cheddar ----------------------------------------------------------------------------------

    def _open(self, friend, key, want, **more):
        """Prove that I have the words. Returns the Sealed."""
        if not friend:
            raise CheddarError("I'm not linked with that friend any more.")
        status, answer, wire = self.friends.link.open(friend["id"], {"do": "safe copy", "want": want, "verifier": verifier(key)})
        called = text.capitalize(there(friend))
        if wire is None:
            raise CheddarError({"not_shared": f"{called} doesn't keep a safe copy for you yet. Switch that on there, on Cheddar's Tools page.",
                                "busy": f"{called} can't do that just now. I'll try again later."}.get(status, clean(answer.get("text"), 200) or f"{called} couldn't do that."))
        try:
            nonce = str(wire.told().get("nonce"))
            wire.tell(proof=proof_key(key).sign(_claim(nonce, self.friends.link.me, friend["id"], want)).hex(), **more)
        except OSError:
            wire.close()
            raise CheddarError(f"The connection to {there(friend)} broke off.") from None
        return wire

    @staticmethod
    def _answer(wire):
        said = wire.told()
        if "problem" in said:
            raise CheddarError(clean(said["problem"], 200) or "That didn't work.")
        return said

    def _ask(self, friend, key, want):
        wire = self._open(friend, key, want)
        try:
            return self._answer(wire)
        except OSError:
            raise CheddarError(f"The connection to {there(friend)} broke off.") from None
        finally:
            wire.close()

    # -- starting and stopping -----------------------------------------------------------------------------------------------

    def begin(self, number):
        """The words to write down. They are shown this once, and nothing is kept until `confirm`."""
        if not self.friend(number):
            raise CheddarError("I'm not linked with that friend.")
        self.new = secrets.token_bytes(32), number
        return recoverywords.write(self.new[0])

    def confirm(self, third, last):
        """They wrote the words down, and give two of them to show it."""
        if not self.new:
            raise CheddarError("Start again, please. I don't have the words any more.")
        key, number = self.new
        words = recoverywords.write(key)
        if [w.strip().lower() for w in (third, last)] != [words[2], words[-1]]:
            raise CheddarError("Those aren't word 3 and word 24. Look at your paper.")
        old, before = read_key(self.store.folder), self.row
        save_key(self.store.folder, key)
        self.new = None
        self._clean()
        self.store.set_state("safe copy", {"friend": number})
        if old and before.get("friend"):
            threading.Thread(target=self._try_forget, args=(self.friend(before["friend"]), old), name="safe copy", daemon=True).start()
        self.soon.set()

    def stop_keeping(self):
        """No more copies, and the ones over there are deleted, as soon as that Cheddar can be reached."""
        if self.row.get("friend"):
            self._clean()
            self._set(forget=True, waiting=None)
            self.soon.set()

    def _try_forget(self, friend, key):
        try:
            return bool(friend) and self._ask(friend, key, "forget").get("gone") is True
        except CheddarError as error:
            log.info("a safe copy isn't deleted yet: %s", error)
            return False

    def _clean(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    # -- making a copy ------------------------------------------------------------------------------------------------------------

    def copy(self):
        """Make one and bring it over, or go on with one that didn't arrive. Raises a sentence."""
        if self.store.ghost:
            raise GhostModeError
        if not self.lock.acquire(blocking=False):
            raise CheddarError("I'm already on it.")
        try:
            key, friend = read_key(self.store.folder), self.friend()
            if key is None or not friend:
                raise CheddarError("I'm not linked with that friend any more. Choose another one for the safe copy.")
            self._set(tried=self.clock())
            row, file = self.row.get("waiting"), self.folder / "copy"
            if not row or not file.is_file() or self.clock() - row["made"] > WEEK:
                self.doing = "Packing my memory."
                self._clean()
                self.folder.mkdir(mode=0o700)
                try:
                    pack(self.store, self.folder / "memory.zip")
                    row = seal(key, self.folder / "memory.zip", file, self.clock())
                finally:
                    (self.folder / "memory.zip").unlink(missing_ok=True)
                self._set(waiting=row)
            self._send(friend, key, row, file)
            self.problem = ""
            if read_key(self.store.folder) == key:      # they may have started anew in the meantime
                self._clean()
                self._set(last=row, waiting=None, worried=False)
        except (CheddarError, GhostModeError) as error:
            self.problem = str(error) or "Not in ghost mode."
            raise
        except OSError as error:
            self.problem = f"I couldn't write the copy ({error.strerror})."
            raise CheddarError(self.problem) from None
        finally:
            self.doing = ""
            self.lock.release()

    def _send(self, friend, key, row, file):
        whole = _sum(file)
        wire = self._open(friend, key, "put", **row)
        try:
            have = self._answer(wire).get("have")
            if type(have) is not int or not 0 <= have < row["count"]:
                raise CheddarError(f"{text.capitalize(there(friend))} gave an answer that I don't understand.")
            with open(file, "rb") as f:
                f.seek(have * PIECE)
                for n in range(have, row["count"]):
                    if self.stopping.is_set() or self.store.ghost or self.row.get("forget"):
                        raise CheddarError("I stopped in the middle. I'll go on later.")
                    self.doing = f"Sending the safe copy: {n * 100 // row['count']} percent."
                    wire.send(b"P", f.read(PIECE))
            wire.tell(sha256=whole)
            wire.connection.settimeout(120)     # it reads the whole copy once more
            if self._answer(wire).get("saved") is not True:
                raise CheddarError(f"{text.capitalize(there(friend))} gave an answer that I don't understand.")
        except OSError:
            raise CheddarError(f"The connection to {there(friend)} broke off. I'll go on later.") from None
        finally:
            wire.close()

    def make_now(self):
        """Not only once a week, but because they want one. They hear how it went."""
        self.wanted = True
        self.soon.set()

    def in_words(self):
        """"Is my safe copy up to date?\""""
        if not self.on:
            return "There is no safe copy yet. You can start one on my Tools page."
        last, friend = self.row.get("last"), self.friend()
        where = f"at {friend['name']}'s" if friend and not friend["own"] else f"on {there(friend)}" if friend else "at a friend's that I'm not linked with any more"
        if not last:
            return self.problem or "The first one is on its way."
        return f"{'Yes' if self.clock() - last['made'] < WEEK + LATE else 'No'}, the last one is from {day(last['made'])}, {where}."

    # -- bringing it back ------------------------------------------------------------------------------------------------------------

    def look(self, number, words):
        """What is there for these words: [{"id", "made", "size"}], the newest first."""
        key = recoverywords.read(words)
        friend = self.friend(number)
        copies = self._ask(friend, key, "list").get("copies")
        found = [r for r in map(read_row, copies if isinstance(copies, list) else ()) if r]
        if not found:
            raise CheddarError(f"{text.capitalize(there(friend))} has no copy for these words.")
        return found

    def bring_back(self, number, words, which=""):
        """Fetch a copy, check it, and start again with it. On a thread of its own; `doing` and `problem` tell how it goes."""
        key, friend = recoverywords.read(words), self.friend(number)
        updates = self.assistant.updates
        found = self.look(number, words)
        row = next((r for r in found if r["id"] == which), None) if which else found[0]
        if not row:
            raise CheddarError("That copy isn't there any more.")
        if not self.lock.acquire(blocking=False):
            raise CheddarError("I'm already on it.")
        self.problem, self.doing = "", "Fetching the copy."

        def work():
            try:
                self.fetch(friend, key, row)
                self.doing = "Checking the copy."
                self._ready(key, friend, row)
                if updates and updates.kept:
                    update.leave_job(self.store.folder, {"do": "restore", "made": day(row["made"])})
                    self.doing = "Starting again with the memory from the copy."
                    updates.again()
                else:
                    self.kit.note(f"The copy is ready. Stop me, and then run: cheddar restore \"{self.folder / 'memory.zip'}\"")
            except CheddarError as error:
                self.problem = str(error)
            except OSError as error:
                self.problem = f"I couldn't write the copy ({error.strerror})."
            except Exception:
                log.exception("bringing a copy back failed")
                self.problem = "Something went wrong. Nothing here has changed."
            finally:
                if self.problem:
                    self.doing = ""
                    self.kit.note(self.problem)
                self.lock.release()
        threading.Thread(target=work, name="safe copy", daemon=True).start()
        return row

    def fetch(self, friend, key, row):
        """Into `folder/copy`. Goes on where it broke off."""
        file = self.folder / f"{row['id']}.fetched"
        self.folder.mkdir(mode=0o700, exist_ok=True)
        for left in self.folder.iterdir():
            if left != file:
                left.unlink()
        have = file.stat().st_size // PIECE if file.exists() else 0
        wire = self._open(friend, key, "get", id=row["id"], have=have)
        try:
            if read_row(self._answer(wire)) != row:
                raise CheddarError("That copy has changed in the meantime. Try again.")
            with open(file, "r+b" if have else "wb") as f:
                f.truncate(have * PIECE)
                f.seek(have * PIECE)
                for n in range(have, row["count"]):
                    self.doing = f"Fetching the copy: {n * 100 // row['count']} percent."
                    kind, data = wire.receive()
                    if kind != b"P":
                        raise ConnectionError("not a piece")
                    f.write(data)
        except OSError:
            raise CheddarError(f"The connection to {there(friend)} broke off. Try again, and I go on from there.") from None
        finally:
            wire.close()

    def _ready(self, key, friend, row):
        """Open and check it, and make it fit this computer."""
        file, plain = self.folder / f"{row['id']}.fetched", self.folder / "opened.zip"
        try:
            unseal(key, row, file, plain)
            merge(self.store, plain, self.folder / "memory.zip", {"safe copy": {"friend": friend["id"], "last": row}})
        finally:
            plain.unlink(missing_ok=True)
            file.unlink(missing_ok=True)
        save_key(self.store.folder, key)

    # -- by itself -----------------------------------------------------------------------------------------------------------------------

    def due(self):
        """Is it time for a new one, and does it disturb nobody?"""
        row, now = self.row, self.clock()
        if not self.on or self.store.ghost or not self.friends.on or self.kit.playing() or now - row.get("tried", 0) < TRY_AGAIN:
            return False
        last = row.get("last")
        if not last or row.get("waiting"):
            return True
        age, idle = now - last["made"], self.assistant.hands.computer.idle() if self.assistant.hands else None
        return age > WEEK and (age > WEEK + LATE or self.kit.quiet() or idle is not None and idle > IDLE)

    def tick(self):
        row = self.row
        if row.get("forget"):
            key, friend = read_key(self.store.folder), self.friend()
            if key is None or not friend or self._try_forget(friend, key):
                save_key(self.store.folder, None)
                self.store.set_state("safe copy", {})
            return
        wanted, self.wanted = self.wanted, False
        if self.on and (wanted or self.due()):
            said = "The safe copy is done."
            try:
                self.copy()
            except (CheddarError, GhostModeError) as error:
                log.info("no safe copy this time: %s", error)
                said = str(error) or "Not in ghost mode."
            if wanted:
                self.kit.announce(said)
        last = self.row.get("last")
        if self.on and last and self.clock() - last["made"] > WORRY and not self.row.get("worried"):
            self._set(worried=True)
            self.kit.alert(f"The last safe copy of my memory is from {day(last['made'])}. {self.problem}".strip())

    def start(self):
        self.stopping.clear()
        self.thread = threading.Thread(target=self._run, name="safe copy", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.soon.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        self.soon.wait(60)          # there is enough to do at the start
        while not self.stopping.is_set():
            self.soon.clear()
            try:
                self.tick()
            except Exception:
                log.exception("the safe copy had a problem")
            self.soon.wait(LOOK_EVERY)
