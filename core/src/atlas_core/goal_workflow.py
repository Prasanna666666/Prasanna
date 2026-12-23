"""A reviewed read-only goal plan over selected local sources, followed by explicit owner-controlled save."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .answer import find_conflicts, record_references
from .evidence import CitationError, StoredSource, resolve_stored
from .orchestrator import AgentSpec, ExecutionTerms, Executor, Registry, RunOptions, RunReport, TaskContext, TaskContract, run, workflow_checks

_REVIEWED_LINE_LIMIT = 8


def reviewed_line_refs(source: StoredSource, max_chars: int) -> tuple[list[dict[str, Any]], bool]:
    """Only whole exact lines can participate in comparisons; omitted lines mark partial coverage."""
    refs: list[dict[str, Any]] = []
    position = 0
    partial = False
    for line in source.text.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        if content.strip():
            if len(content) > max_chars or len(refs) >= _REVIEWED_LINE_LIMIT:
                partial = True
            else:
                refs.append(
                    {
                        "source_id": source.source_id,
                        "source_type": source.source_type,
                        "version_sha256": source.version_sha256,
                        "locator": {"kind": "span_only"},
                        "span": {"start": position, "end": position + len(content)},
                    }
                )
        position += len(line)
    return refs, partial


PLAN_STEPS = {
    "travel": [
        "Confirm dates and route constraints",
        "Review lodging, local travel and entry rules separately",
        "Save options with their source and deadlines",
        "Review any booking separately before approving",
    ],
    "project": [
        "Write the deliverable and definition of done",
        "List prerequisites, blockers, and decisions",
        "Choose the first reversible step",
        "Record a deadline and review point",
    ],
    "ownership": [
        "Check the exact model or item and condition",
        "Compare total cost, repair, returns, and resale",
        "Review any purchase quote separately before approving",
    ],
    "general": [
        "Decide what the result needs to include",
        "Check which constraints and prerequisites are confirmed",
        "Choose the first reversible step",
        "Review missing information before an external decision",
    ],
}
_SOURCE_CAP = 5
_EXCERPT_BOUND = 2_000
_CASES = {
    "travel": {"trip", "flight", "holiday", "hotel", "travel"},
    "project": {"deadline", "project", "deliverable", "application", "job"},
    "ownership": {"buy", "repair", "sell", "replace", "purchase"},
}


def category(goal: str) -> str:
    tokens = set("".join(char.lower() if char.isalnum() else " " for char in goal).split())
    scores = {name: len(tokens & words) for name, words in _CASES.items()}
    highest = max(scores.values(), default=0)
    matches = [name for name, score in scores.items() if score == highest and score > 0]
    return matches[0] if len(matches) == 1 else "general"


def _source_search(ctx: TaskContext, lookup: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
    (source,) = tuple(ctx.contract.sources)
    evidence = lookup(source)
    return {"state": evidence["state"], "visible_count": len(evidence["results"]), "refs": evidence.get("goal_refs", [])}


def _goal_output(contract: TaskContract, data: Any, source_check: Callable[[dict[str, Any]], bool] | None) -> bool:
    terms = contract.terms
    if terms is None:
        return False
    if terms.expected_output == "checklist":
        return terms.evidence == "fixed_template" and isinstance(data, list) and any(data == steps for steps in PLAN_STEPS.values())
    if (
        terms.expected_output != "source_results"
        or terms.evidence != "current_refs"
        or not isinstance(data, dict)
        or set(data) != {"state", "visible_count", "refs"}
    ):
        return False
    refs, count = data["refs"], data["visible_count"]
    if (
        data["state"] not in {"results", "no_results", "partial", "partial_no_results", "denied"}
        or not isinstance(refs, list)
        or type(count) is not int
        or count < 0
    ):
        return False
    if any(not isinstance(ref, dict) or ref.get("source_type") not in contract.sources or not isinstance(ref.get("source_id"), str) for ref in refs):
        return False
    return source_check is None or (len({ref["source_id"] for ref in refs}) == count and all(source_check(ref) for ref in refs))


def _compare_sources(ctx: TaskContext, resolve: Callable[[dict[str, Any]], StoredSource | None]) -> dict[str, Any]:
    """The verifier reads only exact checked references from its declared dependencies."""
    refs, incomplete = _comparison_inputs(ctx)
    return _comparison(refs, resolve, incomplete=incomplete)


def _comparison_inputs(ctx: TaskContext) -> tuple[list[dict[str, Any]], bool]:
    inputs = [ctx.inputs[name] for name in ctx.contract.depends_on]
    refs = [ref for data in inputs for ref in data["refs"]]
    return refs, any(data["state"] not in {"results", "no_results"} for data in inputs)


def _comparison(
    refs: list[dict[str, Any]],
    resolve: Callable[[dict[str, Any]], StoredSource | None],
    *,
    incomplete: bool,
) -> dict[str, Any]:
    if any(resolve(ref) is None for ref in refs):
        return {"comparison_state": "unavailable", "conflicts": [], "refs": refs, "incomplete": incomplete}
    sufficient = len({ref["source_type"] for ref in refs}) >= _MULTI
    conflicts, clipped = compare_findings(refs, resolve) if sufficient else ([], False)
    state = "partial" if incomplete or clipped else "checked" if sufficient else "not_enough_evidence"
    return {"comparison_state": state, "conflicts": conflicts, "refs": refs, "incomplete": incomplete or clipped}


def _comparison_verified(context: TaskContext, data: Any, resolve: Callable[[dict[str, Any]], StoredSource | None]) -> bool:
    refs, incomplete = _comparison_inputs(context)
    if any(not isinstance(ref, dict) or ref.get("source_type") not in context.contract.sources for ref in refs):
        return False
    expected = _comparison(refs, resolve, incomplete=incomplete)
    return expected["comparison_state"] != "unavailable" and data == expected


def prepare_goal(  # noqa: PLR0913 - explicit caller identity, clock and distinct scoped read/check ports
    goal: str,
    permitted: list[str],
    lookup: Callable[[str], dict[str, Any]],
    *,
    owner: str = "local-owner",
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    still_owner: Callable[[], bool] = lambda: True,
    source_check: Callable[[dict[str, Any]], bool] | None = None,
    read_evidence: Callable[[dict[str, Any]], StoredSource | None] | None = None,
) -> dict[str, Any]:
    """Run a least-authority specialist per selected source; plan text stays separate from result counts."""
    if len(permitted) > _SOURCE_CAP:
        raise ValueError("too_many_sources")
    kind = category(goal)
    registry = Registry()
    selected = frozenset(permitted)
    registry.register(AgentSpec("planner", "1", frozenset({"plan"}), selected, frozenset(), "high"))
    registry.register(AgentSpec("reader", "1", frozenset({"lookup"}), selected, frozenset(), "high"))
    verify = read_evidence is not None and len(selected) >= _MULTI
    if verify:
        registry.register(AgentSpec("research-verifier", "1", frozenset({"compare"}), selected, frozenset(), "high"))
    registry.seal()
    deadline = clock() + timedelta(seconds=12)
    plan = [
        TaskContract(
            "goal", "plan", "planner", goal, sources=selected, sensitivity="high", terms=ExecutionTerms(owner, deadline, 0, "checklist", "fixed_template")
        )
    ]
    for source in sorted(selected):
        plan.append(
            TaskContract(
                source,
                "lookup",
                "reader",
                "Find supporting records",
                sources=frozenset({source}),
                sensitivity="high",
                parent="goal",
                seconds=6,
                terms=ExecutionTerms(owner, deadline, 0, "source_results", "current_refs"),
            )
        )
    executors: dict[str, Executor] = {"planner": lambda _ctx: PLAN_STEPS[kind], "reader": lambda ctx: _source_search(ctx, lookup)}
    if verify and read_evidence is not None:
        resolve = read_evidence
        plan.append(
            TaskContract(
                "compare-evidence",
                "compare",
                "research-verifier",
                "Compare checked local evidence",
                sources=selected,
                sensitivity="high",
                parent="goal",
                seconds=4,
                depends_on=tuple(sorted(selected)),
                terms=ExecutionTerms(owner, deadline, 0, "conflict_report", "current_refs"),
            )
        )
        executors["research-verifier"] = lambda ctx: _compare_sources(ctx, resolve)

    def verify_output(context: TaskContext, data: Any) -> bool:
        if context.contract.task_type == "compare":
            return read_evidence is not None and _comparison_verified(context, data, read_evidence)
        return _goal_output(context.contract, data, source_check)

    report = run(
        plan,
        registry,
        executors,
        RunOptions(total_seconds=12, workers=4, clock=clock, cancelled=lambda: not still_owner(), require_terms=True, context_output_check=verify_output),
    )
    return {**_goal_report(report, permitted, kind, verify), "tasks": _dispatched(plan, report)}


def _dispatched(plan: list[TaskContract], report: RunReport) -> list[dict[str, Any]]:
    """PRD 4.7: the terms of every task that was actually started, read from its contract. The goal text itself is not repeated."""
    rows = []
    for contract in plan:
        terms, task = contract.terms, report.tasks[contract.task_id]
        if terms is None or task.attempts == 0:
            continue
        rows.append(
            {
                "task_id": contract.task_id,
                "role": contract.role,
                "state": task.state,
                "owner": terms.owner,
                "objective": "owner_goal" if contract.task_type == "plan" else contract.objective,
                "sources": sorted(contract.sources),
                "tools": sorted(contract.tools),
                "budget_seconds": contract.seconds,
                "max_retries": terms.max_retries,
                "deadline": terms.deadline.isoformat(),
                "expected_output": terms.expected_output,
                "evidence": terms.evidence,
                "termination": terms.termination,
            }
        )
    return rows


def _goal_report(report: RunReport, permitted: list[str], kind: str, verify: bool) -> dict[str, Any]:
    tasks, refs = [], []
    for source in permitted:
        subtask = report.tasks[source]
        data = subtask.output or {}
        tasks.append({"source_type": source, "state": data.get("state", subtask.state), "visible_count": data.get("visible_count", 0)})
        refs.extend(data.get("refs", []))
    result = {
        "category": kind,
        "status": report.status,
        "steps": report.tasks["goal"].output or [],
        "sources": tasks,
        "specialist_checks": workflow_checks([report.tasks[source] for source in permitted]),
        "_goal_refs": refs,
    }
    if verify:
        checked = report.tasks["compare-evidence"].output or {}
        result["comparison_state"] = checked.get("comparison_state", "unavailable")
        if checked.get("conflicts"):
            result["conflicts"] = checked["conflicts"]
    return result


class _Snapshots:
    def __init__(self, sources: dict[str, StoredSource]) -> None:
        self._sources = sources

    def get(self, source_id: str) -> StoredSource | None:
        return self._sources.get(source_id)


_DATE_ROLES = {
    "due date": "due_date",
    "payment due": "due_date",
    "deadline": "deadline",
    "departure date": "departure_date",
    "arrival date": "arrival_date",
}
_DATE_FIELD = re.compile(
    r"\b(?P<field>" + "|".join(_DATE_ROLES) + r")(?:\s+is|\s*:)?\s+(?P<ymd>[0-9]{4}-[0-9]{2}-[0-9]{2})\b",
    re.IGNORECASE,
)
_TRIP_BOOKING = re.compile(r"\b(?:booking|reservation)(?:\s+(?:reference|number))?\s*[#: ]\s*(?P<ref>[a-z0-9][a-z0-9/-]{1,39})\b", re.IGNORECASE)
_TRIP_DATE_ROLES = frozenset({"departure_date", "arrival_date"})

_CONFLICT_DISPLAY_LIMIT = 20
_MULTI = 2


def _date_claims(passages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compare exact named dates for the same explicit record, without inferring weekdays or unknown zones."""
    groups: dict[tuple[str, str], dict[str, dict[str, int]]] = {}
    for position, passage in enumerate(passages):
        excerpt, source_type = passage["excerpt"], passage["evidence"]["source_type"]
        for match in _DATE_FIELD.finditer(excerpt):
            field = _DATE_ROLES[match["field"].casefold()]
            prefix = excerpt[: match.start()]
            if field in _TRIP_DATE_ROLES:
                line = prefix.rsplit("\n", 1)[-1][-400:]
                refs = {"booking:" + item["ref"].casefold() for item in _TRIP_BOOKING.finditer(line) if any(char.isdecimal() for char in item["ref"])}
            else:
                refs = record_references(prefix)
            if len(refs) != 1:
                continue
            try:
                ymd = date.fromisoformat(match["ymd"]).isoformat()
            except ValueError:
                continue
            groups.setdefault((next(iter(refs)), field), {}).setdefault(source_type, {}).setdefault(ymd, position)
    conflicts = []
    for (_, field), claims in sorted(groups.items()):
        if len(claims) < _MULTI or any(len(values) != 1 for values in claims.values()):
            continue
        by_date = {value: position for values in claims.values() for value, position in values.items()}
        if len(by_date) >= _MULTI:
            conflicts.append(
                {
                    "field": field,
                    "authority": "not_established",
                    "figures": [{"exact_value": value, "citation": index} for value, index in sorted(by_date.items())],
                }
            )
    return conflicts


