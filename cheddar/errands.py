"""Prices that should drop, and parcels on their way."""

import re

from . import atdesk, text, tools
from .commands import ROUTES, Reply
from .parcels import Parcels, courier_in, number_in
from .prices import Errands, Prices, amount

EARLY, early = tools.sentences()
MONEY = rf"(?P<price>{text.SPOKEN}) ?(?:euros?|eur|€)?"
UNDER = rf"(?:for |under |below |less than |to |at |cheaper than |lower than ){{1,2}}(?:a price of )?{MONEY}"
PARCEL = r"(?:parcels?|packages?|orders?|deliver(?:y|ies)|shipments?)"


def _errand(self):
    if self.tools.errands is None:
        return Reply("I can't do that in this mode.")
    return None


# -- prices --------------------------------------------------------------------------------------------------------------------


@early(rf"(?:(?:notify|warn|message|alert|let) me (?:know )?)?(?:when|if|once|as soon as) (?P<thing>.+?) (?:is|are|gets?|goes|go|drops?|falls?|costs?|sells?|comes? down)(?: down)? {UNDER}",
       rf"(?:watch|track|follow|keep an eye on) the price (?:of|for) (?P<thing>.+?)(?:,? (?:and )?(?:tell me|notify me|let me know))?(?: (?:when|if|once) (?:it|they)(?:'s| is| are| gets?| drops?| goes| falls?)?)? {UNDER}",
       rf"(?:look|watch) for (?P<thing>.+?) (?:under|below|for less than|cheaper than) {MONEY}", claude=True)
def _watch_price(self, voice, thing, price):
    self._may_change(voice)
    if none := _errand(self):
        return none
    under = amount(price)
    if re.search(r"\b(?:battery|volume|brightness|temperature|humidity|cpu|gpu|percent|degrees)\b", thing) or not under:
        return None
    self.tools.prices.add(atdesk.as_said(self, thing), under)
    self.tools.errands.soon()
    return Reply("Okay, I'll keep an eye on it.")


@early(r"(?:watch|track|follow|keep an eye on) the price (?:of|for) (?P<thing>.+)", claude=True)
def _watch_at_what(self, voice, thing):
    self._may_change(voice)
    if none := _errand(self):
        return none
    name = atdesk.as_said(self, thing)

    def said(words):
        price = amount(re.sub(r"^(?:(?:under|below|at|for|less than|about|maybe) )+", "", words.lower().strip(" .")))
        if not price or not re.fullmatch(rf"(?:(?:under|below|at|for|less than|about|maybe) )*{text.SPOKEN}(?: ?(?:euros?|€))?(?: please)?", words.lower().strip(" .")):
            return None
        self.tools.prices.add(name, price)
        self.tools.errands.soon()
        return Reply("Okay, I'll keep an eye on it.")
    return atdesk.ask(self, "Under how many euros?", lambda: Reply("Say the price."), raw=said)


@early(r"(?:what|which) prices (?:are you watching|do you watch|are you tracking)", r"(?:how are|what about|show me) (?:my|the) price (?:watches|alerts)", claude=True)
def _prices(self, voice):
    return _errand(self) or Reply(self.tools.prices.in_words())


@early(r"(?:has|have|did) (?:the price of )?(?P<thing>.+?) (?:dropped|drop|got|gotten|get|become|fallen|gone down)(?: in price)?(?: cheaper| any cheaper| yet)*",
       r"(?:what's|what is) the price of (?P<thing>.+?)(?: now)?", claude=True)
def _price_of(self, voice, thing):
    known = self.tools.prices and self.tools.prices.in_words(thing)
    return Reply(known) if known and self.tools.prices.called(thing) else None


@early(r"(?:stop|quit) (?:watching|tracking|following) (?:the |my |a |an )?(?P<thing>.+)")
def _stop_watching_it(self, voice, thing):
    """Without the word price, only for something whose price I do watch."""
    if self.tools.prices is None or not self.tools.prices.called(thing):
        return None
    return _stop_price(self, voice, thing)


@early(r"(?:stop|quit) (?:watching|tracking|following) (?:the )?prices?(?: (?:of|for) (?P<thing>.+))?", r"forget the price of (?P<thing>.+)")
def _stop_price(self, voice, thing=None):
    self._may_change(voice)
    if none := _errand(self):
        return none
    prices = self.tools.prices
    rows = prices.shelf.rows()
    row = prices.called(thing) if thing else rows[0] if len(rows) == 1 else None
    if row:
        prices.shelf.remove(row["id"])
        return Reply(f"Okay, I stopped watching the price of {row['thing']}.")
    return Reply("I'm not watching that price." if thing or not rows else "Which one?")


# -- parcels -------------------------------------------------------------------------------------------------------------------


