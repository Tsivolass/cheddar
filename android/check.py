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

from cheddar import handset  # noqa: E402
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
    for permission in ("RECORD_AUDIO", "POST_NOTIFICATIONS"):
        shell(f"pm grant {APP} android.permission.{permission}")


@pytest.fixture(autouse=True)
def impatient(monkeypatch):
    """Cheddar asks a phone every two minutes whether it is still there, for its battery, and waits five. Not here."""
    monkeypatch.setattr(handset, "ALIVE", 8)
    monkeypatch.setattr(handset, "GONE", 25)


def test_the_app(impatient, home):  # noqa: F811
    app, lines = home.app, home.phones.lines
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
    until(lambda: where("Cheddar's app") or where("Call"), 60, "the page doesn't open in the app")
    time.sleep(2)
    see("2-page")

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
    press("Home", 60)
    until(lambda: home.tsiv.calls.call, why="the phone's call doesn't arrive")
    see("6-calling")
    home.a.handle("answer")
    until(lambda: where("Mute"), why="nobody talks")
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
