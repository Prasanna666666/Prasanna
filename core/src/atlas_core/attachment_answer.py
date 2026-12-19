"""One ephemeral model question about an independently qualified and exact owner-selected attachment."""

from __future__ import annotations

import hashlib
import re
import uuid
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .answer import AnswerInput, build_envelope
from .attachment_review import REVIEW_DISPLAY_CHARS, ReviewedAttachment
from .errors import CoreError
from .evidence import StoredSource
from .gate import ModelGateway, ModelUnavailable, SourceLabels, answer_ephemeral_source, answer_ephemeral_sources, task_mode
from .policy import PURPOSE, PolicyEngine, PolicyViolation
from .rules import Rules, load_rules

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
        return self.source if source_id == self.source.source_id and self.authority() else None

    def grants_for(self, source_type: str) -> list[dict[str, Any]]:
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
            clock,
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


def answer_picked_text(
    text: str,
    original_sha256: str,
    question: str,
    authority: Callable[[], bool],
    model: ModelGateway,
    clock: Callable[[], datetime],
) -> dict[str, Any]:
    """The owner-selected text is the sole evidence, not a path or a durable document designation."""
    _check_reviewed_text(text, original_sha256)
    return _snapshot_quotes(text, original_sha256, question, authority, model, clock, provider=False)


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


def _snapshot_quotes(
    text: str,
    original_sha256: str,
    question: str,
    authority: Callable[[], bool],
    model: ModelGateway,
    clock: Callable[[], datetime],
    *,
    provider: bool,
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
    try:
        draft, context = answer_ephemeral_source(
            model,
            SourceLabels(private, rules),
            PolicyEngine(private, rules),
            rules,
            kind,
            query,
            _passages(source, query),
            clock,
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
    quotes = list(dict.fromkeys(cite["quote"] for cite in envelope["citations"] if cite.get("quote", "").strip()))
    if envelope["verification"]["status"] != "verified" or not quotes:
        return {"status": "not_verified", "original_sha256": original_sha256, "quotes": []}
    # Return only source-exact extracts. A generated paraphrase is not evidence that the underlying message says it.
    return {"status": "verified_quotes", "original_sha256": original_sha256, "quotes": quotes[:MAX_SECTIONS]}


@dataclass(frozen=True)
class _PrivatePair:
    document: _PrivateAttachment
    message: _PrivateAttachment

    def get(self, source_id: str) -> StoredSource | None:
        return self.document.get(source_id) or self.message.get(source_id)

    def grants_for(self, source_type: str) -> list[dict[str, Any]]:
        return self.document.grants_for(source_type) + self.message.grants_for(source_type)


def compare_provider_and_picked_text(  # noqa: PLR0913 - explicit independent originals and local policy dependencies
    message: str,
    mail_digest: str,
    document: str,
    document_digest: str,
    question: str,
    authority: Callable[[], bool],
    model: ModelGateway,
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
    return _compare_quotes(pair, query, kinds, {"document_sha256": document_digest, "mail_sha256": mail_digest}, authority, model, clock, rules)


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
    rules: Rules,
) -> dict[str, Any]:
    passages = [*_passages(pair.document.source, question)[:2], *_passages(pair.message.source, question)[:2]]
    try:
        draft, context = answer_ephemeral_sources(model, SourceLabels(pair, rules), PolicyEngine(pair, rules), rules, kinds, question, passages, clock)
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
