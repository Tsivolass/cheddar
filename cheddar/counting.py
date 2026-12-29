"""Two more games: counts the matches somebody still wants to play and says how many are left. It never closes a game.

While it counts, I look at the game every few seconds and read whether it shows how a match ended: "Victory", "Defeat", "Game over". Nothing of
that is kept. What a game shows at the end can be taught with "that was one", and stays on this computer.
"""

import logging
import re
import threading
import time
from collections import Counter

from . import CheddarError, reading, text
from .ingame import black

log = logging.getLogger("cheddar")

EVERY = 6               # seconds between two looks
READ_AT = 480           # pixels of the longer side that the picture is read at
CLEAR = 10              # looks in a row without an end screen until the next one is another match
AGAIN = 600             # seconds after the last one until I say it once more
OVER = 1800             # seconds without a game until I stop counting
JUST = 90               # seconds in which "that was one" is about the one I counted myself
MOST = 20
TALL = 0.04             # of the picture's height: how high a line is at least. Reading all the small ones would take the game too much
TAUGHT = 5              # end screens that are kept for each game


def flat(words):
    """Small letters, no accents, no signs, and one kind of Greek s."""
    return text.bare(reading.plain(words))


# Not "round", which many games have several of in a match, and not "you died".
_LATIN = (r"victory|defeat|victory royale|game over|match over|match (?:results?|complete|summary|finished)|(?:final|game|race) results?|winner|winners|you (?:win|won|lose|lost)|"
          r"(?:your |blue |red |orange )?team (?:wins|won|lost)|(?:blue|red|orange) wins|draw game|you placed \d+(?:st|nd|rd|th)?|\d+(?:st|nd|rd|th) place")
_GREEK = ("νίκη", "ήττα", "τέλος παιχνιδιού", "τέλος αγώνα", "κέρδισες", "έχασες", "νίκησες", "ηττήθηκες", "νικητής", "αποτελέσματα", "αποτελέσματα αγώνα", "ισοπαλία")
END = re.compile(rf"(?:the )?(?:{_LATIN})|{'|'.join(map(flat, _GREEK))}")


def shown(lines):
    """What is written large enough to be about the match, from what `Reader.lines` gives."""
    return [w for w in (flat(words) for words, box in lines if box[3] - box[1] >= TALL) if w]


def ended(words, taught=()):
    """Do these words belong to the end of a match? `taught`: the words of end screens that somebody showed me."""
    if any(END.fullmatch(w) for w in words):
        return True
    there = set(words)
    return any(len(there & set(one)) * 2 >= len(one) for one in taught if one)


