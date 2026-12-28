"""What was said on a call, in words: translated for me, or written down as notes if the friend agrees.

What the friend says is recognised here, from the sound that arrives anyway, and only from the moment on at which one of the two was switched on. The
other Cheddar is told each time, and says so. `Calls` hands over what arrives and never waits for any of this."""

import logging
import queue
import re
import threading
import time
from collections import deque

import numpy as np

from . import CheddarError, greek, text
from .brain import SETUP_HINT
from .interpret import patiently, translate
from .link import clean
from .minutes import Taking
from .sound import RATE
from .store import GhostModeError

log = logging.getLogger("cheddar")

CAN = ["translate", "notes"]        # what my side of a call knows. An older Cheddar doesn't send this
PAUSE, LONGEST = 0.5, 12            # seconds of silence that end a friend's sentence, and after how many it is cut
GAP = 0.2                           # seconds without anything from the friend, who is muted then or has a bad line
LOUD = 0.03 ** 2                    # the friend's voice arrives evened out, about four times as loud as this
HEARD_FROM, HEARD_TO = 3, 25        # "yes" counts without my name in front from when the question was said until then
ANSWER = 60                         # seconds in which a question can be answered at all
AGAIN = 60                          # after a no, seconds in which the same question isn't asked again
BEHIND = 10                         # seconds of spoken translation that may wait. After that it is only shown

# "Ναι" is written down as "ne" nearly always.
YES = re.compile(r"(?:yes|yeah|yep|yes please|yes (?:that is|thats|it is|its) (?:fine|okay|ok)|yes (?:you can|they can|okay|ok|sure|i agree)|i agree|ναι|nai|ne|ναι παρακαλω|ναι ενταξει|συμφωνω)")
NO = re.compile(r"(?:no|nope|nah|no thanks|no thank you|no please dont|no (?:you|they) cant|dont|οχι|οχι ευχαριστω)")
TRANSLATE = re.compile(r"(?:(?:start|begin) )?(?:translat(?:e|ing)|interpret(?:ing)?)(?: (?:the|this|our|my) (?:call|conversation))?(?: for (?:me|us))?|(?:translate|interpret) (?:them|him|her|what (?:they|he|she) (?:says?|is saying|are saying))(?: for me)?|"
                       r"(?:turn|switch) on (?:the )?(?:translation|subtitles)|(?:turn|switch) (?:the )?(?:translation|subtitles) on|(?:show|give) me (?:the )?subtitles")
NOT_TRANSLATE = re.compile(r"stop (?:translating|interpreting|the (?:translation|interpreter|subtitles))(?: (?:the|this) call)?|(?:turn|switch) off (?:the )?(?:translation|subtitles)|(?:turn|switch) (?:the )?(?:translation|subtitles) off")
ALOUD = re.compile(r"(?:say|speak|read)(?: me)? the (?:translation|subtitles)(?: (?:aloud|out loud|to me))?|(?:translate|say it) (?:aloud|out loud)")
NOT_ALOUD = re.compile(r"(?:don't|stop) (?:say(?:ing)?|speak(?:ing)?|read(?:ing)?) the (?:translation|subtitles)(?: (?:aloud|out loud))?|(?:only|just) (?:show|write) (?:me )?the (?:translation|subtitles)")
TAKE = re.compile(r"(?:(?:take|make|keep|start(?: taking)?|write)(?: some)? )(?:notes|minutes)(?: (?:of|on|about|during|for) (?:this|the|our)(?: (?:call|conversation))?)?|write (?:this|the|our) (?:call|conversation) down|write down (?:this|the|our) (?:call|conversation)")
STOP = re.compile(r"(?:stop|end|finish)(?: (?:taking|making|the|writing|with the|their|your))? (?:notes|minutes)(?: (?:of|on) (?:this|the|our) (?:call|conversation))?")

