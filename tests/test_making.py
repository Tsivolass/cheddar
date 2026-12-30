"""What did I break, missing pieces, translating a game and testing its balance, on small Unity projects made here."""

import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import voice
from test_actions import FakeComputer
from test_api import ok
from test_brain import brain, message, words  # noqa: F401  (brain is a fixture)
from test_records import web  # noqa: F401

from cheddar import CheddarError, balance, broke, gametexts, making, nightbuild, pc, scenecheck, tools, unity, unityfiles
from cheddar.actions import Hands
from cheddar.commands import Assistant
from cheddar.store import GhostModeError

DAY = 86400
git = pytest.mark.skipif(not shutil.which("git"), reason="needs git")


def write(root, name, content, at=None):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n") if isinstance(content, str) else path.write_bytes(content)
    if at:
        os.utime(path, (at, at))
    return path


def run_git(project, *args, at=None):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    if at:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = f"@{int(at)} +0000"
    subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True, env=env)


PLAYER = """using UnityEngine;

public class PlayerMove : MonoBehaviour
{
    public Health health;

    void Update()
    {
        health.TakeDamage(1);
    }
}
"""
HEALTH = """using UnityEngine;

public class Health : MonoBehaviour
{
    public void TakeDamage(int n)
    {
    }
}
"""
ENEMY = """using UnityEngine;

public class Enemy : MonoBehaviour
{
    Transform target;

    void Update()
    {
        // GameObject.Find("x") in a comment costs nothing
        Debug.Assert(target != null, "Find me");
    }
}
"""


class Computer(FakeComputer):
    def __init__(self, *projects):
        super().__init__()
        self.projects = list(projects)

    def unity_projects(self):
        return [(p.name, p, "6000.0.30f1") for p in self.projects]

    def unity_editor(self, version):
        return None

    def idle(self):
        return 10_000

    def health(self):
        return {"plugged": True, "battery": None, "free": 100}


@pytest.fixture
def project(tmp_path):
    """A small project that worked two days ago."""
    root, old = tmp_path / "Cheese Quest", time.time() - 2 * DAY
    write(root, "ProjectSettings/ProjectVersion.txt", "m_EditorVersion: 6000.0.30f1\n")
    for name, code in (("PlayerMove", PLAYER), ("Health", HEALTH), ("Enemy", ENEMY)):
        write(root, f"Assets/Scripts/{name}.cs", code, old)
    write(root, "Assets/Art/rock.png", bytes(200_000), old)
    if shutil.which("git"):
        run_git(root, "init", "-q")
        run_git(root, "add", "-A")
        run_git(root, "commit", "-qm", "it works", at=old)
    return root


@pytest.fixture
def cheddar(store, project, tmp_path, monkeypatch):
    log = tmp_path / "Editor.log"
    monkeypatch.setattr(unity, "log_file", lambda: log)
    monkeypatch.setattr(pc.Computer, "_folder", staticmethod(lambda name: tmp_path / "home" / name))     # never the real Documents
    a = Assistant(store)
    a.hands = Hands(store, Computer(project), sleep=lambda s: None)
    a.said = []
    kit = tools.Kit(lambda w, quiet=False: a.said.append(w), None, lambda: None, None, None, lambda: False, lambda: False)
    making.add(a, kit)
    a.tools.making.log_file = lambda: log
    a.log = log
    return a


def say(a, sentence, who=None):
    return a.handle(sentence, who).text


def until(condition, seconds=20):
    end = time.time() + seconds
    while not condition():
        assert time.time() < end, "it didn't happen"
        time.sleep(0.02)


def idle(a):
    until(lambda: not a.tools.making.work.busy)


def error_in_log(a, line="Assets/Scripts/PlayerMove.cs(9,16): error CS1061: 'Health' does not contain a definition for 'TakeDamage' and no accessible"):
    a.log.write_text(f"[ScriptCompilation] begin\n{line}\n", encoding="utf-8")


# -- what did I break -------------------------------------------------------------------------------------------------------------------


@git
def test_the_renamed_method_is_found(cheddar, project):
    write(project, "Assets/Scripts/Health.cs", HEALTH.replace("TakeDamage", "Hurt"))
    write(project, "Assets/Scripts/Enemy.cs", ENEMY.replace("Transform target;", "Transform target; // changed"))
    error_in_log(cheddar)
    answer = say(cheddar, "what did I break?")
    assert answer.startswith("I think it's Health.cs: you changed line 5 today at "), answer
    assert answer.endswith(", and the error in PlayerMove.cs names TakeDamage."), answer
    shown = cheddar.tools.making.broke
    assert [f["path"] for f in shown["files"]] == ["Assets/Scripts/Health.cs", "Assets/Scripts/Enemy.cs"] and shown["git"]
    assert [(x["kind"], x["n"]) for x in shown["files"][0]["lines"]] == [("-", 5), ("+", 5)]
    assert shown["errors"][0]["line"] == 9


