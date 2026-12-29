"""Reads with you: is this a scam, filling in forms, long pages and videos, letters from offices, and quizzes.

What there is to look at is the page in front on this computer, what somebody holds up to the camera, or what was put on my page. What each part can do
is in `scam`, `forms`, `gist`, `office` and `quiz`; here is what can be said for it.
"""

import re
import time

from . import CheddarError, atdesk, greek, scam, steps, structured, text, tools
from .athome import held_up
from .commands import NO_CAMERA, ROUTES, normalise
from .forms import Forms
from .gist import Gist
from .infront import CONSENT, InFront
from .office import Office
from .owned import faceless
from .quiz import WAITING, Quiz
from .tools import Shelf

EARLY, early = tools.sentences()
MODE = "I can't do that in this mode."
READ = 60       # letters of a window that are enough to do without a picture


def add(a, kit):
    front = InFront(a.store, steps.private(a.screens))
    a.tools.infront, a.tools.scam = front, Scams(a, front)
    a.tools.gist, a.tools.office = Gist(a.store, a.brain, front), Office(a.papers, a.brain, a.agenda) if a.papers else None
    a.tools.forms = Forms(a.store, a.brain, front, kit.announce)
    a.tools.quiz = Quiz(Shelf(a.store, "cards"), a.brain, kit.announce, lambda: not kit.quiet() and not kit.playing())
    return [a.tools.forms, a.tools.quiz]


def forget(a):
    """The cards are on a shelf, and letters are papers. The rest is here."""
    if a.tools.forms:
        a.tools.forms.details.forget()
        a.tools.forms.last = a.tools.gist.last = a.tools.scam.last = a.tools.quiz.now = a.tools.quiz.last = None
    if a.tools.office:
        a.tools.office.last = None


class Scams:
    """`last`: what was looked at last, for my page. Only in memory."""

    def __init__(self, a, front):
        self.a, self.front, self.last = a, front, None

    def _done(self, found):
        self.last = found
        return found

    def of(self, words="", pictures=()):
        """Something that was pasted, or photos."""
        if self.a.store.ghost:
            raise CheddarError("Ghost mode is on, so I don't look at that.")
        if pictures and not words:      # my own look at it finds the plain signs, also without Claude
            words = max((self.a.papers.read(p) for p in pictures), key=len, default="") if self.a.papers else ""
            if len(words) < 20 and not (self.a.brain and self.a.brain.available):
                raise CheddarError("I can't read that. Take the photo closer, or paste the words.")
        try:
            pictures = [faceless(self.a.house, p) for p in pictures] if self.a.brain and self.a.brain.available else []
        except CheddarError:
            pictures = []       # then Claude only gets the words that I read on it
            if not words.strip():
                raise
        alone = re.fullmatch(r"\S+\.\S+", words.strip())
        return self._done(scam.check(self.a.brain, "" if alone else words, pictures, words.strip() if alone else ""))

    def in_front(self, window, picture_too):
        private, words, address = self.front.private(window.program, window.title), self.front.words(window), ""
        if steps.web(window) and window.program:
            try:
                address = self.front.address(window)
            except CheddarError:
                pass            # a window without an address, such as an app that is a web page inside
        pictures = [self.front.picture(window)[0]] if len(words) < READ and picture_too and not private else []
        if not words and not address and not pictures:
            raise CheddarError("I can't read that window. Paste the message on my Tools page.")
        return self._done(scam.check(self.a.brain, words, pictures, address, window.title, private))


def _part(self, name):
    part = getattr(self.tools, name)
    if part is None:
        raise CheddarError(MODE)
    return part


def _pictures_agreed(self, then):
    """`then(True)` if pictures of a window may go to Claude. The answer counts for pointing at the screen too."""
    agreed = self.store.get_state("pointing")
    if agreed is not None or not (self.brain and self.brain.send_pictures and self.brain.available):
        return then(bool(agreed))

    def answer(yes):
        self.store.set_state("pointing", yes)
        return then(yes)
    return atdesk.ask(self, CONSENT, lambda: answer(True), lambda: answer(False))


# -- is this a scam? ------------------------------------------------------------------------------------------------------------------


