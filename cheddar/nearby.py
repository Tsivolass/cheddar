"""Two or more Cheddars that belong together: only the nearest answers (`nearest`), pages and files are handed over (`handover`), music, timers and
calls come along (`follow`), and a friend keeps a safe copy of the memory (`safecopy`)."""

import re

from . import CheddarError, text, tools
from .actions import _same_computer
from .atdesk import as_said, ask
from .commands import ROUTES
from .follow import HERE, Follow
from .handover import Handover
from .nearest import Together
from .safecopy import Keeper, SafeCopy

EARLY, early = tools.sentences()


def add(a, kit):
    if not a.friends:
        return []
    a.tools.together = Together(a, kit)
    a.tools.handover = Handover(a, kit)
    a.tools.follow = Follow(a, kit)
    if a.calls:
        a.calls.also = lambda t, voice: _during_call(a, t, voice)
    a.tools.keeper, a.tools.safecopy = Keeper(a), SafeCopy(a, kit)
    return [a.tools.together, a.tools.handover, a.tools.follow, a.tools.safecopy]


def forget(a):
    if a.tools.together:
        a.tools.together.forget()
        a.tools.safecopy.stop_keeping()


def _friends_on(self, part):
    """That part of a.tools, or a sentence that says why it can't do anything."""
    if not part or not self.friends.on:
        raise CheddarError("For that I have to be linked with another Cheddar first. That's on the Settings page, under Friends.")
    if not self.friends.link.friends():
        raise CheddarError("I'm not linked with another Cheddar yet. That's on the Settings page, under Friends.")
    return part


# -- only the nearest answers ------------------------------------------------------------------------------------------------------


@early(r"(?:from now on,? )?only (?:one|the (?:nearest|closest|nearer|closer)(?: one)?)(?: of (?:you|us)(?: two)?)? ?(?:should|shall|may|must|can|has to|needs to)? ?(?:answers?|reply|replies|responds?)(?: me)?",
       r"(?:don't|do not|you shouldn't|you don't have to|stop) both (?:of you )?(?:answer|reply|respond)(?:ing)?(?: me)?", r"let (?:only )?the (?:nearest|closest|nearer|closer)(?: one)?(?: of you)? (?:answer|reply)")
def _one(self, voice):
    together = _friends_on(self, self.tools.together)
    self._may_change(voice)
    together.switch(True)
    return together.agreed_to()


@early(r"(?:both|all) of you (?:can|may|should|shall) (?:answer|reply)(?: again| me)*", r"you (?:can|may|should) both (?:answer|reply)(?: again| me)*")
def _both(self, voice):
    together = _friends_on(self, self.tools.together)
    self._may_change(voice)
    together.switch(False)
    return "Okay, I always answer."


# -- pages and files --------------------------------------------------------------------------------------------------------------------


_COMPUTER = r"(?:pc|laptop|desktop|notebook|machine|mac|macbook|cheddar|place)"


def _computer(self, words, friends=True):
    """The linked computer that is meant, or None if these words don't name one. `friends`: may a friend's name alone mean their computer?"""
    rows = self.friends.link.friends() if self.friends else []
    named = _same_computer(re.sub(r"^(?:the|my|our) ", "", words.strip()))
    own = [f for f in rows if f["own"]]
    if re.fullmatch(rf"(?:other|second) (?:{_COMPUTER}|one)", named):
        if len(own) == 1:
            return own[0]
        raise CheddarError("Say what that computer is called." if own else "I'm not linked with another computer of yours. That's on the Settings page, under Friends.")
    found = next((f for f in rows if named in (_same_computer(f["called"]), _same_computer(f"{f['name']}'s pc") if not f["own"] else "")), None)
    of = re.fullmatch(rf"(?P<who>.+?)'?s {_COMPUTER}", named)
    if not found and of:
        found = self._friend(of["who"])
    if not found and friends and not re.search(rf"\b{_COMPUTER}\b", named):
        found = self._friend(named)
    if not found and len(own) == 1 and re.fullmatch(_COMPUTER, named) and words.strip().startswith("my "):
        found = own[0] if _same_computer(self.hands.here if self.hands else "") != named else None
    return found


def _go_there(self, voice, words, friends=True):
    """(the part that hands things over, the computer), or None."""
    there = _computer(self, words, friends)
    if not there:
        return None
    self._need_owner(voice, "send that")
    return _friends_on(self, self.tools.handover), there


