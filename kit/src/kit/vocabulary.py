"""Owner-editable word lists for the kit, loaded from JSON data files in this package (vocab_data/).

Only domain content is moved here (stop words, currency and unit marks, polite phrases). Rules that
decide what is allowed stay in code.
"""

from __future__ import annotations

import json
from functools import cache
from importlib import resources
from typing import Any


@cache
def _data(name: str) -> Any:
    return json.loads((resources.files(__package__) / "vocab_data" / f"{name}.json").read_text(encoding="utf-8"))


def load(name: str, shape: str) -> Any:
    """Return the data file `name` as a frozenset, dict or list, as the kit module declares it."""
    data = _data(name)
    if shape == "frozenset":
        return frozenset(data)
    if shape == "dict":
        return dict(data)
    if shape == "list":
        return list(data)
    raise ValueError(f"the kit does not load {shape!r} lists")
