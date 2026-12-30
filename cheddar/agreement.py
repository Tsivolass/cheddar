"""What two homes agree on: may we do this together, and where in time are we.

For time, both sides hold "from this moment it runs from here", or "it stands here" (`film`, `ourmusic`). The clocks of two computers differ,
so a moment goes over the line as "so many seconds from now".
"""

import math
import time
from dataclasses import dataclass

from . import atdesk

LONGEST = 100000.0      # seconds a film or a song may have


@dataclass(frozen=True)
class Agreed:
    n: int
    by: str             # the id of the Cheddar on whose side it was made. With the same number the greater one counts
    playing: bool
    at: float | None    # where it is at the moment `since`. None: one of the players doesn't say
    since: float
    why: str = ""       # "ad": something else is on there. "hand": it has to be moved by hand there

    @property
    def key(self):
        return self.n, self.by

    def place(self, now):
        return None if self.at is None else self.at + max(0.0, now - self.since) * self.playing


def number(value, low, high):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and low <= value <= high else None


def pack(a, now):
    """For the other side. `now`: the moment, on my clock, at which it arrives there."""
    return {"n": a.n, "by": a.by, "playing": a.playing, "at": a.at, "since": round(a.since - now, 3), "why": a.why}


def unpack(what, now, sides):
    """What the other side sent, or None if it isn't an agreement of one of the two `sides`."""
    n, since = number(what.get("n"), 1, 1e9), number(what.get("since"), -LONGEST, 60)
    if n is None or since is None or what.get("by") not in sides or not isinstance(what.get("playing"), bool):
        return None
    why = what.get("why") if what.get("why") in ("ad", "hand") else ""
    return Agreed(int(n), what["by"], what["playing"], number(what.get("at"), 0, LONGEST), now + since, why)


def ask_here(a, kit, name, question, yes, no):
    """A friend's Cheddar wants to do something: ask out loud. Also during a call with that friend. Returns the question that is now
    waiting in `a.pending`, or None if this is a bad moment."""
    call = a.calls and a.calls.call
    if kit.playing() or call and call.name != name or not call and kit.quiet() or a.pending and time.time() < a.pending[1]:
        return None
    atdesk.ask(a, question, yes, no, 60)
    waiting = a.pending
    kit.announce(question)
    voice = kit.voice()
    if voice and not voice.quiet:
        voice.talk.expect(a.in_my_language(question))
    return waiting