_PAGE = r"(?:this|the|that|my) (?:web ?)?(?:page|site|website|tab|article|link)(?: (?:i am|i'm) (?:on|reading|looking at))?"
_SEND = r"(?:send|push|move|hand|open|share|take|bring|copy|continue|transfer)"
_TO = r"(?:over )?(?:to|on|onto|with|at)"


@early(rf"(?:continue|carry on|go on|keep (?:going|reading|working))(?: (?:this|here|there|reading|working|with this|{_PAGE}))? {_TO} (?P<to>.+)", rf"{_SEND} (?:{_PAGE}|what (?:i am|i'm) (?:reading|looking at)) {_TO} (?P<to>.+)",
       rf"{_SEND} (?P<all>(?:all )?(?:of )?(?:my|the|these) (?:open )?(?:tabs|pages)|all tabs|everything i have open) {_TO} (?P<to>.+)")
def _page_there(self, voice, to, all=None):
    found = _go_there(self, voice, to)
    if not found:
        return None
    handover, there = found
    return handover.send_tabs(there) if all else handover.continue_there(there)


_KIND = r"(?:file|document|pdf|picture|photo|spreadsheet|presentation|song|video)"


@early(rf"(?:send|copy|push|move|transfer|give|share|put) (?:me )?(?:the |my )?(?:newest|latest|last|most recent) download(?:ed file)? {_TO} (?P<to>.+)",
       rf"(?:send|copy|push|move|transfer|give|share|put) (?:the |my )?(?:{_KIND} (?:called |named )?(?P<name>.+?)|(?P<name2>.+?) {_KIND})(?: (?:on|from|in) (?:the |my )?(?P<folder>desktop|documents|downloads|pictures|music|videos)(?: folder)?)? {_TO} (?P<to>.+)",
       rf"(?:send|copy|push|transfer|share) (?P<sure>.+?)(?: (?:on|from|in) (?:the |my )?(?P<folder>desktop|documents|downloads|pictures|music|videos)(?: folder)?)? {_TO} (?P<to>.+)")
def _file_there(self, voice, to, name=None, name2=None, sure=None, folder=None):
    named = name or name2 or sure
    if re.fullmatch(r"(?:this|it|that|him|her|them|(?:a|the) message|hello|.*\b(?:email|mail|love|regards|message))", sure or ""):
        return None
    found = _go_there(self, voice, to, friends=not sure)       # "send my love to Fame" is not about a file
    if not found:
        return None
    handover, there = found
    said = as_said(self, named) if named else ""
    path = handover.find(said, folder) if named else handover.newest_download()
    if not path:
        return f"I can't find a file called {said}." if named else "There is nothing in Downloads."
    handover.check(there, path)
    if there["own"]:
        return handover.send_file(there, path)
    return ask(self, f"Send {path.name} to {there['name']}?", lambda: handover.send_file(there, path), "Okay, not sent.")


@early(r"(?:stop|cancel|abort) (?:sending|the (?:file|transfer|upload|sending))(?: .+)?")
def _stop_sending(self, voice):
    return "Okay." if self.tools.handover and self.tools.handover.cancel() else None


@early(r"(?P<way>let|allow|don't let|stop letting) (?P<who>.+?) (?:to )?send(?:ing)? (?:me|us|this pc|this computer) (?:pages|files|things|stuff|tabs)(?: (?:and|or) (?:pages|files|things|tabs))?",
       r"(?P<who>.+?) (?P<way>may|can|may not|can't|cannot|must not) send (?:me|us|this pc|this computer) (?:pages|files|things|stuff|tabs)(?: (?:and|or) (?:pages|files|things|tabs))?",
       r"(?P<way>take|accept|don't take|don't accept) (?:pages|files|things|tabs)(?: (?:and|or) (?:pages|files|things|tabs))? from (?P<who>.+)")
def _may_send(self, voice, way, who):
    there = _computer(self, who)
    if not there:
        return None
    self._need_owner(voice, "change that")
    on = way in ("let", "allow", "may", "can", "take", "accept")
    self.friends.set_sharing(there["id"], receive=on)
    called = there["called"] if there["own"] else there["name"]
    return f"Okay, {called} can send pages and files here." if on else f"Okay, I take nothing from {called} any more."


# -- things that come along --------------------------------------------------------------------------------------------------------------------


