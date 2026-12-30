"""The home, day by day: cooking along, whose turn it is, the sleep log and what the things at home take."""

import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from conftest import voice
from test_api import ok
from test_brain import brain, message, words  # noqa: F401  (brain is a fixture)
from test_records import web  # noqa: F401

from cheddar import CheddarError, cooking, recipe, tools
from cheddar.commands import Assistant, normalise
from cheddar.recipe import amount, find_time, from_page, from_words, metric, scale_line, scale_step
from cheddar.routines import Routines
from cheddar.weather import Weather

DAY = 86400
SOUP = {"name": "Lentil soup", "serves": 4, "source": "",
        "ingredients": ["200 g red lentils", "1 onion", "1 1/2 litres water", "2 tbsp olive oil", "1 cup flour", "salt to taste"],
        "steps": ["Chop the onion and fry it in the oil for 5 minutes.", "Add the lentils and the water and simmer 20-25 minutes.", "Season and serve."]}


class House(SimpleNamespace):
    """One camera in a room, with whoever the test puts in it."""

    def __init__(self, room="Kitchen"):
        frame = np.zeros((100, 100, 3), np.uint8)
        self.cam = SimpleNamespace(name=room, room=room, dark=False, people=[], shared=SimpleNamespace(people=0), current=lambda: frame)
        super().__init__(watchers=[self.cam], working=[self.cam], rooms=[])

    def in_front_of(self):
        return self.cam

    def camera(self, name):
        return self.cam if name == self.cam.name else None


def at(day, hour=12, minute=0):
    return datetime(2026, 12, day, hour, minute).timestamp()


@pytest.fixture
def home(store):
    a = Assistant(store)
    a.said, a.alerts, a.shown, a.bad = [], [], [], {"quiet": False, "playing": False}
    k = tools.Kit(lambda w, quiet=False: a.said.append(w), lambda w, page="": a.alerts.append(w), lambda: None, a.shown.append, a.said.append,
                  lambda: a.bad["quiet"], lambda: a.bad["playing"])
    a.routines = Routines(a, Weather(store))
    cooking.add(a, k)
    a.now = [at(10)]
    for part in (a.tools.cook, a.tools.chores, a.tools.sleep, a.tools.spares, a.routines):
        part.clock = lambda: a.now[0]
    return a


def say(a, words, who=None):
    return a.handle(words, who).text


def cook(a):
    a.tools.cook.keep(dict(SOUP))
    assert say(a, "let's cook the lentil soup") == "Lentil soup, for 4. 3 steps. Say what do I need, or next."


def timers(a):
    return [(r["name"], round(r["when"]["at"] - a.now[0])) for r in a.routines.rows() if r["sort"] == "timer"]


# -- recipes ------------------------------------------------------------------------------------------------------------------------


def test_times_in_a_step():
    for step, seconds, said in [("Simmer 20 minutes.", 1200, "20 minutes"), ("Bake for 20-25 minutes", 1200, "20 minutes"), ("Σιγοβράζουμε 20-25 λεπτά.", 1200, "20 minutes"),
                                ("Leave it for half an hour.", 1800, "30 minutes"), ("Roast 1 hour 30 minutes", 5400, "1 hour and 30 minutes"), ("Cook an hour and a half", 5400, "1 hour and 30 minutes"),
                                ("Boil for 1.5 hours", 5400, "1 hour and 30 minutes"), ("Για μισή ώρα στον φούρνο", 1800, "30 minutes"), ("Whisk for 30 seconds", 30, "30 seconds"),
                                ("Fry 3 minutes per side", 180, "3 minutes"), ("Ψήνουμε 1 ώρα και 15 λεπτά", 4500, "1 hour and 15 minutes")]:
        assert find_time(step) == (seconds, said), step
    for step in ("Add 200 g of flour.", "Heat the oven to 180°C.", "Cut into 2 cm pieces and add 3 eggs.", "Leave overnight."):
        assert find_time(step) is None, step


def test_scaling():
    assert [scale_line(line, 1.5) for line in SOUP["ingredients"]] == ["300 g red lentils", "1 1/2 onion", "2.25 litres water", "3 tbsp olive oil", "1 1/2 cups flour", "salt to taste"]
    assert scale_line("1 egg", 1.5) == "1 1/2 egg" and scale_line("3 eggs", 1.5) == "4 1/2 eggs" and scale_line("½ tsp salt", 3) == "1 1/2 tsp salt"
    assert scale_line("1½ cups milk", 2) == "3 cups milk" and scale_line("2 cups sugar", 0.5) == "1 cup sugar" and scale_line("1 cup rice", 1 / 3) == "1/3 cup rice"
    assert scale_line("2-3 cloves garlic", 2) == "4-6 cloves garlic" and scale_line("250g flour", 1.5) == "380 g flour" and scale_line("a pinch of salt", 4) == "a pinch of salt"
    assert scale_line("200 g flour", 1) == "200 g flour"
    assert scale_step("Add 200 ml of milk and bake 20 minutes at 180°C.", 2) == "Add 400 ml of milk and bake 20 minutes at 180°C."
    assert amount(333.33, "g") == "330" and amount(0.01, "") == "1/4"


