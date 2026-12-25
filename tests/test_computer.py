import plistlib
import sqlite3
import zipfile
from pathlib import Path

import numpy as np
import pytest

from cheddar import CheddarError, cli, computer
from cheddar.store import Store


def options(tmp_path, *words):
    args = cli.parser().parse_args([*words, "--data", str(tmp_path)])
    args = cli.with_saved(args, [*words, "--data", str(tmp_path)])
    args.cameras = cli.cameras_given(args)
    return args


def test_saved_options_are_used_until_changed(tmp_path):
    assert options(tmp_path).cameras == [("bedroom", "bedroom", "auto")]
    options(tmp_path, "--save", "--camera", "0", "--format", "MJPG", "--width", "1920", "--height", "1080", "--budget", "3")
    later = options(tmp_path)
    assert (later.cameras, later.format, later.width, later.budget) == ([("bedroom", "bedroom", "0")], "MJPG", 1920, 3.0)
    once = options(tmp_path, "--camera", "none")
    assert once.cameras == [] and once.format == "MJPG"
    assert options(tmp_path).cameras == [("bedroom", "bedroom", "0")]
    options(tmp_path, "--save")
    assert options(tmp_path).cameras == [("bedroom", "bedroom", "auto")] and options(tmp_path).format is None


@pytest.mark.parametrize("junk", ["", "[1]", "{", '{"camera": {"a": 1}, "data": "/", "nonsense": 2}'])
def test_damaged_settings_do_no_harm(tmp_path, junk):
    (tmp_path / "settings.json").write_text(junk)
    assert options(tmp_path).cameras == [("bedroom", "bedroom", "auto")]


def test_rooms(tmp_path):
    words = ("--camera", "bedroom=0", "--camera", "living room=tapo:me:pass=word@192.168.1.20", "--camera", "Kitchen/Fame's phone=device:abc")
    assert options(tmp_path, *words).cameras == [("bedroom", "bedroom", "0"), ("living room", "living room", "tapo:me:pass=word@192.168.1.20"),
                                                 ("kitchen", "fame's phone", "device:abc")]
    assert options(tmp_path, "--camera", "http://cam.local/video?user=me", "--room", "hall").cameras == [
        ("hall", "hall", "http://cam.local/video?user=me")]
    assert options(tmp_path, "--camera", "0", "--camera", "1").cameras == [("bedroom", "bedroom", "0"), ("bedroom", "bedroom 2", "1")]
    assert options(tmp_path, "--camera", "browser").cameras == [] == options(tmp_path, "--camera", "none").cameras
    with pytest.raises(CheddarError):
        options(tmp_path, "--camera", "a=0", "--camera", "b=0")


def test_saving_one_option_keeps_the_others_and_the_phones(tmp_path):
    computer.save_settings(tmp_path, {"camera": ["bedroom=0", "bedroom/phone=device:abc"], "mic": "realtek"})
    args = options(tmp_path, "--save", "--camera", "camo")
    assert [c[2] for c in args.cameras] == ["camo", "device:abc"] and args.mic == "realtek"
    assert options(tmp_path, "--save", "--mic", "usb").camera == ["camo", "bedroom/phone=device:abc"]


def test_what_the_page_changes_is_there_next_time(tmp_path):
    from types import SimpleNamespace
    for room, name, source in (("kitchen", "kitchen", "auto"), ("living room", "fame's phone", "tapo:me:a=b@10.0.0.1")):
        option = cli.camera_option(SimpleNamespace(room=room, name=name, camera=SimpleNamespace(given=source)))
        assert options(tmp_path, "--camera", option).cameras == [(room, name, source)]


def filled(folder):
    store = Store(folder)
    file = store.save_snapshot(b"picture", (0, 0, 1, 1), "cup")
    store.save_sighting(None, "cup", "cup", "on the desk", (0, 0, 1, 1), file, np.ones(3, np.float32))
    return store, file


