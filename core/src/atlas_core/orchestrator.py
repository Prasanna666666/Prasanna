"""The Agent Orchestrator (Stage 6; TARGET_ARCHITECTURE 12): a deterministic task state machine over registered, typed task contracts.

A model may PROPOSE a plan, but this module owns the workflow: it accepts only task types a registered agent supports, checks every task's authority against the registry and the parent task, orders dependent
tasks, runs independent ones in parallel, bounds retries and time, honours cancellation, and refuses to call an incomplete workflow complete.

* **Registry, not self-service.** An agent's role, version, task types, permissions, sensitivity ceiling and tools are frozen configuration; the registry is sealed after it is built, and no executor receives
  a way to change any of it. An agent cannot widen its own authority.
* **Least authority, inherited downward.** A child task can have no more sources, tools or sensitivity than its parent and than its agent's registration. The executor is handed only its own contract and the
  results of the tasks it depends on, nothing else.
* **Honest ends.** `completed` only if every task completed (and every high-impact task was independently verified); otherwise `partially_completed`, `failed`, `cancelled` or `expired`, with each task's
  own state. Retries are bounded and only for failures an executor marks transient; there are no loops and no hidden delegation.
* **Direct path first.** Below a planning-confidence threshold the answer is to take the direct single-model path or ask the owner, never to guess a plan.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from .claim_reconciler import Claim, reconcile

SENSITIVITY = ("low", "medium", "high", "restricted")
TERMINAL = frozenset({"completed", "failed", "cancelled", "expired", "skipped"})
MAX_TASKS = 32
MAX_OWNER_ID = 120
MAX_RETRIES = 2
PLAN_CONFIDENCE_FLOOR = 0.6
POLL_SECONDS = 0.01  # how often a running executor is checked against its deadline and the cancel flag


class Transient(Exception):
    """An executor's way of saying a failure may succeed on retry (a worker crash, a busy model). Anything else is final."""


class StepAbandoned(Exception):
    """Raised by an executor's side-effect guard once the supervisor has given up on the step (its deadline passed or the owner cancelled)."""


class PlanRejected(ValueError):
    """The plan does not fit the registry. Carries a code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class AgentSpec:
    """A registered agent: its role, its version and the set of tasks it may run."""

    role: str
    version: str
    tasks: frozenset[str]
    sources: frozenset[str]
    tools: frozenset[str]
    max_sensitivity: str = "medium"
    healthy: bool = True


@dataclass(frozen=True)
class ExecutionTerms:
    """Trusted, immutable requirements for one owner-authorized workflow step."""

    owner: str
    deadline: datetime
    max_retries: int
    expected_output: str
    evidence: str
    termination: str = "result_cancel_or_deadline"


@dataclass(frozen=True)
class TaskContract:
    """The contract for one planned task: its identifier, its type, its role and the tasks it depends on."""

    task_id: str
    task_type: str
    role: str
    objective: str
    sources: frozenset[str] = frozenset()
    tools: frozenset[str] = frozenset()
    sensitivity: str = "low"
    parent: str | None = None
    depends_on: tuple[str, ...] = ()
    high_impact: bool = False
    seconds: float = 30.0
    terms: ExecutionTerms | None = None
    collects_settled: bool = False  # waits until every dependency has ended and collects only the ones that completed; a failed dependency does not skip it


@dataclass
class TaskResult:
    """The result of one task: its state, its output and whether the output was verified."""

    state: str = "queued"  # queued | running | completed | failed | cancelled | expired | skipped
    output: Any = None
    verified: bool | None = None
    attempts: int = 0
    code: str = ""
    output_checked: bool = False


@dataclass(frozen=True)
class TaskContext:
    """All an executor receives: its contract, the outputs of its declared dependencies and the abandoned flag of its step. Not the plan, not other tasks, not the registry.

    `abandoned` turns true once the supervisor has stopped waiting for this step. The step thread cannot be stopped, so every external action an
    executor takes calls `check_active()` first, and a late step is refused instead of acting after the run reported it expired or cancelled."""

    contract: TaskContract
    inputs: Mapping[str, Any]
    abandoned: Callable[[], bool] = lambda: False

    def check_active(self) -> None:
        """Raise StepAbandoned when the task has been abandoned, so that its step stops."""
        if self.abandoned():
            raise StepAbandoned(self.contract.task_id)


Executor = Callable[[TaskContext], Any]


@dataclass
class RunReport:
    """The report of a workflow run: its overall status, each task's result and the recorded reasons."""

    status: str
    tasks: dict[str, TaskResult] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    conflicts: dict[str, dict[str, Any]] = field(default_factory=dict)  # UC-L10: question -> reconciled conflict


