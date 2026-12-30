"""What is missing in the scenes and prefabs of a Unity project: scripts, materials, meshes, sounds, colliders and files that aren't there any more.

Only what the files themselves show. Whatever a prefab or an override may give is not called missing.
"""

import re
from pathlib import Path

from . import CheddarError, unityfiles
from .unityfiles import BUILTIN, ref, refs, text_of

MOST_ROWS = 500
COLLIDERS = {64, 65, 135, 136, 143, 146, 154}       # 3D
COLLIDERS_2D = {58, 60, 61, 66, 68, 70}
BINARY = "Your scenes are saved as binary, which I can't read. In Unity, open Edit, Project Settings, Editor, and set Asset Serialization to Force Text."
# The most important first.
ORDER = ("a missing prefab", "a missing scene", "a missing script", "a reference to a file that isn't there", "a mesh filter without a mesh", "an empty material",
         "a Rigidbody without a collider", "two audio listeners", "no audio listener", "an audio source without a sound", "a button that does nothing by itself")


def check(path, stop=lambda: None):
    """{"rows": [{"file", "where", "what"}], "total", "files", "unread"} for the project. `stop()` raises if I have to stop."""
    path = Path(path)
    assets = path / "Assets"
    if not assets.is_dir():
        raise CheddarError("That project has no Assets folder.")
    if (path / "Packages/manifest.json").is_file() and not (path / "Library/PackageCache").is_dir():
        raise CheddarError("Unity hasn't fetched the project's packages yet. Open the project in Unity once, then ask me again.")
    files = [file for file, _, _ in unityfiles.walk(assets, stop) if file.suffix in (".unity", ".prefab")]
    text = [file for file in files if unityfiles.is_text(file)]
    if files and not text:
        raise CheddarError(BINARY)
    known = unityfiles.guids(path, stop)
    build = _build_scenes(path)
    rows = [{"file": "Build settings", "where": scene, "what": "a missing scene"} for scene in build if not (path / scene).is_file()]
    for file in sorted(text):
        stop()
        name = file.relative_to(path).as_posix()
        rows += [{"file": name, **row} for row in _file(file, known, stop)]
    rows.sort(key=lambda r: (ORDER.index(r["what"]), r["file"] not in build, r["file"], r["where"]))
    return {"rows": rows[:MOST_ROWS], "total": len(rows), "files": len(text), "unread": len(files) - len(text)}


def _build_scenes(path):
    try:
        words = (path / "ProjectSettings/EditorBuildSettings.asset").read_text("utf-8", "replace")
    except OSError:
        return []
    return [unityfiles.string([found]) for on, found in re.findall(r"-\s+enabled:\s*(\d)\s*\n\s+path:[ \t]*(.*)", words) if on == "1" and found.strip()]


def _file(path, known, stop):
    scene = unityfiles.Scene(path, known)
    found = []                      # (fileID, what)
    parts = {}                      # fileID of a GameObject: the classes of its components
    bodies, filters, listeners, sounds, cameras = [], [], [], [], 0
    for doc in unityfiles.docs(path, stop):
        scene.take(doc)
        if doc.stripped:
            continue
        words = "\n".join("\n".join(v) for v in doc.fields.values())
        owner = ref(text_of(doc, "m_GameObject"))[0]
        if owner:
            parts.setdefault(owner, set()).add(doc.cls)
        on = text_of(doc, "m_Enabled") != "0"
        if doc.cls == 1001:
            source = ref(text_of(doc, "m_SourcePrefab"))[1]
            if source and source not in BUILTIN and source not in known:
                found.append((doc.id, "a missing prefab"))
                continue
        script = ref(text_of(doc, "m_Script")) if doc.cls == 114 else None
        if script is not None and (not script[0] or script[1] and script[1] not in BUILTIN and script[1] not in known):
            found.append((doc.id, "a missing script"))
        elif any(guid and guid not in BUILTIN and guid not in known for _, guid in refs(words.replace("\n", " "))):
            found.append((doc.id, "a reference to a file that isn't there"))
        if doc.cls in (23, 137) and on:
            materials = refs(text_of(doc, "m_Materials"))
            if "m_Materials" in doc.fields and (not materials or any(not i for i, _ in materials)):
                found.append((doc.id, "an empty material"))
        if doc.cls == 137 and on and "m_Mesh" in doc.fields and not ref(text_of(doc, "m_Mesh"))[0]:
            found.append((doc.id, "a mesh filter without a mesh"))
        if doc.cls == 33 and not ref(text_of(doc, "m_Mesh"))[0]:
            filters.append((doc.id, owner))
        if doc.cls == 82 and on and not ref(text_of(doc, "m_audioClip"))[0] and not ref(text_of(doc, "m_Resource"))[0]:
            sounds.append((doc.id, owner))
        if doc.cls in (50, 54) and text_of(doc, "m_IsKinematic") != "1" and text_of(doc, "m_BodyType") in ("", "0"):
            bodies.append((doc.id, owner, COLLIDERS_2D if doc.cls == 50 else COLLIDERS))
        if doc.cls == 81 and on:
            listeners.append((doc.id, owner))
        cameras += doc.cls == 20
        if "m_OnClick" in doc.fields and re.search(r"m_Calls: \[\]", words):
            found.append((doc.id, "a button that does nothing by itself"))
    scene.done()
    children = {}
    for i, t in scene.transforms.items():
        children.setdefault(t["father"], []).append((i, t))
    # What a script may set while the game runs isn't claimed: a mesh or a sound on an object that has one.
    found += [(i, "a mesh filter without a mesh") for i, owner in filters if 114 not in parts.get(owner, ())]
    found += [(i, "an audio source without a sound") for i, owner in sounds if 114 not in parts.get(owner, ())]
    found += [(i, "a Rigidbody without a collider") for i, owner, wanted in bodies if not _collides(scene, parts, children, owner, wanted)]
    if path.suffix == ".unity":
        active = [i for i, owner in listeners if scene.objects.get(owner, {}).get("active", True)]
        found += [(i, "two audio listeners") for i in active[1:]]
        if not listeners and cameras and not scene.instances:
            found.append((0, "no audio listener"))
    return [{"where": scene.where(i) if i else "", "what": what} for i, what in found]


def _collides(scene, parts, children, owner, wanted):
    """Is there a collider on the object or on one below it, or a prefab there that may bring one?"""
    mine = scene.transform_of(owner)
    if scene.objects.get(owner, {}).get("stripped") or any(row["parent"] == mine for row in scene.instances.values()):
        return True
    todo, seen = [(mine, owner)], set()
    while todo:
        transform, thing = todo.pop()
        if parts.get(thing, set()) & wanted:
            return True
        seen.add(transform)
        for i, t in children.get(transform, ()) if transform else ():
            if i not in seen:
                if t["stripped"] or any(row["parent"] == i for row in scene.instances.values()):
                    return True
                todo.append((i, t["object"]))
    return False


def said(result):
    """One sentence: how many, and the most important one."""
    if not result["total"]:
        return "I found nothing missing." if result["files"] else "I found no scenes or prefabs."
    first, n = result["rows"][0], result["total"]
    place = ", ".join(w for w in (Path(first["file"]).stem, first["where"].rsplit("/", 1)[-1]) if w)
    return f"{n} {'thing' if n == 1 else 'things'} to look at. The most important is {first['what']}: {place}."
