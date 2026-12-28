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


def thinkers(plan: Any, passages: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """The (source, role) of each specialist that works out its own part before the answer is written: the sources the planner chose for this question
    that gave something to read. None when the planner did not ask for a team, or fewer than two sources gave anything: the writer alone is quicker and as good."""
    if not isinstance(plan, dict) or not plan.get("team"):
        return []
    chosen = plan.get("named") or []
    held = {item["evidence"]["source_type"] for item in passages}
    sources = [source for source in chosen if source in held][:_MAX_WORKERS]
    return [(source, _role(source)) for source in sources] if len(sources) > 1 else []


def _contracts(owner: str, scope: frozenset[str], deadline: datetime, seconds: float) -> tuple[Registry, list[TaskContract]]:
    """One access check and one read per source, then the coordinator. Each read waits only for its own source's access check."""
    registry = Registry()
    registry.register(AgentSpec("coordinator", "1", frozenset({"collect"}), scope, frozenset(), "restricted"))
    terms = ExecutionTerms(owner, deadline, 0, "source-bound evidence", "current permitted source and exact citation")
    steps = []
    for source in sorted(scope):
        role = _role(source) + "_" + source
        registry.register(AgentSpec(role, "1", frozenset({"read"}), frozenset({source}), frozenset(), "restricted"))
        registry.register(AgentSpec("access_" + source, "1", frozenset({"check"}), frozenset({source}), frozenset(), "restricted"))
        steps.append(
            TaskContract(
                "access-" + source,
                "check",
                "access_" + source,
                "Check this source is still permitted before it is read",
                sources=frozenset({source}),
                sensitivity="restricted",
                parent="coordinator",
                seconds=seconds,
                terms=terms,
            )
        )
        steps.append(
            TaskContract(
                source,
                "read",
                role,
                "Find evidence for the owner's question",
                sources=frozenset({source}),
                sensitivity="restricted",
                parent="coordinator",
                depends_on=("access-" + source,),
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
            collects_settled=True,  # a source that failed is reported; the rest are still collected
        ),
    ]
    return registry, plan


def _collect(context: TaskContext) -> Retrieved:
    results = [context.inputs[name] for name in sorted(context.inputs) if isinstance(context.inputs[name], Retrieved)]
    return Retrieved(
        [item for result in results for item in result.passages],
        sum(result.excluded_sensitive for result in results),
        tuple(name for result in results for name in result.searched_types),
        tuple(name for result in results for name in result.capped_types),  # a source that hit its result limit stays reported as limited
    )


def _valid_output(contract: TaskContract, value: Any) -> bool:
    if contract.task_type == "check":
        return isinstance(value, bool)  # an access check answers yes or no
    if not isinstance(value, Retrieved) or value.excluded_sensitive < 0:
        return False
    if contract.task_type == "collect":  # a partial collection names only the sources it actually searched
        if not set(value.searched_types) <= contract.sources:
            return False
    elif set(value.searched_types) != contract.sources:  # a read must have searched exactly its own source
        return False
    return all(isinstance(item, dict) and item.get("evidence", {}).get("source_type") in contract.sources for item in value.passages)


def planned_receipt(scope: frozenset[str]) -> list[dict[str, Any]]:
    """Build the receipt rows for a scope, with each source queued and not yet checked."""
    return [{"source_type": name, "role": _role(name), "state": "queued", "checked": False} for name in sorted(scope)]


def collect(
    owner: str,
    scope: frozenset[str],
    deadline: datetime,
    clock: Callable[[], datetime],
    stopped: Callable[[], bool],
    read: Callable[[str], Retrieved],
    check: Callable[[str], bool] | None = None,
) -> tuple[Retrieved | None, list[dict[str, Any]]]:
    """Collect results from each source in the scope before the deadline, stopping early if asked."""
    seconds = (deadline - clock()).total_seconds()
    if not scope or len(scope) > MAX_SOURCES or seconds <= 0 or stopped():
        return None, []
    registry, plan = _contracts(owner, scope, deadline, seconds)

    def access(ctx: TaskContext) -> bool:
        source = ctx.contract.task_id[len("access-") :]
        return check is None or check(source)

    def read_checked(ctx: TaskContext) -> Retrieved | None:
        source = ctx.contract.task_id
        if ctx.inputs.get("access-" + source) is not True:
            return None  # no longer permitted: nothing is read, and the output check fails this source alone
        return read(source)

    executors: dict[str, Callable[[TaskContext], Any]] = {"coordinator": _collect}
    executors.update({spec.role: access for spec in plan if spec.task_type == "check"})
    executors.update({spec.role: read_checked for spec in plan if spec.task_type == "read"})
    report = run(
        plan,
        registry,
        executors,
        RunOptions(cancelled=stopped, clock=clock, total_seconds=seconds, require_terms=True, output_check=_valid_output, workers=_MAX_WORKERS),
    )
    rows = [
        {"source_type": name, "role": _role(name), "state": report.tasks[name].state, "checked": report.tasks[name].output_checked} for name in sorted(scope)
    ]
    collected = report.tasks["coordinator"]
    result = collected.output if collected.state == "completed" else None
    if result is not None and not result.searched_types:
        result = None  # every source failed: that is a failure to report, not an empty search
    return result, rows