def test_backup_and_restore(tmp_path):
    store, file = filled(tmp_path / "data")
    computer.save_settings(tmp_path / "data", {"camera": ["0"]})
    made = computer.backup(tmp_path / "data", tmp_path / "b.zip")  # while it is open
    store.forget_everything()
    store.close()
    old = computer.restore(tmp_path / "data", made)
    store = Store(tmp_path / "data")
    assert [r["name"] for r in store.objects()] == ["cup"] and store.snapshot_path(file).read_bytes() == b"picture"
    assert computer.load_settings(tmp_path / "data") == {"camera": ["0"]}
    store.close()
    assert (old / "cheddar.db").exists()


def test_restore_refuses_what_is_not_a_backup(tmp_path):
    store, _ = filled(tmp_path / "data")
    store.close()
    (tmp_path / "junk.zip").write_bytes(b"junk")
    with zipfile.ZipFile(tmp_path / "other.zip", "w") as z:
        z.writestr("readme.txt", "hello")
    with zipfile.ZipFile(tmp_path / "damaged.zip", "w") as z:
        z.writestr("cheddar.db", b"SQLite format 3\0" + b"x" * 5000)
    for name in ("junk.zip", "other.zip", "damaged.zip", "missing.zip"):
        with pytest.raises(CheddarError):
            computer.restore(tmp_path / "data", tmp_path / name)
    assert (tmp_path / "data" / "cheddar.db").exists() and not (tmp_path / "data.restoring").exists()


def test_restore_never_writes_outside_its_folder(tmp_path):
    db = sqlite3.connect(tmp_path / "x.db")
    db.execute("CREATE TABLE a (b)")
    db.close()
    with zipfile.ZipFile(tmp_path / "evil.zip", "w") as z:
        z.write(tmp_path / "x.db", "cheddar.db")
        z.writestr("../evil.txt", "x")
        z.writestr("snapshots/../../evil.txt", "x")
    computer.restore(tmp_path / "data", tmp_path / "evil.zip")
    assert not (tmp_path / "evil.txt").exists() and sorted(p.name for p in (tmp_path / "data").iterdir()) == ["cheddar.db", "snapshots"]


def test_start_scripts_survive_awkward_paths():
    python, folder = "/home/Δημήτρης/my 100% & co/python", "/data <x>"
    windows = computer.start_script(python, folder, "windows")
    assert windows.startswith("@chcp 65001") and '"/home/Δημήτρης/my 100%% & co/python" -m cheddar --data "/data <x>"' in windows
    mac = plistlib.loads(computer.start_script(python, folder, "mac").encode())
    assert mac["ProgramArguments"] == [python, "-m", "cheddar", "--data", folder] and mac["RunAtLoad"] is True
    assert '"/home/Δημήτρης/my 100%% & co/python" -m cheddar' in computer.start_script(python, folder, "linux")