def test_cups_and_fahrenheit():
    for given, meant in [("1 cup flour", "125 g flour"), ("2 cups sugar", "400 g sugar"), ("1 cup butter", "225 g butter"), ("1 cup milk", "240 ml milk"), ("1/2 cup water", "120 ml water"),
                         ("8 oz pasta", "225 g pasta"), ("1 lb beef", "450 g beef"), ("2 sticks butter", "225 g butter"), ("8 fl oz cream", "235 ml cream"),
                         ("Heat the oven to 350°F.", "Heat the oven to 175°C."), ("400 degrees F", "205°C"), ("425F", "220°C"),
                         ("1 cup chopped parsley", "1 cup chopped parsley"), ("2 sticks celery", "2 sticks celery"), ("1 cup of chicken stock", "240 ml of chicken stock")]:
        assert metric(given) == meant, given


PAGE = {"@context": "https://schema.org", "@graph": [{"@type": "WebPage"}, {"@type": ["Recipe"], "name": "Φακές &amp; κρεμμύδι", "recipeYield": ["4", "4 μερίδες"],
        "recipeIngredient": ["500 γρ. φακές", "1 κρεμμύδι"], "recipeInstructions": [{"@type": "HowToSection", "itemListElement": [{"@type": "HowToStep", "text": "<p>Βράζουμε 20-25 λεπτά.</p>"}]},
                                                                                   {"@type": "HowToStep", "text": "Σερβίρουμε."}]}]}


def test_a_recipe_in_a_page():
    got = from_page(f'<html><script type="application/ld+json">{json.dumps(PAGE)}</script></html>', "https://x.gr/a")
    assert got == {"name": "Φακές & κρεμμύδι", "serves": 4, "ingredients": ["500 γρ. φακές", "1 κρεμμύδι"], "steps": ["Βράζουμε 20-25 λεπτά.", "Σερβίρουμε."], "source": "https://x.gr/a"}
    assert from_page('<script type="application/ld+json">{broken</script>') is None
    plain = {"@type": "Recipe", "name": "Toast", "recipeInstructions": "Toast the bread.\nButter it."}
    assert from_page(f"<script type='application/ld+json'>{json.dumps(plain)}</script>")["steps"] == ["Toast the bread.", "Butter it."]


def test_a_pasted_recipe_needs_no_claude():
    got = from_words("Tomato salad\nServes 2\nIngredients:\n- 2 tomatoes\n- 1 tbsp oil\nMethod\n1. Slice them.\n2) Pour the oil.")
    assert (got["name"], got["serves"], got["ingredients"], got["steps"]) == ("Tomato salad", 2, ["2 tomatoes", "1 tbsp oil"], ["Slice them.", "Pour the oil."])
    greek = from_words("Σαλάτα\nΥλικά\n2 ντομάτες\nΕκτέλεση\nΚόβουμε.")
    assert greek["ingredients"] == ["2 ντομάτες"] and greek["steps"] == ["Κόβουμε."]
    assert from_words("just some words about food") is None


def test_only_web_pages_are_fetched():
    for bad in ("file:///etc/passwd", "http://192.168.1.1/", "http://localhost/x", "http://router.local/", "cheddar"):
        with pytest.raises(CheddarError, match="isn't a link"):
            recipe.fetch(bad, opened=lambda *a: pytest.fail("fetched"))


def test_from_an_address(store, brain):  # noqa: F811
    import io
    page = f'<script type="application/ld+json">{json.dumps(PAGE)}</script>'
    got = recipe.from_link(store, None, "https://example.gr/fakes", opened=lambda request, timeout: io.BytesIO(page.encode()))
    assert got["serves"] == 4
    answer = {"found": True, "name": "Soup", "serves": 2, "ingredients": ["1 onion"], "steps": ["Boil."]}
    claude = brain(message(words(json.dumps(answer))))
    got = recipe.from_link(store, claude, "https://example.gr/soup", opened=lambda request, timeout: io.BytesIO(b"<p>Chop an onion and boil it, </p></p> </html>"))
    assert got["steps"] == ["Boil."] and got["source"] == "https://example.gr/soup"
    with pytest.raises(CheddarError, match="Claude key"):
        recipe.from_link(store, None, "https://example.gr/soup", opened=lambda request, timeout: io.BytesIO(b"<p>Just words</p>"))


# -- cooking along --------------------------------------------------------------------------------------------------------------------


