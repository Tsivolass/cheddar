"""Four helpers for somebody who makes games in Unity: what broke the project, what is missing in its scenes, translating its texts, and testing
how hard a level is. The logic is in broke.py, scenecheck.py, gametexts.py and balance.py; this is what is said for them.
"""

import logging
import re
import threading
import time
from pathlib import Path

from . import CheddarError, atdesk, broke, gametexts, nightbuild, scenecheck, text, tools, unity, unityfiles
from .balance import Balance, downloads
from .commands import ROUTES, Reply
from .store import GhostModeError

log = logging.getLogger("cheddar")

EARLY, early = tools.sentences()
PATIENCE = 4.0          # seconds that somebody who asked waits, before I say it later
RECENT = 2 * 3600       # seconds after which "it works" and "explain it" are about something else
NEEDS_KEY = "I need a Claude key for that. You can enter one on my Settings page, under Claude."


class Stopped(Exception):
    pass


class Work:
    """One long job at a time on a thread of its own."""

    def __init__(self, tell):
        self.tell, self.lock, self.halt = tell, threading.Lock(), threading.Event()
        self.thread, self.label, self.trouble = None, "", ""

    @property
    def busy(self):
        return self.label if self.thread and self.thread.is_alive() and self.thread is not threading.current_thread() else ""

    def check(self):
        if self.halt.is_set():
            raise Stopped

    def run(self, label, job, reply=str, wait=PATIENCE):
        """`reply(what job() returns)`, or None if it takes longer than `wait`: then that is said when it's done.
        With `wait=None` nobody waits, and it is always said."""
        state = {"late": wait is None, "done": None}

        def work():
            try:
                done = True, job()
            except Stopped:
                return
            except GhostModeError:
                done = False, CheddarError("Ghost mode is on, so I stopped.")
            except CheddarError as error:
                done = False, error
            except Exception as error:
                log.exception("%s failed", label)
                done = False, CheddarError(f"Something went wrong while {label} ({type(error).__name__}).")
            with self.lock:
                state["done"], late = done, state["late"]
            if not done[0]:
                self.trouble = str(done[1])
            if late and not self.halt.is_set():
                said = reply(done[1]) if done[0] else done[1]
                if said:
                    self.tell(str(getattr(said, "text", said)))

        with self.lock:
            if self.busy:
                raise CheddarError(f"I'm still {self.label}.")
            self.label, self.trouble = label, ""
            self.thread = threading.Thread(target=work, name="making", daemon=True)
            self.thread.start()
            thread = self.thread
        if wait is None:
            return None
        thread.join(wait)
        with self.lock:
            done = state["done"]
            state["late"] = done is None
        if done is None:
            return None
        if not done[0]:
            raise done[1]
        return reply(done[1])

    def stop(self):
        self.halt.set()
        if self.thread:
            self.thread.join(5)


