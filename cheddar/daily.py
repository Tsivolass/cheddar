"""What else you can say to Cheddar: about yourself, your day, your kitchen and your habits. `commands` asks these first."""

import re
import time
from datetime import date, datetime, timedelta

from . import CheddarError, agenda, changes, text, when
from .commands import GHOST_BLOCKED, ROUTES, YES, Reply, your

EARLY = []

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
_ORDINALS = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth", "eleventh", "twelfth", "thirteenth", "fourteenth", "fifteenth",
             "sixteenth", "seventeenth", "eighteenth", "nineteenth", "twentieth", "twenty first", "twenty second", "twenty third", "twenty fourth", "twenty fifth",
             "twenty sixth", "twenty seventh", "twenty eighth", "twenty ninth", "thirtieth", "thirty first"]
_NUMBER = r"(?:\d{1,2}(?:st|nd|rd|th)?|" + "|".join(sorted((o.replace(" ", "[ -]") for o in _ORDINALS), key=len, reverse=True)) + ")"
_MONTH = "(?:" + "|".join(MONTHS) + ")"
DATE = rf"(?:the )?(?:{_NUMBER}(?: of)? {_MONTH}|{_MONTH}(?: the)? {_NUMBER})(?:,? (?:19|20)\d\d)?"

LIKING = (r"(?:am allergic to|have an? .*allergy|am (?:a )?(?:vegetarian|vegan|pescatarian|diabetic|colou?r ?blind|left handed|right handed)|(?:am )?(?:lactose|gluten) intolerant|"
          r"(?:really |also |always |never |usually |mostly )?(?:love|like|hate|prefer|enjoy|dislike|can't stand|don't (?:like|eat|drink|smoke)|do not (?:like|eat|drink)|can't (?:eat|drink|stand)|"
          r"eat|drink|work (?:at|in|as|for|from)|study|speak|live with|was born)|am (?:afraid|scared) of|have (?:\w+ )?(?:brothers?|sisters?|kids|children|a (?:son|daughter|brother|sister|cat|dog|girlfriend|boyfriend)))\b")

FOOD = r"(?:fridge|refrigerator|freezer|pantry|kitchen)"
LIST = r"(?:shopping|grocery|groceries|supermarket)(?: list)?"
LOW_WORDS = ("milk", "eggs", "bread", "butter", "cheese", "yoghurt", "yogurt", "water", "juice")

STYLES = {
    "butler": "",
    "friendly": "\n\nTalk like a good friend: warm, casual and cheerful, with everyday words. Still just as short.",
    "dry": "\n\nYour humour is very dry: deadpan understatement, a little weary, never unkind. The answer itself always comes through. Still just as short.",
    "cheeky": "\n\nBe cheeky: playful, a bit sarcastic, happy to tease the user, never mean. The answer itself always comes through. Still just as short.",
}
# The same for the short things that I say without asking Claude.
MANNERS = {
    "friendly": {"Okay.": "Sure thing.", "On it.": "On it!", "Hello.": "Hey, you're back!", "See you later.": "See you! Have fun.", "Good night.": "Sleep well!", "Done.": "All done!",
                 "Nothing that I noticed.": "Nope, nothing."},
    "dry": {"Okay.": "If I must.", "On it.": "Naturally.", "Hello.": "You're back. The house survived.", "See you later.": "I'll be here. Obviously.", "Good night.": "Good night. I'll watch the walls.",
            "Done.": "Done. No need to applaud.", "Nothing that I noticed.": "Nothing. It was riveting."},
    "cheeky": {"Okay.": "Fine, fine.", "On it.": "Yes, boss.", "Hello.": "Oh, look who's back.", "See you later.": "Don't have too much fun without me.", "Good night.": "Night night. No snoring.",
               "Done.": "Done. You're welcome.", "Nothing that I noticed.": "Nothing. You really don't trust anyone, do you?"},
}


def early(*patterns):
    def register(function):
        EARLY.extend((re.compile(p), function) for p in patterns)
        return function
    return register


# -- what you told me about yourself ------------------------------------------------------------------------------------

