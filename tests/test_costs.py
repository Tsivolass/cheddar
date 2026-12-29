"""What you pay for again and again, and free trials."""

import io
import random
import zipfile
from datetime import date, datetime, timedelta

import pytest
from test_api import ok
from test_records import web  # noqa: F401

from cheddar import CheddarError, costs, tools
from cheddar.commands import Assistant, normalise
from cheddar.paying import from_words
from cheddar.statement import after, cells, monthly, payments, regular
from cheddar.store import GhostModeError


def months(first, n, price, to, shift=(0, 2, 1, 0, 3, 1), step=1):
    """A payment on about the same day of every month."""
    out = []
    for i in range(n):
        year, month = divmod(first.month - 1 + i * step, 12)
        out.append((date(first.year + year, month + 1, first.day) + timedelta(days=shift[i % len(shift)]), price[i] if isinstance(price, list) else price, to))
    return out


def life(seed=1):
    """Seven months of somebody's account: what comes back, among everything else."""
    r, day = random.Random(seed), date(2026, 5, 1)
    rows = [*months(date(2026, 5, 4), 7, [11.99] * 4 + [13.99] * 3, "NETFLIX.COM 866-579-7172 NL"), *months(date(2026, 5, 20), 7, 8.99, "Spotify P2F4A1C9 Stockholm"),
            *months(date(2026, 5, 11), 7, 2.99, "APPLE.COM/BILL ITUNES.COM"), *months(date(2026, 5, 12), 7, 9.99, "APPLE.COM/BILL ITUNES.COM"),
            *months(date(2026, 5, 2), 7, 35, "ΑΓΟΡΑ ALTERLIFE GYM ΘΕΣΣΑΛΟΝΙΚΗ"), *months(date(2026, 5, 15), 7, [61.2, 58.4, 71.9, 90.3, 95.1, 63.0, 60.2], "ΔΕΗ ΑΕ ΠΑΓΙΑ ΕΝΤΟΛΗ 4471"),
            *months(date(2026, 5, 9), 3, 12.99, "ADOBE *CREATIVE CLOUD"),        # stopped in the summer
            (date(2026, 11, 3), 11.99, "DISNEY PLUS 8839"), (date(2026, 6, 2), 49.90, "STEAMGAMES.COM"), (date(2026, 8, 19), 19.99, "STEAMGAMES.COM")]
    for i in range(210):
        if r.random() < 0.35:
            rows.append((day + timedelta(days=i), round(r.uniform(4, 95), 2), r.choice(["ΣΚΛΑΒΕΝΙΤΗΣ 0412", "LIDL HELLAS 113"])))
        if r.random() < 0.6:
            rows.append((day + timedelta(days=i), r.choice([1.5, 2.2, 3.4, 4.1]), "GREGORYS COFFEE 22"))
        if r.random() < 0.05:
            rows.append((day + timedelta(days=i), r.choice([20, 50, 100]), "ΑΝΑΛΗΨΗ ATM 1192"))
    return sorted(rows)


def euro(x):
    return f"{x:,.2f}".replace(",", "x").replace(".", ",").replace("x", ".")


def eurobank(rows):
    out = ["Κινήσεις λογαριασμού;;;;", "", "Ημερομηνία;Ημ/νία Αξίας;Περιγραφή;Ποσό;Υπόλοιπο"]
    out += [f"{d:%d/%m/%Y};{d:%d/%m/%Y};{to};-{euro(p)};{euro(2000)}" for d, p, to in rows] + ["01/06/2026;01/06/2026;ΜΙΣΘΟΔΟΣΙΑ;1.350,00;2.000,00"]
    return "\r\n".join(out).encode("cp1253")


def piraeus(rows):
    head = "Ημερομηνία\tΑιτιολογία\tΧ/Π\tΠοσό EUR"
    return "\n".join([head, *(f"{d:%d-%m-%y}\t{to}\tΧ\t{euro(p)}" for d, p, to in rows), "01-06-26\tΜΙΣΘΟΔΟΣΙΑ\tΠ\t1.350,00"]).encode("utf-16")


def revolut(rows):
    out = ["Type,Product,Started Date,Completed Date,Description,Amount,Fee,Currency,State,Balance"]
    out += [f'CARD_PAYMENT,Current,{d} 10:11:12,{d} 11:00:00,"{to}",-{p:.2f},0.00,EUR,COMPLETED,100.00' for d, p, to in rows]
    return "\n".join([*out, 'CARD_PAYMENT,Current,2026-10-01 10:11:12,,"SCAM SHOP",-400.00,0.00,EUR,REVERTED,100.00',
                      "TOPUP,Current,2026-05-02 08:00:00,2026-05-02 08:00:00,Top-Up,500.00,0.00,EUR,COMPLETED,600.00"]).encode()


