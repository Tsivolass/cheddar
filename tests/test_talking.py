"""The interpreter, translated calls, and notes of calls and rooms."""

import json
import queue
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx2 as httpx
import numpy as np
import pytest
from conftest import voice as somebody
from test_api import ok
from test_calls import FakeSpeaker, soon
from test_calls import speech as noise
from test_models import need
from test_records import web  # noqa: F401  (a fixture)

from cheddar import CheddarError, interpret, minutes, oncall, sound, talking, tools
from cheddar import link as link_module
from cheddar.actions import Hands
from cheddar.brain import CHAT_MODEL, VISION_MODEL, Brain
from cheddar.calls import Calls
from cheddar.commands import Assistant, normalise
from cheddar.friends import Friends
from cheddar.link import Link
from cheddar.sound import RATE, Playing
from cheddar.store import Store
from cheddar.voice import Conversation

SUMMARY = {"gist": "Building the game, and the drawings for the menu.", "points": ["The menu is done.", "Fame draws the icons."],
           "todos": [{"who": "Tsiv", "what": "send the drawings on Friday"}, {"who": "Fame", "what": "draw the icons"}]}
MEANS = {"πού είναι το σπίτι σου": ("Πού είναι το σπίτι σου;", "Where is your house?"), "Where is the station?": ("Where is the station?", "Πού είναι ο σταθμός;"),
         "Nem vollevi.": ("Ναι, με βολεύει.", "Yes, that suits me."), "Thank you.": ("Thank you.", "Ευχαριστώ.")}


class Claude:
    """Anthropic's side of the real SDK."""

    def __init__(self):
        self.requests, self.slow, self.broken = [], 0.0, 0

    def __call__(self, request):
        asked = json.loads(request.content)
        self.requests.append(asked)
        if self.broken:
            self.broken -= 1
            return httpx.Response(500, json={"type": "error", "error": {"type": "api_error", "message": "no"}})
        words = asked["messages"][0]["content"]
        if "<sentence>" in words:
            time.sleep(self.slow)
            heard = re.search(r"<sentence>(.*)</sentence>", words)[1]
            said, meaning = MEANS.get(heard, (heard, f"[{heard}]" if heard.isascii() else f"English: {len(heard)}"))
            answer = {"said": said, "translation": "" if heard == "asdf" else meaning}
        else:
            answer = SUMMARY
        return httpx.Response(200, json={"id": "m", "type": "message", "role": "assistant", "model": "m", "content": [{"type": "text", "text": json.dumps(answer)}],
                                         "stop_reason": "end_turn", "stop_sequence": None, "usage": {"input_tokens": 400, "output_tokens": 60}})

    @property
    def sentences(self):
        return [re.search(r"<sentence>(.*)</sentence>", r["messages"][0]["content"])[1] for r in self.requests if "<sentence>" in r["messages"][0]["content"]]


def with_claude(a):
    server = Claude()
    a.brain = Brain(a.store, client=anthropic.Anthropic(api_key="test", max_retries=0, base_url="http://claude.test",
                                                        http_client=anthropic.DefaultHttpxClient(transport=httpx.MockTransport(server))))
    return server


class Ears:
    """What is recognised is written down here. `coming`: what a friend says next, as soon as somebody listens."""

    hearing_speech = False

    def __init__(self):
        self.sentence, self.print, self.coming, self.fed, self.twins = "", None, queue.Queue(), 0, 0

    def transcribe(self, samples):
        return self.sentence

    def voiceprint(self, samples):
        return self.print

    def another(self, pause, longest):
        self.twins += 1
        return self

    def feed(self, block):
        self.fed += 1
        return [] if self.coming.empty() else [np.zeros(RATE, np.float32)]

    def dictated(self, samples):
        return self.coming.get()


class Microphone:
    """A LocalVoice without a sound card."""

    quiet = False

    def __init__(self, a, ears=None):
        self.passes, self.spoken, self.ears = None, [], ears or Ears()
        self.mouth = SimpleNamespace(say=lambda words: (self.spoken.append(words), (np.full(2400, 0.3, np.float32), 24000))[1])
        self.talk = Conversation(a, self.ears, self.speak)

    def speak(self, words):
        self.spoken.append(words)

    def play(self, samples, rate, listening=False):
        pass

    def on_call(self, passes, aside=None):
        self.passes = passes


class Home:
    """One person's Cheddar with everything of this part that is real except the sound card and Claude."""

    def __init__(self, folder, ears=None):
        self.store = Store(folder)
        a = self.a = Assistant(self.store)
        f = self.friends = a.friends = Friends(self.store)
        f.link = Link(self.store, f.answer, address="127.0.0.1", port=0, teach=f.teach, obey=f.obey, needs=f.needs, about=f.about)
        f.hands, f.tell = Hands(self.store), self.tell
        f.switch(True)
        self.said, self.noted, self.speakers = [], [], []
        self.voice = Microphone(a, ears)
        a.calls = Calls(f.link, None, lambda: self.voice, self.tell, speaker=self.speaker, ghost=lambda: self.store.ghost)
        a.announce = self.tell
        self.kit = tools.Kit(self.tell, lambda *w, **k: None, lambda: self.voice, lambda p: None, self.noted.append, lambda: False, lambda: False)
        (self.room,) = talking.add(a, self.kit)

    def tell(self, words, quiet=False):
        if "Say answer to answer" not in words:     # it isn't said if somebody answers at once, so nothing here can count on it
            self.said.append(words)

    def speaker(self):
        self.speakers.append(FakeSpeaker())
        return self.speakers[-1]

    def say(self, words, seconds=1.0, person=None):
        """Said into the microphone."""
        self.voice.ears.sentence, self.voice.ears.print = words, person
        return self.voice.talk.hear(np.zeros(int(seconds * RATE), np.float32))

    def type(self, words):
        return self.a.handle(words).text

    @property
    def last_said(self):
        return self.said[-1] if self.said else ""

    @property
    def last_noted(self):
        return self.noted[-1] if self.noted else ""

    @property
    def line(self):
        return self.room.oncall.line

    def stop(self):
        self.a.calls.stop()
        self.room.stop()
        self.friends.stop()
        self.store.close()


@pytest.fixture
def home(tmp_path):
    h = Home(tmp_path / "home")
    h.claude = with_claude(h.a)
    yield h
    h.stop()


