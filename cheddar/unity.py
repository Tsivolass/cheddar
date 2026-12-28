"""Reads Unity's own log: which error stops the project, in which file, and what that means in one sentence. And how a build ended."""

import logging
import os
import re
import threading
import time
from collections import namedtuple
from pathlib import Path

from . import CheddarError, pc

log = logging.getLogger("cheddar")

Trouble = namedtuple("Trouble", "file line code words")        # file and line can be "" and 0

COMPILER = re.compile(r"^((?:Assets|Packages|Library)[\\/][^\n:(]+\.cs)\((\d+),\d+\): error (CS\d{4}): (.+)$")
EXCEPTION = re.compile(r"^(?:Uncaught )?([A-Z]\w*Exception|MissingReferenceException|UnassignedReferenceException): (.*)$")
AT = re.compile(r"\(at ((?:\./)?(?:Assets|Packages)/[^:)]+):(\d+)\)|\bin (?:.*[\\/])?((?:Assets|Packages)[\\/][^:]+):(?:line )?(\d+)")
DONE = re.compile(r"Build (?:completed with a result of '(\w+)'|Finished, Result: (\w+))(?:.*?(\d+(?:\.\d+)?) ?(?:seconds|s\b))?", re.I)
FRESH = re.compile(r"^(?:\[ScriptCompilation\]|Starting script compilation|- Starting (?:script )?compil|Begin MonoManager ReloadAssembly|Reloading assemblies|\*\*\* Tundra|Requested script compilation)")
NICE = re.compile(r"^(?:- Finished (?:script )?compil|\*\*\* Tundra build success|Reloading assemblies after|Begin MonoManager ReloadAssembly)")

# What the usual errors mean. {0}, {1} are the words in quotes.
MEANS = {
    "CS0103": "'{0}' doesn't exist there. It's a typo, or it was never declared.",
    "CS0246": "It doesn't know the type '{0}'. A using line is missing, or the name is wrong.",
    "CS1061": "'{0}' has nothing called '{1}'.",
    "CS1002": "A semicolon is missing.",
    "CS1513": "A closing brace is missing.",
    "CS1514": "An opening brace is missing.",
    "CS1026": "A closing bracket is missing.",
    "CS1525": "There is something in that line that doesn't belong, near {0}.",
    "CS0029": "It can't turn '{0}' into '{1}'.",
    "CS0266": "It needs a cast to turn '{0}' into '{1}'. Often that's a missing f after a number.",
    "CS0664": "The number needs an f at the end.",
    "CS0117": "'{0}' has nothing called '{1}'.",
    "CS0120": "'{0}' belongs to an object, so you need one to use it.",
    "CS0122": "'{0}' is private, so you can't use it from there.",
    "CS0101": "There are two classes called '{1}'.",
    "CS0111": "'{0}' has two methods called '{1}' that take the same things.",
    "CS0128": "'{0}' is declared twice.",
    "CS0136": "'{0}' is declared twice.",
    "CS0161": "'{0}' doesn't return something in every case.",
    "CS0165": "'{0}' is used before it has a value.",
    "CS0234": "'{0}' isn't in '{1}'. A package may be missing.",
    "CS1501": "'{0}' doesn't take {1} arguments.",
    "CS7036": "Something that '{0}' needs is missing in the brackets.",
    "CS1503": "One of the arguments has the wrong type: it's '{0}' and should be '{1}'.",
    "CS0019": "You can't use '{0}' on '{1}' and '{2}'.",
    "CS0106": "'{0}' can't stand there.",
    "NullReferenceException": "Something is used that was never set. Often a field that's empty in the Inspector.",
    "UnassignedReferenceException": "A field is empty in the Inspector.",
    "MissingReferenceException": "Something is used after it was destroyed.",
    "MissingComponentException": "That object doesn't have the component.",
    "IndexOutOfRangeException": "It asks for an item past the end of an array.",
    "ArgumentOutOfRangeException": "It asks for an item past the end of a list.",
    "KeyNotFoundException": "That key isn't in the dictionary.",
    "DivideByZeroException": "It divides by zero.",
    "StackOverflowException": "A method calls itself without end.",
}


def log_file():
    if pc.WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA", "")) / "Unity/Editor/Editor.log"
    return Path.home() / ("Library/Logs/Unity/Editor.log" if pc.MAC else ".config/unity3d/Editor.log")


def explain(trouble):
    """What an error means, or "" if I only know Unity's own words for it."""
    names = re.findall(r"[‘'`]([^'’`]*)['’]", trouble.words)
    pattern = MEANS.get(trouble.code, "")
    if trouble.code == "CS1501":
        names = [names[0] if names else "", *re.findall(r"takes (\d+)", trouble.words)]
    try:
        return pattern.format(*names)
    except IndexError:
        return ""


def where(trouble):
    """"PlayerMove, line 12"."""
    return f"{Path(trouble.file.replace(chr(92), '/')).stem}, line {trouble.line}" if trouble.file else ""


