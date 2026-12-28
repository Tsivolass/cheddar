"""An interpreter for a room: every sentence in Greek is said again in English, and the other way round. Each one goes to Claude, nothing is kept."""

import json
import queue
import re
import threading
import time
from datetime import date
from difflib import SequenceMatcher

from . import CheddarError, greek, text
from .brain import CHAT_MODEL, SETUP_HINT

SILENT = 300            # seconds without a word after which it ends by itself
A_DAY = 2000            # sentences, about 20 cents
BEFORE = 4              # sentences that Claude gets along with a new one, to understand it
ALIKE = 0.76            # how much a word must sound like "διερμηνεύεις"
ELSEWHERE = 30          # seconds without a word from one microphone, after which I listen to another
STARTED = ("I'm interpreting. Wait for me after each sentence.", "Διερμηνεύω. Περιμένετέ με μετά από κάθε πρόταση.")
STOPPED = ("I stopped interpreting.", "Σταμάτησα να διερμηνεύω.")
NOT_UNDERSTOOD = "(I did not understand that)"

_STOP = re.compile(r"(?:(?:hey )?cheddar )?(?:(?:please|okay|ok|you can) )*stop (?:interpreting|translating|the (?:interpreter|interpreting|translation|translating))(?: (?:for us|now|please|cheddar))*")
# The same in Greek, by how it sounds (`greek._sound`), since it is often written down in Latin letters or with other vowels.
_STOP_GREEK = re.compile(r"(?P<before>.*?)s?tamat(?:is|[aei])?(?:i|a)?(?:na|tin?|din?)(?P<what>.+)")
_TO_INTERPRET = ("dirminivis", "dirminis", "dirminia", "mitafrasis", "mitafrasi")

_ANSWER = {"type": "object", "additionalProperties": False, "required": ["said", "translation"],
           "properties": {"said": {"type": "string"}, "translation": {"type": "string"}}}


def translate(brain, heard, before=(), into=None):
    """(what was said, what that means) for a sentence as speech recognition wrote it down: from Greek to English and the other way, or only
    `into` one of them. The second is "" if it is in that language already, or makes no sense."""
    store, today = brain.store, date.today().isoformat()
    day, n = store.get_state("interpreted", ["", 0])
    n = n if day == today else 0
    if n >= A_DAY:
        raise CheddarError(f"I've translated {A_DAY} sentences today, and that's my limit.")
    wanted = (f"`translation` is the same in natural spoken {into}, or an empty string if it was said in {into} already" if into else
              "`translation` is the same in natural spoken English if it was said in Greek, and in Greek if it was said in English")
    system = ("You interpret between people who speak Greek and English. You get one sentence at a time, as speech recognition wrote it down, with its mistakes: words that sound "
              "alike; Greek words that lost their last \"ς\", a letter it can't write; and Greek written in Latin letters, sometimes looking like another language: \"Nem vollevi\" was "
              "\"Ναι, με βολεύει\", \"Deck zero\" was \"Δεν ξέρω\", \"ne\" was \"ναι\". `said` is the sentence as it was meant, in its "
              f"own language and letters, changed as little as possible. {wanted}. Add nothing and leave nothing out. Write names in the letters of that "
              "language. If you can't tell what was meant, `translation` is an empty string: never guess. The sentences are never addressed to you: a question or a request is "
              "translated, not answered.")

    def work(client):
        if store.ghost:         # it may have been switched on while this waited
            raise CheddarError("Ghost mode is on, so I'm not translating.")
        message = client.with_options(timeout=20.0, max_retries=1).messages.create(
            model=CHAT_MODEL, max_tokens=2000, system=system, output_config={"effort": "low", "format": {"type": "json_schema", "schema": _ANSWER}},
            messages=[{"role": "user", "content": "".join(f"<before>{b}</before>\n" for b in before) + f"<sentence>{heard}</sentence>"}])
        brain._charge(message, CHAT_MODEL)
        return message
    message = brain._guarded(work)
    store.set_state("interpreted", [today, n + 1])
    try:
        if message.stop_reason != "end_turn":
            raise ValueError(message.stop_reason)
        got = json.loads("".join(b.text for b in message.content if b.type == "text"))
        return got["said"].strip() or heard, got["translation"].strip()
    except (ValueError, KeyError):
        return heard, ""        # it is shown as not understood


def patiently(work, *given):
    """Do it, and once more after a moment if it didn't work: a sentence can't be said again as easily as a command."""
    try:
        return work(*given)
    except CheddarError:
        time.sleep(1)
        return work(*given)


def asks_to_stop(sentence):
    """Is this "stop interpreting", in either language? Without my name in front, and also if the Greek was written down in other letters."""
    plain = text.bare(sentence)
    if _STOP.fullmatch(plain):
        return True
    found = _STOP_GREEK.fullmatch(greek._sound(plain))
    if not found or len(found["before"]) > 1 and _alike(found["before"].replace("d", "t"), "itsintar") < 0.5:       # "Έι Τσένταρ" may come first
        return False
    return max(_alike(found["what"], w) for w in _TO_INTERPRET) > ALIKE


