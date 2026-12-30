"""Taking things back: earlier versions of files (versions.py), and sorting out photos (photosort.py)."""

import os
import re
from datetime import datetime

from . import atdesk, pc, text, tools, when
from .commands import ROUTES, Reply
from .photosort import Sorter
from .versions import Versions, midnight

EARLY, early = tools.sentences()
BRING = r"(?:bring back|restore|recover|undelete|get back|give me back|go back to|put back|revert|roll back)"
THE = r"(?:(?:the|my|that) )?(?:(?:deleted|old|older|previous|last|earlier) )?(?:(?:version|copy) of )?(?:(?:the|my) )?(?:file )?"
ENDING = re.compile(r"(?:\.|\bdot )(?=\d*[a-z])[a-z0-9]{1,8}$")
# words that mean something else: "restore my memory" is about the copy that a friend keeps
NOT_A_FILE = r"(?:it|that|this|them|everything|all|back|memory(?: back)?|back ?up|(?:safe )?copy(?: of .+)?)"
NO_SAVE = r"(?!.*\b(?:saves?|save ?games?|saved games?|save files?)(?![\w.]))"       # those of games: replays.py
OFF = "I'm not keeping old versions. Say: keep old versions of my files."
NO_PART = "I can't do that in this mode."


def moment(at, now):
    """"09:12", "yesterday at 09:12" or "12 December at 09:12"."""
    day, clock = (midnight(now) - midnight(at)) / 86400, f"{datetime.fromtimestamp(at):%H:%M}"
    if day < 0.5:
        return clock
    return f"yesterday at {clock}" if day < 1.5 else f"{datetime.fromtimestamp(at).day} {datetime.fromtimestamp(at):%B} at {clock}"


def stretch(words, now):
    """(start or None, end) in seconds for "this morning", "3 pm" or "2 hours ago". None if it says no time."""
    t = re.sub(r"^(?:(?:from|as of|at|in|on|to) )+", "", words.strip().replace("a.m.", "am").replace("p.m.", "pm"))
    here = datetime.fromtimestamp(now)
    if re.search(r"\d|\bago\b|o'clock|half past|quarter", t) and (found := when.past_moment(t, here)):
        return None, found.timestamp()
    if found := when.past(t, here):
        return found[0].timestamp(), found[1].timestamp()
    found = when.past_moment(t, here)
    return (None, found.timestamp()) if found else None


# -- earlier versions ------------------------------------------------------------------------------------------------------------


@early(rf"{NO_SAVE}{BRING} {THE}(?P<name>.+?),? (?:back )?(?:to )?(?:as|the way|how) it (?:was|looked)(?: (?P<time>.+))?",
       rf"{NO_SAVE}(?:bring|put) {THE}(?P<name>.+?) back(?: (?:to )?(?:as|the way|how) it (?:was|looked))?(?: (?P<time>(?:from |at )?(?:{when.PAST}|\d.*)))?",
       rf"{NO_SAVE}{BRING} {THE}(?P<name>.+?) (?:from|as of|to) (?P<time>.+)",
       rf"{NO_SAVE}{BRING} {THE}(?P<name>.+?) (?P<time>(?:{when.PAST}))", claude=True)
def _file_back(self, voice, name, time=None):
    return _back(self, voice, name, time)


@early(rf"{NO_SAVE}{BRING} {THE}(?P<name>.+)", r"bring (?:back )?the (?:old|previous|earlier|last) (?:version|copy) of (?P<name>.+)", claude=True)
def _file_back_last(self, voice, name):
    return _back(self, voice, name)


@early(rf"(?:undo|revert|reverse|roll back) (?:all )?(?:of )?(?:my |the )?(?:changes|edits) (?:to|in|on|of) (?:(?:the|my) )?(?:file )?(?P<name>.+?)"
       rf"(?: (?P<time>(?:from )?(?:{when.PAST})))?", claude=True)
def _undo_changes(self, voice, name, time=None):
    return _back(self, voice, name, time, changes=True)


def _back(self, voice, name, time=None, changes=False):
    """Ask whether to bring a file back. None if these words name no file of mine, so that something else may answer."""
    versions = self.tools.versions
    name = name.strip(" ,\"'")
    if versions is None or re.fullmatch(NOT_A_FILE, name):
        return None
    name = atdesk.as_said(self, name)
    a_file = bool(ENDING.search(name.lower()))
    span = None
    if time:
        span = stretch(time, versions.clock())
        if span is None:
            return None
    files = versions.named(name)
    if not (a_file or changes):         # "bring back my keys" is only mine if a file is called just that
        files = [f for f in files if name.lower() in (f.name.lower(), os.path.splitext(f.name)[0].lower())]
    if not files:
        if not (a_file or changes and versions.on):
            return None
        return Reply("I have no copy of that one." if versions.on else OFF)
    self._need_owner(voice, "bring back files")
    if self.store.ghost:
        return Reply("Ghost mode is on.")
    file, now = files[0], versions.current(files[0])
    if span:
        version = versions.pick(file, *span)
    elif changes:
        version = versions.pick(file, end=midnight(versions.clock()))
        if version is None or version.sha == now:
            version = versions.pick(file)
    else:
        version = versions.pick(file)
    if version is None:
        kept = versions.versions(file.id)
        if span and kept:
            return Reply(f"My oldest copy of {file.name} is from {moment(kept[0].at, versions.clock())}.")
        return Reply(f"I have no earlier copy of {file.name}.")
    if version.sha == now:
        return Reply(f"{file.name} is already as it was then.")
    where = f" in {os.path.basename(os.path.dirname(file.path))}" if sum(f.name == file.name for f in files) > 1 else ""

    def yes():
        versions.restore(version.id)
        return Reply("Done.")
    kept = "" if now is None else " The one now is kept."
    return atdesk.ask(self, f"Bring back {file.name}{where} from {moment(version.at, versions.clock())}?{kept}", yes, "Okay, I left it.")