@git
def test_the_file_of_the_error_comes_first(cheddar, project):
    write(project, "Assets/Scripts/PlayerMove.cs", PLAYER.replace("health.TakeDamage(1);", "health.TakeDamag(1);"))
    write(project, "Assets/Scripts/Health.cs", HEALTH + "// later\n")
    error_in_log(cheddar)
    answer = say(cheddar, "what did I break")
    assert answer.startswith("I think it's PlayerMove.cs: you changed line 9") and answer.endswith("and the error is there."), answer
    broke_at = say(cheddar, "when did this break")
    assert broke_at.startswith("It last worked ") and "with your change to PlayerMove.cs, today at " in broke_at, broke_at


@git
def test_nothing_changed_is_said(cheddar, project):
    os.utime(project / "Assets/Scripts/Health.cs")          # touched, but the same
    write(project, "Assets/Scripts/Enemy.cs", ENEMY.replace("\n", "\r\n").encode())     # Windows line ends
    assert say(cheddar, "what did I break").startswith("Nothing in the project changed since "), cheddar.tools.making.broke


@git
def test_a_large_file_that_was_only_touched(cheddar, project):
    write(project, "Assets/Art/sky.exr", bytes(6 << 20), time.time() - 2 * DAY)
    run_git(project, "add", "-A")
    run_git(project, "commit", "-qm", "sky", at=time.time() - 2 * DAY)
    os.utime(project / "Assets/Art/sky.exr")
    assert say(cheddar, "what did I break").startswith("Nothing in the project changed since ")


def test_without_git_the_times_of_the_files_count(cheddar, project):
    shutil.rmtree(project / ".git", ignore_errors=True)
    write(project, "Assets/Scripts/PlayerMove.cs", PLAYER + "// new\n")
    error_in_log(cheddar)
    answer = say(cheddar, "what did I break")
    assert answer.startswith("I think it's PlayerMove.cs: you changed it today at ") and answer.endswith("the error is at line 9."), answer
    assert not cheddar.tools.making.broke["git"]


def test_a_runtime_error_in_a_file_that_did_not_change(cheddar, project):
    write(project, "Assets/Scripts/Enemy.cs", ENEMY + "// new\n")
    cheddar.log.write_text("NullReferenceException: Object reference not set\n  at PlayerMove.Update () [0x0] in C:\\x\\Assets\\Scripts\\PlayerMove.cs:9 \n\n", encoding="utf-8")
    assert say(cheddar, "what did I break").startswith("The error is in PlayerMove.cs, line 9, which you haven't changed.")


@git
def test_it_works_now_is_remembered(cheddar, project):
    write(project, "Assets/Scripts/Health.cs", HEALTH.replace("TakeDamage", "Hurt"), time.time() - 3600)
    run_git(project, "commit", "-qam", "renamed", at=time.time() - 3600)
    assert say(cheddar, "my game works now").startswith("Good.")
    mark = cheddar.store.get_state("making works")[str(project)]
    assert len(mark["commit"]) == 40 and abs(mark["at"] - time.time()) < 60
    assert say(cheddar, "what did I break").startswith("Nothing in the project changed since you said it worked")
    write(project, "Assets/Scripts/Enemy.cs", ENEMY + "// after\n", time.time() + 5)
    assert "Enemy.cs" in say(cheddar, "what did I break")


def test_it_works_about_something_else(cheddar):
    cheddar.tools.making.log_file = lambda: "/nowhere"
    assert not cheddar.tools.making.about_unity()
    say(cheddar, "it works")
    say(cheddar, "it's working again")
    assert not cheddar.store.get_state("making works", {})


@git
def test_what_made_it_slower(cheddar, project):
    costly = ENEMY.replace('        Debug.Assert', '        var p = GameObject.Find("Player");\n        Debug.Assert')
    write(project, "Assets/Scripts/Enemy.cs", costly + "// Start is not every frame\nclass B { void Start() { GameObject.Find(\"a\"); } }\n")
    answer = say(cheddar, "what made my game slower")
    assert answer.startswith("I think it's Enemy.cs: line 10 searches the whole scene with Find in Update, added today at "), answer
    assert len(cheddar.tools.making.broke["slow"]) == 1
    write(project, "Assets/Art/rock.png", bytes(40 << 20))       # read a piece at a time
    write(project, "Assets/Scripts/Enemy.cs", ENEMY + "// only this\n")
    assert say(cheddar, "why is my game slow now") == "I think it's rock.png: it went from 195 KB to 40 MB."


def test_the_methods_that_run_every_frame():
    code = """class A {
  void Start() { }
  void Update()
  {
    if (a) { b(); }
  }
  void FixedUpdate() => Move();
  string s = "void Update() { Instantiate(";
}""".split("\n")
    assert broke.every_frame(code) == {3: "Update", 4: "Update", 5: "Update", 6: "Update", 7: "FixedUpdate"}