def web_page(rows):
    line = lambda *c: "<tr>" + "".join(f"<td>{x}</td>" for x in c) + "</tr>"
    return ("<html><meta charset=utf-8><table>" + line("<b>Date</b>", "Details", "Debit", "Credit", "Balance") + "".join(line(f"{d:%d.%m.%Y}", to.replace("&", "&amp;"), f"{p:.2f}", "", "5.00") for d, p, to in rows)
            + line("01.06.2026", "SALARY", "", "1,350.00", "5.00") + "</table></html>").encode()


def excel(rows):
    words, lines = ["Date", "Description", "Amount"], []
    for d, p, to in rows:
        words.append(to.replace("&", "&amp;"))
        lines.append(f'<row><c r="A{len(lines) + 2}"><v>{(d - date(1899, 12, 30)).days}</v></c><c r="B{len(lines) + 2}" t="s"><v>{len(words) - 1}</v></c><c r="D{len(lines) + 2}"><v>{-p + 1e-13}</v></c></row>')
    space = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as book:
        book.writestr("xl/sharedStrings.xml", f"<sst {space}>" + "".join(f"<si><t>{w}</t></si>" for w in words) + "</sst>")
        book.writestr("xl/worksheets/sheet1.xml", f'<worksheet {space}><sheetData><row><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c><c r="D1" t="s"><v>2</v></c></row>' + "".join(lines) + "</sheetData></worksheet>")
    return out.getvalue()


@pytest.mark.parametrize("bank", [eurobank, piraeus, revolut, web_page, excel])
@pytest.mark.parametrize("seed", range(4))
def test_a_banks_file(bank, seed):
    rows = life(seed)
    found = payments(bank(rows))
    assert len(found) == len(rows) and abs(sum(p.price for p in found) - sum(p for _, p, _ in rows)) < 0.01
    assert {p.day for p in found} == {d for d, _, _ in rows}
    back = {r["name"]: r for r in regular(found)}
    kinds = {n: (r["kind"], r["price"], r["every"]) for n, r in back.items()}
    assert kinds.pop("Netflix") == ("subscription", 13.99, "month") and back["Netflix"]["was"] == 11.99
    assert kinds.pop("Spotify") == ("subscription", 8.99, "month")
    assert kinds.pop("Disney+") == ("subscription", 11.99, "month") and not back["Disney+"]["sure"]
    apple = [r["price"] for r in regular(found) if "apple" in r["name"].lower()]
    assert sorted(apple) == [2.99, 9.99]
    gym = next(r for n, r in back.items() if "ALTERLIFE" in n.upper())
    assert (gym["price"], gym["every"]) == (35, "month")
    power = next(r for n, r in back.items() if "ΔΕΗ" in n)
    assert power["kind"] == "bill" and power["every"] == "month" and power["was"] is None
    assert len(regular(found)) == 7, [r["name"] for r in regular(found)]     # no supermarket, coffee, games or what has stopped


def test_the_statement_of_a_card_has_no_minus():
    found = payments("Date,Merchant,Amount\n03/01/2026,NETFLIX,13.99\n14/01/2026,LIDL,22.10\n".encode())
    assert [(p.day, p.price) for p in found] == [(date(2026, 1, 3), 13.99), (date(2026, 1, 14), 22.10)]


def test_months_before_days():
    found = payments("Date,Name,Amount\n01/03/2026,NETFLIX,-13.99\n01/28/2026,LIDL,-22.10\n".encode())
    assert [p.day for p in found] == [date(2026, 1, 3), date(2026, 1, 28)]


def test_a_file_without_names_for_its_columns():
    found = payments("\n".join(f"0{i}/05/2026;SHOP NUMBER {i};-{i},50" for i in range(1, 8)).encode())
    assert len(found) == 7 and found[0].price == 1.5


def test_yearly_and_every_two_months():
    rows = [*months(date(2024, 3, 8), 3, [59.0, 62.0, 65.0], "NORDVPN.COM", step=12), *months(date(2025, 9, 3), 6, [41.2, 39.9, 40.5, 44.1, 38.7, 41.0], "ΕΥΔΑΠ ΑΕ", step=2), (date(2026, 7, 9), 5.0, "LIDL")]
    back = {r["name"]: r for r in regular(payments(eurobank(rows)))}
    assert back["NordVPN"]["every"] == "year" and back["NordVPN"]["price"] == 65
    assert next(r for n, r in back.items() if "ΕΥΔΑΠ" in n)["every"] == "two months"


