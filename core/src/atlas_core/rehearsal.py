"""Owner-initiated, local-only conversation rehearsal (UC-064).

A session is ephemeral, bound to the current owner and exact selected source references.
It can ask the existing gated local model for simulated questions, feedback and editable
preparation suggestions. Neither the session nor the model output has an action port,
a search port, a memory write port or a network port. No actual counterpart is contacted.
"""

from __future__ import annotations

import re
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .attachment_answer import _pair_part
from .errors import CoreError
from .evidence import CitationError, SourceStore, StoredSource, resolve_stored
from .gate import ContextBuilder, ModelAnswer, ModelGateway, ModelUnavailable, SourceLabels, generate_authorized_context
from .policy import PermitToken, PolicyEngine, PolicyViolation
from .rules import Rules, load_rules

KINDS = ("interview", "negotiation", "difficult conversation")
MAX_GOAL = 500
MAX_REPLY = 1_000
MAX_FEEDBACK = 500
MAX_NOTES = 2_000
MAX_ROUNDS = 8  # simulated questions; a final separate coaching response follows the eighth reply
MAX_MODEL_CALLS = MAX_ROUNDS + 1
_MAX_REFS = 4
_MAX_SESSIONS = 4
_MAX_REVISION = 10_000
_MAX_CITATIONS = 16
_MAX_EXCERPT = 1_000
_MIN_QUOTE = 12  # a shorter exact match (e.g. one letter) is too weak to record as checked evidence
_MAX_REF_FIELD = 256
_MAX_OUTPUT = 2_400
_RECENT_ROUNDS = 2
_LIFETIME = timedelta(minutes=30)
_SECTIONS = re.compile(r"\A(?:ASK|QUESTION):\s*(.*?)\nFEEDBACK:\s*(.*?)\nNOTES:\s*(.*?)\Z", re.DOTALL)
_WRAP_SECTIONS = re.compile(r"\AFEEDBACK:\s*(.*?)\nNOTES:\s*(.*?)\Z", re.DOTALL)


@dataclass(frozen=True)
class PracticeSetup:
    """The setup of a practice session: its kind and the goal it works towards."""

    kind: str
    goal: str


@dataclass(frozen=True)
class PracticeEvidence:
    """A piece of evidence used in a practice session: its reference, an excerpt and a label."""

    reference: dict[str, Any]
    excerpt: str
    label: str


@dataclass(frozen=True)
class PracticeTurn:
    """One turn of a practice session: the question, the feedback and the draft notes."""

    question: str
    feedback: str
    draft_notes: str
    answer: str = ""
    adjustment: str = ""
    cited: tuple[PracticeEvidence, ...] = ()
    note_suggestions: str = ""


@dataclass(frozen=True)
class PracticeView:
    """The view of a practice session: its identifier, its revision and its setup."""

    session_id: str
    revision: int
    setup: PracticeSetup
    turns: tuple[PracticeTurn, ...]
    notes: str
    selected_evidence: tuple[PracticeEvidence, ...]
    finished: bool


@dataclass(frozen=True)
class _ScopedContext:
    token: PermitToken
    policy: PolicyEngine
    labels: SourceLabels
    store: SourceStore
    passages: tuple[dict[str, Any], ...]
    evidence: tuple[PracticeEvidence, ...]


