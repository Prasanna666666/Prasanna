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
_CURRENCY = r"(?:EUR|USD|GBP|CHF|CAD|AUD|INR|JPY|Rs\.?|[€$£₹])"
# one money figure: grouped or plain digits with optional cents, its sign, and not a piece of a date, a percentage or a longer number
_FIGURE = (
    r"(?P<before>" + _CURRENCY + r")?\s?(?P<sign>[-−])?\s?(?P<before2>" + _CURRENCY + r")?\s?"
    r"(?<![\d.,])(?P<number>(?:\d{1,3}(?:[.,]\d{3})+|\d{1,9})(?:[.,]\d{2})?)(?![\d]|[.,/-]\d|\s?%)"
    r"(?:\s?(?P<after>" + _CURRENCY + r")(?![A-Za-z]))?"
)
_STRONG_LABEL = (
    r"(?:grand\s+total|total\s+(?:amount\s+)?(?:due|payable|to\s+pay)|(?:total\s+)?amount\s+(?:due|payable|to\s+pay)|balance\s+due|amount\s+to\s+pay"
    r"|(?:invoice|bill)\s+total|total\s+amount)"
)
_WEAK_LABEL = r"(?<!sub )(?<!sub-)total"
_BETWEEN = r"(?:\s*\((?:incl|including|inkl)[^)\n]{0,16}\))?(?:\s+(?:is|of))?[ \t:=]*\n?[ \t]*"
_LABELLED = tuple(re.compile(r"\b" + label + _BETWEEN + _FIGURE, re.I) for label in (_STRONG_LABEL, _WEAK_LABEL))
_ANY_FIGURE = re.compile(_FIGURE, re.I)
_DUE_DATE = re.compile(r"\b(?:due(?:\s+date)?|pay\s+by|payment\s+by|deadline|expires|valid\s+until|payable\s+by)\b[^\d]{0,32}(\d{4}-\d{2}-\d{2})(?!\d)", re.I)
_CURRENCY_SYMBOLS = {"€": "EUR", "£": "GBP", "₹": "INR"}


def _money(match: re.Match[str]) -> tuple[str, str | None] | None:
    """(signed amount as a plain decimal, currency code when written) of one matched figure; a bare whole number is not money."""
    number = match["number"]
    cents = len(number) > 3 and number[-3] in ".,"  # noqa: PLR2004 - a separator and two digits
    mark = match["before"] or match["before2"] or match["after"]
    if not cents and mark is None:
        return None
    whole, part = (number[:-3], number[-2:]) if cents else (number, "00")
    value = f"{int(whole.replace('.', '').replace(',', ''))}.{part}"
    currency = None
    if mark is not None:
        currency = _CURRENCY_SYMBOLS.get(mark, "INR" if mark.lower().startswith("rs") else (mark.upper() if mark.isalpha() else None))
    return (f"-{value}" if match["sign"] else value), currency


def stated_amount(text: str, *, alone: bool = False) -> tuple[str, str | None] | None:
    """The amount a bill states: the figure beside a total or amount-due label. None when the labelled figures disagree. With `alone`, a text
    without such a label may still state exactly one figure with a currency."""
    for pattern in _LABELLED:
        found = {money for match in pattern.finditer(text) if (money := _money(match)) is not None}
        if found:
            return next(iter(found)) if len({value for value, _ in found}) == 1 else None
    if alone:
        found = {money for match in _ANY_FIGURE.finditer(text) if (money := _money(match)) is not None and money[1] is not None}
        if len(found) == 1:
            return next(iter(found))
    return None


def extracted_attachment_entry(name: str, kind: str, text: str) -> dict[str, Any]:
    """Extract only conservative bill amount and due-date facts from already safety-checked text."""
    entry: dict[str, Any] = {"name": name, "type": kind}
    if _BILL_TERMS.search(text) and (stated := stated_amount(text)) is not None:
        entry["amount"] = stated[0]
        if stated[1] is not None:
            entry["currency"] = stated[1]
    due = _DUE_DATE.search(text)
    if due is not None:
        try:
            date.fromisoformat(due.group(1))
        except ValueError:
            pass
        else:
            entry["due"] = due.group(1)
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


def attachment_facts(entries: Sequence[Mapping[str, Any]], *, sender: str, sent: str) -> list[dict[str, Any]]:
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
