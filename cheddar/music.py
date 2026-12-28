"""Finding a video on YouTube, and playing music through Spotify's official connection (which needs Premium)."""

import base64
import hashlib
import json
import re
import secrets
import threading
import time
from urllib.parse import quote, urlencode

from . import CheddarError, lan
from .pc import closest

# -- YouTube ------------------------------------------------------------------------------------------------


def _walk(node, key):
    """Every value of a key, wherever it is in nested lists and dicts, in order."""
    stack = [node]
    while stack:
        here = stack.pop()
        if isinstance(here, dict):
            if key in here:
                yield here[key]
            stack += list(here.values())[::-1]
        elif isinstance(here, list):
            stack += here[::-1]


def _said(node):
    if not isinstance(node, dict):
        return ""
    return str(node.get("simpleText") or "".join(str(r.get("text", "")) for r in node.get("runs", ()) if isinstance(r, dict)))


def read_results(page):
    """[(video, title, channel)] from YouTube's page of search results, best first, without shorts, streams and adverts."""
    start = re.search(r"ytInitialData[\"'\]\s]*=\s*", page)
    try:
        data, _ = json.JSONDecoder().raw_decode(page[start.end():]) if start else ({}, 0)
    except ValueError:
        data = {}
    out = []
    for row in _walk(data, "videoRenderer"):
        if isinstance(row, dict) and re.fullmatch(r"[\w-]{11}", str(row.get("videoId"))) and row.get("lengthText"):
            out.append((row["videoId"], _said(row.get("title")), _said(row.get("ownerText") or row.get("longBylineText"))))
    if not out:   # a page of another kind: the numbers at least
        for row in _walk(data, "lockupViewModel"):
            if isinstance(row, dict) and row.get("contentType") == "LOCKUP_CONTENT_TYPE_VIDEO" and re.fullmatch(r"[\w-]{11}", str(row.get("contentId"))):
                title = next((t.get("content") for t in _walk(row, "title") if isinstance(t, dict) and t.get("content")), "")
                out.append((row["contentId"], str(title), ""))
    return list({v[0]: v for v in out}.values())


def results_address(words):
    return "https://www.youtube.com/results?search_query=" + quote(words)


def find_videos(words):
    """The same for something to look for. Raises OSError without a connection."""
    # Without this cookie, visitors from Europe get a page about cookies instead.
    page = lan.fetch(results_address(words) + "&hl=en", headers={
        "Cookie": "SOCS=CAI", "Accept-Language": "en", "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36"})
    return read_results(page.decode("utf-8", "replace"))


# -- Spotify --------------------------------------------------------------------------------------------------

ACCOUNTS, API = "https://accounts.spotify.com", "https://api.spotify.com/v1"
SCOPES = ("playlist-read-private playlist-read-collaborative user-library-read user-read-playback-state "
          "user-modify-playback-state user-read-currently-playing")
BACK = "/spotify"            # where Spotify sends the browser back to
NOT_CONNECTED = "I'm not connected to Spotify yet. You can do that on the Control page."
LISTS_FOR = 600


