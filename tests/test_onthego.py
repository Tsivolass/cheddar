"""What the phone does on the way: things at a place, friends who want to know, the car, SOS, notes from without internet, what is shared, the remote."""

import base64
from types import SimpleNamespace

import pytest
from test_calls import soon, two  # noqa: F401  (a fixture)
from test_devices import at_home, pretend_tv  # noqa: F401  (fixtures)
from test_records import web  # noqa: F401  (a fixture)
from test_whereabouts import DAPHNE, HOME, OTHER, PHONE, START, drive, w  # noqa: F401  (a fixture)

from cheddar import CheddarError, tools
from cheddar.agenda import Agenda
from cheddar.commands import Voice
from cheddar.routines import Routines
from cheddar.weather import Weather

onthego = tools.load() and __import__("cheddar.onthego", fromlist=["x"])
MARKET, BESIDE_HOME = (0.0, 0.03), (0.0, 0.008)


class Friends:
    def __init__(self):
        self.on, self.told, self.problem, self.near = True, [], None, []
        self.row = {"id": "f1", "name": "Fame", "called": "Fame's pc", "own": False, "share": {"calls": True}}
        self.link = SimpleNamespace(friends=lambda: [self.row], parts={}, near=self._near)

    def named(self, name):
        return self.row if name.lower() == "fame" else None

    def command(self, number, action, wait=0.0):
        if self.problem:
            raise CheddarError(self.problem)
        self.told.append(action["what"])
        return "Said it."

    def _near(self, number, what, within=10):
        self.near.append(what)
        if self.problem:
            raise CheddarError(self.problem)
        return self.status, {}
    status = "answered"


@pytest.fixture
def g(w, store):  # noqa: F811
    a = w.a
    a.friends, a.hands = Friends(), SimpleNamespace(places=lambda: {}, computer=None, tv=None, counting=__import__("contextlib").nullcontext)
    a.routines = Routines(a, Weather(store), lambda words, quiet=False: w.said.append(words), w.sent.append, clock=w.now)
    kit = w.kit
    a.tools.onthego = part = onthego.OnTheGo(a, kit, w.now)
    part.later = lambda work: work()
    part.w, part.friends = w, a.friends
    w._ask = lambda number, seconds=8.0: None
    yield part


def know(w, **places):  # noqa: F811
    w.home()
    for name, where in places.items():
        w.places.add({"name": name, "lat": where[0], "lon": where[1]})


@pytest.mark.parametrize("said", ["when I'm at the supermarket, remind me of milk", "when I get to the supermarket remind me about milk", "remind me of milk when I'm at the supermarket",
                                  "next time I'm at the supermarket remind me of milk", "as soon as I arrive at the supermarket, remind me of milk"])
def test_a_reminder_at_a_place(g, said):
    know(g.w, supermarket=MARKET)
    assert g.w.say(said) == "Okay, I'll remind you when you're at the supermarket."
    drive(g.w, MARKET, 10)
    assert g.w.sent == ["You wanted me to remind you about milk."] and not g.tasks.rows() and not g.w.said


def test_a_reminder_at_a_place_that_is_new(g):
    g.w.home()
    assert g.w.say("remind me to buy milk when I'm at the supermarket") == (
        "Okay, I'll remind you when you're at the supermarket. I don't know where that is yet. Say I'm at the supermarket once you're there.")
    g.w.go(MARKET, 10)
    assert g.w.say("I'm at the supermarket").startswith("Okay, this is the supermarket.")
    assert g.w.sent == ["Don't forget to buy milk."] and g.w.places.rows()[0]["name"] == "supermarket"


def test_when_i_leave_and_every_time(g):
    know(g.w, work=MARKET)
    assert g.w.say("whenever I leave work, remind me to clock out") == "Okay, I'll remind you each time when you leave work."
    for _ in range(2):
        drive(g.w, MARKET, 20)
        drive(g.w, HOME, 20)
    assert g.w.sent == ["Don't forget to clock out."] * 2 and len(g.tasks.rows()) == 1
    assert g.w.say("what reminders do I have for places") == "When you leave work: Don't forget to clock out."
    assert g.w.say("cancel the reminders for work") == "Okay." and not g.tasks.rows()


