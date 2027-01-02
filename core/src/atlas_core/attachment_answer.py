"""One ephemeral model question about an independently qualified and exact owner-selected attachment."""

from __future__ import annotations

import hashlib
import math
import re
import uuid
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from difflib import SequenceMatcher
from typing import Any

from . import chat_plan
from .answer import AnswerInput, build_envelope
from .attachment_review import REVIEW_DISPLAY_CHARS, ReviewedAttachment
from .errors import CoreError
from .evidence import StoredSource
from .gate import (
    ContextBuilder,
    GatedModel,
    ModelGateway,
    ModelUnavailable,
    SourceLabels,
    answer_ephemeral_source,
    answer_ephemeral_sources,
    pinned_model_choice,
    task_mode,
    usage_numbers,
)
from .policy import PURPOSE, PolicyEngine, PolicyViolation
from .rules import Rules, load_rules

MAX_ATTACHMENT_SOURCES = 4
MAX_QUESTION = 400
_MAX_REVIEWED_TEXT_BYTES = 12_000
MAX_SECTIONS = 8
_MAX_BLOCK_CHARACTERS = 1_500
_MIN_WORD = 3
_MODEL_BUDGET_SECONDS = 80
_WORD = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass(frozen=True)
class _PrivateAttachment:
    source: StoredSource
    authority: Callable[[], bool]
    grant_id: str

    def get(self, source_id: str) -> StoredSource | None:
        """Return the source when the ID matches this attachment and the owner still has authority, else None."""
        return self.source if source_id == self.source.source_id and self.authority() else None

    def grants_for(self, source_type: str) -> list[dict[str, Any]]:
        """Return the current grant records for this attachment's source type, empty when authority has lapsed."""
        if source_type != self.source.source_type or not self.authority():
            return []
        return [{"grant_id": self.grant_id, "purpose": PURPOSE, "expires_at": None, "revoked": False, "max_sensitivity": self.source.sensitivity}]


def _only_this_attachment_rules(rules: Rules) -> Rules:
    kind = rules.attachment_type
    scope = dict(rules.raw)
    scope["limits"] = dict(rules.raw["limits"]) | {"token_seconds": _MODEL_BUDGET_SECONDS}
    scope["deferred"] = {name: decision for name, decision in rules.raw["deferred"].items() if name != kind}
    scope["disclosures"] = dict(rules.raw["disclosures"]) | {
        "attachments_not_searched_when_requested": [name for name in rules.raw["disclosures"]["attachments_not_searched_when_requested"] if name != kind]
    }
    return Rules(scope)


def _passages(source: StoredSource, question: str) -> list[dict[str, Any]]:
    terms = {word for word in _WORD.findall(question.casefold()) if len(word) >= _MIN_WORD}
    ranked = []
    for lo, block_end in source.blocks:
        hi = min(block_end, lo + _MAX_BLOCK_CHARACTERS, len(source.text))
        if hi <= lo:
            continue
        excerpt = source.text[lo:hi]
        overlap = len(terms & set(_WORD.findall(excerpt.casefold())))
        ranked.append((-overlap, lo, hi, excerpt))
    passages = []
    for _, lo, hi, excerpt in sorted(ranked)[:MAX_SECTIONS]:
        page = bisect_right(source.page_starts, lo)
        locator = {"kind": "page", "page": page} if page and (page == len(source.page_starts) or hi <= source.page_starts[page]) else {"kind": "span_only"}
        passages.append(
            {
                "text": excerpt,
                "evidence": {
                    "source_id": source.source_id,
                    "source_type": source.source_type,
                    "version_sha256": source.version_sha256,
                    "locator": locator,
                    "span": {"start": lo, "end": hi},
                },
            }
        )
    return passages


def _searched_source(source: StoredSource, context: Any, cited: int) -> dict[str, Any]:
    """PRD-4-06: what was searched in one attached source, as counts: its sections, how many were given to the model, and how many quotes were cited."""
    sections = sum(1 for lo, end in source.blocks if min(end, len(source.text)) > lo)
    return {"source_type": source.source_type, "sections": sections, "passages": len(context.passages), "cited": cited}