def test_step_by_step(home):
    cook(home)
    assert say(home, "what do I need") == "200 g red lentils, 1 onion, 1 1/2 litres water, 2 tbsp olive oil, 1 cup flour and salt to taste."
    assert say(home, "next step") == "Step 1. Chop the onion and fry it in the oil for 5 minutes. Shall I time 5 minutes?"
    assert say(home, "yes") == "5 minutes, onion. Starting now." and timers(home) == [("onion", 300)]
    assert say(home, "next") == "Step 2. Add the lentils and the water and simmer 20-25 minutes. Shall I time 20 minutes?"
    assert say(home, "set the timer") == "20 minutes, lentils. Starting now." and timers(home)[-1] == ("lentils", 1200)
    assert say(home, "set the timer") == "20 minutes, lentils 2. Starting now."
    assert say(home, "repeat that") == "Step 2. Add the lentils and the water and simmer 20-25 minutes."
    assert say(home, "what's left") == "1 step after this one."
    assert say(home, "how much flour") == "1 cup flour."
    assert say(home, "go back").startswith("Step 1.")
    assert say(home, "step 3") == "Last step. Season and serve."
    assert say(home, "set the timer").startswith("This step has no time")
    assert say(home, "next") == "That was the last step. Enjoy."
    assert home.tools.cook.state is None and home.route_of("next step") == "_next_step" and home.tools.cook.within(1) is False


def test_go_on_means_the_next_step_and_not_yes_to_the_timer(home):
    cook(home)
    say(home, "next")
    assert say(home, "go on").startswith("Step 2.") and not timers(home)


def test_scale_and_convert(home):
    cook(home)
    assert say(home, "for six people") == "Okay, the amounts are for 6 now."
    assert say(home, "how much lentils") == "300 g red lentils."
    assert say(home, "use grams") == "Okay, grams and Celsius."
    assert say(home, "how much flour") == "190 g flour."
    assert say(home, "use cups again") == "Okay, as the recipe says."
    assert say(home, "how much flour") == "1 1/2 cups flour."
    assert say(home, "how many grams is a cup of sugar") == "200 g."
    assert say(home, "what is 350 fahrenheit in celsius") == "175 degrees."
    assert "don't know how much a cup of parsley" in say(home, "how many grams is a cup of parsley")


def test_always_in_grams_survives_a_restart(home, store):
    cook(home)
    say(home, "always use grams")
    say(home, "next")
    again = Assistant(store)
    cooking.add(again, tools.Kit(*[lambda *a, **k: None] * 7))
    again.tools.cook.clock = lambda: home.now[0]
    assert say(again, "how much flour") == "125 g flour." and say(again, "what step are we on").startswith("Step 1.")


def test_the_short_words_are_only_about_cooking_while_cooking(home):
    short = ("how much flour", "what's left", "set the timer", "repeat that", "go back", "next", "for six people", "stop cooking", "show me the recipe", "use grams")

    def mine(said):
        home._said = said
        return [f(home, None, **m.groupdict()) for p, f in cooking.EARLY if (m := p.fullmatch(normalise(said))) and f.__module__ == "cheddar.cooking"]
    for said in short:
        assert not any(mine(said)), said
    cook(home)
    home.now[0] += 3600
    assert not any(mine("what")), "after an hour 'what' is not about the recipe"
    home.now[0] += 3 * 3600
    for said in ("next", "how much flour", "set the timer"):
        assert not any(mine(said)), said


def test_the_guide_keeps_its_words(home):
    cook(home)
    home.tools.guide = SimpleNamespace(active=True, row={"used": home.now[0] + 5})
    assert cooking._next_step(home, None) is None
    home.tools.guide.row["used"] = home.now[0] - 5
    assert cooking._next_step(home, None).text.startswith("Step 1.")


def test_greek_recipe_is_read_in_greek(home):
    home.tools.cook.keep(dict(SOUP, name="Φακές", steps=["Σιγοβράζουμε 20 λεπτά."], ingredients=["500 γρ. φακές"]))
    say(home, "cook the φακές with me")
    assert say(home, "next") == "Βήμα 1. Σιγοβράζουμε 20 λεπτά. Να χρονομετρήσω 20 λεπτά;"
    assert say(home, "yes") == "20 minutes, φακές. Starting now."


def test_claude_writes_one_from_the_kitchen(home, brain, store):  # noqa: F811
    store.set_state("fridge", {"items": [{"name": "carrots"}], "at": 0})
    made = {"found": True, "name": "Lentils and carrots", "serves": 2, "ingredients": ["1 cup lentils"], "steps": ["Simmer 30 minutes."]}
    home.brain = claude = brain(message(words(json.dumps(made))))
    assert say(home, "make me something with lentils").startswith("Lentils and carrots, for 2.")
    sent = claude.server.requests[-1]["messages"][0]["content"][-1]["text"]
    assert "carrots" in sent and "lentils" in sent and home.tools.cook.row["name"] == "Lentils and carrots"
    assert say(home, "what recipes do you have") == "Lentils and carrots."
    assert say(home, "delete the lentils and carrots recipe") == "Deleted." and home.tools.cook.state is None


