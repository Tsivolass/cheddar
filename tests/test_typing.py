"""Typing into other programs, the keys that the owner chooses for them, and dictation."""

import sys
from types import SimpleNamespace

import numpy as np
import pytest

from cheddar import CheddarError, dictation, keys, messages, pc
from cheddar.commands import Assistant, Reply
from cheddar.messages import Asked, Writer, jump_said, understand


class Screen:
    """A keyboard and the windows it types in. `titles`: what each program's title becomes once Enter was pressed on a name."""

    def __init__(self, title="Friends - Discord", program="Discord"):
        self.window, self.title, self.program, self.did, self.text, self.after = 7, title, program, [], "", None

    def front(self):
        return self.window, self.title, self.program

    def let_go(self):
        pass

    def press(self, *names):
        self.did.append("+".join(names))
        if names == ("enter",) and self.after:
            self.title, self.after, self.text = self.after, None, ""

    def write(self, words):
        self.did.append(words)
        self.text += words

    def erase(self, n):
        self.did.append(f"erase {n}")
        self.text = self.text[:-n]

    def focus(self, window):
        self.did.append(f"focus {window}")
        self.window = window

    def grab(self, window=None):
        return np.zeros((600, 800, 3), np.uint8)


class Computer:
    def __init__(self, screen):
        self.screen, self.did = screen, []

    def switch(self, asked):
        if pc.likeness(asked, self.screen.program) < 0.75 and asked not in self.screen.title.lower():
            raise CheddarError("not open")

    def find_program(self, asked):
        return None

    def visit(self, url):
        self.did.append(url)
        self.screen.title, self.screen.program = "Instagram", "chrome"

    def ask_claude(self, words, app):
        self.did.append(("claude", words, app))
        self.screen.title, self.screen.program = "Claude", "chrome"


@pytest.fixture
def typing(store):
    screen = Screen()
    computer = Computer(screen)
    writer = Writer(store, computer, screen, sleep=lambda s: None, read=lambda picture: [])
    a = Assistant(store)
    a.writer, a.hands = writer, SimpleNamespace(computer=computer, counting=False, places=lambda: {})
    a._need_owner = lambda voice, what: None
    return SimpleNamespace(a=a, say=lambda words: a.handle(words).text, screen=screen, computer=computer, writer=writer)


@pytest.mark.parametrize("said, app, to, words", [
    ("message Fame on Discord: dinner is ready", "discord", "Fame", "dinner is ready"),
    ("send I'm late to Fame on Viber", "viber", "Fame", "I'm late"),
    ("tell Maria on WhatsApp that I'm on my way", "whatsapp", "Maria", "I'm on my way"),
    ("ask my Claude how magnets work", "claude", "", "how magnets work"),
    ("ask chat gpt what is a monad", "chatgpt", "", "what is a monad"),
])
def test_what_is_meant(said, app, to, words):
    got = understand(said)
    assert (got.app, got.to, got.words.lower().rstrip(".?")) == (app, to, words.lower())


@pytest.mark.parametrize("said", ["tell Fame dinner is ready", "where is my drill", "send me the briefing", "write that down in your mind on monday", "call Fame", "ask Claude how magnets work"])
def test_what_is_for_somebody_else(said):
    assert understand(said) is None


def test_a_message_is_read_back_and_sent_after_a_yes(typing):
    typing.screen.after = "@Fame - Discord"
    assert typing.say("message Fame on Discord: Dinner is ready") == "To Fame: Dinner is ready. Send it?"
    assert typing.screen.did == ["escape", "ctrl+k", "ctrl+a", "Fame", "enter", "Dinner is ready"]
    assert typing.say("yes") == "Sent." and typing.screen.did[-1] == "enter"
    assert typing.say("yes") != "Sent."


def test_no_takes_it_out_and_other_words_replace_it(typing):
    typing.screen.after = "@Fame - Discord"
    typing.say("message Fame on Discord: Dinner is ready")
    assert typing.say("no, say Dinner is at nine") == "It says: Dinner is at nine. Send it?"
    assert typing.screen.text == "Dinner is at nine"
    assert typing.say("no") == "Okay, I took it out." and typing.screen.text == ""
    assert "enter" not in typing.screen.did[5:]