_ROOM = re.compile(r"(?:living|dining|sitting|guest|game|gaming|play|laundry|bath|bed|kids'?|children's|music|work|server|store|family|tv|sun)[ -]?room|(?:[\w']+ )?bedroom|(?:[\w']+'s )room|kitchen|office|study|hall(?:way)?|corridor|"
                   r"garage|balcony|terrace|garden|attic|loft|basement|cellar|workshop|lounge|den|bathroom|toilet|studio|upstairs|downstairs|entrance")


def _room(self, words):
    """The room as I know it, or None if that isn't one."""
    words = re.sub(r"^(?:the|my|our) ", "", words.strip())
    known = next((r for r in self.tools.follow.rooms() if text.same_exact(r, words)), None) if self.tools.follow else None
    return known or (words if _ROOM.fullmatch(words) else None)


@early(r"(?:please )?(?:start |begin )?follow(?:ing)? me(?: around| through the house| from room to room)?", r"(?:turn |switch )?(?P<state>on|off) follow me", r"(?:turn |switch )?follow me (?P<state>on|off)",
       r"(?:let|make) (?:the |my )?music (?:follow|come with|move with|go with) me(?: around)?", r"(?:the |my )?music (?:should|can|may) (?:follow|come with|move with|go with) me(?: around)?",
       r"(?P<state>stop|don't) follow(?:ing)? me(?: around)?", r"(?P<state>don't) let (?:the |my )?music follow me")
def _follow(self, voice, state=None):
    follow = self.tools.follow
    if not follow:
        return None
    self._may_change(voice)
    on = state in (None, "on")
    follow.switch(on)
    if not on:
        return "Okay, everything stays where it is."
    if not self.store.get_state("owner", ""):
        return "Okay. Now tell me whose face is yours, on the Settings page, under People I know."
    return "Okay, music and timers come with you." if follow.speakers() else "Okay. Now tell me the speakers. Say: my kitchen speaker is called, and then its name in Spotify."


@early(r"(?:my|the|our) (?P<room>.+?) speaker is (?:called |named )(?P<name>.+)", r"the speaker in (?:my |the |our )?(?P<room>.+?) is (?:called |named )(?P<name>.+)", r"(?:my|the|our) (?P<room>.+?) speaker is (?P<name>this (?:pc|computer|laptop))")
def _speaker(self, voice, room, name):
    room = _room(self, room)
    if not room:
        return None
    self._may_change(voice)
    here = re.fullmatch(r"this (?:pc|computer|laptop)", name)
    said = as_said(self, name)
    self.tools.follow.set("room speakers", room, HERE if here else said[:60])
    return f"Okay, {'this computer' if here else said} plays in the {room}."


@early(r"(?:my|the|our) (?P<room>.+?) (?:computer|pc|laptop) is (?:called |named )?(?P<name>.+)", r"(?:the|my) (?:computer|pc) in (?:my |the |our )?(?P<room>.+?) is (?:called |named )?(?P<name>.+)")
def _computer_in(self, voice, room, name):
    room, here = _room(self, room), re.fullmatch(r"this (?:one|pc|computer|laptop)", name)
    there = None if here or not room else _computer(self, name, friends=False)
    if not room or not here and not (there and there["own"]):
        return None
    self._may_change(voice)
    self.tools.follow.set("room voices", room, HERE if here else there["id"])
    return f"Okay, in the {room} {'I speak here' if here else 'the ' + there['called'] + ' speaks'}."


_MUSIC = r"(?:the |this |my )?(?:music|song|playlist|spotify|track|album)"


@early(rf"(?:play|continue) (?:it|this|that|{_MUSIC}) (?:in|on|over in) (?P<room>.+?)(?: speakers?)?(?: instead)?", rf"(?:play|continue) (?:it|this|that|{_MUSIC}) (?P<room>here)(?: instead)?",
       rf"(?:put|move|send|bring|transfer|switch|take) {_MUSIC} (?:over |back )?(?:to|into|in|on) (?P<room>.+?)(?: speakers?)?(?: instead)?", rf"(?:put|move|send|bring|transfer|switch|take|get) {_MUSIC} (?:over |back )?(?P<room>here|with me|to me|to this room|along)")
def _music_to(self, voice, room):
    if not self.tools.follow:
        return None
    here = re.fullmatch(r"here|with me|to me|to this room|along|this room", room)
    room = HERE if here else _room(self, room)
    return self.tools.follow.music_to(room) if room else None