def test_no_key_and_ghost(home, store):
    assert "Claude key" in say(home, "make me something with lentils")
    assert say(home, "cook with me").startswith("I have no recipes yet.")
    cook(home)
    store.ghost = True
    assert say(home, "next").startswith("Step 1.")          # reading a saved one keeps nothing
    assert "Ghost mode" in say(home, "make me something with lentils")


def test_a_stranger_can_cook_but_not_spend_or_delete(home, store, brain):  # noqa: F811
    home.brain = claude = brain()
    cook(home)
    store.enroll("tsiv", "bypass", [1.0, 0.0])
    stranger = voice("", "")
    assert say(home, "next", stranger).startswith("Step 1.")
    for said in ("make me something with lentils", "delete the lentil soup recipe", "always use grams"):
        assert "recognise your voice" in say(home, said, stranger), said
    assert not claude.server.requests


def test_the_stove(home):
    house = House()
    home.tools.cook.house = house
    cook(home)
    say(home, "next")
    home.tools.cook.tick()
    home.now[0] += 700
    house.cam.people = [(0, 0, 1, 1)]
    home.tools.cook.tick()
    house.cam.people = []
    home.tools.cook.tick()
    home.now[0] += 599
    home.tools.cook.tick()
    assert not home.said
    home.now[0] += 1
    home.tools.cook.tick()
    home.tools.cook.tick()
    home.now[0] += 2000
    home.tools.cook.tick()
    assert home.said == home.alerts == ["The stove may still be on."]


@pytest.mark.parametrize("why", ["a timer", "no kitchen camera", "dark", "no heat", "not started", "ghost"])
def test_the_stove_stays_quiet(home, store, why):
    house = House("Bedroom" if why == "no kitchen camera" else "Kitchen")
    home.tools.cook.house = house
    cook(home)
    if why == "no heat":
        home.tools.cook.keep(dict(SOUP, name="Salad", steps=["Slice the tomatoes."]))
        say(home, "let's cook the salad")
    if why != "not started":
        say(home, "next")
    if why == "a timer":
        say(home, "yes")
    house.cam.dark = why == "dark"
    if why == "ghost":
        store.ghost = True
    for _ in range(3):
        home.tools.cook.tick()
        home.now[0] += 700
    assert not home.said


def test_watching_the_pan(home):
    asked = []
    home.tools.lookout = SimpleNamespace(begin=lambda name, until, how, place=None: asked.append((name, until, how, place)) or "I'll tell you. Don't rely on me alone for the stove.")
    home.house = House()
    assert "rely" in say(home, "watch the pan")
    cook(home)
    say(home, "tell me when it boils")
    say(home, "let me know when the pot boils")
    assert asked == [("the pan", "the water boils", "claude", "Kitchen"), ("the pot", "the water boils", "claude", "Kitchen"), ("the pot", "the water boils", "claude", "Kitchen")]


# -- whose turn -----------------------------------------------------------------------------------------------------------------------


def test_fair_turns(home, store):
    store.set_state("owner", "tsiv")
    assert say(home, "dishes are for Tsiv and Maria") == "Okay, dishes: Tsiv and Maria."
    assert say(home, "whose turn is it to do the dishes") == "It's Tsiv's turn."
    home.now[0] += 100
    assert say(home, "I did the dishes") == "Noted."
    assert say(home, "whose turn is it to do the dishes") == "It's Maria's turn."
    assert say(home, "who did the dishes").startswith("Tsiv, ")
    home.now[0] += DAY
    assert say(home, "Maria did the dishes") == "Noted."
    assert say(home, "no, that was Tsiv") == "Changed."
    assert say(home, "who does the most") == "Only Tsiv so far."
    assert say(home, "whose turn is it to do the dishes") == "It's Maria's turn."
    assert say(home, "skip Maria today") == "Okay, not today."
    assert say(home, "whose turn is it to do the dishes") == "It's Tsiv's turn."


def test_heavier_jobs_count_more(home):
    say(home, "add a chore called bathroom for Tsiv and Maria")
    say(home, "cleaning the bathroom counts triple")
    say(home, "dishes are for Tsiv and Maria")
    assert say(home, "Tsiv cleaned the bathroom") == "Noted."
    for _ in range(2):
        say(home, "Maria did the dishes")
        assert say(home, "whose turn is it to do the dishes") == "It's Maria's turn."
    say(home, "Maria did the dishes")
    say(home, "Maria did the dishes")
    assert say(home, "who does the most") == "Maria does the most, 4 points. Then Tsiv 3."


