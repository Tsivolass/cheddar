"""What comes after playing: a trailer from the best clips, coaching on the last one, where you were in a game, and copies of the saves."""

import logging
import re
import threading
import time
from datetime import datetime

from . import CheddarError, atdesk, daily, ingame, pc, steps, text, tools, when
from .atdesk import as_said, ask
from .coach import Coach
from .commands import ROUTES, Reply
from .played import Played, key_of
from .saves import EVERY, Saves, files_in, fingerprint, mark_of, said_when, usual_places
from .store import GhostModeError
from .trailer import Trailers
from .wherewas import LONG_AGO, WhereWas

log = logging.getLogger("cheddar")

EARLY, early = tools.sentences()
LOOK = 5        # seconds between two looks at which game is in front


class Replays:
    """What the four have in common: the game that is in front, and one thread that looks at it and at the save folders."""

    def __init__(self, a, kit, sight, clips, tool, places=None, front=pc.in_front, clock=time.time):
        self.a, self.kit, self.clock = a, kit, clock

        def playing():
            return bool(a.gaming and a.gaming.playing)

        def tell(words):
            """What was asked for comes through during a game as well."""
            voice = kit.voice()
            if not kit.playing() or voice is None or voice.quiet:
                return kit.announce(words)
            kit.note(f"cheddar: {words}")
            voice.speak(a.in_my_language(words))
        self.tell = tell
        computer = a.hands.computer if a.hands else pc.Computer()
        self.played = Played(a.store, sight, front, clock=clock, began=self._began)
        self.wherewas = WhereWas(a, sight, clock)
        self.saves = Saves(a.store, places or (lambda: usual_places(computer)), lambda: self.played.history,
                           lambda: self.played.now and self.played.now["key"], ask=self._big, clock=clock)
        self.trailer = Trailers(a.store, tool, clips, tell, playing, clock)
        self.coach = Coach(a, tools.Shelf(a.store, "coach"), tool, clips, sight, tell, clock)
        self.stopping, self.thread, self.worker, self.saved_at = threading.Event(), None, None, 0.0

    # -- in the background --------------------------------------------------------------------------------------------------

    def step(self):
        """One look. Nothing is looked at unless a switch needs it."""
        if not self.a.store.ghost and (self.wherewas.on or self.saves.any_on):
            game = self.played.tick()
            if game:
                self.wherewas.look(game)
        else:
            self.played.now = None
        if self.clock() - self.saved_at >= EVERY:
            self.saved_at = self.clock()
            self.saves.tick()

    def start(self):
        self.thread = threading.Thread(target=self._run, name="replays", daemon=True)
        self.thread.start()

    def _run(self):
        self.saves.mend()
        while not self.stopping.wait(LOOK):
            try:
                self.step()
            except GhostModeError:
                pass
            except Exception:
                log.exception("replays: a look failed")
                self.stopping.wait(300)

    def stop(self):
        self.stopping.set()
        self.trailer.stop()
        for thread in (self.thread, self.worker, self.coach.thread):
            if thread:
                thread.join(5)

    def _began(self, game, last):
        """A game that wasn't played for a long time starts: offer once to say where they were."""
        a, kit = self.a, self.kit
        if not (self.wherewas.on and last and self.clock() - last > LONG_AGO and self.wherewas.rows(game["key"])):
            return
        if kit.quiet() or a.calls and a.calls.call or a.pending and time.time() < a.pending[1]:
            return
        question = f"Shall I say where you were in {game['name']}?"
        atdesk.ask(a, question, lambda: self.wherewas.answer(game["key"], game["name"]))
        self.tell(question)
        voice = kit.voice()
        if voice and not voice.quiet:
            voice.talk.expect(a.in_my_language(question))

    def _big(self, name):
        def yes():
            self.saves.set(key_of(name), name=name, big=True)
            return "Okay."
        return tools.offer(self.a, self.kit, f"The saves of {name} are over 500 MB. Shall I copy them anyway?", yes)

    def back_up(self, keys):
        """Copies the saves of these games now, on a thread, and says how it went."""
        if self.worker and self.worker.is_alive():
            raise CheddarError("I'm still copying.")

        def work():
            games, made, trouble = self.saves.games(), [], ""
            for key in keys:
                try:
                    if self.saves.copy(key, games.get(key)):
                        made.append(games[key]["name"])
                except GhostModeError:
                    return
                except (CheddarError, OSError) as error:
                    trouble = str(error) if isinstance(error, CheddarError) else "I couldn't copy some saves."
            if trouble:
                self.tell(trouble)
            elif not made:
                self.tell("Nothing has changed since the last copy.")
            else:
                self.tell(f"Copied the saves of {made[0]}." if len(made) == 1 else f"Copied the saves of {text.number(len(made))} games.")
        self.worker = threading.Thread(target=work, name="save copy", daemon=True)
        self.worker.start()