class Counting:
    """`tell(words)`: says it, also during a game. `playing()`: is a game running?"""

    def __init__(self, store, sight, tell, playing=lambda: False, read=None, clock=time.time):
        self.store, self.sight, self.tell, self.playing, self.clock = store, sight, tell, playing, clock
        self.read = read or (lambda picture: reading.reader().lines(picture, READ_AT, TALL))
        self.lock = threading.RLock()
        self.clear = None           # looks without an end screen, None before the first look
        self.usual = Counter()      # words that are there during a match, so they don't belong to its end
        self.took = 0.0             # seconds that the last look took
        self.stopping, self.soon, self.thread = threading.Event(), threading.Event(), None

    # -- what is said for it ------------------------------------------------------------------------------------------------------------------

    @property
    def run(self):
        """{"left", "of", "game", "seen", "counted", "over"}, or None. It survives a restart."""
        return self.store.get_state("more games")

    def _keep(self, run):
        self.store.set_state("more games", run)

    def begin(self, count):
        """Returns what to say."""
        if not 1 <= count <= MOST:
            raise CheddarError(f"I can count up to {MOST} games.")
        window = self.sight.game()
        with self.lock:
            self._keep({"left": count, "of": count, "game": window.program if window else "", "seen": self.clock(), "counted": 0, "over": 0})
            self.clear, self.usual = None, Counter()
        self.soon.set()
        said = "Okay, one more game." if count == 1 else f"Okay, {text.number(count)} more games."
        blind = self._blind(window)
        return said + (f" {blind} Say \"that was one\" after each." if blind else "")

    def _blind(self, window):
        if self.store.ghost:
            return "Ghost mode is on, so I don't look."
        picture = self.sight.picture(window) if window else None
        return "I can't see this game's picture." if picture is not None and black(picture) else ""

    def end(self):
        """Returns whether I was counting."""
        with self.lock:
            had = self.run is not None
            self._keep(None)
        return had

    def left(self):
        """How many are left, or None if I'm not counting."""
        run = self.run
        return run["left"] if run else None

    def one(self):
        """Somebody says that a match is over. Returns what to say, or None if I'm not counting."""
        run = self.run
        if not run or run["over"]:
            return None
        if self.clock() - run["counted"] < JUST:
            return f"I had that one. {self._left(run)}"
        self._learn()
        with self.lock:
            run = self.run
            if not run or run["over"]:
                return None
            self.clear = 0
            return self._left(self._count(run))

    def back(self):
        """What I counted last wasn't the end of a match. Returns what to say, or None if I'm not counting."""
        with self.lock:
            run = self.run
            if not run or not run["counted"]:
                return None
            run = {**run, "left": run["left"] + 1, "counted": 0, "over": 0}
            self._keep(run)
            return f"Okay, {text.number(run['left'])} left."

    @staticmethod
    def _left(run):
        return "That was the last one." if run["left"] <= 0 else f"{text.capitalize(text.number(run['left']))} left."

    def _count(self, run):
        now = self.clock()
        run = {**run, "left": run["left"] - 1, "counted": now, "seen": now}
        if run["left"] <= 0:
            run["over"] = now
        self._keep(run)
        return run

    # -- the words of other end screens ---------------------------------------------------------------------------------------------------------------

    def taught(self, game):
        return self.store.get_state("end screens", {}).get(game.lower(), [])

    def _learn(self):
        """Keep the large words that are there now, for the next time this game ends like that."""
        window = None if self.store.ghost else self.sight.game()
        picture = self.sight.picture(window) if window else None
        if picture is None or black(picture):
            return
        try:
            words = shown(self.read(picture))
        except CheddarError:
            return          # I can't read yet, and the match counts all the same
        # What was also there during the match says nothing, and neither do numbers and very short words.
        new = [w for w in dict.fromkeys(words) if len(re.sub(r"[\W\d_]", "", w)) >= 4 and not re.search(r"\d", w) and len(w) <= 40 and w not in self.usual][:6]
        game = window.program.lower()
        if new and not ended(words, self.taught(game)):
            everything = self.store.get_state("end screens", {})
            self.store.set_state("end screens", {**everything, game: [*everything.get(game, []), new][-TAUGHT:]})

    def unlearn(self, game=None):
        """Forget what the end of a game looks like, or of all games."""
        rows = self.store.get_state("end screens", {})
        self.store.set_state("end screens", {g: w for g, w in rows.items() if game and g != game})

    # -- looking -------------------------------------------------------------------------------------------------------------------------------------------

    def tick(self):
        """One look, if I'm counting."""
        run, now = self.run, self.clock()
        if not run:
            return
        window = None if self.store.ghost else self.sight.game()
        here = window is not None and run["game"] in ("", window.program)
        if here or self.playing():
            if now - run["seen"] > 60 or here and not run["game"]:
                run = self._update(seen=now, **({"game": window.program} if here else {}))
        elif now - run["seen"] > OVER:
            self.end()
            return
        if not run:
            return
        if run["over"]:
            if now - run["over"] >= AGAIN:
                self.end()
                if here or self.playing():
                    self.tell("You wanted to stop after that one.")
        elif here:
            self._look(window, run)

    def _update(self, **changes):
        with self.lock:
            run = self.run
            if run:
                run = {**run, **changes}
                self._keep(run)
            return run

    def _look(self, window, run):
        began = time.perf_counter()
        picture = self.sight.picture(window)
        if picture is None or black(picture):
            return
        words = shown(self.read(picture))
        self.took = time.perf_counter() - began
        end = ended(words, self.taught(window.program))
        with self.lock:
            now = self.run
            if not now or now["over"] or now["counted"] != run["counted"]:
                return          # somebody said something meanwhile
            if not end:
                self.usual.update(set(words))
                self.clear = CLEAR if self.clear is None else self.clear + 1
                return
            new, self.clear = self.clear is not None and self.clear >= CLEAR, 0      # one that is there when I begin was over already
            said = self._left(self._count(now)) if new else ""
        if said:
            self.tell(said)

    # -- running -------------------------------------------------------------------------------------------------------------------------------------------------

    def start(self):
        self.thread = threading.Thread(target=self._run, name="counting", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.soon.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        while not self.stopping.is_set():
            self.soon.wait(EVERY if self.run else 60)
            self.soon.clear()
            if self.stopping.is_set():
                return
            try:
                self.tick()
            except CheddarError as error:       # the reader isn't there yet, for example
                log.info("I couldn't look for the end of a match: %s", error)
                self.stopping.wait(30)
            except Exception:
                log.exception("counting games failed")
                self.stopping.wait(60)
