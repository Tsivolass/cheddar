from datetime import datetime

import pytest

from cheddar import inventory, text

NOW = datetime(2026, 8, 30, 20, 30).timestamp()  # a Sunday evening


@pytest.mark.parametrize("then, expected", [
    (NOW - 10, "just now"),
    (NOW - 60, "a minute ago"),
    (NOW - 12 * 60, "12 minutes ago"),
    (NOW - 3599, "59 minutes ago"),
    (NOW - 65 * 60, "an hour ago"),
    (NOW - 5 * 3600, "5 hours ago"),
    (NOW + 30, "just now"),
    (datetime(2026, 8, 29, 20, 17).timestamp(), "yesterday at 8:17 PM"),
    (datetime(2026, 8, 28, 3, 56).timestamp(), "Friday at 3:56 AM"),
    (datetime(2026, 7, 27, 17, 56).timestamp(), "on Jul 27 at 5:56 PM"),
    (datetime(2025, 7, 27, 12, 5).timestamp(), "on Jul 27, 2025 at 12:05 PM"),
])
def test_humanize(then, expected):
    assert text.humanize(then, NOW) == expected


def test_just_after_midnight_is_hours_not_yesterday():
    now = datetime(2026, 8, 30, 0, 30).timestamp()
    assert text.humanize(now - 2 * 3600, now) == "2 hours ago"


@pytest.mark.parametrize("query, stored", [
    ("phone", "cell phone"), ("mug", "coffee mug"), ("my black mug", "mug"), ("keys", "key"),
    ("earbuds", "earphones"), ("tv", "screen"), ("charger", "power adapter"), ("sofa", "couch"),
    ("my black phone", "cell phone"), ("boxes", "box"), ("remote control", "remote"),
    ("HDMI cables", "hdmi cable"), ("h.d.m.i. cable", "hdmi cable"),
])
def test_strong_matches(query, stored):
    assert text.match_strength(query, stored) == text.STRONG


@pytest.mark.parametrize("query, stored", [
    ("key", "keyboard"), ("cup", "cupboard"), ("unicorn", "cell phone"), ("pen", "open shelf"),
    ("phone charger", "cell phone"), ("phone", "phone charger"), ("hdmi cable", "display port cable"),
    ("usb cable", "usb stick"), ("cable", "cable box"), ("watch", "wash bag"),
])
def test_never_confident_about_a_different_thing(query, stored):
    assert text.match_strength(query, stored) != text.STRONG


def test_best_match_prefers_exact_then_shortest():
    assert text.best_match("cable", ["hdmi cable", "cable"])[0] == "cable"
    assert text.best_match("phone", ["work cell phone", "cell phone"])[0] == "cell phone"
    assert text.best_match("unicorn", ["cell phone"]) == (None, text.NONE)


def test_plurals():
    assert text.pluralize(1, "sighting") == "1 sighting"
    assert text.pluralize(3, "hdmi cable") == "3 hdmi cables"
    assert text.pluralize(2, "box") == "2 boxes"
    assert text.pluralize(2, "battery") == "2 batteries"
    assert text.is_plural("keys") and not text.is_plural("glass") and not text.is_plural("bus")


INVENTORY = [
    ("in the bed drawer I have 3 HDMI cables, 2 display ports, and a green and grey Kingston USB stick with 64 gigabytes",
     "bed drawer", [("hdmi cable", 3, ""), ("display port", 2, ""), ("kingston usb stick", 1, "green and grey 64gb")]),
    ("in the bed drawer I have three H. D. M. I cables, two display port cables and a USB stick",
     "bed drawer", [("hdmi cable", 3, ""), ("display port cable", 2, ""), ("usb stick", 1, "")]),
    ("I keep my chargers in the closet", "closet", [("charger", 1, "")]),
    ("in my toolbox I have a hammer and pliers", "toolbox", [("hammer", 1, ""), ("pliers", 1, "")]),
    ("in the garage I've got two ladders", "garage", [("ladder", 2, "")]),
    ("I put a couple of spare batteries in the kitchen drawer", "kitchen drawer", [("spare battery", 2, "")]),
    ("there are 4 screwdrivers in the red box", "red box", [("screwdriver", 4, "")]),
    ("I left my passport under the mattress", "under the mattress", [("passport", 1, "")]),
]


@pytest.mark.parametrize("sentence, place, items", INVENTORY)
def test_inventory_understood(sentence, place, items):
    found = inventory.parse(sentence)
    assert found and found[0] == place
    assert inventory.parse_items(found[1]) == items


@pytest.mark.parametrize("sentence", [
    "where are my cables", "do I have any hdmi cables", "how many hdmi cables do I have", "I have a headache",
    "I have to go out later", "what is in the room", "what's in the bed drawer", "where can I find my hdmi cable",
    "I have a meeting in the morning", "I have a pain in my back", "I have to put the bins in the garage",
    "do I have batteries in the kitchen drawer", "is there a pen in the drawer", "I have an idea",
    "what do I have in the bed drawer?",
])
def test_not_inventory(sentence):
    assert inventory.parse(sentence) is None