def test_the_wrong_chat_is_never_typed_in(typing):
    typing.screen.after = "@Famous Fred - Discord"
    assert typing.say("message Fame on Discord: secret") == "Discord opened Famous Fred. Is that Fame?"
    assert "secret" not in typing.screen.did


def test_it_says_so_if_it_cannot_tell_whose_chat_it_is(typing):
    typing.screen.program, typing.screen.title = "Viber", "Rakuten Viber"
    assert typing.say("message Fame on Viber: hello").startswith("I can't tell if this is Fame's chat, so look at the screen first.")
    typing.writer.read = lambda picture: [("Fame", (0.4, 0.03, 0.5, 0.08))]
    typing.say("no")
    assert typing.say("message Fame on Viber: hello") == "To Fame: hello. Send it?"


def test_a_wrong_shortcut_never_sends_the_name(typing):
    typing.screen.program, typing.screen.title = "Viber", "Viber"
    typing.writer.read = lambda picture: [("Fame", (0.02, 0.3, 0.1, 0.33)), ("Fame|", (0.35, 0.93, 0.42, 0.97))]
    assert typing.say("message Fame on Viber: hello") == "Ctrl+F doesn't open the search in Viber, so I stopped. You can choose other keys on my Settings page, under Typing."
    assert "enter" not in typing.screen.did and "hello" not in typing.screen.did and typing.screen.text == ""


def test_another_window_stops_it(typing):
    real = typing.screen.press

    def press(*names):
        real(*names)
        if names == ("ctrl", "k"):
            typing.screen.window = 8
    typing.screen.press = press
    assert "Another window came to the front" in typing.say("message Fame on Discord: hello")


def test_a_terminal_never_gets_enter(typing):
    typing.screen.program, typing.screen.title = "WindowsTerminal", "PowerShell"
    assert typing.say("type del everything") == "Typed."
    assert "up to you" in typing.say("send it") and "enter" not in typing.screen.did


def test_asking_claude(typing):
    assert typing.say("ask my Claude how magnets work") == "It's in your Claude. Send it?"
    assert typing.computer.did[0][1].lower().startswith("how magnets work")
    assert typing.say("yes") == "Sent."


def test_the_owner_adds_a_program_and_its_keys(typing):
    assert "I don't" in typing.say("message Fame on Guilded: hi") or typing.writer.typed is None
    typing.writer.change_app("Guilded", jump=("ctrl", "g"))
    typing.screen.program, typing.screen.title, typing.screen.after = "Guilded", "Guilded", "Fame - Guilded"
    assert typing.say("message Fame on Guilded: hi") == "To Fame: hi. Send it?" and "ctrl+g" in typing.screen.did
    typing.say("no")
    assert typing.say("in Slack use Ctrl J to jump to someone") == "Okay, Ctrl+J in Slack."
    assert typing.writer.apps["slack"].jump == ("ctrl", "j")
    typing.writer.reset_app("slack")
    assert typing.writer.apps["slack"].jump == ("ctrl", "k")
    typing.writer.reset_app("guilded")
    assert "guilded" not in typing.writer.apps


def test_somebody_may_be_called_something_else_there(typing):
    assert typing.say("Fame is called Φήμη on Viber") == "Okay."
    typing.screen.program, typing.screen.title = "Viber", "Viber"
    typing.say("message Fame on Viber: hello")
    assert "Φήμη" in typing.screen.did and "Fame" not in typing.screen.did


def test_instagram_needs_the_user_name(typing):
    typing.screen.program, typing.screen.title = "chrome", "Instagram"
    assert "user name on Instagram" in typing.say("message Fame Papadopoulou on Instagram: hello") or typing.computer.did


