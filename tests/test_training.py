"""One Cheddar learning from another what things look like."""

import base64

import cv2
import numpy as np
import pytest
from conftest import FakeCamera, FakeDetector
from test_house import MUG, RED, paint

from cheddar import link as link_module
from cheddar import training
from cheddar.camera import decode_jpeg, encode_jpeg
from cheddar.commands import Assistant
from cheddar.friends import Friends
from cheddar.house import House
from cheddar.link import Link
from cheddar.store import Store
from cheddar.watcher import Watcher


def look(seed):
    v = np.random.default_rng(seed).standard_normal(768).astype(np.float32)
    return v / np.linalg.norm(v)


class Faces:
    """Says there is a face in the box it is given."""

    def __init__(self, *boxes):
        self.boxes = boxes

    def __call__(self, frame, people=()):
        from types import SimpleNamespace
        return [SimpleNamespace(box=b, vector=None, quality=0.0) for b in self.boxes]


class Home:
    def __init__(self, folder):
        self.store = Store(folder)
        self.watcher = Watcher(self.store, FakeCamera(), FakeDetector(), lambda crops: np.stack([look(0)] * len(crops)))
        self.house = House(self.store, [self.watcher], Faces())
        self.assistant = Assistant(self.store, self.house)
        self.friends = self.assistant.friends = Friends(self.store, self.house)
        self.friends.link = Link(self.store, self.friends.answer, address="127.0.0.1", port=0, teach=self.friends.teach)
        self.friends.switch(True)

    def teach(self, name, seed, **settings):
        paint(self.watcher, MUG, RED)
        frame = self.watcher.camera.frame
        self.store.teach(name, look(seed), self.store.save_snapshot(encode_jpeg(frame), MUG, name), MUG)
        if settings:
            self.store.describe(name, **settings)

    def friend(self):
        return self.friends.link.friends()[0]

    def learn(self):
        return self.friends.learn(self.friend()["id"])

    def share(self, **switches):
        return self.friends.link.set_sharing(self.friend()["id"], **switches)

    def names(self):
        return sorted({r["name"] for r in self.store.borrowed()})


@pytest.fixture
def homes(tmp_path, monkeypatch):
    monkeypatch.setattr(link_module, "POLL_SECONDS", 0.01)
    tsiv, fame = Home(tmp_path / "tsiv"), Home(tmp_path / "fame")
    fame.friends.link.accept(tsiv.friends.link.invite("Tsiv")["code"], "Fame")
    yield tsiv, fame
    for home in (tsiv, fame):
        home.friends.stop()
        home.store.close()


@pytest.fixture
def sharing(homes):
    tsiv, fame = homes
    tsiv.share(training=True)
    fame.share(learn=True)
    return homes


def test_nothing_goes_anywhere_until_both_switch_it_on(homes):
    tsiv, fame = homes
    tsiv.teach("lighter", 1, one=False)
    assert fame.learn() == "" and not fame.names()  # not learning
    fame.share(learn=True)
    assert "doesn't share" in fame.learn() and not fame.names()
    tsiv.share(home=True, things=True)
    assert "doesn't share" in fame.learn() and not fame.names()
    tsiv.share(training=True)
    assert fame.learn() == "I know 1 thing from Tsiv's Cheddar." and fame.names() == ["lighter"]
    assert tsiv.friends.link.asked()[0]["what"] == "what things look like"


def test_what_was_learned_is_recognised(sharing):
    tsiv, fame = sharing
    for seed in range(1, 12):  # more than fits in one message
        tsiv.teach("lighter", seed, one=False, category="smoking")
    fame.learn()
    assert len(fame.store.borrowed()) == 11
    match = fame.house.taught.recognise(look(11))
    assert (match.name, match.one) == ("lighter", False) and match.likeness > 0.999
    assert fame.store.known()["lighter"]["category"] == "smoking"
    assert not fame.store.examples()  # it is not theirs to pass on
    assert training.index(fame.store)["names"] == []


def test_their_wallet_is_not_my_wallet(sharing):
    tsiv, fame = sharing
    fame.teach("wallet", 1)
    tsiv.teach("wallet", 2)
    tsiv.teach("Fame's lighter", 3)
    fame.learn()
    assert fame.names() == ["Fame's lighter", "Tsiv's wallet"]
    assert fame.house.taught.recognise(look(2)).name == "Tsiv's wallet" and fame.house.taught.recognise(look(1)).name == "wallet"
    fame.friends.set_sharing(fame.friend()["id"], own=True)  # another computer of the same person: the same wallet
    fame.learn()
    assert fame.names() == ["Fame's lighter", "wallet"]


def test_what_was_taught_here_goes_first(sharing):
    tsiv, fame = sharing
    fame.teach("blue mug", 1)
    tsiv.teach("big mug", 1)
    fame.learn()
    assert fame.house.taught.recognise(look(1)).name == "blue mug"


def test_private_things_and_ignored_ones_are_never_sent(sharing):
    tsiv, fame = sharing
    tsiv.teach("diary", 1, private=True)
    tsiv.teach("", 2)
    tsiv.teach("mug", 3, category="diary")
    fame.learn()
    assert fame.names() == ["Tsiv's mug"] and fame.store.known()["Tsiv's mug"]["category"] == ""
    secret = training._id(tsiv.store.example(tsiv.store.examples("diary")[0]["id"]))
    assert fame.friends.link.learn(fame.friend()["id"], [secret])[1] == {"looks": []}
    tsiv.store.describe("mug", private=True)
    fame.learn()
    assert fame.names() == []


