"""Taking a file away so that it can be had back: into Windows' recycle bin, or else into a folder next to it."""

import os
import re
from pathlib import Path

from . import pc
from .longpaths import long

ASIDE = "Cheddar removed"


def take(path):
    """Returns "bin" or "folder", or None if the file stayed where it was."""
    path = os.path.abspath(path)
    if pc.WINDOWS and _has_bin(path) and _to_bin(path):
        return "bin"
    try:
        place = os.path.join(os.path.dirname(path), ASIDE)
        os.makedirs(long(place), exist_ok=True)
        stem, ending = os.path.splitext(os.path.basename(path))
        target, n = os.path.join(place, stem + ending), 2
        while os.path.lexists(long(target)):
            target, n = os.path.join(place, f"{stem} ({n}){ending}"), n + 1
        os.rename(long(path), long(target))
        return "folder"
    except OSError:
        return None


def _has_bin(path):
    """Windows deletes for good, without saying, on network and removable drives, past 260 letters, when the bin is switched
    off, and when the file is larger than the bin. Only say yes when none of that is so."""
    import ctypes
    import winreg
    root = Path(path).anchor
    if len(path) >= 260 or ctypes.windll.kernel32.GetDriveTypeW(root) != 3:       # 3: a drive that is built in
        return False
    volume = ctypes.create_unicode_buffer(64)
    if not ctypes.windll.kernel32.GetVolumeNameForVolumeMountPointW(root, volume, 64):
        return False
    guid = re.search(r"\{[^}]+\}", volume.value)

    def value(key, name):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\Windows\CurrentVersion\{key}") as opened:
                return winreg.QueryValueEx(opened, name)[0]
        except OSError:
            return None
    bin_ = rf"Explorer\BitBucket\Volume\{guid[0]}"
    most = value(bin_, "MaxCapacity")
    return not (value(r"Policies\Explorer", "NoRecycleFiles") or value(bin_, "NukeOnDelete") or most is not None and os.path.getsize(path) > most << 20)


def _to_bin(path):
    import ctypes
    from ctypes import wintypes

    class Operation(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("func", wintypes.UINT), ("source", ctypes.c_void_p), ("target", ctypes.c_void_p), ("flags", ctypes.c_ushort),
                    ("aborted", wintypes.BOOL), ("mappings", ctypes.c_void_p), ("title", wintypes.LPCWSTR)]
    names = ctypes.create_unicode_buffer(path + "\0")       # the list of names ends with two zeros
    # delete, so that it can be undone, without asking or showing anything; but ask if it would be for good
    operation = Operation(None, 3, ctypes.cast(names, ctypes.c_void_p), None, 0x40 | 0x10 | 0x4 | 0x400 | 0x4000, False, None, None)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation)) == 0 and not operation.aborted and not os.path.lexists(path)