def _withhold_unverified_answer(envelope: dict[str, Any]) -> None:
    if envelope["verification"]["citation_failures"]:
        envelope["citations"] = []
    if envelope["verification"]["status"] != "verified":
        envelope["answer"] = "Atlas couldn’t verify an answer from the readable part of this attachment."
        envelope["verification"]["unproven_figures"] = []
        envelope["verification"]["unproven_dates"] = []


def answer_attachment_question(
    selected: ReviewedAttachment,
    question: str,
    authority: Callable[[], bool],
    model: ModelGateway,
    clock: Callable[[], datetime],
) -> dict[str, Any]:
    """Use only the selected attachment, not Mail, other sources, memory or web. No saved task or history entry."""
    query = question.strip()
    if not 1 <= len(query) <= MAX_QUESTION or not query.isprintable():
        raise CoreError("invalid_request")
    if not authority():
        raise CoreError("source_denied")
    extracted = selected.extracted
    if extracted is None or not extracted.text.strip():
        raise CoreError("not_found")
    rules = _only_this_attachment_rules(load_rules())
    kind = rules.attachment_type
    source = StoredSource(
        selected.evidence_id,
        kind,
        extracted.text[:REVIEW_DISPLAY_CHARS],
        page_starts=extracted.pages,
        blocks=extracted.blocks,
        sensitivity=rules.sensitivity_of(kind),
        form=selected.format.removeprefix("."),
    )
    private = _PrivateAttachment(source, authority, uuid.uuid4().hex)
    try:
        draft, context = answer_ephemeral_source(
            model,
            SourceLabels(private, rules),
            PolicyEngine(private, rules),
            rules,
            kind,
            query,
            _passages(source, query),
            clock=clock,
        )
        envelope = build_envelope(
            AnswerInput(
                uuid.uuid4().hex,
                draft.text,
                draft.citations,
                [kind],
                [],
                retrieved=[passage["evidence"] for passage in context.passages],
                truncated=context.truncated or len(extracted.text) > REVIEW_DISPLAY_CHARS,
                partial=selected.status != "extracted",
                language=draft.language,
            ),
            private,
            rules,
        )
    except PolicyViolation:
        raise CoreError("source_denied") from None
    except ModelUnavailable:
        raise CoreError("model_unavailable") from None
    if not authority():
        raise CoreError("source_denied")
    _withhold_unverified_answer(envelope)
    partial = selected.status != "extracted" or context.truncated or len(extracted.text) > REVIEW_DISPLAY_CHARS or len(source.blocks) > len(context.passages)
    state = "partial" if partial else "complete"
    envelope["coverage"] = {
        "state": state,
        "searched": 1,
        "total": 1,
        "pending": [{"category": "attachments", "count": 1}] if partial else [],
        "failed": [],
        "as_of": clock().isoformat(),
        "sources": [{"source_type": kind, "state": state, "searched": 1, "total": 1}],
    }
    sources = [_searched_source(source, context, len(envelope["citations"]))]
    # what was searched is said even when the runtime did not name its model
    envelope.update(_model_details(draft, sources) or {"activity": {"model_calls": 1, "model_searches": 0, "sources": sources}})
    return envelope


@dataclass(frozen=True)
class _PrivateSources:
    """A bounded set of separately labelled ephemeral sources under one live authority fence."""

    items: tuple[_PrivateAttachment, ...]

    def get(self, source_id: str) -> StoredSource | None:
        for item in self.items:
            source = item.get(source_id)
            if source is not None:
                return source
        return None

    def grants_for(self, source_type: str) -> list[dict[str, Any]]:
        return [grant for item in self.items for grant in item.grants_for(source_type)]


