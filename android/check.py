"""Cheddar's app on a real Android: pairs, rings on the lock screen, talks, calls, finds its way back, and survives a restart of the phone.

Needs an emulator that runs, `adb`, and cheddar/phone.apk:  pytest -s android/check.py
Pictures of what the screen showed are left in android/seen/.
"""

import base64
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import cv2
import numpy as np
import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "tests"))

from cheddar import CheddarError, handset, pocket  # noqa: E402
from conftest import store  # noqa: E402, F401
from test_calls import two  # noqa: E402, F401
from test_ringing import BLOCK, home, soon  # noqa: E402, F401

APP = "app.cheddar.phone"


def adb(*words, check=True, binary=False):
    done = subprocess.run(["adb", *words], capture_output=True, timeout=180)
    if check and done.returncode:
        raise AssertionError(f"adb {words}: {done.stdout} {done.stderr}")
    return done.stdout if binary else done.stdout.decode(errors="replace")


def shell(words, check=True):
    return adb("shell", words, check=check)


def until(what, seconds=40, why="it never happened"):
    end = time.time() + seconds
    while time.time() < end:
        found = what()
        if found:
            return found
        time.sleep(0.3)
    see("failed")
    print(shell("dumpsys activity activities | grep -A12 -i 'cheddar' | head -60; dumpsys window windows | grep -i 'Window #' | head -20; cat /sdcard/ui.xml | head -c 3000", check=False))
    print(adb("logcat", "-d", "-t", "4000", "AndroidRuntime:E", "ActivityManager:W", "WindowManager:W", "ActivityTaskManager:I", "chromium:I", "Cheddar:V", "AudioRecord:V", "AudioTrack:W", "*:S", check=False)[-3000:])
    print(adb("logcat", "-d", "AndroidRuntime:E", "Cheddar:V", "*:S", check=False)[-5000:])
    print(shell("logcat -d | grep -iE 'interrupt|full.?screen|wakefulness|waking|CallActivity|heads.?up' | tail -60; dumpsys power | grep -iE 'wakefulness=|mHolding'; "
                "dumpsys notification | grep -iE 'zen|mInterruptionFilter' | head", check=False)[-9000:])
    raise AssertionError(why)


def see(name):
    (HERE / "seen").mkdir(exist_ok=True)
    png = adb("exec-out", "screencap", "-p", binary=True)
    (HERE / "seen" / f"{name}.png").write_bytes(png)
    picture = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    if picture is not None:         # small, into the log too
        print("PIC", name, base64.b64encode(cv2.imencode(".jpg", cv2.resize(picture, None, fx=0.3, fy=0.3, interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 60])[1]).decode())


def where(words):
    """The middle of what says these words on the screen."""
    for windows in ("", "--windows "):      # the one in front, then all of them: a call while the phone is used is a banner over it
        shell(f"rm -f /sdcard/ui.xml; uiautomator dump {windows}/sdcard/ui.xml", check=False)
        found = re.findall(r' text="([^"]*)"[^>]*?bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', shell("cat /sdcard/ui.xml", check=False))
        for text, a, b, c, d in reversed(found):        # the last one: Home is also at the top of the page
            if text.casefold() == words.casefold():
                return (int(a) + int(c)) // 2, (int(b) + int(d)) // 2


def press(words, seconds=40):
    x, y = until(lambda: where(words), seconds, f"nothing on the screen says {words}")
    shell(f"input tap {x} {y}")


def allow():
    """What a person says yes to when they open the app for the first time."""
    for permission in ("RECORD_AUDIO", "POST_NOTIFICATIONS", "ACCESS_FINE_LOCATION", "ACCESS_COARSE_LOCATION", "ACCESS_BACKGROUND_LOCATION"):
        shell(f"pm grant {APP} android.permission.{permission}")
    shell(f"pm grant {APP} android.permission.BLUETOOTH_CONNECT", check=False)      # older ones don't know it


@pytest.fixture(autouse=True)
def impatient(monkeypatch):
    """Cheddar asks a phone every two minutes whether it is still there, for its battery, and waits five. Not here."""
    monkeypatch.setattr(handset, "ALIVE", 8)
    monkeypatch.setattr(handset, "GONE", 25)