@pytest.mark.parametrize("data", [b"", b"hello", b"%PDF-1.7 abc", b"\xd0\xcf\x11\xe0" + b"0" * 600, b"PK\x03\x04broken", b"a;b;c\n1;2;3\n4;5;6\n7;8;9", b"\x00" * 5000, bytes(range(256)) * 40])
def test_a_file_that_isnt_one(data):
    with pytest.raises(CheddarError):
        payments(data)


def test_an_excel_file_that_is_a_trap():
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as book:
        book.writestr("xl/worksheets/sheet1.xml", b" " * (40 << 20))
    with pytest.raises(CheddarError, match="too large"):
        cells(bomb.getvalue())
    entities = io.BytesIO()
    with zipfile.ZipFile(entities, "w") as book:
        book.writestr("xl/worksheets/sheet1.xml", '<!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><worksheet>&b;</worksheet>')
    with pytest.raises(CheddarError):
        cells(entities.getvalue())


def test_when_it_is_paid_next():
    assert after("2026-01-31", "month", date(2026, 2, 10)) == date(2026, 2, 28)
    assert after("2026-01-31", "month", date(2026, 3, 1)) == date(2026, 3, 31)      # not the 28th from then on
    assert after("2024-02-29", "year", date(2026, 5, 1)) == date(2027, 2, 28)
    assert after("2026-01-01", "week", date(2026, 1, 9)) == date(2026, 1, 15)
    assert round(monthly(120, "year"), 2) == 10.00


# -- what I know of it ------------------------------------------------------------------------------------------------------------


NOW = date(2026, 12, 2)


@pytest.fixture
def home(store):
    a = Assistant(store)
    a._need_owner = lambda *_: None
    a.said, a.shown, a.quiet = [], [], False
    kit = tools.Kit(lambda w, quiet=False: a.said.append(w), lambda w, page="": None, lambda: None, a.shown.append, lambda line: None, lambda: a.quiet, lambda: False)
    costs.add(a, kit)
    a.now = [datetime(2026, 12, 2, 12).timestamp()]
    a.tools.paying.clock = lambda: a.now[0]
    return a


def hear(a, said):
    return a.handle(said).text


def test_by_voice(home):
    assert hear(home, "what am I paying for?") == "I don't know yet. Give me a file from your bank on my Tools page, or tell me."
    assert hear(home, "I pay 13.99 euros a month for Netflix") == "Okay, Netflix, 13.99 a month."
    assert hear(home, "NordVPN costs me 60 euros a year") == "Okay, NordVPN, 60 a year."
    assert hear(home, "we pay for Disney+, twelve euros a month") == "Okay, Disney+, 12 a month."
    assert hear(home, "I pay 9 euros and 99 cents a month for the Γυμναστήριο") == "Okay, Γυμναστήριο, 9.99 a month."
    assert hear(home, "how much are my subscriptions?") == "4 subscriptions, about 41 euros a month. The biggest is Netflix, 13.99 euros a month."
    assert hear(home, "how much do I pay for netflix?") == "Netflix is 13.99 euros a month."
    assert hear(home, "Netflix now costs me 15.99 a month") == "Okay, Netflix, 15.99 a month."
    assert home.tools.paying.called("netflix")["was"] == 13.99
    assert hear(home, "I cancelled Netflix") == "Good, that's 192 euros a year."
    assert [r["name"] for r in home.tools.paying.rows()] == ["Disney+", "Γυμναστήριο", "NordVPN"]
    assert hear(home, "find my subscriptions") == "Give me the file on my Tools page." and home.shown == ["/tools#paying"]


def test_a_trial(home):
    assert hear(home, "I started a free trial of Adobe Premiere, it ends in two weeks") == "Okay, I'll warn you before it ends on 16 December."
    assert hear(home, "when does my Adobe Premiere trial end?") == "The Adobe Premiere trial ends on 16 December."
    p = home.tools.paying
    p.step()
    assert not home.said
    home.now[0] += 12 * 86400
    home.quiet = True
    p.step()
    assert not home.said
    home.quiet = False
    p.step(), p.step()
    assert home.said == ["The Adobe Premiere trial ends on Wednesday. Cancel it if you don't want it."]
    home.now[0] += 2 * 86400
    p.step(), p.step()
    assert home.said[1:] == ["The Adobe Premiere trial ends today. Cancel it if you don't want it."]
    home.now[0] += 86400
    p.step()
    assert len(home.said) == 2 and hear(home, "when does the adobe premiere trial end") == "The Adobe Premiere trial has ended."
    assert hear(home, "I pay 25 euros a month for Adobe Premiere") == "Okay, Adobe Premiere, 25 a month."
    assert not p.called("adobe premiere")["trial"], "it isn't a trial any more"