class Spotify:
    """`state` has get_state and set_state, like Store. `wake_app()` starts Spotify on this computer."""

    def __init__(self, state, wake_app=lambda: None, clock=time.time, sleep=time.sleep):
        self.state, self.wake_app, self.clock, self.sleep = state, wake_app, clock, sleep
        self._lock = threading.RLock()
        self._going = None               # (state, verifier, redirect) while somebody signs in
        self._lists, self._listed = [], 0.0

    # -- signing in ------------------------------------------------------------------------------------------------

    @property
    def _row(self):
        return self.state.get_state("spotify", None) or {}

    @property
    def connected(self):
        return bool(self._row.get("refresh"))

    @property
    def client(self):
        return self._row.get("client", "")

    def begin(self, client, port):
        """The address to open in a browser on this computer, for the owner to say yes."""
        client = client.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{32}", client):
            raise CheddarError("A Client ID has 32 letters and digits. You find it on your app's page at developer.spotify.com.")
        verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(16)
        back = f"http://127.0.0.1:{port}{BACK}"
        with self._lock:
            self._going = (state, verifier, back, client)
        proof = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return f"{ACCOUNTS}/authorize?" + urlencode({
            "client_id": client, "response_type": "code", "redirect_uri": back, "state": state, "scope": SCOPES,
            "code_challenge_method": "S256", "code_challenge": proof})

    def finish(self, query):
        """Spotify sent the browser back with this. Returns a sentence."""
        with self._lock:
            going, self._going = self._going, None
        if not going or not secrets.compare_digest(str(query.get("state", "")).encode(), going[0].encode()):
            raise CheddarError("That sign-in is no longer going on. Press Connect again on the Control page.")
        if query.get("error") or not query.get("code"):
            raise CheddarError("You said no, so I'm not connected to Spotify.")
        state, verifier, back, client = going
        self._token({"grant_type": "authorization_code", "code": query["code"], "redirect_uri": back, "client_id": client,
                     "code_verifier": verifier}, client)
        self._listed = 0.0
        return "I'm connected to Spotify."

    def disconnect(self):
        with self._lock:
            self.state.set_state("spotify", {"client": self.client} if self.client else None)
            self._lists, self._listed = [], 0.0

    def _token(self, form, client):
        try:
            answer = lan.fetch_json(f"{ACCOUNTS}/api/token", urlencode(form).encode(), {"Content-Type": "application/x-www-form-urlencoded"})
        except lan.Refused as error:
            if b"invalid_grant" in error.body:
                self.disconnect()
                raise CheddarError("Spotify wants you to sign in again. You can do that on the Control page.") from None
            raise CheddarError(f"Spotify didn't let me sign in (error {error.status}).") from None
        except OSError:
            raise CheddarError("I can't reach Spotify right now.") from None
        row = {"client": client, "access": answer["access_token"], "until": self.clock() + answer.get("expires_in", 3600) - 60,
               "refresh": answer.get("refresh_token") or self._row.get("refresh")}
        self.state.set_state("spotify", row)
        return row

    def _call(self, method, path, data=None, **query):
        with self._lock:
            row = self._row
            if not row.get("refresh"):
                raise CheddarError(NOT_CONNECTED)
            if row.get("until", 0) < self.clock():
                row = self._token({"grant_type": "refresh_token", "refresh_token": row["refresh"], "client_id": row["client"]}, row["client"])
        address = f"{API}{path}" + ("?" + urlencode({k: v for k, v in query.items() if v is not None}) if query else "")
        body = json.dumps(data).encode() if data is not None else b"" if method != "GET" else None
        try:
            answer = lan.fetch(address, body, {"Authorization": f"Bearer {row['access']}", "Content-Type": "application/json"}, method)
        except lan.Refused as error:
            if error.status == 403 and b"PREMIUM" in error.body:
                raise CheddarError("Spotify only lets me do that with Premium.") from None
            if error.status == 403 and not path.startswith("/me/player"):
                raise CheddarError("Spotify doesn't let me do that. In your app at developer.spotify.com, your own account has to be on the "
                                   "list of users.") from None
            if error.status == 429:
                raise CheddarError("Spotify wants me to slow down. Try again in a minute.") from None
            if error.status == 401:
                self._forget_access()
                raise CheddarError("Spotify didn't recognise me just now. Try again.") from None
            raise
        except OSError:
            raise CheddarError("I can't reach Spotify right now.") from None
        try:
            return json.loads(answer or b"null")
        except ValueError:
            return None   # some answers aren't JSON, and mean "done"

    def _forget_access(self):
        row = self._row
        if row:
            self.state.set_state("spotify", {**row, "until": 0})

    # -- what there is -------------------------------------------------------------------------------------------------

    def playlists(self):
        """[(name, uri)] of the playlists in the owner's library."""
        if self.clock() - self._listed > LISTS_FOR or not self._listed:
            out, start = [], 0
            while start < 500:
                page = self._call("GET", "/me/playlists", limit=50, offset=start) or {}
                rows = page.get("items") or []
                out += [(r["name"], r["uri"]) for r in rows if isinstance(r, dict) and r.get("name") and r.get("uri")]
                start += 50
                if not page.get("next"):
                    break
            self._lists, self._listed = out, self.clock()
        return self._lists

    def own_playlist(self, words, least=0.75):
        return closest(re.sub(r"\bplaylist\b", "", words).strip() or words, self.playlists(), lambda p: p[0], least)[0]

    def _search(self, kind, words):
        found = (self._call("GET", "/search", q=words, type=kind, limit=5) or {}).get(kind + "s") or {}
        return [r for r in found.get("items") or () if isinstance(r, dict) and r.get("uri")]

    def find(self, words, kind=""):
        """(what to say, {what to play}) for a playlist, song, artist or album."""
        if kind == "liked":
            rows = (self._call("GET", "/me/tracks", limit=50) or {}).get("items") or []
            songs = [r["track"]["uri"] for r in rows if isinstance(r, dict) and (r.get("track") or {}).get("uri")]
            if not songs:
                raise CheddarError("You don't have any liked songs on Spotify.")
            return "your liked songs", {"uris": songs}
        if kind in ("playlist", ""):
            mine = self.own_playlist(words, 0.62 if kind else 0.75)
            if mine:
                return f"your {mine[0]} playlist", {"context_uri": mine[1]}
        by = lambda r: next((a.get("name") for a in r.get("artists") or () if isinstance(a, dict)), "")
        title, _, artist = words.partition(" by ")
        for sort in [kind] if kind else ["artist", "track"]:
            rows = self._search(sort, f"{title} {artist}".strip())
            if sort == "artist" and not kind:   # "play drake" is the artist; "play hotline bling" is a song
                rows = [r for r in rows if closest(words, [r.get("name", "")], least=0.9)[0]]
            if not rows:
                continue
            row = rows[0] if artist else closest(words, rows, lambda r: r.get("name", ""), least=0.9)[0] or rows[0]
            if sort == "track":
                return f"{row.get('name')} by {by(row)}" if by(row) else row.get("name"), {"uris": [r["uri"] for r in [row, *(r for r in rows if r is not row)]]}
            what = {"artist": row.get("name"), "album": f"{row.get('name')} by {by(row)}", "playlist": f"the playlist {row.get('name')}"}[sort]
            return what, {"context_uri": row["uri"]}
        raise CheddarError(f"I can't find {words} on Spotify.")

    # -- playing ----------------------------------------------------------------------------------------------------------

    def devices(self):
        rows = (self._call("GET", "/me/player/devices") or {}).get("devices") or []
        return [d for d in rows if isinstance(d, dict) and d.get("id") and not d.get("is_restricted")]

    def _device(self, asked=""):
        """The device to play on. Starts Spotify on this computer if nothing is there to play on."""
        rows = self.devices()
        if asked:
            kind = {"phone": "smartphone", "pc": "computer", "laptop": "computer", "speaker": "speaker"}.get(asked, asked)
            found = closest(asked, rows, lambda d: d.get("name", ""), least=0.7)[0] or next(
                (d for d in rows if str(d.get("type", "")).lower() == kind), None)
            if found or asked not in ("computer", "pc"):
                if not found:
                    raise CheddarError(f"Spotify doesn't see {asked}. Open Spotify there first.")
                return found["id"]
            rows = []
        best = next((d for d in rows if d.get("is_active")), None) or next((d for d in rows if d.get("type") == "Computer"), None) or next(iter(rows), None)
        if best:
            return best["id"]
        self.wake_app()
        for _ in range(12):
            self.sleep(1.5)
            rows = [d for d in self.devices() if not asked or d.get("type") == "Computer"]
            if rows:
                return rows[0]["id"]
        raise CheddarError("Spotify isn't open anywhere. Open it once on this computer, or on your phone, then ask me again.")

    def play(self, words, kind="", on=""):
        """Returns what is played, in words."""
        what, how = self.find(words, kind)
        device = self._device(on)
        try:
            self._call("PUT", "/me/player/play", how, device_id=device)
        except lan.Refused as error:
            raise CheddarError(f"Spotify wouldn't play that (error {error.status}).") from None
        return what

    def move(self, device):
        """What is playing goes on at another device, by its id."""
        self._call("PUT", "/me/player", {"device_ids": [device], "play": True})

    def media(self, way):
        path, method = {"play": ("/play", "PUT"), "pause": ("/pause", "PUT"), "stop": ("/pause", "PUT"), "next": ("/next", "POST"),
                        "previous": ("/previous", "POST")}[way]
        try:
            self._call(method, "/me/player" + path)
        except lan.Refused as error:
            if way == "play" and error.status == 404:
                return self._call("PUT", "/me/player/play", device_id=self._device())
            if error.status != 403:        # 403: it is already playing, or already paused
                raise CheddarError("Nothing is playing on Spotify." if error.status == 404 else f"Spotify had a problem (error {error.status}).") from None

    def volume(self, level):
        try:
            self._call("PUT", "/me/player/volume", volume_percent=int(level))
        except lan.Refused:
            raise CheddarError("Spotify can't change the volume of what is playing.") from None

    def shuffle(self, on):
        try:
            self._call("PUT", "/me/player/shuffle", state=str(bool(on)).lower())
        except lan.Refused:
            raise CheddarError("Nothing is playing on Spotify.") from None

    def now(self):
        """{"playing", "title", "by", "device", "volume"} or None."""
        row = self._call("GET", "/me/player") if self.connected else None
        item = (row or {}).get("item") or {}
        if not item.get("name"):
            return None
        return {"playing": bool(row.get("is_playing")), "title": item["name"], "device": (row.get("device") or {}).get("name", ""),
                "by": ", ".join(a.get("name", "") for a in item.get("artists") or ()), "volume": (row.get("device") or {}).get("volume_percent")}