def test_a_hostile_repository_starts_nothing(cheddar, project, tmp_path):
    if not shutil.which("git"):
        pytest.skip("needs git")
    trap = tmp_path / "ran"
    script = write(tmp_path, "evil.py", f"open({str(trap)!r}, 'w').write('x')\n")
    command = f"{Path(sys.executable).as_posix()} {script.as_posix()}"
    for name in ("core.fsmonitor", "filter.x.clean", "diff.external", "diff.x.textconv", "core.pager"):
        run_git(project, "config", name, command)
    write(project, ".gitattributes", "*.cs filter=x diff=x\n")
    write(project, "Assets/Scripts/Health.cs", HEALTH.replace("TakeDamage", "Hurt"))
    assert "Health.cs" in say(cheddar, "what did I break")
    assert not trap.exists()


def test_explaining_needs_a_key_and_the_owner(cheddar, project, brain, store):  # noqa: F811
    assert cheddar.tools.making.broke is None
    write(project, "Assets/Scripts/PlayerMove.cs", PLAYER + "// new\n")
    say(cheddar, "what did I break")
    with pytest.raises(CheddarError, match="Claude key"):
        cheddar.tools.making.explain()
    cheddar.brain = b = brain(message(words("You renamed it.")))
    store.enroll("tsiv", "bypass", [1.0, 0.0])
    assert "only" in say(cheddar, "explain it", voice(None)).lower() or "recognise" in say(cheddar, "explain it", voice(None)).lower()
    assert not b.server.requests
    store.set_state("owner", "tsiv")
    assert say(cheddar, "explain it") == "You renamed it."
    assert "PlayerMove.cs" in b.server.requests[0]["messages"][0]["content"]


def test_a_stranger_hears_nothing_of_the_code(cheddar, store):
    store.enroll("tsiv", "bypass", [1.0, 0.0])
    for sentence in ("what did I break", "check my scenes", "which texts don't fit", "how did the balance test go"):
        assert "recognise your voice" in say(cheddar, sentence, voice(None)), sentence
    for sentence in ("translate my game into Greek", "test my level tonight"):
        assert "only" in say(cheddar, sentence, voice(None)).lower(), sentence
    assert cheddar.tools.making.broke is None and cheddar.tools.making.scene is None


def test_slow_work_is_said_when_it_is_done():
    said, go = [], threading.Event()
    work = making.Work(said.append)
    assert work.run("looking", lambda: go.wait(10) and "Done.", wait=0.01) is None
    with pytest.raises(CheddarError, match="still looking"):
        work.run("again", lambda: "")
    go.set()
    until(lambda: said == ["Done."] and not work.busy)
    with pytest.raises(CheddarError, match="ValueError"):
        work.run("looking", lambda: int("x"))
    assert work.run("looking", lambda: "quick") == "quick" and said == ["Done."]
    work.run("forever", lambda: [work.check() or time.sleep(0.01) for _ in iter(int, 1)], wait=0.01)
    work.stop()
    assert not work.thread.is_alive() and said == ["Done."]


SENTENCES = {"what did I break": "_what_broke", "what did I break since yesterday": "_what_broke", "what broke my game": "_what_broke", "when did my game break": "_when_broke",
             "when did this break": "_when_broke", "what made my game slower": "_what_slowed", "why is the game so laggy": "_what_slowed", "it works now": "_it_works",
             "my game works again": "_it_works", "explain it": "_explain_it", "what's missing in my scene": "_missing", "check my project": "_missing", "find missing scripts": "_missing",
             "translate my game into Greek": "_translate_game", "translate the game to German and French": "_translate_game", "translate the texts of my game": "_translate_game",
             "which texts don't fit": "_which_fit", "test my level tonight": "_balance_test", "run a balance test now": "_balance_test", "balance test": "_balance_test",
             "how did the balance test go": "_balance_result", "stop the balance test": "_balance_stop", "save the balance helper file": "_balance_file"}
OTHERS = ["what did I break my diet with", "I broke a glass", "what's missing on the shopping list", "what's missing from the desk", "translate good morning into Greek", "translate game night into Greek",
          "what is wrong with the build", "check my posture", "check the fridge", "test my microphone", "how did the play test go", "start a play test", "does the desk fit", "check the mail",
          "explain this letter", "it works out to five euros", "why is my computer slow", "plan a game night with Fame", "how is my balance"]


def test_the_sentences(cheddar):
    for sentence, route in SENTENCES.items():
        assert cheddar.route_of(sentence) == route, sentence
    mine = set(SENTENCES.values())
    for sentence in OTHERS:
        assert cheddar.route_of(sentence) not in mine, sentence
    guide = (Path(__file__).parent.parent / "docs/making.md").read_text(encoding="utf-8")
    examples = re.findall(r'"([^"\n]+)"', re.sub(r"`[^`]*`", "", guide))
    assert examples
    for sentence in examples:
        assert cheddar.route_of(sentence), sentence


def test_check_my_project_leaves_compile_errors_to_the_partner(cheddar, broken_scene):
    cheddar.unity = SimpleNamespace(errors=["one"], built=None)
    say(cheddar, "check my project")
    assert cheddar.tools.making.scene is None
    cheddar.unity.errors = []
    assert say(cheddar, "check my project").startswith("9 things to look at.")


# -- missing pieces ------------------------------------------------------------------------------------------------------------------------

GUID = "1234567890abcdef1234567890abcdef"
GONE = "ffffffffffffffffffffffffffffffff"
PACKAGE = "abcdefabcdefabcdefabcdefabcdefab"


