"""Who was in a room, and when.

People turn their backs, bend down and walk behind things, so not recognising a
face for a while does not mean that somebody left. No clock and no pictures in here.
"""

LEFT_AFTER = 25.0     # seconds without any sign of them
WRITE_EVERY = 10.0


class Visits:
    """One room. A visitor is a known name, or "" for people whose faces are not known."""

    def __init__(self, store, room):
        self.store, self.room = store, room
        self.open = {}  # name: [visit id, last seen, last written]

    @property
    def names(self):
        """Known people who are here."""
        return sorted(n for n in self.open if n)

    @property
    def stranger(self):
        return "" in self.open

    def update(self, names, count, now):
        """`names`: who was recognised in this look, with "" for each unknown face. `count`: how many people
        are in view, recognisable or not. Returns the visitors who just arrived."""
        arrived = []
        for name in dict.fromkeys(names):
            if name in self.open:
                self.open[name][1] = now
            else:
                self.open[name] = [self.store.start_visit(name, self.room, now), now, now]
                arrived.append(name)
        # Somebody with their back to the camera is most likely whoever was here a moment ago.
        backs = count - len(names)
        for _, visit in sorted(self.open.items(), key=lambda v: (-v[1][1], v[0] == "")):
            if backs > 0 and visit[1] < now:
                visit[1] = now
                backs -= 1
        for name, visit in list(self.open.items()):
            number, seen, written = visit
            if now - seen >= LEFT_AFTER:
                self.store.update_visit(number, seen, gone=True)
                del self.open[name]
            elif seen - written >= WRITE_EVERY:
                self.store.update_visit(number, seen)
                visit[2] = seen
        return arrived

    def close(self):
        """Stop watching. Nobody can be said to be here any more."""
        for number, seen, _ in self.open.values():
            if not self.store.ghost:
                self.store.update_visit(number, seen, gone=True)
        self.open = {}
