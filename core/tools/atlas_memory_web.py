"""The Memory page (UC-006, UC-007): what Atlas remembers, why it believes it, and the owner's correction.

It uses only the Core's signed, owner-only memory routes. A correction keeps the earlier value in the fact's history.
UC-028 and UC-051: categories, confidence and expiry are shown and set here. A deletion takes two owner steps: the Core holds it for approval, the page
shows exactly what would be deleted, and only the owner's second button approves it (the existing approval route). The Core's deletion audit is shown.
Search words and facts travel in POST bodies, never in the address bar.
"""

from __future__ import annotations

import html
import re
from datetime import datetime
from typing import Any

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

SEARCH, REMEMBER, CORRECT, SOURCE = "/v1/memory/search", "/v1/memory/remember", "/v1/memory/correct", "/v1/memory/source"
EXPIRY, DELETE, DELETIONS = "/v1/memory/expiry", "/v1/memory/delete", "/v1/memory/deletions"
PROPOSE, DECIDE_PROPOSAL = "/v1/memory/propose", "/v1/memory/propose/decide"  # PRD-P05: nothing is saved until the owner accepts
REVIEW, APPROVE = "/v1/actions/pending/review", "/v1/actions/approve"  # the existing approval route, used for a deletion only
PATHS = (
    "/memory/search",
    "/memory/remember",
    "/memory/correct",
    "/memory/source",
    "/memory/expiry",
    "/memory/delete",
    "/memory/delete/approve",
    "/memory/delete/keep",
    "/memory/feedback",
    "/memory/feedback/save",
    "/memory/feedback/decline",
)
CATEGORIES = ("preference", "goal", "priority", "commitment", "life_context")  # the Core's closed list
CONFIDENCE = ("confirmed", "likely", "uncertain")
REMOVE_EXPIRY = " <button class='btn ghost' type='submit' name='clear' value='yes'>Remove expiry</button>"
WHY = {
    "owner_statement": "You told Atlas this.",
    "owner_correction": "You corrected an earlier value.",
    "source": "Atlas took this from one of your sources.",
}


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


FIRST_PRINTABLE = 0x20  # the Core refuses the control characters below a space
MAX_PAGES = 1000
TEXT_LIMIT, TOPIC_LIMIT, QUERY_LIMIT = 2000, 120, 200  # the form fields' own limits
FACTS_SHOWN = 5  # saved facts shown beside one answer; the rest are counted and linked


WHY_FEEDBACK_REASON = {  # PRD-P05: why the words accepted from feedback were offered as they were
    "model_pointed_at_words": "The local model pointed at your words.",
    "model_unavailable": "The local model was not available, so your own words were offered.",
    "no_quote_in_feedback": "The local model pointed at none of your words, so your own words were offered.",
    "quote_over_limit": "The words the local model pointed at were too long, so your own words were offered.",
}


def _why(provenance: dict[str, Any]) -> str:
    reason = WHY.get(str(provenance.get("kind")), "The origin of this fact is not recorded.")
    if provenance.get("from_feedback"):
        reason = "You accepted this from your feedback on an answer."
        reason += f" {WHY_FEEDBACK_REASON[provenance['reason']]}" if provenance.get("reason") in WHY_FEEDBACK_REASON else ""
        reason += f" Answer: {_e(provenance['from_answer'])}." if provenance.get("from_answer") else ""
    where = [f"Source: {_e(provenance['source_id'])}." if provenance.get("source_id") else ""]
    where.append(f"Location: {_e(provenance['location'])}." if provenance.get("location") else "")
    return " ".join([reason, *[part for part in where if part]])


KEPT = "white-space: pre-wrap"  # the owner's spacing is shown as written, not collapsed by the browser


def _exact(value: object) -> str:
    """The owner's own words, escaped, with their spacing kept on screen."""
    return f"<span style='{KEPT}'>{_e(value)}</span>"


def _history(entries: list[dict[str, Any]]) -> str:
    if not entries:
        return ""
    rows = "".join(
        f"<li>Version {_e(old.get('version'))}: {_exact(old.get('text'))} <span class='muted'>(replaced {_e(old.get('replaced_at'))}). "
        f"{_why(old.get('provenance') or {})}</span></li>"
        for old in entries
    )
    return f"<details><summary>Earlier values</summary><ol>{rows}</ol></details>"


