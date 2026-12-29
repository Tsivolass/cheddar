"""The last minute of a game or of Unity, kept only when you ask: clips, bugs, play tests and a devlog."""

import logging
import re
import threading
import time
from pathlib import Path

from . import CheddarError, atdesk, keys, monitors, pc, playtest, text, tools, unity, unitylog, when
from .atdesk import as_said, ask
from .bugs import Bugs, shown
from .camera import encode_jpeg
from .clips import USUAL, Clips
from .commands import ROUTES, Reply
from .devlog import Devlogs, period
from .ffmpeg import Tool
from .loopback import Loopback
from .nearby import _computer
from .playtests import Playtests
from .recorder import Recorder

log = logging.getLogger("cheddar")

EARLY, early = tools.sentences()
EVERY = 0.4             # seconds between two looks at what is in front, while I record or a play test runs
LATELY = 10 * 60        # seconds in which the game that was in front is still the one that somebody means
MINUTE = 60             # seconds that can be clipped


class Recording:
    """One look at the window in front, for everything here that needs to know."""

    def __init__(self, a, kit, look=monitors.seen, grab=keys.grab, tool=None, listen=Loopback if pc.WINDOWS else None, running=monitors.running, **more):
        self.a, self.kit, self.seen, self.grab = a, kit, look, grab
        computer = a.hands.computer if a.hands else pc.Computer()
        self.tool = tool or Tool(note=kit.note)
        self.recorder = Recorder(a.store, self.tool, listen=listen, **more)
        self.clips = Clips(a.store, self.recorder, computer)
        self.bugs = Bugs(a.store, self.clips, self.unity_log, lambda: a.desk.current() if a.desk else "")
        self.tests = Playtests(a, kit, grab, computer.idle, running)
        self.devlogs = Devlogs(a, kit, self.bugs, self.clips)
        self.before, self.log, self.log_file = (None, 0.0), None, None      # the last Sight and when; the log of Unity that I follow
        self.wake, self.stopping, self.thread, self.asked = threading.Event(), threading.Event(), None, 0.0

    # -- looking ---------------------------------------------------------------------------------------------------------------

    def look(self):
        """The game or Unity in front, or None. Never a program or window that the user keeps private."""
        sight = self.seen()
        if sight and self.a.screens and self.a.screens.private(re.split(r"[\\/]", sight.path)[-1].rpartition(".")[0], sight.title):
            return None
        return sight

    def step(self):
        now = self.recorder.clock()
        try:
            sight = None if self.a.store.ghost else self.look()
        except Exception:
            self.recorder.step(None, now)       # who can't see what is in front mustn't record it
            raise
        if self.a.store.ghost:
            self.before, self.log, self.log_file = (None, 0.0), None, None
        elif sight:
            self.before = sight, time.time()
            self._follow(sight)
        self.recorder.step(sight, now)
        self.tests.step(sight)

    def _follow(self, sight):
        """The errors of Unity have no time in them, so they get the one at which they came."""
        file = unity.log_file() if sight.editor else unitylog.player_log(sight.path) if sight.built else None
        if file and file != self.log_file:
            self.log, self.log_file = unitylog.Log(file), file
        elif file:
            self.log.read()

    def sight(self):
        """What somebody means who speaks of the game now: what is in front, or was just before they came to my page."""
        sight = self.look()
        if sight:
            self.before = sight, time.time()
        return self.before[0] if time.time() - self.before[1] < LATELY else None

    def unity_log(self):
        """The errors of the game that is meant. If I didn't follow them, the end of its log has to do."""
        sight = self.before[0]
        file = sight and (unity.log_file() if sight.editor else unitylog.player_log(sight.path) if sight.built else None)
        if not file or file == self.log_file:
            return self.log if file else None
        found = unitylog.Log(file, back=200_000)
        found.read()
        return found

    # -- switching ----------------------------------------------------------------------------------------------------------------

    def switch(self, on):
        if on and not self.tool.possible:
            raise CheddarError("I can only record games on Windows.")
        self.a.store.set_state("recording", on)
        if on:
            self.tool.install()
        else:
            self.recorder.forget()
        self.wake.set()

    @property
    def missing(self):
        """Why nothing is recorded now, in a sentence, or ""."""
        if not self.recorder.on:
            return "I'm not recording your games."
        if self.a.store.ghost:
            return "Ghost mode is on, so I'm not recording."
        if not self.tool.installed:
            return "I'm still downloading what I need to record." if self.tool.progress is not None else self.tool.trouble or "What I need to record isn't here yet."
        return self.recorder.trouble

    # -- running -------------------------------------------------------------------------------------------------------------------

    def start(self):
        if self.recorder.on and self.tool.possible:
            try:
                self.tool.install()
            except (CheddarError, OSError) as error:
                log.warning("ffmpeg can't be installed: %s", error)
        self.thread = threading.Thread(target=self._run, name="recording", daemon=True)
        self.thread.start()

    def _run(self):
        failed = False
        while not self.stopping.is_set():
            self.wake.clear()
            busy = self.recorder.on or self.tests.test
            try:
                if busy:
                    self.step()
                if time.monotonic() - self.asked > 3:
                    self.asked = time.monotonic()
                    self.tests.tick()
                failed = False
            except Exception as error:      # never with the words of a play test, which belong in no log
                if not failed:
                    log.error("recording: %s: %s", type(error).__name__, error if isinstance(error, OSError) else "")
                failed = True
            self.wake.wait(EVERY if busy else 3)

    def stop(self):
        self.stopping.set()
        self.wake.set()
        if self.thread:
            self.thread.join(5)
        self.recorder.stop()
        self.tool.stop()

    def forget(self):
        self.recorder.forget()
        self.tests.forget()
        self.before, self.log, self.log_file = (None, 0.0), None, None

    # -- what somebody asks for ------------------------------------------------------------------------------------------------------

    def clip(self, seconds):
        """Returns what to say."""
        if self.missing:
            raise CheddarError(self.missing + ("" if self.recorder.on else ' Say: start recording my games.'))
        if not self.recorder.seconds:
            raise CheddarError("I only record while a game or Unity is in front.")
        row = self.clips.save(min(seconds, MINUTE))
        if seconds > MINUTE:
            return "Clipped. I only keep the last minute."
        return "Clipped." if row["seconds"] >= seconds - 2 else f"Clipped the last {row['seconds']} seconds."

    def add_bug(self, words=""):
        sight = self.sight()
        window = sight.window if sight else 0

        def picture():
            now = self.look()
            frame = self.grab(window) if now and now.window == window else None
            return None if frame is None else encode_jpeg(frame, 80)
        return self.bugs.add(words, sight, picture)


