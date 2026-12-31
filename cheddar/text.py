"""Words: spoken timestamps, plurals, names, and matching what people say to what is stored.

Matching is deliberately graded. `match_strength` returns STRONG when two names
plausibly mean the same thing and WEAK when they merely share a word, so callers
can say "the closest thing is..." instead of giving a confident wrong answer.
"""

import re
import unicodedata
import time
from datetime import datetime

STRONG = 2
WEAK = 1
NONE = 0

FILLER = set(
    "a an the my your our his her their of is are was were be been in on at to for from with and or "
    "i it its this that these those some any please do does did have has had got me you we there "
    "one ones thing things stuff again now hey".split()
)

# Words that name a broad kind of thing. Sharing only one of these is not a match:
# an HDMI cable is not a DisplayPort cable.
GENERIC = set(
    "cable stick drive adapter charger cord dongle case box unit block item bag holder stand "
    "pack set pair tool part paper card bottle".split()
)

# Each group is a set of names people use for the same object. The first entry
# is the canonical one.
SYNONYMS = [
    ["cell phone", "phone", "mobile", "mobile phone", "smartphone", "iphone", "cellphone"],
    ["glasses", "eyeglasses", "spectacles", "reading glasses", "sunglasses", "shades"],
    ["earphones", "earbuds", "airpods", "earphone", "ear buds", "earpods"],
    ["headphones", "headset", "headphone", "head phone"],
    ["screen", "tv", "television", "monitor", "telly", "display"],
    ["couch", "sofa", "settee"],
    ["remote", "remote control", "tv remote", "clicker", "controller"],
    ["power adapter", "charger", "adapter", "power brick", "phone charger", "laptop charger", "converter"],
    ["wallet", "purse", "billfold"],
    ["handbag", "purse", "bag", "satchel"],
    ["backpack", "rucksack", "school bag", "bag"],
    ["suitcase", "luggage"],
    ["cup", "mug", "coffee mug", "coffee cup"],
    ["keys", "key", "house keys", "car keys", "keychain"],
    ["laptop", "notebook computer", "macbook"],
    ["trash can", "bin", "trash", "garbage can", "rubbish bin", "wastebasket"],
    ["pen", "pencil", "biro"],
    ["power outlet", "outlet", "socket", "plug socket"],
    ["extension cord", "power strip", "extension lead", "extension"],
    ["watch", "wristwatch", "wrist watch", "smartwatch"],
    ["clock", "alarm clock"],
    ["lamp", "light", "desk lamp"],
    ["stuffed toy", "teddy", "teddy bear", "plushie", "soft toy", "stuffed animal"],
    ["tissues", "tissue", "tissue box", "kleenex"],
    ["router", "modem", "wifi router"],
    ["shelf", "cabinet", "cupboard", "drawers", "dresser", "bookshelf"],
    ["plant", "potted plant"],
    ["picture", "picture frame", "poster", "painting", "photo frame"],
    ["shoes", "sneakers", "trainers", "shoe"],
    ["notes", "notepaper", "sticky note", "sticky notes"],
    ["mouse", "computer mouse"],
    ["usb stick", "flash drive", "thumb drive", "usb drive", "memory stick", "pen drive"],
    ["display port cable", "display port", "displayport cable", "displayport"],
    ["tape measure", "ruler", "measuring tape"],
    ["scissors", "scissor"],
    ["hair dryer", "hairdryer", "blow dryer"],
    ["hat", "cap", "beanie"],
    ["bucket", "barrel"],
    ["fan", "ventilator"],
]

NUMBERS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "dozen": 12,
    "a dozen": 12, "couple": 2, "a couple": 2, "a couple of": 2, "couple of": 2,
    "a pair of": 1, "fifteen": 15, "twenty": 20,
}

