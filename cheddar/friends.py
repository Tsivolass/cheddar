"""What this Cheddar tells a friend's, and how questions about a friend's home are asked.

`link` moves questions between two homes and checks who is asking. This decides
what an answer contains: only text about what was asked, never a picture. Learning
from each other what things look like is a switch of its own on both sides; see
`training` for what that sends.
"""

import re
import threading
import time

from . import CheddarError, actions, pc, text, training
from .link import Link, _route
from .shared_faces import SharedFaces
from .store import GhostModeError, in_view
from .text import STRONG

LEARN_EVERY = 10 * 60   # seconds

class Friends:
    def __init__(self, store, house=None, link=None):
        self.store, self.house = store, house
        self.link = link or Link(store, self.answer, teach=self.teach, obey=self.obey, needs=self.needs, about=self.about)
        self.hands = None   # what does things on this computer, set by the program
        self.tell = lambda words, quiet=False: None   # says something here, or only writes it down
        self.lending = None  # who has what, set by the program
        self.notes = None    # notes(friend, words) takes the notes of a call, set by the program
        self.asleep = lambda: False      # is it a bad moment to speak up?
        self.lessons = {}   # friend id: how learning from them is going, in words
        self.faces = SharedFaces(store, self.link, lambda: self.house and self.house.faces_changed())
        self._learning = threading.Lock()
        self._faces = threading.Lock()
        self._stopping = threading.Event()

    @property
    def on(self):
        return bool(self.store.get_state("friends_on", False))

    def start(self):
        if self.on:
            self.link.start()
            self._stopping = threading.Event()
            threading.Thread(target=self._keep_learning, args=(self._stopping,), name="learning", daemon=True).start()

    def stop(self):
        self._stopping.set()
        self.link.stop()

    def switch(self, on):
        self.store.set_state("friends_on", bool(on))
        self.stop()
        self.start()

    def named(self, name):
        """The friend's name as they spell it, or None."""
        return next((f["name"] for f in self.link.friends() if text.same_exact(f["name"], name)), None)

    # -- learning from each other what things look like ----------------------------------------------------------

    def teach(self, ids):
        """What a friend may learn from here. Runs on another thread, only if the owner shares it."""
        if self.store.ghost or self.house is None:
            return {}
        self.house.be_patient()
        return training.index(self.store) if ids is None else training.looks(self.store, self.house, ids)

    def set_sharing(self, friend, **switches):
        row = self.link.set_sharing(friend, **switches)
        if switches.get("learn") is False or switches.get("own") is not None:
            self._give_back(row["id"])  # with another meaning of their names, everything has to be learned afresh
        if row["learn"] and (switches.get("learn") or switches.get("own") is not None):
            self.learn_soon(row["id"])
        if switches.get("faces") is False:
            self.faces.give_back(row["id"])
        elif switches.get("faces"):
            threading.Thread(target=self.know_faces, args=(row,), name="faces", daemon=True).start()
        return row

    def know_faces(self, friend):
        """The people that this friend's Cheddar knows, if both share faces."""
        with self._faces:
            if not any(f["id"] == friend["id"] and f["share"]["faces"] for f in self.link.friends()):
                return
            try:
                self.faces.learn(friend)
            except CheddarError as error:
                self.faces.said[friend["id"]] = str(error)
            except Exception as error:      # a closed memory while stopping, a full disk
                self.faces.said[friend["id"]] = f"That didn't work ({type(error).__name__})."
            if not any(f["id"] == friend["id"] and f["share"]["faces"] for f in self.link.friends()):      # switched off, or removed, in the meantime
                self.faces.give_back(friend["id"])

    def remove(self, friend):
        row = next((f for f in self.link.friends() if friend in (f["id"], f["name"])), None)
        name = self.link.remove(friend)
        if row:
            self._give_back(row["id"])
            self.faces.give_back(row["id"])
        return name

    def forget(self):
        """Everything is to be forgotten, so don't fetch it again."""
        for f in self.link.friends():
            self.link.set_sharing(f["id"], learn=False, faces=False)
        self.lessons.clear()

    def _give_back(self, friend_id):
        with self._learning:
            self.lessons.pop(friend_id, None)
            if self.store.give_back(friend_id) and self.house:
                self.house.refresh()

    def _keep_learning(self, stopping):
        while not stopping.wait(15):
            for f in self.link.friends():
                self.introduce(f["id"])
                if f["learn"] and not stopping.is_set():
                    self.learn(f["id"])
                if f["share"]["faces"] and not stopping.is_set():
                    self.know_faces(f)
            stopping.wait(LEARN_EVERY)

    def learn_soon(self, friend_id):
        self.lessons[friend_id] = "Learning now."
        threading.Thread(target=self.learn, args=(friend_id,), name="lesson", daemon=True).start()

    def learn(self, friend_id):
        """Make what we know from a friend match what they share now. Returns a sentence, which is also kept."""
        with self._learning:
            friend = next((f for f in self.link.friends() if f["id"] == friend_id and f["learn"]), None)
            if friend is None:
                return ""
            try:
                said = self._learn(friend)
            except GhostModeError:
                said = "Ghost mode is on, so I'm not learning anything."
            except CheddarError as error:
                said = str(error)
            except Exception as error:  # a closed memory while stopping, a full disk
                said = f"That didn't work ({type(error).__name__})."
            if friend_id in {f["id"] for f in self.link.friends() if f["learn"]}:
                self.lessons[friend_id] = said
            return said

    def _learn(self, friend):
        who = friend["name"]
        status, answer = self.link.learn(friend["id"])
        if status == "not_shared":
            if self.store.give_back(friend["id"]) and self.house:
                self.house.refresh()
            return f"{who} doesn't share this with you, or not any more."
        if status != "answered":
            return f"{who}'s Cheddar can't answer that just now. I'll try again later."
        offered = training.read_index(answer)
        if offered is None:
            return f"{who}'s Cheddar is another version, so it sees things in another way. Update both."
        refused = {theirs for f, theirs in self.store.get_state("not_borrowed", []) if f == friend["id"]}
        before = self.store.borrowed(friend["id"])
        renamed = {r["theirs"]: r["name"] for r in before}
        names = []
        for theirs, category, one, ids in offered:
            ours = renamed.get(theirs) or training.our_name(self.store, who, friend["own"], theirs, one)
            if ours and theirs not in refused:
                names.append((theirs, ours, category, one, ids))
        have = {r["remote"] for r in before}
        wanted = [i for *_, ids in names for i in ids if i not in have]
        self.store.borrow(friend["id"], names, {})
        for start in range(0, len(wanted), training.BATCH):
            if self._stopping.is_set() or not any(f["id"] == friend["id"] and f["learn"] for f in self.link.friends()):
                break
            part = wanted[start:start + training.BATCH]
            self.lessons[friend["id"]] = f"Learning now: {start} of {len(wanted)}."
            status, answer = self.link.learn(friend["id"], part)
            if status != "answered":
                break
            self.store.borrow(friend["id"], names, training.read_looks(answer, part))
        after = self.store.borrowed(friend["id"])
        if self.house and {(r["remote"], r["name"], r["category"], r["one"]) for r in before} != {
                (r["remote"], r["name"], r["category"], r["one"]) for r in after}:
            self.house.refresh()
        count = len({r["name"] for r in after})
        if not count:
            return f"{who} shares this with you, but hasn't taught their Cheddar anything yet."
        return f"I know {text.pluralize(count, 'thing')} from {who}'s Cheddar."

    # -- doing things on each other's computers. Only actions from the list in `actions`. ---------------------------

    @staticmethod
    def needs(action):
        """The switch that an action from somebody else needs, or None if they can't have it at all."""
        cleaned = actions.clean(action)
        if cleaned is None or "on" in cleaned or cleaned["do"] in ("light", "input", "music", "playing"):
            return None
        return "calls" if cleaned["do"] in ("say", "loan", "notes") else "control" if cleaned["do"] in actions.FOR_FRIENDS else "power"

    def obey(self, friend, action):
        if self.hands is None:
            raise CheddarError("That Cheddar can't control its computer.")
        action = actions.clean(action)
        if action["do"] == "say":
            asleep = self.asleep()
            self.tell(f"{friend['name']} says: {action['what']}", quiet=asleep)
            return "It's quiet time there, so I only wrote it down." if asleep else "Said it."
        if action["do"] == "loan":
            words = self.lending.told(friend, action) if self.lending else ""
            if words:
                self.tell(words, quiet=self.asleep())
            return "Okay."
        if action["do"] == "notes":
            if self.store.ghost or not self.notes or "text" not in action:
                raise CheddarError("That Cheddar can't take the notes just now.")
            self.tell(self.notes(friend, action["text"]), quiet=self.asleep())
            return "Okay."
        if action["do"] == "visit" and not friend["own"] and not pc.well_known(action["what"]):
            raise CheddarError("That Cheddar only opens sites it knows for friends.")
        said = self.hands.do(action, trusted=friend["own"])
        if action["do"] in ("power", "show") or not friend["own"]:
            self.tell(f"{friend['name']}: {action['what']}" if action["do"] == "show" else f"{friend['name']} asked for this. {said}")
        return said

    def about(self, waking):
        """What another Cheddar that may control this computer has to know. How to wake it only if it may do that too."""
        out = {"computer": self.hands.here if self.hands else ""}
        if waking:
            out.update(macs=pc.own_macs(), lan=_route(2, "192.168.255.255"))
        return out

    def introduce(self, friend_id):
        """Ask what that computer is called and how to wake it, while it is on."""
        try:
            self.link.do(friend_id, {"do": "hello"})
        except CheddarError:
            pass

    def awake(self, friend_id):
        return self.link.ask(friend_id, {"ask": "ping"})["status"] == "answered"

    def command(self, friend_id, action, wait=0.0):
        """Let that computer do an action. `wait`: seconds that it may still be starting."""
        until = time.monotonic() + wait
        while time.monotonic() < until and not self.awake(friend_id):
            time.sleep(3)
        status, said = self.link.do(friend_id, action)
        name = next((f["called"] for f in self.link.friends() if f["id"] == friend_id), "that computer")
        if status == "answered":
            return said
        raise CheddarError(said if status == "failed" and said else {
            "not_shared": f"I'm not allowed to do that on {name}. It can be switched on there: Cheddar's Settings page, Friends.",
            "busy": f"I've asked {name} a lot just now. Try again in a minute."}.get(status, f"{text.capitalize(name)} couldn't do that."))

    # -- answering. Runs on another thread, only for what the owner shares with this friend. ------------------

    def answer(self, friend, question):
        if self.store.ghost:
            return {}  # the same as not knowing: ghost mode is nobody else's business
        return self._home() if question["ask"] == "home" else self._thing(question["name"])

    def _home(self):
        looking = [r for r in self.house.rooms if r.lit] if self.house else []
        people = sum(r.people for r in looking)
        if people:
            return {"people": people, "names": text.join(sorted({text.capitalize(n) for r in looking for n in r.recognised})) or None}
        last = next(iter(self.store.visits(limit=1)), None)
        out = {"people": 0} if looking else {}
        if last:
            out.update(names=text.capitalize(last["name"]) if last["name"] else "someone", seconds_ago=time.time() - last["seen"])
        return out

    def _thing(self, name):
        known = self.store.known()
        private = {n for n, k in known.items() if k["private"]}
        if any(text.match_strength(name, n) == STRONG for n in private) and not any(text.same_exact(name, n) for n in known
                                                                                      if n not in private):
            return {}
        hidden = lambda place: any(n and n.lower() in place.lower() for n in private)  # "next to the" something private
        in_category = {n for n, k in known.items() if k["category"] and text.same_exact(k["category"], name)}
        rows = [r for r in self.store.objects() if r["name"] not in private
                and (r["name"] in in_category or text.match_strength(name, r["name"]) == STRONG)]
        if rows:
            row = max(rows, key=lambda r: (text.same_exact(name, r["name"]), in_view(r), r["last_seen"]))
            if row["source"] == "told":
                return {}
            place = row["place"]
            if hidden(place) or place.startswith("on ") and (  # who is home is a question of its own
                    "someone" in place or any(place[3:].lower() == n for n in self.store.faces())):
                place = ""
            where = f"in the {row['room']}"
            return {"name": row["name"], "place": f"{place} {where}".strip(), "source": "seen", "visible": in_view(row) or None,
                    "seconds_ago": max(0.0, time.time() - row["last_seen"])}
        for item in self.store.stash_items():
            if item["name"] not in private and not hidden(item["place"]) and text.match_strength(name, item["name"]) == STRONG:
                return {"name": item["name"], "source": "told",
                        "place": item["place"] if re.match(r"(?:on|under|behind)\b", item["place"]) else f"in the {item['place']}"}
        return {}