def test_who_joins_late_has_nothing_to_catch_up_on(home):
    say(home, "dishes are for Tsiv and Maria")
    for day in range(10, 20):
        home.now[0] = at(day)
        say(home, f"{('Tsiv', 'Maria')[day % 2]} did the dishes")
    home.now[0] = at(20)
    say(home, "dishes are for Tsiv, Maria and Fame")
    turns = []
    for day in range(20, 29):
        home.now[0] = at(day)
        turns.append(home.tools.chores.turn(home.tools.chores.find("dishes")))
        say(home, f"{turns[-1]} did the dishes")
    assert {name: turns.count(name) for name in ("Tsiv", "Maria", "Fame")} == {"Tsiv": 3, "Maria": 3, "Fame": 3}


def test_days_away_count_against_nobody(home):
    say(home, "dishes are for Tsiv and Maria")
    say(home, "add a chore called bathroom for Tsiv and Maria")
    chores = home.tools.chores
    say(home, "Maria is away until the 20th of December")
    for _ in range(8):
        say(home, "Tsiv did the dishes")
        home.now[0] += DAY
    assert chores.turn(chores.find("dishes")) == "Tsiv", "Maria is away"
    home.now[0] = at(22)
    scores = chores.scores(["Tsiv", "Maria"])
    assert scores["Maria"] > 0.6 * scores["Tsiv"], scores
    


def test_how_often_and_the_evening_reminder(home):
    say(home, "dishes are for Tsiv and Maria")
    assert say(home, "we do the dishes every day") == "Okay."
    assert say(home, "remind us about the chores") == "Okay, I'll say in the evening whose turn it is."
    home.now[0] = at(10, 12)
    home.tools.chores.tick()
    home.now[0] = at(10, 19)
    home.bad["playing"] = True
    home.tools.chores.tick()
    home.bad["playing"] = False
    home.tools.chores.tick()
    home.tools.chores.tick()
    assert home.said == ["Today it's Tsiv for the dishes."]


def test_sentences_that_are_no_chore(home):
    say(home, "dishes are for Tsiv and Maria")
    for said in ("I did my best", "I did the homework", "he did the dishes", "the cat did it", "that was great", "this present is for Maria", "dinner is for Fame",
                 "the meeting is every week", "I did it", "skip Friday today", "I'm away for a second", "Peter is back", "the sheets are for the guest bed"):
        before = len(home.tools.chores.done.rows()), len(home.tools.chores.rows())
        for pattern, function in cooking.EARLY:
            match = pattern.fullmatch(normalise(said))
            if match and function.__module__ == "cheddar.cooking":
                home._said = said
                assert function(home, None, **match.groupdict()) is None, (said, function.__name__)
        assert (len(home.tools.chores.done.rows()), len(home.tools.chores.rows())) == before, said


def test_a_strangers_voice(home, store):
    say(home, "dishes are for Tsiv and Maria")
    store.enroll("tsiv", "bypass", [1.0, 0.0])
    assert "recognise your voice" in say(home, "Maria did the dishes", voice("", ""))
    assert say(home, "I did the dishes", voice("maria", "trusted")) == "Noted."
    assert home.tools.chores.done.rows()[0]["who"] == "Maria"


def test_ghost_keeps_no_chores(home, store):
    say(home, "dishes are for Tsiv and Maria")
    store.ghost = True
    for said in ("Tsiv did the dishes", "Maria is away until Sunday", "skip Maria today"):
        assert "Ghost mode" in say(home, said), said
    assert not home.tools.chores.done.rows() and not home.tools.chores.spans


# -- the sleep log ----------------------------------------------------------------------------------------------------------------------


def test_off_until_switched_on(home):
    assert say(home, "how did I sleep") == "I'm not keeping a sleep log. Shall I start?"
    say(home, "good night")
    assert not home.tools.sleep.shelf.rows()
    assert say(home, "how did I sleep") and say(home, "yes").startswith("Okay")
    assert home.tools.sleep.on


def test_what_you_say(home):
    say(home, "switch on the sleep log")
    home.now[0] = at(10, 23, 30)
    say(home, "good night")
    home.now[0] = at(11, 8, 0)
    say(home, "I'm up")
    home.now[0] = at(11, 9, 0)
    say(home, "good morning")
    assert say(home, "how did I sleep") == "About 8 and a half hours, from 11:30 PM to 8:00 AM, going by what you told me."
    assert say(home, "how much did I sleep this week") == "About 8 and a half hours a night, over 1 night that I know."


def test_what_the_computer_says(home):
    sleep = home.tools.sleep
    sleep.switch(True)
    idle = [0.0]
    sleep.idle = lambda: idle[0]
    home.now[0] = at(11, 1, 40)
    sleep.tick()
    home.now[0] = at(11, 8, 10)         # it was off or nobody touched it
    idle[0] = 0.0
    sleep.tick()
    assert sleep.last_night() == "About 6 and a half hours, from 1:40 AM to 8:10 AM, going by your computer."


