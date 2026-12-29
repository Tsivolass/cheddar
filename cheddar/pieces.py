"""Cuts words into the pieces that a model was trained on, from its tokenizer.json.

Both models that searching.py uses come from Google and cut the same way (byte pair encoding over Gemma's list). This does the same as the
package `tokenizers`, which would bring a dozen others with it, and it is checked against that package's results in the tests.
"""

import functools
import json
import re

_RUNS = re.compile(r"▁+[^▁]*|[^▁]+")      # no piece reaches from one word into the next, so each can be done by itself


class Pieces:
    def __init__(self, path):
        with open(path, encoding="utf-8") as file:
            model = json.load(file)["model"]
        self.ids = model["vocab"]
        merges = (m.split(" ") if isinstance(m, str) else m for m in model["merges"])
        self.ranks = {(a, b): rank for rank, (a, b) in enumerate(merges)}
        self._word = functools.lru_cache(100_000)(self._merge)

    def _merge(self, word):
        parts = []
        for letter in word:
            parts += [letter] if letter in self.ids else [f"<0x{byte:02X}>" for byte in letter.encode()]
        while len(parts) > 1:
            rank, at = min((self.ranks.get(pair, len(self.ranks)), n) for n, pair in enumerate(zip(parts, parts[1:])))
            if rank == len(self.ranks):
                break
            pair = parts[at], parts[at + 1]
            n = at
            while n < len(parts) - 1:       # all of them at once, from the left
                if (parts[n], parts[n + 1]) == pair:
                    parts[n:n + 2] = [parts[n] + parts[n + 1]]
                n += 1
        return tuple(self.ids.get(p, 0) for p in parts)

    def __call__(self, text, most):
        """The numbers of the first `most` pieces, without the marks for where it begins and ends."""
        found = []
        for run in _RUNS.findall(text[:most * 12].replace(" ", "▁")):
            found += self._word(run)
            if len(found) >= most:
                break
        return found[:most]