def day_of(words):
    """'05-03' for '3 may', 'may the third' or 'the 3rd of may 1999'. None if there is no such day."""
    month = MONTHS.index(re.search(_MONTH, words)[0]) + 1
    number = re.search(rf"\b{_NUMBER}\b", re.sub(r"\b(?:19|20)\d\d\b", "", words))[0]
    day = int(re.match(r"\d+", number)[0]) if number[0].isdigit() else _ORDINALS.index(number.replace("-", " ")) + 1
    try:
        date(2024, month, day)
    except ValueError:
        return None
    return f"{month:02d}-{day:02d}"


def shown_day(day):
    return f"{int(day[3:])} {MONTHS[int(day[:2]) - 1].capitalize()}"


def _sentence(words):
    """How a fact is kept: "I'm allergic to nuts"."""
    words = re.sub(r"\bi\b", "I", words.strip(" .,!"))
    words = re.sub(r"\bi'(?=m|ve|d|ll)", "I'", words)
    return text.capitalize(re.sub(rf"\b({_MONTH}|{'|'.join(when.DAYS)})\b", lambda m: m[1].capitalize() if m[1] != "may" or re.search(r"\d", words) else m[1], words))


def _to_you(words):
    """"I'm allergic to nuts" -> "you're allergic to nuts"."""
    swap = {"i": "you", "i'm": "you're", "i've": "you've", "i'd": "you'd", "i'll": "you'll", "my": "your", "me": "you", "mine": "yours", "am": "are", "myself": "yourself", "was": "were"}
    out = [swap.get(w.lower(), w) for w in words.split()]
    return " ".join([w if n == 0 or w != "were" or out[n - 1] == "you" else "was" for n, w in enumerate(out)])


def about(store):
    """For Claude: what the user told me about themselves."""
    rows = store.facts()
    return "What the user told you about themselves and people they know. Use it when it matters, without saying that you were told: " + "; ".join(r["words"] for r in rows[-80:]) + "." if rows else ""


@early(rf"(?:remember (?:that )?)?(?P<who>[^\W\d]+(?: [^\W\d]+)??)'?s? birthday is (?:on )?(?P<day>{DATE})", rf"(?:remember (?:that )?)?(?P<who>i) (?:was born|have my birthday) on (?P<day>{DATE})")
def _birthday(self, voice, who, day):
    self._may_change(voice)
    found = day_of(day)
    if not found:
        return "There is no such day."
    who = _without_s(self, {"my": "you", "i": "you"}.get(who, who))
    who = who if who == "you" else who.removeprefix("my ").title() if not who.startswith("my ") else who.removeprefix("my ")
    words = f"My birthday is {shown_day(found)}" if who == "you" else f"{who if who[0].isupper() else 'My ' + who}'s birthday is {shown_day(found)}"
    self.store.add_fact(words, who, found)
    return "Noted."


def _without_s(self, who):
    """"fames birthday" is Fame's, but "james birthday" is James's."""
    return who[:-1] if who.endswith("s") and who[:-1].lower() in {n.lower() for n in (*self._all_names(), *(r["who"] for r in self.store.facts()), "mom", "mum", "dad")} else who


@early(r"when is (?P<who>[^\W\d]+(?: [^\W\d]+)??)'?s? birthday")
def _when_birthday(self, voice, who):
    who = "you" if who == "my" else _without_s(self, who.removeprefix("my "))
    row = next((r for r in self.store.facts() if r["day"] and r["who"].lower() == who), None)
    if row is None:
        return None if self.brain and self.brain.available else "I don't know."
    self._known_voice(voice, "tell birthdays")
    days = _days_until(row["day"], datetime.now())
    return f"{shown_day(row['day'])}{', today' if days == 0 else ', tomorrow' if days == 1 else f', in {days} days' if days < 60 else ''}."


def _days_until(day, now):
    for year in range(now.year, now.year + 9):
        try:
            then = date(year, int(day[:2]), int(day[3:]))
        except ValueError:      # 29 February
            then = date(year, 3, 1)
        if then >= now.date():
            return (then - now.date()).days


