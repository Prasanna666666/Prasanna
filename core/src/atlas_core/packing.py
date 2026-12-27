"""Lossless packing-list rows shared by the legacy Library import and the live Travel record."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

MAX_PACKING_ITEMS = 200
MAX_PACKING_NAME = 120
MAX_PACKING_BYTES = 24 * 1024  # leaves room for escaped JSON in a 64 KiB signed request
PACKING_SECTIONS = ("Documents", "Money", "Clothes", "Toiletries", "Health", "Electronics", "Other")
_SECTION_AND_NAME = 2
_BAD_TEXT = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]")
# Do not strand an already stored 1.0-style list, even if an old direct client
# wrote whitespace-only item text. Imports and the current UI use the strict path.
_LEGACY_WIRE = re.compile(r"(?:[01]\t[^\x00-\x1f\x7f\x85\u2028\u2029]{1,80}(?:\n[01]\t[^\x00-\x1f\x7f\x85\u2028\u2029]{1,80}){0,19})")


@dataclass(frozen=True)
class PackingItem:
    """A packing list item: its name, whether it is packed and its optional section."""

    name: str
    packed: bool
    section: str = ""

    def wire(self) -> str:
        """Return the item as one line of wire text, rejecting names that cannot be represented."""
        if not (1 <= len(self.name) <= MAX_PACKING_NAME and self.name.strip()) or _BAD_TEXT.search(self.name):
            raise ValueError("unmappable_item")
        if self.section and self.section not in PACKING_SECTIONS:
            raise ValueError("unknown_section")
        marker = "1" if self.packed else "0"
        return f"{marker}\t{self.section}\t{self.name}" if self.section else f"{marker}\t{self.name}"


def packing_wire(items: Iterable[PackingItem]) -> str:
    """Join packing items into wire text, rejecting lists that exceed the item or size limits."""
    lines = [item.wire() for item in items]
    wire = "\n".join(lines)
    if len(lines) > MAX_PACKING_ITEMS or len(wire.encode("utf-8")) > MAX_PACKING_BYTES:
        raise ValueError("checklist_too_large")
    return wire


def validate_packing_wire(wire: str) -> None:
    """Check that packing wire text is well formed, raising an error for any row that is not valid."""
    if not wire or _LEGACY_WIRE.fullmatch(wire):
        return
    rows = []
    for line in wire.split("\n"):
        parts = line.split("\t")
        flag, *rest = parts
        if flag not in ("0", "1") or len(rest) not in (1, 2):
            raise ValueError("unmappable_item")
        prefix = rest[0] if len(rest) == _SECTION_AND_NAME else ""
        rows.append(PackingItem(rest[-1], flag == "1", prefix))
    if packing_wire(rows) != wire:
        raise ValueError("unmappable_item")
