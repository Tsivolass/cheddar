"""What you can say to Cheddar. Typed, spoken and web-page commands all come through `handle`.

Anything recognisable is answered here, offline and free. Only what is left over
goes to Claude. An answer is short, and only a guess says that it is one ("I think").
"""

import datetime
import difflib
import logging
import re
import threading
import time
from collections import Counter
from dataclasses import dataclass

from . import CheddarError, __version__, actions, calls, greek, inventory, leaked, pc, text, tools, when
from .abilities import listing
from .detect import FURNITURE, NAMES, iou
from .store import GhostModeError, in_view
from .text import STRONG

DUST_DAYS = 14
log = logging.getLogger("cheddar")

# Words that are things in their own right: "phone charger" does not answer "where is my phone".
THINGS = {text.tokens(name)[-1] for name in NAMES.values() if text.tokens(name)}
# "find ..." and "teach ..." start plenty of sentences that are not about objects in the room.
GENERAL = re.compile(r"^(?:out\b|me (?!my |the ))|\b(?:for|to|about|online|near me|best|cheapest|nearest|latest)\b"
                     r"|\b(?:recipe|weather|news|price|flight|hotel|restaurant|address|meaning)s?\b")
SURFACE = re.compile(r"\b(?:desk|table|bed|shelf|floor|chair|couch|sofa|nightstand|windowsill)$")
PAIRS = re.compile(r"\b(?:keys|glasses|sunglasses|scissors|headphones|earphones|earbuds|pliers|jeans|trousers|pants|shorts|clothes)$")
NOT_OBJECTS = re.compile(r"^(?:me|to|how|about|that)\b|\b(?:fav?ou?rite|voice|name|idea|problem|fault|opinion|point|turn|birthday|"
                         r"mum|mom|dad|mother|father|brother|sister|friend|boyfriend|girlfriend|wife|husband|son|daughter|"
                         r"boss|room|house|flat|job)\b(?!')|\b(?:list|calendar|with me)$|^\d+ (?:and|plus|to)\b")

# "Tsiv's mod is a vape" files it, "the mug is a mess" says something about it.
NOT_A_KIND = re.compile(r"^(?:bit|little|lot|mess|gift|present|joke|must|pain|disaster|nightmare|shame|pity|good|bad|great|nice)\b|\bones?$")

GHOST_BLOCKED = "Ghost mode is on, so I'm not watching or recording anything. Say ghost mode off when you want me back."
NO_CAMERA = "I don't have a working camera right now, so I can't look."

HELP = f"Ask me where something is, or tell me what's in a drawer. Here is everything I can do.\n\n{listing()}"


@dataclass
class Reply:
    text: str
    snapshot: str = None   # file name of a picture that backs the answer up
    quit: bool = False
    silent: bool = False   # to read, not to hear
    private: bool = False  # has words in it that stay on this computer, so Claude doesn't translate it

    @property
    def spoken(self):
        return "" if self.silent else self.text.split("\n", 1)[0]


NOT_FOR_ME = "(not for me)"      # what Claude answers if a sentence in a conversation was meant for somebody else


ABOUT_WHO = 180     # seconds in which "that's Tsiv" is about the person in the picture
PERHAPS = 0.3       # a voice that is so much like one I know may be theirs: it gets no rights, but I don't treat it as a stranger's


@dataclass
class Voice:
    """Who seems to be speaking. None instead of a Voice means the words were typed."""
    embedding: object
    name: str = ""
    tier: str = ""  # "", trusted or bypass
    pressed: bool = False  # said after pressing the button on the page, so at one of the owner's devices
    talk: object = None  # the Conversation it was said in
    follows: bool = False  # said without my name, right after I answered
    near: float = 0.0  # how alike the closest voice I know is, also if it isn't enough to say who it is


ROUTES = []
YES = r"(?:yes|yeah|yep|yup|sure|(?:yes,? )?i(?:'m| am) sure|confirm|do it|yes,? (?:do it|please|go ahead)|go ahead|okay|ok)"
LONG = 2000          # an answer with more letters is a list to look at, of which only the first line is translated
PATIENCE = 3.5       # seconds to wait for an action before answering that it is on its way
CLAUDE = object()    # stands for the voice when Claude asks for something


def route(*patterns):
    def register(function):
        ROUTES.extend((re.compile(p), function) for p in patterns)
        return function
    return register


def normalise(said):
    t = text.clean_speech(said).lower().strip(" .,!?")
    t = re.sub(r"^(?:(?:hey|okay|ok|um|uh|so|please|and|well|alright|right|cheddar|jarvis)[, ]+)+(?=\w)", "", t)
    t = re.sub(r"^(?:can|could|would|will) you (?:please )?(?=\w+)", "", t)
    t = re.sub(r"^(?:please |tell me |do you know |i want to know |i need to know |i don't know |i wonder |(?:do you have )?any idea |do you remember (?=where|when|who|what))+", "", t)
    t = re.sub(r"[, ]+(?:please|cheddar|thanks|thank you|now|right now)$", "", t)
    for short, full in (("thats", "that's"), ("theres", "there's"), ("isnt", "isn't"), ("cant", "can't"), ("dont", "don't"),
                        ("havent", "haven't"), ("whats", "what's"), ("wheres", "where's"), ("whos", "who's"), ("im", "i'm"), ("ive", "i've")):
        t = re.sub(rf"\b{short}\b", full, t)
    t = re.sub(r"\b(what|where|who|that|it|there|when)'s\b", r"\1 is", t)
    return re.sub(r"\s+", " ", t).strip(" .,!?")


