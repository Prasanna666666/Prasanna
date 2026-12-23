"""The home page's chat: a question goes to the Core as a task (POST /v1/tasks). The Core checks permissions, the specialists read the
owner's sources, and the local model writes a cited answer. While the task runs the page refreshes. If no model is installed the Core
answers with the matching passages instead, labelled as such. Everything shown is escaped."""

from __future__ import annotations

import html
import uuid
from typing import Any
from urllib.parse import quote

SOURCES = ["documents", "mail", "photos"]  # the Core grants only what the owner allowed; anything else is refused by the Core
TERMINAL = frozenset({"completed", "partially_completed", "failed", "cancelled", "expired"})
REFRESH_SECONDS = 3
QUESTION_LIMIT = 500
LIMITATION_TEXT = {
    "attachments_not_searched": "attachments were not searched",
    "source_type_not_searched": "a source type was not searched",
    "language_unmeasured": "the language could not be measured",
    "language_unsupported": "the language is not supported",
    "low_confidence": "low confidence",
    "figures_unproven": "some figures could not be checked",
    "dates_unproven": "some dates could not be checked",
    "context_truncated": "some sources were too long and were cut",
    "partial_work": "the search was only partly done",
    "answer_withheld": "the answer was withheld",
    "task_stopped_no_answer": "the task stopped before an answer",
    "sensitive_items_excluded": "some sensitive items were left out",
    "status_unproven": "the status could not be checked",
    "sources_disagree": "the sources state different figures",
}
VERIFY_TEXT = {"verified": "verified", "partially_verified": "partially verified", "unverified": "not verified", "failed": "verification failed"}


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def length_notice(question: str) -> str | None:
    """A question over the limit is refused with this notice; it is never cut short and sent (UC-013)."""
    count = len(question.strip())
    if count <= QUESTION_LIMIT:
        return None
    return f"Your question is {count} characters. The limit is {QUESTION_LIMIT}. Nothing was sent: shorten it and ask again."


def start(link: Any, question: str) -> str | None:
    """Submit the question as a task. Returns the task id, or None when the question is empty or too long, or the Core refused or did not answer."""
    text = question.strip()
    if not text or length_notice(text):
        return None
    body = {"objective": text, "source_scope": SOURCES, "budget": {"max_seconds": 120, "max_retries": 1}, "idempotency_key": uuid.uuid4().hex}
    reply = link.post("/v1/tasks", body) if link is not None else None
    return str(reply["task_id"]) if reply and reply.get("task_id") else None


def _citations(answer: dict[str, Any]) -> str:
    items = answer.get("citations") or []
    if not items:
        return ""
    rows = "".join(f"<li>{_e(item.get('quote') or '')}</li>" for item in items if isinstance(item, dict))
    return f"<h2>Sources</h2><ol class='citations'>{rows}</ol>"


def _limits(items: list[str]) -> str:
    return f"<h2>Limits</h2><ul class='limits'>{''.join(f'<li>{item}</li>' for item in items)}</ul>" if items else ""


def _missing(answer: dict[str, Any]) -> str:
    """What the answer could not use: sources not searched, withheld, or started with no result recorded, and the checks that failed."""
    items = []
    for key, text in (("not_searched", "not searched"), ("withheld_sources", "withheld"), ("search_attempted_sources", "search started, no result recorded")):
        for item in answer.get(key) or []:
            if isinstance(item, dict):
                items.append(f"{_e(item.get('source_type'))}: {text} ({_e(item.get('reason_code'))})")
    status = VERIFY_TEXT.get((answer.get("verification") or {}).get("status"))
    if status:
        items.insert(0, f"Checking: {_e(status)}")
    items.extend(_e(LIMITATION_TEXT.get(code, str(code).replace("_", " "))) for code in answer.get("limitations") or [])
    return _limits(items)


def _coverage(found: dict[str, Any]) -> str:
    """Sources that were not fully read, so an incomplete search is never presented as complete."""
    items = []
    for entry in found.get("coverage") or []:
        if isinstance(entry, dict) and not entry.get("complete"):
            searched = entry.get("searched") or 0
            text = "not searched" if not searched else "not finished"
            items.append(f"{_e(entry.get('source_type'))}: {text} ({_e(searched)} of {_e(entry.get('total'))} checked)")
    return _limits(items)


def _found(found: dict[str, Any]) -> str:
    rows = "".join(
        f"<li><span class='pill'>{_e(hit.get('source_type'))}</span> <strong>{_e(hit.get('title'))}</strong><p>{_e(hit.get('excerpt'))}</p></li>"
        for hit in found.get("results", [])
    )
    note = "No model is installed, so no answer was written. These are the matching passages from your sources."
    return f"<p role='status'>{_e(note)}</p><ul class='results'>{rows}</ul>{_coverage(found)}"


def block(link: Any, task_id: str, *, page: str) -> str:
    """The chat block for one task: a refresh while it runs, then the answer, the found passages, or the reason it ended."""
    record = link.task(task_id, "") if link is not None else None
    if record is None:
        return "<p role='alert'>The Core did not answer.</p>"
    if record.get("state") not in TERMINAL:
        return (
            f"<meta http-equiv='refresh' content='{REFRESH_SECONDS};url={quote(page, safe='/?=&')}'>"
            "<p role='status'>Thinking. This page refreshes until the answer is ready.</p>"
        )
    answer = link.task(task_id, "answer")
    if answer and answer.get("answer"):
        return f"<div class='answer'><p>{_e(answer['answer'])}</p>{_citations(answer)}{_missing(answer)}</div>"
    found = link.task(task_id, "found")
    if found and found.get("state") in ("results", "partial"):
        return _found(found)
    if found and found.get("state") in ("no_results", "partial_no_results"):
        return f"<p role='status'>No matches in your sources.</p>{_coverage(found)}"
    return f"<p role='alert'>The question ended as {_e(record.get('state'))}: {_e(record.get('terminal_reason') or 'no answer')}.</p>"
