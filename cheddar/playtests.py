"""Play tests from the question to the report: here, or at a friend's who is asked for it over the link.

A friend's Cheddar only passes the question on. The person there says yes or no, plays, sees what was measured, and says yes once more before it is sent.
"""

import base64
import json
import logging
import threading
import time
import zlib

from . import CheddarError, atdesk, desk, monitors, pc, playtest, text, tools, unity, unitylog
from .handover import there
from .link import PIECE, TooOld, clean
from .playtest import PICTURE_EVERY, Test, length
from .store import GhostModeError

log = logging.getLogger("cheddar")

WAIT = 30 * 60              # seconds for the game to be started, or for a good moment to ask
LONGEST = 3 * 3600          # seconds of one test
AWAY = 20                   # seconds that somebody looked at something else, to be worth a line
REMEMBERED = 7 * 86400      # seconds in which a friend can answer
MOST_BYTES = 3 << 20        # of a report on its way
FROM_FRIENDS = 40           # reports that are kept, so nobody can fill this computer


class Playtests:
    def __init__(self, a, kit, grab, idle, running=monitors.running, clock=time.monotonic):
        """`grab(window)`: a picture of a window. `idle()`: seconds since the keyboard was used. `running(process)`: is it still there?"""
        self.a, self.kit, self.grab, self.idle, self.running, self.clock = a, kit, grab, idle, running, clock
        self.shelf, self.pictures = tools.Shelf(a.store, "playtest"), tools.Shelf(a.store, "playtest picture")
        self.lock = threading.RLock()
        self.test = None                # the Test that is going on
        self.seen = self.left = None    # when I looked last, and when the game went away
        self.pictured = 0.0
        self.request = None             # {"friend", "game", "at", "asked"}: somebody wants me to ask the player here
        self.report = None              # {"id", "at"}: a report that the player has to be asked about
        if a.friends:
            a.friends.link.parts["playtest"] = self._told

    # -- here ------------------------------------------------------------------------------------------------------------------

    def begin(self, game="", friend=None):
        """Returns the question that comes first. The test goes on without an answer to it."""
        if self.a.store.ghost:
            raise GhostModeError
        with self.lock:
            if self.test:
                raise CheddarError("A play test is running already.")
            self.test, self.seen, self.left, self.pictured = Test(game, friend), None, None, 0.0
            test = self.test

        def yes():
            test.words = True
            return "Okay. Start the game and say what you think while you play."
        return atdesk.ask(self.a, "Okay. Shall I also write down what you say while you play?", yes, "Okay. Just start the game.")

    def step(self, sight):
        """Called a few times a second with what is in front."""
        ended = None
        with self.lock:
            test, now = self.test, self.clock()
            if not test:
                return
            if self.a.store.ghost:
                self.test = None
                return
            if not test.sight:
                if sight and self._wanted(test, sight):
                    self._found(test, sight, now)
                elif time.time() - test.asked > WAIT:
                    self.test = None
                    ended = f"I didn't see {test.game or 'a game'}, so I ended the play test."
            elif sight and sight.process == test.sight.process and sight.path == test.sight.path:
                self._playing(test, sight, now)
            elif not self.running(test.sight.process):
                ended = self._finish("closed")
            else:
                self.left = now if self.left is None else self.left
                if now - self.left > WAIT:
                    ended = self._finish("stopped")
            self.seen = now
            if self.test and test.played > LONGEST:
                ended = self._finish("stopped")
        if ended:
            self.kit.announce(ended, quiet=self.kit.quiet() or self.kit.playing())

    @staticmethod
    def _wanted(test, sight):
        """Somebody who was asked to play one game doesn't want to show another one."""
        return not test.game or desk.same_project(test.game, sight.name) or pc.likeness(test.game, sight.name) >= 0.75

    def _found(self, test, sight, now):
        test.game, test.sight = sight.name, sight
        file = unity.log_file() if sight.editor else unitylog.player_log(sight.path)
        # A game that was only just started has already written the name of its first scene.
        test.log = unitylog.Log(file, back=0 if sight.editor else 200_000) if file else None
        if test.log and not sight.editor:
            scene = next((e.words for e in reversed(test.log.read()) if e.kind == "cheddar" and e.words.startswith("scene ")), None)
            test.log.lines.clear()
            if scene:
                test.told(scene)
        self.pictured = now - PICTURE_EVERY

    def _playing(self, test, sight, now):
        if self.left is not None:
            if now - self.left >= AWAY:
                test.note("away", f"Looked at something else for {length(now - self.left)}.")
            self.left = None
        else:
            test.played += min(now - self.seen, 5)          # a computer that was asleep didn't play
        for line in test.log.read() if test.log else ():
            if line.kind == "cheddar":
                test.told(line.words)
        if now - self.pictured >= PICTURE_EVERY and sight.window == test.sight.window:
            self.pictured = now
            frame = self.grab(sight.window)
            if frame is not None:
                test.picture(frame, self.idle())

    def hears(self, talk, sentence, samples):
        """What is said without my name. True if I wrote it down for the test."""
        from .voice import is_a_cheddar
        test = self.test
        if not test or not test.words or not test.sight or self.left is not None or self.a.store.ghost:
            return False
        if not is_a_cheddar(talk.ears.voiceprint(samples)):
            test.note("said", sentence[:300])
        return True

    def stop(self):
        """Returns what to say, or None if there is no test."""
        with self.lock:
            return self._finish("stopped") if self.test else None

    def _finish(self, how):
        """With the lock. Keeps the report, and asks about sending it when there is a moment for that."""
        test, self.test = self.test, None
        if not test.sight or test.played < 5:
            return "Okay, no play test."
        report = test.report(how)
        friend = {"id": test.friend["id"], "name": test.friend["name"]} if test.friend else None
        try:
            number = self.keep(report, friend=friend)
        except GhostModeError:
            return "Ghost mode is on, so I didn't keep the play test."
        if friend:
            self.report = {"id": number, "at": time.time()}
            return "The play test is over."
        return "The report of the play test is on my Tools page."

    # -- between two homes ---------------------------------------------------------------------------------------------------------

    def _linked(self, friend):
        if self.a.store.ghost:
            raise GhostModeError
        if not friend["share"]["together"]:
            raise CheddarError(f"Switch on doing things together with {friend['name']} first, on my Tools page.")

    def _answered(self, friend, status, answer):
        if status in ("answered", "go on"):
            return
        raise CheddarError({"not_shared": f"{friend['name']} hasn't switched on doing things together with you.",
                            "busy": f"{text.capitalize(there(friend))} can't do that just now. Try again later."}.get(status) or clean(answer.get("text"), 200) or "That didn't work.")

    def ask(self, friend, game):
        """Ask somebody over there to play."""
        self._linked(friend)
        try:
            status, answer = self.a.friends.link.near(friend["id"], {"do": "playtest", "way": "ask", "game": game[:60]})
        except TooOld:
            raise CheddarError(f"{friend['name']} needs a newer Cheddar.") from None
        self._answered(friend, status, answer)
        asked = {k: v for k, v in self.a.store.get_state("playtests asked", {}).items() if time.time() - v["at"] < REMEMBERED}
        self.a.store.set_state("playtests asked", {**asked, friend["id"]: {"game": game, "at": time.time()}})
        return f"I asked {friend['name']}."

    def answer(self, yes):
        """The person here said yes or no to a friend's question. Returns what to say."""
        request, self.request = self.request, None
        if not request:
            raise CheddarError("Nobody is asking for a play test.")
        friend = self._still(request["friend"]["id"])
        threading.Thread(target=self._tell, args=(friend, yes), name="playtest", daemon=True).start()
        return self.begin(request["game"], friend) if yes else "Okay, I'll say no."

    def _tell(self, friend, yes):
        try:
            self.a.friends.link.near(friend["id"], {"do": "playtest", "way": "answer", "yes": yes})
        except CheddarError as error:
            log.info("the answer about the play test didn't arrive: %s", error)

    def _still(self, friend_id):
        """The friend as they are now, if we still do things together."""
        friend = next((f for f in self.a.friends.link.friends() if f["id"] == friend_id), None) if self.a.friends else None
        if not friend:
            raise CheddarError("You aren't linked with them any more.")
        self._linked(friend)
        return friend

    def send(self, number, friend_id):
        """The player agreed to exactly this report."""
        row = self.shelf.get(number)
        if not row or not row["mine"]:
            raise CheddarError("That report isn't there any more.")
        friend = self._still(friend_id)
        data = zlib.compress(json.dumps(self._whole(row), ensure_ascii=False).encode(), 6)
        try:
            status, answer, wire = self.a.friends.link.open(friend["id"], {"do": "playtest", "way": "report", "size": len(data)})
        except TooOld:
            raise CheddarError(f"{friend['name']} needs a newer Cheddar.") from None
        if wire is None:
            self._answered(friend, status, answer)
            raise CheddarError("That didn't work.")
        try:
            for at in range(0, len(data), PIECE):
                wire.send(b"P", data[at:at + PIECE])
            wire.tell(done=True)
            if wire.told().get("saved") is not True:
                raise CheddarError(f"{friend['name']}'s Cheddar couldn't read the report.")
        except OSError:
            raise CheddarError(f"The connection to {there(friend)} broke off. Try again.") from None
        finally:
            wire.close()
        self.shelf.change(number, sent=friend["name"])
        return f"The report is with {friend['name']}."

    def send_soon(self, number, friend_id):
        """The same on a thread, for an answer that was spoken."""
        def work():
            try:
                said = self.send(number, friend_id)
            except GhostModeError:
                return
            except CheddarError as error:
                said = str(error)
            self.kit.announce(said, quiet=self.kit.quiet() or self.kit.playing())
        threading.Thread(target=work, name="playtest", daemon=True).start()
        return "Okay."

    def tick(self):
        """Ask the person here what has to be asked, as soon as it is a good moment."""
        request, report = self.request, self.report
        if self.a.store.ghost:
            self.request = self.report = None
        elif request and time.time() - request["at"] > WAIT:
            self.request = None
        elif request and not request["asked"] and not self.test:
            question = f"{request['friend']['name']} would like to see how you play {request['game']}. Say yes or no."
            request["asked"] = tools.offer(self.a, self.kit, question, lambda: self.answer(True), lambda: self.answer(False))
        elif report and time.time() - report["at"] > WAIT:
            self.report = None
        elif report:
            row = self.shelf.get(report["id"])
            if not row or tools.offer(self.a, self.kit, self.question(row), lambda: self.send_soon(row["id"], row["friend"]["id"]), "Okay, I'm not sending it."):
                self.report = None

    @staticmethod
    def question(row):
        """What goes over, in one sentence."""
        report = row["report"]
        said = sum(e["kind"] == "said" for e in report["lines"])
        what = ["the times"] + [text.pluralize(len(report["stills"]), "picture") + " of the game"] * bool(report["stills"]) + [f"{text.pluralize(said, 'sentence')} you said"] * bool(said)
        return f"Send the report to {row['friend']['name']}? It has {text.join(what)}."

    def _told(self, friend, what):
        """Something from a friend's Cheddar. On a thread of the link."""
        if not friend["share"]["together"]:
            return "not_shared", {}
        if self.a.store.ghost:
            return "busy", {}
        way = what.get("way")
        if way == "ask":
            game = clean(what.get("game"), 60)
            if not game:
                raise CheddarError("That Cheddar didn't understand which game.")
            with self.lock:
                if self.test or self.request:
                    return "busy", {}
                self.request = {"friend": {"id": friend["id"], "name": friend["name"]}, "game": game, "at": time.time(), "asked": False}
            self.a.friends.link.note_asked(friend["name"], f"play test {game}")
            self.kit.note(f"{friend['name']} would like to see how you play {game}. You can answer on my Tools page.")
            return "answered", {}
        if way == "answer":
            asked = self.a.store.get_state("playtests asked", {})
            mine = asked.pop(friend["id"], None)
            if mine and time.time() - mine["at"] < REMEMBERED:
                self.a.store.set_state("playtests asked", asked)
                words = f"{friend['name']} is going to play {mine['game']}." if what.get("yes") is True else f"{friend['name']} doesn't want to play {mine['game']} now."
                self.kit.announce(words, quiet=self.kit.quiet() or self.kit.playing())
            return "answered", {}
        if way == "report":
            size = what.get("size")
            if type(size) is not int or not 0 < size <= MOST_BYTES:
                raise CheddarError("That report is too big.")
            return "go on", {}, lambda wire: self._take(friend, size, wire)
        raise CheddarError("That Cheddar doesn't know how to do that.")

    def _take(self, friend, size, wire):
        data = b""
        while True:
            kind, piece = wire.receive()
            if kind == b"E":
                break
            data += piece
            if len(data) > size:
                raise ConnectionError("more than was said")
        try:
            report = playtest.checked(json.loads(zlib.decompressobj().decompress(data, 2 * MOST_BYTES)))
            still = any(f["id"] == friend["id"] and f["share"]["together"] for f in self.a.friends.link.friends())
            if not still:
                raise CheddarError("not shared any more")
            for old in [r for r in self.shelf.rows() if not r["mine"]][FROM_FRIENDS - 1:]:
                self.remove(old["id"])
            self.keep(report, who=friend["name"])
        except (CheddarError, GhostModeError, zlib.error, ValueError, RecursionError):
            wire.tell(saved=False)
            return
        wire.tell(saved=True)
        self.a.friends.link.note_asked(friend["name"], "send the report of a play test")
        self.kit.announce(f"The play test from {friend['name']} is here. {playtest.in_words(report, friend['name'])}", quiet=self.kit.quiet() or self.kit.playing())

    # -- what is kept --------------------------------------------------------------------------------------------------------------------

    def keep(self, report, who="", friend=None):
        """Its pictures become rows of their own, so that not all of them have to be read to list the reports. Returns the id. `who`: the friend who played,
        "" if it was played here. `friend`: who asked for it."""
        stills = [{"t": s["t"], "id": self.pictures.add({}, base64.b64decode(s["jpeg"]))} for s in report["stills"]]
        return self.shelf.add({"mine": not who, "who": who, "friend": friend, "sent": "", "report": {**report, "stills": stills}, "summary": ""})

    def files(self, row):
        """[(second, file name for store.snapshot_path)] of its pictures."""
        names = {p["id"]: p["picture"] for p in self.pictures.rows()}
        return [(s["t"], names[s["id"]]) for s in row["report"]["stills"] if s["id"] in names]

    def _whole(self, row):
        """The report as it goes over, with its pictures in it."""
        found = [(t, self.a.store.snapshot_path(name)) for t, name in self.files(row)]
        return {**row["report"], "stills": [{"t": t, "jpeg": base64.b64encode(path.read_bytes()).decode()} for t, path in found if path]}

    def remove(self, number):
        for still in self.get(number)["report"]["stills"]:
            self.pictures.remove(still["id"])
        self.shelf.remove(number)

    def get(self, number):
        row = self.shelf.get(number)
        if not row:
            raise CheddarError("That report isn't there any more.")
        return row

    def without(self, number, line):
        """Take a line out of one's own report, before it goes anywhere."""
        report = self.get(number)["report"]
        if not 0 <= line < len(report["lines"]):
            raise CheddarError("That line isn't there any more.")
        del report["lines"][line]
        self.shelf.change(number, report=report)

    def sum_up(self, number):
        row, brain = self.get(number), self.a.brain
        if brain is None or not brain.available:
            raise CheddarError("I need a Claude key for that. You can enter one on my Settings page, under Claude.")
        language = "Greek" if self.a.store.get_state("language", "en") == "el" else "English"
        summary = playtest.sum_up(brain, row["report"], row["who"], language)
        self.shelf.change(row["id"], summary=summary)
        return summary

    def forget(self):
        with self.lock:
            self.test = self.request = self.report = None