_COMMON = set("""the a an and or but if so to of in on at for with from by as is are was were be been am i you he she it we they me him her us them my your his our their this that these
those what who where when why how which not no yes do does did don't didn't have has had can could will would should may might must just very too also here there now then than about up down out
over all some any one two three more because know think want need see go going get got good okay well really i'm it's that's you're we're i'll i've can't won't let let's like time day today
tomorrow yesterday please thanks thank hello bye""".split())


def in_language(words, language):
    """Is this certainly said, and written down, in "Greek" or "English"? Greek often comes out in Latin letters, and a few of those can look like
    English: "Δεν ξέρω" becomes "Thank zero"."""
    if language == "Greek" or greek.is_greek(words):
        return language == "Greek" and greek.is_greek(words) and not re.search(r"[a-z]{3}", text.bare(words))
    said = re.findall(r"[a-z']+", words.lower().replace("\u2019", "'"))
    return len(said) > 4 and sum(w in _COMMON for w in said) >= 0.4 * len(said)


class FriendEars(threading.Thread):
    """Makes sentences of the sound that arrives. `take(words, seconds)`: how long that took to say."""

    def __init__(self, ears, take):
        super().__init__(name="friend's words", daemon=True)
        self.ears, self.take = ears, take
        self.blocks, self.stopping = queue.Queue(maxsize=3000), threading.Event()     # about two minutes

    def add(self, sound):
        try:
            self.blocks.put_nowait(sound)
        except queue.Full:
            pass

    def stop(self):
        """From now on nothing is recognised any more, not even what is waiting."""
        self.stopping.set()

    def run(self):
        try:
            ears, silence = self.ears.another(PAUSE, LONGEST), np.zeros(int(GAP * RATE), np.float32)
            while not self.stopping.is_set():
                try:
                    block = self.blocks.get(timeout=GAP)
                except queue.Empty:
                    block = silence
                for samples in ears.feed(block):
                    words = "" if self.stopping.is_set() else ears.dictated(samples)
                    if words and not self.stopping.is_set():
                        self.take(words, len(samples) / RATE)
        except Exception as error:      # without the words, which belong in no log
            log.error("a friend's words could not be recognised: %s", type(error).__name__)


class Line:
    """All this for one call."""

    def __init__(self, call):
        self.call, self.can, self.me = call, [], ""     # what the friend's Cheddar knows, and how it calls me
        self.ears = None
        self.loud = deque(maxlen=600)                   # when the friend was heard to speak
        self.translating = self.aloud = False
        self.translated = self.told = False             # does the friend have it on, and did I say so once?
        self.subtitles, self.count, self.problem, self.waiting = deque(maxlen=60), 0, "", queue.Queue()
        self.mine, self.asked, self.taken = "", 0.0, None       # my notes: "", "asked", "on", or "held" until the friend says whether I may keep them
        self.theirs, self.question, self.refused = "", 0.0, 0.0     # the friend's: "", "may they", "agreed", "on" or "keep"

    @property
    def name(self):
        return self.call.name