def test_only_the_owner_makes_me_type(typing):
    del typing.a._need_owner
    typing.a.store.set_state("owner", "tsiv")
    from cheddar.commands import Voice
    typing.a.handle("message Fame on Discord: hi", Voice(np.zeros(4, np.float32)))
    assert typing.screen.did == []


@pytest.mark.parametrize("said, want", [("Ctrl+K", ("ctrl", "k")), ("control and k", ("ctrl", "k")), ("ctrl shift o", ("ctrl", "shift", "o")), ("F3", ("f3",)), ("Alt+F4", None), ("Ctrl+W", None),
                                        ("k", None), ("Ctrl", None), ("Win+R", None), ("", None), ("ctrl+enter", None)])
def test_shortcuts(said, want):
    assert keys.combination(said) == want


def test_shortcut_by_voice():
    assert jump_said("in Slack use Ctrl K to jump to someone")[1] == ("ctrl", "k")
    assert jump_said("use the lights in the kitchen") is None


def test_only_ordinary_addresses(typing):
    with pytest.raises(CheddarError):
        typing.writer.change_app("Evil", site="file:///c:/windows/system32/calc.exe")


# -- dictation --------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("said, want", [("um so this is is a test", "So this is a test"), ("first line new line second line", "First line\nSecond line"), ("uh", ""),
                                        ("i had had enough", "I had had enough"), ("καλησπέρα νέα γραμμή τι κάνεις", "Καλησπέρα\nΤι κάνεις")])
def test_clean_text(said, want):
    assert dictation.tidy(said) == want


class Held(Screen):
    other = False

    def anything_else_down(self, code):
        return self.other


def test_holding_the_key(store, monkeypatch):
    monkeypatch.setattr(dictation.time, "sleep", lambda s: None)
    heard = []
    voice = SimpleNamespace(tap=None, ears=SimpleNamespace(dictated=lambda sound: heard.append(len(sound)) or "um hello there"))
    screen = Held()
    d = dictation.Dictation(store, lambda: voice, keyboard=screen, beep=lambda f: None)
    d.tick(True, 0.0)
    assert voice.tap is None            # a short press is just a key
    d.tick(True, dictation.LONG_ENOUGH + 0.01)
    voice.tap(np.full(16000, 0.2, np.float32))
    d.tick(False, 2.0)
    assert screen.text == "Hello there " and voice.tap is None and heard == [16000]
    screen.other = True                 # Ctrl+C
    d.tick(True, 3.0)
    d.tick(True, 5.0)
    assert not d.talking
    d.tick(False, 5.1)
    screen.other = False
    d.tick(True, 6.0)
    d.tick(True, 7.0)
    voice.tap(np.zeros(16000, np.float32))
    d.tick(False, 8.0)
    assert screen.text == "Hello there "        # silence


def test_long_recordings_are_cut_where_it_is_quiet():
    sound = np.random.default_rng(0).normal(0, 0.2, 40 * 16000).astype(np.float32)
    sound[20 * 16000:21 * 16000] = 0
    first, rest = dictation.pieces(sound)
    assert 20 <= len(first) / 16000 <= 21 and len(first) + len(rest) == len(sound)


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
def test_typing_for_real():
    """A window of our own, and real key presses in it."""
    import tkinter
    root = tkinter.Tk()
    root.title("Cheddar test window")
    box = tkinter.Text(root)
    box.pack()
    root.attributes("-topmost", True)

    def settle(n=30):
        for _ in range(n):
            root.update()
            root.after(10)
    settle()
    root.focus_force()
    box.focus_force()
    settle()
    if keys.front()[1] != "Cheddar test window":
        keys.focus(int(root.frame(), 16))
        settle()
    window, title, program = keys.front()
    if title != "Cheddar test window":
        root.destroy()
        pytest.skip("this machine doesn't let a window come to the front")
    keys.write("Hello, γεια! 🧀 100%")
    settle()
    typed = box.get("1.0", "end-1c")
    keys.erase(3)
    settle()
    shorter = box.get("1.0", "end-1c")
    keys.press("ctrl", "a")
    keys.press("backspace")
    settle()
    empty = box.get("1.0", "end-1c")
    picture = keys.grab(window)
    root.destroy()
    assert "python" in program.lower()
    assert typed.startswith("Hello, γεια!") and typed.endswith("100%")
    assert shorter == typed[:-3] and len(empty) <= 1
    assert picture is not None and picture.shape[2] == 3


