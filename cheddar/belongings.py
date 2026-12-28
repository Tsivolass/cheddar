"""What you can say about your things: how big they are and whether they fit somewhere, what a part is called, whether you have one already,
and the list for the insurance."""

import re
import time

from . import CheddarError, measure, text, tools
from .atdesk import as_said
from .commands import GHOST_BLOCKED, NO_CAMERA, ROUTES, Reply
from .detect import FURNITURE, NAMES
from .fitting import PLACES, SIDES, TOO, UPRIGHT, Sizes, fits, said, together, told, unnamed
from .insurance import Insurance, save
from .inventory import _BEINGS
from .owned import RECENT, Owned, Seen, held, with_a
from .store import GhostModeError

EARLY, early = tools.sentences()

MINE = r"(?:my|the|our|a|an|this|that)"
HIGH = {"wide": "width", "high": "height", "tall": "height", "deep": "depth", "thick": "depth", "long": "width"}
PART = (r"(?:(?:drill )?bit|part|piece|screw|bolt|nut|washer|nail|hinge|bracket|spring|cable|cord|wire|lead|plug|connector|socket|adapt[eo]r|charger|battery|(?:light ?)?bulb|"
        r"fuse|fitting|valve|hose|filter|switch|component|chip|tool|wall plug|rawlplug|anchor|spanner|wrench|allen key)s?")
TALK = re.compile(r"\b(?:meeting|appointment|reminder|alarm|timer|plan|event|receipt|warranty|paper|bill|letter|ticket|e?mail|message|call|time|day|week|money|idea|"
                  r"question|answer|problem|friend|visitor|guest|account|password|song|playlist|note|homework|permission|chance|choice)s?\b")
SOMEBODY = r"(?:i|you|we|he|she|they|it|this|that|these|those|there|everyone|everybody|something|anything|everything|nothing)"


def add(a, kit):
    a.tools.sizes = Sizes(a.store)
    a.tools.owned = Owned(a)
    a.tools.insurance = Insurance(a.store, a.house)
    return []


def forget(a):
    if not a.tools.sizes:
        return
    a.tools.sizes.last = a.tools.owned.last = None
    a.tools.insurance.forget()


def _part(self, name):
    found = getattr(self.tools, name)
    if found is None:
        raise CheddarError("I can't do that in this mode.")
    return found


# -- how big things are ------------------------------------------------------------------------------------------------------------


@early(rf"(?:remember |note )?(?:that )?{MINE} (?P<name>.+?) (?:is|are|measures?) (?P<size>.*\d.*|.*\b(?:met(?:er|re)|inch|foot|centimet(?:er|re)|millimet(?:er|re)|cm|mm)(?:e?s)?\b.*)", claude=True)
def _told_size(self, voice, name, size):
    sides = None if not self.tools.sizes or len(name.split()) > 7 or _BEINGS.search(name) else told(name, size)
    match = re.fullmatch(r"(width|height|depth|length|thickness)(?: of (.+))?", name)
    if match:       # "the width of the desk is 1.2 m", but never "my height is 1.8 m"
        if not match[2] or sides is None or len(sides) != 1 or re.search(rf"\b(?:{'|'.join(TOO.values())}|tall|long|thick)\b", size):
            return None
        name, side = match[2], {"length": "width", "thickness": "depth"}.get(match[1], match[1])
        sides = {side: next(iter(sides.values()))}
    if not sides:
        return None
    self._may_change(voice)
    row = self.tools.sizes.keep(as_said(self, text.strip_article(name)), {s: (mm, 1) for s, mm in sides.items()})
    shown = together({s: row["sides"][s] for s in sides})
    if re.search(r"\blong\b", size):     # in their words
        shown = shown.replace("deep" if "depth" in sides and "width" in sides else "wide", "long")
    return f"Okay, {text.the(row['name'])} {text.be(row['name'])} {shown}."


@early(r"(?:save|remember|keep|store|note) (?:that|this|it|the (?:sizes?|measurements?)) as (?P<name>.+)", r"(?:that is|call (?:that|it)) the size of (?P<name>.+)")
def _name_size(self, voice, name):
    sizes = self.tools.sizes
    if not sizes or not sizes.last or time.time() - sizes.last[0] > RECENT:
        return None
    self._may_change(voice)
    row = sizes.keep(as_said(self, text.strip_article(name)), sizes.last[1])
    return f"Okay, {text.the(row['name'])} {text.be(row['name'])} {together(row['sides'])}."


