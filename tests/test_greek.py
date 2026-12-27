import pytest

from cheddar import CheddarError, greek
from cheddar.commands import Assistant
from cheddar.store import Store


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path)
    store.set_state("language", "el")
    yield store
    store.close()


@pytest.mark.parametrize("said, means", [
    ("Πού είναι τα κλειδιά μου;", "where are my keys"), ("Άνοιξε το YouTube.", "open youtube"), ("Σβήσε τα φώτα", "turn off the lights"), ("τι ώρα είναι", "what time is it"),
    ("Βάλε χρονόμετρο για δέκα λεπτά.", "set a timer for 10 minutes"), ("βάλε χρονόμετρο 5 λεπτά", "set a timer for 5 minutes"), ("Ξύπνα με στις εφτά και μισή", "wake me up at 7:30 am"),
    ("Βάλε γάλα και αυγά στη λίστα", "add milk and eggs to the shopping list"), ("κάνε τα φώτα μωβ", "make the lights purple"), ("Ποιος ήταν εδώ σήμερα;", "who was here today"),
    ("Κλείσε την τηλεόραση, παρακαλώ", "turn off the tv"), ("ναι", "yes"), ("Όχι.", "no"), ("Aniks to YouTube", "open youtube"), ("Teoraini.", "what time is it"), ("Garlesset on Fame", "call Fame")])
def test_commands_by_heart(said, means):
    assert greek.command(said, ["Fame"]) == means


@pytest.mark.parametrize("said", ["Χθες πήγα στη θάλασσα με τη Μαρία", "open the garage", "where are my keys", "what time is it", "tell me a joke", "", "ε"])
def test_other_sentences_are_not_guessed(said):
    assert greek.command(said, ["Fame"]) is None


@pytest.mark.parametrize("heard, rest", [
    ("Τσένταρ, πού είναι τα κλειδιά μου;", "πού είναι τα κλειδιά μου;"), ("Και η τσένταρ σβήσε τα φώτα", "σβήσε τα φώτα"), ("Heitzender, σβήσε τα φώτα", "σβήσε τα φώτα"),
    ("Hndar. Βάλε χρονόμετρο για 10 λεπτά.", "Βάλε χρονόμετρο για 10 λεπτά."), ("Έι Τσένταρ", "")])
def test_my_name_in_greek(heard, rest):
    assert greek.after_wake(heard) == rest


@pytest.mark.parametrize("heard", ["Πού είναι τα κλειδιά μου;", "center of the room", "I ordered cheddar cheese", "enter the room", "τι ωραία μέρα", "Σήμερα τα φώτα είναι ωραία"])
def test_other_talk_is_not_my_name(heard):
    assert greek.after_wake(heard) is None


class Brain:
    available, down = True, False

    def __init__(self):
        self.asked = []

    def translate(self, words, into, names=()):
        self.asked.append((words, into))
        if self.down:
            raise CheddarError("I'm offline.")
        return "remember that I am allergic to nuts." if into == "English" else "Ελληνικά."

    def ask(self, question, remember, look, hands=None, about="", style=""):
        self.asked.append((question, "ask"))
        return "Το Παρίσι."


def test_greek_in_greek_out_without_claude(store):
    me = Assistant(store)
    assert me.handle("ευχαριστώ").text and me.handle("φύγαμε από εδώ").text
    assert me.handle("Βάλε γάλα στη λίστα για ψώνια").text
    assert store.get_state("shopping") == ["milk"]


def test_what_isnt_known_by_heart_goes_through_claude(store):
    brain = Brain()
    me = Assistant(store, brain=brain)
    me.handle("Να θυμάσαι ότι έχω αλλεργία στους ξηρούς καρπούς")
    assert [f["words"] for f in store.facts()] == ["I am allergic to nuts"] or [f["words"] for f in store.facts()] == ["I'm allergic to nuts"]


def test_english_still_works_and_stays_english(store):
    brain = Brain()
    me = Assistant(store, brain=brain)
    assert me.handle("add eggs to the shopping list").text == "Eggs are on the list."
    assert brain.asked == []


def test_nothing_is_translated_unless_greek_was_chosen(store):
    store.set_state("language", "en")
    assert Assistant(store)._in_english("σβήσε τα φώτα") is None


def test_answers():
    assert greek.to_greek("Okay.", None) == "Εντάξει."
    assert greek.to_greek("Tsiv is calling. Say answer to answer, or decline to decline.", None) == "Σε καλεί: Tsiv. Πες απάντησε, ή απόρριψη."
    assert greek.to_greek("Something else entirely.", None) == "Something else entirely."
    offline = Brain()
    offline.down = True
    assert greek.to_greek("Something else entirely.", offline) == "Something else entirely."