def _earlier_sources(memory_id: object, history: list[dict[str, Any]]) -> str:
    """PRD-P05: a source behind an earlier value stays in view, named as that value's source. It is never offered as the source of the current value."""
    rows = []
    for old in history:
        provenance = old.get("provenance") or {}
        if provenance.get("kind") != "source":
            continue
        where = f" Source: {_e(provenance.get('source_id'))}." + (f" Location: {_e(provenance['location'])}." if provenance.get("location") else "")
        button = ""
        if provenance.get("evidence"):
            hidden = _hidden(memory_id=memory_id, version=old.get("version"))
            button = f"<form method='post' action='/memory/source'>{hidden}<button class='btn ghost' type='submit'>Show the source of this earlier value</button></form>"
        rows.append(
            f"<p class='muted'>The earlier value {_exact(old.get('text'))} (version {_e(old.get('version'))}) came from one of your sources.{where} "
            f"That source is for the earlier value, not the current one.</p>{button}"
        )
    return "".join(rows)


def _options(values: tuple[str, ...], chosen: str, blank: str = "") -> str:
    first = f"<option value=''>{_e(blank)}</option>" if blank else ""
    return first + "".join(f"<option value='{v}'{' selected' if v == chosen else ''}>{v.replace('_', ' ')}</option>" for v in values)


def _expiry(value: str) -> str | None:
    """The owner's local date and time as an ISO 8601 time with this computer's offset; None when it is not one."""
    try:
        return datetime.fromisoformat(value).astimezone().isoformat()
    except (ValueError, OverflowError):
        return None


def _hidden(**fields: object) -> str:
    return "".join(f"<input type='hidden' name='{name}' value='{_e(value)}'>" for name, value in fields.items())


def _record(item: dict[str, Any]) -> str:
    provenance = item.get("provenance") or {}
    hidden = _hidden(memory_id=item.get("memory_id"), version=item.get("version"))
    category = str(item.get("category") or "").replace("_", " ") or "none"
    expires = item.get("expires_at")
    source = ""
    if provenance.get("evidence"):
        source = f"<form method='post' action='/memory/source'>{hidden}<button class='btn ghost' type='submit'>Show the source</button></form>"
    topic = f"<p class='muted'>Topic: {_e(item['topic'])}</p>" if item.get("topic") else ""
    return (
        f"<section class='card'><p><strong>{_exact(item.get('text'))}</strong></p>{topic}"
        f"<p class='muted'>Category: {_e(category)}. {'Expires ' + _e(expires) if expires else 'No expiry'}.</p>"
        f"<p class='muted'>Why Atlas believes this: {_why(provenance)} Confidence: {_e(item.get('confidence'))}. "
        f"Version {_e(item.get('version'))}, saved {_e(item.get('created_at'))}, last changed {_e(item.get('updated_at'))}.</p>"
        f"{source}{_earlier_sources(item.get('memory_id'), item.get('history') or [])}{_history(item.get('history') or [])}"
        f"<form method='post' action='/memory/correct'>{hidden}"
        f"<p><label>Correct this<br><input name='text' size='60' maxlength='2000' required value='{_e(item.get('text'))}'></label></p>"
        "<p><button class='btn' type='submit'>Save correction</button></p></form>"
        f"<form method='post' action='/memory/expiry'>{hidden}{_hidden(expires_reviewed=expires or '')}"
        "<p><label>Expire this on <input name='expires' type='datetime-local'></label> <button class='btn ghost' type='submit'>Set expiry</button>"
        f"{REMOVE_EXPIRY if expires else ''}</p></form>"
        f"<form method='post' action='/memory/delete'>{hidden}<p><button class='btn ghost' type='submit'>Delete…</button></p></form></section>"
    )


def _confirmation(item: dict[str, Any], approval: str) -> str:
    """Exactly what one approval would delete: the current value and every earlier value. Nothing is deleted until the owner presses approve."""
    hidden = _hidden(memory_id=item.get("memory_id"), version=item.get("version"), approval_id=approval)
    earlier = "".join(f"<li>Version {_e(old.get('version'))}: {_exact(old.get('text'))}</li>" for old in item.get("history") or [])
    topic = f"<p>Topic: {_e(item['topic'])}</p>" if item.get("topic") else ""
    return (
        "<section class='card' role='alert'><h2>Approve this deletion?</h2><p>Nothing has been deleted yet. Approving deletes this fact for good, "
        "with every earlier value. It cannot be undone.</p>"
        f"<p><strong>{_exact(item.get('text'))}</strong></p>{topic}<p class='muted'>Version {_e(item.get('version'))}.</p>"
        f"{'<p>Earlier values that are deleted too:</p><ul>' + earlier + '</ul>' if earlier else ''}"
        f"<form method='post' action='/memory/delete/approve'>{hidden}<p><button class='btn' type='submit'>Approve and delete</button></p></form>"
        f"<form method='post' action='/memory/delete/keep'>{hidden}<p><button class='btn ghost' type='submit'>Keep it</button></p></form></section>"
    )


