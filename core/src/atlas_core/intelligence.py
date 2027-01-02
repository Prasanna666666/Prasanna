"""The Intelligence Gateway: semantic kind classification feeding deterministic model routing, capability-preserving fallback, bounded scheduling and the memory degradation order.

Recorded decisions (DECISIONS §8, INTELLIGENCE_AND_PERFORMANCE.md §5, §7.1): one resident primary; a text fallback and a multimodal fallback; the deep tier only when the owner selects
Research mode, with the primary unloaded first (never two large models resident); under Auto, a local model may name one closed question kind (quick, research or long), and the
deterministic router maps that kind with the owner's mode and required capabilities to an approved local model. Explicit owner choice remains authoritative. The classifier sees the
current request and up to four earlier user questions, never source passages or prior answers. Never swap unnecessarily, never cloud, never silently change model or quantisation;
every answer carries the identity of the model that produced it.

This module implements the existing `ModelGateway` protocol, so the Core still reaches a model only through `GatedModel` (policy re-checked on every call, including a fallback
switch: a switch happens inside one `generate`, under the same permit and context). Nothing here opens a network connection or reads a path from a request.
"""

from __future__ import annotations

import hashlib
import os
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from functools import partial
from time import monotonic
from typing import Protocol

from . import model_route
from .events import SafeLog, new_id
from .gate import ModelAnswer, ModelContext, ModelUnavailable, model_version, pinned_kind, pinned_mode, pinned_model_choice, pinned_priority
from .models import ManifestEntry, ModelRejected, ModelStore, VerifiedModel, auto_roles

ROUTE_POLICY_VERSION = "2"  # 2: Research mode starts on the primary; the deep tier joins the automatic chain only when approved (DECISIONS 8.3)
MODES = ("default", "research")
IDLE_SECONDS = 1800.0  # a model nobody has used for half an hour is taken out of memory
ROUTED = ("plan", "agent_plan", "specialist", "answer", "reply", "talk")  # the kind of question picks one model for the planner, the specialists and the writer
MAX_CONCURRENCY = 2
MAX_NAMED_ROUTE_CACHE = 128  # one interactive plus one background
DEFAULT_CONTEXT = 32768
SWITCH_SECONDS = 5.0  # Auto swaps to the quick model only when the main one has been measured to load back within this
TOGETHER_SHARE = 0.65  # the part of this computer's memory the main and the quick model may take together


_PARTIAL_SINK: ContextVar[Callable[[str], None] | None] = ContextVar("atlas_partial_answer_sink", default=None)


def _fitted(context: ModelContext, context_tokens: int) -> ModelContext:
    """The context with as many of its passages, best first, as a model with this much room can read. Memory pressure shrinks the room, never the answer
    to nothing: half of the room is kept for the instructions and the reply."""
    room, used = context_tokens * 3 // 2, 0
    for count, passage in enumerate(context.passages):
        used += len(passage["text"])
        if used > room and count:
            return replace(context, passages=context.passages[:count], truncated=True)
    return context


@contextmanager
def partial_answers(sink: Callable[[str], None] | None) -> Iterator[None]:
    """Within this block, a runtime hands each piece of the answer text to `sink` as the model produces it (draft text, not yet verified)."""
    token = _PARTIAL_SINK.set(sink)
    try:
        yield
    finally:
        _PARTIAL_SINK.reset(token)


def partial_answer_sink() -> Callable[[str], None] | None:
    """The sink the current block asked for, or None when no one is streaming this answer."""
    return _PARTIAL_SINK.get()


class RuntimeFailure(Exception):
    """A runtime could not produce an answer (load failure, out of memory, internal error). Never carries content."""


class Preempted(Exception):
    """An inference was stopped, at a safe boundary, because it was asked to yield (an interactive request is waiting, or memory is short). Carries nothing."""


class ModelRuntime(Protocol):
    """What the gateway needs from an inference engine. `complete` may raise RuntimeFailure; `load` is given only verified, read-only files."""

    def load(self, verified: VerifiedModel) -> None:
        """Load a verified model into the engine."""
        ...

    def unload(self, model_id: str) -> None:
        """Unload the model with the given ID from the engine."""
        ...

    def loaded(self) -> frozenset[str]:
        """Return the IDs of the models loaded in the engine."""
        ...

    def complete(
        self, model_id: str, context: ModelContext, max_context: int, should_stop: Callable[[], bool], max_new_tokens: int | None = None
    ) -> ModelAnswer:
        """Complete a prompt with the loaded model."""
        ...  # max_new_tokens is passed only when a route sets one (Research mode)


