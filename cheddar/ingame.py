"""The game in front: which one it is, and what it shows. A picture of its window is all I ever take: nothing is read from the game itself, and
nothing is drawn over it.
"""

import re

import numpy as np

from . import desk, desktop, keys, pc, places
from .gaming import is_game

# Films, browsers and programs for work fill the screen as well.
NOT_WHOLE = re.compile(r"(?:chrome|msedge|firefox|opera|brave|vivaldi|arc|zen|vlc|mpc-hc(?:64)?|mpv|potplayer\w*|wmplayer|video\.ui|netflix|stremio|spotify|plex\w*|kodi|powerpnt|"
                       r"applicationframehost|explorer|cheddar|mstsc|vmware\w*|virtualboxvm|zoom|discord|teams|ms-teams)", re.I)
# Where people play against each other, and knowing more than the others is cheating.
MATCHES = re.compile(r"valorant|league ?of ?legends|\bcs ?(?:2|go)\b|counter-?strike|dota|overwatch|apex(?:_| )?legends|r5apex|fortnite|pubg|tslgame|rainbow ?six|call ?of ?duty|\bcod\b|warzone|"
                     r"rocket ?league|the finals|marvel ?rivals|deadlock|smite|hearthstone|legends ?of ?runeterra|teamfight|street ?fighter|tekken|mortal ?kombat|chess|escape ?from ?tarkov|"
                     r"hunt ?showdown|\brust(?:client)?\b|team ?fortress|\btf2?_win64\b|battlefield|starcraft|age ?of ?empires|poker", re.I)
NO_PICTURE = "This game gives me a black picture. Set it to borderless window in its graphics settings, and I can see it."


def against_others(window):
    return bool(MATCHES.search(f"{window.program} {window.title}"))


def name_of(window):
    """What a game is called: its title, unless that's a whole sentence."""
    title = re.sub(r"\s+", " ", re.sub(r"[™®©]", "", window.title)).strip()
    return title if 1 < len(title) <= 50 else desk.shown(window.program + ".exe")


def black(picture):
    """Did the game keep its picture to itself? One that owns the whole screen, or that is protected, gives black."""
    small = picture[::8, ::8]
    return bool(np.percentile(small, 99.5) < 8)


class Sight:
    """Sees the game in front, and nothing else. `private(program, title)`: is that window nobody's business?"""

    def __init__(self, private, window=desktop.front, front=pc.in_front, screens=places.screens, grab=keys.grab):
        self.private, self.window, self.front, self.screens, self.grab = private, window, front, screens, grab

    def game(self):
        """The window of the game that is in front, or None."""
        found = self.front()
        window = found and self.window()
        if not window or self.private(window.program, window.title):
            return None
        if is_game(*found):
            return window
        if NOT_WHOLE.fullmatch(window.program) or not is_game(found[0], True):
            return None
        fills = lambda s: all(abs(a - b) <= 2 for a, b in zip(window.box, s.box))
        return window if any(fills(s) for s in self.screens()) else None

    def picture(self, window):
        """What the game shows, or None if I can't get it or another window came in front meanwhile."""
        picture, after = self.grab(window.handle), self.window()
        return picture if picture is not None and after and after.handle == window.handle else None