def _audit(fetch: Any) -> str:
    """The Core's content-free deletion audit."""
    found = fetch(DELETIONS) if fetch is not None else None
    items = (found or {}).get("items") or []
    if not items:
        return ""
    rows = "".join(
        f"<li>{_e(row.get('memory_id'))}: deleted {_e(row.get('deleted_at'))}, {_e(row.get('versions_removed'))} earlier value(s) removed, "
        f"reason {_e(str(row.get('reason')).replace('_', ' '))}.</li>"
        for row in items
    )
    older = f"<p>Only the newest {len(items)} deletions are listed; older entries are not shown here.</p>" if (found or {}).get("truncated") else ""
    return f"<details class='card'><summary>Deletion audit</summary><ul>{rows}</ul>{older}</details>"


def _preview(preview: dict[str, Any], of: str = "") -> str:
    where = preview.get("location") or {}
    spot = ", ".join(f"{_e(key)} {_e(value)}" for key, value in where.items() if value not in (None, ""))
    cut = " (shortened)" if preview.get("truncated") else ""
    return (
        f"<section class='card' role='status'><h2>{'The source of an earlier value' if of else 'The source'}</h2>{of}<p class='muted'>{spot}{cut}</p>"
        f"<p style='white-space: pre-wrap'>{_e(preview.get('text'))}</p></section>"
    )


def page(  # noqa: PLR0913 - one page, each optional argument is one thing it can show
    post: Any,
    fetch: Any = None,
    *,
    query: str = "",
    category: str = "",
    notice: str = "",
    preview: dict[str, Any] | None = None,
    confirm: str = "",
    cursor: str = "",
    preview_of: str = "",
) -> bytes:
    """The page: a search box, the matching facts, and a form to remember a new one. `confirm` is the card for one held deletion."""
    search = {"query": query, "settings_page": True, **({"category": category} if category in CATEGORIES else {})}
    if cursor:
        search["cursor"] = cursor
    found = post(SEARCH, search) if post is not None else None
    if found is None and cursor:
        notice, found = (
            "That page has expired because the facts changed. This is the first page.",
            post(SEARCH, {k: v for k, v in search.items() if k != "cursor"}),
        )
    if found is None:
        facts = "<p role='alert'>Memory is unavailable: the Core is not connected.</p>"
    else:
        facts = "".join(_record(item) for item in found.get("items", [])) or "<p class='muted'>No saved facts match.</p>"
        if found.get("next_cursor"):
            facts += (
                "<form method='post' action='/memory/search'>"
                f"<input type='hidden' name='query' value='{_e(query)}'><input type='hidden' name='category' value='{_e(category)}'>"
                f"<input type='hidden' name='cursor' value='{_e(found['next_cursor'])}'>"
                "<button class='btn ghost' type='submit'>Older facts</button></form>"
            )
        elif found.get("truncated"):
            facts += "<p class='muted'>More facts match. Search for a word to narrow the list.</p>"
    alert = f"<p class='card' role='status'><strong>{_e(notice)}</strong></p>" if notice else ""
    body = (
        "<div class='content-head'><h1>Memory</h1><p class='lead'>What Atlas remembers, why, and how to correct it.</p></div>"
        f"{alert}{confirm}{_preview(preview, preview_of) if preview else ''}"
        "<form method='post' action='/memory/search' class='card'><p><label>Find a saved fact "
        f"<input name='query' size='40' value='{_e(query)}'></label> <label>Category <select name='category'>{_options(CATEGORIES, category, 'all')}</select></label> "
        "<button class='btn ghost' type='submit'>Search</button></p></form>"
        f"{facts}"
        "<form method='post' action='/memory/remember' class='card'><h2>Remember a fact</h2>"
        "<p><label>Topic (a few words your questions will use)<br><input name='topic' size='40' maxlength='120' required></label></p>"
        "<p><label>Fact<br><input name='text' size='60' maxlength='2000' required></label></p>"
        f"<p><label>Category <select name='category'>{_options(CATEGORIES, '', 'none')}</select></label> "
        f"<label>Confidence <select name='confidence'>{_options(CONFIDENCE, 'confirmed')}</select></label> "
        "<label>Expires (optional) <input name='expires' type='datetime-local'></label></p>"
        "<p><button class='btn' type='submit'>Remember</button></p></form>"
        f"{_audit(fetch)}"
    )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas memory</title><style>" + _CSS + "</style></head><body>" + open_shell("settings") + body + close_shell() + "</body></html>"
    ).encode()


