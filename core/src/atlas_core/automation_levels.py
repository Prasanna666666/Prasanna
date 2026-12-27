"""Automation levels (PRD §4.6, PRD-4-13): what Atlas may do on the owner's behalf at each level, enforced before the Action Gateway.

  observe                look only: a step whose declared effects are all `read` runs; anything else is refused (`level_observe_only`)
  prepare                nothing runs: the exact step and its approval category are returned for the owner to see (`prepared`)
  execute_reversible     read and reversible local work run, audited by the gateway and undoable; a consequential step is refused
  execute_consequential  any registered step may be asked for; a step on the PRD 4.4 list still runs only with the owner's approval
  delegate               a bounded, cancellable run of several steps (`delegate`): a step limit and a deadline, checked before each
                         step; a cancel, a deadline or a failure stops it, and the report lists what completed, what was taken back
                         and what could not be

The level only narrows: it never grants an approval or widens what the gateway allows. Every step still goes through the gateway,
so audit, idempotency, approval binding and undo are the gateway's own."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .actions import ActionGateway, Outcome, WorkflowReport, run_workflow

LEVELS = ("observe", "prepare", "execute_reversible", "execute_consequential", "delegate")
_REVERSIBLE = frozenset({"read", "local_reversible"})
MAX_DELEGATED_STEPS = 20


def _spec(gateway: ActionGateway, name: str):
    return next((s for s in gateway.specs() if s.name == name), None)


def act(
    gateway: ActionGateway,
    level: str,
    name: str,
    payload: dict[str, Any],
    *,
    idempotency_key: str,
    approval_id: str | None = None,
) -> Outcome:
    """One step at the given level, as the owner's own request."""
    if level not in LEVELS or level == "delegate":
        return Outcome("refused", "unknown_level")
    spec = _spec(gateway, name)
    if spec is None:
        return Outcome("refused", "unknown_action")
    if level == "prepare":
        return Outcome("prepared", "not_run", exact_payload=dict(payload), category=spec.category)
    if level == "observe" and spec.effects != frozenset({"read"}):
        return Outcome("refused", "level_observe_only")
    if level == "execute_reversible" and not spec.effects <= _REVERSIBLE:
        return Outcome("refused", "level_reversible_only")
    return gateway.propose(name, payload, origin="owner_request", idempotency_key=idempotency_key, approval_id=approval_id)


@dataclass(frozen=True)
class DelegationReport:
    """Summary of a delegated workflow run: its status and the steps completed and refused."""

    status: str  # completed | needs_approval | cancelled | failed_rolled_back | failed_partial | refused
    completed: list[str]
    compensated: list[str]
    stuck: list[str]
    uncertain: list[str]
    detail: str = ""
    not_run: int = 0  # steps that never ran


def delegate(  # noqa: PLR0913 - the bounds (deadline, clock, cancel, step limit) are each required by PRD §4.6
    gateway: ActionGateway,
    steps: list[tuple[str, dict[str, Any]]],
    *,
    key: str,
    deadline: datetime,
    clock: Callable[[], datetime],
    cancelled: Callable[[], bool] = lambda: False,
    max_steps: int = MAX_DELEGATED_STEPS,
    approvals: dict[int, str] | None = None,
) -> DelegationReport:
    """Run a bounded delegation. Before each step the cancel and the deadline are checked; a run past its deadline stops like a cancel."""
    if not steps or len(steps) > max_steps:
        return DelegationReport("refused", [], [], [], [], "too_many_steps" if steps else "no_steps", len(steps))
    if any(_spec(gateway, name) is None for name, _ in steps):
        return DelegationReport("refused", [], [], [], [], "unknown_action", len(steps))
    if clock() >= deadline:
        return DelegationReport("refused", [], [], [], [], "deadline_passed", len(steps))
    timed_out = [False]

    def stop() -> bool:
        if clock() >= deadline:
            timed_out[0] = True
        return timed_out[0] or cancelled()

    report: WorkflowReport = run_workflow(gateway, steps, key=key, cancelled=stop, approvals=approvals)
    detail = "deadline_passed" if timed_out[0] and report.status != "completed" else report.detail
    not_run = len(steps) - len(report.completed) if report.status != "completed" else 0
    return DelegationReport(report.status, list(report.completed), list(report.compensated), list(report.stuck), list(report.uncertain), detail, not_run)


__all__ = ["LEVELS", "MAX_DELEGATED_STEPS", "DelegationReport", "act", "delegate"]
