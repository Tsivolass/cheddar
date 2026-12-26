"""Changing the build of ONNX Runtime, with a pretend pip."""

from types import SimpleNamespace

import pytest

from cheddar import CheddarError, detect, graphics


class Computer:
    """Which builds are installed, and which of them work here."""

    def __init__(self, monkeypatch, card=True, windows=True, works=()):
        self.builds, self.works, self.fails, self.done, self.parts, self.free = ["onnxruntime"], works, (), [], [], 50e9
        monkeypatch.setattr(graphics, "WINDOWS", windows)
        monkeypatch.setattr(graphics, "card", lambda: {"name": "NVIDIA GeForce RTX 3070", "memory": 8192, "driver": "580.1"} if card else None)
        monkeypatch.setattr(graphics, "installed", lambda: [(b, "1.32.0") for b in self.builds])
        monkeypatch.setattr(graphics, "parts", lambda: self.parts)
        monkeypatch.setattr(graphics.shutil, "disk_usage", lambda path: SimpleNamespace(free=self.free))
        monkeypatch.setattr(graphics.importlib.util, "find_spec", lambda name: name)
        monkeypatch.setattr(graphics, "_pip", self.pip)
        monkeypatch.setattr(graphics, "_try", self.attempt)

    def pip(self, verb, *words, quiet=True):
        packages = [w.split("[")[0].split(">")[0] for w in words if w.startswith(("onnxruntime", "nvidia-"))]
        self.done.append((verb, *packages))
        if any((verb, p) in self.fails for p in packages):
            return False
        if verb == "uninstall":
            self.builds = [b for b in self.builds if b not in packages]
            self.parts = [p for p in self.parts if p not in packages]
        elif verb == "install":
            self.builds += packages
            self.parts = self.parts + ["nvidia-cublas"] * ("onnxruntime-gpu" in packages)
        return True

    def attempt(self):
        provider = {"onnxruntime-gpu": "CUDAExecutionProvider", "onnxruntime-directml": "DmlExecutionProvider"}[self.builds[0]]
        return {"provider": provider if self.builds[0] in self.works else "CPUExecutionProvider", "ms": 12}


def test_an_nvidia_card(monkeypatch):
    pc = Computer(monkeypatch, works=("onnxruntime-gpu",))
    said = graphics.switch()
    assert pc.builds == ["onnxruntime-gpu"] and "It works" in said and "12 milliseconds" in said


def test_a_card_that_is_too_old_for_cuda_uses_directml(monkeypatch):
    pc = Computer(monkeypatch, works=("onnxruntime-directml",))
    assert "DirectML" in graphics.switch() and pc.builds == ["onnxruntime-directml"]


def test_everything_goes_back_when_nothing_works(monkeypatch):
    pc = Computer(monkeypatch)
    assert "put everything back" in graphics.switch() and pc.builds == ["onnxruntime"] and pc.parts == []
    pc = Computer(monkeypatch, card=False, windows=False)
    with pytest.raises(CheddarError, match="can't find an NVIDIA card"):
        graphics.switch()
    assert pc.builds == ["onnxruntime"]


def test_no_room_on_the_disk(monkeypatch):
    pc = Computer(monkeypatch, works=("onnxruntime-gpu",))
    pc.free = 3e9
    with pytest.raises(CheddarError, match="free space"):
        graphics.switch()
    assert pc.done == []


def test_without_internet_nothing_changes(monkeypatch):
    pc = Computer(monkeypatch, works=("onnxruntime-gpu",))
    pc.fails = (("download", "onnxruntime"),)
    with pytest.raises(CheddarError, match="changed nothing"):
        graphics.switch()
    assert pc.builds == ["onnxruntime"] and not any(verb == "uninstall" for verb, *_ in pc.done)


def test_while_the_files_are_in_use(monkeypatch):
    pc = Computer(monkeypatch, works=("onnxruntime-gpu",))
    pc.fails = (("uninstall", "onnxruntime"),)
    with pytest.raises(CheddarError, match="still running"):
        graphics.switch()
    assert pc.builds == ["onnxruntime"]


def test_back_to_the_processor(monkeypatch):
    pc = Computer(monkeypatch)
    pc.builds = ["onnxruntime-gpu", "onnxruntime"]      # after an update
    assert "Two builds" in graphics.advice()
    assert "processor" in graphics.switch(on=False) and pc.builds == ["onnxruntime"]


def test_what_to_advise(monkeypatch):
    pc = Computer(monkeypatch)
    assert "RTX 3070" in graphics.advice()
    pc.builds = ["onnxruntime-gpu"]
    assert graphics.advice() is None
    Computer(monkeypatch, card=False)
    assert graphics.advice() is None


def test_reading_the_card(monkeypatch):
    monkeypatch.setattr(graphics.shutil, "which", lambda name: "nvidia-smi")
    answer = lambda out: monkeypatch.setattr(graphics.subprocess, "run", lambda *a, **k: type("Done", (), {"stdout": out}))
    answer("NVIDIA GeForce RTX 4060 Ti, 8188, 591.44\n")
    assert graphics.card() == {"name": "NVIDIA GeForce RTX 4060 Ti", "memory": 8188, "driver": "591.44"}
    for nonsense in ("", "NVIDIA-SMI has failed because it couldn't communicate with the NVIDIA driver.", "a, b, c"):
        answer(nonsense)
        assert graphics.card() is None


def test_a_session_that_fell_back_gets_the_smaller_detector(monkeypatch):
    class Session:
        def __init__(self, *where):
            self.where = where

        def get_providers(self):
            return list(self.where)
    loaded = []
    monkeypatch.setattr(detect.models, "fetch", lambda name: loaded.append(name) or {name: name})
    monkeypatch.setattr(graphics, "providers", lambda: [("CUDAExecutionProvider", {}), "CPUExecutionProvider"])
    monkeypatch.setattr(detect, "_session", lambda path, threads: Session("CUDAExecutionProvider", "CPUExecutionProvider"))
    assert detect.Detector().size == "large" and loaded == ["detector-large"]
    monkeypatch.setattr(detect, "_session", lambda path, threads: Session("CPUExecutionProvider"))
    assert detect.Detector().size == "medium" and loaded[-1] == "detector"
    assert detect.Detector("small").size == "small"
