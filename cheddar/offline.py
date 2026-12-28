"""A small AI on this computer, for when Claude can't be reached."""

from . import tools
from .commands import ROUTES

EARLY, early = tools.sentences()


def add(a, kit):
    return []


ROUTES[:0] = EARLY
