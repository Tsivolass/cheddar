"""Things Cheddar does by itself: timers, alarms, reminders, and rules such as "when I sit at my desk after 6, open Unity".

A rule is a trigger and a list of steps. The steps come from a fixed list too: an action from `actions`, saying something,
answering a question from memory, the briefing, a greeting, or the guard. Who is there comes from the cameras, so "everyone
left" is a guess: before anything is switched off because of it, Cheddar says so and waits.
"""

import logging
import re
import secrets
import threading
import time
from datetime import datetime, timedelta

from . import CheddarError, actions, text, when

log = logging.getLogger("cheddar")

TICK = 2.0
LATE = 300              # seconds that a rule may still run after its time, for example after Cheddar was started
NOTICE = 60             # seconds between "it looks like everyone left" and acting on it
FACES_FOR = 20          # after somebody came in: seconds to see who it is
AGAIN = 600             # out of a place this long before being there counts anew
RING_AGAIN, RINGS = 25, 8
MOST = 60               # rules, timers and reminders together
QUIET = ["23:00", "08:00"]
EMPTY_FOR = 10          # minutes without anybody in view before it counts as everyone having left

WHO = r"(?P<who>i|we|anyone|anybody|someone|somebody|a person|a stranger|(?:someone|somebody|anyone) (?:you|i) (?:don't|do not) know|[^\W\d]+)"
_GONE = (r"(?:everyone|everybody|we all) (?:leaves?|left|(?:is|are|has|have) (?:gone|left|out)|goe?s? out)|(?:nobody|no one) is (?:home|here|left|in)(?: any ?more)?|"
         r"the (?:house|flat|apartment|home|place) is empty|(?:i|we) (?:leave|left|go out|am out|am gone|go away|head out)(?: (?:the )?(?:home|house|flat|apartment))?|i'm (?:out|gone|away)")
_HOME = WHO + r" (?:come|comes|came|get|gets|arrive|arrives|am|is|are) (?:back home|home|back|in)"
_UP = r"i (?:wake up|get up|am up|am awake|get out of bed)|i'm (?:up|awake)|you (?:first )?see me (?:for the first time|first)(?: (?:today|in the morning|that day))?"
_BE = (r"(?:am|is|are|sit|sits|sit down|sits down|go|goes|come|comes|walk|walks|enter|enters|get|gets|lie|lies|lie down|stand|stands|show up|shows up|arrive|arrives|work|works)"
       r"(?: down)?(?: (?:at|in|into|to|on|near|by|inside|next to))?")
_WINDOW = (rf"(?:,? (?:but )?(?:only )?(?:(?P<way>after|before) (?P<at>{when.CLOCK})|(?:between|from) (?P<a>{when.CLOCK}) (?:and|to|until) (?P<b>{when.CLOCK})"
           rf"|(?P<part>in the (?:morning|afternoon|evening)|at night|when it is dark|after sunset)|(?P<days>on week ?(?:days|ends)|on {when._DAY}s?(?:(?:,| and|, and) (?:on )?{when._DAY}s?)*)))$")
_PARTS = {"in the morning": ("05:00", "12:00"), "in the afternoon": ("12:00", "18:00"), "in the evening": ("18:00", "23:59"), "at night": ("22:00", "05:00")}
_SAY = r"(?:say|announce|tell me(?: that)?|remind me(?: to| about| that| of)?|send me (?:a )?(?:message|alert|notification)(?: saying| that says| that)?|message me(?: that)?)"
_OWN = (rf"(?:{_SAY}|greet|welcome|say hello|(?:give|read) me|brief me|do the|start the|(?:turn|switch) (?:on|off) (?:the )?guard|(?:turn|switch) (?:the )?guard|guard|"
        r"what|who|where|will it|is it going)")
_RING = r"(?:(?:call|phone) me(?: up)?(?: on my (?:phone|mobile|cell))?|(?:call|ring) my (?:phone|mobile|cell))"
_AND = r"(?:,? and then |,? then |, and |,? and |, )"
# Questions a rule may ask. All of them only read what is remembered.
ASKABLE = {"_time", "_status", "_where", "_happened", "_who_was_here", "_anyone", "_dust", "_weather", "_friend_home", "_friend_thing", "_room", "_inside", "_person"}


def flip(words):
    """What Cheddar says back: 'call my mum' becomes 'call your mum'."""
    swap = {"my": "your", "mine": "yours", "me": "you", "i": "you", "i'm": "you're", "myself": "yourself", "am": "are"}
    return " ".join(swap.get(w, w) for w in words.split())


def the_thing(name):
    """'the package', or "Tsiv's mug"."""
    return text.the(text.strip_article(name))


def between(now, after, before):
    """Is it between two times of day? They may go past midnight."""
    clock = now.strftime("%H:%M")
    if after and before and after > before:
        return clock >= after or clock < before
    return (not after or clock >= after) and (not before or clock < before)


def shown(hhmm):
    return text.clock(datetime.strptime(hhmm, "%H:%M"))


