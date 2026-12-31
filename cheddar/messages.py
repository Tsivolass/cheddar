"""Types into other programs on this computer: a message to somebody on Discord or Viber, a question for the Claude app, or just text.

A message is typed into the right chat, read back, and only sent after a yes. Before every key that matters it checks that the
right window is still in front, and it looks whose chat is open. What was written is never kept.
"""

import re
import threading
import time
from dataclasses import dataclass, replace
from functools import lru_cache

from . import CheddarError, keys, pc, reading, text

START_WITHIN = 25       # seconds that a program may take to show its window
MOST = 4000             # letters
MOST_APPS = 60


@dataclass(frozen=True)
class App:
    name: str
    jump: tuple = ()                # the keys that open its search for people or chats, such as Ctrl and K
    pick: tuple = ("enter",)        # what to press once the name is typed there, one after the other
    send: tuple = ("enter",)
    site: str = ""                  # if it isn't a program on this computer
    link: str = ""                  # an address that opens somebody's chat, with {name} in it
    ask: bool = False               # something like Claude: there is nobody to choose, and it starts a new chat
    heard: tuple = ()               # how speech recognition may write it
    own: bool = False               # added or changed by the owner


_K, _F = ("ctrl", "k"), ("ctrl", "f")
APPS = {
    "discord": App("Discord", _K, site="https://discord.com/channels/@me", heard=("this cord", "diskord", "ντίσκορντ", "ντισκορντ")),
    "viber": App("Viber", _F, heard=("viper", "vibr", "fiber", "βάιμπερ", "βαιμπερ")),
    "whatsapp": App("WhatsApp", _F, heard=("what's app", "whats app", "whatsap")),
    "telegram": App("Telegram", _F),
    "signal": App("Signal", _F),
    "messenger": App("Messenger", _K, site="https://www.messenger.com", heard=("facebook messenger", "facebook")),
    "instagram": App("Instagram", site="https://www.instagram.com/direct/inbox/", link="https://ig.me/m/{name}", heard=("insta",)),
    "slack": App("Slack", _K, site="https://app.slack.com/client"),
    "teams": App("Teams", ("ctrl", "e"), pick=("down", "enter"), site="https://teams.microsoft.com", heard=("microsoft teams", "ms teams")),
    "google chat": App("Google Chat", _K, site="https://chat.google.com", heard=("gchat",)),
    "element": App("Element", _K),
    "mattermost": App("Mattermost", _K),
    "wechat": App("WeChat", _F),
    "line": App("Line", ("ctrl", "shift", "f")),
    "kakaotalk": App("KakaoTalk", _F, heard=("kakao talk", "kakao")),
    "zoom": App("Zoom", _F),
    "claude": App("Claude", site="https://claude.ai/new", ask=True),
    "chatgpt": App("ChatGPT", ("ctrl", "shift", "o"), site="https://chatgpt.com", ask=True, heard=("chat gpt", "chat g p t", "gpt")),
    "gemini": App("Gemini", site="https://gemini.google.com/app", ask=True),
    "copilot": App("Copilot", site="https://copilot.microsoft.com", ask=True),
    "perplexity": App("Perplexity", site="https://www.perplexity.ai", ask=True),
    "grok": App("Grok", site="https://grok.com", ask=True),
    "deepseek": App("DeepSeek", site="https://chat.deepseek.com", ask=True, heard=("deep seek",)),
}
# Here a line and Enter is a command. I type in them, but Enter is for whoever sits there.
SHELLS = re.compile(r"^(?:cmd|powershell\w*|pwsh|windowsterminal|openconsole|conhost|bash|wsl|ubuntu|mintty|git-bash|alacritty|wezterm\S*|putty|regedit|mmc)$", re.I)
_I = re.IGNORECASE
_ON = r"(?:on|in|via|through|using|over|at)(?: my| the)?"
_SAYING = r"(?:[,:]|,? (?:saying|that says|and say|and tell (?:him|her|them)|to say|saying that)[,:]?)"
_GREEK = r"(?P<greek>,? (?:in|into) greek)?"
_AFTER = r"(?: app| chat| ai| desktop)?"