def _shared_sections(sources: Any, query: str) -> tuple[list[Any], bool]:
    """Each source's sections in turn, best first, until the limit; and whether any section was left out."""
    ranked = [_passages(source.source, query) for source in sources]
    taken = [0] * len(ranked)
    while sum(taken) < MAX_SECTIONS and any(count < len(found) for count, found in zip(taken, ranked, strict=True)):
        for i, found in enumerate(ranked):  # so none is left out and the rest fills up
            if taken[i] < len(found) and sum(taken) < MAX_SECTIONS:
                taken[i] += 1
    passages = [passage for found, count in zip(ranked, taken, strict=True) for passage in found[:count]]
    left_out = any(count < sum(end > start for start, end in source.source.blocks) for count, source in zip(taken, sources, strict=True))
    return passages, left_out


def answer_provider_message_with_attachments(
    text: str,
    original_sha256: str,
    attachments: tuple[dict[str, Any], ...],
    question: str,
    authority: Callable[[], bool],
    model: ModelGateway,
    clock: Callable[[], datetime],
) -> dict[str, Any]:
    """Answer from one selected email and its independently extracted attachments; keep every citation tied to its own source."""
    query = question.strip()
    if not 1 <= len(query) <= MAX_QUESTION or not query.isprintable():
        raise CoreError("invalid_request")
    if not authority():
        raise CoreError("source_denied")
    base = load_rules()
    mail_kind, attachment_kind = base.mail_index_source, base.attachment_type
    disclosure = dict(base.raw["disclosures"])
    disclosure["attachments_not_searched_when_requested"] = [
        kind for kind in disclosure["attachments_not_searched_when_requested"] if kind not in {mail_kind, attachment_kind}
    ]
    rules = Rules(
        dict(base.raw)
        | {
            "limits": dict(base.raw["limits"]) | {"token_seconds": _MODEL_BUDGET_SECONDS},
            "disclosures": disclosure,
        }
    )
    sources: list[_PrivateAttachment] = []
    if text.strip():
        sources.append(_pair_part(text, "email-" + original_sha256[:32], mail_kind, authority, rules))
    partial = False
    for index, item in enumerate(attachments[:4]):
        content = item.get("text")
        if not isinstance(content, str) or not content.strip():
            partial = True
            continue
        bounded = content[:_MAX_REVIEWED_TEXT_BYTES]
        partial = partial or bool(item.get("partial")) or bounded != content
        source = StoredSource(
            "mail-att-" + hashlib.sha256((original_sha256 + str(index)).encode()).hexdigest()[:32],
            attachment_kind,
            bounded,
            blocks=tuple((start, min(len(bounded), start + _MAX_BLOCK_CHARACTERS)) for start in range(0, len(bounded), _MAX_BLOCK_CHARACTERS)),
            sensitivity=rules.sensitivity_of(attachment_kind),
            title=item.get("name") if isinstance(item.get("name"), str) else None,
        )
        sources.append(_PrivateAttachment(source, authority, uuid.uuid4().hex))
    partial = partial or len(attachments) > MAX_ATTACHMENT_SOURCES
    if not sources:
        raise CoreError("not_found")
    collection = _PrivateSources(tuple(sources))
    kinds = tuple(dict.fromkeys(source.source.source_type for source in sources))
    passages, left_out = _shared_sections(sources, query)
    partial = partial or left_out
    try:
        draft, context = answer_ephemeral_sources(
            model, SourceLabels(collection, rules), PolicyEngine(collection, rules), rules, kinds, query, passages, clock=clock
        )
        envelope = build_envelope(
            AnswerInput(
                uuid.uuid4().hex,
                draft.text,
                draft.citations,
                list(kinds),
                [],
                retrieved=[passage["evidence"] for passage in context.passages],
                truncated=context.truncated or partial,
                partial=partial,
                language=draft.language,
            ),
            collection,
            rules,
        )
    except PolicyViolation:
        raise CoreError("source_denied") from None
    except ModelUnavailable:
        raise CoreError("model_unavailable") from None
    if not authority():
        raise CoreError("source_denied")
    if envelope["verification"]["citation_failures"]:
        envelope["citations"] = []
    if envelope["verification"]["status"] != "verified":
        envelope["answer"] = "Atlas couldn’t verify an answer from the readable email and attachment content."
    state = "partial" if partial or context.truncated else "complete"
    envelope["coverage"] = {
        "state": state,
        "searched": len(sources),
        "total": len(sources),
        "pending": [{"category": "attachments", "count": 1}] if partial else [],
        "failed": [],
        "as_of": clock().isoformat(),
        "sources": [
            {
                "source_type": kind,
                "state": state,
                "searched": sum(s.source.source_type == kind for s in sources),
                "total": sum(s.source.source_type == kind for s in sources),
            }
            for kind in kinds
        ],
    }
    details = [
        _searched_source(
            source.source, context, sum(1 for citation in envelope["citations"] if citation.get("evidence", {}).get("source_id") == source.source.source_id)
        )
        for source in sources
    ]
    envelope.update(_model_details(draft, details) or {"activity": {"model_calls": 1, "model_searches": 0, "sources": details}})
    return envelope