def two_homes(tmp_path, monkeypatch, ears=(None, None)):
    monkeypatch.setattr(link_module, "POLL_SECONDS", 0.01)
    tsiv, fame = Home(tmp_path / "tsiv", ears[0]), Home(tmp_path / "fame", ears[1])
    fame.friends.link.accept(tsiv.friends.link.invite("Tsiv")["code"], "Fame")
    for h, friend in ((fame, "Tsiv"), (tsiv, "Fame")):
        h.friends.link.set_sharing(friend, calls=True)
    tsiv.claude = with_claude(tsiv.a)
    return tsiv, fame


def connect(tsiv, fame):
    tsiv.a.calls.start(tsiv.friends.link.friends()[0])
    soon(lambda: fame.a.calls.call)
    fame.a.calls.answer()
    soon(lambda: tsiv.a.calls.call.state == "talking" and tsiv.line and tsiv.line.can and fame.line and fame.line.can)


@pytest.fixture
def pair(tmp_path, monkeypatch):
    tsiv, fame = two_homes(tmp_path, monkeypatch)
    connect(tsiv, fame)
    yield tsiv, fame
    for h in (tsiv, fame):
        h.stop()


# -- what is understood --------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("words, route", [
    ("interpret for us", "_interpret"), ("start interpreting", "_interpret"), ("can you translate for us please", "_interpret"), ("interpret between Greek and English", "_interpret"),
    ("translate this conversation", "_interpret"), ("stop interpreting", "_stop_interpreting"), ("stop translating", "_stop_interpreting"),
    ("take notes of this conversation", "_take_notes"), ("start taking notes", "_take_notes"), ("stop taking notes", "_stop_notes"), ("stop the notes", "_stop_notes"),
    ("what did Fame and I talk about yesterday?", "_talked_about"), ("what did we talk about on the last call", "_talked_about"), ("what did I promise Fame?", "_promised"),
    ("what did I promise yesterday", "_promised"), ("what did Fame promise me", "_promised"), ("read me the notes of the last call", "_read_notes"),
    ("read me the notes of the call with Fame", "_read_notes"), ("delete the notes of the last call", "_delete_notes"), ("send Fame the notes", "_send_notes"),
    ("translate good morning into Greek", None), ("translate this", None), ("how do you say good morning in Greek", None), ("what does this say in English", None),
    ("take a note", None), ("what are my notes", "_notes"), ("read my notes", "_notes"), ("delete the last note", "_note_done"), ("what did Fame say", None),
    ("what did I promise to do in the contract", None), ("what did they say about the weather", None), ("tell Fame the notes are ready", "_tell_friend"), ("send Fame the pictures", None),
    ("what do I have to do today", None), ("what did you promise me", None), ("interpret this graph", None), ("open notes", None)])
def test_sentences(cheddar, words, route):
    assert cheddar.route_of(words) == route


def test_questions_about_people_i_have_no_notes_of_are_somebody_elses(home):
    asked = []
    home.a._ask_claude = lambda said, voice: asked.append(said) or talking.Reply("From Claude.")
    for words in ("what did Edison promise", "what did Edison and I talk about"):
        assert home.type(words) == "From Claude."
    assert home.type("read me the notes of the last call") == "I have no notes of a call."


@pytest.mark.parametrize("words, wanted", [
    ("translate the call", oncall.TRANSLATE), ("translate what they say", oncall.TRANSLATE), ("interpret for us", oncall.TRANSLATE), ("turn on subtitles", oncall.TRANSLATE),
    ("stop translating", oncall.NOT_TRANSLATE), ("say the translation", oncall.ALOUD), ("only show the translation", oncall.NOT_ALOUD),
    ("take notes of this call", oncall.TAKE), ("take notes", oncall.TAKE), ("write down this call", oncall.TAKE), ("stop taking notes", oncall.STOP), ("stop the notes", oncall.STOP),
    ("mute me", None), ("turn it up", None), ("translate good morning into Greek", None), ("take a picture", None), ("stop", None), ("write to Fame", None)])
def test_sentences_on_a_call(words, wanted):
    patterns = (oncall.TRANSLATE, oncall.NOT_TRANSLATE, oncall.ALOUD, oncall.NOT_ALOUD, oncall.TAKE, oncall.STOP)
    assert [p for p in patterns if p.fullmatch(normalise(words))] == ([wanted] if wanted else [])


@pytest.mark.parametrize("sentence, stops", [
    ("Stop interpreting.", True), ("Please stop interpreting now", True), ("Σταμάτα να διερμηνεύεις.", True), ("Σταμάτησε τη μετάφραση.", True),
    # as the real recogniser wrote it down
    ("Stamata na Virminevis.", True), ("Σταμάτε τη λερμηνία.", True), ("Σταμάται να μεταφράζει", True), ("Stamata di Dirminia", True), ("Eitseen terrestamaatanavirmi nervis.", True),
    ("Stop talking.", False), ("He should stop interpreting my words like that", False), ("Σταμάτα να φωνάζεις.", False), ("Σταμάτα το αυτοκίνητο.", False), ("Σταμάτα να με πειράζεις.", False),
    ("Σταμάτα να μαγειρεύεις.", False), ("Η Τζένη σταμάτησε τη θεραπεία.", False), ("Η μετάφραση είναι σωστή.", False), ("I work as an interpreter.", False)])
def test_stopping_without_my_name(sentence, stops):
    assert interpret.asks_to_stop(sentence) == stops


@pytest.mark.parametrize("sentence, means", [("Yes.", True), ("Yes, that's fine.", True), ("Ναι.", True), ("ne", True), ("No, thanks.", False), ("Όχι.", False), ("No.", False),
                                             ("Oh.", None), ("Okay.", None), ("Sure.", None), ("Yes, and then we went home.", None), ("Do you know?", None)])
def test_yes_and_no(sentence, means):
    assert oncall._yes(sentence) is means


@pytest.mark.parametrize("words, language, certain", [
    ("Where are you going to be on Friday?", "English", True), ("Πού θα είσαι την Παρασκευή;", "Greek", True), ("Πού θα είσαι την Παρασκευή;", "English", False),
    ("Thank zero", "English", False), ("And axe.", "English", False), ("Strips αριστερά μετά", "Greek", False), ("Neme var levi.", "English", False)])
def test_what_needs_no_translation(words, language, certain):
    assert oncall.in_language(words, language) is certain


