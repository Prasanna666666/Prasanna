"""Small, content-free attachment facts used by Mail pages.

The store is deliberately an interface: attachment bytes and extracted text are
owned by the connector/review boundary, never by this presentation helper.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

MAX_FACTS = 200
_CONTROL_MIN = 32

_BILL_TERMS = re.compile(r"\b(invoice|bill|payment due|amount due|pay by|payment reminder|overdue|total due|grand total)\b", re.I)
_AMOUNT_TEXT = re.compile(r"(?<![\w.,])((?:\d{1,7}|\d{1,3}(?:[.,]\d{3})+)[.,]\d{2})(?![\d])")
_DUE_TERMS = re.compile(r"\b(due|pay by|payment by|deadline|expires|valid until|payable by)\b", re.I)
_ISO_DAY = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
_CURRENCY_CODE = re.compile(r"(?<![A-Z])(EUR|USD|GBP|CHF|CAD|AUD|INR|JPY)(?![A-Z])", re.I)
_CURRENCY_SYMBOLS = {"€": "EUR", "£": "GBP", "₹": "INR"}



def extracted_attachment_entry(name: str, kind: str, text: str) -> dict[str, Any]:
    """Extract only conservative bill amount and due-date facts from already safety-checked text."""
    entry: dict[str, Any] = {"name": name, "type": kind}
    if _BILL_TERMS.search(text):
        amount = _AMOUNT_TEXT.search(text)
        if amount is not None:
            raw_amount = amount.group(1)
            if "." in raw_amount and "," in raw_amount:
                decimal = "." if raw_amount.rfind(".") > raw_amount.rfind(",") else ","
                thousands = "," if decimal == "." else "."
                entry["amount"] = raw_amount.replace(thousands, "").replace(decimal, ".")
            else:
                entry["amount"] = raw_amount.replace(",", ".")
            context = text[max(0, amount.start() - 12) : amount.end() + 12]
            code = _CURRENCY_CODE.search(context)
            symbol = next((currency for glyph, currency in _CURRENCY_SYMBOLS.items() if glyph in context), None)
            if code is not None:
                entry["currency"] = code.group(1).upper()
            elif symbol is not None:
                entry["currency"] = symbol
    if _DUE_TERMS.search(text):
        for candidate in _ISO_DAY.findall(text):
            try:
                date.fromisoformat(candidate)
            except ValueError:
                continue
            entry["due"] = candidate
            break
    return entry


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
        currency = _text(entry.get("currency"), 3)
        if currency is not None and re.fullmatch(r"[A-Z]{3}", currency):
            fact["currency"] = currency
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
