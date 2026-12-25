"""The neural networks Cheddar runs locally: where they come from, and fetching them once.

Each file is pinned to an exact revision and checked against a SHA-256 hash, so a
changed or damaged download is refused rather than loaded.
"""

import hashlib
import os
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

from . import CheddarError

HUB = "https://huggingface.co"

# name: (repository, revision, {remote path: (local name, sha256)})
MODELS = {
    # D-FINE trained on Objects365. 365 classes, including keys, wallet, glasses,
    # earphones and remote, which the usual 80-class COCO models do not have.
    "detector": ("onnx-community/dfine_m_obj365-ONNX", "f78e69849ffb6dfacbc648b61a11b3af83a06204", {
        "onnx/model.onnx": ("detector-m.onnx", "2fb7d73e2df5be2b1032381d191d6d26d1bca44b23d3eb79af1cbd9e3b19356c"),
    }),
    "detector-small": ("onnx-community/dfine_s_obj365-ONNX", "a61e4cdfe4f9d3188a305d91e37dbf38688ffbb8", {
        "onnx/model.onnx": ("detector-s.onnx", "372feaa33ac6ba67d7df8589628f6abc395b3c6981c4edc70dfcfe2949751120"),
    }),
    # SigLIP 2: turns a crop into numbers that are close for the same object. From one
    # example photo it picked the right one of 21 household objects every time; DINOv2,
    # DINOv3 and the compressed versions of this same model all did worse.
    "embedder": ("onnx-community/siglip2-base-patch32-256-ONNX", "7efccb86b5b6601bfe9e14326e1c11b40b68d44c", {
        "onnx/vision_model.onnx": ("embedder.onnx", "0ddb7507cfcb54c2cd503029949add9dc6586de67164bb69c2c09588cdcc9719"),
    }),
    # YuNet (MIT) finds faces, SFace (Apache-2.0) tells them apart. Both are OpenCV's
    # copies, whose licences cover the weights too; InsightFace's better-known models and
    # LVFace are for research only.
    "faces": ("opencv/opencv_zoo", "d4938dfc9d4ec5d098bfa33e98b3f3345a236586", {
        "models/face_detection_yunet/face_detection_yunet_2023mar.onnx":
            ("face-finder.onnx", "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
        "models/face_recognition_sface/face_recognition_sface_2021dec.onnx":
            ("face-vector.onnx", "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
    }),
    "ears": ("csukuangfj2/sherpa-onnx-moonshine-base-en-quantized-2026-02-27",
             "8f4d6c58c03d40bcea40043bb7120a878f2bbef6", {
        "encoder_model.ort": ("asr-encoder.ort", "7c66495948d0d08ec1af454cd4b5514862ae6511e94712a60e6d83eaec8dc8cf"),
        "decoder_model_merged.ort": ("asr-decoder.ort", "d9d7b333af34bc552580576ddcf248a1c6c839e0d3b43b09afb9376ed009899d"),
        "tokens.txt": ("asr-tokens.txt", "2870d843e14c1e187bf1913a521562a63b53933814bd7f2145120468f494a049"),
    }),
    "vad": ("csukuangfj/vad", "fba88cd2e921609e7675c3aaf51e0b9b295da4bc", {
        "silero_vad_v5.onnx": ("vad.onnx", "6b99cbfd39246b6706f98ec13c7c50c6b299181f2474fa05cbc8046acc274396"),
    }),
    "speaker-id": ("csukuangfj/speaker-embedding-models", "7829dca2f727a909e19d85983779c16db91a8f98", {
        "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx":
            ("speaker.onnx", "98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5"),
    }),
    "mouth": ("csukuangfj2/sherpa-onnx-supertonic-3-tts-int8-2026-05-11", "cca5a0e6c96e1d2c720986bf7e75fcc81dee3ae4", {
        "duration_predictor.int8.onnx": ("tts-duration.onnx", "c3eb91414d5ff8a7a239b7fe9e34e7e2bf8a8140d8375ffb14718b1c639325db"),
        "text_encoder.int8.onnx": ("tts-text.onnx", "c7befd5ea8c3119769e8a6c1486c4edc6a3bc8365c67621c881bbb774b9902ff"),
        "vector_estimator.int8.onnx": ("tts-vector.onnx", "20cd86fa5c6effedfda0e7cffe5b0569ca401c440a0c3a1d72bf39286c0db3fd"),
        "vocoder.int8.onnx": ("tts-vocoder.onnx", "e923d60f53f95eb1ce235f1dc33ec56d9c057823c96fa6f8acf98f32b0da6152"),
        "tts.json": ("tts.json", "42078d3aef1cd43ab43021f3c54f47d2d75ceb4e75f627f118890128b06a0d09"),
        "unicode_indexer.bin": ("tts-indexer.bin", "8402ca48e5189a8950138580b0fff64db6f072f24ac07cd54ba8b2fbb9883b30"),
        "voice.bin": ("tts-voice.bin", "67d5209b0ee8ce6c74105ffbe12fe6a7628aea3b4ba2fcb308a4a67938a93ce8"),
    }),
}

VISION = ("detector", "embedder", "faces")
VOICE = ("ears", "vad", "speaker-id", "mouth")


_one_at_a_time = threading.Lock()


def folder():
    return Path(os.environ.get("CHEDDAR_MODELS") or Path.home() / ".cheddar" / "models")


def _download(url, target, sha256, label):
    part = target.with_suffix(target.suffix + ".part")
    digest, done = hashlib.sha256(), 0
    show = sys.stderr.isatty()
    try:
        with urllib.request.urlopen(url, timeout=60) as response, open(part, "wb") as out:
            total = int(response.headers.get("Content-Length") or 0)
            while chunk := response.read(1 << 20):
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if show and total:
                    print(f"\r  {label}: {done * 100 // total}% of {total >> 20} MB ", end="", file=sys.stderr)
    except (urllib.error.URLError, OSError) as error:
        part.unlink(missing_ok=True)
        raise CheddarError(f"I couldn't download the {label} model ({error}). "
                           "Check the internet connection and run `cheddar download`.") from error
    finally:
        if show:
            print(file=sys.stderr)
    if digest.hexdigest() != sha256:
        part.unlink(missing_ok=True)
        raise CheddarError(f"The {label} model arrived damaged, so I threw it away. Run `cheddar download` to retry.")
    os.replace(part, target)


def fetch(name):
    """{local file name: path} for a model, downloading whatever is missing."""
    repo, revision, files = MODELS[name]
    where = folder()
    where.mkdir(parents=True, exist_ok=True)
    paths = {}
    with _one_at_a_time:
        for remote, (local, sha256) in files.items():
            path = where / local
            if not path.is_file():
                _download(f"{HUB}/{repo}/resolve/{revision}/{remote}", path, sha256, name)
            paths[local] = str(path)
    return paths


def missing(names):
    return [n for n in names if any(not (folder() / local).is_file() for local, _ in MODELS[n][2].values())]
