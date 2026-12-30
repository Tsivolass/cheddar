"""Messages on the owner's phones, also when they are out: Web Push, which every browser has built in.

A message goes through the push service of the phone's browser (Google, Apple, Mozilla or Microsoft). It is encrypted
for the phone first (RFC 8291), so the service learns when something was sent, but not what. Nothing is sent before a
phone asks for it on the Settings page.
"""

import base64
import http.client
import json
import logging
import secrets
import struct
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from . import CheddarError, internet, text

log = logging.getLogger("cheddar")

# Only these are ever contacted, whatever a page says.
SERVICES = ("fcm.googleapis.com", "web.push.apple.com", ".push.apple.com", "updates.push.services.mozilla.com",
            ".push.services.mozilla.com", ".notify.windows.com")
KINDS = {"guard": 60, "left": 600, "rules": 5, "done": 60}  # seconds between two messages of a kind about the same thing
OUT_FOR = 60.0                      # this long without anybody in view is "you left"
MOST_PHONES = 10


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _raw(words, length):
    try:
        raw = base64.urlsafe_b64decode(str(words) + "=" * (-len(str(words)) % 4))
    except ValueError:
        raw = b""
    if len(raw) != length:
        raise CheddarError("That phone sent something I can't read. Try again.")
    return raw


def _public_bytes(key):
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    return key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


