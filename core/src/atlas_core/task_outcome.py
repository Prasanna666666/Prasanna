"""UC-016: one owner-facing outcome for a finished task, with the next concrete step.

Outcomes are exactly the five in the use-case register: completed, partial, blocked, unavailable, failed. The mapping reads the task's
stored state (tasks.py TERMINAL) and its terminal reason. Nothing here changes a task. The API does not expose this yet: that field is a
frozen-contract decision, recorded in docs/REQUIREMENTS.md.
"""

from __future__ import annotations

OUTCOMES = ("completed", "partial", "blocked", "unavailable", "failed")

_STATE = {
    "completed": "completed",
    "partially_completed": "partial",
    "failed": "failed",
    "cancelled": "failed",
    "expired": "failed",
}
_REASON = {
    "denied": "blocked",
    "source_denied": "blocked",
    "not_permitted": "blocked",
    "model_unavailable": "unavailable",
    "not_configured": "unavailable",
    "network_off": "unavailable",
}
NEXT_STEPS = ("none", "read_remaining_sources", "regrant_source", "retry_later", "retry_or_report")
_NEXT = {  # closed codes, not sentences: the contract forbids new free-text fields; the client words them
    "completed": "none",
    "partial": "read_remaining_sources",
    "blocked": "regrant_source",
    "unavailable": "retry_later",
    "failed": "retry_or_report",
}


WAITING = "waiting_for_owner"
# UC-030: the one essential question a run may ask before anything is read or planned. Fixed code text: it holds no owner or source data.
ESSENTIAL_QUESTION = "One question before I start: what result do you want from this request?"


def outcome_of(state: str, reason: str | None = None) -> dict[str, str]:
    """The owner-facing outcome and the next concrete step for a terminal task."""
    if state not in _STATE:
        raise ValueError("not_a_terminal_state")
    outcome = _STATE[state]
    if outcome != "completed" and reason in _REASON:
        outcome = _REASON[reason]
    return {"outcome": outcome, "next_step": _NEXT[outcome]}


def task_record_fields(record: dict[str, object], version: str) -> dict[str, object]:
    """The TaskRecord to serve: under 1.1 a finished task also carries its outcome and closed next-step code, and a waiting run its fixed
    question. 1.0 has no waiting state, so it sees such a run as queued."""
    if record.get("state") == WAITING:
        return {**record, "question": ESSENTIAL_QUESTION} if version == "1.1" else {**record, "state": "queued"}
    if version != "1.1" or record.get("state") not in _STATE:
        return record
    reason = record.get("terminal_reason")
    return {**record, **outcome_of(str(record["state"]), reason if isinstance(reason, str) else None)}


# The owner-facing sentence for each closed next-step code (UC-016). Clients show these; the API sends only the code.
NEXT_STEP_TEXT = {
    "none": "No action needed.",
    "read_remaining_sources": "Some sources were not read. Check the sources listed as not read, then ask again for the rest.",
    "regrant_source": "Atlas needs access to a source it could not use. Grant that source again, or ask a question that does not use it.",
    "retry_later": "The local model or a source was unavailable. Try again later; nothing was lost.",
    "retry_or_report": "The task did not finish. Ask again, and report it if it fails again so the cause can be checked.",
}
