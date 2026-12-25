"""Understanding "in the bed drawer I have 3 HDMI cables and a Kingston USB stick" without the internet.

Recognising inventory is conservative: a sentence must have a place AND a
statement of having something there, and must not be a question.
"""

import re

from . import text

PLACE = r"(?P<place>(?:(?:the|my|our|a)\s+)?[a-z0-9][\w' -]*?)"
IN = r"(?P<prep>in|inside|on top of|on|under|underneath|behind|at)"
HAVE = r"(?:i|we)(?:\s+(?:also\s+)?(?:have(?!\s+to\b)|keep|kept|put|placed|stored|left|got|stashed)|'ve\s+(?:also\s+)?(?:got|put|left|stored))"

_PLACE_FIRST = re.compile(
    rf"^(?:and\s+)?{IN}\s+{PLACE}\s*,?\s+(?:{HAVE}|there\s+(?:is|are)|there'?s)\s+(?P<items>.+)$", re.I)
_ITEMS_FIRST = re.compile(
    rf"^(?:{HAVE}|there\s+(?:is|are)|there'?s)\s+(?P<items>.+?)\s+{IN}\s+{PLACE}$", re.I)
# "my passport is in the safe", but not "my phone is in trouble": the place needs an article.
_IT_IS = re.compile(
    rf"^(?:(?:remember|note)(?:\s+that)?\s+(?:my|the|our)|my)\s+(?P<items>.+?)\s+(?:is|are)\s+{IN}\s+(?P<place>(?:the|my|our)\s+[a-z0-9][\w' -]*)$", re.I)
_QUESTION = re.compile(
    r"^(?:where|what|what's|which|who|when|why|how|do|does|did|is|are|am|was|were|can|could|would|should|will|have|has)\b", re.I)

# "I have a meeting in the morning" and "I have a pain in my back" have the
# right shape but are not about storage.
_NOT_PLACES = set(
    "morning afternoon evening night day week weekend month year future past summer winter spring autumn "
    "meantime moment middle mood way end beginning minute hour second time "
    "back head neck stomach leg arm foot knee shoulder throat chest tooth eye ear mouth heart mind "
    "phone fact case door work school monday tuesday wednesday thursday friday saturday sunday january february march april "
    "may june july august september october november december today tomorrow tonight noon midnight".split())
_CLOCK = re.compile(r"^\d+(?:[:.]\d+)?(?:\s*(?:am|pm|a\.m\.?|p\.m\.?|o'?clock))?$", re.I)
_NOT_THINGS = re.compile(r"^(?:no|not|none|nothing|nobody|no one|someone|somebody|anyone|anybody|anything|something|everything)\b"
                         r"|\b(?:appointment|meeting|party|exam|idea|question|problem)s?$", re.I)

_COLOURS = set("black white grey gray red green blue yellow orange purple pink brown silver gold golden beige navy "
               "turquoise teal clear transparent dark light".split())
_CAPACITY = re.compile(r"^\d+(?:\.\d+)?(?:gb|tb|mb|mah|w|mm|cm|m|v)$", re.I)
_NUMBER = "|".join(sorted((re.escape(k) for k in text.NUMBERS), key=len, reverse=True))
_QUANTITY = re.compile(rf"^(?:(?P<n>\d+)(?!\w)|(?P<w>{_NUMBER})\b|(?P<some>some|the|my|our)\b)\s*(?P<rest>.+)$", re.I)


def parse(sentence):
    """(place, raw item text) if this is a statement of inventory, else None."""
    s = text.clean_speech(sentence).strip(" .!")
    if sentence.strip().endswith("?") or _QUESTION.match(s):
        return None
    match = _PLACE_FIRST.match(s) or _ITEMS_FIRST.match(s) or _IT_IS.match(s)
    if not match:
        return None
    place = text.strip_article(match["place"]).strip().lower()
    if not place or place.split()[-1] in _NOT_PLACES or len(place.split()) > 6 or _CLOCK.match(place):
        return None
    if _NOT_THINGS.search(match["items"].strip(" ,")):
        return None
    if match["prep"].lower() not in ("in", "inside", "at"):
        place = f"{match['prep'].lower()} the {place}"  # "under the plant" is not "in the plant"
    return place, match["items"].strip(" ,")


def spot(place):
    """'bed drawer' -> 'in the bed drawer'; 'under the plant' stays as it is."""
    return place if re.match(r"(?:on|under|underneath|behind)\b", place) else f"in {text.the(place)}"


def _split(items):
    """Split on commas and "and", but keep "a green and grey stick" whole."""
    chunks = []
    for part in re.split(r"\s*[,;]\s*(?:and\s+)?", items):
        words, current = part.split(), []
        for i, word in enumerate(words):
            if word.lower() in ("and", "plus") and current and i + 1 < len(words):
                before, after = words[i - 1].lower(), words[i + 1].lower()
                if not (before in _COLOURS and after in _COLOURS):
                    chunks.append(" ".join(current))
                    current = []
                    continue
            current.append(word)
        if current:
            chunks.append(" ".join(current))
    return [c for c in chunks if c]


def quantity(phrase):
    """'three hdmi cables' -> (3, 'hdmi cables'). Quantity is None if not stated."""
    match = _QUANTITY.match(phrase.strip())
    if not match:
        return None, phrase.strip()
    if match["n"]:
        return int(match["n"]), match["rest"].strip()
    if match["w"]:
        return text.NUMBERS[match["w"].lower()], match["rest"].strip()
    return None, match["rest"].strip()


def parse_items(raw):
    """[(name, quantity, description)] from the item half of the sentence."""
    out = []
    for chunk in _split(raw):
        n, rest = quantity(chunk)
        rest = re.sub(r"^(?:of|different|more)\s+", "", rest, flags=re.I)
        rest, _, tail = rest.partition(" with ")
        keep, about = [], []
        words = rest.split()
        for i, word in enumerate(words):
            plain = word.lower().strip(".,")
            if not plain:
                continue
            joins_colours = plain == "and" and about and i + 1 < len(words) and words[i + 1].lower() in _COLOURS
            (about if plain in _COLOURS or _CAPACITY.match(plain) or joins_colours else keep).append(plain)
        name = text.singular_phrase(re.sub(r" back$", "", " ".join(keep)))  # "I put one cable back in the drawer"
        if tail:
            about.append(re.sub(r"^(?:a|an|the)\s+", "", tail.strip().lower()))
        if name:
            out.append((name, n or 1, " ".join(about)))
    return out