def _lookup(post: Any, memory_id: str) -> tuple[str, dict[str, Any] | None]:
    """The owner's current fact with this id, with its history, however old. Returns ("found", item); ("absent", None) only when every page was read and the
    fact is not on any of them; ("unavailable", None) when the Core did not answer on some page or the list ran past the page limit, so nothing is known."""
    search: dict[str, Any] = {"query": "", "settings_page": True}
    for _ in range(MAX_PAGES):
        found = post(SEARCH, search)
        if found is None:
            return "unavailable", None
        item = next((item for item in found.get("items", []) if item.get("memory_id") == memory_id), None)
        if item is not None:
            return "found", item
        if not found.get("next_cursor"):
            return "absent", None
        search["cursor"] = found["next_cursor"]
    return "unavailable", None


def _find(post: Any, memory_id: str) -> dict[str, Any] | None:
    """The owner's current fact with this id, with its history, however old: every page is read until it is found."""
    return _lookup(post, memory_id)[1]


def _used_label(provenance: dict[str, Any]) -> str:
    """How the owner's own words are named in a Why used line: feedback and corrections as what they are, never as a generic statement."""
    if provenance.get("from_feedback"):
        return "corrected from your feedback on an answer" if provenance.get("kind") == "owner_correction" else "accepted from your feedback on an answer"
    if provenance.get("kind") == "owner_correction":
        return "your correction"
    if provenance.get("kind") == "source":
        return "from one of your sources"
    return "your own statement"


def _used_line(text: object, version: object, provenance: dict[str, Any], note: str = "") -> str:
    reason = WHY_FEEDBACK_REASON.get(str(provenance.get("reason")), "") if provenance.get("from_feedback") else ""
    answer = f" Answer: <a href='/home?task={_e(provenance['from_answer'])}'>{_e(provenance['from_answer'])}</a>." if provenance.get("from_answer") else ""
    return (
        f"<li>Saved fact: {_e(text)} <small>(version {_e(version)}, {_used_label(provenance)})</small>{note}"
        f"{'<br><small>' + _e(reason) + answer + '</small>' if reason or answer else ''}</li>"
    )


def used_fact_rows(link: Any, facts: list[dict[str, Any]]) -> list[str]:
    """PRD-P05 "Why used" of one saved answer: each fact the answer used, shown as the version it used, with that version's own stored provenance. A fact
    that changed since is said to have changed and its used version is shown from the history; one that cannot be checked now is said to be unavailable;
    one no longer on the owner's list is said to be no longer saved. Never a changed or deleted claim from a failed or incomplete lookup."""
    post = getattr(link, "post", None)
    rows = []
    for fact in facts:
        memory_id, used = str(fact.get("memory_id")), fact.get("version")
        status, item = _lookup(post, memory_id) if post is not None else ("unavailable", None)
        if item is None and status == "unavailable":
            rows.append(f"<li>A saved fact this answer used (version {_e(used)}) cannot be checked right now. Nothing is known about whether it changed.</li>")
        elif item is None:
            rows.append(
                f"<li>A saved fact this answer used (version {_e(used)}) is no longer saved: it was deleted, has expired, or its source is no longer allowed.</li>"
            )
        elif item.get("version") == used:
            rows.append(_used_line(item.get("text"), used, item.get("provenance") or {}))
        else:
            old = next((entry for entry in item.get("history") or [] if entry.get("version") == used), None)
            if old is None:
                rows.append(
                    f"<li>Changed since this answer: it used version {_e(used)}, and the fact is now version {_e(item.get('version'))}. "
                    f"The text of version {_e(used)} is not shown here.</li>"
                )
            else:
                note = f" <span class='muted'>Changed since: now version {_e(item.get('version'))}.</span>"
                rows.append(_used_line(old.get("text"), used, old.get("provenance") or {}, note))
    return rows


def _too_long(*fields: tuple[str, str, int]) -> str:
    """PRD-Q09: an entry over its limit is refused and named; it is never cut and saved."""
    for name, value, limit in fields:
        if len(value) > limit:
            return f"the {name} is {len(value)} characters and the limit is {limit}. Shorten it and try again."
    return ""


def _broken(*fields: tuple[str, str]) -> str:
    """A tab or a line break cannot be saved. It is refused and named, never silently turned into a space."""
    for name, value in fields:
        if any(ord(char) < FIRST_PRINTABLE for char in value):
            return f"the {name} has a tab or a line break, which cannot be saved. Remove it and try again."
    return ""


def _remember(form: dict[str, str], post: Any, fetch: Any) -> bytes:
    text = form.get("text", "").strip()  # the owner's spacing is kept; only the ends are trimmed, as the Core does
    body = {"text": text}
    topic = form.get("topic", "").strip()
    if broken := _broken(("fact", text), ("topic", topic)):
        return page(post, fetch, notice=f"Nothing was saved: {broken}")
    if long := _too_long(("fact", text, TEXT_LIMIT), ("topic", topic, TOPIC_LIMIT)):
        return page(post, fetch, notice=f"Nothing was saved: {long}")
    if topic:
        body["topic"] = topic
    if form.get("category") in CATEGORIES:
        body["category"] = form["category"]
    if form.get("confidence") in CONFIDENCE:
        body["confidence"] = form["confidence"]
    if form.get("expires"):
        expires = _expiry(form["expires"])
        if expires is None:
            return page(post, fetch, notice="Nothing was saved: the expiry is not a date and time.")
        body["expires_at"] = expires
    saved = post(REMEMBER, body) if text else None
    return page(post, fetch, notice="Saved." if saved else "Nothing was saved.")