@dataclass(frozen=True)
class Signals:
    """The only inputs to routing: explicit and structured. The question text is never inspected."""

    mode: str = "default"
    priority: str = "interactive"  # or "background"
    needs: frozenset[str] = frozenset({"text"})  # capabilities required by the request's attachments, from their declared types
    choice: str = "auto"  # "auto", or the owner's explicit model id (UC-L09 / PRD-4-06): used alone, never substituted
    kind: str | None = None  # under "auto" only: the closed question kind (quick, research, long) that picks the first model (model_route); never the text


@dataclass(frozen=True)
class Route:
    """Model route: the ordered chain of model IDs to try and the reason for the choice."""

    chain: tuple[str, ...]  # model ids in order of preference
    reason: str
    policy_version: str = ROUTE_POLICY_VERSION


class Router:
    """A fixed, versioned function of (mode, needs, what is approved). Fallbacks must keep every capability the request needs: never drop image or audio, never go remote."""

    def __init__(self, entries: Sequence[ManifestEntry], *, deep_approved: bool = False) -> None:
        self._entries = {e.model_id: e for e in entries}
        self._deep_approved = deep_approved  # set only by a passed pre-registered evaluation (DECISIONS 8.3); False until one exists

    def route(self, signals: Signals) -> Route:
        """Choose the model chain for a request from its mode, priority and needs."""
        if signals.mode not in MODES or signals.priority not in ("interactive", "background"):
            raise ModelUnavailable("unknown_mode")
        need = set(signals.needs)
        if signals.choice != "auto":
            return self._explicit(signals, need)
        by_role: dict[str, list[ManifestEntry]] = {}
        for entry in sorted(self._entries.values(), key=lambda e: e.model_id):
            if need <= set(entry.capabilities):
                by_role.setdefault(entry.role, []).append(entry)
        order = auto_roles(signals.mode, self._deep_approved)
        chain = tuple(e.model_id for role in order for e in by_role.get(role, ()))
        if not chain:
            raise ModelUnavailable("capability_required")
        if (
            signals.kind in model_route.KINDS and signals.mode == "default"
        ):  # Auto picks by kind in the default mode; Research keeps its own chain (the deep tier first when approved)
            capable = [
                {"model_id": e.model_id, "role": e.role} for e in sorted(self._entries.values(), key=lambda e: e.model_id) if need <= set(e.capabilities)
            ]
            mapped = model_route.choose_for_kind(signals.kind, capable).model_id
            if mapped is not None:
                chain = (mapped, *(m for m in chain if m != mapped))
        first = self._entries[chain[0]]
        return Route(
            chain,
            "research_deep" if first.role == "deep" else ("primary" if first.role == "primary" else "fallback_unavailable"),
        )

    def _explicit(self, signals: Signals, need: set[str]) -> Route:
        """The owner chose one model. It is the whole chain: no other model answers in its place. A model that is missing, unverified here, lacks a needed capability, or is the deep tier outside Research mode is refused (`model_not_selectable`), never swapped for another."""
        entry = self._entries.get(signals.choice)
        if entry is None or not need <= set(entry.capabilities) or (entry.role == "deep" and signals.mode != "research"):
            raise ModelUnavailable("model_not_selectable")
        return Route(
            (entry.model_id,),
            "research_deep" if entry.role == "deep" else "primary" if entry.role == "primary" else "fallback_unavailable",
        )


class MemoryProbe(Protocol):
    """Probe for the memory currently available."""

    def available_bytes(self) -> int:
        """Return the bytes of memory currently available."""
        ...