@pytest.mark.parametrize("said, day", [("my Canva trial ends on Friday", "2026-12-04"), ("my free Canva trial ends on the 5th of January", "2027-01-05"), ("I got a free trial for Canva for 30 days", "2027-01-01"),
                                       ("I started a 7 day trial of Canva", "2026-12-09"), ("warn me before my Canva trial ends on January 10th", "2027-01-10"), ("my Canva trial runs out tomorrow", "2026-12-03"),
                                       ("I signed up for a free trial of Canva that ends in a month", "2027-01-02")])
def test_ways_to_say_when(home, said, day):
    assert hear(home, said).startswith("Okay, I'll warn you")
    row, = home.tools.paying.rows()
    assert (row["name"], row["trial"], row["price"]) == ("Canva", day, None)


def test_it_asks_when(home):
    assert hear(home, "I started a free trial of Canva") == "When does it end?"
    assert hear(home, "in ten days") == "Okay, I'll warn you before it ends on 12 December."


@pytest.mark.parametrize("said", ["how much is the red mug", "how much does a ps5 cost", "when does the movie end", "when does the store open", "I cancelled the meeting", "I stopped the music", "we don't have milk any more",
                                  "I don't use the drill any more", "my dad costs me a lot", "how much is 5 plus 5", "when is the milk due", "what do I pay for the drill", "I started a new job", "I finished the trial level",
                                  "I got a new subscription", "remove milk from the shopping list", "check my statement of purpose", "I pay attention", "the drill costs 40 euros"])
def test_not_about_this(home, said):
    home.tools.paying.add("Netflix", 12)
    t = normalise(said)
    for pattern, function in costs.EARLY:
        found = pattern.fullmatch(t)
        assert not found or function(home, None, **found.groupdict()) is None, (said, function.__name__)


def test_renewals(home):
    p = home.tools.paying
    p.shelf.add({"name": "NordVPN", "key": "NordVPN", "kind": "subscription", "price": 59.0, "was": None, "every": "year", "last": "2025-12-08", "sure": True, "trial": "", "stopped": False, "said": [], "source": "file"})
    p.shelf.add({"name": "Netflix", "key": "Netflix", "kind": "subscription", "price": 14.0, "was": None, "every": "month", "last": "2026-11-04", "sure": True, "trial": "", "stopped": False, "said": [], "source": "file"})
    p.step(), p.step()
    assert home.said == ["NordVPN renews on Tuesday, 59 euros."]        # nobody wants to hear about Netflix every month
    home.now[0] += 365 * 86400
    p.step()
    assert len(home.said) == 2


def test_a_file_and_the_next_one(home):
    p, rows = home.tools.paying, life(2)
    assert p.take(eurobank(rows)) == f"I read {len(rows)} payments and found 7 that come back. Netflix went up from 11.99 to 13.99."
    assert p.in_words().startswith("6 subscriptions, about 83 euros a month and 1 bill, about 67 euros a month. The biggest is Alterlife Gym")
    p.remove(p.called("Disney+")["id"])     # "that isn't one"
    p.stop(p.called("Spotify")["id"])
    p.take(eurobank(rows))
    assert p.called("Disney+") is None and p.called("Spotify")["stopped"] and len(p.rows()) == 5, "what the user said counts for more than the old file"
    later = [(d + timedelta(days=61), price, to) for d, price, to in rows if "NETFLIX" not in to]
    p.take(eurobank(later))
    assert p.called("netflix")["stopped"] and not p.called("Spotify")["stopped"], "one isn't paid any more, the other is paid again"


def test_ghost_mode_and_forgetting(home):
    home.tools.paying.take(eurobank(life(1)))
    home.store.ghost = True
    with pytest.raises(GhostModeError):
        home.tools.paying.add("Netflix", 12)
    home.store.ghost = False
    home.store.forget_everything()
    costs.forget(home)
    assert not home.tools.paying.shelf.rows()


def test_strangers_hear_nothing(store):
    a = Assistant(store)
    costs.add(a, tools.Kit(*[lambda *_, **__: None] * 7))
    a.tools.paying.add("Netflix", 12)
    for said in ("what am I paying for", "I cancelled Netflix", "I pay 5 euros a month for Spotify"):
        a._known_voice = a._need_owner = lambda *_: (_ for _ in ()).throw(CheddarError("not you"))
        assert "not you" in a.handle(said).text
    assert len(a.tools.paying.rows()) == 1


