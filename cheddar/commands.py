"""What you can say to Cheddar. Typed, spoken and web-page commands all come through `handle`.

Anything recognisable is answered here, offline and free. Only what is left over
goes to Claude. Every answer says how it is known: seen, told, or a guess.
"""

import re
import time
from collections import Counter
from dataclasses import dataclass

from . import CheddarError, inventory, text
from .detect import FURNITURE, NAMES, iou
from .store import GhostModeError, in_view
from .text import STRONG

DUST_DAYS = 14

# Words that are things in their own right: "phone charger" does not answer "where is my phone".
THINGS = {text.tokens(name)[-1] for name in NAMES.values() if text.tokens(name)}
# "find ..." and "teach ..." start plenty of sentences that are not about objects in the room.
GENERAL = re.compile(r"^(?:out\b|me (?!my |the ))|\b(?:for|to|about|online|near me|best|cheapest|nearest|latest)\b"
                     r"|\b(?:recipe|weather|news|price|flight|hotel|restaurant|address|meaning)s?\b")
SURFACE = re.compile(r"\b(?:desk|table|bed|shelf|floor|chair|couch|sofa|nightstand|windowsill)$")
PAIRS = re.compile(r"\b(?:keys|glasses|sunglasses|scissors|headphones|earphones|earbuds|pliers|jeans|trousers|pants|shorts|clothes)$")
NOT_OBJECTS = re.compile(r"^(?:me|to|how|about|that)\b|\b(?:fav?ou?rite|voice|name|idea|problem|fault|opinion|point|turn|birthday|"
                         r"mum|mom|dad|mother|father|brother|sister|friend|boyfriend|girlfriend|wife|husband|son|daughter|"
                         r"boss|room|house|flat|job)\b|\b(?:list|calendar|with me)$|^\d+ (?:and|plus|to)\b")

GHOST_BLOCKED = "Ghost mode is on, so I'm not watching or recording anything. Say ghost mode off when you want me back."
NO_CAMERA = "I don't have a working camera right now, so I can't look."

HELP = """Ask me where something is, or tell me what's in a drawer. Here is everything I understand.
where are my keys / find my keys / show me my keys
what's this / what's in the room / what happened
in the bed drawer I have three HDMI cables and a USB stick
where can I find an HDMI cable / what's in the bed drawer / list my stashes / I took two HDMI cables / I moved my passport to the desk drawer
add passport / forget passport / forget everything
remind me about my wallet / stop reminding me about my wallet
when did I last use my camera / what's gathering dust / is anyone here
teach blue mug (hold it up first) / what have I taught you / unlearn blue mug
this is Maria, she's trusted / this is Maria, she's bypass (by voice) / Maria is bypass
ghost mode on / ghost mode off / status / quit
Anything else goes to Claude, if you have set up a login."""


@dataclass
class Reply:
    text: str
    snapshot: str = None   # file name of a picture that backs the answer up
    quit: bool = False

    @property
    def spoken(self):
        return self.text.split("\n", 1)[0]


@dataclass
class Voice:
    """Who seems to be speaking. None instead of a Voice means the words were typed."""
    embedding: object
    name: str = ""
    tier: str = ""  # "", trusted or bypass


ROUTES = []


def route(*patterns):
    def register(function):
        ROUTES.extend((re.compile(p), function) for p in patterns)
        return function
    return register


def normalise(said):
    t = text.clean_speech(said).lower().strip(" .,!?")
    t = re.sub(r"^(?:(?:hey|okay|ok|um|uh|so|please|and|well|alright|right)[, ]+)+", "", t)
    t = re.sub(r"^(?:can|could|would|will) you (?:please )?(?=\w+)", "", t)
    t = re.sub(r"^(?:please |tell me |do you know |i want to know |i need to know )+", "", t)
    t = re.sub(r"[, ]+(?:please|cheddar|thanks|thank you|now|right now)$", "", t)
    for short, full in (("whats", "what's"), ("wheres", "where's"), ("whos", "who's"), ("im", "i'm"), ("ive", "i've")):
        t = re.sub(rf"\b{short}\b", full, t)
    t = re.sub(r"\b(what|where|who|that|it|there|when)'s\b", r"\1 is", t)
    return re.sub(r"\s+", " ", t).strip(" .,!?")


