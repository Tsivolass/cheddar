"""Using the graphics card: which one there is, and installing what the neural networks need for it.

There are three builds of ONNX Runtime, and only one of them can be installed at a time: the usual one for the processor, one for
NVIDIA cards (CUDA), and one for any card on Windows (DirectML). `cheddar gpu` downloads the right one before it touches
anything, tries it with a real model, and puts the usual one back if it doesn't work.
"""

import importlib.metadata
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

from . import CheddarError

WINDOWS = sys.platform == "win32"
USUAL, NVIDIA, ANY = "onnxruntime", "onnxruntime-gpu", "onnxruntime-directml"
# Everything the NVIDIA build needs, so that nobody has to install CUDA. cuDNN brings cuBLAS.
WANTED = {NVIDIA: ["onnxruntime-gpu[cuda,cudnn]>=1.30"], ANY: ["onnxruntime-directml>=1.24"]}
PROVIDERS = {"CUDAExecutionProvider": "NVIDIA", "DmlExecutionProvider": "DirectML"}
SIZE = {NVIDIA: "about 1.3 GB", ANY: "about 30 MB"}


def card():
    """{"name", "memory" in MB, "driver"} of the NVIDIA card, or None."""
    program = shutil.which("nvidia-smi")
    if not program:
        return None
    try:
        out = subprocess.run([program, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"], capture_output=True, text=True,
                             timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        name, memory, driver = (part.strip() for part in out.strip().splitlines()[0].rsplit(",", 2))
        return {"name": name, "memory": int(float(memory)), "driver": driver}
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def installed():
    """The builds that are here. More than one is trouble: they overwrite each other's files."""
    out = []
    for name in (USUAL, NVIDIA, ANY):
        try:
            out.append((name, importlib.metadata.version(name)))
        except importlib.metadata.PackageNotFoundError:
            pass
    return out


def providers():
    """What to run a model on, best first."""
    import onnxruntime as ort
    available = ort.get_available_providers()
    if "CUDAExecutionProvider" in available:
        _load_cuda(ort)
        # Take only as much of the card's memory as is needed: a game or Unity wants the rest.
        return [("CUDAExecutionProvider", {"arena_extend_strategy": "kSameAsRequested", "cudnn_conv_algo_search": "HEURISTIC"}), "CPUExecutionProvider"]
    return [p for p in ("DmlExecutionProvider", "CPUExecutionProvider") if p in available]


_loaded = False


def _load_cuda(ort):
    """Find CUDA among the installed packages. Without this, Windows doesn't look there."""
    global _loaded
    if not _loaded:
        _loaded = True
        try:
            ort.preload_dlls(directory="")
        except Exception as error:     # then the session falls back to the processor by itself
            print(f"(The graphics card's files wouldn't load: {error})")


def on_card(session):
    """Does this session really run on the card? ONNX Runtime falls back to the processor without an error."""
    return session.get_providers()[0] in PROVIDERS


def probe():
    """Run the detector on whatever is installed. Meant for its own process."""
    import numpy as np

    from .detect import Detector
    detector = Detector(size="medium")
    picture = np.random.default_rng(1).integers(0, 255, (720, 1280, 3), np.uint8)
    times = []
    for _ in range(8):
        began = time.perf_counter()
        detector.quick(picture)
        times.append(time.perf_counter() - began)
    return {"provider": detector.session.get_providers()[0], "ms": round(sorted(times)[2] * 1000)}


def _try():
    """probe() in a fresh process, or None if that crashed."""
    done = subprocess.run([sys.executable, "-m", "cheddar.graphics"], capture_output=True, text=True, timeout=600,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        print("  " + ((done.stderr or done.stdout).strip().splitlines() or ["It stopped without saying why."])[-1][:300])
        return None


def parts():
    """The pieces of CUDA that came with the build for NVIDIA. Together a few gigabytes, so they go when it goes."""
    names = {(d.metadata["Name"] or "").lower() for d in importlib.metadata.distributions()}
    return [] if "torch" in names else sorted(n for n in names if n.startswith("nvidia-"))


def _pip(*words, quiet=True):
    done = subprocess.run([sys.executable, "-m", "pip", *words, "--disable-pip-version-check", *(["--quiet"] if quiet else [])])
    return done.returncode == 0


def _swap(folder, new):
    """Replace what is installed by `new` (names of packages), from files in `folder`."""
    names = [name for name, _ in installed()] + (parts() if NVIDIA not in new[0] else [])
    if names and not _pip("uninstall", "-y", *names):
        raise CheddarError("I couldn't remove the old build. Is Cheddar still running? Stop it first, then try again.")
    return _pip("install", "--no-index", "--find-links", folder, *new)


def switch(on=True):
    """Install the build for the card in this computer, or go back to the processor. Returns a sentence."""
    if importlib.util.find_spec("pip") is None:
        raise CheddarError("This Python has no pip, so I can't install anything. Use the Python in Cheddar's own folder.")
    before = installed()
    found = card()
    if on:
        plans = ([NVIDIA] if found or not WINDOWS else []) + ([ANY] if WINDOWS else [])
        if not found and not WINDOWS:
            raise CheddarError("I can't find an NVIDIA card. nvidia-smi doesn't answer, so its driver may be missing.")
        if found:
            print(f"Found {found['name']} with {found['memory'] // 1000} GB, driver {found['driver']}.")
    else:
        plans = []
    if NVIDIA in plans and min(shutil.disk_usage(p).free for p in (tempfile.gettempdir(), sys.prefix)) < 8e9:
        raise CheddarError("That needs 8 GB of free space while installing, and there is less. I changed nothing.")
    with tempfile.TemporaryDirectory(prefix="cheddar-gpu-", ignore_cleanup_errors=True) as folder:
        print("Downloading the usual build first, to be able to go back.")
        if not _pip("download", "--dest", folder, "--only-binary", ":all:", USUAL + ">=1.30"):
            raise CheddarError("The download didn't work, so I changed nothing. Check the internet connection and try again.")
        for build in plans:
            print(f"Downloading the build for {'NVIDIA cards' if build == NVIDIA else 'any graphics card'}, {SIZE[build]}.")
            if not _pip("download", "--dest", folder, "--only-binary", ":all:", *WANTED[build], quiet=False):
                print("  That download didn't work.")
                continue
            if _swap(folder, WANTED[build]):
                print("Trying it")
                result = _try()
                if result and result["provider"] in PROVIDERS:
                    return (f"It works. The detector takes {result['ms']} milliseconds for a picture on the {PROVIDERS[result['provider']]} card. I'll use the "
                            "most accurate detector from now on; it is downloaded the next time I start.")
            print("  The networks don't run on the card with this build.")
        if not _swap(folder, [USUAL]):
            raise CheddarError(f"I couldn't put the usual build back. Run: {sys.executable} -m pip install --force-reinstall onnxruntime")
    if not on:
        return "I use the processor again."
    why = " Its driver may be too old: the newest one is at nvidia.com/drivers." if found else ""
    return f"The graphics card doesn't work for this, so I put everything back as it was and use the processor.{why}" if before else "I use the processor."


def advice():
    """A line for whoever starts Cheddar, if there is something to gain or to repair. None otherwise."""
    builds = [name for name, _ in installed()]
    if len(builds) > 1:
        return "Two builds of ONNX Runtime are installed over each other, after an update for example. Repair it with: python -m cheddar gpu"
    if builds == [USUAL] and card():
        return f"This computer has a {card()['name']}, which I'm not using. With it I recognise more: stop me, then run python -m cheddar gpu"
    return None


if __name__ == "__main__":
    print(json.dumps(probe()))
