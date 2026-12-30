"""Temporary: which setting keeps iOS from giving more than one position."""
import time

from check import APP, HERE, home, simctl, store, two, until  # noqa: F401

from cheddar import pocket


def test_trials(home):  # noqa: F811
    app, lines = home.app, home.phones.lines
    for part in pocket.add(home.a, home.phones.kit):
        part.start()
    app.open_at("127.0.0.1")
    simctl("install", "booted", str(HERE / "Cheddar.app"))
    for p in ("microphone", "location-always"):
        simctl("privacy", "booted", "grant", p, APP)
    print(simctl("list", "runtimes"))
    pair = f"cheddar://pair?host=127.0.0.1:{app.port}&key={app.key}"
    simctl("launch", "--terminate-running-process", "booted", APP, "-pair", pair)
    until(lines.here)
    places = home.a.tools.whereabouts
    for trial in ("", "s", "k", "b", "q", "r", "clear", "home"):
        simctl("location", "booted", "set", "38.0,23.0")
        simctl("launch", "--terminate-running-process", "booted", APP, "-gps", "YES", "-trial", trial)
        time.sleep(9)
        phone = lines.rows()[0]["id"]
        if trial == "clear":
            simctl("location", "booted", "clear")
            time.sleep(1)
        if trial == "home":
            simctl("launch", "booted", "com.apple.Preferences")
        simctl("location", "booted", "set", "38.0,23.05")
        for _ in range(3):
            places._ask(phone, 3)
        a = places.spots.get(phone)
        simctl("location", "booted", "start", "--speed=300", "--interval=1", "38.0,23.10", "38.0,23.20")
        for _ in range(3):
            places._ask(phone, 3)
            time.sleep(1)
        b = places.spots.get(phone)
        said = [line[24:].split(")")[-1].strip() for line in simctl("spawn", "booted", "log", "show", "--last", "40s", "--style", "compact", "--predicate", 'eventMessage BEGINSWITH "position"', check=False).splitlines()[1:]]
        print("TRIAL", trial or "none", "after set:", a and a.lon, "after start:", b and b.lon, "|", " ; ".join(said)[:900])
    print(simctl("spawn", "booted", "log", "show", "--last", "1m", "--style", "compact", "--predicate", f'process == "locationd" AND eventMessage CONTAINS "{APP}"', check=False)[-6000:])