# Things speech-to-text gets wrong often enough to be worth fixing up front.
_FIXES = [
    (re.compile(r"\bh\.?\s?d\.?\s?m\.?\s?i\b\.?|\bhmi\b", re.I), "hdmi"),
    (re.compile(r"\bu\.?\s?s\.?\s?b\b(?:\.(?=\s))?", re.I), "usb"),
    (re.compile(r"\b(?:gigabytes?|gigs?)\b", re.I), "gb"),
    (re.compile(r"\b(?:terabytes?|teras?)\b", re.I), "tb"),
    (re.compile(r"(\d)\s+(gb|tb|mb|mm|cm|w)\b", re.I), r"\1\2"),
]


def clean_speech(text):
    """Fix common mis-hearings without changing the meaning."""
    text = text.replace("\u2019", "'")
    for pattern, replacement in _FIXES:
        text = pattern.sub(replacement, text)
    return re.sub(r"\s+", " ", text).strip()


# Different words for exactly the same thing, wherever they appear in a name.
_SAME = {"cord": "cable", "lead": "cable", "gray": "grey", "colour": "color", "television": "tv",
         "dad": "father", "daddy": "father", "mum": "mother", "mom": "mother", "mam": "mother",
         "grandma": "grandmother", "granny": "grandmother", "grandpa": "grandfather", "granddad": "grandfather"}
FAMILY = {"father", "mother", "brother", "sister", "grandmother", "grandfather", "grandma", "grandpa", "dad", "mum", "mom",
          "wife", "husband", "girlfriend", "boyfriend", "partner", "friend", "son", "daughter", "uncle", "aunt", "cousin", "cat", "dog"}


def singular(word):
    if word in ("glasses", "scissors", "headphones", "earphones", "series", "gas", "bus", "canvas", "pliers"):
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if re.search(r"(ss|sh|ch|x|zz)es$", word):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")) and len(word) > 3:
        return word[:-1]
    return word


def singular_phrase(phrase):
    words = phrase.split()
    return " ".join(words[:-1] + [singular(words[-1])]) if words else phrase


def tokens(text):
    """Meaningful words, lowercased and singular, in order."""
    words = re.findall(r"[^\W_]+(?:'[^\W_]+)?", clean_speech(text).lower())
    words = [singular(re.sub(r"'s$", "", w)) for w in words if w not in FILLER]
    return [_SAME.get(w, w) for w in words]


def _key(name):
    return " ".join(tokens(name))


_GROUPS = [{_key(name) for name in group} for group in SYNONYMS]


def _match_one(query, candidate):
    if not query or not candidate:
        return NONE
    if query == candidate:
        return STRONG
    q, c = query.split(), candidate.split()
    # The last word says what kind of thing it is. "phone charger" and "phone"
    # share a word but are different objects.
    if q[-1] == c[-1] and (set(q) <= set(c) or set(c) <= set(q)):
        return STRONG
    if (set(q) & set(c)) - GENERIC:
        return WEAK
    return NONE


def match_strength(query, candidate):
    """STRONG, WEAK or NONE for how well a spoken name fits a stored one."""
    q, c = _key(query), _key(candidate)
    best = _match_one(q, c)
    if best == STRONG:
        return STRONG
    for group in _GROUPS:
        if q in group and c in group:
            return STRONG
    # "my black phone" should still reach "cell phone" through the synonyms.
    for group in _GROUPS:
        if c in group and any(_match_one(q, alias) == STRONG and set(alias.split()) <= set(q.split())
                              for alias in group):
            return STRONG
    # Different words, same broad noun ("hdmi cable" / "display port cable"):
    # worth naming as a near miss, never as the answer.
    if best == NONE and q and c and q.split()[-1] == c.split()[-1]:
        return WEAK
    return best


