"""UC-L11: explain durable recovery from the typed TaskRecord on the existing Activity card.

The Core's attempt is zero on the initial run and increments when interrupted work is
queued again. It counts recorded retries, not completed runs or proof of a machine restart.
Do not start or duplicate a task here; automatic recovery remains owned by the Core.
"""

from __future__ import annotations

from collections.abc import Mapping
from html import escape
from typing import Any

from atlas_core.tasks import INTERRUPTED, STEPS, TERMINAL, TRANSITIONS

CHECKPOINTS = {
    "none": "no recorded checkpoint",
    "policy_checked": "permission check",
    "retrieved": "retrieval",
    "drafted": "draft",
    "verified": "verification",
}


def _retry_counts(record: Mapping[str, Any]) -> tuple[int, int] | None:
    retries, budget = record.get("attempt"), record.get("budget")
    if type(retries) is not int or retries < 0 or not isinstance(budget, dict):
        return None
    maximum = budget.get("max_retries")
    if type(maximum) is not int or not retries <= maximum:
        return None
    return retries, maximum


def _recovery_state(record: Mapping[str, Any], retries: int, maximum: int) -> str:
    reported = record.get("state")
    state = reported if isinstance(reported, str) and reported in TRANSITIONS else ""
    if retries and state == "queued":
        return "Interrupted work was queued again under this same task, not a second request. It may still stop or expire."
    if retries and state in INTERRUPTED:
        return "The Core resumed this same task after interruption. Completed checkpoints stay recorded; there is no second request."
    if state == "failed" and record.get("terminal_reason") == "needs_attention":
        allowance = ", with its retry allowance used" if retries == maximum else ""
        return f"The task ended needing attention{allowance}. No automatic retry is pending."
    if state in TERMINAL and retries:
        return "The task has ended. The recorded retries do not imply that unfinished work completed."
    if state in TERMINAL:
        return "No automatic retry is pending for this ended task."
    return "No interrupted retry is recorded for this task." if state else "Current task state unavailable."


def recovery_summary(record: Mapping[str, Any]) -> str:
    """One compact factual line; no estimate, new work, action, result or fabricated recovery history."""
    counts = _retry_counts(record)
    if counts is None:
        return "<p><small>Retry information unavailable.</small></p>"
    retries, maximum = counts
    checkpoint = record.get("checkpoint_step")
    known = isinstance(checkpoint, str) and checkpoint in STEPS
    last = CHECKPOINTS[str(checkpoint)] if known else "not reported"
    message = _recovery_state(record, retries, maximum)
    return f"<p class='task-recovery'><small>Retries recorded: {retries} of {maximum}. Last recorded checkpoint: {escape(last)}. {escape(message)}</small></p>"
