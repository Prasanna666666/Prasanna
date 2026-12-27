"""UC-025: read an official letter, track its deadline and renewals, and prepare a form draft.

The reading is deterministic: every reference, date, amount and request is found by fixed patterns and returned with
the exact line it came from, so an explanation can quote it and no number or date is produced by the model. A date
that could be read two ways (03/04/2027) is reported as ambiguous and never used as a deadline. The suggested
`admin` record fields (issuer, reference, due_on, letter_notes) are a proposal for the owner to confirm; nothing is
saved, sent or submitted here. A form draft fills only fields the owner's records give, names the record each value
came from, lists what is missing, and is always marked as a draft."""

from __future__ import annotations

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from .errors import CoreError
from .exact import ExactError, add_months, days_between
from .vocabulary import load as vocabulary_load

MAX_LETTER_CHARS = 50_000
MAX_LINE_CHARS = 240
MONTHS = vocabulary_load("english_months", "tuple")
_MONTH = "|".join(m[:3] + f"(?:{m[3:]})?" for m in MONTHS)
_WORDY_DATE = re.compile(rf"\b([0-3]?[0-9])(?:st|nd|rd|th)?\s+({_MONTH})\.?,?\s+([0-9]{{4}})\b", re.IGNORECASE)
_ISO_DATE = re.compile(r"\b([0-9]{4})-([0-9]{2})-([0-9]{2})\b")
_SLASH_DATE = re.compile(r"\b([0-3]?[0-9])[/.]([01]?[0-9])[/.]([0-9]{4})\b")
_AMOUNT = re.compile(r"(?:(£|€|\$)|\b(GBP|EUR|USD)\s?)([0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]{2})?|[0-9]+(?:\.[0-9]{2})?)")
_SYMBOL = {"£": "GBP", "€": "EUR", "$": "USD"}
_REFERENCE = re.compile(
    r"\b(?:reference|ref\.?|account (?:number|no\.?)|case (?:number|no\.?)|our ref|your ref)\s*(?:number|no\.?)?\s*[:#]?\s*([A-Z0-9][A-Z0-9/-]{3,30})",
    re.IGNORECASE,
)
_DEADLINE_WORDS = re.compile(r"\b(?:by|before|no later than|deadline|due|must be (?:received|paid|returned)|expires?|renew(?:al)?)\b", re.IGNORECASE)
_ASK_WORDS = re.compile(r"\b(?:you must|you need to|please|we need|required|you should|failure to)\b", re.IGNORECASE)


