"""The model's skill calls inside a draft: a reply that is one skill call (skill_registry) is run, not shown; a call that cannot run is
replaced by an honest refusal. A bounded number of rounds, and a bounded number of new passages per round, keep the loop finite."""

from __future__ import annotations

from dataclasses import replace

from . import skill_registry, skills
from .gate import ModelAnswer

MAX_CALLS = 4  # rounds of skill calls per draft; the model is asked again after each
MAX_NEW_PASSAGES = 8  # passages one search may add to the draft's context
REFUSED_TEXT = "I could not look that up, so no answer was written."

_BUNDLE: skills.Bundle | None = None


def _bundle() -> skills.Bundle:
    global _BUNDLE  # noqa: PLW0603 - loaded once, after the manifest check
    if _BUNDLE is None:
        _BUNDLE = skills.load()
    return _BUNDLE


def parse_model_text(text: str) -> skill_registry.Call | None:
    """The skill call the model asked for, or None when the reply is an answer. A reply that looks like a call but cannot run returns
    None here and is refused by refused_answer when the loop ends: it is never shown as the answer."""
    try:
        return skill_registry.parse(text, _bundle())
    except skill_registry.CallRefused:
        return None


def looks_like_call(text: str) -> bool:
    """Return whether the text parses as a skill call; a refused parse counts as not a call."""
    try:
        skill_registry.parse(text, _bundle())
    except skill_registry.CallRefused as refused:
        return refused.code != "no_call"
    return True


def refused_answer(answer: ModelAnswer) -> ModelAnswer:
    """The answer shown when a skill call could not run: the refusal text, with no citations."""
    return replace(answer, text=REFUSED_TEXT, citations=())


__all__ = ["MAX_CALLS", "MAX_NEW_PASSAGES", "REFUSED_TEXT", "looks_like_call", "parse_model_text", "refused_answer"]
