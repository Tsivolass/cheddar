"""Opening the lock screen. The service itself is tried on a real Windows machine: windows/check_unlock.ps1."""

import sys
from types import SimpleNamespace

import pytest
from test_actions import FakeComputer
from test_records import web  # noqa: F401  (a fixture)

from cheddar import CheddarError, unlocking
from cheddar.actions import Hands
from cheddar.commands import Assistant, Voice
from cheddar.unlocking import ANSWERS, NOT_SET, Unlock

STRANGER = Voice(object())


class Service:
    """What the Windows service would answer."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def __call__(self, word):
        self.asked.append(word)
        return self.answers.pop(0) if self.answers else None


@pytest.fixture
def able(store):
    a = Assistant(store)
    a.hands = Hands(store, FakeComputer())
    a.hands.rename_here("main pc")
    a.service = Service()
    a.ran = []
    a.tools.unlock = Unlock(a, a.service, a.ran.append)
    return a


@pytest.mark.parametrize("said", ["unlock my computer", "unlock the pc", "Unlock it", "unlock my screen for me", "unlock the main pc", "open my lock screen", "sign me in"])
def test_typed_it_opens(able, said):
    able.service.answers = ["ok"]
    assert able.handle(said).text == "Unlocked." and able.service.asked == ["unlock"]


@pytest.mark.parametrize("said", ["unlock the door", "open the computer", "open it", "lock my computer", "how do I unlock my phone"])
def test_what_sounds_alike(able, said):
    able.handle(said)
    assert not able.service.asked


@pytest.mark.parametrize("answer", [None, "refused", "again", "keys", "elsewhere", "nonsense"])
def test_what_can_go_wrong_is_a_sentence(able, answer):
    able.service.answers = [answer]
    said = able.handle("unlock my computer").text
    assert said == (NOT_SET if answer is None else ANSWERS.get(answer, "That didn't work."))


def test_not_by_voice_until_it_is_allowed(able):
    able.service.answers = ["ok"]
    assert "don't unlock by voice" in able.handle("unlock my computer", STRANGER).text and not able.service.asked
    able.store.set_state(unlocking.BY_VOICE, True)
    able.store.set_state("owner", "fame")
    assert "I only unlock computers for Fame" in able.handle("unlock my computer", STRANGER).text and not able.service.asked
    able.house = SimpleNamespace(seen_lately=lambda name: name == "fame")
    assert able.handle("unlock my computer", STRANGER).text == "Unlocked."


def test_two_at_once(able):
    with able.tools.unlock.busy:
        with pytest.raises(CheddarError, match="at it already"):
            able.tools.unlock.open()


def linked(able, own=True, power=True):
    """This computer, and one that asks it or is asked."""
    friend = {"id": "ab", "name": "Tsiv", "called": "laptop", "own": own, "share": {"power": power}}
    link = SimpleNamespace(parts={}, friends=lambda: [friend], near=lambda number, what, within: link.parts[what["do"]](friend, what))
    able.friends = SimpleNamespace(link=link)
    able.tools.unlock = Unlock(able, able.service, able.ran.append)
    return friend


def test_another_computer_of_mine(able):
    linked(able)
    able.service.answers = ["ok"]
    assert able.handle("unlock the laptop").text == "Unlocked."
    able.service.answers = [None]
    assert able.handle("unlock the laptop").text == "I can't unlock laptop yet. Set it up once on its Tools page, under This computer."


@pytest.mark.parametrize("own, power", [(False, True), (True, False), (False, False)])
def test_never_for_a_friend(able, own, power):
    friend = linked(able, own, power)
    able.service.answers = ["ok"]
    assert able.friends.link.parts["unlock"](friend, {"do": "unlock"}) == ("not_shared", {}) and not able.service.asked
    with pytest.raises(CheddarError):
        able.tools.unlock.there(friend)


def test_the_page(web, monkeypatch):  # noqa: F811
    monkeypatch.setattr("cheddar.unlocking_page.WINDOWS", True)
    monkeypatch.setattr(unlocking, "WINDOWS", True)
    service, ran = Service("locked", "ok"), []
    web.a.tools.unlock = Unlock(web.a, service, ran.append)
    monkeypatch.setattr(unlocking, "_who", lambda: "S-1-5-21-1")
    assert web("GET", "/api/unlock") == (200, {"windows": True, "state": "locked", "voice": False})
    assert web.post("/api/unlock", {}) == (200, {"text": "Unlocked."})
    assert web.post("/api/unlock", {"place": "nobody"})[0] == 404
    assert web.post("/api/unlock/setup", {})[0] == 200 and web.post("/api/unlock/setup", {"away": True})[0] == 200
    assert ran == [["setup", "S-1-5-21-1"], ["remove"]], "the password never goes through me"
    assert web.post("/api/unlock/voice", {"on": True})[0] == 200 and web("GET", "/api/unlock")[1]["voice"] is True
    assert web.post("/api/unlock/voice", {"on": "yes"})[0] == 400


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
def test_windows_knows_who_i_am():
    assert unlocking._who().startswith("S-1-5-")
    assert unlocking._ask("state") is None