def compare_findings(refs: list[dict[str, Any]], source: Callable[[dict[str, Any]], StoredSource | None]) -> tuple[list[dict[str, Any]], bool]:
    """Name issues rather than invent consensus from independently checked sources."""
    snapshots: dict[str, StoredSource] = {}
    passages = []
    for ref in refs:
        found = source(ref)
        if found is None:
            continue
        try:
            excerpt = resolve_stored(ref, found)
        except CitationError:
            continue
        if not 0 < len(excerpt) <= _EXCERPT_BOUND:
            continue  # not an exact-displayable excerpt; never silently clip its evidence
        snapshots[ref["source_id"]] = found
        passages.append({"evidence": ref, "excerpt": excerpt})
    amounts = find_conflicts(passages, _Snapshots(snapshots), specialist_mode=True)
    conflicts: list[dict[str, Any]] = [*amounts, *_date_claims(passages)]
    result: list[dict[str, Any]] = []
    for conflict in conflicts[:_CONFLICT_DISPLAY_LIMIT]:
        entries = []
        for figure in conflict["figures"]:
            ref = passages[figure["citation"]]["evidence"]
            if (live := source(ref)) is None or live != snapshots[ref["source_id"]]:
                return [], True  # the compared versions must all still be current
            entries.append(
                {
                    "source_type": ref["source_type"],
                    "source_id": ref["source_id"],
                    "exact_value": figure["exact_value"],
                    "excerpt": passages[figure["citation"]]["excerpt"],
                    **({"dated": figure["dated"]} if "dated" in figure else {}),
                }
            )
        result.append(
            {
                **{key: conflict[key] for key in ("authority", "currency", "unit", "field", "more_figures") if key in conflict},
                "figures": entries,
            }
        )
    return result, len(conflicts) > _CONFLICT_DISPLAY_LIMIT
