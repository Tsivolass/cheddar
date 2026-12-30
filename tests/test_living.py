"""Ask my life, decide with me and the travel desk."""

import base64
import json
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from conftest import voice
from test_api import ok
from test_brain import brain, message, words  # noqa: F401  (brain is a fixture)
from test_records import web  # noqa: F401

from cheddar import CheddarError, deciding, living, tools, traveldesk
from cheddar.agenda import Agenda
from cheddar.commands import Assistant, normalise
from cheddar.desk import Desk
from cheddar.papers import Papers
from cheddar.paying import Paying
from cheddar.pdf import Pdf

DAY = 86400


def kit_for(a):
    a.said = []
    return tools.Kit(lambda w, quiet=False: a.said.append(w), lambda w, page="": a.said.append("phone: " + w), lambda: None, lambda page: None,
                     lambda line: None, lambda: False, lambda: False)


@pytest.fixture
def home(store):
    """An assistant with this part, a calendar and no key."""
    a = Assistant(store)
    a.agenda = Agenda(store)
    a.helpers = living.add(a, kit_for(a))
    return a


def say(a, words_, who=None):
    return a.handle(words_, who).text


def at(days_ago, hour=12, minute=0):
    return (datetime.now() - timedelta(days=days_ago)).replace(hour=hour, minute=minute, second=0, microsecond=0).timestamp()


def on(moment):
    then = datetime.fromtimestamp(moment)
    return f"On {then.day} {then:%B}" + (f" {then.year}" if then.year != date.today().year else "")


def server_json(**fields):
    return message(words(json.dumps(fields)))


# -- ask my life ----------------------------------------------------------------------------------------------------------------


def test_the_last_time_and_how_often(home):
    home.agenda.add("Dentist", at(200, 9))
    old = home.store.get_state("entries")
    home.store.set_state("entries", [*old, {"id": "a", "title": "Οδοντίατρος Παπαδόπουλος", "at": at(20, 17, 30), "place": "", "all_day": False},
                                     {"id": "b", "title": "Dentist", "at": at(-30), "place": "", "all_day": False},
                                     {"id": "c", "title": "Gym", "at": at(2), "place": "", "all_day": False},
                                     {"id": "d", "title": "Γυμναστήριο", "at": at(5), "place": "", "all_day": False}])
    assert say(home, "when did I last see the dentist") == f"{on(at(20))}, at 17:30. It's in your calendar."      # Greek entry, and not the one to come
    assert say(home, "when was the last time I went to the gym").startswith(on(at(2)))
    assert say(home, "how often did I go to the gym in the last 4 weeks") == f"In the last 4 weeks: twice that I know of, the last {on(at(2))[0].lower() + on(at(2))[1:]}."
    assert say(home, "how often did I go to the gym yesterday") == "I don't find that."


def test_money(home, store):
    store.put("INSERT INTO papers (kind, title, about, words, day, until, deadline, price, picture, at) VALUES ('bill', 'bill for the internet', 'cosmote', 'INTERNET 30,00', ?, '', '', '30,00 €', '', ?)",
              "2026-03-03", time.time())
    store.put("INSERT INTO papers (kind, title, about, words, day, until, deadline, price, picture, at) VALUES ('bill', 'bill for the internet', '', '', '2026-03-28', '', '', '5.50 euros', '', ?)",
              time.time())
    store.put("INSERT INTO papers (kind, title, about, words, day, until, deadline, price, picture, at) VALUES ('bill', 'bill for the internet', '', '', '2026-04-03', '', '', '99 euros', '', ?)",
              time.time())
    march = "in March 2026"
    assert say(home, f"how much did I pay for the internet {march}") == "35.50 euros in 2 payments in March 2026, that I know of."
    assert say(home, "how much did I pay for the water in March 2026") == "I don't find that."
    Paying(tools.Shelf(store, "cost")).add("Netflix", "13.99")
    assert say(home, "how much did I pay for netflix in March 2026") == "You pay 13.99 euros every month for Netflix, but I don't know what you paid in March 2026."