def introduced(words):
    """'my dad, he's bypass' -> 'dad'; 'tsiv tsiv is trusted with access' -> 'tsiv'"""
    name = re.split(r"[,.]|\band\b|\b(?:he|she|they|is|has|with|bypass|trusted)\b", words, maxsplit=1)[0]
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
    return name if re.match(r"(?:my|your|the)\s", name) else f"your {name}"


class Assistant:
    def __init__(self, store, watcher=None, brain=None, room="bedroom"):
        self.store, self.watcher, self.brain, self.room = store, watcher, brain, room
        self.pending = None  # a question we asked and are waiting on: (kind, expires, data)
        self.on_forget = []  # called when something is deleted

    # -- entry point --------------------------------------------------------------------

    def handle(self, said, voice=None):
        """Answer one sentence. Never raises."""
        try:
            return self._dispatch(said, voice)
        except GhostModeError:
            return Reply(GHOST_BLOCKED)
        except CheddarError as error:
            return Reply(str(error))
        except Exception as error:  # last resort: a sentence, never a traceback
            import logging
            logging.getLogger("cheddar").exception("command failed: %r", said)
            return Reply(f"Something went wrong inside me while doing that ({type(error).__name__}).")

    def _dispatch(self, said, voice):
        t = normalise(said or "")
        if not t:
            return Reply("I didn't catch that.")
        answer = self._answer_pending(t, voice)
        if answer:
            return answer
        listed = inventory.parse(said)
        if listed:
            self._may_change(voice)
            return self._remember_stash(*listed)
        for pattern, function in ROUTES:
            match = pattern.fullmatch(t)
            if match:
                reply = function(self, voice, **match.groupdict())
                if reply is not None:  # None means "not for me after all"
                    return reply if isinstance(reply, Reply) else Reply(reply)
        return self._ask_claude(said)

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
                if self.watcher:
                    self.watcher.forget_everything()
                else:
                    self.store.forget_everything()
                self._forgotten()
                return Reply("Done. I've forgotten everything I saw, everything you told me and every picture. "
                             "I still know the voices of people you introduced.")
            self.pending = None
            return Reply("Okay, I haven't deleted anything.") if re.fullmatch(r"(?:no|nope|cancel|stop|never mind)", t) else None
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
            raise CheddarError(f"I only {what} for a voice I know as bypass, and there isn't one yet. "
                               "Say: this is, your name, bypass.")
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

    @route(r"help(?: me)?", r"what can you do", r"what can i (?:say|ask)(?: you)?", r"commands")
    def _help(self, voice):
        return HELP

    @route(r"quit|exit|bye|goodbye|shut ?down|turn off")
    def _quit(self, voice):
        self._need_bypass(voice, "shut down")
        return Reply("Bye.", quit=True)

    @route(r"(?:hello|hi|hey|good (?:morning|afternoon|evening))(?: there)?")
    def _hello(self, voice):
        return "Hello. Ask me where something is."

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
        if not self.watcher:
            parts.append("I'm running without a camera.")
        else:
            state = self.watcher.camera_status()
            parts.append("My camera is working." if state == "working" else f"My camera isn't working: {state.rstrip('.')}.")
            if state == "working" and self.watcher.dark:
                parts.append("It's too dark for me to see much, though.")
            if self.watcher.problem:
                parts.append(f"I'm having trouble recognising things ({self.watcher.problem}).")
        count = len([r for r in self.store.objects() if r["label"] not in FURNITURE])
        parts.append(f"I'm keeping track of {text.pluralize(count, 'thing')}.")
        if self.brain:
            parts.append(f"Claude has cost about {self.store.spend():.2f} dollars this month.")
        return " ".join(parts)

    @route(r"how much (?:have you cost|did you cost|have you spent|are you costing)(?: me)?(?: this month)?")
    def _cost(self, voice):
        return f"About {self.store.spend():.2f} dollars this month."

    # -- ghost mode ------------------------------------------------------------------------------

    @route(r"(?:turn|switch) (?P<state>on|off) (?:ghost|privacy) mode",
           r"(?:exit|leave|stop|end|disable|deactivate|quit) (?:ghost|privacy) mode(?P<state>)",
           r"(?:turn|switch) (?:ghost|privacy) mode (?P<state>on|off)",
           r"(?:turn |switch |go into |go |enter |start |activate |enable )?(?:ghost|privacy) mode(?: (?P<state>on|off))?", r"go ghost")
    def _ghost(self, voice, state=None):
        on = self.store.ghost
        turn_on = state not in ("off", "")  # anything unclear means more privacy, never less
        self._need_bypass(voice, "change ghost mode")
        if turn_on == on:
            return "Ghost mode is already on." if on else "Ghost mode is already off."
        if turn_on:
            self.store.ghost = True  # block writes first, then let go of the camera
            if self.watcher:
                self.watcher.stop()
            return "Ghost mode is on. My camera is off and I'm not recording anything."
        self.store.ghost = False
        if self.watcher:
            self.watcher.start()
        return "Ghost mode is off. I'm watching again."

    # -- where things are -------------------------------------------------------------------------

    def _seen_sentence(self, row):
        name, when = row["name"], text.humanize(row["last_seen"])
        verb = text.be(name)
        them = "them" if text.is_plural(name) else "it"
        if row["source"] == "told":
            return (f"You asked me to keep track of {your(name)} {text.humanize(row['first_seen'])}, "
                    f"but I haven't seen {them}.")
        if in_view(row):
            return f"{text.capitalize(your(name))} {verb} {row['place']}. I can see {them} now."
        if row["visible"]:
            return f"I last saw {your(name)} {row['place']}, {when}."
        return f"I last saw {your(name)} {row['place']}, {when}. I can't see {them} now."

    @staticmethod
    def _item(item):
        words = text.pluralize(item["quantity"], item["name"])
        return f"{words} ({item['description']})" if item["description"] else words

    def _told_sentence(self, items):
        newest = max(i["told_at"] for i in items)
        places = []
        for place in dict.fromkeys(i["place"] for i in items):
            here = [self._item(i) for i in items if i["place"] == place]
            places.append(f"{text.join(here)} {inventory.spot(place)}")
        return f"You told me you have {text.join(places)}, {text.humanize(newest)}."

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

    def _lookup(self, name):
        """The whole answer to "where is X", from memory only. None if nothing is close."""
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
                sentences.append(several(row["name"], [r["place"] for r in twins]))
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
                         f"which I last saw {row['place'] or 'nowhere yet'}.")
        return None

    @route(r"where (?:is|are) (?P<name>.+?)(?: (?:now|at|right now))?",
           r"where (?P<name>.+) (?:is|are)", r"where (?:did|have) i (?:leave|left|put|keep|kept|last see) (?P<name>.+)",
           r"where (?:can|do|could|would) i (?:find|get|have|keep) (?P<name>.+)",
           r"have you seen (?P<name>.+)", r"(?:do|have) (?:i|we) (?:have|got|own) (?P<name>.+)",
           r"i (?:can't|cannot|can not) find (?P<name>.+)", r"i(?:'ve| have)? lost (?P<name>my .+)",
           r"is there (?P<name>(?:a|an|any) .+?)(?: here| around)?")
    def _where(self, voice, name):
        mine = re.match(r"(?:my|the|our|your|any|some|a|an|any of|one of|some of) ", name)
        name = text.strip_article(re.sub(r"^(?:any of|one of|some of) ", "", name))
        if re.fullmatch(r"(?:you|i|we|he|she|they|it|that|this|everyone|everybody)", name) or not text.tokens(name):
            return None
        # A shop or a city is not something I keep track of.
        if re.search(r"\b(?:nearest|closest|shop|store|restaurant|pharmacy|city|country|capital)\b", name):
            return None
        answer = self._lookup(name)
        name = split_place(name)[0]
        row, strength = self.store.find_object(name)
        if answer and (strength == STRONG and in_view(row) or self._search_stashes(name)[0]):
            return answer
        looked = self._look_for(name) if self._can_look() else None
        if looked:
            return looked
        if answer:
            return answer
        if not mine and self.brain and self.brain.available:
            return None  # "where is Paris"
        return f"I haven't seen {your(name)}, and you haven't told me where {'they are' if text.is_plural(name) else 'it is'}."

    @route(r"how many (?P<name>.+?) (?:do|have) (?:i|we) (?:have|got|own)(?: left)?", r"how many (?P<name>.+?) (?:are there|is there)(?: left)?")
    def _how_many(self, voice, name):
        told, near = self._search_stashes(name)
        if told:
            total = sum(i["quantity"] for i in told)
            return f"{total}. {self._told_sentence(told)}"
        seen = [r for r in self.store.in_view() if text.match_strength(name, r["name"]) == STRONG]
        if seen:
            return f"I can see {text.pluralize(len(seen), seen[0]['name'])} right now. There may be more where I can't see."
        if near:
            return self._lookup(name)
        return f"I don't know. I haven't seen any {name}, and you haven't told me about any."

    def _can_look(self):
        return bool(self.watcher and not self.store.ghost and self.watcher.current() is not None)

    def _look_for(self, name):
        """Search the live picture for something. None if it is not there."""
        from .world import describe_place
        frame, found = self.watcher.careful_look()
        if frame is None:
            return None
        hits = [(d, text.match_strength(name, d.name)) for d in found if d.score >= (0.25 if not d.taught else 0)]
        hits = sorted((d for d, s in hits if s == STRONG), key=lambda d: (not text.same_exact(name, d.name), -d.score))
        if not hits:
            return None
        best = hits[0]
        around = [(d.name, d.box) for d in found if d.score >= 0.4]
        place = describe_place(best.name, best.box, around)
        them = "them" if text.is_plural(best.name) else "it"
        snapshot = self.store.save_snapshot(self.watcher.picture(frame, best.box, best.name))
        sure = [d for d in hits if d.score >= 0.4]
        if len(sure) > 1 and not best.taught:
            return Reply(several(best.name, [describe_place(d.name, d.box, around) for d in sure]), snapshot)
        if best.score >= 0.4:
            return Reply(f"Found {them}. {text.capitalize(your(best.name))} {text.be(best.name)} {place}.", snapshot)
        return Reply(f"I'm not certain, but that might be {your(best.name)} {place}.", snapshot)

    @route(r"(?:find|look for|scan for|search for|locate|spot|help me find) (?P<name>.+)", r"can you see (?P<name>.+)",
           r"do you see (?P<name>.+)")
    def _find(self, voice, name):
        indefinite = re.match(r"(?:a|an|some) ", name)
        if GENERAL.search(name) and not re.match(r"(?:my|our) ", name):
            return None
        name = re.sub(r"^me ", "", name)
        name = text.strip_article(name)
        if self.store.ghost:
            raise GhostModeError
        if not self._can_look():
            known = self._lookup(name)
            return Reply(f"{NO_CAMERA} {known.text}", known.snapshot) if known else NO_CAMERA
        seen = self._look_for(name)
        if seen:
            return seen
        known = self._lookup(name)
        if indefinite and not known and self.brain and self.brain.available:
            return None  # "find a good film": Claude can still look at the room if that is what was meant
        note = ""
        if self.brain and self.brain.send_pictures and self.brain.available:
            try:
                frame = self.watcher.current()
                if frame is None:
                    raise CheddarError(GHOST_BLOCKED if self.store.ghost else NO_CAMERA)
                answer = self.brain.locate(frame, name)
                if answer["found"]:
                    snapshot = self.store.save_snapshot(self.watcher.picture(frame, answer["box"], name)) if answer["box"] else None
                    start = "I think I can see" if answer["sure"] else "I'm not certain, but I might see"
                    return Reply(f"{start} {your(name)} {answer['where']}.", snapshot)
            except CheddarError as error:
                note = f" {error}"
        return Reply(f"I can't see {your(name)} right now.{' ' + known.text if known else ''}{note}",
                     known.snapshot if known else None)

    @route(r"show me (?P<name>.+)", r"(?:show|let) me see (?P<name>.+)")
    def _show(self, voice, name):
        name = text.strip_article(name)
        if re.fullmatch(r"(?:room|camera|feed|live feed)", name):
            return "The live picture is on my web page."
        row, strength = self.store.find_object(name)
        if strength != STRONG:
            answer = self._lookup(name)
            return answer or f"I haven't seen {your(name)}, so I have no picture."
        if not self.store.snapshot_path(row["snapshot"]):
            return f"I don't have a picture of {your(row['name'])}. {self._seen_sentence(row)}"
        return Reply(f"Here is the picture. {self._seen_sentence(row)}", row["snapshot"])

    @route(r"what is (?:this|that)(?: thing)?", r"what am i holding(?: up)?", r"what is (?:this|that) (?:called|thing i'm holding)",
           r"identify (?:this|that)", r"what do you see(?: here)?")
    def _whats_this(self, voice):
        if self.store.ghost:
            raise GhostModeError
        if not self._can_look():
            return NO_CAMERA
        frame, found = self.watcher.careful_look()
        if frame is None:
            return GHOST_BLOCKED if self.store.ghost else NO_CAMERA
        box = self.watcher.guess_object(frame)
        shown = box or (0.35, 0.3, 0.65, 0.7)
        taught = next((d for d in found if d.taught and iou(d.box, shown) > 0.3), None)
        if taught:
            return f"That's {your(taught.name)}, one of the things you taught me."
        note = ""
        if self.brain and self.brain.send_pictures and self.brain.available:
            try:
                answer = self.brain.identify(frame)
                name = text.strip_article(answer["name"].lower())
                start = "That looks like" if answer["sure"] else "I'm not certain, but that could be"
                detail = f" {answer['detail']}" if answer["detail"] else ""
                return f"{start} {text.a(name)}.{detail} Say add {name} to track it, or teach and its name if I'm wrong."
            except CheddarError as error:
                note = f" {error}"
        best = next((d for d in found if box and d.box and _same_spot(d.box, box) and d.name not in FURNITURE), None)
        if best is None:
            return f"I can't tell what that is. Hold it closer to the camera, or say teach and its name.{note}"
        start = "That looks like" if best.score >= 0.5 else "I'm not certain, but that could be"
        return f"{start} {text.a(best.name)}. Say add {best.name} to track it, or teach and its name if I'm wrong.{note}"

    # -- lists and history ------------------------------------------------------------------------------

    @route(r"what is in (?:the|this|my) room", r"what can you see(?: now| right now)?",
           r"(?:list|show me) (?:everything|my things|all my things|all objects)", r"what are you tracking")
    def _room(self, voice):
        rows = self.store.objects()
        seen = [r for r in rows if in_view(r)]
        things = [r for r in seen if r["label"] not in FURNITURE]
        furniture = [r for r in seen if r["label"] in FURNITURE]
        lines = []
        if things:
            lines.append(f"I can see {_counted(things)}.")
        elif furniture:
            lines.append(f"I can only see furniture: {_counted(furniture)}.")
        else:
            lines.append("I can't see anything I recognise right now." if self.watcher else
                         "I have no camera, so I only know what you've told me.")
        away = [r for r in rows if not in_view(r) and r["label"] not in FURNITURE]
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
        lines = [f"The last change I noticed was {text.humanize(first['at'])}, when {your(first['name'])} "
                 f"{said.get(first['kind'], first['kind'])}{_at(first)}. I can't tell whether you used it."]
        lines += [f"{text.capitalize(text.humanize(e['at']))}: {said.get(e['kind'], e['kind'])}{_at(e)}." for e in events[1:]]
        return "\n".join(lines)

    @route(r"what is (?:gathering|collecting|getting) dust(?:y)?", r"what (?:haven't|have) i (?:not )?used(?: lately| recently)?")
    def _dust(self, voice):
        cutoff, dusty = time.time() - DUST_DAYS * 86400, []
        for r in self.store.objects():
            if r["label"] in FURNITURE or r["source"] == "told":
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
        last = self.store.last_presence()
        if last:
            events.append((last["at"], "someone came in" if last["state"] == "arrived" else "the room emptied"))
        if not events:
            return "Nothing that I noticed."
        events.sort(reverse=True)
        lines = [f"{text.capitalize(text.humanize(at))}, {what}." for at, what in events]
        return "\n".join([" ".join(lines[:2]), *lines[2:]])

    @route(r"is (?:anyone|anybody|someone|somebody) (?:here|there|home|in(?: the room| here)?)", r"who is (?:here|there|home|in the room)",
           r"am i (?:here|alone)")
    def _anyone(self, voice):
        if self.store.ghost:
            raise GhostModeError
        if not self.watcher or self.watcher.camera_status() != "working":
            return "I can't tell without a working camera."
        if self.watcher.dark:
            return "It's too dark for me to tell."
        if self.watcher.people:
            count = len(self.watcher.people)
            who = "someone" if count == 1 else f"{count} people"
            return f"I can see {who} in the room. I don't recognise faces, so I can't say who."
        last = self.store.last_presence()
        if last and last["state"] == "left":
            return f"I can't see anyone. The room emptied {text.humanize(last['at'])}."
        return "I can't see anyone right now."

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
        return "That erases every object, every drawer and every picture, for good. Are you sure?"

    @route(r"(?:unlearn|forget what|forget how) (?P<name>.+?)(?: looks?(?: like)?)?")
    def _unlearn(self, voice, name):
        self._need_bypass(voice, "delete things")
        name = text.strip_article(name)
        match, strength = text.best_match(name, list(self.store.taught()))
        if strength != STRONG:
            return f"You haven't taught me {your(name)}."
        (self.watcher or self.store).forget_taught(match)
        return f"Okay, I've forgotten what {your(match)} looks like."

    @route(r"(?:remove|forget|delete|stop tracking|untrack)(?: about)? (?P<name>.+?)(?: from the list)?")
    def _remove(self, voice, name):
        if self.store.ghost:
            raise GhostModeError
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
                if self.watcher:
                    self.watcher.forget_object(r["id"])
                else:
                    self.store.remove_object(r["id"])
            if row["name"] in self.store.taught() and not any(r["name"] == row["name"] for r in self.store.objects()):
                (self.watcher or self.store).forget_taught(row["name"])
            self._forgotten()
            extra = " If I see it again I'll start over." if row["source"] == "seen" else ""
            what = your(row["name"]) if len(same) == 1 else f"all {text.pluralize(len(same), row['name'])}"
            return f"Okay, I've forgotten {what}.{extra}"
        if len(told) == 1:
            self.store.take_stash_item(told[0]["id"], told[0]["quantity"])
            self._forgotten()
            return f"Okay, I've forgotten the {self._item(told[0])} {inventory.spot(told[0]['place'])}."
        if told:
            return f"I know of more than one: {text.join(self._item(i) + ' ' + inventory.spot(i['place']) for i in told)}. Which one?"
        if place:
            return f"I don't know about any {name} there, so I haven't forgotten anything."
        taught, how = text.best_match(name, list(self.store.taught()))
        if how == STRONG:
            (self.watcher or self.store).forget_taught(taught)
            self._forgotten()
            return f"Okay, I've forgotten what {your(taught)} looks like."
        if row is not None:
            return f"I don't have {text.a(name)}. Did you mean {your(row['name'])}?"
        return f"I don't know about any {name}, so there was nothing to forget."

    @route(r"(?:stop reminding|don't remind) me about (?P<name>.+)")
    def _unremind(self, voice, name):
        self._may_change(voice)
        row, strength = self.store.find_object(text.strip_article(name))
        if strength != STRONG or not row["important"]:
            return f"I wasn't reminding you about {your(text.strip_article(name))}."
        self.store.set_important(row["id"], False)
        return f"Okay, no more reminders about {your(row['name'])}."

    @route(r"remind me (?:about|to take|to bring|of) (?P<name>.+)", r"don't let me forget (?P<name>.+)")
    def _remind(self, voice, name):
        self._may_change(voice)
        name = text.strip_article(name)
        row, strength = self.store.find_object(name)
        if strength != STRONG:
            row, _ = self.store.add_told_object(name)
        self.store.set_important(row["id"])
        them = "them" if text.is_plural(row["name"]) else "it"
        warning = "" if self.watcher else " I need a camera for that, and I don't have one right now."
        return f"Okay. If you leave the {self.room} while I can still see {your(row['name'])}, I'll mention {them}.{warning}"

    # -- drawers and boxes ----------------------------------------------------------------------------------

    def _remember_stash(self, place, raw):
        items = inventory.parse_items(raw)
        if not items:
            return Reply("I heard a place but not what's in it. Try: in the bed drawer I have three HDMI cables.")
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
        if place == self.room or place == "room":
            return self._room(voice)
        stash, strength = text.best_match(place, self.store.stashes(), name=lambda s: s["name"])
        lines = []
        if strength == STRONG:
            items = self.store.stash_items(stash["id"])
            newest = max(i["told_at"] for i in items)
            lines.append(f"You told me you have {text.join(self._item(i) for i in items)} {inventory.spot(stash['name'])}, {text.humanize(newest)}.")
        here = [r for r in self.store.in_view() if r["label"] not in FURNITURE and r["place"]
                and (prep != "on" or r["place"].startswith("on "))
                and text.match_strength(place, re.split(r" the ", r["place"].split(",")[0])[-1]) == STRONG]
        if here:
            lines.append(f"I can see {_counted(here)} there.")
        if lines:
            return " ".join(lines)
        if stash is not None:
            return f"You haven't told me about the {place}. The closest place I know is {inventory.spot(stash['name']).removeprefix('in ')}."
        if self.watcher or self.store.stashes():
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

    @route(r"i(?:'ve| have)?(?: just)? moved (?P<name>(?:my|the|our|a|an|all|both|some|\d+|one|two|three|four|five) .+)")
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

    @route(r"(?:teach(?: you)?|learn|memori[sz]e) (?:this(?: is)? )?(?P<name>.+)", r"this is called (?P<name>.+)",
           r"(?:that|this) is (?P<name>my (?!.*\b(?:bypass|trusted)\b).+)")
    def _teach(self, voice, name):
        if NOT_OBJECTS.search(re.sub(r"^my ", "", name)):
            return None
        self._may_change(voice)
        if self.store.ghost:
            raise GhostModeError
        name = text.strip_article(re.sub(r"^(?:as|about) ", "", name))
        if not self._can_look():
            return NO_CAMERA
        learned = self.watcher.teach(name)
        if learned is None:
            return "I couldn't pick out what you're showing me. Hold it nearer the middle of the picture and say it again."
        return Reply(self.taught_sentence(name, learned[1]), self.store.save_snapshot(learned[0]))

    @staticmethod
    def taught_sentence(name, count):
        if count < 3:
            return (f"Okay, I've had {text.pluralize(count, 'look')} at {your(name)}. Turn it a little and teach me again, "
                    "three angles is about right.")
        return f"Okay, I've had {count} looks at {your(name)}. That should be enough to recognise it."

    @route(r"what (?:have i taught you|did i teach you|do you know by sight)", r"list taught(?: objects)?")
    def _taught(self, voice):
        taught = self.store.taught()
        if not taught:
            return "Nothing yet. Hold something up and say teach, then its name."
        return "You've taught me " + text.join(f"{your(n)} ({text.pluralize(len(v), 'look')})" for n, v in taught.items()) + "."

    # -- people -----------------------------------------------------------------------------------------------------

    @route(r"(?:this is|i am|i'm|meet) (?P<rest>.*\b(?:bypass|trusted)\b.*)")
    def _enroll(self, voice, rest):
        name = introduced(rest)
        if not name:
            return None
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

    @route(r"(?P<name>[^\W\d]+(?: [^\W\d]+)?) is (?:now )?(?P<tier>bypass|trusted)")
    def _set_tier(self, voice, name, tier):
        """Change what somebody I already know may do."""
        known = next((p for p in self.store.people() if p[0].lower() == name), None)
        if known is None:
            return None
        self._need_bypass(voice, "change who I trust")
        self.store.enroll(known[0], tier, known[2])
        return f"Okay, {known[0].title()} is {tier} now."

    def _save_voice(self, name, tier, voice):
        if voice.embedding is None:
            return Reply("That was too short for me to learn a voice. Say it again as a full sentence.")
        self.store.enroll(name, tier, voice.embedding)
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

    @route(r"(?:stop trusting|distrust|unenroll) (?P<name>.+)")
    def _distrust(self, voice, name):
        self._need_bypass(voice, "remove people")
        name = text.strip_article(name)
        if not self.store.remove_person(name):
            return f"I don't know a voice called {name}."
        return f"Okay, I've forgotten {name.title()}'s voice."

    # -- everything else ---------------------------------------------------------------------------------------------------

    def _ask_claude(self, said):
        if self.brain is None:
            return Reply("I didn't understand that. Say help to hear what I can do.")
        try:
            look = lambda: None if self.store.ghost or not self.watcher else self.watcher.current()
            return Reply(self.brain.ask(said, self.memory_text, look))
        except CheddarError as error:
            return Reply(f"I don't know that one myself. {error}")

    def memory_text(self):
        """What Claude gets to read when it asks for my memory."""
        lines = [f"Room: {self.room}. Ghost mode: {'on' if self.store.ghost else 'off'}."]
        lines.append("SEEN BY CAMERA:")
        for r in self.store.objects()[:80]:
            if r["source"] == "seen":
                now = "in view now" if in_view(r) else "not in view now"
                lines.append(f"- {r['name']}: {r['place']}; last seen {text.humanize(r['last_seen'])}; {now}")
            else:
                lines.append(f"- {r['name']}: the user asked to track it, never seen")
        lines.append("TOLD BY THE USER (not seen):")
        lines += [f"- {self._item(i)} {inventory.spot(i['place'])}, told {text.humanize(i['told_at'])}" for i in self.store.stash_items()[:150]]
        lines.append("RECENT CHANGES:")
        lines += [f"- {text.humanize(e['at'])}: {e['name']} {e['kind']}{_at(e)}" for e in self.store.events(25)]
        last = self.store.last_presence()
        if last:
            lines.append(f"Someone {last['state']} {text.humanize(last['at'])}.")
        return "\n".join(lines)


def _at(event):
    """The place part of an event, worded to follow what happened."""
    if not event["place"]:
        return ""
    if event["kind"] == "moved":
        return f" and ended up {event['place']}"
    return f" from {event['place']}" if event["kind"] == "gone" else f" {event['place']}"


def _same_spot(a, b):
    return iou(a, b) > 0.5


def _counted(rows):
    """'2 cups, a laptop and some keys'"""
    counts = {}
    for r in rows:
        counts[r["name"]] = counts.get(r["name"], 0) + 1
    return text.join(text.a(n) if c == 1 else text.pluralize(c, n) for n, c in counts.items())