def workflow_checks(results: list[TaskResult]) -> dict[str, int]:
    """Summarise task results as counts of planned and run tasks for the workflow checks."""
    return {
        "planned": len(results),
        "ran": sum(task.attempts > 0 for task in results),
        "checked": sum(task.state == "completed" and task.output_checked and task.verified is not False for task in results),
    }


class Registry:
    """The registry of agents that may take part in a plan; it is closed once sealed."""

    def __init__(self) -> None:
        self._agents: dict[str, AgentSpec] = {}
        self._sealed = False

    def register(self, spec: AgentSpec) -> None:
        """Add an agent to the registry, refusing once it is sealed and refusing a duplicate role."""
        if self._sealed:
            raise PlanRejected("registry_sealed")  # configuration is closed: nothing at run time can add or change an agent
        if spec.role in self._agents or spec.max_sensitivity not in SENSITIVITY:
            raise ValueError("bad agent")
        self._agents[spec.role] = spec

    def seal(self) -> None:
        """Close the registry so that no agent can be added or changed afterwards."""
        self._sealed = True

    @property
    def sealed(self) -> bool:
        """Return whether the registry has been sealed."""
        return self._sealed

    def get(self, role: str) -> AgentSpec | None:
        """Return the agent registered for this role, or None if there is none."""
        return self._agents.get(role)


def choose_path(confidence: float, direct_ok: bool = True) -> str:
    """`plan` when the planner is confident enough; otherwise the direct single-model path, or ask the owner when there is none. Never a guess."""
    if confidence >= PLAN_CONFIDENCE_FLOOR:
        return "plan"
    return "direct" if direct_ok else "ask_owner"


def _check_agent(t: TaskContract, agent: Any) -> None:
    if agent is None or not agent.healthy:
        raise PlanRejected("unknown_or_unhealthy_agent")
    if t.task_type not in agent.tasks:
        raise PlanRejected("task_type_not_supported")  # a model can select only among what the registry permits
    if t.sensitivity not in SENSITIVITY or SENSITIVITY.index(t.sensitivity) > SENSITIVITY.index(agent.max_sensitivity):
        raise PlanRejected("sensitivity_above_agent_ceiling")
    if not t.sources <= agent.sources or not t.tools <= agent.tools:
        raise PlanRejected("authority_above_agent_registration")


def _check_parent(t: TaskContract, by_id: Mapping[str, TaskContract]) -> None:
    if t.parent is None:
        return
    parent = by_id.get(t.parent)
    if parent is None:
        raise PlanRejected("unknown_parent")
    if parent.sensitivity not in SENSITIVITY:
        raise PlanRejected("sensitivity_above_agent_ceiling")
    if not (t.sources <= parent.sources and t.tools <= parent.tools) or SENSITIVITY.index(t.sensitivity) > SENSITIVITY.index(parent.sensitivity):
        raise PlanRejected("child_exceeds_parent")  # a child inherits no more authority than its parent


def _check_task(t: TaskContract, by_id: Mapping[str, TaskContract], registry: Registry) -> None:
    _check_agent(t, registry.get(t.role))
    _check_parent(t, by_id)
    if any(d not in by_id or d == t.task_id for d in t.depends_on):
        raise PlanRejected("bad_dependency")


def _terms_well_formed(contract: TaskContract, terms: ExecutionTerms) -> bool:
    """Whether the owner, objective, retry limit, deadline, expected output, evidence and termination of a task are all present and valid."""
    return not (
        not isinstance(terms.owner, str)
        or not terms.owner.strip()
        or len(terms.owner) > MAX_OWNER_ID
        or not terms.owner.isprintable()
        or not isinstance(contract.objective, str)
        or not contract.objective.strip()
        or type(terms.max_retries) is not int
        or not 0 <= terms.max_retries <= MAX_RETRIES
        or not isinstance(terms.deadline, datetime)
        or terms.deadline.utcoffset() is None
        or not terms.expected_output
        or not terms.evidence
        or terms.termination != "result_cancel_or_deadline"
    )


def _check_relative(contract: TaskContract, terms: ExecutionTerms, identifier: str, related: TaskContract) -> None:
    """A parent or dependency must share the owner, and a child may not outrun its parent's deadline or retries or a dependency's authority."""
    if related.terms is None or related.terms.owner != terms.owner:
        raise PlanRejected("foreign_execution_owner")
    if identifier == contract.parent and (terms.deadline > related.terms.deadline or terms.max_retries > related.terms.max_retries):
        raise PlanRejected("child_exceeds_execution_terms")
    if identifier in contract.depends_on and (
        not related.sources <= contract.sources or SENSITIVITY.index(related.sensitivity) > SENSITIVITY.index(contract.sensitivity)
    ):
        raise PlanRejected("dependency_exceeds_authority")


