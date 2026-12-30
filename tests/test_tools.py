"""What the parts of 3.1.6 share."""

import re
from pathlib import Path

import pytest
from test_records import web  # noqa: F401  (a fixture)

from cheddar import api, server, tools
from cheddar.commands import Assistant
from cheddar.store import GhostModeError

WEB = Path(server.__file__).parent / "web"
SCRIPTS = [f"tools-{m}.js" for m in tools.MODULES]


def test_a_shelf(store):
    a, b = tools.Shelf(store, "a"), tools.Shelf(store, "b")
    one = a.add({"name": "Κλειδί", "n": 1}, b"\xff\xd8 a picture")
    two = a.add({"name": "two"})
    b.add({"name": "other"})
    assert [r["name"] for r in a.rows()] == ["two", "Κλειδί"] and len(b.rows()) == 1
    path = store.snapshot_path(a.get(one)["picture"])
    store._sweep()
    assert path.is_file()
    assert a.change(one, n=2) and a.get(one)["n"] == 2 and a.get(one)["name"] == "Κλειδί" and not a.change(99, n=1) and not b.change(one, n=3)
    store.ghost = True
    with pytest.raises(GhostModeError):
        a.add({"name": "three"})
    assert a.remove(one) == 1 and not path.exists() and a.remove() == 1 and a.rows() == [] and len(b.rows()) == 1 and two
    store.forget_everything()
    assert not b.rows()


def test_parts_that_were_not_added(cheddar):
    assert isinstance(cheddar, Assistant) and cheddar.tools.whatever is None


def test_the_page_opens(web):  # noqa: F811
    for page in ("/tools", "/tools.js", *(f"/{s}" for s in SCRIPTS)):
        status, body = web("GET", page)
        assert status == 200 and body


def test_scripts_keep_to_their_page():
    html = (WEB / "tools.html").read_text(encoding="utf-8")
    assert not re.search(r"\sstyle=|\son\w+=|<style|<script>|https?://", html)
    there = re.findall(r'\sid="([^"]+)"', html)
    assert len(there) == len(set(there))
    for name in ("tools.js", *SCRIPTS):
        script = (WEB / name).read_text(encoding="utf-8")
        assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(", script), name
        assert set(re.findall(r'\$\("([^"]+)"\)', script)) <= set(there), name
        assert set(re.findall(r'"(/api/[a-z/-]+)', script)) <= {*api.READS, *api.WRITES, "/api/still/", "/api/speech/"}, name
        if name != "tools.js":
            assert not re.search(r"^(?:let|const|var|function|async function|class) ", script, re.M), f"{name}: put everything inside {{ }}"


def test_every_section_has_a_group():
    html = (WEB / "tools.html").read_text(encoding="utf-8")
    groups = re.split(r'<div id="[\w-]+" class="group" data-name="[A-Z][^"]+" hidden>', html)
    assert len(groups) == 8 and "<section" not in groups[0]
    style = (WEB / "style.css").read_text(encoding="utf-8")
    for name in re.findall(r'<div id="([\w-]+)" class="group"', html):
        assert f"#{name} " not in style, "a group must not get the looks of something else with its name"
    assert sorted(re.findall(r"<!-- (\w+) -->", html)) == sorted(re.findall(r"<!-- end of (\w+) -->", html)) == sorted(tools.MODULES)


def test_asking_something_by_myself(store):
    from types import SimpleNamespace

    from cheddar.commands import Assistant
    a, said, heard = Assistant(store), [], []
    bad = {"quiet": False, "playing": False}
    voice = SimpleNamespace(quiet=False, talk=SimpleNamespace(expect=heard.append))
    kit = tools.Kit(lambda words, quiet=False: said.append(words), None, lambda: voice, None, None, lambda: bad["quiet"], lambda: bad["playing"])
    for name in bad:
        bad[name] = True
        assert not tools.offer(a, kit, "Shall I?", lambda: "Done.")
        bad[name] = False
    assert not said and a.pending is None
    assert tools.offer(a, kit, "Shall I?", lambda: "Done.") and said == ["Shall I?"] and heard
    assert not tools.offer(a, kit, "And this?", lambda: "No."), "one question at a time"
    assert a.handle("yes").text == "Done." and a.pending is None
    a.pending = ("ask", 0, {})
    assert tools.offer(a, kit, "And this?", lambda: "No.", "Fine."), "the old question is long over"
    assert a.handle("no").text == "Fine."


def test_the_time_for_an_answer_begins_when_the_question_was_spoken(store, monkeypatch):
    from types import SimpleNamespace

    from cheddar import voice
    from cheddar.commands import Assistant
    now = [1000.0]
    monkeypatch.setattr(voice, "time", SimpleNamespace(time=lambda: now[0]))
    talk = voice.Conversation(Assistant(store), SimpleNamespace(), lambda text: None)
    talk.expect("Shall I?")
    now[0] += 30                    # something else was being said, and it took long
    assert talk.listening_until < now[0]
    talk.said("Something else.")
    assert talk.listening_until < now[0]
    talk.said("Shall I?")
    assert talk.listening_until == now[0] + voice.FOLLOW_UP
    now[0] += 60
    talk.said("Shall I?")
    assert talk.listening_until < now[0], "only once"


def test_the_colours_for_older_browsers_are_the_same():
    """The app on an Android phone that was never updated shows no colours otherwise."""
    style = (WEB / "style.css").read_text(encoding="utf-8")
    both = {name: (light, dark) for name, light, dark in re.findall(r"(--\w+): light-dark\((#\w+), (#\w+)\);", style)}
    old = style[style.index("@supports not"):]
    light, dark = (dict(re.findall(r"(--\w+): (#\w+);", part)) for part in old[:old.index("\n}\n")].split("@media"))
    assert len(both) == style.count("light-dark(#") - 1 > 10 and both == {name: (light[name], dark[name]) for name in light} and light.keys() == dark.keys()
