"""The only way to retrieve and the only way to reach a model: both need a PermitToken from the policy.

A retriever is called only for a source type the token allows, and what it returns is checked again. A model context is built only from passages
the token allows, and only a context built here can be given to a model.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Protocol

from .evidence import CitationError, SourceStore, StoredSource, resolve_stored
from .policy import PermissionRevoked, PermitToken, PolicyEngine, PolicyViolation
from .rules import Rules, load_rules
from .values import LanguageIn

_CONTEXT_MINT = object()


class Retriever(Protocol):
    """Retriever that searches source material for passages of one source type."""

    def search(self, source_type: str, query: str) -> Iterable[dict[str, Any]]:
        """Search source material for one source type and return the matching passages."""
        ...


class SourceLabels:
    """The trusted sensitivity of a passage. It is read from the source store (written by the side that stored the source, immutable per version) and NEVER from what a retriever
    returned: a retriever cannot make a sensitive item look less sensitive. An item whose source is unknown to the store, or whose source type disagrees with the one it claims,
    has no label, and an item without a label is never covered by any grant (it fails closed)."""

    def __init__(self, sources: SourceStore, rules: Rules | None = None) -> None:
        self._sources, self._rules = sources, rules or load_rules()

    def of(self, passage: dict[str, Any]) -> str | None:
        """Return the sensitivity label of the source a passage claims as evidence, or None when unknown."""
        claimed = passage["evidence"]
        source = self._sources.get(claimed["source_id"])
        if source is None or source.source_type != claimed["source_type"]:
            return None
        return self.of_source(source)

    def exact(self, passage: dict[str, Any]) -> str | None:
        """Resolve the claimed span against one current immutable snapshot and judge its label."""
        return self._exact_in(passage, self._sources.get(passage["evidence"]["source_id"]))

    def exact_batch(self, passages: Iterable[dict[str, Any]]) -> Iterator[str | None]:
        """Resolve each source once for this check. Do not keep a snapshot across checks or routes."""
        snapshots: dict[str, StoredSource | None] = {}
        for passage in passages:
            identifier = passage["evidence"]["source_id"]
            if identifier not in snapshots:
                snapshots[identifier] = self._sources.get(identifier)
            yield self._exact_in(passage, snapshots[identifier])

    def _exact_in(self, passage: dict[str, Any], source: StoredSource | None) -> str | None:
        ref = passage["evidence"]
        if source is None:
            return None
        try:
            text = resolve_stored(ref, source)
        except CitationError:
            return None
        # Older saved tasks deliberately retain references without passage text.
        if "text" in passage and passage["text"] != text:
            return None
        return self.of_source(source)

    def of_source(self, source: StoredSource) -> str | None:
        """Return the sensitivity label of a source, or None when the label is not recognised."""
        label = source.sensitivity or self._rules.sensitivity_of(source.source_type)
        return label if label in self._rules.raw["sensitivity_order"] else None


class ModelUnavailable(Exception):
    """The local model cannot answer right now."""


@dataclass(frozen=True)
class ModelAnswer:
    """What a model returns: text, the citations it claims (checked later, never trusted) and the language it found."""

    text: str
    citations: tuple[dict[str, Any], ...] = ()
    language: LanguageIn = field(default_factory=LanguageIn)
    identity: tuple[str, str, str] | None = None  # (model_id, role, runtime) of the model that produced it, set by the gateway; content-free
    route_reason: str | None = None  # closed gateway reason, not output from model text
    version: str | None = None  # PRD-4-06: the upstream revision pinned in the signed manifest for `identity`; None when not in the closed form
    metrics: Mapping[str, float] | None = field(default=None, compare=False)  # numbers the runtime measured for this call; None when it reports none
    trimmed: bool = False  # the model was given fewer passages than were found, because its context was short


MODEL_VERSION = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")  # PRD-4-06: the closed form a model version is shown in (the 1.1 ModelDescriptor pattern)


def model_version(value: object) -> str | None:
    """The manifest revision when it has the closed form; anything else is left out rather than shown or trimmed."""
    return value if isinstance(value, str) and MODEL_VERSION.match(value) else None


USAGE_COUNTS = ("input_tokens", "output_tokens", "first_token_ms", "generation_ms")
USAGE_RATES = ("tokens_per_second",)
_MAX_USAGE = 1 << 40


def usage_numbers(value: Any) -> dict[str, float]:
    """Only the known numeric fields, each a sane number. Anything else a runtime or a worker sends is dropped."""
    if not isinstance(value, Mapping):
        return {}
    out: dict[str, float] = {}
    for name in USAGE_COUNTS:
        number = value.get(name)
        if type(number) is int and 0 <= number <= _MAX_USAGE:
            out[name] = number
    for name in USAGE_RATES:
        rate = value.get(name)
        if isinstance(rate, (int, float)) and not isinstance(rate, bool) and 0 < rate <= _MAX_USAGE:
            out[name] = round(float(rate), 2)
    return out


PLANNING = ("plan", "agent_plan", "goal_step", "insight", "understand", "mail_reply")  # contexts that propose work and never see a passage


class ModelGateway(Protocol):
    """Model gateway that generates an answer from a model context."""

    def generate(self, context: ModelContext) -> ModelAnswer:
        """Generate an answer from a model context."""
        ...


_TASK_MODE: ContextVar[str | None] = ContextVar("atlas_task_mode", default=None)
_TASK_PRIORITY: ContextVar[str | None] = ContextVar("atlas_task_priority", default=None)
_TASK_CHOICE: ContextVar[str | None] = ContextVar("atlas_task_model_choice", default=None)
_TASK_KIND: ContextVar[str | None] = ContextVar("atlas_task_kind", default=None)


@contextmanager
def task_mode(mode: str | None, *, priority: str | None = None, choice: str | None = None, kind: str | None = None) -> Iterator[None]:
    """UC-L09: the model mode and model choice a task was asked under, for the model calls made inside this block. A task keeps what was selected when it was asked, so a
    switch by the owner applies to the next task only; a task asked before they were recorded (None) follows the selection made now."""
    token = _TASK_MODE.set(mode)
    ordering = _TASK_PRIORITY.set(priority)
    selected = _TASK_CHOICE.set(choice)
    kinded = _TASK_KIND.set(kind)
    try:
        yield
    finally:
        _TASK_KIND.reset(kinded)
        _TASK_CHOICE.reset(selected)
        _TASK_PRIORITY.reset(ordering)
        _TASK_MODE.reset(token)


def pinned_mode() -> str | None:
    """The mode the task being answered right now was asked under, or None outside a task (or for a task that recorded none)."""
    return _TASK_MODE.get()


def pinned_priority() -> str | None:
    """Return the priority pinned for the current task, or None when none is pinned."""
    return _TASK_PRIORITY.get()


def pinned_kind() -> str | None:
    """The question kind (`quick`, `research` or `long`) set by the caller for the model calls in this block (e.g. insight wording), or None to classify the question."""
    return _TASK_KIND.get()


def pinned_model_choice() -> str | None:
    """The model choice ("auto" or a model id) the task being answered was asked under, or None outside a task (or for a task that recorded none)."""
    return _TASK_CHOICE.get()


@dataclass
class ObservedGateway:
    """Model gateway that records each context it is given before passing it to the wrapped gateway."""

    gateway: ModelGateway
    seen: list[ModelContext] = field(default_factory=list)
    identities: list[tuple[str, str, str] | None] = field(default_factory=list)

    def generate(self, context: ModelContext) -> ModelAnswer:
        """Record the context and generate an answer through the wrapped gateway."""
        self.seen.append(context)
        answer = self.gateway.generate(context)
        self.identities.append(answer.identity)
        return answer


@dataclass(frozen=True)
class ModelContext:
    """The context sent to a model: the question and the passages it may use."""

    question: str
    passages: tuple[dict[str, Any], ...]
    truncated: bool
    permit_id: str = ""  # the authorisation this context was built under
    _mint: object = field(repr=False, default=None)
    _revalidate: Callable[[], None] | None = field(repr=False, default=None)
    _lease: Callable[[], None] | None = field(repr=False, default=None)
    purpose: str = "answer"  # "answer" writes the cited answer; "plan" proposes lookups and sees no passages
    sources: tuple[str, ...] = ()  # plan only: the source names the owner allows, so the planner can name them
    facts: tuple[str, ...] = ()  # PRD-P05: the owner's current saved facts that bear on the question
    turns: tuple[tuple[str, str], ...] = ()  # PRD-P04: earlier (question, answer) pairs of this conversation, oldest first
    today: str = ""  # the date the question is answered (or the plan made) on, so "next" and "this month" have a meaning
    windows: tuple[tuple[str, str], ...] = ()  # agent_plan only (DSK-02): the app windows of the owner's desktop session while it is on
    web_tool: bool = False  # the owner's "Internet for answers" is on: the answer may ask for web_lookup (offered only then)
    again: bool = False  # the first draft failed the Core's check: the model writes the answer once more
    notes: tuple[tuple[str, str], ...] = ()  # (role, what that specialist worked out from its own source): drafts for the writer, never evidence
    web: tuple[str, ...] = ()  # the web_lookup results so far, one line each, quoted by the model only as data
    coverage: str = ""  # per source, how much has been read, when not everything has (entries.read_line)

    def __post_init__(self) -> None:
        if self._mint is not _CONTEXT_MINT:
            raise PolicyViolation("context_not_built_by_gate")

    def revalidate(self) -> None:
        """Re-check the context is still allowed and raise an error if it is not."""
        if self._revalidate is not None:
            self._revalidate()

    def lease_is_current(self) -> bool:
        """A low-cost check for a running model: it does not read a source document."""
        if self._lease is None:
            return True
        try:
            self._lease()
        except PolicyViolation:
            return False
        return True


@dataclass(frozen=True)
class Retrieved:
    """Passages retrieved for a question, with the count of items left out as too sensitive."""

    passages: list[dict[str, Any]]
    excluded_sensitive: int = 0  # items left out because they are more sensitive than the grant covers
    searched_types: tuple[str, ...] = ()
    capped_types: tuple[str, ...] = ()  # PRD-Q09: source types whose search returned its full result limit, so more may exist and were not read


def _revalidate_source(policy: PolicyEngine, token: PermitToken, source_type: str, moment: datetime) -> None:
    """Re-check the grants immediately before a source is read: a revocation stops the next read."""
    current, denied = policy.revalidate(token, moment)
    if source_type not in current or denied:
        raise PermissionRevoked(denied)


def _at_result_limit(retriever: Retriever, source_type: str, returned: int) -> bool:
    limit = getattr(retriever, "result_limit", None)
    if callable(limit):  # one retriever over several indexes: each source has its own limit
        limit = limit(source_type)
    return limit is not None and returned >= limit


class GatedRetrieval:
    """Retrieval that fetches passages only from sources the grant allows."""

    def __init__(self, labels: SourceLabels) -> None:
        self._labels = labels

    def fetch(  # noqa: PLR0913 - the exact grant, clock and cancellable single-source restriction are explicit
        self,
        token: PermitToken,
        retriever: Retriever,
        query: str,
        now: datetime,
        policy: PolicyEngine | None = None,
        clock: Callable[[], datetime] | None = None,
        *,
        only: str | None = None,
        stopped: Callable[[], bool] | None = None,
    ) -> Retrieved:
        """Search each permitted source type. With a policy, the grants are re-checked immediately before EACH source is read (a revocation after the token was minted stops
        the next read), and items more sensitive than the grant covers are excluded and counted."""
        out: list[dict[str, Any]] = []
        excluded = 0
        searched: list[str] = []
        capped: list[str] = []
        types = token.permitted if only is None else token.permitted.intersection({only})
        for source_type in sorted(types):
            if stopped is not None and stopped():
                break
            moment = clock() if clock is not None else now
            if policy is not None:
                _revalidate_source(policy, token, source_type, moment)
            if not token.allows(source_type, moment):
                continue
            left_out, returned = self._read_source(token, retriever, source_type, query, only, stopped, moment, out)
            excluded += left_out
            if _at_result_limit(retriever, source_type, returned):
                capped.append(source_type)
            searched.append(source_type)
        return Retrieved(out, excluded, tuple(searched), tuple(capped))

    def _read_source(  # noqa: PLR0913 - one source's read, under the same token, clock and cancellation as fetch
        self,
        token: PermitToken,
        retriever: Retriever,
        source_type: str,
        query: str,
        only: str | None,
        stopped: Callable[[], bool] | None,
        moment: datetime,
        out: list[dict[str, Any]],
    ) -> tuple[int, int]:
        """Append the passages one source allows to ``out``. Returns (items left out as too sensitive, passages returned)."""
        excluded = 0
        returned = 0
        for passage in retriever.search(source_type, query):
            if stopped is not None and stopped():
                break
            if (only is not None and passage["evidence"]["source_type"] != only) or not token.allows(passage["evidence"]["source_type"], moment):
                raise PolicyViolation("retriever_returned_denied_source")
            returned += 0 if passage.get("derived") else 1  # a worked-out total has a place of its own, outside the source's limit
            if not token.allows_item(passage["evidence"]["source_type"], self._labels.of(passage), moment):
                excluded += 1
                continue
            out.append(passage)
        return excluded, returned


def _within_budget(passages: Sequence[dict[str, Any]], budget: int) -> list[dict[str, Any]]:
    """The passages that fit, in their given order. When not all fit, the sources take turns, so a long source never pushes another one out."""
    by_source: dict[str, list[int]] = {}
    for index, passage in enumerate(passages):
        by_source.setdefault(passage["evidence"]["source_type"], []).append(index)
    turns = sorted((turn, index) for indexes in by_source.values() for turn, index in enumerate(indexes))
    chosen: set[int] = set()
    used = 0
    for _, index in turns:
        size = len(passages[index]["text"])
        if used + size <= budget:
            chosen.add(index)
            used += size
    return [passage for index, passage in enumerate(passages) if index in chosen]


class ContextBuilder:
    """Build the model context from retrieved passages within the labels and rules."""

    def __init__(self, labels: SourceLabels, rules: Rules | None = None) -> None:
        self._labels, self._budget = labels, (rules or load_rules()).limit("context_chars")

    def build(  # noqa: PLR0913 - each part of the one model context is passed explicitly
        self,
        token: PermitToken,
        question: str,
        passages: Sequence[dict[str, Any]],
        now: datetime,
        purpose: str = "answer",
        *,
        facts: tuple[str, ...] = (),
        turns: tuple[tuple[str, str], ...] = (),
        windows: Sequence[tuple[str, str]] = (),
    ) -> ModelContext:
        """Build the model context from the question, passages and rules, keeping only what is allowed."""
        for passage in passages:
            if not token.allows_item(passage["evidence"]["source_type"], self._labels.of(passage), now):
                raise PolicyViolation("passage_not_permitted")
        kept = _within_budget(passages, self._budget)  # any passage left out is said so: truncated is carried to the answer's limitations
        names = tuple(sorted(token.permitted)) if purpose in PLANNING else ()
        today = now.date().isoformat() if purpose == "agent_plan" else f"{now:%A} {now.day} {now:%B %Y}"
        return ModelContext(
            question,
            tuple(kept),
            len(kept) < len(passages),
            token.permit_id,
            _CONTEXT_MINT,
            purpose=purpose,
            sources=names,
            facts=facts,
            turns=turns,
            today=today,
            windows=tuple(windows) if purpose == "agent_plan" else (),
        )


def goal_step_texts(reply: str, count: int) -> list[str]:
    """The model's next steps in goal order, "" where it gave none. The reply is a proposal: the caller checks every text."""
    try:
        data = json.loads(reply[reply.index("{") : reply.rindex("}") + 1])
        rows = {row["goal"]: " ".join(row["text"].split()) for row in data["suggestions"] if isinstance(row.get("text"), str)}
    except (ValueError, KeyError, TypeError, AttributeError):
        return [""] * count
    return [rows.get(number, "") for number in range(1, count + 1)]


