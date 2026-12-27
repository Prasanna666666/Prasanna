"""UC-012: the long-task progress component of Activity, over existing signed task reads.

Host integration: embed panel(link, selected_task, notice) on /actions; POST STOP_PATH under
the existing owner-session/CSRF checks calls stop(link, selected task), then redirects to
/actions?task=... with the returned notice. CoreLink.task accepts "receipt" through the same
validated signed GET used for "answer". Nothing here starts, resumes, duplicates or saves tasks.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime
from html import escape
from typing import Any, Protocol
from urllib.parse import urlencode

from atlas_task_recovery_web import recovery_summary

from atlas_core.task_outcome import NEXT_STEP_TEXT
from atlas_core.tasks import STEPS, TERMINAL, TRANSITIONS, progress

ACTIVITY_PATH = "/actions"
STOP_PATH = "/actions/task/stop"
PENDING_PATH = "/v1/conversations/search"
TASK_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")
DISPLAY_LIMIT = 6

STATE_NAMES = {
    "requested": "Received",
    "policy_checked": "Permissions checked",
    "queued": "Waiting to run",
    "running": "Running",
    "retrieved": "Retrieval checkpoint reached",
    "drafted": "Draft checkpoint reached",
    "verified": "Verification checkpoint reached",
    "completed": "Completed",
    "partially_completed": "Partially completed",
    "failed": "Failed",
    "cancelled": "Stopped",
    "expired": "Time limit reached",
}
CHECKPOINTS = {"policy_checked": "Permission check", "retrieved": "Retrieval", "drafted": "Draft", "verified": "Verification"}


class TaskReader(Protocol):
    """What the task activity page reads from the Core: a task part and posted writes."""

    def task(self, task_id: str, part: str) -> dict[str, Any] | None:
        """Fetch one part of a task from the Core, or return None."""
        ...

    def post(self, path: str, body: dict[str, Any]) -> dict[str, Any] | None:
        """Send a write to the Core and return its reply, or None."""
        ...


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _valid_task(value: object) -> bool:
    return isinstance(value, str) and TASK_ID.fullmatch(value) is not None


def _state(record: Mapping[str, Any]) -> str:
    value = record.get("state")
    return value if isinstance(value, str) and value in TRANSITIONS else ""


def _record(link: TaskReader, task_id: str) -> dict[str, Any] | None:
    if not _valid_task(task_id):
        return None
    record = link.task(task_id, "")
    if not isinstance(record, dict) or record.get("task_id") != task_id or not _state(record):
        return None
    return record


def _href(task_id: str, note: str = "") -> str:
    values = {"task": task_id}
    if note:
        values["notice"] = note
    return ACTIVITY_PATH + "?" + urlencode(values)


def _timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None and stamp.utcoffset() is not None else None


def _when(value: object) -> str:
    stamp = _timestamp(value)
    return _e(stamp.isoformat(sep=" ", timespec="seconds")) if stamp is not None else "not recorded"


def _checkpoints(record: Mapping[str, Any]) -> str:
    checkpoint = record.get("checkpoint_step")
    if checkpoint not in STEPS:
        return "<p>The Core did not report a usable checkpoint. Progress is unavailable.</p>"
    measured = progress(str(checkpoint))
    rows = []
    for name in STEPS[1:]:
        completed = name in measured["completed"]
        state = "Recorded complete" if completed else "Not recorded complete"
        rows.append(f"<li><strong>{_e(CHECKPOINTS[name])}</strong> · {state}</li>")
    return "<details><summary>Recorded checkpoints (not timed progress)</summary><ol>" + "".join(rows) + "</ol></details>"


def _stop_control(task_id: str, record: Mapping[str, Any]) -> str:
    if record.get("cancel_requested") is True:
        return "<p role='status'>Stop requested. Waiting for the Core to finish the current safe boundary.</p>"
    return (
        f"<form method='post' action='{STOP_PATH}'><input type='hidden' name='task' value='{_e(task_id)}'>"
        "<button type='submit'>Stop task</button></form><small>Stops at the next safe boundary; cannot undo already completed actions.</small>"
    )


def _active(task_id: str, record: Mapping[str, Any]) -> str:
    return (
        "<p>ETA unavailable: this task has not reported measured remaining work.</p>"
        f"<p><small>Time limit: {_when(record.get('deadline'))} (not an arrival estimate).</small></p>"
        + _stop_control(task_id, record)
        + f"<p><a href='{_e(_href(task_id))}'>Refresh status</a></p>"
    )


def _receipt(link: TaskReader, task_id: str, record: Mapping[str, Any]) -> str:
    receipt = link.task(task_id, "receipt")
    unavailable = "<p>Final receipt unavailable: the Core did not confirm the matching receipt.</p>"
    if not isinstance(receipt, dict) or receipt.get("task_id") != task_id or receipt.get("terminal_state") != _state(record):
        return unavailable
    if (
        not isinstance(record.get("idempotency_key"), str)
        or receipt.get("idempotency_key") != record.get("idempotency_key")
        or not isinstance(receipt.get("audit_ref"), str)
        or not receipt["audit_ref"]
    ):
        return unavailable
    started, finished = _timestamp(receipt.get("started_at")), _timestamp(receipt.get("finished_at"))
    if started is None or finished is None or finished < started:
        return unavailable
    return (
        f"<details open><summary>Final receipt</summary><dl><dt>Recorded start</dt><dd>{_when(receipt['started_at'])}</dd>"
        f"<dt>Finished</dt><dd>{_when(receipt['finished_at'])}</dd><dt>Outcome</dt><dd>{_e(STATE_NAMES[_state(record)])}</dd>"
        f"<dt>Receipt reference</dt><dd>{_e(receipt['audit_ref'])}</dd></dl></details>"
    )


def _finished(link: TaskReader, task_id: str, record: Mapping[str, Any]) -> str:
    state = _state(record)
    messages = {
        "completed": "The task ended as completed. Open the result to see what the Core can still serve.",
        "partially_completed": "Only part of the task completed. Do not treat the result as complete.",
        "cancelled": "The Core confirms this task stopped. Any already completed work may remain.",
        "expired": "The task reached its time limit. There is no claim of completion.",
        "failed": "The task failed. There is no claim of completion.",
    }
    message = messages[state]
    next_step = record.get("next_step")
    advice = NEXT_STEP_TEXT.get(next_step, "") if isinstance(next_step, str) else ""
    return (
        f"<p role='status'>{_e(message)}</p>"
        + (f"<p>{_e(advice)}</p>" if advice and state != "cancelled" else "")
        + _receipt(link, task_id, record)
        + f"<p><a href='/home?task={_e(task_id)}'>Open result or reason</a></p>"
    )


def _render_task(link: TaskReader, task_id: str, record: dict[str, Any] | None, title: str = "") -> str:
    title = title.strip() or "Selected task"
    if record is None:
        return f"<article class='card'><h3>{_e(title)}</h3><p role='alert'>Task status unavailable. Nothing is reported as done.</p></article>"
    state = _state(record)
    content = _finished(link, task_id, record) if state in TERMINAL else _active(task_id, record)
    return (
        f"<article class='card'><h3>{_e(title)}</h3><p role='status'><strong>{_e(STATE_NAMES[state])}</strong></p>"
        f"<p><small>Received: {_when(record.get('created_at'))}<br>Last recorded update: {_when(record.get('updated_at'))}</small></p>"
        + recovery_summary(record)
        + _checkpoints(record)
        + content
        + "</article>"
    )


def _pending(link: TaskReader) -> str:
    result = link.post(PENDING_PATH, {"query": "", "view": "pending"})
    if not isinstance(result, dict) or not isinstance(result.get("items"), list):
        return "<p role='alert'>The Core did not return pending tasks. Their state is unavailable.</p>"
    items = result["items"]
    selected = [
        (item["task_id"], str(item.get("question") or "")) for item in items[:DISPLAY_LIMIT] if isinstance(item, dict) and _valid_task(item.get("task_id"))
    ]
    if not items and result.get("more") is False:
        return "<p role='status'>No pending Core conversation tasks were returned.</p>"
    if not selected:
        return "<p role='alert'>The Core did not return usable task identities.</p>"
    cards = []
    unavailable = False
    for task, question in selected:
        record = _record(link, task)
        cards.append(_render_task(link, task, record, question))
        if record is None:
            unavailable = True
            break
    note = (
        f"<p>Showing {len(cards)} task {'record' if len(cards) == 1 else 'records'}; more are not shown here. Use Past chats to find them.</p>"
        if len(items) > len(cards) or result.get("more")
        else ""
    )
    if unavailable and len(cards) < len(selected):
        note += "<p role='alert'>Further task checks paused after an unavailable response. Refresh to see the remaining tasks.</p>"
    return note + "<div class='panels'>" + "".join(cards) + "</div>"


def panel(link: TaskReader | None, selected_task: str = "", notice: str = "") -> str:
    """Activity widget; reads current Core records, no persistent website copy or model."""
    head = "<section aria-label='Task progress'><h2>Conversation tasks</h2><p>The pending list covers conversation tasks only. Temporary conversations and other background jobs are not listed.</p>"
    alert = f"<p role='status'>{_e(notice)}</p>" if notice else ""
    if link is None:
        body = "<p role='alert'>The Core is not connected. Task status is unavailable.</p>"
    elif selected_task:
        body = f"<p><a href='{ACTIVITY_PATH}'>See pending tasks</a></p>" + _render_task(link, selected_task, _record(link, selected_task))
    else:
        body = f"<p><a href='{ACTIVITY_PATH}'>Refresh tasks</a> · <a href='/history'>Past chats</a></p>" + _pending(link)
    return head + alert + body + "</section>"


def stop(link: TaskReader | None, task_id: str) -> str:
    """Explicit owner stop: only a current, nonterminal, not-already-stopping task is sent to the existing signed cancel endpoint."""
    if link is None or not _valid_task(task_id):
        return "Stop not requested: the task or Core is unavailable."
    record = _record(link, task_id)
    if record is None:
        return "Stop not requested: the Core did not return that task."
    if _state(record) in TERMINAL:
        return "The task has already ended. No stop was sent."
    if record.get("cancel_requested") is True:
        return "Stop was already requested. Refresh for the confirmed outcome."
    return _stop_reply(link.post(f"/v1/tasks/{task_id}/cancel", {}), task_id)


def _stop_reply(reply: dict[str, Any] | None, task_id: str) -> str:
    if not isinstance(reply, dict) or reply.get("task_id") != task_id:
        return "The Core did not confirm a stop. Refresh the task before retrying."
    state = _state(reply)
    if state == "cancelled":
        return "The Core confirms the task stopped."
    if state in TERMINAL:
        return "The task ended before the stop completed. Check the final receipt."
    if state and reply.get("cancel_requested") is True:
        return "Stop requested. The Core will stop at the next safe boundary."
    return "The Core did not confirm a stop. Refresh the task before retrying."