def test_the_computer_and_your_words(home):
    sleep = home.tools.sleep
    sleep.switch(True)
    sleep.went_to_bed(at(10, 23, 0))
    sleep.stretch(at(11, 1, 0), at(11, 8, 0), "computer")          # they didn't go after all
    sleep.got_up(at(11, 8, 30), "you")
    home.now[0] = at(11, 12)
    assert sleep.last_night() == "About 7 hours, from 1:00 AM to 8:00 AM, going by your computer."


def test_a_wake_in_the_night_and_daytime_gaps(home):
    sleep = home.tools.sleep
    sleep.switch(True)
    sleep.stretch(at(10, 9), at(10, 17), "computer")                 # at work
    assert not sleep.nights()
    sleep.stretch(at(10, 23), at(11, 3, 0), "computer")
    sleep.stretch(at(11, 3, 10), at(11, 8), "computer")
    [night] = sleep.nights()
    assert night[1:3] == (at(10, 23), at(11, 8))


def test_the_camera(home, monkeypatch):
    sleep = home.tools.sleep
    house = House("Bedroom")
    sleep.house = house
    sleep.switch(True)
    sleep.store.set_state("sleep camera", True)
    lies = [True]
    monkeypatch.setattr(sleep, "_lies", lambda w, box: lies[0])
    house.cam.people = [(0, 0, 1, 1)]
    home.now[0] = at(10, 23)
    for _ in range(25):
        sleep.tick()
        home.now[0] += 30
    home.now[0] = at(11, 4)
    house.cam.dark = True
    sleep.tick()                        # in the dark nothing is known
    house.cam.dark = False
    house.cam.people = []
    sleep.tick()                        # nor when nobody is seen
    home.now[0] = at(11, 7)
    house.cam.people = [(0, 0, 1, 1)]
    lies[0] = False
    sleep.tick()
    assert not sleep.nights()           # one look could be somebody turning over
    home.now[0] += 301
    sleep.tick()
    [night] = sleep.nights()
    assert night[1:4] == (at(10, 23), at(11, 7), "the camera")


def nights(sleep, n, factor=""):
    for i in range(n):
        day = datetime(2026, 11, 1 + i, 23, 0) if i < 29 else datetime(2026, 12, i - 28, 23, 0)
        short = i % 2 == 0
        sleep.clock = lambda d=day: d.timestamp()
        if factor and short:
            sleep.had(factor)
        sleep.went_to_bed(day.timestamp())
        sleep.got_up((day + timedelta(hours=6 if short else 8)).timestamp(), "you")
    sleep.clock = lambda: at(20)


def test_what_went_with_short_nights(home):
    sleep = home.tools.sleep
    sleep.switch(True)
    nights(sleep, 10, "coffee")
    assert sleep.went_with() == "I need 14 nights for that, and have 10."
    sleep.remove()
    nights(sleep, 16, "coffee")
    assert sleep.went_with() == "Shorter nights went together with coffee late in the day: about 6 hours, against 8 hours."
    sleep.remove()
    nights(sleep, 16)
    assert sleep.went_with() == "Nothing I know of went together with your short nights."
    sleep.clock = lambda: at(1)
    assert sleep.compare() == "About 7 hours on average. Earliest to bed at 11:00 PM, latest at 11:00 PM."


def test_coffee_late_is_noted(home):
    home.tools.sleep.switch(True)
    home.now[0] = at(10, 18)
    assert say(home, "I had a coffee") == "Noted."
    assert home.tools.sleep.shelf.rows()[0] | {"had": ["coffee"]} == home.tools.sleep.shelf.rows()[0]
    home.now[0] = at(10, 9)
    assert cooking._had(home, None, "coffee") is None


def test_sleep_is_private_and_ghost_keeps_nothing(home, store):
    home.tools.sleep.switch(True)
    store.enroll("tsiv", "bypass", [1.0, 0.0])
    store.set_state("owner", "tsiv")
    stranger = voice("", "")
    assert say(home, "how did I sleep", stranger).startswith("I only tell how you slept")
    say(home, "good night", stranger)
    assert not home.tools.sleep.shelf.rows()
    store.ghost = True
    say(home, "good night")
    home.tools.sleep.tick()
    assert not home.tools.sleep.shelf.rows()


# -- spare parts ----------------------------------------------------------------------------------------------------------------------


def test_what_things_take(home, store):
    assert say(home, "the bathroom lamp takes a GU10 bulb") == "Okay."
    assert say(home, "which bulb does the bathroom lamp take") == "GU10 bulb."
    assert say(home, "what does the bathroom lamp take") == "GU10 bulb."
    assert say(home, "do we have a spare") == "I don't know of a spare GU10 bulb."
    store.add_stash_items("hall drawer", [("GU10 bulbs", 2, "")])
    assert say(home, "do we have a spare bulb for the bathroom lamp") == "Yes, 2 in the hall drawer."
    assert say(home, "put it on the shopping list") == "GU10 bulb is on the list."
    assert store.get_state("shopping") == ["GU10 bulb"]
    assert say(home, "I changed the bathroom bulb today") == "Noted."
    home.now[0] += 40 * DAY
    assert say(home, "when did I last change the bathroom bulb") == "On 10 December 2026, 40 days ago."