class Making:
    def __init__(self, a, kit, balance, clock=time.time, log_file=unity.log_file):
        self.a, self.kit, self.balance, self.clock, self.log_file = a, kit, balance, clock, log_file
        self.work = Work(lambda words: kit.announce(words, quiet=kit.quiet() or kit.playing()))
        self.texts = gametexts.Texts(a.store)
        self.broke = self.scene = None          # the last answers, for the page. Never written down
        self.asked = 0.0
        self.version = 0                        # goes up when the texts changed
        self.fonts, self.measured = {}, {}      # by project path: its Fonts, and (version, {(key, language code): what may be wrong})

    @property
    def thread(self):
        return self.balance.thread

    def start(self):
        self.balance.start()

    def stop(self):
        self.work.stop()
        self.balance.stop()

    def forget(self):
        """The texts and tests are on shelves, which are emptied with everything else."""
        self.broke = self.scene = None
        self.asked, self.fonts, self.measured = 0.0, {}, {}
        self.balance.cancel()
        for key, empty in (("making works", {}), ("balance setup", {}), ("game texts written", {})):
            self.a.store.set_state(key, empty)
        self.version += 1

    def project(self, name=""):
        return unityfiles.project(self.a, name)

    def about_unity(self):
        """Is it likely that somebody means their game, when they don't say so?"""
        if self.clock() - self.asked < RECENT or self.a.desk and self.a.desk.current():
            return True
        try:
            return self.clock() - Path(self.log_file()).stat().st_mtime < 15 * 60
        except OSError:
            return False

    # -- what did I break -------------------------------------------------------------------------------------------------------------

    def last_worked(self, path):
        """(when, how I know, the commit then) of the last time the project worked. Yesterday if I don't know."""
        found = []
        mark = self.a.store.get_state("making works", {}).get(str(path))
        if mark:
            found.append((mark["at"], "you said it worked", mark["commit"]))
        night = self.a.tools.nightbuild
        found += [(r["at"] - r["took"], "your last build that worked", "") for r in (night.results() if night else []) if r["ok"] and r["path"] == str(path)]
        editor = self.a.unity
        if editor and editor.built and editor.built[0] and editor._folder and Path(editor._folder) == path:
            found.append((editor.built[1], "your last build that worked", ""))
        return max(found, default=(broke.yesterday(self.clock()), "", ""))

    def works(self):
        if self.a.store.ghost:
            raise GhostModeError
        _, path = self.project()
        marks = self.a.store.get_state("making works", {})
        self.a.store.set_state("making works", {**marks, str(path): {"at": self.clock(), "commit": broke.Git(path).head()}})

    def look(self, since="", name="", about="broke"):
        """Look at what changed, keep it for the page, and return the answer. `about`: "broke", "slow" or "when"."""
        name, path = self.project(name)
        now = self.clock()
        at, how, commit = self.last_worked(path)
        if since:
            day = broke.yesterday(now) + 86400       # midnight today
            at = {"yesterday": day - 86400, "this week": day - 6 * 86400, "last week": day - 7 * 86400}.get(since, day)
            how, commit = "", ""
        found = broke.look(path, self.a.store, at, commit, clock=self.clock, check=self.work.check)
        last = at, how
        if about == "slow":
            answer = broke.slow_answer(found, last, now)
        else:
            answer = broke.answer(found, last, now)
            if about == "when":
                changed = next((r for r in found["files"] if r["score"] and not r["deleted"]), None)
                answer = f"It last worked {broke.moment(at, now)}. " + (f"I think it broke with your change to {Path(changed['path']).name}, {broke.moment(changed['at'], now)}."
                                                                      if changed else "I can't tell which change broke it.")
        self.broke = {"project": name, "path": str(path), "since": at, "how": how or "yesterday", "git": found["git"], "answer": answer, "slow": found["slow"][:20],
                      "errors": [{"file": e.file, "line": e.line, "words": f"{e.code} {e.words}".strip()[:300]} for e in found["errors"][:8]],
                      "files": [{"path": r["path"], "at": r["at"], "new": r["new"], "deleted": r["deleted"], "score": r["score"], "names": r["names"],
                                 "lines": r["lines"][:broke.MOST_LINES] if n < broke.MOST_FILES else []} for n, r in enumerate(found["files"][:40])]}
        self.asked = now
        return answer

    def explain(self):
        brain = self.a.brain
        if self.a.store.ghost:
            raise GhostModeError
        if not brain or not brain.available:
            raise CheddarError(NEEDS_KEY)
        shown = self.broke
        if not shown or not shown["files"]:
            raise CheddarError("Ask me what you broke first.")
        parts = [f"Error in {e['file']} line {e['line']}: {e['words']}" for e in shown["errors"][:3]]
        for row in shown["files"][:3]:
            parts += [f"Changed in {row['path']}:", *(f"{x['kind']} {x['n']}: {x['text']}" for x in row["lines"])]
        parts += [f"Runs every frame: {s['path']} line {s['line']} {s['what']}" for s in shown["slow"][:3]]
        return brain.explain("\n".join(parts), "A Unity game stopped working or got slower after these changes. Say in at most two short sentences, to be read out loud, what most likely "
                                              "did it and how to fix it. No code. If you can't tell, say so.")

    # -- what is missing ----------------------------------------------------------------------------------------------------------------

    def check_scenes(self, name=""):
        name, path = self.project(name)
        result = scenecheck.check(path, self.work.check)
        answer = scenecheck.said(result)
        self.scene = {"project": name, "answer": answer, **result}
        return answer

    # -- translating ----------------------------------------------------------------------------------------------------------------------

    def find_texts(self, name=""):
        """The stored row of a project, with what stands in it now."""
        name, path = self.project(name)
        if self.a.store.ghost:
            raise GhostModeError
        row = self.texts.scan(name, path, self.work.check)
        self.version += 1
        self.fonts.pop(row["path"], None)
        if not row["rows"]:
            raise CheddarError(f"I found no texts in {name}.")
        return row

    def may_translate(self):
        if self.a.store.ghost:
            raise GhostModeError
        if not self.a.brain or not self.a.brain.available:
            raise CheddarError(NEEDS_KEY)

    def offer(self, row, languages):
        """What it takes, as words."""
        n = self.texts.missing(row, languages)
        cents = self.texts.cents(row, languages)
        return n, f"{text.pluralize(n, 'text')} into {text.join(languages)}, about {cents} {'cent' if cents == 1 else 'cents'} of Claude."

    def translate(self, path, languages):
        """Starts it. What came of it is said when it's done."""
        self.may_translate()

        def job():
            try:
                done, refused = self.texts.translate(path, languages, self.a.brain, self.work.check)
            finally:
                self.version += 1
            file = self.texts.write(path)
            more = f" {refused} lost a mark and wait for you." if refused else ""
            return f"I translated {text.pluralize(done, 'text')}.{more} The file is {file.name}, in the Cheddar folder of your documents."
        self.work.run("translating your game", job, wait=None)

    def measure(self, row):
        """{(key, language code): what may be wrong on screen} for the translations of a project."""
        version, path = self.version, row["path"]
        if self.measured.get(path, (None,))[0] != version:
            fonts = self.fonts.get(path) or gametexts.Fonts(path, self.work.check)
            found = {}
            for r in row["rows"]:
                self.work.check()
                for code in r["t"]:
                    what = gametexts.trouble(r, code, fonts)
                    if what:
                        found[r["key"], code] = what
            fonts.known = None          # the list of every file of the project is large
            self.fonts[path], self.measured[path] = fonts, (version, found)
        return self.measured[path][1]

    def fitting(self):
        row = self.texts.get(str(self.project()[1]))
        if not row or not any(r["t"] for r in row["rows"]):
            raise CheddarError("Translate the game first.")
        found = self.measure(row)
        if not found:
            return "I see no translation that may not fit."
        key = next(iter(found))[0]
        first = next(r["where"] for r in row["rows"] if r["key"] == key).rsplit(": ", 1)[-1].rsplit("/", 1)[-1]
        return f"{len(found)} {'translation' if len(found) == 1 else 'translations'} may not fit, for example {first}. They're marked on my Tools page."