def answer_provider_message(
    text: str,
    original_sha256: str,
    question: str,
    authority: Callable[[], bool],
    model: ModelGateway,
    clock: Callable[[], datetime],
) -> dict[str, Any]:
    """Answer from one picked mail snapshot only. It never becomes a durable task, index, tool input, or memory."""
    return _snapshot_quotes(text, original_sha256, question, authority, model, clock, provider=True)


def answer_picked_text(  # noqa: PLR0913 - explicit short-lived text, authority, model, clock, choice and turns
    text: str,
    original_sha256: str,
    question: str,
    authority: Callable[[], bool],
    model: ModelGateway,
    clock: Callable[[], datetime],
    *,
    choice: str | None = None,
    turns: tuple[tuple[str, str], ...] = (),
    extracts: bool = False,
) -> dict[str, Any]:
    """The owner-selected text is the sole evidence, not a path or a durable document designation. `choice` is the owner's model choice ("auto" or a model id)
    the question is asked under (PRD-4-06); the reply names the model that wrote the answer and what was measured, never text.
    `extracts`: the caller shows only the exact extracts and rests no choice on the answer, so an unproven sentence around a proven extract is allowed."""
    _check_reviewed_text(text, original_sha256)
    with task_mode(None, choice=choice):
        return _snapshot_quotes(text, original_sha256, question, authority, model, clock, provider=False, turns=turns, extracts=extracts)


_ROUTE_REASONS = ("primary_model", "deep_model", "fallback_model", "memory_fallback")  # the closed gateway reasons the Details may name


_MAX_TOTAL_MS = 24 * 60 * 60 * 1000


def _elapsed_ms(started: datetime, ended: datetime) -> int | None:
    """The Core clock's span for one answer, or None when the clock did not move forward (then the Details say unavailable)."""
    ms = int((ended - started).total_seconds() * 1000)
    return ms if 0 <= ms <= _MAX_TOTAL_MS else None


def _model_details(draft: Any, sources: list[dict[str, Any]], total_ms: int | None = None) -> dict[str, Any]:
    """PRD-4-06: the model that wrote the answer (id, role, runtime, routing reason), its measured counts and the owner's choice. Counts and names only.
    `total_ms` is the question-to-answer span the Core measured; it is absent when not measured."""
    if getattr(draft, "identity", None) is None:
        return {}
    model = dict(zip(("model_id", "role", "runtime"), draft.identity, strict=True))
    if draft.route_reason in _ROUTE_REASONS:
        model["route_reason"] = draft.route_reason
    if getattr(draft, "version", None) is not None:
        model["version"] = draft.version  # PRD-4-06: the manifest revision that ran, closed form only
    activity: dict[str, Any] = {"model_calls": 1, "model_searches": 0, "sources": sources}
    activity.update(usage_numbers(draft.metrics or {}))
    if total_ms is not None:
        activity["total_ms"] = total_ms
    choice = pinned_model_choice()
    if isinstance(choice, str) and choice:
        activity["model_selection"] = "auto" if choice == "auto" else "owner"
        if choice != "auto":
            activity["selected_model"] = choice
    return {"model": model, "activity": activity}


