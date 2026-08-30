"""
Tests for claude_router.py logic that doesn't require network access:
routing keywords, hedge detection, lazy-client error messages, and the
stash-JSON parsing pipeline (client mocked).

Run with: python3 -m unittest discover -s tests -v
"""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import claude_router
from claude_router import CheddarConfigError


class RoutingTests(unittest.TestCase):
    def test_reasoning_keywords_route_to_sonnet(self):
        for text in ["why is the sky blue", "should I buy this", "compare these two"]:
            self.assertTrue(claude_router.needs_reasoning(text), text)

    def test_simple_lookup_stays_on_haiku(self):
        for text in ["where are my keys", "what time is it", "add a lamp"]:
            self.assertFalse(claude_router.needs_reasoning(text), text)

    def test_search_keywords_detected(self):
        for text in ["how much is a refurbished iphone 13", "is it in stock"]:
            self.assertTrue(claude_router.needs_search(text), text)

    def test_hedge_detection(self):
        for text in ["I'm not sure about that.", "Unclear from what I have."]:
            self.assertTrue(claude_router._is_hedge(text), text)
        self.assertFalse(claude_router._is_hedge("It's a coffee mug."))


class LazyClientTests(unittest.TestCase):
    def setUp(self):
        claude_router._client = None

    def test_missing_sdk_raises_clear_error(self):
        # anthropic isn't installed in this environment (confirmed at build
        # time) so this exercises the real ImportError path.
        with self.assertRaises(CheddarConfigError) as cm:
            claude_router.ask("hello")
        self.assertIn("pip install anthropic", str(cm.exception))

    def test_missing_key_raises_clear_error_when_sdk_present(self):
        fake_anthropic = SimpleNamespace(Anthropic=lambda api_key: object())
        with mock.patch.dict(sys.modules, {"anthropic": fake_anthropic}):
            os.environ.pop("ANTHROPIC_API_KEY", None)
            with self.assertRaises(CheddarConfigError) as cm:
                claude_router.ask("hello")
        self.assertIn("ANTHROPIC_API_KEY", str(cm.exception))


class ExtractStashJsonTests(unittest.TestCase):
    def setUp(self):
        claude_router._client = None

    def _fake_client(self, raw_text):
        block = SimpleNamespace(type="text", text=raw_text)
        response = SimpleNamespace(content=[block])
        messages = SimpleNamespace(create=lambda **kw: response)
        return SimpleNamespace(messages=messages)

    def test_parses_clean_json(self):
        raw = (
            '{"location": "bed drawer", "items": '
            '[{"name": "HDMI Cable", "quantity": "3", "description": ""}]}'
        )
        claude_router._client = self._fake_client(raw)
        data = claude_router.extract_stash_json("in the bed drawer I have 3 hdmi cables")
        self.assertEqual(data["location"], "bed drawer")
        self.assertEqual(data["items"][0]["name"], "hdmi cable")
        self.assertEqual(data["items"][0]["quantity"], 3)

    def test_strips_code_fence(self):
        raw = '```json\n{"location": "closet", "items": []}\n```'
        claude_router._client = self._fake_client(raw)
        data = claude_router.extract_stash_json("in the closet I keep nothing")
        self.assertEqual(data["location"], "closet")
        self.assertEqual(data["items"], [])


if __name__ == "__main__":
    unittest.main()
