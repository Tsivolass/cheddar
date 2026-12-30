"""The app for Android, signed by this Cheddar. The build on GitHub also lets Android's own checker and a real Android look at it."""

import io
import struct
import zipfile

import pytest

from cheddar import CheddarError, apk


@pytest.fixture
def app():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("AndroidManifest.xml", b"\3\0" * 900)
        z.writestr("classes.dex", bytes(range(256)) * 9000)      # more than one block of a megabyte
    return out.getvalue()


def check(data):
    """What Android does with it: find the block, check the signature, then the sums. Returns the certificate."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    def take(b):
        size = struct.unpack("<I", b[:4])[0]
        assert 4 + size <= len(b)
        return b[4:4 + size], b[4 + size:]
    end = data.rfind(b"PK\x05\x06")
    start = struct.unpack("<I", data[end + 16:end + 20])[0]
    assert data[start - 16:start] == b"APK Sig Block 42"
    size = struct.unpack("<Q", data[start - 24:start - 16])[0]
    begin = start - size - 8
    assert struct.unpack("<Q", data[begin:begin + 8])[0] == size
    length, kind = struct.unpack("<QI", data[begin + 8:begin + 20])
    assert kind == 0x7109871A and begin + 16 + length == start - 24
    signers, rest = take(data[begin + 20:start - 24])
    signer, more = take(signers)
    assert not rest and not more
    signed, signer = take(signer)
    signatures, signer = take(signer)
    public, signer = take(signer)
    signature = take(signatures)[0]
    public = serialization.load_der_public_key(public)
    public.verify(take(signature[4:])[0], signed, ec.ECDSA(hashes.SHA256()))
    digests, signed = take(signed)
    certificate = x509.load_der_x509_certificate(take(take(signed)[0])[0])
    assert certificate.public_key() == public
    wanted = take(take(digests)[0][4:])[0]
    assert wanted == apk._digest(data[:begin], data[start:end], data[end:end + 16] + struct.pack("<I", begin) + data[end + 20:])
    return certificate


def test_signed_it_is_still_the_same_app(app, store):
    signed = apk.sign(app, *apk._own(store))
    check(signed)
    with zipfile.ZipFile(io.BytesIO(signed)) as z, zipfile.ZipFile(io.BytesIO(app)) as before:
        assert z.testzip() is None and z.namelist() == before.namelist()


def test_the_key_stays_the_same_or_no_phone_takes_an_update(app, store):
    assert check(apk.sign(app, *apk._own(store))) == check(apk.sign(app, *apk._own(store)))


@pytest.mark.parametrize("broken", [b"", b"not an app" * 9, "cut", "signed"])
def test_a_damaged_one_is_not_signed(app, store, broken):
    data = app[:-30] if broken == "cut" else apk.sign(app, *apk._own(store)) if broken == "signed" else broken
    with pytest.raises(CheddarError):
        apk.sign(data, *apk._own(store))


def test_the_page_gives_it_away_only_with_the_key(app, store, monkeypatch, tmp_path):
    from test_server import Client

    from cheddar.commands import Assistant
    from cheddar.server import App
    page = App(Assistant(store), port=0, quiet=True)
    page.start()
    try:
        monkeypatch.setattr(apk, "_file", lambda name: tmp_path / name)
        web = Client(page)
        assert web("GET", "/cheddar.apk")[0] == 404
        (tmp_path / "phone.apk").write_bytes(app)
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{page.port}/cheddar.apk", timeout=20) as answer:
            assert answer.headers["Content-Type"] == "application/vnd.android.package-archive"
            check(answer.read())
    finally:
        page.stop()
