"""Cook with me: one step at a time, the amounts for any number of people, the kitchen timers, and a word if the stove may have been forgotten."""

import re
import time

from . import CheddarError, greek, recipe, text

ASLEEP = 3 * 3600           # seconds after which "next" isn't about the cooking any more
FRESH = 1800                # ...if music is playing too
UNSEEN = 600                # seconds without anybody in the kitchen before I mention the stove
MOST_SAVED = 200
HEAT = re.compile(r"\b(?:boil\w*|simmer\w*|fry\w*|fried|saut[eé]\w*|bak(?:e|ing)\b|oven|heat\w*|roast\w*|grill\w*|broil\w*|sear\w*|toast\w*|melt\w*|pan|pot|skillet|stove|hob)"
                  r"|βράσ\w*|βράζ\w*|τηγαν\w*|τσιγαρ\w*|φούρν\w*|ψήσ\w*|ψήν\w*|κατσαρόλ\w*|σοτ[άα]ρ\w*", re.I)
_KITCHEN = re.compile(r"kitchen|κουζ[ίι]ν", re.I)


def kitchen_cameras(house):
    return [w for w in house.watchers if _KITCHEN.search(f"{w.room} {w.name}")] if house else []


class Cook:
    """The recipes, and where in one of them the cook is (store state "cook")."""

    def __init__(self, shelf, store, house, kit, routines=lambda: None, clock=time.time):
        self.shelf, self.store, self.house, self.kit, self.routines, self.clock = shelf, store, house, kit, routines, clock
        self.unseen = None          # since when nobody has been in the kitchen

    # -- the recipes ----------------------------------------------------------------------------------------------------------

    def rows(self):
        return self.shelf.rows()

    def find(self, name):
        """The saved recipe that is meant, or None."""
        name = re.sub(r"^(?:the|my|a|some) | recipe$", "", name.strip(), flags=re.I)
        rows = self.rows()
        exact = next((r for r in rows if text.same_exact(r["name"], name)), None)
        best = max(rows, key=lambda r: text.coverage(name, r["name"]), default=None)
        return exact or (best if best and name and text.coverage(name, best["name"]) == 1 else None)

    def keep(self, found):
        """Keep a recipe. One with the same name makes way. Returns its row."""
        for r in self.rows():
            if text.same_exact(r["name"], found["name"]):
                self.shelf.remove(r["id"])
        if len(self.rows()) >= MOST_SAVED:
            raise CheddarError("Your recipe list is full. Delete some on my Tools page.")
        return self.shelf.get(self.shelf.add(found))

    def remove(self, number):
        state = self.state
        if state and state["id"] == number:
            self.store.set_state("cook", None)
        return self.shelf.remove(number)

    # -- where the cook is ---------------------------------------------------------------------------------------------------------

    @property
    def state(self):
        """{"id", "at" (-1 before the first step), "people", "metric", "ticked", "used", "warned"} or None"""
        return self.store.get_state("cook")

    @property
    def row(self):
        state = self.state
        return state and self.shelf.get(state["id"])

    def within(self, seconds):
        """Is something being cooked, and was it spoken of this lately?"""
        state = self.state
        return bool(state and self.clock() - state["used"] < seconds and self.row)

    def _save(self, **changes):
        self.store.set_state("cook", {**self.state, **changes, "used": self.clock()})

    def begin(self, number, people=0):
        row = self.shelf.get(number)
        if row is None:
            raise CheddarError("I don't have that recipe any more.")
        self.store.set_state("cook", {"id": number, "at": -1, "people": people, "metric": False, "ticked": [], "used": self.clock(), "warned": False})
        self.unseen = None
        n = self.people
        return f"{row['name']}{f', for {n}' if n else ''}. {len(row['steps'])} steps. Say what do I need, or next."

    def resume(self):
        state, row = self.state, self.row
        if not row:
            return None
        self._save()
        return self.words() if state["at"] >= 0 else f"{row['name']}. Say next to start."

    def stop(self):
        self.store.set_state("cook", None)

    # -- the amounts ----------------------------------------------------------------------------------------------------------------

    @property
    def people(self):
        state, row = self.state, self.row
        return state["people"] or row["serves"]

    @property
    def factor(self):
        state, row = self.state, self.row
        return state["people"] / row["serves"] if state["people"] and row["serves"] else 1

    @property
    def metric(self):
        return self.store.get_state("cook metric", False) or bool(self.state and self.state["metric"])

    def scale(self, people):
        row = self.row
        if not row["serves"]:
            return "This recipe doesn't say for how many it is, so I can't change the amounts."
        if not 1 <= people <= 100:
            return "I can do that for 1 to 100 people."
        self._save(people=people)
        return f"Okay, the amounts are for {people} now."

    def use_metric(self, on=True):
        self._save(metric=on)
        return "Okay, grams and Celsius." if on else "Okay, as the recipe says."

    def ingredients(self):
        """Scaled, and in grams if that is wanted."""
        row = self.row
        lines = [recipe.scale_line(i, self.factor) for i in row["ingredients"]]
        return [recipe.metric(i) for i in lines] if self.metric else lines

    def need(self):
        lines = self.ingredients()
        self._save()
        return f"{text.join(lines)}." if lines else "The recipe lists no ingredients."

    def how_much(self, food):
        """The lines of the ingredients that are meant, or None."""
        wanted = text.singular_phrase(food.lower())
        found = [line for line in self.ingredients() if re.search(rf"\b{re.escape(wanted)}(?:s|es)?\b", line.lower())]
        if not found:
            return None
        self._save()
        return f"{text.capitalize(text.join(found[:4]))}."

    def step(self, at):
        step = recipe.scale_step(self.row["steps"][at], self.factor)
        return recipe.metric(step) if self.metric else step

    # -- the steps -----------------------------------------------------------------------------------------------------------------

    def words(self):
        state, row = self.state, self.row
        at = state["at"]
        if at < 0:
            return "Say next to start."
        step = self.step(at)
        last = at + 1 == len(row["steps"]) and at > 0
        if greek.is_greek(step):
            return f"{'Τελευταίο βήμα' if last else f'Βήμα {at + 1}'}. {step}"
        return f"{'Last step' if last else f'Step {at + 1}'}. {step}"

    def go(self, by=1, to=None):
        state, row = self.state, self.row
        at = to if to is not None else state["at"] + by
        if at >= len(row["steps"]):
            self.stop()
            return "That was the last step. Enjoy."
        self._save(at=max(0, at))
        return self.words()

    def left(self):
        state, row = self.state, self.row
        n = len(row["steps"]) - state["at"] - 1
        self._save()
        return f"{text.pluralize(n, 'step')}{' after this one' if state['at'] >= 0 else ''}." if n else "This is the last step."

    def tick_off(self, number, on):
        ticked = set(self.state["ticked"]) - {number} | ({number} if on else set())
        self._save(ticked=sorted(ticked))

    # -- the timers ---------------------------------------------------------------------------------------------------------------

    def time_here(self):
        """(seconds, "20 minutes") of the step that is being cooked, or None."""
        state = self.state
        return recipe.find_time(self.step(state["at"])) if state and state["at"] >= 0 and self.row else None

    def _timer_name(self):
        """What the step is about, so that two timers can be told apart."""
        step, row = self.step(self.state["at"]).lower(), self.row
        foods = [w for line in row["ingredients"] for w in re.findall(r"[^\W\d_]{4,}", line.lower())
                 if not re.fullmatch(r"cups?|grams?|tablespoons?|teaspoons?|fresh|large|small|medium|chopped|sliced|ground|salt|pepper|water|cloves?", w)]
        food = min((w for w in foods if re.search(rf"\b{re.escape(w)}\b", step)), key=lambda w: step.index(w), default=None)
        name = food or row["name"].lower()
        running = {r["name"] for r in self.routines().rows() if r["sort"] == "timer"}
        return next(n for n in (name, *(f"{name} {i}" for i in range(2, 100))) if n not in running)

    def start_timer(self):
        routines, found = self.routines(), self.time_here()
        if routines is None:
            raise CheddarError("I can't do timers in this mode.")
        if not found:
            return "This step has no time in it. Say, for example: set a timer for 10 minutes."
        seconds, said = found
        name = self._timer_name()
        routines.add("timer", {"kind": "once", "at": routines.clock() + seconds}, [{"say": f"Your {name} timer is done."}], f"{name} timer", name=name)
        self._save()
        return f"{text.capitalize(said)}, {name}. Starting now."

    # -- the stove ------------------------------------------------------------------------------------------------------------------

    def _hot(self):
        """Has a step with heat in it been reached?"""
        state, row = self.state, self.row
        return state["at"] >= 0 and any(HEAT.search(s) for s in row["steps"][:state["at"] + 1])

    def tick(self):
        """Somebody left the kitchen for a long time while something may be on: say so, once."""
        state = self.state
        if self.store.ghost or not self.within(ASLEEP) or state["warned"] or not self._hot():
            self.unseen = None
            return
        cameras = [w for w in kitchen_cameras(self.house) if w.current() is not None and not w.dark]
        timing = self.routines() and any(r["sort"] == "timer" for r in self.routines().rows())
        if not cameras or timing or any(w.people or w.shared.people for w in cameras):
            self.unseen = None
            return
        now = self.clock()
        self.unseen = self.unseen or now
        if now - self.unseen >= UNSEEN:
            self.store.set_state("cook", {**state, "warned": True})
            words = "The stove may still be on."
            self.kit.announce(words)
            self.kit.alert(words, "/tools#cooking")