def matched(said):
    """What the pattern makes of it, as the program would give it."""
    from cheddar.commands import normalise
    return next((m.groupdict() for m in (p.fullmatch(normalise(said)) for p, f in onthego.EARLY if f.__name__ == "_there") if m), None)


@pytest.mark.parametrize("said", ["when I'm done remind me to stretch", "when I get to bed remind me to read", "when I'm in the kitchen turn on the lights", "when I come home turn on the lights",
                                  "tell Fame I'm home", "when I say movie time turn off the lights", "when I leave turn off the lights", "remind me to call mom at 8", "tell me when the timer is done"])
def test_what_is_not_about_a_place(g, said):
    know(g.w)
    g.a.house = SimpleNamespace(watchers=[SimpleNamespace(name="desk cam", room="kitchen")], rooms=[], in_front_of=lambda: None)
    onthego._there(g.a, None, **found) if (found := matched(said)) else None
    assert not g.tasks.rows()


def test_arrived_safely(g):
    know(g.w, **{"Daphne's": DAPHNE})
    assert g.w.say("tell Fame when I'm home") == "Okay, I'll tell Fame when you're at home."
    assert g.w.say("let Fame know when I get to Daphne's") == "Okay, I'll tell Fame when you're at Daphne's."
    drive(g.w, DAPHNE, 20)
    assert g.friends.told == ["I'm at Daphne's."]
    drive(g.w, HOME, 20)
    assert g.friends.told == ["I'm at Daphne's.", "I'm home."] and g.w.sent[-1] == "I told Fame: I'm home." and not g.tasks.rows()
    assert g.w.say("tell mom when I'm home").startswith("I can only tell friends who have a Cheddar")
    with_words = g.w.say("tell Fame that I made it when I get home")
    assert with_words == "Okay, I'll tell Fame when you're at home." and g.tasks.rows()[0]["words"] == "I made it."


def test_a_friend_who_is_off_hears_it_later(g):
    know(g.w)
    g.w.say("tell Fame when I'm home")
    g.friends.problem = "Fame's Cheddar isn't answering."
    g.w.go(DAPHNE, 20)
    g.w.go(HOME, 20)
    assert g.w.sent == ["I couldn't tell Fame yet. I'll keep trying."] and not g.friends.told
    g.w.now.t += 301
    g.tick()
    assert len(g.w.sent) == 1 and len(g.unsent) == 1
    g.friends.problem = None
    g.w.now.t += 301
    g.tick()
    g.tick()
    assert g.friends.told == ["I'm home."] and not g.unsent


def test_a_stranger_can_not_tell_friends_or_ask_for_the_car(g):
    know(g.w)
    g.a.store.add_person("tsiv", b"\0" * 16, "bypass") if hasattr(g.a.store, "add_person") else None
    if g.a.store.people():
        assert "recognise your voice" in g.w.say("tell Fame when I'm home", Voice("", ""))


def test_almost_home(g):
    know(g.w, **{"Daphne's": DAPHNE})
    done = []
    g.a.routines.perform = lambda steps, urgent=False, trusted=True: done.append((steps, trusted))
    assert g.w.say("when I'm almost home, turn on the guard") == "Okay, I'll do that when you're almost home."
    g.w.go(BESIDE_HOME)                         # 900 metres away, but they were never out
    assert not done
    g.w.go(DAPHNE, 15)
    g.w.go(BESIDE_HOME, 10)
    assert done == [([{"guard": True}], True)] and not g.tasks.rows()
    g.w.say("every time I'm almost home, turn on the guard")
    g.w.go(DAPHNE, 15)
    g.w.go(HOME, 15)                            # not a word from the phone on the last part
    assert len(done) == 2 and len(g.tasks.rows()) == 1