class Scheduler:
    """At most two concurrent inferences (one interactive, one background); interactive work has priority and background work yields at the next boundary.

    `acquire(kind)` blocks until a slot of that kind is free; a background request waits while an interactive one is waiting or running.
    """

    def __init__(self, max_parallel: int = MAX_CONCURRENCY) -> None:
        self._max_parallel = max_parallel
        self._cond = threading.Condition()
        self._running = {"interactive": 0, "background": 0}
        self._waiting_interactive = 0
        self.peak = 0

    def acquire(self, kind: str, timeout: float | None = None) -> bool:
        """Take a slot for a kind of model run, waiting up to a timeout, and report whether it was taken."""
        if kind not in self._running:
            raise ValueError(kind)
        with self._cond:
            if kind == "interactive":
                self._waiting_interactive += 1
            try:
                ok = self._cond.wait_for(lambda: self._free(kind), timeout)
            finally:
                if kind == "interactive":
                    self._waiting_interactive -= 1
                    self._cond.notify_all()  # a background request held back by this waiter must re-check now, not only at the next release
            if not ok:
                return False
            self._running[kind] += 1
            self.peak = max(self.peak, sum(self._running.values()))
            return True

    def _free(self, kind: str) -> bool:
        if self._running[kind] >= 1:
            return False
        if kind == "background" and self._waiting_interactive:
            return False
        return sum(self._running.values()) < self._max_parallel

    def release(self, kind: str) -> None:
        """Release a slot for a kind of model run."""
        with self._cond:
            self._running[kind] -= 1
            self._cond.notify_all()


@dataclass(frozen=True)
class DegradationStep:
    """One step of the memory degradation order: the action to take and its detail."""

    action: str  # one of ORDER
    detail: str = ""


ORDER = ("stop_background", "evict_caches", "pause_background", "shrink_context", "reduced_profile", "refuse")


class DegradationPlanner:
    """Memory pressure handling in the recorded order. Each call returns the NEXT step to take given how many bytes are still missing; the order is fixed, never swap, never cloud."""

    def __init__(self) -> None:
        self._done = 0

    def next_step(self, missing_bytes: int) -> DegradationStep:
        """Return the next degradation step needed to cover the missing bytes of memory."""
        if missing_bytes <= 0:
            self._done = 0
            return DegradationStep("none")
        step = ORDER[min(self._done, len(ORDER) - 1)]
        self._done += 1
        return DegradationStep(step)

    def reset(self) -> None:
        """Reset the degradation steps so the order starts again."""
        self._done = 0


def _physical_bytes() -> int:
    try:
        return int(os.sysconf("SC_PAGE_SIZE")) * int(os.sysconf("SC_PHYS_PAGES"))
    except (ValueError, OSError):
        return 0  # unknown: keep one model