# -- the interpreter --------------------------------------------------------------------------------------------------------------------------

def test_interpreting_in_a_room(home):
    assert home.say("Hey Cheddar, interpret for us.").spoken == ""      # it says that itself, in both languages
    soon(lambda: len(home.voice.spoken) == 2)
    assert home.voice.spoken == list(interpret.STARTED)
    home.claude.slow = 0.05
    for words in ("πού είναι το σπίτι σου", "Where is the station?", "asdf", "Nem vollevi.", "Thank you."):      # faster than they can be translated
        assert home.say(words) is None and home.voice.talk.last_heard == ""
    soon(lambda: home.voice.spoken[-1] == "Ευχαριστώ.")
    assert " ".join(home.voice.spoken[2:]) == "Where is your house? Πού είναι ο σταθμός; Yes, that suits me. Ευχαριστώ."        # in order, none left out
    assert [(e["words"], e["meaning"]) for e in home.room.interpreter.lines][2:4] == [("asdf", ""), ("Ναι, με βολεύει.", "Yes, that suits me.")]
    assert "asdf → (I did not understand that)" in home.noted       # nor dropped without a word
    first, last = (home.claude.requests[i] for i in (0, -1))
    assert first["model"] == CHAT_MODEL and "<before>" not in first["messages"][0]["content"] and last["messages"][0]["content"].count("<before>") == 4
    # A command in between has my name in front, and isn't translated.
    assert "o'clock" in home.say("Hey Cheddar, what time is it?").text or home.voice.spoken[-1]
    n = len(home.claude.sentences)
    assert home.say("Σταμάτα να διερμηνεύεις.") is None
    soon(lambda: home.voice.spoken[-2:] == list(interpret.STOPPED))
    assert home.say("And this is only for you.") is None and home.voice.talk.last_heard == "And this is only for you."
    assert len(home.claude.sentences) == n == 5


def test_interpreting_ends_by_name_too_and_says_so(home):
    home.say("Hey Cheddar, start interpreting.")
    assert home.type("interpret for us") == "I'm interpreting already."
    assert home.say("Hey Cheddar, stop.").text == "I stopped interpreting."
    soon(lambda: home.voice.spoken[-2:] == list(interpret.STOPPED))
    assert home.type("stop interpreting") == "I'm not interpreting."


def test_it_does_not_interpret_a_cheddar(home):
    from cheddar import voice
    home.say("Hey Cheddar, interpret for us.")
    voice.is_a_cheddar(np.zeros(3))
    own = voice._cheddars[3]
    home.say("Where is the station?", person=own)
    home.store.enroll("maria", "trusted", own)       # unless it is somebody I know who sounds like one
    home.say("Thank you.", person=own)
    soon(lambda: home.claude.sentences)
    time.sleep(0.1)
    assert home.claude.sentences == ["Thank you."]


def test_two_microphones_hear_one_sentence(home):
    home.say("Hey Cheddar, interpret for us.")
    other = Microphone(home.a)
    other.ears.sentence = "Thank you."
    home.say("Thank you.")
    other.talk.hear(np.zeros(RATE, np.float32))
    soon(lambda: "Ευχαριστώ." in home.voice.spoken)
    assert home.claude.sentences == ["Thank you."] and not other.spoken


def test_it_waits_until_nobody_speaks(home):
    home.say("Hey Cheddar, interpret for us.")
    soon(lambda: len(home.voice.spoken) == 2)
    home.voice.ears.hearing_speech = True
    home.say("Thank you.")
    soon(lambda: home.room.interpreter.lines[0]["meaning"])
    time.sleep(0.3)
    assert len(home.voice.spoken) == 2
    home.voice.ears.hearing_speech = False
    soon(lambda: home.voice.spoken[-1] == "Ευχαριστώ.")


def test_what_ends_it(home, monkeypatch):
    room = home.room.interpreter
    for end in (lambda: home.type("ghost mode on"), lambda: monkeypatch.setattr(interpret, "SILENT", -1), lambda: setattr(home.a.calls, "call", SimpleNamespace(state="talking"))):
        home.type("ghost mode off")
        monkeypatch.setattr(interpret, "SILENT", 300)
        room.start(home.voice.talk)
        home.room.tick()
        assert room.now
        end()
        home.room.tick()
        assert not room.now and home.say("πού είναι το σπίτι σου") is None
    home.a.calls.call = None
    assert not home.claude.requests


def test_ghost_mode_stops_what_still_waits(home):
    home.room.interpreter.start(home.voice.talk)
    home.store.ghost = True
    with pytest.raises(CheddarError, match="Ghost mode"):
        interpret.translate(home.a.brain, "Thank you.")
    assert not home.claude.requests and "Ghost mode" in home.type("interpret for us")


def test_a_failure_is_tried_again_and_then_said(home):
    home.room.interpreter.start(home.voice.talk)
    home.claude.broken = 2      # the SDK tries twice by itself
    home.say("Thank you.")
    soon(lambda: "Ευχαριστώ." in home.voice.spoken)
    home.claude.broken = 99
    home.say("Where is the station?")
    soon(lambda: home.voice.spoken[-2:] == list(interpret.STOPPED), 15)
    assert "Claude had a problem" in home.voice.spoken[-3] and "Claude had a problem" in home.room.interpreter.problem and not home.room.interpreter.now


def test_without_a_key_and_with_a_strange_voice(home):
    brain, home.a.brain = home.a.brain, None
    assert "I need a Claude key" in home.type("interpret for us")
    home.a.brain = brain
    home.store.enroll("tsiv", "bypass", somebody("Tsiv").embedding)
    assert "don't recognise your voice" in home.say("Hey Cheddar, interpret for us.", person=somebody(seed=5).embedding).text
    assert not home.room.interpreter.now


def test_no_more_than_so_many_a_day(home, monkeypatch):
    monkeypatch.setattr(interpret, "A_DAY", 2)
    for _ in range(2):
        assert interpret.translate(home.a.brain, "Thank you.") == ("Thank you.", "Ευχαριστώ.")
    with pytest.raises(CheddarError, match="limit"):
        interpret.translate(home.a.brain, "Thank you.")
    home.store.set_state("interpreted", ["2020-01-01", 2])
    interpret.translate(home.a.brain, "Thank you.")
    assert 0.00006 < home.store.spend() / 3 < 0.00008       # 400 tokens in and 60 out


