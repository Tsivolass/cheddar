"""Two Cheddars in one room: only the one that hears best answers "hey Cheddar".

When one of them heard its name, it asks the others that both sides switched this on for. They tell each other when a sentence began and
ended and how clear it was, never what was said. If they heard the same moment, the clearer one answers. So that never both answer and
never nobody, one of every two, the one with the smaller number, is the judge: it decides under a lock and stays with it.

Computers' clocks differ, so times are sent as "so many seconds ago", counted from when the message arrives.
"""

import logging
import math
import queue
import threading
import time

from . import CheddarError, text

log = logging.getLogger("cheddar")

SAME = 0.6              # seconds that beginnings, and ends, may lie apart for it to be the same sentence. Two microphones never hear them quite alike
QUICKLY = 0.4           # seconds to wait for an answer. After that I answer the user myself
WORKING = 2.5           # seconds that the other one gets to find out what it heard
NOTICED, SLOWER = 1.1, 0.25     # seconds after its end that everybody has noticed a sentence, and how long to wait for that when asked
LOOK_EVERY = 60
LATELY = 150            # only those who were there within this many seconds are asked, so nobody else ever makes the user wait
KEPT = 30               # seconds
SETTLE = 15             # seconds after another Cheddar spoke before I ask whether only one of us should answer. It may be asking just that
OFFER_AGAIN = 600
QUESTION = "There's another Cheddar here. Shall only the nearest of us answer?"


class Moment:
    """A sentence that I heard. `state`: working (I don't know yet what it is), other (not for a Cheddar), wake (I'd answer), mine (I answer) or
    theirs (another one does)."""

    def __init__(self, together, begin, end, clear, sure):
        self.together, self.begin, self.end, self.clear = together, begin, end, math.inf if sure else clear     # `sure`: they talk to me already
        self.state, self.left_to, self.whose = "working", "", ""

    def mine(self):
        return self.together.decide(self)

    def over(self):
        """Nobody has to wait for me any longer."""
        with self.together.changed:
            if self.state == "working":
                self.state = "other"
            self.together.changed.notify_all()