@lru_cache(8)
def _patterns(chats, asks):
    """(for messages, for the likes of Claude), for these names."""
    chat, ask = (f"(?P<app>{'|'.join(map(re.escape, names)) or '(?!)'})" for names in (chats, asks))
    message = (
        # "send I'm late to Fame on Viber"
        rf"(?:send|write|type) (?P<words>(?!(?:a |the )?(?:message|text|dm)\b).+) to (?P<to>.{{1,40}}?) {_ON} {chat}{_GREEK}\.?",
        # "message Fame and say dinner is ready on Discord"
        rf"(?:message|text|dm|write to|send a (?:message|text|dm) to) (?P<to>(?:(?! (?:on|in|via) ).){{1,40}}?)(?:[,:]|,? (?:saying|that says|and say|and tell (?:him|her|them)(?: that)?))[,:]? (?P<words>.+) {_ON} {chat}{_GREEK}\.?",
        # "message Fame on Discord: dinner is ready", "tell Fame on Viber that I'm late"
        rf"(?:(?:send|write)(?: a| the)?(?: message| text| dm)? to|(?:send|write|message|text|dm|tell)) (?P<to>(?!a message\b|to\b).{{1,40}}?)(?: a (?:message|text|dm))? {_ON} {chat}{_GREEK}\.?"
        rf"(?:{_SAYING}? (?:that )?(?P<words>.+))?",
        # "send a message on Discord to Fame saying dinner is ready"
        rf"(?:send|write)(?: a| the)?(?: message| text| dm) {_ON} {chat}{_GREEK} to (?P<to>[^,:]{{1,40}}?)(?:{_SAYING} (?:that )?(?P<words>.+))",
        # "on Discord, tell Fame that dinner is ready"
        rf"{_ON} {chat},? (?:tell|message|text|write to|write) (?P<to>[\w'’.-]+){_GREEK}(?:{_SAYING}| that)? (?P<words>.+)",
        r"(?:στείλε|γράψε|πες|μήνυμα)(?: ένα)?(?: μήνυμα)? (?:στον |στην |στη |στο |σε |του |της )?(?P<to>.{1,40}?) (?:στο|στον|στην|μέσω|από το) "
        rf"{chat}(?:[,:]| ότι| οτι| πως)? (?P<words>.+)")
    asked = (
        rf"(?:type|write|put|paste|enter)(?: this| the following)?[,:]? (?P<words>.+?),? (?:in|into|to|on) (?:my |the )?{ask}{_AFTER}",
        rf"(?:type|write|put)(?: this)? (?:in|into|to|on) (?:my |the )?{ask}{_AFTER}[,:]? (?P<words>.+)",
        rf"(?:ask|tell) (?:my {ask}{_AFTER}|(?:the )?{ask.replace('app>', 'app2>')} (?:app|chat|desktop|on (?:my|the) (?:pc|computer)))[,:]?(?: to| that)? (?P<words>.+)",
        # Only Claude can be asked without "my": Cheddar's own answers come from there, so "ask Claude" means those.
        rf"ask (?P<app>{'|'.join(re.escape(n) for n in asks if n != 'claude') or '(?!)'}){_AFTER}[,:]?(?: to| that)? (?P<words>.+)")
    return [re.compile(p, _I) for p in message], [re.compile(p, _I) for p in asked]


_TYPE = re.compile(r"(?:type|write down|write)(?P<here> here| it here| this here| this)?[,:]? (?P<words>.+?)(?: (?:in|into|on) (?:my |the )?(?P<where>[\w+ .-]{2,30}))?(?: here)?", _I)
SEND = r"(?:(?:yes,? )?(?:send(?: it| that| the message| now)?|press enter|hit (?:enter|send))|(?:just )?press (?:the )?enter(?: key)?)"
TAKE_BACK = r"(?:(?:delete|erase|remove|undo|take back|clear) (?:that|it|this|what you (?:typed|wrote)|the (?:text|message))|undo (?:the )?typing)"