def test_when_to_leave_comes_from_the_calendar(g):
    know(g.w, dentist=DAPHNE)
    for d in range(1, 4):
        g.w.ways.add({"from": "home", "to": "dentist", "minutes": 30, "began": START - d * 7 * 86_400})
    said = []
    agenda = Agenda(g.a.store, lambda words, quiet=False: said.append(words), clock=g.w.now)
    agenda.way = g.way
    start = g.w.now() + 3 * 3600
    agenda.add("Dentist", start)
    agenda.add("Lunch", start + 60, "Some street 5")
    event = agenda.between(start - 1, start + 1)[0]
    assert g.way(event) == 35 and g.way({"title": "Orthodentistry", "place": "", "start": start}) is None
    g.w.now.t = start - 56 * 60
    agenda.tick()
    assert not said
    g.w.now.t = start - 54 * 60
    agenda.tick()
    agenda.tick()
    assert said[0].startswith("You have to leave in 19 minutes: Dentist at")
    g.w.spots[PHONE].place = "dentist"
    assert g.way(event) == 0


def test_the_car(g):
    line = SimpleNamespace(id=PHONE)
    know(g.w, gym=MARKET)
    assert "Say I parked here" in g.w.say("where did I park")
    g._bluetooth(line, {"name": "Buds", "on": "true", "car": "false"})
    g._bluetooth(line, {"name": "Golf", "on": "true", "car": "true"})
    assert g.cars() == ["Golf"] and [d["name"] for d in g.state()["devices"]] == ["Golf", "Buds"]
    g.w.go((0.0, 0.032), 10)
    g._bluetooth(line, {"name": "Buds", "on": "false"})
    assert g.car() is None
    g._bluetooth(line, {"name": "Golf", "on": "false", "car": "true"})
    assert g.where_car(g.car()).startswith("About 200 metres from the gym")
    g.w.go(MARKET, 5)
    assert g.w.say("where is my car").startswith("About 200 metres from the gym, about 200 metres from your phone, 8 minutes ago.")
    g.choose_car("Golf", False)
    g.w.go(HOME, 30)
    g._bluetooth(line, {"name": "Golf", "on": "false", "car": "true"})
    g.choose_car("Golf", True)
    g._bluetooth(line, {"name": "Golf", "on": "false", "lat": "0", "lon": "0.0301", "accuracy": "12", "at": str(g.w.now() - 600)})        # from a garage, later
    assert "gym, about 3 kilometres from your phone, 10 minutes ago" in g.where_car(g.car(PHONE))
    assert len(g.parked.rows()) == 1 and "gym" in g.where_car(g.car(PHONE))
    assert g.w.say("I parked here") == "Okay, I know where the car is." and g.where_car(g.car()).startswith("At home")
    g._bluetooth(SimpleNamespace(id=OTHER), {"name": "Not mine", "on": "true"})
    assert "Not mine" not in str(g.state())


def test_sos_goes_to_the_friend(g):
    know(g.w)
    with pytest.raises(CheddarError, match="112"):
        g.sos(PHONE)
    assert g.choose_sos("f1") == "Fame's Cheddar will ring." and g.friends.near == [{"do": "sos", "check": True}]
    g.w.go((0.0, 0.004))
    assert g.sos(PHONE) == ("Fame's Cheddar is ringing and knows where you are.", "f1")
    assert g.friends.near[-1]["where"] == "about 400 metres from home" and g.friends.near[-1]["lon"] == 0.004
    g.friends.status = "error"                  # an older one
    assert g.sos(PHONE)[0] == "Fame's Cheddar has said it."
    assert g.friends.told == ["SOS. I need help. I'm about 400 metres from home. https://maps.google.com/?q=0.0,0.004"]
    g.friends.problem = "Fame's Cheddar isn't answering."
    with pytest.raises(CheddarError, match="Call 112"):
        g.sos(PHONE)
    g.w.share(PHONE, False)
    g.friends.problem = None
    assert g.sos(PHONE)[0] == "Fame's Cheddar has said it." and g.friends.told[-1] == "SOS. I need help."


