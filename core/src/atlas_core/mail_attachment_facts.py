"""Small, content-free attachment facts used by Mail pages.

The store is deliberately an interface: attachment bytes and extracted text are
owned by the connector/review boundary, never by this presentation helper.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

MAX_FACTS = 200
_CONTROL_MIN = 32


class AttachmentStore(Protocol):
    """A source-version-bound store of already-qualified attachment facts."""

    def stored(self, source_id: str, content_sha: str) -> Sequence[Mapping[str, Any]] | None:
        """Return facts only for this exact indexed message version."""


def _text(value: object, limit: int = 160) -> str | None:
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    if not value or len(value) > limit or any(ord(char) < _CONTROL_MIN for char in value):
        return None
    return value


def _name(value: object) -> str | None:
    name = _text(value)
    if name is None or name in (".", "..") or "/" in name or "\\" in name:
        return None
    return name


def _amount(value: object) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite() or abs(amount) > Decimal("1000000000"):
        return None
    return f"{amount:.2f}"


def attachment_facts(
    entries: Sequence[Mapping[str, Any]], *, sender: str, sent: str
) -> list[dict[str, Any]]:
    """Project a bounded set of qualified facts; never expose extracted attachment text."""
    out: list[dict[str, Any]] = []
    for entry in entries[:MAX_FACTS]:
        name = _name(entry.get("name"))
        if name is None:
            continue
        fact: dict[str, Any] = {"name": name}
        kind = _text(entry.get("type"), 80)
        if kind is not None:
            fact["type"] = kind
        amount = _amount(entry.get("amount"))
        if amount is not None:
            fact["amount"] = amount
        due = _text(entry.get("due"), 32)
        if due is not None:
            fact["due"] = due
        if _text(sender, 200) is not None:
            fact["sender"] = _text(sender, 200)
        if _text(sent, 40) is not None:
            fact["date"] = _text(sent, 40)
        out.append(fact)
    return out


def total_amount(items: Sequence[Mapping[str, Any]]) -> Decimal:
    """Sum only finite, explicitly supplied amounts; malformed values contribute nothing."""
    total = Decimal("0")
    for item in items[:MAX_FACTS]:
        amount = _amount(item.get("amount"))
        if amount is not None:
            total += Decimal(amount)
    return total
