"""Two friends together over the link: one shows the other a window or a screen (`myscreen`, seen in `theirscreen`), and both listen to the
same music at the same moment (`ourmusic`). Both need "Do things together" switched on for each other.
"""

import logging
import re

from . import CheddarError, steps, tools
from .atdesk import as_said
from .commands import ROUTES, Reply
from .myscreen import MyScreen, Private
from .ourmusic import OurMusic
from .theirscreen import TheirScreen
from .windowshot import Real

log = logging.getLogger("cheddar")
EARLY, early = tools.sentences()

NAME = r"[^\W\d_][\w' -]*?"
WHO = rf"(?P<who>{NAME})"
_WHAT = r"(?P<which>(?:this|the|my)(?: (?:other|second|2nd|first|main))?) (?P<what>screen|monitor|window|program|app|application)"
_BOTH = r"for (?:(?:us )?both|both of us|the two of us|us two)"
_OUR = r"(?:our|the shared) (?:music )?(?:queue|playlist)"


def _friend_of(self, who):
    """Somebody else's Cheddar, by what the user called them. None: the sentence is about something else."""
    friend = self.tools.myscreen and self._friend(who)
    return friend if friend and not friend["own"] else None


def _only_friend(self):
    """The one friend that things are done together with, when nobody was named."""
    rows = [f for f in self.friends.link.friends() if not f["own"] and f["share"]["together"]]
    if len(rows) != 1:
        raise CheddarError("With whom? Say the name too." if rows else "First switch on Do things together for a friend, on the Settings page.")
    return rows[0]


# -- the screen -----------------------------------------------------------------------------------------------------------------------


@early(rf"(?:show|share)(?: with)? {WHO} {_WHAT}", rf"(?:show|share) {_WHAT} (?:to|with) {WHO}", rf"let {WHO} (?:see|look at) {_WHAT}")
def _show(self, voice, who, which, what):
    friend = _friend_of(self, who)
    if not friend:
        return None
    self._need_owner(voice, "show your screen")
    screen = what in ("screen", "monitor")
    number = None
    if screen:
        number = "other" if "other" in which else 1 if re.search(r"second|2nd", which) else 0 if re.search(r"first|main", which) else None
    kind = "screen" if screen else "window"
    try:
        return self.tools.myscreen.offer(friend, kind, number)
    except Private:
        def sure():
            try:
                return self.tools.myscreen.offer(friend, kind, number, sure=True)
            except CheddarError as error:
                return str(error)
        return self.atdesk.ask(self, f"That looks private. Show it to {friend['name']} anyway?", sure)


@early(r"(?P<verb>stop (?:showing|sharing))(?: (?:my|this|the) (?:screen|window|monitor|program|app)| it)?(?: (?:to|with) " + WHO + ")?",
       r"(?P<verb>stop (?:watching|looking at)) (?:(?:their|his|her) screen|(?P<whose>" + NAME + r")(?:'s)? (?:screen|window))")
def _stop_showing(self, voice, verb, who=None, whose=None):
    mine, theirs = self.tools.myscreen, self.tools.theirscreen
    if not mine:
        return None
    if whose and not _friend_of(self, whose):
        return None
    ended = mine.end() if verb.endswith(("showing", "sharing")) else None
    if ended:
        return f"Okay, {ended.friend['name']} doesn't see it any more."
    ended = theirs.end()
    if ended:
        return f"Okay, I closed what {ended.friend['name']} was showing."
    return None if verb == "stop showing" else "I'm not showing anything."       # a ring on the screen is stopped with the same words


# -- music ------------------------------------------------------------------------------------------------------------------------------


@early(rf"(?:(?:let's|let us|i want to|i'd like to|can we|start) )?(?:listen|listening)(?: to (?:some )?music)? (?:together(?: with {WHO})?|with (?P<whom>{NAME})(?: together)?)",
       rf"(?:(?:let's|let us|i want to|can we) )?listen to (?P<what>.+?) together(?: with {WHO})?")
def _listen(self, voice, who=None, whom=None, what=None):
    music = self.tools.ourmusic
    if not music:
        return None
    named = who or whom
    friend = _friend_of(self, named) if named else _only_friend(self)
    if not friend:
        return None
    self._known_voice(voice, "do that")
    words = "" if what in (None, "music", "some music", "something") else as_said(self, what)
    return music.invite(friend, words)


@early(rf"(?:play|put on) (?P<what>.+?) {_BOTH}(?: (?:with )?{WHO})?")
def _play_both(self, voice, what, who=None):
    music = self.tools.ourmusic
    if not music or re.search(r"\b(?:film|movie|video|youtube|episode|game)\b|on (?:the )?(?:tv|television)$", what):
        return None
    self._known_voice(voice, "do that")
    words = re.sub(r" (?:on|from) spotify$", "", as_said(self, what))
    if music.session:
        return music.add(words, now=True) or f"{music.session.name} hasn't answered yet."
    friend = _friend_of(self, who) if who else _only_friend(self)
    return friend and music.invite(friend, words)