_THIS = r"(?:this|that|it|the)"
_SHOP = r"(?:(?:web ?)?(?:site|page|shop|store)|online (?:shop|store)|window|e-?mail|mail|message|text(?: message)?|sms|offer|sender|link|seller|ad|one)"
_PAPER = r"(?:letter|paper|bill|invoice|flyer|leaflet|note|document|card)"
_FAKE = r"(?:a |an )?(?:scam|scams|fraud|phishing|fake|spam|trick|rip-?off|con)"
_REAL = r"(?:real|genuine|legit|legitimate|trustworthy|authentic|safe|for real|to be trusted)"


@early(rf"(?:is|could|might|isn't) (?:{_THIS}|(?:this|that|the) (?:{_SHOP}|(?P<paper>{_PAPER})))(?: be)?(?: possibly| maybe| really)? {_FAKE}(?: or (?:not|real|legit|genuine))?",
       rf"is (?:this|that|the) (?:{_SHOP}|(?P<paper>{_PAPER})) (?:here )?(?:really )?{_REAL}(?: or (?:{_FAKE}|not))?", rf"is (?:this|that|it) {_REAL} or {_FAKE}",
       rf"(?:can|should|do|could) (?:i|we|you) (?:really )?trust (?:this|that|the|it)(?: (?:{_SHOP}|(?P<paper>{_PAPER})))?(?: here)?",
       rf"(?:check|look) (?:if|whether) (?:this|that|it)(?: (?:{_SHOP}|(?P<paper>{_PAPER})))? is {_FAKE}(?: or not)?", rf"does (?:this|that|it)(?: (?:{_SHOP}|(?P<paper>{_PAPER})))? (?:look|seem) (?:like )?(?:{_FAKE}|legit|fishy|suspicious|dodgy)(?: to you)?",
       r"(?:am i being|is (?:someone|somebody) (?:trying to )?)(?: )?(?:scammed|scamming me|scam me)(?: here)?")
def _scam(self, voice, paper=None):
    scams = _part(self, "scam")
    window = None if paper else scams.front.window()
    if window:
        self._need_owner(voice, "look at your screen")
        if self.store.ghost:
            return "Ghost mode is on, so I don't look at your screen."
        if not scams.front.private(window.program, window.title) and not steps.web(window):       # most likely it takes a picture
            return _pictures_agreed(self, lambda yes: scams.in_front(window, yes).say)
        return scams.in_front(window, bool(self.store.get_state("pointing"))).say
    frames = held_up(self)
    if not frames:
        self.show("tools#scam")
        return "Paste it on the page I opened, or add a photo of it."
    return scams.of(pictures=frames).say


# -- forms -------------------------------------------------------------------------------------------------------------------------------


_ONLY = {"address": ("street", "number", "both", "postcode", "city", "region", "country"), "name": ("first", "last", "full"), "e-mail": ("email",), "email": ("email",), "mail": ("email",), "phone": ("phone", "mobile"),
         "phone number": ("phone", "mobile"), "mobile": ("phone", "mobile"), "birthday": ("birthday",), "date of birth": ("birthday",), "tax number": ("tax",), "afm": ("tax",), "postcode": ("postcode",), "zip code": ("postcode",), "city": ("city",)}
_WHICH = "|".join(sorted(map(re.escape, _ONLY), key=len, reverse=True))


@early(r"(?:fill|complete)(?: (?:in|out))? (?:this|that|the|my)(?: \w+)? form(?: (?:in|out))?(?: for me| with my (?:details|data|information))?", r"(?:fill|complete) (?:this|it) (?:in|out)(?: for me)?",
       r"(?:fill|put|enter|type)(?: in)? my (?:details|data|information)(?: (?:in|here|there|for me))*",
       rf"(?:fill in|fill out|put in|enter|type in) my (?P<only>(?:{_WHICH})(?:(?:,? and|,)(?: my)? (?:{_WHICH}))*)(?: (?:in|here|there|on this (?:page|form|site)|in this form|for me))*")
def _fill(self, voice, only=None):
    forms = _part(self, "forms")
    self._need_owner(voice, "fill in forms")
    wanted = re.findall(rf"\b(?:{_WHICH})\b", only) if only else []
    forms.begin(tuple(key for name in wanted for key in _ONLY[name]))
    return "Okay."


