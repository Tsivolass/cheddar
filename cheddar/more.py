"""Puts together what came with 3.1.4 and later: typing and dictation, screen memory, the honest week, notes, Unity, tidying, papers, lending, Rewind, exercise."""

import re
import threading

from . import tools


def add(assistant, announce, alerts=None, voice=lambda: None, show=lambda page: None, note=lambda line: None):
    """Give the assistant all of it. Returns the parts that have to be started and stopped."""
    from .body import Coach, Sitting, Workout
    from .desk import Desk
    from .dictation import Dictation
    from .jobs import Jobs
    from .lending import Lending
    from .messages import Writer
    from .papers import Papers
    from .rewind import Rewind
    from .scan import Scans
    from .screens import Screens
    from .unity import Unity
    from .waiting import Waiting
    from .watcher import Watcher
    a, store, house, brain = assistant, assistant.store, assistant.house, assistant.brain
    alerts = alerts or (lambda kind, words, page="": None)
    quiet, playing = a.routines.quiet, lambda: bool(a.gaming and a.gaming.on)
    computer = a.hands.computer

    def aloud(words):
        announce(words, quiet=quiet())

    def done(words, asked=True):
        """What nobody asked about is only written down and sent to the phone."""
        announce(words, quiet=not asked)
        alerts("done", words)

    def reminder(words):
        announce(words)
        alerts("rules", words)

    def explain(trouble, code):
        if not brain or not brain.available:
            return ""
        return brain.explain(f"{trouble.code} {trouble.words}\n{code}", "Unity shows this error. Say in one short sentence, to be read out loud, what is wrong and how to fix it. No code, no file names.")

    a.show = show
    a.writer = Writer(store, computer)
    a.dictation = Dictation(store, voice, note, playing)
    a.desk = Desk(store, house, aloud)
    a.screens = Screens(store, busy=playing)
    a.waiting = Waiting(store, done, computer)
    a.unity = Unity(store, done, ask=explain)
    a.jobs = Jobs(store, computer, brain)
    a.papers = Papers(store, brain, reminder, quiet)
    a.lending = Lending(store, a.friends)
    a.scans = Scans(store, house, brain)
    if a.friends:
        a.friends.lending = a.lending
    a.papers.also.append(a.lending.overdue)
    if a.agenda:
        a.agenda.extra = lambda event: visiting(a.lending, event)
    parts = [a.desk, a.waiting, a.unity, a.papers, a.screens, a.dictation]
    if house:
        a.rewind = Rewind(store, house, brain, alerts, note, lambda: Watcher.slower())
        Watcher.guarded = staticmethod(a.rewind.came)
        workout = Workout(store, house, aloud)
        a.coach = Coach(Sitting(store, house, aloud, busy=lambda: playing() or quiet() or bool(a.calls and a.calls.call) or workout.active), workout)
        parts += [a.rewind, a.coach]
    kit = tools.Kit(announce, lambda words, page="": alerts("done", words, page), voice, show, note, quiet,
                    lambda: playing() or bool(a.tools.meeting and a.tools.meeting.on))
    return parts + tools.add(a, kit)


def visiting(lending, event):
    """What to take along, if something in the calendar is about somebody who lent me something or the other way round."""
    words = f"{event['title']} {event['place'] or ''}"
    who = next((r["who"] for r in lending.rows() if re.search(rf"\b{re.escape(r['who'])}(?:'s)?\b", words, re.I)), None)
    return lending.before_visit(who) if who else ""


def stop(parts):
    """All at once, since some wait for a moment."""
    threads = [threading.Thread(target=p.stop) for p in parts]
    for t in threads:
        t.start()
    for t in threads:
        t.join(6)
