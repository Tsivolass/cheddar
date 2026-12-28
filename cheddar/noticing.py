"""Watching something until it changes, guiding a repair, falling asleep, and medicine."""

from . import tools
from .commands import ROUTES

EARLY, early = tools.sentences()


def add(a, kit):
    return []


ROUTES[:0] = EARLY
