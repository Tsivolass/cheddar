"""What a release on GitHub consists of besides the installer: the wheel, and update.json, which every Cheddar looks at.

    python tools/release.py FOLDER      writes update.json and notes.md next to the wheel in FOLDER
"""

import hashlib
import json
import re
import sys
from pathlib import Path


def news(version):
    """What NEWS.md says about a version."""
    words = (Path(__file__).parent.parent / "NEWS.md").read_text("utf-8")
    found = re.search(rf"^## {re.escape(version)}\n(.*?)(?=^## |\Z)", words, re.M | re.S)
    if not found:
        raise SystemExit(f"NEWS.md says nothing about version {version}.")
    return found[1].strip()


def describe(wheel, notes):
    return {"version": wheel.name.split("-")[1], "file": wheel.name, "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(), "notes": notes}


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    wheel, = folder.glob("cheddar-*.whl")
    version = wheel.name.split("-")[1]
    (folder / "update.json").write_text(json.dumps(describe(wheel, news(version)), indent=1), "utf-8")
    (folder / "notes.md").write_text(news(version) + "\n\n**Windows:** download and open `Cheddar-Setup.exe`. A Cheddar that is already installed "
                                     "updates itself, or press Update on its Settings page.\n", "utf-8")
    print(version)