def test_autostart_on_and_off(tmp_path, monkeypatch):
    for name in ("HOME", "APPDATA", "XDG_CONFIG_HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setattr(computer, "_systemctl", lambda *commands: True)
    assert "don't start" in computer.autostart(tmp_path)
    assert "start by myself" in computer.autostart(tmp_path, "on") and "I start by myself" in computer.autostart(tmp_path)
    computer.autostart(tmp_path, "off")
    assert "don't start" in computer.autostart(tmp_path)


def test_checkup_says_what_is_wrong(tmp_path, monkeypatch):
    import cheddar.camera
    monkeypatch.setattr(cheddar.camera, "list_cameras", lambda: [])
    monkeypatch.setenv("CHEDDAR_MODELS", str(tmp_path / "none"))
    found = list(computer.checkup(tmp_path / "data", 1, ["0"]))
    problems = [s for fine, s in found if fine is False]
    assert any("cheddar download" in p for p in problems) and any("can't find a camera" in p for p in problems)


@pytest.mark.parametrize("stuck", [".restoring", "models"])
def test_a_restore_that_cannot_finish_changes_nothing(tmp_path, monkeypatch, stuck):
    folder = tmp_path / "data"
    store, _ = filled(folder)
    store.close()
    (folder / "models").mkdir()
    made = computer.backup(folder, tmp_path / "b.zip")
    rename = Path.rename

    def busy(self, target):
        if self.name.endswith(stuck) and "before" not in str(target):
            raise PermissionError(13, "Access is denied")
        return rename(self, target)
    monkeypatch.setattr(Path, "rename", busy)
    with pytest.raises(CheddarError, match="haven't changed anything"):
        computer.restore(folder, made)
    assert (folder / "cheddar.db").is_file() and (folder / "models").is_dir()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["b.zip", "data"]


def test_restore_looks_for_a_running_cheddar_at_the_saved_port(tmp_path, monkeypatch, capsys):
    store, _ = filled(tmp_path / "data")
    computer.save_settings(tmp_path / "data", {"port": 8123})
    made = computer.backup(tmp_path / "data", tmp_path / "b.zip")
    store.close()
    monkeypatch.setattr(computer, "running", lambda port: port == 8123)
    assert cli.main(["restore", str(made), "--data", str(tmp_path / "data")]) == 1
    assert "Stop Cheddar first" in capsys.readouterr().err


def test_a_damaged_or_busy_memory_is_a_sentence(tmp_path, capsys):
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "cheddar.db").write_bytes(b"garbage" * 500)
    assert cli.main(["--text", "--data", str(tmp_path / "bad")]) == 1
    assert "is damaged" in capsys.readouterr().err
    (tmp_path / "file").write_text("")
    assert cli.main(["--save", "--port", "9000", "--data", str(tmp_path / "file")]) == 1
    assert "can't use the folder" in capsys.readouterr().err


def test_teaching_from_the_command_line_hides_faces(tmp_path, monkeypatch):
    from conftest import FakeCamera, FakeDetector, FakeEmbedder

    from cheddar import detect, faces, house
    used, make = [], house.House.__init__

    class Detector(FakeDetector):
        def __init__(self, small=False):
            self.things = [("cup", 0.7, (0.4, 0.4, 0.5, 0.55))]
    monkeypatch.setattr(detect, "Detector", Detector)
    monkeypatch.setattr(detect, "Embedder", FakeEmbedder)
    monkeypatch.setattr(faces, "Faces", lambda: lambda frame, people=(): [])
    monkeypatch.setattr(house.House, "__init__", lambda self, *a: (used.append(a[2]), make(self, *a))[1])
    monkeypatch.setattr(cli, "load_models", lambda names: used.append("faces" in names))
    monkeypatch.setattr(cli, "make_camera", lambda args, source: FakeCamera())
    assert cli.main(["teach", "--name", "blue mug", "--data", str(tmp_path)]) == 0
    assert used[0] is True and callable(used[1])


def test_a_picture_somebody_is_reading_does_not_stop_forgetting(tmp_path, monkeypatch):
    """Windows refuses to delete an open file."""
    store, file = filled(tmp_path / "data")
    unlink = Path.unlink

    def busy(self, missing_ok=False):
        if self.suffix == ".jpg":
            raise PermissionError(13, "in use")
        unlink(self, missing_ok)
    monkeypatch.setattr(Path, "unlink", busy)
    store.forget_everything()
    assert not store.objects() and (store.snapshots / file).exists()
    store.close()
    monkeypatch.undo()
    store = Store(tmp_path / "data")  # the next start tidies up
    assert not (store.snapshots / file).exists()
    store.close()


def test_models_of_earlier_versions_are_tidied_away(tmp_path, monkeypatch):
    from cheddar import models
    monkeypatch.setenv("CHEDDAR_MODELS", str(tmp_path))
    for name in ("asr-encoder.ort", "mine.txt", *(local for local, _ in models.MODELS["ears"][2].values())):
        (tmp_path / name).write_text("x")
    models.fetch("ears")
    assert not (tmp_path / "asr-encoder.ort").exists() and (tmp_path / "mine.txt").exists() and not models.missing(["ears"])