def add(a, kit):
    a.tools.recording = Recording(a, kit)
    return [a.tools.recording]


def forget(a):
    if a.tools.recording:
        a.tools.recording.forget()


def _here(self):
    if self.tools.recording is None:
        raise CheddarError("I can't do that in this mode.")
    return self.tools.recording


# -- clips ----------------------------------------------------------------------------------------------------------------------


_GAMES = r"(?:my |the |this )?(?:games?|gameplay|gaming|unity)"
_LENGTH = rf"(?:half minute|half a minute|minute|{when.N} (?:seconds?|minutes?|mins?|secs?))"


@early(rf"(?:remember|keep|record) the last {_LENGTH} (?:of|when i play|while i play)(?: {_GAMES})?(?: from now on)?", rf"(?:start |begin )(?:recording|remembering|to record) {_GAMES}", rf"always record {_GAMES}",
       r"(?:turn|switch) on (?:(?:game )?clips|game recording)", r"(?:turn|switch) (?:(?:game )?clips|game recording) on")
def _on(self, voice):
    recording = _here(self)
    self._need_owner(voice, "record games")
    recording.switch(True)
    return "Okay. Say clip that when something good happens." if recording.tool.installed else "Okay. I'm downloading what I need for that first."


@early(rf"(?:stop|quit) (?:recording|remembering) {_GAMES}", rf"(?:don't|never) (?:record|remember) {_GAMES}(?: any ?more)?",
       r"(?:turn|switch) off (?:(?:game )?clips|game recording)", r"(?:turn|switch) (?:(?:game )?clips|game recording) off")
