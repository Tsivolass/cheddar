"""The home: laundry, food that goes off, what was left open, how tidy it is, and packing."""

from . import tools
from .commands import ROUTES

EARLY, early = tools.sentences()


def add(a, kit):
    return []


ROUTES[:0] = EARLY