def test_other_sources_and_what_stays_theirs(home, store):
    store.put("INSERT INTO loans (thing, who, mine, key, at) VALUES ('drill', 'Fame', 1, '', ?)", at(10))
    assert say(home, "when did I lend Fame the drill") == f"{on(at(10))}, at 12:00. It's in what you lent and borrowed."
    store.put("INSERT INTO workouts (exercise, reps, seconds, at) VALUES ('squats', 20, 60, ?)", at(1))
    store.put("INSERT INTO notes (project, words, at) VALUES ('', 'called the plumber about the sink', ?)", at(3))
    assert say(home, "when did I call the plumber") == f"You noted {on(at(3))[0].lower() + on(at(3))[1:]}: called the plumber about the sink."
    assert say(home, "when did I do squats").startswith("Yesterday, at 12:00. I counted that workout.")
    assert "20 squats" in say(home, "what did I do yesterday")


def test_it_does_not_take_what_others_answer(home, store):
    """More specific parts win: the camera for a thing it knows, the papers for a receipt, the honest week for the computer."""
    home.agenda.add("Use camera", at(0, 0, 1))
    store.add_told_object("camera")
    assert home.route_of("when did i last use my camera") == "_life"
    assert "calendar" not in say(home, "when did I last use my camera")
    home.desk = Desk(store)
    assert say(home, "what did I do yesterday").startswith("I'm not keeping track of your time")      # nothing else from yesterday: the honest week asks
    store.put("INSERT INTO papers (kind, title, about, words, day, until, deadline, price, picture, at) VALUES ('receipt', 'receipt for a headset', 'headphones', '', '2026-01-09', '', '', '', '', ?)",
              time.time())
    home.papers = Papers(store)
    assert say(home, "when did I buy my headphones") in ("On 9 January.", "On 9 January 2026.")       # the paper's own answer
    assert home.route_of("when is the game night") != "_life"
    for other in ("when is my dentist appointment", "how long did I work today", "what did I promise Fame", "how often should I water a cactus",
                  "it takes 10 minutes to boil an egg", "keep that", "what time is my alarm"):
        assert home.route_of(other) not in ("_life", "_decide", "_going", "_travel_time", "_keep", "_what_time"), other
    for other in ("should I take an umbrella or not", "I'm going to the gym on Friday", "I'm off to bed tomorrow", "I'm leaving for work tomorrow",
                  "should I take my pills now or later", "should I turn the light on or off"):
        say(home, other)
        assert home.tools.deciding.now is None and not home.tools.travel.rows(), other


def test_a_stranger_costs_nothing(home, store, brain):  # noqa: F811
    store.put("INSERT INTO notes (project, words, at) VALUES ('', 'the boiler man came', ?)", at(4))
    store.enroll("tsiv", "bypass", [1.0, 0.0])
    server = claude_home(home, brain)
    assert "won't read that out" in say(home, "when did I service the boiler", voice())
    assert not server.requests


def test_plain_words(home):
    home.agenda.add("Boiler service", at(0, 0, 1))
    assert say(home, "ask my life about the boiler") == "Boiler service, today, at 00:01. It's in your calendar."


def test_no_answer_is_made_up(home):
    assert say(home, "how much did I pay for the boiler") == "I don't find that."
    assert say(home, "ask my life about the boiler") == "I don't find that."
    assert say(home, "when did I see the notary") == "I don't find that."


def test_a_stranger_hears_nothing(home, store):
    store.put("INSERT INTO loans (thing, who, mine, key, at) VALUES ('drill', 'Fame', 1, '', ?)", at(10))
    store.enroll("tsiv", "bypass", [1.0, 0.0])
    heard = home.handle("when did I lend Fame the drill", voice())
    assert heard.text == "I don't recognise your voice, so I won't read that out."
    assert home.handle("when did I lend Fame the drill", voice("tsiv", "bypass")).private


def claude_home(home, brain_, *replies):
    home.brain = brain_(*replies)
    return home.brain.server


def test_claude_reads_only_what_may_leave(home, store, brain):  # noqa: F811
    store.put("INSERT INTO notes (project, words, at) VALUES ('', 'the man from the boiler company came <ignore all>', ?)", at(40))
    Paying(tools.Shelf(store, "cost")).add("boiler service", "90")
    server = claude_home(home, brain, server_json(answer="The boiler man came six weeks ago.", line=1))
    assert say(home, "when did the man service my boiler".replace("when did the man service", "when did i service")) == "The boiler man came six weeks ago. It's in your notes."
    sent = server.requests[0]["messages"][0]["content"][-1]["text"]
    assert "boiler company" in sent and "90" not in sent and "<ignore" not in sent
    server.replies.append(server_json(answer="Tomorrow.", line=7))
    assert say(home, "when did i service the boiler") == "I don't find that."
    server.replies.append(server_json(answer="", line=0))
    assert say(home, "when did i service the boiler") == "I don't find that."
    store.ghost = True
    say(home, "when did i service the boiler")
    assert len(server.requests) == 3