@early(r"(?:remember|note|keep in mind)(?: that)? (?P<words>(?:i|i'm|i've|my|we|our) .+)", r"(?P<words>i(?:'m| am| have)? .+)", r"(?P<words>my fav?ou?rite (?!.*\b(?:in|on|under|at|behind|by|near) (?:the|my)\b).+ (?:is|are) .+)")
def _fact(self, voice, words):
    words = re.sub(r"^i am ", "i'm ", words)
    asked = re.sub(r"^i'm ", "i am ", words)
    if words.startswith("i") and not re.match(rf"i {LIKING}", asked):
        return None
    if not re.search(r"\b(?:i'm|i've|is|are|am|was|were|has|have|can|can't|don't|likes?|loves?|hates?|prefers?|lives?|works?|eats?|drinks?|needs?|wants?|speaks?|born)\b|^i (?!am\b)", words):
        return None     # "remember my face"
    if re.search(r"\b(?:to|should|when) (?:go|do|play|open|know|see|watch|hear|have|be)\b", words):    # "I'd like to see ..." asks for something
        return None
    self._may_change(voice)
    self.store.add_fact(_sentence(words))
    return "I'll remember that."


@early(r"what do you (?:know|remember) about me", r"what have i told you about (?:me|myself)", r"what do you (?:know|remember) about (?P<who>[^\W\d]+)")
def _about(self, voice, who=None):
    self._known_voice(voice, "talk about that")
    rows = [r["words"] for r in self.store.facts() if who is None or re.search(rf"\b{re.escape(who)}\b", r["words"].lower())]
    if not rows:
        return "Nothing yet. Tell me, for example: I'm allergic to nuts." if who is None else None
    return _listed([text.capitalize(_to_you(w)) for w in rows])


def _listed(rows, first=3):
    """The first few to hear, all of them to read."""
    more = f" And {len(rows) - first} more." if len(rows) > first else ""
    return "\n".join([" ".join(r + "." for r in rows[:first]) + more, *(r + "." for r in rows[first:])])


@early(r"what am i allergic to", r"what (?:do|don't|can't|can) i (?P<how>eat|like|drink|hate)", r"what is my (?P<fav>fav?ou?rite .+)")
def _recall(self, voice, how=None, fav=None):
    wanted = fav or (r"\b(?:eat|allerg|intoleran|vega|vegeta)" if how == "eat" else how) or "allerg"
    rows = [r["words"] for r in self.store.facts() if re.search(wanted.replace("favorite", "favourite"), r["words"].lower().replace("favorite", "favourite"))]
    if not rows:
        return None
    self._known_voice(voice, "talk about that")
    return _listed([text.capitalize(_to_you(w)) for w in rows])


@early(r"forget (?:what|everything|all) you know about me", r"forget (?:that )?(?P<words>(?:i|i'm|my|[^\W\d]+'s birthday)\b.*)")
def _forget_fact(self, voice, words=None):
    rows = self.store.facts()
    if words is None:
        self._need_bypass(voice, "delete things")
        self.store.remove_facts([r["id"] for r in rows])
        self._forgotten()
        return "Forgotten."
    asked = set(text.tokens(re.sub(r"^i am ", "i'm ", words)))
    score = lambda r: len(asked & set(text.tokens(r["words"]))) / max(1, len(asked))
    best = max(rows, key=score, default=None)
    if best is None or score(best) < 0.6:
        return None
    self._need_bypass(voice, "delete things")
    self.store.remove_facts([best["id"]])
    self._forgotten()
    return "Forgotten."


# -- what is different ---------------------------------------------------------------------------------------------------------

@early(rf"(?:what|anything|did anything|has anything|what has|what is|is anything|show me what)(?: is| has)? ?(?:changed?|different|new|moved?)(?: here| in here| in the room)?(?: {changes.SINCE})?",
       r"(?:what (?:has )?(?:changed|moved)|what is different) while (?P<since>i was) (?:out|away|gone)")
def _changed(self, voice, since=None):
    if self.store.ghost:
        return GHOST_BLOCKED
    if not self.house:
        return None
    now = datetime.now()
    start = changes.since("i left" if since == "i was" else since or "the last 24 hours", now, self.store.get_state("home", {}))
    if start is None:
        return None
    found = changes.net(self.store, start.timestamp())
    if not found:
        return "Nothing that I noticed."
    said = [changes.said(c, your(c[1]["name"])) for c in found]
    more = len(said) - changes.SAID
    spoken = text.capitalize(text.join(said[:changes.SAID] + ([f"{more} more"] if more > 0 else []))) + "."
    scenes = self.scenes
    return Reply("\n".join([spoken, *(text.capitalize(s) + "." for s in said[changes.SAID:])]), scenes and scenes.compare(start.timestamp(), found))


