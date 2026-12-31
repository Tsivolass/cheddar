"""What you can say to Cheddar about your computer: typing into other programs, what was on the screen, how your week went, notes that come back,
Unity, tidying folders, and waiting until something is done."""

import re
import time
from dataclasses import replace

from . import CheddarError, desk, keys, messages, screens, text, when
from .commands import ROUTES, YES, Reply

EARLY = []
NO = r"(?:no|nope|don't|do not|never|cancel|stop|wait|not now)\b"
ALLOWED = set()      # what Claude may use too, by the name of the function. Never what I keep track of: screen, Rewind, time


def early(*patterns, claude=False):
    def register(function):
        EARLY.extend((re.compile(p), function) for p in patterns)
        if claude:
            ALLOWED.add(function.__name__)
        return function
    return register


def ask(self, question, yes, no="Okay.", seconds=60, raw=None):
    """Ask something and do `yes()` if they agree. `raw(said)` sees the answer first, as it was said, and returns None if it's something else."""
    self.pending = ("ask", time.time() + seconds, {"yes": yes, "no": no, "raw": raw})
    return Reply(question)


def answered(self, data, t):
    """The reply to a yes or no, or None if it was something else."""
    if re.fullmatch(rf"{YES}|(?:yes,? )?send(?: it)?(?: now)?|go(?: on| ahead)?|(?:yes,? )?do (?:it|that)", t):
        self.pending = None
        return data["yes"]()
    if re.match(NO, t):
        self.pending = None
        return data["no"]() if callable(data["no"]) else data["no"]
    return None


def as_said(self, words):
    """The same words with the capitals they were said with."""
    at = self._said.lower().find(words.lower())
    return self._said[at:at + len(words)] if at >= 0 else words


def turned_off(self, state, what, then):
    """For what keeps a record: it has to be switched on first."""
    def yes():
        self.store.set_state(state, True)
        return then
    return ask(self, f"I'm not keeping track of {what}. Shall I start?", yes)


def _service(self, name):
    found = getattr(self, name)
    if found is None:
        raise CheddarError("I can't do that in this mode.")
    return found


# -- typing into other programs -----------------------------------------------------------------------------------------------------------


def typing(self, said, voice):
    """Called before anything else, with the sentence as it was said. A Reply, or None if it isn't about typing."""
    if self.pending and self.pending[0] == "ask" and self.pending[2]["raw"] and time.time() < self.pending[1]:
        question = self.pending
        reply = question[2]["raw"](said)
        if reply:
            if self.pending is question:        # answered, unless it asked again
                self.pending = None
            return reply if isinstance(reply, Reply) else Reply(reply)
    if self.writer is None:
        return None
    if not re.search(r"\b(?:type|write|send|message|text|dm|tell|say|reply|answer|ask|put|paste|enter|στείλε|στειλε|γράψε|γραψε|πες|μήνυμα|μηνυμα)\b", said, re.I):
        return None
    windows = [program for _, _, program in _windows()] if re.search(r"\b(?:type|write)\b", said, re.I) else []
    asked = messages.understand(said, windows, self.writer.apps) or _in_that_chat(self, said)
    if not asked:
        return None
    self._need_owner(voice, "type")
    if asked.greek and self.brain:
        asked = replace(asked, words=self.brain.translate(asked.words, "Greek", self._all_names()))
    return write(self, asked)


def _in_that_chat(self, said):
    """"Tell him I'm late", for the chat that was just open, and "message Mike and say hop on", without a program."""
    chat = getattr(self.writer, "chat", None)
    more = chat and time.monotonic() < chat[2] and chat[0] in self.writer.apps and messages.goes_on(said)
    if more:
        return messages.Asked(chat[0], chat[1], more)
    bare = messages.without_app(said)
    if bare and not (self.friends and self.friends.named(bare[0])) and not re.match(r"(?:me|you|him|her|them|it|everyone|everybody)$", bare[0], re.I):
        app = self.writer.last_app(bare[0])
        return messages.Asked(app, *bare) if app in self.writer.apps else None
    return None


