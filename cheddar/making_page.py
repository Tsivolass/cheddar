"""The page's side of making.py."""

from . import CheddarError, gametexts, tools
from .api import Refused, _number, _text, read, write
from .balance import HELPER, downloads
from .broke import moment
from .unityfiles import computer_of

SHOWN = 50          # texts on the page at a time
SINCE = ("", "yesterday", "today", "this week")


def _making(app):
    if app.assistant.tools.making is None:
        raise Refused(409, "I can't do that in this mode.")
    return app.assistant.tools.making


def _name(data):
    return _text(data, "project", 200, required=False)


def _texts_row(making, name):
    row = making.texts.get(str(making.project(name)[1]))
    if not row:
        raise Refused(409, "Look for the texts first.")
    return row


def _languages(data):
    found = data.get("languages")
    if not isinstance(found, list) or not found or any(n not in gametexts.LANGUAGES for n in found):
        raise Refused(400, "Choose at least one language.")
    return list(dict.fromkeys(found))


@read("/api/making")
def state(app, query):
    making = _making(app)
    a, balance = app.assistant, making.balance
    try:
        projects = [p[0] for p in computer_of(a).unity_projects()]
        current = making.project()[0] if projects else ""
        texts = making.texts.get(str(making.project(query.get("project", ""))[1])) if projects else None
    except CheddarError:        # an old address of the page may still name a project that is gone
        projects, current, texts = [p[0] for p in computer_of(a).unity_projects()], "", None
    now = balance.clock()
    return {
        "claude": bool(a.brain and a.brain.available), "projects": projects, "current": current, "busy": making.work.busy, "trouble": making.work.trouble,
        "broke": making.broke and {**making.broke, "since": moment(making.broke["since"], now),
                                   "files": [{**f, "at": moment(f["at"], now) if f["at"] else ""} for f in making.broke["files"]]},
        "scene": making.scene,
        "languages": list(gametexts.LANGUAGES),
        "texts": texts and {"project": texts["project"], "count": len(texts["rows"]), "chosen": texts["languages"], "glossary": texts["glossary"],
                            "each": {name: [making.texts.missing(texts, [name]), making.texts.cents(texts, [name])] for name in gametexts.LANGUAGES},
                            "translated": any(r["t"] for r in texts["rows"]), "version": f"{texts['id']}:{making.version}"},
        "ask_above": gametexts.ASK_ABOVE,
        "balance": {"setup": balance.setup(), "games": balance.candidates(), "waiting": balance.job() is not None and not balance.now, "now": balance.now and dict(balance.now),
                    "results": [{**r, "at": moment(r["at"], now)} for r in balance.results()[:10]]},
    }


@read("/api/making/texts")
def texts(app, query):
    making = _making(app)
    row = _texts_row(making, query.get("project", ""))
    language = query.get("language", "")
    if language not in gametexts.LANGUAGES:
        raise Refused(400, "Choose a language.")
    code = gametexts.LANGUAGES[language]
    if not making.work.busy and making.measured.get(row["path"], (None,))[0] != making.version:
        making.work.run("measuring the texts", lambda: making.measure(row), lambda found: "", wait=2)
    wrong = making.measured.get(row["path"], (0, {}))[1]
    rows = [{"key": r["key"], "where": r["where"], "en": r["en"], "text": r["t"].get(code, ""), "problem": r["bad"].get(code, "") or wrong.get((r["key"], code), "")}
            for r in row["rows"]]
    if query.get("show") == "problems":
        rows = [r for r in rows if r["problem"]]
    try:
        first = max(0, int(query.get("from", 0)))
    except ValueError:
        first = 0
    return {"rows": rows[first:first + SHOWN], "total": len(rows), "from": first}


@write("/api/making/broke")
def what_broke(app, data):
    making = _making(app)
    since, about, name = str(data.get("since") or ""), str(data.get("about") or "broke"), _name(data)
    if since not in SINCE or about not in ("broke", "slow"):
        raise Refused(400, "I don't understand that.")
    making.work.run("looking at what changed", lambda: making.look(since, name, about), lambda words: "", wait=2)


@write("/api/making/works")
def it_works(app, data):
    _making(app).works()
    return {"text": "Noted. I'll compare with this next time."}


@write("/api/making/explain")
def explain(app, data):
    return {"explanation": _making(app).explain()}


@write("/api/making/check")
def check(app, data):
    making, name = _making(app), _name(data)
    making.work.run("checking your scenes", lambda: making.check_scenes(name), lambda words: "", wait=2)


@write("/api/making/texts/find")
def find_texts(app, data):
    making, name = _making(app), _name(data)

    def job():
        row = making.find_texts(name)
        making.measure(row)
    making.work.run("looking for the texts", job, lambda _: "", wait=2)


@write("/api/making/texts/translate")
def translate(app, data):
    making = _making(app)
    row, languages = _texts_row(making, _name(data)), _languages(data)
    n = making.texts.missing(row, languages)
    if not n:
        raise Refused(409, "They're all translated already.")
    if n > gametexts.ASK_ABOVE and data.get("sure") is not True:
        raise Refused(409, making.offer(row, languages)[1] + " Say yes first.")
    making.translate(row["path"], languages)


@write("/api/making/texts/correct")
def correct(app, data):
    making = _making(app)
    row, language = _texts_row(making, _name(data)), _text(data, "language", 40)
    if language not in gametexts.LANGUAGES:
        raise Refused(400, "Choose a language.")
    value = data.get("text")
    if not isinstance(value, str) or len(value) > 2 * gametexts.LONGEST:
        raise Refused(400, "Something is missing: text.")
    key = data.get("key")
    if not isinstance(key, str):
        raise Refused(400, "Something is missing: key.")
    making.texts.correct(row["path"], key, language, value.encode("utf-8", "ignore").decode().strip())
    making.version += 1


@write("/api/making/texts/glossary")
def glossary(app, data):
    making = _making(app)
    words = data.get("text")
    if not isinstance(words, str):
        raise Refused(400, "Something is missing: text.")
    making.texts.glossary(_texts_row(making, _name(data))["path"], words.encode("utf-8", "ignore").decode())


@write("/api/making/texts/write")
def write_file(app, data):
    making = _making(app)
    file = making.texts.write(_texts_row(making, _name(data))["path"])
    return {"text": f"Saved as {file.name} in the Cheddar folder of your documents."}


@write("/api/making/balance/setup")
def setup(app, data):
    exe = _text(data, "exe", 500)
    _making(app).balance.choose(exe, _text(data, "level", 80, required=False), _number(data, "runs"), _number(data, "minutes"))


@write("/api/making/balance/run")
def run(app, data):
    return {"text": _making(app).balance.plan(now=data.get("now") is True)}


@write("/api/making/balance/cancel")
def cancel(app, data):
    _making(app).balance.cancel()


@write("/api/making/balance/helper")
def helper(app, data):
    _making(app).balance.save_helper(downloads())
    return {"text": "It's in your Downloads folder. Put it into your project's Assets folder."}


def _csv(app, query):
    making = _making(app)
    return making.texts.as_csv(_texts_row(making, query.get("project", ""))["path"]), "text/csv; charset=utf-8"


tools.FILES.update({"/texts.csv": _csv, "/CheddarBalance.cs": lambda app, query: (HELPER.read_bytes(), "text/plain; charset=utf-8")})