# -- leaving -------------------------------------------------------------------------------------------------------------------------

def _names(words):
    words = re.sub(r"\b(?:with me|along|when i (?:leave|go out|go))\b", "", words)
    return [n for n in (text.strip_article(re.sub(r"^my ", "", p.strip())) for p in re.split(r",| and ", words)) if n][:10]


@early(r"i (?:always|usually) (?:take|bring|need) (?P<names>.+?)(?: with me| along)?(?: when i (?:leave|go out|go))?", r"(?:when(?:ever)? i (?:leave|go out),? )i (?:always |usually )?(?:take|need) (?P<names>.+)",
       r"(?:check|make sure)(?: that)? i (?:have|take|don't forget) (?P<names>.+?) when i (?:leave|go out|go)")
def _always_take(self, voice, names):
    self._may_change(voice)
    names = [self._proper(n) for n in _names(names)]
    if not names:
        return None
    state = self.store.get_state
    self.store.set_state("always take", list(dict.fromkeys([*state("always take", []), *names]))[:20])
    self.store.set_state("never take", [n for n in state("never take", []) if n not in names])
    return f"Okay. If you leave without {'them' if len(names) > 1 or text.is_plural(names[0]) else 'it'}, I'll say so."


@early(r"i (?:don't|do not) (?:always |usually )?(?:take|need) (?P<names>.+?)(?: with me| along)?(?: when i (?:leave|go out|go)| any ?more)", r"stop (?:checking|asking about) (?P<names>.+?) when i (?:leave|go out|go)")
def _never_take(self, voice, names):
    self._may_change(voice)
    names = [self._proper(n) for n in _names(names)]
    state = self.store.get_state
    self.store.set_state("always take", [n for n in state("always take", []) if n not in names])
    self.store.set_state("never take", list(dict.fromkeys([*state("never take", []), *names]))[-40:])
    return "Okay, I won't mention that."


@early(r"what do i (?:usually |always |normally )?(?:take|bring)(?: with me| along)?(?: when i (?:leave|go out|go))?", r"(?:do i have|have i got) (?:everything|all my things)(?: with me)?", r"what am i forgetting",
       r"(?:did|have) i (?:forget|forgotten|forgot) (?:anything|something)")
def _my_things(self, voice):
    if not self.outings:
        return None
    usual, rows = self.outings.usual(), self.outings.forgotten()
    if rows:
        return self.outings.words(rows)
    if not usual:
        return "I don't know yet what you usually take. Tell me: I always take my keys and my wallet."
    return f"You usually take your {text.join(usual[:6])}. I don't see any of that lying around."


# -- habits ----------------------------------------------------------------------------------------------------------------------------

@early(r"(?:what are my habits|do you see any habits|what do i (?:usually |always )?do every day)")
def _habits(self, voice):
    if not self.habits:
        return None
    found = self.habits.found()
    if not found:
        return "I haven't noticed any yet."
    action, at = found[0]
    self.pending = ("habit", time.time() + 45, (action, at))
    return habit_words(self, action, at)


def habit_words(self, action, at):
    clock = text.clock(datetime.strptime(at, "%H:%M"))
    return f"You often {self.routines._act_words(action)} around {clock}. Shall I do that by myself every day?"


# -- the calendar --------------------------------------------------------------------------------------------------------------------------

_DAY = rf"(?:today|tomorrow|tonight|(?:on |this |next )?(?:{'|'.join(when.DAYS)})|(?:this|next) week|(?:this|the|at the|on the) weekend)"


@early(rf"(?:what do i have(?: planned| on| going on)?|what is (?:on )?(?:on |in )?my (?:calendar|schedule|agenda|plans?)(?: for)?|what are my (?:plans|appointments)(?: for)?|do i have (?:anything|something|any appointments|plans)(?: planned| on)?|"
       rf"what is (?:happening|planned)|am i (?:busy|free)|what does my (?:day|week) look like)(?: ?(?P<day>{_DAY}))?")
