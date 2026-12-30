"""\"Which features are currently available?": the list in abilities.py, with what works here right now, spoken, on the Tools page and as a file."""

import re

from . import __version__, pc, text, tools
from .abilities import FEATURES, HOW, NEEDS, TOPICS, _all, listing
from .commands import HELP, ROUTES, Reply, normalise

EARLY, early = tools.sentences()
FILE = "Cheddar features.txt"
HEAD = "Everything Cheddar can do"
_LIST = r"(?:features?|abilities|functions|commands|skills)"
_HAVE = r"(?: (?:do you have|have you got|does cheddar have|you have|are there|that you have))?"

# What people say for a topic, besides its own words.
ALSO = {"Finding things": "find search lost keys", "Learning what things are": "recognise recognize teach learn objects", "People": "face faces voice voices guard security bypass",
        "Music, TV and lights": "music spotify youtube television light tv", "Your computer": "computer pc desktop windows typing files", "Your day": "calendar timer timers alarms weather reminder reminders rules",
        "At home": "home house kitchen food cooking laundry packing room", "Letters, papers and learning": "letter letters paper papers reading study school learning forms", "Games": "game gaming play playing",
        "Making games": "unity gamedev developing development projects bug bugs", "Health": "health medicine sleep workout exercise fitness", "Money and orders": "money parcels prices shopping subscriptions",
        "Your phone": "phone mobile iphone android", "You and a friend": "friend friends calls call calling", "Several Cheddars": "cheddars rooms speakers", "Languages and notes": "greek translation translate language languages notes", "Cheddar itself": "cheddar yourself settings privacy"}


def _missing(a):
    """The keys of NEEDS that this Cheddar doesn't have now."""
    hands, friends = a.hands, a.friends.link.friends() if a.friends and a.friends.on else []
    there = {"camera": bool(a.house and a.house.watchers), "claude": bool(a.brain and a.brain.available), "friend": bool(friends), "windows": pc.WINDOWS,
             "phone": bool(a.tools.phones and a.tools.phones.lines.known()),
             "spotify": bool(hands and hands.spotify.connected), "tv": bool(hands and hands.tv.known), "lights": bool(hands and hands.lights.known),
             "city": bool(a.store.get_state("city")), "owner": bool(a.store.get_state("owner", ""))}
    return {n for n in NEEDS if not there[n]}


def look(a):
    """[(topic, [(feature, "ready" or "off" or "needs", what to do about it, the page for that)])]"""
    missing = _missing(a)
    out = []
    for topic, features in TOPICS.items():
        rows = []
        for f in features:
            lacks = [n for n in f.needs if n in missing]
            if lacks:
                how = "This only works on Windows." if "windows" in lacks else f"Needs {_all([NEEDS[n] for n in lacks])}. {HOW[lacks[0]][0]}"
                rows.append((f, "needs", how, "" if "windows" in lacks else HOW[lacks[0]][1]))
            elif f.switch and not a.store.get_state(*f.switch[:2]):
                how = f.switch[2]
                rows.append((f, "off", (f"{how}." if how[:1].isupper() else f"Say: {how}.") if how else "Switched off.", ""))
            else:
                rows.append((f, "ready", "", ""))
        out.append((topic, rows))
    return out


def as_file(a):
    now = {f.name: (state, how) for _, rows in look(a) for f, state, how, _ in rows}
    ready = sum(s == "ready" for s, _ in now.values())
    head = f"{HEAD} (version {__version__})\n\n{len(FEATURES)} features. {ready} of them are ready on this computer."
    later = [f"* {name}: {how}" for name, (state, how) in now.items() if state != "ready"]
    return head + ("\n\nNOT READY HERE YET\n" + "\n".join(later) if later else "") + "\n\n" + listing() + "\n"


def _names(rows):
    return ", ".join(f.name for f, *_ in rows)


@early(r"help(?: me)?", r"what (?:else )?can you (?:all )?do(?: for me| right now| now)?", r"what can i (?:say|ask)(?: you)?", r"commands",
       rf"(?:tell me |show me |list |read me |give me )?(?:what|which|all|every|the|your|all the|all your|all of your|a list of(?: all)?(?: the| your)?|the list of(?: all)?(?: the| your)?|every single)(?: (?:other|available|current|new))*(?: cheddar)? {_LIST}"
       rf"{_HAVE}(?: (?:are|is))?(?: there)?(?: (?:currently|right now|now|at the moment))?(?: (?:available|there|ready|working|on|active|possible))?(?: (?:currently|right now|now|at the moment|today))?",
       rf"(?:list|show me|show|tell me) {_LIST}", rf"what are (?:all )?(?:your|the|all your|all the)(?: (?:available|current))? {_LIST}", rf"what {_LIST}{_HAVE}", r"what are you (?:able to do|capable of)")
def _features(self, voice):
    if self.tools.features is None:
        return HELP
    found = look(self)
    rows = [r for _, topic in found for r in topic]
    ready, off, needs = (sum(r[1] == s for r in rows) for s in ("ready", "off", "needs"))
    later = [f"{off} {'is' if off == 1 else 'are'} switched off"] * bool(off) + [f"{needs} {'needs' if needs == 1 else 'need'} something first"] * bool(needs)
    self.tools.features("tools#features")
    return Reply(f"I can do {len(rows)} things, and {'all' if ready == len(rows) else ready} of them are ready. The list is on the screen.\n"
                 + "\n".join(f"{topic}: {_names(topic_rows)}." for topic, topic_rows in found) + (f"\n{text.capitalize(' and '.join(later))}." if later else ""))