def _windows():
    from . import pc
    return pc._windows() if pc.WINDOWS else []


def write(self, asked):
    try:
        words, waits = self.writer.put(asked)
    except messages.SomebodyElse as other:
        shown = other.shown

        def yes():
            self.writer.name(asked.to, asked.app, shown)      # from now on I know what they're called there
            return write(self, asked)
        return ask(self, str(other), yes, "Okay, I haven't typed anything.")
    if not waits and asked.to and not asked.words:
        def message(said):
            if re.match(rf"\W*(?:{NO}|nothing|never ?mind|hey|stop|cancel)\b", said, re.I) or self.means_something(said):
                return None
            return write(self, replace(asked, words=messages.goes_on(said) or said.strip()[:messages.MOST]))
        return ask(self, f"{words} What should I write?", lambda: "Tell me what to write.", "Okay.", 45, message)
    if not waits:
        return Reply(words)

    def raw(said):
        change = re.fullmatch(r"\W*(?:no[, ]+)?(?:(?:change|make) it(?: to)?|say|write|type|put)[,:]? (?P<words>.+)|\W*(?:no|όχι|οχι)[, ]+(?:πες|γράψε) (?P<el>.+)", said, re.I | re.S)
        new = change and (change["words"] or change["el"])
        if not new:
            return None
        self.pending = self.pending[0], time.time() + 90, self.pending[2]
        return self.writer.instead(new)
    return ask(self, words, self.writer.send, self.writer.take_back, 90, raw)


@early(r"(?:send|submit) (?:it|that|the message)(?: now)?", r"(?:press|hit) enter")
def _send(self, voice):
    self._need_owner(voice, "type")
    return _service(self, "writer").send()


@early(r"(?:delete|erase|remove|undo) (?:what you (?:typed|wrote)|the (?:typing|text|message)|that text)", r"(?:un ?type|take) (?:it|that)(?: back)?")
def _take_back(self, voice):
    self._need_owner(voice, "type")
    return _service(self, "writer").take_back()


@early(r"(?P<who>[^\W\d][\w' ]{0,30}?) is (?:called|saved as|named|under) (?P<name>.{1,40}?) (?:on|in) (?P<app>[\w ]{3,20})", r"on (?P<app>[\w ]{3,20}),? (?P<who>[^\W\d][\w' ]{0,30}?) is (?:called|saved as|named|under) (?P<name>.{1,40})")
def _called(self, voice, who, name, app):
    if self.writer is None:
        return None
    key = next((k for k, a in self.writer.apps.items() if app in (k, a.name.lower(), *a.heard)), None)
    if not key:
        return None
    self._need_owner(voice, "change that")
    self.writer.name(text.capitalize(who), key, as_said(self, name))
    return "Okay."


@early(r"(?P<said>(?:in|on|for|use|press|the|jump|search) .*\b(?:control|ctrl|alt|shift|f\d+)\b.*)")
def _jump_key(self, voice, said):
    found = self.writer and messages.jump_said(said)
    if not found:
        return None
    self._need_owner(voice, "change that")
    app, combination = found
    key = self.writer.change_app(as_said(self, app), jump=combination)
    return f"Okay, {keys.shown(combination)} in {self.writer.apps[key].name}."


@early(r"(?:turn |switch )?(?P<state>on|off) (?:the )?dictation", r"(?:turn |switch )?(?:the )?dictation(?: (?P<state>on|off))?", r"(?P<state>stop|disable) (?:the )?dictation")
def _dictation(self, voice, state=None):
    from .dictation import KEY
    self._may_change(voice)
    if state in ("off", "stop", "disable"):
        self.store.set_state("dictation key", "off")
        return "Dictation is off."
    if self.store.get_state("dictation key", KEY) not in keys.HOLD:
        self.store.set_state("dictation key", KEY)
    return f"Hold {self.store.get_state('dictation key', KEY)} and talk. I'll type it where the cursor is."


# -- what was on the screen --------------------------------------------------------------------------------------------------------------------


