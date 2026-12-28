"""Keeps the hearing to English and Greek.

The speech model knows 25 languages and guesses which one it hears from the first sounds, so a short word with an accent came out in Russian.
It writes piece by piece, each time taking the likeliest of 8193 pieces. Here the ones in other alphabets are made impossible, by adding one step
to the end of the network. It then takes the likeliest piece of the languages that are spoken here.

An ONNX file is a protocol buffer, and only its outermost layers need changing, so this does it without the library for them.
"""

import re
import unicodedata

import numpy as np

NEVER = -1e4
_OURS = re.compile(r"[\x00-\x7f\u2581‘’“”€£°…–—é«»·\u0370-\u03ff\u1f00-\u1fff]*")


def allowed(tokens):
    """For each piece in the text of the tokens file: may it be written?"""
    return [bool(re.fullmatch(r"<.*>", piece) or _OURS.fullmatch(piece)) for piece in (line.rpartition(" ")[0] for line in tokens.splitlines() if line.strip())]


def foreign(words):
    """Is there a letter in it that is neither Latin nor Greek?"""
    return any(c.isalpha() and not (c < "\u0250" or "\u0370" <= c <= "\u03ff" or "\u1e00" <= c <= "\u1fff" or c in "ªº") for c in unicodedata.normalize("NFKC", words))


def _number(data, at):
    value = shift = 0
    while True:
        byte = data[at]
        value |= (byte & 0x7F) << shift
        at, shift = at + 1, shift + 7
        if byte < 0x80:
            return value, at


def _written(value):
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    return bytes(out) + bytes([value])


def _field(number, content):
    return _written(number << 3 | 2) + _written(len(content)) + content


def _fields(data):
    """[(number, content or None if it isn't bytes, all of it as it was)]"""
    at = 0
    while at < len(data):
        start = at
        key, at = _number(data, at)
        content = None
        if key & 7 == 2:
            size, at = _number(data, at)
            content, at = data[at:at + size], at + size
        elif key & 7 == 0:
            _, at = _number(data, at)
        else:
            at += {1: 8, 5: 4}[key & 7]
        yield key >> 3, content, data[start:at]


def limited(model, good):
    """The bytes of the joiner network, changed so that pieces that aren't `good` are never the likeliest."""
    out = b""
    for number, content, whole in _fields(model):
        out += _field(7, _graph(content, good)) if number == 7 else whole
    return out


def _graph(graph, good):
    rest, outputs = b"", []
    for number, content, whole in _fields(graph):
        if number == 12:
            outputs.append(content)
        else:
            rest += whole
    if len(outputs) != 1:
        raise ValueError("not the network I know")
    parts = list(_fields(outputs[0]))
    name = next(content for number, content, _ in parts if number == 1)
    size = _last_dimension(next(content for number, content, _ in parts if number == 2))
    if size < len(good):
        raise ValueError("not the network I know")
    bias = np.zeros(size, "<f4")            # what comes after the pieces says how long each one lasts, and stays as it is
    bias[:len(good)] = np.where(good, 0, NEVER)
    tensor = b"\x08" + _written(size) + b"\x10\x01" + _field(8, b"letters_bias") + _field(9, bias.tobytes())
    node = _field(1, name) + _field(1, b"letters_bias") + _field(2, b"letters_out") + _field(3, b"letters") + _field(4, b"Add")
    output = b"".join(_field(1, b"letters_out") if number == 1 else whole for number, _, whole in parts)
    return rest + _field(1, node) + _field(5, tensor) + _field(12, output)


def _last_dimension(kind):
    """TypeProto: tensor_type (1), its shape (2), dimensions (1), each with a size (1)."""
    inside = lambda data, wanted: [content for number, content, _ in _fields(data) if number == wanted]
    last = inside(inside(inside(kind, 1)[0], 2)[0], 1)[-1]
    if last[0] != 0x08:
        raise ValueError("not the network I know")
    return _number(last, 1)[0]
