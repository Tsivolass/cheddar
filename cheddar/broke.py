"""What did I break: the files that changed since the project last worked, set against the errors in Unity's log, and against what makes games slow.

git is only asked for what it has stored. It is never asked to look at the project's files itself, because a repository's own settings can make it
start programs when it does that.
"""

import difflib
import hashlib
import logging
import os
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from . import devlog, text, unity, unityfiles

log = logging.getLogger("cheddar")

CODE = 1 << 20              # bytes of a script that I compare line by line
MOST_LINES = 40             # changed lines of a file that the page shows
MOST_FILES = 15             # files with their lines
MOST_NAMES = 200            # changed files that are listed at all
FOLDERS = ("Assets/", "Packages/")
ART = {".png", ".jpg", ".jpeg", ".tga", ".psd", ".tif", ".tiff", ".exr", ".hdr", ".bmp", ".fbx", ".obj", ".blend"}
_PLAIN = {"float", "int", "string", "bool", "void", "object", "double", "class", "the", "type", "unityengine", "system", "vector2", "vector3", "gameobject", "transform", "monobehaviour", "value", "method"}


class Git:
    """What the repository of a project has stored, or nothing at all."""

    def __init__(self, project, program=None):
        self.project = Path(project)
        self.program = program or devlog.git_program()

    def ask(self, *args):
        """What git prints, or None."""
        if not self.program or not devlog.repository(self.project):
            return None
        command = [self.program, "-C", str(self.project), "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}", "-c", "log.showSignature=false", "--no-pager", *args]
        try:
            done = subprocess.run(command, capture_output=True, timeout=30, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                  env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""})
        except (OSError, subprocess.TimeoutExpired) as error:
            log.info("git didn't answer: %s", error)
            return None
        return done.stdout if done.returncode == 0 else None

    def head(self):
        return (self.ask("rev-parse", "--verify", "-q", "HEAD") or b"").decode().strip()

    def before(self, at):
        """The last commit before that moment."""
        return (self.ask("rev-list", "-1", f"--before=@{int(at)} +0000", "HEAD", "--") or b"").decode().strip()

    def tree(self, commit):
        """{path inside the project: (hash, size)} of the files in a commit, or None."""
        out = self.ask("ls-tree", "-r", "-z", "-l", commit, "--") if commit else None
        if out is None:
            return None
        found = {}
        for row in out.split(b"\0"):
            about, _, name = row.partition(b"\t")
            about = about.split()
            if len(about) == 4 and about[1] == b"blob":
                found[name.decode("utf-8", "surrogateescape")] = about[2].decode(), int(about[3])
        return found

    def content(self, sha):
        return self.ask("cat-file", "blob", sha)


def _blob(data, length):
    return (hashlib.sha1 if length == 40 else hashlib.sha256)(b"blob %d\0%s" % (len(data), data)).hexdigest()


def _same(file, size, old, git):
    """(is it what the commit has?, the size it had then). Without reading more than has to be."""
    sha, old_size = old
    if 100 < old_size < 200:        # a pointer of git's large file storage
        pointer = git.content(sha) or b""
        found = re.match(rb"version https://git-lfs\S+\noid sha256:([0-9a-f]{64})\nsize (\d+)", pointer)
        if found:
            if size != int(found[2]):
                return False, int(found[2])
            with open(file, "rb") as f:
                return hashlib.file_digest(f, "sha256").hexdigest() == found[1].decode(), size
    if size < old_size or (size > old_size and size > CODE * 5):        # Windows line ends only make a file longer
        return False, old_size
    if size > CODE * 5:     # a piece at a time: art can be very large
        with open(file, "rb") as f:
            return hashlib.file_digest(f, lambda: (hashlib.sha1 if len(sha) == 40 else hashlib.sha256)(b"blob %d\0" % size)).hexdigest() == sha, old_size
    data = file.read_bytes()
    return _blob(data, len(sha)) == sha or b"\r\n" in data and _blob(data.replace(b"\r\n", b"\n"), len(sha)) == sha, old_size


