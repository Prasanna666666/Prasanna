"""Find declared terms in text the owner supplied; never certify a food as suitable."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from .vocabulary import load as vocabulary_load

MAX_TEXT = 2_000
# An intentionally small maintained vocabulary. Terms are signals for review,
# not translations of entire labels or proof of the ingredient's origin.
TERMS = vocabulary_load("ingredient_terms", "dict_tuples")
JAPANESE = vocabulary_load("ingredient_japanese", "dict_tuples")
# Selected label terms, not an allergen list. See the language editions of EU 1169/2011, Annex II, for egg, fish and milk examples.
ADDITIONAL_EUROPEAN = vocabulary_load("ingredient_additional_european", "dict_tuples")
TERMS = {group: tuple(dict.fromkeys((*terms, *JAPANESE[group], *ADDITIONAL_EUROPEAN[group]))) for group, terms in TERMS.items()}
LANGUAGES = vocabulary_load("ingredient_languages", "tuple")


def _word(char: str) -> bool:
    # Combining marks are part of words in scripts such as Devanagari.
    return char.isalnum() or unicodedata.category(char).startswith("M")


def _occurs(text: str, pattern: re.Pattern[str], unspaced: bool = False) -> bool:
    if unspaced:
        return pattern.search(text) is not None
    return any(
        (match.start() == 0 or not _word(text[match.start() - 1])) and (match.end() == len(text) or not _word(text[match.end()]))
        for match in pattern.finditer(text)
    )


def _normalise(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def _pattern(term: str) -> re.Pattern[str]:
    return re.compile(r"[\s-]+".join(re.escape(part) for part in _normalise(term).split()))


_WORDS = {category: {term: _pattern(term) for term in terms} for category, terms in TERMS.items()}


def check_label(text: str, exclusions: list[str]) -> dict[str, Any]:
    """Only matched dictionary terms are returned; no freeform label is retained or echoed."""
    if len(text) > MAX_TEXT or not text.strip() or any(unicodedata.category(char) == "Cc" and char not in "\r\n\t" for char in text):
        raise ValueError("invalid_label")
    if not exclusions or len(exclusions) != len(set(exclusions)) or set(exclusions) - TERMS.keys():
        raise ValueError("invalid_exclusions")
    normalized = _normalise(text)
    hits = [
        {"category": group, "terms": [term for term, pattern in _WORDS[group].items() if _occurs(normalized, pattern, term in JAPANESE[group])]}
        for group in sorted(exclusions)
    ]
    matches = [hit for hit in hits if hit["terms"]]
    return {"state": "review_matches" if matches else "no_supported_match", "languages": list(LANGUAGES), "matches": matches, "suitability_confirmed": False}