def test_what_was_interpreted_is_nowhere_on_the_disk(home):
    home.room.interpreter.start(home.voice.talk)
    home.say("Where is the station?")
    soon(lambda: "Πού είναι ο σταθμός;" in home.voice.spoken)
    home.store.db.commit()
    files = b"".join(p.read_bytes() for p in Path(home.store.folder).rglob("*") if p.is_file())
    assert b"station" not in files and "σταθμός".encode() not in files
    home.a._forgotten()
    assert home.room.interpreter.lines == []


# -- a translated call --------------------------------------------------------------------------------------------------------------------------

def test_a_call_is_translated(pair):
    tsiv, fame = pair
    fame.voice.passes(noise(0.1))
    time.sleep(0.2)
    assert tsiv.voice.ears.twins == tsiv.voice.ears.fed == 0        # nothing is recognised before somebody asks for it
    assert tsiv.say("Hey Cheddar, translate the call.").text == "I'm translating what Fame says."
    soon(lambda: fame.said == ["Tsiv switched on translation."])
    for words in ("πού είναι το σπίτι σου", "I will be there at five on Friday.", "Hey Cheddar, mute me.", "Nem vollevi."):
        tsiv.voice.ears.coming.put(words)
    soon(lambda: len(tsiv.room.oncall.words()["lines"]) == 3 and all(e["meaning"] is not None for e in tsiv.room.oncall.words()["lines"]))
    assert [(e["words"], e["meaning"]) for e in tsiv.room.oncall.words()["lines"]] == [
        ("Πού είναι το σπίτι σου;", "Where is your house?"), ("I will be there at five on Friday.", ""), ("Ναι, με βολεύει.", "Yes, that suits me.")]
    assert len(tsiv.claude.requests) == 2 and "spoken English, or an empty string" in tsiv.claude.requests[0]["system"]      # what is English already costs nothing
    assert not tsiv.voice.spoken[1:]        # only shown
    tsiv.say("Hey Cheddar, stop translating.")
    fed = soon(lambda: tsiv.line.ears is None) and tsiv.voice.ears.fed
    time.sleep(0.5)
    assert tsiv.voice.ears.fed <= fed + 1 and tsiv.room.oncall.words()["lines"] == []
    tsiv.say("Hey Cheddar, translate the call.")
    time.sleep(0.2)
    assert fame.said == ["Tsiv switched on translation."]       # once is enough
    assert tsiv.a.calls.status()["translating"] and fame.a.calls.status()["translated"]


def test_the_translation_is_spoken_over_the_friend(pair):
    tsiv, _ = pair
    tsiv.say("Hey Cheddar, say the translation.")
    tsiv.voice.ears.coming.put("Nem vollevi.")
    playing = tsiv.speakers[0].playing
    soon(lambda: playing.over)
    assert tsiv.voice.spoken[-1] == "Yes, that suits me." and len(playing.aside) == 4800


def test_a_friend_is_turned_down_while_the_translation_is_spoken():
    playing = Playing(1000)
    playing.add(np.ones(400, np.float32))
    playing.mix(np.zeros(200, np.float32), over=True)
    out = np.concatenate([playing.take(100) for _ in range(4)])
    assert out[:100].max() <= 1 and np.allclose(out[100:200], sound.UNDER) and np.allclose(out[300:], 1) and np.abs(np.diff(out)).max() < 0.02
    playing.add(np.ones(100, np.float32))
    playing.mix(np.zeros(100, np.float32))
    assert np.allclose(playing.take(100), 1)       # everything else that I say goes along with it


def test_an_older_cheddar_at_the_other_end(tmp_path, monkeypatch):
    tsiv, fame = two_homes(tmp_path, monkeypatch)
    fame.a.calls.words = None       # as in 3.1.5
    tsiv.a.calls.start(tsiv.friends.link.friends()[0])
    soon(lambda: fame.a.calls.call)
    fame.a.calls.answer()
    soon(lambda: tsiv.a.calls.call.state == "talking" and fame.a.calls.call.can_draw)
    try:
        for words in ("translate the call", "take notes of this call"):
            assert tsiv.type(words) == "Fame's Cheddar is too old for that. It has to be updated first."
        tsiv.voice.passes(noise(0.1))
        assert not tsiv.line.ears and fame.a.calls.call.state == "talking" and tsiv.a.calls.status()["translates"] is False
    finally:
        tsiv.stop(), fame.stop()


def test_the_sound_of_a_call_never_waits_for_the_words(pair):
    tsiv, fame = pair
    tsiv.type("translate the call")
    tsiv.voice.ears.dictated = lambda samples: (tsiv.voice.ears.coming.get(), time.sleep(1))[0]     # a slow computer
    tsiv.voice.ears.coming.put("one two three")
    time.sleep(0.3)
    began, playing = time.time(), tsiv.speakers[0].playing
    fame.voice.passes(noise(0.1))
    soon(lambda: playing.count, 0.6)
    assert time.time() - began < 0.6


# -- notes of a call ----------------------------------------------------------------------------------------------------------------------------

def agreed(tsiv, fame):
    fame.said.clear()
    assert tsiv.say("Hey Cheddar, take notes of this call.").text == "I'm asking Fame."
    soon(lambda: fame.last_said == "Tsiv would like to take notes of this call. Say yes or no.")
    fame.line.question -= oncall.HEARD_FROM + 1        # the question takes some seconds to say
    assert fame.say("Yes.").text == "Okay."
    soon(lambda: fame.last_said == "Tsiv is taking notes now." and tsiv.last_said == "Fame said yes, so I'm taking notes.")


def talk_a_little(tsiv):
    tsiv.voice.ears.coming.put("Can you send me the drawings on Friday?")
    soon(lambda: tsiv.line.taken.lines)
    tsiv.say("Yes, I will send them.")
    tsiv.voice.ears.coming.put("Θα ζωγραφίσω τα εικονίδια")
    soon(lambda: len(tsiv.line.taken.lines) == 3)


