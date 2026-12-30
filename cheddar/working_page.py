"""The page's side of working.py."""

from .api import Refused, _switch, _text, read, write
from .inbox import reply_link
from .leaked import range_of
from .meeting import SUGGESTED


def _tools(app):
    if app.assistant.tools.meeting is None:
        raise Refused(409, "I can't do that in this mode.")
    return app.assistant.tools


@read("/api/working")
def working(app, query):
    t = _tools(app)
    meeting, mail, check = t.meeting, t.inbox, t.proofread.recent()
    account, found = mail.account, mail.last
    return {
        "meeting": {"on": meeting.on, "private": meeting.private, "suggested": [s for s in SUGGESTED if s.lower() not in (p.lower() for p in meeting.private)],
                    "notes": meeting.notes, "byItself": meeting.by_itself, "writesOnly": app.assistant.store.get_state("meeting writes only", True)},
        "check": check and {"problems": check["problems"], "corrected": check["corrected"], "trouble": check["trouble"]},
        "mail": {"address": account["address"] if account else "", "claude": bool(app.assistant.brain and app.assistant.brain.available), "chosen": mail.chosen,
                 "found": found and {"claude": found["claude"], "trouble": found["trouble"], "unread": found["unread"],
                                     "rows": [{"id": r["id"], "name": r["name"], "subject": r["subject"], "what": r["what"], "until": r["until"], "draft": r["draft"],
                                               "link": reply_link(r)} for r in found["rows"]]}}}


@write("/api/meeting")
def meeting_switch(app, data):
    meeting = _tools(app).meeting
    if _switch(data, "on"):
        meeting.begin()
    else:
        return {"text": meeting.end()}
    return {}


@write("/api/meeting/private")
def meeting_private(app, data):
    meeting, name = _tools(app).meeting, _text(data, "name", 40)
    if _switch(data, "remove"):
        meeting.show_again(name)
    else:
        meeting.hide_too(name)
    return {}


@write("/api/meeting/choose")
def meeting_choose(app, data):
    meeting = _tools(app).meeting
    if "notes" in data:
        meeting.choose_notes(_text(data, "notes", 300, required=False))
    for key, state in (("byItself", "meeting by itself"), ("writesOnly", "meeting writes only")):
        if _switch(data, key) is not None:
            app.assistant.store.set_state(state, data[key])
    return {}


@write("/api/proofread")
def proofread_text(app, data):
    _tools(app).proofread.look_at(_text(data, "text", 7000))
    return {}


@write("/api/mail/connect")
def mail_connect(app, data):
    password = data.get("password")
    if not isinstance(password, str) or not password or len(password) > 200:
        raise Refused(400, "Type the app password.")
    _tools(app).inbox.save(_text(data, "address", 200), password, _text(data, "host", 200, required=False))
    return {"text": "Your mail is connected."}


@write("/api/mail/disconnect")
def mail_disconnect(app, data):
    _tools(app).inbox.forget()
    return {}


@write("/api/mail/look")
def mail_look(app, data):
    _tools(app).inbox.look()
    return {}


@write("/api/password")
def password_range(app, data):
    _tools(app)
    if app.assistant.store.ghost:
        raise Refused(409, "Ghost mode is on.")
    return {"range": range_of(_text(data, "prefix", 5))}