def bare(words):
    """Lower case, without accents, and with one kind of Greek s: what is left when people write and hear things differently."""
    plain = "".join(c for c in unicodedata.normalize("NFD", words.lower()) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", re.sub(r"[^\w ]", " ", plain.replace("ς", "σ"))).strip()


def same_exact(a, b):
    return _key(a) == _key(b)


def best_match(query, items, name=lambda item: item):
    """(item, strength) for the best fit, or (None, NONE). Ties prefer exact, then shortest."""
    best, best_rank = None, None
    for item in items:
        candidate = name(item)
        strength = match_strength(query, candidate)
        if not strength:
            continue
        rank = (-strength, not same_exact(query, candidate), len(candidate))
        if best_rank is None or rank < best_rank:
            best, best_rank = item, rank
    return (best, -best_rank[0]) if best_rank else (None, NONE)


def coverage(query, haystack):
    """0..1: how much of what was asked for this text accounts for, ignoring generic words."""
    q, h = set(tokens(query)), set(tokens(haystack))
    for group in _GROUPS:
        if any(set(alias.split()) <= h for alias in group):
            for alias in group:
                if set(alias.split()) <= q:
                    h |= set(alias.split())
    total = sum(0.3 if w in GENERIC else 1.0 for w in q)
    return sum(0.3 if w in GENERIC else 1.0 for w in q & h) / total if total else 0.0


def number(n):
    """'two' for 2, as it is said in a sentence."""
    return next((w for w, v in NUMBERS.items() if v == n and n <= 12 and w not in ("a", "an")), str(n))


_UNITS = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: n * 10 for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_ANY = "|".join([*sorted([*_UNITS, *_TENS], key=len, reverse=True), "hundred", "thousand"])
SPOKEN = rf"(?:\d[\d.,]*\d|\d|(?:a |minus )?(?:{_ANY})(?:(?: and |[ -])(?:{_ANY}|point))*)"       # a number as somebody says it, for patterns


def value(words):
    """400 for "four hundred" and "400", 1250.5 for "1,250.50" and "1250,5". None if it isn't a number."""
    words = words.strip().lower()
    if re.fullmatch(r"-?\d{1,3}(?:([.,])\d{3})(?:\1\d{3})*(?:[.,]\d{1,2})?", words):
        cents = re.search(r"[.,](\d{1,2})$", words)
        return float(re.sub(r"[.,]", "", words[:cents.start()] if cents else words) + (f".{cents[1]}" if cents else ""))
    if re.fullmatch(r"-?\d+(?:[.,]\d+)?", words):
        return float(words.replace(",", "."))
    whole, _, after = words.partition(" point ")
    total = part = 0
    said = re.sub(r"\band\b|-", " ", whole).split()
    minus = said[:1] == ["minus"]
    for w in said[1:] if minus or said[:1] == ["a"] else said:
        if w in _UNITS or w in _TENS or w.isdigit():
            part += int(w) if w.isdigit() else _UNITS.get(w, _TENS.get(w, 0))
        elif w == "hundred":
            part = (part or 1) * 100
        elif w == "thousand":
            total, part = total + (part or 1) * 1000, 0
        else:
            return None
    if not said or minus and len(said) == 1 or said == ["a"]:
        return None
    digits = "".join(str(_UNITS[w]) if w in _UNITS else w for w in after.split())
    if after and not digits.isdigit():
        return None
    return (-1 if minus else 1) * float(f"{total + part}.{digits or 0}")


def clean_name(words):
    """A name for a room or a camera, fit to be written in an option such as --camera "kitchen/shelf=1"."""
    return " ".join(re.sub(r"[^\w' -]", " ", str(words).replace("\u2019", "'")).split())[:30].strip(" '-").lower()


def strip_article(text):
    return re.sub(r"^(?:my|the|a|an|your|our|some|any)\s+", "", text.strip(), flags=re.I)


def tidy_name(name):
    """How a name is stored: "My TSIV's mod" -> "Tsiv's mod", "The father's pod" -> "father's pod".
    What follows the owner keeps its capitals, as in "Tsiv's Veev pod". "Blue Mug" becomes "blue mug"."""
    name = re.sub(r"\s+", " ", name.replace("\u2019", "'")).strip(" .,!?\"")
    owned = re.match(r"(?:(?:my|the) )?[^\W\d]+'s? ", name, re.IGNORECASE)
    kept = name[owned.end():] if owned and not name.isupper() else ""
    words = strip_article(name.lower()).split()
    if kept:
        words[len(words) - len(kept.split()):] = kept.split()
    return " ".join(w if not re.fullmatch(r"[^\W\d]+'s?", w) or re.sub("'s?$", "", w) in FAMILY else capitalize(w) for w in words)


def sounds_like(query, names):
    """The one name that is nearly spelled like the query, or None. For names that speech recognition mangles."""
    from difflib import SequenceMatcher
    q = _key(query)
    ranked = sorted(((SequenceMatcher(None, q, _key(n)).ratio(), n) for n in names), reverse=True)
    if not q or not ranked or ranked[0][0] < 0.78 or len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 0.08:
        return None
    return ranked[0][1]


def _sound(name):
    """Roughly how a name sounds: only its consonants, and those that are easily mistaken for each other are the same."""
    n = re.sub(r"[^a-z]", "", bare(name))
    for heard, same in ((r"tch|ch|ts|tz|ds|dz|j", "ts"), (r"sh|z|x|c(?=[eiy])", "s"), (r"ph|v|w|b(?=v)", "f"), (r"d|th", "t"), (r"ck|c|g|q", "k"), (r"b", "p"), (r"[aeiouyh]", "")):
        n = re.sub(heard, same, n)
    return re.sub(r"(.)\1+", r"\1", n)


def heard_as(name, names):
    """The one of these names that speech recognition made this of, or None: "deceive", "deceived" and "chieve" are Tsiv."""
    same = [n for n in names if same_exact(n, name)]
    if same:
        return same[0]
    sound = _sound(name)
    close = [n for n in names if len(_sound(n)) >= 2 and (sound == _sound(n) or len(_sound(n)) >= 3 and sound[:-1] == _sound(n))]
    return close[0] if len({c.lower() for c in close}) == 1 else sounds_like(name, names)


def is_plural(name):
    last = name.lower().split()[-1] if name.split() else ""
    return last.endswith("s") and not last.endswith(("ss", "us", "is"))


def be(name):
    return "are" if is_plural(name) else "is"


def pluralize(n, name):
    """'1 hdmi cable', '3 hdmi cables', '2 boxes'."""
    if n == 1:
        return name if re.match(r"\w+'s?\s", name) else f"1 {name}"
    if is_plural(name):
        return f"{n} {name}"
    if re.search(r"(s|sh|ch|x|z)$", name):
        return f"{n} {name}es"
    if re.search(r"[^aeiou]y$", name):
        return f"{n} {name[:-1]}ies"
    return f"{n} {name}s"


def join(parts):
    parts = list(parts)
    if len(parts) < 2:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def a(name):
    """'a cup', 'some keys', and "Tsiv's mug" as it is."""
    if re.match(r"\w+'s?\s", name):
        return name
    if is_plural(name):
        return f"some {name}"
    return f"{'an' if name[:1].lower() in 'aeiou' else 'a'} {name}"


def the(name):
    """'the blue mug', but "Tsiv's mug" stays as it is."""
    return name if re.match(r"\w+'s?\s", name) else f"the {name}"


def capitalize(sentence):
    return sentence[:1].upper() + sentence[1:]


def clock(dt):
    return dt.strftime("%I:%M %p").lstrip("0")


def humanize(when, now=None):
    """Turn a unix timestamp into something you would say out loud."""
    now = time.time() if now is None else now
    seconds = max(0, now - when)
    if seconds < 45:
        return "just now"
    if seconds < 120:
        return "a minute ago"
    if seconds < 3600:
        return f"{int(seconds // 60)} minutes ago"
    then, today = datetime.fromtimestamp(when), datetime.fromtimestamp(now)
    days = (today.date() - then.date()).days
    if days == 0 or seconds < 6 * 3600:
        hours = int(seconds // 3600)
        return "an hour ago" if hours == 1 else f"{hours} hours ago"
    if days == 1:
        return f"yesterday at {clock(then)}"
    if days < 7:
        return f"{then.strftime('%A')} at {clock(then)}"
    year = f", {then.year}" if then.year != today.year else ""
    return f"on {then.strftime('%b')} {then.day}{year} at {clock(then)}"
