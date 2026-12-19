"""Owner-selected help from bounded specialists. They can read one current local source and cannot perform actions."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from .gate import Retrieved
from .orchestrator import MAX_TASKS, AgentSpec, ExecutionTerms, Registry, RunOptions, TaskContext, TaskContract, run
from .rules import load_rules

MAX_SOURCES = MAX_TASKS - 1
_MAX_WORKERS = 4


def _role(source: str) -> str:
    return str(load_rules().raw.get("specialist_roles", {}).get(source, "knowledge"))


def _contracts(owner: str, scope: frozenset[str], deadline: datetime, seconds: float) -> tuple[Registry, list[TaskContract]]:
    registry = Registry()
    registry.register(AgentSpec("coordinator", "1", frozenset({"collect"}), scope, frozenset(), "restricted"))
    terms = ExecutionTerms(owner, deadline, 0, "source-bound evidence", "current permitted source and exact citation")
    steps = []
    for source in sorted(scope):
        role = _role(source) + "_" + source
        registry.register(AgentSpec(role, "1", frozenset({"read"}), frozenset({source}), frozenset(), "restricted"))
        steps.append(
            TaskContract(
                source,
                "read",
                role,
                "Find evidence for the owner's question",
                sources=frozenset({source}),
                sensitivity="restricted",
                parent="coordinator",
                seconds=seconds,
                terms=terms,
            )
        )
    registry.seal()
    plan = [
        *steps,
        TaskContract(
            "coordinator",
            "collect",
            "coordinator",
            "Collect only checked local evidence",
            sources=scope,
            sensitivity="restricted",
            depends_on=tuple(sorted(scope)),
            seconds=seconds,
            terms=terms,
        ),
    ]
    return registry, plan


def _collect(context: TaskContext) -> Retrieved:
    results = [context.inputs[name] for name in sorted(context.inputs)]
    return Retrieved(
        [item for result in results for item in result.passages],
        sum(result.excluded_sensitive for result in results),
        tuple(name for result in results for name in result.searched_types),
    )


def _valid_output(contract: TaskContract, value: Any) -> bool:
    if not isinstance(value, Retrieved) or set(value.searched_types) != contract.sources or value.excluded_sensitive < 0:
        return False
    return all(isinstance(item, dict) and item.get("evidence", {}).get("source_type") in contract.sources for item in value.passages)


def planned_receipt(scope: frozenset[str]) -> list[dict[str, Any]]:
    return [{"source_type": name, "role": _role(name), "state": "queued", "checked": False} for name in sorted(scope)]


def collect(
    owner: str,
    scope: frozenset[str],
    deadline: datetime,
    clock: Callable[[], datetime],
    stopped: Callable[[], bool],
    read: Callable[[str], Retrieved],
) -> tuple[Retrieved | None, list[dict[str, Any]]]:
    seconds = (deadline - clock()).total_seconds()
    if not scope or len(scope) > MAX_SOURCES or seconds <= 0 or stopped():
        return None, []
    registry, plan = _contracts(owner, scope, deadline, seconds)
    executors = {spec.role: (lambda ctx: read(ctx.contract.task_id)) for spec in plan if spec.task_type == "read"}
    report = run(
        plan,
        registry,
        {**executors, "coordinator": _collect},
        RunOptions(cancelled=stopped, clock=clock, total_seconds=seconds, require_terms=True, output_check=_valid_output, workers=_MAX_WORKERS),
    )
    rows = [
        {"source_type": name, "role": _role(name), "state": report.tasks[name].state, "checked": report.tasks[name].output_checked} for name in sorted(scope)
    ]
    result = report.tasks["coordinator"].output if report.status == "completed" else None
    return result, rows