def changes(project, since, commit="", git=None, check=lambda: None):
    """(files changed since `since`, whether git could say what they were before). Each: {"path", "at", "new", "deleted", "size", "was", "sha"}."""
    git = git or Git(project)
    tree = git.tree(commit or git.before(since))
    there, out = set(), []
    for top in FOLDERS:
        for file, inside, about in unityfiles.walk(Path(project) / top, check):
            name = top + inside
            there.add(name)
            if name.endswith(".meta") or about.st_mtime < since:
                continue
            old = tree.get(name) if tree is not None else None
            row = {"path": name, "at": about.st_mtime, "new": tree is not None and old is None, "deleted": False, "size": about.st_size, "was": 0, "sha": ""}
            if old:
                check()
                try:
                    same, row["was"] = _same(file, about.st_size, old, git)
                except OSError:
                    continue
                if same:
                    continue
                row["sha"] = old[0]
            out.append(row)
    out += [{"path": name, "at": 0.0, "new": False, "deleted": True, "size": 0, "was": size, "sha": sha}
            for name, (sha, size) in (tree or {}).items() if name.startswith(FOLDERS) and name.endswith(".cs") and name not in there]
    out.sort(key=lambda r: -r["at"])
    return out, tree is not None


def versions(project, row, git):
    """(lines before, lines now) of a script. Before is None if I can't know it."""
    def lines(data):
        return data.decode("utf-8-sig", "replace").splitlines()
    try:
        now = [] if row["deleted"] else lines((Path(project) / row["path"]).read_bytes()) if row["size"] <= CODE else []
    except OSError:
        now = []
    if row["new"]:
        return [], now
    old = git.content(row["sha"]) if row["sha"] and row["was"] <= CODE else None
    return None if old is None else lines(old), now


def difference(old, new):
    """[{"n", "kind": "+" or "-", "text"}] of the changed lines, `n` counted in the file as it is now."""
    out = []
    for tag, a, b, c, d in difflib.SequenceMatcher(None, old, new, autojunk=len(old) > 3000).get_opcodes():
        if tag != "equal":
            out += [{"n": c + 1, "kind": "-", "text": line[:200]} for line in old[a:b]]
            out += [{"n": n + 1, "kind": "+", "text": new[n][:200]} for n in range(c, d)]
    return out


def names_in(errors):
    """The names that the errors put in quotes."""
    found = [word for e in errors for quoted in re.findall(r"[‘'`]([^‘’'`]+)['’]", e.words) for word in re.split(r"\W+", re.sub(r"\(.*", "", quoted))]
    return list(dict.fromkeys(w for w in found if len(w) > 2 and w.lower() not in _PLAIN and not w.isdigit()))


def _defines(words, name):
    name = re.escape(name)
    return bool(re.search(rf"\b(?:class|struct|interface|enum)\s+{name}\b|\b(?!new\b|return\b|else\b|await\b)[\w<>\[\],]+\??\s+{name}\s*(?:\(|;|=[^=]|{{)", words))


def rank(project, rows, errors, git, check=lambda: None):
    """The changed scripts, the likeliest cause first, each with its changed "lines", a "score" and the "names" of the errors that it has to do with."""
    names, out = names_in(errors), []
    for row in [r for r in rows if r["path"].endswith(".cs")][:MOST_NAMES]:
        check()
        old, new = versions(project, row, git)
        lines = difference(old, new) if old is not None else []
        now, gone = "\n".join(new), "\n".join(x["text"] for x in lines if x["kind"] == "-")
        linked = []                                     # (how much it says, name)
        for name in names:
            word = rf"\b{re.escape(name)}\b"
            if re.search(word, gone) and not _defines(now, name):
                linked.append((30, name))               # it was here, and it's gone
            elif _defines(now, name):
                linked.append((20, name))
            elif re.search(word, now):
                linked.append((10, name))
        linked.sort(key=lambda found: -found[0])
        score = sum(weight for weight, _ in linked) + (100 if any(e.file == row["path"] for e in errors) else 0)
        linked = [name for _, name in linked]
        out.append({**row, "score": score, "names": linked, "lines": lines, "text": new, "old": old})
    out.sort(key=lambda r: (-r["score"], -r["at"]))
    return out


# -- what makes a game slower ------------------------------------------------------------------------------------------------