def test_notes_of_a_call(pair):
    tsiv, fame = pair
    tsiv.voice.ears.coming.put("a secret from before")
    assert tsiv.say("This is before.") is None
    fame.voice.passes(noise(0.2))
    tsiv.type("take notes of this call")
    fame.voice.passes(noise(0.2))
    time.sleep(0.3)
    assert tsiv.voice.ears.fed == 0 and tsiv.line.taken is None      # not before the friend agreed
    tsiv.voice.ears.coming.get()
    fame.type("no")
    soon(lambda: tsiv.last_said == "Fame said no, so I'm not taking notes.")
    tsiv.type("take notes")
    soon(lambda: tsiv.said.count("Fame said no, so I'm not taking notes.") == 2)      # and isn't asked again at once
    assert sum("Say yes or no." in s for s in fame.said) == 1 and tsiv.voice.ears.fed == 0
    fame.line.refused = 0
    agreed(tsiv, fame)
    talk_a_little(tsiv)
    tsiv.a.calls.mute(True)
    assert tsiv.say("They don't hear this.") is None and len(tsiv.line.taken.lines) == 3
    assert not tsiv.room.minutes.shelf.rows()       # only in memory until it is over
    tsiv.type("hang up")
    row = soon(lambda: next((r for r in tsiv.room.minutes.shelf.rows() if r["gist"]), None))
    assert [e[1:] for e in row["lines"]] == [["Fame", "Can you send me the drawings on Friday?"], ["Tsiv", "Yes, I will send them."], ["Fame", "Θα ζωγραφίσω τα εικονίδια"]]
    sent = tsiv.claude.requests[-1]
    assert sent["model"] == VISION_MODEL and "Fame: Can you send me" in sent["messages"][0]["content"] and "secret" not in json.dumps(tsiv.claude.requests)
    assert not fame.room.minutes.shelf.rows()
    assert tsiv.type("what did Fame and I talk about today?") == SUMMARY["gist"]
    assert tsiv.type("what did Fame and I talk about yesterday?") == "I have no notes of a call with Fame yesterday."
    assert tsiv.type("what did I promise Fame?") == "Send the drawings on Friday." and tsiv.type("what did Fame promise me?") == "Draw the icons."
    assert tsiv.type("read me the notes of the last call") == "The menu is done. Fame draws the icons."
    tsiv.room.minutes.tick_off(row["id"], 0, True)
    assert tsiv.type("what did I promise Fame?") == "Nothing that I wrote down."
    # The friend gets the summary only when the owner says so.
    assert tsiv.type("send Fame the notes") == "Fame has the notes."
    (theirs,) = fame.room.minutes.shelf.rows()
    assert (theirs["with"], theirs["gist"], theirs["lines"]) == ("Tsiv", SUMMARY["gist"], []) and fame.last_said == "Tsiv sent you the notes of a call."
    assert fame.type("what did I promise Tsiv?") == "Draw the icons." and fame.type("what did Tsiv promise?") == "Send the drawings on Friday."
    assert "drawings" not in json.dumps(fame.store.get_state("link_log", []))
    assert tsiv.type("delete the notes of the last call") == "Shall I delete the notes of your call with Fame?" and tsiv.type("yes") == "Deleted."
    assert not tsiv.room.minutes.shelf.rows()


@pytest.mark.parametrize("answer, kept", [("yes", True), ("no", False), ("hang up", False), (None, False)])
def test_the_friend_can_stop_the_notes_and_decides_about_them(pair, answer, kept):
    tsiv, fame = pair
    agreed(tsiv, fame)
    talk_a_little(tsiv)
    assert fame.say("Hey Cheddar, stop the notes.").text == "The notes are stopped. Say yes if Tsiv may keep them so far, or no."
    soon(lambda: tsiv.last_said == "Fame stopped the notes.")
    fed = tsiv.voice.ears.fed
    tsiv.voice.ears.coming.put("only between us")
    tsiv.say("And this too.")
    fame.voice.passes(noise(0.2))
    time.sleep(0.5)
    assert tsiv.voice.ears.fed <= fed + 1 and len(tsiv.line.taken.lines) == 3       # it really doesn't listen any more
    if answer:
        fame.type(answer)
    else:       # nobody says anything
        fame.line.question -= 100
        fame.room.tick()
    soon(lambda: not tsiv.line or tsiv.line.mine == "")
    if answer != "hang up":
        soon(lambda: tsiv.last_said == ("Fame agreed. The notes are on my Tools page." if kept else "The notes are deleted."))
    tsiv.a.calls.stop()
    time.sleep(0.1)
    assert len(tsiv.room.minutes.shelf.rows()) == kept


def test_the_question_is_not_answered_by_the_friend_who_asks(pair):
    """Tsiv says "yes" to something else, and it comes out of Fame's speaker."""
    tsiv, fame = pair
    tsiv.type("take notes of this call")
    soon(lambda: fame.line.theirs)
    assert fame.say("Yes.") is None         # nobody has heard the question yet
    fame.line.question -= oncall.HEARD_FROM + 1
    fame.line.loud.append(time.time() - 1.5)
    assert fame.say("Yes.") is None and fame.line.theirs == "may they"
    fame.line.loud.clear()
    assert fame.say("Yes, and then we went home.") is None
    assert fame.say("No.").text == "Okay, no notes."