_SITE = r"(?:web ?)?(?:site|page|website|article|link|shop|store|video|tab|thread|post)"


@early(rf"(?:what|which) (?:was|is) (?:that|the|this) (?P<kind>{_SITE}|thing|program|document|file)(?: (?:that )?(?:i|we) (?:had open|was on|was looking at|was reading|was watching|looked at|saw|visited|read|watched|opened))?"
       rf"(?:,? (?P<when>{when.PAST}))?(?:,? (?:about|with|on|for|where|that had|that said|selling) (?P<about>.+?))?(?: (?P<when2>{when.PAST}))?",
       rf"(?:find|show me|open|what was) (?:that|the) (?P<kind>{_SITE}|document|file)(?: (?:about|with|on|for|selling) (?P<about>.+?))?(?: (?:that )?(?:i|we) (?:had open|was on|was looking at|was reading|looked at|saw|visited|read|watched|opened))(?: (?P<when>{when.PAST}))?",
       rf"(?:what|which) (?P<kind>{_SITE}|document|file) (?:was|were) (?:i|we) (?:watching|reading|on|looking at)(?: (?P<when>{when.PAST}))?", rf"(?:find|open) (?:that|the) (?P<kind>site|page|website|article|tab|thread) (?:about|with|on) (?P<about>.+?)(?: (?P<when>{when.PAST}))?",
       rf"where did (?:i|we) (?:see|read) (?:that |something |the )?(?:about |thing about )?(?P<about>.+?)(?: (?P<when>{when.PAST}))?",
       rf"what (?:was|were) (?:i|we) (?:doing|looking at|reading|working on)(?: on (?:my|the) (?:computer|pc|screen))?,? (?P<when>{when.PAST})(?: (?:at|around|about) (?P<at>.+))?")
def _on_screen(self, voice, when=None, when2=None, about=None, kind="", at=None):
    from . import when as times
    if self.screens is None:
        return None
    if not self.screens.on and self._said.lower().startswith(("find", "open")):
        return None
    self._known_voice(voice, "tell what was on the screen")
    span = times.past(when or when2) if when or when2 else None
    if not self.screens.on:
        return turned_off(self, "screen memory", "your screen", "Okay. It stays on this computer, for 14 days, and I skip private windows, banks and passwords.")
    start, end = (span[0].timestamp(), span[1].timestamp()) if span else (0.0, None)
    if at:
        moment = times.past_moment(f"{when} at {at}")
        if moment:
            start, end = moment.timestamp() - 1200, moment.timestamp() + 1200
    rows = self.screens.find(about or "", start, end, sites=bool(re.fullmatch(_SITE, kind or "")))
    if not rows and span and about:
        rows = self.screens.find(about, sites=False)     # the day was wrong, perhaps
    if not rows:
        return "I didn't see anything like that on your screen."
    first = text.capitalize(screens.said(rows[0])) + "."
    if len(rows) > 1 and not about:
        first += f" Also {screens.said(rows[1])}."
    if rows[0]["site"]:
        def yes(site=rows[0]["site"]):
            from . import pc
            self.hands.computer.visit(pc.address(site) or "https://" + site)
            return "Okay."
        return ask(self, first + " Open it?", yes)
    return first


@early(r"(?:turn |switch )?(?P<state>on|off) (?:the |my )?screen memory", r"(?:turn |switch )?(?:the |my )?screen memory (?P<state>on|off)", r"(?P<state>remember|don't remember|stop remembering) (?:what is on )?my screen")
def _screen_switch(self, voice, state):
    self._need_owner(voice, "change that")
    on = state in ("on", "remember")
    self.store.set_state("screen memory", on)
    return "Okay. It stays on this computer, for 14 days, and I skip private windows, banks and passwords." if on else "Okay, I'm not looking at your screen any more."