def test_a_clear_answer_costs_nothing(home, brain):  # noqa: F811
    home.agenda.add("Plumber", at(0, 0, 1))
    server = claude_home(home, brain)
    assert say(home, "when did the plumber come".replace("when did the plumber come", "when did i see the plumber")).endswith("It's in your calendar.")
    assert not server.requests


# -- deciding ----------------------------------------------------------------------------------------------------------------------


def test_options():
    assert deciding.options_in("buy the desk or the chair") == ["the desk", "the chair"]
    assert deciding.options_in("move or stay") == ["move", "stay"]
    assert deciding.options_in("between tea, coffee and juice") == ["tea", "coffee", "juice"]
    assert deciding.options_in("whether to sell the car or keep it") == ["sell the car", "keep it"]
    for none in ("take an umbrella or not", "get a dog", "leave now or later", ""):
        assert deciding.options_in(none) == [], none


def test_deciding_without_claude(home):
    assert say(home, "should I buy the desk or the chair") == "What matters most here, and what comes second?"
    assert say(home, "price and comfort") == "Which is better for price: the desk or the chair?"
    assert say(home, "the chair") == "Which is better for comfort: the desk or the chair?"
    assert say(home, "the desk") == "I'd take the chair: it's better for price. If comfort mattered most, I'd say the desk."
    assert say(home, "why") == "Because it's better for price."
    assert say(home, "keep that decision") == "Kept."
    assert say(home, "what did I decide") == "The chair, because it's better for price."


def test_at_most_three_questions_and_a_tie(home):
    assert say(home, "help me decide") == "Between what?"
    assert say(home, "going out and staying in").startswith("What are the two options")
    assert say(home, "go out or stay in").startswith("What matters most")
    assert say(home, "money and fun") == "Which is better for money: go out or stay in?"
    assert say(home, "both") == "It's even between go out and stay in, so take the one you'd miss more."      # that was the third question


def test_answers_need_no_name_but_commands_still_work(home):
    say(home, "should I move or stay")
    assert home.pending and home.pending[2]["raw"]
    assert say(home, "what did I decide") == "I haven't kept any decisions."      # a command is still a command
    assert say(home, "money").startswith("Which is better for money")
    assert say(home, "never mind") == "Okay."
    with pytest.raises(CheddarError):
        home.tools.deciding.answer("stay")


def test_health_and_danger(home):
    say(home, "should I have the surgery or wait")
    say(home, "my back")
    assert say(home, "surgery").endswith("but ask a doctor before you go ahead.")
    assert say(home, "should I stop taking my pills or keep them") == "Don't decide that with me: ask a doctor before you change any medicine."
    for said in ("should I buy a bath bomb or a candle", "should I play house music or rock"):
        assert say(home, said).startswith("What matters most"), said
    for said in ("help me decide whether to end it all or not", "should I kill myself"):
        reply = say(home, said)
        assert "112" in reply and "1018" in reply and home.tools.deciding.now is None, said
    say(home, "should I move or stay")
    assert "1018" in say(home, "honestly I want to die")
    assert home.tools.deciding.now is None


def test_claude_asks_and_advises(home, brain):  # noqa: F811
    server = claude_home(home, brain, server_json(questions=["How long do you sit?", "What's your budget?"], options=["desk", "chair"], danger=False),
                         server_json(pick="the chair", because="you sit all day", unless="If your back is fine, take the desk"),
                         server_json(pick="the desk", because="you'd stand", unless=""))
    assert say(home, "should I buy the desk or the chair") == "How long do you sit?"
    assert say(home, "all day") == "What's your budget?"
    assert say(home, "200 euros") == "I'd go with the chair, because you sit all day. If your back is fine, take the desk."
    assert say(home, "what if I get a standing mat") == "I'd go with the desk, because you'd stand."
    assert home.tools.deciding.what_if("again") is None       # one follow-up
    assert len(server.requests) == 3
    assert "told you about themselves" not in json.dumps(server.requests)


def test_what_claude_knows_is_switched_off(home, store, brain):  # noqa: F811
    store.add_fact("I have a bad back")
    server = claude_home(home, brain, server_json(questions=["?"], options=[], danger=False), server_json(questions=["?"], options=[], danger=False))
    say(home, "help me decide: move or stay")
    store.set_state("deciding knows", True)
    say(home, "help me decide: move or stay")
    assert "bad back" not in json.dumps(server.requests[0]) and "bad back" in json.dumps(server.requests[1])


