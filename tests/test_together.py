"""Everything at once, built and started as the program does it (cli.run). A part that only works in its own tests shows here."""

import threading

from cheddar import more
from cheddar.actions import Hands
from cheddar.agenda import Agenda
from cheddar.calls import Calls
from cheddar.changes import Scenes
from cheddar.commands import Assistant
from cheddar.friends import Friends
from cheddar.gaming import Gaming
from cheddar.habits import Habits, Outings
from cheddar.house import House
from cheddar.routines import Routines


def everything(store, folder):
    """The whole of Cheddar, but without cameras, a sound card and the internet. Returns (it, its parts, what it said)."""
    said = []
    announce = lambda words, quiet=False: said.append(words)
    house = House(store, [], None, None, lambda: None)
    a = Assistant(store, house, None, "desk")
    a.friends = Friends(store, house)
    a.hands, a.announce = Hands(store, friends=a.friends), announce
    a.friends.hands, a.friends.tell = a.hands, announce
    a.routines = Routines(a, None, announce, lambda message: None)
    a.agenda = Agenda(store, announce, lambda message: None, a.routines.quiet)
    a.habits, a.gaming = Habits(store, a.routines), Gaming(store, a.routines.gaming)
    a.outings, a.scenes = Outings(store, house, a._spot), Scenes(store, house)
    a.calls = Calls(a.friends.link, house, lambda: None, announce, ghost=lambda: store.ghost)
    a.hands.computer._folder = lambda name: folder / name
    return a, more.add(a, announce, lambda *given: None, lambda: None, lambda page: None, lambda line: None), said


def test_every_part_starts_and_stops(store, tmp_path):
    before = set(threading.enumerate())
    a, parts, said = everything(store, tmp_path)
    assert len(parts) > 20 and a.rewind and a.coach
    try:
        for part in parts:
            part.start()
    finally:
        more.stop(parts)
        a.friends.stop()
    assert said == []           # nothing talks because it was started
    assert a.handle("what time is it").text
    for t in set(threading.enumerate()) - before:
        t.join(10)
    assert [t.name for t in set(threading.enumerate()) - before if t.is_alive()] == []