@early(r"(?:skip|don't (?:read|remember|look at|watch)|never (?:read|remember|look at)) (?P<name>.+?)(?: on (?:my|the) screen| in (?:the |my )?screen memory)")
def _screen_skip(self, voice, name):
    self._may_change(voice)
    skipped = self.store.get_state("screen skip", [])
    if name not in skipped:
        self.store.set_state("screen skip", [*skipped, name][-60:])
    return f"Okay, I skip {as_said(self, name)}."


@early(rf"(?:forget|delete|erase) (?:what was on )?(?:my |the )?screen(?: memory)?(?: (?:from |of )?(?P<when>{when.PAST}))?")
def _screen_forget(self, voice, when=None):
    from . import when as times
    self._need_owner(voice, "delete that")
    span = times.past(when) if when else None
    n = _service(self, "screens").forget(span[0].timestamp() if span else 0.0)
    return "Forgotten." if n else "There was nothing."


# -- how the time went ----------------------------------------------------------------------------------------------------------------------------


@early(r"how (?:was|is|did) my (?P<when>week|day|month)(?: (?:going|go|been|looking))?", r"(?:show me |give me )?(?:an? |the |my )?honest (?P<when>week|day)",
       rf"(?:what did i do|how did i spend my time|where did my time go)(?: (?P<when>{when.PAST}))?")
def _week(self, voice, when=None):
    self._known_voice(voice, "tell how the time went")
    d = _service(self, "desk")
    if not d.on:
        return turned_off(self, "honest week", "your time", "Okay. Ask me again in a few days. It stays on this computer.")
    words = {"week": "this week", "day": "today", "month": "this month", None: "today"}.get(when, when)
    start, end, said = _past(words)
    return desk.in_words(d.spent(start, end), said)


def _past(words):
    start, end, said = when.past(words)
    return start.timestamp(), end.timestamp(), said


@early(rf"how (?:long|much|many hours)(?: time)? (?:did|have|was|do) i (?:been )?(?P<what>work|worked|working|play|played|playing|game|gaming|spend on|spent on|spend in|on)(?: (?:on|in|with))?(?: (?P<name>.+?))??(?: (?P<when>{when.PAST}))?")
def _how_long(self, voice, what, name=None, when=None):
    self._known_voice(voice, "tell how the time went")
    d = _service(self, "desk")
    if not d.on:
        return turned_off(self, "honest week", "your time", "Okay. Ask me again in a few days. It stays on this computer.")
    start, end, said = _past(when or "today")
    spent = d.spent(start, end)
    name = re.sub(r"^(?:my|the) ", "", name or "")
    if name:
        kind = {"phone": "phone", "games": "game", "gaming": "game", "videos": "video", "youtube": "video", "work": "work"}.get(name)
        pool = {**spent["programs"], **spent["games"], **spent["projects"]}
        from .pc import closest
        key = None if kind else closest(name, list(pool), least=0.7)[0]
        seconds = spent["kinds"][kind] if kind else pool.get(key, 0)
        shown = name if kind else key or as_said(self, name)
        return f"{text.capitalize(desk.hours(seconds))} on {'your phone' if kind == 'phone' else shown} {said}." if seconds >= 60 else f"I didn't see any time on {'your phone' if kind == 'phone' else shown} {said}."
    kind = "game" if re.match("play|gam", what) else "work"
    seconds = spent["kinds"][kind]
    return f"{text.capitalize(desk.hours(seconds))} {said}." if seconds >= 60 else f"Not at all {said}, as far as I saw."


# -- notes that come back ------------------------------------------------------------------------------------------------------------------------------


@early(r"note[:,]? (?!that (?:i|my|we)\b)(?:that )?(?P<words>.+)", r"(?:make|take|leave) (?:me )?a note(?: (?:for|on|in) (?P<project>[\w' -]+?))?(?:[:,]| that| to| saying) (?P<words>.+)", r"note to self[:,]? (?P<words>.+)", claude=True)
def _note(self, voice, words, project=None):
    d = _service(self, "desk")
    self._may_change(voice)
    found = re.fullmatch(r"(?:for|on|in) (?P<p>[\w' -]{2,30})[:,] (?P<w>.+)", words)
    if found and not project:
        project, words = found["p"], found["w"]
    if project:
        project = d.known_project(project) or as_said(self, project)
    where = d.note(as_said(self, words).rstrip("."), project)
    return f"Noted for {where}." if where else "Noted."


