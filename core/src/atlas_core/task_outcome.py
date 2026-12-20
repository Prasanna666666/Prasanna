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
_NEXT = {
    "completed": "No action needed.",
    "partial": "Check the sources listed as not read, then ask again for the rest.",
    "blocked": "Re-grant the source Atlas needs, or ask a question that does not use it.",
    "unavailable": "Try again once the local model or the source is available; nothing was lost.",
    "failed": "Ask again. If it fails again, report the task so the cause can be checked.",
}


def outcome_of(state: str, reason: str | None = None) -> dict[str, str]:
    """The owner-facing outcome and the next concrete step for a terminal task."""
    if state not in _STATE:
        raise ValueError("not_a_terminal_state")
    outcome = _STATE[state]
    if outcome != "completed" and reason in _REASON:
        outcome = _REASON[reason]
    return {"outcome": outcome, "next_step": _NEXT[outcome]}