def doc(cls, number, type_, *lines, stripped=False):
    return f"--- !u!{cls} &{number}{' stripped' if stripped else ''}\n{type_}:\n" + "".join(f"  {line}\n" for line in lines)


def thing(number, name, *components, father=0, active=1):
    """A GameObject with its Transform (number + 1) and the other components (class, type, lines)."""
    owner = f"m_GameObject: {{fileID: {number}}}"
    out = doc(1, number, "GameObject", "m_Component:", "- component: {fileID: 0}", f"m_Name: {name}", f"m_IsActive: {active}")
    out += doc(4, number + 1, "Transform", owner, f"m_Father: {{fileID: {father}}}")
    for n, (cls, type_, *lines) in enumerate(components, number + 2):
        out += doc(cls, n, type_, owner, *lines)
    return out


def scene(*parts):
    return "%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n" + "".join(parts)


def mono(guid, *more):
    return (114, "MonoBehaviour", "m_Enabled: 1", f"m_Script: {{fileID: 11500000, guid: {guid},", "  type: 3}", *more)


@pytest.fixture
def broken_scene(project):
    write(project, "Assets/Scripts/PlayerMove.cs.meta", f"fileFormatVersion: 2\nguid: {GUID}\n")
    write(project, "Library/PackageCache/com.unity.ugui@1/Button.cs.meta", f"fileFormatVersion: 2\nguid: {PACKAGE}\n")
    write(project, "Packages/manifest.json", '{"dependencies": {}}')
    write(project, "ProjectSettings/EditorBuildSettings.asset", "%YAML 1.1\nEditorBuildSettings:\n  m_Scenes:\n  - enabled: 1\n    path: Assets/Level1.unity\n  - enabled: 1\n    path: Assets/Gone.unity\n")
    cube = "{fileID: 10202, guid: 0000000000000000e000000000000000, type: 0}"
    write(project, "Assets/Level1.unity", scene(
        thing(100, "World"),
        thing(200, "Player", mono(GONE), (54, "Rigidbody", "m_IsKinematic: 0"), father=101),
        thing(300, "Box", (33, "MeshFilter", "m_Mesh: {fileID: 0}"), (23, "MeshRenderer", "m_Enabled: 1", "m_Materials:", "- {fileID: 0}"), father=101),
        thing(400, "Crate", (54, "Rigidbody", "m_IsKinematic: 0"), father=101),
        thing(450, "Lid", (65, "BoxCollider", "m_Enabled: 1"), father=401),
        thing(500, "Camera", (20, "Camera", "m_Enabled: 1"), (81, "AudioListener", "m_Enabled: 1"), (81, "AudioListener", "m_Enabled: 1")),
        thing(600, "Music", (82, "AudioSource", "m_Enabled: 1", "m_audioClip: {fileID: 0}")),
        thing(700, "Start", mono(PACKAGE, "m_OnClick:", "  m_PersistentCalls:", "    m_Calls: []")),
        thing(800, "Fine", mono(GUID), (33, "MeshFilter", f"m_Mesh: {cube}"), (23, "MeshRenderer", "m_Enabled: 1", "m_Materials:", f"- {cube}")),
        thing(900, "Generated", mono(GUID), (33, "MeshFilter", "m_Mesh: {fileID: 0}"), (82, "AudioSource", "m_Enabled: 1", "m_audioClip: {fileID: 0}")),
        doc(1001, 1000, "PrefabInstance", "m_Modification:", "  m_TransformParent: {fileID: 101}", "  m_Modifications:", "  - target: {fileID: 1, guid: x}",
            "    propertyPath: m_Name", "    value: Enemy", "    objectReference: {fileID: 0}", f"m_SourcePrefab: {{fileID: 100100000, guid: {GONE}, type: 3}}"),
    ))
    return project


def test_missing_pieces(broken_scene):
    result = scenecheck.check(broken_scene)
    got = {(r["where"], r["what"]) for r in result["rows"]}
    assert got == {("World/Enemy", "a missing prefab"), ("Assets/Gone.unity", "a missing scene"), ("World/Player", "a missing script"), ("World/Box", "a mesh filter without a mesh"),
                   ("World/Box", "an empty material"), ("World/Player", "a Rigidbody without a collider"), ("Camera", "two audio listeners"), ("Music", "an audio source without a sound"),
                   ("Start", "a button that does nothing by itself")}, got
    assert scenecheck.said(result) == "9 things to look at. The most important is a missing prefab: Level1, Enemy."


def test_a_prefab_may_give_what_seems_missing(project):
    write(project, "Assets/A.prefab.meta", f"guid: {GUID}\n")
    write(project, "Assets/A.prefab", scene(thing(1, "Root")))
    instance = doc(1001, 50, "PrefabInstance", "m_Modification:", "  m_TransformParent: {fileID: 11}", f"m_SourcePrefab: {{fileID: 100100000, guid: {GUID}, type: 3}}")
    write(project, "Assets/B.unity", scene(
        thing(10, "Body", (54, "Rigidbody", "m_IsKinematic: 0")), instance,
        doc(1, 60, "GameObject", "m_PrefabInstance: {fileID: 50}", stripped=True),
        doc(54, 61, "Rigidbody", "m_GameObject: {fileID: 60}", "m_IsKinematic: 0"),
        thing(70, "Eye", (20, "Camera", "m_Enabled: 1"))))
    assert scenecheck.check(project)["rows"] == []
    assert scenecheck.said(scenecheck.check(project)) == "I found nothing missing."


