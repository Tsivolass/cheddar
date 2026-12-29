"""What the page can ask for and change about scams, forms, long pages, letters and question cards."""

from . import text, tools
from .api import Refused, _number, _switch, _text, read, write
from .explaining import without_faces
from .forms import DETAILS, LONGEST, masked
from .gist import clock
from .owned import faceless
from .papers import _iso, spoken
from .quiz import shown_due
from .records import _picture

PASTED = 400_000        # letters of a transcript of some hours
tools.LIMITS.update({"/api/scam": 12 << 20, "/api/letter": 12 << 20, "/api/cards": 12 << 20, "/api/gist": 2 << 20})


def _tools(app):
    if app.assistant.tools.quiz is None:
        raise Refused(409, "I can't do that in this mode.")
    return app.assistant.tools


def _office(app):
    if _tools(app).office is None:
        raise Refused(409, "I can't do that in this mode.")
    return app.assistant.tools.office


def _scam(found):
    return found and {"say": found.say, "grade": found.grade, "signs": found.signs, "do": found.do, "how": found.how}


def _gist(found):
    if not found:
        return None
    where = lambda at: f"https://www.youtube.com/watch?v={found.film}&t={int(at)}s" if found.film and at is not None else ""
    return {"title": found.title, "say": found.say, "how": found.how, "link": found.link if found.link.startswith("https://") else "", "asks": bool(found.lines or found.words),
            "points": [{"at": clock(p["at"]) if p["at"] is not None else "", "words": p["words"], "link": where(p["at"])} for p in found.points]}


def _letter(office):
    found = office.last
    return found and {"title": text.capitalize(found.title), "say": office.spoken(found), "deadline": found.deadline, "question": office.question(found), "kept": found.kept, "details": found.details, "by": found.by,
                      "facts": [{"what": what, "words": words} for what, words in (("From", found.sender or found.short), ("They want", found.wants), ("Amount", found.amount), ("Until", found.deadline and spoken(found.deadline)),
                                                                                     ("Otherwise", found.otherwise)) if words]}


@read("/api/explaining")
def explaining(app, query):
    t, a = _tools(app), app.assistant
    kept, last = t.forms.details.all(), t.forms.last
    return {
        "claude": bool(a.brain and a.brain.available), "ghost": app.store.ghost, "windows": t.infront.ready, "scam": _scam(t.scam.last), "gist": _gist(t.gist.last),
        "form": {"known": [{"key": k, "name": name, "value": masked(kept["known"].get(k, ""))} for k, name in DETAILS.items()], "own": [{"name": n, "value": masked(v)} for n, v in kept["own"].items()],
                 "asks": t.forms.names_to_claude, "last": last and {"title": last.title, "done": last.done, "left": [{"name": n, "why": why} for n, why in last.left]}},
        "letter": _letter(t.office) if t.office else None,
        "open": [{"id": r["id"], "title": text.capitalize(text.strip_article(r["title"])), "price": r["price"], "until": spoken(r["deadline"] or r["done"]), "done": not r["deadline"], "picture": r["picture"]}
                 for r in app.store.rows("SELECT * FROM papers WHERE deadline != '' OR done != '' ORDER BY deadline = '', deadline, done DESC LIMIT 30")],
        "decks": [{"title": title, "due": len(t.quiz.due(title)), "cards": [{"id": c["id"], "question": c["question"], "answer": c["answer"], "due": shown_due(c["due"], t.quiz.today)} for c in cards]}
                  for title, cards in t.quiz.decks().items()],
        "reminds": t.quiz.on}


@write("/api/scam")
def scam(app, data):
    photo = _picture(data) if data.get("photo") else None
    found = _tools(app).scam.of(_text(data, "words", 20_000, required=False) if photo is not None else _text(data, "words", 20_000), [photo] if photo is not None else ())
    return {"text": found.say}


@write("/api/form/detail")
def form_detail(app, data):
    """An empty value takes it away."""
    _tools(app).forms.details.save(_text(data, "name", 40), _text(data, "value", LONGEST, required=False), bool(_switch(data, "own")))


@write("/api/form/names")
def form_names(app, data):
    _tools(app)
    app.store.set_state("form names", bool(_switch(data, "on")))


@write("/api/gist")
def gist(app, data):
    return {"text": _tools(app).gist.of(_text(data, "given", PASTED))}


@write("/api/gist/ask")
def gist_ask(app, data):
    return {"text": _tools(app).gist.ask(_text(data, "question", 300)) or "That was too long ago. Ask me for the page again."}


@write("/api/letter")
def letter(app, data):
    office = _office(app)
    return {"text": office.spoken(office.explain(without_faces(app.assistant, [_picture(data)])))}


@write("/api/letter/keep")
def letter_keep(app, data):
    office = _office(app)
    if not office.last:
        raise Refused(409, "I don't have that letter any more. Take the photo again.")
    day = _text(data, "deadline", 10)
    if not _iso(day):
        raise Refused(400, "That isn't a day.")
    return {"text": office.keep(office.last, day)}


@write("/api/letter/done")
def letter_done(app, data):
    _office(app).papers.settle(_number(data, "id"), _switch(data, "done") is not False)


@write("/api/cards")
def cards(app, data):
    photo, words, about = _picture(data) if data.get("photo") else None, _text(data, "words", PASTED, required=False), _text(data, "about", 100, required=False)
    if photo is None and not words and not about:
        raise Refused(400, "Paste some words, add a photo, or write what it should be about.")
    title, n = _tools(app).quiz.create(words, [faceless(app.assistant.house, photo)] if photo is not None else (), about)
    return {"text": f"I made {text.pluralize(n, 'card')} about {title}."}


@write("/api/card")
def card(app, data):
    _tools(app).quiz.edit(_number(data, "id"), _text(data, "question", 300), _text(data, "answer", 120))


@write("/api/card/remove")
def card_remove(app, data):
    if "deck" in data:
        _tools(app).quiz.remove(deck=_text(data, "deck", 80))
    else:
        _tools(app).quiz.remove(_number(data, "id"))


@write("/api/cards/reminder")
def cards_reminder(app, data):
    _tools(app)
    app.store.set_state("cards reminder", bool(_switch(data, "on")))