def encrypt(message, phone_key, phone_secret, own=None, salt=None):
    """The body of a push message (RFC 8291 with aes128gcm). `own` and `salt` are only given by tests."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.hashes import SHA256
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    own, salt = own or ec.generate_private_key(ec.SECP256R1()), salt or secrets.token_bytes(16)
    public, derive = _public_bytes(own), lambda secret, salt, info, n: HKDF(SHA256(), n, salt, info).derive(secret)
    shared = own.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), phone_key))
    secret = derive(shared, phone_secret, b"WebPush: info\0" + phone_key + public, 32)
    key = derive(secret, salt, b"Content-Encoding: aes128gcm\0", 16)
    nonce = derive(secret, salt, b"Content-Encoding: nonce\0", 12)
    return salt + struct.pack("!IB", 4096, len(public)) + public + AESGCM(key).encrypt(nonce, message + b"\x02", None)


def allowed(endpoint):
    try:
        url = urlsplit(endpoint)
        host = (url.hostname or "").lower()
        return (url.scheme == "https" and url.port in (None, 443) and not url.username and len(endpoint) < 1000
                and any(host == s or s[0] == "." and host.endswith(s) for s in SERVICES))
    except (ValueError, TypeError, AttributeError):
        return False


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _post(endpoint, body, headers):
    """Returns the status, or None if there is no connection."""
    try:
        with internet.opened(urllib.request.Request(endpoint, body, headers, method="POST"), 15, _NoRedirects) as response:
            return response.status
    except urllib.error.HTTPError as error:
        with error:
            return error.code
    except (OSError, http.client.HTTPException):
        return None


class Alerts:
    """Which phones want to be told what, kept in the memory's `state`."""

    def __init__(self, store, house=None, post=_post, wait=OUT_FOR):
        self.store, self.house, self.post, self.wait = store, house, post, wait
        self._lock = threading.Lock()
        self._last = {}
        self._timer = None
        self.also = lambda kind, message: None      # hears of it as well, such as what calls the owner's phone

    # -- phones ----------------------------------------------------------------------------------

    def _phones(self):
        return self.store.get_state("phones", {})

    def _key(self):
        """This Cheddar's own signing key. Push services tie a phone's permission to it."""
        from cryptography.hazmat.primitives.asymmetric import ec
        with self._lock:
            number = self.store.get_state("push_key")
            if number is None:
                number = _b64(ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, "big"))
                self.store.set_state("push_key", number)
        return ec.derive_private_key(int.from_bytes(_raw(number, 32), "big"), ec.SECP256R1())

    @property
    def public_key(self):
        return _b64(_public_bytes(self._key()))

    def phones(self):
        return [{"id": i, **{k: p.get(k, True) for k in ("name", *KINDS)}, "since": p["since"]} for i, p in self._phones().items()]

    def add(self, name, endpoint, key, secret):
        from cryptography.hazmat.primitives.asymmetric import ec
        if not allowed(endpoint):
            raise CheddarError("I don't know the message service of that browser. Try Chrome, Edge, Firefox or Safari.")
        point, _ = _raw(key, 65), _raw(secret, 16)
        try:
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point)
        except ValueError:
            raise CheddarError("That phone sent something I can't read. Try again.") from None
        with self._lock:
            phones = self._phones()
            number = next((i for i, p in phones.items() if p["endpoint"] == endpoint), None)
            if number is None and len(phones) >= MOST_PHONES:
                raise CheddarError("That's enough phones. Remove one first.")
            number = number or secrets.token_hex(6)
            phones[number] = {**dict.fromkeys(KINDS, True), "since": time.time(), **phones.get(number, {}),
                              "name": text.clean_name(name) or "phone", "endpoint": endpoint, "key": key, "secret": secret}
            self.store.set_state("phones", phones)
        return number

    def choose(self, number, **kinds):
        with self._lock:
            phones = self._phones()
            if number not in phones:
                raise CheddarError("I don't have that phone any more.")
            phones[number].update({k: on for k, on in kinds.items() if k in KINDS and on is not None})
            self.store.set_state("phones", phones)

    def remove(self, number):
        with self._lock:
            phones = self._phones()
            if phones.pop(number, None):
                self.store.set_state("phones", phones)

    # -- sending -----------------------------------------------------------------------------------

    def __call__(self, kind, message, page=""):
        """Something happened that a phone may want to know. `page`: what to open when it is pressed. Returns at once."""
        if kind == "left":
            with self._lock:
                if self._timer:
                    self._timer.cancel()
                self._timer = threading.Timer(self.wait, self._if_out)
                self._timer.daemon = True
                self._timer.start()
        else:
            self.also(kind, message)
            threading.Thread(target=self.tell, args=(kind, message, page), name="alert", daemon=True).start()

    def _if_out(self):
        """Everybody left some room a while ago. If they are nowhere else either, say what stayed behind."""
        try:
            if self.house is None or self.store.ghost or any(r.people or r.presence.here for r in self.house.rooms):
                return
            left = [r for r in self.store.objects(visible=True) if r["important"]]
            if left:
                names = text.join(list(dict.fromkeys(r["name"] for r in left)))
                rooms = text.join(list(dict.fromkeys(r["room"] for r in left)))
                message = f"You left without your {names}. Last seen in the {rooms}."
                self.also("left", message)
                self.tell("left", message)
        except Exception:  # Cheddar is stopping
            log.exception("could not check what was left behind")

    def tell(self, kind, message, page=""):
        """Send to every phone that wants this kind, but not the same thing again and again."""
        now = time.monotonic()
        with self._lock:
            if now - self._last.get((kind, message), -1e9) < KINDS[kind]:
                return 0
            self._last = {k: t for k, t in self._last.items() if now - t < max(KINDS.values())}
            self._last[kind, message] = now
        return sum(self.send(i, message, page) == "" for i, p in self._phones().items() if p.get(kind, True))

    def send(self, number, message, page=""):
        """Returns "" if it was accepted, or a sentence."""
        phone = self._phones().get(number)
        if phone is None:
            return "I don't have that phone any more."
        try:
            body = encrypt(json.dumps({"text": message[:300], **({"page": "/" + page.lstrip("/")} if page else {})}).encode(), _raw(phone["key"], 65), _raw(phone["secret"], 16))
            status = self.post(phone["endpoint"], body, self._headers(phone["endpoint"]))
        except Exception as error:
            log.error("alert: %s: %s", type(error).__name__, error)
            return "I couldn't prepare the message."
        if status in (404, 410):  # it was uninstalled, or the permission was taken back
            self.remove(number)
            return f"{phone['name']} doesn't take messages from me any more, so I removed it."
        if status is None:
            return "I couldn't reach the message service. Is this computer online?"
        return "" if 200 <= status < 300 else f"The message service refused it (error {status})."

    def _headers(self, endpoint):
        """A token that shows the message is from who the phone gave its permission to (RFC 8292)."""
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
        from cryptography.hazmat.primitives.hashes import SHA256
        key, url = self._key(), urlsplit(endpoint)
        # The contact is a made-up address: nobody's real one is given away.
        claims = {"aud": f"https://{url.hostname}", "exp": int(time.time()) + 12 * 3600, "sub": "mailto:nobody@example.com"}
        token = ".".join(_b64(json.dumps(part, separators=(",", ":")).encode()) for part in ({"typ": "JWT", "alg": "ES256"}, claims))
        r, s = decode_dss_signature(key.sign(token.encode(), ec.ECDSA(SHA256())))
        token += "." + _b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
        return {"Authorization": f"vapid t={token}, k={_b64(_public_bytes(key))}", "Content-Encoding": "aes128gcm",
                "Content-Type": "application/octet-stream", "TTL": "3600", "Urgency": "high", "User-Agent": "web-push"}
