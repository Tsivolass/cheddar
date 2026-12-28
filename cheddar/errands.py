"""Prices that should drop, and parcels on their way."""

from . import tools
from .commands import ROUTES

EARLY, early = tools.sentences()


def add(a, kit):
    return []


ROUTES[:0] = EARLY
