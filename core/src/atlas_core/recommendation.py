"""PRD-P09 (DECISIONS 20 Dec 2026): a recommendation is a suggested next step, choice or conclusion that cites evidence.

A suggestion with no citation that checks is shown as an unsupported suggestion, never as a recommendation. A recommendation
never performs an action: any action it suggests is returned as a proposal that still needs the approval rules of PRD §4.4.
Every citation is checked deterministically against the stored source version (evidence.check_citation). Nothing here calls a model.
"""

from __future__ import annotations

from typing import Any

from .evidence import CitationError, SourceStore, check_citation

KINDS = ("recommendation", "unsupported_suggestion")


def build(text: str, citations: list[dict[str, Any]], store: SourceStore, *, suggested_action: dict[str, Any] | None = None) -> dict[str, Any]:
    """A recommendation if at least one citation checks; otherwise an unsupported suggestion. The action is never performed here."""
    checked: list[dict[str, Any]] = []
    refused: list[str] = []
    for citation in citations:
        try:
            check_citation(citation, store)
        except CitationError as error:
            refused.append(error.reason)
        else:
            checked.append(citation["evidence"])
    kind = "recommendation" if checked else "unsupported_suggestion"
    out: dict[str, Any] = {"kind": kind, "text": text, "evidence": checked, "refused_citations": refused, "performed": False}
    if suggested_action is not None and kind == "recommendation":
        out["proposal"] = {"action": suggested_action, "needs_approval": True}  # PRD §4.4: approval, bound to the exact payload, single-use
    return out