@early(r"(?:undo|reverse|revert) (?:that|it|this)", r"(?:undo|reverse) (?:the |that )?(?P<sure>restore|bringing back)")
def _undo_that(self, voice, sure=None):
    """Only if bringing a file back was the last thing done: other "undo that" keep their meaning."""
    versions = self.tools.versions
    last = versions and self.store.get_state("undo last", None)
    if not last:
        return Reply("There is nothing to undo.") if sure and versions else None
    if not sure and (versions.clock() - last["at"] > 7200 or self.jobs and self.jobs.last > last["at"]):
        return None
    self._need_owner(voice, "bring back files")
    return Reply(f"{versions.undo().name} is as it was before.")


@early(rf"(?:what|which)(?: files?)? (?:did|have) i (?P<verb>change[d]?|edit(?:ed)?|modify|modified|work(?:ed)? on)(?: (?P<time>{when.PAST}))?",
       rf"(?:what|which) files (?:have )?(?P<verb>changed)(?: (?P<time>{when.PAST}))?",
       rf"(?:show|list|tell)(?: me)? (?:what i (?P<verb>changed)|my changes|the files i changed)(?: (?P<time>{when.PAST}))?",
       r"(?P<verb>undo) my day")
def _what_changed(self, voice, verb=None, time=None):
    versions = self.tools.versions
    if versions is None:
        return None
    if not versions.on and not versions.count():
        return None if verb and verb.startswith("work") else Reply(OFF)
    self._known_voice(voice, "read out your files")
    now = versions.clock()
    start, end = stretch(time, now) if time else (midnight(now), now)
    rows = versions.changed(start if start is not None else end - 1800, end)
    said = time or "today"
    if not rows:
        return Reply(f"I see no changed files {said}.")
    self.tools.show("tools#file-history")
    if verb == "undo":
        return Reply(f"You changed {text.pluralize(len(rows), 'file')} today. Pick on the screen what to bring back.")
    words = []
    for file, what, at, lines, old in rows[:4]:
        extra = {"new": ", new", "deleted": ", deleted", "renamed": f", was {old}"}.get(what, f", {text.pluralize(lines, 'line')}" if lines else "")
        words.append(f"{file.name} at {moment(at, now)}{extra}")
    more = [f"{len(rows) - 4} more"] if len(rows) > 4 else []
    return Reply(f"{text.join(words + more)}.", private=True)


@early(rf"(?:show|list)(?: me)? (?:all )?(?:the )?(?:(?:old|older|earlier|previous) )?(?:versions|history) (?:of|for) {THE}(?P<name>.+)",
       rf"(?:what|which) (?:versions|copies) (?:of {THE}(?P<name>.+?) do you have|do you have of {THE}(?P<other>.+))")
def _versions_of(self, voice, name=None, other=None):
    versions = self.tools.versions
    name = atdesk.as_said(self, (name or other).strip()) if versions else ""
    files = versions.named(name) if versions else []
    if not files:
        return Reply("I have no copy of that one.") if versions and ENDING.search(name.lower()) else None
    self._known_voice(voice, "read out your files")
    kept = versions.versions(files[0].id)
    self.tools.show("tools#file-history")
    times = [moment(v.at, versions.clock()) for v in reversed(kept[-4:])]
    return Reply(f"I have {text.pluralize(len(kept), 'version')} of {files[0].name}, from {text.join(times)}.", private=True)


@early(r"(?:keep|save)(?: the)? (?:old|older|earlier|previous) (?:versions|copies) of (?:my |the )?(?:files|documents)",
       r"(?:turn|switch) (?P<state>on|off) (?:the )?(?:undo (?:for|of) (?:my )?files|file history|old versions)",
       r"(?:turn|switch) (?:the )?(?:undo (?:for|of) (?:my )?files|file history|old versions) (?P<state>on|off)",
       r"(?P<state>stop) keeping (?:the )?(?:(?:old|older|earlier) )?(?:versions|copies)(?: of (?:my |the )?(?:files|documents))?")
