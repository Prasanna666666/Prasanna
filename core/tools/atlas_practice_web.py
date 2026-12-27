"""The Practice page (UC-064): a rehearsal of an interview, a negotiation or a difficult conversation, in chat rounds.

Each round is one ordinary question to the Core (POST /v1/tasks), so only sources the owner allowed are read and only the local model writes.
The owner's reply and requested change are part of the next round's question. The session and its notes are held in this website's memory only
and are gone when it stops. Nothing here contacts anyone or changes a record.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from html import escape
from typing import Any

import atlas_chat_web as chat_web
from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

ROUTE = "/practice"
POST_PATHS = frozenset({"/practice/start", "/practice/next", "/practice/notes", "/practice/end"})
KINDS = {"interview": "interview", "negotiation": "negotiation", "conversation": "difficult conversation"}
GOAL_LIMIT, REPLY_LIMIT, CHANGE_LIMIT = 120, 140, 80
NOTES_LIMIT = 8000
MAX_FORM_BYTES = 4 * NOTES_LIMIT + 1024
MAX_ROUNDS = 12


@dataclass
class Round:
    """One round of practice: the task, the reply and any change made."""

    task_id: str
    reply: str = ""
    change: str = ""
    answer: str = ""
    quotes: list[str] = field(default_factory=list)


@dataclass
class Session:
    """A practice session: its kind, goal and rounds so far."""

    kind: str
    goal: str
    rounds: list[Round] = field(default_factory=list)
    notes: str | None = None  # None until the owner saves an edit; then the owner's text is kept


@dataclass
class Practice:
    """The practice state kept for the page: the current session, if any."""

    session: Session | None = None


def _e(value: object) -> str:
    return escape("" if value is None else str(value), quote=True)


def question(session: Session, reply: str, change: str) -> str:
    """The round's question. It is within the chat limit because each part is limited; nothing is cut."""
    kind = KINDS[session.kind]
    if not session.rounds:
        return f"Practice {kind}, not real. My goal: {session.goal}. Play the other side and ask your first question."
    parts = [f"Practice {kind}, not real. My goal: {session.goal}."]
    if reply:
        parts.append(f"My reply: {reply}.")
    if change:
        parts.append(f"Change this round: {change}.")
    parts.append("Give short feedback, then your next line.")
    return " ".join(parts)


def _collect(session: Session, link: Any) -> None:
    """Keep each finished round's words and quoted passages, so later views and the notes do not depend on the task store."""
    for item in session.rounds:
        if item.answer:
            continue
        record = link.task(item.task_id, "")
        if record is None or record.get("state") not in chat_web.TERMINAL:
            continue
        answer = link.task(item.task_id, "answer")
        if answer and answer.get("answer") and answer.get("citations"):
            item.answer = str(answer["answer"])
            item.quotes = [
                f"{c.get('file_name') or (c.get('evidence') or {}).get('source_type')}: {' '.join(str(c.get('quote') or '').split())}"
                for c in answer["citations"]
                if isinstance(c, dict) and c.get("quote")
            ]


def draft_notes(session: Session) -> str:
    """Build preparation notes from a practice session, with the facts quoted in it."""
    quotes = list(dict.fromkeys(quote for item in session.rounds for quote in item.quotes))
    lines = [f"Preparation notes: {KINDS[session.kind]}", f"Goal: {session.goal}", "", "Facts quoted from your sources:"]
    lines += [f"- {quote}" for quote in quotes] or ["- none"]
    lines += ["", "Changes you asked for:"]
    lines += [f"- {item.change}" for item in session.rounds if item.change] or ["- none"]
    lines += ["", "Suggestions from practice (not facts):"]
    lines += [f"- Round {number}: {' '.join(item.answer.split())}" for number, item in enumerate(session.rounds, 1) if item.answer] or ["- none"]
    return "\n".join(lines)[:NOTES_LIMIT]


def _document(body: str, notice: str = "") -> bytes:
    status = f"<p role='status'>{_e(notice)}</p>" if notice else ""
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas practice</title><style>{_CSS}</style></head><body>{open_shell('practice')}<h1>Practice</h1>{status}"
        "<p>Rehearse with a practice partner written by the model on this computer, from sources you allowed. It is not the real person, its "
        f"words are suggestions and not facts, and nothing is sent to anyone.</p>{body}{close_shell()}</body></html>"
    ).encode()


def _start_form() -> str:
    options = "".join(f"<option value='{key}'>{_e(name.capitalize())}</option>" for key, name in KINDS.items())
    return (
        "<form method='post' action='/practice/start' class='card'>"
        f"<p><label>What to practise <select name='kind'>{options}</select></label></p>"
        f"<p><label>Your goal <input name='goal' size='60' maxlength='{GOAL_LIMIT}' required></label></p>"
        "<p><button class='btn' type='submit'>Start practice</button></p></form>"
    )