def _text(value: object, limit: int, *, empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > limit or any(not c.isprintable() and c not in "\r\n\t" for c in value):
        raise CoreError("invalid_request")
    value = value.strip()
    if not value and not empty:
        raise CoreError("invalid_request")
    return value


def _setup(value: PracticeSetup) -> PracticeSetup:
    if value.kind not in KINDS:
        raise CoreError("invalid_request")
    return PracticeSetup(value.kind, _text(value.goal, MAX_GOAL))


def _reference_shape(reference: dict[str, Any]) -> bool:
    if not isinstance(reference, dict) or set(reference) != {"source_id", "source_type", "version_sha256", "locator", "span"}:
        return False
    if not all(isinstance(reference[k], str) and 1 <= len(reference[k]) <= _MAX_REF_FIELD for k in ("source_id", "source_type", "version_sha256")):
        return False
    span, locator = reference["span"], reference["locator"]
    return (
        isinstance(span, dict)
        and set(span) == {"start", "end"}
        and all(type(x) is int for x in span.values())
        and 0 <= span["start"] < span["end"] <= span["start"] + _MAX_EXCERPT
        and isinstance(locator, dict)
        and locator.get("kind") in ("span_only", "page", "block", "message_part")
    )


def _references(values: Sequence[dict[str, Any]]) -> tuple[dict[str, Any], ...]:
    if len(values) > _MAX_REFS or not all(_reference_shape(ref) for ref in values):
        raise CoreError("invalid_request")
    if any(ref in values[:index] for index, ref in enumerate(values)):
        raise CoreError("invalid_request")
    return tuple(deepcopy(values))


class _SelectedStore:
    """Only these explicitly selected original IDs, and only while their grants remain current."""

    def __init__(self, source: SourceStore, refs: Sequence[dict[str, Any]], current: Callable[[], bool]) -> None:
        self._source, self._ids, self._current = source, frozenset(ref["source_id"] for ref in refs), current

    def get(self, source_id: str) -> StoredSource | None:
        """Return a stored source by identifier, or None when it is unknown or no longer current."""
        if source_id not in self._ids or not self._current():
            return None
        found = self._source.get(source_id)
        return found if self._current() else None


def _exact_evidence(
    refs: Sequence[dict[str, Any]], store: SourceStore, labels: SourceLabels, token: PermitToken, now: datetime
) -> tuple[PracticeEvidence, ...]:
    items = []
    for ref in refs:
        source = store.get(ref["source_id"])
        if source is None or not token.allows_item(ref["source_type"], labels.of_source(source), now):
            raise CoreError("source_denied")
        try:
            excerpt = resolve_stored(ref, source)
        except (CitationError, KeyError, TypeError, ValueError):
            raise CoreError("source_denied") from None
        items.append(PracticeEvidence(deepcopy(ref), excerpt, source.title or source.source_type))
    return tuple(items)


_OPENING = "Simulate an imaginary"


def _prompt(setup: PracticeSetup, *, first: bool, final: bool) -> str:
    action = (
        "Begin a new role-play. Do not review a reply yet."
        if first
        else "Coach the owner's latest reply, honor their latest practice adjustment, and ask something you have not asked before."
    )
    if final:
        action += " This is the final reply; provide wrap-up feedback and preparation suggestions only. Do not ask another question."
    format_text = (
        "Write only these two sections, in this order: FEEDBACK: <wrap-up coaching>\nNOTES: <preparation suggestions>."
        if final
        else "Write only these three sections, in this order, and never repeat these instructions: "
        "ASK: <the one question the other person in the role-play now puts to the owner>\n"
        "FEEDBACK: <constructive suggestions, empty if first round>\nNOTES: <preparation suggestions>."
    )
    return (
        f"{_OPENING} {setup.kind} for the owner. {action} The goal is: {setup.goal}. "
        "Only use the selected passages as factual context. Do not invent personal facts, counterpart intentions or actual events. "
        "Offer constructive specific coaching based on the owner's own reply and short preparation suggestions. "
        "This is practice, not contact or impersonation. No actions, tools, additional lookups or promises. Use a hypothetical role, not a real person. "
        "Label generated content as suggestions, not factual claims. Cite exact supporting words from selected passages for preparation evidence; "
        "only checked excerpts can become evidence-backed preparation notes. " + format_text
    )


def _coach_sections(draft: ModelAnswer, *, final: bool) -> tuple[str, str, str]:
    if isinstance(draft.text, str) and _OPENING in draft.text:
        raise CoreError("model_unavailable")  # its own instructions, said back: never shown as a practice question
    match = (_WRAP_SECTIONS if final else _SECTIONS).fullmatch(draft.text.strip()) if isinstance(draft.text, str) and len(draft.text) <= _MAX_OUTPUT else None
    if match is None:
        raise CoreError("model_unavailable")
    try:
        if final:
            return "", _text(match[1], MAX_REPLY), _text(match[2], MAX_NOTES, empty=True)
        return _text(match[1], MAX_REPLY), _text(match[2], MAX_REPLY, empty=True), _text(match[3], MAX_NOTES, empty=True)
    except CoreError:
        raise CoreError("model_unavailable") from None


def _evidence_notes(cites: tuple[PracticeEvidence, ...], setup: PracticeSetup, selected: bool) -> str:
    """The editable starting note contains only owner-stated goal or whole checked quotations, never unchecked model prose."""
    if not selected:
        return "Your stated practice goal: " + setup.goal
    if not cites:
        return "No checked evidence was cited for these suggestions. Add your own preparation notes."
    rows: list[str] = []
    reserve = 100
    for cite in cites:
        row = f"Source {len(rows) + 1}: “{cite.excerpt}”"  # numbering stays contiguous over the rows actually shown
        if len("\n".join([*rows, row])) <= MAX_NOTES - reserve:
            rows.append(row)
    rest = len(cites) - len(rows)
    if rest:
        rows.append(f"{rest} further checked excerpt(s) shown in the evidence below, not copied here.")
    return "\n".join(rows)


def _cited(draft: ModelAnswer, evidence: tuple[PracticeEvidence, ...]) -> tuple[PracticeEvidence, ...]:
    """Never present a model citation as evidence unless it matches an explicitly selected exact span."""
    out: list[PracticeEvidence] = []
    if len(draft.citations) > _MAX_CITATIONS:
        raise CoreError("citation_failed")
    for cite in draft.citations:
        if not isinstance(cite, dict):
            raise CoreError("citation_failed")
        ref, quote = cite.get("evidence"), cite.get("quote")
        match = next((item for item in evidence if item.reference == ref), None)
        if match is None or not isinstance(quote, str) or not quote.strip() or quote not in match.excerpt:
            raise CoreError("citation_failed")
        if len(quote.strip()) < _MIN_QUOTE:
            continue
        cited = PracticeEvidence(deepcopy(match.reference), quote, match.label)
        if cited not in out:
            out.append(cited)
    return tuple(out)


class PracticeCoach:
    """The host passes its actual local gateway, source store and policy, not an arbitrary engine or tool adapter."""

    def __init__(self, sources: SourceStore, policy: PolicyEngine, model: ModelGateway, clock: Callable[[], datetime], *, rules: Rules | None = None) -> None:
        self.sources, self.policy, self.model, self.clock = sources, policy, model, clock
        self.rules = rules or load_rules()

    def start(self, setup: PracticeSetup, selected: Sequence[dict[str, Any]], owner_current: Callable[[], bool]) -> RehearsalSession:
        """Start a practice session with the setup and the selected sources, if the owner is still current."""
        session = RehearsalSession(self, setup, selected, owner_current)
        session.begin()
        return session


class RehearsalSession:
    """A bounded transient workspace. Hosts keep it private to the verified owner/chat and discard it on expiry or end."""

    def __init__(self, coach: PracticeCoach, setup: PracticeSetup, selected: Sequence[dict[str, Any]], owner_current: Callable[[], bool]) -> None:
        self._coach, self._setup, self._refs, self._owner_current = coach, _setup(setup), _references(selected), owner_current
        self._session_id, self._revision = uuid.uuid4().hex, 0
        self._expires = coach.clock() + _LIFETIME
        self._turns: tuple[PracticeTurn, ...] = ()
        self._notes, self._busy, self._active = "", False, True
        self._lock = threading.RLock()
        self._grants: Mapping[str, tuple[str, ...]] | None = None
        self._private = (
            None if self._refs else _pair_part(self._setup.goal, "practice-" + self._session_id, coach.rules.document_index_source, self._current, coach.rules)
        )

    def _current(self) -> bool:
        return self._active and self._owner_current() and self._coach.clock() < self._expires

    def _require_owner(self) -> None:
        if not self._current():
            raise CoreError("source_denied")

    def _selected_scope(self) -> _ScopedContext:
        coach, refs = self._coach, self._refs
        self._require_owner()
        types = tuple(dict.fromkeys(ref["source_type"] for ref in refs))
        moment = coach.clock()
        _, token = coach.policy.decide(types, moment, original_grants=self._grants)
        if token is None or token.permitted != frozenset(types):
            raise CoreError("source_denied")
        self._grants = dict(token.grants)

        def current() -> bool:
            return self._current() and coach.policy.revalidate(token, coach.clock())[0] == token.permitted

        store = _SelectedStore(coach.sources, refs, current)
        labels = SourceLabels(store, coach.rules)
        evidence = _exact_evidence(refs, store, labels, token, moment)
        passages = tuple({"evidence": deepcopy(item.reference), "text": item.excerpt} for item in evidence)
        if not current():
            raise CoreError("source_denied")
        return _ScopedContext(token, coach.policy, labels, store, passages, evidence)

    def _typed_scope(self) -> _ScopedContext:
        """Owner's typed scenario is the only selected context when no original is picked."""
        self._require_owner()
        private = self._private
        if private is None:
            raise CoreError("invalid_request")
        rules, now = self._coach.rules, self._coach.clock()
        source = private.source
        policy = PolicyEngine(private, rules)
        _, token = policy.decide((source.source_type,), now)
        if token is None:
            raise CoreError("source_denied")
        reference = {
            "source_id": source.source_id,
            "source_type": source.source_type,
            "version_sha256": source.version_sha256,
            "locator": {"kind": "span_only"},
            "span": {"start": 0, "end": len(source.text)},
        }
        labels = SourceLabels(private, rules)
        evidence = _exact_evidence((reference,), private, labels, token, now)
        return _ScopedContext(token, policy, labels, private, ({"evidence": reference, "text": source.text},), evidence)

    def _scope(self) -> _ScopedContext:
        return self._selected_scope() if self._refs else self._typed_scope()

    def _conversation(self, turns: tuple[PracticeTurn, ...]) -> tuple[tuple[str, str], ...]:
        """Only this practice's most recent rounds, never saved chat history or unselected memory."""
        return tuple(
            (
                f"Practice prompt: {turn.question}\nOwner's practice reply: {turn.answer}\nOwner's adjustment: {turn.adjustment}",
                f"Previous coaching suggestion (not a fact): {turn.feedback}",
            )
            for turn in turns[-_RECENT_ROUNDS:]
        )

    def _draft(self, scope: _ScopedContext, turns: tuple[PracticeTurn, ...], again: str) -> ModelAnswer:
        coach = self._coach
        try:
            context = ContextBuilder(scope.labels, coach.rules).build(
                scope.token,
                _prompt(self._setup, first=not turns, final=len(turns) >= MAX_ROUNDS) + again,
                scope.passages,
                coach.clock(),
                turns=self._conversation(turns),
            )
            if context.truncated:
                raise CoreError("invalid_request")
            draft = generate_authorized_context(coach.model, scope.labels, scope.policy, scope.token, context, coach.clock)
        except PolicyViolation:
            raise CoreError("source_denied") from None
        except ModelUnavailable:
            raise CoreError("model_unavailable") from None
        self._require_owner()
        return draft

    def _next(self, turns: tuple[PracticeTurn, ...]) -> PracticeTurn:
        scope, final = self._scope(), len(turns) >= MAX_ROUNDS
        draft = self._draft(scope, turns, "")
        question, feedback, suggestions = _coach_sections(draft, final=final)
        if question and any(question.casefold() == turn.question.casefold() for turn in turns):  # said once more, with the question it may not repeat
            draft = self._draft(scope, turns, f' The owner has already answered "{question}". ASK must go one step further into what the owner replied.')
            question, feedback, suggestions = _coach_sections(draft, final=final)
        cites = _cited(draft, scope.evidence)
        visible_cites = cites if self._refs else ()
        return PracticeTurn(
            question, feedback, _evidence_notes(visible_cites, self._setup, bool(self._refs)), cited=visible_cites, note_suggestions=suggestions
        )

    def _revision_check(self, expected: int) -> None:
        self._require_owner()
        if type(expected) is not int or expected != self._revision or self._busy or self._revision >= _MAX_REVISION:
            raise CoreError("conflict")

    def begin(self) -> None:
        """Mark the session as busy, after checking that the revision is still zero."""
        with self._lock:
            self._revision_check(0)
            self._busy = True
        try:
            turn = self._next(())
            with self._lock:
                self._scope()
                self._turns, self._notes, self._revision = (turn,), turn.draft_notes, 1
        finally:
            with self._lock:
                self._busy = False

    def view(self) -> PracticeView:
        """Return the current view of the practice session, requiring the owner."""
        with self._lock:
            self._require_owner()
            scope = self._scope()
            self._require_owner()
            return PracticeView(
                self._session_id,
                self._revision,
                self._setup,
                deepcopy(self._turns),
                self._notes,
                deepcopy(scope.evidence) if self._refs else (),
                len(self._turns) > MAX_ROUNDS,
            )

    def reply(self, expected: int, answer: str, adjustment: str = "") -> PracticeView:
        """Record the owner's reply and adjustment in the practice session, if the revision matches."""
        answer, adjustment = _text(answer, MAX_REPLY), _text(adjustment, MAX_FEEDBACK, empty=True)
        with self._lock:
            self._revision_check(expected)
            if not self._turns or len(self._turns) > MAX_ROUNDS or self._turns[-1].answer:
                raise CoreError("conflict")
            previous = self._turns[-1]
            turns = (
                *self._turns[:-1],
                PracticeTurn(previous.question, previous.feedback, previous.draft_notes, answer, adjustment, previous.cited, previous.note_suggestions),
            )
            self._busy = True
        try:
            updated = (*turns, self._next(turns))
            with self._lock:
                self._scope()  # never commit a round after the owner or its selected evidence vanished
                self._turns, self._revision = updated, self._revision + 1
                return self.view()
        finally:
            with self._lock:
                self._busy = False

    def edit_notes(self, expected: int, notes: str) -> PracticeView:
        """Replace the draft notes of the practice session, if the revision matches."""
        notes = _text(notes, MAX_NOTES, empty=True)
        with self._lock:
            self._revision_check(expected)
            self._scope()
            self._notes, self._revision = notes, self._revision + 1
            return self.view()

    def end(self, expected: int | None = None) -> None:
        """Drop all session text immediately. Host forgets the instance; no history, memory or send."""
        with self._lock:
            if not self._owner_current():
                raise CoreError("source_denied")
            if expected is not None and (type(expected) is not int or expected != self._revision):
                raise CoreError("conflict")
            self._active, self._turns, self._notes, self._refs, self._private = False, (), "", (), None
            self._setup = PracticeSetup("", "")
            self._grants = None


def view_payload(view: PracticeView) -> dict[str, Any]:
    """The typed 1.1 wire representation; no transport-specific objects or remembered facts."""

    def evidence(item: PracticeEvidence) -> dict[str, Any]:
        return {"reference": deepcopy(item.reference), "excerpt": item.excerpt, "label": item.label}

    turns = [
        {
            "question": turn.question,
            "feedback": turn.feedback,
            "draft_notes": turn.draft_notes,
            "answer": turn.answer,
            "adjustment": turn.adjustment,
            "cited": [evidence(item) for item in turn.cited],
            "note_suggestions": turn.note_suggestions,
        }
        for turn in view.turns
    ]
    return {
        "state": "active",
        "session": {
            "session_id": view.session_id,
            "revision": view.revision,
            "setup": {"kind": view.setup.kind, "goal": view.setup.goal},
            "turns": turns,
            "notes": view.notes,
            "selected_evidence": [evidence(item) for item in view.selected_evidence],
            "finished": view.finished,
        },
    }


class PracticeSessions:
    """One bounded transient practice per verified owner client; no disk or conversation writes."""

    def __init__(self, coach: PracticeCoach) -> None:
        self._coach = coach
        self._sessions: dict[str, RehearsalSession] = {}
        self._lock = threading.RLock()

    def _view(self, owner: str) -> PracticeView | None:
        session = self._sessions.get(owner)
        if session is None:
            return None
        try:
            return session.view()
        except CoreError:
            del self._sessions[owner]
            return None

    def view(self, owner: str) -> tuple[dict[str, Any], Callable[[], bool]]:
        """Return the owner's practice view and the check that the owner is still current."""
        with self._lock:
            view = self._view(owner)
        if view is None:
            return {"state": "idle"}, lambda: True
        return view_payload(view), lambda: self._still_current(owner, view)

    def _still_current(self, owner: str, expected: PracticeView) -> bool:
        with self._lock:
            view = self._view(owner)
            return view is not None and (view.session_id, view.revision) == (expected.session_id, expected.revision)

    def request(self, owner: str, body: dict[str, Any], owner_current: Callable[[], bool]) -> tuple[dict[str, Any], Callable[[], bool]]:
        """Handle a practice request for the owner, refusing if the owner is no longer current."""
        if not owner_current():
            raise CoreError("forbidden")
        operation = body["operation"]
        with self._lock:
            if operation == "start":
                return self._start(owner, body, owner_current)
            view = self._view(owner)
            if view is None or view.session_id != body["session_id"]:
                raise CoreError("not_found")
            session = self._sessions[owner]
        expected = body["revision"]
        if operation == "reply":
            result = session.reply(expected, body["answer"], body.get("adjustment", ""))
        elif operation == "notes":
            result = session.edit_notes(expected, body["notes"])
        elif operation == "end":
            session.end(expected)
            with self._lock:
                if self._sessions.get(owner) is session:
                    del self._sessions[owner]
            return {"state": "idle"}, lambda: True
        else:
            raise CoreError("invalid_request")
        return view_payload(result), lambda: self._still_current(owner, result)

    def _start(self, owner: str, body: dict[str, Any], owner_current: Callable[[], bool]) -> tuple[dict[str, Any], Callable[[], bool]]:
        # Purge expired/revoked sessions, cap the total even if several owner clients are enrolled.
        for client, session in tuple(self._sessions.items()):
            if not session._current():
                del self._sessions[client]
        self._view(owner)
        if owner in self._sessions or len(self._sessions) >= _MAX_SESSIONS:
            raise CoreError("conflict")
        session = self._coach.start(PracticeSetup(body["kind"], body["goal"]), body.get("selected", ()), owner_current)
        view = session.view()
        self._sessions[owner] = session
        return view_payload(view), lambda: self._still_current(owner, view)