@early(r"(?:stop|wait|cancel|enough)(?: (?:it|that|typing|filling(?: (?:it|this|the form|that))?(?: in| out)?))?")
def _stop_filling(self, voice):
    return "Okay." if self.tools.forms and self.tools.forms.stop() else None


# -- pages and videos ------------------------------------------------------------------------------------------------------------------------


_FILM = r"(?:video|clip|film|vlog|podcast|lecture|talk|tutorial)"
_TEXT = r"(?:page|web ?page|article|site|web ?site|post|thread|story|text|tab)"


@early(rf"what (?:does|did|do) (?:this|that|the) (?:youtube )?(?:(?P<film>{_FILM})|{_TEXT}) say", rf"what (?:is|'s) (?:this|that|the) (?:youtube )?(?:(?P<film>{_FILM})|{_TEXT}) about",
       rf"(?:please )?watch (?:this|that|the) (?:youtube )?(?P<film>{_FILM})(?: for me)?(?: and tell me what (?:it says|it is about|he says|she says|they say))?",
       rf"(?:please )?(?:sum up|summari[sz]e|recap|give me (?:a|the) (?:summary|gist|short version) of|read|skim) (?:this|that|the) (?:whole |entire |long )?(?:youtube )?(?:(?P<film>{_FILM})|{_TEXT})(?: for me)?(?: and tell me what it says)?",
       r"(?:sum|summari[sz]e) (?:this|it)(?: up)?(?: for me)?", rf"(?:sum) (?:this|that|the) (?:(?P<film>{_FILM})|{_TEXT}) up(?: for me)?")
def _sum_up(self, voice, film=None):
    gist = _part(self, "gist")
    self._need_owner(voice, "read what is on your screen")
    return gist.here(bool(film))


@early(r"(?:and )?(?:where|when|at (?:what|which) (?:minute|point|time)|which minute) (?:does|do|did) (?:he|she|they|it|the (?:video|guy|man|woman|person|speaker)) (?:talk|speak|say|mention|explain|show|discuss)(?: something)?(?: about)? ?(?P<what>.*)",
       r"what (?:does|did|do) (?:he|she|it|the (?:video|page|article)) say (?:about|on) (?P<what>.+)", r"(?:does|do|did) (?:he|she|they|the (?:video|page|article)) (?:talk about|mention|say anything about|say something about) (?P<what>.+)")
def _where_in_it(self, voice, what):
    if not self.tools.gist or not self.tools.gist.fresh or not what.strip():
        return None
    self._need_owner(voice, "read what is on your screen")
    return self.tools.gist.ask(self._said.strip())


@early(r"(?:open|play|start|show|jump to|go to)(?: me)? (?:it |the video |that )?(?:there|at that (?:point|minute|time|place|part|second)|that part|from there)(?: for me)?", r"jump there")
def _open_there(self, voice):
    link = self.tools.gist and self.tools.gist.fresh and self.tools.gist.there()
    if not link:
        return None
    self._need_owner(voice, "open things")
    if not self.hands:
        raise CheddarError(MODE)
    self.hands.computer.visit(link)
    return "Okay."


# -- letters from offices --------------------------------------------------------------------------------------------------------------------------


def without_faces(a, frames):
    """For photos of a letter, which can show who holds it. If I can't look for faces, they may only stay on this computer."""
    try:
        return [faceless(a.house, f) for f in frames]
    except CheddarError:
        if a.brain and a.brain.available:
            raise
        return frames


_LETTER = r"(?:letter|bill|invoice|notice|paper|document|form letter|reminder|fine)"


@early(rf"(?:explain|help me (?:understand|with)|tell me about) (?:this|that) {_LETTER}(?: (?:to|for) me)?", rf"what (?:does|do|did) (?:this|that) {_LETTER} (?:say|want|mean|ask)(?: (?:from|of|for) me| for)?",
       r"what do they want(?: (?:from|of) me)?(?: (?:here|now|in this letter|with this(?: letter)?))?", rf"what (?:do|does) (?:the )?(?:tax office|bank|state|town|city|company|office|they) want (?:from me )?(?:in|with) this(?: {_LETTER})?",
       rf"(?:i got|i have|here is|this is) (?:a|this) {_LETTER}(?: from [\w ]{{2,30}})?,? (?:what (?:does it|do they) (?:say|want|mean)|explain it)(?: from me| to me)?", rf"what is this {_LETTER}(?: about| for)?")