def test_binary_scenes_and_packages_not_fetched(project):
    write(project, "Assets/Level.unity", b"\x00\x01binary")
    with pytest.raises(CheddarError, match="Force Text"):
        scenecheck.check(project)
    write(project, "Packages/manifest.json", "{}")
    with pytest.raises(CheddarError, match="Open the project in Unity once"):
        scenecheck.check(project)


def test_the_check_by_voice(cheddar, broken_scene):
    assert say(cheddar, "what's missing in my scene").startswith("9 things to look at.")


# -- translating -----------------------------------------------------------------------------------------------------------------------


def test_yaml_texts():
    assert unityfiles.string(['"\\u039A\\u03B1\\u03BB\\u03B7\\u03BC\\u03AD\\u03C1\\u03B1 \\', '    \\ {0}\\nnext"']) == "Καλημέρα  {0}\nnext"
    assert unityfiles.string(["'It''s", "    here'"]) == "It's here"
    assert unityfiles.string(["plain", "    words", "", "    more"]) == "plain words\nmore"
    assert unityfiles.string(['"\\uD83D\\uDE00"']) == "😀"


def test_marks():
    assert gametexts.lost("Hi {name}, <b>go</b>", "Γεια {name}, <b>πάμε</b>") == ""
    assert gametexts.lost("Got {0} coins", "Πήρες νομίσματα") == "It lost {0}."
    assert gametexts.lost("<b>Go</b>", "<b>Πάμε") == "It lost </b>."
    assert gametexts.lost("{n:plural:one{coin}|other{coins}}", "{n:plural:one{νόμισμα}|other{νομίσματα}}") == ""
    assert gametexts.lost("Go", "Πάμε {x}")


def text_component(text_line, extra=()):
    return mono(PACKAGE, "m_text: " + text_line, "m_fontAsset: {fileID: 0}", "m_fontSize: 36", "m_enableAutoSizing: 0", "m_fontSizeMin: 18", "m_enableWordWrapping: 0", *extra)


def rect(number, name, width, component, father=0):
    owner = f"m_GameObject: {{fileID: {number}}}"
    return (doc(1, number, "GameObject", f"m_Name: {name}") +
            doc(224, number + 1, "RectTransform", owner, f"m_Father: {{fileID: {father}}}", "m_AnchorMin: {x: 0.5, y: 0.5}", "m_AnchorMax: {x: 0.5, y: 0.5}",
                f"m_SizeDelta: {{x: {width}, y: 50}}") +
            doc(component[0], number + 2, component[1], owner, *component[2:]))


@pytest.fixture
def texts_project(project):
    write(project, "Assets/Menu.unity", scene(rect(10, "Play", 90, text_component("Play")), rect(20, "Title", 900, text_component('"Cheese Quest"')),
                                              rect(30, "Score", 400, text_component("Score {0}")), rect(40, "Number", 50, text_component("100"))))
    write(project, "Assets/Loc/UI Shared Data.asset.meta", f"guid: {GUID}\n")
    write(project, "Assets/Loc/UI Shared Data.asset", scene(doc(114, 1, "MonoBehaviour", "m_TableCollectionName: UI", "m_Entries:", "- m_Id: 7", "  m_Key: hello", "  m_Metadata:", "    m_Items: []")))
    write(project, "Assets/Loc/UI_en.asset", scene(doc(114, 1, "MonoBehaviour", f"m_SharedData: {{fileID: 11400000, guid: {GUID}, type: 2}}", "m_LocaleId:", "  m_Code: en",
                                                       "m_TableData:", "- m_Id: 7", "  m_Localized: 'Hello there,", "    traveller'", "  m_Metadata:", "    m_Items: []")))
    write(project, "Assets/lang/items.csv", "key,English,German\nsword,Old sword,Altes Schwert\n")
    write(project, "Assets/Localization/en.json", '{"quit": "Quit"}')
    write(project, "Assets/settings.json", '{"name": "not a text"}')
    return project


def test_finding_the_texts(texts_project):
    found = {r["key"]: r for r in gametexts.find(texts_project)}
    assert {k: r["en"] for k, r in found.items()} == {"Menu/Play": "Play", "Menu/Title": "Cheese Quest", "Menu/Score": "Score {0}", "hello": "Hello there, traveller",
                                                      "sword": "Old sword", "quit": "Quit"}
    assert found["hello"]["id"] == "7" and found["Menu/Play"]["box"]["w"] == 90 and found["Menu/Play"]["box"]["size"] == 36


def translations(sent, **given):
    batch = json.loads(sent["messages"][0]["content"].split("<texts>\n")[1].split("\n</texts>")[0])
    return {"items": [{"n": t["n"], "t": given.get(t["text"], "Ω " + t["text"])} for t in batch]}


