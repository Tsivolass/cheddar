"""
Tests for commands.py against a stubbed Context — no camera, mic, or
network. Exercises the command surface reachable without hardware.

Run with: python3 -m unittest discover -s tests -v
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import commands
import ghost
import memory
from claude_router import CheddarConfigError


class CommandsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.conn = memory.get_connection(self.tmp.name)
        self.ctx = commands.Context(conn=self.conn)

    def tearDown(self):
        self.conn.close()
        os.unlink(self.tmp.name)

    def handle(self, text):
        return commands.handle_command(text, self.ctx)

    # -- object memory --

    def test_add_and_remove_fuzzy(self):
        self.handle("add cell phone")
        reply = self.handle("remove phone")
        self.assertIn("Removed cell phone", reply)

    def test_remove_unicorn_reports_nothing(self):
        reply = self.handle("remove unicorn")
        self.assertIn("don't have", reply)

    def test_where_is_reports_confidence_language(self):
        self.handle("add scooter")
        reply = self.handle("where is my scooter")
        self.assertTrue(reply.startswith("I remember"))

    def test_room_contents_empty(self):
        reply = self.handle("what is in the room")
        self.assertIn("don't have anything tracked", reply)

    def test_gathering_dust_none(self):
        reply = self.handle("what's gathering dust")
        self.assertIn("Nothing has been gathering dust", reply)

    def test_remind_flags_object(self):
        self.handle("add wallet")
        reply = self.handle("remind me about my wallet")
        self.assertIn("remind you about your wallet", reply)
        row = memory.find_object(self.conn, "wallet")
        self.assertEqual(row["important"], 1)

    def test_history_pluralizes(self):
        self.handle("add keys")
        reply = self.handle("when did I last use my keys")
        self.assertIn("1 sighting", reply)

    # -- presence / camera-less degradation --

    def test_presence_without_camera(self):
        reply = self.handle("is anyone here")
        self.assertIn("camera", reply)

    def test_whats_this_without_camera(self):
        reply = self.handle("what's this")
        self.assertIn("camera", reply)

    def test_find_without_camera(self):
        reply = self.handle("find my mug")
        self.assertIn("camera", reply)

    # -- stashes --

    def test_stash_record_and_query(self):
        def fake_extract(text):
            return {
                "location": "bed drawer",
                "items": [
                    {"name": "hdmi cable", "quantity": 3, "description": ""},
                    {"name": "display port cable", "quantity": 2, "description": ""},
                ],
            }

        self.ctx.extract_stash = fake_extract
        reply = self.handle(
            "hey cheddar, in the bed drawer I have 3 HDMI cables and 2 display ports"
        )
        self.assertIn("bed drawer", reply)

        reply = self.handle("what's in the bed drawer")
        self.assertIn("told me", reply)
        self.assertIn("hdmi cable", reply)

        reply = self.handle("i took 2 hdmi cables")
        self.assertIn("Updated", reply)

    def test_stash_weak_match_hdmi_vs_displayport(self):
        # the exact example from design principle 2
        def fake_extract(text):
            return {
                "location": "bed drawer",
                "items": [{"name": "display port cable", "quantity": 2, "description": ""}],
            }

        self.ctx.extract_stash = fake_extract
        self.handle("in the bed drawer I have 2 display port cables")
        reply = self.handle("where can I find an hdmi cable")
        self.assertIn("don't have", reply)
        self.assertIn("closest thing", reply)
        self.assertIn("display port", reply)

    def test_list_stashes_empty(self):
        reply = self.handle("list my stashes")
        self.assertIn("haven't told me", reply)

    def test_negative_sentences_do_not_record_stash(self):
        # these must fall through to the general-reasoning path, which
        # fails cleanly (no SDK/key in test env) rather than mis-firing
        # the stash extractor
        for sentence in ["I have a headache", "what is in the room", "where are my cables"]:
            reply = self.handle(sentence)
            self.assertNotIn("Got it -", reply)

    # -- ghost mode --

    def test_ghost_mode_toggle_and_blocks_writes(self):
        reply = self.handle("ghost mode")
        self.assertIn("Ghost mode is on", reply)
        self.assertTrue(ghost.is_active(self.conn))

        reply = self.handle("add scooter")
        self.assertIn("Ghost mode is on", reply)
        self.assertIsNone(memory.find_object(self.conn, "scooter"))

        reply = self.handle("ghost mode")
        self.assertIn("Ghost mode is off", reply)
        self.assertFalse(ghost.is_active(self.conn))

    def test_ghost_state_persists_across_connections(self):
        self.handle("ghost mode")
        self.conn.close()
        conn2 = memory.get_connection(self.tmp.name)
        self.assertTrue(ghost.is_active(conn2))
        conn2.close()

    # -- fallback / offline behavior --

    def test_unrecognized_command_fails_cleanly_without_sdk(self):
        reply = self.handle("why is the sky blue")
        self.assertIn("anthropic", reply.lower())

    def test_empty_input(self):
        self.assertEqual(self.handle(""), "I didn't catch that.")

    def test_quit(self):
        self.assertEqual(self.handle("quit"), "Bye.")


if __name__ == "__main__":
    unittest.main()
