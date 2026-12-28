"""PRD-4-06 / UC-L09 kind routing: the model names the kind of question, and the kind picks the local model under Auto.

A question is classed as `quick` (a short factual or chat question), `research` (it needs sources or several facts) or `long` (drafting, analysis or a
long question). The class is the model's own choice: the model is given the three options and the question, and its reply is accepted only when it is
exactly one of the option words. No keyword list, regex or word count decides the class here. When no class is given (no picker is wired, the model's
reply is not one option word, or the caller does not ask), the choice is `None` and the default Auto chain decides.

Under the owner's `auto` choice each class maps to a preferred everyday role; the first eligible local model with that role is used. An explicit owner
choice is always used alone and is never replaced by a class mapping (PRD-4-06: an explicit choice is the whole route). The deep tier is never mapped:
it stays an explicit owner choice or joins the automatic chain only through `models.auto_roles` with a passed evaluation.

This module never calls a model itself: the caller passes `ask(prompt) -> reply` and gets back a class or None. It never opens a network connection. The
question text is not stored or returned: the result is a class and a model id.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

QUICK, RESEARCH, LONG = "quick", "research", "long"
KINDS = (QUICK, RESEARCH, LONG)
ROUTE_KIND_VERSION = "2"  # 2: the kind is the model's own choice (was a keyword and word-count rule in version 1)

# the everyday role each class prefers, in order; `multimodal_fallback` is never used for text and `deep` is never mapped
KIND_ROLES: Mapping[str, tuple[str, ...]] = {
    QUICK: ("text_fallback", "primary"),
    RESEARCH: ("primary", "text_fallback"),
    LONG: ("primary", "text_fallback"),
}

KIND_OPTIONS = (
    f"{QUICK}: a short factual question or small talk that one answer can settle.",
    f"{RESEARCH}: a question that needs sources, several facts or a comparison.",
    f"{LONG}: a request to draft, rewrite or analyse, or a long or multi-part question.",
)


@dataclass(frozen=True)
class KindChoice:
    """The class a question was given, the model chosen for it (or None for the default Auto chain) and the closed reason."""

    kind: str | None
    model_id: str | None
    reason: str  # "owner_choice", "kind_mapping", "no_kind" (no class was given) or "no_mapping" (the default Auto chain decides)


MAX_EARLIER_QUESTION_CHARS = 320


def kind_prompt(question: str, earlier_questions: Sequence[str] = ()) -> str:
    """Classify the current request, using a bounded amount of earlier user text for follow-ups."""
    options = [f"- {option}" for option in KIND_OPTIONS]
    earlier = []
    for item in earlier_questions[-4:]:
        cleaned = " ".join(str(item).split())
        if cleaned:
            earlier.append(cleaned[:MAX_EARLIER_QUESTION_CHARS])

    prompt = [
        f"Classify the question below. Reply with exactly one word: {', '.join(KINDS)}."
    ]
    prompt.extend(options)
    prompt.append("")
    if earlier:
        prompt.append("Earlier user questions (context only; classify the current question, not these):")
        prompt.extend(f"- {item}" for item in earlier)
        prompt.append("")
    prompt.extend(("Current question:", question))
    return "\n".join(prompt)


def parse_kind(reply: object) -> str | None:
    """The class named in the model's reply, or None. Only a reply that is exactly one option word (case and surrounding punctuation ignored) counts."""
    if not isinstance(reply, str):
        return None
    word = reply.strip().strip(".!\"'`*").strip().lower()
    return word if word in KINDS else None


def classify(question: str, ask: Callable[[str], str] | None = None) -> str | None:
    """The class the model gives a question: `quick`, `research` or `long`, or None when nothing was asked or the reply is not an option word.

    `ask(prompt) -> reply` is the model, supplied by the caller. Without it nothing is decided here and the result is None.
    """
    if ask is None or not str(question or "").strip():
        return None
    return parse_kind(ask(kind_prompt(question)))


def choose(question: str, eligible: Sequence[Mapping[str, str]], choice: str = "auto", ask: Callable[[str], str] | None = None) -> KindChoice:
    """Pick the local model for a question.

    `eligible` is the list the app already filters (imported, verified, text-capable; deep only in Research mode), each item with `model_id` and `role`.
    `choice` is the owner's setting: `auto`, or one eligible model id. An explicit choice is returned as is, after checking it is eligible; it is never
    substituted, and a choice that is not eligible raises ValueError. `ask` is the model that names the class (see `classify`).
    """
    return choose_for_kind(classify(question, ask), eligible, choice)


def choose_for_kind(kind: str | None, eligible: Sequence[Mapping[str, str]], choice: str = "auto") -> KindChoice:
    """Same as `choose`, for a class already decided by the model (or None when no class was given). Never reads question text."""
    if kind is not None and kind not in KINDS:
        raise ValueError("unknown_kind")
    if choice != "auto":
        if choice not in {item.get("model_id") for item in eligible}:
            raise ValueError("model_not_eligible")
        return KindChoice(kind, choice, "owner_choice")
    if kind is None:
        return KindChoice(None, None, "no_kind")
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


__all__ = [
    "KINDS",
    "KIND_OPTIONS",
    "KIND_ROLES",
    "LONG",
    "QUICK",
    "RESEARCH",
    "ROUTE_KIND_VERSION",
    "KindChoice",
    "choose",
    "choose_for_kind",
    "classify",
    "kind_prompt",
    "parse_kind",
]
