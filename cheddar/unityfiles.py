"""Reads the files of a Unity project: which there are, and what stands in its scenes and prefabs. Nothing is ever written into a project.

Scenes are Unity's own kind of YAML and can be very large, so they are read a line at a time, one object after the other, without a YAML library.
"""

import os
import re
from collections import namedtuple
from pathlib import Path

from . import CheddarError, desk, pc

Doc = namedtuple("Doc", "cls id stripped type fields")      # fields: {name: [what stands after it, and the lines below that belong to it]}

HEAD = re.compile(r"^--- !u!(\d+) &(-?\d+)( stripped)?")
FIELD = re.compile(r"^  ([^\s\-][^:]*):(?: (.*))?$")
REF = re.compile(r"\{fileID: (-?\d+)(?:,\s*guid: ([0-9a-f]{32}))?(?:,\s*type: \d+)?\}")
BUILTIN = {"0000000000000000e000000000000000", "0000000000000000f000000000000000", "0" * 32}


def computer_of(a):
    return a.hands.computer if a.hands else pc.Computer()


def project(a, name=""):
    """(name, path) of the Unity project that is meant: the one named, else the one that is open, else the one used last."""
    rows = computer_of(a).unity_projects()
    if not rows:
        raise CheddarError("I don't know any Unity projects on this computer. I get them from Unity Hub.")
    if name:
        found = pc.closest(name, rows, lambda p: p[0], least=0.75)[0]
        if not found:
            raise CheddarError(f"I don't know a project called {name}.")
    else:
        now = a.desk.current() if a.desk else ""
        found = next((p for p in rows if now and desk.same_project(p[0], now)), rows[0])
    return found[0], Path(found[1])


def walk(root, check=lambda: None):
    """(path, path inside, os.stat_result) of every file that Unity would see below `root`. Links aren't followed."""
    todo = [(Path(root), "")]
    while todo:
        folder, inside = todo.pop()
        check()
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    name = entry.name
                    if name.startswith(".") or name.endswith("~"):     # Unity ignores these
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            todo.append((folder / name, f"{inside}{name}/"))
                        elif entry.is_file(follow_symlinks=False):
                            yield folder / name, inside + name, entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
        except OSError:
            continue


def guid_of(meta):
    try:
        with open(meta, "rb") as f:
            found = re.search(rb"^guid: ([0-9a-f]{32})", f.read(300), re.M)
    except OSError:
        return ""
    return found[1].decode() if found else ""


def guids(path, check=lambda: None):
    """{guid: path of the asset} of everything in the project and its packages."""
    path = Path(path)
    roots = [path / "Assets", path / "Packages", path / "Library/PackageCache"]
    try:        # packages that lie somewhere else on this computer
        manifest = (path / "Packages/manifest.json").read_text("utf-8", "replace")
    except OSError:
        manifest = ""
    roots += [(path / "Packages" / there).resolve() for there in re.findall(r'"file:([^"]+)"', manifest)]
    out = {}
    for root in roots:
        for file, _, _ in walk(root, check):
            if file.suffix == ".meta":
                guid = guid_of(file)
                if guid:
                    out[guid] = file.with_suffix("")
    return out


def is_text(path):
    """Is this a scene or asset that was saved as text?"""
    try:
        with open(path, "rb") as f:
            return f.read(5) == b"%YAML"
    except OSError:
        return False


def docs(path, check=lambda: None):
    """The objects of a scene, prefab or asset, one after the other."""
    doc, lines = None, None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for n, line in enumerate(f):
                if n % 5000 == 0:
                    check()
                line = line.rstrip("\r\n")
                head = HEAD.match(line)
                if head:
                    if doc:
                        yield doc
                    doc, lines = Doc(int(head[1]), int(head[2]), bool(head[3]), "", {}), None
                elif doc:
                    if not doc.type:
                        doc = doc._replace(type=line.rstrip(":"))
                        continue
                    field = FIELD.match(line)
                    if field:
                        lines = doc.fields[field[1]] = [field[2] or ""]
                    elif lines is not None:
                        lines.append(line)
    except OSError:
        return
    if doc:
        yield doc


def text_of(doc, name):
    """A field as one piece."""
    return " ".join(line.strip() for line in doc.fields.get(name, ()))


def ref(words):
    """(fileID, guid) of the first reference in a field. (0, "") if there is none."""
    found = REF.search(words)
    return (int(found[1]), found[2] or "") if found else (0, "")


def refs(words):
    return [(int(i), g or "") for i, g in REF.findall(words)]


def number(words, default=0.0):
    try:
        return float(words.strip())
    except ValueError:
        return default


