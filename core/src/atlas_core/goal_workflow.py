"""A reviewed read-only goal plan over selected local sources, followed by explicit owner-controlled save."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .action_plan import check_plan
from .answer import find_conflicts, record_references
from .errors import CoreError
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
    """Return the category of a goal from the words it contains."""
    tokens = set("".join(char.lower() if char.isalnum() else " " for char in goal).split())
    scores = {name: len(tokens & words) for name, words in _CASES.items()}
    highest = max(scores.values(), default=0)
    matches = [name for name, score in scores.items() if score == highest and score > 0]
    return matches[0] if len(matches) == 1 else "general"


def _source_search(ctx: TaskContext, lookup: Callable[[str], dict[str, Any]]) -> dict[str, Any]:
    (source,) = tuple(ctx.contract.sources)
    evidence = lookup(source)
    return {"state": evidence["state"], "visible_count": len(evidence["results"]), "refs": evidence.get("goal_refs", [])}


def _checklist_output(terms: Any, data: Any) -> bool:
    """A checklist is accepted only when it is one of the fixed plan templates, from a fixed template."""
    return terms.evidence == "fixed_template" and isinstance(data, list) and any(data == steps for steps in PLAN_STEPS.values())


def _source_result_shape_ok(contract: TaskContract, data: Any, terms: Any) -> bool:
    """A source-results output is a dict with exactly the three keys, a known state, a count and well-formed references."""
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
    return not any(not isinstance(ref, dict) or ref.get("source_type") not in contract.sources or not isinstance(ref.get("source_id"), str) for ref in refs)


def _goal_output(contract: TaskContract, data: Any, source_check: Callable[[dict[str, Any]], bool] | None) -> bool:
    terms = contract.terms
    if terms is None:
        return False
    if terms.expected_output == "checklist":
        return _checklist_output(terms, data)
    if not _source_result_shape_ok(contract, data, terms):
        return False
    refs, count = data["refs"], data["visible_count"]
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
        """Return the stored source with the given ID, or None when it is not held."""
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


def _date_references(prefix: str, field: str) -> set[str]:
    """The record references that a date is tied to: trip dates by the booking on their own line, others by the record before them."""
    if field in _TRIP_DATE_ROLES:
        line = prefix.rsplit("\n", 1)[-1][-400:]
        return {"booking:" + item["ref"].casefold() for item in _TRIP_BOOKING.finditer(line) if any(char.isdecimal() for char in item["ref"])}
    return record_references(prefix)


def _date_claims(passages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compare exact named dates for the same explicit record, without inferring weekdays or unknown zones."""
    groups: dict[tuple[str, str], dict[str, dict[str, int]]] = {}
    for position, passage in enumerate(passages):
        excerpt, source_type = passage["excerpt"], passage["evidence"]["source_type"]
        for match in _DATE_FIELD.finditer(excerpt):
            field = _DATE_ROLES[match["field"].casefold()]
            refs = _date_references(excerpt[: match.start()], field)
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


# ---- UC-004 / UC-030: one natural request becomes a bounded plan over registered tools ------------------------------------------------
AGENT_PREFIX = "agent-"  # the idempotency key namespace of an agent run (an existing field: the contract gains no request field)
MAX_AGENT_STEPS = 6
MAX_AGENT_QUERY = 300
# the only actions a model-proposed plan may name; the gateway decides which need the owner's approval (PRD 4.4)
AGENT_ACTIONS = ("calendar.create", "notes.create", "calendar.send_invitation", "desktop.click", "desktop.type")
# DSK-02: the exact payload keys of a desktop step and the longest value of each
_DESKTOP_KEYS = {"desktop.click": {"app": 200, "window": 200, "button": 200}, "desktop.type": {"app": 200, "window": 200, "text": 500}}
_STEP_REF = re.compile(r"step:([1-9])")
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_AGENT_KEPT = ("tool", "source", "state", "approval_id", "action_id")


def _plan_text(value: Any, limit: int = 2_000) -> bool:
    return isinstance(value, str) and 0 < len(value.strip()) <= limit and not _CONTROL_CHARS.search(value)


def _action_payload(item: dict[str, Any], earlier: list[dict[str, Any]], record_id: str, today: str) -> dict[str, Any] | None:
    """The exact payload of one proposed action. Record ids come from here, never from the model."""
    payload = item.get("payload")
    if set(item) != {"tool", "payload"} or not isinstance(payload, dict):
        return None
    if bounds := _DESKTOP_KEYS.get(item["tool"]):
        return dict(payload) if set(payload) == set(bounds) and all(_plan_text(payload[key], bound) for key, bound in bounds.items()) else None
    if item["tool"] == "calendar.send_invitation":
        return _invitation_payload(payload, earlier)
    return _record_payload(payload, record_id, today)