def test_how_loud_a_friend_is_is_noticed(pair):
    tsiv, fame = pair
    fame.voice.passes(np.zeros(RATE // 5, np.float32))
    soon(lambda: tsiv.speakers[0].playing.count)
    assert not tsiv.line.loud
    for _ in range(10):
        fame.voice.passes(noise(0.1))
    soon(lambda: tsiv.line.loud)


def test_nobody_answers_the_question(pair):
    tsiv, fame = pair
    tsiv.type("take notes of this call")
    soon(lambda: fame.line.theirs)
    assert tsiv.type("take notes of this call") == "I'm waiting for Fame's answer."
    fame.line.question -= oncall.ANSWER + 1
    fame.room.tick()
    soon(lambda: "Fame said no" in tsiv.last_said)
    assert tsiv.line.mine == ""


def test_messages_that_make_no_sense_change_nothing(pair):
    """Another Cheddar can send anything."""
    tsiv, fame = pair
    for do in ("yes", "keep", "drop", "on", "off", "stop", "no", None, 5, ["ask"]):
        fame.room.oncall._send(fame.a.calls.call, "notes", do=do)
    fame.room.oncall._send(fame.a.calls.call, "can", can="notes", you=7)
    fame.room.oncall._send(fame.a.calls.call, "translating", on="yes")
    fame.room.oncall._send(fame.a.calls.call, "can", can=["notes", "x", 5], you="Tsiv")
    soon(lambda: tsiv.line.can == ["notes"])
    assert (tsiv.line.mine, tsiv.line.theirs, tsiv.line.ears, tsiv.voice.ears.fed, tsiv.said) == ("", "", None, 0, []) and tsiv.a.calls.call.state == "talking"


@pytest.mark.parametrize("who", ["tsiv", "fame"])
def test_ghost_mode_ends_notes_and_leaves_nothing(pair, who):
    tsiv, fame = pair
    agreed(tsiv, fame)
    talk_a_little(tsiv)
    tsiv.type("translate the call")
    ghost = {"tsiv": tsiv, "fame": fame}[who]
    ghost.store.ghost = True
    ghost.room.tick()
    soon(lambda: tsiv.line.mine == "" and fame.line.theirs == "")
    if who == "tsiv":
        assert not tsiv.line.ears and not tsiv.line.translating and "Ghost mode" in tsiv.type("take notes of this call") and "Ghost mode" in tsiv.type("translate the call")
    ghost.store.ghost = False
    tsiv.a.calls.stop()
    time.sleep(0.1)
    assert not tsiv.room.minutes.shelf.rows()


def test_a_friend_in_ghost_mode_is_not_even_asked(pair):
    tsiv, fame = pair
    fame.store.ghost = True
    tsiv.type("take notes of this call")
    soon(lambda: "Fame said no" in tsiv.last_said)
    assert not [w for w in fame.said if "notes" in w]


def test_an_echo_is_not_something_i_said():
    taken = minutes.Taking("Fame", "Tsiv", "call")
    taken.add(100, "Fame", "Can you bring the big drill tomorrow?")
    taken.add(100.4, "Tsiv", "Can you bring the big drill tomorrow")
    taken.add(103, "Tsiv", "Yes, I will bring the ladder too.")
    taken.add(102.8, "Fame", "Yes I will bring the ladder too")      # the echo was quicker
    taken.add(104, "Fame", "Thank you.")
    taken.add(104.2, "Tsiv", "Thank you.")          # that is just polite
    assert [e[1] for e in taken.lines] == ["Fame", "Fame", "Fame", "Tsiv"]


def test_nothing_of_it_is_printed_or_logged(pair, capfd, caplog):
    tsiv, fame = pair
    caplog.set_level(0)
    agreed(tsiv, fame)
    talk_a_little(tsiv)
    tsiv.type("translate the call")
    tsiv.voice.ears.coming.put("πού είναι το σπίτι σου")
    soon(lambda: tsiv.line.subtitles and tsiv.line.subtitles[0]["meaning"])
    tsiv.voice.ears.dictated = lambda samples: 1 / 0
    tsiv.voice.ears.coming.put("a breakdown")
    soon(lambda: not tsiv.line.ears.is_alive())
    tsiv.type("hang up")
    soon(lambda: [r for r in tsiv.room.minutes.shelf.rows() if r["gist"]])
    out = "".join(capfd.readouterr()) + "".join(r.getMessage() + str(r.exc_info) for r in caplog.records if not r.name.startswith(("anthropic", "httpx")))
    assert "could not be recognised: ZeroDivisionError" in out
    for words in ("drawings", "σπίτι", "house", "εικονίδια", "breakdown"):
        assert words not in out


# -- notes in a room ----------------------------------------------------------------------------------------------------------------------------

def test_notes_of_a_room(home):
    home.store.enroll("maria", "trusted", somebody("Maria", seed=2).embedding)
    maria, guest = somebody(seed=2).embedding, somebody(seed=9).embedding
    asked = home.say("Hey Cheddar, take notes of this conversation.", 2, maria)
    assert asked.spoken == "Does everybody here agree that I write down what is said?"
    assert "only take notes of a conversation for my owner" in home.say("Yes.", 2, maria).text and not home.room.minutes.room       # not for anybody
    home.a.is_owner = lambda voice: voice is None or voice.name == "tsiv"
    home.store.enroll("tsiv", "bypass", somebody(seed=3).embedding)
    assert home.say("Hey Cheddar, yes.", 2, somebody(seed=3).embedding).text.startswith("I'm taking notes.")
    home.say("I will bring the cake.", 2, maria)
    home.say("Great idea.", 2, guest)
    assert home.say("Stop taking notes.") is None and home.said == ["The notes are on my Tools page."]
    home.say("This is private.", 2, maria)
    row = soon(lambda: next((r for r in home.room.minutes.shelf.rows() if r["gist"]), None))
    assert [e[1:] for e in row["lines"]] == [["Maria", "I will bring the cake."], ["Someone", "Great idea."]]
    assert "don't recognise your voice" in home.say("Hey Cheddar, read me the notes of the last conversation.", 2, guest).text
    assert "don't recognise your voice" in home.say("Hey Cheddar, delete the notes of the last conversation.", 2, guest).text


def test_a_room_that_does_not_agree(home):
    home.type("take notes of this conversation")
    assert home.type("no") == "Okay, no notes." and home.say("It's a secret.") is None
    home.type("take notes of this conversation")
    home.store.ghost = True
    assert "Ghost mode" in home.type("yes") and "Ghost mode" in home.type("take notes of this conversation")
    assert not home.room.minutes.room and not home.room.minutes.shelf.rows()


def test_what_ends_the_notes_of_a_room(home, monkeypatch):
    m = home.room.minutes

    def begin():
        m.begin()
        home.say("The first thing.")
        assert len(m.room.lines) == 1
    begin()
    m.room.last -= minutes.SILENT + 1
    home.room.tick()
    assert "Nobody said anything for ten minutes" in home.last_noted and len(m.shelf.rows()) == 1
    begin()
    monkeypatch.setattr(minutes, "MOST", 10)
    home.room.tick()
    assert "My notes are full" in home.last_said and len(m.shelf.rows()) == 2
    monkeypatch.setattr(minutes, "MOST", 1000)
    begin()
    home.store.ghost = True
    home.room.tick()
    home.store.ghost = False
    assert not m.room and len(m.shelf.rows()) == 2
    begin()
    talking.forget(home.a)
    assert not m.room and len(m.shelf.rows()) == 2
    begin()
    home.room.stop()        # the program ends
    assert len(m.shelf.rows()) == 3


def test_without_a_key_the_text_is_kept(home):
    brain, home.a.brain = home.a.brain, None
    home.room.minutes.begin()
    home.say("I will bring the cake.")
    home.type("stop taking notes")
    (row,) = home.room.minutes.shelf.rows()
    assert row["gist"] == "" and "I will bring the cake." in home.room.minutes.as_text(row)
    for words in ("read me the notes of the last conversation", "what did we talk about on the last conversation", "what do I have to do after the call"):
        assert home.type(words).startswith("I have only the text of it, without a "), words
    with pytest.raises(CheddarError, match="Claude key"):
        home.room.minutes.sum_up(row["id"])
    home.a.brain = brain
    home.room.minutes.sum_up(row["id"])
    assert home.type("read me the notes of the last conversation") == "The menu is done. Fame draws the icons."


def test_notes_survive_a_restart_and_can_be_searched(home):
    m = home.room.minutes
    for who, words in (("Fame", "Φέρε το τρυπάνι αύριο"), ("", "The cake is in the oven")):
        taken = minutes.Taking(who, "Tsiv", "call" if who else "room")
        taken.add(time.time(), who or "Maria", words)
        home.a.brain = None
        m.save(taken)
    again = minutes.Minutes(home.a, print, print)
    assert [r["with"] for r in again.search("τρυπανι")] == ["Fame"] and [r["with"] for r in again.search("maria oven")] == [""] and len(again.search("")) == 2 and not again.search("xyz")


def test_a_summary_on_its_way():
    row = {"me": "Tsiv", "gist": "Τα σχέδια για το μενού.", "points": ["Το μενού είναι έτοιμο και θα το δείξουμε την Παρασκευή."] * 6,
           "todos": [{"who": "Fame", "what": f"ζωγραφίσει το εικονίδιο {i}", "done": True} for i in range(10)]}
    packed = minutes.pack(row)
    assert len(packed) < 1000 and minutes.unpack(packed)["gist"] == row["gist"] and not minutes.unpack(packed)["todos"][0]["done"]
    import base64
    import zlib
    bomb = base64.b64encode(zlib.compress(b"[" + b"0," * 5_000_000 + b"0]")).decode()
    for junk in ("", "junk", packed[:-9], bomb, base64.b64encode(zlib.compress(b'{"me": 1}')).decode(), base64.b64encode(zlib.compress(b"[1]")).decode()):
        with pytest.raises(CheddarError):
            minutes.unpack(junk)


# -- the page ------------------------------------------------------------------------------------------------------------------------------------

def test_the_page_without_a_microphone(web):  # noqa: F811
    with_claude(web.a)
    now = ok(web("GET", "/api/talking"))
    assert (now["interpreting"], now["key"], now["taking"], now["notes"], now["any"]) == (False, True, None, [], False)
    assert "need a microphone" in web.post("/api/interpreter", {"on": True})[1]["error"]
    assert "need a microphone" in web.post("/api/talking/notes", {"on": True, "agreed": True})[1]["error"]


def test_the_page(web):  # noqa: F811
    with_claude(web.a)
    said = web.a.announce = lambda words, quiet=False, _said=[]: _said.append(words) or _said
    web.app.local_voice = SimpleNamespace(talk=(mic := Microphone(web.a)).talk, level=0.0, last_heard="")
    ok(web.post("/api/interpreter", {"on": True}))
    mic.ears.sentence = "Where is the station?"
    mic.talk.hear(np.zeros(RATE, np.float32))
    soon(lambda: "Πού είναι ο σταθμός;" in mic.spoken)
    now = ok(web("GET", "/api/talking"))
    assert now["interpreting"] and now["lines"][0] == {"n": 1, "words": "Where is the station?", "meaning": "Πού είναι ο σταθμός;"}
    ok(web.post("/api/interpreter", {"on": False}))
    assert web.post("/api/talking/notes", {"on": True})[0] == 400       # nobody said they agreed
    ok(web.post("/api/talking/notes", {"on": True, "agreed": True}))
    mic.ears.sentence = "I will bring the cake."
    mic.talk.hear(np.zeros(RATE, np.float32))
    assert ok(web("GET", "/api/talking"))["taking"] == 1 and said("")[0].startswith("I'm taking notes")
    ok(web.post("/api/talking/notes", {"on": False}))
    note = soon(lambda: next((n for n in ok(web("GET", "/api/talking"))["notes"] if n["gist"]), None))
    assert note["title"].startswith("Conversation, ") and note["sentences"] == 1
    ok(web.post("/api/talking/tick", {"id": note["id"], "which": 1, "on": True}))
    text = ok(web("GET", f"/api/talking/note?id={note['id']}"))["text"]
    assert "[ ] Tsiv: send the drawings on Friday\n[x] Fame: draw the icons" in text and "Someone: I will bring the cake." in text
    assert ok(web("GET", "/api/talking?q=cake"))["notes"] and not ok(web("GET", "/api/talking?q=xyz"))["notes"] and ok(web("GET", "/api/talking?q=xyz"))["any"]
    assert web.post("/api/talking/send", {"id": note["id"]})[0] == 409
    ok(web.post("/api/talking/summary", {"id": note["id"]}))
    ok(web.post("/api/talking/remove", {"id": note["id"]}))
    assert not ok(web("GET", "/api/talking"))["any"]


@pytest.mark.parametrize("path, body", [("tick", {"id": 1, "which": 0}), ("tick", {}), ("tick", {"id": "x", "which": 0}), ("summary", {"id": 99}), ("send", {}), ("remove", {"id": True}), ("notes", {"on": "yes"})])
def test_wrong_things_from_the_page(web, path, body):  # noqa: F811
    status, reply = web.post(f"/api/talking/{path}", body)
    assert status in (400, 404, 409) and reply["error"][-1] in ".?"
    assert web("GET", "/api/talking/note?id=x")[0] == 400


def test_the_buttons_of_a_call(web, pair):  # noqa: F811
    tsiv, fame = pair
    web.app.assistant = tsiv.a
    way = lambda w: web.post("/api/call/words", {"way": w})
    assert ok(way("take notes"))["text"] == "I'm asking Fame." and way("dance")[0] == 400 and way("yes")[0] == 409
    soon(lambda: "write down" not in fame.a.calls.status()["question"] and "written down on their computer" in fame.a.calls.status()["question"])
    web.app.assistant = fame.a
    ok(way("yes"))
    soon(lambda: tsiv.a.calls.status()["notes"] == "on" and fame.a.calls.status()["their_notes"] == "on")
    web.app.assistant = tsiv.a
    ok(way("aloud"))
    assert tsiv.a.calls.status()["aloud"] and ok(web("GET", "/api/call/words")) == {"lines": [], "problem": ""}
    ok(way("stop translating"))
    assert ok(way("stop the notes"))["text"] == "There was nothing to write down."
    tsiv.a.calls.hang_up()
    assert way("translate")[0] == 409


def test_every_example_in_the_guide_is_understood(home, monkeypatch):
    """docs/talking.md promises these, so none of them may need Claude to be understood."""
    monkeypatch.setattr(home.a, "_ask_claude", lambda said, voice: pytest.fail(f"not understood: {said}"))
    guide = (Path(__file__).parent.parent / "docs" / "talking.md").read_text(encoding="utf-8")
    table = guide.split("## What you can say")[1].split("##")[0]
    on_a_call = [oncall.TRANSLATE, oncall.NOT_TRANSLATE, oncall.ALOUD, oncall.NOT_ALOUD, oncall.TAKE, oncall.STOP]
    said = [(row, words) for row in table.splitlines() if row.startswith("| ") for words in re.findall(r'"([^"]+)"', row)]
    assert len(said) > 15
    taken = minutes.Taking("Fame", "Tsiv", "call")
    home.friends.named = lambda name: "Fame"
    home.a._friend = lambda name: {"name": "Fame", "id": "x"}
    home.friends.command = lambda *a: "Okay."
    for row, words in said:
        if row.startswith("| On a call"):
            assert any(p.fullmatch(normalise(words)) for p in on_a_call), words
            continue
        home.a.pending = None
        if not home.room.minutes.shelf.rows():
            taken.lines = [[time.time(), "Fame", "hello"]]
            home.room.minutes.save(taken)
            soon(lambda: home.room.minutes.shelf.rows()[0]["gist"])
        answer = home.a.handle(words).text
        assert answer and "went wrong" not in answer and "need" not in answer, f"{words}: {answer}"


# -- with the real ears and mouth -----------------------------------------------------------------------------------------------------------------

@need("vad", "ears", "speaker-id", "mouth")
def test_a_real_call_in_words(tmp_path, monkeypatch):
    """Synthetic voices through both sides of a real call: subtitles soon after a sentence, notes with who said what."""
    from cheddar.voice import Ears as RealEars
    from cheddar.voice import Mouth, resample
    ears, mouth = RealEars(), Mouth(0)
    tsiv, fame = two_homes(tmp_path, monkeypatch, (ears, Ears()))
    connect(tsiv, fame)

    def says(home, words, who):
        mouth.voice = who
        samples = resample(*mouth.say(words))
        sound = np.concatenate([np.zeros(RATE // 4, np.float32), samples, np.zeros(RATE, np.float32)])
        for i in range(0, len(sound), 640):
            block = home.voice.passes(sound[i:i + 640])
            if home is tsiv:
                for sentence in ears.feed(block):
                    home.voice.talk.hear(sentence)
            time.sleep(0.01)
    try:
        says(fame, "Nobody should ever read this sentence.", 3)
        time.sleep(1)
        assert tsiv.line.ears is None
        agreed_ears = tsiv.voice.ears
        monkeypatch.setattr(tsiv.voice, "ears", agreed_ears)
        tsiv.type("take notes of this call")
        soon(lambda: fame.line.theirs)
        fame.type("yes")
        soon(lambda: tsiv.line.mine == "on")
        tsiv.type("translate the call")
        says(fame, "Can you bring the drill on Saturday morning?", 3)
        soon(lambda: len(tsiv.line.taken.lines) == 1, 30)
        says(tsiv, "Yes, I will bring it with me.", 7)
        says(fame, "Η μητέρα μου έρχεται την Παρασκευή.", 5)
        soon(lambda: len(tsiv.line.taken.lines) == 3 and tsiv.claude.sentences, 30)
        lines = [e[1:] for e in sorted(tsiv.line.taken.lines, key=lambda e: e[0])]
        assert [who for who, _ in lines] == ["Fame", "Tsiv", "Fame"] and "drill on Saturday" in lines[0][1] and "bring it with me" in lines[1][1]
        assert "drill" in tsiv.line.subtitles[0]["words"] and len(tsiv.line.subtitles) == 2
        tsiv.type("stop translating"), tsiv.type("stop the notes")
        says(fame, "This is not for the notes.", 3)
        time.sleep(1)
        (row,) = tsiv.room.minutes.shelf.rows()
        assert len(row["lines"]) == 3 and tsiv.line.ears is None
        assert not [t for t in threading.enumerate() if t.name == "friend's words" and t.is_alive()]
    finally:
        tsiv.stop(), fame.stop()


@need("vad", "ears", "speaker-id", "mouth")
def test_a_real_room_is_interpreted(home):
    from cheddar.voice import Ears as RealEars
    from cheddar.voice import Mouth, resample
    ears, mouth = RealEars(), Mouth(3)
    talk = home.voice.talk
    talk.ears = home.voice.ears = ears
    home.room.interpreter.start(talk)

    def says(words, who):
        mouth.voice = who
        sound = np.concatenate([np.zeros(RATE // 4, np.float32), resample(*mouth.say(words)), np.zeros(RATE, np.float32)])
        for i in range(0, len(sound), 640):
            for sentence in ears.feed(sound[i:i + 640]):
                talk.hear(sentence)
    says("Where is the train station, please?", 3)          # this is the voice of a Cheddar, so it is not for me
    assert not home.room.interpreter.lines
    for who, words in ((3, "I am somebody who lives in this house and talks a lot."), (6, "Μένω σε αυτό το σπίτι και μου αρέσει να μιλάω πολύ.")):
        mouth.voice = who
        home.store.enroll(f"voice {who}", "trusted", ears.voiceprint(resample(*mouth.say(words))))
    says("Where is the train station, please?", 3)
    says("Ο σταθμός είναι δίπλα στο σχολείο.", 6)
    heard = [e["words"] for e in home.room.interpreter.lines]
    for _ in range(3):          # this voice sounds a little different every time, and 8 in 100 aren't understood: then somebody says it again
        if home.room.interpreter.now:
            says("Σταμάτα να διερμηνεύεις.", 6)
    assert not home.room.interpreter.now
    assert len(heard) == 2 and "train station" in heard[0]


def test_without_a_call(cheddar):
    assert cheddar.handle("take notes of this call").text == cheddar.handle("translate the call").text == "You're not on a call."