def _off(self, voice):
    self._may_change(voice)
    _here(self).switch(False)
    return "Okay, I don't record your games any more."


@early(r"clip (?:that|this|it)", r"(?:save|make) (?:that|this|a|the) clip(?: of (?:that|this|it))?",
       rf"(?:clip|save|keep) (?:me )?(?:the |my )?last (?P<span>{_LENGTH})(?: of (?:that|this|it|{_GAMES}))?", claude=True)
def _clip(self, voice, span=None):
    recording = _here(self)
    self._known_voice(voice, "keep clips")
    if not recording.recorder.on:
        def yes():
            self._need_owner(voice, "record games")
            recording.switch(True)
            return "Okay, from now on."
        return ask(self, "I wasn't recording. Shall I keep the last minute of your games in mind from now on?", yes)
    return recording.clip(_seconds(span) if span else USUAL)


def _seconds(span):
    return 30 if span.startswith("half") else when.span("1 minute" if span == "minute" else span)


@early(r"(?:what|which|how many) clips (?:do i have|are there|did i (?:make|save))", r"(?P<show>show|open)(?: me)? (?:my |the |all )?(?:game )?clips(?P<folder> folder)?", claude=True)
def _clips(self, voice, show=None, folder=None):
    recording = _here(self)
    self._known_voice(voice, "tell you about the clips")
    if folder:
        if not recording.clips.folder.is_dir():
            return "There are no clips yet."
        recording.clips.computer.show(recording.clips.folder)
        return "Here they are."
    if show:
        recording.kit.show("tools#clips")
    return recording.clips.in_words()


_CLIP = r"(?:my |the |that )?(?:(?:last|latest|newest) )?clip"


@early(rf"(?:play|show|watch|open)(?: me)? {_CLIP}(?: again)?", claude=True)
def _play(self, voice):
    recording = _here(self)
    self._known_voice(voice, "show you the clips")
    recording.clips.play(recording.clips.last())
    return "Here it is."


@early(rf"(?:delete|remove|throw away) {_CLIP}")
def _delete_clip(self, voice):
    recording = _here(self)
    self._need_owner(voice, "delete clips")
    row = recording.clips.last()

    def yes():
        recording.clips.delete(row)
        return "It's gone."
    return ask(self, f"Delete the clip of {row['game']} from {text.humanize(row['at'])}?", yes)


@early(rf"(?:send|share|give) {_CLIP} (?:to|with) (?P<to>.+)", rf"send (?P<to>\w+) {_CLIP}")
def _send_clip(self, voice, to):
    recording, friend = _here(self), _computer(self, to)
    if not friend:
        return f"I don't have a friend called {as_said(self, to)}."
    self._need_owner(voice, "send that")
    if not self.tools.handover:
        raise CheddarError("I can't do that in this mode.")
    path = Path(recording.clips.last()["file"])
    self.tools.handover.check(friend, path)
    if friend["own"]:
        return self.tools.handover.send_file(friend, path)
    return ask(self, f"Send the last clip to {friend['name']}?", lambda: self.tools.handover.send_file(friend, path), "Okay, not sent.")


# -- bugs -----------------------------------------------------------------------------------------------------------------------------


