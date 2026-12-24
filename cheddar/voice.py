"""Ears and mouth, all on this computer.

Sound goes through a voice-activity detector, and each finished sentence through
speech recognition. A sentence that does not start with "hey Cheddar" is dropped
on the spot: never stored, never sent anywhere.

Listening for the wake phrase in the transcript, instead of with a separate
wake-word model, is deliberate. "Cheddar" is not a word those models know, and in
testing they missed most attempts while this heard nearly all of them.
"""

import queue
import re
import sys
import threading
import time

import numpy as np

from . import CheddarError, models
from .commands import Voice

RATE = 16000
FOLLOW_UP = 8.0         # after "Yes?", how long the next sentence counts as a command
SAME_VOICE = 0.55       # cosine similarity; see README for how this was chosen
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


def after_wake(sentence):
    """The command after the wake phrase, "" if there was only the phrase, None if it was not there."""
    match = WAKE.match(sentence) or ALONE.match(sentence)
    return sentence[match.end():].strip() if match else None


class Ears:
    """Turns 16 kHz sound into sentences, with who seems to be speaking."""

    def __init__(self):
        import sherpa_onnx
        files = models.fetch("ears")
        self.asr = sherpa_onnx.OfflineRecognizer.from_moonshine_v2(
            encoder=files["asr-encoder.ort"], decoder=files["asr-decoder.ort"], tokens=files["asr-tokens.txt"], num_threads=2)
        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = models.fetch("vad")["vad.onnx"]
        config.silero_vad.threshold = 0.5
        config.silero_vad.min_silence_duration = 0.6
        config.silero_vad.min_speech_duration = 0.25
        config.silero_vad.max_speech_duration = 20
        config.sample_rate = RATE
        self.vad = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=60)
        self.speaker = sherpa_onnx.SpeakerEmbeddingExtractor(sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=models.fetch("speaker-id")["speaker.onnx"], num_threads=1))
        self.lock = threading.Lock()            # announcements reset us from another thread
        self._forget()

    def _forget(self):
        self.recent = np.zeros(0, np.float32)   # the last half minute, to find lead-ins in
        self.fed = 0                            # samples given to the detector since it was reset
        self.last_end = 0

    def feed(self, samples):
        """Give it sound; get back any sentences that just finished, as arrays."""
        with self.lock:
            return self._feed(samples)

    def _feed(self, samples):
        self.vad.accept_waveform(samples)
        self.recent = np.concatenate([self.recent, samples])[-30 * RATE:]
        self.fed += len(samples)
        done = []
        while not self.vad.empty():
            segment = self.vad.front
            speech = np.array(segment.samples, np.float32)
            oldest = self.fed - len(self.recent)
            begin = max(segment.start - int(LEAD_IN * RATE), self.last_end, oldest)
            done.append(np.concatenate([self.recent[begin - oldest:max(0, segment.start - oldest)], speech]))
            self.last_end = segment.start + len(speech)
            self.vad.pop()
        return done

    @property
    def hearing_speech(self):
        return self.vad.is_speech_detected()

    def reset(self):
        with self.lock:
            self.vad.reset()
            self._forget()

    def transcribe(self, samples):
        # A little silence either side stops the first word being clipped.
        pad = np.zeros(RATE // 5, np.float32)
        stream = self.asr.create_stream()
        stream.accept_waveform(RATE, np.concatenate([pad, samples, pad]))
        self.asr.decode_stream(stream)
        return stream.result.text.strip()

    def voiceprint(self, samples):
        """A unit vector for the speaker, or None if there was too little speech."""
        if len(samples) < MIN_VOICE_SECONDS * RATE:
            return None
        stream = self.speaker.create_stream()
        stream.accept_waveform(RATE, samples)
        stream.input_finished()
        vector = np.array(self.speaker.compute(stream), np.float32)
        return vector / np.linalg.norm(vector)


def identify(vector, people):
    """(name, tier) of the enrolled voice this is, or ("", "")."""
    if vector is None or not people:
        return "", ""
    score, name, tier = max((float(np.dot(vector, known)), name, tier) for name, tier, known in people)
    return (name, tier) if score >= SAME_VOICE else ("", "")


class Mouth:
    """Text to speech. `voice` is 0 to 9."""

    def __init__(self, voice=0):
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
        config.sid, config.speed, config.num_steps = self.voice, 1.05, 5
        config.extra["lang"] = "en"
        return np.array(self.tts.generate(text, config).samples, np.float32), self.rate


class Conversation:
    """Wake phrase, follow-ups and replies, independent of where the sound comes from.

    `speak(text)` says a reply. It returns how many seconds are still left to play,
    so that the time allowed for a follow-up starts when the talking stops.
    """

    debug = False   # print every sentence heard, including the ones ignored

    def __init__(self, assistant, ears, speak, log=lambda line: None):
        self.assistant, self.ears, self.speak, self.log = assistant, ears, speak, log
        self.listening_until = 0.0
        self.quit = False

    def hear(self, samples):
        """Handle one finished sentence. Returns the Reply, or None if it was not for us."""
        started = time.time() - len(samples) / RATE
        sentence = self.ears.transcribe(samples)
        if self.debug:
            print(f"[{time.strftime('%H:%M:%S')} heard, {len(samples) / RATE:.1f} s] {sentence or '(no words)'}")
        if not sentence:
            return None
        command = after_wake(sentence)
        if command is None:
            if started > self.listening_until:
                return None
            command = sentence
        self.listening_until = 0.0
        if not re.search(r"\w", command):
            self.log("(heard: hey Cheddar)")
            self._say_and_listen("Yes?", True)
            return None
        vector = self.ears.voiceprint(samples)
        voice = Voice(vector, *identify(vector, self.assistant.store.people()))
        self.log(f"you{f' ({voice.name})' if voice.name else ''}: {command}")
        reply = self.assistant.handle(command, voice)
        self.log(f"cheddar: {reply.text}")
        self._say_and_listen(reply.spoken, self.assistant.pending or reply.spoken.endswith("?"))
        self.quit = self.quit or reply.quit
        return reply

    def _say_and_listen(self, text, expect_answer):
        left = self.speak(text) or 0.0
        if expect_answer:
            self.listening_until = time.time() + left + FOLLOW_UP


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


def find_device(kind):
    """The default 'input' or 'output' device's description."""
    sd = _sounddevice()
    try:
        return sd.query_devices(kind=kind)
    except Exception:
        what = "microphone" if kind == "input" else "speaker"
        raise CheddarError(f"I can't find a {what} on this computer. You can use the one in your browser instead: "
                           "open my web page and press Use this device.") from None


def resample(samples, rate, target=RATE):
    if rate == target or not len(samples):
        return samples
    # Average before thinning out, or high notes fold down into the speech range.
    if rate > target:
        width = int(np.ceil(rate / target))
        samples = np.convolve(samples, np.ones(width, np.float32) / width, "same")
    positions = np.arange(int(len(samples) * target / rate)) * (rate / target)
    return np.interp(positions, np.arange(len(samples)), samples).astype(np.float32)


class Microphone:
    """Blocks of sound from the default microphone at its own rate, resampled."""

    def __init__(self):
        sd = _sounddevice()
        info = find_device("input")
        self.name, self.rate = info["name"], int(info["default_samplerate"])
        self.blocks = queue.Queue(maxsize=300)
        self.muted = False

        def callback(data, frames, when, status):
            if not self.muted:
                try:
                    self.blocks.put_nowait(data[:, 0].copy())
                except queue.Full:
                    pass
        try:
            self.stream = sd.InputStream(channels=1, samplerate=self.rate, dtype="float32",
                                         blocksize=self.rate // 10, callback=callback)
        except sd.PortAudioError as error:
            raise CheddarError(f"The microphone wouldn't start ({error}).") from None

    def __enter__(self):
        try:
            self.stream.start()
        except Exception as error:
            raise CheddarError(f"The microphone wouldn't start ({error}).") from None
        return self

    def __exit__(self, *_):
        self.stream.close()

    def read(self, timeout=0.5):
        try:
            return resample(self.blocks.get(timeout=timeout), self.rate)
        except queue.Empty:
            return None

    def flush(self):
        while not self.blocks.empty():
            self.blocks.get_nowait()


class LocalVoice(threading.Thread):
    """Listens on the computer's microphone and answers through its speaker."""

    def __init__(self, assistant, ears, mouth, quiet=False, log=print, on_quit=lambda: None):
        super().__init__(name="voice", daemon=True)
        self.ears, self.mouth, self.quiet, self.log, self.on_quit = ears, mouth, quiet, log, on_quit
        self.mic = Microphone()
        self.output = threading.Lock()
        self.talk = Conversation(assistant, ears, self.speak, log)
        self.stopping = threading.Event()

    def speak(self, text):
        """Say something and wait for it to finish, with the microphone closed meanwhile."""
        if self.quiet or self.mouth is None:
            return
        with self.output:
            samples, rate = self.mouth.say(text)
            self.mic.muted = True
            try:
                sd = _sounddevice()
                sd.play(samples, rate)
                sd.wait()
                time.sleep(0.25)  # let the room's echo die down
            except Exception as error:
                self.log(f"(I couldn't use the speaker: {error})")
            finally:
                self.mic.flush()
                self.ears.reset()
                self.mic.muted = False

    def start(self):
        self.mic.__enter__()  # here, so that a microphone that won't start is reported to whoever asked
        super().start()

    def run(self):
        try:
            while not self.stopping.is_set():
                block = self.mic.read()
                if block is None:
                    if not self.mic.stream.active:
                        self.log("(The microphone stopped. Restart me when it's plugged in again.)")
                        return
                    continue
                try:
                    for sentence in self.ears.feed(block):
                        self.talk.hear(sentence)
                except Exception as error:  # never let one bad sentence make Cheddar deaf
                    print(f"(voice problem: {type(error).__name__}: {error})", file=sys.stderr)
                if self.talk.quit:
                    self.on_quit()
                    return
        finally:
            self.mic.__exit__()