@early(r"(?:move|transfer|switch|send|bring|put|continue|take|hand) (?:the|this|my) call (?:over )?(?:to|on|at) (?P<to>.+)", r"(?:move|transfer|switch|bring|get|take|continue|pull) (?:the|this|my) call (?:over )?(?P<to>here|to me)")
def _move_call(self, voice, to):
    if not self.tools.follow:
        return None
    self._known_voice(voice, "move calls")
    if re.fullmatch(r"here|to me|me|this (?:pc|computer|laptop|one)", to):
        return _friends_on(self, self.tools.follow).call_here()
    there = _computer(self, to, friends=False)
    if not there:
        return None
    if not there["own"]:
        return "Calls only move between your own computers."
    return self.tools.follow.move_call(there)


def _during_call(self, t, voice):
    """The only sentence of these that is meant for me while somebody is on a call."""
    found = next(filter(None, (p.fullmatch(t) for p, f in EARLY if f is _move_call)), None)
    return _move_call(self, voice, **found.groupdict()) if found else None


@early(r"(?:okay|ok|stop|enough|cancel|quiet|silence|shut up|thanks|thank you|got it|i(?:'m| am) (?:up|awake)|turn (?:it|the alarm|the timer) off|turn off the (?:alarm|timer)|stop (?:it|the (?:alarm|timer)))")
def _stop_alarm(self, voice):
    return "Okay." if self.tools.follow and self.tools.follow.hush() else None


# -- a safe copy ------------------------------------------------------------------------------------------------------------------------------------


_COPY = r"(?:safe |safety |encrypted )copy(?: of (?:your|my) memory)?"


@early(rf"(?:is|are) (?:my|the|your) {_COPY} (?:up to date|recent|okay|ok|fine|current|there)", rf"(?:when was|how old is|what about|where is) (?:my|the|your) (?:last |latest |newest )?{_COPY}(?: made)?",
       rf"do (?:i|we|you) have an? {_COPY}", claude=True)
def _copy_date(self, voice):
    if not self.tools.safecopy:
        return None
    self._known_voice(voice, "tell")
    return self.tools.safecopy.in_words()


@early(rf"(?:make|start|update|refresh|do) (?:my|a|the|a new|another) {_COPY}")
def _copy_now(self, voice):
    copy = self.tools.safecopy
    if not copy:
        return None
    self._need_owner(voice, "make a safe copy")
    if not copy.on:
        copy.kit.show("tools")
        return "First choose where on my Tools page. I've opened it."
    copy.make_now()
    return "I'm on it."


@early(rf"(?:keep|make|put|store|save) (?:my|a|the) {_COPY} (?:at|on|with|to) (?P<who>.+)")
def _copy_where(self, voice, who):
    there = _computer(self, who)
    if not there:
        return None
    self._need_owner(voice, "make a safe copy")
    copy = _friends_on(self, self.tools.safecopy)
    if copy.on and copy.row["friend"] == there["id"]:
        return copy.in_words()
    copy.kit.show("tools")
    return f"There are words to write down first, so choose {there['name']} on my Tools page. I've opened it."


@early(rf"(?:keep|store|save) (?:an? |the |his |her |their )?{_COPY} (?:for|of|from) (?P<who>.+)", rf"(?P<off>stop) keeping (?:an? |the |his |her |their )?{_COPY} (?:for|of|from) (?P<who>.+)", rf"(?P<off>don't) keep (?:an? |the )?{_COPY} (?:for|of|from) (?P<who>.+)")
def _keep_for(self, voice, who, off=None):
    there = _computer(self, who)
    if not there:
        return None
    self._need_owner(voice, "change that")
    keeper = _friends_on(self, self.tools.keeper)
    self.friends.set_sharing(there["id"], keep=not off)
    if not off:
        return f"Okay, up to {keeper.limit} megabytes. I can't read what is in it."
    if not any(r["name"] in (there["name"], there["called"]) for r in keeper.rows()):
        return "Okay."
    return ask(self, "Okay. Delete the copy that is here as well?", lambda: (keeper.drop(friend=there["id"]), "Deleted.")[1], "Okay, it stays.")


@early(r"(?:bring|get|give me) (?:back )?(?:my|your) memory(?: back)?(?: from (?P<who>.+))?", rf"(?:restore|bring back|get back) (?:my|your|the) (?:memory|{_COPY})(?: from (?P<who>.+))?")
def _bring_back(self, voice, who=None):
    copy = self.tools.safecopy
    if not copy:
        return None
    self._need_owner(voice, "do that")
    copy.kit.show("tools")
    return "Type your 24 words on my Tools page. I've opened it."


ROUTES[:0] = EARLY