@early(r"(?:log|report|file) (?:that|this|a|the|a new) bug(?:[:;,.]| that| where|)(?: (?P<words>.+))?", r"(?:(?:note|write down|save|add|remember) (?:that|this|a|the|a new)|new|another) bug(?:[:;,.] (?P<words>.+))?",
       r"(?P<maybe>that is|this is|there is|here is|found|i found) (?:a|another) bug(?: here| again)?(?:[:;,.] (?P<words>.+))?", claude=True)
def _bug(self, voice, words=None, maybe=None):
    recording = self.tools.recording
    if maybe and not (recording and (sight := recording.sight()) and (sight.editor or sight.built)):
        return None         # there are other bugs than those in games
    _here(self)
    self._may_change(voice)
    row = recording.add_bug(as_said(self, words) if words else "")
    if words:
        return "Logged." if row["clip"] else "Logged, without a video."

    def raw(said):
        if self.means_something(said) or re.fullmatch(rf"{atdesk.YES}|{atdesk.NO}.*|(?:nothing|never ?mind|i don't know|not sure).*", text.bare(said)):
            return None
        recording.bugs.describe(row["id"], re.sub(r"^\W*(?:well|um|uh|so|it is that|that)\b[, ]*", "", said, flags=re.I))
        return "Logged."
    return ask(self, "What happened?", lambda: Reply("Say it in a few words."), "Okay, logged without words.", 60, raw)


_BUGS = r"(?:(?:open|unfixed) )?bugs?"


def _project(recording, words):
    """The name of the project that is meant, None for all of them."""
    if not words:
        return None
    found = recording.bugs.known_project(words)
    if not found:
        raise CheddarError(f"I know no bugs in {words}.")
    return found


@early(rf"how many {_BUGS} (?:are|do i have|have i got|are there)(?: (?:still )?(?:open|left|to fix))?(?: (?:in|on|for) (?P<project>.+))?", claude=True)
def _how_many(self, voice, project=None):
    recording = _here(self)
    if project and not recording.bugs.known_project(project):
        return None         # "how many bugs are in the garden"
    self._known_voice(voice, "talk about the bugs")
    project = _project(recording, project)
    n = len(recording.bugs.rows(project, still_open=True))
    return f"{text.capitalize(text.number(n)) if n else 'No'} {'bug is' if n == 1 else 'bugs are'} open{' in ' + project if project else ''}."


@early(rf"(?:what|which) {_BUGS} (?:are|do i have)(?: (?:still )?(?:open|left|to fix))?(?: (?:in|on|for) (?P<project>.+))?", rf"(?:read|tell|give) (?:me |out )?(?:the |my |all )?(?:the )?{_BUGS}(?: (?:in|on|for|of) (?P<project>.+))?",
       r"(?:show|open)(?: me)? (?:my |the |all )?(?:the )?(?:open )?bugs(?: (?:in|on|for|of) (?P<project>.+))?", claude=True)
def _which(self, voice, project=None):
    recording = _here(self)
    self._known_voice(voice, "talk about the bugs")
    project = _project(recording, project and as_said(self, project))
    rows = recording.bugs.rows(project, still_open=True)
    if not rows:
        return f"No bugs are open{' in ' + project if project else ''}."
    said = [_short(shown(r)) for r in rows[:3]]
    more = len(rows) - len(said)
    return " ".join(f"{words}." for words in said) + (f" And {text.number(more)} more." if more else "")


def _short(words):
    """At most a short sentence of what somebody may have told at length."""
    words = words.rstrip(".!?")
    return words if len(words) <= 90 else words[:90].rsplit(" ", 1)[0]


@early(r"(?:the |that )?(?:(?P<which>.+?) )?bug(?: (?:number |no )?(?P<n>\d+))? is (?P<how>fixed|solved|done|gone|back|open again|not fixed)(?: (?:now|again))?",
       r"(?:i |we )?(?:have |'ve |just )*(?P<how>fixed|solved|reopen|re-open) (?:the |that )?(?:(?P<which>.+?) )?bug(?: (?:number |no )?(?P<n>\d+))?", r"mark (?:the |that )?(?:(?P<which>.+?) )?bug(?: (?:number |no )?(?P<n>\d+))? as (?P<how>fixed|solved|done|open|not fixed)", claude=True)