def test_an_sos_rings_at_night(g):
    fame = {"id": "f1", "name": "Fame", "share": {"calls": False}}
    urgent = {}
    g.a.calls = SimpleNamespace(urgent=urgent)
    assert g._sos_asked(fame, {"do": "sos"})[0] == "not_shared" and g.sos_now() is None
    fame["share"]["calls"] = True
    assert g._sos_asked(fame, {"do": "sos", "check": True}) == ("answered", {}) and g.sos_now() is None
    g.a.routines.quiet = lambda: True
    g._sos_asked(fame, {"do": "sos", "where": "at the gym<b>", "lat": 1.5, "lon": 2.5})
    now = g.sos_now()
    assert now["map"] == "https://maps.google.com/?q=1.5,2.5" and now["where"] == "At the gym b" and urgent["f1"]
    for _ in range(3):
        g.a.routines._ring(g.w.now())
        g.w.now.t += 30
    assert g.w.said == ["SOS from Fame. They need help. At the gym b."] * 3 and len(g.w.sent) == 1
    g._sos_asked(fame, {"do": "sos", "lat": "x", "lon": True, "where": 5})
    assert g.sos_now()["map"] == "" and g.sos_now()["where"] == ""
    g.w.now.t += 4000
    assert g.sos_now() is None


def test_a_call_after_an_sos_rings_in_quiet_time(two):  # noqa: F811
    tsiv, fame = two
    fame.awake = False
    with pytest.raises(CheddarError, match="quiet time"):
        tsiv.calls.start(tsiv.friend)
    fame.calls.urgent[fame.friend["id"]] = __import__("time").time() + 60
    assert tsiv.calls.start(tsiv.friend) == "Calling Fame."
    soon(lambda: fame.said)


def test_what_was_said_without_internet(g):
    notes = []
    g.a.tools.desk = SimpleNamespace(note=lambda words, project=None: notes.append(words))
    know(g.w)
    g.late("buy milk", g.w.now() - 7200)
    assert g.a.store.get_state("shopping") == ["milk"]
    g.late("remind me to call mom at 8 pm", g.w.now() - 60)
    assert any(r["sort"] == "reminder" for r in g.a.routines.rows())
    g.late("turn off the computer", g.w.now() - 60)
    g.late("The bike lock code is with Ana", "nonsense")
    g.late("remind me in 5 minutes to check the oven", g.w.now() - 4 * 3600)
    assert notes[:2] == ["turn off the computer", "The bike lock code is with Ana"] and notes[2].startswith("remind me in 5 minutes to check the oven (said Monday at 2")
    assert g.late("", 5) == g.late(None) == ""


def test_where_did_i_leave_it(g):
    know(g.w, **{"Daphne's": DAPHNE})
    g.a.tools.pocket = SimpleNamespace(photos=tools.Shelf(g.a.store, "photo"))
    assert g.w.say("where did I leave my jacket") != "" and "photo" not in g.w.say("where did I leave my jacket")
    now = __import__("time").time()
    g.a.tools.pocket.photos.add({"note": "", "name": "black jacket", "place": "Daphne's"})
    g.w.now.t = now + 3 * 3600 + 60
    g.w.ways.add({"from": "home", "to": "Daphne's", "minutes": 20, "began": now + 3600})
    assert g.w.say("where did I leave my jacket") == "You took a photo of it at Daphne's 3 hours ago. Since then you were at Daphne's."


def test_files_from_the_phone(g, tmp_path, monkeypatch):
    g.folder = lambda: tmp_path / "Cheddar"
    assert g.keep_file("trip.pdf", b"one") == "trip.pdf is on your computer, in Downloads, Cheddar."
    assert g.keep_file("trip.pdf", b"two").startswith("trip (2).pdf")
    for name in ("../../evil.exe", "C:\\Windows\\x.txt", "con.txt", "..", "", "a\u202egpj.exe", "x" * 400 + ".pdf", "nul"):
        g.keep_file(name, b"x")
    files = sorted(p.relative_to(tmp_path).as_posix() for p in (tmp_path / "Cheddar").rglob("*") if p.is_file())
    assert len(files) == 10 and all(f.count("/") == 1 for f in files) and not (tmp_path / "evil.exe").exists() and "Cheddar/_con.txt" in files and "Cheddar/_nul" in files
    with pytest.raises(CheddarError, match="too big"):
        g.keep_file("big", bytes(onthego.BIGGEST + 1))