def _validate_terms(contract: TaskContract, by_id: Mapping[str, TaskContract]) -> None:
    terms = contract.terms
    if terms is None:
        raise PlanRejected("missing_execution_terms")
    if not _terms_well_formed(contract, terms):
        raise PlanRejected("invalid_execution_terms")
    relatives = (*contract.depends_on, *((contract.parent,) if contract.parent else ()))
    for identifier in relatives:
        _check_relative(contract, terms, identifier, by_id[identifier])


def _validate_plan_terms(plan: list[TaskContract], by_id: Mapping[str, TaskContract]) -> None:
    for contract in plan:
        _validate_terms(contract, by_id)
    if len({contract.terms.owner for contract in plan if contract.terms is not None}) != 1:
        raise PlanRejected("foreign_execution_owner")


def _check_tasks(plan: list[TaskContract], by_id: Mapping[str, TaskContract], registry: Registry) -> None:
    for t in plan:
        _check_task(t, by_id, registry)
        if not math.isfinite(t.seconds) or t.seconds <= 0:
            raise PlanRejected("invalid_task_budget")


def _check_parent_cycles(plan: list[TaskContract], by_id: Mapping[str, TaskContract]) -> None:
    for t in plan:
        seen_parents = {t.task_id}
        ancestor = t.parent
        while ancestor is not None:
            if ancestor in seen_parents:
                raise PlanRejected("parent_cycle")
            seen_parents.add(ancestor)
            ancestor = by_id[ancestor].parent


def _check_dependency_order(plan: list[TaskContract]) -> None:
    seen: set[str] = set()
    pending = list(plan)
    while pending:  # a cycle is a plan that can never run
        ready = [t for t in pending if all(d in seen for d in t.depends_on)]
        if not ready:
            raise PlanRejected("dependency_cycle")
        seen |= {t.task_id for t in ready}
        pending = [t for t in pending if t.task_id not in seen]


def validate(plan: list[TaskContract], registry: Registry, *, require_terms: bool = False) -> None:
    """Check a plan against the sealed registry and reject it if any task is not valid."""
    if not registry.sealed:
        raise PlanRejected("registry_not_sealed")
    if not plan or len(plan) > MAX_TASKS:
        raise PlanRejected("plan_size")
    by_id = {t.task_id: t for t in plan}
    if len(by_id) != len(plan):
        raise PlanRejected("duplicate_task")
    _check_tasks(plan, by_id, registry)
    if require_terms or any(t.terms is not None for t in plan):
        _validate_plan_terms(plan, by_id)
    _check_parent_cycles(plan, by_id)
    _check_dependency_order(plan)


@dataclass
class RunOptions:
    """Options for a run: the verifier, the cancellation check, the clock and the worker count."""

    verifier: Callable[[TaskContract, Any], bool] | None = None
    cancelled: Callable[[], bool] = lambda: False
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    total_seconds: float = 120.0
    workers: int = 4
    require_terms: bool = True  # PRD-4-14: every task carries owner, deadline, budget, expected output and termination
    output_check: Callable[[TaskContract, Any], bool] | None = None
    context_output_check: Callable[[TaskContext, Any], bool] | None = None


@dataclass
class _Outcome:
    kind: str  # ok | transient | failed | expired | cancelled
    value: Any = None


@dataclass
class Supervised:
    """How one supervised agent step ended: `ok` (with its value), `crashed` (it raised; the exception is kept for the caller to classify, never
    logged), `expired` (its deadline passed first, or it returned after it) or `cancelled` (the owner's cancel was seen first)."""

    kind: str
    value: Any = None
    error: BaseException | None = None