def _explain_letter(self, voice):
    office = _part(self, "office")
    self._need_owner(voice, "read letters")
    frames = held_up(self)
    if not frames:
        self.show("tools#letters")
        return NO_CAMERA if self._can_look() else "Take a photo of it on the page I opened."
    found = office.explain(without_faces(self, frames))
    question = office.question(found)
    if not question:
        return office.spoken(found)
    return atdesk.ask(self, f"{office.spoken(found)} {question}", lambda: office.keep(found))


@early(r"(?:what|which) (?P<kind>letters|bills|papers|invoices) (?:are|is|do i (?:still )?have)(?: still| to)* (?:open|unpaid|left|to (?:pay|answer|do)|unanswered)(?: still)?",
       r"(?:do i have|are there)(?: any)? (?:open|unpaid|unanswered) (?P<kind>letters|bills|papers|invoices)(?: left)?", r"(?:show me |what are )?(?:my |the )?(?:open|unpaid) (?P<kind>letters|bills|papers|invoices)", claude=True)
def _open_letters(self, voice, kind):
    office = _part(self, "office")
    self._known_voice(voice, "read out papers")
    return office.open_in_words(("bill", "receipt") if kind in ("bills", "invoices") else ())


@early(r"(?:i|we)(?:'ve| have)?(?: just| already)? paid (?:the |my |our |that |this )?(?:(?P<name>.+?) )?(?P<kind>bill|invoice|fine|rent bill)(?: (?:from|of|for) (?:the |my )?(?P<whose>.+?))?(?: (?:today|yesterday|already|now|just now))?",
       r"(?:the |my )(?P<name>.+? )?(?P<kind>bill|invoice|fine|letter) (?:is|was|has been) (?:paid|done|settled|answered)(?: (?:already|now))?", r"(?:i|we)(?:'ve| have)?(?: just| already)? (?:answered|replied to|dealt with|settled) (?:the |my |that )(?P<name>.+? )?(?P<kind>letter|bill|notice)(?: from (?:the )?(?P<whose>.+))?")
def _paid(self, voice, kind, name=None, whose=None):
    office = self.tools.office
    if not office or self.store.ghost:
        return None
    words = " ".join(x.strip() for x in (name, whose) if x)
    if not words and not office.papers.open():
        return None
    self._may_change(voice)
    return office.paid(words, () if words or kind == "letter" else ("bill", "receipt"))


# -- quizzes ------------------------------------------------------------------------------------------------------------------------------------------------


_QUIZ = r"(?:a |some |me (?:a |some )?)?(?:quiz|quizzes|flash ?cards|question cards|cards|questions)"
_STOP = re.compile(r"(?:okay |please )?(?:stop|enough|quit|end|cancel|finish|no more)(?: (?:it|this|that|now|the quiz|quiz|with the quiz|quizzing(?: me)?|asking(?: me)?|questions|the questions|please))*|that is (?:enough|it)(?: for (?:now|today))?|i(?:'m| am) done|i do not want (?:to|any ?more)(?: any ?more)?")
_SKIP = re.compile(r"(?:skip(?: (?:it|this|that|this one|that one|the question))?|next(?: (?:one|question))?|pass)")
_AGAIN = re.compile(r"(?:repeat(?: (?:it|that|the question|please))*|(?:say (?:it|that) )?again(?: please)?|what was the question(?: again)?|say that again|(?:what|sorry|pardon)(?: please)?|can you repeat (?:it|that|the question))")
_UNKNOWN = re.compile(r"(?:i (?:do not|don ?t|dont) know(?: (?:it|that|this one|the answer))?|(?:i have )?no (?:idea|clue)|dunno|(?:i )?give up|tell me(?: the answer)?|i forgot(?: it)?|i can ?(?:not|t) remember(?: it)?)")
# The words of a quiz in Greek, which `greek` doesn't know by itself.
_GREEK = {"σταματα(?: (?:το κουιζ|τις ερωτησεις|τωρα))?|σταματησε|τελος|φτανει|αρκετα": "stop", "(?:η )?επομενη(?: ερωτηση)?|παρακατω|παμε παρακατω|πασο|προσπερασε(?: την| το)?": "skip",
          "ξανα|επαναλαβε(?: το| την| την ερωτηση)?|πες (?:το |την )?ξανα|ποια ηταν η ερωτηση|τι ειπες": "repeat", "δεν (?:το )?(?:ξερω|θυμαμαι|γνωριζω)|(?:δεν εχω )?ιδεα|πες μου(?: την απαντηση)?|παραδινομαι": "no idea",
          "(?:μα )?(?:ειχα δικιο|σωστα το ειπα|αυτο ειπα|το ειπα σωστα)": "i was right"}
