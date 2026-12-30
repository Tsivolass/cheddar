"""Cheddar's app in the iPhone simulator of a Mac: pairs, shows the page, rings, talks, and calls home.

Needs a simulator that runs, and the app for it:  ios/build.sh ios/Cheddar.app && pytest -s ios/check.py
The simulator has no real calls (CallKit), so how iOS shows them can only be tried on an iPhone. Pictures are left in ios/seen/.
"""

import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "tests"))

from conftest import store  # noqa: E402, F401
from test_calls import two  # noqa: E402, F401
from test_ringing import home, soon  # noqa: E402, F401

APP = "app.cheddar.phone"


def simctl(*words, check=True):
    done = subprocess.run(["xcrun", "simctl", *words], capture_output=True, timeout=300, text=True)
    assert not check or not done.returncode, f"simctl {words}: {done.stdout} {done.stderr}"
    return done.stdout


def see(name):
    (HERE / "seen").mkdir(exist_ok=True)
    simctl("io", "booted", "screenshot", str(HERE / "seen" / f"{name}.png"))


def until(what, seconds=60, why="it never happened"):
    end = time.time() + seconds
    while time.time() < end:
        found = what()
        if found:
            return found
        time.sleep(0.3)
    see("failed")
    print(simctl("spawn", "booted", "log", "show", "--last", "2m", "--style", "compact", "--predicate", 'process == "Cheddar"', check=False)[-8000:])
    raise AssertionError(why)


def test_the_app(home):  # noqa: F811
    app, lines = home.app, home.phones.lines
    app.open_at("127.0.0.1")
    simctl("install", "booted", str(HERE / "Cheddar.app"))
    simctl("privacy", "booted", "grant", "microphone", APP)
    simctl("launch", "booted", APP)
    time.sleep(5)
    see("1-start")
    pair = f"cheddar://pair?host=127.0.0.1:{app.port}&key={app.key}"
    simctl("launch", "--terminate-running-process", "booted", APP, "-pair", pair, "-answer", "YES")
    until(lines.here, why="the app doesn't connect")
    print("connected as", lines.rows())
    time.sleep(8)
    see("2-page")

    print("-- it rings, and somebody answers")
    assert home.a.handle("call my phone").text == "Calling your phone."
    time.sleep(2)
    see("3-ringing")
    call = until(lambda: home.tsiv.calls.call, why="there is no call")
    until(lambda: home.tsiv.speakers, why="nobody talks")
    home.tsiv.voice.say(__import__("numpy").random.default_rng(1).normal(0, 0.1, 32000).astype("float32"))
    time.sleep(3)
    see("4-talking")
    assert home.tsiv.calls.call is call, "the call ended by itself"
    print("heard from the phone:", home.tsiv.speakers[0].playing.count)
    home.a.handle("hang up")
    until(lambda: home.tsiv.calls.call is None, why="hanging up doesn't end it")

    print("-- the phone calls home")
    simctl("launch", "--terminate-running-process", "booted", APP, "-dial", "home")
    until(lambda: home.tsiv.calls.call, why="the phone's call doesn't arrive")
    see("5-calling")
    home.a.handle("answer")
    time.sleep(3)
    see("6-talking")
    home.a.handle("hang up")
    until(lambda: home.tsiv.calls.call is None, why="hanging up doesn't end it")

    print("-- Cheddar takes the phone off its list")
    until(lines.here)
    lines.remove(lines.rows()[0]["id"])
    time.sleep(3)
    see("7-removed")
