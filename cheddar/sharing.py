"""What two homes do together: one board with plans, who brings what and who owes whom (`board`), and watching the same film at the same time (`film`)."""

import re
from datetime import datetime

from . import CheddarError, text, tools, when
from .atdesk import as_said, ask
from .board import Board
from .commands import ROUTES
from .prices import amount

EARLY, early = tools.sentences()
BOARD = r"(?:(?:our|the|my|your) (?:shared |common )?(?:board|notice ?board|bulletin board)|our (?:shared |common )?list|the shared list)"
EUROS = rf"(?P<price>{text.SPOKEN}|an?) ?(?:euros?|eur|€|bucks?)(?: (?:and )?(?P<cents>\d\d?|{text.SPOKEN})(?: cents?)?)?"
EUROS_2 = EUROS.replace("<price>", "<price2>").replace("<cents>", "<cents2>")
NAME = r"[^\W\d_][\w' -]*?"
WHO = rf"(?P<who>{NAME})"
FOR = r"(?: for (?:the |my |our )?(?P<what>.+?))?"


def _board(self):
    if self.tools.board is None:
        raise CheddarError("I can't do that in this mode.")
    return self.tools.board


def _person(self, who):
    """The id of somebody I share a board with, or None: then the sentence is about something else."""
    board = self.tools.board
    friend = board and self._friend(who)
    name = friend["name"] if friend and not friend["own"] else None
    if not name:
        return next((p for p, n in board.people().items() if text.same_exact(n, who)), None) if board else None
    return board.person(name)


def _cents(price, cents=None):
    whole = 1.0 if price in ("a", "an") else amount(price)
    return round(100 * whole) + (int(text.value(cents) or 0) if cents and whole == int(whole) else 0) if whole else 0


# -- the board --------------------------------------------------------------------------------------------------------------------------


@early(rf"(?:put|add|write|stick|pin|note) (?P<what>.+?) (?:down )?(?:on|to|onto|in) {BOARD}(?: (?:with|for) {WHO})?", rf"(?:put|add|write|stick|pin) (?:on|to) {BOARD}[:,]? (?P<what>.+)", claude=True)
def _put(self, voice, what, who=None):
    board = _board(self)
    person = board.person(self._friend(who)["name"] if who and self._friend(who) else who)
    self._may_change(voice)
    what = re.sub(r"^(?:down )?(?:that |a note(?: that| saying)? )?", "", what)
    brings = re.fullmatch(rf"{WHO}(?:'ll| will|'m| am| is|'s| has to| have to| should)? (?:brings?|bringing|takes? care of) (?P<thing>.+)", what)
    if brings and (reply := _brought(self, voice, brings["who"], brings["thing"])):
        return reply
    day, rest = "", what
    for at, left in when.split(what, datetime.fromtimestamp(board.clock())):
        if hasattr(at, "isoformat"):
            timed = re.search(r"\b(?:at|by|noon|midnight|\d)", what.replace(left, ""))
            day, rest = at.isoformat(timespec="minutes") if timed else at.date().isoformat(), left
            break
    board.add(person, text.capitalize(as_said(self, rest)), "plan" if day else "note", day)
    return "Okay, it's on the board."


@early(rf"what is (?:new )?on {BOARD}(?: (?:with|for) {WHO})?", rf"(?:read|show)(?: me)? (?:out )?{BOARD}(?: (?:with|for) {WHO})?", rf"(?:is there )?anything (?:new )?on {BOARD}", rf"what (?:do|did|have) (?:{WHO} and i|we) (?:plan|planned|have planned)(?: together)?", claude=True)
def _read(self, voice, who=None):
    board = _board(self)
    if who and _person(self, who) is None:
        return None
    self._known_voice(voice, "read the board")
    if not board.people():
        board.person()
    return board.in_words(_person(self, who) if who else None)


