"""UC-066: extract explicitly labelled quote facts without guessing or converting currency."""

from __future__ import annotations

import re
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from .errors import CoreError

MONEY_FIELDS = {
    "total": "total_minor",
    "total incl vat": "total_minor",
    "total including tax": "total_minor",
    "total excl vat": "total_minor",
    "total excluding tax": "total_minor",
    "labour": "labour_minor",
    "materials": "materials_minor",
    "other costs": "other_minor",
    "tax": "tax_minor",
    "vat": "tax_minor",
}
TAX_INCLUDED = {"total incl vat": True, "total including tax": True, "total excl vat": False, "total excluding tax": False}
AMOUNT = re.compile(r"([A-Z]{3}) ([0-9]{1,9}(?:\.[0-9]{1,2})?)\Z")
LINE = re.compile(r"\s*([^:]{1,40}):\s*(.*?)\s*\Z")
MAX_TEXT = 48_000
MAX_EXCERPT = 400
MAX_FIELDS = 9
MIN_PRINTABLE = 32
MAX_SUPPLIER = 120


def _read_line(line: str, offset: int, add: Callable[..., None], currency: set[str]) -> None:
    """Record the labelled facts one complete line states; lines that are not labelled, too long or unprintable state nothing."""
    match = LINE.fullmatch(line)
    if not match or len(line) > MAX_EXCERPT or any(ord(ch) < MIN_PRINTABLE and ch != "\t" for ch in line):
        return
    label, value = match[1].casefold().strip(), match[2]
    amount = AMOUNT.fullmatch(value) if label in MONEY_FIELDS else None
    if amount:
        currency.add(amount[1])
        add("currency", amount[1], line, offset)
        add(MONEY_FIELDS[label], int(Decimal(amount[2]) * 100), line, offset)
        if label in TAX_INCLUDED:
            add("tax_included", TAX_INCLUDED[label], line, offset)
    elif label == "supplier" and value and len(value) <= MAX_SUPPLIER:
        add("supplier", " ".join(value.split()), line, offset)
    elif label == "currency" and re.fullmatch(r"[A-Z]{3}", value):
        currency.add(value)
        add("currency", value, line, offset)


def _agreed_facts(candidates: dict[str, list[tuple[Any, dict[str, str]]]]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Each field that every repeated label agrees on, with its first proof; a tax flag without a total is dropped."""
    fields, evidence = {}, []
    for field, entries in candidates.items():
        first, proof = entries[0]
        if all(value == first for value, _ in entries):
            fields[field] = first
            evidence.append(proof)
    if "total_minor" not in fields:
        fields.pop("tax_included", None)
        evidence = [row for row in evidence if row["field"] != "tax_included"]
    return fields, evidence


def facts(text: str, where: Callable[[int], str]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Only labelled complete rows. Conflicting repeated labels are left unknown; currencies must agree."""
    if len(text) > MAX_TEXT:
        raise CoreError("invalid_request")
    candidates: dict[str, list[tuple[Any, dict[str, str]]]] = {}
    currency: set[str] = set()
    offset = 0

    def add(field: str, value: Any, raw: str, at: int) -> None:
        candidates.setdefault(field, []).append((value, {"field": field, "locator": where(at), "excerpt": raw}))

    for raw in text.splitlines(keepends=True):
        _read_line(raw.rstrip("\r\n"), offset, add, currency)
        offset += len(raw)
    if len(currency) > 1:
        raise CoreError("conflict")
    return _agreed_facts(candidates)


EVIDENCE_FIELDS = ("supplier", "currency", "total_minor", "labour_minor", "materials_minor", "other_minor", "tax_minor", "tax_included")
SHA256 = re.compile(r"[0-9a-f]{64}")


def _source_fields_ok(source: dict[str, Any], source_name: object) -> bool:
    return (
        isinstance(source["filename"], str)
        and source["filename"] == source_name
        and isinstance(source["sha256"], str)
        and SHA256.fullmatch(source["sha256"]) is not None
    )


def _evidence_rows(lines: list[Any]) -> dict[str, dict[str, str]]:
    """Index the excerpt lines by field, refusing malformed, unknown or repeated rows."""
    proof: dict[str, dict[str, str]] = {}
    for row in lines:
        if not isinstance(row, dict) or set(row) != {"field", "locator", "excerpt"} or not all(isinstance(v, str) for v in row.values()):
            raise CoreError("invalid_request")
        if row["field"] not in EVIDENCE_FIELDS or row["field"] in proof:
            raise CoreError("invalid_request")
        proof[row["field"]] = row
    return proof


def validate_reviewed_quote(body: dict[str, Any]) -> None:
    """The owner-signed recorded facts must agree with the exact selected excerpt lines. Only the website reopens original bytes.

    The Core has no route to the original file, so it cannot re-hash it: it checks the shape of the evidence (a SHA-256 hex digest, the
    named fields, and string-only lines) and that the recorded facts are exactly what the excerpt lines parse to. Malformed evidence is
    refused as invalid_request, never a server error.
    """
    source = body.get("evidence")
    if source is None:
        return
    if not isinstance(source, dict) or set(source) != {"filename", "sha256", "lines"}:
        raise CoreError("invalid_request")
    lines = source["lines"]
    if not _source_fields_ok(source, body.get("source")) or not isinstance(lines, list) or len(lines) > MAX_FIELDS:
        raise CoreError("invalid_request")
    proof = _evidence_rows(lines)
    for field in EVIDENCE_FIELDS:
        row = proof.get(field)
        parsed, _ = facts(row["excerpt"], lambda _offset: "line") if row else ({}, [])
        if body.get(field) != parsed.get(field):
            raise CoreError("invalid_request")