class OnCall:
    def __init__(self, a, voice, tell, minutes):
        """`voice()` is the LocalVoice, `tell(words)` says something."""
        self.a, self.voice, self.minutes = a, voice, minutes
        # What I say may have to be translated first, and the sound of the call can't wait for that.
        self.tell = lambda words: threading.Thread(target=tell, args=(words,), name="telling", daemon=True).start()
        self.line, self.lock = None, threading.RLock()

    # -- called by Calls -----------------------------------------------------------------------------------------------------

    def _line(self, call):
        with self.lock:
            if not self.line or self.line.call is not call:
                self.line = Line(call)
            return self.line

    def begins(self, call):
        self._line(call)
        self._send(call, "can", can=CAN, you=call.name)

    def _send(self, call, event, **more):
        self.a.calls._event(call, event, **more)

    def sound(self, call, sound):
        """The friend's voice, on its way to the speaker. Runs on the thread that receives it, so this only hands it on."""
        line = self.line
        if not line or line.call is not call:
            return
        if float(np.mean(sound ** 2)) > LOUD:
            line.loud.append(time.time())
        ears = line.ears
        if ears:
            ears.add(sound)

    def event(self, call, event, given):
        line, name = self._line(call), call.name
        if event == "can":
            can, me = given.get("can"), given.get("you")
            line.can = [c for c in can if c in CAN] if isinstance(can, list) else []
            line.me = clean(me, 30)
        elif call.state != "talking":
            return
        elif event == "translating":
            line.translated = given.get("on") is True
            if line.translated and not line.told:
                line.told = True
                self.tell(f"{name} switched on translation.")
        elif event == "notes":
            self._notes(line, given.get("do"))

    def expects(self, call, sentence):
        """Is this the answer to a question that I just asked for the friend? It must not be the friend's own voice, from my speaker."""
        line, now = self.line, time.time()
        if not line or line.call is not call or line.theirs not in ("may they", "keep") or not HEARD_FROM < now - line.question < HEARD_TO:
            return False
        return _yes(sentence) is not None and not any(now - 2.2 < at < now - 0.8 for at in line.loud)

    def handle(self, call, t, voice):
        """The answer to something that was said to me during the call, or None."""
        line = self._line(call)
        if line.theirs in ("may they", "keep") and _yes(t) is not None:
            return self.answer(_yes(t))
        if STOP.fullmatch(t):
            return self.stop_notes()
        for pattern, does in ((NOT_TRANSLATE, lambda: self.translate(False)), (NOT_ALOUD, lambda: self.speak(False)), (TRANSLATE, lambda: self.translate(True)),
                              (ALOUD, lambda: self.speak(True)), (TAKE, self.take_notes)):
            if pattern.fullmatch(t):
                self.a._may_change(voice)
                return does()
        return None

    def ends(self, call):
        """The call is over, whoever ended it."""
        with self.lock:
            line = self.line
            if not line or line.call is not call:
                return
            self.line = None
            on, line.mine, line.translating = line.mine == "on", "", False
            self._hush(line)
        if on:
            self.minutes.note(self.minutes.save(line.taken))

    def status(self, call):
        """For the page."""
        line = self.line
        if not line or line.call is not call:
            return {}
        return {"translates": "translate" in line.can, "translating": line.translating, "aloud": line.aloud, "translated": line.translated, "notes": line.mine, "their_notes": line.theirs,
                "question": {"may they": f"{call.name} would like to take notes of this call. What you both say would be written down on their computer, and Claude writes a summary of it.",
                             "keep": f"You stopped the notes. May {call.name} keep what was written down so far?"}.get(line.theirs, "")}

    # -- translating -------------------------------------------------------------------------------------------------------------

    def _now(self, what):
        call = self.a.calls and self.a.calls.call
        if not call or call.state != "talking":
            raise CheddarError("There is no call.")
        line = self._line(call)
        if what not in line.can:
            raise CheddarError(f"{call.name}'s Cheddar is too old for that. It has to be updated first.")
        if self.a.store.ghost:
            raise GhostModeError
        return line

    def translate(self, on):
        if not on:
            line = self.line
            if line and line.translating:
                line.translating = line.aloud = False
                self._hush(line)
                self._send(line.call, "translating", on=False)
            return "I stopped translating."
        line = self._now("translate")
        if self.a.brain is None or not self.a.brain.available:
            raise CheddarError(SETUP_HINT)
        with self.lock:
            if line.translating:
                return "I'm translating already."
            self._listen(line)
            line.translating, line.problem, line.waiting = True, "", queue.Queue()
        threading.Thread(target=self._translate, args=(line, line.waiting), name="translating", daemon=True).start()
        self._send(line.call, "translating", on=True)
        return f"I'm translating what {line.name} says."

    def speak(self, on):
        """Say the translation as well, over the friend's voice?"""
        if on:
            line = self._now("translate")
            if not line.translating:
                self.translate(True)
            line.aloud = True
            return "I'll say the translation too."
        if self.line:
            self.line.aloud = False
        return "I'll only show the translation."

    def words(self):
        """The newest subtitles, for the page."""
        line = self.line
        return {"lines": list(line.subtitles)[-3:], "problem": line.problem} if line and line.translating else {"lines": [], "problem": ""}

    @property
    def _language(self):
        return "Greek" if self.a.store.get_state("language", "en") == "el" else "English"

    def _translate(self, line, waiting):
        while line.translating and line.waiting is waiting:
            try:
                entry = waiting.get(timeout=0.3)
            except queue.Empty:
                continue
            before = [e["words"] for e in line.subtitles if e["n"] < entry["n"]][-3:]
            try:
                words, meaning = patiently(translate, self.a.brain, entry["words"], before, self._language)
                line.problem = ""
            except CheddarError as error:
                entry["meaning"], line.problem = "", str(error)
                continue
            entry.update(words=words, meaning=meaning)
            if meaning and line.aloud and line.translating:
                self._say(line.call, meaning)

    def _say(self, call, words):
        from .voice import resample
        voice, speaker = self.voice(), call.speaker
        if voice and voice.mouth and not voice.quiet and len(speaker.playing.aside) < BEHIND * speaker.rate:
            samples, rate = voice.mouth.say(words)
            speaker.playing.mix(resample(samples, rate, speaker.rate), over=True)

    # -- listening ------------------------------------------------------------------------------------------------------------------

    def _listen(self, line):
        voice = self.voice()
        if voice is None:
            raise CheddarError("My microphone is gone, so I can't do that.")
        if not line.ears:
            line.ears = FriendEars(voice.ears, lambda words, seconds: self._friend_said(line, words, seconds))
            line.ears.start()

    def _hush(self, line):
        """Stop listening to the friend, unless something still needs it."""
        with self.lock:
            if line.ears and not line.translating and line.mine != "on":
                line.ears.stop()
                line.ears = None

    def _friend_said(self, line, words, seconds):
        from .voice import after_wake
        if after_wake(words) is not None or greek.is_greek(words) and greek.after_wake(words) is not None:
            return      # to their own Cheddar
        if line.mine == "on":
            line.taken.add(time.time() - seconds, line.name, words)
        if line.translating:
            line.count += 1
            entry = {"n": line.count, "words": words, "meaning": None}
            line.subtitles.append(entry)
            if in_language(words, self._language):
                entry["meaning"] = ""
            else:
                line.waiting.put(entry)

    def i_said(self, talk, sentence, samples):
        """Something said here during the call that wasn't meant for me."""
        line, voice = self.line, self.voice()
        if line and line.mine == "on" and voice and talk is voice.talk and not line.call.muted:
            line.taken.add(time.time() - len(samples) / RATE, line.me or "Me", sentence)
            return True
        return False

    # -- notes ---------------------------------------------------------------------------------------------------------------------------

    def take_notes(self):
        line = self._now("notes")
        with self.lock:
            if line.mine:
                return "I'm taking notes already." if line.mine == "on" else f"I'm waiting for {line.name}'s answer."
            line.mine, line.asked = "asked", time.time()
        self._send(line.call, "notes", do="ask")
        return f"I'm asking {line.name}."

    def stop_notes(self):
        """Either side may, at any time."""
        line = self.line
        if line and line.mine in ("asked", "on"):
            on, line.mine = line.mine == "on", ""
            self._hush(line)
            self._send(line.call, "notes", do="off")
            return self.minutes.save(line.taken) if on else "Okay."
        if line and line.theirs in ("agreed", "on"):
            line.theirs, line.question = "keep", time.time()
            self._send(line.call, "notes", do="stop")
            return f"The notes are stopped. Say yes if {line.name} may keep them so far, or no."
        if line and line.theirs == "may they":
            return self.answer(False)
        return "Nobody is taking notes."

    def answer(self, yes):
        """The answer to what the friend's Cheddar wants to know."""
        line = self.line
        if not line or line.theirs not in ("may they", "keep"):
            raise CheddarError("Nobody asked anything.")
        if line.theirs == "keep":
            line.theirs = ""
            self._send(line.call, "notes", do="keep" if yes else "drop")
            return f"Okay, {line.name} keeps them." if yes else "Okay, they are deleted."
        if yes and self.a.store.ghost:
            yes = False
        line.theirs, line.question = "agreed" if yes else "", time.time()
        line.refused = 0.0 if yes else time.time()
        self._send(line.call, "notes", do="yes" if yes else "no")
        return "Okay." if yes else "Okay, no notes."

    def _notes(self, line, do):
        """What the other Cheddar says about notes. It only counts if it fits what went before."""
        name, call = line.name, line.call
        if do == "ask" and line.theirs in ("", "keep"):
            if self.a.store.ghost or time.time() - line.refused < AGAIN:
                return self._send(call, "notes", do="no")
            line.theirs, line.question = "may they", time.time()
            self.tell(f"{name} would like to take notes of this call. Say yes or no.")
        elif do == "yes" and line.mine == "asked":
            self._begin(line)
        elif do == "no" and line.mine == "asked":
            line.mine = ""
            self.tell(f"{name} said no, so I'm not taking notes.")
        elif do == "on" and line.theirs == "agreed":
            line.theirs = "on"
            self.tell(f"{name} is taking notes now.")
        elif do == "off" and line.theirs:
            was, line.theirs = line.theirs, ""
            if was == "on":
                self.tell(f"{name} stopped taking notes.")
        elif do == "stop" and line.mine == "on":
            line.mine, line.asked = "held" if line.taken.lines else "", time.time()
            self._hush(line)
            if not line.mine:       # nothing was written down yet, so there is nothing to ask
                self._send(call, "notes", do="off")
            self.tell(f"{name} stopped the notes.")
        elif do in ("keep", "drop") and line.mine == "held":
            taken, line.mine, line.taken = line.taken, "", None
            self.tell(f"{name} agreed. {self.minutes.save(taken)}" if do == "keep" else "The notes are deleted.")

    def _begin(self, line):
        """The friend said yes. Nothing was recognised before this."""
        with self.lock:
            if line.mine != "asked" or self.line is not line:
                return
            try:
                if self.a.store.ghost:
                    raise CheddarError("Ghost mode is on, so I'm not taking notes.")
                self._listen(line)
            except CheddarError as error:
                line.mine = ""
                self._send(line.call, "notes", do="off")
                return self.tell(str(error))
            line.taken, line.mine = Taking(line.name, line.me or "Me", "call"), "on"
        self._send(line.call, "notes", do="on")
        self.tell(f"{line.name} said yes, so I'm taking notes.")

    def tick(self):
        """Questions that nobody answered, notes that are full, and ghost mode."""
        line, now = self.line, time.time()
        if not line:
            return
        if self.a.store.ghost:
            self._vanish(line)
        elif line.mine == "asked" and now - line.asked > ANSWER + 10:
            line.mine = ""
            self._send(line.call, "notes", do="off")
            self.tell(f"{line.name} didn't answer, so I'm not taking notes.")
        elif line.mine == "held" and now - line.asked > ANSWER + 10:
            self._notes(line, "drop")
        elif line.mine == "on" and line.taken.full:
            self.tell(f"My notes are full. {self.stop_notes()}")
        if line.theirs in ("may they", "keep") and now - line.question > ANSWER:
            self.answer(False)

    def _vanish(self, line):
        """Ghost mode: nothing goes on, and nothing of it is kept, on either side."""
        if line.translating:
            self.translate(False)
        if line.mine:
            line.mine, line.taken = "", None
            self._hush(line)
            self._send(line.call, "notes", do="off")
        if line.theirs in ("agreed", "on"):
            self._send(line.call, "notes", do="stop")
            line.theirs = "keep"
        if line.theirs:
            self.answer(False)

    def forget(self):
        line = self.line
        if line:
            line.subtitles.clear()
            if line.mine:
                self._vanish(line)


def _yes(sentence):
    """True, False, or None if it is something else."""
    t = text.bare(sentence.replace("'", "").replace("\u2019", "")).strip()
    return True if YES.fullmatch(t) else False if NO.fullmatch(t) else None
