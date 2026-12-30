"""Cheddar's app for Android, signed with this Cheddar's own key.

Android only installs a signed app, and only lets the same key update it. A key that everybody could read in the public
repository would protect nobody, so each Cheddar makes its own, and signs the app when a phone asks for it (APK Signature Scheme v2).
"""

import datetime
import struct
from importlib import resources

from . import CheddarError

APP = 2                         # the app's own version: one more whenever something in android/ changes
KEY = "app_key"                 # state of the store
_CHUNK = 1 << 20
_SCHEME, _ECDSA = 0x7109871A, 0x0201


def _file(name):
    return resources.files("cheddar").joinpath(name)


def there():
    return _file("phone.apk").is_file()


def signed(store):
    """The app, ready to be installed."""
    if not there():
        raise CheddarError("The app isn't in this Cheddar. It comes with the installed one.")
    return sign(_file("phone.apk").read_bytes(), *_own(store))


def _own(store):
    """(private key, certificate), made once and kept."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    kept = store.get_state(KEY)
    if kept:
        return serialization.load_pem_private_key(kept.encode(), None), x509.load_pem_x509_certificate(kept.encode())
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Cheddar")])
    now = datetime.datetime(2026, 1, 1)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now).not_valid_after(now.replace(year=2076)).sign(key, hashes.SHA256()))
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()) + certificate.public_bytes(serialization.Encoding.PEM)
    store.set_state(KEY, pem.decode())
    return key, certificate


def _long(*parts):
    """Each with its length in front, and all of it together again."""
    return b"".join(struct.pack("<I", len(p)) + p for p in parts)


def _digest(*sections):
    from hashlib import sha256
    sums = [sha256(b"\xa5" + struct.pack("<I", len(part)) + part).digest() for s in sections for i in range(0, len(s), _CHUNK) for part in [s[i:i + _CHUNK]]]
    return sha256(b"\x5a" + struct.pack("<I", len(sums)) + b"".join(sums)).digest()


def sign(apk, key, certificate):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    end = apk.rfind(b"PK\x05\x06")
    if end < 0 or end + 22 != len(apk):
        raise CheddarError("The app is damaged. Update Cheddar, then try again.")
    size, start = struct.unpack("<II", apk[end + 12:end + 20])
    files, directory, last = apk[:start], apk[start:start + size], apk[end:]
    if start + size != end or files[-16:] == b"APK Sig Block 42":
        raise CheddarError("The app is damaged. Update Cheddar, then try again.")
    digest = struct.pack("<I", _ECDSA) + _long(_digest(files, directory, last))
    data = _long(_long(digest), _long(certificate.public_bytes(serialization.Encoding.DER)), b"")
    signature = struct.pack("<I", _ECDSA) + _long(key.sign(data, ec.ECDSA(hashes.SHA256())))
    public = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    value = _long(_long(_long(data, _long(signature), public)))
    pair = struct.pack("<QI", len(value) + 4, _SCHEME) + value
    around = struct.pack("<Q", len(pair) + 24)
    block = around + pair + around + b"APK Sig Block 42"
    return files + block + directory + last[:16] + struct.pack("<I", start + len(block)) + last[20:]