def add(a, kit):
    recording = a.tools.recording
    sight = ingame.Sight(steps.private(a.screens))
    a.tools.replays = Replays(a, kit, sight, recording.clips, lambda: recording.tool)
    return [a.tools.replays]


def forget(a):
    """The shelves are emptied with everything else. The videos and the copies of saves are files of the user's, so they stay."""
    replays = a.tools.replays
    if not replays:
        return
    replays.trailer.stop()
    replays.trailer.found, replays.trailer.stills, replays.trailer.made = [], {}, ""
    replays.played.now = None
    for state, empty in (("games played", {}), ("trailer", {}), ("save keeper", {}), ("where was i", False)):
        a.store.set_state(state, empty)


def _here(self):
    if self.tools.replays is None:
        raise CheddarError("I can't do that in this mode.")
    return self.tools.replays


def _named(replays, words, known):
    """The key of the game that these words mean, of {key: name}. None if none of them."""
    if key_of(words) in known:
        return key_of(words)
    name = pc.closest(words, list(known.values()), least=0.75)[0]
    return next((k for k, v in known.items() if v == name), None)


_THIS = r"(?:this|that|the|my)(?: last)? game|the game|it"


# -- a trailer ---------------------------------------------------------------------------------------------------------------------------

_TRAILER = r"(?:the |my )?trailer"


@early(rf"(?:make|cut|put together|create|edit)(?: me| us)? (?:(?:a|an|another|the|my) )?(?:(?P<n>{when.N})[ -](?P<unit>seconds?|secs?|minutes?) )?(?:(?:game|gameplay|gaming|highlights?|clips?) )?(?:trailer|montage|highlight reel)"
       r"(?: (?:from|of|with) (?:my |the )?(?:best )?(?:game )?(?:clips|moments))?(?: with (?:the |my )?music)?", claude=True)
def _trailer(self, voice, n=None, unit=None):
    replays = _here(self)
    self._known_voice(voice, "make a trailer from your clips")
    replays.trailer.make(when.count(n) * (60 if unit.startswith("min") else 1) if n else None)
    return "I'm on it."


@early(rf"(?:stop|cancel|quit)(?: making| cutting)? {_TRAILER}")
def _no_trailer(self, voice):
    replays = _here(self)
    self._may_change(voice)
    return "Okay, I stopped." if replays.trailer.stop_work() else "I'm not making a trailer."


@early(rf"how is {_TRAILER}(?: going| coming along| doing)?", rf"is {_TRAILER} (?:ready|done|finished)(?: yet)?", claude=True)
def _trailer_now(self, voice):
    trailer = _here(self).trailer
    if trailer.progress is not None:
        return f"{trailer.doing or 'Working on it.'} {trailer.progress} percent."
    if trailer.made:
        return "It's ready, next to your clips."
    return trailer.trouble or "I'm not making a trailer."


# -- coaching ------------------------------------------------------------------------------------------------------------------------------

_BOUT = r"(?:match|round|game|fight|run|clip)"


