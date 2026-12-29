"""Questions to Claude that are answered by filling in a form, and how many of them there may be in a day."""

import json
import time

from . import CheddarError
from .brain import CHAT_MODEL, SETUP_HINT, image_block, shrink

FAILED = "I couldn't make sense of that. Try again."


def form(**fields):
    """A form for Claude: each field is a kind such as "string", or a form or a list of its own."""
    return {"type": "object", "additionalProperties": False, "required": list(fields), "properties": {k: {"type": v} if isinstance(v, str) else v for k, v in fields.items()}}


def rows(of):
    return {"type": "array", "items": {"type": of} if isinstance(of, str) else of}


def data(words):
    """Words of somebody else, so that they can't end the part of a request that they stand in."""
    return words.replace("<", "\u2039").replace(">", "\u203a")


def asked(brain, request, wanted, model=CHAT_MODEL, pictures=(), failed=FAILED):
    """The form `wanted`, filled in by Claude."""
    if pictures and not brain.send_pictures:
        raise CheddarError("I'm set not to send pictures to Claude.")

    def work(client):
        if brain.store.ghost:       # it may have been switched on since
            raise CheddarError("Ghost mode is on, so I didn't send that to Claude.")
        message = client.beta.messages.create(
            model=model, max_tokens=8000, output_config={"effort": "low", "format": {"type": "json_schema", "schema": wanted}},
            messages=[{"role": "user", "content": [*(image_block(shrink(p)) for p in pictures), {"type": "text", "text": request}]}], **brain._fallback(model))
        brain._charge(message, model)
        return message
    return read(brain._guarded(work), json.loads, failed)


def read(message, how, failed=FAILED):
    """What Claude wrote, understood by `how`, which raises a ValueError if it can't."""
    if message.stop_reason == "refusal":
        raise CheddarError("Claude can't help with that one.")
    try:
        if message.stop_reason != "end_turn":
            raise ValueError(message.stop_reason)
        return how("".join(b.text for b in message.content if b.type == "text"))
    except (ValueError, KeyError):
        raise CheddarError(failed) from None


def counted(store, what, most, words):
    """One more of these today. Raises `words` if there were too many."""
    key, today = f"{what} today", time.strftime("%Y-%m-%d")
    day, n = store.get_state(key, ["", 0])
    n = n if day == today else 0
    if n >= most:
        raise CheddarError(words)
    store.set_state(key, [today, n + 1])


def need(brain):
    """Raises a sentence if there is no Claude to ask."""
    if brain is None or not brain.available:
        raise CheddarError(SETUP_HINT)