def _calendar(self, voice, day=None):
    if not self.agenda:
        return None
    self._known_voice(voice, "read your calendar")
    start, end, words = agenda.span(day or "today", datetime.now())
    events = self.agenda.between(start.timestamp(), end.timestamp())
    if not events:
        if not self.agenda.link and not self.store.get_state("entries", []):
            return "Your calendar isn't connected yet. You can do that on my Settings page. Or tell me: add dentist to my calendar tomorrow at 5."
        return f"Nothing {words}."
    if (end - start) > timedelta(days=1, hours=1):
        rows = [f"{datetime.fromtimestamp(e['start']):%A}, {self.agenda.words(e)}" for e in events]
    else:
        rows = [self.agenda.words(e) for e in events]
    more = f", and {len(rows) - 4} more" if len(rows) > 4 else ""
    return "\n".join([f"{text.capitalize(text.join(rows[:4]) if not more else ', '.join(rows[:4]))}{more}.", *(text.capitalize(r) + "." for r in rows[4:])])


@early(r"what is (?:my )?next(?: (?:appointment|meeting|event|on my calendar|thing on my calendar))?", r"when is my next (?:appointment|meeting|event)")
def _next(self, voice):
    if not self.agenda:
        return None
    self._known_voice(voice, "read your calendar")
    now = time.time()
    found = next((e for e in self.agenda.between(now, now + agenda.AHEAD * 86400) if e["start"] > now), None)
    return f"{text.capitalize(found['title'])}, {_moment(found)}." if found else "Nothing that I know of."


def _moment(e):
    """'tomorrow at 5:00 PM', 'on Friday 3 May'"""
    then, now = datetime.fromtimestamp(e["start"]), datetime.now()
    days = (then.date() - now.date()).days
    day = "today" if days == 0 else "tomorrow" if days == 1 else f"on {then:%A}" if days < 7 else f"on {then:%A} {then.day} {then:%B}"
    return day if e["all_day"] else f"{day} at {text.clock(then)}"


@early(r"when is (?:my |the )?(?P<name>.+)", r"(?:what time|when) (?:do i have|is) (?:my |the )?(?P<name>.+)")
def _when_event(self, voice, name):
    found = self.agenda and self.agenda.find(name)
    if not found:
        return None
    self._known_voice(voice, "read your calendar")
    return f"{text.capitalize(_moment(found))}."


@early(r"(?:add|put|write|save) (?P<title>.+?) (?:to|in|on|into) (?:my |the )?(?:calendar|schedule|agenda)(?:,? (?:for )?(?P<when>.+))?", r"(?:add|put|write|save) (?P<title>.+?),? (?P<when>.+?) (?:to|in|on|into) (?:my |the )?(?:calendar|schedule|agenda)",
       r"i(?:'ve| have) (?:got )?(?:an? |the |my )?(?P<title>[^,]*?\b(?:appointment|meeting|exam|test|class|lesson|interview|date|party|flight|dinner|reservation|training|dentist|doctor|shift|concert)\b[^,]*?),? (?P<when>(?:today|tomorrow|tonight|on|at|next|in) .+|tomorrow|today|tonight)")
def _add_event(self, voice, title, when=None):
    from . import when as clock
    if not self.agenda:
        return None
    words, now = f"{title} {when or ''}".strip(), datetime.now()
    place = re.search(r" (?:at|in) (?P<x>(?:the )?[^\W\d][\w' ]*)$", title)
    words = re.sub(rf"\b(?:on )?({DATE})\b", lambda m: "@" + (day_of(m[1]) or "x"), words)
    dated = re.search(r"@(\d\d)-(\d\d)", words)
    if dated:
        rest = re.sub(r",? ?@\S+ ?", " ", words).strip()
        month, day = int(dated[1]), int(dated[2])
        year = now.year + ((month, day) < (now.month, now.day))
        at = re.search(rf"(?:at|by) ({clock.CLOCK})", rest)
        then, all_day = datetime(year, month, day), not at
        if at:
            hour, minute = map(int, clock.usual(at[1]).split(":"))
            then, rest = then.replace(hour=hour, minute=minute), (rest[:at.start()] + rest[at.end():]).strip()
        title = rest
    else:
        found = next(((m, r) for m, r in clock.split(words, now) if isinstance(m, datetime)), None)
        if not found:
            return None if when is None and "calendar" not in words and not title else "When is it? Say: add dentist to my calendar tomorrow at 5."
        then, title = found
        all_day = not re.search(rf"\b(?:at|by|tonight|in {clock.SPAN})\b|{clock.CLOCK}$", words) or bool(re.fullmatch(rf".*\b(?:{clock.ONE_DAY})", words) and not re.search(r"\bat\b|tonight", words))
        if all_day:
            then = then.replace(hour=0, minute=0)
    self._may_change(voice)
    title = text.capitalize(re.sub(r"^(?:an? |the )", "", re.sub(r" (?:for|on|at)$", "", title.strip(" ,"))))
    row = self.agenda.add(title, then.timestamp(), place["x"] if place and place["x"] in title.lower() else "", all_day)
    return f"{title}, {_moment({'start': row['at'], 'all_day': all_day})}. It's in."