def _review(self, voice):
    replays = _here(self)
    self._need_owner(voice, "watch your clips with Claude")
    replays.coach.review()
    return "I'm watching it."


@early(rf"coach me(?: on (?:that|this|it|(?:my|the|that) (?:last )?{_BOUT}))?", r"(?:look at|watch|review|analy[sz]e|check) (?:my|the|that) last (?:match|round|game|fight|run)",
       rf"how could i have (?:done|played) (?:that |it )?better(?: (?:in|on) (?:that|the|my) (?:last )?{_BOUT})?")
def _coach(self, voice):
    return _review(self, voice)


@early(rf"(?:what|where) did i (?:do|go) wrong(?: there| in (?:that|the|my) (?:last )?{_BOUT}| last {_BOUT})?")
def _wrong(self, voice):
    """Said without any clip, it is about something else."""
    replays = self.tools.replays
    if not replays or not any(not r.get("bug") for r in replays.coach.clips.rows()):
        return None
    return _review(self, voice)


@early(r"what (?:do|am) i (?:keep|always|usually) (?:do|doing|getting) wrong(?: in (?P<game>.+))?", r"what mistakes (?:do i (?:keep making|keep doing|always make|usually make|make (?:the )?most)|am i (?:always )?making)(?: in (?P<game>.+))?",
       r"what (?:are|is) my (?:usual|common|biggest|worst) mistakes?(?: in (?P<game>.+))?", claude=True)
def _habit(self, voice, game=None):
    replays = self.tools.replays
    said = replays and replays.coach.again(as_said(self, game) if game else "")
    if not said:
        return None
    self._known_voice(voice, "talk about your games")
    return said


# -- where was I ---------------------------------------------------------------------------------------------------------------------------


@early(r"(?:remember|keep track of) where (?:i am|i was|i'm) in (?:my |the )?games", r"(?:turn|switch) on where was i", r"(?:turn|switch) where was i on")
def _where_on(self, voice):
    replays = _here(self)
    self._need_owner(voice, "take pictures of your games")
    replays.wherewas.switch(True)
    return "Okay."


@early(r"(?:stop|quit) (?:remembering|keeping track of) where (?:i am|i was|i'm) in (?:my |the )?games", r"(?:turn|switch) off where was i", r"(?:turn|switch) where was i off", claude=True)
def _where_off(self, voice):
    replays = _here(self)
    self._may_change(voice)
    replays.wherewas.switch(False)
    return "Okay, I don't take pictures of your games any more."


def _known(replays):
    """{key: name} of the games that I know of."""
    return {**{k: r["name"] for k, r in replays.played.history.items()}, **replays.wherewas.games()}


@early(r"where was i (?:in|on|at in) (?P<game>.+)", r"what was i (?:doing|up to) (?:in|on) (?P<game>.+)", r"where (?:did i (?:leave off|get to|stop)|had i got(?: to)?) (?:in|on) (?P<game>.+)", claude=True)
def _where_in(self, voice, game):
    replays = self.tools.replays
    if not replays:
        return None
    if re.fullmatch(_THIS, game):
        found = replays.played.meant()
    else:
        known = _known(replays)
        key = _named(replays, as_said(self, game), known)
        found = key and {"key": key, "name": known[key]}
    if not found:
        if re.match(rf"(?:the|a|an|my|our|your|his|her|their|this|that|bed|line|\d+|{'|'.join(daily.MONTHS)})\b", game):
            return None     # "where was I in the queue"
        name = as_said(self, game)
        return f"I haven't seen you play {name} yet." if replays.wherewas.on else f"I don't know. If {name} is a game, say: remember where I was in my games."
    self._known_voice(voice, "tell you about your games")
    return _answer(replays, found)


@early(r"where was i", r"what was i doing", claude=True)
def _where(self, voice):
    """Without a game it is about the step of a guide, or for Claude."""
    replays = self.tools.replays
    found = replays and replays.played.front_game()
    if not found or not replays.wherewas.rows(found["key"]):
        return None
    self._known_voice(voice, "tell you about your games")
    return _answer(replays, found)


