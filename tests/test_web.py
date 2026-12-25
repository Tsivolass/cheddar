"""The web pages, as far as they can be checked without a browser."""

import re
from importlib import resources

import pytest

from cheddar import api, server

WEB = resources.files("cheddar").joinpath("web")
PAGES = {"index": "app", "memory": "memory", "settings": "settings"}
SERVED = {*api.READS, *api.WRITES, "/api/state", "/api/say", "/api/frame", "/api/audio", "/api/still/", "/api/speech/"}
# Agreed on, but not in the server yet. Remove them from here once they are.
COMING = {"/api/listen", "/api/settings", "/api/guard", "/api/face/learn", "/api/face/forget", "/api/friends/on", "/api/friends/invite",
          "/api/friends/accept", "/api/friends/share", "/api/friends/remove", "/api/friends/ask", "/api/backup"}


def source(name):
    return WEB.joinpath(name).read_text(encoding="utf-8")


@pytest.mark.parametrize("page", PAGES)
def test_pages_obey_the_content_security_policy(page):
    html = source(f"{page}.html")
    assert not re.search(r"\sstyle=|\son\w+=|<style|<script>|https?://", html)
    for path in re.findall(r'(?:src|href)="(/[^"#]*)', html):
        assert path in server.PAGES or path == "/stream"


@pytest.mark.parametrize("page, script", PAGES.items())
def test_scripts_only_look_for_what_is_on_their_page(page, script):
    there = re.findall(r'\sid="([^"]+)"', source(f"{page}.html"))
    assert len(there) == len(set(there))
    assert set(re.findall(r'\$\("([^"]+)"\)', source(f"{script}.js") + source("shared.js"))) <= set(there)


def test_names_from_elsewhere_never_become_markup():
    for name in ("app.js", "shared.js", "memory.js", "settings.js"):
        assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(", source(name)), name


def test_everything_the_pages_ask_for_exists():
    used = set()
    for name in ("app.js", "shared.js", "memory.js", "settings.js"):
        used |= set(re.findall(r'"(/api/[a-z/]+)', source(name)))
    assert used <= SERVED | COMING
