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

from . import CheddarError, internet

HUB = "https://huggingface.co"

# name: (repository, revision, {remote path: (local name, sha256)})
MODELS = {
    # D-FINE trained on Objects365. 365 classes, including keys, wallet, glasses,
    # earphones and remote, which the usual 80-class COCO models do not have.
    "detector": ("onnx-community/dfine_m_obj365-ONNX", "f78e69849ffb6dfacbc648b61a11b3af83a06204", {
        "onnx/model.onnx": ("detector-m.onnx", "2fb7d73e2df5be2b1032381d191d6d26d1bca44b23d3eb79af1cbd9e3b19356c"),
    }),
    # The largest one. Of 213 photos of homes it got 46% of all things right at the usual confidence, and 12 words in 100 wrong; the
    # medium one 42% and 15. It takes a second for a picture on a processor, so it is only used with a graphics card.
    "detector-large": ("onnx-community/dfine_x_obj365-ONNX", "8b0ccdfc94d2a405acaaeceade13b6d2b4fccd16", {
        "onnx/model.onnx": ("detector-x.onnx", "8499ca27e2ee289f0b664a2def6c3d574ae2765186460f18454969cf0d14e137"),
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
    # Moondream's Parakeet Ultra (CC BY 4.0), trained further from NVIDIA's Parakeet TDT 0.6b v3
    # (CC BY 4.0). In recordings of 11 Greek speakers it got 3 words in 100 wrong, and 26 with
    # added echo and noise; Moonshine base, a fifth of the size, got 11 and 64.
    "ears": ("csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-ultra-int8", "4b0343cafa24552cee726dedd0c36d7aaf97d87d", {
        "encoder.int8.onnx": ("ears-encoder.onnx", "11c856ea0e80397aeff33bdb14ff80e7adf67d331da1797626a9c57b16aa1250"),
        "decoder.int8.onnx": ("ears-decoder.onnx", "1fab98fe6c12aded87d2da66272cc9e148d0a0044ce3850a12fe56302ec4a922"),
        "joiner.int8.onnx": ("ears-joiner.onnx", "8a71aaccfdba3d451775507a889afd2257d2e754463fd81095a8c8f290f924c2"),
        "tokens.txt": ("ears-tokens.txt", "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d"),
        "bpe.vocab": ("ears-pieces.txt", "41d5e71b3591642eff088151efd7acd4e750124cc0054c8ba9fa3245187a4804"),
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

# Files of models that earlier versions used.
RETIRED = {"ears": ("asr-encoder.ort", "asr-decoder.ort", "asr-tokens.txt")}

_HANDS = "d4938dfc9d4ec5d098bfa33e98b3f3345a236586"     # MediaPipe's hands, as OpenCV publishes them (Apache 2.0)
MODELS["palms"] = ("opencv/opencv_zoo", _HANDS, {"models/palm_detection_mediapipe/palm_detection_mediapipe_2023feb.onnx": (
    "palms.onnx", "78ff51c38496b7fc8b8ebdb6cc8c1abb02fa6c38427c6848254cdaba57fcce7c")})
MODELS["hands"] = ("opencv/opencv_zoo", _HANDS, {"models/handpose_estimation_mediapipe/handpose_estimation_mediapipe_2023feb.onnx": (
    "hands.onnx", "db0898ae717b76b075d9bf563af315b29562e11f8df5027a1ef07b02bef6d81c")})
# PaddleOCR's PP-OCRv5 (Apache 2.0): finds lines of text, and reads Latin and Greek letters.
MODELS["reader"] = ("PaddlePaddle/PP-OCRv5_mobile_det_onnx", "e6f4fa85f00e168c862bc462aebca69eef9b3d3d", {
    "inference.onnx": ("text-finder.onnx", "a431985659dc921974177a95adcfbb90fd9e51989a5e04d70d0b75f597b6e61d")})
MODELS["letters"] = ("PaddlePaddle/el_PP-OCRv5_mobile_rec_onnx", "8152b89d2ee0e1d4c92decab75fe75e5e3d836b6", {
    "inference.onnx": ("text-reader.onnx", "2acf17fcaea2bc81b878e311e6263b8885f48bb03796f75f9f30ed3242bbaa6d"),
    "inference.yml": ("text-letters.yml", "17d85b2fe2d2f24cd4ab07bcbc33e0c126859b956ced36e281dc65e2d0c1f0bf")})
# RTMPose-s (Apache 2.0): 17 points of a body.
MODELS["body"] = ("bukuroo/RTMPose-ONNX", "17b0269964906abde92830696d3040d41fa4c67f", {
    "rtmpose-s.onnx": ("body.onnx", "8069eb32a037dd57abc1cfc078521dde49797c955232d40dae54b677182c2f7f")})
# For searching.py. EmbeddingGemma 2 (Google, Apache 2.0), only its words: of 92 questions about 40 documents it put the right one
# first for 9 in 10 in English and 8 in 10 in Greek; multilingual-e5-small managed 7 and 6, granite's small one 7 and 4.
MODELS["meaning"] = ("onnx-community/embeddinggemma-2-ONNX", "daa72c51243991dfcaf9f9137d2c573d8f7790c0", {
    "onnx/model_q4.onnx": ("meaning.onnx", "f9eeba97acddf139b8ee2ddf04bc30dceafa88de93fadf74d7644e0d61a477a9"),
    "onnx/model_q4.onnx_data": ("model_q4.onnx_data", "c3975f2d1ab7a1878ae31a7d7a9b7804a827aff3800b60dfceafce21cac3df49"),     # meaning.onnx names it so
    "tokenizer.json": ("meaning-words.json", "4d777ef5bdc1aa36227abdfb77c3e49e7b9c892d16e1b6bda41c393504828be4")})
# The other half of "embedder" above (Apache 2.0): turns words into numbers that are close to those of a picture of them.
MODELS["picture-words"] = ("onnx-community/siglip2-base-patch32-256-ONNX", "7efccb86b5b6601bfe9e14326e1c11b40b68d44c", {
    "onnx/text_model_int8.onnx": ("picture-words.onnx", "a65f51ba64196b88b58566de1ac8dcc09437701c02094606da70fad27723fbb7"),
    "tokenizer.json": ("picture-words.json", "cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322")})
WHEN_ON = ("meaning", "picture-words")       # large, and fetched only once file search is switched on
HANDS = ("palms", "hands")
AT_FIRST_USE = ("palms", "hands", "reader", "letters", "body")
VISION = ("detector", "embedder", "faces")
VOICE = ("ears", "vad", "speaker-id", "mouth")


_one_at_a_time = threading.Lock()


def folder():
    return Path(os.environ.get("CHEDDAR_MODELS") or Path.home() / ".cheddar" / "models")


def _download(url, target, sha256, label):
    part = target.with_suffix(target.suffix + ".part")
    digest, done = hashlib.sha256(), 0
    show, window, told = sys.stderr.isatty(), os.environ.get("CHEDDAR_WINDOW"), -1
    try:
        with internet.opened(url, 60) as response, open(part, "wb") as out:
            total = int(response.headers.get("Content-Length") or 0)
            while chunk := response.read(1 << 20):
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                if show and total:
                    print(f"\r  {label}: {done * 100 // total}% of {total >> 20} MB ", end="", file=sys.stderr)
                elif window and total > 5 << 20 and done * 100 // total > told:
                    told = done * 100 // total
                    print(f"Downloading what I need ({label}): {told}% of {total >> 20} MB")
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
        for old in RETIRED.get(name, ()):
            try:
                (where / old).unlink(missing_ok=True)
            except OSError:
                pass  # in use, or not ours to delete. It only takes up space
    return paths


def missing(names):
    return [n for n in names if any(not (folder() / local).is_file() for local, _ in MODELS[n][2].values())]
