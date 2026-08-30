"""
Tests for memory.py: fuzzy matching, timestamps, object CRUD, events.

Run with: python3 -m unittest discover -s tests -v
"""

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import memory


class FuzzyMatchTests(unittest.TestCase):
    def test_exact_match(self):
        self.assertEqual(memory.fuzzy_match("mug", ["mug", "coffee mug"]), "mug")

    def test_substring_finds_yolo_class_name(self):
        # the exact bug from the spec: "remove phone" must find "cell phone"
        self.assertEqual(memory.fuzzy_match("phone", ["cell phone", "laptop"]), "cell phone")

    def test_substring_reverse_direction(self):
        self.assertEqual(memory.fuzzy_match("cell phone", ["phone"]), "phone")

    def test_shared_word(self):
        self.assertEqual(memory.fuzzy_match("my mug", ["coffee mug"]), "coffee mug")

    def test_prefers_shortest_on_tie(self):
        match = memory.fuzzy_match("cable", ["hdmi cable", "cable"])
        self.assertEqual(match, "cable")

    def test_no_plausible_match_returns_none(self):
        self.assertIsNone(memory.fuzzy_match("unicorn", ["cell phone", "coffee mug"]))

    def test_empty_candidates(self):
        self.assertIsNone(memory.fuzzy_match("mug", []))


class HumanizeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 8, 30, 20, 30, 0)  # a Sunday

    def _iso(self, **delta):
        return (self.now - timedelta(**delta)).isoformat(timespec="seconds")

    def test_just_now(self):
        self.assertEqual(memory.humanize(self._iso(seconds=10), now=self.now), "just now")

    def test_a_minute_ago(self):
        self.assertEqual(memory.humanize(self._iso(seconds=60), now=self.now), "a minute ago")

    def test_n_minutes_ago(self):
        self.assertEqual(memory.humanize(self._iso(minutes=12), now=self.now), "12 minutes ago")

    def test_an_hour_ago(self):
        self.assertEqual(memory.humanize(self._iso(minutes=75), now=self.now), "an hour ago")

    def test_n_hours_ago(self):
        self.assertEqual(memory.humanize(self._iso(hours=5), now=self.now), "5 hours ago")

    def test_yesterday(self):
        ts = self.now - timedelta(days=1)
        ts = ts.replace(hour=20, minute=17)
        result = memory.humanize(ts.isoformat(timespec="seconds"), now=self.now)
        self.assertEqual(result, "yesterday at 8:17 PM")

    def test_weekday(self):
        ts = self.now - timedelta(days=3)
        result = memory.humanize(ts.isoformat(timespec="seconds"), now=self.now)
        self.assertEqual(result, f"{ts.strftime('%A')} at {memory._clock(ts)}")

    def test_older_date(self):
        ts = self.now - timedelta(days=34)
        result = memory.humanize(ts.isoformat(timespec="seconds"), now=self.now)
        self.assertTrue(result.startswith("on "))
        self.assertIn(f"{ts.strftime('%b')} {ts.day}", result)

    def test_no_leading_zero_on_clock(self):
        self.assertEqual(memory._clock(datetime(2026, 1, 1, 3, 56)), "3:56 AM")
        self.assertEqual(memory._clock(datetime(2026, 1, 1, 20, 17)), "8:17 PM")


class ObjectMemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.conn = memory.get_connection(self.tmp.name)

    def tearDown(self):
        self.conn.close()
        os.unlink(self.tmp.name)

    def test_add_and_find(self):
        memory.add_object(self.conn, "cell phone")
        row = memory.find_object(self.conn, "phone")
        self.assertIsNotNone(row)
        self.assertEqual(row["name"], "cell phone")
        self.assertEqual(row["confidence"], "remembered")

    def test_record_observation_is_observed(self):
        memory.record_observation(self.conn, "coffee mug")
        row = memory.find_object(self.conn, "mug")
        self.assertEqual(row["confidence"], "observed")

    def test_remove_fuzzy(self):
        memory.add_object(self.conn, "cell phone")
        removed = memory.remove_object(self.conn, "phone")
        self.assertEqual(removed["name"], "cell phone")
        self.assertIsNone(memory.find_object(self.conn, "phone"))

    def test_remove_nonexistent_returns_none(self):
        self.assertIsNone(memory.remove_object(self.conn, "unicorn"))

    def test_events_logged(self):
        memory.add_object(self.conn, "backpack")
        memory.remove_object(self.conn, "backpack")
        events = memory.events_for_object(self.conn, "backpack")
        types = [e["event_type"] for e in events]
        self.assertIn("added", types)
        self.assertIn("removed", types)

    def test_stale_objects(self):
        memory.add_object(self.conn, "soldering iron")
        # backdate it
        old = (datetime.now() - timedelta(days=20)).isoformat(timespec="seconds")
        self.conn.execute(
            "UPDATE objects SET last_seen_at = ? WHERE name = ?", (old, "soldering iron")
        )
        self.conn.commit()
        stale = memory.stale_objects(self.conn, days=14)
        self.assertEqual(len(stale), 1)
        self.assertEqual(stale[0]["name"], "soldering iron")

    def test_pluralize(self):
        self.assertEqual(memory.pluralize(1, "sighting"), "1 sighting")
        self.assertEqual(memory.pluralize(3, "sighting"), "3 sightings")
        self.assertEqual(memory.pluralize(1, "box", "boxes"), "1 box")
        self.assertEqual(memory.pluralize(2, "box", "boxes"), "2 boxes")


if __name__ == "__main__":
    unittest.main()