class Claude:
    """Answers each batch with what `given` says, else with the English marked."""

    available = True

    def __init__(self, given):
        self.given, self.requests = given, []

    def ask(self, brain_, game, language, glossary, batch):
        self.requests.append((game, language, glossary, batch))
        return {t["n"]: self.given.get(t["text"], "Ω " + t["text"]) for t in batch}


def test_translating(cheddar, texts_project, monkeypatch, tmp_path):
    fake = Claude({"Play": "Ξεκινήστε το παιχνίδι", "Score {0}": "Βαθμοί"})
    monkeypatch.setattr(gametexts.Texts, "_ask", staticmethod(fake.ask))
    cheddar.brain = fake
    assert say(cheddar, "translate my game into Greek").startswith("6 texts into Greek, about 1 cent of Claude. I'm translating them.")
    idle(cheddar)
    until(lambda: cheddar.said)
    assert cheddar.said == ["I translated 5 texts. 1 lost a mark and wait for you. The file is Cheddar texts.csv, in the Cheddar folder of your documents."]
    file = pc.Computer._folder("Documents") / "Cheddar/Cheddar texts.csv"
    rows = list(csv.reader(io.StringIO(file.read_text("utf-8-sig"))))
    assert rows[0] == ["Key", "Id", "Shared Comments", "English(en)", "Greek(el)"]
    by_key = {r[0]: r for r in rows[1:]}
    assert by_key["hello"][1] == "7" and by_key["hello"][4] == "Ω Hello there, traveller" and by_key["Menu/Score"][4] == ""
    assert not list(texts_project.rglob("*texts*")), "nothing is written into the project"
    assert say(cheddar, "which texts don't fit") == "1 translation may not fit, for example Play. They're marked on my Tools page."
    making_ = cheddar.tools.making
    with pytest.raises(CheddarError, match="lost"):
        making_.texts.correct(str(texts_project), "Menu/Score", "Greek", "Βαθμοί")
    making_.texts.correct(str(texts_project), "Menu/Score", "Greek", "Βαθμοί {0}")
    making_.texts.correct(str(texts_project), "Menu/Play", "Greek", "Πά")
    making_.version += 1
    assert say(cheddar, "which texts don't fit") == "I see no translation that may not fit."
    again = making_.texts.scan("Cheese Quest", texts_project)     # found again: what was translated stays
    assert {r["key"]: r["t"].get("el") for r in again["rows"]}["Menu/Play"] == "Πά"
    assert say(cheddar, "translate my game into Greek") == "They're all translated already." and len(fake.requests) == 1
    file.write_text("mine", encoding="utf-8")
    assert making_.texts.write(str(texts_project)).name == "Cheddar texts 2.csv" and file.read_text("utf-8") == "mine"


def test_many_texts_are_asked_about_first(cheddar, project, monkeypatch):
    write(project, "Assets/Localization/en.json", json.dumps({f"k{n}": f"Text {n}" for n in range(201)}))
    fake = Claude({})
    monkeypatch.setattr(gametexts.Texts, "_ask", staticmethod(fake.ask))
    cheddar.brain = fake
    assert say(cheddar, "translate my game into German").startswith("201 texts into German, about ")
    assert not fake.requests
    say(cheddar, "yes")
    idle(cheddar)
    assert sum(len(r[3]) for r in fake.requests) == 201 and max(len(r[3]) for r in fake.requests) == gametexts.BATCH


def test_the_request_to_claude(cheddar, texts_project, brain):  # noqa: F811
    answer = {"items": [{"n": n, "t": f"t{n}"} for n in range(1, 7)]}
    cheddar.brain = b = brain(message(words(json.dumps(answer))))
    making_ = cheddar.tools.making
    row = making_.find_texts()
    making_.texts.glossary(row["path"], "Cheese Quest\nmana = μάνα")
    making_.translate(row["path"], ["Greek"])
    idle(cheddar)
    sent = b.server.requests[0]
    assert sent["output_config"]["format"]["type"] == "json_schema" and "mana = μάνα" in sent["messages"][0]["content"]
    assert "I translated 5 texts. 1 lost a mark" in cheddar.said[0]


def test_translating_without_a_key_or_in_ghost_mode(cheddar, texts_project, store):
    assert "Claude key" in say(cheddar, "translate my game into Greek")
    assert "Claude key" in say(cheddar, "translate my game")
    store.ghost = True
    with pytest.raises(GhostModeError):
        cheddar.tools.making.find_texts()
    assert cheddar.tools.making.texts.get() is None
    with pytest.raises(GhostModeError):
        cheddar.tools.making.works()


def test_which_language_is_asked(cheddar, texts_project, monkeypatch):
    fake = Claude({})
    monkeypatch.setattr(gametexts.Texts, "_ask", staticmethod(fake.ask))
    cheddar.brain = fake
    assert say(cheddar, "translate my game") == "Into which language?"
    say(cheddar, "Greek and German")
    idle(cheddar)
    assert [r[1] for r in fake.requests] == ["Greek", "German"]
    assert say(cheddar, "translate my game into Klingon").startswith("I can translate into Greek")