def add(a, kit):
    night = a.tools.nightbuild or nightbuild.NightBuild(a.store, unityfiles.computer_of(a))
    busy = night.busy
    balance = Balance(a.store, night, lambda words: kit.announce(words, quiet=kit.playing()), kit.quiet, busy)
    night.busy = lambda: busy() or balance.now is not None      # no build starts while a test runs
    a.tools.making = Making(a, kit, balance)
    return [a.tools.making]


def forget(a):
    if a.tools.making:
        a.tools.making.forget()


def _here(self):
    if self.tools.making is None:
        raise CheddarError("I can't do that in this mode.")
    return self.tools.making


def _answer(making, label, job):
    said = making.work.run(label, job)
    return "Give me a moment." if said is None else said


# -- what did I break -----------------------------------------------------------------------------------------------------------------

_SINCE = r"(?: since (?P<since>yesterday|this morning|today|this week|last week))?"


@early(rf"what (?:did|have) i (?:just )?(?:break|broke|broken)(?: (?:in|on) (?:my |the )?(?:game|project|code|unity))?{_SINCE}", rf"what broke (?:my|the) (?:game|project|code){_SINCE}", claude=True)
def _what_broke(self, voice, since=None):
    making = _here(self)
    self._known_voice(voice, "talk about your code")
    return _answer(making, "looking at what changed", lambda: making.look(since or ""))