_OFFLINE_SAMPLE_TEXT = "The Maple Lantern invoice total is 14.27 EUR."
_OFFLINE_SAMPLE_QUESTION = "What is the Maple Lantern invoice total in EUR?"
_OFFLINE_SAMPLE_TOTAL = re.compile(r"(?<![0-9.,])14\.27(?![0-9.,])")


def answer_offline_sample(
    current: Callable[[], bool],
    model: ModelGateway,
    clock: Callable[[], datetime],
) -> dict[str, Any]:
    """The first-run question uses only built-in sample evidence and the default local model."""
    snapshot = hashlib.sha256(_OFFLINE_SAMPLE_TEXT.encode()).hexdigest()
    with task_mode("default", priority="interactive"):
        result = answer_picked_text(_OFFLINE_SAMPLE_TEXT, snapshot, _OFFLINE_SAMPLE_QUESTION, current, model, clock)
    checked = next((quote for quote in result["quotes"] if _OFFLINE_SAMPLE_TOTAL.search(quote)), None)
    return {
        "status": "verified_quotes" if checked else "not_verified",
        "question": _OFFLINE_SAMPLE_QUESTION,
        "sample": _OFFLINE_SAMPLE_TEXT,
        "quotes": [checked] if checked else [],
    }


def _check_reviewed_text(text: str, digest: str) -> None:
    data = text.encode("utf-8")
    if len(data) > _MAX_REVIEWED_TEXT_BYTES or "\x00" in text or not text.strip() or hashlib.sha256(data).hexdigest() != digest:
        raise CoreError("invalid_request")


def _snapshot_quotes(  # noqa: PLR0913 - one bounded snapshot and its explicit ports
    text: str,
    original_sha256: str,
    question: str,
    authority: Callable[[], bool],
    model: ModelGateway,
    clock: Callable[[], datetime],
    *,
    provider: bool,
    turns: tuple[tuple[str, str], ...] = (),
    extracts: bool = False,
) -> dict[str, Any]:
    query = question.strip()
    if not 1 <= len(query) <= MAX_QUESTION or not query.isprintable():
        raise CoreError("invalid_request")
    if not authority():
        raise CoreError("source_denied")
    base = load_rules()
    rules = Rules(dict(base.raw) | {"limits": dict(base.raw["limits"]) | {"token_seconds": _MODEL_BUDGET_SECONDS}})
    kind = rules.mail_index_source if provider else rules.document_index_source
    blocks = tuple((start, min(len(text), start + _MAX_BLOCK_CHARACTERS)) for start in range(0, len(text), _MAX_BLOCK_CHARACTERS))
    source = StoredSource("snapshot-" + original_sha256[:32], kind, text, blocks=blocks, sensitivity=rules.sensitivity_of(kind))
    private = _PrivateAttachment(source, authority, uuid.uuid4().hex)
    started = clock()
    try:
        draft, context = answer_ephemeral_source(
            model,
            SourceLabels(private, rules),
            PolicyEngine(private, rules),
            rules,
            kind,
            query,
            _passages(source, query),
            clock=clock,
            turns=turns,
        )
        envelope = build_envelope(
            AnswerInput(
                uuid.uuid4().hex,
                draft.text,
                draft.citations,
                [kind],
                [],
                retrieved=[p["evidence"] for p in context.passages],
                truncated=context.truncated,
                # Attachments, HTML-only text, headers and the rest of the mailbox were not read.
                partial=True,
                language=draft.language,
            ),
            private,
            rules,
        )
    except PolicyViolation:
        raise CoreError("source_denied") from None
    except ModelUnavailable:
        raise CoreError("model_unavailable") from None
    if not authority():
        raise CoreError("source_denied")
    total_ms = _elapsed_ms(started, clock())  # PRD-4-06: the question-to-answer span, measured here; never estimated
    # The source was searched whether or not the answer verified, so its passage count is reported on both paths.
    sources = [_searched_source(source, context, len(envelope["citations"]))]
    quotes = list(dict.fromkeys(cite["quote"] for cite in envelope["citations"] if cite.get("quote", "").strip()))
    checked = envelope["verification"]
    unproven = any(checked[part] for part in ("unproven_figures", "unproven_dates", "citation_failures"))
    accepted = ("verified", "partially_verified") if extracts else ("verified",)  # a figure or date without proof still refuses either way
    if checked["status"] not in accepted or unproven or not quotes:
        return {"status": "not_verified", "original_sha256": original_sha256, "quotes": [], **({} if provider else _model_details(draft, sources, total_ms))}
    # Return only source-exact extracts. A generated paraphrase is not evidence that the underlying message says it.
    details = {} if provider else _model_details(draft, sources, total_ms)  # the owner's own file question only; the provider reply keeps its contract
    return {"status": "verified_quotes", "original_sha256": original_sha256, "quotes": quotes[:MAX_SECTIONS], **details}


