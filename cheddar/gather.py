"""Which files searching.py may look at, and which never."""

import os
import re
import stat
from pathlib import Path

from . import contents, pc

MOST = 30_000           # files
LARGE = {"doc": 50 << 20, "photo": 40 << 20, "asset": 200 << 20}
# Folders of programs, of things that are made again by themselves, and of what browsers keep.
NOT_FOLDERS = {"node_modules", "library", "temp", "packagecache", "__pycache__", "appdata", "$recycle.bin", "program files", "program files (x86)", "programdata",
               "windows", "system volume information", "venv", "env", "site-packages", "obj", "user data", "firefox", "chrome", "keys", "ssh", "gnupg", "wallets"}
# In a game any of those can be the name of a folder of assets, and so can "secret".
NOT_IN_ASSETS = {"node_modules", "temp", "packagecache", "__pycache__"}
# Names that say there are keys or passwords inside.
SECRET = re.compile(r"(?i)^\.env|\.(?:kdbx?|pem|key|pfx|p12|ppk|asc|gpg|ovpn|wallet|keystore|jks)$|^id_(?:rsa|dsa|ecdsa|ed25519)|wallet\.dat|passw|pwd|credential|secret|recovery|seed ?phrase|κωδικ|συνθηματικ")
# Windows: hidden, system, and the three ways of saying "this is in the cloud, and reading it would download it".
HIDDEN, SYSTEM, AWAY = 0x2, 0x4, 0x1000 | 0x40000 | 0x400000
MOUNT = 0xA0000003      # a junction

ASSETS = {"png": "texture", "jpg": "texture", "jpeg": "texture", "tga": "texture", "psd": "texture", "tif": "texture", "tiff": "texture", "bmp": "texture", "exr": "texture", "hdr": "texture",
          "mat": "material", "fbx": "model", "obj": "model", "blend": "model", "gltf": "model", "glb": "model", "dae": "model",
          "wav": "sound", "mp3": "sound", "ogg": "sound", "aiff": "sound", "aif": "sound", "flac": "sound", "prefab": "prefab"}


def unity_project(names):
    return "ProjectSettings" in names and "Assets" in names


def skipped(entry, info):
    """Is this one not to be looked at, whatever it is?"""
    flags = getattr(info, "st_file_attributes", 0)
    return (entry.name.startswith((".", "$", "~")) or flags & (HIDDEN | SYSTEM) or stat.S_ISLNK(info.st_mode)
            or getattr(info, "st_reparse_tag", 0) == MOUNT or flags & AWAY and not entry.is_dir(follow_symlinks=False))


def walk(top, assets=False, stop=lambda: False):
    """(path, size, when it changed, kind, what) of every file under a folder that may be read. Never follows a link."""
    waiting = [str(top)]
    while waiting and not stop():
        here = waiting.pop()
        try:
            with os.scandir(here) as entries:
                entries = list(entries)
        except OSError:
            continue
        if not assets and unity_project({e.name for e in entries}):
            continue        # its pictures are textures, which are looked for as assets
        for entry in entries:
            try:
                info = entry.stat(follow_symlinks=False)
                if skipped(entry, info):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name.lower() not in (NOT_IN_ASSETS if assets else NOT_FOLDERS):
                        waiting.append(entry.path)
                    continue
                if not entry.is_file(follow_symlinks=False) or not assets and SECRET.search(entry.name):
                    continue
                entry.path.encode()         # a name that isn't proper letters can't be kept or said
            except (OSError, UnicodeEncodeError):
                continue
            ending = contents.kind_of(entry.name)
            what = ASSETS.get(ending, "") if assets else ""
            kind = "asset" if what else "" if assets else "doc" if ending in contents.DOCUMENTS else "photo" if ending in contents.PICTURES else ""
            if kind and info.st_size <= LARGE[kind]:
                if what == "texture" and "sprite" in entry.path.lower():
                    what = "sprite"
                yield entry.path, info.st_size, info.st_mtime, kind, what


def usual_folders(computer):
    """Documents, Desktop, Downloads and Pictures, and what OneDrive has of them."""
    found = [computer.folder(name) for name in ("documents", "desktop", "downloads", "pictures")]
    if pc.WINDOWS:
        for cloud in (os.environ.get(v) for v in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")):
            if cloud:
                found += [Path(cloud) / name for name in ("Documents", "Desktop", "Pictures")]
    there = dict.fromkeys(str(f) for f in found if f and Path(f).is_dir())
    return [f for f in there if not any(Path(o) in Path(f).parents for o in there)]