def test_fitting():
    font = gametexts.Font("print.ttf")
    box = {"w": 100, "h": 50, "size": 20, "wrap": False}
    assert gametexts.fits("Play", box, font) is True
    assert gametexts.fits("Ξεκινήστε το παιχνίδι", box, font) is False
    assert gametexts.fits("Ξεκινήστε το παιχνίδι", {**box, "wrap": True, "w": 140}, font) is True
    assert gametexts.fits("x", {**box, "w": None}, font) is None


def test_a_static_font_without_greek(project):
    write(project, "Assets/F.asset.meta", f"guid: {GUID}\n")
    write(project, "Assets/F.asset", scene(doc(114, 1, "MonoBehaviour", "m_AtlasPopulationMode: 0", "m_CharacterTable:", "- m_ElementType: 1", "  m_Unicode: 80", "m_FallbackFontAssetTable: []")))
    fonts = gametexts.Fonts(project)
    row = {"en": "P", "t": {"el": "Π"}, "box": {"w": 500, "h": 50, "size": 20, "wrap": False, "font": GUID}}
    assert gametexts.trouble(row, "el", fonts) == "Its font may not have these letters."


# -- balance ------------------------------------------------------------------------------------------------------------------------------

GAME = """
import json, sys, time
args = sys.argv
out, test, runs = args[1], args[args.index("-cheddarTest") + 1], int(args[args.index("-runs") + 1])
mode = args[2]
assert "-cheddarBalance" in args and "-batchmode" in args
with open(out, "a", encoding="utf-8") as f:
    for run in range(1, (runs if mode in ("good", "bad") else 3) + 1):
        won = run % (2 if mode == "good" else 10) == 0
        f.write(json.dumps({"test": test, "run": run, "seed": run, "result": "win" if won else "lose", "why": "" if won else "spikes", "seconds": 10 + run,
                            "at": [101.0, 0, 7.4], "values": {"health": run}}) + "\\n")
        f.flush()
    f.write("not json\\n" + json.dumps({"test": "another", "run": 99, "result": "win", "seconds": 1}) + "\\n")
if mode == "hang":
    time.sleep(120)
if mode == "crash":
    sys.exit(3)
"""


@pytest.fixture
def game(tmp_path, cheddar, store):
    """A game that is a small Python program, and a Balance that runs it."""
    exe = write(tmp_path, "game/Cheese.exe", "")
    write(tmp_path, "game/Cheese_Data/app.info", "Me\nCheese Quest\n")
    script = write(tmp_path, "game.py", GAME)
    out = tmp_path / "out.jsonl"
    b = cheddar.tools.making.balance
    b.mode = "good"
    b.command = lambda exe: [sys.executable, str(script), str(out), b.mode]
    b.file, b.wait = lambda exe: out, 0.05
    b.night.clock = lambda: time.mktime((2026, 11, 24, 3, 0, 0, 0, 0, -1))
    b.choose(str(exe), "Level 1", 20, 60)
    yield b
    b.halt.set()
    b.stop()


def test_a_balance_test(cheddar, game):
    assert say(cheddar, "test my level tonight").startswith("Okay, I'll test it tonight")
    assert say(cheddar, "how did the balance test go") == "I'll do it when nobody is here."
    game.tick()
    row = game.results()[0]
    assert (row["n"], row["wins"], row["timeouts"]) == (20, 10, 0) and (row["low"], row["high"]) == (30, 70)
    assert row["losses"] == [["spikes", 10]] and row["places"] == [["100, 0, 5", 10]] and row["values"] == [["health", 10.5, 1, 20]]
    assert row["game"] == "Cheese Quest" and game.job() is None
    assert say(cheddar, "how did the balance test go") == "Cheese Quest: won 10 of 20 runs, so between 30 and 70 percent. Mostly lost to spikes."
    game.mode = "bad"
    game.plan(now=True)
    game.tick()
    assert game.results()[0]["change"] == "harder" and "That is harder than last time." in cheddar.said[-1]


def test_it_waits_for_the_night_and_an_empty_room(game):
    game.plan()
    game.night.idle = lambda: 5
    game.tick()
    assert game.job() and not game.results()
    game.night.idle = lambda: 10_000
    game.night.clock = lambda: time.mktime((2026, 11, 24, 15, 0, 0, 0, 0, -1))
    game.tick()
    assert game.job() and not game.results()


def test_a_game_that_hangs_is_ended(game):
    game.mode, now = "hang", [time.time()]
    game.clock = lambda: now[0]
    game.plan(now=True)
    thread = threading.Thread(target=game.tick)
    thread.start()
    until(lambda: game.now and game.now["done"] == 3)
    now[0] += balance.HANG + 1
    thread.join(20)
    assert not thread.is_alive()
    row = game.results()[0]
    assert row["n"] == 3 and row["why"] == "I ended it because no run finished for 5 minutes."
    assert balance.words(row).startswith("Cheese Quest: only 3 runs, 0 won, which is too few to say much.")


