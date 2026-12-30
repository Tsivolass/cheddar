"""What you can say about your rooms: looking for something that is lost, trying out furniture, and seeming to be home while away."""

import re
from datetime import datetime

from . import CheddarError, text
from .atdesk import as_said
from .commands import ROUTES, Reply
from .furnish import Furnish
from .hunt import AGAIN, Hunt
from .pretend import Pretend, until
from .store import GhostModeError
from .tools import sentences

EARLY, early = sentences()

PREPOSITION = r"(?:in|on|under|underneath|behind|by|at|inside|next to|near|between|beside)"
# "I lost my job" is not a thing to search the house for, and a file is searched for elsewhere.
NOT_A_THING = re.compile(r"\b(?:job|way|mind|temper|patience|voice|weight|appetite|sleep|game|match|bet|hope|interest|balance|sense|memory|nerve|faith|train of thought|connection|signal|progress|"
                         r"save|files?|photos?|pictures?|documents?|pdf|password|data|work|homework|place|streak|chance|touch|number|interview|virginity|confidence|motivation|"
                         r"grand(?:ma|pa|mother|father|parents?)|mum|mom|mother|dad|father|wife|husband|partner|boyfriend|girlfriend|friend|child|kid|son|daughter|baby|brother|sister)\b")
FURNISHINGS = (r"(?:sofa|couch|settee|armchair|chair|table|desk|bed|wardrobe|closet|bookcase|bookshelf|shelf|shelves|cabinet|dresser|chest of drawers|sideboard|cupboard|stool|bench|lamp|"
               r"tv stand|nightstand|piece of furniture|furniture)")


def add(a, kit):
    a.tools.hunt = Hunt(a, lambda words: kit.announce(words, quiet=kit.quiet() or kit.playing()))
    a.tools.pretend = Pretend(a, kit)
    a.tools.furnish = Furnish(a.store, a.house)
    return [a.tools.hunt, a.tools.pretend]


def forget(a):
    if a.tools.pretend:
        a.tools.pretend.forget()


# -- something that is lost ----------------------------------------------------------------------------------------------------------


@early(r"help me (?:to )?(?:find|look for|search for) (?P<mine>my|our) (?P<name>.+)", r"help me (?:to )?(?:find|look for) (?P<name>[^\W\d]+'s .+)",
       r"(?:i|we)(?:'ve| have)? (?:lost|misplaced) (?P<mine>my|our) (?P<name>.+?)(?: (?:somewhere|again))*",
       r"(?:search|look|check|hunt) everywhere for (?:(?P<mine>my|our|the) )?(?P<name>.+)", r"(?:search|look|hunt) for (?P<mine>my|our|the) (?P<name>.+?) everywhere")
def _search(self, voice, name, mine=None):
    hunt = self.tools.hunt
    name = text.strip_article(name)
    if not hunt or len(name.split()) > 5 or name in ("it", "them", "this", "that", "one", "something", "anything") or NOT_A_THING.search(name):
        return None
    if self.store.ghost:
        raise GhostModeError
    name = self._proper(as_said(self, name))
    search, seen = hunt.begin(name)
    if seen:
        return Reply(seen[0], seen[1])
    said = hunt.suggest(search)
    return Reply(said, _picture(hunt))


def _picture(hunt):
    """The picture of the place that was just said, if there is one."""
    place = hunt.current_place(hunt.current())
    return place["picture"] or None if place else None


def _recent(self):
    """The search that a short answer such as "not there" is about: one where a place was said a little while ago."""
    hunt = self.tools.hunt
    search = hunt and hunt.current()
    return search if search and hunt.clock() - search["said"] < AGAIN else None


@early(r"(?:no,? )?(?:(?:they're|it's|they are|it is) )?not there(?: either)?", r"(?:no,? )?(?:they|it) (?:aren't|isn't|are not|is not|were not|weren't) there(?: either)?",
       r"(?:no,? )?(?:they're|it's|they are|it is) not (?:in|on|under) there", r"where else(?: (?:could|can) (?:they|it) be| should i look)?")
def _not_there(self, voice):
    search = _recent(self)
    if not search:
        return None
    hunt = self.tools.hunt
    said = hunt.not_there(search)
    return said and Reply(said, _picture(hunt))


@early(rf"(?:(?:i|we)(?:'ve| have)? )?found (?P<it>them|it)(?: (?P<where>there|{PREPOSITION} .+))?",
       rf"(?:(?:i|we)(?:'ve| have)? )?found (?:my|our|the) (?P<name>.+?)(?: (?P<where>there|{PREPOSITION} .+))?")
def _found_it(self, voice, it=None, where=None, name=None):
    hunt = self.tools.hunt
    search = hunt and hunt.current()
    if not search or name and text.match_strength(name, search["name"]) != text.STRONG:
        return None
    self._may_change(voice)
    if where and re.fullmatch(r"(?:in|at) (?:the )?(?:end|last)|by (?:accident|chance)", where):
        where = None
    place, room = (as_said(self, where), "") if where else search["seen_at"]
    if where == "there":
        there = hunt.current_place(search)
        place, room = (there["place"], there["room"]) if there else ("", "")
    hunt.end(search, place, room)
    return "Good. I'll remember that." if place else "Good."


