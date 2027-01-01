"""The Radar page (UC-058): what may need the owner's attention, with the reason, the evidence and one prepared next step.

The owner writes the interests; each is saved through the Core's owner-only memory route (category goal, topic "Radar interest"), so it can be
read, corrected and deleted like any saved fact. The page reads only what already exists: the latest briefing, the notifications and, for each
active interest, the Core's read-only search over the sources the owner has allowed. It is checked when the page is opened; nothing here sends,
books, pays or changes a record. The website keeps one small private file with memory ids, hashes and flags only, never source text.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from atlas_briefing_web import BRIEFING, CATEGORY_NAMES, KINDS, NOTIFICATIONS
from atlas_chat_web import _connected
from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

from atlas_core.state_file import save_json_state

SEARCH, REMEMBER, CORRECT = "/v1/memory/search", "/v1/memory/remember", "/v1/memory/correct"
LIBRARY = "/v1/library/search"
TOPIC = "Radar interest"
CATEGORY = "goal"
ROUTE = "/radar"
POST_PATHS = frozenset({"/radar/add", "/radar/correct", "/radar/interest", "/radar/pause", "/radar/item"})
MAX_INTERESTS = 10
TEXT_LIMIT = 200
MAX_PAGES = 20
KEPT_KEYS = 2000
_KEY = re.compile(r"[0-9a-f]{64}")
_ID = re.compile(r"mem-[a-f0-9]{16}")
_STOPWORDS = frozenset({"a", "an", "and", "are", "at", "for", "from", "in", "is", "near", "of", "on", "or", "the", "to", "with", "my", "me", "i", "any", "new"})
_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2}|\d{1,2} (?:January|February|March|April|May|June|July|August|September|October|November|December) \d{4})\b")
NEXT_STEPS = {
    "bill_due": ("Check the amount and due date before paying it yourself.", "/pages/money", "Open Finance"),
    "unusual_expense": ("Check the payment against the usual amount.", "/pages/money", "Open Finance"),
    "unusual_transaction": ("Check the payment against the usual amount.", "/pages/money", "Open Finance"),
    "deadline": ("Decide when you will do it.", "/goal", "Prepare a calendar hold and note"),
    "event": ("Check the time and what you need.", "/calendar", "Open the calendar"),
    "trip": ("Check the trip details.", "/pages/travel", "Open Travel"),
    "calendar_conflict": ("Choose which of the two to move.", "/calendar", "Open the calendar"),
    "possible_duplicate": ("Compare the two records.", "/notifications", "Open notifications"),
    "priority_message": ("Read the message and decide on a reply.", "/home", "Ask in chat"),
    "source_changed": ("Look at what changed.", "/changes", "Review changes"),
    "trip_update": ("Check the trip details.", "/pages/travel", "Open Travel"),
}
_FROM_NOTIFICATIONS = frozenset({"source_changed", "calendar_conflict", "possible_duplicate", "unusual_transaction", "bill_due"})


def _e(value: object) -> str:
    return escape("" if value is None else str(value), quote=True)


def _rows(value: object) -> list[dict[str, Any]]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _digest(*parts: object) -> str:
    return hashlib.sha256("\x1f".join(" ".join(str(part).split()).casefold() for part in parts).encode()).hexdigest()


# ---- the private state: ids, hashes and flags only ------------------------------------------------------------------------------------------------------
def _state_path(docs: Path) -> Path:
    return Path(docs) / ".atlas-cache" / "radar.json"


def load_state(docs: Path) -> dict[str, Any]:
    """Load the radar state file, falling back to defaults when it cannot be read."""
    state: dict[str, Any] = {"paused": False, "interests": {}, "dismissed": {}, "seen": [], "checked_at": None}
    try:
        stored = json.loads(_state_path(docs).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return state
    if isinstance(stored, dict):
        state.update({key: stored[key] for key in state if key in stored and (key == "checked_at" or isinstance(stored[key], type(state[key])))})
    return state


def save_state(docs: Path, state: dict[str, Any]) -> bool:
    """Save the radar state privately; return True when it was written."""
    path = _state_path(docs)
    try:
        path.parent.mkdir(mode=0o700, exist_ok=True)
        save_json_state(path, state)
    except OSError:
        return False
    return True


# ---- the owner's interests ------------------------------------------------------------------------------------------------------------------------------
def interests(link: Any) -> list[dict[str, Any]] | None:
    """The saved facts with the radar topic; None when the Core did not answer."""
    found: list[dict[str, Any]] = []
    cursor = None
    for _ in range(MAX_PAGES):
        body = {"query": "", "category": CATEGORY, "settings_page": True} | ({"cursor": cursor} if cursor else {})
        reply = link.post(SEARCH, body)
        if reply is None:
            return None
        found += [row for row in _rows(reply.get("items")) if row.get("topic") == TOPIC]
        cursor = reply.get("next_cursor")
        if not cursor:
            break
    return found


def _flags(state: dict[str, Any], memory_id: str) -> tuple[str, str]:
    row = state["interests"].get(memory_id)
    row = row if isinstance(row, dict) else {}
    return str(row.get("on", "active")), str(row.get("priority", "normal"))


def _terms(text: str) -> list[str]:
    return list(dict.fromkeys(word for word in re.findall(r"[\w'-]{2,}", text.casefold()) if word not in _STOPWORDS))


# ---- the candidates -------------------------------------------------------------------------------------------------------------------------------------
def _known(kind: str, title: str, reason: str, evidence: str, *, urgent: bool, key: str) -> dict[str, Any]:
    step = NEXT_STEPS.get(kind, ("Look at it and decide.", "/notifications", "Open notifications"))
    return {"key": key, "title": title, "reasons": [reason], "evidence": evidence, "step": step, "rank": 0 if urgent else 2, "urgent": urgent}


def _from_briefing(link: Any) -> list[dict[str, Any]]:
    view = link.fetch(BRIEFING)
    latest = view.get("latest") if isinstance(view, dict) else None
    if not isinstance(latest, dict):
        return []
    found = []
    for section in _rows(latest.get("sections")):
        for item in _rows(section.get("items")):
            urgent = item.get("priority") == "urgent"
            if not (urgent or item.get("new")):
                continue  # listed before and not urgent: it stays on the briefing and does not interrupt again
            kind = str(item.get("kind"))
            title = str(item.get("title") or KINDS.get(kind, ("Item", ""))[0])
            if kind == "unusual_expense":
                title = f"{item.get('amount')} {item.get('currency')} (typical {item.get('typical')})"
            days = item.get("days_until")
            due = f"; {days} day(s) from the briefing date" if isinstance(days, int) else ""
            reason = f"{KINDS.get(kind, ('Item', ''))[0]} in your briefing for {latest.get('period')}: {'urgent' if urgent else 'new'}{due}."
            evidence = (
                f"Record {_e(item.get('record_id'))}, recorded time {_e(item.get('at') or 'not stated')}. "
                f"<a href='/briefing/source?{_e(urlencode({'id': item.get('id')}))}'>Source</a>"
            )
            key = _digest("briefing", kind, item.get("record_id"), item.get("at"), item.get("amount"), title)
            found.append(_known(kind, title, reason, evidence, urgent=urgent, key=key) | {"record": (kind, str(item.get("record_id")))})
    return found


def _from_notifications(link: Any, covered: set[tuple[str, str]]) -> list[dict[str, Any]]:
    reply = link.fetch(NOTIFICATIONS)
    found = []
    for item in _rows(reply.get("notifications") if isinstance(reply, dict) else None):
        kind, record = str(item.get("kind")), str(item.get("record_id"))
        if kind not in _FROM_NOTIFICATIONS or item.get("state") != "unread":
            continue
        same = "unusual_expense" if kind == "unusual_transaction" else kind
        if (same, record) in covered:
            continue  # the briefing already shows this record
        name = CATEGORY_NAMES.get(kind, kind)
        evidence = f"Notification of {_e(item.get('at'))}. <a href='/notifications'>Open</a>"
        found.append(
            _known(
                kind,
                name,
                f"{name}: raised by a watcher on your records.",
                evidence,
                urgent=item.get("priority") == "urgent",
                key=_digest("notice", item.get("id")),
            )
        )
    return found


def _match_card(link_row: dict[str, Any], text: str, matched: list[str], missed: list[str], priority: str) -> dict[str, Any]:
    excerpt, title = str(link_row.get("excerpt") or ""), str(link_row.get("title") or "Untitled")
    dated = _DATE.search(f"{title} {excerpt}")
    when = f"Date written in the passage: {dated.group(1)}." if dated else "No date is shown in this passage, so it may be out of date."
    reason = f"Matches your interest '{text}': found {', '.join(matched)}" + (f"; not found {', '.join(missed)}" if missed else "") + "."
    name = link_row.get("file_name")
    evidence = (
        f"<span class='pill'>{_e(link_row.get('source_type'))}</span> {_e(name) + ' · ' if name else ''}{_e(when)}"
        f"<p style='white-space: pre-wrap'>{_e(excerpt)}</p>"
    )
    question = f"Does {title} meet this: {text}?"[:500]
    step = (
        "Check it against your own criteria. Amounts are as written; Atlas does not judge whether it is a good deal.",
        "/home?" + urlencode({"draft": question}),
        "Prepare a question to check it",
    )
    # the same words in two places (a forwarded copy) are one card
    key = _digest("match", link_row.get("source_type"), excerpt or link_row.get("source_id"))
    return {"key": key, "title": title, "reasons": [reason], "evidence": evidence, "step": step, "rank": 1 if priority == "high" else 3, "urgent": False}


def _from_interests(link: Any, active: list[tuple[dict[str, Any], str]]) -> tuple[list[dict[str, Any]], int, list[str]]:
    found: dict[str, dict[str, Any]] = {}
    weak, unchecked = 0, []
    scope = _connected(link)
    for item, priority in active:
        text = str(item.get("text"))
        terms = _terms(text)
        if not terms:
            continue
        reply = link.post(LIBRARY, {"query": " ".join(terms)[:TEXT_LIMIT], "scope": scope})
        if reply is None or reply.get("state") == "denied":
            unchecked.append(text)
            continue
        for row in _rows(reply.get("results")):
            words = set(re.findall(r"[\w'-]{2,}", f"{row.get('title')} {row.get('excerpt')}".casefold()))
            matched = [term for term in terms if term in words]
            if len(matched) * 2 < len(terms):
                weak += 1  # fewer than half of the owner's words: noise
                continue
            card = _match_card(row, text, matched, [term for term in terms if term not in words], priority)
            if card["key"] in found:
                found[card["key"]]["reasons"] += card["reasons"]
                found[card["key"]]["rank"] = min(found[card["key"]]["rank"], card["rank"])
            else:
                found[card["key"]] = card
    return list(found.values()), weak, unchecked


# ---- the page -------------------------------------------------------------------------------------------------------------------------------------------
def _hidden(**fields: object) -> str:
    return "".join(f"<input type='hidden' name='{_e(name)}' value='{_e(value)}'>" for name, value in fields.items())


def _button(action: str, label: str, **fields: object) -> str:
    return f"<form method='post' action='{action}'>{_hidden(**fields)}<button type='submit'>{_e(label)}</button></form>"


def _card(card: dict[str, Any], new: bool) -> str:
    what, href, label = card["step"]
    urgent = "<strong>Urgent.</strong> " if card["urgent"] else ""
    why = "".join(f"<li>{_e(reason)}</li>" for reason in card["reasons"])
    return (
        f"<section class='card'><h3>{urgent}{_e(card['title'])} <small>({'New' if new else 'Listed before'})</small></h3>"
        f"<p><strong>Why</strong></p><ul>{why}</ul><p><strong>Evidence</strong></p><div>{card['evidence']}</div>"
        f"<p><strong>Next step</strong> {_e(what)} <a href='{_e(href)}'>{_e(label)}</a></p>"
        + _button("/radar/item", "Done", key=card["key"], mark="done")
        + _button("/radar/item", "Not useful", key=card["key"], mark="not_useful")
        + "</section>"
    )


def _interest_row(item: dict[str, Any], state: dict[str, Any]) -> str:
    memory_id = item.get("memory_id")
    on, priority = _flags(state, str(memory_id))
    controls = _button("/radar/interest", "Resume" if on != "active" else "Pause", memory_id=memory_id, set="active" if on != "active" else "paused")
    if on != "stopped":
        controls += _button("/radar/interest", "Stop", memory_id=memory_id, set="stopped")
    controls += _button(
        "/radar/interest", "Normal priority" if priority == "high" else "High priority", memory_id=memory_id, set="normal" if priority == "high" else "high"
    )
    return (
        f"<li><form method='post' action='/radar/correct'>{_hidden(memory_id=memory_id, version=item.get('version'))}"
        f"<label>Interest <input name='text' size='60' maxlength='{TEXT_LIMIT}' required value='{_e(item.get('text'))}'></label> "
        f"<button type='submit'>Save correction</button></form><p class='muted'>{_e(on.capitalize())}, {_e(priority)} priority.</p>{controls}</li>"
    )


def _document(body: str, notice: str = "") -> bytes:
    status = f"<p role='status'>{_e(notice)}</p>" if notice else ""
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas radar</title><style>{_CSS}</style></head><body>{open_shell('radar')}<h1>Radar</h1>{status}{body}{close_shell()}</body></html>"
    ).encode()


def page(link: Any, docs: Path, notice: str = "", *, now: datetime | None = None) -> bytes:
    """Render the radar page from the saved state and the Core link."""
    if link is None:
        return _document("<p>The Core is not connected, so nothing was checked.</p>", notice)
    state = load_state(docs)
    saved = interests(link)
    paused = state["paused"] is True
    head = (
        "<p>What may need a decision, from your briefing, notifications and your own interests. It is checked when you open this page. "
        "Atlas sends, books and pays nothing.</p>"
    )
    head += _button("/radar/pause", "Resume the radar" if paused else "Pause the radar", paused="no" if paused else "yes")
    if saved is None:
        manage = "<h2>Your interests</h2><p>Your interests could not be read. Saved facts may not be set up.</p>"
    else:
        rows = "".join(_interest_row(item, state) for item in saved)
        add = (
            "<form method='post' action='/radar/add'><label>New interest or goal, with the words that matter "
            f"<input name='text' size='60' maxlength='{TEXT_LIMIT}' required></label> <button type='submit'>Approve and watch for it</button></form>"
            if len(saved) < MAX_INTERESTS
            else f"<p>{MAX_INTERESTS} interests are saved, which is the most.</p>"
        )
        manage = (
            f"<h2>Your interests</h2>{'<ul>' + rows + '</ul>' if rows else '<p>No interest yet.</p>'}{add}"
            "<p><small>Interests are saved facts: see their history or delete them on the <a href='/memory'>Memory page</a>.</small></p>"
        )
    if paused:
        return _document(head + "<p role='status'>Paused. Nothing is checked until you resume.</p>" + manage, notice)
    active = []
    for item in (saved or [])[:MAX_INTERESTS]:
        on, priority = _flags(state, str(item.get("memory_id")))
        if on == "active":
            active.append((item, priority))
    briefing = _from_briefing(link)
    matches, weak, unchecked = _from_interests(link, active)
    cards = briefing + _from_notifications(link, {card["record"] for card in briefing}) + matches
    cards = list({card["key"]: card for card in reversed(cards)}.values())[::-1]
    hidden = sum(card["key"] in state["dismissed"] for card in cards)
    shown = sorted((card for card in cards if card["key"] not in state["dismissed"]), key=lambda card: card["rank"])
    seen = set(state["seen"])
    last = state["checked_at"]
    listed = "".join(_card(card, card["key"] not in seen) for card in shown) or "<p>Nothing needs a decision now.</p>"
    notes = [f"Last checked before this: {last or 'never'}."]
    if hidden:
        notes.append(f"{hidden} item(s) you marked done or not useful are hidden.")
    if weak:
        notes.append(f"{weak} weak match(es) left out: fewer than half of your words.")
    notes += [f"Not checked (no source allowed, or no answer): {text}." for text in unchecked]
    state["seen"] = list(dict.fromkeys([*state["seen"], *(card["key"] for card in shown)]))[-KEPT_KEYS:]
    state["checked_at"] = (now or datetime.now().astimezone()).isoformat(timespec="minutes")
    save_state(docs, state)
    return _document(head + f"<h2>To decide</h2>{listed}<p><small>{_e(' '.join(notes))}</small></p>" + manage, notice)


def _change(path: str, form: dict[str, str], link: Any, docs: Path) -> str:
    state = load_state(docs)
    if path in ("/radar/add", "/radar/correct"):
        text = " ".join(form.get("text", "").split())
        if not text or len(text) > TEXT_LIMIT or not _terms(text):
            return f"Not saved: write up to {TEXT_LIMIT} characters with at least one meaningful word."
        if path == "/radar/add":
            saved = interests(link)
            if saved is None or len(saved) >= MAX_INTERESTS:
                return "Not saved."
            reply = link.post(REMEMBER, {"text": text, "topic": TOPIC, "category": CATEGORY})
        else:
            memory_id, version = form.get("memory_id", ""), form.get("version", "")
            if not (_ID.fullmatch(memory_id) and version.isdigit()):
                return "Not saved."
            reply = link.post(CORRECT, {"memory_id": memory_id, "expected_version": int(version), "text": text})
        return "Saved." if reply is not None else "Not saved: the Core refused it."
    if path == "/radar/pause" and form.get("paused") in ("yes", "no"):
        state["paused"] = form["paused"] == "yes"
    elif path == "/radar/interest" and _ID.fullmatch(form.get("memory_id", "")) and form.get("set") in ("active", "paused", "stopped", "high", "normal"):
        on, priority = _flags(state, form["memory_id"])
        value = form["set"]
        on, priority = (on, value) if value in ("high", "normal") else (value, priority)
        state["interests"][form["memory_id"]] = {"on": on, "priority": priority}
    elif path == "/radar/item" and _KEY.fullmatch(form.get("key", "")) and form.get("mark") in ("done", "not_useful"):
        state["dismissed"][form["key"]] = form["mark"]
        state["dismissed"] = dict(list(state["dismissed"].items())[-KEPT_KEYS:])
    else:
        return "Nothing changed."
    return "Saved." if save_state(docs, state) else "Not saved: the radar settings could not be written."


def handle(path: str, form: dict[str, str], link: Any, docs: Path) -> bytes:
    """Handle a radar form post and return the rendered page."""
    if link is None:
        return page(link, docs)
    return page(link, docs, _change(path, form, link, docs))