@early(r"(?:what are |read |show |do i have (?:any )?)?(?:me )?(?:my |the )?notes(?: (?:for|on|about) (?P<project>.+))?", r"what (?:did i note|notes do i have)(?: (?:for|on|about) (?P<project>.+))?", claude=True)
def _notes(self, voice, project=None):
    d = _service(self, "desk")
    self._known_voice(voice, "read out notes")
    name = d.known_project(project) if project else None
    if project and not name:
        return f"I have no notes for {as_said(self, project)}."
    rows = d.notes(name) if project else d.notes()
    if not rows:
        return "You have no notes."
    said = [text.capitalize(r["words"]) + (f", for {r['project']}" if r["project"] and not project else "") for r in rows[-5:]]
    return ". ".join(said) + "." + (f" And {len(rows) - 5} older ones on my Records page." if len(rows) > 5 else "")


@early(r"(?:delete|remove|forget|clear|tick off|cross off) (?P<which>the last|all(?: of)?(?: my| the)?|the|that|my) notes?(?: (?:about|for|that says|on) (?P<about>.+))?", r"(?:i )?(?:did|done|finished) (?:the )?note(?P<which>)(?: about (?P<about>.+))?")
def _note_done(self, voice, which="", about=None):
    d = _service(self, "desk")
    self._may_change(voice)
    rows = d.notes()
    if about:
        project = d.known_project(about)
        rows = [r for r in rows if text.coverage(about, r["words"]) >= 0.6] or ([r for r in rows if desk.same_project(r["project"], project)] if project else [])
    if not rows:
        return "I have no note like that."
    if which.startswith("all") and not about and len(rows) > 1:
        return ask(self, f"Delete all {len(rows)} notes?", lambda: (self.store.drop("DELETE FROM notes"), "Deleted.")[1])
    for r in rows if which.startswith("all") or about and len(rows) > 1 and d.known_project(about) else rows[-1:]:
        self.store.drop("DELETE FROM notes WHERE id = ?", r["id"])
    return "Deleted."


# -- telling when something is done ------------------------------------------------------------------------------------------------------------------------------


@early(r"(?:(?:tell me|let me know|message me|warn me|say something|ping me|shout) )?(?:when|once|as soon as|after) (?P<what>.+?) (?:is|are|has|have|gets?)(?: been)? (?:done|finished|ready|complete|completed|over|through|downloaded|installed|built|rendered|exported)",
       r"(?:(?:tell me|let me know|message me|ping me) )?(?:when|once|as soon as|after) (?P<what>.+?) (?:finishes|completes|ends|stops)", claude=True)
def _wait_for(self, voice, what):
    if self.waiting is None or not re.search(r"\b(?:tell|know|message|warn|say|ping|shout)\b", self._said, re.I) or re.search(r"\b(?:timer|dinner|food|washing|laundry|oven|call|song)\b", what):
        return None
    return self.waiting.watch(what)


@early(r"(?:never mind|stop|forget|cancel) (?:waiting|watching)(?: (?:for|on) .+)?")
def _stop_waiting(self, voice):
    return "Okay." if self.waiting and self.waiting.stop_watching() else None


# -- Unity ---------------------------------------------------------------------------------------------------------------------------------------------------------


@early(r"(?:what (?:is|went) wrong(?: with)?|what broke|why (?:did|does|is|won't|doesn't)|what is (?:the|this)|check|explain(?: me)?|read)(?: (?:in|with|of))? ?(?:my |the |this |that )?(?:unity )?(?:build|unity|project|compile|compiler|console)?(?: error| errors)?(?: (?:in|from) unity)?"
       r"(?: (?:fail|failed|break|broken|broke|not (?:work|compile|build)(?:ing)?|compile|build|work|about|mean|say))?(?: this time| again)?", r"(?:any|are there(?: any)?) (?:errors|problems)(?: in (?:unity|my (?:project|code|game)))?", claude=True)
