"""Finds files by what is in them, pictures by how they look, and what was copied earlier."""

import re
from datetime import datetime
from pathlib import Path

from . import CheddarError, atdesk, greek, pc, text, tools, when
from .commands import ROUTES, Reply
from .copied import Copied, shown
from .files import DOWNLOAD, Files
from .index import SURE, Index

EARLY, early = tools.sentences()


# -- what was copied ---------------------------------------------------------------------------------------------------

KIND = r"(?P<kind>link|web address|e-?mail address|address|phone number|number|file|text|words|thing)"


def _copied_how(n):
    """"... from yesterday about the printer". The names have a number, since one pattern can have both ways of saying it."""
    return rf"(?: (?:from |on )?(?P<when{n}>{when.PAST}))?(?: (?:about|with|for|from|of) (?P<about{n}>.+?))?"


IT = rf"(?:(?:the|that) {KIND} (?:that )?i(?: have|'ve)? copied{_copied_how('')}|(?:what|the (?:one|stuff)) i(?: have|'ve)? copied{_copied_how(2)})(?: again)?"
_KINDS = {"link": "link", "web address": "link", "e-mail address": "mail", "email address": "mail", "address": "address", "phone number": "number", "number": "number", "file": "files"}
_NO = {"link": "a link", "mail": "a mail address", "address": "an address", "number": "a number", "files": "a file", "": "anything"}


def _copied(self):
    if self.tools.copied is None:
        raise CheddarError("I can't do that in this mode.")
    return self.tools.copied


def _keeping(self, voice):
    """The history, once somebody allowed it; until then, a question."""
    copied = _copied(self)
    self._need_owner(voice, "use what you copied")
    if copied.on:
        return copied, None

    def yes():
        copied.switch(True)
        return "Okay. I keep it for three days, only on this computer."
    return copied, atdesk.ask(self, "I'm not keeping what you copy. Shall I start?", yes)


def _which(copied, kind=None, when_=None, about=None):
    """The row that is meant, or a sentence that says there is none."""
    kind, start, end, said = _KINDS.get(kind, ""), 0.0, None, ""
    if when_:
        first, last, said = when.past(when_)
        start, end = first.timestamp(), last.timestamp()
    rows = copied.rows(about or "", kind, start, end)
    if rows:
        return rows[0]
    if about:
        return "I didn't keep anything like that."
    return f"I don't have {_NO[kind]} that you copied{' ' + said if said else ''}."


def _earlier(copied):
    """The one before the one that was talked about, or before the newest."""
    newest = copied.rows()
    row = copied.before(copied.last or newest[0]["id"]) if newest else None
    return row or "There is nothing before that."


def _use(self, voice, verb, find):
    copied, question = _keeping(self, voice)
    if question:
        return question
    row = find(copied)
    if isinstance(row, str):
        return Reply(row)
    if verb == "paste":
        copied.paste(row)
        return Reply(f"Pasted {shown(row, 40)}.", private=True)
    if verb == "copy":
        copied.copy(row)
        return Reply(f"Copied {shown(row, 40)}, ready to paste.", private=True)
    copied.last = row["id"]
    said = text.capitalize(shown(row))
    return Reply(said if said.endswith((".", "!", "?", "...")) else said + ".", private=True)


@early(r"(?P<verb>paste|copy) (?:me )?(?:(?:what|the (?:one|thing)) i(?: have|'ve)? copied )?before (?:that|this)(?: one)?")
def _before_again(self, voice, verb):
    return _use(self, voice, verb, _earlier)


@early(r"(?:what|which (?:one|thing)) (?:did i|have i|had i) (?:copy|copied) before (?:that|this)(?: one)?", r"what was (?:the one |what )?i copied before (?:that|this)(?: one)?")
def _before_that(self, voice):
    return _use(self, voice, "say", _earlier)


@early(rf"(?P<verb>paste|copy|get)(?: me)? {IT}")
def _again(self, voice, verb, kind=None, when=None, when2=None, about=None, about2=None):
    return _use(self, voice, "copy" if verb == "get" else verb, lambda c: _which(c, kind, when or when2, about or about2))


@early(rf"what (?:is|was) {IT}", rf"(?:find|read me|tell me) {IT}", rf"what (?:did i|have i) (?:just |last )?(?:copy|copied){_copied_how('')}",
       rf"(?:what|which) {KIND} (?:did i|have i) (?:copy|copied){_copied_how('')}")
