"""One person, known by every Cheddar that is linked: what each of them learned about a face counts in all of them.

Only the 128 numbers that a face was turned into are sent, never a picture, and only with the switch on in both homes.
A person can be left out: then nothing about them is sent, and nothing about them is taken. Whoever is forgotten in the
home that learned them is gone from the others at the next look, within ten minutes.

Two homes can call different people Maria. So what comes from elsewhere is held against who is known here: the same face
gets the name it has here, and a face that is somebody else's stays out if its name is taken.
"""

import base64
import binascii
import hashlib

import numpy as np

from . import models, text
from .faces import MATCH, _compare
from .link import clean

SWITCH = "faces"
APART = "faces kept apart"      # state: the people who are left out
NUMBERS = 128
MOST_PEOPLE, MOST_LOOKS, BATCH = 60, 10, 24     # looks in one message, which holds 16 kilobytes
SAME_NAME = 0.40                # likeness that is enough if both homes also use the same name. Strangers stay below 0.25


def _model():
    """Numbers from another model mean nothing to this one."""
    return models.MODELS["faces"][1][:12]


def _id(vector):
    return hashlib.sha256(np.asarray(vector, "<f4").tobytes()).hexdigest()[:12]


def _middle(vectors):
    middle = np.mean(vectors, axis=0)
    return middle / max(float(np.linalg.norm(middle)), 1e-6)


class SharedFaces:
    def __init__(self, store, link, changed=lambda: None):
        self.store, self.link, self.changed = store, link, changed
        self.said = {}          # {friend id: how it stands, in words}
        link.parts["faces"] = self._asked

    # -- who is left out ------------------------------------------------------------------------------------------

    def apart(self):
        return set(self.store.get_state(APART, []))

    def share(self, name, yes):
        name = name.strip().lower()
        self.store.set_state(APART, sorted(self.apart() - {name} if yes else self.apart() | {name}))
        if not yes and self.store.drop_faces(name=name):
            self.changed()

    # -- answering ------------------------------------------------------------------------------------------------

    def _offered(self):
        """{name: {id: vector}} of the faces that were learned here."""
        apart = self.apart()
        return {n: {_id(v): v for v in vectors} for n, vectors in self.store.own_faces().items() if n not in apart}

    def _asked(self, friend, what):
        if not friend["share"][SWITCH]:
            return "not_shared", None
        if self.store.ghost:
            return "busy", None
        offered = self._offered()
        if what.get("ids") is None:
            return "answered", {"model": _model(), "people": [{"name": n, "ids": list(looks)} for n, looks in list(offered.items())[:MOST_PEOPLE]]}
        looks = {i: v for found in offered.values() for i, v in found.items()}
        wanted = [i for i in what["ids"] if isinstance(i, str) and i in looks][:BATCH] if isinstance(what["ids"], list) else []
        return "answered", {"looks": [{"id": i, "numbers": base64.b64encode(looks[i].astype("<f2").tobytes()).decode()} for i in wanted]}

    # -- asking ---------------------------------------------------------------------------------------------------

    def give_back(self, friend_id):
        self.said.pop(friend_id, None)
        if self.store.drop_faces(friend=friend_id):
            self.changed()

    def learn(self, friend):
        """Make what is known from a friend match what they share now."""
        if self.store.ghost:
            return
        who, before = friend["name"], self.store.shared_faces(friend["id"])
        status, answer = self.link.near(friend["id"], {"do": "faces"})
        if status == "not_shared":
            self.give_back(friend["id"])
            self.said[friend["id"]] = f"{who} hasn't switched on Know the same faces."
            return
        people = self._index(answer) if status == "answered" else None
        if people is None:
            self.said[friend["id"]] = (f"{who}'s Cheddar is another version, so it sees faces in another way. Update both."
                                       if status == "answered" else f"{who}'s Cheddar can't answer that just now. I'll try again later.")
            return
        have = {r["remote"]: r["vector"] for r in before}
        wanted = [i for ids in people.values() for i in ids if i not in have]
        for start in range(0, len(wanted), BATCH):
            part = wanted[start:start + BATCH]
            status, answer = self.link.near(friend["id"], {"do": "faces", "ids": part})
            if status != "answered":
                break
            have.update(self._looks(answer, part))
        rows, odd = [], []
        known, apart = self.store.faces(without=friend["id"]), self.apart()
        guarded = {self.store.get_state("owner", ""), *self.store.get_state("bypass", {})}
        for theirs, ids in people.items():
            looks = {i: have[i] for i in ids if i in have}
            if not looks:
                continue
            ours = self._ours(theirs, list(looks.values()), known, guarded)
            if ours is None:
                odd.append(theirs)
            elif ours not in apart and theirs not in apart:
                rows += [(i, theirs, ours, v) for i, v in looks.items()]
        self.store.keep_shared_faces(friend["id"], rows)
        if {(r["remote"], r["name"]) for r in before} != {(i, ours) for i, _, ours, _ in rows}:
            self.changed()
        count = len({ours for _, _, ours, _ in rows})
        self.said[friend["id"]] = ("I know {} from {}'s Cheddar.".format("1 person" if count == 1 else f"{count} people", who) if count else
                                   f"{who}'s Cheddar shares nobody's face yet.") + "".join(
            f" It also knows somebody called {text.capitalize(n)} who looks different from yours, so I left them out." for n in odd)

    @staticmethod
    def _ours(theirs, looks, known, guarded):
        """What this person is called here, or None if that name belongs to somebody else."""
        scores = _compare(_middle(looks), known)
        if scores and scores[0][0] >= MATCH:
            return scores[0][1]
        if theirs in known:
            return theirs if dict((n, s) for s, n in scores)[theirs] >= SAME_NAME else None
        return None if theirs in guarded else theirs

    @staticmethod
    def _index(answer):
        """{name: [ids]} from somebody else's Cheddar, checked, or None."""
        if not answer or answer.get("model") != _model() or not isinstance(answer.get("people"), list):
            return None
        out = {}
        for p in answer["people"][:MOST_PEOPLE]:
            name = clean(p.get("name"), 40).lower() if isinstance(p, dict) and isinstance(p.get("name"), str) else ""
            ids = p.get("ids") if name else None
            if isinstance(ids, list) and name not in ("unknown", "me", "someone"):
                out[name] = [i for i in ids if isinstance(i, str) and len(i) == 12 and i.isalnum()][:MOST_LOOKS]
        return out

    @staticmethod
    def _looks(answer, wanted):
        out = {}
        for look in answer.get("looks") if isinstance(answer.get("looks"), list) else ():
            if not isinstance(look, dict) or look.get("id") not in wanted or not isinstance(look.get("numbers"), str):
                continue
            try:
                vector = np.frombuffer(base64.b64decode(look["numbers"], validate=True), "<f2").astype(np.float32)
            except (binascii.Error, ValueError):
                continue
            length = float(np.linalg.norm(vector)) if vector.size == NUMBERS else 0
            if np.isfinite(length) and 0.5 < length < 2:
                out[look["id"]] = vector / length
        return out
