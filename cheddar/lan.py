"""Talking to things at home, such as a TV or a lamp bridge, and to web services.

Such devices make their own certificates, which nobody vouches for. So the certificate is remembered when a device is
added, and from then on only that one will do: another device at the same address gets nothing.
"""

import hashlib
import http.client
import ipaddress
import json
import re
import socket
import ssl
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from . import CheddarError

LARGEST = 8 << 20


class Refused(OSError):
    """The other side answered, but not with what was asked for. `status` and `body` are what it said."""

    def __init__(self, status, body):
        super().__init__(f"error {status}")
        self.status, self.body = status, body


def home_address(words):
    """An address in the home network, as typed. Anything else is refused."""
    try:
        address = ipaddress.IPv4Address(str(words).strip())
    except ValueError:
        raise CheddarError("That should be an address such as 192.168.1.20.") from None
    if not address.is_private or address.is_loopback or address.is_unspecified or address.is_multicast:
        raise CheddarError("That address isn't in your home network. It usually starts with 192.168.")
    return str(address)


def own_certificate():
    """For devices whose certificate nobody vouches for. Check it with `pin_of`."""
    context = ssl.create_default_context()
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    return context


def pin_of(connection):
    return hashlib.sha256(connection.getpeercert(True) or b"").hexdigest()


def ask_device(address, method, path, data=None, pin=None, port=443, timeout=6):
    """(answer, pin) from a device with its own certificate. With a `pin`, nothing is sent to a device that has another."""
    connection = http.client.HTTPSConnection(address, port, timeout=timeout, context=own_certificate())
    try:
        connection.connect()
        found = pin_of(connection.sock)
        if pin and found != pin:
            raise CheddarError("Another device answered at that address, so I sent it nothing. If you replaced or updated yours, "
                               "remove it on the Control page and add it again.")
        connection.request(method, path, json.dumps(data) if data is not None else None, {"Content-Type": "application/json"})
        reply = connection.getresponse()
        body = reply.read(LARGEST)
        if reply.status >= 400:
            raise Refused(reply.status, body)
        return json.loads(body or b"null"), found
    except (http.client.HTTPException, ValueError) as error:
        raise OSError(str(error)) from None
    finally:
        connection.close()


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url, data=None, headers=None, method=None, timeout=12, proxies=None):
    """The body of an ordinary web address. Raises OSError without a connection, and Refused if it isn't a success."""
    openers = [_NoRedirects, urllib.request.HTTPSHandler(context=ssl.create_default_context())]
    if proxies is not None:
        openers.append(urllib.request.ProxyHandler(proxies))
    request = urllib.request.Request(url, data, headers or {}, method=method)
    try:
        with urllib.request.build_opener(*openers).open(request, timeout=timeout) as reply:
            return reply.read(LARGEST)
    except urllib.error.HTTPError as error:
        with error:
            raise Refused(error.code, error.read(1 << 16)) from None
    except http.client.HTTPException as error:
        raise OSError(str(error)) from None


def fetch_json(*args, **kw):
    try:
        return json.loads(fetch(*args, **kw) or b"null")
    except ValueError:
        raise OSError("not an answer I understand") from None


def discover(kind, seconds=3.0):
    """{address: headers} of the devices at home that say they are of this kind (SSDP)."""
    ask = (f"M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\nST: {kind}\r\n\r\n").encode()
    found = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(0.4)
        try:
            for _ in range(2):
                s.sendto(ask, ("239.255.255.250", 1900))
        except OSError:
            return found
        import time
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            try:
                answer, (address, _) = s.recvfrom(4096)
            except OSError:
                continue
            if kind.encode() in answer:
                found[address] = {k.lower(): v.strip() for k, v in re.findall(r"^([\w.-]+):(.*)$", answer.decode("utf-8", "replace"), re.M)}
    return found


def base_address(words):
    """'http://192.168.1.5:8123' from what was typed for a server at home, or a CheddarError."""
    words = words.strip().rstrip("/")
    if "://" not in words:
        words = "http://" + words
    try:
        parts = urlsplit(words)
        port = parts.port
    except ValueError:
        parts = port = None
    if not parts or parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.path or parts.query:
        raise CheddarError("That should be an address such as http://192.168.1.5:8123.")
    return f"{parts.scheme}://{parts.hostname}" + (f":{port}" if port else "")