class Together:
    def __init__(self, assistant, kit, clock=time.time):
        self.assistant, self.kit, self.clock = assistant, kit, clock
        self.friends, self.store = assistant.friends, assistant.store
        self.changed = threading.Condition()        # guards the two below
        self.moments, self.given = [], []           # what I heard, and [(begin, end, friend id)] of what I left to others before I heard it myself
        self.there = {}                             # friend id: (when they last answered, how long that took)
        self.agreed = {}                            # friend id: has their side switched it on too? For the page
        self.offer_from = 0.0
        self.stopping, self.soon, self.thread = threading.Event(), threading.Event(), None
        self.friends.link.parts.update({"here": self._here, "heard": self._asked})

    # -- who takes part ----------------------------------------------------------------------------------------------

    def _partners(self):
        return [f for f in self.friends.link.friends() if f["share"]["one"]] if self.friends.on and not self.store.ghost else []

    def switch(self, on, friend=None):
        """For one friend, or for all of them."""
        for f in self.friends.link.friends():
            if friend in (None, f["id"]):
                self.friends.set_sharing(f["id"], one=on)
        self.there.clear()
        self.soon.set()

    def look(self):
        """Which of the others are there, and how long does an answer from them take?"""
        threads = [threading.Thread(target=self._call_on, args=(f,), daemon=True) for f in self._partners()]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    def _call_on(self, friend):
        """"answered" if they take part, "not_shared" if they are there but haven't switched it on, else ""."""
        started = time.monotonic()
        try:
            status, _ = self.friends.link.near(friend["id"], {"do": "here"}, 3)
        except CheddarError:
            status = ""
        if status == "answered":
            self.there[friend["id"]] = time.monotonic(), time.monotonic() - started
        else:
            self.there.pop(friend["id"], None)
        self.agreed[friend["id"]] = status == "answered" if status else self.agreed.get(friend["id"])
        return status

    def _here(self, friend, what):
        if not friend["share"]["one"] or self.store.ghost:
            return "not_shared", {}
        if friend["id"] not in self.there:
            self.soon.set()
        return "answered", {}

    # -- what I hear ---------------------------------------------------------------------------------------------------

    def hears(self, ears, samples, mine=False):
        """A sentence is over, and I'm about to work out what it was. Returns its Moment, or None if nobody else would care."""
        if not self._partners():
            return None
        found = ears.moment(samples)
        if not found:
            return None
        moment = Moment(self, *found, mine)
        with self.changed:
            now = self.clock()
            self.moments = [m for m in self.moments if now - m.end < KEPT] + [moment]
            self.changed.notify_all()
            self.given = [g for g in self.given if now - g[1] < KEPT]
            moment.left_to = next((who for begin, end, who in self.given if self._same(moment, begin, end)), "")
        return moment

    @staticmethod
    def _same(moment, begin, end):
        return abs(moment.begin - begin) <= SAME and abs(moment.end - end) <= SAME

    def decide(self, moment):
        """I'd answer this one. Is it for me to do?"""
        with self.changed:
            moment.state = "mine" if moment.clear == math.inf else "wake"
            self.changed.notify_all()
            if moment.state == "mine":
                return True
            if moment.left_to:
                moment.state = "theirs"
                return self._called(moment)
        others = [f for f in self._partners() if time.monotonic() - self.there.get(f["id"], (-LATELY, 0))[0] < LATELY]
        answers = queue.Queue()
        for f in others:
            threading.Thread(target=lambda f=f: answers.put((self._may_i(moment, f), f)), name="nearest", daemon=True).start()
        for _ in others:
            mine, friend = answers.get()
            if not mine:
                with self.changed:
                    moment.left_to = moment.left_to or friend["id"]
                break
        with self.changed:
            moment.state = "theirs" if moment.left_to else "mine"
            self.changed.notify_all()
        return self._called(moment)

    def _called(self, moment):
        moment.whose = next((f"{f['name']}'s Cheddar" for f in self.friends.link.friends() if f["id"] == moment.left_to), "Another Cheddar")
        return moment.state == "mine"

    def _may_i(self, moment, friend):
        judge, until, wait = self.friends.link.me < friend["id"], time.monotonic() + WORKING, False
        while True:
            answer = self._question(moment, friend, wait)
            if answer is None:
                return True         # they are gone, or don't take part any more
            if not judge:
                if answer.get("answers") != "wait":
                    return answer.get("answers") != "me"
            else:
                state, clear = answer.get("state"), answer.get("clear")
                if state == "mine":
                    return False
                if state not in ("wake", "working") or not isinstance(clear, (int, float)) or not self._better(clear, friend, moment):
                    return True
                if state == "wake":     # it is going to ask me, and hears that it may
                    return False
            if wait or time.monotonic() > until:
                return True
            wait = True

    def _question(self, moment, friend, wait):
        now, trip = self.clock(), self.there.get(friend["id"], (0, 0))[1]
        ago = lambda at: round(now + 0.75 * trip - at, 3)       # connecting takes one way and back, and then this has to get there
        what = {"do": "heard", "began": ago(moment.begin), "ended": ago(moment.end), "clear": moment.clear, "wait": wait}
        try:
            status, answer = self.friends.link.near(friend["id"], what, WORKING + 1 if wait else QUICKLY)
        except CheddarError:
            status, answer = "", {}
        if status != "answered":
            self.there.pop(friend["id"], None)
            self.soon.set()     # it may only have been slow
            return None
        return answer

    def _better(self, clear, friend, moment):
        """Did they hear it better than I? If it is the same, the smaller number wins, and both sides see that alike."""
        return (clear, self.friends.link.me) > (moment.clear, friend["id"])

    # -- another one asks. On a thread of the link. ----------------------------------------------------------------------------

    def _asked(self, friend, what):
        if not friend["share"]["one"] or self.store.ghost:
            return "not_shared", {}
        numbers = [what.get(k) for k in ("began", "ended", "clear")]
        if not all(isinstance(n, (int, float)) and not isinstance(n, bool) and abs(n) < 1000 for n in numbers):
            return "failed", {}
        began, ended, clear = self.clock() - numbers[0], self.clock() - numbers[1], numbers[2]
        judge, until = self.friends.link.me < friend["id"], time.monotonic() + WORKING
        slower = time.monotonic() + min(SLOWER, NOTICED - numbers[1])
        with self.changed:
            while True:
                same = [m for m in self.moments if self._same(m, began, ended)]
                moment = max(same, key=lambda m: (m.state != "other", m.clear), default=None)
                if moment is None and time.monotonic() < slower:
                    self.changed.wait(slower - time.monotonic())
                    continue
                if judge:
                    answer = self._judge(friend, moment, began, ended, clear)
                    waiting = answer["answers"] == "wait"
                    if waiting and time.monotonic() >= until:
                        moment.left_to = friend["id"]       # whatever I find out now is too late
                        return "answered", {"answers": "you"}
                else:
                    answer = {"state": moment.state, "clear": min(moment.clear, 1000)} if moment else {"state": "none"}
                    waiting = answer["state"] == "working"
                if not waiting or not what.get("wait") or not self.changed.wait(until - time.monotonic()) and not judge:
                    return "answered", answer

    def _judge(self, friend, moment, began, ended, clear):
        if moment is None:
            self.given.append((began, ended, friend["id"]))     # I may just be slow, and mustn't answer as well then
            return {"answers": "you"}
        if moment.left_to or moment.state == "other":
            return {"answers": "me" if moment.left_to not in ("", friend["id"]) else "you"}
        if moment.state == "mine" or not self._better(clear, friend, moment):
            return {"answers": "wait" if moment.state == "working" and moment.clear < math.inf else "me"}
        moment.left_to = friend["id"]
        return {"answers": "you"}

    # -- offering it --------------------------------------------------------------------------------------------------------------

    def wonders(self):
        """Would I like to know that there is another one?"""
        return (time.monotonic() > self.offer_from and self.friends.on and not self.store.ghost and not self.store.get_state("nearest asked", False)
                and bool(self.friends.link.friends()) and not self._partners())

    def noticed(self, conversation):
        """I heard the voice of another Cheddar."""
        if self.wonders():
            self.offer_from = time.monotonic() + OFFER_AGAIN
            threading.Thread(target=self._offer, args=(conversation,), name="nearest", daemon=True).start()

    def _offer(self, conversation):
        """Ask once, if one of my friends' Cheddars can be reached: it is most likely that one."""
        if self.stopping.wait(SETTLE):
            return
        a, near = self.assistant, [f for f in self.friends.link.friends() if self._call_on(f)]
        if not near or a.pending or self.kit.quiet() or self.kit.playing() or a.calls and a.calls.call:
            return              # another time

        self.store.set_state("nearest asked", True)

        def yes():
            if a._stranger:
                raise CheddarError("I don't recognise your voice, so I won't change anything.")
            for f in near:
                self.switch(True, f["id"])
            return self.agreed_to()
        a.atdesk.ask(a, QUESTION, yes)
        self.kit.note(QUESTION)
        conversation._say_and_listen(a.in_my_language(QUESTION), True)

    def agreed_to(self):
        """What to say once this side is switched on."""
        self.look()
        missing = text.join(f"{f['name']}'s" for f in self._partners() if self.agreed.get(f["id"]) is False)
        return f"Okay. Tell {missing} Cheddar the same." if missing else "Okay, only the nearest of us answers."

    def forget(self):
        with self.changed:
            self.moments, self.given = [], []

    # -- running --------------------------------------------------------------------------------------------------------------------

    def start(self):
        self.stopping.clear()
        self.thread = threading.Thread(target=self._run, name="nearest", daemon=True)
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.soon.set()
        if self.thread:
            self.thread.join(5)

    def _run(self):
        while not self.stopping.is_set():
            self.soon.clear()
            try:
                self.look()
            except Exception:
                log.exception("looking for other Cheddars failed")
            self.soon.wait(LOOK_EVERY)
