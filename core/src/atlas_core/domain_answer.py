"""G-021 / PRD §10: the local model reads owner-authorised Finance or Health records, one domain per answer.

The caller passes owner-approved text lines (pasted, or rendered from the stored records the owner picked) for one restricted domain and the grant the owner made for exactly that domain. The
answer goes through the same gate as every other answer (`answer_ephemeral_source`): the policy must allow this domain under a current
grant at a ceiling that reaches the domain's restricted label, every passage is re-judged, and the model gets only a context the gate built.
Nothing is stored, indexed or saved as a task. A grant for another domain never opens this one (the grant is looked up per domain).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .answer import AnswerInput, build_envelope
from .attachment_answer import _passages, _withhold_unverified_answer
from .errors import CoreError
from .evidence import StoredSource
from .gate import ModelGateway, ModelUnavailable, SourceLabels, answer_ephemeral_source
from .policy import PURPOSE, PolicyEngine, PolicyViolation
from .records import Record, render
from .rules import load_rules

MAX_QUESTION = 500
MAX_LINE = 400


@dataclass(frozen=True)
class _DomainRecords:
    """One domain's approved lines, readable only while the owner's grant for that exact domain is still current."""

    source: StoredSource
    grant_id: str
    current_grant: Callable[[str], str | None]

    def _current(self) -> bool:
        return self.current_grant(self.source.source_type) == self.grant_id

    def get(self, source_id: str) -> StoredSource | None:
        """Return the source when the ID matches this answer and the owner is still authorised, else None."""
        return self.source if source_id == self.source.source_id and self._current() else None

    def grants_for(self, source_type: str) -> list[dict[str, Any]]:
        """Return the grant records for this source type, or an empty list when the owner is no longer authorised."""
        if source_type != self.source.source_type or not self._current():
            return []
        return [
            {
                "grant_id": self.grant_id,
                "purpose": PURPOSE,
                "expires_at": None,
                "revoked": False,
                "max_sensitivity": self.source.sensitivity,
            }
        ]


def stored_lines(ids: Sequence[str], records: Sequence[Record], entries: Sequence[dict[str, Any]]) -> list[str]:
    """One line per picked id, in the order picked: the stored record or medication entry with exactly that id. Raises `not_found` when any id
    is not stored in this domain and `conflict` when an id names more than one thing; nothing else is read into the answer."""
    found: dict[str, list[str]] = {identity: [] for identity in ids}
    for record in records:
        if record.record_id in found:
            found[record.record_id].append(f"date: {record.date}; " + "; ".join(render(record).split("\n")))
    for entry in entries:
        found[entry["id"]].append(f"medication entry; recorded at: {entry['recorded_at']}; name: {entry['name']}; note: {entry['note']}")
    if any(not rows for rows in found.values()):
        raise CoreError("not_found")
    if any(len(rows) > 1 for rows in found.values()):
        raise CoreError("conflict")
    return ["".join(c if c.isprintable() else " " for c in f"record id: {identity}; {found[identity][0]}") for identity in ids]


def _source_from_lines(domain: str, lines: Sequence[str], rules: Any) -> tuple[StoredSource, bool]:
    """The approved lines as one ephemeral source, and whether any were cut (count or length): disclosed as truncated, never silent."""
    nonblank = [line.strip() for line in lines if line.strip()]
    kept = nonblank[:200]
    if not kept:
        raise CoreError("not_found")
    cut = len(nonblank) > len(kept)
    text, blocks, cursor = "", [], 0
    for line in kept:
        cut = cut or len(line) > MAX_LINE
        part = line[:MAX_LINE]
        blocks.append((cursor, cursor + len(part)))
        text += part + "\n"
        cursor += len(part) + 1
    source = StoredSource(
        f"{domain}-{uuid.uuid4().hex}",
        domain,
        text,
        blocks=tuple(blocks),
        sensitivity=rules.sensitivity_of(domain),
    )
    return source, cut


def _number_locators(source: StoredSource, passages: list[dict[str, Any]]) -> None:
    starts = {lo: index for index, (lo, _) in enumerate(source.blocks)}
    for passage in passages:
        passage["evidence"]["locator"] = {"kind": "block", "block": starts[passage["evidence"]["span"]["start"]]}


def _answer_envelope(  # noqa: PLR0913 - the question, source, passages, gate and clock are each needed
    domain: str,
    query: str,
    source: StoredSource,
    cut: bool,
    passages: list[dict[str, Any]],
    private: Any,
    rules: Any,
    model: ModelGateway,
    clock: Callable[[], datetime],
) -> dict[str, Any]:
    """Ask the model over the source and build the answer envelope. Model and policy failures are raised as codes."""
    try:
        draft, context = answer_ephemeral_source(
            model,
            SourceLabels(private, rules),
            PolicyEngine(private, rules),
            rules,
            domain,
            query,
            passages,
            clock=clock,
        )
        return build_envelope(
            AnswerInput(
                uuid.uuid4().hex,
                draft.text,
                draft.citations,
                [domain],
                [],
                retrieved=[passage["evidence"] for passage in context.passages],
                truncated=context.truncated or cut or len(source.blocks) > len(context.passages),  # lines the model was not given
                partial=False,
                language=draft.language,
            ),
            private,
            rules,
        )
    except ModelUnavailable:
        raise CoreError("model_unavailable") from None


def answer_domain_question(
    domain: str,
    lines: Sequence[str],
    question: str,
    current_grant: Callable[[str], str | None],
    model: ModelGateway,
    clock: Callable[[], datetime],
    *,
    numbered: bool = False,
) -> dict[str, Any]:
    """With `numbered`, each citation's locator is the block (line) index, so a picked record is named by its position. Answer one question from one restricted domain's approved lines. Raises `source_denied` for any missing, revoked or changed grant."""
    rules = load_rules()
    if not rules.is_restricted(domain):
        raise CoreError("invalid_request")
    query = question.strip()
    if not 1 <= len(query) <= MAX_QUESTION or not query.isprintable():
        raise CoreError("invalid_request")
    grant_id = current_grant(domain)
    if not grant_id:
        raise CoreError("source_denied")
    source, cut = _source_from_lines(domain, lines, rules)
    private = _DomainRecords(source, grant_id, current_grant)
    passages = _passages(source, query)
    if numbered:
        _number_locators(source, passages)
    try:
        envelope = _answer_envelope(domain, query, source, cut, passages, private, rules, model, clock)
    except PolicyViolation:
        raise CoreError("source_denied") from None
    except ModelUnavailable:
        raise CoreError("model_unavailable") from None
    if current_grant(domain) != grant_id:
        raise CoreError("source_denied")
    _withhold_unverified_answer(envelope)
    return envelope