def supervise(
    work: Callable[[], Any],
    *,
    deadline: datetime,
    cancelled: Callable[[], bool] = lambda: False,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    poll: float = POLL_SECONDS,
    name: str = "atlas-agent-step",
    abandon: threading.Event | None = None,
) -> Supervised:
    """Run one agent step in its own daemon thread and wait only until `deadline` or the owner's cancel. Python cannot safely stop a thread, so a
    blocked step is ABANDONED: the caller moves on, nothing it returns later is used, and `abandon` (when given) is set at that moment so the
    step's own side-effect guard refuses any action it has not yet taken. A step that returns after its deadline is expired, not completed. Used by
    the orchestrator's own runs and by the Core task path (TaskService) for retrieval and drafting."""
    cutoff = time.monotonic() + max(0.0, (deadline - clock()).total_seconds())

    def ended() -> Supervised | None:
        if cancelled():
            stop: Supervised | None = Supervised("cancelled")
        elif clock() >= deadline or time.monotonic() >= cutoff:
            stop = Supervised("expired")
        else:
            return None
        if abandon is not None:
            abandon.set()
        return stop

    if (stop := ended()) is not None:
        return stop
    box: dict[str, Any] = {}
    done = threading.Event()

    def run() -> None:
        try:
            box["value"] = work()
        except BaseException as error:  # noqa: BLE001  (classified by the caller; its text could carry content, so it is never logged here)
            box["error"] = error
        finally:
            done.set()

    threading.Thread(target=run, daemon=True, name=name).start()
    while not done.wait(min(poll, max(0.0, cutoff - time.monotonic()))):
        if (stop := ended()) is not None:
            return stop
    if (stop := ended()) is not None:
        return stop
    if "error" in box:
        return Supervised("crashed", error=box["error"])
    return Supervised("ok", box.get("value"))


