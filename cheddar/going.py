"""What to take along: "when I'm going to the studio, remind me to take the earphones". It is said again as soon as somebody says "I'm going to the studio",
so it needs no camera, no GPS and no Claude."""

import re
import time

from . import CheddarError, inventory, text, tools
from .commands import ROUTES, Reply
from .routines import flip

EARLY, early = tools.sentences()

STILL = 3 * 3600        # seconds in which a reminder for the next time is said again, if they say again that they are going
RECENT = 600            # seconds in which "... as well" means the same place
WAITS = 45              # seconds for the other half of a sentence

_GO = (r"(?:(?:go|going|leave|leaving|head|heading|drive|driving|walk|walking|off|out|on (?:my|our) way|set off|setting off|about to (?:go|leave|head))"
       r"(?: (?:back|over|out|now|to go))* (?:to|for))")
_BEGIN = r"(?P<how>when(?:ever)?|if|before|once|as soon as|(?:the )?next time|every time|each time)(?: that)?"
_SAYING = r"(?:(?:i|we) (?:tell you|say|said|told you)(?: to you)?(?: that)? )?"
_ME = r"(?:(?:i|we)(?:'m| am|'re| are)?|im) "
_WHEN = rf"{_BEGIN} {_SAYING}(?:{_ME})?{_GO} (?P<place>.+?)"
_BEFORE = r"(?:,? (?:and |right |just )?before (?:i|we) (?:go|leave)(?: there)?)"
_ASK = r"(?:please |then |can you |could you |also )*(?:remind me|tell me|don't let me forget|make sure (?:that )?i(?: don't forget)?)"
_TOO = r"(?: as well| too| also| again)*"
_SET = [re.compile(p) for p in (
    rf"{_WHEN}{_BEFORE}?,? {_ASK}(?P<what>.*?){_BEFORE}?{_TOO}",
    rf"{_BEGIN} (?:{_ME})(?:in|at) (?P<place>.+?),? {_ASK}{_BEFORE}(?P<what>.*?){_TOO}",
    rf"{_BEGIN} (?:{_ME})(?:in|at) (?P<place>.+?){_BEFORE},? {_ASK}(?P<what>.*?){_TOO}",
    rf"{_ASK}(?P<what> .+?){_TOO},? {_WHEN}{_BEFORE}?{_TOO}")]
_AS_WELL = re.compile(rf"(?:and )?{_ASK}(?P<what> .+?)(?: as well| too| also)")
_TAKE = re.compile(r"(?:to |that i |i )?(?:(?:need|have|want) to )?(?:take|get|bring|grab|pack|carry|have)(?: along| with me)?(?P<thing> .+?)?(?: with me| along| there)*")
_NOWHERE = re.compile(r"(?:bed|sleep|(?:the )?(?:toilet|bathroom|kitchen|fridge|door|desk|computer|pc)|a break|be\b.*|do\b.*|it|that|this|there)")
_HEAD = r"(?:(?:okay|ok|alright|all right|right|so|well|now|and|bye)[, ]+)*(?:(?:i|we)(?:'m| am|'re| are)? |im )?"
_DROP = r"(?:please |can you )*(?:delete|remove|cancel|forget|clear|drop|stop|undo)"
_TAIL = r"(?:,? (?:now|then|today|tonight|again|soon|already|bye|goodbye|see you(?: later)?|cheddar|with .+|in (?:a|\d+|five|ten) .+|at \d[\d:]*(?: ?[ap]m)?))*"
_ONLY = re.compile(r"(?:in|on|under|behind|inside) (?:the|my) [^\W\d][\w'-]*(?: [\w'-]+){0,4}")
_REST = re.compile(r"(?:there(?:'s| is| are)|i (?:have|put|keep|got)|(?:is|are|lies)\b|an?\b|the\b|my\b|some\b|\d|two\b|three\b)", re.I)


def plain(name):
    return re.sub(r"['’]", "", text.strip_article(name.lower().strip(" ,.!")))