@early(rf"(?:what|which)(?: of (?:your|the))? {_LIST} (?:are|is) (?:(?:still |currently |switched |turned )*off|not (?:on|ready|available|working)|missing|unavailable)(?: (?:yet|now|right now))?",
       rf"(?:what|which)(?: of (?:your|the))? {_LIST} (?:still )?(?:need|needs|require) (?:something|setup|to be set up|setting up)(?: first)?", r"what (?:do you still need|can you not do yet|can't you do yet|is not set up(?: yet)?)")
def _not_ready(self, voice):
    if self.tools.features is None:
        return HELP
    rows = [r for _, topic in look(self) for r in topic if r[1] != "ready"]
    if not rows:
        return "Nothing. All of my features are ready."
    self.tools.features("tools#features")
    return Reply(f"{text.pluralize(len(rows), 'feature')} {'is' if len(rows) == 1 else 'are'} off or {'needs' if len(rows) == 1 else 'need'} something. The list is on the screen.\n" + "\n".join(f"{f.name}: {how}" for f, _, how, _ in rows))


@early(rf"(?:save|write|put|export|give me|make|send me|create)(?: me)? (?:a |the )?(?:list of )?(?:all )?(?:of )?(?:the |your )?(?:every )?{_LIST}(?: list)? (?:as|in|into|to) a (?:text )?file", rf"(?:give me|make|save|write|create|export)(?: me)? a (?:text )?file (?:with|of) (?:all |every )?(?:of )?(?:the |your )?{_LIST}")
def _file(self, voice):
    if self.tools.features is None:
        return HELP
    folder = pc.Computer._folder("Downloads")
    path = next(p for n in range(1, 1000) for p in [folder / (FILE if n == 1 else FILE.replace(".txt", f" {n}.txt"))] if not p.exists() or _mine(p))
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(as_file(self), encoding="utf-8")
    except OSError:
        return "I couldn't write into your Downloads folder. The Tools page has the same list, with a button to save it."
    return f"It's in Downloads, called {path.name}."


def _mine(path):
    try:
        with path.open(encoding="utf-8") as f:
            return f.read(len(HEAD)) == HEAD
    except (OSError, UnicodeDecodeError):
        return False


_SKIP = set("a an the my your me i to for of in on at with that this is are it do does can could you have there any some something thing things feature features get and or when what".split())


def _words(words):
    """Without the small ones and without endings: "parcels" and "a parcel" are the same."""
    return {re.sub(r"(?:ing|ies|es|s|e|y)$", "", w) if len(w) > 4 else w for w in re.findall(r"[^\W_]+", words.lower()) if w not in _SKIP}


def search(a, words):
    """The rows of `look` that have to do with these words, the best first."""
    wanted = _words(words)
    if not wanted:
        return []
    scored = []
    for _, rows in look(a):
        for row in rows:
            f = row[0]
            sets = [(3, f.name), (2, f.does), (1, " ".join(f.say) + " " + f.better)]
            points = 0
            for w in wanted:
                points += next((p for p, t in sets if w in _words(t)), 0)
            if points >= 2 * len(wanted):
                scored.append((points, row))
    return [row for _, row in sorted(scored, key=lambda s: -s[0])]


@early(r"(?:do you have|is there|have you got|are there|which is)(?: an?| any| the)? (?:features?|abilit(?:y|ies)) (?:for|about|to|that) (?P<about>.+)", rf"(?:what|which) (?:features?|abilities){_HAVE} (?:for|about|with|around) (?P<about>.+)",
       r"what can you do (?:for|about|with|in|around) (?P<about>.+)", claude=True)
def _about(self, voice, about):
    if self.tools.features is None:
        return None
    words = _words(about)
    if not words:
        return None
    rows = search(self, about)[:3]
    topic = next((t for t in TOPICS if words <= _words(t)), None)
    if not topic and not (rows and words & _words(rows[0][0].name)):        # "for games" is the topic, "for parcels" the feature, "in the kitchen" the topic again
        topic = next((t for t, also in ALSO.items() if words <= _words(also)), None)
    if topic:
        rows = dict(look(self))[topic]
        return f"{topic}: {_names(rows)}.\n" + "\n".join(_line(r) for r in rows)
    if not rows:        # "what can you do for a headache" is a question for Claude
        return "I have no feature for that." if re.search(r"\bfeature|\babilit", normalise(self._said)) else None
    return f"Yes, {rows[0][0].name}. " + _line(rows[0], False) + "".join("\n" + _line(r) for r in rows[1:])


def _line(row, name=True):
    f, state, how, _ = row
    return (f"{f.name}: " if name else "") + f.does + (f" Say: {f.say[0]}." if f.say[0] else "") + (f" {how}" if state != "ready" else "")


def add(a, kit):
    a.tools.features = kit.show
    return []


ROUTES[:0] = EARLY