def _keep_versions(self, voice, state="on"):
    versions = self.tools.versions
    if versions is None:
        return Reply(NO_PART)
    self._need_owner(voice, "keep copies of your files")
    if state == "on":
        versions.switch(True)
        names = [os.path.basename(f) for f in versions.folders()]
        if not names:
            self.tools.show("tools#file-history")
            return Reply("Add a folder on the screen first.")
        return Reply(f"Okay, I'll keep old versions of the files in {text.join(names[:3])}.")
    versions.switch(False)
    if not versions.count():
        return Reply("Okay, I stopped.")
    return atdesk.ask(self, "I stopped. Delete the old versions too?", lambda: (versions.clear(), "Deleted.")[1], "Okay, I kept them.")


@early(r"(?:delete|erase|clear|forget|empty) (?:all )?(?:the |my )?(?:old|kept|earlier) (?:versions|copies)(?: of (?:my |the )?(?:files|documents))?")
def _delete_versions(self, voice):
    versions = self.tools.versions
    if versions is None or not versions.count():
        return Reply("I have no old versions.")
    self._need_owner(voice, "delete the old versions")
    return atdesk.ask(self, "Delete every old version I kept? Your files stay.", lambda: (versions.clear(), "Deleted.")[1], "Okay, I kept them.")


# -- photos ----------------------------------------------------------------------------------------------------------------------


_WHERE = r"(?: (?:in|from|on|inside) (?:my |the )?(?P<folder>[\w ]+?)(?: folder)?)?"


@early(rf"(?:sort(?: out)?|clean(?: up)?|tidy(?: up)?|go through|declutter) (?:all )?(?:of )?(?:my |the )?(?:photos|photo (?:library|collection)){_WHERE}(?: up)?",
       rf"(?:find|look for|show(?: me)?|search for)(?: me)? (?:all )?(?:the |my )?(?:duplicated?|double|similar|identical|blurry|blurred|out of focus|dark|bad) "
       rf"(?:photos|pictures){_WHERE}",
       rf"do i have (?:any )?(?:duplicated?|double|blurry|blurred) (?:photos|pictures){_WHERE}", claude=True)
def _sort_photos(self, voice, folder=None):
    sorter = self.tools.sorter
    if sorter is None:
        return Reply(NO_PART)
    self._known_voice(voice, "look through your photos")
    if sorter.busy():
        return Reply(sorter.in_words())
    sorter.begin(sorter.folder_named(folder))
    self.tools.show("tools#photo-sort")
    return Reply("I'm looking through them. I'll tell you when I'm done.")


@early(r"how (?:is|'s) (?:the )?(?:photo sorting|sorting of (?:my |the )?photos|photo search)(?: going| doing)?", r"how far are you with (?:my |the )?photos",
       r"what did you find (?:in|among) (?:my |the )?photos", claude=True)
def _photo_progress(self, voice):
    sorter = self.tools.sorter
    if sorter is None:
        return Reply(NO_PART)
    self._known_voice(voice, "talk about your photos")
    return Reply(sorter.in_words())


@early(r"(?:stop|cancel) (?:sorting|looking through|going through|checking) (?:my |the )?(?:photos|pictures)", r"stop the photo (?:sorting|sorter|search)", claude=True)
def _stop_sorting(self, voice):
    sorter = self.tools.sorter
    if sorter is None or not sorter.busy():
        return Reply("I'm not looking through photos.")
    sorter.stop()
    return Reply("Stopped.")


@early(r"(?:delete|remove|get rid of|throw (?:away|out)) (?:all )?(?:of )?(?:the |my )?(?:exact )?(?:(?:duplicated?|double) (?:photos|pictures)|photo (?:duplicates|copies)|duplicates)")
def _delete_duplicates(self, voice):
    """Only exact copies: what merely looks alike has to be looked at first."""
    sorter = self.tools.sorter
    if sorter is None:
        return Reply(NO_PART)
    self._need_owner(voice, "delete photos")
    if sorter.busy():
        return Reply(sorter.in_words())
    ids, size = sorter.ticked()
    if not ids:
        return Reply("I found no exact copies." if sorter.done_once else "Say: sort my photos first.")

    def yes():
        gone, where, left = sorter.delete(sorter.number, ids)
        return Reply(f"Done. {text.pluralize(gone, 'copy')} {where}." if gone else "I couldn't remove any of them.")
    return atdesk.ask(self, f"Remove {text.pluralize(len(ids), 'exact copy')}, {size / 1e6:.0f} MB? "
                            "One of each stays.", yes, "Okay, I left them.")


def add(a, kit):
    computer = a.hands.computer if a.hands else pc.Computer()
    a.tools.show = kit.show
    a.tools.versions = Versions(a.store, computer, kit.playing)

    def tell(words):
        if not kit.playing():
            kit.announce(words, quiet=kit.quiet())
    a.tools.sorter = Sorter(a.store, computer, tell, kit.playing)
    return [a.tools.versions, a.tools.sorter]


def forget(a):
    if v := a.tools.versions:
        running = v.thread and v.thread.is_alive()
        v.stop()
        v.clear()
        if running:
            v.start()       # still switched on: it begins again from what is there now
    if a.tools.sorter:
        a.tools.sorter.forget()


ROUTES[:0] = EARLY