def _unity(self, voice):
    if self.unity is None or not re.search(r"\b(?:unity|build|compil\w*|console|errors?|code|project)\b", self._said, re.I):
        return None
    return self.unity.words()


@early(r"(?:open|show me|take me to|go to) (?:the |that )?(?:error|script|line|file)(?: (?:in|with|of) (?:the|that) (?:error|code|editor|script))?")
def _open_error(self, voice):
    path = self.unity and self.unity.path(self.unity.trouble)
    if not path:
        return "I see no error to open." if self.unity and re.search(r"\berror\b", self._said, re.I) else None
    from . import pc
    pc.Computer._hand_over(str(path))
    return f"Line {self.unity.trouble.line}."


@early(r"(?:put|send|give|show|paste|type) (?:the|that|this) (?:unity )?error (?:to|in|into) (?:my )?claude", r"ask (?:my )?claude (?:about|to fix) (?:the|that|this) error")
def _error_to_claude(self, voice):
    if self.writer is None or self.unity is None:
        return None
    self._need_owner(voice, "type")
    self.unity.read()
    t = self.unity.trouble
    if not t:
        return "I see no errors in Unity."
    place = f" in {t.file}, line {t.line}" if t.file else ""
    code = self.unity.code(t)
    return write(self, messages.Asked("claude", "", f"I get this error in Unity{place}: {t.code} {t.words}" + (f"\n\n{code}" if code else "") + "\n\nWhat is wrong, and how do I fix it?"))


@early(r"(?:turn |switch )?(?P<state>on|off) unity (?:errors|mode|messages)", r"(?P<state>tell|don't tell|stop telling) me (?:about|when there are) (?:unity |compile |compiler )?errors(?: in unity)?")
def _unity_speaks(self, voice, state):
    self._may_change(voice)
    self.store.set_state("unity speaks", state in ("on", "tell"))
    return "Okay, I'll say so when Unity can't compile." if state in ("on", "tell") else "Okay, I'll only tell you about builds."


# -- whole jobs --------------------------------------------------------------------------------------------------------------------------------------------------------


_TIDY = r"(?:clean(?: up| out)?|tidy(?: up)?|organi[sz]e|sort(?: out)?|declutter|arrange)"
_FOLDER = r"(?P<folder>downloads?|desktop|documents?|pictures|videos|music)"


@early(rf"{_TIDY} (?:all )?(?:the |my )?(?:files (?:in|on) (?:the |my )?)?{_FOLDER}(?: folder)?(?: up)?(?P<wish>(?:,| by| so| into| and| but| with| per).+)?", rf"make (?:some )?order in (?:the |my )?{_FOLDER}(?: folder)?(?P<wish>)", claude=True)
def _tidy(self, voice, folder, wish=None):
    if self.jobs is None:
        return None
    self._need_owner(voice, "move files")
    folder = {"download": "downloads", "document": "documents"}.get(folder, folder)
    return ask(self, self.jobs.make(folder, (wish or "").strip(" ,")), self.jobs.do, "Okay, nothing moved.", 180)


@early(r"(?:undo|reverse|revert) (?:it|that|this|everything|the (?:tidying|cleaning|clean ?up|sorting|job))|put (?:it all|everything|them|the files|my files)(?: back)?(?: (?:back|where (?:it was|they were)))?")
def _undo(self, voice):
    if self.jobs and not self.jobs.last and re.match(r"\W*put\b", self._said, re.I):
        return "I haven't moved anything."
    if self.jobs is None or not self.jobs.last or re.search(r"\b(?:undo|revert|reverse) (?:it|that|this)\b", self._said, re.I) and time.time() - self.jobs.last > 7200:
        return None
    self._need_owner(voice, "move files")
    if time.time() - self.jobs.last > 86400:
        return ask(self, f"The last one was {text.humanize(self.jobs.last)}. Put those files back?", self.jobs.undo)
    return self.jobs.undo()




ROUTES[:0] = EARLY
