"""What plays a film here: a program or a page on this computer (through Windows, which knows of everything that has a play button), or the TV."""

import re
import sys
import threading
from dataclasses import dataclass
from datetime import datetime, timezone

from . import CheddarError

WAIT = 2.0          # seconds that a player may take to do something
STUBBORN = re.compile(r"netflix", re.I)         # stops with an error if somebody else than its own page moves the film
MUSIC = re.compile(r"spotify|itunes|applemusic|tidal|deezer", re.I)


@dataclass
class Now:
    playing: bool | None            # None: it is loading or changing
    at: float | None = None         # seconds from the start, or None if it doesn't say
    length: float | None = None
    movable: bool = False           # can I go to another place in it?
    title: str = ""


class Windows:
    """The program or page that plays on this computer. The media keys use the same way, but this one also tells where the film is."""

    every = 0.4

    def __init__(self, manager=None, utc=lambda: datetime.now(timezone.utc)):
        self._manager, self.utc, self.app = manager, utc, None

    @staticmethod
    def _done(work):
        """The result of something that Windows does meanwhile, or None if it takes too long or fails."""
        from winrt.windows.foundation import AsyncStatus
        try:
            status = work.wait(WAIT)
        except RuntimeError:        # some threads, such as those that work with windows, may not wait for that. Another one may
            waited = []
            other = threading.Thread(target=lambda: waited.append(work.wait(WAIT)), daemon=True)
            other.start()
            other.join(WAIT + 1)
            status = waited[0] if waited else None
        return work.get_results() if status == AsyncStatus.COMPLETED else None

    def _sessions(self):
        if self._manager is None:
            from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
            self._manager = self._done(Manager.request_async())
            if self._manager is None:
                raise CheddarError("Windows doesn't tell me what is playing.")
        return self._manager.get_sessions()

    def _session(self):
        return next((s for s in self._sessions() if s.source_app_user_model_id == self.app), None)

    def find(self):
        """Look for what is on. True if there is something, and from then on it's that program."""
        found = []
        for s in self._sessions():
            now = self._now(s)
            found.append((not MUSIC.search(s.source_app_user_model_id), bool(now.playing), now.at is not None, s.source_app_user_model_id))
        found.sort(reverse=True)
        self.app = found[0][3] if found and found[0][0] else None
        return self.app is not None

    def now(self):
        """A `Now`, or None if it was closed."""
        s = self._session()
        return self._now(s, True) if s else None

    def _now(self, s, title=False):
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status
        info, line = s.get_playback_info(), s.get_timeline_properties()
        status = info.playback_status
        playing = {Status.PLAYING: True, Status.PAUSED: False, Status.STOPPED: False}.get(status)
        start, length = line.start_time.total_seconds(), (line.end_time - line.start_time).total_seconds()
        at = None
        if length > 0:
            at = line.position.total_seconds() - start
            if playing:                 # it only says so now and then
                at += max(0.0, (self.utc() - line.last_updated_time).total_seconds()) * (info.playback_rate or 1.0)
            at = min(max(at, 0.0), length)
        about = ""
        if title:
            found = self._done(s.try_get_media_properties_async())
            about = " ".join(filter(None, (found.title, found.artist))) if found else ""
            self.name = found.title if found else ""
        return Now(playing, at, length if length > 0 else None, at is not None and info.controls.is_playback_position_enabled and not STUBBORN.search(about + s.source_app_user_model_id), about)

    def _order(self, order):
        s = self._session()
        return bool(s and self._done(order(s)))

    def play(self):
        return self._order(lambda s: s.try_play_async())

    def pause(self):
        return self._order(lambda s: s.try_pause_async())

    def seek(self, at):
        """Returns whether it did."""
        return self._order(lambda s: s.try_change_playback_position_async(round((at + s.get_timeline_properties().start_time.total_seconds()) * 10_000_000)))


class Television:
    """The TV starts and stops when I say so, and tells whether it plays, but not where the film is."""

    every = 2.0

    def __init__(self, tv):
        self.tv = tv

    def find(self):
        return self.now() is not None

    def now(self):
        try:
            state = self.tv.playing()
        except CheddarError:
            return None
        return Now({"playing": True, "paused": False}.get(state)) if state else None

    def play(self):
        self.tv.media("play")
        return True

    def pause(self):
        self.tv.media("pause")
        return True

    def seek(self, at):
        return False


def find(tv=None, on=None):
    """What plays here: `on` is "tv", "computer" or None for whatever there is. Raises CheddarError if I see nothing."""
    if on != "tv" and sys.platform == "win32":
        player = Windows()
        try:
            if player.find():
                return player
        except (ImportError, OSError):
            if on:
                raise CheddarError("Windows doesn't tell me what is playing.") from None
    if on != "computer" and tv is not None and tv.known:
        player = Television(tv)
        if player.find():
            return player
    raise CheddarError("I don't see a film on the TV. Start it first." if on == "tv" else "I don't see a film here. Start it first, and then say ready.")
