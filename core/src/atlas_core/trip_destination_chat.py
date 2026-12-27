"""One plain sentence in chat sets a trip's destination: deterministic parsing, the trip found by name or by date, one write through the Travel store.

Two forms are read, and nothing else is:
  - "my trip to Lisbon is 14 March" (or "... starts 2027-03-14"): the trip whose start date is that day gets the destination.
  - "set the Berlin trip destination to Berlin" (or "set the destination of the Berlin trip to Berlin"): the trip whose title or
    destination names Berlin gets the destination.
A trip is changed only when exactly one trip matches. An unknown or ambiguous trip changes nothing and the reply says so. No model reads
a date or writes a value here. With no Travel grant nothing is read or changed. The destination is stored in the travel record's
`destination` field, the same field the trip weather fact reads (trip_weather.weather_facts).
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol

from .recordstore import StoreError

MIN_DESTINATION, MAX_DESTINATION = 2, 80  # the same bounds trip_weather reads a destination with
GRANT_OFF = "The Travel grant is off, so no trip was read or changed."
_FORM_TO = re.compile(r"(?:my |the )?trip to (?P<dest>.+?) (?:is|on|starts on|starts|begins on|begins) (?P<when>.+)", re.IGNORECASE)
_FORM_SET = re.compile(r"set (?:the )?(?:destination (?:of|for) (?:the )?)?(?P<name>.+?) trip(?: destination)? (?:to|as) (?P<dest>.+)", re.IGNORECASE)
_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_DAY_MONTH = re.compile(r"(?:the )?(\d{1,2}) ([a-z]+)(?: (\d{4}))?")
_MONTH_DAY = re.compile(r"([a-z]+) (\d{1,2})(?: (\d{4}))?")
_NOT_NAMES = frozenset({"the", "my", "a", "an"})  # "set the trip destination to X" names no trip
_ORDINAL = re.compile(r"(\d)(st|nd|rd|th)\b")
_MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_name) if name} | {
    name.lower(): number for number, name in enumerate(calendar.month_abbr) if name
}


@dataclass(frozen=True)
class Ask:
    """What the sentence asks: the destination, and either a trip name or the trip's start day."""

    destination: str
    name: str | None
    day: date | None


@dataclass(frozen=True)
class Edit:
    """One destination for one trip record, written only if the record is still at this version."""

    record_id: str
    expected_version: int
    destination: str


@dataclass(frozen=True)
class Plan:
    """The reply the owner reads, and the write to make (None when nothing changes)."""

    reply: str
    edit: Edit | None = None


class _Stored(Protocol):
    record: Any
    version: int


class _Store(Protocol):
    def in_domain(self, domain: str) -> list[_Stored]: ...

    def update(self, record_id: str, expected_version: int, *, fields: dict[str, str], domain: str) -> int: ...


def _destination(value: str) -> str | None:
    text = " ".join(value.split())
    return text if MIN_DESTINATION <= len(text) <= MAX_DESTINATION and text.isprintable() else None


def _day(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _when(text: str, today: date) -> date | None:
    """A calendar day from ISO, "14 March", "March 14" or either with a year. Without a year, the next such day on or after today."""
    value = _ORDINAL.sub(r"\1", " ".join(text.lower().split()))
    year: int | None
    try:
        if match := _ISO.fullmatch(value):
            return date(int(match[1]), int(match[2]), int(match[3]))
        if match := _DAY_MONTH.fullmatch(value):
            day, name, year_text = match[1], match[2], match[3]
        elif match := _MONTH_DAY.fullmatch(value):
            name, day, year_text = match[1], match[2], match[3]
        else:
            return None
        month = _MONTHS.get(name)
        if month is None:
            return None
        year = int(year_text) if year_text else today.year
        result = date(year, month, int(day))
        if year_text is None and result < today:
            result = date(year + 1, month, int(day))
        return result
    except ValueError:
        return None


def parse(sentence: str, today: date) -> Ask | None:
    """The owner's sentence as an Ask, or None when it is not one of the two forms (or its destination or day is not valid)."""
    text = " ".join(sentence.split()).rstrip(".!?").strip()
    if match := _FORM_SET.fullmatch(text):
        destination, name = _destination(match["dest"]), match["name"].strip()
        return Ask(destination, name, None) if destination and name and name.lower() not in _NOT_NAMES else None
    if match := _FORM_TO.fullmatch(text):
        destination, day = _destination(match["dest"]), _when(match["when"].strip(), today)
        return Ask(destination, None, day) if destination and day else None
    return None


def _matches(row: Mapping[str, Any], ask: Ask) -> bool:
    if ask.day is not None:
        return _day(row.get("starts")) == ask.day
    pattern = re.compile(r"\b" + re.escape(ask.name or "") + r"\b", re.IGNORECASE)
    return bool(pattern.search(str(row.get("title") or ""))) or bool(pattern.search(str(row.get("destination") or "")))


def _label(ask: Ask) -> str:
    return f"named {ask.name}" if ask.day is None else f"on {ask.day.day} {ask.day:%B %Y}"


def plan(sentence: str, rows: Sequence[Mapping[str, Any]], today: date, granted: bool) -> Plan | None:
    """The reply and the one write for a trip sentence; None when the sentence is not a trip-destination sentence.
    `rows` are raw travel records: id, title, starts, destination and version."""
    ask = parse(sentence, today)
    if ask is None:
        return None
    if not granted:
        return Plan(GRANT_OFF)
    matches = [row for row in rows if _matches(row, ask)]
    if not matches:
        return Plan(f"I could not find a trip {_label(ask)}, so nothing changed.")
    if len(matches) > 1:
        return Plan(f"More than one trip matches {_label(ask)}, so nothing changed.")
    row = matches[0]
    title = " ".join(str(row.get("title") or "").split()) or "the trip"
    return Plan(f"Destination of {title} set to {ask.destination}.", Edit(str(row["id"]), int(row["version"]), ask.destination))


def apply(sentence: str, store: _Store, today: date, granted: bool) -> str | None:
    """Run one trip sentence against the Travel store. None when the sentence is not a trip-destination sentence."""
    if parse(sentence, today) is None:
        return None
    rows = [
        {
            "id": stored.record.record_id,
            "title": stored.record.title,
            "starts": stored.record.fields.get("starts"),
            "destination": stored.record.fields.get("destination"),
            "version": stored.version,
        }
        for stored in (store.in_domain("travel") if granted else [])
    ]
    outcome = plan(sentence, rows, today, granted)
    if outcome is None or outcome.edit is None:
        return outcome.reply if outcome else None
    try:
        store.update(outcome.edit.record_id, outcome.edit.expected_version, fields={"destination": outcome.edit.destination}, domain="travel")
    except StoreError:
        return "The trip changed or could not be saved, so nothing changed."
    return outcome.reply