@early(rf"(?:add|queue|put) (?P<what>.+?) (?:to|in|on|into) {_OUR}", rf"queue (?P<what>.+?) {_BOTH}")
def _add(self, voice, what):
    music = self.tools.ourmusic
    if not music:
        return None
    if not music.session:
        return "We aren't listening together. Say: listen together with your friend's name."
    self._known_voice(voice, "do that")
    return music.add(as_said(self, what)) or f"{music.session.name} hasn't answered yet."


@early(rf"(?:what is|what comes|what's) (?:next|coming|in|on)(?: (?:in|on))? {_OUR}", rf"what (?:is|comes) next (?:in|on) {_OUR}")
def _next(self, voice):
    music = self.tools.ourmusic
    if not music:
        return None
    return music.coming() or "We aren't listening together."


def _listening(self):
    """The session, while there is one and nothing that rings has the word."""
    music = self.tools.ourmusic
    return music if music and music.session and not (self.routines and self.routines.ringing) else None


def _order(self, voice, what):
    music = _listening(self)
    if not music:
        return None
    self._known_voice(voice, "do that")
    return music.order(what)


@early(r"(?:pause|stop|hold)(?: (?:the )?(?:music|song)| it)?")
def _pause_music(self, voice):
    return _order(self, voice, "pause")


@early(r"(?:play|resume|unpause|continue)(?: (?:the )?(?:music|song)| it)?")
def _resume_music(self, voice):
    return _order(self, voice, "play")


@early(r"(?:skip|next)(?: (?:this|that|the))?(?: (?:one|song|track))?")
def _skip(self, voice):
    return _order(self, voice, "skip")


@early(r"(?:stop|end|quit|finish) (?:listening(?: together)?(?: with " + WHO + r")?|(?:our )?listening party)", r"(?:stop|end) (?:our |the )?shared music")
def _stop_listening(self, voice, who=None):
    music = self.tools.ourmusic
    if not music or not music.session:
        return None
    e = music.leave()
    return f"Okay, I told {e.name}. Your music goes on by itself."


# -- what comes together -------------------------------------------------------------------------------------------------------------


def _screen_part(a, friend, what):
    """What a friend's Cheddar says about a screen. On a thread of the link."""
    if not friend["share"]["together"]:
        return "not_shared", {}
    step, code = what.get("step"), what.get("id")
    if not isinstance(code, str) or not re.fullmatch(r"[0-9a-f]{16}", code):
        return "failed", {}
    mine, theirs = a.tools.myscreen, a.tools.theirscreen
    if step == "ask":
        return theirs.asked(friend, what)
    if step == "show":
        return theirs.coming(friend, what)
    if step in ("yes", "no"):
        return ("answered", {}) if mine.answered(friend, code, step == "yes") else ("failed", {})
    view = theirs.view
    if step == "stop" and view and view.id == code and view.friend["id"] == friend["id"]:
        theirs.end(view)
    return "answered", {}


def _music_part(a, friend, what):
    if not friend["share"]["together"]:
        return "not_shared", {}
    if not isinstance(what.get("id"), str) or not re.fullmatch(r"[0-9a-f]{16}", what["id"]):
        return "failed", {}
    return a.tools.ourmusic.asked(friend, what)


def _during_a_call(a):
    """What can be said on a call: a call has the word otherwise (`calls.also`)."""
    allowed = {_show, _stop_showing, _listen, _play_both, _add, _next, _skip, _stop_listening}
    before = a.calls.also

    def also(t, voice):
        said = before(t, voice)
        if said:
            return said
        if a.pending and a.pending[0] == "ask" and getattr(a.pending[2]["yes"], "__module__", "").endswith(("myscreen", "theirscreen", "ourmusic", "jointly")):
            reply = a._answer_pending(t, voice)
            if reply:
                return reply.text
        for pattern, function in EARLY:
            found = function in allowed and pattern.fullmatch(t)
            if found:
                reply = function(a, voice, **found.groupdict())
                if reply is not None:
                    return reply.text if isinstance(reply, Reply) else reply
        return None
    a.calls.also = also


def add(a, kit):
    if not a.friends:
        return []
    kit = tools.awake(a, kit)
    a.tools.myscreen = MyScreen(a, kit, Real(), steps.private(a.screens))
    a.tools.theirscreen = TheirScreen(a, kit)
    a.tools.ourmusic = OurMusic(a, kit)
    a.friends.link.parts["screen"] = lambda friend, what: _screen_part(a, friend, what)
    a.friends.link.parts["music"] = lambda friend, what: _music_part(a, friend, what)
    if a.calls:
        _during_a_call(a)
    return [a.tools.myscreen, a.tools.theirscreen, a.tools.ourmusic]


def forget(a):
    """What is shown or played together ends. Nothing of it is kept."""
    for part in (a.tools.myscreen, a.tools.theirscreen, a.tools.ourmusic):
        if part:
            part.stop()


ROUTES[:0] = EARLY