def _invitation_payload(payload: dict[str, Any], earlier: list[dict[str, Any]]) -> dict[str, Any] | None:
    if set(payload) != {"to", "event"} or not _plan_text(payload["to"], 200) or not _plan_text(payload["event"], 120):
        return None
    ref = _STEP_REF.fullmatch(payload["event"])
    if ref is None:
        return dict(payload)
    number = int(ref[1]) - 1
    if number >= len(earlier) or earlier[number]["tool"] != "calendar.create":
        return None
    return {"to": payload["to"], "event": earlier[number]["payload"]["id"]}


def _record_payload(payload: dict[str, Any], record_id: str, today: str) -> dict[str, Any] | None:
    if not {"title"} <= set(payload) <= {"title", "date", "fields"} or not _plan_text(payload["title"], 200):
        return None
    fields, when = payload.get("fields", {}), payload.get("date", today)
    if not isinstance(fields, dict) or not _plan_text(when, 40) or not all(_plan_text(value) for value in fields.values()):
        return None
    return {"id": record_id, "date": when, "title": payload["title"], "fields": fields}


def _agent_step(  # noqa: PLR0911 - one return per refusal
    item: Any, earlier: list[dict[str, Any]], permitted: frozenset[str], actions: Mapping[str, Any], record_id: str, today: str
) -> dict[str, Any] | None:
    if not isinstance(item, dict) or not isinstance(item.get("tool"), str):
        return None
    tool = item["tool"]
    if tool == "search":
        source, query = item.get("source"), item.get("query")
        if set(item) != {"tool", "source", "query"} or not isinstance(source, str) or source not in permitted:
            return None
        if not isinstance(query, str) or not _plan_text(query, MAX_AGENT_QUERY):
            return None
        return {"tool": tool, "source": source, "query": query.strip(), "state": "planned"}
    if tool not in AGENT_ACTIONS:
        return None
    payload = _action_payload(item, earlier, record_id, today)
    if payload is None:
        return None
    try:
        check_plan([{"action": tool, "payload": payload}], actions)  # registered, and within the gateway plan's size limit
    except CoreError:
        return None
    return {"tool": tool, "payload": payload, "state": "planned"}


# UC-030 resource priority and background events: a run a permitted background event starts is a lower tier than the owner's own request,
# plans fewer steps and is held while an owner request waits. It has the same planner, gateway policy and approvals as an owner run.
BACKGROUND_PREFIX = AGENT_PREFIX + "background-"
MAX_BACKGROUND_STEPS = 3
BACKGROUND_EVENTS = {
    "new_item": "a new item",
    "changed_item": "a changed item",
    "due_soon": "an item that is due soon",
    "connection_change": "a change a connection reported",
}
_EVENT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


_MIN_GOAL_WORDS, _MIN_WORD_LETTERS = 2, 2


def too_vague(goal: str) -> bool:
    """UC-004 / UC-030: a goal with fewer than two words of two or more letters names no outcome to plan for."""
    words = sum(1 for word in goal.split() if sum(ch.isalpha() for ch in word) >= _MIN_WORD_LETTERS)
    return words < _MIN_GOAL_WORDS


def is_background(idempotency_key: str) -> bool:
    """Report whether an idempotency key marks a background task."""
    return idempotency_key.startswith(BACKGROUND_PREFIX)


def background_goal(event: Any, permitted: frozenset[str]) -> dict[str, Any] | None:
    """The goal a permitted background event starts, or None. Only a known kind, from a source the owner permits, with a plain short title
    and an id, is admitted. The owner's planner then decides the steps, as for any request."""
    if not isinstance(event, dict) or set(event) != {"id", "kind", "source", "title"}:
        return None
    title = event["title"]
    if event["kind"] not in BACKGROUND_EVENTS or event["source"] not in permitted or not _plan_text(title, 120) or len(title.splitlines()) != 1:
        return None  # one plain line only: a title cannot carry a second line into the goal
    if not isinstance(event["id"], str) or not _EVENT_ID.fullmatch(event["id"]):
        return None
    label = BACKGROUND_EVENTS[event["kind"]]
    if event["kind"] == "connection_change":  # the connection's own content is not a source: the run looks in the permitted local ones
        question, scope = f"Review {label}, using my own files: {event['title'].strip()}", sorted(permitted)
    else:
        question, scope = f"Review {label} from {event['source']}: {event['title'].strip()}", [event["source"]]
    return {"question": question, "source": event["source"], "scope": scope, "key": BACKGROUND_PREFIX + event["id"]}