@early(r"(?:remove|delete|cancel|take) (?:my |the )?(?P<name>.+?) (?:from|off|out of|in|on) (?:my |the )?(?:calendar|schedule|agenda)")
def _remove_event(self, voice, name):
    found = self.agenda and self.agenda.find(name)
    if not found:
        return "I don't see that in your calendar."
    if "id" not in found:
        return "That one is in your online calendar, and I can only read that."
    self._may_change(voice)
    self.agenda.remove(found["id"])
    return f"{found['title']} is off your calendar."


# -- the kitchen ----------------------------------------------------------------------------------------------------------------------------

def shopping(store):
    return store.get_state("shopping", [])


def buy(store, names):
    """Put these on the list. Returns the ones that weren't there."""
    rows = shopping(store)
    new = [n for n in names if not any(text.same_exact(n, r) for r in rows)]
    store.set_state("shopping", [*rows, *new][:200])
    return new


def _foods(words):
    return [n for n in (re.sub(r"^(?:some|any|a|an|the|more|my|of|bit of|little) ", "", p.strip(" .")) for p in re.split(r",| and ", words)) if n][:30]


@early(rf"(?:add|put|write|get) (?P<what>.+?) (?:to|on|onto|in) (?:the |my |our )?{LIST}", r"(?:we|i)(?:'re| are|'m| am) (?:all |nearly |almost )?(?:out of|running out of|low on) (?P<what>.+)", r"(?:we|i) (?:ran|have run|'ve run) out of (?P<what>.+)",
       r"(?:we|i) need (?:to buy|to get|more) (?P<what>.+)", r"there is no (?:more )?(?P<what>[^\W\d]+) left", r"buy (?P<what>.+)")
def _buy(self, voice, what):
    self._may_change(voice)
    names = _foods(what)
    buy(self.store, names)
    if self.store.get_state("fridge"):
        self.store.set_state("fridge", {**self.store.get_state("fridge"), "items": [i for i in self.store.get_state("fridge")["items"] if i["name"] not in names]})
    return f"{text.capitalize(text.join(names))} {'are' if len(names) > 1 or text.is_plural(names[0]) else 'is'} on the list."


@early(rf"(?:what is |read |show |tell me )?(?:me )?(?:on )?(?:the |my |our )?{LIST}", r"what (?:do (?:we|i) need(?: to buy| from the shop)?|should (?:i|we) buy|do (?:we|i) have to buy)")
def _shopping(self, voice):
    rows = shopping(self.store)
    return f"{text.capitalize(text.join(rows))}." if rows else "The shopping list is empty."


@early(rf"(?:clear|empty|delete|wipe) (?:the |my |our )?{LIST}", r"i(?:'ve| have)? (?:did|done) the shopping", r"i bought everything")
def _shopped(self, voice):
    self._may_change(voice)
    self.store.set_state("shopping", [])
    return "The list is empty."


@early(rf"(?:remove|delete|take|cross|tick|strike) (?P<what>.+?) (?:from|off|out of)(?: of)? (?:the |my |our )?{LIST}", r"i(?:'ve| have)? (?:bought|got) (?P<what>.+)")
def _bought(self, voice, what):
    rows, names = shopping(self.store), _foods(what)
    left = [r for r in rows if not any(text.same_exact(r, n) for n in names)]
    if len(left) == len(rows):
        return None if re.match(r"\W*i\b", self._said, re.I) else "That isn't on the list." if rows else None
    self._may_change(voice)
    self.store.set_state("shopping", left)
    return "Crossed off."