MAILS = [
    ("Your Adobe Creative Cloud free trial has started. It ends on January 14, 2027. After that you pay €24.19 per month.", ("Adobe", "24.19", "month", "2027-01-14")),
    ("Καλώς ήρθες στο Canva Pro! Η δωρεάν δοκιμή σου λήγει στις 9 Ιανουαρίου 2027. Μετά, 109,99 € τον χρόνο.", ("Canva", "109.99", "year", "2027-01-09")),
    ("Ευχαριστούμε για τη συνδρομή σας στο Netflix. Χρέωση 13,99€ ανά μήνα.", ("Netflix", "13.99", "month", "")),
    ("Enjoy 14 days free of SuperTool, then EUR 8.00/month", ("", "8.00", "month", "2026-12-16")),
    ("Hello, see you on Friday", ("", "", "month", ""))]


@pytest.mark.parametrize("mail, meant", MAILS)
def test_a_mail(mail, meant):
    assert tuple(from_words(mail, NOW).values()) == meant


def test_receipts_that_i_have(home):
    put = "INSERT INTO papers (kind, title, about, words, day, until, deadline, price, picture, at) VALUES ('receipt', ?, '', ?, '2026-11-20', '', '', '', '', 1)"
    home.store.put(put, "receipt from Spotify", "Spotify Premium subscription 10,99 € per month")
    home.store.put(put, "receipt from LIDL", "milk 1,20 € total 14,10 €")
    p = home.tools.paying
    hint, = p.hints()
    assert (hint["name"], hint["price"], hint["last"]) == ("Spotify", "10.99", "2026-11-20")
    p.answered(hint["paper"])
    assert not p.hints()


# -- the page ---------------------------------------------------------------------------------------------------------------------------


def test_the_page(web):  # noqa: F811
    from base64 import b64encode
    assert ok(web("GET", "/api/paying"))["rows"] == []
    ok(web.post("/api/paying", {"name": "Netflix", "price": "13,99", "every": "month", "kind": "subscription", "trial": ""}))
    ok(web.post("/api/paying", {"name": "Adobe", "price": "", "every": "month", "kind": "subscription", "trial": "2099-01-05"}))
    page = ok(web("GET", "/api/paying"))
    assert [r["name"] for r in page["rows"]] == ["Netflix", "Adobe"] and page["subscriptions"] == "13.99 euros" and page["year"] == "168 euros"
    number = page["rows"][0]["id"]
    ok(web.post("/api/paying", {"id": number, "name": "Netflix", "price": "15", "every": "month", "kind": "bill", "trial": ""}))
    assert ok(web("GET", "/api/paying"))["bills"] == "15 euros"
    assert "payments" in ok(web.post("/api/paying/file", {"file": b64encode(eurobank(life(1))).decode()}))["words"]
    assert ok(web.post("/api/paying/words", {"words": MAILS[0][0]}))["name"] == "Adobe"
    for path, wrong in (("/api/paying", {"name": "", "price": "3"}), ("/api/paying", {"name": "x"}), ("/api/paying", {"name": "x", "price": "abc"}), ("/api/paying", {"name": "x", "price": "3", "every": "blue moon"}),
                        ("/api/paying", {"name": "x", "trial": "soon"}), ("/api/paying", {"name": "x", "trial": 5}), ("/api/paying/file", {"file": "%%"}), ("/api/paying/file", {"file": 5}), ("/api/paying/file", {"file": "aGVsbG8="}), ("/api/paying/words", {})):
        assert 400 <= web.post(path, wrong)[0] < 500, (path, wrong)
    ok(web.post("/api/paying/stopped", {"id": number}))
    ok(web.post("/api/paying/remove", {"id": number}))
    assert "Netflix" not in [r["name"] for r in ok(web("GET", "/api/paying"))["rows"] if r["id"] == number]


def test_the_guide_says_what_it_understands(home):
    from pathlib import Path
    home.tools.paying.add("Canva", trial=date(2027, 1, 5))
    said = [line[2:] for line in Path(__file__).parent.parent.joinpath("docs/costs.md").read_text("utf-8").splitlines() if line.startswith("> ")]
    assert len(said) == 9
    for words in said:
        t = normalise(words)
        assert any(p.fullmatch(t) for p, _ in costs.EARLY), words
        if "how much do I pay for" not in words:
            assert "need a" not in hear(home, words).lower(), words
