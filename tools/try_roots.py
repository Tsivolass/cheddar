import ssl
import urllib.request

import truststore

URL = "https://github.com/Tsivolass/cheddar/releases/latest/download/update.json"
for name, make in (("Python alone", ssl.create_default_context), ("as Windows does", lambda: truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)), ("Python alone again", ssl.create_default_context)):
    for url in ("https://github.com", URL, "https://huggingface.co"):
        try:
            c = make()
            with urllib.request.urlopen(url, timeout=20, context=c) as r:
                print(name, "|", url, "| ok", r.status, flush=True)
        except OSError as e:
            print(name, "|", url, "|", e, flush=True)
