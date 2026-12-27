"""The owner's review (Stage 6): the orchestrator run on a real, fixed workflow with specialist agents that are plain code, not models.

One task per area (calendar, finance, health), run together, then one task that puts the sections in order. The plan is fixed here, so a model never proposes it; every task's authority comes from the sealed
registry; Finance and Health run only under their own grant (the callables behind them check it and answer `denied` otherwise). Every figure is the one the Core already computed by code; nothing is
rewritten, rounded or estimated here. An area that is off, empty or not offered is reported as such, and the review is `partially_completed` only if a task actually failed.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from .errors import CoreError
from .finance_calc import MONEY_DOMAIN
from .health_calc import HEALTH_DOMAIN
from .orchestrator import AgentSpec, ExecutionTerms, Registry, RunOptions, TaskContext, TaskContract, run, workflow_checks

CALENDAR = "calendar"
HIGHLIGHTS = "highlights"
AREAS = (CALENDAR, MONEY_DOMAIN, HEALTH_DOMAIN, HIGHLIGHTS)
_AREA_SOURCES = frozenset({MONEY_DOMAIN, HEALTH_DOMAIN})
_REVIEW_BUDGET = 20


def _registry() -> Registry:
    registry = Registry()
    registry.register(AgentSpec("calendar_agent", "1", frozenset({"check_calendar"}), frozenset(), frozenset(), "medium"))
    registry.register(AgentSpec("finance_agent", "1", frozenset({"summarise_finance"}), frozenset({MONEY_DOMAIN}), frozenset(), "restricted"))
    registry.register(AgentSpec("health_agent", "1", frozenset({"summarise_health"}), frozenset({HEALTH_DOMAIN}), frozenset(), "restricted"))
    registry.register(
        AgentSpec("highlights_agent", "1", frozenset({"summarise_sources"}), frozenset(), frozenset(), "high")
    )  # model-backed: it only STARTS a task; the answer is the verified, cited one from the normal pipeline
    registry.register(AgentSpec("review_writer", "1", frozenset({"compose"}), _AREA_SOURCES, frozenset(), "restricted"))
    registry.seal()
    return registry


def _plan(owner: str, deadline: datetime) -> list[TaskContract]:
    section = ExecutionTerms(owner, deadline, 0, "review_section", "current_scope")
    return [
        TaskContract(CALENDAR, "check_calendar", "calendar_agent", "Find overlapping events", sensitivity="medium", seconds=8, terms=section),
        TaskContract(
            MONEY_DOMAIN,
            "summarise_finance",
            "finance_agent",
            "Summarise spending",
            sources=frozenset({MONEY_DOMAIN}),
            sensitivity="restricted",
            seconds=8,
            terms=section,
        ),
        TaskContract(
            HEALTH_DOMAIN,
            "summarise_health",
            "health_agent",
            "Summarise readings",
            sources=frozenset({HEALTH_DOMAIN}),
            sensitivity="restricted",
            seconds=8,
            terms=section,
        ),
        TaskContract(
            HIGHLIGHTS,
            "summarise_sources",
            "highlights_agent",
            "Start a verified summary of the owner's sources",
            sensitivity="high",
            seconds=8,
            terms=ExecutionTerms(owner, deadline, 0, "review_section", "task_receipt"),
        ),
        TaskContract(
            "compose",
            "compose",
            "review_writer",
            "Order the sections",
            sources=_AREA_SOURCES,
            sensitivity="restricted",
            depends_on=AREAS,
            seconds=4,
            terms=ExecutionTerms(owner, deadline, 0, "section_count", "dependency_receipts"),
        ),
    ]


def _offered(call: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return call()
    except CoreError as error:
        if error.code == "not_found":
            return {"state": "unavailable"}  # this Core has no such source
        raise


def _calendar(attention: Callable[[], dict[str, Any]] | None) -> dict[str, Any]:
    if attention is None:
        return {"area": CALENDAR, "state": "unavailable", "summary": "Your own calendar is not available here."}
    items = [i for i in attention().get("items", []) if i.get("kind") != "storage_pressure"]  # the disk is not a calendar matter: it has its own storage view
    if not items:
        return {"area": CALENDAR, "state": "ready", "summary": "No events overlap."}
    word = "event pair overlaps" if len(items) == 1 else "event pairs overlap"
    return {"area": CALENDAR, "state": "ready", "summary": f"{len(items)} {word}: " + "; ".join(str(i["title"]) for i in items[:3]) + "."}


def _finance(summary: dict[str, Any]) -> dict[str, Any]:
    state = summary["state"]
    if state == "failed":
        return {"area": MONEY_DOMAIN, "state": "unavailable", "summary": "Atlas could not reconcile the finance records. No spending total is shown."}
    if state != "ready":
        return {"area": MONEY_DOMAIN, "state": state, "summary": _NOT_READY[state]}
    latest = summary["latest"]
    wording = f"Recorded spending: {latest['total']} {summary['currency']} in {latest['month']}."
    if summary.get("other_currencies") or summary.get("more_currencies"):
        wording += " Other currencies are shown separately in Finance."
    return {"area": MONEY_DOMAIN, "state": "ready", "summary": wording}


def _health(summary: dict[str, Any]) -> dict[str, Any]:
    state = summary["state"]
    if state != "ready":
        return {"area": HEALTH_DOMAIN, "state": state, "summary": _NOT_READY[state]}
    count = len(summary["measures"])
    return {
        "area": HEALTH_DOMAIN,
        "state": "ready",
        "summary": f"{summary['reading_count']} readings across {count} {'measure' if count == 1 else 'measures'}, summarised by code.",
    }


_NOT_READY = {
    "denied": "This area is off. Turn it on in Settings to include it.",
    "empty": "Nothing has been added here yet.",
    "unavailable": "This area is not available here.",
}


def _highlights(started: dict[str, Any]) -> dict[str, Any]:
    state = started["state"]
    if state != "ready":
        return {"area": HIGHLIGHTS, "state": state, "summary": _NOT_READY.get(state, _NOT_READY["unavailable"])}
    return {
        "area": HIGHLIGHTS,
        "state": "ready",
        "summary": "A summary of your enabled sources is being written. It is checked against its sources, and every claim is cited.",
        "task_id": started["task_id"],
    }


def run_review(
    finance: Callable[[], dict[str, Any]],
    health: Callable[[], dict[str, Any]],
    attention: Callable[[], dict[str, Any]] | None,
    highlights: Callable[[], dict[str, Any]] | None = None,
    *,
    owner: str = "local-owner",
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    still_owner: Callable[[], bool] = lambda: True,
) -> dict[str, Any]:
    """Run the review and return its honest outcome: the workflow status, each task's own state, and the sections."""
    executors = {
        "calendar_agent": lambda _c: _calendar(attention),
        "finance_agent": lambda _c: _finance(_offered(finance)),
        "health_agent": lambda _c: _health(_offered(health)),
        "highlights_agent": lambda _c: _highlights(highlights() if highlights else {"state": "unavailable"}),
        "review_writer": _compose,
    }
    plan = _plan(owner, clock() + timedelta(seconds=_REVIEW_BUDGET))
    report = run(
        plan,
        _registry(),
        executors,
        RunOptions(
            total_seconds=_REVIEW_BUDGET,
            clock=clock,
            cancelled=lambda: not still_owner(),
            require_terms=True,
            output_check=_review_output,
        ),
    )
    return {
        "status": report.status,
        "tasks": [{"task": name, "state": result.state} for name, result in report.tasks.items()],
        "sections": [report.tasks[area].output for area in AREAS if report.tasks[area].state == "completed"],
        "computed_by_code": True,
        "specialist_checks": workflow_checks([report.tasks[area] for area in AREAS]),
    }


def _compose(ctx: TaskContext) -> int:
    return len(ctx.inputs)


def _review_section_ok(contract: TaskContract, data: Any) -> bool:
    if not isinstance(data, dict) or data.get("area") != contract.task_id or data.get("state") not in {"ready", "denied", "empty", "unavailable"}:
        return False
    needs_receipt = contract.task_id == HIGHLIGHTS and data["state"] == "ready"
    fields = {"area", "state", "summary"} | ({"task_id"} if needs_receipt else set())
    return (
        set(data) == fields
        and isinstance(data["summary"], str)
        and bool(data["summary"].strip())
        and (not needs_receipt or (isinstance(data["task_id"], str) and bool(data["task_id"])))
    )


def _review_output(contract: TaskContract, data: Any) -> bool:
    terms = contract.terms
    if terms is None:
        return False
    if terms.expected_output == "section_count":
        return terms.evidence == "dependency_receipts" and type(data) is int and data == len(AREAS)
    if terms.expected_output != "review_section" or terms.evidence != ("task_receipt" if contract.task_id == HIGHLIGHTS else "current_scope"):
        return False
    return _review_section_ok(contract, data)
