"""What you pay for every month, and free trials that end."""

from . import tools
from .commands import ROUTES

EARLY, early = tools.sentences()


def add(a, kit):
    return []


ROUTES[:0] = EARLY
