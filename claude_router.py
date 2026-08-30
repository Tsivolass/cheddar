"""
claude_router.py — Haiku-first reasoning router.

Everything here is lazy: the Anthropic client is constructed on first
use, never at import time, so `--help` and every offline command work
without the SDK installed and without an API key present. A missing
key or SDK raises CheddarConfigError with a plain sentence naming the
fix; callers (commands.py) turn that into a spoken/typed reply instead
of a traceback.
"""

import json
import os
import re

MODEL_HAIKU = "claude-haiku-4-5-20251001"
MODEL_SONNET = "claude-sonnet-5"

SYSTEM_PROMPT = (
    "You are Cheddar, a careful home assistant. Replies are spoken aloud: "
    "plain sentences only, no markdown, no bullet lists, no preambles. "
    "Be concise. Never claim certainty you don't have — say when you are "
    "estimating or unsure rather than guessing confidently."
)

REASONING_KEYWORDS = (
    "why", "explain", "diagnose", "troubleshoot", "compare", "identify",
    "analyze", "analyse", "debug", "should i", "recommend",
)

SEARCH_KEYWORDS = (
    "price", "cost", "how much", "buy", "cheapest", "available",
    "availability", "news", "latest", "in stock", "currently",
)

HEDGE_PHRASES = (
    "i don't know", "i do not know", "i'm not sure", "im not sure",
    "unclear", "not certain", "i'm uncertain", "hard to say",
    "cannot determine", "can't determine", "no idea",
)


class CheddarConfigError(Exception):
    """Claude API unreachable: missing SDK or missing API key."""


_client = None


def _get_client():
    global _client
    if _client is not None:
        return _client
    try:
        import anthropic
    except ImportError as exc:
        raise CheddarConfigError(
            "The anthropic package isn't installed. Run: pip install anthropic"
        ) from exc

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise CheddarConfigError(
            "No ANTHROPIC_API_KEY is set, so I can't reach Claude. "
            "Export it first: export ANTHROPIC_API_KEY=sk-..."
        )

    try:
        _client = anthropic.Anthropic(api_key=api_key)
    except Exception as exc:  # pragma: no cover - SDK-internal failures
        raise CheddarConfigError(f"Couldn't set up the Claude client: {exc}") from exc
    return _client


def needs_reasoning(text):
    t = text.lower()
    return any(k in t for k in REASONING_KEYWORDS)


def needs_search(text):
    t = text.lower()
    return any(k in t for k in SEARCH_KEYWORDS)


def _is_hedge(text):
    t = text.lower()
    return any(p in t for p in HEDGE_PHRASES)


def _extract_text(response):
    parts = [b.text for b in response.content if getattr(b, "type", None) == "text"]
    return "\n".join(p for p in parts if p).strip()


def _complete(client, model, text, system, use_search, max_tokens):
    kwargs = dict(
        model=model,
        max_tokens=max_tokens,
        system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": text}],
    )
    if use_search:
        kwargs["tools"] = [
            {
                "type": "web_search_20250305",
                "name": "web_search",
                "max_uses": 3,
                "user_location": {
                    "type": "approximate",
                    "country": "GR",
                    "timezone": "Europe/Athens",
                },
            }
        ]
    response = client.messages.create(**kwargs)
    return _extract_text(response)


def ask(text, system=SYSTEM_PROMPT):
    """Route text to Haiku by default, Sonnet for reasoning keywords.

    If Haiku hedges, retry once on Sonnet. Raises CheddarConfigError if
    the API can't be reached at all — callers must catch this.
    """
    client = _get_client()
    use_search = needs_search(text)
    max_tokens = 1024 if use_search else 400

    model = MODEL_SONNET if needs_reasoning(text) else MODEL_HAIKU
    reply = _complete(client, model, text, system, use_search, max_tokens)

    if model == MODEL_HAIKU and (not reply or _is_hedge(reply)):
        reply = _complete(client, MODEL_SONNET, text, system, use_search, max_tokens)

    return reply or "I'm not certain."


def identify_frame(image_bytes, media_type="image/jpeg"):
    """Send a frame to Sonnet and get back a short spoken description."""
    import base64

    client = _get_client()
    b64 = base64.standard_b64encode(image_bytes).decode("ascii")
    response = client.messages.create(
        model=MODEL_SONNET,
        max_tokens=200,
        system=[
            {
                "type": "text",
                "text": (
                    "You are Cheddar looking through a room camera. Say what the "
                    "main object in frame is, in one short spoken sentence, no "
                    "markdown. If genuinely unclear, say so plainly."
                ),
                "cache_control": {"type": "ephemeral"},
            }
        ],
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": media_type, "data": b64},
                    },
                    {"type": "text", "text": "What is this?"},
                ],
            }
        ],
    )
    return _extract_text(response) or "I'm not certain what that is."


_JSON_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def extract_stash_json(sentence):
    """Haiku extraction (not reasoning): sentence -> strict JSON.

    Returns {"location": str, "items": [{"name", "quantity", "description"}]}
    """
    client = _get_client()
    prompt = (
        "Extract a stashed-item inventory from this sentence. Reply with "
        "strict JSON only, no prose, no code fence, in this exact shape:\n"
        '{"location": "<place>", "items": [{"name": "<singular lowercase '
        'item name>", "quantity": <integer>, "description": "<colour/brand/'
        'capacity/model or empty string>"}]}\n'
        'Word-to-number: "a"/"an" -> 1, "a couple" -> 2, spelled-out numbers '
        "-> digits. Correct obvious speech-to-text mishearings of tech terms "
        '(e.g. "aitch dee em eye" -> "hdmi", "usbc" stays "usb-c"). '
        f"Sentence: {sentence}"
    )
    response = client.messages.create(
        model=MODEL_HAIKU,
        max_tokens=600,
        system=[
            {
                "type": "text",
                "text": "You extract structured inventory data. Reply with JSON only.",
                "cache_control": {"type": "ephemeral"},
            }
        ],
        messages=[{"role": "user", "content": prompt}],
    )
    raw = _extract_text(response)
    raw = _JSON_FENCE.sub("", raw).strip()
    data = json.loads(raw)
    data.setdefault("items", [])
    for item in data["items"]:
        item["name"] = str(item.get("name", "")).strip().lower()
        try:
            item["quantity"] = int(item.get("quantity", 1))
        except (TypeError, ValueError):
            item["quantity"] = 1
        item["description"] = str(item.get("description") or "").strip()
    return data