def test_another_bulb_is_not_a_spare(home, store):
    say(home, "the bathroom lamp takes a GU10 bulb")
    store.add_stash_items("hall drawer", [("E27 bulb", 1, ""), ("HDMI cable", 2, "")])
    assert say(home, "do we have a spare bulb for the bathroom lamp") == "I don't know of a spare GU10 bulb."
    say(home, "the speaker uses a USB cable")
    assert say(home, "do we have a spare cable for the speaker") == "I don't know of a spare USB cable."


def test_a_period_and_the_reminder(home):
    assert say(home, "I changed the vacuum filter today") == "Noted."
    assert say(home, "change the vacuum filter every 3 months") == "Okay, I'll say when it's time."
    spares = home.tools.spares
    spares.tick()
    home.now[0] += 89 * DAY
    spares.tick()
    assert not home.said
    home.now[0] += 2 * DAY
    home.bad["quiet"] = True
    spares.tick()
    home.bad["quiet"] = False
    spares.tick()
    spares.tick()
    assert home.said == ["It's time to change the filter of the vacuum."]
    assert say(home, "I replaced the filter in the vacuum") == "Noted."
    assert not spares.due()


def test_two_filters(home):
    say(home, "the vacuum takes a HEPA filter")
    say(home, "the dryer takes a lint filter")
    assert say(home, "I changed the filter today") == "Which one? dryer and vacuum."


def test_sentences_that_are_no_part(home):
    a = home
    for said in ("my mum takes the bus", "the bathroom takes forever", "I changed my mind", "I changed the channel", "put it on the shopping list", "do we have a spare room",
                 "what does the dog take", "when did I last change", "the plan is changed every week"):
        for pattern, function in cooking.EARLY:
            match = pattern.fullmatch(normalise(said))
            if match and function.__module__ == "cheddar.cooking":
                a._said = said
                assert function(a, None, **match.groupdict()) is None, (said, function.__name__)
    assert not a.tools.spares.rows()


def test_a_label(home, brain):  # noqa: F811
    home.brain = home.tools.spares.brain = brain(message(words('{"part": "CR2032 battery", "sure": true}')))
    house = House("Hall")
    home.house = house
    house.faces = object()
    house.all_faces = lambda frame: []
    assert say(home, "read the label of the car key") == "CR2032 battery."
    assert home.tools.spares.rows()[0]["thing"] == "car key"


def test_forget_everything(home, store):
    cook(home)
    say(home, "the vacuum takes a HEPA filter")
    home.tools.sleep.switch(True)
    say(home, "good night")
    say(home, "dishes are for Tsiv and Maria")
    store.forget_everything()
    cooking.forget(home)
    assert not home.tools.cook.rows() and home.tools.cook.state is None and not home.tools.spares.rows() and not home.tools.chores.rows() and not home.tools.sleep.shelf.rows()


def test_the_thread_stops(home):
    [part] = [p for p in [cooking.Home(home)]]
    part.start()
    part.stop()
    assert not part.thread.is_alive()


def test_the_guide_is_understood(home, store):
    """Every example in docs/cooking.md, without Claude."""
    text = (Path(__file__).parent.parent / "docs" / "cooking.md").read_text(encoding="utf-8")
    said = [s for s in re.findall(r'"([^"]+)"', text) if s not in ("The stove may still be on.", "Shall I time 20 minutes?")]
    assert len(said) > 60
    unknown = [s for s in said if not (home.route_of(s) or home.routines.understand(normalise(s)) or re.match("in the hall drawer", s))]
    assert not unknown


# -- the page -------------------------------------------------------------------------------------------------------------------------