def _set_expiry(form: dict[str, str], version: int, post: Any, fetch: Any) -> bytes:
    """Set or clear one fact's expiry, only if the expiry the owner saw is still the stored one."""
    expires = None if form.get("clear") else _expiry(form.get("expires", ""))
    if expires is None and not form.get("clear"):
        return page(post, fetch, notice="Nothing changed: choose a date and time first.")
    body = {
        "memory_id": form.get("memory_id", ""),
        "expected_version": version,
        "expires_at": expires,
        "reviewed_expiry": {"expires_at": form.get("expires_reviewed") or None},
    }
    if post(EXPIRY, body) is None:
        return page(post, fetch, notice="Nothing changed: the expiry must be in the future, or the fact has changed since you opened it.")
    return page(post, fetch, notice="Expiry removed." if expires is None else "Expiry saved.")


def _ask_delete(memory_id: str, version: int, post: Any, fetch: Any) -> bytes:
    """Step one: the Core holds the deletion for approval. Nothing is deleted and the page shows what would be."""
    item = _find(post, memory_id)
    if item is None or item.get("version") != version:
        return page(post, fetch, notice="Nothing was deleted: the fact has changed or is gone.")
    held = post(DELETE, {"memory_ids": [memory_id]}) or {}
    if held.get("status") != "needs_approval" or not held.get("approval_id"):
        return page(post, fetch, notice="Nothing was deleted: Atlas did not offer this deletion for approval.")
    return page(post, fetch, confirm=_confirmation(item, held["approval_id"]))


def _decide_delete(memory_id: str, version: int, approval: str, post: Any, fetch: Any, *, approve: bool) -> bytes:
    """Step two, the owner's button. Only a pending memory.erase for exactly this id is decided here, never another action's approval."""
    review = post(REVIEW, {"approval_id": approval}) or {}
    if review.get("action") != "memory.erase" or (review.get("outcome") or {}).get("exact_payload") != {"memory_ids": [memory_id]}:
        return page(post, fetch, notice="Nothing was deleted: that approval is not waiting for this fact.")
    item = _find(post, memory_id)
    if not approve or item is None or item.get("version") != version:
        post(APPROVE, {"approval_id": approval, "decision": "decline"})
        return page(post, fetch, notice="Kept. Nothing was deleted." if not approve else "Nothing was deleted: the fact changed. Review it again.")
    if not (post(APPROVE, {"approval_id": approval}) or {}).get("granted"):
        return page(post, fetch, notice="Nothing was deleted: the approval was not granted.")
    result = post(DELETE, {"memory_ids": [memory_id], "approval_id": approval}) or {}
    if result.get("deleted") != [memory_id]:
        return page(post, fetch, notice="The deletion was not confirmed. Check the list and the deletion audit.")
    audit = (fetch(DELETIONS) if fetch is not None else None) or {}
    recorded = any(row.get("memory_id") == memory_id for row in audit.get("items", []))
    return page(post, fetch, notice="Deleted." + (" The deletion audit records it." if recorded else " The deletion audit could not be read."))


def _correct(form: dict[str, str], version: int, post: Any, fetch: Any) -> bytes:
    text = form.get("text", "").strip()
    if refused := _broken(("fact", text)) or _too_long(("fact", text, TEXT_LIMIT)):
        return page(post, fetch, notice=f"Nothing changed: {refused}")
    changed = post(CORRECT, {"memory_id": form.get("memory_id", ""), "expected_version": version, "text": text}) if text else None
    return page(post, fetch, notice="Correction saved." if changed else "Nothing changed: the value was the same or the fact has changed since you opened it.")


def feedback_form(task_id: str) -> str:
    """PRD-P05: under an ordinary answer, the owner can say what was right or wrong. Sending it saves nothing."""
    return (
        "<details class='feedback'><summary>Give feedback</summary>"
        f"<form method='post' action='/memory/feedback'>{_hidden(task=task_id)}<label>What should Atlas know next time? "
        f"<input name='feedback' size='48' maxlength='{TEXT_LIMIT}' required></label> <button type='submit'>Send</button></form>"
        "<p><small>Atlas proposes what to remember. Nothing is saved until you accept it.</small></p></details>"
    )


