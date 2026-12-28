"""How big things and places are, measured with a card or told, and whether one goes into the other. Everything is in mm, each length with how far it may be off."""

import itertools
import math
import re
import time

from . import CheddarError, text
from .tools import Shelf

SIDES = ("width", "height", "depth")
TOO = {"width": "wide", "height": "high", "depth": "deep"}
_ONES = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_WORD = "(?:" + "|".join(sorted((*_ONES, *_TENS, "hundred"), key=len, reverse=True)) + ")"
_SPOKEN = re.compile(rf"\b(?:a (?=hundred)|{_WORD}\b[ -]?)(?:(?:and )?{_WORD}\b[ -]?)*")
_UNITS = {"mm": 1, "millimeter": 1, "millimetre": 1, "cm": 10, "centimeter": 10, "centimetre": 10, "m": 1000, "meter": 1000, "metre": 1000,
          "in": 25.4, "inch": 25.4, "inche": 25.4, '"': 25.4, "ft": 304.8, "foot": 304.8, "feet": 304.8}
_UNIT = r"(?:(?:milli|centi)?met(?:er|re)s?|inch(?:es)?|in|foot|feet|ft|mm|cm|m|\")"
_ACROSS = {"wide": "width", "broad": "width", "across": "width", "in width": "width", "long": "length", "in length": "length", "high": "height", "tall": "height",
           "in height": "height", "deep": "depth", "thick": "depth", "in depth": "depth"}
_LENGTH = re.compile(rf"(?P<n>\d+(?:[.,]\d+)?)(?: (?P<half>and a half))? ?(?P<unit>{_UNIT})?(?![\w\"])(?: (?P<half2>and a half))?(?: (?P<side>{'|'.join(_ACROSS)})\b)?")
_BETWEEN = re.compile(r"(?: ?(?:by|x|×|times|and|,) ?)+| ")
UPRIGHT = re.compile(r"\b(?:gap|space|hole|opening|door|doorway|window|niche|alcove|picture|poster|mirror|frame|wall|curtain|blind|whiteboard)s?\b")
_DIAGONAL = re.compile(r"\b(?:tv|television|monitor|screen|display|phone|laptop|tablet)s?$")
_ROOM = {"gap", "space", "spot", "hole", "opening", "place", "room", "area", "empty", "free"}
_WHERE = {"next to": "next", "beside": "next", "alongside": "next", "by": "next", "under": "under", "underneath": "under", "beneath": "under", "below": "under", "behind": "behind",
          "between": "between", "above": "above", "over": "above", "in front of": "front"}
PLACES = "(?:" + "|".join(sorted((*_WHERE, "in", "into", "inside", "on", "onto", "on top of", "through"), key=len, reverse=True)) + ")"
SURE = 5        # mm to spare below which it is said to be a close thing


def digits(t):
    """'a hundred and twenty by sixty' -> '120 by 60'"""
    def value(match):
        total = 0
        for w in re.findall(r"[a-z]+", match[0]):
            total = total * 100 or 100 if w == "hundred" else total + _ONES.get(w, 0) + _TENS.get(w, 0)
        return f"{total}{' ' if match[0][-1] in ' -' else ''}"
    t = _SPOKEN.sub(value, t)
    t = re.sub(r"\b(\d+) point (\d+)", r"\1.\2", t)
    t = re.sub(r"\bhalf an? (?=met|inch|foot)", "0.5 ", t)
    return re.sub(rf"\b(?:an?) (?={_UNIT}\b)", "1 ", t)


def told(name, words):
    """{side: mm} in words such as "60 by 30 by 80 cm" or "2 metres wide and 60 cm deep", or None if that isn't all that they say."""
    t, found, at = digits(words.strip()), [], 0
    while at < len(t):
        match = _LENGTH.match(t, at)
        if not match:
            return None
        found.append(match)
        between = _BETWEEN.match(t, match.end())
        if between is None and match.end() < len(t):
            return None
        at = between.end() if between else len(t)
    units = [f["unit"] for f in found if f["unit"]]
    if not units and not any(f["side"] for f in found) and len(re.findall(r"\d (?:by|x|×|times) (?=\d)", t)) < 2 or not 1 <= len(found) <= 3:
        return None
    if len(found) == 1 and not found[0]["side"] and _DIAGONAL.search(name):
        return None         # a 55 inch TV isn't 55 inches wide
    out, unit = {}, _UNITS[re.sub(r"s$", "", units[-1])] if units else 10
    free = ["width"] + (["depth", "height"] if len(found) == 3 else ["height" if UPRIGHT.search(name) else "depth"])
    for f in reversed(found):       # "60 by 30 by 80 cm": the unit comes last
        unit = _UNITS[re.sub(r"s$", "", f["unit"])] if f["unit"] else unit
        mm = (float(f["n"].replace(",", ".")) + (0.5 if f["half"] or f["half2"] else 0)) * unit
        side = _ACROSS.get(f["side"]) or free[found.index(f)]
        if side in out or not 0.5 <= mm <= 100_000:
            return None
        out[side] = mm
    if "length" in out:
        out["depth" if "width" in out else "width"] = out.pop("length")
    return out


