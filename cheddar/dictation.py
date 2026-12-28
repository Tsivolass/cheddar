"""Hold a key and talk, and the words appear in whatever window is in front. Greek or English, worked out on this computer.

The sound is only used for this and never kept. Cheddar doesn't take what is dictated for a command.
"""

import logging
import re
import threading
import time

import numpy as np

from . import CheddarError, keys, pc

log = logging.getLogger("cheddar")

RATE = 16000
LONG_ENOUGH = 0.35      # seconds the key has to be held before it means this
LONGEST = 180           # seconds
PIECE = 24              # seconds that speech recognition gets at once
POLL = 0.025
KEY = "right ctrl"

_FILLERS = re.compile(r"(?:^|(?<=[\s,.]))(?:u+m+|u+h+|e+r+m*|h+m+|a+h+m*)\b[,.]?\s*", re.I)
_COMMANDS = ((r",?\s*\bnew paragraph\b[,.]?\s*", "\n\n"), (r",?\s*\bnew line\b[,.]?\s*", "\n"),
             (r",?\s*\bνέα (?:γραμμή|παράγραφος)\b[,.]?\s*", "\n"))


def tidy(words):
    """What was said, the way somebody would write it."""
    words = _FILLERS.sub("", words)
    words = re.sub(r"\b(\w+)(?:[, ]+\1\b)+", lambda m: m[0] if m[1].lower() in ("that", "had", "very", "bye", "no", "ha", "so") or m[1].isdigit() else m[1], words, flags=re.I)
    for pattern, into in _COMMANDS:
        words = re.sub(pattern, into, words, flags=re.I)
    words = re.sub(r"[ \t]+", " ", words)
    words = re.sub(r"\s+([,.!?;:])", r"\1", words).strip(" ,")
    return re.sub(r"(^|\n|[.!?] )([^\W\d_])", lambda m: m[1] + m[2].upper(), words)


def pieces(sound, longest=PIECE):
    """Cut a long recording where it is quietest."""
    out = []
    while len(sound) > longest * RATE:
        late = sound[(longest - 8) * RATE:longest * RATE]
        loud = np.convolve(np.abs(late), np.ones(RATE // 5) / (RATE // 5), "valid")
        cut = (longest - 8) * RATE + int(loud.argmin()) + RATE // 10
        out.append(sound[:cut])
        sound = sound[cut:]
    return [*out, sound]


class Dictation:
    """`voice()` gives the LocalVoice, whose microphone and ears it borrows, or None."""

    def __init__(self, store, voice, note=lambda line: None, busy=lambda: False, keyboard=keys, beep=None):
        self.store, self.voice, self.note, self.busy, self.keys = store, voice, note, busy, keyboard
        self.beep = beep or _beep
        self.sound, self.talking = [], False
        self.stopping, self.thread = threading.Event(), None

    @property
    def key(self):
        return self.store.get_state("dictation key", KEY)

    @property
    def on(self):
        return self.key in keys.HOLD

    def begin(self):
        voice = self.voice()
        if voice is None:
            return False
        self.sound, self.talking = [], True
        voice.tap = self.sound.append
        return True

    def end(self, use=True):
        """Stop recording. Returns what was typed."""
        voice, self.talking = self.voice(), False
        if voice is None:
            return ""
        if use:
            time.sleep(0.15)        # the end of the last word is still on its way
        voice.tap = None
        sound, self.sound = self.sound, []
        if not use or not sound:
            return ""
        sound = np.concatenate(sound)
        if len(sound) < 0.3 * RATE or np.abs(sound).max() < 0.002:
            return ""
        words = tidy(" ".join(filter(None, (voice.ears.dictated(p) for p in pieces(sound)))))
        if words:
            self.keys.let_go()
            self.keys.write(words + " ")
        return words

    def tick(self, held, now):
        """`held`: is the key down? Called many times a second."""
        if held and self._since is None:
            self._since, self._spoiled = now, False
        if held and not self.talking and not self._spoiled:
            if self.keys.anything_else_down(keys.HOLD[self.key]) or self.busy():
                self._spoiled = True        # Ctrl+C, or a game
            elif now - self._since >= LONG_ENOUGH:
                if self.begin():
                    self.beep(880)
                else:
                    self._spoiled = True
                    self.note("(I need a microphone on this computer for dictation.)")
        elif held and self.talking and now - self._since > LONGEST:
            self._spoiled = True
            self.end()
        elif not held and self._since is not None:
            self._since = None
            if self.talking:
                self.end()

    _since, _spoiled = None, False

    def start(self):
        if pc.WINDOWS:
            self.thread = threading.Thread(target=self._run, name="dictation", daemon=True)
            self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        while not self.stopping.wait(POLL if self.on else 1.0):
            try:
                if self.on:
                    self.tick(self.keys.down(keys.HOLD[self.key]), time.monotonic())
                elif self.talking:
                    self.end(use=False)
            except CheddarError as error:
                self.note(f"(I couldn't type what you said: {error})")
            except Exception:
                log.exception("dictation failed")
                self.end(use=False)
                self.stopping.wait(5)


def _beep(tone):
    def work():
        try:
            import winsound
            winsound.Beep(tone, 70)
        except (ImportError, RuntimeError):
            pass
    threading.Thread(target=work, daemon=True).start()
