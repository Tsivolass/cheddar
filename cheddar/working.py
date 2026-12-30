"""The computer at work: meeting mode, a look over a text before it's sent, what needs you in the inbox, and leaked passwords."""

from . import CheddarError, atdesk, inbox, leaked, pc, proofread, text
from .commands import ROUTES, Reply
from .meeting import Meeting
from .tools import sentences

EARLY, early = sentences()

_MEETING = r"(?:the |my |this |a )?meeting"
_MAIL = r"(?:inbox|mail|mails|e-?mail|e-?mails)"
_TEXT = r"(?:this|that|it|(?:my|the|this) (?:message|mail|e-?mail|text|reply))"


def _part(self, name):
    found = getattr(self.tools, name)
    if found is None:
        raise CheddarError("I can't do that in this mode.")
    return found


# -- meetings --------------------------------------------------------------------------------------------------------------------------------


@early(r"(?:(?:turn |switch )?on |start |enter |begin )?(?:the )?meeting mode(?: on)?", r"(?:i have|i've got) (?:a|my) meeting(?: (?:now|starting|about to start))?",
       r"(?:i'm|i am) (?:in|going into|joining|starting) (?:a|my|the) meeting(?: now)?", r"(?:my|the) meeting (?:is starting|starts now|has started)", claude=True)
def _meeting_on(self, voice):
    meeting = _part(self, "meeting")
    self._may_change(voice)
    return "Meeting mode." if meeting.begin() else "Meeting mode is on already."


@early(r"(?:turn |switch )?off (?:the )?meeting mode|(?:turn |switch )?(?:the )?meeting mode off", r"(?:end|stop|leave|exit|finish|quit) (?:the )?meeting mode",
       rf"{_MEETING}(?: is|'s| has)? (?:over|done|finished|ended)", r"(?:i'm|i am) (?:out of|done with|finished with) (?:the|my) meeting", claude=True)
def _meeting_off(self, voice):
    meeting = _part(self, "meeting")
    if not meeting.on:
        return Reply("Meeting mode isn't on.") if "mode" in self._said.lower() else None
    self._may_change(voice)
    return meeting.end()


@early(r"(?:hide|minimi[sz]e) (?P<name>.+?) (?:in|during|for) (?:my )?meetings?")
def _meeting_hide(self, voice, name):
    meeting = _part(self, "meeting")
    self._may_change(voice)
    meeting.hide_too(atdesk.as_said(self, name))
    return "Okay."


@early(r"(?:don't|do not|stop) (?:hide|hiding|minimi[sz]e|minimi[sz]ing) (?P<name>.+?) (?:in|during|for) (?:my )?meetings?")
def _meeting_show(self, voice, name):
    meeting = _part(self, "meeting")
    self._may_change(voice)
    return "Okay." if meeting.show_again(atdesk.as_said(self, name)) else "That isn't on the list."


@early(r"what (?:do you|will you|does meeting mode) (?:hide|minimi[sz]e)(?: (?:in|during|for) (?:my )?meetings?)?")
def _meeting_list(self, voice):
    meeting = _part(self, "meeting")
    self._known_voice(voice, "tell what is private")
    return f"I hide {text.join(meeting.private)}." if meeting.private else "Nothing yet. Say, for example, hide Discord in meetings."


@early(r"(?P<no>don't |do not |stop )?(?:start|starting|switch(?:ing)? on|turn(?:ing)? on) meeting mode (?:by itself|by yourself|automatically|for (?:my )?video (?:meetings|calls))")
def _meeting_by_itself(self, voice, no=None):
    _part(self, "meeting")
    self._may_change(voice)
    self.store.set_state("meeting by itself", not no)
    return "Okay, only when you say so." if no else "Okay, when a video meeting in your calendar begins."


# -- before you send -------------------------------------------------------------------------------------------------------------------------


@early(rf"(?:check|proofread|look over|read over|look at) {_TEXT}(?: over| through)? before (?:i send(?: (?:it|this|that))?|sending(?: it)?|it goes)",
       r"(?:is|are) (?:this|it|that|my (?:message|mail|e-?mail|reply)) (?:okay|ok|good|fine|alright|all right|ready) to (?:be sent|send)", r"proofread (?:this|that|my (?:message|mail|e-?mail|text|reply))")
def _check_text(self, voice):
    reader = _part(self, "proofread")
    self._known_voice(voice, "read your text")
    return Reply(proofread.spoken(reader.check()), private=True)