@early(rf"(?:take|remove|delete|cross|tick|wipe|get|erase) (?:off )?(?P<what>.+?) (?:off|from|on) {BOARD}", rf"(?P<what>.+?) (?:is|are) done,? (?:take|cross|tick) (?:it|them) off {BOARD}", claude=True)
def _off(self, voice, what):
    board = _board(self)
    if re.fullmatch(r"(?:everything|all|it all)", what):
        return _clear(self, voice)
    row = board.find(what)
    if not row:
        return f"{text.capitalize(as_said(self, what))} isn't on the board."
    self._may_change(voice)
    board.take_off(row["key"])
    return "Okay, it's off the board."


@early(rf"(?:clear|empty|wipe|clean) {BOARD}")
def _clear(self, voice):
    """What is owed stays: that has to be paid back."""
    board = _board(self)
    self._need_owner(voice, "do that")
    rows = [r for r in board.rows() if r["kind"] != "owe"]

    def yes():
        for r in rows:
            board.take_off(r["key"])
        return "It's empty."
    return ask(self, f"Take all {len(rows)} things off, in both homes?", yes) if rows else "The board is empty."


# -- who brings what -----------------------------------------------------------------------------------------------------------------------


def _brought(self, voice, who, thing):
    me = re.fullmatch(r"i|me", who)
    board = _board(self)
    person = board.person() if me else _person(self, who)
    if person is None:
        return None
    self._may_change(voice)
    board.add(person, as_said(self, text.strip_article(thing)), "bring", who="me" if me else "them")
    return f"Okay, {'you bring' if me else board.people()[person] + ' brings'} {as_said(self, thing)}."


@early(r"(?P<who>i)(?:'ll| will|'m| am)(?: going to)? (?:bring|bringing) (?P<thing>.+)", rf"{WHO}(?:'ll| will|'s| is|'s going to| is going to| has to| should)? (?:bring|brings|bringing) (?P<thing>.+)")
def _bring(self, voice, who, thing):
    """Only if there is a board with somebody, and then for its people."""
    board = self.tools.board
    if board is None or not board.people() or re.match(r"(?:me|you|it|them|him|her|back)\b", thing) or who == "i" and len(board.people()) != 1:
        return None
    return _brought(self, voice, who, thing)


@early(r"what (?:do|should|must) (?P<who>i) (?:have to |need to )?bring", r"what am (?P<who>i) bringing", rf"what (?:is|does|will|should) {WHO} (?:bringing|bring|have to bring)", r"(?P<who>who) (?:is bringing|brings) (?:what|things|stuff)")
def _what_to_bring(self, voice, who):
    board = self.tools.board
    if board is None or not board.people():
        return None
    person = _person(self, who) if who not in ("i", "who") else None
    if person is None and who not in ("i", "who"):
        return None
    self._known_voice(voice, "read the board")
    mine, people = board.mine(), board.people()
    rows = [r for r in board.rows(person, "bring") if who == "who" or (r["who"] in mine) == (who == "i")]
    if who == "who":
        return text.capitalize("; ".join(map(board.line, rows))) + "." if rows else "Nobody has said yet."
    return f"{text.capitalize(text.join(r['text'] for r in rows))}." if rows else "Nothing that I know of." if who == "i" else f"{people[person]} hasn't said."


# -- who owes whom ---------------------------------------------------------------------------------------------------------------------------


def _owed(self, voice, who, cents, to, what):
    person = cents and _person(self, who)
    if not person:
        return None
    self._need_owner(voice, "write that down")
    return "Okay. " + self.tools.board.owe(person, cents, to, as_said(self, what) if what else "")


@early(rf"{WHO} (?:still |now )?owes me {EUROS}{FOR}", rf"i(?:'ve| have)? (?:just )?(?:lent|loaned|gave) {WHO} {EUROS}{FOR}", rf"i(?:'ve| have)? (?:just )?(?:paid|bought) {EUROS}{FOR} for {WHO}", claude=True)
def _they_owe(self, voice, who, price, cents=None, what=None):
    return _owed(self, voice, who, _cents(price, cents), "me", what)