def _what_copied(self, voice, kind=None, when=None, when2=None, about=None, about2=None):
    return _use(self, voice, "say", lambda c: _which(c, kind, when or when2, about or about2))


@early(r"(?:show|open)(?: me)? (?:what i(?: have|'ve)? copied|(?:the |my )?(?:copy|clipboard) history|the things i(?: have|'ve)? copied)")
def _copy_page(self, voice):
    self._need_owner(voice, "show what you copied")
    self.tools.show("/tools#copied")
    return Reply("It's on my Tools page.")


@early(r"(?P<on>keep|remember|save) (?:what|everything|the things) (?:that )?i copy(?: and paste)?", r"(?:(?:turn|switch) (?P<on>on)|(?P<on2>start)) (?:the |my )?(?:copy|clipboard) history",
       r"(?:turn|switch) (?:the |my )?(?:copy|clipboard) history (?P<on>on|off)", r"(?:turn|switch) (?P<off>off) (?:the |my )?(?:copy|clipboard) history",
       r"(?P<off>stop keeping|don't keep|stop remembering|don't remember|stop saving|don't save) (?:what|everything|the things) i copy", r"(?P<off>stop) (?:the |my )?(?:copy|clipboard) history")
def _copy_switch(self, voice, on=None, on2=None, off=None):
    on = bool(on and on != "off" or on2)
    copied = _copied(self)
    self._need_owner(voice, "change that")
    copied.switch(on)
    return Reply("Okay. I keep it for three days, only on this computer." if on else "Okay, and I deleted what I had.")


@early(r"(?:forget|delete|clear|erase|wipe) (?:all |everything )?(?:of )?(?:what|that|the things) i(?: have|'ve)? copied", r"(?:forget|delete|clear|erase|wipe) everything i(?: have|'ve)? copied",
       r"(?:delete|clear|erase|wipe|empty) (?:the |my )?(?:copy|clipboard) history")
def _copy_forget(self, voice):
    copied = _copied(self)
    self._need_owner(voice, "delete that")
    copied.remove()
    return Reply("Okay, it's deleted.")


# -- files, by what is in them --------------------------------------------------------------------------------------------

_FIND = r"(?:find|search for|look for|get me|where is|where are|where did i (?:put|save|leave))"
_SHOW = rf"(?:{_FIND}|show me|do i have)"
_THE = r"(?:(?:the|my|our|that|this|those|a|an|some|any|all(?: the| my)?) )"
_DOC = r"(?P<noun>(?:word |excel |pdf |text )?(?:pdf|document|file|spreadsheet|presentation|powerpoint)s?)"
_PHOTO = r"(?:photo|picture|screenshot)s?"
_ABOUT = r"(?:about|with|on|of|for|regarding|concerning|mentioning|that (?:says|mentions|is about|talks about)|which (?:says|mentions|is about)|where it says|saying)"
_MONTHS = "january february march april may june july august september october november december".split()
_TIME = (rf"(?:(?: from| in| taken(?: in| on)?)? (?P<time>(?:last|this) (?:summer|winter|spring|autumn|fall|year|month|week)|yesterday|today|(?:19|20)\d\d|"
         rf"(?:{'|'.join(_MONTHS)})(?: (?:19|20)\d\d)?))")
_TYPES = {"pdf": ("pdf",), "word": ("docx", "odt", "rtf"), "excel": ("xlsx", "ods", "csv"), "spreadsheet": ("xlsx", "ods", "csv"), "presentation": ("pptx", "odp"),
          "powerpoint": ("pptx", "odp"), "text": ("txt", "md")}
_NTH = r"(?P<n>first|second|third|fourth|fifth|sixth|seventh|eighth|last)"
_NTHS = "first second third fourth fifth sixth seventh eighth".split()


