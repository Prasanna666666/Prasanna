"""G-021 / PRD §10: the local model reads owner-authorised Finance or Health records, one domain per answer.

The caller passes owner-approved, redacted text lines for one restricted domain and the grant the owner made for exactly that domain. The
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
        return self.source if source_id == self.source.source_id and self._current() else None

    def grants_for(self, source_type: str) -> list[dict[str, Any]]:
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


def answer_domain_question(
    domain: str,
    lines: Sequence[str],
    question: str,
    current_grant: Callable[[str], str | None],
    model: ModelGateway,
    clock: Callable[[], datetime],
) -> dict[str, Any]:
    """Answer one question from one restricted domain's approved lines. Raises `source_denied` for any missing, revoked or changed grant."""
    rules = load_rules()
    if not rules.is_restricted(domain):
        raise CoreError("invalid_request")
    query = question.strip()
    if not 1 <= len(query) <= MAX_QUESTION or not query.isprintable():
        raise CoreError("invalid_request")
    grant_id = current_grant(domain)
    if not grant_id:
        raise CoreError("source_denied")
    nonblank = [line.strip() for line in lines if line.strip()]
    kept = nonblank[:200]
    if not kept:
        raise CoreError("not_found")
    cut = len(nonblank) > len(kept)  # lines the answer never saw: disclosed as truncated, never silent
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
    private = _DomainRecords(source, grant_id, current_grant)
    try:
        draft, context = answer_ephemeral_source(
            model,
            SourceLabels(private, rules),
            PolicyEngine(private, rules),
            rules,
            domain,
            query,
            _passages(source, query),
            clock,
        )
        envelope = build_envelope(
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
    except PolicyViolation:
        raise CoreError("source_denied") from None
    except ModelUnavailable:
        raise CoreError("model_unavailable") from None
    if current_grant(domain) != grant_id:
        raise CoreError("source_denied")
    _withhold_unverified_answer(envelope)
    return envelope