def test_asked_can_be_written_down():
    assert Asked("discord", "Fame", "hi").app in messages.APPS


# -- people whose name nobody can say ------------------------------------------------------------------------------------------------------------


MIKE = "@MikeWasOutSki - Discord"


@pytest.mark.parametrize("said", ["message mikewasoutski09 on Discord and say hop on deadlock", "message mikewasoutski09 and say hop on deadlock on Discord", "message Mike was out ski zero nine on Discord: hop on deadlock"])
def test_a_user_name_is_the_same_person(typing, said):
    typing.screen.after = MIKE
    assert typing.say(said).endswith(": hop on deadlock. Send it?") and "mikewasoutski09" in typing.screen.did
    assert typing.say("yes") == "Sent."


def test_the_list_of_chats_says_how_it_is_written(typing):
    typing.screen.after = MIKE
    typing.writer.read = lambda picture: [("Friends", (0.1, 0.1, 0.2, 0.12)), ("MikeWasOutSki", (0.1, 0.2, 0.3, 0.22)), ("Mike was out skiing", (0.4, 0.5, 0.7, 0.55))]
    assert typing.say("message Mike was at ski on Discord: hop on").startswith("To Mike was at ski: hop on.")
    assert "MikeWasOutSki" in typing.screen.did


def test_another_name_is_asked_about_once(typing):
    typing.screen.after = "@Skiman - Discord"
    assert typing.say("message Mike on Discord: hop on") == "Discord opened Skiman. Is that Mike?" and "hop on" not in typing.screen.did
    typing.screen.after = "@Skiman - Discord"
    assert typing.say("yes") == "To Mike: hop on. Send it?" and typing.say("yes") == "Sent."
    typing.screen.after = "@Skiman - Discord"
    assert typing.say("message Mike on Discord: again") == "To Mike: again. Send it?"
    typing.say("no")
    typing.screen.after = "@Somebody - Discord"
    typing.say("message Ana on Discord: hop on")
    assert typing.say("no") == "Okay, I haven't typed anything."


def test_a_server_is_nobody(typing):
    typing.screen.after = "#general | My server - Discord"
    assert "instead of Fame" in typing.say("message Fame on Discord: hello")


def test_him_is_whoever_was_open(typing):
    typing.screen.after = MIKE
    assert typing.say("message mikewasoutski09 on Discord") == "Here is mikewasoutski09. What should I write?"
    typing.screen.after = MIKE
    assert typing.say("Hop on Deadlock") == "To mikewasoutski09: Hop on Deadlock. Send it?"
    typing.say("send it")
    for said, words in (("tell him you're so gay", "you're so gay"), ("say I'm waiting", "I'm waiting"), ("write him that dinner is ready", "dinner is ready"), ("message him: come on", "come on")):
        typing.screen.after = MIKE
        assert typing.say(said) == f"To mikewasoutski09: {words}. Send it?"
        typing.say("yes")
    typing.screen.after = MIKE
    assert typing.say("message mikewasoutski09 and say one more") == "To mikewasoutski09: one more. Send it?"


def test_no_chat_no_him(typing):
    typing.a._ask_claude = lambda *a: Reply("CLAUDE")
    assert typing.say("tell him I'm late") == "CLAUDE"


@pytest.mark.parametrize("a, b, same", [("mikewasoutski09", "MikeWasOutSki", True), ("mike.was_out ski", "MikeWasOutSki", True), ("Fame", "Famous Fred", False), ("Mike", "Mika", False), ("ana1", "ana2", True), ("1234", "5678", False)])
def test_names_and_user_names(a, b, same):
    assert messages.alike(a, b) is same