@dataclass
class Asked:
    app: str = ""       # one of APPS, the name of a window, or "" for wherever the cursor is
    to: str = ""
    words: str = ""
    greek: bool = False


def _clean(words):
    words = re.sub(r"\s+", " ", words or "").strip(" ")
    return words[1:-1] if len(words) > 2 and words[0] in "\"“'" and words[-1] in "\"”'" else words


def understand(said, windows=(), apps=None):
    """What to type and where, or None. `said` as it was said: a message keeps its capitals. `windows`: names of programs that are open."""
    apps = APPS if apps is None else apps
    names = {heard.lower(): key for key, app in apps.items() for heard in (key, app.name, *app.heard)}
    sort = lambda ask: tuple(sorted((n for n, key in names.items() if apps[key].ask == ask), key=len, reverse=True))
    messages, asks = _patterns(sort(False), sort(True))
    t = re.sub(r"^\W*(?:(?:hey|okay|ok|please|and|cheddar|can you|could you|will you)\b[, ]*)+", "", said, flags=_I).strip()
    t = re.sub(r"(?:,? please)?[.!]?$", lambda m: "" if "please" in m[0].lower() else m[0], t, flags=_I)
    for pattern in messages:
        found = pattern.fullmatch(t)
        if not found:
            continue
        got = found.groupdict()
        to = re.sub(r"^(?:to|my friend) ", "", _clean(got["to"]).strip(" ,.:"), flags=_I)
        words = _clean(got["words"])
        if re.match(r"(?:me|you|yourself|it|something)$", to, _I) or re.match(r"(?:if|whether|to|about|something)\b", words, _I):
            return None         # this needs somebody who can write: Claude
        return Asked(names[got["app"].lower()], to, words[:MOST], bool(got.get("greek")))
    bare = re.sub(r"[.!]$", "", t)
    for pattern in asks:
        found = pattern.fullmatch(bare)
        if found and _clean(found["words"]):
            got = found.groupdict()
            return Asked(names[(got["app"] or got.get("app2")).lower()], "", _clean(found["words"])[:MOST])
    found = _TYPE.fullmatch(bare)
    if found and (re.match(r"type\b", bare, _I) or found["here"] or bare.lower().endswith(" here")):
        words, where = found["words"], (found["where"] or "").strip()
        known = names.get(where.lower()) or pc.closest(where, list(windows), least=0.75)[0] if where else None
        if where and not known:
            words = bare[found.start("words"):]
        words = re.sub(r" here$", "", words, flags=_I)
        return Asked(known or "", "", _clean(words)[:MOST]) if _clean(words) else None
    return None


_MORE = re.compile(r"\W*(?:and |then |now |please )*(?:(?:say|write|type|send|reply|answer)(?: to)?(?: (?:him|her|them))?|(?:tell|message|text|dm|ask) (?:him|her|them))(?: a (?:message|text|dm))?(?: back)?(?: saying| that says| and say| that)?[,:]? (?P<words>.+)", _I)
_BARE = re.compile(r"\W*(?:(?:hey|okay|ok|please|and|cheddar|can you)\b[, ]*)*(?:message|dm|text|(?:send|write) (?:a )?(?:message|dm|text)? ?to) (?P<to>.{1,40}?)(?:[,:]| saying| that says| and say| and tell (?:him|her|them)(?: that)?)[,:]? (?P<words>.+)", _I)


def goes_on(said):
    """The words for the chat that is open, of "tell him I'm late", or None."""
    found = _MORE.fullmatch(said.strip())
    return None if not found or re.match(r"(?:it|that|this|the message|it now|a joke|about|if|whether|to)\b[.!]?", found["words"], _I) and len(found["words"].split()) < 4 else _clean(found["words"])[:MOST]


def without_app(said):
    """(to, words) of "message Mike and say hop on", in which no program is named, or None."""
    found = _BARE.fullmatch(said.strip())
    return found and (_clean(found["to"]).strip(" ,.:"), _clean(found["words"])[:MOST])


