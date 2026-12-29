"""What you pay for every month, and free trials that end. `paying` knows it, `statement` reads the file of a bank."""

import re

from . import CheddarError, atdesk, text, tools
from .commands import ROUTES, Reply
from .paying import EVERY, Paying, coming_day, spoken_day
from .prices import Errands, amount
from .statement import monthly

EARLY, early = tools.sentences()
SUBS = r"(?:subscriptions?|memberships?|streaming services)"
MONEY = rf"(?P<price>{text.SPOKEN})(?: ?(?:euros?|eur|€)(?: (?:and )?(?P<cents>\d\d?|{text.SPOKEN})(?: cents?)?)?)?"
OFTEN = r"(?:a|an|per|each|every) (?P<often>week|two weeks|month|(?:two|2|three|3|four|4|six|6) months|half year|year)|(?P<ly>weekly|monthly|yearly|annually)"
_OFTEN = {"weekly": "week", "monthly": "month", "yearly": "year", "annually": "year", "six months": "half year", "6 months": "half year", "2 months": "two months", "3 months": "three months", "4 months": "four months"}


def _paying(self):
    if self.tools.paying is None:
        raise CheddarError("I can't do that in this mode.")
    return self.tools.paying


def _price(price, cents):
    whole = amount(price)
    return whole and whole + (text.value(cents) / 100 if cents and whole == int(whole) else 0)


@early(r"what (?:am i|are we) (?:paying for|subscribed to)(?: (?:every|each|a|per) month| monthly)?", rf"(?:what|which|how many) {SUBS} do (?:i|we) (?:have|pay for)", rf"(?:what are|list|show me|read me|what about) (?:all )?(?:my|our) {SUBS}",
       rf"how much (?:do|are) (?:i|we) (?:pay|paying|spend|spending)(?: (?:every|each|a|per) month| monthly)? (?:for|on) (?:all )?(?:my |our )?{SUBS}(?: (?:every|each|a|per) month| monthly)?",
       rf"(?:how much|what) (?:do|are|is) (?:all )?(?:my|our) {SUBS}(?: cost)?(?: me| us)?(?: (?:every|each|a|per) month| altogether| in total)?", r"what do (?:i|we) pay (?:for )?(?:every|each|a|per) month", claude=True)
def _what(self, voice):
    self._known_voice(voice, "talk about money")
    return Reply(_paying(self).in_words())


@early(r"how much (?:is|do i pay for|do we pay for|does) (?:my |our |the )?(?P<name>.+?)(?: cost(?: me| us)?)?(?: (?:every|each|a|per) (?:month|year))?", r"what (?:do i|do we) pay for (?:my |our |the )?(?P<name>.+?)(?: (?:every|each|a|per) (?:month|year))?",
       r"when (?:does|do|will|is) (?:my |our |the )?(?P<name>.+?)(?:'s)? (?:free )?(?:subscription |membership |trial )?(?:renew|end|ends|run out|expire|due|over|(?:get )?paid|up)(?: again)?")
def _one(self, voice, name):
    """Only about what I know: other things have a price and an end too."""
    row = self.tools.paying and self.tools.paying.called(name)
    if not row:
        return None
    self._known_voice(voice, "talk about money")
    return Reply(self.tools.paying.about(row))


@early(rf"(?:i|we) (?:now )?(?:pay|am paying|are paying|'m paying) {MONEY} (?:{OFTEN}) for (?:my |our |the )?(?P<name>.+)", rf"(?:i|we) (?:now )?pay (?:for )?(?:my |our |the )?(?P<name>.+?),? {MONEY} (?:{OFTEN})",
       rf"(?:my |our )?(?P<name>.+?) (?:now )?costs (?:me |us )?{MONEY} (?:{OFTEN})", rf"(?:i|we)(?:'ve| have)? (?:just )?(?:subscribed|signed up) (?:to|for) (?P<name>.+?)(?: for|,) {MONEY} (?:{OFTEN})",
       rf"(?:add|remember|new) (?:a |the |my )?(?:new )?subscription(?: (?:to|for))?[:,]? (?P<name>.+?)(?: for|,) {MONEY} (?:{OFTEN})", claude=True)
