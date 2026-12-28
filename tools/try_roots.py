import ssl
import urllib.request

import certifi
import truststore

URL = "https://github.com/Tsivolass/cheddar/releases/latest/download/update.json"
for name, make in (("Python alone", ssl.create_default_context), ("with certifi", lambda: ssl.create_default_context(cafile=certifi.where())),
                   ("as Windows does", lambda: truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)), ("Python alone again", ssl.create_default_context)):
    try:
        with urllib.request.urlopen(URL, timeout=20, context=make()) as r:
            print(name, "| ok", r.status, flush=True)
    except OSError as e:
        print(name, "|", e, flush=True)
