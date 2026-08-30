"""
Tests for stash.py: trigger detection (the conservative dual-phrase
rule) and retrieval (match on any distinguishing word).

Run with: python3 -m unittest discover -s tests -v
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import memory
import stash


class TriggerTests(unittest.TestCase):
    POSITIVE = [
        "hey cheddar, in the bed drawer I have 3 HDMI cables, 2 display ports, "
        "and a green and grey Kingston USB stick with 64 gigabytes",
        "in the bed drawer I have 3 hdmi cables",
        "I keep my chargers in the closet",
        "in my toolbox I have a hammer and pliers",
        "in the garage I've got two ladders",
        "in the kitchen drawer I keep spare batteries",
    ]

    NEGATIVE = [
        "where are my cables",
        "do I have any hdmi cables",
        "how many hdmi cables do I have",
        "I have a headache",
        "I have to go out later",
        "what is in the room",
        "what's in the bed drawer",
        "where can I find my hdmi cable",
    ]

    def test_positive_triggers(self):
        for sentence in self.POSITIVE:
            with self.subTest(sentence=sentence):
                self.assertTrue(stash.is_stash_trigger(sentence), sentence)

    def test_negative_does_not_trigger(self):
        for sentence in self.NEGATIVE:
            with self.subTest(sentence=sentence):
                self.assertFalse(stash.is_stash_trigger(sentence), sentence)


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.conn = memory.get_connection(self.tmp.name)
        stash.add_items(
            self.conn,
            "bed drawer",
            [
                {"name": "hdmi cable", "quantity": 3, "description": ""},
                {"name": "display port cable", "quantity": 2, "description": ""},
                {
                    "name": "usb stick",
                    "quantity": 1,
                    "description": "green and grey kingston 64gb",
                },
            ],
        )

    def tearDown(self):
        self.conn.close()
        os.unlink(self.tmp.name)

    def test_match_by_name(self):
        row, score = stash.find_item(self.conn, "kingston stick")
        self.assertEqual(row["name"], "usb stick")
        self.assertGreaterEqual(score, 0.5)

    def test_match_by_capacity(self):
        row, score = stash.find_item(self.conn, "a 64gb stick")
        self.assertEqual(row["name"], "usb stick")

    def test_match_by_colour(self):
        row, score = stash.find_item(self.conn, "the green usb")
        self.assertEqual(row["name"], "usb stick")

    def test_weak_match_reported_honestly(self):
        # ethernet cable is not stocked; the only overlap with anything
        # stored is the generic word "cable" -> must stay a weak match,
        # never a confident "you have ethernet cable" answer.
        row, score = stash.find_item(self.conn, "ethernet cable")
        self.assertLess(score, 0.5)

    def test_decrement_updates_quantity(self):
        row, name, remaining = stash.decrement_item(self.conn, "hdmi cables", 2)
        self.assertEqual(name, "hdmi cable")
        self.assertEqual(remaining, 1)

    def test_decrement_to_zero_deletes_row(self):
        row, name, remaining = stash.decrement_item(self.conn, "hdmi cables", 3)
        self.assertEqual(remaining, 0)
        left = self.conn.execute(
            "SELECT * FROM stash_items WHERE name = 'hdmi cable'"
        ).fetchall()
        self.assertEqual(left, [])

    def test_stash_contents_lists_items(self):
        name, items = stash.stash_contents(self.conn, "bed drawer")
        self.assertEqual(name, "bed drawer")
        self.assertEqual(len(items), 3)

    def test_list_stashes(self):
        self.assertEqual(stash.list_stashes(self.conn), ["bed drawer"])

    def test_add_items_merges_duplicates_in_same_stash(self):
        stash.add_items(
            self.conn, "bed drawer", [{"name": "hdmi cable", "quantity": 1, "description": ""}]
        )
        row, score = stash.find_item(self.conn, "hdmi cable")
        self.assertEqual(row["quantity"], 4)


if __name__ == "__main__":
    unittest.main()