@early(r"when did (?:(?:my|the) (?:game|project)|(?P<vague>this|it|that)) (?:break|stop working)", claude=True)
def _when_broke(self, voice, vague=None):
    making = self.tools.making
    if vague and (making is None or not making.about_unity()):
        return None         # "when did it break" may be about a cup
    making = _here(self)
    self._known_voice(voice, "talk about your code")
    return _answer(making, "looking at what changed", lambda: making.look(about="when"))


@early(rf"(?:what (?:made|makes|is making)|why (?:is|does)) (?:my |the )?game (?:get |got |so |become )?(?:slow(?:er)?|lag(?:gy|ging)?|stutter(?:ing)?)(?: so much)?{_SINCE}",
       claude=True)
def _what_slowed(self, voice, since=None):
    making = _here(self)
    self._known_voice(voice, "talk about your code")
    return _answer(making, "looking at what changed", lambda: making.look(since or "", about="slow"))


@early(r"(?P<mine>(?:my|the) (?:game|project) (?:works|is working)(?: again)?)", r"(?:it|that) (?:works|is working)(?: again)?", r"it's working(?: again)?", r"that fixed it")
def _it_works(self, voice, mine=None):
    making = self.tools.making
    if making is None or not mine and not making.about_unity():
        return None
    self._may_change(voice)
    try:
        making.works()
    except CheddarError:
        if mine:
            raise
        return None
    return "Good. I'll compare with this next time."


@early(r"explain (?:it|that)(?: to me)?")
def _explain_it(self, voice):
    making = self.tools.making
    if making is None or making.broke is None or making.clock() - making.asked > RECENT / 4:
        return None
    self._need_owner(voice, "send your code to Claude")
    return making.explain()


# -- what is missing --------------------------------------------------------------------------------------------------------------------


@early(r"(?P<plain>check (?:my |the )?(?:unity )?project)", r"check (?:my |the )?(?:unity )?(?:scenes?|prefabs)", r"what(?: is|'s) missing (?:in|from) (?:my|the) (?:scenes?|game|project|level|prefabs?)",
       r"(?:is )?(?:there )?(?:anything|something) missing (?:in|from) (?:my|the) (?:scenes?|game|project|level)", r"(?:find|look for) (?:the |any )?missing (?:scripts|references|materials)(?: in (?:my |the )?(?:game|project|scenes?))?", claude=True)
def _missing(self, voice, plain=None):
    making = self.tools.making
    if plain and (making is None or self.unity and self.unity.errors or not unityfiles.computer_of(self).unity_projects()):
        return None         # what doesn't compile comes first: the Unity partner says that
    making = _here(self)
    self._known_voice(voice, "talk about your project")
    return _answer(making, "checking your scenes", making.check_scenes)


# -- translating ------------------------------------------------------------------------------------------------------------------------


def _languages(words):
    """The languages that were named, or None if one of them is something else."""
    known = {name.split()[0].lower(): name for name in gametexts.LANGUAGES}
    found = [known.get(w) for w in re.split(r"\s*,\s*(?:and )?|\s+and\s+|\s+", words.strip().lower()) if w not in ("and", "simplified", "")]
    return None if not found or None in found else list(dict.fromkeys(found))