def test_the_page(web):  # noqa: F811
    got = ok(web("GET", "/api/cooking"))
    assert got["session"] is None and got["recipes"] == []
    words = "Toast\nIngredients\n2 slices bread\n1 cup milk\nMethod\nToast it for 3 minutes.\nEat."
    number = ok(web.post("/api/cooking/add", {"words": words}))["id"]
    ok(web.post("/api/cooking/begin", {"id": number}))
    ok(web.post("/api/cooking/step", {"way": "next"}))
    ok(web.post("/api/cooking/tick", {"n": 1, "on": True}))
    ok(web.post("/api/cooking/metric", {"on": True}))
    got = ok(web("GET", "/api/cooking"))["session"]
    assert got["step"] == "Toast it for 3 minutes." and got["time"] == "3 minutes" and got["ingredients"][1] == {"words": "240 ml milk", "ticked": True}
    for path, data, status in [("/api/cooking/begin", {"id": 999}, 404), ("/api/cooking/step", {"way": "up"}, 400), ("/api/cooking/add", {"link": "file:///x"}, 409),
                               ("/api/cooking/add", {"photo": "xx"}, 400), ("/api/cooking/add", {}, 400), ("/api/cooking/add", {"words": "no recipe here"}, 409),
                               ("/api/chores/add", {"name": "x", "every": 9999, "weight": 1}, 400), ("/api/chores/done", {"id": 1, "who": "x"}, 404),
                               ("/api/chores/undo", {}, 409), ("/api/spares/changed", {"id": 5}, 404), ("/api/spares/label", {"photo": ""}, 400), ("/api/cooking/people", {"people": "6"}, 400)]:
        assert web.post(path, data)[0] == status, (path, data)
    ok(web.post("/api/cooking/step", {"way": "stop"}))
    ok(web.post("/api/cooking/remove", {"id": number}))

    ok(web.post("/api/chores/add", {"name": "dishes", "people": "Tsiv and Maria", "every": 1, "weight": 2}))
    [row] = ok(web("GET", "/api/chores"))["rows"]
    assert row["people"] == ["Tsiv", "Maria"] and row["turn"] == "Tsiv"
    ok(web.post("/api/chores/done", {"id": row["id"], "who": "tsiv"}))
    assert ok(web("GET", "/api/chores"))["rows"][0]["turn"] == "Maria"
    ok(web.post("/api/chores/undo", {}))
    ok(web.post("/api/chores/reminder", {"on": True}))
    ok(web.post("/api/chores/remove", {"id": row["id"]}))

    assert ok(web("GET", "/api/sleep"))["on"] is False
    ok(web.post("/api/sleep", {"on": True, "camera": True}))
    assert ok(web("GET", "/api/sleep"))["camera"] is True
    ok(web.post("/api/sleep/forget", {}))

    ok(web.post("/api/spares/add", {"thing": "vacuum", "part": "HEPA filter"}))
    [row] = ok(web("GET", "/api/spares"))["rows"]
    ok(web.post("/api/spares/every", {"id": row["id"], "months": 6}))
    ok(web.post("/api/spares/changed", {"id": row["id"]}))
    assert web.post("/api/spares/changed", {"id": row["id"], "day": "2099-01-01"})[0] == 400
    assert ok(web.post("/api/spares/buy", {"id": row["id"]}))["text"] == "HEPA filter for the vacuum is on the list."
    ok(web.post("/api/spares/remove", {"id": row["id"]}))


def test_more_sentences_that_look_alike(home, store):
    say(home, "dishes are for Tsiv and Maria")
    for said in ("my mum takes a tablet", "the salad needs salt", "what is a cup of coffee", "what is a pound", "whose turn is next"):
        home._said = said
        got = [f(home, None, **m.groupdict()) for p, f in cooking.EARLY if (m := p.fullmatch(normalise(said))) and f.__module__ == "cheddar.cooking"]
        assert not any(got), said
    assert not home.tools.spares.rows()
    assert say(home, "Fame did the dishes") == "Noted."
    assert say(home, "whose turn is it to clean the bathroom") == "It's Tsiv's turn."
    assert [r["name"] for r in home.tools.chores.rows()] == ["dishes"], "a question adds nothing"


def test_a_nap_is_no_night_and_im_up_leaves_the_others_their_words(home):
    home.tools.sleep.switch(True)
    home.now[0] = at(10, 14)
    say(home, "good night")
    assert not home.tools.sleep.shelf.rows()
    home.tools.dozing = SimpleNamespace(asked=True)
    assert cooking._up(home, None) is None
    home.tools.dozing = None
    home.tools.follow = SimpleNamespace(hush=lambda: True)
    assert cooking._up(home, None) == "Okay."


def test_ghost_mode_sends_nothing_and_forgetting_switches_the_watching_off(web):  # noqa: F811
    web.app.assistant.tools.sleep.switch(True)
    cooking.forget(web.app.assistant)
    assert not web.app.assistant.tools.sleep.on
    web.store.set_state("ghost", True)
    status, reply = web.post("/api/cooking/add", {"link": "www.example.com/soup"})
    assert status == 409, reply


def test_other_parts_keep_their_sentences(home):
    for said in ("what did Fame say", "what do I have to do today", "what does this video say", "how do you say good morning in Greek",
                 "what bills do I still have to pay", "how many cards do I have to repeat", "tell me when I have cards to repeat every day", "what did you promise me"):
        assert home.route_of(said) not in ("_did", "_who_does", "_how_much", "_how_often"), said


def test_a_job_of_your_own(home):
    say(home, "add a chore called balcony every week")
    assert say(home, "whose turn is it to do the balcony") == "I don't know who does it. Say: add a chore called balcony for Tsiv and Maria."
    say(home, "add a chore called balcony for Tsiv and Maria")
    [row] = home.tools.chores.rows()
    assert row["every"] == 7 and row["people"] == ["Tsiv", "Maria"]