WHY_OWN_WORDS = {
    "model_unavailable": "the local model is not available right now",
    "no_quote_in_feedback": "the local model pointed at no words of your feedback",
    "quote_over_limit": "the words it pointed at are too long to offer whole",
}


def _proposal(made: dict[str, Any], task_id: str) -> str:
    """The proposed fact, editable, with the two owner decisions. Correcting a fact that the answer used keeps its history."""
    hidden = _hidden(proposal_id=made["proposal_id"], task=task_id)
    how = (
        "The local model chose these words from your feedback."
        if made["chosen_by"] == "local_model"
        else f"These are your own words, because {WHY_OWN_WORDS.get(made.get('reason'), 'no words were pointed at')}. Shorten them to the lasting fact."
    )
    dropped = made.get("earlier_dropped") or 0
    cap = (
        f"<p role='status'>Atlas keeps at most {_e(made.get('waiting_limit'))} proposals waiting. {dropped} earlier proposal"
        f"{'' if dropped == 1 else 's'} {'was' if dropped == 1 else 'were'} dropped to make room; {'it' if dropped == 1 else 'they'} can no longer be saved.</p>"
        if dropped
        else ""
    )
    choices = "".join(f"<option value='{_e(fact['memory_id'])}'>Correct: {_e(fact['text'])}</option>" for fact in made["may_correct"])
    save_as = f"<label>Save as <select name='corrects'><option value=''>A new fact</option>{choices}</select></label> " if choices else ""
    return (
        f"<section class='card'><h2>Remember this?</h2>{cap}<p>{how} Nothing is saved yet. It is held in this Core's memory until {_e(made['expires_at'])} "
        "and is used for no answer. If you accept, it is kept until you delete it or it expires, and later answers may use it.</p>"
        f"<form method='post' action='/memory/feedback/save'>{hidden}<label>Fact <input name='text' size='48' maxlength='{TEXT_LIMIT}' required value='{_e(made['text'])}'></label> "
        f"{save_as}<label>Category <select name='category'>{_options(CATEGORIES, 'preference', 'none')}</select></label> "
        f"<label>Topic (optional) <input name='topic' maxlength='{TOPIC_LIMIT}'></label> <label>Expires (optional) <input name='expires' type='datetime-local'></label> "
        "<button class='btn' type='submit'>Save this fact</button></form>"
        f"<form method='post' action='/memory/feedback/decline'>{hidden}<button class='btn ghost' type='submit'>Do not save</button></form></section>"
    )


def _feedback(path: str, form: dict[str, str], post: Any, fetch: Any) -> bytes:
    if path != "/memory/feedback":
        return _decide_feedback(form, post, fetch, accept=path.endswith("save"))
    text = form.get("feedback", "")  # the owner's words, exactly as written
    if text != text.strip():
        return page(post, fetch, notice="Nothing was sent: remove the spaces at the start or end of your feedback.")
    if long := _too_long(("feedback", text, TEXT_LIMIT)):
        return page(post, fetch, notice=f"Nothing was sent: {long}")
    made = post(PROPOSE, {"task_id": form.get("task", ""), "feedback": text}) if text else None
    if made is None:
        return page(
            post,
            fetch,
            notice="Nothing was proposed and nothing was saved. A temporary chat cannot be used for this. "
            "If a fact this answer used has been corrected since, the answer is stale: ask the question again to re-review it.",
        )
    return page(post, fetch, confirm=_proposal(made, form.get("task", "")))


def _decide_feedback(form: dict[str, str], post: Any, fetch: Any, *, accept: bool) -> bytes:
    """The owner's decision. Only accepting saves, and it saves exactly the text in the box."""
    body: dict[str, Any] = {"proposal_id": form.get("proposal_id", ""), "decision": "accept" if accept else "decline"}
    if not accept:
        return page(post, fetch, notice="Not saved." if post(DECIDE_PROPOSAL, body) else "Nothing was saved. That proposal has already ended.")
    body["text"] = form.get("text", "")  # the owner's words, exactly; the Core refuses spaces at the ends rather than trimming them
    if form.get("corrects"):
        body["corrects"] = form["corrects"]
    else:
        topic = form.get("topic", "").strip()
        body |= {"topic": topic} if topic else {}
        body |= {"category": form["category"]} if form.get("category") in CATEGORIES else {}
        expires = _expiry(form["expires"]) if form.get("expires") else ""
        if expires is None:
            return page(post, fetch, notice="Nothing was saved: the expiry is not a date and time.")
        body |= {"expires_at": expires} if expires else {}
    saved = post(DECIDE_PROPOSAL, body) if body["text"] else None
    return page(post, fetch, notice="Saved." if saved else "Nothing was saved: the proposal has ended, the fact has changed, or the text is not valid.")