class Routines:
    """`tell(message, quiet)` says something out loud, or only writes it down if `quiet`. `alert(message)` reaches phones."""

    def __init__(self, assistant, weather, tell=lambda message, quiet=False: None, alert=lambda message: None, clock=time.time):
        self.assistant, self.store, self.weather = assistant, assistant.store, weather
        self.tell, self.alert, self.clock = tell, alert, clock
        self._lock = threading.RLock()
        self._stop, self._thread = threading.Event(), None
        self.ringing = None         # {"id", "say", "next", "left"} of an alarm or timer that goes off
        self.home = None            # is anybody here? None until that is known
        self.last_person = 0.0
        self.last_asked = 0.0       # when somebody last wanted something from me
        self.leaving = None         # when the rules for leaving will run, after the notice
        self._going = None          # when somebody said they are leaving
        self._arrival = None        # (when, ids of the rules that ran for it)
        self._near, self._there = {}, {}
        self._began = clock()

    @property
    def house(self):
        return self.assistant.house

    # -- the list ----------------------------------------------------------------------------------------------------------

    def rows(self):
        return self.store.get_state("routines", [])

    def rules(self):
        return [r for r in self.rows() if r["sort"] == "rule"]

    def _save(self, rows):
        self.store.set_state("routines", rows)

    def _change(self, number, **changes):
        with self._lock:
            rows = self.rows()
            for row in rows:
                if row["id"] == number:
                    row.update(changes)
            self._save(rows)

    def add(self, sort, trigger, steps, said, window=None, name="", trusted=True):
        with self._lock:
            rows = self.rows()
            same = next((r for r in rows if sort == "rule" and (r["sort"], r["when"], r["steps"], r["window"]) == (sort, trigger, steps, window or {})), None)
            if same:        # asked for twice, and once is enough
                return same
            if len(rows) >= MOST:
                raise CheddarError("That's enough rules and reminders. Delete some first.")
            row = {"id": secrets.token_hex(4), "sort": sort, "when": trigger, "steps": steps, "said": said, "window": window or {}, "name": name,
                   "trusted": trusted, "on": True, "last": self.clock(), "made": self.clock()}
            self._save([*rows, row])
        return row

    def remove(self, number):
        with self._lock:
            rows = self.rows()
            self._save([r for r in rows if r["id"] != number])
            if self.ringing and self.ringing["id"] == number:
                self.ringing = None
            return any(r["id"] == number for r in rows)

    def switch(self, number, on):
        self._change(number, on=on is True, last=self.clock())

    def seed(self):
        """The first time: what most people want, ready to be changed or deleted on the Control page."""
        with self._lock:
            if self.store.get_state("routines") is not None:
                return
            self._save([])
            for said in ("when I come home greet me and turn the guard off",
                         "when everyone leaves turn everything off and turn on the guard",
                         "every morning give me the briefing", "when i say good night turn everything off"):
                made = self.understand(said)
                self.add("rule", made["when"], made["steps"], said, made["window"])

    # -- understanding ---------------------------------------------------------------------------------------------------------

    def steps(self, t):
        """The steps in 'say good night and turn off the lights', or None if some of it isn't something I can do."""
        t = re.sub(r"^(?:then|please|and|you should|cheddar)[, ]+", "", t.strip(" ,.")).strip()
        if not t:
            return None
        places = self.assistant.hands.places() if self.assistant.hands else {}
        ring = re.match(_RING + ",? (?:and|to) ", t) and self._step(t, places)     # what I say on the phone may have an "and" in it
        if ring:
            return ring
        for piece in re.finditer(_AND, t) if re.search(rf"(?:^|{_AND}){_OWN}\b", t) else ():
            left, right = self._step(t[:piece.start()], places), None
            if left:
                right = self.steps(t[piece.end():])
            if left and right:
                return left + right
        return self._step(t, places)

    def _step(self, t, places):
        shown = self.assistant.tools.showing and self.assistant.tools.showing.learned.meant(t)
        if shown:
            self.assistant.tools.showing.learned.fit_for_a_rule(shown)
            return [{"repeat": shown["name"]}]
        desk = self.assistant.tools.desks and self.assistant.tools.desks.meant(t)
        if desk:
            return [{"desk": desk["name"]}]
        if re.fullmatch(r"(?:give me|read me|tell me|do|start|say|brief me with)?(?: ?(?:the|my|a|your))? ?(?:morning |daily )?(?:briefing|update|report)|brief me", t):
            return [{"brief": True}]
        if re.fullmatch(r"(?:greet|welcome|say (?:hello|hi)(?: to)?) ?(?:me|us|them)?(?: back| home)?", t):
            return [{"greet": True}]
        guard = re.fullmatch(r"(?:turn|switch) (on|off) (?:the )?guard(?: mode)?|(?:turn|switch) (?:the )?guard(?: mode)? (on|off)|guard(?: mode)? (on|off)|(guard) the \w+", t)
        if guard:
            return [{"guard": next(g for g in guard.groups() if g) != "off"}]
        question = re.sub(r"^(?:tell me|give me|say|read me) (?=(?:the |what |who |where |if |whether |how )?)", "", t)
        weather = re.fullmatch(r"(?:the )?(?:weather|forecast)(?: forecast)?(?: (?:for )?(today|tomorrow))?|(?:what )?(?:the weather is|is the weather)(?: like)?(?: (today|tomorrow))?", question)
        if weather:
            return [{"ask": "what is the weather" + (" tomorrow" if "tomorrow" in weather.groups() else "")}]
        time_now = re.fullmatch(r"(?:the time|what time it is)", question)
        if time_now or self.assistant.route_of(question) in ASKABLE:
            return [{"ask": "what time is it" if time_now else question}]
        remember = re.fullmatch(r"(?:tell me|remind me) (?P<how>to|not to) (?P<x>.+)", t)
        if remember:
            return [{"say": f"Don't forget to {flip(remember['x'])}." if remember["how"] == "to" else f"Remember not to {flip(remember['x'])}."}]
        ring = re.fullmatch(_RING + r"(?:,? (?:and|to) (?:(?P<how>remind me (?:to|about|that|of)|(?:tell|remind) me(?: that)?|say)(?: that)? (?P<x>.+)|wake me(?: up)?))?", t)
        if ring:
            how, x = ring["how"] or "", ring["x"]
            return [{"call": "Good morning. Time to get up." if not x and "wake" in t else "You asked me to call you." if not x else
                     self._reminder(how, x) if re.match("remind me ", how) else text.capitalize(x if how == "say" else flip(x)) + "."}]
        message = re.fullmatch(r"send me (?:a )?(?:message|alert|notification)(?: saying| that says| that)? (?P<x>.+)|message me (?:that )?(?P<y>.+)", t)
        if message:
            return [{"alert": text.capitalize(flip(message["x"] or message["y"])) + "."}]
        words = re.fullmatch(r"(?P<how>say|announce|tell me(?: that)?|remind me(?: to| about| that| of)?) (?P<x>.+)", t)
        if words:
            if words["how"].startswith("remind"):
                return [{"say": self._reminder(words["how"], words["x"])}]
            return [{"say": text.capitalize(words["x"] if words["how"] in ("say", "announce") else flip(words["x"])) + "."}]
        found = actions.understand(t, places)
        return [{"act": a} for a in found] if found else None

    @staticmethod
    def _reminder(how, what):
        return f"Don't forget to {flip(what)}." if how.endswith(" to") else f"You wanted me to remind you about {flip(what)}." if how.endswith((" about", " of")) else (
            f"A reminder: {flip(what)}.")

    def trigger(self, t):
        """(trigger, window) for 'i sit at my desk after 6', or None. Raises a CheddarError if it is about a place I don't know."""
        t, window = t.strip(" ,"), {}
        for _ in range(3):
            found = re.search(_WINDOW, t)
            if not found or not t[:found.start()]:
                break
            t = t[:found.start()]
            if found["days"]:
                window["days"] = when.days_of(found["days"])
            elif found["part"] in _PARTS:
                window["after"], window["before"] = _PARTS[found["part"]]
            elif found["part"]:
                window["dark"] = True
            elif found["way"]:
                window[found["way"]] = when.usual(found["at"], "evening" if found["way"] == "after" and when.clock(found["at"])[0] < 9 else "")
            else:
                window["after"], window["before"] = when.usual(found["a"]), when.usual(found["b"])
        if None in window.values():
            return None
        if re.fullmatch(_GONE, t):
            return {"kind": "leave"}, window
        game = re.fullmatch(r"(?:i|we) (?P<way>start|begin|am|stop|finish|quit|close|am done|'m done)(?: (?:playing|gaming))?(?: (?:a |any |the |my |with a |with the )?(?:game|games|gaming|playing))?|(?:a|the|my) game (?P<b>starts|begins|ends|stops|is over)", t)
        if game and re.search(r"gam|play", t):
            return {"kind": "game", "way": "stop" if re.search(r"stop|finish|quit|close|done|ends|over", game["way"] or game["b"]) else "start"}, window
        phrase = re.fullmatch(r"(?:i|someone|somebody|anyone|we) (?:say|says)(?: to you)? ['\"]?(?P<x>.+?)['\"]?|you hear (?P<y>.+)", t)
        if phrase:
            words = re.sub(r"['\",.!?]", "", phrase["x"] or phrase["y"]).strip()
            if self.assistant.means_something(words):
                raise CheddarError(f'"{text.capitalize(words)}" already means something to me. Choose other words.')
            return {"kind": "phrase", "words": words}, window
        if re.fullmatch(_UP, t):
            return {"kind": "first", "who": "me", "days": []}, window
        if re.fullmatch(r"it (?:gets|is|becomes) dark(?: outside)?|the sun (?:sets|goes down)|it is sunset|sunset", t):
            return {"kind": "sun", "way": "sunset", "days": []}, window
        if re.fullmatch(r"it (?:gets|becomes) light(?: outside)?|the sun (?:rises|comes up)|it is sunrise|sunrise", t):
            return {"kind": "sun", "way": "sunrise", "days": []}, window
        at = re.fullmatch(rf"(?:it is|the clock (?:says|shows|strikes)|it gets to) ({when.CLOCK})", t)
        if at and when.usual(at[1]):
            return {"kind": "time", "at": when.usual(at[1]), "days": []}, window
        home = re.fullmatch(_HOME, t)
        if home and self._who(home["who"]):
            return {"kind": "arrive", "who": self._who(home["who"])}, window
        away = re.fullmatch(WHO + r" (?:leave|leaves|left|get up from|gets up from|walk away from|am not at|am not in) (?:the |my |our )?(?P<x>.+)", t)
        if away and self._who(away["who"]) and self._where(away["x"]):
            return {"kind": "seen", "way": "gone", "who": self._who(away["who"]), "where": self._where(away["x"])}, window
        seen = (re.fullmatch(WHO + rf" {_BE} (?:the |my |our |a )?(?P<x>.+)", t) or
                re.fullmatch(r"you see (?P<who>me|\w+|(?:someone|somebody) you don't know) (?:at|in|on|near|by) (?:the |my )?(?P<x>.+)", t))
        if seen and self._who(seen["who"]):
            place = self._where(seen["x"])
            if place:
                return {"kind": "seen", "way": "there", "who": self._who(seen["who"]), "where": place}, window
            if self.house and not re.search(r"\b(?:gone|missing|away)\b", t):
                raise CheddarError(f"I don't have a camera called {seen['x']}. Mine are: "
                                   f"{text.join(sorted({n for w in self.house.watchers for n in (w.name, w.room)}))}. You can rename them on the Settings page.")
        thing = (re.fullmatch(r"(?:my |the |a |an )?(?P<x>.+?) (?P<way>is gone|are gone|disappears?|goes? missing|is missing|are missing|(?:is|are) taken|shows? up|appears?|(?:is|are) back|turns? up)", t) or
                 re.fullmatch(r"you see (?:my |the |a |an )?(?P<x>.+?)(?P<way>)", t) or re.fullmatch(r"(?:i|someone|somebody|anyone) (?P<way>takes?|picks? up) (?:my |the |a |an )?(?P<x>.+)", t))
        if thing:
            gone = bool(re.search(r"gone|disapp|missing|taken|take|pick", thing["way"]))
            return {"kind": "thing", "way": "gone" if gone else "there", "name": thing["x"]}, window
        return None

    def _who(self, words):
        """'me', 'anyone', 'stranger' or the name of a face, or None."""
        if words in ("i", "me"):
            return "me"
        if words in ("we", "anyone", "anybody", "someone", "somebody", "a person"):
            return "anyone"
        if "stranger" in words or " know" in words:
            return "stranger"
        return next((n for n in self.store.faces() if text.same_exact(n, words)), None)

    def _where(self, words):
        """The name of a camera or room, or None."""
        if not self.house:
            return None
        bare = lambda n: re.sub(r"\s*\b(?:camera|cam|room)\b\s*", " ", n).strip() or n
        words = text.strip_article(words)
        names = [w.name for w in self.house.watchers] + [r.name for r in self.house.rooms]
        return next((n for n in names if n == words), None) or next((n for n in names if text.same_exact(bare(n), bare(words))), None)

    def understand(self, t):
        """{"sort", "when", "steps", "window", "said"} if this sentence asks for something to happen later, else None."""
        t = t.strip(" .,!?").lower()
        if re.match(r"remind me (?:to take|to bring|about) .+ (?:when|if|before) (?:i|we) (?:leave|go out|go)\b", t):
            return None     # that is about seeing it left behind, not about a rule
        t = re.sub(r"^wake me(?: up)?(?P<a>.*?) (?:by|with|on) (?:a |my |the )?(?:phone(?: call)?|call)\b", r"call me and wake me up\g<a>", t)
        now = datetime.fromtimestamp(self.clock())
        made = self._timer(t, now)
        if made:
            return made
        # "when ..., ..." and "... when ..."
        head = re.match(r"(?:when|whenever|if|every time|each time|as soon as|once|the moment)(?: that)? (?P<x>.+)", t)
        problem = None
        if head:
            rest = head["x"]
            cuts = [m for m in re.finditer(r",? then |, | ", rest)]
            cuts.sort(key=lambda m: (m[0] == " ", m.start()))
            for cut in cuts:
                if problem and cut[0] == " ":
                    break  # the comma was the right place, and that part can't be done
                try:
                    found = self._rule(rest[:cut.start()], rest[cut.end():], t)
                except CheddarError as error:
                    problem = problem or error
                    continue
                if found:
                    return found
        for cut in re.finditer(r",? (?:when|whenever|every time|each time|as soon as|if)(?: that)? ", t):
            found = self._rule(t[cut.end():], t[:cut.start()], t)
            if found:
                return found
        for moment, rest in when.split(t, now):
            steps = self.steps(rest)
            if steps and isinstance(moment, dict):
                return {"sort": "rule", "when": moment, "steps": steps, "window": {}, "said": t}
            if steps and all(s.keys() & {"act", "say", "alert", "call", "guard", "repeat", "desk"} for s in steps):
                sort = "reminder" if "say" in steps[0] and rest.startswith("remind") else "later"
                return {"sort": sort, "when": {"kind": "once", "at": moment.timestamp()}, "steps": steps, "window": {}, "said": rest}
        if problem:
            raise problem
        return None

    def _rule(self, trigger, rest, said):
        if re.fullmatch(r"(?:tell|warn|alert|notify) me(?: about it)?|let me know|say so", rest.strip(" ,")):
            found = self.trigger(trigger)
            w = found and found[0]
            steps = w and [{"say": f"I can see {the_thing(w['name'])} now." if w["way"] == "there" else f"I can't see {the_thing(w['name'])} any more."}
                           if w["kind"] == "thing" else {"say": self.describe({"when": w, "window": {}}).replace("When ", "Heads up: ", 1) + "."}]
        else:
            steps = self.steps(rest)
        found = steps and self.trigger(trigger)
        if found and found[0]["kind"] == "leave":       # nobody is there to hear it
            steps = [{"alert": s["say"]} if "say" in s else s for s in steps]
        return {"sort": "rule", "when": found[0], "steps": steps, "window": found[1], "said": said} if found else None

    def _timer(self, t, now):
        """Timers, alarms and reminders with the time in the middle."""
        make = lambda sort, at, say, name="", said=t: {"sort": sort, "when": {"kind": "once", "at": at.timestamp()}, "steps": [{"say": say}], "window": {}, "said": said,
                                                       "name": name}
        found = (re.fullmatch(rf"(?:set|start|make|create|put on)? ?(?:me )?(?:a |an |the |another )?(?:(?P<name>.+?) )?timer (?:for|of) (?P<span>{when.SPAN})(?: (?:for|called|named) (?:the |my )?(?P<for>.+))?", t) or
                 re.fullmatch(rf"(?:set|start|make|create)? ?(?:a |an |the |another )?(?P<span>{when.SPAN})(?P<name>) timer(?: (?:for|called|named) (?:the |my )?(?P<for>.+))?", t) or
                 re.fullmatch(rf"(?:set|start|make|create)? ?(?:a |an |the |another )?(?P<span>(?:{when.N})[ -]minutes?)(?P<name>)(?P<for>) timer", t) or
                 re.fullmatch(rf"time (?P<span>{when.SPAN})(?P<name>)(?P<for>)", t))
        if found:
            seconds, name = when.span(found["span"].replace("-", " ")), found["name"] or found["for"] or ""
            if not 1 <= seconds <= 7 * 86400:
                raise CheddarError("I can't time that long.")
            return make("timer", now + timedelta(seconds=seconds), f"Your {name + ' ' if name else ''}timer is done.", name)
        alarm = re.fullmatch(r"(?:set|make|create|put on)? ?(?:an |the |my )?alarm (?:for |to )?(?P<x>.+)|wake me(?: up)? (?P<y>.+)", t)
        if alarm:
            words = alarm["x"] or alarm["y"]
            words = words if re.match(r"(?:at|in|every|on|tomorrow|today|by|tonight)\b", words) else "at " + words
            part = "" if re.search(r"[ap]\.?m|in the|night|every|^in\b", words) or not alarm["y"] else " in the morning"
            for moment, _ in when.split("x " + words + (part if re.search(rf"{when.CLOCK}$", words) else ""), now) or when.split("x " + words, now):
                say = "Good morning. Time to get up." if alarm["y"] else "Your alarm."
                if isinstance(moment, dict):
                    if moment["kind"] == "time":
                        return {"sort": "alarm", "when": moment, "steps": [{"say": say}], "window": {}, "said": t, "name": ""}
                    continue
                return make("alarm", moment, say)
            return None
        # "remind me in 20 minutes to call mum", "remind me tomorrow at 9 about the bill"
        middle = re.fullmatch(rf"remind me (?P<when>{when.OFTEN}|{when.ONCE}) (?P<how>to|about|that|of) (?P<x>.+)", t)
        if middle:
            for moment, _ in when.split("x " + middle["when"], now):
                say = self._reminder("remind me " + middle["how"], middle["x"])
                if isinstance(moment, dict):
                    return {"sort": "rule", "when": moment, "steps": [{"say": say}], "window": {}, "said": t}
                return make("reminder", moment, say, said=f"remind me {middle['how']} {middle['x']}")
        # "call me in 20 minutes and say get up"
        ring = re.fullmatch(rf"(?P<ring>{_RING}) (?P<when>{when.OFTEN}|{when.ONCE}),? (?P<x>(?:and|to) .+)", t)
        steps = ring and self._step(f"{ring['ring']} {ring['x']}", {})
        for moment, _ in when.split("x " + ring["when"], now) if steps else ():
            if isinstance(moment, dict):
                return {"sort": "rule", "when": moment, "steps": steps, "window": {}, "said": t}
            return {"sort": "later", "when": {"kind": "once", "at": moment.timestamp()}, "steps": steps, "window": {}, "said": t}
        return None

    # -- saying what there is ------------------------------------------------------------------------------------------------------

    def describe(self, row):
        """'Every weekday at 8:00 AM', 'When you are at the desk after 6:00 PM'."""
        w, window = row["when"], row["window"]
        days = w.get("days") or window.get("days") or []
        which = "every day" if not days else "on weekdays" if days == [0, 1, 2, 3, 4] else "on weekends" if days == [5, 6] else (
            "on " + text.join(f"{text.capitalize(when.DAYS[d])}s" for d in days))
        who = {"me": "you", "anyone": "someone", "stranger": "someone I don't know"}.get(w.get("who"), text.capitalize(w.get("who") or ""))
        be = "are" if who == "you" else "is"
        kind = w["kind"]
        if kind == "once":
            return text.capitalize(self.at(w["at"]))
        if kind == "time":
            words = f"{which} at {shown(w['at'])}"
        elif kind == "sun":
            words = f"at {w['way']} {which if days else 'every day'}"
        elif kind == "first":
            words = "in the morning, when I first see you"
        elif kind == "leave":
            words = "when everyone has left"
        elif kind == "arrive":
            words = f"when {who} {'come' if who == 'you' else 'comes'} home"
        elif kind == "seen":
            words = f"when {who} {be if w['way'] == 'there' else 'leave' if who == 'you' else 'leaves'}{' at' if w['way'] == 'there' else ''} {text.the(w['where'])}"
            words = words.replace(" at the ", " in the ") if self.house and w["where"] in [r.name for r in self.house.rooms] else words
        elif kind == "game":
            words = f"when you {'start' if w['way'] == 'start' else 'stop'} playing a game"
        elif kind == "phrase":
            words = f'when you say "{w["words"]}"'
        else:
            words = f"when {'I see' if w['way'] == 'there' else 'I no longer see'} {text.the(w['name'])}"
        after, before = window.get("after"), window.get("before")
        if after and before:
            words += f" between {shown(after)} and {shown(before)}"
        elif after or before:
            words += f" {'after' if after else 'before'} {shown(after or before)}"
        if window.get("dark"):
            words += " while it's dark outside"
        if days and kind not in ("time", "sun"):
            words += " " + which
        return text.capitalize(words)

    def at(self, stamp):
        """'in 5 minutes', 'at 9:00 PM', 'tomorrow at 9:00 AM'."""
        then, now = datetime.fromtimestamp(stamp), datetime.fromtimestamp(self.clock())
        left = stamp - self.clock()
        if left < 3570:
            return "in " + self.left(left)
        days = (then.date() - now.date()).days
        day = "" if days == 0 else "tomorrow " if days == 1 else f"on {then:%A} " if days < 7 else f"on {then:%B} {then.day} "
        return f"{day}at {text.clock(then)}"

    @staticmethod
    def left(seconds):
        seconds = max(1, round(seconds))
        if seconds < 90:
            return text.pluralize(seconds, "second")
        minutes = round(seconds / 60)
        hours, rest = divmod(minutes, 60)
        if not hours:
            return text.pluralize(minutes, "minute")
        return text.pluralize(hours, "hour") + (f" and {text.pluralize(rest, 'minute')}" if rest else "")

    def does(self, row):
        """What a rule does, in words."""
        out = []
        for step in row["steps"]:
            if "act" in step:
                out.append(self._act_words(step["act"]))
            elif "say" in step:
                out.append(f'say "{step["say"].rstrip(".")}"')
            elif "call" in step:
                out.append(f'call your phone and say "{step["call"].rstrip(".")}"')
            elif "alert" in step:
                out.append(f'send your phone "{step["alert"].rstrip(".")}"')
            elif "repeat" in step:
                out.append(f'do "{step["repeat"]}"')
            elif "desk" in step:
                out.append(f"bring back your {step['desk']} setup")
            elif "ask" in step:
                out.append("tell you the weather" + (" for tomorrow" if "tomorrow" in step["ask"] else "") if "weather" in step["ask"] else f'answer "{step["ask"]}"')
            else:
                out.append("give you the briefing" if "brief" in step else "say hello" if "greet" in step else f"turn the guard {'on' if step['guard'] else 'off'}")
        return text.join(out)

    def _act_words(self, a):
        hands = self.assistant.hands
        where = f" on {hands.called(a['on'])}" if hands and a.get("on") not in (None, "here", "spotify") else ""
        what, way, do = a.get("what", ""), a.get("way", ""), a["do"]
        if do == "everything off":
            return "turn off the music, the TV and the lights"
        if do == "power":
            verb = {"on": "turn on", "off": "turn off", "sleep": "put to sleep", "lock": "lock", "screen off": "turn off the screen of"}.get(way, way)
            return f"{verb} {hands.called(a.get('on')) if hands else 'the computer'}"
        if do == "light":
            how = {"set": ""}.get(way, way)
            level = f" to {a['level']} percent" if "level" in a else ""
            name = text.the(what + " lights") if what else "the lights"
            return f"turn {how} {name}" if way in ("on", "off") else f"make {name} {a.get('colour') or how}{level}".strip()
        words = {"open": f"open {what}", "close": f"close {what}", "switch": f"switch to {what}", "visit": f"open {what}", "search": f"search for {what}",
                 "youtube": f"play {what} on YouTube", "music": f"play {what or 'music'} on Spotify", "media": {"play": "play", "pause": "pause the music"}.get(way, way),
                 "volume": f"set the volume to {a.get('level')} percent" if way == "set" else f"turn the volume {way}" if way in ("up", "down") else way,
                 "input": f"switch the TV to {what}", "show": f'show "{what}"', "minimise": "show the desktop", "screenshot": "take a screenshot"}.get(do, do)
        return words + where

    def confirm(self, row):
        """What to say after making it."""
        if row["sort"] == "timer":
            return f"{text.capitalize(self.left(row['when']['at'] - self.clock()))}{', ' + row['name'] if row['name'] else ''}. Starting now."
        if row["sort"] == "alarm":
            return f"I'll wake you {self.describe(row)[0].lower() + self.describe(row)[1:]}." if "get up" in row["steps"][0]["say"] else (
                f"Your alarm is set: {self.describe(row)[0].lower() + self.describe(row)[1:]}.")
        if row["sort"] == "reminder":
            return f"I'll remind you {self.at(row['when']['at'])}."
        extra = ""
        w = row["when"]
        if w["kind"] == "sun" and not self.weather.city or any("weather" in s.get("ask", "") for s in row["steps"]) and not self.weather.city:
            extra = " Tell me your town for that. Say: my city is, and its name."
        elif w.get("who") == "me" and not self.store.get_state("owner", ""):
            extra = " I don't know your face yet, so until then anybody counts."
        elif w["kind"] in ("leave", "arrive", "seen", "first", "thing") and not self.house:
            extra = " I need a camera for that, and I don't have one right now."
        return f"Okay. {self.describe(row)}, I'll {self.does(row)}.{extra}"

    def find(self, words, sorts):
        """The rows that somebody means by 'pasta', 'number 2' or ''."""
        rows = [r for r in self.rows() if r["sort"] in sorts]
        number = re.fullmatch(r"(?:number )?(\d+|one|two|three|four|five|six|seven|eight|nine|ten)", words)
        if number:
            n = when.count(number[1])
            return rows[n - 1:n]
        if not words:
            return rows
        asked = set(text.tokens(words))
        score = lambda r: len(asked & set(text.tokens(f"{r['said']} {r['name']} {self.describe(r)} {self.does(r)}"))) / max(1, len(asked))
        best = max(map(score, rows), default=0)
        return [r for r in rows if score(r) == best] if best >= 0.5 else []

    # -- the loop ----------------------------------------------------------------------------------------------------------------------

    def start(self):
        self.seed()
        self._thread = threading.Thread(target=self._run, name="routines", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(5)

    def _run(self):
        while not self._stop.wait(TICK):
            try:
                self.tick()
            except Exception:       # one bad rule must not stop the alarm clock
                log.exception("the routines had a problem")

    @property
    def quiet_hours(self):
        """["23:00", "08:00"], or None if I may speak at night."""
        return self.store.get_state("quiet", QUIET)

    def quiet(self):
        hours = self.quiet_hours
        return bool(hours) and between(datetime.fromtimestamp(self.clock()), *hours)

    def heard(self):
        """Somebody just talked to me, so somebody is here. Returns True if that also ended an alarm."""
        self.last_person = self.last_asked = self.clock()
        with self._lock:
            rang, self.ringing = self.ringing, None
        return rang is not None

    def busy(self):
        """Would it be a bad moment to restart?"""
        now = self.clock()
        return bool(self.ringing or self.leaving or now - self.last_asked < 1800 or
                    any(r["on"] and r["when"]["kind"] == "once" and r["when"]["at"] < now + 180 for r in self.rows()))

    def tick(self):
        now = self.clock()
        self._ring(now)
        self._presence(now)
        moment = datetime.fromtimestamp(now)
        for row in self.rows():
            if not row["on"]:
                continue
            kind = row["when"]["kind"]
            if kind == "once":
                if now >= row["when"]["at"]:
                    self._once(row, now)
            elif kind in ("time", "sun"):
                due = self._due(row, moment)
                if due and row["last"] < due.timestamp() <= now < due.timestamp() + LATE:
                    self._change(row["id"], last=now)
                    self._fire(row, now)
            elif kind not in ("phrase", "game") and self._event(row, now, moment):
                self._change(row["id"], last=now)
                self._fire(row, now)

    def _due(self, row, moment):
        w = row["when"]
        if not self._allowed(row, moment):
            return None
        if w["kind"] == "sun":
            at = self.weather.sun(w["way"])
            return at and moment.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
        hour, minute = map(int, w["at"].split(":"))
        return moment.replace(hour=hour, minute=minute, second=0, microsecond=0)

    def _allowed(self, row, moment):
        """Do the conditions of a rule hold right now?"""
        window = row["window"]
        days = row["when"].get("days") or window.get("days")
        if days and moment.weekday() not in days or not between(moment, window.get("after"), window.get("before")):
            return False
        if window.get("dark"):
            down, up = self.weather.sun("sunset"), self.weather.sun("sunrise")
            clock = moment.strftime("%H:%M")
            return clock >= (f"{down:%H:%M}" if down else "19:00") or clock < (f"{up:%H:%M}" if up else "07:00")
        return True

    def _once(self, row, now):
        self.remove(row["id"])
        late = now - row["when"]["at"] > LATE
        if late and row["sort"] == "later":
            self.tell(f"I was off when I should have done this: {self.does(row)}. So I left it.", quiet=True)
        elif late:
            self.tell(f"While I was off, at {text.clock(datetime.fromtimestamp(row['when']['at']))}: {row['steps'][0]['say']}")
        else:
            self._fire(row, now)

    def _fire(self, row, now):
        if row["sort"] in ("timer", "alarm"):
            self.ringing = {"id": row["id"], "say": row["steps"][0]["say"], "next": now, "left": RINGS}
            self._ring(now)
            return
        urgent = row["sort"] == "reminder"
        threading.Thread(target=self.perform, args=(row["steps"], urgent, row.get("trusted", False)), name="routine", daemon=True).start()

    def _ring(self, now):
        ringing = self.ringing
        if ringing and now >= ringing["next"]:
            ringing["left"] -= 1
            ringing["next"] = now + RING_AGAIN
            if ringing["left"] <= 0:
                self.ringing = None
            self.tell(ringing["say"])
            if ringing["left"] == RINGS - 1:
                self.alert(ringing["say"])

    # -- who is here ---------------------------------------------------------------------------------------------------------------------

    def _presence(self, now):
        """Keep `home` up to date, and run what belongs to leaving and coming home."""
        rooms = self.house.rooms if self.house and not self.store.ghost else []
        seen = any(r.presence.here and r.lit for r in rooms)
        idle = self.assistant.hands.computer.idle() if self.assistant.hands else None
        used = idle is not None and idle < 60
        if self.home and seen and self.assistant.outings:
            said = self.assistant.outings.at_the_door(now)
            if said:
                self.tell(said)
        if self.home and seen and self.assistant.tools.household:
            said = self.assistant.tools.household.on_the_way(at_the_door=True)
            if said:
                self.tell(said)
        if self._going:             # they said so, but are still tying their shoes
            if now - self._going < 300 and (seen or used or now - self._going < 30):
                return
            self._going = None
        if seen or used:
            self.last_person = max(self.last_person, now)
        present = now - self.last_person < 5
        if present:
            self.leaving = None
            if self.home is None:
                before = self.store.get_state("home", {})
                self.home = before.get("here", True)
            if not self.home:
                self._set_home(True, now)
            self._welcome(now)
            return
        if self.home is not True or not rooms:
            if not self.home:
                self._arrival = None
            return
        night = self.quiet_hours or QUIET
        dark = any(r.cameras and not r.lit for r in rooms)
        if not any(r.lit for r in rooms) or dark and between(datetime.fromtimestamp(now), *night):
            return      # maybe asleep. I can't see, so I don't know
        if now - self.last_person < self.store.get_state("empty_for", EMPTY_FOR) * 60:
            return
        self._goodbye(now, asked=False)

    def _set_home(self, here, now):
        before = self.store.get_state("home", {})
        outings = self.assistant.outings
        if outings and not here:
            left_behind = [r for r in outings.forgotten() if not r["important"]]    # an alert about those comes by itself
            outings.left(now)
            if left_behind and before.get("here", True):
                self.alert(outings.words(left_behind))
        if not here and before.get("here", True) and self.assistant.tools.household:
            said = self.assistant.tools.household.on_the_way()
            if said:
                self.alert(said)
        self.home = here
        self.store.set_state("home", {"here": here, "at": now, "was": before.get("at", 0.0)})
        self._arrival = (now, set()) if here else None

    def _goodbye(self, now, asked):
        """Everyone left: for sure because somebody said so, or probably because nobody is in view."""
        moment = datetime.fromtimestamp(now)
        rules = [r for r in self.rows() if r["on"] and r["when"]["kind"] == "leave" and self._allowed(r, moment)]
        if rules and not asked:
            if self.leaving is None:
                self.leaving = now + NOTICE
                self.tell("It looks like everyone left, so in a minute I'll switch things off. Say anything if you're still here.")
                return
            if now < self.leaving:
                return
        self.leaving = None
        self._set_home(False, now)
        for row in rules:
            self._fire(row, now)

    def gaming(self, on):
        """A game started, or it is over."""
        now = self.clock()
        for row in self.rows():
            if row["on"] and row["when"]["kind"] == "game" and row["when"]["way"] == ("start" if on else "stop") and self._allowed(row, datetime.fromtimestamp(now)):
                self._change(row["id"], last=now)
                self._fire(row, now)

    def goodbye(self):
        """Somebody said they are leaving."""
        self.last_person, self._going = 0.0, self.clock()
        self._goodbye(self._going, asked=True)

    def came_home(self):
        self.last_person, self._going = self.clock(), None
        self._set_home(True, self.clock())

    def _seen_names(self, now, place=None):
        """(names, strangers, count) of the people in view, everywhere or in one room or at one camera."""
        names, stranger, count = set(), False, 0
        for r in self.house.rooms:
            for w in r.lit:
                if place and place not in (w.name, r.name):
                    continue
                names |= {n for _, n in w.identities if n}
                count += len(w.people)
            if not place or place == r.name:
                names |= {n for n, at in r.recognised_at.items() if now - at < FACES_FOR}
                stranger |= r.stranger
        return names, stranger, count

    def _is(self, who, names, stranger, count):
        owner = self.store.get_state("owner", "")
        if who == "stranger":
            return stranger
        if who == "anyone" or who == "me" and not owner:
            return count > 0
        return (owner if who == "me" else who) in names

    def _welcome(self, now):
        """After somebody came home: the rules for them, as soon as it is clear who it is."""
        if not self._arrival or now - self._arrival[0] > AGAIN:
            return
        began, done = self._arrival
        seen = self._seen_names(now) if self.house and not self.store.ghost else (set(), False, 1)
        moment = datetime.fromtimestamp(now)
        for row in self.rows():
            if not row["on"] or row["when"]["kind"] != "arrive" or row["id"] in done or not self._allowed(row, moment):
                continue
            who = row["when"]["who"]
            if self._is(who, *seen) and (seen[0] or seen[1] or now - began >= FACES_FOR):
                done.add(row["id"])
                self._fire(row, now)

    def _event(self, row, now, moment):
        """Did what this rule waits for just happen?"""
        w, number = row["when"], row["id"]
        if self.store.ghost or not self.house or w["kind"] not in ("seen", "first", "thing"):
            return False
        if w["kind"] == "thing":
            found = [r for r in self.store.objects(visible=True) if text.match_strength(w["name"], r["name"]) == text.STRONG or text.same_exact(w["name"], r["label"] or "")]
            there, before = bool(found), self._there.get(number)
            if before is None or before[0] != there:
                self._there[number] = before = (there, now, before is None)
            settled = now - before[1] >= (30 if w["way"] == "gone" else 0)
            if before[2] or there != (w["way"] == "there") or not settled:
                return False
            self._there[number] = (there, before[1], True)      # said once
            return self._allowed(row, moment)
        if w["kind"] == "first":
            if datetime.fromtimestamp(row["last"]).date() == moment.date() and row["last"] > row["made"]:
                return False
            window = row["window"]
            if not between(moment, window.get("after", "05:00"), window.get("before", "12:00")) or not self._allowed({**row, "window": {}}, moment):
                return False
            return self._is(w["who"], *self._seen_names(now))
        there = self._is(w["who"], *self._seen_names(now, w["where"]))
        last, told = self._near.get(number, (None, False))
        if there:
            self._near[number] = (now, told)
            if w["way"] == "there" and self._allowed(row, moment) and not told:
                self._near[number] = (now, True)
                # Whoever is there while Cheddar starts was there before.
                return last is not None or now - self._began > 60
            return False
        if last is None:
            return False
        if w["way"] == "gone" and now - last > 45:
            self._near.pop(number)
            return self._allowed(row, moment)
        if now - last > AGAIN:
            self._near[number] = (last, False)
        return False

    # -- doing it --------------------------------------------------------------------------------------------------------------------------

    def phrase(self, t):
        """The rules that somebody calls by these words."""
        t = re.sub(r"['\",.!?]", "", t)
        moment = datetime.fromtimestamp(self.clock())
        return [r for r in self.rows() if r["on"] and r["when"]["kind"] == "phrase" and r["when"]["words"] == t and self._allowed(r, moment)]

    def perform(self, steps, urgent=False, trusted=True):
        """Run the steps and say what there is to say."""
        said, failed = [], []
        for step in steps:
            try:
                words = self._perform(step, trusted)
                if words:
                    said.append(words)
            except CheddarError as error:
                failed.append(str(error))
            except Exception:
                log.exception("a step of a rule failed")
                failed.append("Something went wrong inside me while doing one of my rules.")
        quiet = self.quiet() and not urgent
        if said:
            self.tell(" ".join(said), quiet=quiet)
        if failed:      # not out loud: nobody asked just now, and a missing lamp would complain every evening
            self.tell(" ".join(dict.fromkeys(failed)), quiet=not urgent)
        if urgent and said:
            self.alert(" ".join(said))

    def _perform(self, step, trusted):
        if "act" in step:
            if not self.assistant.hands:
                raise CheddarError("I can't control anything in this mode.")
            words = self.assistant.hands.do(step["act"], trusted)
            return words if step["act"]["do"] in ("youtube", "music", "power", "show", "playing", "health", "open") else ""
        if "say" in step:
            return step["say"]
        if "alert" in step:
            self.alert(step["alert"])
            return ""
        if "call" in step:
            if not self.assistant.tools.phones:
                raise CheddarError("I can't do that in this mode.")
            try:
                self.assistant.tools.phones.tell(step["call"])
            except CheddarError:
                self.alert(step["call"])
                return step["call"]     # no phone to ring, so at least here
            return ""
        if "ask" in step:
            return self.assistant.handle(step["ask"]).spoken
        if "repeat" in step:
            if not self.assistant.tools.showing:
                raise CheddarError("I can't do that in this mode.")
            self.assistant.tools.showing.learned.by_rule(step["repeat"], trusted)
            return ""
        if "desk" in step:
            if not self.assistant.tools.desks:
                raise CheddarError("I can't do that in this mode.")
            self.assistant.tools.desks.by_rule(step["desk"], trusted)
            return ""
        if "guard" in step:
            self.store.set_state("guard", step["guard"])
            return ""
        return self.briefing() if "brief" in step else self.greeting()

    # -- what to say ------------------------------------------------------------------------------------------------------------------------

    def _name(self):
        """The one who is most likely listening, or ''."""
        owner = self.store.get_state("owner", "")
        if self.house and not self.store.ghost:
            names = self._seen_names(self.clock())[0]
            if len(names) == 1:
                return text.capitalize(next(iter(names)))
            if owner not in names:
                return ""
        return text.capitalize(owner)

    def hello(self):
        hour = datetime.fromtimestamp(self.clock()).hour
        name = self._name()
        return ("Good morning" if 4 <= hour < 12 else "Good afternoon" if hour < 18 and hour >= 12 else "Good evening") + (f", {name}." if name else ".")

    def _strangers(self, since):
        """What to know about people nobody introduced, from the visits."""
        came = [v for v in self.store.visits("", since=since) if v["came"] >= since]
        if not came:
            return ""
        first = came[-1]
        when_ = text.clock(datetime.fromtimestamp(first["came"]))
        more = f", and {text.number(len(came) - 1)} more {'time' if len(came) == 2 else 'times'}" if len(came) > 1 else ""
        return f"Someone I don't know was in the {first['room']} at {when_}{more}."

    def greeting(self):
        """'Welcome back, Tsiv. You were out for 3 hours. ...'"""
        name, home = self._name(), self.store.get_state("home", {})
        out = [f"Welcome back{', ' + name if name else ''}."]
        away = home.get("at", 0) - home.get("was", 0) if home.get("was") else 0
        if 1800 <= away < 14 * 86400:
            out.append(f"You were out for {self.left(round(away / 1800) * 1800)}." if away < 86400 else f"You were away for {text.pluralize(round(away / 86400), 'day')}.")
            strangers = self._strangers(home["was"] + 60) if home["was"] + 60 < home["at"] - 120 else ""
            out.append(re.sub(r"^Someone", "While you were out, someone", strangers))
        return " ".join(o for o in out if o)

    def briefing(self):
        now = datetime.fromtimestamp(self.clock())
        out = [self.hello(), f"It's {text.clock(now)} on {now:%A} {now.day} {now:%B}."]
        if self.weather.city:
            try:
                out.append(self.weather.words())
            except CheddarError as error:
                out.append(str(error))
        end = now.replace(hour=23, minute=59, second=59).timestamp()
        today = sorted((r for r in self.rows() if r["when"]["kind"] == "once" and r["sort"] == "reminder" and r["when"]["at"] <= end), key=lambda r: r["when"]["at"])
        if today:
            out.append("Today: " + "; ".join(f"at {text.clock(datetime.fromtimestamp(r['when']['at']))}, {flip(re.sub(r'^remind me (?:to|about|that|of) ', '', r['said']))}" for r in today[:4]) + ".")
        agenda = self.assistant.agenda
        if agenda:
            events = [agenda.words(e) for e in agenda.between(self.clock(), end)]
            if events:
                out.append("On your calendar: " + "; ".join(events[:4]) + ("." if len(events) <= 4 else f"; and {len(events) - 4} more."))
        born = [f["who"] for f in self.store.facts() if f["day"] == now.strftime("%m-%d")]
        out += ["Happy birthday!" if who == "you" else f"It's {who if who[:1].isupper() else 'your ' + who}'s birthday." for who in born]
        if self.assistant.tools.nightbuild:
            out.append(self.assistant.tools.nightbuild.news())
        if not self.store.ghost:
            out.append(self._strangers(now.replace(hour=0, minute=0, second=0).timestamp()))
            keep = [r for r in self.store.objects() if r["important"] and r["place"]][:3]
            if keep:
                out.append("Before you go: " + "; ".join(f"{r['name']} {text.be(r['name'])} {self.assistant._spot(r)}" for r in keep) + ".")
        return " ".join(o for o in out if o)
