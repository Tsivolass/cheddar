"""Tests how hard a level of the owner's game is. The built game plays itself with CheddarBalance.cs; I start it while nobody is at the computer,
end it if it hangs, and count what it wrote down.

I can't play a game myself, and a bot doesn't play like a person: the numbers are for comparing one version with the next.
"""

import json
import logging
import math
import secrets
import shutil
import statistics
import subprocess
import threading
import time
from collections import Counter
from pathlib import Path

from . import CheddarError, monitors, nightbuild, pc, text, tools, unitylog
from .link import clean
from .store import GhostModeError

log = logging.getLogger("cheddar")

HELPER = Path(__file__).parent / "web" / "CheddarBalance.cs"
FILE = "cheddar-balance.jsonl"
EVERY = 30              # seconds between two looks whether I can begin
RUNS, MOST_RUNS = 30, 500
MINUTES, MOST_MINUTES = 60, 240
HANG = 5 * 60           # seconds without a run coming to an end
KEPT = 10               # results of a game
FEW = 10                # fewer runs than this don't say much


def results_file(exe):
    """Where the game writes, or None."""
    log_ = unitylog.player_log(exe)
    return log_.parent / FILE if log_ else None


def is_game(exe):
    return Path(exe).suffix.lower() == ".exe" and Path(exe).is_file() and monitors.built_with_unity(exe) is not None


def wilson(wins, runs):
    """The range that the true share of wins is in, 19 times out of 20, as (lowest, highest) percent."""
    if not runs:
        return 0, 100
    z, share = 1.96, wins / runs
    middle, around = share + z * z / (2 * runs), z * math.sqrt(share * (1 - share) / runs + z * z / (4 * runs * runs))
    return round(max(0.0, (middle - around) / (1 + z * z / runs)) * 100), round(min(1.0, (middle + around) / (1 + z * z / runs)) * 100)


def read(file, test):
    """The runs of one test, each checked."""
    try:
        with open(file, "rb") as f:
            lines = f.read(4_000_000).decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    out = {}
    for line in lines:
        try:
            row = json.loads(line)
            if row["test"] != test or row["result"] not in ("win", "lose", "timeout"):
                continue
            at = row.get("at")
            out[int(row["run"])] = {"result": row["result"], "why": clean(row.get("why", ""), 60), "seconds": _finite(row["seconds"]),
                                    "at": [_finite(v) for v in at[:3]] if isinstance(at, list) and len(at) == 3 else None,
                                    "values": {clean(k, 30): _finite(v) for k, v in list(row.get("values", {}).items())[:12]}}
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError):
            continue
        if len(out) >= MOST_RUNS:
            break
    return list(out.values())


