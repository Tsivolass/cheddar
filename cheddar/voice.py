"""Ears and mouth, all on this computer.

Sound goes through a voice-activity detector, and each finished sentence through
speech recognition. A sentence that does not start with "hey Cheddar" is dropped
on the spot: never stored, never sent anywhere.

Listening for the wake phrase in the transcript, instead of with a separate
wake-word model, is deliberate. "Cheddar" is not a word those models know, and in
testing they missed most attempts while this heard nearly all of them.
"""

import copy
import logging
import queue
import re
import sys
import threading
import time
from pathlib import Path

import numpy as np

from . import CheddarError, greek, leaked, letters, models
from .commands import Voice

log = logging.getLogger("cheddar")

RATE = 16000
FOLLOW_UP = 8.0         # after "Yes?", how long the next sentence counts as a command
TALKING = 15.0          # after an answer, how long the same person can go on without "hey Cheddar"
# How alike two sentences of one conversation are, compared with the average of what I heard of that voice so far. Of real people in meetings and with accents
# (37 people, 275 sentences) SAME_PERSON lets in 8 in 10 sentences of the same person at first and 9 in 10 later on, and 1 to 3 in 100 of somebody else.
SAME_PERSON, ALMOST, SURELY = 0.35, 0.25, 0.45      # ALMOST is enough for something only I would be told. SURELY: who they are holds for this sentence too
STRAYS = 2              # so many sentences that weren't for me end it
PATIENCE = 10.0         # how long I wait for a pause. With a television on there may never be one
OWN_VOICE = 0.5         # the same for the voices that Cheddars speak with; the most of 64 real people was 0.46
SAME_VOICE = 0.45       # cosine similarity; see README for how this was chosen
LEARNS = 0.5            # so sure that I keep the sentence, to know the voice better next time
HINT = 2.5              # how strongly to expect "Hey Cheddar" in unclear speech; from 3 on, "hey Chad" can become it
QUIETEST = 0.01         # peak level; anything below is turned up only as much as this would be
FAINTEST = -70          # decibels: what is below that is a microphone that closes itself, not a quieter room
LEAD_IN = 0.4           # sound kept from before speech was noticed, or "hey" gets cut off
MIN_VOICE_SECONDS = LEAD_IN + 1.2  # less speech than this says too little about who it is

# What speech recognition writes when somebody says "hey Cheddar": Cheddar,
# Chedder, Shedder, Shutter, Chetter, Jeddar... It must open the sentence.
WAKE = re.compile(
    r"^\W*(?:(?:um|uh|oh|so|and|okay|ok)\W+)?"
    r"(?:(?:hey|hay|hei|hi|okay|ok|hello)\W+(?:my\W+)?(?:ch|sh|j|sch|tch)[aeiou]+(?:d|t)+[aeiou]*r|"
    r"(?:hey|hay|hei|hi|a|h|he)\W+(?:ch|sh)[eu](?:d|t)+(?:[aeiou]+r|a))s?\b\W*", re.I)
# "Cheddar, where are my keys": the comma tells it apart from talk about cheese.
ALONE = re.compile(r"^\W*ched+[ae]r[,.!?]+\s+", re.I)

# With an accent it can come out as "He chattered, where are my keys". Those are ordinary words,
# so they count only in front of something that is clearly a request.
ACCENTED = re.compile(
    r"^\W*(?:h[aeiy]*|e|i)[dt]?[\s.,]*(?:ch|ts)[aeiou](?:d|t)+(?:[aeiou]*r[a-z]*|ed)[\s,]+"
    r"(?=(?:where|what|who|find|add|put|remember|forget|ghost|status|turn)\b)", re.I)