def stock(self, frames):
    """Look at pictures of the fridge and remember what is in it. Returns what to say."""
    if self.brain is None:
        raise CheddarError("I need Claude for that.")
    items = self.brain.groceries(frames)
    if not items:
        raise CheddarError("I don't see any food there. Hold the camera closer, with the light on.")
    before = {i["name"] for i in self.store.get_state("fridge", {}).get("items", [])}
    names = [i["name"] for i in items]
    out = [n for n in sorted(before) if not any(text.same_exact(n, m) for m in names)]
    low = [i["name"] for i in items if i["low"]]
    self.store.set_state("fridge", {"at": time.time(), "items": items, "out": out})
    want = [n for n in dict.fromkeys(out + low) if not any(text.same_exact(n, r) for r in shopping(self.store))][:5]
    said = f"I see {text.pluralize(len(items), 'thing')}."
    if want:
        self.pending = ("buy", time.time() + 45, want)
        gone = [n for n in want if n in out]
        said += f" {text.capitalize(text.join(want))} {'are' if len(want) > 1 or text.is_plural(want[0]) else 'is'} {'gone' if gone == want else 'running low'}. Shall I put {'them' if len(want) > 1 or text.is_plural(want[0]) else 'it'} on the shopping list?"
    return "\n".join([said, text.capitalize(text.join(names)) + "."])


@early(rf"(?:look (?:in|at|into)|check|scan|see) (?:the |my |our )?{FOOD}", rf"(?:this is|here is|remember) (?:what is in )?(?:the |my |our )?{FOOD}", r"(?:remember|look at) (?:these|this) (?:groceries|food)", r"this is the shopping")
def _look_in_fridge(self, voice):
    if self.store.ghost:
        return GHOST_BLOCKED
    self._may_change(voice)
    frame = self._best_view()
    if frame is None:
        return "I don't see it from here. Take a photo with your phone on my Control page, under Kitchen."
    return stock(self, [frame])


@early(rf"what is (?:left )?in (?:the |my |our )?{FOOD}", r"what (?:food|groceries) do (?:we|i) have(?: left)?", r"what do (?:we|i) have to eat")
def _in_fridge(self, voice):
    fridge = self.store.get_state("fridge")
    if not fridge:
        return "I haven't seen inside yet. Take a photo on my Control page, under Kitchen."
    names = [i["name"] for i in fridge["items"]]
    old = "" if time.time() - fridge["at"] < 2 * 86400 else f" That was {text.humanize(fridge['at'])}."
    more = f" and {len(names) - 8} more" if len(names) > 8 else ""
    return "\n".join([f"{text.capitalize(', '.join(names[:8]) + more if more else text.join(names))}.{old}", *([text.capitalize(text.join(names[8:])) + "."] if more else [])])


@early(r"(?:do (?:we|i) (?:still )?have|is there|are there|have (?:we|i) got)(?: any| some)?(?: more)? (?P<name>[^\W\d]+(?: [^\W\d]+)?)(?: left)?(?: in the fridge)?")
def _have_food(self, voice, name):
    fridge = self.store.get_state("fridge")
    if not fridge:
        return None
    if any(text.same_exact(name, i["name"]) or set(text.tokens(name)) <= set(text.tokens(i["name"])) for i in fridge["items"]):
        return f"Yes, {'when I last looked' if time.time() - fridge['at'] < 86400 else text.humanize(fridge['at']) + ' there was'}."
    return "No." if any(text.same_exact(name, n) for n in fridge.get("out", [])) else None


@early(r"what (?:can|could|should|shall) (?:i|we) (?:cook|make|eat|have)(?: (?:for|with|from) .+| today| tonight| now)?", r"(?:suggest|give me|find me|think of) (?:a |some )?(?:meal|recipe|dinner|lunch|breakfast|something to (?:eat|cook))s?(?: .*)?",
       r"what is for (?:dinner|lunch|breakfast)")