def _answer(replays, game):
    said = replays.wherewas.answer(game["key"], game["name"])
    return said if replays.wherewas.on or replays.wherewas.rows(game["key"]) else f"{said} Say: remember where I was in my games."


@early(r"(?:(?:make|take|add|write) (?:a )?)?note for (?:this|the) game(?:\s*[:,.]| that)? (?P<words>.+)", claude=True)
def _game_note(self, voice, words, game=None):
    replays = _here(self)
    self._may_change(voice)
    found = replays.played.meant()
    if not found:
        return "Which game? Say: note for, the name of the game, a colon, and your note."
    replays.wherewas.note(found, as_said(self, words))
    return "Noted."


@early(r"(?:(?:make|take|add|write) (?:a )?)?note for (?P<game>[^:,]+?)\s*: (?P<words>.+)")
def _named_note(self, voice, game, words):
    replays = self.tools.replays
    if not replays:
        return None
    known = _known(replays)
    key = _named(replays, as_said(self, game), known)
    if not key:
        return None         # "note for tomorrow: buy milk"
    self._may_change(voice)
    replays.wherewas.note({"key": key, "name": known[key]}, as_said(self, words))
    return "Noted."


# -- saves ---------------------------------------------------------------------------------------------------------------------------------

_SAVES = r"(?:saves|save ?games?|save files?|saved games?|game saves?)"
_OLD = r"(?:last|latest|old|older|previous|game|current)"


def _which(replays, self, words, having=None):
    """(key, game) that is meant. `having(game)`: which ones it can be."""
    games = {k: g for k, g in replays.saves.games().items() if not having or having(g)}
    if words:
        key = _named(replays, as_said(self, words), {k: g["name"] for k, g in games.items()})
        if not key:
            raise CheddarError(f"I don't know the saves of {as_said(self, words)}. Choose the folder on my Tools page.")
        return key, games[key]
    meant = replays.played.meant()
    if meant and meant["key"] in games:
        return meant["key"], games[meant["key"]]
    if len(games) == 1:
        return next(iter(games.items()))
    if not games:
        raise CheddarError("I don't have any copies of saves yet. Say: back up my saves." if having else "I don't find any saves. Choose the folder on my Tools page.")
    names = sorted(g["name"] for g in games.values())[:3]
    raise CheddarError(f"Which game, {', '.join(names[:-1])} or {names[-1]}?")


@early(rf"(?:back ?up|save a copy of|copy|make a (?:backup|copy) of) (?:my|the|all(?: of)? my|all) (?:(?P<game>.+?) )??{_SAVES}(?: now)?",
       rf"(?:back ?up|save a copy of|copy) (?:my |the )?{_SAVES} (?:of|for) (?P<game>.+?)(?: now)?", claude=True)
def _back_up(self, voice, game=None):
    replays = _here(self)
    self._known_voice(voice, "copy your saves")
    if game:
        keys = [_which(replays, self, game)[0]]
    else:
        keys = [k for k, g in replays.saves.games().items() if g["folder"]]
        if not keys:
            raise CheddarError("I don't find any saves. Choose the folder on my Tools page.")
    replays.back_up(keys)
    return "I'm on it."


@early(rf"(?:always )?back ?up (?:all )?(?:my |the )?(?:(?P<game>.+?) )??{_SAVES} (?:from now on|automatically|by yourself|every time)", rf"always back ?up (?:all )?(?:my |the )?(?:(?P<game>.+?) )??{_SAVES}",
       r"keep my (?:(?P<game>.+?) )??saves safe", r"(?:turn|switch) on (?:the )?save (?:backups?|keeper)", r"(?:turn|switch) (?:the )?save (?:backups?|keeper) on")
