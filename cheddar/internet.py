"""Safe connections to the internet, checked the way the computer itself does it.

Python on its own knows only the root certificates that are already stored in Windows. Windows fetches others the first time a program
needs them, but not for Python. So a browser and Claude could reach GitHub, while the updates said that there was no internet.
"""

import logging
import socket
import ssl
import sys
import urllib.error
import urllib.request

log = logging.getLogger("cheddar")


def context():
    """Certificates are always checked: by the system on Windows and Mac, by Python elsewhere."""
    if sys.platform in ("win32", "darwin"):
        try:
            import truststore                   # comes with the library for Claude
            return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        except ImportError:
            log.warning("no truststore here, so Python checks certificates by itself")
    return ssl.create_default_context()


def opened(request, timeout, *handlers):
    """The answer to a request, as from urlopen. If the computer doesn't know who vouches for a site, the public list of Mozilla decides."""
    def through(trust):
        return urllib.request.build_opener(urllib.request.HTTPSHandler(context=trust), *handlers).open(request, timeout=timeout)
    try:
        return through(context())
    except urllib.error.URLError as error:
        if not isinstance(error.reason, ssl.SSLCertVerificationError):
            raise
        log.info("the computer doesn't know this certificate: %s", error.reason)
        import certifi
        return through(ssl.create_default_context(cafile=certifi.where()))


def why(error, site):
    """What went wrong with a connection, as a sentence."""
    reason = getattr(error, "reason", None) or error
    if isinstance(reason, ssl.SSLCertVerificationError):
        return f"There is internet, but this computer doesn't trust the certificate it got for {site}. A wrong clock or an antivirus program can cause that."
    if isinstance(reason, socket.gaierror):
        return f"I couldn't find {site}. Is there internet?"
    if isinstance(reason, TimeoutError):
        return f"{site} took too long to answer. Try again in a minute."
    if isinstance(reason, ConnectionRefusedError | ConnectionResetError | ssl.SSLError):
        return f"Something on this computer or network blocks me from {site}. A firewall or an antivirus program can do that."
    return f"I couldn't reach {site} ({reason})."