def _cook(self, voice):
    fridge = self.store.get_state("fridge")
    first = self.tools.fresh.for_cooking() if self.tools.fresh else []
    if not (fridge or first) or self.brain is None:
        return None
    there = f"In the fridge, seen {text.humanize(fridge['at'])}: {', '.join(i['name'] for i in fridge['items'])}. " if fridge else ""
    there += f"These go off soon and should be used up first: {', '.join(first)}. " if first else ""
    return self._ask_claude(self._said, voice, f"{there}Suggest one meal that needs little else, and respect allergies and what they don't eat.")


# -- how I sound ----------------------------------------------------------------------------------------------------------------------------------

@early(r"(?:be|talk|sound|act)(?: (?:a bit|a little|much))?(?: more| like an?)? (?P<style>butler|friendly|dry|cheeky|funny|sarcastic|polite|formal|normal|serious|friend|casual)(?:er)?(?: with me| to me)?")
def _style(self, voice, style):
    self._may_change(voice)
    style = {"funny": "cheeky", "sarcastic": "cheeky", "polite": "butler", "formal": "butler", "normal": "butler", "serious": "butler", "friend": "friendly", "casual": "friendly"}.get(style, style)
    self.store.set_state("style", style)
    return {"butler": "Very well.", "friendly": "Sure thing!", "dry": "How thrilling.", "cheeky": "Oh, you'll regret that."}[style]


@early(r"(?:change|switch) your voice", r"(?:use|try|give me) (?:another|a different|the next) voice", r"(?:use|try) voice(?: number)? (?P<number>\d+|one|two|three|four|five|six|seven|eight|nine|ten)")
def _voice(self, voice, number=None):
    self._may_change(voice)
    now = self.store.get_state("voice number", 0)
    chosen = when.count(number) - 1 if number else (now + 1) % 10
    if not 0 <= chosen <= 9:
        return "I have ten voices, one to ten."
    self.store.set_state("voice number", chosen)
    return f"This is voice {chosen + 1}."


@early(r"(?:turn |switch )?(?P<state>on|off) (?:the )?gam(?:ing|e) mode", r"(?:turn |switch )?(?:the )?gam(?:ing|e) mode(?: (?P<state>on|off))?", r"(?:start|enable) gam(?:ing|e) mode(?P<state>)", r"(?P<state>stop|end|disable|leave) gam(?:ing|e) mode")
def _gaming(self, voice, state=None):
    if not self.gaming:
        return None
    on = state in (None, "", "on")
    self.gaming.switch(on)
    return "Gaming mode. I'll keep quiet." if on else "Gaming mode is off."


@early(r"(?:speak|talk|answer)(?: to me)?(?: in)? (?P<which>greek|english)(?: with me| please)?", r"(?:switch|change) to (?P<which>greek|english)", r"(?:i|we) (?:also )?speak (?P<which>greek)",
       r"(?:no,? |just |only |from now on,? |always |can you )*(?:(?:keep|stick|go back|switch back) to|(?:speak|talk|use|answer|reply|say (?:it|that))(?: to me)?(?: only| just)?(?: in)?|in)? ?(?:only |just )?(?P<only>english)(?: only| instead| from now on| to me| with me| please)*",
       r"(?:stop|quit|don't|do not|no)(?: more)? ?(?:speaking|talking|answering|using|speak|talk|use|answer)?(?: to me)?(?: in)? (?P<no>greek)(?: to me| with me| any ?more| please)*")
def _language(self, voice, which="", only=None, no=None):
    which = which or "english"
    self._may_change(voice)
    self.store.set_state("language", "el" if which == "greek" else "en")
    self.store.set_state("only english", which != "greek")
    return "Εντάξει. Μπορείς να μου μιλάς ελληνικά ή αγγλικά." if which == "greek" else "Okay, English it is."


# -- answers to my own questions ---------------------------------------------------------------------------------------------------------------------

def answer(self, kind, data, t):
    """A yes or no to one of the questions above, or None if it was something else."""
    yes, no = re.fullmatch(YES, t), re.match(r"(?:no|nope|don't|never|not now|stop)\b", t)
    if not yes and not no:
        return None
    self.pending = None
    if kind == "buy":
        if yes:
            buy(self.store, data)
        return "Okay."
    row = self.habits.answer(*data, bool(yes))
    return f"Okay, every day at {text.clock(datetime.strptime(data[1], '%H:%M'))}. You can change that on my Control page." if row else "Okay, I won't ask again."


ROUTES[:0] = EARLY