class _Run:
    def __init__(self, plan: list[TaskContract], executors: Mapping[str, Executor], options: RunOptions) -> None:
        self.by_id = {t.task_id: t for t in plan}
        self.report = RunReport("completed", {t.task_id: TaskResult() for t in plan})
        self.executors, self.options = executors, options
        self.deadline = options.clock() + timedelta(seconds=options.total_seconds)

    def _after_attempt(self, contract: TaskContract, result: Any, outcome: Any, deadline: datetime, retries: int) -> bool:
        """Record the outcome of one attempt. True when the task is settled; False when a transient failure may be retried."""
        if outcome.kind in ("expired", "cancelled"):
            result.state, result.code = outcome.kind, ("deadline" if outcome.kind == "expired" else "")
            return True  # the executor is abandoned, never waited for; its late result is discarded and it is not run again
        if outcome.kind == "transient":
            if result.attempts > retries:
                result.state, result.code = "failed", "retries_exhausted"
                return True
            return False
        if outcome.kind in ("failed", "invalid_output"):
            result.state, result.code = "failed", "executor_failed" if outcome.kind == "failed" else "invalid_output"
            return True
        result.output_checked = self.options.output_check is not None or self.options.context_output_check is not None
        if contract.high_impact:
            self._verify(contract, result, outcome.value, deadline)
        else:
            result.output, result.state = outcome.value, "completed"
        return True

    def execute(self, contract: TaskContract) -> None:
        """Run one task: gather its dependencies' outputs, call its executor and record the result."""
        result = self.report.tasks[contract.task_id]
        inputs = {d: self.report.tasks[d].output for d in contract.depends_on if not contract.collects_settled or self._usable(d)}
        deadline = min(self.deadline, self.options.clock() + timedelta(seconds=contract.seconds))
        retries = MAX_RETRIES
        if contract.terms is not None:
            deadline = min(deadline, contract.terms.deadline)
            retries = contract.terms.max_retries
        while True:
            if self.options.cancelled():
                result.state = "cancelled"
                return
            if self.options.clock() >= deadline:
                result.state, result.code = "expired", "deadline"
                return
            result.state, result.attempts = "running", result.attempts + 1
            outcome = self._call(contract, inputs, deadline)
            if self._after_attempt(contract, result, outcome, deadline, retries):
                return

    def _verify(self, contract: TaskContract, result: TaskResult, output: Any, deadline: datetime) -> None:
        verifier = self.options.verifier
        checked = (
            supervise(lambda: verifier(contract, output), deadline=deadline, cancelled=self.options.cancelled, clock=self.options.clock)
            if verifier is not None
            else Supervised("ok", False)
        )
        if checked.kind in ("expired", "cancelled"):
            result.state, result.code = checked.kind, "verification_" + checked.kind
            return
        result.state, result.verified = "completed", checked.kind == "ok" and checked.value is True
        if result.verified:
            result.output = output
        else:
            result.code = "verification_unavailable"

    def _call(self, contract: TaskContract, inputs: Mapping[str, Any], task_deadline: datetime) -> _Outcome:
        """Run under the same deadline across every attempt and any required verification."""
        context_check = self.options.context_output_check
        abandoned = threading.Event()
        done = supervise(
            lambda: self.executors[contract.role](TaskContext(contract, deepcopy(inputs) if context_check else inputs, abandoned.is_set)),
            deadline=task_deadline,
            cancelled=self.options.cancelled,
            clock=self.options.clock,
            name=f"atlas-task-{contract.task_id}",
            abandon=abandoned,
        )
        if done.kind == "crashed":
            return _Outcome("transient" if isinstance(done.error, Transient) else "failed")
        check = self.options.output_check
        if done.kind == "ok" and (check is not None or context_check is not None):

            def matches() -> bool:
                return (check is None or check(contract, done.value)) and (
                    context_check is None or context_check(TaskContext(contract, deepcopy(inputs)), done.value)
                )

            admitted = supervise(matches, deadline=task_deadline, cancelled=self.options.cancelled, clock=self.options.clock)
            if admitted.kind in ("cancelled", "expired"):
                return _Outcome(admitted.kind)
            if admitted.kind != "ok" or admitted.value is not True:
                return _Outcome("invalid_output")
        return _Outcome(done.kind, done.value)

    def _state(self, task_id: str) -> str:
        return self.report.tasks[task_id].state

    def _usable(self, task_id: str) -> bool:
        result = self.report.tasks[task_id]
        return result.state == "completed" and result.verified is not False

    def _ready(self, contract: TaskContract) -> bool:
        if contract.collects_settled:
            return all(self._state(d) in TERMINAL for d in contract.depends_on)
        return all(self._usable(d) for d in contract.depends_on)

    def _blocked(self, contract: TaskContract) -> bool:
        return any(self._state(d) in TERMINAL and not self._usable(d) for d in contract.depends_on)

    def drive(self) -> None:
        """Run the tasks whose dependencies are met in a thread pool until no tasks remain."""
        remaining = set(self.by_id)
        with ThreadPoolExecutor(max_workers=self.options.workers) as pool:
            while remaining:
                ready = [self.by_id[i] for i in sorted(remaining) if self._ready(self.by_id[i])]
                blocked = [i for i in sorted(remaining) if not self.by_id[i].collects_settled and self._blocked(self.by_id[i])]
                for i in blocked:
                    self.report.tasks[i].state, self.report.tasks[i].code = "skipped", "dependency_not_completed"
                    remaining.discard(i)
                if not ready and not blocked:
                    break
                remaining -= {t.task_id for t in ready}
                list(pool.map(self.execute, ready))  # independent tasks run together; dependents wait for the next round

    def finish(self) -> RunReport:
        """Settle the run's overall status from the task states and return the report."""
        states = [r.state for r in self.report.tasks.values()]
        unverified = [i for i, r in self.report.tasks.items() if self.by_id[i].high_impact and r.state == "completed" and not r.verified]
        if all(s == "completed" for s in states) and not unverified:
            self.report.status = "completed"
        elif "cancelled" in states:
            self.report.status = "cancelled"
        elif "expired" in states:
            self.report.status = "expired"
        elif "completed" in states:
            self.report.status = "partially_completed"
        else:
            self.report.status = "failed"
        if unverified:
            self.report.reasons.append("high_impact_not_verified")
        self._reconcile_claims()
        return self.report

    def _reconcile_claims(self) -> None:
        # UC-L10: completed tasks may emit {"claims": [{"question", "value", "evidence"}]}; disagreement is exposed, never averaged.
        grouped: dict[str, list[Claim]] = {}
        for task_id, result in self.report.tasks.items():
            output = result.output
            if result.state != "completed" or not isinstance(output, dict):
                continue
            for item in output.get("claims", []):
                if isinstance(item, dict) and isinstance(item.get("question"), str):
                    evidence = tuple(str(e) for e in item.get("evidence", ()) if isinstance(e, str))
                    grouped.setdefault(item["question"], []).append(Claim(task_id, item.get("value"), evidence))
        for question, claims in grouped.items():
            outcome = reconcile(claims)
            if outcome["status"] == "conflict":
                self.report.conflicts[question] = outcome
                self.report.reasons.append("agent_conflict")


def run(plan: list[TaskContract], registry: Registry, executors: Mapping[str, Executor], options: RunOptions | None = None) -> RunReport:
    """Validate a plan and run it with the given executors, returning the run report."""
    limits = options or RunOptions()
    validate(plan, registry, require_terms=limits.require_terms)
    if limits.require_terms and limits.output_check is None and limits.context_output_check is None:
        raise PlanRejected("missing_output_check")
    if not math.isfinite(limits.total_seconds) or limits.total_seconds <= 0 or limits.workers <= 0:
        raise PlanRejected("invalid_run_budget")
    state = _Run(plan, executors, limits)
    state.drive()
    return state.finish()
