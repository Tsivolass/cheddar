import sys
import types
from pathlib import Path

import numpy as np
import pytest
from conftest import voice

from cheddar import CheddarError, cli, letters
from cheddar import voice as voice_module
from cheddar.voice import (RATE, Conversation, Ears, Microphone, Resampler, after_wake, describe_sound, find_device, identify,
                           is_a_cheddar, list_microphones, resample)

# All of these were written by the speech recogniser for a synthetic voice saying "hey Cheddar".
HEARD = ["Hey Cheddar, where are my keys?", "Hey shudder, where are my keys?", "Hey shutter, where are my keys?",
         "Hey, Shedder, where are my keys?", "Hey Shedar, where are my keys?", "Hey shetter where are my keys",
         "A shudder, where are my keys?", "H. Shedder, where are my keys?", "Cheddar, where are my keys?",
         "Okay Cheddar, where are my keys?", "Um, hey Cheddar where are my keys",
         # these from voices with an accent
         "He chattered, where are my keys?", "He chatted, Where are my keys?", "Headchatter where are my keys"]


@pytest.mark.parametrize("sentence", HEARD)
def test_wake(sentence):
    assert after_wake(sentence).lower().startswith("where are my keys")


@pytest.mark.parametrize("sentence", [
    "Hey, check the door before you leave.", "Shredded cheddar is in the fridge.", "Cheddar is my favourite cheese.",
    "I'd like some cheddar cheese.", "Hey Jennifer, did you get the letter?", "He cheated on the test.",
    "Hey, better weather is coming.", "Hey Siri, set a timer.", "They cheered her on.", "Hey Jude", "Hey Judy, come here",
    "Hey Jodie, come here", "He should do it.", "A shed is out back.", "He shut the door", "", "The hey cheddar thing",
    "Hey Jenna, where are my keys?", "Hey Peter, where are my keys?", "The cheddar is in the fridge.", "Hey Chad, where are you?",
    "Hey Charlie, turn the music down.", "Hey Shadow, what's up?", "Hey teacher, where is my book?", "I shattered my phone.",
    "He chatted with Ana.", "He cheated. Where did he go?", "He chattered all day.",
])
def test_not_wake(sentence):
    assert after_wake(sentence) is None


def test_just_the_name():
    assert after_wake("Hey Cheddar.") == ""


class FakeEars:
    def __init__(self):
        self.print = None

    def transcribe(self, samples):
        return self.sentence

    def voiceprint(self, samples):
        return self.print


@pytest.fixture
def talk(cheddar):
    said = []
    t = Conversation(cheddar, FakeEars(), said.append)
    t.said = said

    def hear(sentence, seconds=1.5, print=None):
        t.ears.sentence, t.ears.print = sentence, print
        return t.hear(np.zeros(int(seconds * RATE), np.float32))
    t.say = hear
    return t


def test_one_shot(talk):
    assert talk.say("Hey Cheddar, add my passport.") and "passport" in talk.said[0]


def test_two_step(talk, store):
    store.set_state("conversation", False)
    assert talk.say("Hey Cheddar.") is None and talk.said == ["Yes?"]
    assert "passport" in talk.say("Add my passport.", 0.1).text
    assert talk.say("Add my wallet.", 0.1) is None, "only one sentence follows Yes?"


def test_chatter_is_ignored(talk):
    assert talk.say("Add my passport.") is None and talk.said == []


def test_only_first_line_is_spoken(talk):
    talk.say("Hey Cheddar, help.")
    assert "\n" not in talk.said[0]


def test_voices(talk, store):
    me = voice(seed=5).embedding
    talk.say("Hey Cheddar, this is Tziv. Tziv is bypass.", print=me)
    assert store.people()[0][:2] == ("tziv", "bypass")
    talk.say("Hey Cheddar, ghost mode.", print=voice(seed=6).embedding)
    assert not store.ghost
    talk.say("Hey Cheddar, ghost mode.", print=None)  # too short to tell who it is: refuse
    assert not store.ghost
    talk.say("Hey Cheddar, ghost mode.", print=me)
    assert store.ghost