def test_the_phone_as_a_mouse(g, monkeypatch):
    sent, pressed, written = [], [], []
    monkeypatch.setattr(onthego.pc, "WINDOWS", True)
    monkeypatch.setattr(onthego.keys, "send", lambda *events: sent.extend((e.dx, e.dy, e.data, e.flags) for e in events))
    monkeypatch.setattr(onthego.keys, "press", lambda *names: pressed.append(names))
    monkeypatch.setattr(onthego.keys, "write", written.append)
    g.remote("move", {"x": 5.4, "y": -3})
    g.remote("move", {"x": 1e99, "y": float("nan")})
    g.remote("click", {"button": "right"})
    g.remote("scroll", {"y": -120})
    assert sent[0] == (5, -3, 0, 1) and sent[1] == (4000, 0, 0, 1) and [s[3] for s in sent[2:4]] == [8, 16] and sent[4][2] == 0xFFFFFF88
    g.remote("text", {"text": "hello"})
    g.remote("key", {"key": "enter"})
    g.remote("key", {"key": "play"})
    assert written == ["hello"] and pressed == [("enter",), (0xB3,)]
    with pytest.raises(CheddarError, match="button"):
        g.remote("key", {"key": "win"})
    g.a.hands = None
    with pytest.raises(CheddarError):
        g.remote("move", {})


def test_the_tvs_arrows(pretend_tv):  # noqa: F811
    pretend, tv = pretend_tv()
    tv.pair("127.0.0.1")
    tv.button("UP")
    tv.button("ENTER")
    soon(lambda: len(pretend.pressed) == 2)
    assert pretend.pressed == ["UP", "ENTER"] and sum(what == "com.webos.service.networkinput/getPointerInputSocket" for what, _ in pretend.asked) == 1
    tv._remote.line._wait(tv._remote.socket.close())    # the TV closed it meanwhile
    tv.button("BACK")
    soon(lambda: pretend.pressed[-1] == "BACK")
    with pytest.raises(CheddarError, match="no such button"):
        tv.button("POWER\nname:X")
    tv._pressed -= 100
    tv._let_go()
    assert tv._remote is None


def test_the_page(web, tmp_path, monkeypatch):  # noqa: F811
    from cheddar import onthego
    monkeypatch.setattr(onthego.pc, "WINDOWS", False)       # on a real one, the mouse would move
    for part in tools.load():
        if part.__name__.endswith("pocket"):
            part.add(web.a, tools.Kit(lambda *a, **k: None, lambda *a: None, lambda: None, None, lambda *a: None, lambda: False, lambda: False))
    part = web.a.tools.onthego
    part.folder = lambda: tmp_path / "Cheddar"
    assert web("GET", "/api/onthego?phone=x")[0] == 200
    ask = lambda path, **data: web.post("/api/onthego/" + path, data)
    assert ask("file", name="a.txt", data=base64.b64encode(b"hi").decode())[0] == 200 and (tmp_path / "Cheddar" / "a.txt").read_bytes() == b"hi"
    assert ask("file", name="a.txt", data="???")[0] == 400 and ask("park")[0] == 409 and ask("sos")[0] == 409
    assert ask("sos/who", id="nobody")[0] == 404 and ask("share", do="burn", text="x")[0] == 400
    assert ask("remote", to="tv", key="UP")[0] == 409 and ask("remote", do="move", x=1, y=1)[0] == 409
    assert ask("late", text="buy bread")[0] == 200 and web.a.store.get_state("shopping") == ["bread"]
