"""Cheddar's app in the iPhone simulator of a Mac: pairs, shows the page, rings, talks, and calls home.

Needs a simulator that runs, and the app for it:  ios/build.sh ios/Cheddar.app && pytest -s ios/check.py
The simulator has no real calls (CallKit), so how iOS shows them can only be tried on an iPhone. Pictures are left in ios/seen/.
"""

import base64
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "tests"))

import cv2  # noqa: E402

from cheddar import CheddarError, pocket  # noqa: E402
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
    file = HERE / "seen" / f"{name}.png"
    simctl("io", "booted", "screenshot", str(file))
    picture = cv2.imread(str(file))
    if picture is not None:         # small, into the log too
        print("PIC", name, base64.b64encode(cv2.imencode(".jpg", cv2.resize(picture, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 60])[1]).decode())


def stuck():
    """What the app's main thread is doing just now. A simulated app is a program of this Mac."""
    pid = subprocess.run(["pgrep", "-nx", "Cheddar"], capture_output=True, text=True).stdout.strip()
    said = subprocess.run(["sample", pid, "1", "-mayDie"], capture_output=True, text=True, timeout=60).stdout
    main = said[said.find("Call graph:"):].split("Thread_", 2)
    print("SAMPLE", pid, "\n".join(("Thread_" + main[1]).splitlines()[:70]) if len(main) > 1 else said[-500:])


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
    for part in pocket.add(home.a, home.phones.kit):
        part.start()
    asked, dial = [], lines.dial

    def dialled(line, to):
        asked.append(to)
        if to == "cheddar":     # there are no ears here
            raise CheddarError("I heard you.")
        dial(line, to)
    lines.dial = dialled
    app.open_at("127.0.0.1")
    simctl("install", "booted", str(HERE / "Cheddar.app"))
    simctl("privacy", "booted", "grant", "microphone", APP)
    simctl("privacy", "booted", "grant", "location-always", APP)
    parts = simctl("spawn", "booted", "pluginkit", "-m", "-p", "com.apple.widgetkit-extension", check=False)
    print("widgets:", parts)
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
    simctl("launch", "--terminate-running-process", "booted", APP, "-dial", "home", "-network", "YES")
    until(lambda: home.tsiv.calls.call, why="the phone's call doesn't arrive")
    see("5-calling")
    stuck()
    print("answer:", home.a.handle("answer").text)
    time.sleep(9)       # in the meantime the phone thinks that its network has changed
    see("6-talking")
    stuck()
    print(simctl("spawn", "booted", "log", "show", "--last", "1m", "--style", "compact", "--predicate", 'eventMessage BEGINSWITH "line "', check=False)[-3000:])
    lasted = bool(home.tsiv.calls.call)
    home.a.handle("hang up")
    until(lambda: home.tsiv.calls.call is None, why="hanging up doesn't end it")
    print("the call lasted" if lasted else "THE CALL ENDED BY ITSELF")

    print("-- GPS")
    places, launch = home.a.tools.whereabouts, ("launch", "--terminate-running-process", "booted", APP)
    simctl("location", "booted", "set", "38.0,23.0")
    simctl(*launch, "-gps", "YES")
    until(places.sharing, why="GPS doesn't go on")
    phone = lines.rows()[0]["id"]

    def here():
        places._ask(phone, 3)
        return places.spots.get(phone)
    spot = until(here, 90, "it doesn't say where it is")
    print("it is at", spot)
    assert abs(spot.lat - 38) < 0.01 and abs(spot.lon - 23) < 0.01
    assert places.save("home") == "Okay, this is home."
    until(lambda: here().place == "home", 30, "it isn't at home")
    simctl("location", "booted", "start", "--speed=300", "--interval=1", "38.0,23.0", "38.0,23.05")        # four kilometres, in a hurry
    try:
        until(lambda: not here().place, 120, "it doesn't leave")
    finally:
        print(places.spots, simctl("spawn", "booted", "log", "show", "--last", "4m", "--style", "compact", "--predicate", 'eventMessage BEGINSWITH "position"', check=False)[-3000:])

    print("-- what the widgets open")
    simctl(*launch, "-open", "cheddar://guard")
    until(lambda: home.a.store.get_state("guard", False), why="the guard doesn't go on")
    time.sleep(3)
    see("7-guard")
    simctl(*launch, "-open", "cheddar://talk")
    until(lambda: "cheddar" in asked, why="it doesn't call Cheddar")
    simctl(*launch, "-open", "cheddar://photo")
    time.sleep(12)
    see("8-photo")

    print("-- what was typed without internet, and a file")
    home.a.tools.onthego.folder = lambda: HERE / "files"
    simctl(*launch, "-say", "buy milk", "-send", "plan.txt")
    until(lambda: home.a.store.get_state("shopping") == ["milk"], why="what was typed doesn't arrive")
    until(lambda: (HERE / "files" / "plan.txt").exists(), why="the file doesn't arrive")
    time.sleep(2)
    see("9-file")
    simctl(*launch)
    until(lines.here)
    home.phones._alerted("done", "Time to leave.")
    time.sleep(3)
    see("9-message")

    print("-- Cheddar takes the phone off its list")
    until(lines.here)
    lines.remove(lines.rows()[0]["id"])
    time.sleep(3)
    see("10-removed")
    assert lasted, "the call home ended by itself"
