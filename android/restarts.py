"""Temporary: starts the phone anew again and again, rings it, and writes down what it does each second."""

import os
import re
import threading
import time
import urllib.request

from check import APP, HERE, adb, home, impatient, press, see, shell, store, two, until, where  # noqa: F401

LOOK = ("dumpsys power | grep -m1 mWakefulness=; dumpsys window | grep -m2 -E 'mCurrentFocus|isKeyguardShowing'; dumpsys notification --noredact | grep -c 'NotificationRecord.*cheddar.*calls'; "
        "dumpsys activity activities | grep -m1 topResumedActivity; rm -f /sdcard/ui.xml; uiautomator dump /sdcard/ui.xml 2>&1; grep -c Answer /sdcard/ui.xml; "
        "rm -f /sdcard/ui.xml; uiautomator dump --windows /sdcard/ui.xml 2>&1; grep -c Answer /sdcard/ui.xml")


def test_restarts(impatient, home):  # noqa: F811
    app, lines = home.app, home.phones.lines
    lines.start()
    app.open_at("10.0.2.2")
    file = HERE / "signed.apk"
    file.write_bytes(urllib.request.urlopen(f"http://127.0.0.1:{app.port}/cheddar.apk", timeout=60).read())
    adb("install", str(file))
    for permission in ("RECORD_AUDIO", "POST_NOTIFICATIONS"):
        shell(f"pm grant {APP} android.permission.{permission}")
    shell(f"cmd deviceidle whitelist +{APP}")
    shell(f"am start -W -a android.intent.action.VIEW -d 'cheddar://pair?host=10.0.2.2:{app.port}&key={app.key}'")
    until(lambda: where("Connect"), 60, "it doesn't ask")
    press("Connect")
    until(lines.here, why="the app doesn't connect")
    time.sleep(5)
    bad = 0
    kept = "/data/misc_de/0/apexdata/com.android.permission/runtime-permissions.xml"
    adb("root")
    adb("wait-for-device")
    began = time.time()
    if os.environ["WAITS"].strip() == "yes":
        until(lambda: shell(f"grep -c {APP} {kept}", check=False).strip() not in ("", "0"), 600, "it never keeps them")
    print("saved:", shell(f"grep -c {APP} {kept}; ls -l {kept}; date", check=False), f"after {time.time() - began:.0f} s")
    for n in range(3):
        adb("reboot")
        until(lambda: not lines.here(), 60, "the line should be gone")
        adb("wait-for-device")
        until(lambda: shell("getprop sys.boot_completed", check=False).strip() == "1", 240, "the phone doesn't start")
        booted = time.time()
        until(lines.here, 180, "after a new start it doesn't connect by itself")
        print(f"== {n}: connected {time.time() - booted:.1f} s after the start")
        print(shell(f"dumpsys package {APP} | grep -E 'POST_NOTIFICATIONS: granted|RECORD_AUDIO: granted'", check=False))
        shell("input keyevent SLEEP")
        time.sleep(3)
        began, seen, over = time.time(), None, []
        print("before:", " | ".join(shell(LOOK, check=False).split("\n")[:4]))
        began = time.time()
        assert "ring" in home.a.handle("find my phone").text.lower()
        call = next((x.call for x in lines.here() if x.call), None)

        def watch(call=call, began=began, over=over):
            while call and not call.over:
                time.sleep(0.1)
            over.append(time.time() - began)
        threading.Thread(target=watch, daemon=True).start()
        while time.time() - began < 30 and not over:
            asked = time.time() - began
            told = re.sub(r"\s+", " ", shell(LOOK, check=False).replace("\n", " | "))
            print(f"{asked:5.1f}-{time.time() - began:5.1f} here={len(lines.here())} {told}")
            if seen is None and re.search(r"ui\.xml \| [1-9]", told):
                seen = time.time() - began
                break
        print(f"== {n}: seen {seen}, over {over}, phone's clock {shell('date +%T').strip()}, here {time.strftime('%T', time.gmtime())}")
        see(f"r{n}")
        if seen is None:
            bad += 1
            print("-- events"); print(shell("logcat -d -v time -b events | grep -iE 'cheddar|fullscreen|screen_toggled|power_' | tail -60", check=False)[-9000:])
            print("-- systemui"); print(shell("dumpsys activity service com.android.systemui/.SystemUIService | grep -iE 'cheddar|fsi|full.?screen|snooze' | tail -80", check=False)[-16000:])
            print("-- notification"); print(shell(f"dumpsys notification --noredact | grep -iE -A25 'pkg={APP}' | head -90; dumpsys notification | grep -iE 'zen|filter|listeners|effects' | head -20; "
                                                   f"appops get {APP}; settings get global device_provisioned; settings get secure user_setup_complete; dumpsys deviceidle | grep -iE 'mState|mLight' | head; dumpsys power | grep -iE 'wakefulness|proximity|mBootCompleted|dream' | head -20", check=False)[-9000:])
        if not over:
            press("Decline") if seen else call.close()
        time.sleep(3)
    print("not seen:", bad)