COSTLY = (      # the worst first
    ("searches the whole scene with Find", r"\bFindObjectsOfType\w*|\bFindObjectOfType\b|\bFind(?:Any|First)ObjectByType\b|\bFindObjectsByType\b|\bGameObject\s*\.\s*Find\w*|\bFind(?:GameObjects?)?WithTag\b"),
    ("makes new objects with Instantiate", r"\bInstantiate\s*[<(]"),
    ("writes to the log", r"\bDebug\s*\.\s*Log\w*"),
    ("uses LINQ", r"\.\s*(?:Where|Select|ToList|ToArray|OrderBy|OrderByDescending|FirstOrDefault|Any)\s*(?:<[\w, ]+>)?\s*\("),
    ("uses GetComponent", r"\bGetComponents?(?:InChildren|InParent)?\s*[<(]"),
    ("builds text", r'\$@?"|""\s*\+|\+\s*""|\.ToString\s*\(|\bstring\s*\.\s*(?:Format|Concat|Join)\b'),
    ("uses Camera.main", r"\bCamera\s*\.\s*main\b"))


def bare(lines):
    """The same lines without comments and without what stands inside quotes."""
    words = "\n".join(lines)
    blank = lambda m: '""' + "\n" * m[0].count("\n") if m[0][0] in "\"'$@" else "\n" * m[0].count("\n")
    return re.sub(r'//[^\n]*|/\*.*?(?:\*/|\Z)|(?:\$@|@\$|@)"(?:[^"]|"")*"|\$?"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])+\'',
                  lambda m: ("$" if m[0].startswith("$") else "") + blank(m), words, flags=re.S).split("\n")


def every_frame(lines):
    """{line number: "Update"} of the lines that run again and again."""
    words = "\n".join(bare(lines))
    out = {}
    for found in re.finditer(r"\bvoid\s+(Update|FixedUpdate|LateUpdate)\s*\(\s*\)", words):
        at = found.end()
        opened = re.compile(r"\s*(\{|=>)").match(words, at)
        if not opened:
            continue
        end, depth = opened.end(), 1
        if opened[1] == "=>":
            end = words.find(";", end)
        else:
            while depth and end < len(words):
                depth += {"{": 1, "}": -1}.get(words[end], 0)
                end += 1
        first = words.count("\n", 0, at) + 1
        for n in range(first, words.count("\n", 0, end if end >= 0 else len(words)) + 2):
            out[n] = found[1]
    return out


def slow(ranked, rows):
    """[{"path", "line", "what", "method", "at", "new"}] of what was added that costs time, the worst first. `new`: False if I can't know that it was added."""
    found = []
    for row in ranked:
        if row["deleted"]:
            continue
        methods = every_frame(row["text"])
        added = None if row["old"] is None else {x["n"] for x in row["lines"] if x["kind"] == "+"}
        clean = bare(row["text"])
        for n, method in methods.items():
            if n > len(clean) or added is not None and n not in added:
                continue
            for order, (what, pattern) in enumerate(COSTLY):
                if re.search(pattern, clean[n - 1]):
                    found.append({"order": order, "path": row["path"], "line": n, "what": what, "method": method, "at": row["at"], "new": added is not None})
                    break
    for row in rows:        # pictures and models that became much bigger
        if Path(row["path"]).suffix.lower() in ART and (row["was"] and row["size"] > max(2 * row["was"], row["was"] + (1 << 20)) or row["new"] and row["size"] > 20 << 20):
            found.append({"order": 0.5 if row["size"] > 8 << 20 else 5.5, "path": row["path"], "line": 0, "method": "", "at": row["at"], "new": True,
                          "what": f"went from {_size(row['was'])} to {_size(row['size'])}" if row["was"] else f"is new and has {_size(row['size'])}"})
    found.sort(key=lambda f: (f["order"], -f["at"]))
    return [{k: v for k, v in f.items() if k != "order"} for f in found]


def _size(size):
    return f"{size / (1 << 20):.0f} MB" if size >= 1 << 20 else f"{max(1, round(size / 1024))} KB"


# -- saying it -----------------------------------------------------------------------------------------------------------------