@dataclass(frozen=True)
class _PrivatePair:
    document: _PrivateAttachment
    message: _PrivateAttachment

    def get(self, source_id: str) -> StoredSource | None:
        """Return the source with this ID from the document or message store."""
        return self.document.get(source_id) or self.message.get(source_id)

    def grants_for(self, source_type: str) -> list[dict[str, Any]]:
        """Return the grant records for a source type from both the document and message stores."""
        return self.document.grants_for(source_type) + self.message.grants_for(source_type)


def compare_provider_and_picked_text(  # noqa: PLR0913 - explicit independent originals and local policy dependencies
    message: str,
    mail_digest: str,
    document: str,
    document_digest: str,
    question: str,
    authority: Callable[[], bool],
    model: ModelGateway,
    *,
    clock: Callable[[], datetime],
) -> dict[str, Any]:
    """Verify two separately picked snapshots through the existing policy and local model. Never search or send the file through the connector."""
    _check_reviewed_text(document, document_digest)
    query = question.strip()
    if not 1 <= len(query) <= MAX_QUESTION or not query.isprintable():
        raise CoreError("invalid_request")
    if not authority():
        raise CoreError("source_denied")
    base = load_rules()
    rules = Rules(dict(base.raw) | {"limits": dict(base.raw["limits"]) | {"token_seconds": _MODEL_BUDGET_SECONDS}})
    kinds = (rules.document_index_source, rules.mail_index_source)
    left = _pair_part(document, "file-" + document_digest[:32], kinds[0], authority, rules)
    right = _pair_part(message, "email-" + mail_digest[:32], kinds[1], authority, rules)
    pair = _PrivatePair(left, right)
    return _compare_quotes(pair, query, kinds, {"document_sha256": document_digest, "mail_sha256": mail_digest}, authority, model, clock, rules=rules)


def _pair_part(text: str, source_id: str, kind: str, authority: Callable[[], bool], rules: Rules) -> _PrivateAttachment:
    blocks = tuple((start, min(len(text), start + _MAX_BLOCK_CHARACTERS)) for start in range(0, len(text), _MAX_BLOCK_CHARACTERS))
    source = StoredSource(source_id, kind, text, blocks=blocks, sensitivity=rules.sensitivity_of(kind))
    return _PrivateAttachment(source, authority, uuid.uuid4().hex)