@early(rf"(?:track|follow|watch|add|keep track of) (?:my |a |the |this )?(?:{PARCEL} )?(?:with )?(?:the )?(?:number |tracking number )*(?P<number>(?:[a-z]{{2}} ?)?\d[\w ]*?)"
       r"(?: (?:with|from|at|by) (?P<by>acs|a c s|elta|speed ?ex|geniki(?: taxydromiki)?|box ?now|courier center|skroutz(?: last mile)?))?(?:,? (?:for|it's|it is|with) (?:my |the )?(?P<name>[a-z].+))?",
       rf"my (?:{PARCEL}|tracking) number is (?P<number>[\w ]+)", claude=True)
def _follow(self, voice, number, by=None, name=None):
    self._may_change(voice)
    if none := _errand(self):
        return none
    if len(number_in(number)) < 8:
        return None
    self.tools.parcels.add(number, atdesk.as_said(self, name) if name else "", courier_in(by) if by else "")
    self.tools.errands.soon()
    return Reply("Okay, I'll follow it.")


@early(rf"(?:track|follow|watch|add) (?:my|a|the|this) {PARCEL}")
def _follow_which(self, voice):
    if self.tools.errands is None:
        return None
    self.tools.show("/tools#parcels")
    return Reply("Put its number on my Tools page.")


@early(rf"(?:(?P<where>where)(?: is| are)|how(?:'s| is| are)|when (?:will|does|do|is|are)|what about|any news (?:of|on|about)|any) (?:my|the|our)?(?: (?P<name>[\w' ]+?))? ?{PARCEL}"
       r"(?: (?:now|coming|arriving|arrive|come|be here|get here|on the way|today|tomorrow|due|status))*",
       rf"(?:is|are|am i expecting|do i have|did) (?:any|a|my|the)(?: (?P<name>[\w' ]+?))? ?{PARCEL}(?: (?:coming|arriving|arrived|arrive|come|here|on the way|delivered|today|tomorrow|yet))*",
       rf"what {PARCEL} (?:are|is) (?:coming|on the way|due)", claude=True)
def _where_parcel(self, voice, name=None, where=None):
    """Falls through to the memory when nothing is on its way: "where is the package" may be a thing in the room."""
    parcels = self.tools.parcels
    if parcels is None or not parcels.called(name or ""):
        return None if name or where else _errand(self) or Reply("I'm not following a parcel.")
    self._known_voice(voice, "talk about parcels")
    return Reply(parcels.where(name or ""))


@early(rf"(?:my|the|our)(?: (?P<name>[\w' ]+?))? ?{PARCEL} (?:has |have |just |is |are )*(?:arrived|come|came|here|delivered|got here)(?: today)?",
       rf"i (?:got|have|picked up|collected|received)(?: got)? (?:my|the)(?: (?P<name>[\w' ]+?))? ?{PARCEL}")
def _parcel_came(self, voice, name=None):
    parcels = self.tools.parcels
    if parcels is None or not parcels.coming():
        return None
    self._may_change(voice)
    rows = parcels.arrived(name or "")
    if not rows:
        return None
    return Reply("Good." if name or len(rows) == 1 else f"Which one, {text.join(r['name'] or r['number'] for r in rows[:4])}?")


@early(r"where(?: is|'s| are) (?:my|the|our) (?P<name>[\w' ]+?)(?: now)?")
def _where_is_it(self, voice, name):
    """Something that isn't here yet, asked for by its name alone. What the cameras know comes first."""
    parcels = self.tools.parcels
    if parcels is None or not parcels.called(name) or self.store.find_object(name)[1] == text.STRONG or self._search_stashes(name)[0]:
        return None
    self._known_voice(voice, "talk about parcels")
    return Reply(parcels.where(name))


@early(r"(?:my|the|our) (?P<name>[\w' ]+?) (?:has |have |just |is |are )*(?:arrived|came|here|got here|delivered)(?: today)?")
def _it_came(self, voice, name):
    parcels = self.tools.parcels
    if parcels is None or not parcels.called(name):
        return None
    self._may_change(voice)
    parcels.arrived(name)
    return Reply("Good.")


@early(rf"(?:stop|quit) (?:following|tracking|watching) (?:my|the|that)?(?: (?P<name>[\w' ]+?))? ?{PARCEL}")
def _stop_parcel(self, voice, name=None):
    self._may_change(voice)
    if none := _errand(self):
        return none
    rows = self.tools.parcels.called(name or "")
    if len(rows) != 1:
        return Reply("Which one?" if rows else "I'm not following that one.")
    self.tools.parcels.shelf.remove(rows[0]["id"])
    return Reply("Okay, I stopped following it.")


# -- together --------------------------------------------------------------------------------------------------------------------


def add(a, kit):
    def tell(words):
        kit.announce(words, quiet=kit.playing())
        kit.alert(words, "/tools#parcels")
    a.tools.show = kit.show
    a.tools.parcels = Parcels(tools.Shelf(a.store, "parcel"), tell, kit.note, a.store.objects)
    a.tools.prices = Prices(tools.Shelf(a.store, "price"), tell, a.brain)
    a.tools.errands = Errands(a.tools.parcels, a.tools.prices, off=lambda: a.store.ghost)
    return [a.tools.errands]


ROUTES[:0] = EARLY