@early(r"(?:how (?:big|large)|what size|how (?P<side>wide|high|tall|deep|thick|long)) (?:is|are) (?P<name>.+)",
       r"(?:what is|what are|give me|tell me) (?:the )?(?:size|dimensions?|measurements?) of (?P<name>.+)",
       r"(?:what is )?the (?P<noun>width|height|depth) of (?P<name>.+)", r"measure (?P<name>this|that|it)(?: thing)?", claude=True)
def _how_big(self, voice, name, side=None, noun=None):
    sizes = self.tools.sizes
    if not sizes:
        return None
    if re.fullmatch(r"(?:this|that|it|these|those)(?: thing| one)?", name):
        return _measure_this(self, name.startswith("th") and not name.startswith("that"))
    row = sizes.find(name)
    if not row:
        return None
    wanted = noun or HIGH.get(side)
    if side == "long" and "depth" in row["sides"] and row["sides"]["depth"][0] > row["sides"].get("width", (0, 0))[0]:
        wanted = "depth"
    its = text.the(row["name"])
    if wanted and wanted not in row["sides"]:
        return f"I only know that {its} {text.be(row['name'])} {together(row['sides'])}."
    listed = [s for s in SIDES if s in row["sides"] and wanted in (None, s)]
    if len(listed) > 1:
        return f"{text.capitalize(its)} {text.be(row['name'])} {together(row['sides'])}."
    size, _, margin = said(row["sides"][listed[0]]).partition(",")
    return f"{text.capitalize(its)} {text.be(row['name'])} {size} {side or TOO[listed[0]]}{',' + margin if margin else ''}."


def _measure_this(self, certain):
    """`certain`: they surely mean what they hold up. "How big is that?" may also be about what we were talking of, unless there is a card."""
    if self.store.ghost:
        raise GhostModeError
    watcher = self.house.in_front_of() if self._can_look() else None
    best = None
    for look in range(3 if watcher else 0):     # a hand in front of the card or a blurred picture is over in a moment
        if look:
            time.sleep(0.25)
        frame = watcher.current()
        card = next(iter(measure.cards(frame)), None) if frame is not None else None
        if card and card.sure and (best is None or card.score > best[0].score):
            best = card, frame
    if not best and not certain:
        return None
    if not watcher:
        return NO_CAMERA
    if not best:
        return "Lay a bank card flat next to it, with its back up, and ask me again."
    card, frame = best
    size = frame.shape[1], frame.shape[0]
    maps = measure.maps(card.corners, size)
    outline = measure.beside(frame, card.corners, maps)
    if outline is None:
        return "I see the card, but not where the thing next to it begins and ends. Put both on something plain, or use my Tools page."
    (long, off), (short, off2) = measure.size_of(outline, maps, size)
    self.tools.sizes.last = time.time(), {"width": (long, off), "depth": (short, off2)}
    if short < 20:
        return f"About {long:.0f} by {short:.0f} mm."
    return f"About {long / 10:.0f} by {short / 10:.0f} cm." if short >= 100 else f"About {long / 10:.1f} by {short / 10:.1f} cm.".replace(".0 ", " ")


@early(r"forget (?:how (?:big|wide|high|tall|deep|long) (?P<name>.+?) (?:is|are)|(?:the )?(?:size|measurements?|dimensions?) of (?P<name2>.+))")
def _forget_size(self, voice, name=None, name2=None):
    row = self.tools.sizes and self.tools.sizes.find(name or name2)
    if not row:
        return None
    self._may_change(voice)
    self.tools.sizes.shelf.remove(row["id"])
    return "Forgotten."


# -- does it fit? ---------------------------------------------------------------------------------------------------------------------


@early(rf"(?:will|does|do|would|could|can|should) (?P<thing>.+?) (?:still |also |even )?(?P<verb>fit|go) (?P<how>{PLACES}) (?P<place>.+)",
       rf"is there (?:enough |any )?(?:room|space) for (?P<thing>.+?) (?P<how>{PLACES}) (?P<place>.+)",
       rf"(?:do|have) (?:i|we) (?:have |got )?(?:enough )?(?:room|space) for (?P<thing>.+?) (?P<how>{PLACES}) (?P<place>.+)",
       r"(?:is|are) (?P<place>.+?) (?:big|wide|large|high|tall|deep) enough for (?P<thing>.+)", claude=True)