# -- saying it ----------------------------------------------------------------------------------------------------------------------


def plain(mm):
    """'2 mm', '6.5 cm', '62 cm', '4.2 m'"""
    if mm < 9.95:
        return f"{mm:.1f}".removesuffix(".0") + " mm"
    if mm < 2995:
        return (f"{mm / 10:.1f}".removesuffix(".0") if mm < 995 else f"{mm / 10:.0f}") + " cm"
    return f"{mm / 1000:.2f}".rstrip("0").rstrip(".") + " m"


def _about(mm):
    return plain(mm if mm < 100 else round(mm, -1))


def said(side):
    """'62 cm, give or take 1' for what was measured, '62 cm' for what was told."""
    mm, off = side
    if off < 1.5:
        return plain(mm)
    if off < 10:
        return f"{plain(mm)}, give or take {math.ceil(off)} mm"
    return f"{mm / 10:.0f} cm, give or take {math.ceil(off / 10 - 0.05)}"


def together(sides):
    """'62 cm wide and 180 cm high'"""
    return text.join(f"{plain(sides[s][0])} {TOO[s]}" for s in SIDES if s in sides)


# -- remembering it -----------------------------------------------------------------------------------------------------------------------


def _parts(name):
    """({where: 'next'}, {'fridge'}) for 'gap next to the fridge'"""
    t = re.sub(r"\bin front of\b", "front", name.lower())
    t = re.sub(r"\bnext to\b", "next", t)
    where = {_WHERE.get(w, w) for w in re.findall(r"\w+", t)} & set(_WHERE.values())
    words = [w for w in text.tokens(re.sub(rf"\b(?:{'|'.join([*_WHERE, 'next', 'front'])})\b", " ", t)) if w not in _ROOM]
    return where, set(words)


def unnamed(words):
    """{side: (mm, off)} of "a 60 cm wide desk" or "something 60 by 40 cm", which has no name but a size, or None."""
    match = re.fullmatch(rf"(?:an? |something (?:that is |of )?)?(?P<size>[\d.,].*?{_UNIT}(?: (?:{'|'.join(_ACROSS)})\b)?)(?: (?P<what>[^\d]+))?", digits(re.sub(r"^an? ", "", words)))
    sides = match and told(match["what"] or "", match["size"])
    return {s: (mm, 1) for s, mm in sides.items()} if sides else None


class Sizes:
    def __init__(self, store):
        self.shelf = Shelf(store, "size")
        self.last = None        # (when, {side: (mm, off)}) of what a camera measured a moment ago

    def rows(self):
        return [{**r, "sides": {s: tuple(v) for s, v in r["sides"].items()}} for r in self.shelf.rows()]

    def keep(self, name, sides, jpeg=None):
        """Sides that were known and aren't in `sides` stay."""
        name = text.strip_article(re.sub(r"\s+", " ", name).strip())[:60]
        if not text.tokens(name):
            raise CheddarError("That needs a name.")
        old = next((r for r in self.rows() if text.same_exact(r["name"], name)), None)
        sides = {**(old["sides"] if old else {}), **sides}
        if old and not jpeg:
            self.shelf.store.put("UPDATE shelf SET at = ? WHERE id = ?", time.time(), old["id"])
            self.shelf.change(old["id"], sides=sides)
        else:
            self.shelf.add({"name": name, "sides": sides}, jpeg)
            if old:
                self.shelf.remove(old["id"])
        return next(r for r in self.rows() if text.same_exact(r["name"], name))

    def find(self, name):
        """The thing or place of that name, or None."""
        where, words = _parts(name)
        rows = [r for r in self.rows() if _parts(r["name"])[0] == where]
        exact = next((r for r in rows if words and _parts(r["name"])[1] == words), None)
        if exact:
            return exact
        row, strength = text.best_match(text.strip_article(name), rows, name=lambda r: r["name"])
        return row if strength == text.STRONG and (words <= _parts(row["name"])[1] or not where) else None

    def place(self, how, name):
        """The space meant by "next to", "the fridge"."""
        return self.find(name if _parts(name)[0] or how not in _WHERE else f"{how} {name}")