def introduced(words):
    """'my dad, he's bypass' -> 'dad'; 'tsiv tsiv is trusted with access' -> 'tsiv'"""
    name = re.split(r"[,.]|\band\b|\bi(?:'m| am)?\b|\b(?:he|she|they|is|has|with|bypass|trusted)\b", words, maxsplit=1)[0]
    name = re.sub(r"^(?:my|the)\s+", "", name.strip())
    parts = re.sub(r"'s\b", "", name).split()  # "Maria's bypass"
    if len(parts) % 2 == 0 and parts[:len(parts) // 2] == parts[len(parts) // 2:]:
        parts = parts[:len(parts) // 2]  # speech recognition drops the comma in "this is Ana, Ana is trusted"
    return " ".join(parts[:3])


def several(name, places):
    """'I can see 5 cups: 2 on the desk, one by the bed, one by the sink and one more.'"""
    counts = list(Counter(places).items())
    if len(counts) == 1:
        return f"I can see {text.pluralize(len(places), name)}, {'both' if len(places) == 2 else 'all'} {places[0]}."
    listed = [f"{n if n > 1 else 'one'} {place}" for place, n in counts[:3]]
    rest = sum(n for _, n in counts[3:])
    if rest:
        listed.append(f"{rest if rest > 1 else 'one'} more")
    return f"I can see {text.pluralize(len(places), name)}: {text.join(listed)}."


def split_place(name):
    """'keys on the desk' -> ('keys', 'desk'); 'keys' -> ('keys', None)"""
    match = re.fullmatch(r"(.+?) (?:in|on|from|inside|by|under|behind|next to|near|at) (?:the|my|your) (.+)", name)
    return match.groups() if match else (name, None)


def your(name):
    """'keys' -> 'your keys', but "Tsiv's mod" stays as it is."""
    owner = re.match(r"(\w+)'s?\s", name)
    if owner and owner[1].lower() not in text.FAMILY:
        return text.capitalize(name)
    return name if re.match(r"(?:my|your|the)\s|[A-Z]\w*'s?\s", name) else f"your {name}"


# In "Tsiv is bypass for 3 hours". A question is about somebody else.
_WHO = r"(?P<name>(?!(?:what|who|which|whose|where|when|why|how|it|this|that|he|she|they|there|i|you|my|the|let|everyone|everybody|anyone|nobody)\b)[^\W\d]+(?: (?!(?:is|isn|has|gets|also|can|counts?|does|doesn|no|not|now)\b)[^\W\d]+)?)"
_FOR = (rf"(?:,? (?:only |just )?(?:for )?(?:the next )?(?P<span>{when.SPAN}|today|the day|tonight|the night)"
        rf"|,? (?:only |just )?until (?P<till>{when.ONE_DAY}|(?:(?P<day>tomorrow) (?:at )?)?{when.CLOCK}(?: (?P<late>tomorrow))?))?")


class Assistant:
    def __init__(self, store, house=None, brain=None, room="bedroom"):
        from . import daily     # it adds to ROUTES, and needs this module for that
        from . import atdesk, athome        # these go before it
        tools.load()                        # and these before those
        self.daily, self.atdesk, self.athome = daily, atdesk, athome
        self.store, self.house, self.brain, self.room = store, house, brain, room
        self._said = ""
        self.friends = None  # set by the program: the link to other people's Cheddars
        self.pending = None  # a question we asked and are waiting on: (kind, expires, data)
        self._who_is_there = 0.0    # when it was last about who is in the picture
        self._asked_who = 0.0       # when I last said that I don't know their voice
        self.on_forget = []  # called when something is deleted
        self.routines = None # set by the program: timers, reminders and rules
        self.updates = None  # set by the program: new versions of me
        self.calls = None    # set by the program: calls with friends
        self.hands = None    # set by the program: what does things, such as opening programs
        self.agenda = self.outings = self.habits = self.scenes = self.gaming = None     # set by the program too
        self.writer = self.dictation = self.desk = self.screens = self.waiting = self.unity = self.jobs = None      # what happens on this computer
        self.papers = self.lending = self.rewind = self.coach = self.scans = None
        self.tools = tools.Tools()
        self.show = lambda page: None       # opens one of my pages on this computer's screen
        self.announce = lambda words: None  # says something that nobody asked for just now
        self._talking = threading.local()  # .stranger: is the voice of this thread's sentence unknown?

    # -- entry point --------------------------------------------------------------------

    def handle(self, said, voice=None):
        """Answer one sentence. Never raises."""
        said = re.sub(r"[\x00-\x1f\ud800-\udfff]", " ", said or "")
        self._talking.voice = voice
        self._talking.stranger = voice is not None and not voice.tier and getattr(voice, "near", 0) < PERHAPS and bool(self.store.people())
        before = getattr(self.brain, "turns", None)
        try:
            self._said = said
            typed = self.atdesk.typing(self, said, voice)       # before translating, since a message stays in its language
            if typed:
                return typed
            meant = self._in_english(said)
            reply = self._dispatch(meant or said, voice)
            reply.text = self.daily.MANNERS.get(self.style, {}).get(reply.text, reply.text)
            if meant and not greek.is_greek(reply.text):
                first, *rest = reply.text.split("\n", 1) if len(reply.text) > LONG else [reply.text]     # the list of all features stays as it is on the page
                reply.text = "\n".join([greek.to_greek(first, None if reply.private else self.brain, self._all_names()), *rest])
            self._keep_in_mind(said, reply, before)
            if self._stranger:  # who is or was here is nobody else's business
                reply.text = self._without_names(reply.text)
            return reply
        except GhostModeError:
            return Reply(GHOST_BLOCKED)
        except CheddarError as error:
            return Reply(str(error))
        except Exception as error:  # last resort: a sentence, never a traceback
            import logging
            logging.getLogger("cheddar").exception("command failed: %r", said)
            return Reply(f"Something went wrong inside me while doing that ({type(error).__name__}).")

    def _keep_in_mind(self, said, reply, before):
        """What I answered without Claude, so that "and tomorrow?" or "no, the other one" makes sense to Claude too."""
        turns = getattr(self.brain, "turns", None)
        if turns is None or self.store.ghost or self._stranger or reply.private or not reply.text or leaked.hidden(said) != said or turns is not before:
            return          # `before` is another list if Claude answered, or if everything was just forgotten
        self.brain.turns = [*turns[-7:], (time.time(), said[:300], reply.text[:300])]

    def _in_english(self, said):
        """What a Greek sentence means, or None if it isn't one."""
        if self.store.get_state("language", "en") != "el":
            return None
        if not greek.is_greek(said) and self.means_something(said):
            return None
        try:
            return greek.to_english(said, self.brain, self._all_names(), [f["name"] for f in self.friends.link.friends()] if self.friends else ())
        except CheddarError as error:
            log.info("no translation: %s", error)
            return None

    def _all_names(self):
        friends = [f["name"] for f in self.friends.link.friends()] if self.friends else []
        return {*friends, *(text.capitalize(n) for n in self.store.faces()), *(r["name"] for r in self.store.objects()[:60])}

    def in_my_language(self, words):
        """Something that I say by myself, in the language that was chosen."""
        return greek.to_greek(words, self.brain, self._all_names()) if not words.isdigit() and self.store.get_state("language", "en") == "el" and not greek.is_greek(words) else words

    @property
    def style(self):
        return self.store.get_state("style", "butler")

    @property
    def _stranger(self):
        return getattr(self._talking, "stranger", False)

    def _without_names(self, words):
        """The same, with "someone" for everybody whose face I know. "Maria's mug" is a thing, so that stays."""
        for name in self.store.faces():
            words = re.sub(rf"\b{re.escape(name)}\b(?!'s)", "someone", words, flags=re.IGNORECASE)
        return re.sub(r"(^|[.!?] )someone\b", r"\1Someone", words, flags=re.MULTILINE)

    def _dispatch(self, said, voice):
        t = normalise(said or "")
        if not t:
            return Reply("I didn't catch that.")
        said_on_call = self.calls and self.calls.handle(t, voice)
        if said_on_call:
            return Reply(said_on_call, silent=said_on_call == calls.ON_THE_LINE)
        if self.tools.sleep and self.tools.sleep.on and self.is_owner(voice):
            self.tools.sleep.heard(t)       # "good night" and "I'm up" count for the sleep log, whatever answers them
        rang = self.routines and self.routines.heard()
        if rang and re.fullmatch(r"(?:okay|ok|stop|enough|cancel|quiet|silence|shut up|thanks|thank you|i(?:'m| am) (?:up|awake)|yes|got it|turn (?:it|the alarm|the timer) off|turn off the (?:alarm|timer)|stop (?:it|the (?:alarm|timer)))", t):
            return Reply("Okay.")
        snooze = rang and re.fullmatch(rf"(?:snooze|(?:give me )?(?:{when.N}) more minutes|later)(?: for)?(?: (?P<span>{when.SPAN}))?", t)
        if snooze:
            found = re.search(rf"({when.N}) more minutes", t)
            seconds = when.span(snooze["span"]) if snooze["span"] else 60 * when.count(found[1]) if found else 540
            self.routines.add("alarm", {"kind": "once", "at": time.time() + seconds}, [{"say": "Time to get up."}], "snooze")
            return Reply(f"I'll be back in {self.routines.left(seconds)}.")
        if self.hands and self.hands.counting and re.fullmatch(r"(?:no,? )?(?:cancel|stop|abort|wait|no|don't)(?: (?:it|that|cheddar))?", t):
            return self._act([{"do": "power", "way": "cancel"}], voice, said)   # anybody may
        answer = self._answer_pending(t, voice)
        if answer:
            return answer
        shown = self.tools.showing and self.tools.showing.first(t, voice)      # what was shown once has the name that the user gave it
        if shown:
            return shown if isinstance(shown, Reply) else Reply(shown)
        going = self.tools.going and self.tools.going.first(said, t, voice)     # "when I'm going to the studio" needs no camera there
        if going:
            return going
        at_home = self.tools.household and self.tools.household.first(t, voice)       # "the passport is in my bag" while packing isn't a drawer
        if at_home:
            return at_home
        if self.routines:
            rules = self.routines.phrase(t)
            if rules:
                return self._call(rules, t, voice)
            made = self.routines.understand(t)
            if made:
                return Reply(self._later(made, voice))
        listed = inventory.parse(said, [s["name"] for s in self.store.stashes()])
        if listed and not (re.search(r"\bmy\b", t) and NOT_OBJECTS.search(listed[1])):  # "my dad is in the garden"
            self._may_change(voice)
            return self._remember_stash(*listed, state=inventory.is_state(said))
        for pattern, function in ROUTES:
            match = pattern.fullmatch(t)
            if match:
                reply = function(self, voice, **match.groupdict())
                if reply is not None:  # None means "not for me after all"
                    return reply if isinstance(reply, Reply) else Reply(reply)
        wanted = self.hands and actions.understand(t, self.hands.places())
        if wanted:
            return self._act(wanted, voice, said)
        return self.tools.going and self.tools.going.cut_off(said, t) or self._ask_claude(said, voice)

    # -- things to do later or whenever something happens ------------------------------------------------------------------

    def _call(self, rules, t, voice):
        """Somebody said the words that a rule waits for."""
        if any("repeat" in s or "desk" in s or "act" in s and actions.risky(s["act"]) for r in rules for s in r["steps"]):
            self._need_owner(voice, "do that")
        steps = [s for r in rules for s in r["steps"]]
        if all(set(s) == {"say"} for s in steps):       # that is the answer
            return Reply(" ".join(dict.fromkeys(s["say"] for s in steps)))
        threading.Thread(target=self.routines.perform, args=(steps, False, all(r.get("trusted") for r in rules)), name="routine", daemon=True).start()
        return Reply(f"{text.capitalize(t)}." if re.match(r"good (?:night|morning|evening)", t) else "On it.")

    def _later(self, made, voice):
        """Keep a rule, a timer or a reminder."""
        if made["sort"] not in ("timer", "alarm", "reminder"):
            self._may_change(voice)
            if any("repeat" in s or "desk" in s or "act" in s and actions.risky(s["act"]) for s in made["steps"]):
                self._need_owner(voice, "plan that")
        return self.routines.confirm(self.routines.add(**{"trigger" if k == "when" else k: v for k, v in made.items()}, trusted=self.is_owner(voice)))

    def route_of(self, t):
        """The name of what answers this sentence without Claude, or None."""
        return next((f.__name__ for pattern, f in ROUTES if pattern.fullmatch(normalise(t))), None)

    def means_something(self, words):
        """Would I already understand these words as something else?"""
        t, route = normalise(words), self.route_of(words)
        if route in ("_hello", "_good_night"):
            return False  # a greeting, which a rule may well have more to say to
        if route == "_that_is_them" and time.time() - self._who_is_there > ABOUT_WHO:
            return False  # "that's great"
        return bool(route or inventory.parse(t, words) or actions.understand(t, self.hands.places() if self.hands else {}))

    # -- doing things: programs, music, the TV, lights, power ----------------------------------------------------

    def bypassed(self):
        """{name: until when, or 0} of the people who count as my owner too. Only the owner puts somebody here."""
        return {n: until for n, until in self.store.get_state("bypass", {}).items() if not until or until > time.time()}

    def set_bypass(self, name, on, until=0):
        with self.store.lock:
            row = {n: u for n, u in self.bypassed().items() if n != name.lower()}
            self.store.set_state("bypass", {**row, name.lower(): until} if on else row)

    def is_the_owner(self, voice):
        """The owner themselves, and nobody who only counts as one."""
        if voice is None or voice.pressed:
            return True
        owner = self.store.get_state("owner", "")
        if not owner:
            return False
        return self._sees(owner) or self._by_voice(voice) and text.same_exact(voice.name, owner)

    def is_owner(self, voice):
        """Is it certain enough that the owner is asking, or somebody who counts as one? Typed is: that is somebody at one of their own devices."""
        if self.is_the_owner(voice) or self._by_voice(voice):
            return True
        return any(self._sees(name) for name in self.bypassed())

    def _sees(self, name):
        """Is that face here, and nothing speaks against it? A photo of the owner doesn't have the owner's phone with it."""
        return bool(self.house and self.house.seen_lately(name)) and not (self.tools.whereabouts and self.tools.whereabouts.doubt(name))

    def _by_voice(self, voice):
        return voice.tier == "bypass" and bool(self.store.get_state("voice_is_enough", False))

    def _need_the_owner(self, voice, what):
        if self.is_the_owner(voice):
            return
        owner = self.store.get_state("owner", "")
        if owner:
            raise CheddarError(f"Only {text.capitalize(owner)} can {what}, and I have to see their face for that. Or type it.")
        raise CheddarError("I don't know whose face my owner's is yet. You can tell me on the Settings page, under People I know.")

    def _need_owner(self, voice, what):
        if self.is_owner(voice):
            return
        owner = self.store.get_state("owner", "")
        others = [text.capitalize(n) for n in self.bypassed() if n != owner]
        if owner and others:
            names = " or ".join([text.capitalize(owner), *others])
            raise CheddarError(f"I only {what} for {names}, and I don't see any of them right now. Look at a camera and say it again, or type it.")
        if not owner:
            raise CheddarError(f"I only {what} for my owner, and I don't know whose face that is yet. You can tell me on the Settings page, under "
                               "People I know. Or type it.")
        raise CheddarError(f"I only {what} for {text.capitalize(owner)}, and I don't see {text.capitalize(owner)}'s face right now. "
                           "Look at a camera and say it again, or type it.")

    def _act(self, wanted, voice, said, sure=False):
        """Do these actions, after a question if one of them is risky."""
        risky = [a for a in wanted if actions.risky(a)]
        if risky:
            what = text.join(self.hands.describe(a) for a in risky)
            if not sure:
                self._need_owner(voice, what)
                self.pending = ("do", time.time() + 30, (wanted, said))
                return Reply(f"{text.capitalize(what)}? Say yes and I will.")
        reply = self._perform(wanted, self.is_owner(voice), said, voice)
        if self.habits and not self._stranger:
            self.habits.did(wanted)
            habit = None if self.pending else self.habits.offer(wanted)
            if habit:
                self.pending = ("habit", time.time() + 45, habit)
                reply.text = f"{reply.text} {self.daily.habit_words(self, *habit)}"
        return reply

    def _perform(self, wanted, trusted, said="", voice=None):
        """Do them on another thread, so that a slow one (a TV that starts) doesn't hold up the conversation."""
        finished, lock, late, out = threading.Event(), threading.Lock(), [], []

        def work():
            try:
                words = self.hands.do_all(wanted, trusted)
            except actions.NotFound as error:
                words = error
            except CheddarError as error:
                words = str(error)
            except Exception as error:
                import logging
                logging.getLogger("cheddar").exception("an action failed")
                words = f"Something went wrong inside me while doing that ({type(error).__name__})."
            with lock:
                out.append(words)
                finished.set()
                if late:
                    self.announce(str(words))
        threading.Thread(target=work, name="hands", daemon=True).start()
        finished.wait(PATIENCE)
        with lock:
            if not out:
                late.append(True)
                return Reply(self._on_my_way(wanted))
        if isinstance(out[0], actions.NotFound):
            if self.brain and voice is not CLAUDE and len(wanted[0].get("what", "").split()) > 2:
                return self._ask_claude(said, voice)   # "open the thing I use for drawing"
            return Reply(str(out[0]))
        return Reply(out[0])

    def _on_my_way(self, wanted):
        if any(a["do"] == "power" and a["way"] == "on" for a in wanted) or any(a.get("on") == "tv" for a in wanted):
            return "On it. Give it a moment to start."
        return "On it."

    def _answer_pending(self, t, voice):
        if not self.pending:
            return None
        kind, expires, data = self.pending
        if time.time() > expires:
            self.pending = None
            return None
        if kind == "forget everything":
            if re.fullmatch(r"(?:yes|yeah|yep|(?:yes,? )?i(?:'m| am) sure|confirm|do it|go ahead|"
                            r"(?:yes,? )?(?:forget|delete|erase|wipe) (?:everything|it all)(?: you know)?)", t):
                if voice is not None and voice.embedding is None:
                    self.pending = (kind, time.time() + 30, data)
                    return Reply("That was too short for me to know your voice. Say: yes, forget everything you know.")
                self.pending = None
                self._need_bypass(voice, "erase my memory")
                if self.friends:
                    self.friends.forget()
                (self.house or self.store).forget_everything()
                if self.friends:
                    self.friends.link.forget_asked()
                tools.forget(self)
                self._forgotten()
                return Reply("Done. I've forgotten everything I saw, everything you told me, every picture and every face. "
                             "I still know the voices of people you introduced.")
            self.pending = None
            return Reply("Okay, I haven't deleted anything.") if re.fullmatch(r"(?:no|nope|cancel|stop|never mind)", t) else None
        if kind == "do":
            wanted, said = data
            if re.fullmatch(rf"{YES}(?: (?:turn it off|restart it|close it))?", t):
                self.pending = None
                return self._act(wanted, voice, said, sure=True)
            if re.match(r"(?:no|nope|never|don't|do not|stop|cancel|wait)\b", t):
                self.pending = None
                return Reply("Okay, I won't.")
            return None
        if kind == "ask":
            words = self.atdesk.answered(self, data, t)
            return words if words is None or isinstance(words, Reply) else Reply(words)
        if kind in ("buy", "habit"):
            words = self.daily.answer(self, kind, data, t)
            return words and Reply(words)
        if kind == "face" and re.match(r"(?:no|nope|never|don't|do not|stop|cancel)\b", t):
            self.pending = None  # whatever else is said, it isn't a yes
            rest = re.sub(r"^(?:no|nope)\b[ ,]*(?:(?:thanks|thank you)\b[ ,]*)?", "", t)
            if not rest or re.fullmatch(r"(?:please |i )?(?:never|don't|do not|stop|cancel)(?: mind| want .*| (?:do(?:ing)? )?(?:it|that|this)"
                                        r"| (?:remember|learn|sav)(?:e|ing)?(?: (?:it|that|this|me|her|him|them|.*face.*))?)?", rest):
                return Reply(f"Okay, I won't remember {text.capitalize(data[0])}'s face.")
            if rest != t:
                return self._dispatch(rest, voice)  # "no, where are my keys"
        if kind == "enroll" and voice is not None:
            name, tier, approver = data
            if approver and voice.name == approver:
                return None  # still the person who vouched, not the newcomer
            if not re.search(r"\b(?:my voice|remember me)\b", t):
                return None  # anyone, or the television, could be talking: the newcomer has to say so
            self.pending = None
            return self._save_voice(name, tier, voice)
        return None

    # -- who may do what ------------------------------------------------------------------

    def _need_bypass(self, voice, what):
        """Typed commands are trusted: whoever is at the keyboard could open the database anyway."""
        if voice is None or voice.tier == "bypass":
            return
        if not any(tier == "bypass" for _, tier, _ in self.store.people()):
            self._asked_who = time.time()
            who = self._my_owner()
            raise CheddarError(f"I only {what} for a voice I know, and I don't know {f'yours yet, {text.capitalize(who)}' if who else 'any yet'}. "
                               + ("Say: this is my voice." if who else "Say, for example: this is Ana, bypass."))
        if voice.embedding is None:
            raise CheddarError(f"I can only {what} for someone with bypass, and that was too short for me to know your voice. "
                               "Say it as a longer sentence.")
        raise CheddarError(f"I can only {what} for someone with bypass, and I didn't recognise your voice as that.")

    def _may_change(self, voice):
        """Once somebody is enrolled, strangers can ask but not edit."""
        if voice is None or voice.tier or not self.store.people():
            return
        raise CheddarError("I don't recognise your voice, so I'll answer questions but I won't change anything.")

    def _forgotten(self):
        """Recent conversation can repeat what was just deleted."""
        if self.brain:
            self.brain.forget()
        for forget in self.on_forget:
            forget()

    # -- simple ones ------------------------------------------------------------------------

    @route(r"quit|exit|bye|goodbye|shut ?down|turn off")
    def _quit(self, voice):
        self._need_bypass(voice, "shut down")
        return Reply("Bye.", quit=True)

    @route(r"(?:hello|hi|hey|good (?:morning|afternoon|evening))(?: there)?")
    def _hello(self, voice):
        return "Hello. Ask me where something is."

    @route(r"good ?night(?: cheddar)?|(?:i(?:'m| am)|we(?:'re| are)) going to (?:bed|sleep)")
    def _good_night(self, voice):
        return "Good night."   # there is usually a rule for these words, and that goes first

    @route(r"thanks|thank you|cheers|never mind|nothing|no|forget(?: about)? (?:it|that)")
    def _thanks(self, voice):
        return "Okay."

    @route(r"what time is it|what is the time", r"what (?:day|date) is it(?: today)?|what is the date(?: today)?")
    def _time(self, voice):
        from datetime import datetime
        now = datetime.now()
        return f"It's {text.clock(now)} on {now.strftime('%A')} {now.day} {now.strftime('%B')}."

    @route(r"status|are you (?:there|ok|okay|working|awake|on|watching|recording)|how are you(?: doing)?")
    def _status(self, voice):
        if self.store.ghost:
            return GHOST_BLOCKED
        parts = []
        if not self.house:
            parts.append("I'm running without a camera.")
        elif not self.house.watchers:
            parts.append(NO_CAMERA)
        for w in self.house.watchers if self.house else ():
            camera = f"The {w.name} camera" if len(self.house.watchers) > 1 else "My camera"
            state = w.camera_status()
            parts.append(f"{camera} is working." if state == "working" else f"{camera} isn't working: {state.rstrip('.')}.")
            if state == "working" and w.dark:
                parts.append("It's too dark for me to see much, though.")
            if w.problem:
                parts.append(f"I'm having trouble recognising things ({w.problem}).")
        count = len([r for r in self.store.objects() if r["name"] not in FURNITURE])
        parts.append(f"I'm keeping track of {text.pluralize(count, 'thing')}.")
        if self.brain:
            parts.append(f"Claude has cost about {self.store.spend():.2f} dollars this month.")
        return " ".join(parts)

    @route(r"(?:(?:please|can you|go(?: and)?|restart and|you should) )*(?:up ?dat(?:e|es|ed|ing)|upgrade)(?: (?:your ?self|it ?self|cheddar|your (?:software|program|app)))?(?: (?:to|with) (?:the )?(?:(?:new|latest|last|next)\w*(?: (?:version|update|one|release))?|(?:version )?[\d. ]+(?:point [\d. ]+)*))?(?: now)?",
           r"(?:go (?:and )?)?(?:install|get|download|do|run|start|load|fetch|apply)(?: and install)? (?:the |your |that |a )?(?:new(?:est)? |latest |last )?(?:update|version|release)s?(?: (?:of (?:yourself|cheddar)|now|for yourself))?",
           r"(?:check|look) for (?:new |an )?updates? and (?:install|get|download|do) (?:it|them)")
    def _update(self, voice):
        if self.updates is None:
            return "I can't update myself in this mode."
        self._need_owner(voice, "update myself")
        return self.updates.go()

    @route(r"(?:(?:turn |switch )?(?P<state>on|off) (?:the )?(?:conversations?(?: mode)?|follow[ -]?ups?)|(?:turn |switch )?(?:the )?(?:conversations?(?: mode)?|follow[ -]?ups?) (?P<state2>on|off))",
           r"(?P<no>(?:only (?:listen|answer)|don't (?:listen|answer)|stop listening)(?: to me)? (?:when|unless|until|after|without) (?:i (?:say|call|said|tell)|you (?:answer|talk)|hey|your name|my).*)")
    def _conversing(self, voice, state=None, state2=None, no=None):
        self._may_change(voice)
        on = not no and (state or state2) == "on"
        self.store.set_state("conversation", on)
        return "Okay. After I answer, you can go on without saying hey Cheddar." if on else "Okay. From now on, say hey Cheddar every time."

    @route(r"(?:(?:you may|you can|don't|do not|stop) (?:let claude )?(?:look|looking) at my (?:windows?|screen)|(?P<on>on|off) (?:claude )?(?:window|screen) pictures)")
    def _may_look(self, voice, on=None):
        """Whether Claude gets a picture of the window in front."""
        self._need_owner(voice, "change that")
        allowed = on == "on" if on else normalise(self._said).startswith("you ")
        self.store.set_state("claude window", allowed)
        return "Okay. When you ask about it, Claude gets a picture of the window in front, and never of a private one." if allowed else "Okay, Claude gets no pictures of your windows."

    @route(r"(?:are you up to date|(?:is there|are there|do you have) (?:an?y? )?(?:new )?(?:updates?|versions?)(?: (?:for you|of you|available|out))?|(?:check|look) for (?:new )?(?:updates?|versions?)|(?:what|which) version are you(?: on)?|what(?:'s| is) your version)")
    def _version(self, voice):
        if self.updates is None:
            return f"I'm version {__version__}."
        found = self.updates.look()
        if self.updates.problem:
            return f"I'm version {__version__}. {self.updates.problem}"
        return f"I'm version {__version__}, and version {found['version']} is out. Say update yourself to get it." if found else f"I'm version {__version__}, the newest."

    @route(r"how much (?:have you cost|did you cost|have you spent|are you costing)(?: me)?(?: this month)?")
    def _cost(self, voice):
        return f"About {self.store.spend():.2f} dollars this month."

    # -- timers, reminders and rules --------------------------------------------------------------------------------------

    @route(r"(?:how (?:long|much time)|how much longer)(?: is| do i have| have i got)?(?: left)?(?: is)?(?: left)?(?: (?:on|for|of) (?:the|my) (?P<name>.*?) ?(?P<sort>timer|alarm))?",
           r"(?:what|which|do i have any|have i got any|list|show)(?: are)?(?: (?:my|the|all my))? ?(?P<sort>timer|alarm|reminder)s?(?: (?:do i have|have i got|are (?:there|set|running)))?")
    def _whats_set(self, voice, name="", sort="timer"):
        if not self.routines:
            return None
        rows = sorted(self.routines.find(name or "", (sort or "timer",)), key=lambda r: r["when"].get("at") if r["when"]["kind"] == "once" else 0)
        if not rows:
            return f"There is no {sort or 'timer'} set."
        if sort == "reminder":
            self._known_voice(voice, "read out reminders")
        words = [f"{r['name'] + ' ' if r['name'] else ''}{self.routines.at(r['when']['at']) if r['when']['kind'] == 'once' else self.routines.describe(r).lower()}"
                 + (f": {r['steps'][0]['say'].rstrip('.')}" if sort == "reminder" else "") for r in rows[:5]]
        return f"{text.capitalize(text.pluralize(len(rows), sort or 'timer'))}: {'; '.join(words)}."

    @route(r"(?:cancel|stop|delete|remove|turn off|forget|clear)(?: (?:the|my|that|all|all my|all the))?(?: (?P<name>.+?))? ?\b(?P<sort>timer|alarm|reminder)s?(?: (?:about|for|to|at|called) (?P<about>.+))?")
    def _unset(self, voice, name=None, sort="timer", about=None):
        if not self.routines:
            return None
        rows = self.routines.find(text.strip_article(name or about or ""), (sort,))
        if not rows and sort == "alarm" and self.store.get_state("guard", False):
            return None     # "turn off the alarm" can mean the guard
        if not rows:
            return f"I don't have {'a ' + (name or '') if name else 'any'} {sort}{'s' if not name else ''}{' like that' if about else ''}.".replace("  ", " ")
        if sort == "reminder":
            self._may_change(voice)
        for row in rows:
            self.routines.remove(row["id"])
        return f"Okay, the {sort} is off." if len(rows) == 1 else f"Okay, all {len(rows)} {sort}s are off."

    @route(r"(?:what|which|list|show|read)(?: are)?(?: (?:me|my|your|the|all|all my|me my))* ?(?:rules|routines|automations)(?: (?:do i have|do you have|are there|have i got))?",
           r"what do you do (?:by yourself|on your own|automatically)")
    def _rules(self, voice):
        if not self.routines:
            return None
        rules = self.routines.rules()
        if not rules:
            return "There are none yet. Say, for example: when I sit at my desk after 6, open Unity."
        lines = [f"{n}. {self.routines.describe(r)}: {self.routines.does(r)}{'' if r['on'] else ' (off)'}" for n, r in enumerate(rules, 1)]
        return f"You have {text.pluralize(len(rules), 'rule')}. They are listed on the Control page.\n" + "\n".join(lines)

    @route(r"(?P<how>delete|remove|forget|cancel|stop|turn off|switch off|disable|turn on|switch on|enable)(?: (?:the|my|that))? (?:rule|routine|automation) (?:about |for |that |called |with |to |where |when )?(?P<name>.+)",
           r"(?P<how>delete|remove|forget|cancel|stop|turn off|switch off|disable|turn on|switch on|enable) (?:the |my )?(?P<name>.+?) (?:rule|routine|automation)")
    def _change_rule(self, voice, how, name):
        if not self.routines:
            return None
        self._may_change(voice)
        rows = self.routines.find(text.strip_article(name), ("rule",))
        if len(rows) != 1:
            return "I don't have a rule like that. Say: what are my rules." if not rows else "Several rules fit that. Say its number: ask me what are my rules."
        said = self.routines.describe(rows[0]).rstrip(".")
        if how in ("turn off", "switch off", "disable", "stop"):
            self.routines.switch(rows[0]["id"], False)
            return f"That rule is off now: {said}."
        if how in ("turn on", "switch on", "enable"):
            if any(actions.risky(s["act"]) for s in rows[0]["steps"] if "act" in s):
                self._need_owner(voice, "switch that rule on")
            self.routines.switch(rows[0]["id"], True)
            return f"That rule is on now: {said}."
        self.routines.remove(rows[0]["id"])
        return f"I deleted the rule: {said}."

    @route(r"(?:i(?:'m| am)|we(?:'re| are)) (?:leaving|going out|heading out|off|out|going now)(?: now)?|see you(?: later| soon| tonight| tomorrow)?")
    def _leaving(self, voice):
        if not self.routines:
            return None
        self._may_change(voice)
        forgotten = self.outings.forgotten() if self.outings else []
        said = [self.outings.words(forgotten)] if forgotten else []
        more = self.tools.household and self.tools.household.leaving()
        self.routines.goodbye()
        return " ".join([*said, *([more] if more else [])]) or "See you later."

    @route(r"(?:honey )?(?:i(?:'m| am)|we(?:'re| are)) (?:home|back)(?: home)?")
    def _back(self, voice):
        if not self.routines:
            return None
        self.routines.came_home()
        rules = [r for r in self.routines.rules() if r["on"] and r["when"]["kind"] == "arrive"]
        return "Hello." if rules else self.routines.greeting()

    @route(r"(?:give me |tell me |read me )?(?:the |my |a )?(?:morning |daily )?briefing|brief me|(?:what is new|what did i miss)")
    def _briefing(self, voice):
        if not self.routines:
            return None
        self._known_voice(voice, "give the briefing")
        return self.routines.briefing()

    @route(r"(?:what is|how is) the weather(?: like)?(?: outside)?(?: (?:for )?(?P<day>today|tomorrow))?", r"how (?:cold|warm|hot) is it(?: outside)?(?: (?P<day>today|tomorrow))?",
           r"(?P<rain>will it|is it going to) rain(?: (?P<day>today|tomorrow))?", r"do i need an (?P<rain>umbrella)(?: (?P<day>today|tomorrow))?")
    def _weather(self, voice, day=None, rain=None):
        if not self.routines or not self.routines.weather.city:
            return None if self.brain or not self.routines else "Which town are you in? Say: my city is, and its name."
        tomorrow = day == "tomorrow"
        return self.routines.weather.rain(tomorrow) if rain else self.routines.weather.words(tomorrow)

    @route(r"(?:my|our) (?:city|town|village) is (?P<city>.+)", r"(?:i|we) live in (?P<city>.+)", r"set (?:my|the) (?:city|town) to (?P<city>.+)")
    def _city(self, voice, city):
        if not self.routines:
            return None
        self._may_change(voice)
        return f"Okay, I'll use {self.routines.weather.choose(city)} for the weather."

    # -- ghost mode ------------------------------------------------------------------------------

    @route(r"(?:turn|switch) (?P<state>on|off) (?:ghost|privacy) mode",
           r"(?:exit|leave|stop|end|disable|deactivate|quit) (?:ghost|privacy) mode(?P<state>)",
           r"(?:turn|switch) (?:ghost|privacy) mode (?P<state>on|off)",
           r"(?:turn|switch) off (?:the |your |all )?(?:cameras?)|stop (?:watching|recording|looking)(?: me| us)?",
           r"(?:turn |switch |go into |go |enter |start |activate |enable )?(?:ghost|privacy) mode(?: (?P<state>on|off))?", r"go ghost")
    def _ghost(self, voice, state=None):
        on = self.store.ghost
        turn_on = state not in ("off", "")  # anything unclear means more privacy, never less
        self._need_bypass(voice, "change ghost mode")
        if turn_on == on:
            return "Ghost mode is already on." if on else "Ghost mode is already off."
        if turn_on:
            self.store.ghost = True  # block writes first, then let go of the camera
            if self.house:
                self.house.stop()
            return "Ghost mode is on. My camera is off and I'm not recording anything."
        self.store.ghost = False
        if self.house:
            self.house.start()
        return "Ghost mode is off. I'm watching again."

    # -- where things are -------------------------------------------------------------------------

    @property
    def _several_rooms(self):
        return self.house is not None and len(self.house.rooms) > 1 or len({r["room"] for r in self.store.objects()}) > 1

    def _spot(self, row):
        """Where a thing is, with the room if there is more than one."""
        return f"{row['place']} in the {row['room']}" if self._several_rooms and row["source"] == "seen" else row["place"]

    def _can_see(self, rows, there=""):
        """'I can see a laptop and 2 cups, and maybe a belt and a hat.'"""
        unsure = [r for r in rows if self.store.unsure_of(r)]
        sure = [r for r in rows if r not in unsure]
        if not sure:
            return f"I think I can see {_counted(unsure)}{there}."
        return f"I can see {_counted(sure)}{there}{f', and maybe {_counted(unsure)}' if unsure else ''}."

    def _seen_sentence(self, row):
        name, when = row["name"], text.humanize(row["last_seen"])
        verb = text.be(name)
        them = "them" if text.is_plural(name) else "it"
        if row["source"] == "told":
            return (f"You asked me to keep track of {your(name)} {text.humanize(row['first_seen'])}, "
                    f"but I haven't seen {them}.")
        if self.store.unsure_of(row):
            return (f"I think {your(name)} {verb} {self._spot(row)}." if in_view(row) else
                    f"I think I saw {your(name)} {self._spot(row)}, {when}.")
        if in_view(row):
            return f"{text.capitalize(your(name))} {verb} {self._spot(row)}."
        if row["visible"]:
            return f"I last saw {your(name)} {self._spot(row)}, {when}."
        last = self.store.events(1, row["id"], row["name"])
        took = ""
        if last and last[0]["kind"] == "gone" and last[0]["who"]:
            near = "someone" if last[0]["who"] == "someone" else last[0]["who"].title()
            left = self.store.emptied(last[0]["room"], last[0]["at"] - 30, 150)
            took = f" {text.capitalize(near)} probably took {them}{' along' if left else ''}."
        lent = "" if took or not self.lending else self.lending.with_whom(name) or ""
        return f"I last saw {your(name)} {self._spot(row)}, {when}.{took}{' ' + lent if lent else '' if took else self.athome.usually(self, row)}"

    @staticmethod
    def _item(item):
        words = text.pluralize(item["quantity"], item["name"])
        return f"{words} ({item['description']})" if item["description"] else words

    def _told_sentence(self, items):
        places = []
        for place in dict.fromkeys(i["place"] for i in items):
            here = [self._item(i) for i in items if i["place"] == place]
            places.append(f"{text.join(here)} {inventory.spot(place)}")
        return f"You have {text.join(places)}."

    def _search_stashes(self, name):
        """(matches, near misses). A match accounts for every word that was asked for."""
        asked = text.tokens(name)
        scored = []
        for i in self.store.stash_items():
            score = text.coverage(name, f"{i['name']} {i['description']}")
            kind = text.tokens(i["name"])[-1:]
            if score >= 0.99 and asked[-1] in THINGS and kind != asked[-1:] and text.match_strength(name, i["name"]) != STRONG:
                score = 0.5  # a phone charger is not a phone
            scored.append((score, i))
        exact = [i for score, i in scored if score >= 0.99]
        near = sorted(((s, i["id"], i) for s, i in scored if 0.2 <= s < 0.99), key=lambda x: (-x[0], x[1]))
        return exact, [i for _, _, i in near]

    # -- categories: "vape" stands for Tsiv's mod, Tsiv's Veev pod and father's blu pod

    def _category(self, name):
        """The stored spelling of a category, or None."""
        return next((c for c in {k["category"] for k in self.store.known().values()} if c and text.same_exact(c, name)), None)

    def _members(self, category):
        return [n for n, k in self.store.known().items() if k["category"] == category]

    def _where_category(self, category):
        """Where everything in a category is."""
        members, lines, snapshot = self._members(category), [], None
        rows = {}
        for r in self.store.objects():
            if r["name"] in members or text.same_exact(r["name"], category):
                rows.setdefault(r["name"], r)
        for name, r in sorted(rows.items(), key=lambda kv: -kv[1]["last_seen"]):
            if text.same_exact(name, category):
                when = "right now" if in_view(r) else text.humanize(r["last_seen"])
                lines.append(f"There is one I can't tell from the others: {self._spot(r)}, {when}.")
            else:
                lines.append(self._seen_sentence(r))
            snapshot = snapshot or r["snapshot"]
        lost = [n for n in members if n not in rows]
        if lost:
            lines.append(f"I haven't seen {text.join(map(your, lost))}.")
        told = self._search_stashes(category)[0]
        if told:
            lines.append(self._told_sentence(told))
        return Reply(" ".join(lines), snapshot)

    def _proper(self, name):
        """The name meant, when speech recognition got a made-up word slightly wrong."""
        if self.store.find_object(name)[1] == STRONG or self._category(name) or self._search_stashes(name)[0]:
            return name
        return text.sounds_like(name, set(self.store.known()) | {r["name"] for r in self.store.objects()
                                                                 if r["name"] != r["label"]}) or name

    def _lookup(self, name):
        """The whole answer to "where is X", from memory only. None if nothing is close."""
        category = self._category(name)
        if category:
            return self._where_category(category)
        row, strength = self.store.find_object(name)
        told, near = self._search_stashes(name)
        thing, place = split_place(name)
        if place and not told and not (row and text.same_exact(row["name"], name)):
            # "the keys on the desk" asks about keys. If they are somewhere else, that is still the answer.
            here, how = self.store.find_object(thing, place)
            if how == STRONG:
                return Reply(self._seen_sentence(here), here["snapshot"])
            return self._lookup(thing)
        sentences, snapshot = [], None
        if strength == STRONG:
            twins = [r for r in self.store.in_view() if r["name"] == row["name"]]
            if len(twins) > 1:
                sure = [r for r in twins if not self.store.unsure_of(r)]
                if len(sure) > 1:
                    sentences.append(several(row["name"], [self._spot(r) for r in sure]))
                elif sure:
                    sentences.append(self._seen_sentence(sure[0]))
                maybe = [r for r in twins if r not in sure]
                if maybe:
                    spots = text.join(dict.fromkeys(self._spot(r) for r in maybe))
                    sentences.append(f"Maybe also {spots}." if sure else f"I might see {your(row['name'])} {spots}.")
            else:
                sentences.append(self._seen_sentence(row))
            snapshot = row["snapshot"]
        if told:
            sentences.append(self._told_sentence(told))
        if sentences:
            return Reply(" ".join(sentences), snapshot)
        # A near miss is offered as exactly that, never as the answer.
        if near:
            return Reply(f"I don't know of any {text.strip_article(name)}. The closest thing you told me about is "
                         f"{self._item(near[0])} {inventory.spot(near[0]['place'])}.")
        if row is not None:
            return Reply(f"I haven't seen {your(text.strip_article(name))}. The closest thing I know of is {your(row['name'])}, "
                         f"which I last saw {self._spot(row) or 'nowhere yet'}.")
        return None

    # -- people, here and at a friend's. These come first: "where is Maria" is not about a thing. ---------------

    def _known_voice(self, voice, what):
        if voice is not None and not voice.tier and self.store.people():
            raise CheddarError(f"I don't recognise your voice, so I won't {what}.")

    def _ask_friend(self, voice, name, question):
        name = re.sub(r"'s?$", "", name.strip())  # speech recognition may leave out the apostrophe of "Fame's"
        friend = self.friends and (self.friends.named(name) or name.endswith("s") and self.friends.named(name[:-1]))
        if not friend:
            return None
        self._known_voice(voice, "ask your friends anything")
        if not self.friends.on:
            return "The link to your friends is switched off. You can switch it on in Settings."
        return self.friends.link.ask(friend, question)["text"]

    @route(r"is (?P<name>[^\W\d]+) (?:at )?home", r"is (?:anyone|anybody|someone|somebody) (?:home )?(?:at|over at) (?P<name>[^\W\d]+(?:'s?)?)(?: (?:place|house|home))?",
           r"who is (?:home )?(?:at|over at) (?P<name>[^\W\d]+(?:'s?)?)(?: (?:place|house|home))?",
           r"does (?P<name>[^\W\d]+) have (?:people|anyone|anybody|someone|company|guests|visitors)(?: over| round)?",
           r"where is (?P<name>[^\W\d]+)")
    def _friend_home(self, voice, name):
        return self._ask_friend(voice, name, {"ask": "home"}) if name not in ("anyone", "anybody", "someone", "somebody") else None

    @route(r"(?:where is|is|where are|are) (?P<thing>.+?) (?:at|over at|in) (?P<name>[^\W\d]+(?:'s?)?)(?: (?:place|house|home|room))?",
           r"(?:does|has) (?P<name>[^\W\d]+) (?:have|got|has) (?P<thing>(?:my|our|the) .+)",
           r"ask (?P<name>[^\W\d]+) (?:where|about) (?P<thing>.+?)(?: (?:is|are))?",
           r"did i leave (?P<thing>.+?) (?:at|with) (?P<name>[^\W\d]+?)(?:'s?(?: (?:place|house|home))?)?")
    def _friend_thing(self, voice, thing, name):
        return self._ask_friend(voice, name, {"ask": "thing", "name": text.strip_article(thing)[:60]})

    # -- calls and messages -------------------------------------------------------------------------------------

    def _friend(self, name):
        """The friend that somebody means, or None. Names are often misheard, and calling the wrong one of two friends does no harm."""
        name = re.sub(r"'s?$", "", text.strip_article(name.strip()))
        rows = self.friends.link.friends() if self.friends else []
        found = next((f for f in rows if text.same_exact(f["name"], name)), None) or next((f for f in rows if text.same_exact(f["called"], name)), None)
        if found or len(name.split()) > 2:
            return found
        sound = lambda n: re.sub(r"[^a-z]|[aeiouy]", "", n.lower().replace("ph", "f").replace("c", "k"))
        alike = [f for f in rows if len(sound(name)) > 1 and sound(f["name"]) == sound(name)]
        if alike:
            return alike[0]
        close = difflib.get_close_matches(text.bare(name), [text.bare(f["name"]) for f in rows], 1, 0.7)
        return next((f for f in rows if close and text.bare(f["name"]) == close[0]), None)

    @route(r"(?:(?P<a>video|face ?time)[ -]?(?:call|chat(?: with)?)?|call|phone|ring|dial)(?: up)? (?P<name>[^\d]+?)(?P<b> (?:on|with|by) (?:video|camera|the camera))?",
           r"(?:start|make|begin|place|have) an? (?P<a>video )?(?:voice )?(?:call|chat) (?:with|to) (?P<name>[^\d]+?)(?P<b> (?:on|with) (?:video|camera))?")
    def _call_friend(self, voice, name, a=None, b=None):
        friend = self._friend(name)
        if not friend or not self.calls:
            return None
        self._known_voice(voice, "call your friends")
        if not self.friends.on:
            return "The link to your friends is switched off. You can switch it on in Settings."
        return self.calls.start(friend, bool(a or b))

    @route(r"(?:answer|decline)(?: (?:it|the call))?|hang up|end the call")
    def _no_call(self, voice):
        return "Nobody is calling." if self.calls else None

    @route(r"(?:tell|say to) (?P<name>[^\W\d]+(?:'s (?:pc|computer|laptop))?) (?:that )?(?P<words>.+)", r"(?:say|announce) (?P<words>.+) (?:to|at|on) (?P<name>[^\W\d]+(?:'s(?: \w+)?)?)")
    def _tell_friend(self, voice, name, words):
        friend = self._friend(name)
        if not friend or not self.hands:
            return None
        self._known_voice(voice, "send messages")
        if not self.friends.on:
            return "The link to your friends is switched off. You can switch it on in Settings."
        said = self.friends.command(friend["id"], {"do": "say", "what": text.capitalize(words[:200].rstrip(".")) + "."})
        return f"Told {friend['name']}." if said.startswith("Said") else f"Told {friend['name']}. {said}"

    @route(r"(?:where|when) is (?P<name>[^\W\d]+)", r"(?:what|which) room is (?P<name>[^\W\d]+) in",
           r"(?:do you see|see|find|look for|(?:i'm |i am )?looking for) (?P<name>[^\W\d]+)", r"when was (?P<name>[^\W\d]+) last (?:here|home|in)", r"is (?P<name>[^\W\d]+) (?:here|home|in|around)",
           r"(?:have you seen|did you see) (?P<name>[^\W\d]+)(?: today| lately)?", r"was (?P<name>[^\W\d]+) here(?: today)?")
    def _person(self, voice, name):
        faces = self.store.faces()
        name = next((n for n in faces if text.same_exact(n, name)), None) or (voice.name if voice and name in ("i", "me") else name)
        if name not in faces:
            return None
        self._known_voice(voice, "talk about who was here")
        who = text.capitalize(name)
        for r in self.house.rooms if self.house and not self.store.ghost else ():
            if name in r.names:
                return (f"{who} is here, in the {r.name}." if name in r.recognised else
                        f"I think {who} is in the {r.name}.")
        last = next(iter(self.store.visits(name, limit=1)), None)
        if not last:
            return f"I haven't seen {who} yet."
        room = f" in the {last['room']}" if self._several_rooms else ""
        return f"I last saw {who}{room} {text.humanize(last['seen'])}."

    @route(r"who (?:was|has been|came|came over|visited|came in)(?: (?:here|in|over|home|round))?(?: (?P<day>today|yesterday|lately|recently|while i was (?:out|away|gone)))?",
           r"was (?:there )?(?:anyone|anybody|someone|somebody) (?:here|in|over|home|round)(?: (?P<day>today|yesterday|lately|recently|while i was (?:out|away|gone)))?",
           r"(?:has|did) (?:anyone|anybody|someone|somebody) (?:been|come|came|visit|visited)(?: (?:here|in|over|home|round))?(?: (?P<day>today|yesterday|lately|recently|while i was (?:out|away|gone)))?")
    def _who_was_here(self, voice, day=None):
        self._known_voice(voice, "talk about who was here")
        if not self.store.faces():
            return ("I don't know any faces yet, so I can't say who. Look at the camera and say: remember my face. "
                    + self._happened(voice))
        midnight = datetime.datetime.combine(datetime.date.today(), datetime.time()).timestamp()
        since, until = {"yesterday": (midnight - 86400, midnight), "lately": (midnight - 6 * 86400, None),
                        "recently": (midnight - 6 * 86400, None)}.get(day, (midnight, None))
        seen = {}
        for v in self.store.visits(since=since, limit=500):
            if until is None or v["came"] < until:
                seen.setdefault(v["name"], v)
        when = {"yesterday": "yesterday", "lately": "in the last week", "recently": "in the last week"}.get(day, "today")
        if not seen:
            return f"I haven't seen anyone {when}."
        unknown = "someone I don't know"
        if day == "yesterday":
            return f"Yesterday I saw {text.join(text.capitalize(n) if n else unknown for n in seen)}."
        watching = self.house.rooms if self.house and not self.store.ghost else []
        here = {n for w in watching for n in w.names} | ({""} if any(w.stranger for w in watching) else set())
        lines = [f"{text.capitalize(n) if n else unknown}, "
                 + ("who is here now" if n in here else f"last {text.humanize(v['seen'])}") for n, v in seen.items()]
        return text.capitalize(when) + f" I've seen {text.join(lines)}."

    @route(r"(?:remember|learn|save|this is) my face(?: again| too| better)?", r"(?:remember|learn) (?:what i look like|my looks)",
           r"(?P<yes>yes),? (?:you (?:can|may) )?(?:remember|learn) my face")
    def _learn_my_face(self, voice, yes=None):
        """Only somebody who asks for it themselves is ever remembered by face."""
        self._talking.stranger = False  # they may hear their own name
        if self.store.ghost:
            raise GhostModeError
        name = voice.name if voice else None
        if self.pending and self.pending[0] == "face" and time.time() < self.pending[1]:
            wanted, asker = self.pending[2]
            if self._same_voice(voice, asker):
                if yes or not name:
                    return f"I need to hear that from {text.capitalize(wanted)}, not from you."
            elif not name or text.same_exact(name, wanted):
                self._may_look_like(voice, wanted)
                reply = self.learn_face(wanted)
                done = len(self.store.own_faces().get(wanted, ())) >= 3
                self.pending = None if done else ("face", time.time() + 60, (wanted, asker))
                return reply
        if not name:
            return ("Whose face is it? Say, for example: remember Maria's face. Or use Settings on my page."
                    if voice else "On the Settings page you can give me a name and a face together.")
        self._may_look_like(voice, name)
        return self.learn_face(name)

    def _may_look_like(self, voice, name):
        """A face that may turn things off gets another look only while I recognise it, or my owner. Otherwise anybody could say they were that person."""
        name = name.lower()
        if name in (self.store.get_state("owner", ""), *self.bypassed()) and name in self.store.faces() and not self.is_owner(voice):
            raise CheddarError(f"{text.capitalize(name)}'s face may turn things off here, so I only add to it when I recognise it. You can also do it on the Settings page.")

    @route(r"(?P<name>[^\W\d]+)(?: would like| wants| agrees for| asked) (?:you )?to remember (?:her|his|their|the) face",
           r"(?:remember|learn) (?P<name>(?!(?:my|his|her|their|this|the)\b)[^\W\d]+?)'?s face")
    def _learn_their_face(self, voice, name):
        self._may_change(voice)
        if self.store.ghost:
            raise GhostModeError
        self.pending = ("face", time.time() + 60, (name, voice))
        return (f"{text.capitalize(name)}, if that's okay with you, look at the camera and say: yes, remember my face. "
                "It stays on this computer, and you can say forget my face at any time.")

    @staticmethod
    def _same_voice(voice, other):
        if voice is None or other is None:
            return False  # typed
        if voice.name or other.name:
            return voice.name == other.name
        from .voice import identify
        return other.embedding is not None and bool(identify(voice.embedding, [("same", "", other.embedding)])[0])

    def learn_face(self, name, room=None):
        """Remember the one person in view, who has agreed to it."""
        if not self.house or not self.house.faces:
            return "I need a camera and my face model for that. Run cheddar doctor to see what is missing."
        looks = self.house.learn_face(name, room)
        who = text.capitalize(name)
        if looks < 3:
            return f"Thanks, {who}. Now turn your head a little and do that again. I've got {text.pluralize(looks, 'look')}, and three work much better."
        return f"Thanks, {who}. I'll know you now."

    @route(r"(?:forget|delete|remove|unlearn) (?:my face|what i look like)", r"(?:forget|delete|remove|unlearn) (?P<name>[^\W\d]+)'s face")
    def _forget_face(self, voice, name=None):
        if name is None:
            if voice is None:
                return "Whose? Say, for example: forget Maria's face."
            if not voice.name:
                return "I don't recognise your voice, so I don't know whose face that is. You can also do it on the Settings page."
            name = voice.name
        elif voice is not None and not text.same_exact(voice.name, name):
            self._need_bypass(voice, "forget someone else's face")
            if text.same_exact(name, self.store.get_state("owner", "")):
                self._need_the_owner(voice, "take that away")
        return self.forget_face(name)

    def forget_face(self, name):
        count = (self.house or self.store).remove_face(name)
        self.set_bypass(name, False)        # the next face that gets this name may be somebody else's
        if text.same_exact(name, self.store.get_state("owner", "")):
            self.store.set_state("owner", "")
        who = text.capitalize(name)
        if not count:
            return f"I don't know {who}'s face."
        hiding = " I'm also hiding it in the pictures I've kept, which can take a few minutes." if self.house and self.house.faces else ""
        return f"Okay, I've forgotten {who}'s face, and that they were ever here.{hiding}"

    @route(r"(?P<no>do not |don't |stop |never )?(?:share|sharing) (?P<name>my|[^\W\d]+'s) face(?: with (?:anybody|anyone|the others|my other cheddars|other cheddars|(?:my )?friends))?")
    def _share_face(self, voice, name, no=None):
        self._need_the_owner(voice, "choose whose face I share")
        if self.friends is None:
            return "I can't do that in this mode."
        name = self.store.get_state("owner", "") if name == "my" else name[:-2]
        known = next((n for n in {*self.store.faces(), *self.friends.faces.apart()} if text.same_exact(n, name)), None)
        if not known:
            return f"I don't know {text.capitalize(name)}'s face." if name else "I don't know which face is yours yet."
        self.friends.faces.share(known, not no)
        if no:
            return f"Okay. {text.capitalize(known)}'s face stays on this computer."
        return f"Okay. Cheddars that share faces with this one may know {text.capitalize(known)} too."

    @route(r"whose faces do you know", r"(?:what|which) faces do you know", r"list faces")
    def _faces(self, voice):
        names = [text.capitalize(n) for n in self.store.faces()]
        return f"I know {text.join(names)}." if names else "None. Look at the camera and say: remember my face."

    @route(r"(?:turn |switch )?(?P<state>on|off) (?:the )?(?:guard|security|alarm|watch)(?: mode)?",
           r"(?:turn |switch )?(?:the )?(?:guard|security)(?: mode)? (?P<state>on|off)",
           r"(?:start|begin|enable|activate) (?:guarding|(?:guard|security) mode)(?P<state>)",
           r"(?:guard|watch) (?:the|my) (?:room|house|place|home)(?P<state>)", r"(?:guard|security) mode(?P<state>)",
           r"(?:stop|end|disable|deactivate|cancel|leave|exit|quit) (?:guarding(?: .+)?|(?:the )?(?:guard|security)(?: mode)?)")
    def _guard(self, voice, state=None):
        self._may_change(voice)
        on = state not in ("off", None)
        self.store.set_state("guard", on)
        if not on:
            return "Guard mode is off."
        if not self.house:
            return "Guard mode is on, but I have no camera, so I can't see anyone come in."
        who = "someone I don't know" if self.store.faces() else "anyone"
        ghost = " Ghost mode is on, though, so I'm not watching at all." if self.store.ghost else ""
        return (f"Guard mode is on. I'll say so, and write it down, when {who} comes in. No pictures are kept of them.{ghost}")

    # -- where is it ------------------------------------------------------------------------------------------

    @route(r"where (?:is|are) (?P<name>.+?)(?: (?:now|at|right now))?",
           r"where (?P<name>.+) (?:is|are)", r"where (?:did |have )?i (?:leave|left|put|keep|kept|last see|last saw) (?P<name>.+)",
           r"where (?:can|do|could|would) i (?:find|get|have|keep) (?P<name>.+)",
           r"have you seen (?P<name>.+)", r"(?:do|have) (?:i|we) (?:have|got|own) (?P<name>.+)",
           r"i (?:can't|cannot|can not) find (?P<name>.+)", r"i(?:'ve| have)? lost (?P<name>my .+)",
           r"is there (?P<name>(?:a|an|any) .+?)(?: here| around)?", r"(?:i'm |i am )?(?P<vague>looking for) (?P<name>.+)",
           r"(?:what|which) room (?:is|are) (?P<name>.+) in")
    def _where(self, voice, name, vague=None):
        name = re.sub(r" (?:anywhere|around|lately|recently)$", "", name)
        several = re.split(r"(?:,| and|, and) (?=(?:my|the|our) |[^\W\d]+'s )", name)
        if len(several) == 1 and "," in name:  # "my keys, wallet and phone"
            each = re.split(r",? and |, ", name)
            several = each if all(self.store.find_object(text.strip_article(n))[1] == STRONG for n in each) else several
        if len(several) > 1:
            found = [self._where(voice, n.strip(" ,")) for n in several[:5]]
            return " ".join(a.text if isinstance(a, Reply) else a for a in found if a) or None
        mine = re.match(r"(?:my|the|our|your|any|some|a|an|any of|one of|some of) ", name)
        name = text.strip_article(re.sub(r"^(?:any of|one of|some of) ", "", name))
        if re.fullmatch(r"(?:you|i|we|he|she|they|it|that|this|everyone|everybody)", name) or not text.tokens(name):
            return None
        # A shop or a city is not something I keep track of.
        if re.search(r"\b(?:nearest|closest|shop|store|restaurant|pharmacy|city|country|capital)\b", name):
            return None
        name = self._proper(name)
        answer = self._lookup(name)
        if self._category(name):
            return answer
        name = split_place(name)[0]
        row, strength = self.store.find_object(name)
        if answer and (strength == STRONG and in_view(row) or self._search_stashes(name)[0]):
            return answer
        looked = self._look_for(name) if self._can_look() else None
        if looked:
            return looked
        owned = mine and mine[0] in ("my ", "our ", "the ") or re.match(r"[^\W\d]+'s ", name)
        if vague and (not owned or NOT_OBJECTS.search(name)):
            return None  # "I'm looking for a new job"
        if answer:
            return answer
        if owned and self.lending and self.lending.with_whom(name):
            return self.lending.with_whom(name)
        if not mine and self.brain and self.brain.available:
            return None  # "where is Paris"
        return f"I haven't seen {your(name)}."

    @route(r"(?:is|are) (?P<name>(?:my|the|our) .+?|[^\W\d]+'s .+?) (?:still )?(?:in|on|under|behind|by|at) (?:the|my|our) .+",
           r"who (?:moved|took|has|has got|has taken|stole) (?P<name>.+)", r"(?:did|has) (?:anyone|anybody|someone|somebody) (?:take|taken|move|moved) (?P<name>.+)")
    def _still_there(self, voice, name):
        """Only for things I know. The answer is where it is, whatever was suggested."""
        row, strength = self.store.find_object(self._proper(text.strip_article(name)))
        return Reply(self._seen_sentence(row), row["snapshot"]) if strength == STRONG else None

    @route(r"how many (?P<name>.+?) (?:do|have) (?:i|we) (?:have|got|own)(?: left)?", r"how many (?P<name>.+?) (?:are there|is there)(?: left)?")
    def _how_many(self, voice, name):
        category = self._category(name)
        told, near = self._search_stashes(name)
        if category:
            members = self._members(category)
            other = [i for i in told if not any(text.same_exact(i["name"], m) for m in members)]
            seen = [r for r in self.store.in_view() if r["name"] not in members and text.match_strength(name, r["name"]) == STRONG]
            return " ".join([self._list_category(voice, category)] + ([self._told_sentence(other)] if other else [])
                            + ([f"I can also see {_counted(seen)} right now."] if seen else []))
        if told:
            total = sum(i["quantity"] for i in told)
            return self._told_sentence(told) if len(told) == 1 else f"{total}. {self._told_sentence(told)}"
        seen = [r for r in self.store.in_view() if text.match_strength(name, r["name"]) == STRONG]
        if seen:
            return f"I can see {_counted(seen)}."
        if near:
            return self._lookup(name)
        return f"I haven't seen any {name}."

    def _can_look(self):
        return bool(self.house and not self.store.ghost and self.house.working)

    def _look_for(self, name):
        """Search the live picture of every camera for something. None if it is not there."""
        answers = [a for a in (self._look_in(w, name) for w in self.house.working) if a]
        return max(answers, key=lambda a: a[0])[1] if answers else None

    def _look_in(self, watcher, name):
        """(how sure, Reply) or None"""
        frame, found = watcher.careful_look()
        if frame is None:
            return None
        hits = [(d, text.match_strength(name, d.name)) for d in found if d.score >= (0.25 if not d.taught else 0)]
        hits = sorted((d for d, s in hits if s == STRONG), key=lambda d: (not text.same_exact(name, d.name), -d.score))
        if not hits:
            return None
        best = hits[0]
        around = [(d.name, d.box) for d in found if d.score >= 0.4]
        room = f" in the {watcher.room}" if self._several_rooms else ""
        place = watcher.describe(best.name, best.box, around) + room
        snapshot = self.store.save_snapshot(watcher.picture(frame), best.box, best.name)
        sure = [d for d in hits if d.score >= 0.4]
        if len(sure) > 1 and not best.taught:
            return best.score, Reply(several(best.name, [watcher.describe(d.name, d.box, around) + room for d in sure]), snapshot)
        if best.score >= 0.4 and not watcher.doubtful(frame, best):
            return best.score, Reply(f"{text.capitalize(your(best.name))} {text.be(best.name)} {place}.", snapshot)
        return best.score, Reply(f"I think {your(best.name)} {text.be(best.name)} {place}.", snapshot)

    @route(r"(?:find|look for|scan for|search for|locate|spot|help me find) (?P<name>.+)", r"can you see (?P<name>.+)",
           r"(?:do you )?see if (?P<name>(?:my|our|the) .+?) (?:is|are) (?:there|here|around)(?: .+)?", r"(?:do you )?see (?P<name>.+)")
    def _find(self, voice, name):
        if re.match(r"(?:(?:me|us|him|her|them|it|that|this|everyone|everybody)$|(?:you|ya|what|how|if|whether|why|who|where|when|no)\b)", name):
            return None  # "see you later", "can you see what I'm holding"
        indefinite = re.match(r"(?:a|an|some) ", name)
        if GENERAL.search(name) and not re.match(r"(?:my|our) ", name):
            return None
        name = self._proper(text.strip_article(re.sub(r"^me ", "", name)))
        if self.store.ghost:
            raise GhostModeError
        if self._category(name):
            return self._lookup(name)
        if not self._can_look():
            known = self._lookup(name)
            return Reply(f"{NO_CAMERA} {known.text}", known.snapshot) if known else NO_CAMERA
        seen = self._look_for(name)
        if seen:
            return seen
        row, strength = self.store.find_object(name)
        known = self._lookup(name)
        if strength == STRONG and in_view(row):
            return known  # one look can miss what I have been watching all along
        if indefinite and not known and self.brain and self.brain.available:
            return None  # "find a good film": Claude can still look at the room if that is what was meant
        note = ""
        if self.brain and self.brain.send_pictures and self.brain.available:
            try:
                for w in self.house.working:
                    frame = w.current()
                    if frame is None:
                        raise CheddarError(GHOST_BLOCKED if self.store.ghost else NO_CAMERA)
                    answer = self.brain.locate(frame, name)
                    if answer["found"]:
                        snapshot = self.store.save_snapshot(w.picture(frame), answer["box"], name) if answer["box"] else None
                        start = "I can see" if answer["sure"] else "I think I can see"
                        room = f" in the {w.room}" if self._several_rooms else ""
                        return Reply(f"{start} {your(name)} {answer['where']}{room}.", snapshot)
            except CheddarError as error:
                note = f" {error}"
        return known or Reply(f"I can't see {your(name)}.{note}")

    @route(r"show me (?P<name>.+)", r"(?:show|let) me see (?P<name>.+)")
    def _show(self, voice, name):
        name = text.strip_article(re.sub(r"^(?:a |the )?(?:picture|photo) of ", "", name))
        if re.fullmatch(r"(?:room|camera|feed|live feed)", name) or name in self._rooms():
            return "The live picture is on my web page."
        row, strength = self.store.find_object(name)
        if strength != STRONG:
            answer = self._lookup(name)
            return answer or f"I haven't seen {your(name)}, so I have no picture."
        if not self.store.snapshot_path(row["snapshot"]):
            return f"I don't have a picture of {your(row['name'])}. {self._seen_sentence(row)}"
        return Reply(self._seen_sentence(row), row["snapshot"])

    @route(r"what is (?:this|that)(?: thing)?", r"what am i holding(?: up)?", r"what is (?:this|that) (?:called|thing i'm holding)",
           r"identify (?:this|that)", r"what do you see(?: here)?")
    def _whats_this(self, voice):
        if self.store.ghost:
            raise GhostModeError
        watcher = self.house.in_front_of() if self._can_look() else None
        frame, found = watcher.careful_look() if watcher else (None, [])
        if frame is None:
            return GHOST_BLOCKED if self.store.ghost else NO_CAMERA
        box = watcher.guess_object(frame)
        shown = box or (0.35, 0.3, 0.65, 0.7)
        taught = next((d for d in found if d.taught and iou(d.box, shown) > 0.3), None)
        if taught:
            settings = self.store.known().get(taught.name)
            if settings is None or not settings["one"]:
                return f"That's {text.a(taught.name)}, but I can't say which one."
            return f"That's {your(taught.name)}."
        note = ""
        if self.brain and self.brain.send_pictures and self.brain.available:
            try:
                answer = self.brain.identify(frame)
                name = text.strip_article(answer["name"].lower())
                start = "That's" if answer["sure"] else "I think that's"
                detail = f" {answer['detail']}" if answer["detail"] else ""
                return f"{start} {text.a(name)}.{detail}"
            except CheddarError as error:
                note = f" {error}"
        best = next((d for d in found if box and d.box and _same_spot(d.box, box) and d.name not in FURNITURE), None)
        if best is None:
            return f"I can't tell what that is. Hold it closer to the camera, or say teach and its name.{note}"
        start = "That's" if best.score >= 0.5 else "I think that's"
        return f"{start} {text.a(best.name)}.{note}"

    # -- lists and history ------------------------------------------------------------------------------

    def _rooms(self):
        return {self.room, *(w.room for w in self.house.watchers)} if self.house else {self.room}

    @route(r"what is in (?:the|this|my) room", r"what can you see(?: now| right now)?",
           r"(?:list|show me) (?:everything|my things|all my things|all objects)", r"what are you tracking")
    def _room(self, voice, room=None):
        rows = self.store.objects(room=room)
        seen = [r for r in rows if in_view(r)]
        things = [r for r in seen if r["name"] not in FURNITURE]
        furniture = [r for r in seen if r["name"] in FURNITURE]
        lines = []
        if things and self._several_rooms and not room:
            by_room = {}
            for r in things:
                by_room.setdefault(r["room"], []).append(r)
            lines += [self._can_see(rs, f" in the {name}") for name, rs in by_room.items()]
        elif things:
            lines.append(self._can_see(things))
        elif furniture:
            lines.append(f"I can only see furniture: {_counted(furniture)}.")
        else:
            lines.append("I can't see anything I recognise right now." if self.house else
                         "I have no camera, so I only know what you've told me.")
        away = [r for r in rows if not in_view(r) and r["name"] not in FURNITURE]
        for r in away[:15]:
            lines.append(self._seen_sentence(r))
        return "\n".join(lines)

    @route(r"when did i last (?:use|see|touch|move|have) (?P<name>.+)", r"when was (?P<name>.+?) last (?:used|seen|moved|here)",
           r"when did you last see (?P<name>.+)", r"(?:history of|history for) (?P<name>.+)")
    def _history(self, voice, name):
        name = text.strip_article(name)
        row, strength = self.store.find_object(name)
        if strength != STRONG:
            return self._lookup(name) or f"I haven't seen {your(name)}."
        events = self.store.events(8, row["id"], row["name"])
        if row["source"] == "told" or not events:
            return self._seen_sentence(row)
        said = {"appeared": "turned up", "moved": "moved", "gone": "disappeared", "added": "was added to my list"}
        first = events[0]
        lines = [f"{text.capitalize(your(first['name']))} {said.get(first['kind'], first['kind'])}{_at(first)}, {text.humanize(first['at'])}."]
        lines += [f"{text.capitalize(text.humanize(e['at']))}: {said.get(e['kind'], e['kind'])}{_at(e)}." for e in events[1:]]
        return Reply("\n".join(lines), row["snapshot"])

    @route(r"what is (?:gathering|collecting|getting) dust(?:y)?", r"what (?:haven't|have) i (?:not )?used(?: lately| recently)?")
    def _dust(self, voice):
        cutoff, dusty = time.time() - DUST_DAYS * 86400, []
        for r in self.store.objects():
            if r["name"] in FURNITURE or r["source"] == "told":
                continue
            events = self.store.events(1, r["id"], r["name"])
            changed = events[0]["at"] if events else r["first_seen"]
            if changed < cutoff:
                dusty.append((changed, r))
        if not dusty:
            return f"Nothing. Everything I know about has moved in the last {DUST_DAYS} days."
        dusty.sort(key=lambda d: d[0])
        days = lambda at: f"{int((time.time() - at) // 86400)} days"
        first = text.join(f"{your(r['name'])} for {days(at)}" for at, r in dusty[:3])
        lines = [f"I haven't noticed anyone move {first}."]
        lines += [f"{text.capitalize(your(r['name']))}, {days(at)}." for at, r in dusty[3:]]
        return "\n".join(lines)

    @route(r"what (?:happened|has happened|changed|has changed|is new|did i miss)(?: today| recently| lately| while i was (?:out|away|gone))?",
           r"recent activity")
    def _happened(self, voice):
        words = {"appeared": "{} turned up", "moved": "{} moved", "gone": "{} disappeared",
                 "added": "you asked me to track {}", "removed": "you had me forget {}"}
        events = [(e["at"], words[e["kind"]].format(your(e["name"])) + _at(e)) for e in self.store.events(10)]
        last = None if self._stranger else self.store.last_presence()
        if last:
            events.append((last["at"], "someone came in" if last["state"] == "arrived" else "the room emptied"))
        if not events:
            return "Nothing that I noticed."
        events.sort(reverse=True)
        lines = [f"{text.capitalize(text.humanize(at))}, {what}." for at, what in events]
        return "\n".join([" ".join(lines[:2]), *lines[2:]])

    @route(r"(?:is )?(?:there )?(?:anyone|anybody|someone|somebody) (?:here|there|home|in(?: the room| here)?)",
           r"who is (?:here|there|home|in the room)", r"am i (?:here|alone)", r"(?:do you )?see (?:anyone|anybody|someone|somebody|people)",
           r"(?:is )?(?:there )?(?:anyone|anybody|someone|somebody) in (?:the |my )?(?P<room>.+)", r"who is in (?:the |my )?(?P<room>.+)")
    def _anyone(self, voice, room=None):
        if room == "room":
            room = None
        if room and room not in self._rooms():
            return None
        if self.store.ghost:
            raise GhostModeError
        working = [w for w in self.house.watchers if w.camera_status() == "working" and room in (None, w.room)] if self.house else []
        if not working:
            return "I can't tell without a working camera."
        lit = [w for w in working if not w.dark]
        if not lit:
            return "It's too dark for me to tell."
        here = [r for r in dict.fromkeys(w.shared for w in lit) if r.people]
        if here:
            return " ".join(f"I can see {self._people_in(r)} in the {r.name if self._several_rooms else 'room'}." for r in here)
        if room:
            return f"I can't see anyone in the {room} right now."
        last = self.store.last_presence()
        if last and last["state"] == "left":
            return f"I can't see anyone. The {last['room'] if self._several_rooms else 'room'} emptied {text.humanize(last['at'])}."
        return "I can't see anyone right now."

    @route(r"(?:who|which (?:person|one)|what person)\b(?=.*\b(?:see|picture|pictures|frame|camera|video|view|shot)\b)(?! (?:took|made|sent|drew)\b)[^.?!]{3,60}(?:[.?!] .{0,40})?",
           r"(?:who|which person|what person) is (?:it|that|this|he|she|there|in there)(?: (?:person|man|woman|guy|one))?", r"who do you see(?: (?:here|there))?",
           r"who (?:just )?(?:came in|is that person|is the person)(?: .{0,30})?")
    def _who_is_it(self, voice):
        """Who a camera sees: their face tells me that on this computer. Claude can't know, and doesn't get to know."""
        people = max((r.people for r in self.house.rooms), default=0) if self.house and not self.store.ghost else 0
        if not people and re.match(r"(?:who|which person|what person) is (?:it|that|this|he|she)\b", normalise(self._said)):
            return None         # it may be about a song
        self._who_is_there = time.time()
        answer = self._anyone(voice)
        if people == 1 and "someone" in answer and "probably" not in answer and self.house.faces and not self._stranger:
            answer += " If you know who it is, say: that's, and the name."
        return answer

    @route(r"(?:could|can|might|may|is) (?:that|this|it|he|she|they|the person(?: .{2,30})?) (?:be )?(?P<name>(?!(?:a|an|the|my|your|me|you)\b)[^\W\d]+(?: [^\W\d]+)?)")
    def _could_it_be(self, voice, name):
        known = self._one_i_know(name, voice)
        people = sum(r.people for r in self.house.rooms) if self.house and not self.store.ghost else 0
        if not known or not people or self._stranger or time.time() - self._who_is_there > ABOUT_WHO:
            return None
        here = {n for r in self.house.rooms for n in r.names}
        if known in here:
            return f"Yes, that's {text.capitalize(known)}."
        return f"No, I see {text.join(text.capitalize(n) for n in here)}." if len(here) == people else f"Maybe, I can't see the face well enough. If it is, say: that's {text.capitalize(known)}."

    def _one_i_know(self, name, voice):
        """Whom a name means that was said, and maybe misheard: "chief" and "Ds IV" are Tsiv. What is typed is spelled right."""
        known = self._known_names()
        return next((n for n in known if text.same_exact(n, name)), None) or (text.heard_as(name, known) if voice and not voice.pressed else None)

    @route(r"(?:(?:no|nope)[, ]+)?(?:(?:it is |that is |he is |she is )?not (?P<wrong>[\w ]{1,20}?)[,.]? (?:but )?)?(?P<explicit>(?:the|that|this) (?:person|man|woman|guy|one|girl|boy)(?: (?:that is |who is )?(?:in|on|at) [\w ]{3,30}?)? is|(?:that|this|it|he|she)(?: is|s)?)"
           r" (?P<name>(?!(?:a|an|the|my|your|his|her|is|not|all|it|me|i|what|who|why|how|so|too|very)\b)[^\W\d]+(?: [^\W\d]+)?)(?:,? not [\w ]{1,20})?",
           r"(?P<me>(?:that|this|it)(?: is|s)? me|i am (?:the )?(?:one|person|man|woman|guy) (?:that is |who is )?(?:in|on|at) .{3,30}|i am in the (?:picture|frame|video|shot)|i'm (?:the )?(?:one|person|man|woman|guy) (?:that is |who is )?(?:in|on|at) .{3,30}|i'm in the (?:picture|frame|video|shot))")
    def _that_is_them(self, voice, name=None, wrong=None, explicit="", me=None):
        """"That's Tsiv": who the person in view is. I learn how they look from there, if it's a face I know already. A new one is asked first."""
        plain = len(explicit.split()) < 3        # not "the person in the picture is"
        asked = max([self._who_is_there, *(r.arrived_at for r in (self.house.rooms if self.house else ()))])
        if (plain and not (me and "in" in me.split()) and time.time() - asked > ABOUT_WHO) or self.store.ghost or not self.house or not self.house.faces:
            return None
        known = (voice.name or "").lower() if me and voice else self._one_i_know(name, voice) if name else ""
        if not me and not known and plain and not wrong and not re.search(rf" {re.escape(text.capitalize(name))}\b", self._said):
            return None         # "that's great", and not "that's Maria"
        people = max((r.people for r in self.house.rooms), default=0)
        if not people:
            return "I can't see anyone right now." if known or me else None
        if people > 1:
            return "I can see more than one person, so I don't know whom you mean. Say it again when they're alone in the picture."
        if not known:
            return "And you are? Say: that's, and your name." if me else self._learn_their_face(voice, name)
        who = text.capitalize(known)
        if known not in self.store.faces():
            return self.learn_face(known) if voice and text.same_exact(voice.name, known) else self._learn_their_face(voice, known)
        try:
            self._may_change(voice)
            self._may_look_like(voice, known)
        except CheddarError:
            return f"I can't tell by your voice who you are, and {who}'s face may turn things off here. Type it to me, and I'll learn it."
        try:
            self.house.learn_face(known)
        except CheddarError as error:
            if "looks like" in str(error):
                return str(error)
            return f"Okay, {who}, while they stay there. I can't see the face well enough to learn it, so tell me again when they look at the camera." if self.house.name_person(known) else str(error)
        self.house.name_person(known)
        return f"Okay, {who}. I've learned how they look from here."

    def _people_in(self, room):
        """'Tsiv and someone I don't know'"""
        names = [text.capitalize(n) if n in room.recognised else f"someone who is probably {text.capitalize(n)}" for n in room.names]
        others = room.people - len(names)
        if others > 0:
            unknown = " I don't know" if room.stranger else ""
            names.append((("someone" + (" else" if names and not unknown else "")) if others == 1 else f"{others} {'other ' if names else ''}people") + unknown)
        return text.join(names)

    # -- putting things right ------------------------------------------------------------------------------

    def _wrongly(self, name):
        """The thing in view, or last seen, that goes by a name the user says is wrong. Things being held come first."""
        rows = [r for r in self.store.objects() if r["name"] not in FURNITURE and text.match_strength(name, r["name"]) == STRONG]
        held = {t.object_id for w in (self.house.watchers if self.house else ()) for t in w.world.confirmed() if t.carried}
        return min(rows, key=lambda r: (r["id"] not in held, not in_view(r), -r["last_seen"]), default=None)

    @route(r"(?:no,? )?(?:that|this|it|the .+?)(?: is not| isn't) (?:an|a|my|the|some) (?P<wrong>.+?)[,.;]? "
           r"(?:but |it is |that is |this is )+(?:(?:an|a|my|the|some) )?(?P<name>.+)",
           r"(?:no,? )?(?:that|this|it) is (?:(?:an|a|my|the|some) )?(?P<name>.+?),? (?:and )?not (?:an|a|my|the|some) (?P<wrong>.+)",
           r"(?:that|this|the) (?P<wrong>.+?) is (?:actually|in fact) (?:(?:an|a|my|the) |(?=[^\W\d]+'s ))(?P<name>.+)")
    def _correct(self, voice, wrong, name):
        row = self._wrongly(text.strip_article(wrong))
        if row is None or NOT_OBJECTS.search(name) or re.match(r"(?:in|on|at|by|under|behind|near|next|over|from|with|for) ", name):
            return None
        if re.fullmatch(r"(?:mine|yours|ours|his|hers|theirs)", name):
            return f"Whose is it? Say, for example: that's not my {row['name']}, it's Maria's {row['name']}."
        self._may_change(voice)
        owner = next((n for n in (*self.store.faces(), *(p[0] for p in self.store.people())) if text.same_exact(f"{n}s", name)), None)
        if owner or re.fullmatch(r"[^\W\d]+'s", name):  # "that's not my wallet, it's Maria's"
            name = f"{owner or name[:-2]}'s {text.strip_article(wrong)}"
        name = self.stored_name(name)
        if self.house:
            self.house.correct(row["id"], name)
        else:
            self.store.rename_object(row["id"], name)
        return Reply(f"Thanks. That's {text.a(name)}, then.", row["snapshot"])

    @route(r"(?:that|this|it)(?: is not| isn't) (?:my|our) (?P<wrong>[^,]+)")
    def _not_mine(self, voice, wrong):
        row = self._wrongly(text.strip_article(wrong))
        return row and f"What is it, then? Say, for example: that's not my {row['name']}, it's Maria's {row['name']}."

    @route(r"(?:that|this|it)(?: is not| isn't) (?:a|an) (?P<wrong>[^,]+)", r"ignore (?:the|that|this) (?P<wrong>.+)",
           r"(?:no,? )?(?:there is|i have|i am wearing|i'm wearing) no (?P<wrong>[^,]+?) (?P<here>(?:on|around|in) (?:my|his|her|their|our) (?:head|neck|face|ears?|eyes|hands?|arms?|wrists?|chest|body|hair|fingers?|shoulders?|laps?|back))")
    def _not_a_thing(self, voice, wrong, here=""):
        row = self._wrongly(text.strip_article(wrong))
        if here and row is not None and not in_view(row):
            return None         # it may well be gone from there
        if row is None:
            return None
        self._may_change(voice)
        may_delete = voice is None or voice.tier == "bypass"
        if row["name"] in self.store.known() or row["important"] or row["source"] == "told":
            self._need_bypass(voice, "delete things")  # somebody cares about this one
        name = text.singular_phrase(row["name"])
        if self.house:
            self.house.dismiss(row["id"], forget=may_delete)
        elif may_delete:
            self.store.remove_object(row["id"])
        if not may_delete:
            return f"Okay, I'll ignore things that look like that {name}. You can delete what I noted about it on the Memory page."
        self._forgotten()
        return (f"Okay, I've dropped that {name} and I'll ignore things that look like it. "
                "If you tell me what it really is, I'll learn it.")

    @route(r"(?:no,? )?i(?: only| just)? have (?:only |just )?one (?P<name>.+)",
           r"(?:no,? )?(?:there is|it is|that is) (?:only|just) one (?P<name>.+)",
           r"(?:no,? )?(?:they are|those are|these are|it is|that is) (?:all |both )?the same (?P<name>.+)")
    def _only_one(self, voice, name):
        name = text.strip_article(name)
        if re.search(r"\band\b", name):
            return None  # "I have one phone and one laptop"
        rows = [r for r in self.store.objects() if r["name"] not in FURNITURE and text.match_strength(name, r["name"]) == STRONG]
        if not rows:
            return None
        if len({r["name"] for r in rows}) > 1:
            return f"I know {text.join(sorted({your(r['name']) for r in rows}))} as different things. You can join them on the Memory page."
        self._may_change(voice)
        if len(rows) == 1:
            self.store.describe(rows[0]["name"], one=True)
            return f"That's what I have too. {self._seen_sentence(rows[0])}"
        rows.sort(key=lambda r: (not r["visible"], -r["last_seen"]))
        others = [r["id"] for r in rows[1:]]
        if self.house:
            self.house.merge(rows[0]["id"], others, only_one=True)
        else:
            self.store.merge_objects(rows[0]["id"], others)
        return f"Okay. I had counted {len(rows)}, and I've joined them into one. {self._seen_sentence(self.store.object(rows[0]['id']))}"

    @route(r"rename (?:my |the )?(?P<old>.+?) (?:to|as) (?P<new>.+)")
    def _rename(self, voice, old, new):
        self._may_change(voice)
        old = self._proper(text.strip_article(old))
        names = {r["name"] for r in self.store.objects()} | {n for n in self.store.known() if n}
        match, strength = text.best_match(old, sorted(names))
        if strength != STRONG:
            return f"I don't know anything called {old}."
        new = self.new_name(match, new)
        (self.house or self.store).rename(match, new)
        return f"Okay, {your(match)} is now called {new}."

    # -- pictures now, names later --------------------------------------------------------------------------

    @route(r"(?:remember|save|capture|screenshot|photograph|memori[sz]e|store|keep|note)(?: down)? (?:this|that)"
           r"(?: (?:item|thing|object|one|stuff))?(?: for (?:later|me))?"
           r"(?:,? (?:it is|this is|that is|as|called|which is) (?P<note>.+))?",
           r"(?:take|grab|get|make) (?:a|some) (?:picture|photo|snapshot)s?(?: of (?:this|it|that)(?: (?:item|thing|object))?)?"
           r"(?: for later)?(?:,? (?:it is|this is|that is|as|called) (?P<note>.+))?")
    def _capture(self, voice, note=None):
        self._may_change(voice)
        if self.store.ghost:
            raise GhostModeError
        note = self.stored_name(note) if note else ""
        if not self._can_look() or self.house.capture(note) is None:
            return NO_CAMERA
        named = f" I've put {note} as its name." if note else ""
        return f"Got it. Turn it slowly while I take two more pictures.{named} You can draw a box around it on the Memory page later."

    # -- categories ----------------------------------------------------------------------------------------

    @route(r"(?:put|file|sort|move|add) (?P<name>.+) (?:under|into|in|to) (?:the |my )?(?P<category>.+?) (?P<sure>category|group|folder)",
           r"(?:put|file|sort|move|add) (?P<name>.+) (?:under|into|in|to) (?:the )?(?P<sure>category|group) (?P<category>.+)",
           r"(?:put|file|sort) (?P<name>.+) under (?P<category>(?!the |my |a )[^ ]+(?: [^ ]+)?)",
           r"(?P<name>.+) (?P<remark>is) (?:a kind of|a type of|one of my|one of the|a|an) (?P<category>.+)",
           r"(?:add|move) (?P<name>.+) to (?:the |my )?(?P<listed>.+)")
    def _categorise(self, voice, name, category=None, sure=None, listed=None, remark=None):
        mine = re.match(r"(?:my|the|our) |[^\W\d]+'s ", name)
        if listed:
            category = sure = self._category(listed)
        if not category or NOT_OBJECTS.search(category) or not sure and not self._category(category) and NOT_A_KIND.search(category):
            return None
        name = self._proper(text.strip_article(name))
        match, strength = text.best_match(name, [n for n in self.store.known() if n])
        if strength != STRONG:
            if self._category(category) and (mine or not remark) and not NOT_OBJECTS.search(name) and not re.match(r"(?:that|this|it|he|she|there|what|who|which)\b", name):
                return f"I don't know {your(name)} yet. Hold it up and say: teach {name}. Then I can put it under {self._category(category)}."
            return None
        self._may_change(voice)
        before = self.store.known()[match]["category"]
        if before and not sure and not self._category(category):  # "Tsiv's mod is a gift" is a remark, not an order
            return f"I have {your(match)} under {before}. To change that, say: put {match} under {category}."
        category = self._category(category) or text.singular_phrase(text.tidy_name(category))
        self.store.describe(match, category=category)
        if self.house:
            self.house.refresh()
        others = [n for n in self._members(category) if n != match]
        return (f"Okay, {your(match)} is filed under {category}"
                + (f", with {text.join(map(your, others))}." if others else "."))

    @route(r"(?:what|which) (?P<name>.+?) (?:do i have|have i got|do you know(?: about)?|are there)",
           r"(?:list|show me)(?: all)? (?:my|the) (?P<name>.+)", r"what is (?:in|under) (?:the )?(?:category )(?P<name>.+)")
    def _list_category(self, voice, name):
        category = self._category(name)
        if not category:
            return None
        members = self._members(category)
        return f"You have {text.pluralize(len(members), category)} on record: {text.join(map(your, members))}."

    @route(r"what (?:categories|groups) (?:do i have|do you know|are there)", r"list (?:my |all |the )?(?:categories|groups)")
    def _categories(self, voice):
        counts = Counter(k["category"] for k in self.store.known().values() if k["category"])
        if not counts:
            return "None yet. Say, for example: Tsiv's mod is a vape, or put it under a category on the Memory page."
        return "I have " + text.join(f"{c} ({text.pluralize(n, 'thing')})" for c, n in sorted(counts.items())) + "."

    @route(r"(?P<undo>stop keeping|don't keep|do not keep) (?P<name>.+) (?:private|secret)",
           r"(?:keep|make) (?P<name>.+) (?:private|secret)(?P<undo>)")
    def _private(self, voice, name, undo=None):
        self._need_bypass(voice, "change what is private")
        name = self._proper(text.strip_article(name))
        category = self._category(name)
        row, strength = self.store.find_object(name)
        if category:
            names = self._members(category)
        else:
            names = [name := row["name"] if strength == STRONG else self.stored_name(name)]
        for n in names:
            self.store.describe(n, private=not undo)
        return (f"Okay, friends can ask about {your(name)} again." if undo else
                f"Okay, I won't tell a friend's Cheddar about {your(name)}.")

    # -- reading ----------------------------------------------------------------------------------------------

    @route(r"read (?:this|that|it)(?: (?:label|text|sign|letter|note|page))?(?: (?:out loud|aloud|to me|for me|out))*",
           r"what does (?:this|that|it|the label|the text) say", r"what is written (?:here|on (?:this|that|it))")
    def _read(self, voice):
        if self.store.ghost:
            raise GhostModeError
        frame = self._best_view()
        if frame is None:
            return NO_CAMERA
        if not self.brain:
            return "I need Claude for that. You can enter a key on my Settings page."
        answer = self.brain.read(frame)
        if not answer["text"]:
            return "I can't make out any writing. Hold it closer to the camera, flat and well lit."
        return ("It says: " if answer["sure"] else "It's hard to read, but I think it says: ") + answer["text"]

    # -- editing memory ----------------------------------------------------------------------------------

    @route(r"(?:add|track|keep track of|keep an eye on|watch (?:out )?for) (?P<name>.+)")
    def _add(self, voice, name):
        if NOT_OBJECTS.search(name):
            return None
        self._may_change(voice)
        name = text.strip_article(name)
        row, new = self.store.add_told_object(name)
        if not new:
            return f"I already know about {your(row['name'])}. {self._seen_sentence(row)}"
        return f"Okay, I'll keep track of {your(name)}. I haven't seen {'them' if text.is_plural(name) else 'it'} yet."

    @route(r"(?:forget|delete|erase|wipe|clear) (?:everything|all(?: of it)?|your memory|all your memories|the database)(?: you know)?")
    def _forget_all(self, voice):
        if self.store.ghost:
            raise GhostModeError
        self._need_bypass(voice, "erase my memory")
        self.pending = ("forget everything", time.time() + 30, None)
        return "That erases every object, every drawer, every face and every picture, for good. Are you sure?"

    @route(r"forget what (?:i|we|you)(?: have|'ve)?(?: just)? (?:said|told you|asked)(?: .*)?", r"forget (?:this|that|our) conversation")
    def _forget_talk(self, voice):
        self._forgotten()
        return "Okay, I've forgotten the conversation. To delete something I know, say forget and its name."

    @route(r"(?:stop trusting|distrust|unenroll) (?P<name>.+)", r"(?:forget|delete|remove|unlearn) (?P<name>[^\W\d]+?)(?:'?s)? voice")
    def _distrust(self, voice, name):
        self._need_bypass(voice, "remove people")
        if name == "my":
            if voice is None or not voice.name:
                return "Whose voice? Say, for example: forget Maria's voice."
            name = voice.name
        name = text.strip_article(name)
        if text.same_exact(name, self.store.get_state("owner", "")) and not (voice and text.same_exact(voice.name, name)):
            self._need_the_owner(voice, "take that away")
        if not self.store.remove_person(name):
            return f"I don't know a voice called {name}."
        return f"Okay, I've forgotten {name.title()}'s voice."

    @route(r"(?:unlearn|forget what|forget how) (?P<name>.+?)(?: looks?(?: like)?)?")
    def _unlearn(self, voice, name):
        self._need_bypass(voice, "delete things")
        name = text.strip_article(name)
        match, strength = text.best_match(name, list(self.store.taught()))
        if strength != STRONG:
            return f"You haven't taught me {your(name)}."
        (self.house or self.store).forget_taught(match)
        return f"Okay, I've forgotten what {your(match)} looks like."

    @route(r"(?:remove|forget|delete|stop tracking|untrack)(?: about)? (?P<name>(?!.*\bbypass\b).+?)(?: from the list)?")
    def _remove(self, voice, name):
        if self.store.ghost:
            raise GhostModeError
        if re.fullmatch(r"(?:this|that|it|these|those|them)(?: one| thing| item)?", name):
            return "Which thing? Say, for example: forget my wallet. Or right-click it on my web page."
        self._need_bypass(voice, "delete things")
        every = re.match(r"(?:all|both|every)(?: of)? (?:my |the )?", name)
        name = text.strip_article(name[every.end():] if every else name)
        place = None
        row, strength = self.store.find_object(name)
        if not (row and text.same_exact(row["name"], name)):
            thing, place = split_place(name)
            if place:
                name = thing
                row, strength = self.store.find_object(name, place)
        told = [i for i in self._search_stashes(name)[0] if not place or text.match_strength(place, i["place"]) == STRONG]
        if strength == STRONG:
            same = [r for r in self.store.objects() if r["name"] == row["name"]
                    and (not place or set(text.tokens(place)) <= set(text.tokens(r["place"])))]
            if len(same) > 1 and not every:
                where = Counter(r["place"] or "somewhere I haven't seen" for r in same)
                listed = text.join(f"{n if n > 1 else 'one'} {spot}" for spot, n in where.items())
                return (f"I know of {text.pluralize(len(same), row['name'])}: {listed}. "
                        f"Say where the one to forget is, or say forget all my {text.pluralize(2, row['name'])[2:]}.")
            for r in same:
                self._drop(r["id"])
            if row["name"] in self.store.taught() and not any(r["name"] == row["name"] for r in self.store.objects()):
                (self.house or self.store).forget_taught(row["name"])
            self._forgotten()
            extra = " If I see it again I'll start over." if row["source"] == "seen" else ""
            what = your(row["name"]) if len(same) == 1 else f"all {text.pluralize(len(same), row['name'])}"
            return f"Okay, I've forgotten {what}.{extra}"
        if len(told) == 1:
            self.store.take_stash_item(told[0]["id"], told[0]["quantity"])
            self._forgotten()
            item = told[0]
            what = your(item["name"]) if item["quantity"] == 1 else f"the {self._item(item)}"
            return f"Okay, I've forgotten {what} {inventory.spot(told[0]['place'])}."
        if told:
            return f"I know of more than one: {text.join(self._item(i) + ' ' + inventory.spot(i['place']) for i in told)}. Which one?"
        if place:
            return f"I don't know about any {name} there, so I haven't forgotten anything."
        taught, how = text.best_match(name, list(self.store.taught()))
        if how == STRONG:
            (self.house or self.store).forget_taught(taught)
            self._forgotten()
            return f"Okay, I've forgotten what {your(taught)} looks like."
        if row is not None:
            return f"I don't have {text.a(name)}. Did you mean {your(row['name'])}?"
        return f"I don't know about any {name}, so there was nothing to forget."

    def _drop(self, object_id):
        if self.house:
            self.house.forget_object(object_id)
        else:
            self.store.remove_object(object_id)

    @route(r"(?:stop reminding|don't remind) me about (?P<name>.+)")
    def _unremind(self, voice, name):
        self._may_change(voice)
        row, strength = self.store.find_object(text.strip_article(name))
        if strength != STRONG or not row["important"]:
            return f"I wasn't reminding you about {your(text.strip_article(name))}."
        self.store.set_important(row["id"], False)
        return f"Okay, no more reminders about {your(row['name'])}."

    @route(r"remind me (?:to take|to bring|about) (?P<name>.+) (?:when|if|before) (?:i|we) (?:leave|go out|go)(?: .*)?",
           r"remind me (?:about|to take|to bring|of) (?P<name>.+)", r"don't let me forget (?P<name>.+)")
    def _remind(self, voice, name):
        self._may_change(voice)
        name = text.strip_article(re.sub(r"(?: as well| too| also)+$", "", name))
        row, strength = self.store.find_object(name)
        if strength != STRONG:
            row, _ = self.store.add_told_object(name)
        self.store.set_important(row["id"])
        them = "them" if text.is_plural(row["name"]) else "it"
        warning = "" if self.house else " I need a camera for that, and I don't have one right now."
        return f"Okay. If you leave the {self.room} while I can still see {your(row['name'])}, I'll mention {them}.{warning}"

    # -- drawers and boxes ----------------------------------------------------------------------------------

    def _put_there(self, place, name, quantity, about, all_of_them=False):
        """"My wallet is in the safe": there isn't one more wallet, that is just where it is. Returns a note about what changed."""
        same = [i for i in self.store.stash_items() if text.same_exact(i["name"], name) and (
            not about or sorted(text.tokens(i["description"])) == sorted(text.tokens(about)))]
        here = next((i for i in same if text.same_exact(i["place"], place)), None)
        if here:
            count = quantity if quantity > 1 else here["quantity"]
            self.store.take_stash_item(here["id"], here["quantity"])
            self.store.add_stash_items(place, [(here["name"], count, here["description"])])
            return text.pluralize(count, here["name"]), ""
        moved = same[0] if len(same) == 1 and (all_of_them or same[0]["quantity"] == quantity) else None
        if moved:
            quantity = moved["quantity"]
            self.store.take_stash_item(moved["id"], moved["quantity"])
            name, about = moved["name"], moved["description"]
        self.store.add_stash_items(place, [(name, quantity, about)])
        return (text.pluralize(quantity, name) + (f" ({about})" if about else ""),
                f" So not {inventory.spot(moved['place'])} any more." if moved else "")

    def _remember_stash(self, place, raw, state=False):
        items = inventory.parse_items(raw)
        if not items:
            return Reply("I heard a place but not what's in it. Try: in the bed drawer I have three HDMI cables.")
        items = [(self.stored_name(n) if "'" in n else n, q, d) for n, q, d in items]  # "Tsiv's mod", as it is spelled already
        if state:
            all_of_them = len(items) == 1 and text.is_plural(raw) and inventory.quantity(raw)[0] is None
            done = [self._put_there(place, *item, all_of_them) for item in items]
            return Reply(f"Got it. {text.capitalize(inventory.spot(place))}: {text.join(said for said, _ in done)}.{''.join(note for _, note in done)}")
        saved = self.store.add_stash_items(place, items)
        said = [text.pluralize(q, n) + (f" ({d})" if d else "") for n, q, d in items]
        now = {i["id"]: i for i in self.store.stash_items()}
        more = [self._item(now[i]) for i, added in saved if now[i]["quantity"] > added]
        total = f" With what you'd told me before, that makes {text.join(more)}." if more else ""
        return Reply(f"Got it. {text.capitalize(inventory.spot(place))}: {text.join(said)}.{total}")

    @route(r"(?:list|show me|what are|what is in) (?:my |all my |all the |the )?(?:stashes|stash|drawers and boxes)",
           r"what places do you know(?: about)?")
    def _stashes(self, voice):
        stashes = self.store.stashes()
        if not stashes:
            return "You haven't told me about any yet. Try: in the bed drawer I have three HDMI cables."
        return "You've told me about " + text.join(f"{inventory.spot(s['name']).removeprefix('in ')} ({text.pluralize(s['kinds'], 'item')})" for s in stashes) + "."

    @route(r"what (?:is|are|do i have|have i got|did i put|do i keep) (?P<prep>in|inside|on top of|on|under|behind|at) (?P<place>.+)")
    def _inside(self, voice, prep, place):
        place = text.strip_article(place)
        if place == "room" or place in self._rooms():
            return self._room(voice, None if place == "room" else place)
        stash, strength = text.best_match(place, self.store.stashes(), name=lambda s: s["name"])
        lines = []
        if strength == STRONG:
            items = self.store.stash_items(stash["id"])
            lines.append(f"You have {text.join(self._item(i) for i in items)} {inventory.spot(stash['name'])}.")
        closed = re.search(r"drawer|cupboard|cabinet|box|bag|closet|wardrobe", place)  # I can't see into those
        here = [r for r in self.store.in_view() if not closed and r["name"] not in FURNITURE and r["place"]
                and (prep != "on" or r["place"].startswith("on "))
                and text.match_strength(place, re.split(r" the ", r["place"].split(",")[0])[-1]) == STRONG]
        if here:
            lines.append(self._can_see(here, " there"))
        if lines:
            return " ".join(lines)
        if stash is not None:
            return f"You haven't told me about the {place}. The closest place I know is {inventory.spot(stash['name']).removeprefix('in ')}."
        if self.house or self.store.stashes():
            known = f"I don't know what's {inventory.spot(place)}."
            return known if re.search(r"drawer|box|shelf|closet|cupboard|cabinet|bag|desk|table|bed", place) else None
        return None

    @route(r"(?:i )?(?:took|used(?! to\b)|grabbed|removed|gave away|threw away|lost|am taking|'m taking) (?P<what>.+)")
    def _took(self, voice, what):
        what = re.sub(r" (?:out|away)$", "", what)
        place = None
        split = re.fullmatch(r"(.+?) (?:out of|from|in) (?:the |my )?(.+)", what)
        if split:
            what, place = split.groups()
        everything = re.match(r"(?:all|both)(?: of)? (?:the |my )?", what)
        count, name = inventory.quantity(what[everything.end():] if everything else what)
        name = re.sub(r"^of (?:the |my )?", "", name)
        told, near = self._search_stashes(name)
        if place:
            told = [i for i in told if text.match_strength(place, i["place"]) == STRONG]
        if not told:
            if near and count:
                return (f"I don't have a record of any {name}. The closest is {self._item(near[0])} {inventory.spot(near[0]['place'])}, "
                        "and I haven't changed it.")
            return None  # "I took the bus"
        self._may_change(voice)
        if len(told) > 1:
            return f"Which one? You have {text.join(self._item(i) + ' ' + inventory.spot(i['place']) for i in told)}."
        item = told[0]
        if everything:
            count = item["quantity"]
        if not count and item["quantity"] > 1 and text.is_plural(name):
            return (f"How many? You told me about {self._item(item)} {inventory.spot(item['place'])}. "
                    f"Say, for example: I took one {text.singular_phrase(item['name'])}.")
        count = count or 1
        left = self.store.take_stash_item(item["id"], count)
        if count > item["quantity"]:
            return (f"You'd only told me about {text.pluralize(item['quantity'], item['name'])} {inventory.spot(item['place'])}, "
                    "so I now have none left there.")
        if left:
            return f"Updated. {text.pluralize(left, item['name'])} left {inventory.spot(item['place'])}."
        return f"Updated. That was the last {text.singular_phrase(item['name'])} {inventory.spot(item['place'])}."

    @route(r"i(?:'ve| have)?(?: just)? moved (?P<name>(?:my|the|our|a|an|all|both|some|\d+|one|two|three|four|five|[^\W\d]+'s) .+)")
    def _moved(self, voice, name):
        match = re.fullmatch(r"(.+?)(?: from (?:the |my |our )?(.+?))? (?:to )?"
                             r"(to|into|onto|in|inside|on top of|on|under|underneath|behind) (?:the |my |our )?(.+)", name)
        if match:
            name, source, prep, place = match.groups()
            if prep in ("onto", "on top of") or prep == "to" and SURFACE.search(place):
                prep = "on"
            if prep in ("on", "under", "underneath", "behind"):
                place = f"{prep} the {place}"
            self._may_change(voice)
            every = re.match(r"(?:all|both)(?: of)? (?:my |the )?", name)
            count = 2 if name.startswith("both ") else inventory.quantity(name)[0]
            items = inventory.parse_items(name[every.end():] if every else name)
            if not items:
                return None
            if len(items) == 1:
                told = [i for i in self._search_stashes(items[0][0])[0] if not text.same_exact(i["place"], place)]
                if source:
                    told = [i for i in told if text.match_strength(source, i["place"]) == STRONG]
                if len(told) > 1:
                    return f"Which one? You have {text.join(self._item(i) + ' ' + inventory.spot(i['place']) for i in told)}."
                noun, _, about = items[0]
                if told:
                    old = told[0]
                    noun, about, count = old["name"], old["description"], count or old["quantity"]
                    self.store.take_stash_item(old["id"], min(count, old["quantity"]))
                elif not count and text.is_plural(name) and not PAIRS.search(name):
                    return f"How many? Say, for example: I moved 2 {text.pluralize(2, noun).split(' ', 1)[1]} {match[3]} the {match[4]}."
                items = [(noun, count or 1, about)]
            self.store.add_stash_items(place, items)
            what = text.join(your(n) if q == 1 else f"your {text.pluralize(q, n)}" for n, q, _ in items)
            return f"Got it. I've noted {what} {inventory.spot(place)}."
        name = text.strip_article(name)
        looked = self._look_for(name) if self._can_look() else None
        if looked:
            return Reply(f"Thanks for telling me. {looked.text}", looked.snapshot)
        them = "them" if text.is_plural(name) else "it"
        return f"Okay. I can't see {them} from here. Where to? Say, for example: I moved my {name} to the desk drawer."

    # -- teaching ---------------------------------------------------------------------------------------------

    @route(r"(?:teach(?: you)?|learn|memori[sz]e|remember) (?:this(?: is)? )(?P<name>.+)",
           r"(?:teach(?: you)?|learn|memori[sz]e) (?P<name>.+)", r"this is called (?P<name>.+)",
           r"(?P<claim>that|this) is (?P<name>(?:my|[^\W\d]+'s) (?!.*\b(?:bypass|trusted|face|place|home|car|dog|cat)\b).+)")
    def _teach(self, voice, name, claim=None):
        if claim and not self._is_a_claim(claim, name):
            return None
        if NOT_OBJECTS.search(re.sub(r"^my ", "", name)):
            return None
        self._may_change(voice)
        if self.store.ghost:
            raise GhostModeError
        name = self.stored_name(re.sub(r"^(?:as|about) ", "", name))
        if not self._can_look():
            return NO_CAMERA
        learned = self.house.teach_everywhere(name)
        if learned is None:
            return "I couldn't pick out what you're showing me. Hold it nearer the middle of the picture and say it again."
        file, count, cameras = learned
        several = f" {text.capitalize(text.number(cameras))} cameras saw it at once." if cameras > 1 else ""
        return Reply(self.taught_sentence(name, count) + several, file)

    def _is_a_claim(self, claim, name):
        """"That's Maria's phone" says whose a thing is; "that's today's news" doesn't."""
        owner = re.match(r"([^\W\d]+)'s (?=.)", name)
        if re.search(r"\b(?!ring|string|clothing|\w*(?:ear|key)ring)\w{3,}ing$", name):
            return False  # "that's Maria's phone ringing"
        if not owner:
            return True
        owner = owner[1]
        if owner in text.FAMILY or claim == "this":
            return not re.fullmatch(r"today|yesterday|tomorrow|tonight|god|heaven|life|nature|world|(?:no|any|every|some)(?:body|one)|who|let|it|he|she|"
                                    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day|(?:week|month|year|morning|evening|night|season)", owner)
        names = [*self.store.faces(), *(p[0] for p in self.store.people()), *(re.sub(r"'s? .*", "", n) for n in
                 [*self.store.known(), *(r["name"] for r in self.store.objects()), *(i["name"] for i in self.store.stash_items())] if "'" in n)]
        return any(text.same_exact(n, owner) for n in names) or bool(self.friends and self.friends.named(owner))

    def stored_name(self, name):
        """The name to file something under: the way it is spelled already, if it is known."""
        name = text.tidy_name(name)[:60]
        return next((n for n in self.store.known() if text.same_exact(n, name)), name)

    def new_name(self, old, name):
        """The name to rename `old` to. If it is only another spelling of `old`, that spelling is what was asked for."""
        stored = self.stored_name(name)
        return text.tidy_name(name)[:60] if stored == old else stored

    @staticmethod
    def taught_sentence(name, count):
        if count < 3:
            return (f"Okay, I've had {text.pluralize(count, 'look')} at {your(name)}. Turn it a little and teach me again, "
                    "three angles is about right.")
        return f"Okay, I've had {count} looks at {your(name)}. That should be enough to recognise it."

    @route(r"what (?:have i taught you|did i teach you|do you know by sight)", r"list taught(?: objects)?")
    def _taught(self, voice):
        looks = Counter(e["name"] for e in self.store.examples() if e["name"])
        if not looks:
            return "Nothing yet. Hold something up and say teach, then its name."
        return "You've taught me " + text.join(f"{your(n)} ({text.pluralize(c, 'look')})" for n, c in looks.items()) + "."

    # -- people -----------------------------------------------------------------------------------------------------

    def _my_owner(self):
        """The name of my owner, if I know it: chosen, or the only face or the name of this Cheddar."""
        faces = list(self.store.faces())
        return self.store.get_state("owner", "") or (faces[0] if len(faces) == 1 else "")

    def _known_names(self):
        """Names of people that somebody may be saying."""
        return list(dict.fromkeys(n.lower() for n in (self.store.get_state("owner", ""), *self.store.faces(), *(p[0] for p in self.store.people())) if n))

    @route(r"(?:hey |hi |hello )?(?:this is|here is|that is|remember|learn|save) my voice(?: please)?(?:,? (?:please )?remember me)?")
    def _my_voice(self, voice):
        """Without a name, which speech recognition may not get right: whose voice should it be but my owner's?"""
        who = self._my_owner()
        if voice is None:
            return "I learn people by their voice, so that one has to be said out loud."
        if voice.name and voice.tier:
            return f"I know your voice, {text.capitalize(voice.name)}."
        if self.store.people() and who and self.is_the_owner(voice):        # I see their face, so it's the voice that I know too little of
            return self._save_voice(who, "bypass", voice)
        if self.store.people():
            return "Someone I already know has to introduce you to me."
        return self._save_voice(who, "bypass", voice) if who else "What's your name? Say, for example: this is Ana, bypass."

    @route(r"(?:no,? )?(?:i said|i am|i'm|im|it is|it's|my name is|the name is|call me) (?P<name>[^\W\d]+),?(?: and)? not (?P<wrong>[^\W\d]+)")
    def _other_name(self, voice, name, wrong):
        """"I'm Tsiv, not Deceived": the voice stays, and gets the right name."""
        people = self.store.people()
        old = next((p for p in people if text.same_exact(p[0], wrong)), None)
        if not old or voice is None:
            return None
        if voice.name != old[0] and voice.tier != "bypass":
            raise CheddarError("I only change that name for the person it belongs to.")
        name = text.heard_as(name, [n for n in self._known_names() if not text.same_exact(n, wrong)]) or name
        if any(text.same_exact(p[0], name) for p in people):
            return f"I know another voice called {text.capitalize(name)} already."
        if old[1] != "bypass" and any(text.same_exact(n, name) for n in self._known_names()):
            raise CheddarError(f"Only a bypass voice can become {text.capitalize(name)}, since I know somebody with that name.")
        self.store.enroll(name, old[1], old[2])
        self.store.remove_person(old[0])
        return f"Sorry, {text.capitalize(name)}. I've changed it."

    @route(r"(?:this is|i am|i'm|im|meet),? (?P<rest>.*\b(?:bypass|trusted)\b.*)", r"(?:this is|i am|i'm|im|my name is),? (?P<only>[^\W\d]+)")
    def _enroll(self, voice, rest=None, only=None):
        if only and time.time() - self._asked_who > 90:
            return None
        rest = rest or f"{only} bypass"
        name = introduced(rest)
        if not name:
            return None if re.search(r"\b(?:not|isn't|never)\b", rest) else self._my_voice(voice) if self._my_owner() else "What's your name? Say, for example: this is Ana, bypass."
        name = text.heard_as(name, self._known_names()) or name
        tier = "bypass" if "bypass" in rest else "trusted"
        if re.search(r"\b(?:not|isn't|never)\b", rest):
            return None
        if voice is None:
            return "I learn people by their voice, so that one has to be said out loud."
        people = self.store.people()
        if any(t == "bypass" for _, t, _ in people):
            if voice.tier != "bypass":
                raise CheddarError("Someone who already has bypass has to introduce new people to me.")
        elif people and not voice.tier:
            raise CheddarError("Someone I already know has to introduce new people to me.")
        third_person = re.search(r"\b(?:he|she|they|he's|she's|they're)\b", rest)
        if (voice.name and voice.name.lower() != name) or third_person:
            # The person talking is not the person being introduced, so do not store this voice under that name.
            self.pending = ("enroll", time.time() + 60, (name, tier, voice.name))
            return f"Okay. {name.title()}, say: hey Cheddar, this is my voice, please remember me."
        return self._save_voice(name, tier, voice)

    @route(rf"{_WHO} (?:is|gets|has) (?:now |also )?(?P<tier>bypass|trusted)(?: now)?{_FOR}", rf"(?:give|make|let) {_WHO} (?P<tier>bypass|trusted){_FOR}",
           rf"{_WHO} (?:also )?(?:counts|can count) as (?:an |my |your |the )?owner(?: too| as well)?{_FOR}", rf"(?:let )?{_WHO}'s face (?:count|counts|can count) as (?:mine|(?:an |my |your |the )?owner(?:'s)?)(?: too| as well)?{_FOR}")
    def _set_tier(self, voice, name, tier="bypass", span=None, till=None, day=None, late=None):
        """Change what somebody I already know may do. With bypass their voice may delete things, and their face counts as my owner's."""
        known = next((p for p in self.store.people() if p[0].lower() == name), None)
        face, who = name in self.store.faces(), text.capitalize(name)
        if not known and not face:
            if tier == "trusted":
                return None
            return f"I don't know {who} yet. Say: remember {who}'s face. Then say this again."
        if tier == "trusted" and not known and name not in self.bypassed():
            return f"For that I need to know {who}'s voice. {who}, say: this is {who}, trusted."
        if tier == "trusted" or name == self.store.get_state("owner", "") or not face:
            self._need_bypass(voice, "change who I trust")
            if span or till:
                return f"I can only do that for a while when I know {who}'s face." if tier == "bypass" else "I can't do that for a while, only for good."
            if tier == "trusted" and name in self.bypassed():
                self._need_the_owner(voice, "take that away")
                self.set_bypass(name, False)
            if known:
                self.store.enroll(known[0], tier, known[2])
            if tier == "bypass" and not face:
                return f"Okay, {who} is bypass now, by voice. For their face to count too, say: remember {who}'s face. Then say this again."
            return f"Okay, {who} is {tier} now."
        self._need_the_owner(voice, "let somebody else count as my owner")
        until = self._end_of(span, till, day or late) if span or till else 0
        if until is None:
            return "I didn't understand until when. Say, for example: for 3 hours, or until 11 tonight."
        self.set_bypass(name, True, until)
        if known and not until:
            self.store.enroll(known[0], tier, known[2])
        return f"Okay, {who} counts as my owner now, like you{', until ' + self._until(until) if until else ''}."

    @staticmethod
    def _end_of(span, till, tomorrow):
        """The moment at which "for 3 hours", "today", "until Sunday" or "until 11 tonight" is over. A day counts to its end."""
        now = datetime.datetime.now()
        midnight = datetime.datetime.combine(now.date(), datetime.time())
        if span and re.fullmatch(when.SPAN, span):
            return time.time() + when.span(span)
        words = (span or till).split()[-1]
        if words == "night" or (span or till) == "tonight":
            return (midnight + datetime.timedelta(days=now.hour >= 6, hours=6)).timestamp()
        if words in ("today", "day"):
            return (midnight + datetime.timedelta(days=1)).timestamp()
        if words == "tomorrow" and till == "tomorrow":
            return (midnight + datetime.timedelta(days=2)).timestamp()
        if words in when.DAYS:
            return (midnight + datetime.timedelta(days=((when.DAYS.index(words) - now.weekday()) % 7 or 7) + 1)).timestamp()
        at = when.next_time(re.sub(r"^tomorrow (?:at )?| tomorrow$", "", till), now, "tomorrow" if tomorrow else None)
        return at and at.timestamp()

    @staticmethod
    def _until(moment):
        at, today = datetime.datetime.fromtimestamp(moment), datetime.date.today()
        whole = at.hour == at.minute == 0
        days = (at.date() - today).days - whole
        day = "" if days <= 0 else "tomorrow" if days == 1 else f"{at - datetime.timedelta(days=whole):%A}" if days < 7 else f"{(at - datetime.timedelta(days=whole)).day} {at - datetime.timedelta(days=whole):%B}"
        if whole:
            return f"the end of {day}" if day else "midnight"
        return text.clock(at) + (f" {day}" if day == "tomorrow" else f" on {day}" if day else "")

    @route(rf"{_WHO} (?:is not|isn't|is no longer) (?:bypass|(?:an |my |your |the )?owner)(?: any ?more| now)?", rf"(?:take|remove) (?:the )?bypass (?:away )?from {_WHO}", rf"(?:take away|remove|end|cancel|stop|delete|forget) {_WHO}'s? bypass",
           rf"no (?:more )?bypass for {_WHO}(?: any ?more)?", rf"{_WHO} (?:does not|doesn't|no longer) (?:count|counts) as (?:an |my |your |the )?owner(?: any ?more)?")
    def _end_bypass(self, voice, name):
        known, who = next((p for p in self.store.people() if p[0].lower() == name), None), text.capitalize(name)
        if name == self.store.get_state("owner", ""):
            return f"{who} is my owner. You can choose another one on the Settings page."
        if name not in self.bypassed() and (not known or known[1] != "bypass"):
            return f"{who} doesn't have bypass." if known or name in self.store.faces() else None
        if self.store.get_state("owner", ""):
            self._need_the_owner(voice, "take that away")
        else:
            self._need_bypass(voice, "change who I trust")
        self.set_bypass(name, False)
        if known and known[1] == "bypass":
            self.store.enroll(known[0], "trusted", known[2])
        return f"Okay, {who} doesn't have bypass any more."

    @route(r"who (?:is|has|are) (?:on )?bypass", r"who (?:else )?(?:is|are|counts as|count as) (?:your |my |an? |the )?owners?(?: too)?", r"who can (?:control|command) you")
    def _who_has_bypass(self, voice):
        self._known_voice(voice, "tell that")
        owner, rows = self.store.get_state("owner", ""), self.bypassed()
        said = [f"{text.capitalize(owner)} is my owner."] if owner else ["I don't know whose face my owner's is yet."]
        said += [f"{text.capitalize(n)} counts as one too{', until ' + self._until(u) if u else ''}." for n, u in rows.items() if n != owner]
        voices = [n.title() for n, tier, _ in self.store.people() if tier == "bypass" and n.lower() not in (*rows, owner)]
        return " ".join([*said, *([f"{text.join(voices)} {'has' if len(voices) == 1 else 'have'} bypass by voice."] if voices else [])])

    def _save_voice(self, name, tier, voice):
        if voice.embedding is None:
            return Reply("That was too short for me to learn a voice. Say it again as a full sentence.")
        self.store.enroll(name, tier, voice.embedding)
        self._talking.stranger = False      # they may hear their own name
        can = "change ghost mode and delete things" if tier == "bypass" else "ask me anything and change my notes"
        return Reply(f"Nice to meet you, {name.title()}. You can {can}.")

    @route(r"who do you (?:trust|know)", r"who am i", r"list people")
    def _people(self, voice):
        if voice is not None and voice.name:
            return f"You sound like {voice.name.title()}, who is {voice.tier}."
        people = self.store.people()
        if not people:
            return "Nobody yet. Say: this is, your name, bypass."
        return "I know " + text.join(f"{n.title()} ({t})" for n, t, _ in people) + "."

    # -- everything else ---------------------------------------------------------------------------------------------------

    def _ask_claude(self, said, voice=None, extra=""):
        follows = bool(voice and voice.follows)
        if self.brain is None:
            return Reply("" if follows else "I didn't understand that. Say help to hear what I can do.")
        if follows:
            extra += (f" This was said right after your last answer, without calling you by name. If it belongs to that conversation or asks you for something, just answer. If it's clearly meant "
                      f"for somebody else in the room or on a call, or makes no sense, answer exactly: {NOT_FOR_ME}")
        try:
            sees = self._sees_the_window(voice)
            if sees:
                extra += sees
            hands = {"places": self.hands.places(), "do": lambda action: self._claude_does(action, voice, said),
                     "later": (lambda sentence: self._claude_plans(sentence, voice)) if self.routines else None,
                     "note": lambda fact: self._claude_notes(fact, voice),
                     "write": (lambda app, to, words: self._claude_writes(app, to, words, voice)) if self.writer else None,
                     "say": (lambda sentence: self._claude_says(sentence, voice)) if self.desk else None,
                     "window": (lambda: self._claude_looks(said, voice)) if self.tools.infront and self.tools.infront.ready and self.is_owner(voice) else None} if self.hands else None
            if self.store.get_state("language", "en") != "el":      # an answer in Greek before this one doesn't make the next one Greek
                extra += f" Answer in {'Greek' if greek.is_greek(self._said) and not self.store.get_state('only english', False) else 'English'}, whatever language was used before."
            else:
                extra += " They speak Greek or English. Speech recognition may have written Greek in other letters. Answer in the language they used."
            about = " ".join(filter(None, ["" if self._stranger else self.daily.about(self.store), extra]))
            answer = self.brain.ask(self._said if greek.is_greek(self._said) else said, self.memory_text, self._best_view, hands, about, self.daily.STYLES.get(self.style, ""))
            if follows and re.search(r"\bnot for me\b", answer) and len(answer) < 30:
                self.brain.turns = self.brain.turns[:-1]
                return Reply("")
            return Reply(answer)
        except CheddarError as error:
            return Reply("" if follows else f"I don't know that one myself. {error}")

    def _sees_the_window(self, voice):
        """What is open on this computer, in words, once my owner has agreed that Claude may know. A private window stays private."""
        front = self.tools.infront
        if not front or not front.ready or self.store.ghost or not self.store.get_state("claude window", False) or not self.is_owner(voice):
            return ""
        window = front.window()
        return "" if not window or front.private(window.program, window.title) else f" In front on the computer: {window.program}, \"{window.title[:120]}\"."

    def _claude_looks(self, said, voice):
        """The window in front, for Claude: a picture and what it is called. The first time I ask whether that's okay."""
        front = self.tools.infront
        try:
            self._need_owner(voice, "look at the screen")
            if self.store.ghost:
                return "Ghost mode is on, so there is no picture."
            if not self.store.get_state("claude window", False):
                def yes():
                    self.store.set_state("claude window", True)
                    return self._ask_claude(said, voice)
                question = self.atdesk.ask(self, "For that I send Claude a picture of the window in front, now and whenever you ask about it. Is that okay?", yes).text
                return f"I have to ask first. Answer with exactly this: {question}"
            window = front.window()
            if window is None:
                return "There is no window open."
            picture, _ = front.picture(window)
            others = [w.title[:80] for w in front.windows.windows() if w.handle != window.handle and w.title and not front.private(w.program, w.title)][:8]
            return picture, f"The window in front is {window.program}, \"{window.title[:120]}\". Also open: {'; '.join(others) or 'nothing'}."
        except CheddarError as error:
            return str(error)

    def _claude_does(self, action, voice, said):
        """Claude wants to do something from the list. Returns what to tell it."""
        places = self.hands.places()
        on = str(action.get("on") or "").lower()
        if on:
            action["on"] = next((k for k, names in places.items() if on == k or on in names), on)
        if action.get("do") == "visit":
            action["what"] = pc.address(str(action.get("what", ""))) or action.get("what")
        action = actions.clean(action)
        if action is None or action.get("on", "here") not in (*places, "spotify"):
            return "That isn't on the list of things I can do."
        ask = actions.risky(action)
        if action["do"] == "visit" and not pc.well_known(action["what"]):
            # Something Claude read on the web or in a picture must not be able to send anybody anywhere.
            site = re.escape(pc.site_of(action["what"])).replace(r"\.", r"(?:\.| dot )")
            ask = not re.search(rf"(?<![\w.-]){site}(?![\w-]|\.\w)", said.lower().replace("www.", ""))
        if ask:
            what = f"open {pc.site_of(action['what'])}" if action["do"] == "visit" else self.hands.describe(action)
            if actions.risky(action):
                try:
                    self._need_owner(voice, what)
                except CheddarError as error:
                    return str(error)
            self.pending = ("do", time.time() + 45, ([action], said))
            return f"Not done yet. The user has to say yes first, so ask them exactly this: {text.capitalize(what)}?"
        return self._perform([action], self.is_owner(voice), said, CLAUDE).text

    def _claude_plans(self, sentence, voice):
        """Claude puts what was asked for into words that I understand."""
        try:
            going = self.tools.going and self.tools.going.first(sentence, normalise(sentence), voice)
            if going:
                return going.text
            made = self.routines.understand(normalise(sentence))
            return self._later(made, voice) if made else "I don't understand that. Use one of the forms in the description, or tell the user it isn't possible."
        except CheddarError as error:
            return str(error)

    def _claude_writes(self, app, to, words, voice):
        """Claude wrote a message for somebody. It is typed, and only sent after a yes."""
        from .messages import MOST, Asked
        try:
            self._need_owner(voice, "type")
            apps = self.writer.apps
            key = next((k for k, a in apps.items() if str(app).lower() in (k, a.name.lower(), *a.heard)), None)
            if not key or not str(words).strip() or not apps[key].ask and not str(to).strip():
                return f"I can type in these: {text.join(a.name for a in apps.values())}. For a chat I also need the name of the person."
            reply = self.atdesk.write(self, Asked(key, "" if apps[key].ask else str(to).strip()[:60], str(words).strip()[:MOST]))
            return f"It's typed but not sent. Answer with exactly this: {reply.text}" if self.pending else reply.text
        except CheddarError as error:
            return str(error)

    def _claude_says(self, sentence, voice):
        """One of the sentences that Claude may use as well, such as asking for a warranty."""
        t = normalise(str(sentence))
        said, self._said = self._said, str(sentence)
        try:
            for pattern, function in ROUTES:
                match = pattern.fullmatch(t) if function.__name__ in self.atdesk.ALLOWED else None
                reply = function(self, voice, **match.groupdict()) if match else None
                if reply:
                    words = reply.text if isinstance(reply, Reply) else reply
                    return words + (" (The user has to answer this question first.)" if words.endswith("?") else "")
            return "I don't understand that. Use one of the forms in the description."
        except (CheddarError, GhostModeError) as error:
            return str(error) or "Not in ghost mode."
        finally:
            self._said = said

    def _friendly(self, who):
        """Is this the name of a friend with a Cheddar, or of somebody whose face or voice I know?"""
        return bool(self.friends and self.friends.named(who) or any(text.same_exact(who, n) for n in (*self.store.faces(), *(p[0] for p in self.store.people())))
                    or self.lending and any(text.same_exact(who, r["who"]) for r in self.lending.rows()))

    def _claude_notes(self, fact, voice):
        try:
            self._may_change(voice)
            self.store.add_fact(re.sub(r"\s+", " ", str(fact)).strip()[:200])
            return "Noted."
        except (CheddarError, GhostModeError) as error:
            return str(error) or "Not in ghost mode."

    def _best_view(self):
        """The current picture of the room somebody is in."""
        self._who_is_there = time.time()
        watcher = self.house.in_front_of() if self._can_look() else None
        return watcher.current() if watcher else None

    def memory_text(self):
        """What Claude gets to read when it asks for my memory."""
        known = self.store.known()
        lines = [f"Rooms: {text.join(sorted(self._rooms()))}. Ghost mode: {'on' if self.store.ghost else 'off'}."]
        lines.append("SEEN BY CAMERA:")
        for r in self.store.objects()[:80]:
            if r["source"] == "seen":
                now = "in view now" if in_view(r) else "not in view now"
                kind = f" (a {known[r['name']]['category']})" if r["name"] in known and known[r["name"]]["category"] else ""
                sure = "; NOT SURE that it is one" if self.store.unsure_of(r) else ""
                lines.append(f"- {r['name']}{kind}: {self._spot(r)}; last seen {text.humanize(r['last_seen'])}; {now}{sure}")
            else:
                lines.append(f"- {r['name']}: the user asked to track it, never seen")
        lines.append("TOLD BY THE USER (not seen):")
        lines += [f"- {self._item(i)} {inventory.spot(i['place'])}, told {text.humanize(i['told_at'])}" for i in self.store.stash_items()[:150]]
        lines.append("RECENT CHANGES:")
        lines += [f"- {text.humanize(e['at'])}: {e['name']} {e['kind']}{_at(e)}" for e in self.store.events(25)]
        if self.agenda and not self._stranger:
            events = self.agenda.between(time.time(), time.time() + 14 * 86400)
            if events:
                lines.append("CALENDAR, NEXT TWO WEEKS:")
                lines += [f"- {datetime.datetime.fromtimestamp(e['start']):%A %d %B}: {self.agenda.words(e)}{', ' + e['place'] if e['place'] else ''}" for e in events[:40]]
        lists = [("FRIDGE", [i["name"] for i in self.store.get_state("fridge", {}).get("items", [])]), ("SHOPPING LIST", self.store.get_state("shopping", []))]
        lines += [f"{title}: {', '.join(names)}." for title, names in lists if names]
        last = None if self._stranger else self.store.last_presence()
        if last:
            lines.append(f"Someone {last['state']} {text.humanize(last['at'])}.")
        return self._without_names("\n".join(lines)) if self._stranger else "\n".join(lines)


def _at(event):
    """The place part of an event, worded to follow what happened."""
    if not event["place"]:
        return ""
    if event["kind"] == "moved":
        return f" and ended up {event['place']}"
    if event["kind"] == "gone":
        near = f" while {'someone' if event['who'] == 'someone' else event['who'].title()} was right there" if event["who"] else ""
        return f" from {event['place'].removeprefix('from ')}{near}"
    return f" {event['place']}"


def _same_spot(a, b):
    return iou(a, b) > 0.5


def _counted(rows):
    """'2 cups, a laptop and some keys'"""
    counts = {}
    for r in rows:
        counts[r["name"]] = counts.get(r["name"], 0) + 1
    return text.join(text.a(n) if c == 1 else text.pluralize(c, n) for n, c in counts.items())