class Unity:
    """Follows the log of the editor. `ask(trouble, code)` lets Claude explain what I don't know, or is None."""

    def __init__(self, store, tell=lambda words: None, file=None, ask=None, clock=time.time):
        self.store, self.tell, self.file, self.ask, self.clock = store, tell, file or log_file, ask, clock
        self.place, self.rest = None, ""        # how far the log is read
        self.errors, self.crashes = [], []      # of the last time it compiled, and while playing
        self.built = None                       # (did it work?, when)
        self._folder, self._told, self._since = "", None, 0.0
        self._waiting = None                    # an exception whose place in the code comes in a later line
        self.stopping, self.thread = threading.Event(), None

    # -- reading ---------------------------------------------------------------------------------------------------

    def read(self):
        """Take in what is new in the log. Returns True if a build ended just now."""
        file = Path(self.file())
        try:
            size = file.stat().st_size
        except OSError:
            return False
        first = self.place is None
        if first or size < self.place:      # Unity starts a new log every time
            self.place, self.rest = max(0, size - 4_000_000), ""
            self.errors, self.crashes, self._waiting = [], [], None
        if size == self.place:
            return False
        with open(file, "rb") as f:
            f.seek(self.place)
            data = f.read(8_000_000)
        self.place += len(data)
        lines = (self.rest + data.decode("utf-8", "replace")).split("\n")
        self.rest = lines.pop()[-20_000:]
        ended = False
        for line in lines:
            ended = self._line(line.strip("\r")) or ended
        return ended and not first

    def _line(self, line):
        folder = re.search(r"(?:-projectpath|Successfully changed project path to:|COMMAND LINE ARGUMENTS.*-projectPath)\s*:?\s*(.+)$", line, re.I)
        if folder:
            self._folder = folder[1].strip(' "')
        found = COMPILER.match(line)
        if found:
            trouble = Trouble(found[1].replace("\\", "/"), int(found[2]), found[3], found[4].strip())
            if trouble not in self.errors:
                self.errors.append(trouble)
                self._since = self.clock()
            return False
        if self._waiting:
            place = AT.search(line)
            if place:
                self.crashes = [*self.crashes[-9:], self._waiting._replace(file=(place[1] or place[3]).removeprefix("./").replace("\\", "/"), line=int(place[2] or place[4]))]
                self._waiting = None
            elif not line.strip():
                self.crashes, self._waiting = [*self.crashes[-9:], self._waiting], None
        found = EXCEPTION.match(line)
        if found:
            self._waiting = Trouble("", 0, found[1], found[2].strip())
            return False
        if self.errors and (NICE.match(line) or FRESH.match(line)):
            self.errors = []
        found = DONE.search(line)
        if found:
            self.built = (found[1] or found[2]).lower().startswith("succe"), self.clock()
            return True
        return False

    # -- saying it -------------------------------------------------------------------------------------------------------

    @property
    def trouble(self):
        """What is wrong, the most important thing first."""
        return self.errors[0] if self.errors else self.crashes[-1] if self.crashes else None

    def words(self):
        """The error that matters, in a sentence or two."""
        self.read()
        t = self.trouble
        if not t:
            if self.place is None:
                raise CheddarError("I can't find Unity's log on this computer.")
            return "The last build failed, but the log doesn't say why." if self.built and not self.built[0] else "I see no errors in Unity."
        meaning = explain(t)
        if not meaning and self.ask:
            try:
                meaning = self.ask(t, self.code(t))
            except CheddarError:
                meaning = ""
        more = len(self.errors) - 1 if self.errors else 0
        return (f"{where(t)}: " if t.file else "") + (meaning or t.words.rstrip(".") + ".") + (f" And {more} more." if more > 0 else "")

    def path(self, trouble):
        """The file with the error, if it's really in the project."""
        if not trouble or not trouble.file or not self._folder:
            return None
        root = Path(self._folder).resolve()
        file = (root / trouble.file).resolve()
        return file if root in file.parents and file.suffix == ".cs" and file.is_file() else None

    def code(self, trouble):
        """A few lines around the error."""
        file = self.path(trouble)
        if not file:
            return ""
        try:
            lines = file.read_text("utf-8", "replace").splitlines()
        except OSError:
            return ""
        first = max(0, trouble.line - 9)
        return "\n".join(f"{n}: {line[:200]}" for n, line in enumerate(lines[first:trouble.line + 5], first + 1))

    # -- by itself -----------------------------------------------------------------------------------------------------------

    def tick(self):
        if self.read():
            worked = self.built[0]
            self.tell("Your Unity build is done." if worked else "Your Unity build failed. " + (self.words() if self.trouble else "The log doesn't say why."))
        elif self.store.get_state("unity speaks", False) and self.errors and self.errors[0] != self._told and self.clock() - self._since > 15:
            self._told = self.errors[0]
            self.tell(f"Unity can't compile. {self.words()}")

    def start(self):
        self.thread = threading.Thread(target=self._run, name="unity", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        while not self.stopping.wait(4):
            try:
                self.tick()
            except Exception:
                log.exception("reading Unity's log failed")
                self.stopping.wait(120)