@early(r"(?:(?:ask|let|have) claude (?:to )?(?:look|help(?: me)? (?:look|find (?:them|it))|search))(?: for (?:them|it))?")
def _claude_look(self, voice):
    search = self.tools.hunt and self.tools.hunt.current()
    if not search:
        return None
    self._need_owner(voice, "send pictures to Claude")
    if not self.brain or not self.brain.available:
        return "I need Claude for that. You can put in a key on the Settings page."
    said, picture = self.tools.hunt.ask_claude(search)
    return Reply(said, picture)


@early(r"stop (?:the search|searching|looking)(?: for (?:(?:my|our|the) (?P<name>.+)|them|it))?")
def _stop_search(self, voice, name=None):
    hunt = self.tools.hunt
    search = hunt and hunt.current()
    if not search or name and text.match_strength(name, search["name"]) != text.STRONG:
        return None
    self._may_change(voice)
    hunt.end(search)
    return "Okay."


# -- furniture ---------------------------------------------------------------------------------------------------------------------------


@early(rf"(?:show|put|try|place)(?: me)? (?:this|that|the|a|my new) (?:new )?{FURNISHINGS} in (?:my|the|our) [\w ]*?(?:room|kitchen|office|bedroom|hall|flat|house)",
       rf"(?:will|would|does|do) (?:this|that|the|these|those) (?:new )?{FURNISHINGS} (?:look|go) (?:good|nice|well|right|ok|okay)(?: (?:there|here|in (?:my|the|our) .+|with (?:my|the|our) .+))?",
       rf"(?:show me )?how (?:would|will|does) (?:this|that|the|a) (?:new )?{FURNISHINGS} look (?:there|here|in (?:my|the|our) .+)",
       r"(?:open|show me) (?:the )?furniture preview", r"i want to try (?:out )?(?:some )?furniture(?: in (?:my|the) .+)?")
def _furniture(self, voice):
    if not self.tools.furnish:
        return None
    self.show("tools#furnish")
    return "It's on my Tools page: add a photo of the room and one of the furniture."


# -- seeming to be home ----------------------------------------------------------------------------------------------------------------------


_SOMEBODY = r"(?:(?:i'm|we're|i am|we are)|(?:somebody|someone)(?: is|'s))"
_UNTIL = r"(?P<end>(?:until|till|for) [\w ]+?)"
_AWAY = r"(?: (?:while|when) (?:i'm|we're|i am|we are) (?:away|out|gone|not (?:here|home|in)))"


@early(rf"pretend (?:that )?{_SOMEBODY} (?:at )?home(?: {_UNTIL})?{_AWAY}?(?: {_UNTIL.replace('end', 'end2')})?",
       rf"make it (?:look|seem) (?:like|as if|as though) {_SOMEBODY} (?:at )?home(?: {_UNTIL})?{_AWAY}?(?: {_UNTIL.replace('end', 'end2')})?",
       rf"(?:i'm|we're|i am|we are) (?:going (?:to be )?)?away (?P<end>(?:until|till|for) [\w ]+?),? (?:so |and )?(?:please )?(?:make it (?:look|seem) (?:like|as if)|pretend)(?: that)? {_SOMEBODY} (?:at )?home")
def _pretend(self, voice, end=None, end2=None):
    pretend = self.tools.pretend
    if not pretend:
        return None
    self._need_owner(voice, "do that")
    if self.store.ghost:
        raise GhostModeError
    words, moment = end or end2, None
    if words:
        moment = until(words, datetime.fromtimestamp(pretend.clock()))
        if not moment:
            raise CheddarError("I didn't get until when. Say it like this: pretend I'm home until Sunday.")
    pretend.begin(moment)
    if not (self.house and self.house.working):
        return "Okay, I'll start in ten minutes, as I can't see when you leave."
    return "Okay, I'll start once everybody has left."


@early(r"stop pretending(?: (?:that )?(?:i'm|we're|somebody is|someone is) (?:at )?home)?", r"(?:stop|cancel|turn off|switch off) (?:the )?pretend(?:ing)?(?: mode)?")
def _stop_pretending(self, voice):
    pretend = self.tools.pretend
    if not pretend:
        return None
    self._need_owner(voice, "change that")
    return "Okay." if pretend.end() else "I wasn't pretending."


@early(r"(?P<state>learn|start learning|stop learning|forget) (?:how (?:i|we) use )?(?:the|my|our) lights",
       r"(?:turn |switch )(?P<state>on|off) (?:the )?light learning")
def _learn_lights(self, voice, state):
    pretend = self.tools.pretend
    if not pretend:
        return None
    self._need_owner(voice, "change that")
    on = state in ("learn", "start learning", "on")
    pretend.learn(on)
    return "Okay, I'll note which lights are on and when, for four weeks." if on else "Okay, I forgot it and I've stopped noting."


ROUTES[:0] = EARLY