@early(rf"i (?:still |now )?owe {WHO} {EUROS}{FOR}", rf"{WHO} (?:just )?(?:has )?(?:lent|loaned) me {EUROS}{FOR}", rf"i(?:'ve| have)? (?:just )?borrowed {EUROS} (?:from|off) {WHO}{FOR}", claude=True)
def _i_owe(self, voice, who, price, cents=None, what=None):
    return _owed(self, voice, who, _cents(price, cents), "them", what)


_SPLIT = r"(?:split (?:it|that|this|the bill)|(?:we )?(?:share|go halves on) (?:it|that)|half (?:of it )?is (?:for|on)|halves)"


@early(rf"(?P<payer>i|{NAME})(?:'ve| have| has)? (?:just )?paid {EUROS}{FOR}[, ]+(?:and |so |please )*{_SPLIT}(?: (?:with )?{WHO})?", claude=True)
def _split(self, voice, payer, price, cents=None, what=None, who=None):
    board = self.tools.board
    if board is None or payer == "i" and not who and len(board.people()) != 1:
        return None
    other = who if payer == "i" else payer
    return _owed(self, voice, other or next(iter(board.people().values())), round(_cents(price, cents) / 2), "me" if payer == "i" else "them", what)


@early(r"who owes (?:who|whom)(?: (?:what|how much|money))?", rf"how much (?:does|do) {WHO} (?:still )?owe me", rf"(?:does|do) {WHO} (?:still )?owe me (?:anything|money|something)", rf"(?:how much|what) do i (?:still )?owe(?: {WHO})?",
       rf"do i (?:still )?owe {WHO} (?:anything|money|something)", rf"are {WHO} and i (?:even|square|quits)", claude=True)
def _who_owes(self, voice, who=None):
    board = self.tools.board
    if board is None or who in ("anyone", "anybody", "someone", "somebody", "people"):
        who = None
    if board is None or not board.people():
        return None
    person = _person(self, who) if who else None
    if who and not person:
        return None
    self._known_voice(voice, "talk about money")
    if person:
        return board.owes(person)
    return " ".join(board.owes(p) for p in board.people() if board.balance(p)) or "Nobody owes anybody anything."


@early(rf"{WHO}(?: has)?(?: just)? (?:paid|gave|given) me(?: back)?(?: {EUROS})?(?: back)?(?: for .+)?", rf"(?P<mine>i)(?:'ve| have)?(?: just)? (?:paid|gave|given) {WHO}(?: {EUROS})? back(?: {EUROS_2})?",
       rf"(?P<even>(?P<who2>{NAME}) and i|we)(?: are|'re) (?:even|quits|square)(?: now)?(?: with {WHO})?")
def _paid(self, voice, who=None, price=None, cents=None, mine=None, price2=None, cents2=None, even=None, who2=None):
    board = self.tools.board
    if board is None or not board.people() or price is None and not re.search(r"\bback\b", self._said.lower()) and not even:
        return None
    who = who or who2
    person = _person(self, who) if who else next(iter(board.people())) if len(board.people()) == 1 else None
    if not person:
        return None
    self._need_owner(voice, "write that down")
    if even:
        by = "them" if board.balance(person) > 0 else "me"
        return "Okay. " + (board.paid_back(person, by=by) or board.owes(person))
    given = _cents(price or price2, cents or cents2) if price or price2 else None
    return "Okay. " + (board.paid_back(person, given, "me" if mine else "them") or board.owes(person))


def add(a, kit):
    if not a.friends:
        return []

    def tell(words):
        kit.announce(words, quiet=kit.quiet() or kit.playing())
    a.tools.board = Board(tools.Shelf(a.store, "board"), a.friends, tell, kit.note, kit.quiet)
    return [a.tools.board]


def forget(a):
    """Theirs would come back from the other side, so that ends too."""
    a.store.set_state("board names", {})
    for f in a.friends.link.friends() if a.friends else []:
        if f["share"]["together"]:
            a.friends.set_sharing(f["id"], together=False)


ROUTES[:0] = EARLY