def _fixed(self, voice, how, which=None, n=None):
    recording = _here(self)
    fixed = how in ("fixed", "solved", "done", "gone")
    if not recording.bugs.shelf.rows():
        return None
    self._may_change(voice)
    found = recording.bugs.meant(n or which or "", still_open=fixed)
    if not found:
        return "I don't know that bug."
    if len(found) > 1:
        return f"I know {text.number(len(found))} like that. Say its number: {' or '.join(str(r['n']) for r in found[:4])}."
    recording.bugs.fix(found[0]["id"], fixed)
    return f"Okay, fixed: {_short(shown(found[0]))}." if fixed else f"Okay, open again: {_short(shown(found[0]))}."


# -- play tests ---------------------------------------------------------------------------------------------------------------------------


@early(r"(?:start|begin|do|run|make) (?:a |the |my )?play ?-?test(?: (?:of|for|with) (?P<game>.+))?")
def _test(self, voice, game=None):
    recording = _here(self)
    self._known_voice(voice, "start a play test")
    game = as_said(self, game) if game else ""
    out = recording.tests.begin("" if re.fullmatch(r"(?:my|the|this|that|a) (?:new )?game", game, re.I) else game)
    recording.wake.set()
    return out


@early(r"(?:stop|end|finish|quit) (?:the |this |my )?play ?-?test(?:ing)?", r"(?:the )?play ?-?test is (?:over|done|finished)")
def _stop_test(self, voice):
    return _here(self).tests.stop() or "No play test is running."


@early(r"(?:ask|tell) (?P<who>.+?) (?:to|if (?:he|she|they) (?:can|could|would|wants? to)) (?:do a )?(?:play ?-?test(?: (?:of|for))?|test|try(?: out)?)(?P<game> .+)")
def _ask_test(self, voice, who, game):
    friend = self._friend(who)
    recording = self.tools.recording
    game = as_said(self, game.strip())
    known = recording and pc.closest(game, recording.devlogs.projects(), least=0.7)[0]
    if not friend or not (known or re.search(r"play ?-?test", self._said, re.I)):
        return None         # "tell Maria to try the soup"
    self._need_owner(voice, "ask your friends")
    if re.fullmatch(r"(?:my|the|our|this) (?:new )?game", game, re.I):
        known = recording.devlogs.project()
    return _here(self).tests.ask(friend, known or game)


@early(r"how did the (?:last )?play ?-?test go", r"what (?:did|does) the (?:last )?play ?-?test (?:say|show|report)", r"how was the (?:last )?play ?-?test", claude=True)
def _how_test(self, voice):
    recording = _here(self)
    self._known_voice(voice, "talk about the play test")
    rows = recording.tests.shelf.rows()
    return playtest.in_words(rows[0]["report"], rows[0]["who"]) if rows else "There was no play test yet."


# -- the devlog -----------------------------------------------------------------------------------------------------------------------------


_DAYS = rf"(?:{when.PAST}|this week|the week|this month|the month)"


@early(rf"(?:write|make|draft|prepare|do) (?:me )?(?:a |the |my |this week's )?(?:new )?dev ?-?log(?: (?:for|of|about|on) (?!{_DAYS}\b)(?P<project>.+?))?(?: (?:for|of|about|from|on) (?P<days>{_DAYS})| (?P<days2>{_DAYS}))?")
def _devlog(self, voice, project=None, days=None, days2=None):
    recording = _here(self)
    self._need_owner(voice, "write about your work")
    span = period(days or days2 or "")
    if not span:
        return "I don't know which days you mean."
    recording.devlogs.write(recording.devlogs.project(as_said(self, project) if project else ""), *span)
    return "I'm on it."


ROUTES[:0] = EARLY