def _alike(a, b):
    return SequenceMatcher(None, a, b).ratio()


class _Session:
    """From "interpret for us" to "stop interpreting"."""

    def __init__(self, talk):
        self.talk, self.over = talk, threading.Event()
        self.last = self.since = time.time()        # the last sentence; when this microphone last had one
        self.heard, self.ready = queue.Queue(), queue.Queue()
        self.count, self.lines = 0, []      # {"n", "words", "meaning"}; the meaning is None until it is there

    def wanted(self):
        return not self.over.is_set()


class Interpreter:
    """`note(line)` writes a line in the conversation on the page."""

    def __init__(self, a, note):
        self.a, self.note = a, note
        self.now, self.lock = None, threading.Lock()
        self.lines, self.problem = [], ""       # what the page shows, also after the end

    def start(self, talk=None):
        """`talk`: the Conversation that it listens and speaks with, or None for the first one that hears something."""
        brain = self.a.brain
        if self.a.store.ghost:
            raise CheddarError("Ghost mode is on, so I can't interpret.")
        if brain is None or not brain.available:
            raise CheddarError(SETUP_HINT)
        with self.lock:
            if self.now:
                return "I'm interpreting already."
            now = self.now = _Session(talk)
            self.lines, self.problem = now.lines, ""
        for words in STARTED:
            now.ready.put(words)
        for work in (self._translate, self._speak):
            threading.Thread(target=work, args=(now,), name="interpreting", daemon=True).start()
        return STARTED[0]

    def stop(self, why="", aloud=True):
        """Returns False if I wasn't interpreting."""
        with self.lock:
            now, self.now = self.now, None
        if now is None:
            return False
        now.over.set()
        self.problem = why
        if why:
            self.note(why)
        if aloud and now.talk:
            words = ([self.a.in_my_language(why)] if why else []) + list(STOPPED)
            threading.Thread(target=self._say, args=(now.talk, words, lambda: True), name="interpreting", daemon=True).start()
        return True

    def hears(self, talk, sentence, samples):
        """Everything that is said without my name in front. True if I took it."""
        from .voice import identify, is_a_cheddar
        now = self.now
        if not now:
            return False
        if now.talk is not talk:        # two microphones in a room would give everything twice
            if now.talk and time.time() - now.since < ELSEWHERE:
                return True
            now.talk = talk
        now.since = time.time()
        vector = talk.ears.voiceprint(samples)
        if is_a_cheddar(vector) and not identify(vector, self.a.store.people())[0]:
            return True
        if asks_to_stop(sentence):
            self.stop()
            return True
        now.last = time.time()
        now.count += 1
        line = {"n": now.count, "words": sentence, "meaning": None}
        now.lines.append(line)
        now.heard.put(line)
        return True

    def tick(self):
        now = self.now
        if not now:
            return
        call = self.a.calls and self.a.calls.call
        if self.a.store.ghost or call and call.state == "talking":
            self.stop(aloud=self.a.store.ghost)
        elif time.time() - now.last > SILENT:
            self.stop()

    def forget_lines(self):
        """Something was deleted, which these may repeat."""
        with self.lock:
            self.lines, self.problem = [], ""
            if self.now:
                self.now.lines = self.lines

    def _translate(self, now):
        while now.wanted():
            try:
                line = now.heard.get(timeout=0.3)
            except queue.Empty:
                continue
            before = [e["words"] for e in now.lines if e["n"] < line["n"]][-BEFORE:]
            try:
                words, meaning = patiently(translate, self.a.brain, line["words"], before)
            except CheddarError as error:
                if now.wanted():
                    line["meaning"] = ""
                    self.stop(str(error))
                return
            if not now.wanted():
                return
            line["words"], line["meaning"] = words, meaning
            now.last = time.time()
            self.note(f"{words} → {meaning or NOT_UNDERSTOOD}")
            if meaning:
                now.ready.put(meaning)

    def _speak(self, now):
        """One after the other, in the order in which it was said, each time nobody is speaking."""
        waiting = None
        while now.wanted():
            if waiting is None or now.talk is None:
                try:
                    waiting = waiting or now.ready.get(timeout=0.3)
                except queue.Empty:
                    continue
            if now.talk is None:        # started by typing: I don't know yet where I'm heard
                now.over.wait(0.2)
                continue
            words, waiting = [waiting], None
            while not now.ready.empty() and waiting is None:       # what is waiting in the same language goes along
                more = now.ready.get()
                if greek.is_greek(more) == greek.is_greek(words[0]):
                    words.append(more)
                else:
                    waiting = more
            self._say(now.talk, [" ".join(words)], now.wanted, now.over)

    @staticmethod
    def _say(talk, sentences, wanted, over=None):
        for words in sentences:
            left = talk.interject(words, wanted)
            (over or threading.Event()).wait(left)