# "in Slack use Ctrl K to jump to somebody", "the jump key for Slack is Ctrl+K"
_JUMP = [re.compile(p, _I) for p in (
    r"(?:in|on|for) (?P<app>[\w .+-]{2,30}?),? (?:use|press|hit|it is|it's) (?P<keys>.+?) (?:to|for) (?:jump|search|find|open|go|switch|look)\w*.*",
    r"(?:the )?(?:jump|search|switch\w*) (?:key|keys|button|buttons|shortcut) (?:for|in|on|of) (?P<app>[\w .+-]{2,30}?) (?:is|are) (?P<keys>.+)",
    r"(?:use|press) (?P<keys>.+?) to (?:jump|search|find|switch|go)\w*(?: \w+){0,4} (?:in|on) (?P<app>[\w .+-]{2,30})")]


def jump_said(said):
    """("slack", ("ctrl", "k")) if somebody explains the keys of a program, else None."""
    for pattern in _JUMP:
        found = pattern.fullmatch(re.sub(r"[.!]$", "", said.strip()))
        if found:
            combination = keys.combination(found["keys"])
            if combination:
                return found["app"].strip(), combination
    return None


_DIGITS = {w: str(n) for n, w in enumerate("zero one two three four five six seven eight nine".split())} | {"oh": "0"}


def handle(name):
    """Only the letters: "MikeWasOutSki", "mike.wasoutski09" and "mike was out ski zero nine" are the same."""
    words = re.split(r"[^\w]+|_", reading.plain(name))
    while len(words) > 1 and (words[-1] in _DIGITS or words[-1].isdigit() or not words[-1]):
        words.pop()
    return re.sub(r"\d+$|\W", "", "".join(words)) or re.sub(r"\W", "", reading.plain(name))


def as_typed(name):
    """A user name that was spoken: "mike was out ski zero nine" is mikewasoutski09. Other names stay as they are."""
    words = name.lower().split()
    n = len(words)
    while n and (words[n - 1] in _DIGITS or words[n - 1].isdigit()):
        n -= 1
    return "".join(words[:n]) + "".join(_DIGITS.get(w, w) for w in words[n:]) if 0 < n < len(words) else name


def alike(a, b):
    a, b = handle(a), handle(b)
    return a == b or min(len(a), len(b)) >= 5 and pc.likeness(a, b) >= 0.8


class SomebodyElse(CheddarError):
    """The program opened the chat of `shown`, who may have another name there."""

    def __init__(self, words, shown):
        super().__init__(words)
        self.shown = shown


def told_apart(shown, to):
    """Is `to` the person that `shown` names? "@Fame" is Fame, "@Famous Amos" is not."""
    a, b = reading.plain(shown).strip("@# "), reading.plain(to)
    first = re.split(r"[\s._|(-]+", a)[0]
    return bool(a) and (a == b or first == b or alike(a, b) or b in re.split(r"[^\w]+", a) or pc.likeness(b, a) >= 0.8 or pc.likeness(b, first) >= 0.8)