def _pay(self, voice, name, price, cents=None, often=None, ly=None):
    price = _price(price, cents)
    if not price:
        return None
    every = _OFTEN.get(often or ly, often)
    paying = _paying(self)
    self._need_owner(voice, "remember that")
    known = paying.called(name)
    said = known["name"] if known else text.capitalize(re.sub(r"(?i) (?:subscription|membership)$", "", atdesk.as_said(self, name)))
    paying.add(said, price, every, number=known["id"] if known else None, kind=known["kind"] if known else "subscription",
               **({"was": known["price"]} if known and known["price"] and price > known["price"] and every == known["every"] else {}))
    return Reply(f"Okay, {said}, {price:.2f}".removesuffix(".00") + f" {EVERY[every]}.")


_ENDS = r"(?:(?:,| and)? ?(?:(?:it|which|that) )?(?:ends|ending|runs out|running out|runs|lasts|expires|until|till|is over|for)(?: for)?(?: on| in)? (?P<day>.+?)(?: long)?)"


@early(rf"(?:i|we)(?:'ve| have)? (?:just )?(?:started|got|began|signed up for|took) (?:a|the|my) (?:(?P<length>[\w-]+)[ -](?P<unit>day|week|month) )?(?:free )?(?:free |\w+ )?trial (?:of|for|with|at|on) (?P<name>.+?){_ENDS}?",
       rf"(?:my|the|our) (?:free )?(?P<name>.+?) (?:free )?trial {_ENDS.replace('(?:,| and)? ?', '')}", r"(?:remind|warn|tell) me (?:before|when) (?:my|the) (?:free )?(?P<name>.+?) (?:free )?trial (?:ends|runs out|is over|expires)(?:,? (?:on |in )?(?P<day>.+))?", claude=True)
def _trial(self, voice, name, day=None, length=None, unit=None):
    paying, today = _paying(self), self.tools.paying.today()
    when = coming_day(f"{length} {unit}s", today) if length and text.value(length) else coming_day(day, today) or coming_day("in " + day, today) if day else None
    if day and not when:
        return None
    known = paying.called(name)
    if not when and known and known["trial"]:
        return Reply(paying.about(known))
    self._need_owner(voice, "remember that")
    said = known["name"] if known else text.capitalize(atdesk.as_said(self, name))

    def keep(when):
        paying.add(said, trial=when, number=known["id"] if known else None, price=known["price"] if known else None, every=known["every"] if known else "month", said=[])
        return Reply(f"Okay, I'll warn you before it ends {spoken_day(when, today)}.")

    def answer(words):
        found = coming_day(re.sub(r"^(?:it ends |it's |ends )", "", words.lower().strip(" .!")), today)
        return keep(found) if found else None
    return keep(when) if when else atdesk.ask(self, "When does it end?", lambda: Reply("Say the day."), raw=answer)


@early(r"(?:i|we)(?:'ve| have)? (?:just )?(?:cancell?ed|stopped|ended|quit|unsubscribed from) (?:my |our |the )?(?P<name>.+?)(?: (?:subscription|membership|trial))?",
       r"(?:i|we) (?:don't|no longer) (?:have|pay for|use) (?P<name>.+?)(?: any ?more| (?:subscription|membership))*", rf"(?:remove|take|delete) (?P<name>.+?) (?:from|off) (?:my|our|the) {SUBS}(?: list)?")
def _cancelled(self, voice, name):
    row = self.tools.paying and self.tools.paying.called(name)
    if not row or row["stopped"]:
        return None
    self._need_owner(voice, "change that")
    self.tools.paying.stop(row["id"])
    saved = row["price"] and self.tools.paying.rounded(12 * monthly(row["price"], row["every"]))
    return Reply(f"Good, that's {saved} a year." if saved else "Okay.")


@early(r"(?:read|look at|open|check|go through) (?:my )?(?:bank (?:file|statement|account)|statement)(?: for subscriptions)?", rf"find (?:all )?my {SUBS}")
def _file(self, voice):
    _paying(self)
    self._need_owner(voice, "do that")
    self.tools.show("/tools#paying")
    return Reply("Give me the file on my Tools page.")


def add(a, kit):
    def tell(words):
        kit.announce(words, quiet=kit.playing())
        kit.alert(words, "/tools#paying")
    a.tools.show = kit.show
    a.tools.paying = Paying(tools.Shelf(a.store, "cost"), tell, kit.quiet)
    return [Errands(a.tools.paying, off=lambda: a.store.ghost)]


def forget(a):
    for key in ("costs no", "costs papers"):
        a.store.set_state(key, [])


ROUTES[:0] = EARLY
