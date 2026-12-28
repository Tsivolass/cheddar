"""Checks with the real models. Skipped unless they are already downloaded: cheddar download"""

import re

import cv2
import numpy as np
import pytest

from cheddar import models


def need(*names):
    return pytest.mark.skipif(bool(models.missing(names)), reason="models not downloaded")


def test_every_file_is_pinned():
    local = [name for _, _, files in models.MODELS.values() for name, _ in files.values()]
    assert len(local) == len(set(local))
    for _, revision, files in models.MODELS.values():
        assert re.fullmatch(r"[0-9a-f]{40}", revision)
        assert all(re.fullmatch(r"[0-9a-f]{64}", sha) for _, sha in files.values())


def test_damaged_download_is_refused(monkeypatch, tmp_path):
    from cheddar import CheddarError
    (tmp_path / "source").write_bytes(b"not a model")
    with pytest.raises(CheddarError, match="damaged"):
        models._download((tmp_path / "source").as_uri(), tmp_path / "out.onnx", "0" * 64, "test")
    assert not (tmp_path / "out.onnx").exists() and not (tmp_path / "out.part").exists()


@need("detector")
def test_detector_runs_and_blank_wall_is_empty():
    from cheddar.detect import Detector
    wall = np.full((720, 1280, 3), 200, np.uint8)
    assert [d for d in Detector().careful(wall) if d.score > 0.4] == []


@need("embedder")
def test_embedder_tells_pictures_apart():
    from cheddar.detect import Embedder
    a = np.zeros((100, 160, 3), np.uint8)
    cv2.circle(a, (80, 50), 40, (0, 0, 255), -1)
    b = np.full((100, 160, 3), 255, np.uint8)
    cv2.rectangle(b, (10, 10), (60, 90), (0, 120, 0), -1)
    x, y, z = Embedder()([a, cv2.resize(a, (120, 75)), b])
    assert x @ y > 0.9 and x @ z < x @ y - 0.1


@need("ears", "vad", "speaker-id", "mouth")
def test_hears_what_it_says():
    from cheddar.voice import Ears, Mouth, after_wake, is_a_cheddar, resample
    ears, mouth = Ears(), Mouth()
    samples, rate = mouth.say("Hey Cheddar, where are my keys?")
    sound = np.concatenate([np.zeros(8000, np.float32), resample(samples, rate), np.zeros(16000, np.float32)])
    sentences = [s for i in range(0, len(sound), 1600) for s in ears.feed(sound[i:i + 1600])]
    assert len(sentences) == 1
    assert "where are my keys" in after_wake(ears.transcribe(sentences[0])).lower()
    assert is_a_cheddar(ears.voiceprint(sentences[0]))
    ears.reset()  # as happens after every spoken reply: the lead-in must still come from the right place
    again = [s for i in range(0, len(sound), 1600) for s in ears.feed(sound[i:i + 1600])]
    assert len(again) == 1 and abs(len(again[0]) - len(sentences[0])) < 3200
    where = np.correlate(sound, again[0], "valid").argmax()
    assert np.allclose(sound[where:where + len(again[0])], again[0], atol=1e-4)


@need("ears", "vad", "speaker-id", "mouth")
def test_hears_a_quiet_microphone():
    from cheddar.voice import Ears, Mouth, after_wake, resample
    ears = Ears()
    samples, rate = Mouth(voice=3).say("Hey Cheddar, what's on the desk?")
    speech = resample(samples, rate) * 0.01 / np.abs(samples).max()
    sound = np.concatenate([np.zeros(16000, np.float32), speech, np.zeros(16000, np.float32)])
    sound = sound + np.random.default_rng(0).standard_normal(len(sound)).astype(np.float32) * 0.0002
    sentences = [s for i in range(0, len(sound), 1600) for s in ears.feed(sound[i:i + 1600])]
    # This is about being noticed at all. The synthetic voice is never twice the same, and the last word, said softly in noise, is
    # now and then "deck" or "death" (1 time in 16 when measured), which cutting the sentence out more generously didn't change.
    assert len(sentences) == 1 and after_wake(ears.transcribe(sentences[0])).startswith("what's on the de")


@need("ears")
def test_the_hearing_writes_only_our_letters():
    """Whatever the sounds are, the pieces in Russian letters never win. Those of English do as before."""
    import onnxruntime
    from cheddar import letters, models
    from cheddar.voice import _english_and_greek
    files = models.fetch("ears")
    good = np.array(letters.allowed(open(files["ears-tokens.txt"], encoding="utf-8").read()))
    assert 5000 < good.sum() < 7100
    rng, ran = np.random.default_rng(0), []
    sounds = {"encoder_outputs": rng.normal(0, 1, (1, 1024, 200)).astype(np.float32), "decoder_outputs": rng.normal(0, 1, (1, 640, 1)).astype(np.float32)}
    for file in (files["ears-joiner.onnx"], _english_and_greek(files)):
        ran.append(onnxruntime.InferenceSession(str(file), providers=["CPUExecutionProvider"]).run(None, sounds)[0].reshape(200, -1))
    before, after = ran
    assert not good[before[:, :len(good)].argmax(1)].all() and good[after[:, :len(good)].argmax(1)].all()
    assert np.allclose(before[:, :len(good)][:, good], after[:, :len(good)][:, good], atol=1e-3) and np.allclose(before[:, len(good):], after[:, len(good):], atol=1e-3)
