import numpy as np
import pytest
from conftest import voice

from cheddar.voice import RATE, Conversation, after_wake, identify, resample

# All of these were written by the speech recogniser for a synthetic voice saying "hey Cheddar".
HEARD = ["Hey Cheddar, where are my keys?", "Hey shudder, where are my keys?", "Hey shutter, where are my keys?",
         "Hey, Shedder, where are my keys?", "Hey Shedar, where are my keys?", "Hey shetter where are my keys",
         "A shudder, where are my keys?", "H. Shedder, where are my keys?", "Cheddar, where are my keys?",
         "Okay Cheddar, where are my keys?", "Um, hey Cheddar where are my keys"]


@pytest.mark.parametrize("sentence", HEARD)
def test_wake(sentence):
    assert after_wake(sentence).lower().startswith("where are my keys")


@pytest.mark.parametrize("sentence", [
    "Hey, check the door before you leave.", "Shredded cheddar is in the fridge.", "Cheddar is my favourite cheese.",
    "I'd like some cheddar cheese.", "Hey Jennifer, did you get the letter?", "He cheated on the test.",
    "Hey, better weather is coming.", "Hey Siri, set a timer.", "They cheered her on.", "Hey Jude", "Hey Judy, come here",
    "Hey Jodie, come here", "He should do it.", "A shed is out back.", "He shut the door", "", "The hey cheddar thing",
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


def test_two_step(talk):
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