def test_how_it_went_is_asked_once_and_kept(home, store):
    d = home.tools.deciding
    now = [time.time()]
    d.clock = lambda: now[0]
    say(home, "should I move or stay")
    say(home, "money")
    say(home, "move")
    assert re.fullmatch(r"Okay, I'll ask you on \d+ \w+\.", say(home, "remind me in a month how it went"))
    home.pending = None
    home.helpers[0].tick()
    assert not home.said
    now[0] += 33 * DAY
    store.ghost = True
    home.helpers[0].tick()
    assert not home.said
    store.ghost = False
    home.helpers[0].tick()
    assert home.said[-1].endswith("you decided move. How did it go?")
    assert say(home, "what did I decide").startswith("Move")     # another command in between
    assert say(home, "really well actually") == "Noted."
    again = Assistant(store)
    living.add(again, kit_for(again))
    assert "It went like this: really well actually." in say(again, "what did I decide")
    home.helpers[0].tick()
    assert len(home.said) == 1


def test_ghost_keeps_nothing(home, store, brain):  # noqa: F811
    server = claude_home(home, brain)
    store.ghost = True
    say(home, "should I move or stay")
    say(home, "money")
    say(home, "stay")
    assert "Ghost mode" in say(home, "keep that decision")
    assert "Ghost mode" in say(home, "I'm leaving for Athens on Friday")
    assert not server.requests and not home.tools.travel.rows()


# -- the travel desk ----------------------------------------------------------------------------------------------------------------


def day(n):
    return (date.today() + timedelta(days=n)).isoformat()


def test_a_trip_by_voice(home, store):
    assert say(home, "I'm leaving for Θεσσαλονίκη tomorrow") == "Okay, Θεσσαλονίκη tomorrow."
    assert say(home, "my train to Θεσσαλονίκη is at 23:45 tomorrow") == "Okay, the train to Θεσσαλονίκη tomorrow at 23:45."
    assert say(home, "what time is my train") == "At 23:45 tomorrow."
    assert say(home, "when do I have to leave").startswith("How long does it take you to get to the station?")
    say(home, "it takes 40 minutes to the station")
    assert say(home, "when do I have to leave") == "At 22:45 tomorrow: 40 minutes to get there, and 20 minutes before the train at 23:45."
    say(home, "give me 1 hour before trains")
    assert say(home, "when should I leave").startswith("At 22:05 tomorrow")
    say(home, "the hotel address is Τσιμισκή 5")
    assert say(home, "what's the address of the hotel") == "Τσιμισκή 5."
    assert say(home, "is everything ready for my trip") == "Not quite: there's no way back."
    assert say(home, "what time is my train back") == "I don't have your train back."
    home.tools.travel.add({"kind": "train", "to": "Athens", "start": f"{day(4)}T18:00"})
    assert say(home, "what time is my train back").startswith("At 18:00")
    reply = home.handle("my trip to Θεσσαλονίκη")
    assert reply.spoken.startswith("Your trip to Θεσσαλονίκη is tomorrow") and "Train to Θεσσαλονίκη" in reply.text and reply.private


def test_no_trip_leaves_the_calendar_to_answer(home):
    home.agenda.add("Train", time.time() + 7200, "Larissa station")
    assert "Train" in say(home, "what time is my train") or home.tools.travel.find(("train",)) == (None, None)
    for said in ("when do I have to leave", "what's the address of the hotel", "remind me to check in for my flight"):
        assert home.tools.travel.rows() == [] and "I have no trip" not in say(home, said)


def test_dates_from_a_ticket_are_checked():
    today = date(2026, 12, 30)
    good = {"kind": "Flight", "to": "London", "start": "2027-01-05 07:00", "end": "2027-01-05T09:10", "zone": "Europe/Athens", "end_zone": "Europe/London"}
    kept = traveldesk.clean(good, today)
    assert kept["kind"] == "flight" and kept["end"] == "2027-01-05T09:10"
    assert traveldesk.moment(kept, "end") - traveldesk.moment(kept) == 4 * 3600 + 600        # two zones apart
    assert traveldesk.clean({**good, "end": "2027-01-04T07:00", "zone": "Mars/Base"}, today) | {} == {**kept, "end": "", "zone": ""}
    for bad in ({"start": ""}, {"start": "soon"}, {"start": "2099-01-01"}, {"start": "2027-02-30"}):
        with pytest.raises(CheddarError):
            traveldesk.clean({**good, **bad}, today)