def test_only_the_cut_out_is_sent_with_faces_hidden(sharing):
    tsiv, fame = sharing
    rng = np.random.default_rng(1)
    frame = rng.integers(0, 255, (720, 1280, 3), np.uint8)
    file = tsiv.store.save_snapshot(encode_jpeg(frame), MUG, "mug")
    tsiv.store.teach("mug", look(1), file, MUG)
    fame.learn()
    (row,) = fame.store.borrowed()
    got = decode_jpeg(fame.store.snapshot_path(row["picture"]).read_bytes())
    assert max(got.shape) <= training.CUT and got.std() > 20
    assert abs(got.shape[1] / got.shape[0] - 0.1 * 1280 / (0.15 * 720)) < 0.05  # the box and nothing around it
    tsiv.house.faces = Faces(MUG)
    hidden = cv2.imdecode(np.frombuffer(training.cut_out(tsiv.store, tsiv.house, tsiv.store.example(1)), np.uint8), 1)
    assert hidden.std() < got.std() / 2
    tsiv.house.faces = None  # faces can't be found, so there might be one
    assert training.cut_out(tsiv.store, tsiv.house, tsiv.store.example(1)) is None


def test_changes_and_deletions_follow(sharing):
    tsiv, fame = sharing
    for seed, name in ((1, "lighter"), (2, "vape"), (3, "vape")):
        tsiv.teach(name, seed, one=False)
    fame.learn()
    pictures = lambda: len(list(fame.store.snapshots.glob("*.jpg")))
    assert pictures() == 3
    tsiv.store.move_example(tsiv.store.examples("vape")[0]["id"], "lighter")
    tsiv.store.remove_example(tsiv.store.examples("vape")[0]["id"])
    fame.learn()
    assert fame.names() == ["lighter"] and len(fame.store.borrowed()) == 2 and pictures() == 2
    tsiv.share(training=False)
    fame.learn()
    assert not fame.store.borrowed() and not fame.house.taught and pictures() == 0


def test_not_wanting_one_of_them(sharing):
    tsiv, fame = sharing
    tsiv.teach("lighter", 1, one=False)
    tsiv.teach("vape", 2, one=False)
    fame.learn()
    fame.house.forget_taught("vape")
    fame.house.rename("lighter", "torch")
    fame.learn()
    assert fame.names() == ["torch"]


def test_switching_off_removing_and_forgetting(sharing):
    tsiv, fame = sharing
    tsiv.teach("lighter", 1, one=False)
    fame.learn()
    fame.friends.set_sharing(fame.friend()["id"], learn=False)
    assert not fame.names()
    fame.share(learn=True)
    fame.learn()
    assert fame.names() == ["lighter"]
    fame.friends.forget()
    fame.house.forget_everything()
    assert fame.learn() == "" and not fame.names()
    fame.share(learn=True)
    fame.learn()
    fame.friends.remove(fame.friend()["id"])
    assert not fame.names()


def test_ghost_mode(sharing):
    tsiv, fame = sharing
    tsiv.teach("lighter", 1, one=False)
    fame.learn()
    tsiv.store.ghost = True
    assert "can't answer" in fame.learn() and fame.names() == ["lighter"]
    tsiv.store.ghost, fame.store.ghost = False, True
    tsiv.teach("vape", 2, one=False)
    assert "Ghost mode" in fame.learn() and fame.names() == ["lighter"]


def test_nonsense_from_outside_is_left_out(store):
    numbers = base64.b64encode(look(1).astype("<f2").tobytes()).decode()
    good, asked = "a" * 16, ["a" * 16, "b" * 16]
    huge = bytearray(encode_jpeg(np.zeros((16, 16, 3), np.uint8)))
    at = huge.index(b"\xff\xc0")
    huge[at + 5:at + 9] = b"\x75\x30\x75\x30"  # says it is 30000 by 30000
    b64 = lambda raw: base64.b64encode(raw).decode()
    for cut in (None, 5, "???", b64(b"hello"), b64(bytes(huge)), b64(encode_jpeg(np.zeros((900, 900, 3), np.uint8))), "A" * 100000):
        found = training.read_looks({"looks": [{"id": good, "numbers": numbers, "cut": cut}]}, asked)
        assert found[good][1] is None, cut
    nan = np.full(768, np.nan, "<f2").tobytes()
    for bad in (None, 5, "", numbers[:-8], b64(nan), b64(np.zeros(768, "<f2").tobytes()), b64(np.full(768, 9, "<f2").tobytes())):
        assert training.read_looks({"looks": [{"id": good, "numbers": bad}]}, asked) == {}
    for bad in ({"looks": 5}, {}, {"looks": [5, {"id": []}, {"id": "c" * 16, "numbers": numbers}]}):
        assert training.read_looks(bad, asked) == {}
    names = [5, {}, {"name": "a", "ids": 5}, {"name": "person", "ids": [good]}, {"name": "?!", "ids": [good]}, {"name": "x", "ids": ["../x"]},
             {"name": "mug\u202e\n" + "y" * 100, "ids": [good, good, 7], "category": 5}]
    ((name, category, one, ids),) = training.read_index({"model": training.model(), "names": names})
    assert name.startswith("mug y") and len(name) <= 60 and (category, one, ids) == ("", False, [good])
    assert training.read_index({"model": "other", "names": names}) is None
    assert training.read_index({"model": training.model(), "names": 5}) == []