def agent_plan(
    text: str,
    permitted: frozenset[str],
    actions: Mapping[str, Any],
    task_id: str,
    question: str,
    today: str,
    limit: int = MAX_AGENT_STEPS,
) -> dict[str, Any]:
    """Check the model's step plan. A plan that fails any check is rejected whole: the run then only reads each permitted source with the
    owner's own words, changes nothing, and reports itself incomplete."""
    start, end = text.find("{"), text.rfind("}")
    try:
        raw = json.loads(text[start : end + 1]) if 0 <= start < end else None
    except ValueError:
        raw = None
    items = raw.get("steps") if isinstance(raw, dict) else None
    steps: list[dict[str, Any]] = []
    if isinstance(items, list) and 0 < len(items) <= limit:
        for index, item in enumerate(items):
            step = _agent_step(item, steps, permitted, actions, f"{AGENT_PREFIX}{task_id}-{index}", today)
            if step is None:
                break
            steps.append(step)
        if len(steps) == len(items):
            return {"accepted": True, "steps": steps}
    reads = [{"tool": "search", "source": source, "query": question, "state": "planned"} for source in sorted(permitted)]
    return {"accepted": False, "steps": reads[:limit]}


def agent_incomplete(agent: Mapping[str, Any]) -> bool:
    """Report whether an agent has not yet been accepted or has any step not done."""
    return not agent["accepted"] or any(step["state"] != "done" for step in agent["steps"])


_TOLD = {
    "done": "Atlas has already done this because the owner asked; say so, never tell the owner to do it",
    "held": "Prepared, and it waits for the owner's approval; say so",
}


def told(agent: Mapping[str, Any] | None) -> tuple[str, ...]:
    """What the writer of the answer must know of the errand's actions: which are done and which wait. Without it the answer tells the owner to do what was done."""
    rows = [step for step in (agent or {}).get("steps", []) if step["tool"] != "search" and step["state"] in _TOLD]
    return tuple(f"{_TOLD[step['state']]}: {step['tool'].replace('.', ' ')} {str(step.get('payload', {}).get('title', ''))[:120]}".rstrip() for step in rows)


def agent_scrubbed(agent: Mapping[str, Any]) -> dict[str, Any]:
    """What a finished task keeps of its plan: tools, states and ids, never a query or a payload."""
    return {"accepted": agent["accepted"], "steps": [{key: step[key] for key in _AGENT_KEPT if key in step} for step in agent["steps"]]}


def run_agent_steps(
    agent: dict[str, Any],
    *,
    search: Callable[[str, str], None],
    act: Callable[[int, str, dict[str, Any]], Mapping[str, Any]],
    boundary: Callable[[], None],
    save: Callable[[], None],
    hold: Callable[[], bool] = lambda: False,
) -> bool:
    """Run the steps not yet finished, saving after each, so a restart continues where it stopped. After an action is held for approval or
    fails, no later action runs (it may depend on it); later searches still do. Returns True when `hold` asked the run to stop before its
    next step (a pause, or a background run yielding to the owner): nothing unfinished was started, and a later call continues from here."""
    blocked = False
    for index, step in enumerate(agent["steps"]):
        searching = step["tool"] == "search"
        if step["state"] not in ("planned", "running"):
            blocked = blocked or (not searching and step["state"] != "done")
            continue
        if hold():
            return True
        boundary()
        if blocked and not searching:
            step["state"] = "not_run"
        else:
            step["state"] = "running"
            save()
            if searching:
                search(step["source"], step["query"])
                step["state"] = "done"
            else:
                outcome = act(index, step["tool"], step["payload"])
                if outcome.get("status") == "done":
                    step.update(state="done", action_id=outcome.get("action_id"))
                elif outcome.get("status") == "needs_approval" and outcome.get("approval_id"):
                    step.update(state="held", approval_id=outcome["approval_id"])
                    blocked = True
                else:
                    step["state"] = "failed"
                    blocked = True
        save()
    return False


def recommendation(agent: Mapping[str, Any], searched: list[str]) -> dict[str, Any]:
    """UC-030: the durable recommendation a finished or held run leaves. It is computed from the plan's states only (tools, states, approval ids
    and the sources searched), never from a query, a payload or model text, and it names one next step the owner can take."""
    steps = agent["steps"]
    held = [step["approval_id"] for step in steps if step["state"] == "held"]
    if not agent["accepted"]:
        next_step = "refine_goal"
    elif held:
        next_step = "approve_held_step"
    elif any(step["state"] == "failed" for step in steps):
        next_step = "review_failed_step"
    elif any(step["state"] in ("planned", "running", "not_run") for step in steps):
        next_step = "resume_remaining_steps"
    else:
        next_step = "none"
    return {
        "next": next_step,
        "done": sum(step["state"] == "done" for step in steps),
        "total": len(steps),
        "held_approvals": held,
        "searched": sorted(searched),
    }
