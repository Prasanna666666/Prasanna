"""PRD-P09: a recommendation cites checked evidence; a suggestion without it is unsupported; nothing is performed. SYNTHETIC source."""

from __future__ import annotations

from atlas_core.evidence import StoredSource, sha256_text
from atlas_core.recommendation import build

TEXT = "Invoice 42 is due on 2027-01-10. Pay the balance before then."
STORE_SOURCE = StoredSource("doc-invoice", "documents", TEXT)


class Store:
    def __init__(self, *sources: StoredSource) -> None:
        self.sources = {s.source_id: s for s in sources}

    def get(self, source_id: str) -> StoredSource | None:
        return self.sources.get(source_id)


def citation(start: int, end: int, version: str | None = None) -> dict:
    return {
        "evidence": {
            "source_id": "doc-invoice",
            "source_type": "documents",
            "version_sha256": version or sha256_text(TEXT),
            "locator": {"kind": "span_only"},
            "span": {"start": start, "end": end},
        }
    }


def test_a_suggestion_with_a_checked_citation_is_a_recommendation_with_its_evidence():
    out = build("Pay before the due date.", [citation(0, 36)], Store(STORE_SOURCE))
    assert out["kind"] == "recommendation"
    assert out["evidence"][0]["span"] == {"start": 0, "end": 36}
    assert out["refused_citations"] == []


def test_a_suggestion_without_any_citation_is_unsupported_and_never_a_recommendation():
    out = build("Pay it now.", [], Store(STORE_SOURCE))
    assert out["kind"] == "unsupported_suggestion"
    assert out["evidence"] == []


def test_a_stale_citation_does_not_support_the_suggestion_and_is_reported():
    out = build("Pay before the due date.", [citation(0, 36, version="0" * 64)], Store(STORE_SOURCE))
    assert out["kind"] == "unsupported_suggestion"
    assert out["refused_citations"] == ["stale"]


def test_a_suggested_action_is_only_a_proposal_that_needs_approval_and_nothing_is_performed():
    action = {"action": "send_mail", "payload": {"to": "x@example.invalid"}}
    out = build("Send the reminder.", [citation(0, 36)], Store(STORE_SOURCE), suggested_action=action)
    assert out["performed"] is False
    assert out["proposal"] == {"action": action, "needs_approval": True}
    unsupported = build("Send the reminder.", [], Store(STORE_SOURCE), suggested_action=action)
    assert "proposal" not in unsupported


def test_a_citation_without_an_evidence_block_is_refused_and_never_crashes_the_build():
    out = build("Pay before the due date.", [{"quote": "Pay"}], Store(STORE_SOURCE))
    assert out["kind"] == "unsupported_suggestion"
    assert out["refused_citations"] == ["malformed"]