class Writer:
    def __init__(self, store, computer, keyboard=keys, sleep=time.sleep, read=None):
        self.store, self.computer, self.keys, self.sleep = store, computer, keyboard, sleep
        self.read = read or (lambda picture: reading.reader().lines(picture, 1600))
        self.chat = None                # (app, who, until): the chat that was opened last, for "tell him ..."
        self.typed = None               # (window, title, count, app, who) of what is waiting to be sent
        self.lock = threading.Lock()

    # -- which programs --------------------------------------------------------------------------------------------

    @property
    def apps(self):
        """{key: App}: those I know, with what the owner changed or added."""
        out = dict(APPS)
        for key, row in self.store.get_state("apps", {}).items():
            base = out.get(key, App(row["name"]))
            out[key] = replace(base, own=True, **{k: tuple(v) if isinstance(v, list) else v for k, v in row.items()})
        return out

    def change_app(self, name, **what):
        """Add a program, or change its keys. Returns its key."""
        name = re.sub(r"\s+", " ", name).strip()[:30]
        if not re.search(r"\w", name):
            raise CheddarError("That needs a name.")
        known, rows = self.apps, self.store.get_state("apps", {})
        key = next((k for k, a in known.items() if name.lower() in (k, a.name.lower(), *a.heard)), name.lower())
        if key not in rows and len(rows) >= MOST_APPS:
            raise CheddarError("That's enough programs. Remove one first.")
        if what.get("site") and not pc.safe_address(what["site"]):
            raise CheddarError("I only open ordinary web addresses, starting with https.")
        rows[key] = {**rows.get(key, {"name": known[key].name if key in known else name}), **{k: list(v) if isinstance(v, tuple) else v for k, v in what.items() if v is not None}}
        self.store.set_state("apps", rows)
        return key

    def reset_app(self, key):
        """Forget what the owner said about a program. One that I don't know myself is gone then."""
        rows = self.store.get_state("apps", {})
        if rows.pop(key, None):
            self.store.set_state("apps", rows)

    # -- who is who ---------------------------------------------------------------------------------------------

    @property
    def names(self):
        """[{"who": "Fame", "app": "viber", "name": "Φήμη"}]: people who are called something else in a program."""
        return self.store.get_state("message names", [])

    def called(self, app, to):
        row = max((r for r in self.names if r["app"] == app), key=lambda r: pc.likeness(to, r["who"]), default=None)
        return row["name"] if row and (row["who"].lower() == to.lower() or pc.likeness(to, row["who"]) >= 0.85) else to

    def last_app(self, to):
        """Where somebody is written to if nobody says: where they were before, or the program that was used last."""
        return next((r["app"] for r in reversed(self.names) if r["who"].lower() == to.lower()), None) or self.store.get_state("message app", "")

    def _on_the_list(self, window, wanted):
        """How somebody is written in the list of chats at the left, if one there sounds like that. Nobody says "mikewasoutski09" so that it is heard right."""
        picture = self.keys.grab(window)
        try:
            lines = self.read(picture) if picture is not None else []
        except CheddarError:
            return ""
        rows = {re.sub(r"^[@#]\s*", "", words).strip() for words, box in lines if box[2] < 0.35 and 2 <= len(words.strip()) <= 34 and not words.startswith("#")}
        score = lambda a, b: max(pc.likeness(a, b), 0.9 if len(text.sound(b)) >= 4 and text.sound(a) == text.sound(b) else 0)
        ranked = sorted(((score(handle(wanted), handle(r)), r) for r in rows if len(handle(r)) >= 3), reverse=True)
        sure = ranked and ranked[0][0] >= 0.75 and (len(ranked) < 2 or ranked[0][0] - ranked[1][0] >= 0.08 or ranked[0][0] == 1 > ranked[1][0])
        return ranked[0][1] if sure else ""

    def name(self, who, app, name):
        """An empty name takes it off the list."""
        rows = [r for r in self.names if (r["who"].lower(), r["app"]) != (who.lower(), app)]
        self.store.set_state("message names", ([*rows, {"who": who, "app": app, "name": name}] if name else rows)[-60:])

    # -- typing ----------------------------------------------------------------------------------------------------

    def put(self, asked):
        """Type it where it belongs. (what to say, does it wait for a yes?)"""
        apps = self.apps
        with self.lock:
            self.typed = None
            if asked.app in apps and (asked.to or apps[asked.app].ask):
                app = apps[asked.app]
                return self._ask(asked.app, app, asked.words) if app.ask else self._chat(asked.app, app, asked.to, asked.words)
            if asked.app:
                self._open(asked.app, apps[asked.app]) if asked.app in apps else self.computer.switch(asked.app)
                self.sleep(0.4)
            return self._here(asked.words)

    def _here(self, words):
        window, title, program = self.keys.front()
        if not window:
            raise CheddarError("I don't see a window to type in.")
        self.keys.let_go()
        self.keys.write(words)
        self.typed = window, title, len(words), "", ("enter",)
        return "Typed.", False

    def _ask(self, key, app, words):
        """A new chat with Claude or something like it. The Claude app fills the text in by itself."""
        filled = 0
        if key == "claude":
            found = self.computer.find_program("claude")
            short = len(words.encode()) < 500       # Windows cuts long addresses off
            self.computer.ask_claude(words if short else "", bool(found and pc.likeness("claude", found.name) >= 0.9))
            window = self._wait(key, app)
            self.sleep(2.0)
        else:
            window, short = self._open(key, app), False
            if app.jump:
                self.keys.let_go()
                self.keys.press(*app.jump)
                self.sleep(0.8)
        if not short:
            self._still(window)
            self.keys.let_go()
            self.keys.write(words)
            filled = len(words)
        self.typed = window, self.keys.front()[1], filled, app.name, app.send
        return f"It's in {'your Claude' if key == 'claude' else app.name}. Send it?", True

    def _wait(self, key, app, within=START_WITHIN):
        """The window of a program once it is in front."""
        until = time.monotonic() + within
        while True:
            window, title, program = self.keys.front()
            if window and (max(pc.likeness(key, program), pc.likeness(app.name, program)) >= 0.75 or app.name.lower() in title.lower()):
                return window
            if time.monotonic() > until:
                raise CheddarError(f"I don't see {app.name} yet. Ask me again when it's open.")
            self.sleep(0.3)

    def _open(self, key, app):
        try:
            self.computer.switch(app.name.lower())
        except CheddarError:
            program = self.computer.find_program(app.name.lower())
            if program and pc.likeness(app.name, program.name) >= 0.75:
                self.computer.start(program)
            elif app.site:
                self.computer.visit(app.site)
            else:
                raise CheddarError(f"I can't find {app.name} on this computer.") from None
            window = self._wait(key, app)
            self.sleep(4.0)         # it is there before it listens
            return window
        return self._wait(key, app, 4)

    def _chat(self, key, app, to, words):
        wanted = self.called(key, to)
        guess = wanted == to
        if guess:
            wanted = as_typed(to)
        if app.link and (wanted != to or not app.jump):
            if not re.fullmatch(r"[\w.@+-]+", wanted):
                raise CheddarError(f"I need {to}'s user name on {app.name} for that. You can add it on my Settings page, under Typing.")
            self.computer.visit(app.link.replace("{name}", wanted.lstrip("@")))
            window = self._wait(key, app)
            self.sleep(4.0)
        elif not app.jump:
            raise CheddarError(f"I don't know which keys find somebody in {app.name}. You can tell me on my Settings page, under Typing.")
        else:
            window = self._open(key, app)
            self.keys.let_go()
            self.keys.press("escape")       # whatever was open in it
            self.sleep(0.2)
            self._still(window)
            if SHELLS.match(self.keys.front()[2]):
                raise CheddarError("That's a terminal, so I don't type names in it.")
            if guess and key == "discord":
                wanted = self._on_the_list(window, wanted) or wanted
            self.keys.press(*app.jump)
            self.sleep(0.5)
            self.keys.press("ctrl", "a")    # words from an earlier search
            self.keys.write(wanted)
            self.sleep(1.3)
            self._still(window)
            if self._in_the_message(window, wanted):
                self.keys.erase(len(wanted))
                raise CheddarError(f"{keys.shown(app.jump)} doesn't open the search in {app.name}, so I stopped. You can choose other keys on my Settings page, under Typing.")
            for step in app.pick:
                self._still(window)
                self.keys.press(step)
                self.sleep(0.3)
            self.sleep(0.8)
        self._still(window)
        shown, sure = self._whose(window, key, wanted)
        if shown and not sure and not shown.startswith("#"):
            raise SomebodyElse(f"{app.name} opened {shown}. Is that {to}?", shown)
        if shown and not sure:
            raise CheddarError(f"{app.name} opened {shown} instead of {to}, so I haven't typed anything.")
        self.chat = key, to, time.monotonic() + 300
        self.store.set_state("message app", key)
        if not words:
            return f"Here is {to}.", False
        self.keys.write(words)
        self.sleep(0.2)
        self.typed = window, self.keys.front()[1], len(words), app.name, app.send
        quoted = (words if len(words) <= 160 else words[:150].rsplit(" ", 1)[0] + ", and so on").rstrip(".")
        quoted += "" if quoted[-1] in "!?" else "."
        return (f"To {to}: {quoted} Send it?" if sure else f"I can't tell if this is {to}'s chat, so look at the screen first. It says: {quoted} Send it?"), True

    def _whose(self, window, key, wanted):
        """(whose chat is open instead, is it the right one?) as far as the program shows it."""
        until = time.monotonic() + 2.0
        while True:
            title = _whom(self.keys.front()[1])
            if any(told_apart(part, wanted) for part in re.split(r"\s+[-–—|]\s+|\s*\(", title) if part.strip()):
                return "", True
            if key != "discord" or time.monotonic() > until:
                break
            self.sleep(0.25)
        if key == "discord":        # it always says so in its title
            shown = re.search(r"@([^|]+?)(?: - Discord.*)?$", title) or re.match(r"(#[^|]+)\|", title)
            if shown:
                return shown[1].strip(), False
        picture = self.keys.grab(window)
        if picture is None:
            return "", False
        try:
            lines = self.read(picture)
        except CheddarError:
            return "", False
        # The name of an open chat is at the top, right of the list of chats.
        return "", any(told_apart(words, wanted) for words, box in lines if box[3] < 0.17 and box[0] > 0.25)

    def _in_the_message(self, window, wanted):
        """Did the name end up where messages are written, because the keys did something else? Enter would send it to somebody."""
        picture = self.keys.grab(window)
        try:
            lines = self.read(picture) if picture is not None else []
        except CheddarError:
            return False
        flat = lambda words: re.sub(r"\W+", "", reading.plain(words))
        return any(box[1] > 0.85 and box[0] > 0.2 and flat(words) == flat(wanted) for words, box in lines)

    def _still(self, window):
        if self.keys.front()[0] != window:
            raise CheddarError("Another window came to the front, so I stopped typing.")

    # -- and then --------------------------------------------------------------------------------------------------------

    def send(self):
        """Press Enter where it was typed."""
        with self.lock:
            typed, self.typed = self.typed, None
            window, title, _, app, how = typed or (self.keys.front()[0], "", 0, "", ("enter",))
            if not window:
                raise CheddarError("I don't see a window to send anything in.")
            if self.keys.front()[0] != window:
                self.keys.focus(window)
                self.sleep(0.4)
            _, now, program = self.keys.front()
            if SHELLS.match(program):
                raise CheddarError("That's a terminal, so pressing Enter is up to you.")
            if app and _whom(now) != _whom(title) and app == "Discord":
                raise CheddarError("Another chat is open now, so I didn't send it.")
            self.keys.let_go()
            self.keys.press(*how)
            return "Sent." if app else "Done."

    def take_back(self):
        """Delete what was typed, if it's still there."""
        with self.lock:
            typed, self.typed = self.typed, None
            if not typed or not typed[2]:
                return "Okay, I won't send it." if typed else "I haven't typed anything."
            window, title, count, app, _ = typed
            if self.keys.front()[0] != window:
                self.keys.focus(window)
                self.sleep(0.3)
            if app == "Discord" and _whom(self.keys.front()[1]) != _whom(title):
                return "Okay. Another chat is open now, so the text is still in the old one."
            self.keys.let_go()
            self.keys.erase(count)
            return "Okay, I took it out."

    def instead(self, words):
        """Other words in the place of the ones that wait to be sent."""
        typed = self.typed
        if not typed or not typed[2]:
            return None
        self.take_back()
        with self.lock:
            self._still(typed[0])
            self.keys.write(words)
            self.typed = typed[0], typed[1], len(words), typed[3], typed[4]
        return f"It says: {words.rstrip('.')}. Send it?"


def _whom(title):
    """A title without the number of unread messages in front, which changes by itself."""
    return re.sub(r"^\(\d+\)\s*", "", title)
