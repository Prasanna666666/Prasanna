"""Typed personal-data records for the Stage 5 domains (Finance, Health, Calendar, Contacts, Notes), as read-only sources behind the same seam as Mail.

A record is stored data with an id, a date, a title and string fields. Each domain renders its records to text deterministically (the exact figures the owner or the source wrote, never a rounded
or model-written form), and a `RecordSource` hands them to the existing encrypted index (`MailIndex`, one store and one key per source type) so every guarantee that already holds for Mail holds here:
nothing is read without a current grant AND the platform permission, passages carry exact spans, a changed record fails closed, a revocation purges the index and what tasks derived from it, and a
restricted domain (Finance, Health; G-021) is only ever opened by a grant for exactly that domain with a `restricted` ceiling.

This module reads no real data: `InMemoryRecords` holds SYNTHETIC fixtures, and the real adapters (Calendar, Contacts, Notes, Photos on macOS; the legacy Finance database through `migration`) are separate,
platform-dependent seams that are not built here.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .mail import InMemoryMailbox
from .packing import validate_packing_wire
from .rules import load_rules
from .travel_itinerary import validate_wire

# One boundary defines the owner's common local workspaces, routes and reversible actions.
LOCAL_EDIT_DOMAINS = frozenset({"calendar", "contacts", "notes", "travel", "inventory", "admin", "projects", "commitments", "groceries"})

DOCUMENT_REF = "document_ref"  # UC-057: "<document source id>:<its version>", the stored original the owner attached to this record
DOCUMENT_REF = "document_ref"  # UC-057: "<document source id>:<its version>", the stored original the owner attached to this record
_MONEY = re.compile(r"-?[0-9]{1,20}\.[0-9]{2,6}\Z")
_ID = re.compile(r"[A-Za-z0-9._-]{1,120}\Z")
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_CURRENCY = re.compile(r"[A-Z]{3}\Z")
# UC-063: a note holding the owner's snooze, dismiss or mute on Today. A setting of that page, not something the owner wrote.
TODAY_CHOICE_ID = re.compile(r"today-[0-9a-f]{32}\Z")


def _schema() -> dict[str, Any]:
    """The domains, their fields and their typed fields are data in policy-rules.json (`records`), like the source types themselves."""
    return dict(load_rules().raw["records"])


class RecordError(ValueError):
    """A record that does not fit its domain. Carries a code, never the record."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Record:
    """A domain record with its identifier, its domain and its date as an ISO 8601 string."""

    record_id: str
    domain: str
    date: str  # ISO 8601 with a zone, or a calendar date
    title: str
    fields: Mapping[str, str] = field(default_factory=dict)

    def _check_fields(self, schema: dict[str, Any]) -> None:
        if set(self.fields) - set(schema["fields"]):
            raise RecordError("unknown_field")
        if any(not isinstance(v, str) for v in self.fields.values()):
            raise RecordError("not_text")
        _check_text_fields(self.fields, schema)

    def _check_required(self, schema: dict[str, Any]) -> None:
        required = ("kind",) if self.fields.get("kind") in schema.get("minimal_archive_kinds", ()) else schema["required"]
        if any(r not in self.fields or not self.fields[r].strip() for r in required):
            raise RecordError("missing_field")

    def _check_values(self, schema: dict[str, Any]) -> None:
        for name in schema.get("money", ()):
            if name in self.fields:
                _check_money(self.fields[name])
        for name in schema.get("currency_codes", ()):
            if name in self.fields and not _CURRENCY.match(self.fields[name]):
                raise RecordError("bad_currency")  # an ISO 4217 code: three capital letters, never a label or a symbol
        for name in schema.get("numbers", ()):
            if name in self.fields:
                _check_number(self.fields[name])
        for name, allowed in schema.get("kinds", {}).items():
            if name in self.fields and self.fields[name] not in allowed:
                raise RecordError("bad_kind")

    def __post_init__(self) -> None:
        schema = _schema().get(self.domain)
        if schema is None:
            raise RecordError("unknown_domain")
        if not _ID.match(self.record_id):
            raise RecordError("bad_id")
        self._check_fields(schema)
        self._check_required(schema)
        self._check_values(schema)
        _check_stage(self.fields, schema.get("stage_rules"))


def _check_stage(fields: Mapping[str, str], rule: dict[str, Any] | None) -> None:
    if rule is None or not (stage := fields.get(rule["field"])):
        return
    if not fields.get(rule["required"], "").strip():
        raise RecordError("missing_field")
    expected = "resolved" if stage in rule["done"] else "open"
    if fields.get("status") != expected:
        raise RecordError("bad_kind")