@early(r"fix (?:it|that|them|the mistakes|the text|my (?:text|message|mail|e-?mail))")
def _fix_text(self, voice):
    reader = self.tools.proofread
    last = reader and reader.recent()
    if not last:
        return None
    self._need_owner(voice, "type")
    if not last["corrected"]:
        return Reply("I have nothing to change in it.")
    if not last["window"]:
        return Reply("It's on my Tools page, with a Copy button.")

    def yes():
        reader.fix()
        return Reply("Done.")
    self.tools.show("tools#proofread")
    return atdesk.ask(self, "The new text is on the screen. Shall I put it in?", yes, "Okay, I left it.", 120)


# -- the inbox -------------------------------------------------------------------------------------------------------------------------------
# Not for Claude to use (no claude=True): what it says has words of strangers in it, and Claude can do things.


def _set_up_mail(self):
    mail = _part(self, "inbox")
    if mail.account:
        return None
    self.tools.show("tools#inbox")
    return Reply("Connect your mail on my Tools page first.")


@early(rf"(?:what|who) (?:needs|wants|is waiting for) me (?:in|from) (?:my |the )?{_MAIL}", rf"what (?:needs|wants) (?:me|my attention) in (?:my |the )?{_MAIL}",
       rf"(?:is there )?(?:anything|something|what is|what's) (?:important|urgent|new) (?:in|on) (?:my |the )?{_MAIL}",
       rf"(?:read|check|go through|sum up|summari[sz]e)(?: me)? (?:my |the )(?:important |new |unread )?{_MAIL}", rf"do i have (?:any )?(?:important|new|unread) {_MAIL}",
       r"(?:my )?inbox in a minute")
def _inbox(self, voice):
    if self.tools.inbox is None:
        return None
    self._known_voice(voice, "read your mail")
    if none := _set_up_mail(self):
        return none
    return Reply(inbox.in_words(self.tools.inbox.look()), private=True)


@early(r"(?:draft|prepare)(?: me)? (?:an? |the )?(?:answer|reply|response) (?:to|for) (?P<who>.+?)")
def _draft(self, voice, who):
    if self.tools.inbox is None:
        return None
    self._known_voice(voice, "read your mail")
    if none := _set_up_mail(self):
        return none
    self.tools.inbox.answer_to(atdesk.as_said(self, who))
    self.tools.show("tools#inbox")
    return Reply("It's on the screen.")


# -- leaked passwords ------------------------------------------------------------------------------------------------------------------------


def _open_password(self, words):
    self.tools.show("tools#password")
    return Reply(words, private=True)


@early(*leaked.SAID)
def _password_said(self, voice, **said):
    if leaked.hidden(self._said) == self._said:
        return _password(self, voice)
    return _open_password(self, "Don't say passwords out loud. Type it on my page.")


@early(r"(?:has|have|is|was|were) (?:my |any of my |one of my )?pass ?words? (?:been )?(?:ever )?(?:leaked|hacked|pwned|breached|compromised|stolen|exposed|safe|secure)(?: online| anywhere)?",
       r"(?:check|test) (?:my |a )?pass ?words?(?: for leaks)?", r"(?:check )?if my pass ?word (?:was|is|has been) (?:leaked|pwned|stolen)", claude=True)
def _password(self, voice):
    return _open_password(self, "Type it on my page. It stays in your browser.")


# -- together ----------------------------------------------------------------------------------------------------------------------------------


def add(a, kit):
    a.tools.show = kit.show

    def tell(words):
        kit.announce(words, quiet=kit.quiet())
    computer = a.hands.computer if a.hands else pc.Computer()
    meeting = a.tools.meeting = Meeting(a.store, computer, tell, kit.note, lambda: a.agenda)
    a.tools.proofread = proofread.Proofreader(a.store, a.brain)
    a.tools.inbox = inbox.Inbox(a.store, a.brain)
    a.on_forget.append(a.tools.proofread.forget)
    if a.calls:     # a friend who calls doesn't ring into the meeting. It's still written, and on the phone
        from .calls import RING
        chime = a.calls.chime
        a.calls.chime = lambda notes: None if notes is RING and meeting.on else chime(notes)
    return [meeting]


def forget(a):
    if a.tools.meeting:
        a.tools.meeting.forget()
        a.tools.inbox.forget()
        a.tools.proofread.forget()


ROUTES[:0] = EARLY