# -- does it fit? ---------------------------------------------------------------------------------------------------------------------------


def fits(thing, space, how="next to"):
    """What to say about whether `thing` goes into `space`: rows of Sizes. `how`: "in", "on", "through", "next to" and so on."""
    has, room = thing["sides"], dict(space["sides"])
    its, many = thing["name"] if thing["name"] in ("it", "that") else text.the(thing["name"]), text.is_plural(thing["name"])
    if how in ("on", "onto", "on top of") and not re.search(r"\b(?:shel(?:f|ves)|rack)\b", space["name"]):
        room.pop("height", None)        # the height of a desk is no limit to what stands on it
    if how == "through":
        room.pop("depth", None)
    if _parts(space["name"])[0]:
        how = "next to"     # also "in the gap next to the fridge"
    if not room:
        return f"I don't know enough about {text.the(space['name'])}. Measure it on my Tools page, or tell me."
    if how in ("in", "into", "inside", "through"):
        ways = [dict(zip(SIDES, p)) for p in itertools.permutations(SIDES)]
    else:       # it keeps standing up
        ways = [dict(zip(SIDES, p)) for p in (SIDES, ("depth", "height", "width"))]
    tried = []
    for n, way in enumerate(ways):
        left = {s: (room[s][0] - has[way[s]][0], math.hypot(room[s][1], has[way[s]][1])) for s in SIDES if s in room and way[s] in has}
        tight = min(left, key=lambda s: left[s][0] - left[s][1]) if left else None
        missing = [way[s] for s in SIDES if s in room and way[s] not in has]
        tried.append((n, left, tight, missing))
    whole = [w for w in tried if w[1] and not w[3]]
    spare = lambda w: w[1][w[2]]
    short_of = lambda w: f"{_about(-spare(w)[0])} too {TOO[w[2]]}"
    they = "they're" if many else "it's"
    best = whole and (whole[0] if whole[0][0] == 0 and spare(whole[0])[0] >= max(SURE, spare(whole[0])[1]) else max(whole, key=lambda w: spare(w)[0] - spare(w)[1]))
    turned = best and best[0] != 0
    if best and spare(best)[0] >= -spare(best)[1]:
        mm, off = spare(best)
        if mm < 0:
            return f"Probably not. It looks {_about(-mm)} too {TOO[best[2]]}, and I can be off by {plain(math.ceil(off))}."
        if mm < off:
            return f"Too close to say{' even if you turn it' if turned else ''}: {plain(mm)} to spare, and I can be off by {plain(math.ceil(off))}."
        if mm < SURE:
            return f"Just barely{', if you turn it' if turned else ''}: {plain(mm)} to spare."
        unknown = [s for s in SIDES if s not in room] if how in ("in", "into", "inside") else []
        more = f" I don't know how {text.join(TOO[s] for s in unknown)} {text.the(space['name'])} is." if unknown else ""
        return f"Yes, {'if you turn it, ' if turned else ''}with {_about(mm)} to spare.{more}"
    open_ = [w for w in tried if w[3] and all(mm >= -off for mm, off in w[1].values())]
    if open_:
        n, left, tight, missing = min(open_, key=lambda w: (len(w[3]), w[0]))
        what = f"I don't know how {text.join(TOO[s] for s in missing)} {its} {'are' if many else 'is'}."
        if tried[0] not in open_ and tried[0][1]:
            return f"No, {they} {short_of(tried[0])}, unless you turn {'them' if many else 'it'}: {what}"
        if len(left) > 1:
            return f"The {text.join(ways[n][s] for s in left)} fit, but {what}"
        return f"The {ways[n][tight]} fits, with {_about(max(0, left[tight][0]))} to spare, but {what}" if left else what
    best = best or max((w for w in tried if w[1]), key=lambda w: spare(w)[0])       # or it fails already on what is known
    turned = len({way[best[2]] for way in ways}) > 1
    return f"No, {'even turned ' if turned else ''}{they} {short_of(best)}."
