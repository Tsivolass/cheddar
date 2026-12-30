import base64
import json

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from cheddar import CheddarError, alerts
from cheddar.alerts import Alerts, allowed, encrypt

ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc"


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def raw(words):
    return base64.urlsafe_b64decode(words + "=" * (-len(words) % 4))


def key(words):
    return ec.derive_private_key(int.from_bytes(raw(words), "big"), ec.SECP256R1())


class Phone:
    """The other end: what a browser does with a push message."""

    def __init__(self, name="phone", endpoint=ENDPOINT):
        self.name, self.endpoint, self.own, self.secret = name, endpoint, ec.generate_private_key(ec.SECP256R1()), b"s" * 16
        self.public = alerts._public_bytes(self.own)

    def join(self, to):
        return to.add(self.name, self.endpoint, b64(self.public), b64(self.secret))

    def read(self, body, what="text"):
        salt, size, length = body[:16], int.from_bytes(body[16:20], "big"), body[20]
        sender, sealed = body[21:21 + length], body[21 + length:]
        assert (size, length) == (4096, 65)
        shared = self.own.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender))
        secret = HKDF(SHA256(), 32, self.secret, b"WebPush: info\0" + self.public + sender).derive(shared)
        get = lambda info, n: HKDF(SHA256(), n, salt, info).derive(secret)
        words = AESGCM(get(b"Content-Encoding: aes128gcm\0", 16)).decrypt(get(b"Content-Encoding: nonce\0", 12), sealed, None)
        return json.loads(words.rstrip(b"\x00")[:-1]).get(what)


@pytest.fixture
def sent():
    return []


@pytest.fixture
def told(store, sent):
    return Alerts(store, post=lambda *a: sent.append(a) or 201, wait=0.01)


def test_the_example_in_the_standard():
    """RFC 8291, section 5."""
    body = encrypt(b"When I grow up, I want to be a watermelon",
                   raw("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"), raw("BTBZMqHH6r4Tts7J_aSIgg"),
                   key("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), raw("DGv6ra1nlYgDCS1FRnbzlw"))
    assert b64(body) == ("DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_"
                         "yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


def test_a_phone_can_read_it_and_knows_who_sent_it(told, sent):
    phone = Phone()
    assert told.send(phone.join(told), "Someone came in.") == ""
    ((endpoint, body, headers),) = sent
    assert endpoint == ENDPOINT and phone.read(body) == "Someone came in." and b"Someone" not in body
    token, public = headers["Authorization"].removeprefix("vapid t=").split(", k=")
    assert public == told.public_key  # what the page gave the browser
    head, claims, signature = token.split(".")
    r, s = raw(signature)[:32], raw(signature)[32:]
    check = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw(public)).verify
    number = lambda b: int.from_bytes(b, "big")
    check(encode_dss_signature(number(r), number(s)), f"{head}.{claims}".encode(), ec.ECDSA(SHA256()))
    with pytest.raises(InvalidSignature):
        check(encode_dss_signature(number(r), number(s)), b"other", ec.ECDSA(SHA256()))
    assert json.loads(raw(claims))["aud"] == "https://fcm.googleapis.com" and "example.com" in json.loads(raw(claims))["sub"]


def test_only_real_message_services_are_contacted(told, sent):
    for good in (ENDPOINT, "https://web.push.apple.com/x", "https://updates.push.services.mozilla.com/wpush/v2/x",
                 "https://wns2-db5p.notify.windows.com/w/?token=x"):
        assert allowed(good), good
    for bad in ("http://fcm.googleapis.com/x", "https://evil.example/x", "https://fcm.googleapis.com.evil.example/x", "https://localhost/x",
                "https://fcm.googleapis.com:8443/x", "https://me@fcm.googleapis.com/x", "https://evilnotify.windows.com/x", "", "https://[bad", None):
        assert not allowed(bad), bad
        with pytest.raises(CheddarError):
            Phone(endpoint=bad).join(told)
    with pytest.raises(CheddarError):
        told.add("x", ENDPOINT, b64(b"\x04" + b"\x01" * 64), b64(b"s" * 16))  # not a point on the curve
    with pytest.raises(CheddarError):
        told.add("x", ENDPOINT, "?", "?")
    assert not told.phones() and not sent


def test_each_phone_gets_what_it_wants_once(told, sent):
    mine, other = Phone("Mine"), Phone("Other", ENDPOINT + "2")
    first, second = mine.join(told), other.join(told)
    assert mine.join(told) == first and len(told.phones()) == 2  # asking twice is still one phone
    told.choose(second, guard=False)
    assert told.tell("guard", "Someone came in.") == 1 and told.tell("guard", "Someone came in.") == 0
    assert told.tell("left", "You left without your keys.") == 2
    told.remove(first)
    assert [p["name"] for p in told.phones()] == ["other"]


@pytest.mark.parametrize("page, opened", [("tools#medicine", "/tools#medicine"), ("/tools#paying", "/tools#paying"), ("", None)])
def test_a_message_opens_the_page_it_is_about(told, sent, page, opened):
    """The page only opens addresses that begin with a slash, and half of my messages came without one."""
    phone = Phone()
    phone.join(told)
    assert told.tell("done", "Your vitamin D.", page) == 1
    assert phone.read(sent[0][1], "page") == opened


def test_a_phone_that_is_gone_is_removed_and_one_that_is_offline_is_not(store):
    status = [None]
    told = Alerts(store, post=lambda *a: status[0])
    number = Phone().join(told)
    assert "online" in told.send(number, "x") and told.phones()
    status[0] = 500
    assert "500" in told.send(number, "x") and told.phones()
    status[0] = 410
    assert "removed" in told.send(number, "x") and not told.phones()


class House:
    def __init__(self, *people):
        from types import SimpleNamespace as N
        self.rooms = [N(people=n, presence=N(here=n > 0)) for n in people]


def test_leaving_something_behind(told, sent, store):
    from test_friends import BOX, VECTOR
    phone = Phone()
    phone.join(told)
    keys = store.save_sighting(None, "keys", "keys", "on the desk", BOX, None, VECTOR, room="bedroom")
    told.house = House(0, 0)
    told._if_out()
    assert not sent  # nobody asked to be reminded
    store.set_important(keys)
    told.house = House(0, 1)
    told._if_out()
    assert not sent  # only in the other room
    told.house = House(0, 0)
    told("left", "bedroom")
    told._timer.join(5)
    assert [phone.read(body) for _, body, _ in sent] == ["You left without your keys. Last seen in the bedroom."]
    store.ghost = True
    told._last.clear()
    told._if_out()
    assert len(sent) == 1
