"""Opening the page to phones, and choosing a microphone, with pretend programs behind them."""

import json
import sys
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from cheddar import CheddarError, cli, phones

NAME = "laptop.tail1234.ts.net"


@pytest.fixture
def tailscale(tmp_path, monkeypatch):
    """A `tailscale` that keeps its state in a file and writes down how it was called."""
    script, state = tmp_path / "tailscale.py", tmp_path / "state.json"
    script.write_text(f"""
import json, sys, time
file = {str(state)!r}
state = json.load(open(file))
words = sys.argv[1:]
state["calls"].append(words)
json.dump(state, open(file, "w"))
if words[0] == "status":
    print(json.dumps({{"BackendState": state["backend"], "Self": {{"DNSName": "{NAME.capitalize()}."}}}}))
elif words[1] == "status":
    print(json.dumps({{"Web": {{"{NAME}:443": {{"Handlers": {{"/": {{"Proxy": state["proxy"]}}}}}}}}}} if state["proxy"] else {{}}))
elif state["https"]:
    state["proxy"] = "http://127.0.0.1:" + words[-1]
    json.dump(state, open(file, "w"))
else:
    print("Serve is not enabled on your tailnet.\\nTo enable, visit:\\n\\n  https://login.tailscale.com/f/serve?node=abc\\n", flush=True)
    time.sleep(30)
""")
    monkeypatch.setattr(phones, "tailscale_program", lambda: "tailscale")
    run, popen = phones.subprocess.run, phones.subprocess.Popen
    fake = lambda real: lambda words, **kw: real([sys.executable, str(script), *words[1:]], **kw)
    monkeypatch.setattr(phones, "subprocess", SimpleNamespace(
        run=fake(run), Popen=fake(popen), **{n: getattr(phones.subprocess, n) for n in ("PIPE", "STDOUT", "DEVNULL", "TimeoutExpired", "SubprocessError")}))

    class Control:
        def set(self, **changes):
            state.write_text(json.dumps({"backend": "Running", "proxy": None, "https": True, "calls": [], **changes}))

        @property
        def served(self):
            return [c for c in json.loads(state.read_text())["calls"] if "--bg" in c]
    control = Control()
    control.set()
    return control


def test_the_page_gets_its_address_once(tailscale):
    assert phones.open_to_phones(8000) == NAME == phones.open_to_phones(8000)
    assert tailscale.served == [["serve", "--bg", "8000"]]


def test_what_else_uses_the_address_is_left_alone(tailscale):
    tailscale.set(proxy="http://127.0.0.1:3000")
    with pytest.raises(CheddarError, match="something else"):
        phones.open_to_phones(8000)
    assert not tailscale.served


def test_what_is_missing_is_said(tailscale, monkeypatch):
    tailscale.set(https=False)
    with pytest.raises(CheddarError, match=r"https://login\.tailscale\.com/f/serve\?node=abc"):
        phones.open_to_phones(8000, patience=3)
    tailscale.set(backend="Stopped")
    with pytest.raises(CheddarError, match="not connected"):
        phones.open_to_phones(8000)
    monkeypatch.setattr(phones, "tailscale_program", lambda: None)
    with pytest.raises(CheddarError, match="isn't installed"):
        phones.open_to_phones(8000)


def test_the_code_can_be_scanned():
    words = f"https://{NAME}/?key=abcdefghijklmnopqrstuv"
    picture = cv2.imdecode(np.frombuffer(phones.qr(words), np.uint8), cv2.IMREAD_COLOR)
    assert cv2.QRCodeDetector().detectAndDecode(picture)[0] == words


def test_changing_the_microphone(monkeypatch):
    from cheddar import voice
    log = []

    class Voice:
        def __init__(self, assistant, ears, mouth, quiet, note, on_quit, microphone):
            self.ears, self.mouth, self.wanted, self.mic = ears, mouth, microphone, SimpleNamespace(name=microphone or "usual")

        def start(self):
            if self.wanted == "broken":
                raise CheddarError("It wouldn't start.")
            log.append(("on", self.wanted))

        def stop(self):
            log.append(("off", self.wanted))

        def speak(self, words):
            pass

    def find(kind, wanted):
        if wanted == "missing":
            raise CheddarError("I can't find it.")
    for name, fake in (("LocalVoice", Voice), ("find_device", find), ("Ears", object), ("Mouth", object)):
        monkeypatch.setattr(voice, name, fake)
    monkeypatch.setattr(cli, "load_models", lambda names: None)
    app, speakers = SimpleNamespace(local_voice=None, mouth=None, note=lambda line: None), []
    use = cli.microphone_chooser(app, None, speakers, False, None)
    assert use("") == "usual" and use("usb") == "usb"
    ears = app.local_voice.ears
    for bad in ("missing", "broken"):  # the one that worked goes on
        with pytest.raises(CheddarError):
            use(bad)
        assert app.local_voice.wanted == "usb" and app.local_voice.ears is ears and speakers == [app.local_voice.speak]
    assert use(None) is None and app.local_voice is None and not speakers
    assert log == [("on", ""), ("off", ""), ("on", "usb"), ("off", "usb"), ("on", "usb"), ("off", "usb")]