def moment(at, now):
    """"today at 6:20 PM", "yesterday at 9:00 AM", "on Monday at ...", and only the day for its beginning."""
    then, today = datetime.fromtimestamp(at), datetime.fromtimestamp(now)
    days = (today.date() - then.date()).days
    day = "today" if days <= 0 else "yesterday" if days == 1 else f"on {then.strftime('%A')}" if days < 7 else f"on {then.day} {then.strftime('%B')}"
    return day if then == datetime.combine(then.date(), datetime.min.time()) else f"{day} at {text.clock(then)}"


def yesterday(now):
    return datetime.combine(datetime.fromtimestamp(now).date() - timedelta(days=1), datetime.min.time()).timestamp()


def errors_of(project, store, clock):
    """The errors in Unity's log that are about files of this project."""
    reader = unity.Unity(store, clock=clock)
    reader.read()
    found = [*reader.errors, *reversed(reader.crashes[-3:])]
    return [e for e in found if not e.file or (Path(project) / e.file).is_file()]


def look(project, store, since, commit="", clock=None, git=None, check=lambda: None):
    """Everything about what changed since `since`: {"git", "files", "errors", "slow", "all"}."""
    git = git or Git(project)
    rows, known = changes(project, since, commit, git, check)
    errors = errors_of(project, store, clock)
    ranked = rank(project, rows, errors, git, check)
    return {"git": known, "files": ranked, "errors": errors, "slow": slow(ranked, rows), "all": rows}


def _stem(path):
    return Path(path).name


def _line_of(row, errors):
    """(the changed line to name, the error's line if the error is in this file)."""
    changed = [x["n"] for x in row["lines"] if x["kind"] == "+"] or [x["n"] for x in row["lines"]]
    error = next((e.line for e in errors if e.file == row["path"]), 0)
    if not changed:
        return 0, error
    if error:
        return min(changed, key=lambda n: abs(n - error)), error
    named = [x["n"] for x in row["lines"] if any(re.search(rf"\b{re.escape(n)}\b", x["text"]) for n in row["names"])]
    return (named or changed)[0], 0


def answer(found, last, now):
    """One sentence about what was probably broken. `last`: (when it last worked, "your last build that worked")."""
    errors, files = found["errors"], found["files"]
    since = f"{last[1]}, {moment(last[0], now)}" if last[1] else moment(last[0], now)
    in_error = next((e for e in errors if e.file), None)
    if not files:
        if in_error:
            return f"No script changed since {since}. The error is in {_stem(in_error.file)}, line {in_error.line}."
        other = found["all"]
        return f"No script changed since {since}, but {_stem(other[0]['path'])} did." if other else f"Nothing in the project changed since {since}."
    best = files[0]
    if not errors:
        many = f"{len(files)} scripts changed, the latest" if len(files) > 1 else "one script changed:"
        return f"I see no errors in Unity. Since {since}, {many} {_stem(best['path'])}."
    if not best["score"]:
        where = f"The error is in {_stem(in_error.file)}, line {in_error.line}, which you haven't changed. " if in_error else "I can't tie the error to a change. "
        return f"{where}The latest script you changed is {_stem(best['path'])}."
    line, error = _line_of(best, errors)
    how = "deleted it" if best["deleted"] else "added it" if best["new"] else f"changed line {line}" if line else "changed it"
    when = "" if best["deleted"] else f" {moment(best['at'], now)}"
    if error:
        where = ", and the error is there" if line and abs(line - error) <= 3 else f", and the error is at line {error}"
    else:
        where = f", and the error in {_stem(in_error.file) if in_error else 'Unity'} names {best['names'][0]}"
    return f"I think it's {_stem(best['path'])}: you {how}{when}{where}."


def slow_answer(found, last, now):
    if not found["slow"]:
        return f"I see nothing that should make it slower in what changed since {moment(last[0], now)}."
    first = found["slow"][0]
    name = _stem(first["path"])
    if not first["line"]:
        return f"I think it's {name}: it {first['what']}."
    if first["new"]:
        return f"I think it's {name}: line {first['line']} {first['what']} in {first['method']}, added {moment(first['at'], now)}."
    return f"I think it may be {name}: line {first['line']} {first['what']} in {first['method']}. Without git I can't tell if that line is new."