def the_app_itself(home, lines, asked):  # noqa: F811
    """GPS, widgets, messages, and a photo from another app."""
    places, store = home.a.tools.whereabouts, home.a.store          # noqa: F811
    print("-- GPS")
    adb("emu", "geo", "fix", "23.0", "38.0")
    press("Places")
    press("GPS on this phone")
    until(places.sharing, why="GPS doesn't go on")
    phone = lines.rows()[0]["id"]

    def here(lon, lat=38.0):
        adb("emu", "geo", "fix", str(lon), str(lat))
        places._ask(phone, 3)
        return places.spots.get(phone)
    spot = until(lambda: here(23.0), 90, "it doesn't say where it is")
    print("it is at", spot)
    assert abs(spot.lat - 38) < 0.01 and abs(spot.lon - 23) < 0.01
    assert places.save("home") == "Okay, this is home."
    try:
        until(lambda: not here(23.05).place, 200, "it doesn't leave")      # it takes two looks, and an emulator has a new position every 45 seconds
    finally:
        print(places.spots, bool(lines.here()), shell("date +%s; dumpsys location | grep -iE 'cheddar|last location|last mock|enabled=|gps provider|fused provider' | head -50", check=False)[-6000:])
    shell(f"am start -W -n {APP}/.MainActivity")        # an emulator's status bar can crash, and then the home screen is in front
    press("Places")
    until(lambda: where("Home"), why="the place isn't on the page")
    see("2-places")

    print("-- widgets")
    said, pocket_ = [], home.a.tools.pocket
    store.set_state("shopping", ["milk", "eggs"])
    pocket_.choose(["Movie time", "What's on today"])
    pocket_._carry_out = lambda line, words: said.append(words)
    pocket_.tick(now=True)
    for which, name in (("Talk", "talk"), ("At a glance", "overview"), ("Shopping list", "shopping"), ("My buttons", "mine")):
        shell(f"am start -W -n {APP}/.MainActivity")
        press("More")
        press(which)
        until(lambda: where("Add automatically") or where("Add to home screen") or where("Add"), why="the home screen doesn't offer it")
        see(f"2-widget-{name}")
        press(next(w for w in ("Add automatically", "Add to home screen", "Add") if where(w)))
        time.sleep(2)
    shell("input keyevent HOME")
    press("Movie time")         # the last one: the home screen shows the page that it is on
    until(lambda: said, why="the widget's button does nothing")
    assert said == ["Movie time"]
    see("2-buttons")
    seen = set()

    def look():
        seen.update(w for w in ("Guard off", "milk&#10;eggs") if where(w))
        if where("Guard off"):
            return len(seen) == 2
        shell("input swipe 200 1100 900 1100 200")      # to the page before
        time.sleep(1)
    until(look, why="the widgets aren't on the home screen")
    see("2-home-screen")
    press("Guard off")
    until(lambda: store.get_state("guard", False), why="the widget doesn't switch the guard on")
    until(lambda: where("Guard on"), why="the widget doesn't show it")
    see("2-guard-on")
    press("Talk")
    until(lambda: "cheddar" in asked, why="the widget doesn't call Cheddar")
    time.sleep(2)
    see("2-talk")

    print("-- a message")
    home.phones._alerted("done", "Time to leave.")
    shell("cmd statusbar expand-notifications")
    until(lambda: where("Time to leave."), why="there is no notification")
    see("2-message")
    shell("cmd statusbar collapse")

    print("-- a photo from another app")
    photo = HERE / "photo.jpg"
    cv2.imwrite(str(photo), np.random.default_rng(0).integers(0, 255, (300, 400, 3), np.uint8))
    adb("push", str(photo), "/sdcard/Pictures/photo.jpg")
    shell("content call --method scan_volume --uri content://media --arg external_primary", check=False)
    number = until(lambda: re.findall(r"_id=(\d+)", shell("content query --uri content://media/external/images/media --projection _id", check=False)), why="Android doesn't find the photo")[-1]
    picture = f"content://media/external/images/media/{number}"        # an app that shares gives the permission with it. `am` only does for -d
    print(shell(f"am start -W -n {APP}/.MainActivity -a android.intent.action.SEND -d {picture} -t image/jpeg --eu android.intent.extra.STREAM {picture} --grant-read-uri-permission"))
    time.sleep(2)
    see("2-sharing")
    until(lambda: where("Remember this"), why="the page doesn't get the photo")
    see("2-shared")
    press("Remember this")
    until(lambda: home.a.tools.pocket.photos.rows(), why="the photo isn't kept")
    press("Close")

    print("-- a link and a file from another app")
    part = home.a.tools.onthego
    part.folder = lambda: HERE / "files"
    shell(f"am start -W -n {APP}/.MainActivity -a android.intent.action.SEND -t text/plain --es android.intent.extra.TEXT https://example.com/page")
    until(lambda: where("Open the link"), why="the page doesn't get the link")
    see("2-link")
    press("Close")
    (HERE / "plan.txt").write_text("A plan.")
    adb("push", str(HERE / "plan.txt"), "/sdcard/Download/plan.txt")
    shell("content call --method scan_volume --uri content://media --arg external_primary", check=False)
    number = until(lambda: re.findall(r"_id=(\d+)", shell("content query --uri content://media/external/file --projection _id --where \"_display_name='plan.txt'\"", check=False)), why="Android doesn't find the file")[-1]
    plan = f"content://media/external/file/{number}"
    print(shell(f"am start -W -n {APP}/.MainActivity -a android.intent.action.SEND -d {plan} -t text/plain --eu android.intent.extra.STREAM {plan} --grant-read-uri-permission"))
    until(lambda: (HERE / "files" / "plan.txt").exists(), why="the file doesn't arrive")
    assert (HERE / "files" / "plan.txt").read_text() == "A plan."

    print("-- SOS")
    helped, friend = [], home.tsiv.friend["id"]
    home.fame.link.parts["sos"] = lambda who, what: (helped.append(what), ("answered", {}))[1]
    store.set_state("sos to", friend)
    shell(f"am force-stop {APP}")
    shell(f"am start -W -n {APP}/.MainActivity")
    x, y = until(lambda: where("SOS"), 60, "there is no SOS")
    see("2-sos")
    until(lines.here)
    shell(f"input swipe {x} {y} {x} {y} 3600")
    until(lambda: helped, why="nobody hears the SOS")
    until(lambda: friend in asked, why="it doesn't call the friend")
    print("they got", helped)
    time.sleep(2)
    see("2-sos-call")
    if where("Hang up"):
        press("Hang up")
    until(lambda: home.tsiv.calls.call is None, why="the call to the friend doesn't end")

    print("-- without internet")
    store.set_state("shopping", [])
    shell(f"am force-stop {APP}")
    shell("svc wifi disable; svc data disable")
    shell(f"am start -W -n {APP}/.MainActivity")
    press("Say it now: buy milk", 90)
    shell("input text buy%smilk")
    see("2-offline")
    shell("input keyevent BACK")
    press("Keep it for later")
    time.sleep(1)
    assert not store.get_state("shopping")      # it isn't there yet
    shell("svc wifi enable; svc data enable")
    until(lambda: store.get_state("shopping") == ["milk"], 120, "what was typed without internet doesn't arrive")
    until(lines.here, 60)
    shell(f"am start -W -n {APP}/.MainActivity")
    press("Try again") if where("Try again") else None