def _on_fact(path: str, form: dict[str, str], version: int, post: Any, fetch: Any) -> bytes:
    """A form about one saved fact, at the version the owner saw."""
    memory_id = form.get("memory_id", "")
    if path == "/memory/correct":
        return _correct(form, version, post, fetch)
    if path == "/memory/expiry":
        return _set_expiry(form, version, post, fetch)
    if path == "/memory/delete":
        return _ask_delete(memory_id, version, post, fetch)
    if path in ("/memory/delete/approve", "/memory/delete/keep"):
        return _decide_delete(memory_id, version, form.get("approval_id", ""), post, fetch, approve=path.endswith("approve"))
    preview = post(SOURCE, {"memory_id": memory_id, "version": version})
    return page(
        post,
        fetch,
        preview=preview,
        preview_of=_source_of(post, memory_id, version) if preview else "",
        notice="" if preview else "The source could not be shown: it changed or is no longer allowed.",
    )


def _source_of(post: Any, memory_id: str, version: int) -> str:
    """Which earlier value a shown source belongs to. Empty when it is the current value's own source."""
    item = _find(post, memory_id)
    if item is None or item.get("version") == version:
        return ""
    old = next((entry for entry in item.get("history") or [] if entry.get("version") == version), None)
    if old is None:
        return ""
    return (
        f"<p>This is the source of the earlier value {_exact(old.get('text'))} (version {_e(version)}). It is not the source of the current value "
        f"{_exact(item.get('text'))} (version {_e(item.get('version'))}).</p>"
    )


def handle(path: str, form: dict[str, str], post: Any, fetch: Any = None) -> bytes:
    """One form of the page. A refusal changes nothing and says so."""
    if post is None:
        return page(post)
    if path == "/memory/search":
        query = form.get("query", "")
        if long := _too_long(("search", query, QUERY_LIMIT)):
            return page(post, fetch, notice=f"Nothing was searched: {long}")
        return page(post, fetch, query=query, category=form.get("category", ""), cursor=form.get("cursor", "")[:100])
    if path.startswith(("/memory/remember", "/memory/feedback")):
        return _remember(form, post, fetch) if path == "/memory/remember" else _feedback(path, form, post, fetch)
    version = form.get("version", "")
    if not version.isdigit():
        return page(post, fetch, notice="That request was not valid, so nothing changed.")
    return _on_fact(path, form, int(version), post, fetch)


def _words(text: object) -> set[str]:
    return set(re.findall(r"\w+(?:[:.,/-]\w+)*", str(text).casefold()))


def _fact(item: dict[str, Any]) -> str:
    """One saved fact beside an answer, with the provenance the Core stored for it. A correction shows both values. This panel has no answer's used context,
    so it never claims that an answer was given the earlier value or that a source conflict exists: those come only from the used context (PRD-P05).
    When the earlier value is not in the lookup, it is said to be not shown here: never that it is unchanged or deleted."""
    history = item.get("history") or []
    provenance = item.get("provenance") or {}
    if not history:
        if provenance.get("kind") == "owner_correction":  # a correction always keeps its earlier value, so an empty history means it was not loaded
            return (
                f"<li>Your correction: <strong>{_e(item.get('text'))}</strong> <span class='muted'>({_e(item.get('updated_at'))})</span><br>"
                f"Earlier value is not shown here. <span class='muted'>{_why(provenance)}</span></li>"
            )
        return (
            f"<li>{_e(item.get('text'))} <span class='muted'>(saved fact, {_e(item.get('updated_at'))})</span><br>"
            f"<span class='muted'>{_why(provenance)}</span></li>"
        )
    old = history[-1].get("text")
    old_provenance = history[-1].get("provenance") or {}
    row = (
        f"<li>Your correction: <strong>{_e(item.get('text'))}</strong> <span class='muted'>({_e(item.get('updated_at'))})</span><br>Earlier value: {_e(old)}"
        "<br><span class='muted'>Which version an answer was given is not recorded in this list, so no conflict is claimed here. "
        "Open the answer's Why used to see the version it used.</span>"
    )
    row += f"<br><span class='muted'>Why: {_why(provenance)}</span><br><span class='muted'>Why the earlier value: {_why(old_provenance)}</span>"
    return row + "</li>"


def _with_history(post: Any, item: dict[str, Any]) -> dict[str, Any]:
    """The Core's preview never carries old values, so a corrected fact's history comes from the owner's own memory search."""
    if (item.get("provenance") or {}).get("kind") != "owner_correction":
        return item
    return _find(post, str(item.get("memory_id"))) or item


