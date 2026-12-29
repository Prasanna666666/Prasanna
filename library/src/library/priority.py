"""The order the apps are served in: the order they are declared in (`apps.py`; `LIBRARY_PRIORITY` overrides it), then other named folders, loose files and photos."""

from __future__ import annotations

import os
import re

from . import apps

LOOSE = ""


def order() -> list[str]:
    """The named apps, first served first (letters, digits, - and _ only: the names go into queries)."""
    override = os.environ.get("LIBRARY_PRIORITY")
    if override is None:
        return apps.names()
    names = (re.sub(r"[^a-z0-9_-]", "", n.strip().lower()) for n in override.split(","))
    return [n for n in names if n]


def rank(area: str) -> int:
    """Where an area comes in the order: named apps, other folders, loose files, then pictures."""
    names = order()
    if area in names:
        return names.index(area)
    return len(names) + (1 if area == LOOSE else 2 if area == "pictures" else 0)


def tiers() -> list[str]:
    """The same order as conditions for a query: named apps, other folders, loose files, then pictures."""
    names = order()
    listed = ", ".join(f"'{n}'" for n in [*names, LOOSE, "pictures"])
    return [*(f"area='{n}'" for n in names), f"area NOT IN ({listed})", "area=''", "area='pictures'"]