class GatedModel:
    """The one door to a model. It re-checks the token, and (with a policy) the grants as they are now, so a model is never called under an expired, missing or revoked permission."""

    def __init__(self, model: ModelGateway, labels: SourceLabels, policy: PolicyEngine | None = None, clock: Callable[[], datetime] | None = None) -> None:
        self._model, self._labels, self._policy, self._clock = model, labels, policy, clock

    def plan(self, token: PermitToken, context: ModelContext, now: datetime) -> ModelAnswer:
        """The planning call: a context with a planning purpose and no passages, through the same door as every answer."""
        if context.purpose not in PLANNING:
            raise PolicyViolation("not_a_planning_context")
        return self.generate(token, context, now)

    def generate(self, token: PermitToken, context: ModelContext, now: datetime) -> ModelAnswer:
        """Generate an answer for a context under a permit, re-checking authority before and during the call."""

        def current() -> None:
            self._authorize(token, context, now)

        def lease() -> None:
            self._check_scope(token, context, now)

        current()
        result = self._model.generate(replace(context, _revalidate=current, _lease=lease))
        current()  # every gateway implementation, not just the built-in router, must pass the final handoff
        return result

    def _check_scope(self, token: PermitToken, context: ModelContext, now: datetime) -> datetime:
        moment = self._clock() if self._clock is not None else now
        if moment >= token.expires_at:
            raise PolicyViolation("token_expired")
        if context.permit_id != token.permit_id:
            raise PolicyViolation("context_built_under_another_authorisation")
        if self._policy is not None:
            current, denied = self._policy.revalidate(token, moment)
            if denied and any(p["evidence"]["source_type"] not in current for p in context.passages):
                raise PermissionRevoked(denied)
        return moment

    def _authorize(self, token: PermitToken, context: ModelContext, now: datetime) -> None:
        moment = self._check_scope(token, context, now)
        for passage, label in zip(context.passages, self._labels.exact_batch(context.passages), strict=True):
            # A valid source ID and a current grant alone do not authorize altered text or a stale version.
            if not token.allows_item(passage["evidence"]["source_type"], label, moment):
                raise PolicyViolation("passage_not_permitted")
        self._check_scope(token, context, moment)


