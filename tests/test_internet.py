"""Connections: certificates that only one of the two lists knows, and saying what is really wrong."""

import datetime
import http.server
import ipaddress
import socket
import ssl
import threading
import urllib.error

import certifi
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from cheddar import CheddarError, internet, update


def _certificate(name, issuer=None):
    key, now = ec.generate_private_key(ec.SECP256R1()), datetime.datetime.now(datetime.timezone.utc)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    signer, by = issuer or (None, key)
    use = x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False, data_encipherment=False, key_agreement=False,
                        key_cert_sign=not issuer, crl_sign=not issuer, encipher_only=False, decipher_only=False)
    made = (x509.CertificateBuilder().subject_name(subject).issuer_name(signer.subject if signer else subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(1)).not_valid_after(now + datetime.timedelta(1))
            .add_extension(x509.BasicConstraints(not issuer, None), True).add_extension(use, True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(by.public_key()), False)
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False))
    return made.sign(by, hashes.SHA256()), key


@pytest.fixture
def site(tmp_path):
    """(address, file with the root certificate) of a server that this computer doesn't trust."""
    root = _certificate("A root nobody knows")
    leaf, key = _certificate("127.0.0.1", root)
    pem = serialization.Encoding.PEM
    (tmp_path / "root.pem").write_bytes(root[0].public_bytes(pem))
    (tmp_path / "leaf.pem").write_bytes(leaf.public_bytes(pem) + key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"version": "99.0.0", "file": "cheddar-99.0.0-py3-none-any.whl", "sha256": "' + b"0" * 64 + b'"}')

        def log_message(self, *args):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.handle_error = lambda *args: None        # a client that hangs up is what is tested here
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / "leaf.pem")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    yield f"https://127.0.0.1:{server.server_address[1]}", str(tmp_path / "root.pem")
    server.shutdown()
    server.server_close()


def test_the_second_list_is_tried(site, monkeypatch):
    address, root = site
    monkeypatch.setenv("CHEDDAR_RELEASES", address)
    monkeypatch.setattr(certifi, "where", lambda: root)      # the computer doesn't know this root, and the list that comes with me does
    assert update.look()["version"] == "99.0.0"


def test_a_certificate_nobody_knows_is_refused(site, monkeypatch):
    monkeypatch.setenv("CHEDDAR_RELEASES", site[0])
    with pytest.raises(CheddarError, match="There is internet, but this computer doesn't trust"):
        update.look()


@pytest.mark.parametrize("error, words", [
    (socket.gaierror(11001, "getaddrinfo failed"), "Is there internet"),
    (TimeoutError("timed out"), "took too long"),
    (ConnectionResetError(10054, "closed"), "antivirus"),
    (ConnectionRefusedError(10061, "no"), "antivirus"),
    (OSError(101, "Network is unreachable"), "couldn't reach GitHub"),
])
def test_what_is_wrong(error, words):
    for e in (error, urllib.error.URLError(error)):
        assert words in internet.why(e, "GitHub")