_COUNTS = re.compile(r"(?:(?:but |no,? )?i was right|that was right|i said that|(?:but )?that is what i said|that counts|count (?:it|that)|i meant that)")
_QUESTION = re.compile(r"(?:what|what's|where|who|when|how|why|which|is|are|do|does|did|can|will) ")
_COMMAND = re.compile(r"(?:turn|switch|open|close|play|pause|resume|set|show|remind|call|volume|mute|unmute|add|put|start|stop|remember|forget|write|type|send|lock|shut|dim|louder|quieter|good night|take|make|look|find|search|read|wake|cancel|"
                      r"lights?|ghost|snooze|louder|yes|no)\b")


def _asked(self, words):
    """Say the question and listen for the answer. Everything else that is said still does what it always does."""
    def open_still():       # a yes or no that was about something else
        self.pending = question[0], time.time() + WAITING, question[2]
        return None
    reply = atdesk.ask(self, words, open_still, open_still, WAITING, lambda said: _answered(self, said))
    question = self.pending
    return reply


def _answered(self, said):
    """The reply to what was said while a question is open, or None if it's something else."""
    quiz = self.tools.quiz
    if not quiz.now or self.hands and self.hands.counting or self.routines and self.routines.ringing:
        return None             # "stop" is about the alarm or the shutdown
    meant = greek.is_greek(said) and greek.to_english(said, None, ()) or said
    t = normalise(meant)
    heard = text.bare(said)
    t = next((word for pattern, word in _GREEK.items() if re.fullmatch(pattern, heard)), t)
    if _STOP.fullmatch(t):
        return quiz.end()
    if _AGAIN.fullmatch(t):
        return _asked(self, quiz.question)
    if _SKIP.fullmatch(t):
        words = quiz.skip()
    elif _UNKNOWN.fullmatch(heard) or t == "no idea":
        words = quiz.unknown()
    elif _COUNTS.fullmatch(t):
        words = quiz.was_right()
    else:
        other = _QUESTION.match(t) or _COMMAND.match(t) and self.means_something(meant)
        words = quiz.answer(said) if not other or quiz.knows(said) else None
    if words is None:           # it goes on to whatever it is, and the question stays open
        self.pending = self.pending[0], time.time() + WAITING, self.pending[2]
        return None
    return _asked(self, words) if quiz.now else words


def _begin(self, quiz, deck=None):
    words = quiz.begin(deck)
    # A question in English isn't to be translated, since what it asks may be the English word.
    return _asked(self, f"Η πρώτη ερώτηση: {words}" if self.store.get_state("language", "en") == "el" and not greek.is_greek(words) else words)


@early(rf"(?:make|create|write|give me|prepare) {_QUIZ} (?:from|out of|about|on|with|of) (?:this|that|the|my)(?: (?P<what>page|web ?page|article|site|text|tab|book(?: page)?|photo|picture|paper|sheet|notes|words))?(?: in front(?: of me)?| here)?",
       r"(?:teach|help) me (?:to )?(?:learn |with )?(?:this|these|the|those) (?P<what>words|page|text|vocabulary|article|book(?: page)?|notes)", r"quiz me (?:on|about|from|with) (?:this|that|my|these)(?: (?P<what>page|web ?page|article|site|text|book(?: page)?|photo|paper|notes|words))?")