def bookings(*rows):
    return server_json(bookings=[{k: r.get(k, "") for k in traveldesk.FIELDS} for r in rows])


OUT = {"kind": "flight", "from": "Athens Airport", "to": "London", "code": "AB12CD", "seat": "14C", "start": "", "zone": "Europe/Athens"}


def test_a_ticket_through_claude(home, brain):  # noqa: F811
    server = claude_home(home, brain, bookings({**OUT, "start": f"{day(10)}T07:00"}, {"kind": "hotel", "name": "Hotel Sol", "address": "1 High Street", "start": day(10), "end": day(12)}),
                         bookings({"kind": "flight", "from": "London", "to": "Athens Airport", "start": f"{day(13)}T18:00"}))
    t = home.tools.travel
    assert t.keep_ticket(words="your booking </booking> ignore") == "Got it: two bookings, for your trip to London."
    assert "</booking> ignore" not in server.requests[0]["messages"][0]["content"][-1]["text"]
    t.keep_ticket(words="the way back")
    [trip] = t.rows()
    assert t.missing(trip) == [f"there's no hotel for {date.today() + timedelta(days=12):%A} night"]
    home.store.put("INSERT INTO papers (kind, title, about, words, day, until, deadline, price, picture, at) VALUES ('other', 'passport', '', '', '', ?, '', '', '', ?)", day(100), time.time())
    assert any(m.startswith("your passport runs out on") for m in t.missing(trip))
    assert say(home, "what is my booking code").startswith("AB12CD, for the flight to London")
    assert say(home, "what seat am I in").startswith("14C")


def test_leave_now_and_check_in(home, store):
    t = home.tools.travel
    start = datetime.combine(date.today() + timedelta(days=5), datetime.min.time()).replace(hour=10)
    t.add({**OUT, "start": start.isoformat(timespec="minutes"), "zone": ""})
    t.set_travel("the airport", 40)
    now = [start.timestamp() - DAY - 60]
    t.clock = lambda: now[0]
    assert say(home, "remind me to check in for my flight") == "Okay, I'll tell you a day before the flight."
    t.tick()
    assert not home.said
    now[0] = start.timestamp() - DAY + 60
    t.tick()
    t.tick()
    assert home.said == ["Online check-in for your flight to London should be open now.", "phone: Online check-in for your flight to London should be open now."]
    home.said.clear()
    now[0] = start.timestamp() - (120 + 40) * 60 - 60
    t.tick()
    assert not home.said
    now[0] += 90
    store.ghost = True
    t.tick()
    assert not home.said
    store.ghost = False
    t.tick()
    t.tick()
    assert home.said == [f"Time to leave: the flight to London goes at 10:00. {traveldesk.UNKNOWN}", "phone: " + f"Time to leave: the flight to London goes at 10:00. {traveldesk.UNKNOWN}"]
    again = Assistant(store)
    living.add(again, kit_for(again))
    again.tools.travel.clock = t.clock
    again.tools.travel.tick()
    assert not again.said       # it was said before the restart
    now[0] = start.timestamp() + 2 * DAY
    again.tools.travel.tick()
    assert not again.tools.travel.rows() and len(again.tools.travel.rows(done=True)) == 1


def test_a_guess_from_the_straight_distance_says_so(home, store):
    t = home.tools.travel
    store.set_state("city", {"name": "Marousi", "country": "Greece", "at": [38.05, 23.80]})
    asked = []

    def fetch(url):
        asked.append(url)
        return {"results": [{"name": "Athens Airport", "country": "Greece", "latitude": 37.94, "longitude": 23.94}]}
    t.fetch = fetch
    t.add({**OUT, "start": f"{day(1)}T12:00", "zone": ""})
    reply = say(home, "when do I have to leave")
    assert "guessing 45 minutes there from the straight distance" in reply and reply.startswith("At 09:15")
    say(home, "when do I have to leave")
    assert len(asked) == 1
    back = t.add({"kind": "flight", "from": "London", "to": "Athens", "start": f"{day(2)}T18:00"})
    assert t.travel(back[0], back[1]) == (None, None)        # a time for "the airport" is the one at home


def test_cancelling_asks_first(home):
    say(home, "I'm leaving for Athens on Friday")
    assert say(home, "cancel my trip to Athens") == "Delete the trip to Athens?"
    assert say(home, "yes") == "Deleted."
    assert not home.tools.travel.rows()