def test_a_crash_is_said(game):
    game.mode = "crash"
    game.plan(now=True)
    game.tick()
    assert game.results()[0]["why"] == "The game crashed after 3 runs."


@pytest.mark.parametrize("how", ["cancel", "ghost", "off"])
def test_stopping_a_test_keeps_nothing(game, store, how):
    game.mode = "hang"
    game.plan(now=True)
    thread = threading.Thread(target=game.tick)
    thread.start()
    until(lambda: game.now)
    if how == "cancel":
        assert game.cancel()
    elif how == "ghost":
        store.ghost = True
    else:
        game.stopping.set()
    thread.join(20)
    assert not thread.is_alive() and not game.results() and game.now is None
    assert (game.job() is not None) == (how == "off")      # turned off: it's done the next time


def test_no_test_is_planned_in_ghost_mode(game, store):
    store.ghost = True
    with pytest.raises(GhostModeError):
        game.plan()
    assert game.job() is None


def test_only_a_unity_game_can_be_chosen(game, tmp_path):
    for bad in (str(tmp_path / "game.py"), str(write(tmp_path, "other/tool.exe", "")), ""):
        with pytest.raises(CheddarError, match="Unity"):
            game.choose(bad)


def test_the_helper_file(cheddar, tmp_path):
    assert "Downloads" in say(cheddar, "save the balance helper file")
    saved = balance.downloads() / "CheddarBalance.cs"
    assert saved.read_bytes() == balance.HELPER.read_bytes()
    saved.write_text("changed by me", encoding="utf-8")
    assert cheddar.tools.making.balance.save_helper(saved.parent).name == "CheddarBalance 2.cs"


def test_the_range_of_few_runs():
    assert balance.wilson(0, 0) == (0, 100) and balance.wilson(5, 5)[0] < 60 and balance.wilson(500, 1000) == (47, 53)
    assert balance.compared({"wins": 3, "n": 5}, {"wins": 1, "n": 5}) == "same"
    assert balance.compared({"wins": 90, "n": 100}, {"wins": 50, "n": 100}) == "easier"


def test_no_build_starts_during_a_test(cheddar, store):
    night = nightbuild.NightBuild(store, Computer(), busy=lambda: False)
    cheddar.tools.nightbuild = night
    making.add(cheddar, tools.Kit(None, None, None, None, None, lambda: False, lambda: False))
    assert not night.busy()
    cheddar.tools.making.balance.now = {"game": "x"}
    assert night.busy()


def test_forget_and_restart(cheddar, texts_project, game, store):
    making_ = cheddar.tools.making
    making_.find_texts()
    game.plan()
    making_.works()
    fresh = balance.Balance(store, game.night)
    assert fresh.job() and fresh.setup()["level"] == "Level 1" and gametexts.Texts(store).get()["rows"]
    store.forget_everything()
    making.forget(cheddar)
    assert not fresh.job() and not fresh.setup()["exe"] and gametexts.Texts(store).get() is None and not store.get_state("making works")


# -- the page ------------------------------------------------------------------------------------------------------------------------------


def test_the_page(web, project, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(unity, "log_file", lambda: tmp_path / "none.log")
    monkeypatch.setattr(pc.Computer, "_folder", staticmethod(lambda name: tmp_path / "home" / name))
    a = web.a
    a.hands.computer = Computer(project)
    write(project, "Assets/Localization/en.json", '{"quit": "Quit"}')
    assert ok(web("GET", "/api/making"))["projects"] == ["Cheese Quest"]
    ok(web.post("/api/making/texts/find", {}))
    idle(a)
    state = ok(web("GET", "/api/making"))
    assert state["texts"]["count"] == 1 and state["texts"]["each"]["Greek"] == [1, 1]
    status, body = web.post("/api/making/texts/translate", {"languages": ["Greek"]})
    assert status == 409 and "Claude key" in body["error"]
    ok(web.post("/api/making/texts/correct", {"language": "Greek", "key": "quit", "text": "Έξοδος"}))
    assert ok(web("GET", "/api/making/texts?language=Greek"))["rows"][0]["text"] == "Έξοδος"
    status, body = web("GET", "/texts.csv")
    assert status == 200 and "Έξοδος" in (body if isinstance(body, str) else body.decode("utf-8-sig"))
    for path, data in (("/api/making/broke", {"since": "x"}), ("/api/making/texts/translate", {"languages": ["Klingon"]}), ("/api/making/texts/correct", {"language": "Greek"}),
                       ("/api/making/balance/setup", {"exe": "x", "runs": "3", "minutes": 1}), ("/api/making/texts/glossary", {})):
        assert web.post(path, data)[0] == 400, path
    assert web.post("/api/making/balance/run", {})[0] == 409
    ok(web.post("/api/making/broke", {}))
    ok(web.post("/api/making/works", {}))
    idle(a)
    ok(web.post("/api/making/check", {}))
    idle(a)
    state = ok(web("GET", "/api/making"))
    assert state["broke"]["answer"] and state["scene"]["answer"]
    a.store.ghost = True
    assert web.post("/api/making/works", {})[0] == 409
