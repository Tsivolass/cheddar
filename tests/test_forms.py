"""Filling in forms of web pages: which field is what, what is never touched, and stopping when the user takes over."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_brain import brain, message, words  # noqa: F401  (brain is a fixture)
from window import until

from cheddar import CheddarError, computer, desktop, forms, keys
from cheddar.desktop import Control, Event, Field, Window
from cheddar.forms import COMBO, Forms, masked, meant, sorted_out
from cheddar.infront import InFront

EDIT = 50004
ME = {"first": "Maria", "last": "Papadaki", "email": "maria@example.gr", "mobile": "6900000000", "street": "Ermou", "number": "12", "postcode": "10563", "city": "Athens", "birthday": "3/5/1990", "tax": "123456789"}


@pytest.mark.parametrize("name, key", [
    ("First name *", "first"), ("Όνομα", "first"), ("ΕΠΩΝΥΜΟ:", "last"), ("Surname", "last"), ("Ονοματεπώνυμο", "full"), ("Full name", "full"), ("Name", "full"), ("Your e-mail address", "email"), ("Email", "email"), ("Τ.Κ.", "postcode"), ("ΤΚ", "postcode"),
    ("Ταχυδρομικός κώδικας", "postcode"), ("Postal code", "postcode"), ("ZIP code", "postcode"), ("Πόλη", "city"), ("Κινητό τηλέφωνο", "mobile"), ("Τηλέφωνο", "phone"), ("Phone number", "phone"), ("Διεύθυνση", "both"), ("Address line 1", "both"),
    ("Οδός", "street"), ("Οδός και αριθμός", "both"), ("Αριθμός", "number"), ("Α.Φ.Μ.", "tax"), ("ΑΦΜ", "tax"), ("VAT number", "tax"), ("Δ.Ο.Υ.", "office"), ("Ημερομηνία γέννησης", "birthday"), ("Date of birth", "birthday"), ("ΑΜΚΑ", "amka"),
    ("Αριθμός ταυτότητας", "id"), ("Πατρώνυμο", "father"), ("Όνομα πατρός", "father"), ("Χώρα", "country"), ("State", "region"), ("Νομός", "region")])
def test_what_a_field_is(name, key):
    assert meant(name) == key


@pytest.mark.parametrize("name", ["Password", "Κωδικός πρόσβασης", "Card number", "Name on card", "Αριθμός κάρτας", "Όνομα κατόχου κάρτας", "CVV", "PIN", "Security code", "IBAN", "Confirmation code", "Κωδικός επιβεβαίωσης", "Expiry date", "Enter the code we sent to your phone",
                                  "Card billing ZIP code", "I am not a robot", "OTP"])
def test_what_is_never_touched(name):
    assert meant(name) == "never"


def test_other_people_and_things():
    for name in ("Username", "Company name", "Search", "Emergency contact name", "Mother's name", "Όνομα πατέρα ή μητέρας", "Coupon", "Σχόλια", "Address line 2", "Friend's email", "Ονοματεπώνυμο παραλήπτη", "Child's date of birth", "Επωνυμία επιχείρησης"):
        assert meant(name) == "other", name
    assert meant("Favourite colour") == "" and meant("") == ""
    assert meant("Club number", ["Club number"]) == "own:Club number" and meant("Your club number", ["Club number"]) == "own:Club number"


def field(n, name="", value="", hint="", key="", kind=EDIT, password=False, box=None, locked=False):
    return Field(n, name, hint, key, kind, password, box if box is not None else (100, 100 + 40 * n, 400, 130 + 40 * n), value, locked)


def test_names_in_other_places():
    rows = [field(0, "", hint="Επώνυμο"), field(1, "", key="billing_first-name"), field(2, "Οδός"), field(3, "Αριθμός"), field(4, "", key="cardNumber"), field(5, "x", password=True)]
    assert sorted_out(rows) == {0: "last", 1: "first", 2: "street", 3: "number", 4: "never", 5: "never"}
    assert sorted_out([field(0, "Οδός")]) == {0: "both"} and sorted_out([field(0, "Address"), field(1, "House number")]) == {0: "street", 1: "number"}


def test_how_a_birthday_is_written(store):
    d = forms.Details(store)
    d.save("birthday", "3/5/1990")
    assert [d.value("birthday", h) for h in ("", "dd/mm/yyyy", "Date of birth (MM/DD/YYYY)", "yyyy-mm-dd")] == ["03/05/1990", "03/05/1990", "05/03/1990", "1990-05-03"]


class Page:
    """Stands for `desktop` and the keyboard: a browser with a form, and somebody who may touch the mouse."""

    def __init__(self, *fields, title="Order", program="msedge"):
        self.there, self.listeners, self.at, self.typed, self.slow = list(fields), [], None, [], 0
        self.window = Window(5, program, title, "Chrome_WidgetWin_1", False, (0, 0, 1000, 800), 1.0, 50)
        self.over, self.on_write, self.takes, self.clock = None, lambda n: None, lambda n, w: w, 0

    # desktop
    def front(self):
        return self.over or self.window

    def windows(self):
        return [w for w in (self.over, self.window) if w]

    def bring(self, window):
        self.over = None

    def out_of_reach(self, window):
        return False

    def Listener(self, heard):
        self.listeners.append(heard)
        return SimpleNamespace(stop=lambda: self.listeners.remove(heard))

    def Controls(self):
        return self

    def fields(self, handle):
        self.slow -= 1
        return None if self.slow >= 0 else list(self.there)

    def enter(self, n):
        self.at = n
        return True

    def again(self, n):
        return self.there[n]

    def focused(self):
        f = self.there[self.at]
        return Control(f.name, f.kind, f.password, f.box, 50)

    # the keyboard
    def let_go(self):
        pass

    def write(self, words):
        n = self.at
        self.typed.append((self.there[n].name, words))
        self.there[n] = self.there[n]._replace(value=self.takes(n, words))
        self.on_write(n)

    def touch(self):
        for heard in list(self.listeners):
            heard(Event("press", 5, 5, "left"))


@pytest.fixture
def make(store):
    def made(*fields, claude=None, **more):
        page = Page(*fields, **more)
        said = []
        f = Forms(store, claude, InFront(store, lambda program, title: "Bank" in title, page, page, lambda s: None), said.append, page, lambda s: time.sleep(min(s, 0.002)))
        for key, value in ME.items():
            f.details.save(key, value)
        f.page, f.said = page, said
        return f
    return made


def run(f, only=()):
    f.begin(only)
    f.thread.join(20)
    assert not f.thread.is_alive() and not f.page.listeners
    return f.said[-1] if f.said else ""


def test_a_whole_form(make):
    f = make(field(0, "Όνομα"), field(1, "Επώνυμο"), field(2, "E-mail"), field(3, "ΤΚ"), field(4, "Password", password=True), field(5, "Card number"), field(6, "Κινητό", "6911111111"), field(7, "Favourite colour"), field(8, "ΑΜΚΑ"),
             field(9, "Country", "Greece", kind=COMBO), field(10, "Πόλη", locked=True))
    f.page.slow = 2
    assert run(f) == "I filled in 4 fields. Check them before you send it."
    assert f.page.typed == [("Όνομα", "Maria"), ("Επώνυμο", "Papadaki"), ("E-mail", "maria@example.gr"), ("ΤΚ", "10563")]
    why = dict(f.last.left)
    assert "never touch" in why["Password"] and "never touch" in why["Card number"] and "already" in why["Κινητό"] and "know" in why["Favourite colour"] and "told me" in why["ΑΜΚΑ"] and "list" in why["Country"] and "changed" in why["Πόλη"]
    assert not any(v in " ".join(f.said) for v in ME.values())


def test_only_the_address(make):
    f = make(field(0, "Όνομα"), field(1, "Οδός"), field(2, "Αριθμός"), field(3, "Πόλη"))
    assert run(f, ("street", "number", "both", "postcode", "city")).startswith("I filled in 3 fields")
    assert f.page.typed == [("Οδός", "Ermou"), ("Αριθμός", "12"), ("Πόλη", "Athens")]


def test_it_stops_when_the_user_takes_over(make):
    f = make(field(0, "Όνομα"), field(1, "Επώνυμο"), field(2, "Email"))
    f.page.on_write = lambda n: f.page.touch()
    assert run(f) == "You took over, so I stopped." and len(f.page.typed) == 1


def test_it_stops_when_told(make):
    f = make(field(0, "Όνομα"), field(1, "Επώνυμο"), field(2, "Email"))
    f.page.on_write = lambda n: f.stop()
    assert run(f) == "" and len(f.page.typed) == 1 and f.stop() is False


def test_another_window_comes_to_the_front(make):
    f = make(field(0, "Όνομα"), field(1, "Επώνυμο"))
    chat = Window(9, "Viber", "Chat", "Main", False, (0, 0, 300, 300), 1.0, 90)
    f.page.on_write = lambda n: setattr(f.page, "over", chat)
    assert "Another window" in run(f) and len(f.page.typed) == 1


def test_fields_that_change_or_hide(make):
    f = make(field(0, "First name"), field(1, "Last name", box=(5000, 5000, 5300, 5030)), field(2, "Email", box=(100, 100, 101, 101)), field(3, "Phone"), field(4, "City"))
    f.page.takes = lambda n, w: w[:3] if n == 3 else w

    def turned(n):      # the page makes the next one a password field
        f.page.there[4] = f.page.there[4]._replace(password=True)
    f.page.on_write = turned
    assert run(f) == "I filled in 1 field. Check them before you send it."
    why = dict(f.last.left)
    assert [n for n, _ in f.page.typed] == ["First name", "Phone"]
    assert "can't be seen" in why["Last name"] and "can't be seen" in why["Email"] and "didn't take" in why["Phone"] and "another kind" in why["City"]


def test_claude_only_sees_names_and_only_if_allowed(make, brain, store):  # noqa: F811
    b = brain(message(words(json.dumps({"fields": [{"n": 0, "detail": "email"}, {"n": 1, "detail": "none"}, {"n": 9, "detail": "tax"}]}))))
    f = make(field(0, "Where can we reach you?"), field(1, "Favourite colour"), field(2, "Κωδικός"), claude=b)
    assert run(f) == "I filled in nothing. My Tools page says why." and not b.server.requests
    store.set_state("form names", True)
    assert run(f).startswith("I filled in 1 field") and f.page.typed == [("Where can we reach you?", "maria@example.gr")]
    sent = json.dumps(b.server.requests[0], ensure_ascii=False)
    assert "Where can we reach you?" in sent and "Κωδικός" not in sent and not any(v in sent for v in ME.values() if len(v) > 2)
    f.page.there, f.page.window = [field(0, "Where can we reach you?")], f.page.window._replace(title="My Bank")
    run(f)
    assert len(b.server.requests) == 1        # a private page: not even the names


def test_when_it_cant(make, store):
    f = make(program="notepad")
    with pytest.raises(CheddarError, match="no page"):
        f.begin()
    f = make()
    f.page.there = []
    assert run(f) == "I see no fields to fill in on that page."
    f.details.forget()
    with pytest.raises(CheddarError, match="Tools page"):
        f.begin()
    store.set_state("ghost", True)
    with pytest.raises(CheddarError, match="Ghost"):
        f.begin()


# -- where it is kept -------------------------------------------------------------------------------------------------------------------


def test_what_is_kept(store):
    d = forms.Details(store)
    d.save("tax", " 123456789 ")
    d.save("Club number", "AB 12", own=True)
    assert d.all() == {"known": {"tax": "123456789"}, "own": {"Club number": "AB 12"}}
    file = store.folder / forms.FILE
    if os.name == "posix":
        assert file.stat().st_mode & 0o777 == 0o600
    assert forms.FILE in computer.STAYS and not list(store.folder.glob("*.part"))
    for name, value in (("PIN", "1234"), ("Κωδικός", "x"), ("CVV", "123"), ("Something", "4111 1111 1111 1111")):
        with pytest.raises(CheddarError):
            d.save(name, value, own=True)
    store.set_state("ghost", True)
    with pytest.raises(CheddarError, match="Ghost"):
        d.save("city", "Athens")
    d.save("tax", "")
    assert "tax" not in d.all()["known"]
    file.write_text("broken")
    assert d.all() == {"known": {}, "own": {}}


def test_masked():
    assert [masked(w) for w in ("", "GR", "Maria", "123456789")] == ["", "**", "M***a", "12*****89"]


def test_it_isnt_in_a_backup_or_what_claude_knows(store, tmp_path):
    import zipfile
    forms.Details(store).save("tax", "123456789")
    target = computer.backup(store.folder, tmp_path / "out.zip")
    with zipfile.ZipFile(target) as z:
        assert not any(forms.FILE in n for n in z.namelist()) and all(b"123456789" not in z.read(n) for n in z.namelist())
    assert "123456789" not in json.dumps(store.rows("SELECT * FROM state"))


# -- on a real computer ---------------------------------------------------------------------------------------------------------------------


on_windows = pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
FORM = """<!doctype html><meta charset="utf-8"><title>Test order</title><body style="font-size:16px">
<p>The parcel arrives on Friday.</p>
<p><label>Όνομα <input id="first"></label> <label>Surname <input id="last" value="Already"></label>
<p><label>E-mail <input id="email" type="email"></label> <label>ΤΚ <input id="zip"></label>
<p><label>Address <input id="street" placeholder="street and number"></label> <label>Country <select id="country"><option>Choose<option>Greece</select></label>
<p><label>Password <input id="secret" type="password"></label> <label>Card number <input id="card"></label>
<p><label><input id="box" type="checkbox"> I agree</label> <button id="send" onclick="document.title='SENT'">Send</button>
<div style="position:absolute;left:-9999px"><label>Phone <input id="trap"></label></div>
<script>setInterval(() => { const v = [...document.querySelectorAll("input")].map((i) => i.type === "checkbox" ? i.checked : i.value); document.title = "Test order " + JSON.stringify(v); }, 200)</script>"""


@pytest.fixture
def edge(tmp_path):
    program = next((p for root in ("ProgramFiles(x86)", "ProgramFiles") if (p := Path(os.environ.get(root, "")) / "Microsoft/Edge/Application/msedge.exe").is_file()), None)
    if not program:
        pytest.skip("there is no Edge here")
    page = tmp_path / "form.html"
    page.write_text(FORM, encoding="utf-8")
    process = subprocess.Popen([str(program), f"--user-data-dir={tmp_path / 'profile'}", "--no-first-run", "--no-default-browser-check", "--window-position=40,40", "--window-size=1000,700", page.as_uri()])
    window = lambda: next((w for w in desktop.windows() if w.title.startswith("Test order")), None)
    try:
        until(window, 40)
        yield SimpleNamespace(window=window, values=lambda: json.loads(window().title.partition("order ")[2].rpartition("]")[0] + "]"))
    finally:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
        process.wait(20)


@on_windows
def test_windows_tells_the_fields_and_the_words_of_a_page(edge, store):
    front = InFront(store, lambda *_: False)
    fields = front.fields(edge.window())
    by = {f.key: f for f in fields}
    assert {"first", "last", "email", "zip", "street", "secret", "card", "country"} <= set(by), fields
    assert by["first"].name.strip() == "Όνομα" and by["last"].value == "Already" and by["secret"].password and not by["first"].password and by["country"].kind == COMBO
    assert "The parcel arrives on Friday." in front.words(edge.window())
    assert front.controls.again(500) is None and front.controls.enter(500) is False


@on_windows
def test_windows_fills_in_a_real_form(edge, store):
    said = []
    f = Forms(store, None, InFront(store, lambda *_: False), said.append, keys)
    for key, value in ME.items():
        f.details.save(key, value)
    f.begin()
    f.thread.join(60)
    assert said == ["I filled in 4 fields. Check them before you send it."], (said, f.last)
    until(lambda: edge.values()[4])      # the title of the window, where this comes from, is a little behind the page
    # name, surname, e-mail, postcode, address, password, card, box, and the field that only a program finds
    assert edge.values() == ["Maria", "Already", "maria@example.gr", "10563", "Ermou 12", "", "", False, ""], f.last
    assert dict(f.last.left).keys() >= {"Password", "Card number", "Phone"}