def test_identify():
    a, b = voice(seed=1).embedding, voice(seed=2).embedding
    people = [("ana", "trusted", a), ("bob", "bypass", b)]
    assert identify(a, people) == ("ana", "trusted") and identify(b, people) == ("bob", "bypass")
    assert identify(voice(seed=3).embedding, people) == ("", "") and identify(None, people) == ("", "")


def test_resample_keeps_pitch_and_length():
    tone = np.sin(2 * np.pi * 440 * np.arange(48000) / 48000).astype(np.float32)
    out = resample(tone, 48000)
    assert len(out) == RATE and np.argmax(np.abs(np.fft.rfft(out))) == 440


@pytest.mark.parametrize("rate", [44100, 48000, 8000])
def test_blocks_are_resampled_without_seams(rate):
    tone = np.sin(2 * np.pi * 440 * np.arange(rate) / rate).astype(np.float32)
    convert = Resampler(rate)
    blocks = np.concatenate([convert(tone[i:i + rate // 10]) for i in range(0, rate, rate // 10)])
    assert len(blocks) > 0.99 * RATE
    assert np.allclose(blocks, resample(tone, rate)[:len(blocks)], atol=1e-3)
    assert np.allclose(blocks[100:], np.sin(2 * np.pi * 440 * np.arange(len(blocks)) / RATE)[100:], atol=0.01)


def test_listen_now_needs_no_wake_phrase(talk, store):
    store.set_state("conversation", False)
    talk.listen_now()
    assert "passport" in talk.say("Add my passport.", 0.1).text
    assert talk.say("Add my wallet.", 0.1) is None, "only one sentence"
    talk.listen_now(seconds=-1)
    assert talk.say("Add my wallet.", 0.1) is None, "too late"


def test_last_heard_is_kept_only_until_it_matters(talk, store, cheddar):
    talk.say("Hey Jenna, where are my keys?")
    assert talk.last_heard == "Hey Jenna, where are my keys?"
    talk.say("Hey Cheddar, add my passport.")
    assert talk.last_heard == ""
    talk.say("Secret things.")
    cheddar.handle("forget my passport")
    assert talk.last_heard == ""
    cheddar.handle("ghost mode")
    talk.say("Secret things.")
    assert talk.last_heard == ""


# -- the part of Ears that needs no models ---------------------------------------------------


class FakeDetector:
    """Calls anything above 0.1 speech, and finishes it at the first quiet block."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.at, self.start, self.kept, self.done = 0, None, [], []

    def accept_waveform(self, samples):
        if np.abs(samples).max() > 0.1:
            self.start = self.at if self.start is None else self.start
            self.kept.append(samples)
        elif self.start is not None:
            self.done.append(types.SimpleNamespace(start=self.start, samples=np.concatenate(self.kept)))
            self.start, self.kept = None, []
        self.at += len(samples)

    front = property(lambda self: self.done[0])

    def empty(self):
        return not self.done

    def pop(self):
        self.done.pop(0)


@pytest.fixture
def ears():
    e = Ears.__new__(Ears)
    e.vad, e.lock = FakeDetector(), voice_module.threading.Lock()
    e._forget()
    return e


def test_quiet_speech_is_turned_up_for_the_detector_only(ears):
    hum = np.random.default_rng(0).uniform(-1, 1, 3 * RATE).astype(np.float32) * 0.0002
    sound = hum.copy()
    sound[RATE:2 * RATE] *= 60  # peaks near 0.012
    done = [s for i in range(0, len(sound), 1600) for s in ears.feed(sound[i:i + 1600])]
    assert len(done) == 1 and np.array_equal(done[0], sound[RATE - 6400:2 * RATE])


def test_level_is_a_meter(ears):
    ears.feed(np.zeros(1600, np.float32))
    assert ears.level == 0
    levels = []
    for size in (0.003, 0.03, 0.3, 1.0):
        ears.feed(np.tile(np.float32([size, -size]), 800))
        levels.append(ears.level)
    assert levels == sorted(levels) and 0.1 < levels[0] < 0.3 and levels[-1] == pytest.approx(1)
    ears.reset()
    assert ears.level == 0


# -- choosing a microphone ----------------------------------------------------------------------


class FakeSound(types.ModuleType):
    """Stands in for sounddevice, listing what Windows lists for a webcam, a headset and a speaker."""

    MICS = ["Microphone (HD Pro Webcam C920 with a long name)", "Headset (Blue Wireless)"]

    def __init__(self, apis=("MME", "Windows DirectSound", "Windows WASAPI"), refuses=()):
        super().__init__("sounddevice")
        self.apis, self.devices, self.refuses, self.opened = [], [], refuses, []
        for n, api in enumerate(apis):
            first = len(self.devices)
            names = [m[:31] for m in self.MICS] if api == "MME" else self.MICS
            for name, inputs in [*((m, 2) for m in names), ("Speakers", 0)]:
                self.devices.append({"index": len(self.devices), "name": name, "hostapi": n, "max_input_channels": inputs,
                                     "default_samplerate": 48000.0 if "WASAPI" in api else 44100.0})
            self.apis.append({"name": api, "default_input_device": first + 1})

    def query_devices(self, device=None, kind=None):
        if kind:
            if not self.devices:
                raise ValueError("no default device")
            return self.devices[self.apis[0]["default_input_device"]]
        return self.devices

    def query_hostapis(self, index=None):
        return self.apis if index is None else self.apis[index]

    def WasapiSettings(self, auto_convert):
        return "converting"

    def InputStream(self, device, **settings):
        if self.apis[self.devices[device]["hostapi"]]["name"] in self.refuses:
            raise RuntimeError("Invalid device")
        self.opened.append((device, settings))
        return types.SimpleNamespace(start=lambda: None, close=lambda: None, active=True)


@pytest.fixture
def sound(monkeypatch):
    def use(**settings):
        fake = FakeSound(**settings)
        monkeypatch.setitem(sys.modules, "sounddevice", fake)
        return fake
    use()
    return use


def test_each_microphone_is_listed_once(sound, capsys):
    assert list_microphones() == [(6, FakeSound.MICS[0], False), (7, FakeSound.MICS[1], True)]
    assert cli.main(["mics"]) == 0
    assert "7: Headset (Blue Wireless) (used unless" in capsys.readouterr().out
    sound(apis=("ALSA",))
    assert [m[0] for m in list_microphones()] == [0, 1]


def test_picking_a_microphone(sound):
    assert find_device("input")["index"] == 7
    assert find_device("input", "webcam")["index"] == 6 and find_device("input", "6")["index"] == 6
    assert find_device("input", 1)["index"] == 1, "a number from another list still works"
    for wrong in ("yeti", "8", "99"):  # 8 is a speaker
        with pytest.raises(CheddarError, match=r"called \w+\. I can see: 6, Microphone .*; 7, Headset \(Blue Wireless\)\."):
            find_device("input", wrong)


def test_no_microphone_at_all(sound, capsys):
    sound(apis=())
    assert cli.main(["mics"]) == 1
    assert "can't find a microphone" in capsys.readouterr().err


def test_microphone_falls_back_to_another_sound_system(sound):
    good = sound()
    with Microphone("webcam") as mic:
        assert good.opened[0][0] == 6 and good.opened[0][1]["extra_settings"] == "converting" and mic.rate == 48000
        good.opened[0][1]["callback"](np.ones((4800, 1), np.float32), 4800, None, None)
        assert 1500 < len(mic.read()) <= 1600
    picky = sound(refuses=("Windows WASAPI",))
    with Microphone("webcam") as mic:
        assert picky.opened[0][0] == 0 and picky.opened[0][1]["extra_settings"] is None and mic.rate == 44100
    sound(refuses=("MME", "Windows DirectSound", "Windows WASAPI"))
    with pytest.raises(CheddarError, match="wouldn't start"):
        Microphone().__enter__()


# -- mictest ---------------------------------------------------------------------------------------


def test_describe_sound():
    rng = np.random.default_rng(0)

    def verdict(speech, noise):
        sound = (rng.standard_normal(3 * RATE) * noise).astype(np.float32)
        sound[RATE:2 * RATE] += (speech * np.sin(np.arange(RATE) * 0.2)).astype(np.float32)
        sound = np.clip(sound, -1, 1)
        return " ".join(describe_sound(sound, [sound[RATE:2 * RATE]] if speech else []))
    assert "Complete silence" in " ".join(describe_sound(np.zeros(RATE, np.float32), []))
    assert "very quiet" in verdict(0.01, 0.0001) and "clear" in verdict(0.01, 0.0001)
    assert "good" in verdict(0.3, 0.001) and "Too loud" not in verdict(0.3, 0.001)
    assert "Too loud" in verdict(3, 0.001)
    assert "hard to understand" in verdict(0.02, 0.01)
    assert "didn't notice anybody" in verdict(0, 0.01)


@pytest.mark.parametrize("save", [False, True])
def test_mictest_saves_only_when_asked(sound, monkeypatch, tmp_path, capsys, save):
    class Heard(FakeEars):
        sentence = "Hey Cheddar, where are my keys?"

        def feed(self, block):
            return [block] if len(block) == 1600 else []
    ticks = iter(range(1000))
    monkeypatch.setattr(voice_module, "Ears", Heard)
    monkeypatch.setattr(cli, "load_models", lambda names: None)
    monkeypatch.setattr(cli, "time", types.SimpleNamespace(time=lambda: next(ticks) * 7))
    monkeypatch.setattr(Microphone, "read", lambda self, timeout=0.5: np.full(1600, 0.2, np.float32))
    monkeypatch.chdir(tmp_path)
    assert cli.main(["mictest", *(["--keep"] if save else [])]) == 0
    out = capsys.readouterr().out
    assert "understood the command: where are my keys?" in out and "my name in 2 of 2" in out
    assert (tmp_path / "mictest.wav").exists() == save and ("Saved" in out) == save


def test_cheddars_dont_answer_each_other(talk):
    """Two in one room: each heard the other's voice while it was waiting for an answer, and they went on for minutes."""
    own = np.load(Path(voice_module.__file__).parent / "voices.npy").astype(np.float32)[3]
    talk.say("Hey Cheddar.")
    assert talk.say("Add my passport.", 0.1, print=own) is None and talk.said == ["Yes?"]
    assert "passport" in talk.say("Add my passport.", 0.1, print=voice(seed=5).embedding).text, "I still wait for the person"
    assert talk.say("Hey Cheddar, add my wallet.", print=own) is None
    assert not is_a_cheddar(None) and not is_a_cheddar(voice(seed=5).embedding) and is_a_cheddar(own / np.linalg.norm(own))


def test_letters_of_other_languages():
    assert letters.foreign("Апдейт.") and letters.foreign("Update 更新") and letters.foreign("Какой компьютер?")
    assert not any(map(letters.foreign, ("Update yourself, 12 °C, 5 €!", "Έι Τσένταρ, τι ώρα είναι;", "Beyoncé, café, µ", "👍 “ok”…")))
    assert letters.allowed("<unk> 0\n\u2581up 1\n\u2581ап 2\n\u2581και 3\n. 4\nœ 5\n<blk> 6\n") == [True, True, False, True, True, False, True]
    with pytest.raises((ValueError, IndexError, StopIteration)):
        letters.limited(b"\x3a\x03\x0a\x01\x00", [True])