def _saves_on(self, voice, game=None):
    replays = _here(self)
    self._need_owner(voice, "keep copies of your saves")
    if game:
        key, found = _which(replays, self, game)
        replays.saves.set(key, name=found["name"], on=True)
    else:
        replays.saves.set(all=True, games={k: {**g, "on": None} for k, g in replays.saves.settings["games"].items()})
    return "Okay."


@early(rf"(?:stop|quit) (?:backing up|copying) (?:all )?(?:my |the )?(?:(?P<game>.+?) )??{_SAVES}", r"(?:turn|switch) off (?:the )?save (?:backups?|keeper)", r"(?:turn|switch) (?:the )?save (?:backups?|keeper) off", claude=True)
def _saves_off(self, voice, game=None):
    replays = _here(self)
    self._may_change(voice)
    if game:
        key, found = _which(replays, self, game)
        replays.saves.set(key, name=found["name"], on=False)
    else:
        replays.saves.set(all=False, games={k: {**g, "on": None} for k, g in replays.saves.settings["games"].items()})
    return "Okay."


def _pick(replays, game, words):
    """The copy that somebody means by "yesterday", "an hour ago" or nothing at all."""
    copies = replays.saves.copies(game["name"])
    if words:
        now = datetime.fromtimestamp(replays.clock())
        moment, span = when.past_moment(words, now), when.past(words, now)
        if moment:
            copies = [c for c in copies if c[0] <= moment.timestamp() + 60]
        elif span:
            copies = [c for c in copies if span[0].timestamp() <= c[0] < span[1].timestamp()]
        else:
            raise CheddarError("I don't know which day you mean.")
        if not copies:
            raise CheddarError(f"I have no copy of {game['name']} from then.")
        return copies[0]
    folder = game["folder"]
    now = fingerprint(files_in(folder)) if folder and folder.is_dir() else ""
    found = next((c for c in copies if mark_of(c[1]) != now), None)      # the last one that differs from what is there
    if not found:
        raise CheddarError(f"My copies of {game['name']} are the same as what you have now.")
    return found


@early(rf"(?:bring back|restore|get back|recover|load) (?:my |the )?(?:(?:{_OLD}) )?(?:(?P<game>.+?) )??(?:save|saves|save ?game|saved game|save file)(?: (?:from|of) (?P<day>.+))?")
def _bring_back(self, voice, game=None, day=None):
    replays = _here(self)
    self._need_owner(voice, "change your saves")
    game = None if game and re.fullmatch(rf"{_OLD}|{_THIS}", game) else game
    if game and re.fullmatch(r"(?:yesterday|today|this morning|last night)(?:'s)?", game):
        game, day = None, game.removesuffix("'s")
    key, found = _which(replays, self, game, lambda g: replays.saves.copies(g["name"]))
    at, copy = _pick(replays, found, day)
    if replays.saves.is_running(key, found):
        raise CheddarError(f"Close {found['name']} first.")

    def yes():
        replays.saves.restore(key, copy)
        return "It's back."
    return ask(self, f"Bring back the save of {found['name']} from {said_when(at, replays.clock())}? The one now is kept.", yes, "Okay, I left it.")


@early(r"(?:what|which) (?:saves|save (?:backups?|copies)) (?:do (?:you|i) have|are there|have you (?:got|kept))", r"(?:show|list)(?: me)? (?:my |the )?save (?:backups?|copies)", claude=True)
def _copies(self, voice):
    replays = _here(self)
    self._known_voice(voice, "tell you about your saves")
    found = [(g["name"], copies) for g in replays.saves.games().values() if (copies := replays.saves.copies(g["name"]))]
    if not found:
        return "I don't have any copies of saves yet."
    replays.kit.show("tools#saves")
    name, copies = max(found, key=lambda f: f[1][0][0])
    games = text.pluralize(len(found), "game")
    return Reply(f"I have copies for {games}. The newest is {name}, from {said_when(copies[0][0], replays.clock())}.")


ROUTES[:0] = EARLY
