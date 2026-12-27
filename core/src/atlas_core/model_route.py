"""PRD-4-06 / UC-L09 kind routing: a fixed, deterministic choice of local model by the kind of question.

A question is classed as `quick` (a short factual or chat question), `research` (it needs sources or several facts) or `long` (drafting, analysis or a
long question). Under the owner's `auto` choice each class maps to a preferred everyday role; the first eligible local model with that role is used. When
no eligible model has the mapped role, the choice falls back to the default Auto chain (`None`). An explicit owner choice is always used alone and is never
replaced by a class mapping (PRD-4-06: an explicit choice is the whole route). The deep tier is never mapped: it stays an explicit owner choice or joins the
automatic chain only through `models.auto_roles` with a passed evaluation.

The classifier reads the question text, so it lives here and not in `intelligence.Signals`, which only receives its closed output. It never calls a model and
never opens a network connection. The question text is not stored or returned: the result is a class and a model id.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

QUICK, RESEARCH, LONG = "quick", "research", "long"
KINDS = (QUICK, RESEARCH, LONG)
ROUTE_KIND_VERSION = "1"

# the everyday role each class prefers, in order; `multimodal_fallback` is never used for text and `deep` is never mapped
KIND_ROLES: Mapping[str, tuple[str, ...]] = {
    QUICK: ("text_fallback", "primary"),
    RESEARCH: ("primary", "text_fallback"),
    LONG: ("primary", "text_fallback"),
}

LONG_WORDS = 60  # a question of more words than this is treated as long
_LONG = re.compile(
    r"\b(draft|write|rewrite|compose|essay|report|letter|email|plan|analy[sz]e|analysis|outline|summari[sz]e|proposal|article|story|explain in detail|step by step)\b"
)
_RESEARCH = re.compile(
    r"\b(source|sources|cite|citation|citations|according to|research|look up|find out|latest|news|compare|comparison|versus|vs|evidence|study|studies|reference)\b"
)


@dataclass(frozen=True)
class KindChoice:
    """The class a question was given, the model chosen for it (or None for the default Auto chain) and the closed reason."""

    kind: str
    model_id: str | None
    reason: str  # "owner_choice", "kind_mapping", or "no_mapping" (the default Auto chain decides)


def classify(question: str) -> str:
    """Return `quick`, `research` or `long` for a question. Deterministic; the same text always gives the same class.

    Order: a drafting or analysis request is `long` first, then a request that needs sources or several facts is `research`, then a question of more than
    LONG_WORDS words is `long`, and anything else is `quick`.
    """
    text = " ".join(str(question or "").lower().split())
    if _LONG.search(text):
        return LONG
    if _RESEARCH.search(text) or text.count("?") >= 3:
        return RESEARCH
    if len(text.split()) > LONG_WORDS:
        return LONG
    return QUICK


def choose(question: str, eligible: Sequence[Mapping[str, str]], choice: str = "auto") -> KindChoice:
    """Pick the local model for a question.

    `eligible` is the list the app already filters (imported, verified, text-capable; deep only in Research mode), each item with `model_id` and `role`.
    `choice` is the owner's setting: `auto`, or one eligible model id. An explicit choice is returned as is, after checking it is eligible; it is never
    substituted, and a choice that is not eligible raises ValueError.
    """
    return choose_for_kind(classify(question), eligible, choice)


def choose_for_kind(kind: str, eligible: Sequence[Mapping[str, str]], choice: str = "auto") -> KindChoice:
    """Same as `choose`, for a kind already decided (e.g. insight wording, which is always `quick` or `research`). Never reads question text."""
    if kind not in KINDS:
        raise ValueError("unknown_kind")
    if choice != "auto":
        if choice not in {item.get("model_id") for item in eligible}:
            raise ValueError("model_not_eligible")
        return KindChoice(kind, choice, "owner_choice")
    by_role: dict[str, list[str]] = {}
    for item in eligible:
        role, model_id = item.get("role"), item.get("model_id")
        if role == "deep" or not isinstance(model_id, str) or not isinstance(role, str):
            continue  # the deep tier is never mapped
        by_role.setdefault(role, []).append(model_id)
    for role in KIND_ROLES[kind]:
        if by_role.get(role):
            return KindChoice(kind, sorted(by_role[role])[0], "kind_mapping")
    return KindChoice(kind, None, "no_mapping")


__all__ = ["KINDS", "KIND_ROLES", "LONG", "LONG_WORDS", "QUICK", "RESEARCH", "ROUTE_KIND_VERSION", "KindChoice", "choose", "choose_for_kind", "classify"]