def _make_cards(self, voice, what=None):
    quiz = _part(self, "quiz")
    self._may_change(voice)
    wish = "words" if what in ("words", "vocabulary") else ""
    if what == "notes":
        words = "\n".join(r["words"] for r in self.desk.notes()) if self.desk else ""
        if not words:
            return "You have no notes."
        self._known_voice(voice, "read out notes")
        return _made(quiz.create(words, wish=wish))
    window = None if re.match(r"book|photo|picture|paper|sheet", what or "") else self.tools.infront.window()
    if window and steps.web(window):
        self._need_owner(voice, "read what is on your screen")
        structured.need(self.brain)
        page = self.tools.infront.page("read pages")
        if self.tools.infront.private(page.program, page.title):
            raise CheddarError("That page looks private, so I don't read it.")
        words = self.tools.infront.words(page)
        if len(words) < READ:
            raise CheddarError("I can't read that page. Paste its words on my Tools page.")
        return _made(quiz.create(words, wish=wish))
    frames = held_up(self)
    if not frames:
        self.show("tools#quiz")
        return "Paste the words on the page I opened, or add a photo."
    structured.need(self.brain)
    return _made(quiz.create(pictures=[faceless(self.house, f) for f in frames], wish=wish))


def _made(made):
    return f"I made {text.pluralize(made[1], 'card')} about {made[0]}."


@early(rf"(?:make|create|write|give me|prepare) {_QUIZ} (?:about|on) (?P<about>.+)")
def _make_about(self, voice, about):
    quiz = _part(self, "quiz")
    self._may_change(voice)
    return _made(quiz.create(about=atdesk.as_said(self, about)))


@early(r"(?:please )?(?:quiz|test) me(?: (?:about|on|in) (?P<name>.+?))?(?: (?:again|now|please))?", r"(?:let(?:'s| us) (?:do|play|start) |start |i want |ask me )(?:a |the |my )?(?:quiz|flash ?cards|cards)(?: (?:about|on) (?P<name>.+))?",
       r"(?:let(?:'s| us) )?(?:repeat|practi[sc]e|go (?:through|over)) (?:my |the |some )?(?:flash ?)?cards(?: (?:about|on) (?P<name>.+))?", claude=True)
def _quiz(self, voice, name=None):
    quiz = _part(self, "quiz")
    if not name:
        return _begin(self, quiz)
    deck = quiz.called(name)
    if deck:
        return _begin(self, quiz, deck)
    if not (self.brain and self.brain.available):
        return f"I have no cards about {name}."
    about = atdesk.as_said(self, name)

    def make():
        self._may_change(voice)
        title, _ = quiz.create(about=about)
        return _begin(self, quiz, title)
    return atdesk.ask(self, f"I have no cards about {about} yet. Shall I make some?", make)


@early(r"(?:go on|continue|carry on)(?: with)? (?:the )?quiz")
def _go_on(self, voice):
    quiz = _part(self, "quiz")
    return _asked(self, quiz.question) if quiz.now else _begin(self, quiz)


@early(r"(?:stop|end|quit|cancel) (?:the |this )?quiz(?:zing)?(?: me)?")
def _stop_quiz(self, voice):
    return self.tools.quiz.end() if self.tools.quiz else None


@early(r"how many (?:flash ?)?cards (?:do i have|are there|are due)(?: to (?:repeat|learn))?(?: today)?", r"(?:do i have|are there)(?: any)? (?:flash ?)?cards to (?:repeat|learn)(?: today)?", claude=True)
def _how_many_cards(self, voice):
    n = len(_part(self, "quiz").due())
    return f"You have {text.pluralize(n, 'card')} to repeat." if n else "No cards to repeat today."


@early(r"(?P<way>tell|remind|don't tell|don't remind|do not tell|do not remind|stop telling|stop reminding) me (?:when (?:i have|there are) cards to repeat|(?:to repeat|about|of) (?:my |the )?(?:flash ?)?cards)(?: every day| any ?more)?",
       r"when (?:i have|there are) cards to repeat(?: every day)?")
def _remind_cards(self, voice, way="tell"):
    self._may_change(voice)
    _part(self, "quiz")
    self.store.set_state("cards reminder", way in ("tell", "remind"))
    return "Okay, once a day." if way in ("tell", "remind") else "Okay."


ROUTES[:0] = EARLY