def _fits(self, voice, thing, place, how="in", verb="fit"):
    sizes = self.tools.sizes
    if not sizes or re.fullmatch(r"(?:i|you|we|he|she|they|me|us|him|her|them|everyone|everybody)", thing) or len(thing.split()) > 8:
        return None
    if re.fullmatch(r"(?:this|that|it|these|those)(?: thing| one)?", thing):
        recent = sizes.last and time.time() - sizes.last[0] < RECENT
        row = {"name": "it", "sides": sizes.last[1]} if recent else None
    else:
        row = sizes.find(thing)
        loose = None if row else unnamed(thing)
        row = row or (loose and {"name": "it", "sides": loose})
    space = sizes.place(how, place)
    if row and space:
        return fits(row, space, how)
    if not (row or space) and (verb != "fit" or not (_solid(self, thing) and _solid(self, place))):
        return None
    near = f"the space {how} {text.the(text.strip_article(place))}" if how not in ("in", "into", "inside", "on", "onto", "on top of", "through") else text.the(text.strip_article(place))
    itself = "that" if re.match(r"(?:this|that|it|these|those)\b", thing) else text.the(text.strip_article(thing))
    unknown = [n for n, there in ((itself, row), (near, space)) if not there]
    return f"I don't know how big {text.join(unknown)} {'are' if len(unknown) > 1 or text.is_plural(unknown[0]) else 'is'}. Tell me, or measure it on my Tools page."


def _solid(self, name):
    """Is that something that has a size, such as furniture, a gap, or a thing that I know?"""
    last = text.tokens(name)[-1:] or [""]
    return bool(last[0] in FURNITURE or last[0] in NAMES.values() or UPRIGHT.search(name) or re.search(r"\b(?:box|cupboard|drawer|wardrobe|closet|sofa|car|boot|trunk|suitcase|bag|stairs)\b", name)
                or self.store.find_object(name)[1] == text.STRONG)


# -- parts --------------------------------------------------------------------------------------------------------------------------------


def _shown(self):
    """(what is held up to the camera, the numbers of the objects that it is). Raises a CheddarError if there is nothing to see."""
    if self.store.ghost:
        raise GhostModeError
    frame, box, itself = held(self)
    if frame is None:
        raise CheddarError(GHOST_BLOCKED if self.store.ghost else NO_CAMERA)
    return _part(self, "owned").look(frame, box), itself


def names_it(seen, match=None):
    """'That's an M4 x 12 mm countersunk screw, easily mistaken for M5. You have 20 M4 screws in the bed drawer.'"""
    if not seen.name:
        return "I can't tell what that is."
    alike = f", easily mistaken for {seen.alike}" if seen.alike else ""
    have, start = f" {Owned.words(match)}" if match else "", "That's" if seen.sure else "I think that's"
    return f"{start} {with_a(seen.name)}{alike}.{have}"


@early(rf"(?:what|which)(?: (?:sort|kind|type|size)(?: of)?)? {PART} (?:is|are) (?:this|that|these|those|it)(?: called)?", rf"what is (?:this|that) {PART}(?: called)?",
       rf"(?:identify|name) (?:this|that) {PART}", rf"what (?:sort|kind|type|size) (?:of )?{PART} do i have here",
       rf"what size is (?:this|that) {PART}")
def _which_part(self, voice):
    owned = _part(self, "owned")
    seen, itself = _shown(self)
    match = owned.find(seen, itself)
    return Reply(names_it(seen, match), match and match.picture)


@early(r"(?:do i have|have i got|do we have|have we got) (?:another one|(?:another one|one|more|others?|any more|any) (?:of|like) (?:this|these|that|those|it|them))(?: (?:already|at home|somewhere))*",
       r"(?:do i|do we|have i|have we) (?:already )?(?:have|got) (?:this|these|one of (?:these|those))(?: one)?(?: (?:already|at home|somewhere))*",
       r"(?:do i|do we|have i|have we) already (?:have|got) (?:that|it|those)(?: one)?")
def _have_this(self, voice):
    owned = _part(self, "owned")
    seen, itself = _shown(self)
    match = owned.find(seen, itself)
    return Reply(Owned.words(match, "" if seen.sure or match else seen.name), match and match.picture)