def _translate(self, making, languages):
    making.may_translate()

    def found(row):
        """Ask before many, else start."""
        n, words = making.offer(row, languages)
        if not n:
            making.texts.write(row["path"])
            return "They're all translated already."

        def yes():
            making.translate(row["path"], languages)
            return "Okay. I'll say when it's done."
        if n > gametexts.ASK_ABOVE:
            return atdesk.ask(self, f"{words} Shall I?", yes)
        making.translate(row["path"], languages)
        return f"{words} I'm translating them."

    def late(row):
        n, words = making.offer(row, languages)
        if n > gametexts.ASK_ABOVE:
            making.version += 1
            return f"{words} Start it on my Tools page."
        return found(row)
    said = making.work.run("looking for the texts", making.find_texts, lambda row: (found if threading.current_thread() is not making.work.thread else late)(row))
    return "Give me a moment, I'm looking for the texts." if said is None else said


@early(r"translate (?:my |the )?(?:unity )?game(?:'s)?(?: texts?)?(?: (?:into|to) (?P<into>.+))?", r"translate (?:all )?(?:the )?texts (?:of|in) (?:my |the )?game(?: (?:into|to) (?P<into>.+))?", claude=True)
def _translate_game(self, voice, into=None):
    making = _here(self)
    self._need_owner(voice, "translate your game")
    if not into:
        making.may_translate()

        def said(words):
            languages = _languages(words.lower().strip(" .!?").removeprefix("into ").removeprefix("to "))
            return _translate(self, making, languages) if languages else None
        return atdesk.ask(self, "Into which language?", lambda: Reply("Say the language."), raw=said)
    languages = _languages(into)
    if not languages:
        return Reply(f"I can translate into {text.join(list(gametexts.LANGUAGES)[:6])} and a few more.")
    return _translate(self, making, languages)


@early(r"(?:which|what) (?:of the )?(?:texts|translations) (?:don't|do not|won't|will not|may not) fit(?: (?:in|on) (?:my |the )?(?:game|screen))?", claude=True)
def _which_fit(self, voice):
    making = _here(self)
    self._known_voice(voice, "talk about your project")
    return _answer(making, "measuring the texts", making.fitting)


# -- balance ----------------------------------------------------------------------------------------------------------------------------


@early(r"(?:test|balance test) (?:my|the) (?:level|game's balance)(?: tonight| overnight| now)?", r"(?:(?:run|start|do) )?(?:a |the )?balance test(?: (?:tonight|overnight|now))?(?: (?:of|on) (?:my|the) (?:level|game))?",
       r"test the balance of (?:my|the) (?:level|game)(?: tonight)?", claude=True)
def _balance_test(self, voice):
    making = _here(self)
    self._need_owner(voice, "start your game")
    return making.balance.plan(now=bool(re.search(r"\bnow\b", self._said, re.I)))


@early(r"how did (?:the |my )?(?:balance|level) test go", r"is (?:the |my )?balance test (?:done|finished)", r"what (?:did|does) (?:the |my )?balance test (?:say|find)", claude=True)
def _balance_result(self, voice):
    making = _here(self)
    self._known_voice(voice, "talk about your game")
    return making.balance.last()


@early(r"(?:stop|cancel|abort) (?:the |my )?balance test")
def _balance_stop(self, voice):
    making = _here(self)
    self._may_change(voice)
    return "Okay, no balance test." if making.balance.cancel() else "No balance test is waiting."


@early(r"(?:save|give me|get) (?:the |my )?balance (?:test(?:er)? )?(?:helper )?(?:file|script)", claude=True)
def _balance_file(self, voice):
    making = _here(self)
    self._may_change(voice)
    making.balance.save_helper(downloads())
    return "It's in your Downloads folder. Put it into your project's Assets folder."


ROUTES[:0] = EARLY