def test_the_app(impatient, home):  # noqa: F811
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
    lines.start()       # from now on it asks
    app.open_at("10.0.2.2")
    file = HERE / "signed.apk"
    file.write_bytes(urllib.request.urlopen(f"http://127.0.0.1:{app.port}/cheddar.apk", timeout=60).read())
    adb("uninstall", APP, check=False)
    print(adb("install", str(file)))
    allow()
    shell(f"cmd deviceidle whitelist +{APP}")

    print(shell(f"am start -W -a android.intent.action.VIEW -d 'cheddar://pair?host=10.0.2.2:{app.port}&key={app.key}'"))
    until(lambda: where("Connect"), 60, "it doesn't ask")
    see("1-pair")
    assert not lines.here()
    press("Connect")
    until(lines.here, why="the app doesn't connect")
    print("connected as", lines.rows())
    until(lambda: where("Talk"), 60, "the page doesn't open in the app")
    time.sleep(2)
    see("2-page")
    the_app_itself(home, lines, asked)

    print("-- it rings while the phone is locked")
    shell("input keyevent HOME")
    shell("input keyevent SLEEP")
    time.sleep(3)
    began = time.time()
    assert home.a.handle("call my phone").text == "Calling your phone."
    until(lambda: where("Answer"), why="it doesn't ring on the lock screen")
    print(f"on the screen after {time.time() - began:.1f} s")
    see("3-ringing")
    press("Answer")
    call = until(lambda: home.tsiv.calls.call, why="there is no call")
    time.sleep(1)
    see("3-answered")
    until(lambda: home.tsiv.speakers, 15, "nobody talks")
    time.sleep(3)
    see("4-talking")
    print("-- sound, both ways")
    shell(f"dumpsys activity services {APP} | grep -i foreground")
    print(shell(f"dumpsys activity services {APP} | grep -iE 'isForeground|types'", check=False))
    before = call.phone_heard = getattr(home.tsiv.speakers[0].playing, "count", 0)
    print("waiting to be played at home:", before)
    recording = shell(f"dumpsys audio | grep -iE 'rec (start|update)|pack:{APP}' | tail -5", check=False)       # Android has no "\\|"
    print(recording)
    assert APP in recording, "the microphone isn't used"
    home.tsiv.voice.say(__import__("numpy").random.default_rng(1).normal(0, 0.1, 32000).astype("float32"))
    press("Mute")
    until(lambda: where("Muted"))
    press("Speaker")
    see("5-muted")
    press("Hang up")
    until(lambda: home.tsiv.calls.call is None, why="hanging up doesn't end it")

    print("-- decline, while the phone is used")
    time.sleep(3)
    home.a.handle("call my phone")
    until(lambda: where("Decline"), why="no banner")
    see("5-banner")
    press("Decline")
    until(lambda: home.tsiv.calls.call is None, why="declining doesn't end it")

    print("-- the phone calls home")
    time.sleep(3)
    shell("input keyevent WAKEUP")
    shell("wm dismiss-keyguard")
    shell(f"am start -W -n {APP}/.MainActivity")
    press("Calls", 60)
    press("Call Home")
    until(lambda: home.tsiv.calls.call, why="the phone's call doesn't arrive")
    see("6-calling")
    home.a.handle("answer")
    until(lambda: where("Mute"), why="nobody talks")
    print("-- the line breaks off in the middle of it")
    call, line = home.tsiv.calls.call, lines.here()[0]
    line.socket.close()         # as when the phone goes from one network to another
    until(lambda: lines.here() and lines.here()[0] is not line, 20, "it doesn't come back")
    count = home.tsiv.speakers[-1].playing.count
    until(lambda: home.tsiv.speakers[-1].playing.count > count + 8000, 20, "nothing is heard after the line broke off")
    assert home.tsiv.calls.call is call, "it isn't the same call"
    home.a.handle("hang up")
    until(lambda: not where("Mute"), why="the phone doesn't notice that it's over")

    print("-- without a network, and back")
    shell("svc wifi disable")
    shell("svc data disable")
    until(lambda: not lines.here(), 60, "the line should be gone")
    shell("svc wifi enable")
    shell("svc data enable")
    began = time.time()
    until(lines.here, 90, "it doesn't find its way back")
    print(f"back after {time.time() - began:.1f} s")

    print("-- a new start of the phone")
    adb("reboot")
    until(lambda: not lines.here(), 60, "the line should be gone")
    adb("wait-for-device")
    until(lambda: shell("getprop sys.boot_completed", check=False).strip() == "1", 240, "the phone doesn't start")
    until(lines.here, 180, "after a new start it doesn't connect by itself")
    allow()     # Android takes a while to save this, and has forgotten it if the phone starts anew before. Without it the screen stays dark
    shell("input keyevent SLEEP")
    time.sleep(3)
    assert "ring" in home.a.handle("find my phone").text.lower()
    until(lambda: where("Answer"), 60, "it doesn't ring after a new start")
    see("7-found")
    print(shell("dumpsys audio | grep -A3 'STREAM_ALARM' | head -5", check=False))
    press("Decline")

    print("-- removed")
    time.sleep(2)
    lines.remove(lines.rows()[0]["id"])
    until(lambda: APP not in shell(f"dumpsys activity services {APP} | grep ServiceRecord", check=False), why="it still runs")
    assert "FATAL" not in adb("logcat", "-d", "AndroidRuntime:E", "*:S")