class Gateway:
    """`ModelGateway` implementation: verified models only, deterministic routing, capability-preserving fallback, one answer per call carrying the model identity.

    One model is resident at a time, except that a small quick model may stay loaded beside the main one when both fit. A model is never unloaded while an inference is using it. Interactive work has priority IN FLIGHT: a background inference polls
    `should_stop` between pieces of output and is stopped (the background caller gets `ModelUnavailable("preempted")` and may retry) as soon as an interactive request is waiting, an
    interactive request needs a different model, or memory pressure holds background work. An interactive request that must wait for another model waits a bounded time, then gets
    `ModelUnavailable("busy")`. When memory is short the recorded degradation order is followed step by step (`DegradationPlanner`); the need is the weights plus the context
    (`kv_bytes_per_token`, to be set from the Mac benchmark) so shrinking the context really lowers it. Never swap to disk, never go remote.
    """

    MIN_CONTEXT = 4096
    ASK_WAIT_SECONDS = 180.0  # the owner's own question waits for work that is stopping for it; the task's deadline and Stop still end the wait
    SWITCH_WAIT_SECONDS = 30.0  # how long a request waits for another model's inference to finish before it is refused as busy

    def __init__(  # noqa: PLR0913  (each part is a separate injected seam)
        self,
        store: ModelStore,
        router: Router,
        runtime: ModelRuntime,
        scheduler: Scheduler | None = None,
        memory: MemoryProbe | None = None,
        signals: Callable[[], Signals] | None = None,
        evict: Callable[[], None] | None = None,
        *,
        log: SafeLog | None = None,
        kv_bytes_per_token: int = 0,
        foreground_waiting: Callable[[], bool] = lambda: False,
        warm_background_only: bool = False,
        max_parallel: int = MAX_CONCURRENCY,
        kind_picker: Callable[[str], str | None] | None = None,
        names_kinds: bool = False,
    ) -> None:
        self._store, self._router, self._rt = store, router, runtime
        self._kind_picker = kind_picker  # the model names the question's kind (model_route.classify); None means no class and the default chain decides
        self._names_kinds = names_kinds  # under Auto, ask a local model for the kind of each question before choosing the model that answers it
        self._named: OrderedDict[tuple[str, str, str], str] = OrderedDict()  # content-free bounded cache; interleaved tasks do not evict each other's route
        self._named_lock = threading.Lock()
        self._sched = scheduler or Scheduler(max_parallel)
        self._memory, self._signals, self._evict = memory, signals or Signals, evict or (lambda: None)
        self._log = log
        self._kv = kv_bytes_per_token
        self._foreground_waiting = foreground_waiting
        self._warm_background_only = warm_background_only
        self.context_tokens = DEFAULT_CONTEXT
        self.background_held = (
            False  # set while memory is short: running background inference is stopped and new background requests are refused (ModelUnavailable "held")
        )
        self._host_background_hold = False
        self._planner = DegradationPlanner()
        self._used = monotonic()  # when a model was last asked for or finished
        self._load_seconds: dict[str, float] = {}  # how long each model last took to load on this computer
        self._cond = threading.Condition()
        self._active: dict[str, int] = {}  # model id -> inferences running on it
        self._switchers = 0  # interactive requests waiting for another model to become free
        self._staged: dict[str, VerifiedModel] = {}  # model id -> the verified staged folder it was loaded from
        self._loading: str | None = None  # the model whose load is running outside the condition; loads are serialised by this marker

    # -- loading ---------------------------------------------------------------------------------------------------------------------------
    def warm(self) -> bool:
        """Load the models a first question would use, before one is asked, so that question does not wait for a load. False when there is none to load."""
        try:
            signals = self._signals()
            entry = self._entry(self._router.route(signals).chain[0])
            wanted = [entry]
            if signals.choice == "auto" and signals.mode == "default":
                quick = self._entry(self._router.route(replace(signals, kind=model_route.QUICK)).chain[0])
                if quick.model_id != entry.model_id and self._stays_beside(entry, quick):
                    wanted.append(quick)
            for each in wanted:
                self._acquire_model(each, background=True, warm_only=False)
                with self._cond:
                    self._used = monotonic()
                    self._active[each.model_id] -= 1
                    self._cond.notify_all()
        except (ModelUnavailable, ModelRejected, RuntimeFailure):
            return False  # the first question reports why
        return True

    def _stays_beside(self, first: ManifestEntry, second: ManifestEntry) -> bool:
        """Whether these two may be loaded together: the main model and a smaller quick one, on a computer with the memory for both."""
        pair = {first.role: first, second.role: second}
        if not getattr(self._rt, "keeps_two", False) or set(pair) != {"primary", "text_fallback"}:
            return False
        small, main = pair["text_fallback"], pair["primary"]
        return small.resident_bytes < main.resident_bytes and small.resident_bytes + main.resident_bytes <= _physical_bytes() * TOGETHER_SHARE

    def release_idle(self, after: float = IDLE_SECONDS) -> bool:
        """Free the memory of a model nobody has used for `after` seconds; the next question loads it again. Never while an answer is being written."""
        with self._cond:
            if self._loading is not None or any(self._active.values()) or monotonic() - self._used < after or not self._rt.loaded():
                return False
            self._loading = "release"  # keeps a load from starting while the memory is freed
        try:
            for model_id in sorted(self._rt.loaded()):
                self._unload(model_id)
        finally:
            with self._cond:
                self._loading = None
                self._cond.notify_all()
        return True

    def _unload(self, model_id: str) -> None:
        self._rt.unload(model_id)
        staged = self._staged.pop(model_id, None)
        if staged is not None:
            self._store.release(staged)

    def _prepare(self, entry: ManifestEntry) -> None:
        """Make `entry` the one loaded model. Called with the condition held and no other model in use."""
        if entry.model_id in self._rt.loaded():
            staged = self._staged.get(entry.model_id)
            if staged is None or not self._store.still_verified(staged):
                self._unload(entry.model_id)
                raise ModelRejected("identity_changed")
            return
        retired = self._staged.pop(entry.model_id, None)  # a forcibly interrupted worker may have lost its resident model
        if retired is not None:
            self._store.release(retired)
        for other in sorted(self._rt.loaded()):  # only the main and the quick model are ever loaded together; anything else replaces what was there
            if not self._stays_beside(self._entry(other), entry):
                self._unload(other)
        if not self._rt.loaded():
            self._make_room(entry)
        staged = self._store.stage(self._store.verify_for_load(entry.model_id))
        try:
            load_bounded = getattr(self._rt, "load_with_context", None)
            if callable(load_bounded):
                load_bounded(staged, min(self.context_tokens, entry.context_tokens))
            else:
                self._rt.load(staged)
            self._staged[entry.model_id] = staged
            if not self._store.still_verified(staged):
                raise ModelRejected("identity_changed")
        except BaseException:
            self._unload(entry.model_id)
            self._store.release(staged)
            raise

    def _needed(self, entry: ManifestEntry) -> int:
        return entry.resident_bytes + min(self.context_tokens, entry.context_tokens) * self._kv

    def _make_room(self, entry: ManifestEntry) -> None:
        if self._memory is None:
            return
        self._planner.reset()
        self.context_tokens = DEFAULT_CONTEXT  # every load starts from the full context; a shrink below lasts as long as this model stays loaded
        while (missing := self._needed(entry) - self._memory.available_bytes()) > 0:
            step = self._planner.next_step(missing).action
            if step in ("stop_background", "pause_background"):
                self.background_held = True  # running background inference sees this at its next piece of output and stops
            elif step == "evict_caches":
                self._evict()
            elif step == "shrink_context":
                self.context_tokens = max(self.MIN_CONTEXT, self.context_tokens // 2)
            else:  # reduced_profile: this model does not fit, the caller moves to the next one in the chain; refuse: there is none (the caller reports unavailable)
                raise RuntimeFailure("memory")
        self.background_held = False  # pressure relieved

    def _only_using(self, model_id: str) -> bool:
        return all(m == model_id for m, n in self._active.items() if n)

    def _entry(self, model_id: str) -> ManifestEntry:
        return self._store.entry(model_id)

    # -- answering -------------------------------------------------------------------------------------------------------------------------
    def set_host_background_hold(self, held: bool) -> None:
        """Host pressure is independent of the model's own admission budget."""
        with self._cond:
            self._host_background_hold = held

    def generate(self, context: ModelContext) -> ModelAnswer:
        """Generate an answer for a context using the route chosen from current signals."""
        signals = self._signals()
        pinned = pinned_mode()
        if pinned is not None and pinned != signals.mode:
            signals = replace(signals, mode=pinned)  # UC-L09: the task keeps the mode it was asked under; the owner's switch applies to the next task
        pinned_choice = pinned_model_choice()
        if pinned_choice is not None and pinned_choice != signals.choice:
            signals = replace(
                signals, choice=pinned_choice
            )  # UC-L09: the model choice the task was asked under is kept too; a later choice applies to the next task
        if signals.choice == "auto":  # PRD-4-06: Auto picks the model by the kind of question; an explicit choice never reads the kind
            kind = pinned_kind() or (self._kind_picker(context.question) if self._kind_picker is not None else self._named_kind(context, signals))
            signals = replace(signals, kind=kind if kind in model_route.KINDS else None)  # the model's own class, or none
        ordering = pinned_priority()
        if ordering is not None:
            signals = replace(signals, priority=ordering)
        route = self._router.route(signals)
        background = signals.priority == "background"
        if background and (self.background_held or self._host_background_hold or self._foreground_waiting()):
            raise ModelUnavailable("held")
        if not self._sched.acquire(signals.priority, timeout=30 if background else self.ASK_WAIT_SECONDS):
            raise ModelUnavailable("busy")
        try:
            return self._run(route, context, background)
        finally:
            self._sched.release(signals.priority)

    def _named_kind(self, context: ModelContext, signals: Signals) -> str | None:  # noqa: PLR0911 - explicit fail-closed gates keep routing optional
        """The kind a local model gives this question, or None. It may see the current request and earlier user questions, never passages, facts or prior answers.
        A model that cannot say leaves the default chain."""
        if not self._names_kinds or context.purpose not in ROUTED or signals.mode != "default" or (pinned_priority() or signals.priority) != "interactive":
            return None
        loaded = self._rt.loaded()
        if not loaded:
            return None  # cold start: load the primary once and let the planner understand the request; never load a second model just to classify it
        primary = self._router.route(replace(signals, kind=model_route.RESEARCH)).chain[0]
        quick = self._router.route(replace(signals, kind=model_route.QUICK)).chain[0]
        both = quick != primary and quick in loaded and primary in loaded
        swaps = quick != primary and self._load_seconds.get(primary, SWITCH_SECONDS + 1) <= SWITCH_SECONDS
        if primary in loaded and not (both or swaps):
            return None  # only the main model is loaded and it is slow to load back: keep it
        if (both or swaps) and (context.passages or context.facts or context.web):
            return None  # the owner's records are in hand: the main model reads them, whatever the question looks like
        # Cache only digests. Include prior user questions because "and last year?" can mean
        # different things in different conversations; prior answers and source content never enter the classifier.
        question_digest = hashlib.sha256(context.question.encode("utf-8")).hexdigest()
        history = tuple(question for question, _ in context.turns[-4:])
        history_digest = hashlib.sha256("\\0".join(history).encode("utf-8")).hexdigest()
        asked = (context.permit_id, question_digest, history_digest)
        with self._named_lock:
            if asked in self._named:
                self._named.move_to_end(asked)
                return self._named[asked]
        firsts = {self._router.route(replace(signals, kind=kind)).chain[0] for kind in model_route.KINDS}
        if len(firsts) < 2:  # noqa: PLR2004 - one model answers every kind: nothing to choose
            return None
        chain = self._router.route(signals).chain
        ready = [quick] if both else [model for model in chain if model in self._rt.loaded()] or [quick]
        if not self._sched.acquire("interactive", timeout=30):
            return None
        try:
            with partial_answers(None):  # one word for the router, never part of the answer the owner sees
                earlier = tuple((question, "") for question, _ in context.turns[-4:])
                route_context = replace(context, passages=(), facts=(), turns=earlier, web=(), purpose="route")
                reply = self._run(Route((ready[0],), "primary"), route_context, False)
            kind = model_route.parse_kind(reply.text)
        except ModelUnavailable:
            kind = None
        finally:
            self._sched.release("interactive")
        if kind is not None:  # a failed or malformed classification is retried next time
            with self._named_lock:
                self._named[asked] = kind
                self._named.move_to_end(asked)
                while len(self._named) > MAX_NAMED_ROUTE_CACHE:
                    self._named.popitem(last=False)
        return kind

    def _should_stop(self, background: bool) -> bool:
        """Polled by a running inference. Only background work ever yields."""
        return background and (self.background_held or self._host_background_hold or self._switchers > 0 or self._foreground_waiting())

    def _run_stop_check(self, context: ModelContext, background: bool) -> Callable[[], bool]:
        next_check = 0.0
        lost = False

        def stop() -> bool:
            nonlocal next_check, lost
            now = monotonic()
            if now >= next_check and not lost:
                next_check = now + 0.75
                lost = not context.lease_is_current()
            return lost or self._should_stop(background)

        return stop

    def _acquire_model(self, entry: ManifestEntry, background: bool, warm_only: bool) -> bool:
        """Wait (bounded) until nobody is using a different model, then make `entry` the loaded one and count this inference. Returns False, reserving
        nothing, when `warm_only` and the model is not loaded.

        The condition is held only to decide and to reserve or publish. The load itself (hashing and reading the model) runs without it, so a
        host-pressure update or another inference is not held behind a slow load. The reservation keeps every other model out while it runs, and
        `_loading` keeps two loads from overlapping."""
        model_id = entry.model_id
        with self._cond:
            if warm_only and model_id not in self._rt.loaded():
                return False  # optional work never hashes or loads a cold model ahead of an interactive request
            waiting = not self._only_using(model_id)
            if waiting and not background:
                self._switchers += 1  # tells a running background inference to stop
                self._cond.notify_all()
            try:
                if not self._cond.wait_for(partial(self._only_using, model_id), timeout=self.SWITCH_WAIT_SECONDS):
                    raise ModelUnavailable("busy")
            finally:
                if waiting and not background:
                    self._switchers -= 1
            if not self._cond.wait_for(lambda: self._loading is None, timeout=self.SWITCH_WAIT_SECONDS):
                raise ModelUnavailable("busy")
            self._used = monotonic()
            self._active[model_id] = self._active.get(model_id, 0) + 1  # reserved before the lock is released
            self._loading = model_id
        try:
            cold, started = model_id not in self._rt.loaded(), monotonic()
            self._prepare(entry)  # unlocked: only the reservation and the _loading marker keep other threads out
            if cold:
                self._load_seconds[model_id] = monotonic() - started
        except BaseException:
            with self._cond:
                self._active[model_id] -= 1
                self._loading = None
                self._cond.notify_all()
            raise
        with self._cond:  # publish: the loaded model is now usable by this reservation
            self._loading = None
            self._cond.notify_all()
        return True

    def _run(self, route: Route, context: ModelContext, background: bool) -> ModelAnswer:
        skipped: str | None = None  # why an earlier model in the chain was not used
        if background and self._warm_background_only:
            with self._cond:
                if not any(model in self._rt.loaded() for model in route.chain):
                    raise ModelUnavailable("held", "cold")  # nothing is loaded yet
        for position, model_id in enumerate(route.chain):
            context.revalidate()  # a failed primary never lends its earlier authorization to a fallback
            entry = self._entry(model_id)
            try:
                if not self._acquire_model(entry, background, warm_only=background and self._warm_background_only):
                    skipped = "fallback_model"
                    continue  # optional work never hashes or loads a cold model ahead of an interactive request
                context_tokens = min(self.context_tokens, entry.context_tokens)
                try:
                    context.revalidate()  # queue and model load can take long enough for the exact grant to change
                    given = _fitted(context, context_tokens)
                    answer = self._rt.complete(
                        model_id, given, context_tokens, self._run_stop_check(context, background)
                    )  # no reply cap: the runtime answers up to the model's context
                    context.revalidate()  # never return an answer grounded in a source that changed during inference
                finally:
                    with self._cond:
                        self._used = monotonic()
                        self._active[entry.model_id] -= 1
                        self._cond.notify_all()
            except Preempted:
                context.revalidate()  # a revoked source is not an ordinary scheduler yield
                raise ModelUnavailable("preempted") from None
            except (RuntimeFailure, ModelRejected) as error:
                skipped = "memory_fallback" if str(error) == "memory" else "fallback_model"
                continue
            main = {"research_deep": "deep_model", "primary": "primary_model"}.get(route.reason, "fallback_model")
            reason = (skipped or "fallback_model") if position else main  # a profile with no primary may start on an approved fallback
            self._routed(context, reason, entry)
            return replace(
                answer,
                trimmed=len(given.passages) < len(context.passages),
                identity=(entry.model_id, entry.role, entry.runtime),
                route_reason=reason,
                version=model_version(entry.upstream_revision),
            )
        self._routed(context, "model_refused", None)
        raise ModelUnavailable("no_model")

    def _routed(self, context: ModelContext, reason: str, entry: ManifestEntry | None) -> None:
        """One content-free `model.routed` event per answer: which model, in which role, and why (a closed vocabulary). Never a prompt, path or passage."""
        if self._log is None:
            return
        fields: dict[str, str] = {"reason_code": reason}
        if entry is not None:
            fields |= {"role": entry.role, "model_id": entry.model_id}
        self._log.emit("model.routed", "model", context.permit_id or new_id(), **fields)


__all__ = [
    "DEFAULT_CONTEXT",
    "MAX_CONCURRENCY",
    "MODES",
    "ORDER",
    "ROUTE_POLICY_VERSION",
    "DegradationPlanner",
    "DegradationStep",
    "Gateway",
    "MemoryProbe",
    "ModelRuntime",
    "Preempted",
    "Route",
    "Router",
    "RuntimeFailure",
    "Scheduler",
    "Signals",
    "partial_answer_sink",
    "partial_answers",
]  # fmt: skip