def _finite(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(value)
    return round(max(-1e9, min(number, 1e9)), 2)


def count(runs):
    """What a test showed, as plain numbers."""
    wins = [r["seconds"] for r in runs if r["result"] == "win"]
    lost = [r for r in runs if r["result"] == "lose"]
    low, high = wilson(len(wins), len(runs))
    places = Counter(", ".join(f"{5 * round(v / 5):g}" for v in r["at"]) for r in lost if r["at"])     # squares of 5 units
    values = {}
    for run in runs:
        for name, value in run["values"].items():
            values.setdefault(name, []).append(value)
    return {"n": len(runs), "wins": len(wins), "timeouts": sum(r["result"] == "timeout" for r in runs), "low": low, "high": high,
            "time": [round(statistics.median(wins)), round(min(wins)), round(max(wins))] if wins else [],
            "losses": Counter(r["why"] or "no reason given" for r in lost).most_common(8), "places": places.most_common(5),
            "values": [[name, round(statistics.median(v), 2), round(min(v), 2), round(max(v), 2)] for name, v in sorted(values.items())]}


def compared(now, before):
    """"easier", "harder", "same" (no clear difference), or "" if there is nothing to compare with."""
    if not before or not before["n"] or not now["n"]:
        return ""
    share = (now["wins"] + before["wins"]) / (now["n"] + before["n"])
    spread = math.sqrt(share * (1 - share) * (1 / now["n"] + 1 / before["n"]))
    gap = now["wins"] / now["n"] - before["wins"] / before["n"]
    return "same" if not spread or abs(gap) < 1.96 * spread else "easier" if gap > 0 else "harder"


def words(row):
    """A test in a sentence or two."""
    if not row["n"]:
        return f"The balance test of {row['game']} gave no result. {row['why']}".strip()
    n, wins = row["n"], row["wins"]
    out = f"{row['game']}: won {wins} of {text.pluralize(n, 'run')}, so between {row['low']} and {row['high']} percent."
    if n < FEW:
        out = f"{row['game']}: only {text.pluralize(n, 'run')}, {wins} won, which is too few to say much."
    elif row["timeouts"] == n:
        out = f"{row['game']}: none of {n} runs ended, so nothing seems to have played the level."
    if row["change"] in ("easier", "harder"):
        out += f" That is {row['change']} than last time."
    elif row["change"] == "same":
        out += " No clear change since last time."
    if row["losses"] and row["losses"][0][0] != "no reason given":
        out += f" Mostly lost to {row['losses'][0][0]}."
    return out + (f" {row['why']}" if row["why"] else "")


class Balance:
    """`night`: the NightBuild, whose ways of waiting for an idle computer and of starting and ending a program I use. `busy()`: a game or a call."""

    def __init__(self, store, night, tell=lambda words: None, quiet=lambda: False, busy=lambda: False, run=None, clock=time.time, wait=1.0,
                 command=lambda exe: [str(exe)], file=results_file, is_game=is_game):
        self.store, self.night, self.tell, self.quiet, self.busy, self.clock, self.wait = store, night, tell, quiet, busy, clock, wait
        self.run_game, self.command, self.file, self.is_game = run or nightbuild.run, command, file, is_game
        self.shelf = tools.Shelf(store, "balance")
        self.lock = threading.RLock()
        self.now = None         # {"game", "since", "done", "runs"} while a test runs
        self.halt, self.stopping, self.wake, self.thread = threading.Event(), threading.Event(), threading.Event(), None

    # -- what somebody chose -------------------------------------------------------------------------------------------------------------

    def setup(self):
        return {"exe": "", "level": "", "runs": RUNS, "minutes": MINUTES, **self.store.get_state("balance setup", {})}

    def choose(self, exe, level="", runs=RUNS, minutes=MINUTES):
        exe = str(exe).strip().strip('"')
        if not self.is_game(exe):
            raise CheddarError("That isn't the .exe of a game built with Unity. It has a folder ending in _Data next to it.")
        if not 1 <= runs <= MOST_RUNS or not 1 <= minutes <= MOST_MINUTES:
            raise CheddarError(f"Choose 1 to {MOST_RUNS} runs and 1 to {MOST_MINUTES} minutes.")
        self.store.set_state("balance setup", {"exe": exe, "level": clean(level, 80), "runs": runs, "minutes": minutes})

    def save_helper(self, folder):
        """The C# file into the Downloads folder. Returns its path."""
        folder, data = Path(folder), HELPER.read_bytes()
        folder.mkdir(parents=True, exist_ok=True)
        for n in range(1, 100):
            path = folder / (HELPER.name if n == 1 else f"CheddarBalance {n}.cs")
            if not path.exists() or path.read_bytes() == data:
                path.write_bytes(data)
                return path
        raise CheddarError("Your Downloads folder is full of them already.")

    # -- what is said for it ----------------------------------------------------------------------------------------------------------------

    def job(self):
        return self.store.get_state("balance job", None)

    def plan(self, now=False):
        """Returns what to say."""
        if self.store.ghost:
            raise GhostModeError
        setup = self.setup()
        if not setup["exe"]:
            raise CheddarError("First choose the game's .exe on my Tools page, under Balance tester.")
        if not self.is_game(setup["exe"]):
            raise CheddarError("The game I was to test isn't there any more. Choose it again on my Tools page.")
        if self.now:
            return "I'm testing it already."
        self.store.set_state("balance job", {"now": now, "asked": self.clock()})
        self.wake.set()
        if now:
            return "Okay, I'm starting the test."
        return "Okay, I'll test it tonight, when nobody is here. Leave the computer on."

    def cancel(self):
        """Returns whether there was something to stop."""
        with self.lock:
            had = self.job() is not None or self.now is not None
            self.store.set_state("balance job", None)
            if self.now:
                self.halt.set()
        return had

    def results(self):
        return self.shelf.rows()

    def last(self):
        """What to say when somebody asks how it went."""
        if self.now:
            return f"I'm still testing: {self.now['done']} of {self.now['runs']} runs done."
        rows = self.results()
        if rows:
            self.heard()
            return words(rows[0])
        return "I'll do it when nobody is here." if self.job() else "I haven't tested anything yet. Say: test my level tonight."

    def heard(self):
        for row in self.results():
            if not row["told"]:
                self.shelf.change(row["id"], told=True)

    # -- running ----------------------------------------------------------------------------------------------------------------------------

    def tick(self):
        """One look: is it time to test, or to say how it went?"""
        job = self.job()
        if job and not self.store.ghost and not self.night.now and (job["now"] or self.night.in_the_night() and self.night._free()):
            self.test(job)
            return
        idle = self.night.idle()
        if not self.night.in_the_night() and idle is not None and idle < 60 and not self.quiet() and not self.busy():
            fresh = [r for r in self.results() if not r["told"] and self.clock() - r["at"] < 20 * 3600]
            if fresh:
                self.heard()
                self.tell(words(fresh[0]))

    def test(self, job):
        """Run it now. Keeps the result and returns its row, or None if it was stopped from outside."""
        setup, exe = self.setup(), Path(self.setup()["exe"])
        game = (monitors.maker(monitors.built_with_unity(exe) or exe) or (None, exe.stem))[1][:60]
        self.halt.clear()
        with self.lock:
            self.now = {"game": game, "since": self.clock(), "done": 0, "runs": setup["runs"]}
        test = secrets.token_hex(6)
        try:
            runs, why = self._play(exe, setup, test, job["now"])
        except CheddarError as error:
            runs, why = [], str(error)
        except OSError as error:
            runs, why = [], f"I couldn't get at the game's files ({error.strerror})."
        finally:
            with self.lock:
                self.now = None
        if self.stopping.is_set():      # I was turned off: the job stays for next time
            return None
        with self.lock:
            self.store.set_state("balance job", None)
        if self.store.ghost or why is None:
            return None
        if not runs and not why:
            why = "Is CheddarBalance.cs in the project, was the game built after adding it, and is the level's name right?"
        counted = count(runs)
        before = next((r for r in self.results() if r["exe"] == str(exe) and r["level"] == setup["level"] and r["n"]), None)
        number = self.shelf.add({**counted, "exe": str(exe), "game": game, "level": setup["level"], "why": why, "change": compared(counted, before), "told": job["now"]})
        for old in [r for r in self.results() if r["exe"] == str(exe)][KEPT:]:
            self.shelf.remove(old["id"])
        row = self.shelf.get(number)
        if job["now"]:
            self.tell(words(row))
        return row

    def _play(self, exe, setup, test, now):
        """(runs, why it was ended early or "", or None if somebody stopped it)."""
        file = self.file(exe)
        if not file:
            raise CheddarError("I can't tell where that game writes its files.")
        file.unlink(missing_ok=True)        # it's mine: CheddarBalance.cs writes it
        command = [*self.command(exe), "-cheddarBalance", "-runs", str(setup["runs"]), "-cheddarTest", test, "-batchmode", "-logFile", str(self.store.folder / "balance.log")]
        command += ["-cheddarLevel", setup["level"]] if setup["level"] else []
        if shutil.disk_usage(self.store.folder).free < nightbuild.ROOM // 3:
            raise CheddarError("The disk is too full.")
        try:
            process = self.run_game(command)
        except OSError as error:
            raise CheddarError(f"I couldn't start the game ({error.strerror}).") from None
        nightbuild.awake(True)
        began = progressed = self.clock()
        why = ""
        try:
            while True:
                try:
                    process.wait(self.wait)
                    break
                except subprocess.TimeoutExpired:
                    pass
                done = len(read(file, test))
                if done > self.now["done"]:
                    self.now["done"], progressed = done, self.clock()
                why = self._must_stop(began, progressed, setup, now)
                if why != "":
                    nightbuild.kill(process)
                    break
        finally:
            nightbuild.awake(False)
            if process.poll() is None:
                nightbuild.kill(process)
        runs = read(file, test)
        if why == "" and process.returncode and len(runs) < setup["runs"]:
            why = f"The game crashed after {text.pluralize(len(runs), 'run')}."
        return runs, why

    def _must_stop(self, began, progressed, setup, now):
        """"" to go on, None to throw it away, or a sentence why it has to end."""
        if self.stopping.is_set() or self.halt.is_set() or self.store.ghost:
            return None
        if self.clock() - progressed > HANG:
            return "I ended it because no run finished for 5 minutes."
        if self.clock() - began > setup["minutes"] * 60:
            return f"I ended it after {text.pluralize(setup['minutes'], 'minute')}."
        idle = self.night.idle()
        if not now and (self.busy() or self.night.gives_way and idle is not None and idle < nightbuild.BACK):
            return "I stopped when somebody came back."
        return ""

    def start(self):
        self.thread = threading.Thread(target=self._run, name="balance", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.wake.set()
        if self.thread:
            self.thread.join(15)

    def _run(self):
        while not self.stopping.is_set():
            self.wake.wait(EVERY)
            self.wake.clear()
            if self.stopping.is_set():
                break
            try:
                self.tick()
            except Exception:
                log.exception("the balance test failed")
                self.stopping.wait(300)

    def candidates(self):
        """The games that were built at night, to choose from."""
        return list(dict.fromkeys(r["file"] for r in self.night.results() if r["ok"] and r["file"] and Path(r["file"]).is_file()))


def downloads():
    return pc.Computer._folder("Downloads")