def page(state: Practice, link: Any, notice: str = "") -> bytes:
    """Render the practice page for the current state."""
    if link is None:
        return _document("<p>The Core is not connected, so practice is not available.</p>", notice)
    session = state.session
    if session is None:
        return _document(_start_form(), notice)
    _collect(session, link)
    current = session.rounds[-1]
    record = link.task(current.task_id, "")
    running = record is not None and record.get("state") not in chat_web.TERMINAL
    earlier = "".join(
        f"<li><h3>Round {number}</h3>"
        + (f"<p>You: {_e(item.reply)}</p>" if item.reply else "")
        + (f"<p>Change asked: {_e(item.change)}</p>" if item.change else "")
        + f"<p>Practice partner: {_e(item.answer or 'no written answer')}</p></li>"
        for number, item in enumerate(session.rounds[:-1], 1)
    )
    body = f"<h2>{_e(KINDS[session.kind].capitalize())}: {_e(session.goal)}</h2>" + (f"<ol>{earlier}</ol>" if earlier else "")
    body += f"<section class='card'><h2>Round {len(session.rounds)}</h2>"
    body += (f"<p>You: {_e(current.reply)}</p>" if current.reply else "") + (f"<p>Change asked: {_e(current.change)}</p>" if current.change else "")
    body += chat_web.block(link, current.task_id, page=ROUTE) + "</section>"
    if not running and len(session.rounds) < MAX_ROUNDS:
        body += (
            "<form method='post' action='/practice/next' class='card'>"
            f"<p><label>Your reply <input name='reply' size='60' maxlength='{REPLY_LIMIT}'></label></p>"
            f"<p><label>What to change next round <input name='change' size='60' maxlength='{CHANGE_LIMIT}'></label></p>"
            "<p><button class='btn' type='submit'>Next round</button></p></form>"
        )
    if not running:
        notes = session.notes if session.notes is not None else draft_notes(session)
        body += (
            "<form method='post' action='/practice/notes' class='card'><h2>Preparation notes</h2>"
            f"<p><label>Edit freely<br><textarea name='notes' rows='14' cols='70' maxlength='{NOTES_LIMIT}'>{_e(notes)}</textarea></label></p>"
            "<p><button type='submit'>Keep my notes</button> <button type='submit' name='rebuild' value='yes'>Rebuild from the rounds</button></p>"
            "<p><small>Kept only while Atlas is running. Copy them to keep them.</small></p></form>"
        )
    body += "<form method='post' action='/practice/end'><button type='submit'>End and discard this practice</button></form>"
    return _document(body, notice)


def _ask(state: Practice, session: Session, link: Any, reply: str, change: str) -> str:
    text = question(session, reply, change)
    task_id = chat_web.start(link, text)
    if task_id is None:
        return "Not started: the Core refused it or did not answer." if chat_web.length_notice(text) is None else str(chat_web.length_notice(text))
    session.rounds.append(Round(task_id, reply, change))
    state.session = session
    return ""


def _start(state: Practice, link: Any, form: dict[str, str]) -> str:
    kind, goal = form.get("kind", ""), " ".join(form.get("goal", "").split())
    if kind not in KINDS or not goal or len(goal) > GOAL_LIMIT:
        return f"Not started: choose what to practise and write a goal of up to {GOAL_LIMIT} characters."
    return _ask(state, Session(kind, goal), link, "", "")


def _next(state: Practice, session: Session, link: Any, form: dict[str, str]) -> str:
    reply, change = (" ".join(form.get(name, "").split()) for name in ("reply", "change"))
    if len(reply) > REPLY_LIMIT or len(change) > CHANGE_LIMIT:
        return f"Nothing was sent: the reply is limited to {REPLY_LIMIT} characters and the change to {CHANGE_LIMIT}."
    if not (reply or change):
        return "Write a reply or a change first."
    if len(session.rounds) >= MAX_ROUNDS:
        return f"A practice has at most {MAX_ROUNDS} rounds."
    _collect(session, link)
    return _ask(state, session, link, reply, change)


def _keep_notes(session: Session, form: dict[str, str]) -> str:
    text = form.get("notes", "").replace("\r\n", "\n")
    if form.get("rebuild") == "yes":
        session.notes = None
        return "Notes rebuilt."
    if len(text) > NOTES_LIMIT:
        return f"Not kept: notes are limited to {NOTES_LIMIT} characters."
    session.notes = text
    return "Notes kept."


def handle(path: str, form: dict[str, str], state: Practice, link: Any) -> bytes:
    """Handle a practice form post and return the page to show."""
    if link is None:
        return page(state, link)
    session = state.session
    if path == "/practice/start":
        notice = _start(state, link, form)
    elif path == "/practice/end":
        state.session, notice = None, "Practice discarded."
    elif session is None:
        notice = "There is no practice running."
    elif path == "/practice/next":
        notice = _next(state, session, link, form)
    else:
        notice = _keep_notes(session, form)
    return page(state, link, notice)