def answer_ephemeral_source(  # noqa: PLR0913 - explicit short-lived source, policy, budget and clock
    model: ModelGateway,
    labels: SourceLabels,
    policy: PolicyEngine,
    rules: Rules,
    source_type: str,
    question: str,
    passages: Sequence[dict[str, Any]],
    *,
    clock: Callable[[], datetime],
    turns: tuple[tuple[str, str], ...] = (),
) -> tuple[ModelAnswer, ModelContext]:
    """One bounded verified-source answer through the same gate, without creating a durable task."""
    return answer_ephemeral_sources(model, labels, policy, rules, (source_type,), question, passages, clock=clock, turns=turns)


def answer_ephemeral_sources(  # noqa: PLR0913 - explicit short-lived sources, policy, budget and clock
    model: ModelGateway,
    labels: SourceLabels,
    policy: PolicyEngine,
    rules: Rules,
    source_types: tuple[str, ...],
    question: str,
    passages: Sequence[dict[str, Any]],
    *,
    clock: Callable[[], datetime],
    turns: tuple[tuple[str, str], ...] = (),
) -> tuple[ModelAnswer, ModelContext]:
    """Build one non-persistent context only while every explicitly selected source is eligible."""
    now = clock()
    _, token = policy.decide(source_types, now)
    if token is None or token.permitted != frozenset(source_types):
        raise PolicyViolation("passage_not_permitted")
    context = ContextBuilder(labels, rules).build(token, question, passages, now, turns=turns)
    if {passage["evidence"]["source_type"] for passage in context.passages} != set(source_types):
        raise PolicyViolation("passage_not_permitted")
    return generate_authorized_context(model, labels, policy, token, context, clock), context


def generate_authorized_context(
    model: ModelGateway,
    labels: SourceLabels,
    policy: PolicyEngine,
    token: PermitToken,
    context: ModelContext,
    clock: Callable[[], datetime],
) -> ModelAnswer:
    """Reuse an existing permit; never mint a fresh grant after evidence was read."""
    return GatedModel(model, labels, policy, clock).generate(token, context, clock())


def plan_for_task(model: ModelGateway, purpose: str, request: str) -> str:
    """UC-061 / UC-062: one planning call over the owner's own words and choices. No passage, source name, fact or earlier turn is carried,
    so no grant is used and nothing is read; the reply is a proposal the caller must check."""
    return model.generate(ModelContext(request, (), False, "", _CONTEXT_MINT, purpose=purpose)).text