class Going:
    def __init__(self, a, clock=time.time):
        self.a, self.clock = a, clock
        self.shelf = tools.Shelf(a.store, "going")
        self.last = None        # (place, once, when): the reminder that was set just now
        self.waiting = None     # (what for, given, until): half a sentence came, and the rest of it may follow

    # -- the rows ---------------------------------------------------------------------------------------------------------------------

    def rows(self, place=None, who=""):
        """The oldest first. Those for the next time are gone some hours after they were said."""
        now, out = self.clock(), []
        for row in reversed(self.shelf.rows()):
            if row["once"] and row["said"] and now - row["said"] > STILL:
                self.shelf.remove(row["id"])
            elif (place is None or plain(row["place"]) == plain(place)) and (not who or row["who"] in ("", who)):
                out.append(row)
        return out

    def _rules(self, place=None):
        """Rules that say something at the words "going to the studio": how it had to be done before."""
        out = []
        for r in self.a.routines.rows() if self.a.routines else []:
            if r["when"]["kind"] == "phrase" and all(set(s) == {"say"} for s in r["steps"]):
                there = re.fullmatch(rf"{_HEAD}{_GO} (?P<place>.+)", r["when"]["words"])
                if there and (place is None or plain(there["place"]) == plain(place)):
                    out.append({"id": r["id"], "place": there["place"], "thing": "", "words": " ".join(s["say"] for s in r["steps"]), "at": r["made"], "rule": True})
        return out

    def _all(self, place=None, who=""):
        return [*self._rules(place), *self.rows(place, who)]

    def _drop(self, rows):
        for row in rows:
            self.a.routines.remove(row["id"]) if row.get("rule") else self.shelf.remove(row["id"])

    @staticmethod
    def said(rows):
        """"Take the earphones and the guitar tuner. Don't forget to call Ana." Each thing once."""
        things = list(dict.fromkeys(r["thing"] for r in rows if r["thing"]))
        words = [f"Take {text.join(things)}."] if things else []
        for r in rows:
            took = re.fullmatch(r"take (.+?)(?: with you)?\.?", r["words"], re.I)
            if r["words"] and r["words"] not in words and not (took and any(text.same_exact(took[1], t) for t in things)):
                words.append(r["words"])
        return " ".join(words)

    def _named(self, t, rows):
        """The place among these rows that a sentence names."""
        return next((r["place"] for r in rows if re.search(rf"\b{re.escape(plain(r['place']))}\b", plain(t))), None)

    # -- sentences ----------------------------------------------------------------------------------------------------------------------

    def first(self, said, t, voice):
        """The answer, or None if this is about something else."""
        t = re.sub(r"^why (?=do i have to (?:take|bring|get) (?:with me )?(?:to|for)\b)", "what ", t)
        waiting, self.waiting = self.waiting, None
        if waiting and self.clock() < waiting[2]:
            kind, given, _ = waiting
            if kind == "rest" and _REST.match(t):
                return self.a._dispatch(f"{given.rstrip(' .,')}, {said}", voice)
            if kind == "thing" and len(t.split()) <= 8 and not re.search(r"\b(?:remind|what|where|when|who|how|why|never ?mind|nothing|stop|cancel|no)\b", t) and not self.a.means_something(said):
                reply = self._add(f" to take {t}", *given, said, voice)
                return Reply(reply)
        for work in (self._both, self._set, self._as_well, self._go, self._list, self._stop, self._delete):
            reply = work(said, t, voice)
            if reply is not None:
                return reply if isinstance(reply, Reply) else Reply(reply)
        return None

    def cut_off(self, said, t):
        """"In the laptop bag", and then nothing: ask for the rest instead of giving up."""
        turns = getattr(self.a.brain, "turns", None)
        if not _ONLY.fullmatch(t) or turns and time.time() - turns[-1][0] < 90 and str(turns[-1][2]).rstrip().endswith("?"):
            return None         # Claude asked something, and this is the answer
        self.waiting = ("rest", said, self.clock() + WAITS)
        return Reply(f"What's {self._cased(t, said)}?")

    def _cased(self, words, said):
        """As it was written before everything became small letters."""
        found = re.search(rf"(?<!\w){re.escape(words)}(?!\w)", said, re.I)
        found = found[0] if found else words
        return found[:1].lower() + found[1:] if re.match(r"(?:the|my|your|a|an|in|on|under|behind|inside)\b", found, re.I) else found

    def _both(self, said, t, voice):
        """"In the laptop bag there's a guitar tuner. Remind me to take that when I'm going to the studio.": two things in one breath."""
        cut = re.fullmatch(r"(?P<first>.+?)[.,;!]? (?:and |so |also |then )*(?P<then>(?:please )?remind me .+)", said.strip(), re.I | re.S)
        if not cut or re.match(_BEGIN, cut["first"], re.I):
            return None
        found = inventory.parse(cut["first"])
        items = found and inventory.parse_items(found[1])
        if not items:
            return None
        things = text.join([f"the {name}" for name, _, _ in items]) + f" from {text.the(found[0])}"
        then = re.sub(r"\b(take|bring|get|grab|pack|about|of) (?:that|it|this|them|those|these)\b", lambda m: f"{m[1]} {things}", cut["then"], count=1, flags=re.I)
        one, two = self.a._dispatch(cut["first"], voice), self.a._dispatch(then, voice)
        return Reply(f"{one.text} {two.text}", two.snapshot or one.snapshot)

    def _set(self, said, t, voice):
        for pattern in _SET:
            m = pattern.fullmatch(t)
            if not m:
                continue
            place = re.sub(r"(?:,| again| now)+$", "", m["place"].strip(" ,"))
            if _NOWHERE.fullmatch(place) or len(place.split()) > 5 or re.search(r"\b(?:remind|tell|say)\b", place):
                return None
            return self._add(m["what"], place, "next time" in m["how"], said, voice)
        return None

    def _as_well(self, said, t, voice):
        m = _AS_WELL.fullmatch(t)
        if not m or not self.last or self.clock() - self.last[2] > RECENT or not _TAKE.fullmatch(m["what"].strip()):
            return None
        return self._add(m["what"], *self.last[:2], said, voice)

    def _add(self, what, place, once, said, voice):
        what = re.sub(r"^(?:that|about|of|for)\b ?", "", what.strip(" ,"))
        self.a._known_voice(voice, "remind you")
        take = _TAKE.fullmatch(what)
        thing = (take["thing"] or "").strip() if take else ""
        if take and not thing or what in ("", "to"):
            self.waiting = ("thing", (place, once), self.clock() + WAITS)
            return "Remind you to take what?"
        name = self._cased(plain_article(place), said)
        if thing:
            thing, words = flip(self._cased(thing, said)), ""
            does = f"to take {thing}"
        elif what.startswith("to "):
            does = flip(what)
            words = f"Don't forget {does}."
        else:
            thing, words = flip(self._cased(what, said)), ""
            does = f"to take {thing}"
        old = next((r for r in self.rows(place) if (thing and text.same_exact(r["thing"], thing)) or (words and r["words"] == words)), None)
        if old:
            self.shelf.change(old["id"], once=once and old["once"], said=0)
        else:
            self.shelf.add({"place": name, "thing": thing, "words": words, "once": once, "who": voice.name if voice else "", "said": 0})
        self.last = (place, once, self.clock())
        return f"Okay. {'Next time you say' if once else 'When you say'} you're going to {name}, I'll remind you {does}."

    def _go(self, said, t, voice):
        who = voice.name if voice else ""
        rows = self._all(who=who)
        there = next((r["place"] for r in rows if re.fullmatch(rf"{_HEAD}{_GO} (?:the |my |our )?{re.escape(plain(r['place']))}{_TAIL}", plain(t))), None)
        if there is None:
            return None
        rows = self._all(there, who)
        self.a._known_voice(voice, "tell your reminders")
        for row in rows:
            if row.get("once") and not row["said"]:
                self.shelf.change(row["id"], said=self.clock())
        more = ""
        for pattern, function in ROUTES:        # with GPS, the way is timed as well
            m = function.__name__ == "_going" and pattern.fullmatch(t)
            if m:
                try:
                    more = function(self.a, voice, **m.groupdict())
                except CheddarError as error:
                    more = str(error)
                break
        return " ".join(w for w in (self.said(rows), getattr(more, "text", more)) if w)

    def _list(self, said, t, voice):
        rows = self._all()
        asked = re.search(r"\bwhat(?: else)? (?:(?:do|should|must|did) i (?:have to |need to |got to |want to )?(?:take|bring|get|need|pack|grab|remember)\b(?! to\b.* (?:by|at)\b)|reminders?\b|(?:did|do) .*\bremind)", t) or re.match(r"(?:didn't|did|do|have) (?:i|you)\b.*\bremind", t) or re.fullmatch(r"(?:show|list|read|tell)\b.*\breminders?\b.*", t)
        place = asked and self._named(t, rows)
        if not place:
            return None
        self.a._known_voice(voice, "tell your reminders")
        return self.said(self._all(place))

    def _about(self, words, rows):
        asked = set(text.tokens(re.sub(r"\b(?:reminders?|the|last|all|about|for|to|take|bring|get)\b", " ", words)))
        return [r for r in rows if asked and len(asked & set(text.tokens(f"{r['thing']} {r['words']}"))) >= max(1, len(asked) * 0.6)]

    def _stop(self, said, t, voice):
        m = re.fullmatch(rf"(?:please )?(?:don't|do not|stop) remind(?:ing)? me (?:to |about |of )?(?:take |taking |bring |get )?(?P<x>.+?)(?: any ?more| as well| too)*(?:,? {_WHEN})?", t)
        if not m:
            return None
        rows = self._all(m["place"]) if m["place"] else self._all()
        found = self._about(m["x"], rows)
        if not found:
            return self.a._unremind(voice, m["x"]) if re.match(r"(?:please )?(?:don't|do not|stop) remind(?:ing)? me (?:to )?(?:take|taking|bring|get) ", t) else None
        self.a._may_change(voice)
        self._drop(found)
        return f"Okay, I won't remind you about {text.join([r['thing'] or r['words'].rstrip('.') for r in found])}."

    def _delete(self, said, t, voice):
        t = re.sub(r"^(?:the )?(?:little|deleted?|dilute|elite) (?=(?:the |that |my )?reminders? (?:about|for|of|to)\b)", "delete the ", t)      # how "delete the" is misheard
        two = re.fullmatch(rf"(?P<one>{_DROP}\b.*?\breminders?\b.*?)(?: as well| too| also)*(?:[,.;!]| and| because| since)+ (?P<then>(?:i'm|i am|we're|we are|what|when|where|remind|open|play|turn)\b.+)", t)
        if two:         # "delete that reminder too, I'm going to the studio now"
            done = self._delete(said, re.sub(r"(?: as well| too| also)+$", "", two["one"]), voice)
            more = done and self.a._dispatch(two["then"], voice)
            return Reply(f"{getattr(done, 'text', done)} {more.text}".strip(), more.snapshot) if more else done
        m = re.fullmatch(rf"{_DROP}\b(?P<what>.*?)\breminders?\b(?P<rest>.*)", re.sub(r"(?: as well| too| also)+$", "", t))
        if not m:
            return None
        rows, words = self._all(), f"{m['what']} {m['rest']}"
        place = self._named(words, rows)
        if place:
            here = self._all(place)
            found = self._about(re.sub(rf"\b{re.escape(plain(place))}\b", " ", re.sub(r"\b(?:i|you|just|set|when|going|made|added|my|of|those|these|that)\b", " ", plain(words))), here) or here
        elif re.search(r"\b(?:last|latest|newest|previous)\b", words) or re.fullmatch(r"\s*(?:that|this)\s*", words):
            every = self._any()
            if not every:
                return "There are no reminders."
            turns = getattr(self.a.brain, "turns", None) or [(0, "", "")]       # "that" is the one we just spoke about, and otherwise the newest
            spoken = set(text.tokens(turns[-1][2])) if re.search(r"\bthat|this\b", words) and time.time() - turns[-1][0] < 180 else set()
            about = [r for r in every if spoken and r.get("thing") and set(text.tokens(r["thing"])) <= spoken]
            found = [max(about or every, key=lambda r: r["at"])]
        elif re.fullmatch(r"(?: all| every| of| my| the| those| these)*\s*", words) and re.search(r"\ball\b|reminders\b", t):
            found = self._any()
            if not found:
                return "There are no reminders."
        else:
            found = self._about(words, rows) or self._about(words, [r for r in self._any() if r.get("thing")])
        if not found:
            about = re.sub(r"^(?:\W|the|my|that|this|about|for|of|to)+\b", "", words.strip()).strip()
            left = text.join([r["thing"] for r in self._any() if r.get("thing")][:4])
            return f"There's no reminder about {self._cased(about, said)}." + (f" I only have: {left}." if left else "") if re.match(r" ?(?:about|for|to take|to bring)\b", m["rest"]) and len(about.split()) <= 5 else None
        self.a._may_change(voice)
        for row in found:
            row["drop"]() if "drop" in row else self._drop([row])
        self.last = None
        return "Okay, that reminder is gone." if len(found) == 1 else f"Okay, all {len(found)} reminders are gone."

    def _any(self):
        """Every reminder there is, of whatever kind."""
        a, out = self.a, self._all()
        out += [{"at": r["last_seen"] or 0, "thing": r["name"], "words": "", "drop": lambda n=r["id"]: a.store.set_important(n, False)} for r in a.store.objects() if r["important"]]
        if a.routines:
            out += [{"at": r["made"], "drop": lambda n=r["id"]: a.routines.remove(n)} for r in a.routines.rows() if r["sort"] == "reminder"]
        if a.tools.onthego:
            out += [{"at": r["at"], "drop": lambda n=r["id"]: a.tools.onthego.tasks.remove(n)} for r in a.tools.onthego.tasks.rows() if r["kind"] == "remind"]
        return out


@early(r"what (?:do|should|must) i (?:have to |need to |got to )?(?:take|bring|get)(?: along| with me)? (?:to|for|when i(?:'m| am)? go(?:ing)? to) (?P<place>.+)")
def _nothing_to_take(self, voice, place):
    return f"Nothing that I know of. Say: when I'm going to {place}, remind me to take, and then what." if self.tools.going else None


def plain_article(place):
    """"studio" is "the studio" when I say it, but "Daphne's" and "work" stay."""
    if re.match(r"(?:the|my|our|a) ", place) or place.endswith("'s") or place in ("work", "school", "town", "church", "uni", "university", "college"):
        return re.sub(r"^my ", "your ", place)
    return place


def add(a, kit):
    a.tools.going = Going(a)


def forget(a):
    if a.tools.going:
        a.tools.going.shelf.remove()


ROUTES[:0] = EARLY