def stretch(words, now):
    """(since, until) for "last summer", "in 2024", "june", "yesterday". Seconds."""
    year = now.year
    span = lambda first, last: (first.timestamp(), last.timestamp())
    if words.isdigit():
        return span(datetime(int(words), 1, 1), datetime(int(words) + 1, 1, 1))
    last, _, word = words.rpartition(" ")
    if word.isdigit():          # "june 2024"
        month = _MONTHS.index(last) + 1
        return span(datetime(int(word), month, 1), datetime(int(word) + month // 12, month % 12 + 1, 1))
    if word in _MONTHS:
        month = _MONTHS.index(word) + 1
        year -= month > now.month
        return span(datetime(year, month, 1), datetime(year + month // 12, month % 12 + 1, 1))
    season = {"spring": 3, "summer": 6, "autumn": 9, "fall": 9, "winter": 12}.get(word)
    if season:
        year -= (season > now.month) if last == "this" else (datetime(year + (season == 12), (season + 2) % 12 + 1, 1) > now)
        return span(datetime(year, season, 1), datetime(year + (season >= 10), (season + 2) % 12 + 1, 1))
    if word == "year":
        year -= last == "last"
        return span(datetime(year, 1, 1), datetime(year + 1, 1, 1))
    first, end, _ = when.past(words, now)
    return span(first, end)


def _files(self):
    if self.tools.files is None:
        raise CheddarError("I can't do that in this mode.")
    return self.tools.files


def _searching(self, voice):
    """The search, once somebody allowed it; until then, a question."""
    files = _files(self)
    self._known_voice(voice, "look in your files")
    if files.on:
        return files, None

    def yes():
        files.switch(True)
        return f"Okay. I'm downloading {DOWNLOAD}, then I read your files when you aren't busy."
    self._need_owner(voice, "start that")
    return files, atdesk.ask(self, "I'm not looking into your files yet. Shall I start?", yes)


def _spoken(found):
    """"Rental agreement, in Documents." and "A photo from 4 June, in Pictures."."""
    where = found.project if found.kind == "asset" else Path(found.path).parent.name
    name = found.name
    if found.kind == "photo" and re.fullmatch(r"(?i)(?:img|dsc|pxl|mvimg|photo|image|screenshot|wa)?[\W\d_]*(?:wa\d+)?", Path(found.path).stem):
        day = datetime.fromtimestamp(found.taken)
        name = f"A photo from {day.day} {day:%B %Y}"
    elif found.kind != "asset":
        name = text.capitalize(name)
    return f"{name}, in {where}."


def _answer(self, files, found):
    if not found:
        return Reply("I can't find it yet, I'm still reading your files." if files.busy() else "I can't find it.")
    first = found[0]
    close = [f for f in found if first.score - f.score < SURE]
    if first.kind != "asset" and (len(close) > 1 or first.kind == "photo" and len(found) > 1):
        many = len(close) if first.kind == "doc" else len(found)
        return Reply(f"I see {text.number(many)}. They're on my Tools page.")
    return Reply(_spoken(first), private=True)


def _look(self, voice, kind, about, types=(), time_=None):
    files, question = _searching(self, voice)
    if question:
        return question
    since, until = stretch(time_, datetime.now()) if time_ else (0.0, float("inf"))
    about = atdesk.as_said(self, about) if about else ""
    also = self._said if greek.is_greek(self._said) else ""
    return _answer(self, files, files.search(about, kind, types, since, until, also=also))


@early(rf"(?:{_SHOW}) {_THE}?(?:(?P<pre>(?!nail )[\w' -]+?) )??{_DOC} {_ABOUT} (?P<about>.+?){_TIME}?", rf"(?:{_FIND}|show me) {_THE}(?P<pre>(?!nail\b)[\w' -]+?) {_DOC}{_TIME}?",
       rf"(?:{_FIND}|show me) {_DOC} {_ABOUT} (?P<about>.+?){_TIME}?")
def _document(self, voice, noun, about=None, pre=None, time=None):
    words = " ".join(w for w in (pre, about) if w)
    if re.fullmatch(r"(?:last|latest|newest|recent|downloaded|same|whole|new|old)", words):
        return None         # these mean a file by its age, which others know
    types = next((t for name, t in _TYPES.items() if name in noun), ())
    return _look(self, voice, "doc", words, types, time)


@early(rf"(?:{_FIND} {_THE}|show me (?:(?:the|my|our|that|those|all(?: the| my)) ))(?:(?P<pre>[\w' -]+?) )?{_PHOTO} (?:of|with|showing|where) (?!the day$)(?P<about>.+?){_TIME}?",
       rf"{_PHOTO} (?:of|with|showing) (?P<about>.+?){_TIME}",
       rf"(?:find|search for|look for) {_PHOTO} (?:of|with|showing) (?P<about>.+?){_TIME}?", rf"(?:{_FIND}|show me) {_THE}?(?:(?P<pre>[\w' -]+?) )??{_PHOTO}{_TIME}",
       rf"(?:{_FIND}) {_THE}(?P<pre>(?!camera )[\w' -]+?) {_PHOTO}{_TIME}?")
def _photo(self, voice, pre=None, about=None, time=None):
    return _look(self, voice, "photo", " ".join(w for w in (pre, about) if w), time_=time)


# -- assets ---------------------------------------------------------------------------------------------------------------

_SURE_ASSET = r"(?P<noun>texture|sprite|prefab|asset|3d model)s?"       # these can't be anything in the room
_ASSET = r"(?P<noun>texture|sprite|prefab|asset|material|3d model|model|sound effect|sound)s?"
_IN = r"(?: (?:in|from) (?:(?:one of )?(?:my|the|our) )?(?:unity )?(?:projects?|game|games))"
_WHATS = {"texture": ("texture", "sprite"), "sprite": ("sprite",), "prefab": ("prefab",), "material": ("material",), "3d model": ("model",), "model": ("model",),
          "sound": ("sound",), "sound effect": ("sound",), "asset": ()}


@early(rf"(?:{_SHOW}) {_THE}?(?:(?P<pre>[\w' -]+?) )??{_SURE_ASSET}(?: (?:of|for|with|like) (?P<about>.+?))??{_IN}?",
       rf"(?:{_SHOW}) {_THE}?(?:(?P<pre>[\w' -]+?) )??{_ASSET}(?: (?:of|for|with|like) (?P<about>.+?))??{_IN}",
       rf"(?:which|what) (?:(?:of (?:my|the) )?(?:unity )?projects?|game) (?:has|have|contains|uses|is using) {_THE}?(?:(?P<pre>[\w' -]+?) )??{_ASSET}(?: (?:of|for|with|like) (?P<about>.+?))?",
       rf"(?:which|what) (?:(?:of (?:my|the) )?(?:unity )?project|game) is {_THE}(?:(?P<pre>[\w' -]+?) )?{_ASSET}(?: (?:of|for|with|like) (?P<about>.+?))? in")
def _asset(self, voice, noun, pre=None, about=None):
    return _look(self, voice, "asset", " ".join(w for w in (pre, about) if w), _WHATS[noun])


# -- what was found -------------------------------------------------------------------------------------------------------


def _meant(self, n):
    """The one of what was just found that "it" or "the second one" means, or None if nothing was."""
    files = self.tools.files
    found = files.recent() if files else []
    if not found:
        return None
    at = files.chosen if not n else len(found) - 1 if n == "last" else _NTHS.index(n)
    return found[at] if at < len(found) else False


@early(rf"open (?:it|that(?: one)?|the {_NTH}(?: one| file| photo| picture| document)?)(?: up)?", rf"(?P<folder>show|open) (?:me )?(?:(?:it|that(?: one)?|the {_NTH}(?: one)?) )?(?:in (?:the |its )?(?:folder|explorer)|the folder (?:it is|that is) in|where it is (?:saved|kept))",
       r"(?P<folder>open) (?:its folder|the folder it is in)")
def _open(self, voice, n=None, folder=None):
    found = _meant(self, n)
    if found is None:
        return None
    self._need_owner(voice, "open files")
    if found is False:
        return Reply("There aren't that many.")
    self.tools.files.open(found.id, bool(folder))
    return Reply("Okay.")


@early(rf"(?:what about |and |read me |what is )?the {_NTH} one")
def _nth(self, voice, n):
    found = _meant(self, n)
    if found is None:
        return None
    self._known_voice(voice, "look in your files")
    if found is False:
        return Reply("There aren't that many.")
    self.tools.files.chosen = self.tools.files.found.index(found)
    return Reply(_spoken(found), private=True)


@early(r"(?:(?:turn|switch) (?P<on>on|off) (?:the |my )?file search|(?:turn|switch) (?:the |my )?file search (?P<on2>on|off))", r"(?P<on>start|stop) (?:looking (?:into|in|through)|reading|indexing) my files")
def _file_switch(self, voice, on=None, on2=None):
    on = (on or on2) in ("on", "start")
    files = _files(self)
    self._need_owner(voice, "change that")
    files.switch(on)
    return Reply(f"Okay. I'm downloading {DOWNLOAD}, then I read your files when you aren't busy." if on and not files.index.count() else
                 "Okay." if on else "Okay, and I deleted what I had read.")


def add(a, kit):
    a.tools.show = kit.show
    a.tools.copied = Copied(a.store)
    computer = a.hands.computer if a.hands else pc.Computer()
    a.tools.files = Files(a.store, computer, kit.playing)
    return [a.tools.copied, a.tools.files]


def forget(a):
    (a.tools.copied or Copied(a.store)).remove()
    if a.tools.files:
        a.tools.files.switch(False)         # or it would read them all again
    else:
        Index(a.store.folder).delete()


ROUTES[:0] = EARLY