def _compare_quotes(  # noqa: PLR0913 - explicit proof dependencies
    pair: _PrivatePair,
    question: str,
    kinds: tuple[str, str],
    snapshots: dict[str, str],
    authority: Callable[[], bool],
    model: ModelGateway,
    clock: Callable[[], datetime],
    *,
    rules: Rules,
) -> dict[str, Any]:
    passages = [*_passages(pair.document.source, question)[:2], *_passages(pair.message.source, question)[:2]]
    try:
        draft, context = answer_ephemeral_sources(model, SourceLabels(pair, rules), PolicyEngine(pair, rules), rules, kinds, question, passages, clock=clock)
        proof = build_envelope(
            AnswerInput(
                uuid.uuid4().hex,
                draft.text,
                draft.citations,
                kinds,
                [],
                retrieved=[p["evidence"] for p in context.passages],
                truncated=context.truncated,
                partial=True,
                language=draft.language,
            ),
            pair,
            rules,
        )
    except PolicyViolation:
        raise CoreError("source_denied") from None
    except ModelUnavailable:
        raise CoreError("model_unavailable") from None
    if not authority():
        raise CoreError("source_denied")
    quotes: dict[str, list[str]] = {"document_quotes": [], "mail_quotes": []}
    if proof["verification"]["status"] == "verified":
        for citation in proof["citations"]:
            value = citation.get("quote", "")
            key = "document_quotes" if citation["evidence"]["source_type"] == kinds[0] else "mail_quotes"
            if value.strip() and value not in quotes[key]:
                quotes[key].append(value)
    if not all(quotes.values()):
        return snapshots | {"status": "not_verified", "document_quotes": [], "mail_quotes": []}
    return snapshots | {"status": "verified_quotes"} | {label: values[:2] for label, values in quotes.items()}


_MAX_OCR_PAGE = 10_000
_MAX_OCR_TEXT_BYTES = 12_000
_OCR_EVIDENCE = re.compile(r"att-[0-9a-f]{32}\Z")
_OCR_ENGINE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_OCR_DECISIONS = frozenset({"confirm", "correct"})


@dataclass(frozen=True)
class OcrDraft:
    """Recognised text of one attachment page, kept with its confidence and engine until the owner reviews it."""

    evidence_id: str
    page: int
    text: str
    confidence: float
    engine: str
    status: str = "pending_owner_review"


@dataclass(frozen=True)
class ConfirmedOcrText:
    """Only `review_ocr_draft` builds this, so an unreviewed draft cannot reach the model."""

    draft: OcrDraft
    text: str
    decision: str
    corrected_parts: tuple[dict[str, str], ...]


def _check_ocr_text(text: object) -> None:
    if not isinstance(text, str) or not text.strip() or "\x00" in text or len(text.encode("utf-8")) > _MAX_OCR_TEXT_BYTES:
        raise CoreError("invalid_request")


def record_ocr_draft(evidence_id: str, *, page: int, text: str, confidence: float, engine: str) -> OcrDraft:
    """Keep one recognised line's text with its page, recognition confidence (0 to 1) and the engine that produced it."""
    if not isinstance(evidence_id, str) or not _OCR_EVIDENCE.fullmatch(evidence_id):
        raise CoreError("invalid_request")
    if isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= _MAX_OCR_PAGE:
        raise CoreError("invalid_request")
    if isinstance(confidence, bool) or not isinstance(confidence, int | float) or not math.isfinite(confidence) or not 0 <= confidence <= 1:
        raise CoreError("invalid_request")
    if not isinstance(engine, str) or not _OCR_ENGINE.fullmatch(engine):
        raise CoreError("invalid_request")
    _check_ocr_text(text)
    return OcrDraft(evidence_id, page, text, float(confidence), engine)


def _changed_parts(recognised: str, confirmed: str) -> tuple[dict[str, str], ...]:
    before, after = recognised.split(), confirmed.split()
    return tuple(
        {"recognised": " ".join(before[i1:i2]), "confirmed": " ".join(after[j1:j2])}
        for tag, i1, i2, j1, j2 in SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
        if tag != "equal"
    )


def review_ocr_draft(draft: OcrDraft, *, decision: str, corrected_text: str | None = None) -> ConfirmedOcrText:
    """The owner confirms the recognised text as it is, or corrects it. Any other decision is refused."""
    if not isinstance(draft, OcrDraft) or decision not in _OCR_DECISIONS:
        raise CoreError("invalid_request")
    if decision == "confirm":
        if corrected_text is not None:
            raise CoreError("invalid_request")
        text = draft.text
    else:
        if corrected_text is None:
            raise CoreError("invalid_request")
        _check_ocr_text(corrected_text)
        text = corrected_text
    return ConfirmedOcrText(draft, text, decision, _changed_parts(draft.text, text))


