"""INS-01 / PAGE-01: read-only facts about mail attachments, computed by code.

A fact is an attachment's name, its type (the file extension), the message date and sender, and at most one amount and one labelled due date found
in the attachment's extracted lines. The lines come from the encrypted attachment index entries (mail_search.AttachmentIndex); nothing here opens a
mailbox or a file. The caller has already checked the mail and mail-attachment grants. Numbers are computed here; the local model never sees a
fact except through a computed card's text (insights.py).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from pathlib import PurePosixPath
from typing import Any, Protocol

MAX_FACTS = 12
AMOUNT = re.compile(r"(?<![\w.,])(\d{1,7}[.,]\d{2})(?!\d)")
DUE = re.compile(r"^[ \t]*(?:due date|payment due|due)[ \t]*:[ \t]*(\d{4}-\d{2}-\d{2})[ \t\r]*$", re.IGNORECASE)


class AttachmentStore(Protocol):
    """The read side of the attachment index: stored entries for one message, only while its stored version is exactly `version`."""

    def stored(self, message_id: str, version: str) -> list[dict[str, Any]] | None:
        """Return the stored entries, or None when there are none or the version differs."""
        ...


def _amount(lines: Iterable[str]) -> str | None:
    for line in lines:
        found = AMOUNT.search(line)
        if found:
            return found.group(1)
    return None


def _due(lines: Iterable[str]) -> str | None:
    for line in lines:
        found = DUE.match(line)
        if found:
            try:
                return date.fromisoformat(found.group(1)).isoformat()
            except ValueError:
                continue
    return None


def attachment_facts(entries: Sequence[Mapping[str, Any]], *, sender: str, sent: str) -> list[dict[str, str | None]]:
    """One fact per attachment that was searched. An attachment that was not searched gives no fact: its text was never read."""
    facts: list[dict[str, str | None]] = []
    for entry in entries:
        if entry.get("status") != "searched":
            continue
        lines = [str(line) for line in entry.get("lines", [])]
        name = str(entry.get("name") or "(unnamed)")
        suffix = PurePosixPath(name).suffix.lower().lstrip(".") or "unknown"
        facts.append({"name": name, "type": suffix, "date": sent, "sender": sender, "amount": _amount(lines), "due": _due(lines)})
    return facts


def amount_value(text: str) -> Decimal:
    """The exact value of one amount string such as 1250.50 or 1250,50."""
    return Decimal(text.replace(",", "."))


def total_amount(facts: Iterable[Mapping[str, Any]]) -> Decimal:
    """The exact sum of the amounts the facts carry (facts without an amount add nothing)."""
    return sum((amount_value(str(f["amount"])) for f in facts if f.get("amount")), Decimal("0"))