def saved_facts(link: Any, task_id: str) -> str:
    """The owner's saved facts that bear on one question, shown beside its answer so a correction is never silently ignored. Used when no used context is known."""
    post = getattr(link, "post", None)
    found = post(SEARCH, {"query": "", "current_only": True, "context_preview": True, "task_id": task_id}) if post is not None else None
    items = (found or {}).get("items") or []
    if not items:
        return ""
    rows = "".join(_fact(_with_history(post, item)) for item in items[:FACTS_SHOWN])
    hidden = len(items) - FACTS_SHOWN
    more = ""
    if hidden > 0:
        least = "At least " if (found or {}).get("truncated") else ""
        more = f"<p>{least}{hidden} more saved facts match and are not shown beside this answer. Search them on the Memory page.</p>"
    return f"<aside class='card'><p><strong>Your saved facts about this</strong></p><ul>{rows}</ul>{more}<p><a href='/memory'>Review or correct</a></p></aside>"


def _used_version_row(item: dict[str, Any], entry: dict[str, Any], answer: str) -> str:
    """PRD-P05: a saved fact beside an answer, judged only against the fact versions the answer was really given (its used context). A conflict is
    claimed only when the answer used an older version whose stored value came from a source and the answer states words of that value."""
    used, now = entry.get("version"), item.get("version")
    provenance = item.get("provenance") or {}
    head = f"<li>Your saved fact: <strong>{_e(item.get('text'))}</strong> <span class='muted'>(version {_e(now)}, {_used_label(provenance)})</span><br>"
    if used == now:
        return head + f"<span class='muted'>This answer used this version.</span><br><span class='muted'>Why: {_why(provenance)}</span></li>"
    old = next((entry_ for entry_ in item.get("history") or [] if entry_.get("version") == used), None)
    if old is None:
        return head + (
            f"<span class='muted'>This answer used version {_e(used)}, which is not shown here. It is now version {_e(now)}.</span>"
            f"<br><span class='muted'>Why: {_why(provenance)}</span></li>"
        )
    old_provenance = old.get("provenance") or {}
    row = head + f"<span class='muted'>This answer used version {_e(used)}; it is now version {_e(now)}.</span><br>Value the answer used: {_e(old.get('text'))}"
    if (_words(old.get("text")) - _words(item.get("text"))) & _words(answer):
        if old_provenance.get("kind") == "source" and old_provenance.get("source_id"):
            row += (
                "<br><strong>Unresolved conflict:</strong> the answer above states the value it used, which was taken from your source. "
                "Atlas has not changed your source."
            )
        else:
            row += "<br><span class='muted'>The answer above may state the earlier value you gave. This is your correction, not a source conflict.</span>"
    row += f"<br><span class='muted'>Why: {_why(provenance)}</span><br><span class='muted'>Why the value used: {_why(old_provenance)}</span>"
    return row + "</li>"


def _used_facts_row(item: dict[str, Any], answer: str, used: list[dict[str, Any]]) -> str:
    """One current match of the question. The answer's own used context decides what it was given; a fact it did not use is said so."""
    entry = next((fact for fact in used if str(fact.get("memory_id")) == str(item.get("memory_id"))), None)
    if entry is None:
        provenance = item.get("provenance") or {}
        return (
            f"<li>Your saved fact: <strong>{_e(item.get('text'))}</strong> <span class='muted'>(version {_e(item.get('version'))})</span><br>"
            f"<span class='muted'>This answer did not use this fact.</span><br><span class='muted'>Why: {_why(provenance)}</span></li>"
        )
    return _used_version_row(item, entry, answer)


def saved_facts_for_answer(link: Any, task_id: str, answer: str, used: list[dict[str, Any]]) -> str:
    """PRD-P05: the panel beside an ordinary answer. Its rows are the current matches of the question; whether the answer was given a fact, and which
    version, comes only from the answer's used context, never from the words of the answer alone."""
    post = getattr(link, "post", None)
    found = post(SEARCH, {"query": "", "current_only": True, "context_preview": True, "task_id": task_id}) if post is not None else None
    items = (found or {}).get("items") or []
    if not items:
        return ""
    rows = "".join(_used_facts_row(_with_history(post, item), answer, used) for item in items[:FACTS_SHOWN])
    hidden = len(items) - FACTS_SHOWN
    more = ""
    if hidden > 0:
        least = "At least " if (found or {}).get("truncated") else ""
        more = f"<p>{least}{hidden} more saved facts match and are not shown beside this answer. Search them on the Memory page.</p>"
    return (
        "<aside class='card'><p><strong>Your saved facts about this</strong></p>"
        "<p class='muted'>These facts match your question. Which of them the answer was given, and which version, is stated for each.</p>"
        f"<ul>{rows}</ul>{more}<p><a href='/memory'>Review or correct</a></p></aside>"
    )
