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


def _e(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def start(link: Any, question: str) -> str | None:
    """Submit the question as a task. Returns the task id, or None when the Core refused or did not answer."""
    text = question.strip()[:QUESTION_LIMIT]
    if not text:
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


def _found(found: dict[str, Any]) -> str:
    rows = "".join(
        f"<li><span class='pill'>{_e(hit.get('source_type'))}</span> <strong>{_e(hit.get('title'))}</strong><p>{_e(hit.get('excerpt'))}</p></li>"
        for hit in found.get("results", [])
    )
    note = "No model is installed, so no answer was written. These are the matching passages from your sources."
    return f"<p role='status'>{_e(note)}</p><ul class='results'>{rows}</ul>"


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
        return f"<div class='answer'><p>{_e(answer['answer'])}</p>{_citations(answer)}</div>"
    found = link.task(task_id, "found")
    if found and found.get("state") in ("results", "partial"):
        return _found(found)
    return f"<p role='alert'>The question ended as {_e(record.get('state'))}: {_e(record.get('terminal_reason') or 'no answer')}.</p>"
