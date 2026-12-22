"""Owner-editable word lists, loaded from JSON data files in this package (vocab_data/).

The lists are domain content (food terms, unit and currency names, month names, stop words for
ranking), not security rules. Security rules stay in code. Each list keeps the shape its module
used before the move, so behaviour does not change.
"""

from __future__ import annotations

import json
from functools import cache
from importlib import resources
from typing import Any

_SHAPES = ("tuple", "frozenset", "dict", "dict_tuples", "dict_frozensets")


@cache
def _read(name: str) -> Any:
    text = (resources.files(__package__) / "vocab_data" / f"{name}.json").read_text(encoding="utf-8")
    return json.loads(text)


def load(name: str, shape: str) -> Any:
    """The data file `name`, returned in the shape its module declares. A missing or unknown list is an error at import."""
    if shape not in _SHAPES:
        raise ValueError(f"unknown vocabulary shape {shape!r}")
    data = _read(name)
    if shape == "tuple":
        return tuple(data)
    if shape == "frozenset":
        return frozenset(data)
    if shape == "dict":
        return dict(data)
    if shape == "dict_tuples":
        return {key: tuple(value) for key, value in data.items()}
    return {key: frozenset(value) for key, value in data.items()}
