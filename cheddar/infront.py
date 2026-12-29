"""What is in front of the user on this computer, for when they ask about it: the words of the page, its address, or a picture of the window. Nothing is kept."""

import re
import time

from . import CheddarError, desk, desktop, pc, steps
from .handover import Browser

OPENING = 5         # looks at a page until a browser has begun to tell what is in it
CONSENT = "For that I send a picture of this window to Claude. Is that okay?"


class InFront:
    """`private(program, title)`: is that window nobody's business?"""

    def __init__(self, store, private, windows=desktop, browser=None, sleep=time.sleep):
        self.store, self.private, self.windows, self.browser, self.sleep = store, private, windows, browser or Browser(), sleep
        self.controls = None

    @property
    def ready(self):
        return pc.WINDOWS or self.windows is not desktop

    def window(self):
        """The window in front, or the one behind if that is my own page, on which somebody just typed. None if there is none."""
        if not self.ready:
            return None
        front = self.windows.front()
        if front and front.title and not steps.own(front) and not steps.shell(front):
            return front
        return next((w for w in self.windows.windows() if not steps.own(w) and not steps.shell(w)), None)

    def page(self, what="read that page"):
        """The browser window that is meant, brought to the front. Raises a sentence if there is none, or if it's private."""
        if self.store.ghost:
            raise CheddarError(f"Ghost mode is on, so I don't {what}.")
        if not self.ready:
            raise CheddarError(f"I can only {what} on a computer with Windows. You can put it on my Tools page instead.")
        window = self.window()
        if window is None or window.program.lower() not in desk.BROWSERS:
            raise CheddarError("I see no page in front of you.")
        return window

    def bring(self, window):
        front = self.windows.front()
        if front is None or front.handle != window.handle:
            self.windows.bring(window)
            self.sleep(0.3)

    def _asked(self, ask):
        """A browser only begins to tell what is on a page once somebody asks, so ask a few times."""
        self.controls = self.controls or self.windows.Controls()
        for n in range(OPENING):
            found = ask(self.controls)
            if found:
                return found
            self.sleep(0.3 + 0.2 * n)
        return found

    def fields(self, window):
        """Its Fields, or [] if there are none."""
        return self._asked(lambda c: c.fields(window.handle)) or []

    def words(self, window):
        """What is written on the page, or ""."""
        found = self._asked(lambda c: c.words(window.handle)) or ""
        now = self.windows.front()
        if now and now.handle == window.handle and self.private(now.program, now.title) and not self.private(window.program, window.title):
            raise CheddarError("Another page came up meanwhile, and it looks private.")
        return re.sub(r"\n[ \t]*(?:\n[ \t]*)+", "\n", re.sub(r"[\ufffc\x00]", " ", found.replace("\r", "\n"))).strip()

    def address(self, window):
        """Of the tab in front, or ""."""
        self.bring(window)
        return self.browser.addresses()[0]

    def picture(self, window):
        """(picture, where it begins on the screen)"""
        if self.private(window.program, window.title):
            raise CheddarError("That window looks private, so I don't look at it.")
        self.bring(window)
        picture, corner = self.windows.picture(window.box)
        after = self.windows.front()
        if picture is None or after and after.title and after.handle != window.handle:      # it changed meanwhile, perhaps to something private
            raise CheddarError("I couldn't get a picture of that window.")
        return picture, corner