@early(r"(?:do|have) (?:i|we) already (?:have |got |own )(?P<name>.+)", r"(?:do|have) (?:i|we) (?:have |got |own )(?P<name>.+?) (?:already|at home(?: already)?)", claude=True)
def _already(self, voice, name):
    if not self.tools.owned or TALK.search(name) or re.match(rf"{SOMEBODY}\b", name) or _BEINGS.search(name) or not text.tokens(name):
        return None
    name = text.strip_article(re.sub(r"^(?:any|some|enough|another|\d+) ", "", re.sub(r" (?:at home|somewhere)$", "", name)))
    match = self.tools.owned.find(Seen(name=self._proper(name)))
    return Reply(Owned.words(match), match and match.picture)


@early(r"where (?:can|could|do|should) (?:i|we) (?:buy|order) (?P<name>.+?)(?: (?:online|in greece|near here|nearby|from))?",
       r"(?:which|what) (?:shop|store)s? sells? (?P<name>.+)", r"find (?:me )?a (?:shop|store) (?:for|that sells) (?P<name>.+)")
def _where_to_buy(self, voice, name):
    owned = self.tools.owned
    if not owned or TALK.search(name):
        return None
    if re.fullmatch(r"(?:this|that|it|them|these|those|one|another|more)(?: one)?|(?:one|another one|more|some|some more) (?:of|like) (?:this|that|these|those|it)", name):
        recent = owned.last and owned.last.name and time.time() - owned.last.at < RECENT
        if not recent and re.match(r"(?:it|them|one|another|more)$", name):
            return None         # what we were talking of
        name = (owned.last if recent else _shown(self)[0]).name
        if not name:
            return "I can't tell what that is."
    if not self.brain or not self.brain.available:
        return "I need Claude to look for shops. You can put in a key on the Settings page."
    return shops(self.brain, text.strip_article(name))


def shops(brain, name):
    """Looks on the web for where to buy something in Greece."""
    return brain.ask(f"Where can I buy this in Greece: {name}? Search the web.", lambda: "Nothing here matters for this question.", lambda: None,
                     style=" Answer with one to three Greek shops that have it now, each with its price in euros, in one or two short sentences without web addresses. "
                           "Say only prices that you found, and if you found none, name the kind of shop to go to.")


# -- the list for the insurance --------------------------------------------------------------------------------------------------------------


@early(r"(?:make|create|write|prepare|print|build|generate|give)(?: me)? (?:my|the|an|our) (?:home |house |household |contents )?insurance (?:list|pdf)",
       r"(?:make|create|write|prepare|print|build|generate|give)(?: me)? (?:a|the|my) list (?:(?:of|with) (?:all )?(?:my|our) (?:things|belongings|stuff|possessions) )?for (?:my|the|our) (?:home |house )?insurance(?: company)?",
       r"(?:make|create|write|prepare|print|build|generate|give)(?: me)? (?:a|the) (?:list|pdf) of (?:everything (?:i|we) (?:own|have)|(?:all )?(?:my|our) (?:belongings|possessions))")
def _insurance(self, voice):
    insurance = _part(self, "insurance")
    self._need_owner(voice, "make the insurance list")
    if self.store.ghost:
        raise GhostModeError
    insurance.start(lambda: _list_done(self))
    return "On it."


def _list_done(self):
    """Save the list where they'll find it and open it."""
    insurance = self.tools.insurance
    if insurance.trouble:
        return self.announce(insurance.trouble)
    try:
        folder = self.hands and (self.hands.computer.folder("documents") or self.hands.computer.folder("downloads"))
        if not folder or not folder.is_dir():
            self.show("tools#insurance")
            return self.announce("Your insurance list is on my Tools page.")
        path = save(insurance.pdf[1], folder)
        self.hands.computer.show(path)
        self.announce(f"Your insurance list is in {folder.name}, with {insurance.pdf[2]} things.")
    except CheddarError as error:
        self.announce(str(error))


@early(r"(?:show|open)(?: me)? (?:my|the) insurance list")
def _show_list(self, voice):
    _part(self, "insurance")
    self._need_owner(voice, "show the insurance list")
    self.show("tools#insurance")
    return "It's on my Tools page."


ROUTES[:0] = EARLY