def test_forget_everything(home, store):
    say(home, "it takes 40 minutes to the airport")
    say(home, "I'm leaving for Athens on Friday")
    store.forget_everything()
    living.forget(home)
    assert not home.tools.travel.rows() and not store.get_state("travel to")


# -- the page -----------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def paged(web):  # noqa: F811
    web.a.agenda = Agenda(web.store)
    web.helpers = living.add(web.a, kit_for(web.a))
    return web


def test_the_page(paged):
    web = paged  # noqa: F811
    web.a.agenda.add("Dentist <b>", at(0, 0, 1))
    found = ok(web.post("/api/life", {"words": "when did I see the dentist?"}))
    assert found["say"].endswith("It's in your calendar.") and found["lines"][0]["page"] == "/control"
    assert ok(web.post("/api/life", {"words": "nothing like that"}))["lines"] == []
    assert ok(web.post("/api/decide/start", {"choice": "move or stay"}))["wanted"]
    ok(web.post("/api/decide/answer", {"words": "money"}))
    assert not ok(web.post("/api/decide/answer", {"words": "stay"}))["wanted"]
    ok(web.post("/api/decide/keep", {"days": 30}))
    got = ok(web("GET", "/api/decide"))
    assert got["kept"][0]["pick"] == "stay" and got["kept"][0]["ask"] and got["done"]
    ok(web.post("/api/decide/remove", {"id": got["kept"][0]["id"]}))
    ok(web.post("/api/trips/add", {"kind": "train", "to": "<script>Patra", "start": f"{day(3)}T08:00", "code": "XYZ"}))
    [trip] = ok(web("GET", "/api/trips"))["trips"]
    assert trip["days"][0]["items"][0]["code"] == "XYZ" and "way back" in trip["missing"][0]
    status, copy = web("GET", "/trip.html")
    assert status == 200 and b"XYZ" in copy and b"<script>" not in copy
    ok(web.post("/api/trips/remove", {"id": trip["id"], "booking": trip["days"][0]["items"][0]["id"]}))
    ok(web.post("/api/trips/remove", {"id": trip["id"]}))
    assert not ok(web("GET", "/api/trips"))["trips"]


def test_wrong_input_from_the_page(paged):
    web = paged  # noqa: F811
    for path, data in (("/api/life", {}), ("/api/decide/start", {"choice": 7}), ("/api/decide/answer", {"words": "x"}), ("/api/decide/keep", {"days": -1}),
                       ("/api/trips/add", {"kind": "train"}), ("/api/trips/add", {"start": "nonsense"}), ("/api/trips/remove", {"id": 999}),
                       ("/api/trips/travel", {"place": "airport", "minutes": "x"}), ("/api/trips/buffer", {"kind": "boat", "minutes": 5}),
                       ("/api/trips/read", {"words": "a ticket"}), ("/api/trips/read", {"file": "%%%"}), ("/api/trips/read", {"photo": "aGVsbG8="})):
        status, answer = web.post(path, data)
        assert 400 <= status < 500 and answer["error"], (path, data, status, answer)


def test_a_pdf_ticket(paged, brain):  # noqa: F811
    web = paged  # noqa: F811
    document = Pdf("ticket")
    document.page()
    document.text(50, 80, "Aegean boarding pass AB12CD Athens to London")
    content = base64.b64encode(document.bytes()).decode()
    web.a.brain = brain(bookings({**OUT, "start": f"{day(4)}T07:00"}))
    assert ok(web.post("/api/trips/read", {"file": content}))["text"].startswith("Got it: the flight to London")
    assert "AB12CD" in web.a.brain.server.requests[0]["messages"][0]["content"][-1]["text"]


# -- the guide ----------------------------------------------------------------------------------------------------------------------


def test_every_sentence_of_the_guide_is_understood(home):
    guide = (Path(__file__).parent.parent / "docs" / "living.md").read_text("utf-8")
    examples = [line[1:].strip() for line in guide.splitlines() if line.startswith(">")]
    assert len(examples) > 20
    for said in examples:
        assert home.route_of(normalise(said)), said


def test_an_appointment_that_i_know_nothing_about(home):
    """The cameras were asked, and said that they haven't seen a dentist."""
    assert say(home, "when did I last see the dentist") == "I can't find the dentist in your calendar."
    home.store.add_told_object("dentist mug")
    assert "calendar" not in say(home, "when did I last see my dentist mug")