def decibels(sound):
    """How loud each 20 ms of some sound are, below full scale."""
    pieces = sound[:len(sound) // 320 * 320].reshape(-1, 320)
    return 20 * np.log10(np.maximum(1e-6, np.sqrt((pieces ** 2).mean(1))))


def after_wake(sentence):
    """The command after the wake phrase, "" if there was only the phrase, None if it was not there."""
    match = WAKE.match(sentence) or ALONE.match(sentence) or ACCENTED.match(sentence)
    return sentence[match.end():].strip() if match else None


def _english_and_greek(files):
    """The last network of the ears, changed so that it can't write in other alphabets. Returns its path."""
    plain = Path(files["ears-joiner.onnx"])
    changed = plain.with_name("ears-joiner-ours.onnx")
    try:
        good = letters.allowed(Path(files["ears-tokens.txt"]).read_text(encoding="utf-8"))
        data = letters.limited(plain.read_bytes(), good)
        if not changed.is_file() or changed.read_bytes() != data:
            part = changed.with_suffix(".part")
            part.write_bytes(data)
            part.replace(changed)
        return str(changed)
    except (OSError, ValueError, IndexError, StopIteration):
        log.exception("the hearing could not be kept to English and Greek")
        return str(plain)


class Ears:
    """Turns 16 kHz sound into sentences, with who seems to be speaking."""

    def __init__(self):
        import sherpa_onnx
        files = models.fetch("ears")
        self.asr = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=files["ears-encoder.onnx"], decoder=files["ears-decoder.onnx"], joiner=_english_and_greek(files),
            tokens=files["ears-tokens.txt"], num_threads=2, model_type="nemo_transducer",
            decoding_method="modified_beam_search", max_active_paths=4,     # the kind of search that takes hints
            modeling_unit="bpe", bpe_vocab=files["ears-pieces.txt"], hotwords_score=HINT)
        self.decoding = threading.Lock()        # one sentence at a time, whoever wants it
        self.vad = self._detector()
        self.speaker = sherpa_onnx.SpeakerEmbeddingExtractor(sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=models.fetch("speaker-id")["speaker.onnx"], num_threads=1))
        self.lock = threading.Lock()            # announcements reset us from another thread
        self._forget()

    at = None               # when the sound that is fed next was heard, if not just now
    background = None       # how loud the room is without speech

    @staticmethod
    def _detector(pause=0.6, longest=20):
        """`pause`: seconds of silence that end a sentence. `longest`: seconds after which it is cut anyway."""
        import sherpa_onnx
        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = models.fetch("vad")["vad.onnx"]
        config.silero_vad.threshold = 0.3
        config.silero_vad.min_silence_duration = pause
        config.silero_vad.min_speech_duration = 0.25
        config.silero_vad.max_speech_duration = longest
        config.sample_rate = RATE
        return sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=60)

    def another(self, pause, longest):
        """Ears for a second sound at the same time, such as a friend's on a call. The big models are shared."""
        twin = copy.copy(self)
        twin.vad, twin.lock = self._detector(pause, longest), threading.Lock()
        twin._forget()
        return twin

    def _forget(self):
        self.level = 0.0                        # how loud it is just now, 0 to 1, for a meter
        self.loudest = QUIETEST                 # recent peak, fading; sets how much the detector's copy is turned up
        self.recent = np.zeros(0, np.float32)   # the last half minute, to find lead-ins in
        self.fed = 0                            # samples given to the detector since it was reset
        self.last_end = 0
        self.sentences = []                     # the last few: (sound, when it began, when it was over, how clear it was)

    def feed(self, samples):
        """Give it sound; get back any sentences that just finished, as arrays."""
        with self.lock:
            return self._feed(samples)

    def _feed(self, samples):
        self.vad.accept_waveform(self._turned_up(samples))
        self.recent = np.concatenate([self.recent, samples])[-30 * RATE:]
        self.fed += len(samples)
        now, self.at, done = self.at or time.time(), None, []
        while not self.vad.empty():
            segment = self.vad.front
            oldest = self.fed - len(self.recent)
            begin = max(segment.start - int(LEAD_IN * RATE), self.last_end, oldest)
            self.last_end = segment.start + len(segment.samples)
            done.append(self.recent[begin - oldest:self.last_end - oldest].copy())
            when = lambda sample: now - (self.fed - sample) / RATE
            self.sentences = [*self.sentences[-7:], (done[-1], when(segment.start), when(self.last_end), self._clearness(segment.start - oldest, self.last_end - oldest))]
            self.vad.pop()
        return done

    def _clearness(self, begin, end):
        """How many decibels a sentence was above the background. Unlike how loud it was, that says how near somebody is, whatever the microphone is set to."""
        level = decibels(self.recent)
        rest = np.concatenate([level[:max(0, begin) // 320], level[end // 320:]])
        if len(rest) >= 100 or self.background is None:     # right after I spoke there is too little to go by
            self.background = max(FAINTEST, float(np.percentile(rest if len(rest) >= 10 else level, 25)))
        return round(float(np.percentile(level[max(0, begin) // 320:end // 320 + 1], 75)) - self.background, 1)

    def moment(self, samples):
        """(when it began, when it was over, how clear it was) for a sentence that `feed` returned, or None."""
        return next((rest for sound, *rest in self.sentences if sound is samples), None)

    def _turned_up(self, samples):
        """A quiet microphone made loud. The speech detector misses quiet speech otherwise."""
        if not len(samples):
            return samples
        peak = float(np.abs(samples - samples.mean()).max())
        self.level = min(1.0, max(0.0, 1 + np.log10(max(peak, 1e-6)) / 3))  # decibels, from -60 up to full scale
        self.loudest = max(peak, QUIETEST, self.loudest * 0.5 ** (len(samples) / RATE / 4))
        return samples * np.float32(max(1.0, 0.4 / self.loudest))

    @property
    def hearing_speech(self):
        return self.vad.is_speech_detected()

    def reset(self):
        with self.lock:
            self.vad.reset()
            self._forget()

    language = staticmethod(lambda: "en")       # set by the program; "el" if Greek is expected as well

    def transcribe(self, samples):
        heard = self._hear(samples)
        if self.language() != "el":
            return heard.text.strip()
        return self._greek(samples, heard)

    def _hear(self, samples, hint="Hey Cheddar"):
        # A little silence either side stops the first word being clipped.
        pad = np.zeros(RATE // 5, np.float32)
        samples = samples * (0.5 / max(0.001, float(np.abs(samples).max(initial=0))))
        stream = self.asr.create_stream(hotwords=hint) if hint else self.asr.create_stream()
        stream.accept_waveform(RATE, np.concatenate([pad, samples, pad]))
        with self.decoding:
            self.asr.decode_stream(stream)
        return stream.result

    def _greek(self, samples, heard):
        """The first words decide which language it hears, so after "hey Cheddar" it takes Greek for nonsense. The rest gets a try of its own."""
        words, before = heard.text.strip(), after_wake(heard.text)
        rest = before if before is not None else greek.after_wake(words)
        if not rest:
            return words if rest is None else "Hey Cheddar"
        skip, starts = len(words.split()) - len(rest.split()), [t for piece, t in zip(heard.tokens, heard.timestamps) if piece[:1] in (" ", "\u2581")]
        if heard.tokens and heard.tokens[0][:1] not in (" ", "\u2581"):
            starts.insert(0, heard.timestamps[0])
        if not 0 < skip < len(starts):
            return f"Hey Cheddar, {rest}"
        # The first letters of a word come a little before the moment it is written at.
        again = self._hear(samples[max(0, int((starts[skip] - 0.2 - 0.12) * RATE)):], hint="").text.strip()
        return f"Hey Cheddar, {again if greek.is_greek(again) or greek.command(again) else rest}"

    def dictated(self, samples):
        """What was said, when all of it is meant to be written down."""
        return self._hear(samples, hint="").text.strip()

    def voiceprint(self, samples):
        """A unit vector for the speaker, or None if there was too little speech."""
        if len(samples) < MIN_VOICE_SECONDS * RATE:
            return None
        stream = self.speaker.create_stream()
        stream.accept_waveform(RATE, samples)
        stream.input_finished()
        vector = np.array(self.speaker.compute(stream), np.float32)
        return vector / np.linalg.norm(vector)


def closest(vector, people):
    """(how alike, name, tier) of the enrolled voice that is most like this one."""
    return max(((float(np.dot(vector, known)), name, tier) for name, tier, known in people), default=(0.0, "", "")) if vector is not None else (0.0, "", "")


def identify(vector, people):
    """(name, tier) of the enrolled voice this is, or ("", "")."""
    score, name, tier = closest(vector, people)
    return (name, tier) if score >= SAME_VOICE else ("", "")


ENOUGH = re.compile(r"\W*(?:(?:okay|ok|no|nope|great|cool|perfect|alright|all right|right)\W+)*(?:that(?:'s| is| will be|'ll be) (?:all|it|everything|enough)|(?:thanks|thank you)(?: (?:so|very) much| a lot)?|no thanks|nothing(?: else)?|"
                    r"(?:good ?)?bye|(?:we're|we are|i'm|i am) (?:done|finished|good)|stop listening|never ?mind|αυτό ήταν|αυτά|ευχαριστώ|τίποτα)(?:\W+(?:for now|cheddar|thanks|thank you|bye))*\W*", re.I)
FILLER = re.compile(r"\W*(?:okay|ok|yes|yeah|yep|no|nope|cool|nice|great|good|perfect|awesome|right|alright|all right|wow|haha|lol|hm+|mm+|um|uh|oh|ah|i see|got it|sure)(?:\W+(?:okay|ok|yes|yeah|cool|nice|great|good|right))*\W*", re.I)


def is_a_cheddar(vector):
    """Is this one of the ten voices that Cheddars speak with? Two in one room would answer each other. `voices.npy` has them."""
    global _cheddars
    if vector is None:
        return False
    if _cheddars is None:
        _cheddars = np.load(Path(__file__).parent / "voices.npy").astype(np.float32)
    return len(vector) == _cheddars.shape[1] and float((_cheddars @ vector).max()) >= OWN_VOICE


_cheddars = None


class Mouth:
    """Text to speech. `voice` is 0 to 9, or None for the one that was chosen."""

    choice = staticmethod(lambda: 0)            # set by the program

    def __init__(self, voice=None):
        import sherpa_onnx as s
        files = models.fetch("mouth")
        self._config = s.GenerationConfig
        self.voice = voice
        self.tts = s.OfflineTts(s.OfflineTtsConfig(model=s.OfflineTtsModelConfig(
            supertonic=s.OfflineTtsSupertonicModelConfig(
                duration_predictor=files["tts-duration.onnx"], text_encoder=files["tts-text.onnx"],
                vector_estimator=files["tts-vector.onnx"], vocoder=files["tts-vocoder.onnx"], tts_json=files["tts.json"],
                unicode_indexer=files["tts-indexer.bin"], voice_style=files["tts-voice.bin"]), num_threads=2)))
        self.rate = self.tts.sample_rate

    def say(self, text):
        """(samples, rate)"""
        config = self._config()
        config.sid, config.speed, config.num_steps = self.choice() if self.voice is None else self.voice, 1.05, 5
        config.extra["lang"] = "el" if greek.is_greek(text) else "en"
        return np.array(self.tts.generate(text, config).samples, np.float32), self.rate


class Conversation:
    """Wake phrase, follow-ups and replies, independent of where the sound comes from.

    `speak(text)` says a reply. It returns how many seconds are still left to play,
    so that the time allowed for a follow-up starts when the talking stops.
    """

    debug = False   # print every sentence heard, including the ones ignored
    prepare = None  # prepare(text) makes the sound of it and returns what plays that, if making and playing can be done one after the other
    behind = staticmethod(lambda: False)    # is there sound that I haven't listened to yet?

    def __init__(self, assistant, ears, speak, log=lambda line: None):
        self.assistant, self.ears, self.speak, self.log = assistant, ears, speak, log
        self.listening_until, self.pressed, self.question = 0.0, False, None
        self.last_heard = ""    # the last sentence ignored for not having my name in it; never written down
        self.quit = False
        self.talking_until, self.partner, self.strays = 0.0, None, 0        # a conversation: until when, with whose voice, and what wasn't for me
        assistant.on_forget.append(self._forget)

    def _forget(self):
        self.last_heard = ""

    # -- a conversation: the one who called me can go on without my name ------------------------------------------------------------------

    def _who(self, vector):
        """(name, tier, how alike) of who is talking to me. Each sure sentence makes me know the voice better."""
        alike, name, tier = closest(vector, self.assistant.store.people())
        if alike >= LEARNS and not self.assistant.store.ghost:
            self.assistant.store.hear_voice(name, vector)
        return (name, tier, alike) if alike >= SAME_VOICE else ("", "", alike)

    def _goes_on(self, sentence, samples, started):
        """Is this the next sentence of the one I'm talking with? Then their voice, else None."""
        if started > self.talking_until or not self.assistant.store.get_state("conversation", True):
            return None
        calls, meeting = self.assistant.calls, getattr(self.assistant.tools, "meeting", None)
        room = self.assistant.tools.room
        if calls and calls.call or meeting and meeting.writes_only or room and room.busy:
            return None         # what is said now is for somebody else
        if greek.is_greek(sentence) and self.assistant.store.get_state("only english", False):
            return None         # they asked for English only, so this was overheard
        vector = self.ears.voiceprint(samples)
        name, tier = identify(vector, self.assistant.store.people())
        mine, known, trusted = self.partner or ([], "", "")
        if vector is None:      # too short to tell whose voice it is, so it has to be something that only I would be told
            fits = bool(ENOUGH.fullmatch(sentence)) or self.assistant.means_something(sentence)
            name, tier = known, "trusted" if trusted == "bypass" else trusted
        elif is_a_cheddar(vector):
            return None
        elif name and known:
            fits = name == known
        elif not mine:
            fits = True
        else:
            average = np.mean(mine, axis=0)
            alike = float(np.dot(vector, average) / (np.linalg.norm(average) or 1))
            fits = alike >= SAME_PERSON or alike >= ALMOST and (bool(ENOUGH.fullmatch(sentence)) or self.assistant.means_something(sentence))
            if known:           # less sure means that they can go on, but not with what only the owner may do
                name, tier = known, trusted if alike >= SURELY or trusted != "bypass" else "trusted"
            if alike >= SURELY:
                self.partner = [*mine[-6:], vector], known or name, trusted or tier
        return Voice(vector, name, tier, talk=self, follows=True, near=closest(vector, self.assistant.store.people())[0]) if fits else None

    def _end(self):
        self.talking_until, self.partner, self.strays = 0.0, None, 0

    def _continue(self, voice, left):
        """I answered them, so they may go on."""
        if voice.embedding is not None:
            mine, known, trusted = self.partner or ([], "", "")
            if not voice.follows:       # it begins with who called me
                known, trusted = voice.name, voice.tier
                mine = [voice.embedding, *(v for name, _, v in self.assistant.store.people() if name == known)]
            self.partner = mine or [voice.embedding], known, trusted
        self.strays, self.talking_until = 0, time.time() + left + TALKING

    def _next(self, sentence, voice):
        """A sentence without my name, in a conversation."""
        if not self.assistant.pending:
            if ENOUGH.fullmatch(sentence):
                self._end()
                self.log(f"you: {leaked.hidden(sentence)}")
                self._say_and_listen(self.assistant.in_my_language("Okay."), False)
                return None
            if FILLER.fullmatch(sentence):
                return None
        reply = self.assistant.handle(sentence, voice)
        if not reply.text:      # it was for somebody else
            self.strays += 1
            if self.strays >= STRAYS:
                self._end()
            return None
        self.log(f"you{f' ({voice.name})' if voice.name else ''}: {leaked.hidden(sentence)}")
        return self._answer(reply, voice)

    def _answer(self, reply, voice):
        self.log(f"cheddar: {reply.text}")
        left = self._say_and_listen(reply.spoken, self.assistant.pending or reply.spoken.endswith("?"))
        self._continue(voice, left)
        self.quit = self.quit or reply.quit
        return reply

    def listen_now(self, seconds=FOLLOW_UP):
        """Take the next sentence as a command, as if it began with "hey Cheddar". Somebody pressed the button."""
        self.pressed = True
        self.listening_until = time.time() + seconds

    def expect(self, question):
        """I'm asking this by myself. The answer needs no "hey Cheddar", but gets no other rights by that."""
        self.question = question
        self.listening_until = max(self.listening_until, time.time() + len(question) / 12 + FOLLOW_UP)

    def said(self, sentence):
        """This was just spoken, maybe later than I thought. From now on somebody can answer it."""
        if sentence == self.question:
            self.question = None
            self.listening_until = max(self.listening_until, time.time() + FOLLOW_UP)

    def hear(self, samples):
        """Handle one finished sentence. Returns the Reply, or None if it was not for us."""
        started = time.time() - len(samples) / RATE
        together = self.assistant.tools.together        # another Cheddar in this room may have heard it better
        calls = self.assistant.calls
        moment = together and together.hears(self.ears, samples, mine=started <= self.listening_until or bool(calls and calls.call))
        try:
            return self._hear(samples, started, moment)
        finally:
            if moment:
                moment.over()

    def _hear(self, samples, started, moment):
        sentence = self.ears.transcribe(samples)
        if self.debug:
            print(f"[{time.strftime('%H:%M:%S')} heard, {len(samples) / RATE:.1f} s] {sentence or '(no words)'}")
        if not sentence:
            return None
        command = after_wake(sentence)
        calls = self.assistant.calls
        if command is None and calls and calls.expects(sentence):
            command = sentence      # it rings, and somebody said answer
        if calls and calls.call and re.search(r"\bhey ched+[ae]r\b", sentence, re.I):     # on a call it can come right after what was said to the friend
            command = re.split(r"\bhey ched+[ae]r\b\W*", sentence, flags=re.I)[-1]
        if command is None:
            going_on = self._goes_on(sentence, samples, started) if started > self.listening_until else None
            if going_on:
                return self._next(sentence, going_on)
            if started > self.listening_until:
                room, together = self.assistant.tools.room, self.assistant.tools.together
                taken = room and room.hears(self, sentence, samples)     # it interprets or takes notes just now
                self.last_heard = "" if taken or self.assistant.store.ghost else sentence
                if not taken and together and together.wonders():
                    vector = self.ears.voiceprint(samples)
                    if is_a_cheddar(vector) and not identify(vector, self.assistant.store.people())[0]:
                        together.noticed(self)
                return None
            command = sentence
        vector = self.ears.voiceprint(samples)
        name, tier, alike = self._who(vector)
        if not name and is_a_cheddar(vector):
            self.listening_until += len(samples) / RATE if started <= self.listening_until else 0
            if self.assistant.tools.together:
                self.assistant.tools.together.noticed(self)
            return None
        if moment and not moment.mine():
            self.last_heard = ""
            self.log(f"(heard: hey Cheddar. {moment.whose} is nearer and answers)")
            return None
        pressed = self.pressed and started <= self.listening_until
        self.listening_until, self.last_heard, self.pressed = 0.0, "", False
        if not re.search(r"\w", command):
            self.log("(heard: hey Cheddar)")
            self._say_and_listen(self.assistant.in_my_language("Yes?"), True)
            return None
        voice = Voice(vector, name, tier, pressed=pressed, talk=self, near=alike)
        self.log(f"you{f' ({voice.name})' if voice.name else ''}: {leaked.hidden(command)}")
        return self._answer(self.assistant.handle(command, voice), voice)

    def interject(self, text, wanted=lambda: True):
        """Say something that isn't an answer, in the next pause: while I talk I don't hear, so I'd miss what somebody is saying just now.
        `wanted()`: should I still? Returns the seconds left to play."""
        play, until = self.prepare(text) if self.prepare else lambda: self.speak(text), time.time() + PATIENCE
        while wanted() and time.time() < until and (self.ears.hearing_speech or self.behind()):
            time.sleep(0.03)
        return wanted() and play() or 0.0

    def _say_and_listen(self, text, expect_answer):
        meeting = getattr(self.assistant.tools, "meeting", None)
        if meeting and meeting.writes_only:
            text = ""      # the reply is written down already
        left = text and self.speak(text) or 0.0
        if expect_answer:
            self.listening_until = time.time() + left + FOLLOW_UP
        return left


# -- this computer's own microphone and speaker ---------------------------------------------


def _sounddevice():
    try:
        import sounddevice
        return sounddevice
    except OSError:
        raise CheddarError("The PortAudio library is missing, so I can't use a microphone or speaker. "
                           "On Ubuntu: sudo apt install libportaudio2.") from None
    except ImportError:
        raise CheddarError("The sounddevice package isn't installed, so I can't use a microphone or speaker.") from None


def list_microphones():
    """[(number, name, is_default)], each microphone once."""
    return [(d["index"], d["name"], default) for d, default in _microphones(_sounddevice())]


def _microphones(sd):
    apis, devices = sd.query_hostapis(), [d for d in sd.query_devices() if d["max_input_channels"] > 0]
    # Windows offers every microphone once per sound system, some with the name cut short. WASAPI has whole names.
    best = next((n for n, api in enumerate(apis) if "WASAPI" in api["name"] and api["default_input_device"] >= 0), None)
    if best is not None:
        default = apis[best]["default_input_device"]
        devices = [d for d in devices if d["hostapi"] == best]
    else:
        try:
            default = sd.query_devices(kind="input")["index"]
        except Exception:
            default = devices[0]["index"] if devices else None
    return [(d, d["index"] == default) for d in devices]


def find_device(kind, wanted=None):
    """The description of the 'input' or 'output' device to use. `wanted` is a microphone's number or part of its name."""
    sd = _sounddevice()
    try:
        if kind == "output":
            return sd.query_devices(kind=kind)
        found = _microphones(sd)
    except Exception:
        found = []
    if not found:
        what = "microphone" if kind == "input" else "speaker"
        raise CheddarError(f"I can't find a {what} on this computer. You can use the one in your browser instead: "
                           "open my web page and press Use this device.")
    wanted = str(wanted if wanted is not None else "").strip().lower()
    if not wanted:
        return next((d for d, default in found if default), found[0][0])
    if wanted.isdigit():
        match = [d for d in sd.query_devices() if d["index"] == int(wanted) and d["max_input_channels"] > 0]
    else:
        match = [d for d, _ in found if wanted == d["name"].lower()] or [d for d, _ in found if wanted in d["name"].lower()]
    if not match:
        raise CheddarError(f"I can't find a microphone called {wanted}. I can see: "
                           + "; ".join(f"{d['index']}, {d['name']}" for d, _ in found) + ".")
    return match[0]


class Resampler:
    """Turns blocks of sound at any rate into 16 kHz, without a seam where two blocks meet."""

    def __init__(self, rate, target=RATE):
        self.step, self.stretch = rate / target, max(1.0, rate / target)
        self.reach = int(np.ceil(8 * self.stretch))        # how far each new sample looks to either side
        self.tail, self.next = np.zeros(self.reach, np.float32), float(self.reach)

    def __call__(self, samples):
        if self.step == 1:
            return samples
        sound = np.concatenate([self.tail, samples])
        at = np.arange(self.next, len(sound) - self.reach, self.step)
        near = np.floor(at).astype(int)[:, None] + np.arange(1 - self.reach, self.reach + 1)
        away = near - at[:, None]
        weights = np.sinc(away / self.stretch) * np.cos(np.pi / 2 * away / (self.reach + 1)) ** 2 / self.stretch
        following = self.next + len(at) * self.step
        begin = max(0, int(following) - self.reach)
        self.tail, self.next = sound[begin:], following - begin
        return (sound[near] * weights).sum(1).astype(np.float32)


def resample(samples, rate, target=RATE):
    """The same for one whole recording."""
    if rate == target or not len(samples):
        return samples
    convert = Resampler(rate, target)
    out = convert(np.concatenate([samples, np.zeros(convert.reach + 1, np.float32)]))
    return out[:int(len(samples) * target / rate)]


class Microphone:
    """Blocks of 16 kHz sound from a microphone. `wanted` is its number or part of its name."""

    def __init__(self, wanted=None):
        self.device = find_device("input", wanted)
        self.name, self.rate = self.device["name"], int(self.device["default_samplerate"])
        self.blocks = queue.Queue(maxsize=750)
        self.muted = False
        self.stream = None

    def _callback(self, data, frames, when, status):
        if not self.muted:
            try:
                self.blocks.put_nowait(data[:, 0].copy())
            except queue.Full:
                pass

    def _open(self, sd, device, channels):
        wasapi = "WASAPI" in sd.query_hostapis(device["hostapi"])["name"]
        rate = int(device["default_samplerate"])
        stream = sd.InputStream(
            device=device["index"], channels=channels, samplerate=rate, dtype="float32", blocksize=rate // 25,
            callback=self._callback, extra_settings=sd.WasapiSettings(auto_convert=True) if wasapi else None)
        try:
            stream.start()
        except Exception:
            stream.close()
            raise
        self.stream, self.rate, self.to_16k = stream, rate, Resampler(rate)

    def __enter__(self):
        sd = _sounddevice()
        # The same microphone through Windows' other sound systems, in case the first refuses. They cut names to 31 letters.
        others = [d for d in sd.query_devices() if d["max_input_channels"] > 0 and d["index"] != self.device["index"]
                  and d["name"][:31] == self.name[:31]]
        problem = None
        for device in [self.device, *others]:
            for channels in sorted({1, device["max_input_channels"]}):  # some only open with all their channels
                try:
                    self._open(sd, device, channels)
                    return self
                except Exception as error:
                    problem = problem or error
        raise CheddarError(f"The microphone {self.name} wouldn't start ({problem}). Another program may be using it, or your "
                           "privacy settings may not allow it. `cheddar mics` lists the others.") from None

    def __exit__(self, *_):
        if self.stream:
            self.stream.close()

    def read(self, timeout=0.5):
        try:
            return self.to_16k(self.blocks.get(timeout=timeout))
        except queue.Empty:
            return None

    def flush(self):
        while not self.blocks.empty():
            self.blocks.get_nowait()


def describe_sound(sound, sentences):
    """What a recording says about the microphone, in plain sentences. `sentences` are the pieces with speech in them."""
    peak = float(np.abs(sound).max(initial=0))
    if peak < 0.001:
        return ["Complete silence. The microphone is muted, or this program is not allowed to use it. "
                "On Windows look in Settings, Privacy & security, Microphone."]

    def loudness(x, percentile):
        return float(np.percentile(decibels(x), percentile))
    lines = [f"Level: {'very quiet' if peak < 0.02 else 'quiet' if peak < 0.1 else 'good'} (loudest {peak:.3f}, where 1 is the most)."
             + (" I turn quiet sound up myself, but a higher microphone level in the system settings, or a shorter distance, "
                "works better." if peak < 0.1 else "")]
    if np.mean(np.abs(sound) > 0.98) > 0.0005:
        lines.append("Too loud: the sound is being cut off at the top. Turn the microphone level down or move back a little.")
    noise = loudness(sound, 10)
    if not sentences:
        lines.append(f"Background noise: {noise:.0f} dB. I didn't notice anybody speaking.")
        return lines
    above = loudness(np.concatenate(sentences), 75) - noise
    lines.append(f"Background noise: {noise:.0f} dB, and speech is {above:.0f} dB louder. " + (
        "That's clear." if above >= 20 else "That's workable." if above >= 10 else
        "That's hard to understand. Come closer, or switch off whatever is humming."))
    return lines


class LocalVoice(threading.Thread):
    """Listens on the computer's microphone and answers through its speaker."""

    def __init__(self, assistant, ears, mouth, quiet=False, log=print, on_quit=lambda: None, microphone=None):
        super().__init__(name="voice", daemon=True)
        self.ears, self.mouth, self.quiet, self.log, self.on_quit = ears, mouth, quiet, log, on_quit
        self.wanted = microphone
        self.mic = Microphone(microphone)
        self.output = threading.Lock()
        self.talk = Conversation(assistant, ears, self.speak, log)
        self.talk.prepare, self.talk.behind = self.prepare, lambda: not self.heard.empty()
        self.stopping = threading.Event()
        self.call = self.aside = None       # while on a call: what takes the friend's voice out of the sound and sends it on, and what plays mine
        self.heard = queue.Queue(maxsize=750)
        self.tap = None                     # while somebody dictates: gets the sound instead of me

    @property
    def level(self):
        return self.ears.level

    @property
    def last_heard(self):
        return self.talk.last_heard

    def listen_now(self, seconds=FOLLOW_UP):
        self.talk.listen_now(seconds)

    def speak(self, text):
        """Say something and wait for it to finish, with the microphone closed meanwhile."""
        self.prepare(text)()
        self.talk.said(text)

    def prepare(self, text):
        """The same in two steps: this makes the sound and returns what plays it."""
        if self.quiet or self.mouth is None:
            return lambda: None
        sound = self.mouth.say(text)
        return lambda: self.play(*sound)

    def on_call(self, passes, aside=None):
        """`passes(sound)` gets everything from the microphone at once and returns what I should listen to. `aside(samples, rate)`
        plays something along with the friend's voice. None: no call any more."""
        self.call, self.aside = passes, aside

    def _flush(self):
        self.mic.flush()
        while not self.heard.empty():
            try:
                self.heard.get_nowait()
            except queue.Empty:
                break

    def play(self, samples, rate, listening=False):
        """Play some sound and wait for it to finish, with the microphone closed meanwhile, except on a call or if `listening`."""
        aside = self.aside
        if aside:
            return aside(samples, rate)
        with self.output:
            self.mic.muted = not listening
            try:
                sd = _sounddevice()
                sd.play(samples, rate)
                sd.wait()
                if not listening:
                    time.sleep(0.25)  # let the room's echo die down
            except Exception as error:
                self.log(f"(I couldn't use the speaker: {error})")
            finally:
                if not listening:
                    self._flush()
                    self.ears.reset()
                self.mic.muted = False

    def stop(self):
        """Let go of the microphone. Not from its own thread."""
        self.stopping.set()
        if self.is_alive():
            self.join(timeout=10)

    def start(self):
        self.mic.__enter__()  # here, so that a microphone that won't start is reported to whoever asked
        super().start()

    def run(self):
        """Two threads: working out what was said takes a moment, and on a call the sound can't wait for that."""
        listener = threading.Thread(target=self._listen, name="listening", daemon=True)
        listener.start()
        try:
            while not self.stopping.is_set():
                block = self.mic.read()
                if block is None:
                    if not self.mic.stream.active:
                        self.log("(The microphone stopped. Restart me when it's plugged in again.)")
                        return
                    continue
                passes, tap = self.call, self.tap
                if tap and not passes:
                    tap(block)
                    continue
                try:
                    now = time.time()
                    block = passes(block) if passes else block
                    self.heard.put_nowait((now, block))
                except queue.Full:
                    pass
                except Exception as error:
                    print(f"(call problem: {type(error).__name__}: {error})", file=sys.stderr)
        finally:
            self.stopping.set()
            self.mic.__exit__()
            if listener is not threading.current_thread():
                listener.join(timeout=5)

    def _listen(self):
        while not self.stopping.is_set():
            try:
                self.ears.at, block = self.heard.get(timeout=0.5)       # by the time I get to it, that may be a while ago
            except queue.Empty:
                continue
            try:
                for sentence in self.ears.feed(block):
                    self.talk.hear(sentence)
            except Exception as error:  # never let one bad sentence make Cheddar deaf
                print(f"(voice problem: {type(error).__name__}: {error})", file=sys.stderr)
            if self.talk.quit:
                self.stopping.set()
                self.on_quit()
                return