def pair(words, default=(0.0, 0.0)):
    """"{x: 0.5, y: 1}" as (0.5, 1.0)."""
    found = re.search(r"x: ([-\d.eE+]+), y: ([-\d.eE+]+)", words)
    return (number(found[1]), number(found[2])) if found else default


_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "/": "/", " ": " ", "0": "", "a": "", "b": "", "v": "", "f": "", "e": "", "\t": "\t", "_": "\xa0"}


def string(lines):
    """A text as YAML writes it: plain, in quotes, or over several lines."""
    if not lines:
        return ""
    words = lines[0].strip()
    quote = words[:1] if words[:1] in "\"'" else ""
    for line in lines[1:]:
        line = line.strip()
        if not line:
            words += "\n"
        elif quote == '"' and (len(words) - len(words.rstrip("\\"))) % 2:       # the line goes on without a space
            words = words[:-1] + line
        elif words.endswith("\n"):
            words += line
        else:
            words += " " + line
    if quote:
        words = words[1:-1] if words.endswith(quote) else words[1:]
    if quote == "'":
        return words.replace("''", "'")
    if quote != '"':
        return words
    words = re.sub(r"\\(x[0-9a-fA-F]{2}|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}|.)",
                   lambda m: chr(min(int(m[1][1:], 16), 0x10FFFF)) if len(m[1]) > 1 else _ESCAPES.get(m[1], m[1]), words, flags=re.S)
    return words.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


class Scene:
    """What a scene or prefab holds, as far as the names of its objects go: enough to say where something is."""

    def __init__(self, path, guid_paths=None):
        self.path, self.guid_paths = Path(path), guid_paths or {}
        self.objects, self.transforms, self.instances = {}, {}, {}      # by fileID
        self.owner = {}                                                 # fileID of a component: fileID of its GameObject
        self._of = {}                                                   # fileID of a GameObject: fileID of its transform

    def take(self, doc):
        """Remember what of this object is needed to name others."""
        if doc.cls == 1:
            self.objects[doc.id] = {"name": string(doc.fields.get("m_Name")), "active": text_of(doc, "m_IsActive") != "0", "stripped": doc.stripped,
                                    "instance": ref(text_of(doc, "m_PrefabInstance"))[0]}
        elif doc.cls in (4, 224):
            self.transforms[doc.id] = {"object": ref(text_of(doc, "m_GameObject"))[0], "father": ref(text_of(doc, "m_Father"))[0],
                                       "instance": ref(text_of(doc, "m_PrefabInstance"))[0], "stripped": doc.stripped}
        elif doc.cls == 1001:
            words = "\n".join(doc.fields.get("m_Modification", ()))
            named = re.search(r"propertyPath: m_Name\s*\n\s*value: (.*)", words)
            parent = re.search(r"m_TransformParent: \{fileID: (-?\d+)\}", words)
            source = ref(text_of(doc, "m_SourcePrefab"))[1]
            self.instances[doc.id] = {"name": string([named[1]]) if named else "", "parent": int(parent[1]) if parent else 0, "source": source}
        if "m_GameObject" in doc.fields:
            self.owner[doc.id] = ref(text_of(doc, "m_GameObject"))[0]

    def _instance_name(self, number):
        row = self.instances.get(number)
        if not row:
            return "a prefab"
        source = self.guid_paths.get(row["source"])
        return row["name"] or (source.stem if source else "a prefab")

    def where(self, thing):
        """"Level/Enemies/Bat" for a GameObject, a component of one, or a prefab instance."""
        if thing in self.instances:
            names, father = [self._instance_name(thing)], self.instances[thing]["parent"]
        else:
            thing = self.owner.get(thing, thing)
            here = self.objects.get(thing)
            if not here:
                return ""
            names = [self._instance_name(here["instance"]) if here["stripped"] else here["name"]]
            father = self.transforms.get(self.transform_of(thing), {}).get("father", 0)
        seen = set()
        while father and father not in seen:
            seen.add(father)
            up = self.transforms.get(father)
            if not up:
                break
            if up["stripped"]:
                names.append(self._instance_name(up["instance"]))
                father = self.instances.get(up["instance"], {}).get("parent", 0)
            else:
                names.append(self.objects.get(up["object"], {}).get("name", ""))
                father = up["father"]
        return "/".join(n for n in reversed(names) if n)

    def transform_of(self, thing):
        return self._of.get(thing, 0)

    def done(self):
        """Call once everything was taken."""
        self._of = {t["object"]: i for i, t in self.transforms.items() if t["object"]}
        return self