def _check_text_fields(fields: Mapping[str, str], schema: dict[str, Any]) -> None:
    if any(len(fields.get(name, "")) > limit for name, limit in schema.get("text_limits", {}).items()):
        raise RecordError("field_too_long")
    if any(name in fields and re.fullmatch(pattern, fields[name]) is None for name, pattern in schema.get("text_patterns", {}).items()):
        raise RecordError("bad_kind")
    if "itinerary_plan" in fields:
        try:
            validate_wire(fields["itinerary_plan"], fields.get("starts", ""), fields.get("ends", ""))
        except (ValueError, UnicodeError, TypeError):
            raise RecordError("bad_kind") from None
    if "packing_checklist" in fields:
        try:
            validate_packing_wire(fields["packing_checklist"])
        except (ValueError, UnicodeError):
            raise RecordError("bad_kind") from None


def _check_zones(fields: Mapping[str, str], zones: Mapping[str, str]) -> None:
    for label, stamp in zones.items():
        name = fields.get(label, "")
        if not name:
            continue
        if not fields.get(stamp) or not re.fullmatch(r"[A-Za-z0-9._+-]+(?:/[A-Za-z0-9._+-]+)*", name):
            raise RecordError("bad_kind")
        try:
            ZoneInfo(name)
        except (ValueError, ZoneInfoNotFoundError):
            raise RecordError("bad_kind") from None


def check_times(record: Record) -> None:
    """A time the owner's own records are WRITTEN with (an event's or a trip's start and end) carries its offset from UTC, so it means one moment:
    a time without one (2026-10-20T09:00) is refused as `ambiguous_time`, never read as UTC, which would move it by the owner's offset (UC-L21).
    An end before its start is refused as `bad_time_range`. Records already stored are read as they are; only new writes are checked."""
    _check_zones(record.fields, _schema()[record.domain].get("zones", {}))
    for name in _schema()[record.domain].get("dates", ()):
        day = record.fields.get(name, "").strip()
        if day:
            try:
                if not _DAY.fullmatch(day):
                    raise ValueError
                date.fromisoformat(day)
            except ValueError:
                raise RecordError("bad_date") from None
    moments = {}
    for name in _schema()[record.domain].get("times", ()):
        text = record.fields.get(name, "").strip()
        if not text:
            continue
        try:
            value = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            raise RecordError("bad_time") from None
        if value.tzinfo is None or value.utcoffset() is None:
            raise RecordError("ambiguous_time")
        moments[name] = value
    if "starts" in moments and "ends" in moments and moments["ends"] < moments["starts"]:
        raise RecordError("bad_time_range")


def _check_money(text: str) -> Decimal:
    """A stored amount carries two to six decimals and is read back as an exact Decimal: no float is ever involved."""
    if not _MONEY.match(text):
        raise RecordError("bad_amount")
    return Decimal(text)


def _check_number(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise RecordError("bad_number") from None
    if not value.is_finite():
        raise RecordError("bad_number")
    return value


def render(record: Record) -> str:
    """The text the index stores and the model may later be shown: the record's title, then one `name: value` line per field in the domain's fixed order, exactly as written."""
    schema = _schema()[record.domain]
    if record.fields.get("kind") == "historical_document":
        return "Legacy Finance extraction, not checked against the original. See the private Finance archive for the recorded amount."
    indexed = (name for name in schema["fields"] if name in record.fields and name not in schema.get("not_indexed", ()))
    lines = [f"record: {record.title}", *(f"{name}: {record.fields[name]}" for name in indexed)]
    return "\n".join(lines)  # the title leads the body so the passage that holds the figures also matches the words the owner asks with


def as_message(record: Record) -> dict[str, str]:
    """The five stored fields the Mail index takes: the id, a label for where it came from, the date, the title and the rendered text."""
    subject = "Archived Finance document" if record.fields.get("kind") == "historical_document" else record.title
    return {"message_id": record.record_id, "sender": f"{record.domain} record", "date": record.date, "subject": subject, "body": render(record)}


class InMemoryRecords(InMemoryMailbox):
    """SYNTHETIC records for one domain, behind the Mail seam (`list_page`, `read`). Refuses a record of another domain, so one source can never carry another domain's data."""

    def __init__(self, domain: str, records: Iterable[Record] = ()) -> None:
        self.domain = domain
        self.records: dict[str, Record] = {}
        super().__init__([], order="newest_first")
        for record in records:
            self.put(record)

    def put(self, record: Record) -> None:
        """Store a record in this domain's store, refusing a record from another domain."""
        if record.domain != self.domain:
            raise RecordError("wrong_domain")
        self.records[record.record_id] = record
        self.messages[record.record_id] = as_message(record)

    def remove(self, record_id: str) -> None:
        """Remove a record and its message by identifier, if they are present."""
        self.records.pop(record_id, None)
        self.messages.pop(record_id, None)