def answer_confirmed_ocr(
    confirmed: ConfirmedOcrText,
    question: str,
    authority: Callable[[], bool],
    model: ModelGateway,
    clock: Callable[[], datetime],
) -> dict[str, Any]:
    """Answer only from the owner-confirmed text, and say which recognised parts the owner corrected."""
    if not isinstance(confirmed, ConfirmedOcrText):
        raise TypeError("owner review is required before recognised attachment text is answered")
    result = answer_picked_text(confirmed.text, hashlib.sha256(confirmed.text.encode("utf-8")).hexdigest(), question, authority, model, clock)
    draft = confirmed.draft
    return result | {
        "review": {
            "decision": confirmed.decision,
            "page": draft.page,
            "confidence": draft.confidence,
            "engine": draft.engine,
            "corrected_parts": list(confirmed.corrected_parts),
        }
    }


_PLAN_POLICY_SOURCE = {"web": "public_web"}  # the plan's name for a source whose policy name differs


@dataclass(frozen=True)
class _PlanSources:
    """The source names one Ask permits, granted only while the owner is still active. It holds no source: a planning call reads nothing."""

    names: tuple[str, ...]
    authority: Callable[[], bool]
    grant_id: str
    rules: Rules

    def get(self, _source_id: str) -> None:
        """Return None: this store never holds a source with the given ID."""
        return None

    def grants_for(self, source_type: str) -> list[dict[str, Any]]:
        """Return a grant record for each name this store offers while the owner still has authority."""
        if source_type not in self.names or not self.authority():
            return []
        return [
            {"grant_id": self.grant_id, "purpose": PURPOSE, "expires_at": None, "revoked": False, "max_sensitivity": self.rules.sensitivity_of(source_type)}
        ]


def plan_lookups(
    question: str,
    sources: tuple[str, ...],
    authority: Callable[[], bool],
    model: ModelGateway,
    clock: Callable[[], datetime],
    choice: str | None = None,
) -> dict[str, Any]:
    """CHAT-01: the local model proposes one lookup per source the Ask permits, from the question and the source names only (no passages),
    with the Core's planning instructions; chat_plan checks the reply. An unaccepted plan is reported with its reason code and no lookup."""
    query = question.strip()
    if not 1 <= len(query) <= MAX_QUESTION or not query.isprintable():
        raise CoreError("invalid_request")
    if not authority():
        raise CoreError("source_denied")
    base = load_rules()
    rules = Rules(dict(base.raw) | {"limits": dict(base.raw["limits"]) | {"token_seconds": _MODEL_BUDGET_SECONDS}})
    policy_names = tuple(_PLAN_POLICY_SOURCE.get(name, name) for name in sources)
    held = _PlanSources(policy_names, authority, uuid.uuid4().hex, rules)
    labels, policy = SourceLabels(held, rules), PolicyEngine(held, rules)
    try:
        now = clock()
        _, token = policy.decide(policy_names, now)
        if token is None or token.permitted != frozenset(policy_names):
            raise CoreError("source_denied")
        context = ContextBuilder(labels, rules).build(token, query, [], now, purpose="plan")
        context = replace(context, sources=tuple(sorted(sources)))  # the planner and chat_plan name the sources as the Ask does
        with task_mode(None, choice=choice):
            reply = GatedModel(model, labels, policy, clock).plan(token, context, clock())
    except PolicyViolation:
        raise CoreError("source_denied") from None
    except ModelUnavailable:
        raise CoreError("model_unavailable") from None
    if not authority():
        raise CoreError("source_denied")
    plan = chat_plan.validate(reply.text, sources, query)
    if not plan.proposed:
        return {"status": "not_planned", "reason": plan.reason, "lookups": []}
    return {"status": "planned", "reason": plan.reason, "lookups": [{"source": name, "query": plan.queries[name]} for name in sources if name in plan.queries]}