def _line(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_LINE_CHARS else text[: MAX_LINE_CHARS - 1] + "…"


def _valid(year: int, month: int, day: int) -> str | None:
    if not (1 <= month <= 12 and 1 <= year <= 9999 and 1 <= day <= monthrange(year, month)[1]):  # noqa: PLR2004
        return None
    return date(year, month, day).isoformat()


def _dates(line: str) -> list[dict[str, Any]]:
    found = []
    for m in _WORDY_DATE.finditer(line):
        month = next(i for i, name in enumerate(MONTHS, 1) if name.startswith(m.group(2).lower()[:3]))
        if (iso := _valid(int(m.group(3)), month, int(m.group(1)))) is not None:
            found.append({"date": iso, "text": m.group(0), "ambiguous": False})
    for m in _ISO_DATE.finditer(line):
        if (iso := _valid(int(m.group(1)), int(m.group(2)), int(m.group(3)))) is not None:
            found.append({"date": iso, "text": m.group(0), "ambiguous": False})
    for m in _SLASH_DATE.finditer(line):
        first, second, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        day_first = _valid(year, second, first)
        month_first = _valid(year, first, second)
        if day_first and month_first and day_first != month_first:
            found.append({"date": None, "text": m.group(0), "ambiguous": True, "could_be": sorted({day_first, month_first})})
        elif day_first or month_first:
            found.append({"date": day_first or month_first, "text": m.group(0), "ambiguous": False})
    return found


def _amounts(line: str) -> list[dict[str, Any]]:
    found = []
    for m in _AMOUNT.finditer(line):
        currency = _SYMBOL.get(m.group(1) or "") or (m.group(2) or "").upper()
        try:
            minor = int(Decimal(m.group(3).replace(",", "")) * 100)
        except InvalidOperation:  # pragma: no cover - the pattern admits only digits
            continue
        found.append({"currency": currency, "minor": minor, "text": m.group(0).strip()})
    return found


@dataclass(frozen=True)
class Reading:
    """The references, dates, amounts and asks read from an official letter."""

    references: list[dict[str, str]]
    dates: list[dict[str, Any]]
    amounts: list[dict[str, Any]]
    asks: list[str]
    deadline: dict[str, Any] | None  # the earliest unambiguous date on a line that sets a deadline

    def as_dict(self) -> dict[str, Any]:
        """Return the reading as a dictionary with its references, dates, amounts and asks."""
        return {"references": self.references, "dates": self.dates, "amounts": self.amounts, "asks": self.asks, "deadline": self.deadline}


def _read_line(line: str, references: list[dict[str, str]], dates: list[dict[str, Any]], amounts: list[dict[str, Any]], asks: list[str]) -> None:
    """Add what one non-empty line says: references, dates, amounts and requests."""
    for m in _REFERENCE.finditer(line):
        if m.group(1) not in {r["reference"] for r in references}:
            references.append({"reference": m.group(1), "line": line})
    sets_deadline = bool(_DEADLINE_WORDS.search(line))
    for found in _dates(line):
        dates.append({**found, "deadline_line": sets_deadline, "line": line})
    for found in _amounts(line):
        amounts.append({**found, "line": line})
    if _ASK_WORDS.search(line):
        asks.append(line)


def read_letter(text: str) -> Reading:
    """References, dates, amounts and requests in the letter, each with the exact line it came from."""
    if not isinstance(text, str) or not text.strip():
        raise CoreError("invalid_request", "the letter has no text")
    if len(text) > MAX_LETTER_CHARS:
        raise CoreError("invalid_request", f"the letter is longer than {MAX_LETTER_CHARS} characters")
    references: list[dict[str, str]] = []
    dates: list[dict[str, Any]] = []
    amounts: list[dict[str, Any]] = []
    asks: list[str] = []
    for raw in text.splitlines():
        line = _line(raw)
        if line:
            _read_line(line, references, dates, amounts, asks)
    candidates = [d for d in dates if d["deadline_line"] and not d["ambiguous"]]
    deadline = min(candidates, key=lambda d: d["date"]) if candidates else None
    return Reading(references, dates, amounts, asks, deadline)


def admin_proposal(reading: Reading, issuer: str) -> dict[str, Any]:
    """Fields for an `admin` record for the owner to confirm; ambiguous dates are named so the owner can settle them."""
    fields: dict[str, Any] = {"issuer": _line(issuer), "status": "open"}
    if reading.references:
        fields["reference"] = reading.references[0]["reference"]
    if reading.deadline is not None:
        fields["due_on"] = reading.deadline["date"]
    notes = [*reading.asks[:5]]
    fields["letter_notes"] = _line(" / ".join(notes)) if notes else ""
    if len(reading.asks) > len(notes):
        fields["letter_notes"] += f" ({len(reading.asks) - len(notes)} more requests are not copied here; keep the letter.)"
    return {"fields": fields, "confirm": True, "ambiguous_dates": [d["text"] for d in reading.dates if d["ambiguous"]]}


def next_renewal(last_on: str, every_months: int, today: str) -> dict[str, Any]:
    """The next renewal on or after today for something renewed every `every_months` months, and the days left."""
    if isinstance(every_months, bool) or not isinstance(every_months, int) or not 1 <= every_months <= 120:  # noqa: PLR2004
        raise CoreError("invalid_request", "every_months must be a whole number from 1 to 120")
    try:
        if days_between(last_on, today) < 0:
            raise CoreError("invalid_request", "the last renewal is after today")
        cycles, clamped = 1, False
        while True:
            due, clamped = add_months(last_on, every_months * cycles)
            if days_between(today, due) >= 0:
                return {"due_on": due, "days_left": days_between(today, due), "clamped": clamped, "missed": cycles - 1}
            cycles += 1
    except ExactError:
        raise CoreError("invalid_request", "dates must be YYYY-MM-DD") from None


def form_draft(required: list[str], records: list[dict[str, Any]]) -> dict[str, Any]:
    """Fill each required field from the owner's records, first record that has it; name its source; list what is missing."""
    if not required or len(set(required)) != len(required):
        raise CoreError("invalid_request", "name each required field once")
    filled: dict[str, dict[str, str]] = {}
    for name in required:
        for record in records:
            value = (record.get("fields") or {}).get(name)
            if isinstance(value, str) and value.strip():
                filled[name] = {"value": value.strip(), "from": str(record.get("record_id", ""))}
                break
    missing = [n for n in required if n not in filled]
    return {"draft": True, "submitted": False, "filled": filled, "missing": missing}
