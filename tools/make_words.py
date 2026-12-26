"""Makes cheddar/words.npz: what each word looks like to the model that compares pictures.

Only needed after changing NAMES in detect.py, the words below, or the embedder:  python tools/make_words.py
Needs `pip install "tokenizers>=1"`, and downloads 320 MB.
"""

import sys
import urllib.request
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

sys.path.insert(0, str(Path(__file__).parent.parent))
from cheddar.detect import NAMES  # noqa: E402

SOURCE = "https://huggingface.co/onnx-community/siglip2-base-patch32-256-ONNX/resolve/7efccb86b5b6601bfe9e14326e1c11b40b68d44c/"
WAYS = ("{}", "a photo of a {}.", "this is a photo of {}.")
# How to put it where the word alone means several things.
SAY = {
    "brush": "hairbrush", "camera": "photo camera", "can": "tin can", "chips": "bag of potato chips",
    "cleaning spray": "spray bottle", "computer": "desktop computer case", "cosmetics": "makeup", "cup": "cup or mug",
    "fan": "electric fan", "flask": "laboratory flask", "folder": "paper folder", "football": "soccer ball",
    "glasses": "eyeglasses", "globe": "world globe", "hanger": "clothes hanger", "keyboard": "computer keyboard",
    "lighter": "cigarette lighter", "marker": "marker pen", "mask": "face mask", "medal": "medal on a ribbon",
    "mouse": "computer mouse", "notes": "sticky notes", "picture": "picture frame on the wall", "plant": "potted plant",
    "pot": "cooking pot", "power adapter": "phone charger", "recorder": "recorder flute", "remote": "remote control",
    "ring": "finger ring", "router": "wifi router", "scale": "weighing scale", "screen": "monitor or television",
    "speaker": "loudspeaker", "stove": "gas stove", "tablet": "tablet computer", "tape": "roll of tape", "tie": "necktie",
    "toiletries": "bottle of shampoo or lotion", "watch": "wrist watch",
}
# Things that the detector has no word for, so that they can speak up when it uses a wrong one.
MORE = """vape, cable, jacket, shirt, jeans, socks, blanket, curtain, door, window, drawer, cabinet, game controller, game console,
deodorant, perfume bottle, medicine, passport, credit card, coins, money, envelope, magazine, newspaper, doll, toy car,
toy, sunglasses, battery, flashlight, power bank, USB stick, mouse pad, VR headset, ashtray, pack of cigarettes, energy
drink, water bottle, protein shaker, candy, bread, egg, jar, razor, nail clippers, sponge, clothes iron, vacuum cleaner,
pan, tray, lunch box, cat, dog, shopping bag, plastic bag, paper, cardboard box, gift, poster, candle holder, alarm clock,
sweater, underwear, bag, tote bag, bin bag, light switch, radio, DVD player, amplifier, drone, screw, key ring, cushion,
hair tie, scarf"""
# What a box holds when there is nothing in it worth naming.
NOT_THINGS = """wall, floor, ceiling, hand, arm, face, hair, shadow, reflection of light, person, corner of a room"""


def main(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("tokenizer.json", "onnx/text_model_int8.onnx"):
        if not (folder / Path(name).name).exists():
            urllib.request.urlretrieve(SOURCE + name, folder / Path(name).name)
    known = sorted(set(NAMES.values()))
    words = known + [w for w in MORE.replace("\n", " ").split(", ") + NOT_THINGS.split(", ") if w not in known]
    read = Tokenizer.from_file(str(folder / "tokenizer.json")).compile()
    session = ort.InferenceSession(str(folder / "text_model_int8.onnx"), providers=["CPUExecutionProvider"])
    total = 0
    for way in WAYS:
        rows = []
        for word in words:
            ids = [i for i in read.encode(way.format(SAY.get(word, word)).lower()).ids if i]
            ids += [] if ids[-1:] == [1] else [1]
            rows.append((ids + [0] * 64)[:64])
        vectors = np.concatenate([session.run(["pooler_output"], {"input_ids": np.array(rows[i:i + 32], np.int64)})[0]
                                  for i in range(0, len(rows), 32)])
        total = total + vectors / np.linalg.norm(vectors, axis=1, keepdims=True)
    total /= np.linalg.norm(total, axis=1, keepdims=True)
    out = Path(__file__).parent.parent / "cheddar" / "words.npz"
    np.savez_compressed(out, words=np.array(words), vectors=total.astype(np.float16))
    print(f"{len(words)} words, {out.stat().st_size // 1000} kB")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("words-model"))
