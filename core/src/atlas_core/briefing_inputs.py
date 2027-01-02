"""Scoped local and explicitly connected inputs for a scheduled briefing, and the unresolved items Today shows.

Dated payment obligations (UC-038) are read by code from documents the owner's watcher saw arrive or change, matched against recorded payments
and listed only while unresolved. Nothing here pays, sends or writes to the owner's records. The saved state is content-free (source id, content
hash, grant id) and every listing reads the document again under the current grant and watcher settings. A document that is not an invoice with
exactly one payee, one labelled amount due and one labelled ISO due date gives nothing, never a guess.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from .briefing import RECORD_ID, _item, _line, _moment
from .errors import CoreError
from .exact import ExactError, parse_date
from .finance_calc import CalcError, Tx, recorded_money
from .recordstore import RecordStore
from .rules import load_rules
from .state_file import save_json_state

_MAX_TRAVEL_REPORT = 50
_MIN_TEMP, _MAX_TEMP = -800, 700
_CONDITIONS = {
    "clear": "Clear",
    "cloudy": "Cloudy",
    "rain": "Rain",
    "snow": "Snow",
    "wind": "Wind",
    "fog": "Fog",
    "storm": "Storm",
}
_TRAVEL = {"delayed": "Delayed", "cancelled": "Cancelled", "changed": "Changed"}


def _view(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"state": "ready" if items else "empty", "reason": None, "items": items}


def unavailable(reason: str = "not_configured") -> dict[str, Any]:
    """Return a placeholder briefing result that marks the input as unavailable for the given reason."""
    return {"state": "not_permitted" if reason == "not_permitted" else "unavailable", "reason": reason, "items": []}


def _utc(clock: datetime) -> str:
    return clock.astimezone(UTC).isoformat(timespec="microseconds")


class PriorityBriefingMail:
    """Source of priority mail for the morning briefing, with the owner choices it honours."""

    def __init__(
        self,
        store: RecordStore,
        current_grant: Callable[[], str | None],
        find: Callable[[str], tuple[str, str, str] | None],
        clock: Callable[[], datetime],
    ) -> None:
        self._store, self._grant, self._find, self._clock = store, current_grant, find, clock

    def mark(self, source_id: str, include: bool, owner_active: Callable[[], bool] = lambda: True) -> dict[str, bool]:
        """Set whether one priority mail source is included in the briefing, after checking the owner is active."""

        def check_owner() -> None:
            if not owner_active():
                raise CoreError("forbidden")

        check_owner()
        if not include:
            self._store.unmark_briefing_mail(source_id, before_commit=check_owner)
            return {"included": False}
        grant, now = self._grant(), self._clock()
        found = self._find(source_id) if grant else None
        if grant is None:
            raise CoreError("source_denied")
        if found is None or self._grant() != grant:
            raise CoreError("not_found")

        def check_mark() -> None:
            if self._grant() != grant:
                raise CoreError("source_denied")
            check_owner()

        if not self._store.change_briefing_mail_mark(
            source_id,
            grant,
            found[2],
            _utc(now + timedelta(days=7)),
            _utc(now),
            before_commit=check_mark,
        ):
            raise CoreError("conflict")
        return {"included": True}

    def collect(self) -> dict[str, Any]:
        """Collect the priority mail for the briefing, or an unavailable result when no grant applies."""
        grant, now = self._grant(), self._clock()
        if grant is None:
            return unavailable("not_permitted")
        items = []
        for source_id, expected in self._store.briefing_mail_marks(grant, _utc(now)):
            if self._grant() != grant:
                return unavailable("not_permitted")
            found = self._find(source_id)
            if found is None or found[2] != expected:
                continue
            subject, recorded_at, _ = found
            at = _moment(recorded_at)
            items.append(
                _item(f"priority:{source_id}:{expected}", "priority_message", source_id, title=_line(subject), at=at.isoformat() if at is not None else None)
            )
        return _view(items) if self._grant() == grant else unavailable("not_permitted")


def connected_weather(raw: object, now: datetime) -> dict[str, Any]:
    """Convert a raw weather report into the briefing weather view, validating its fields."""
    if not isinstance(raw, dict):
        return unavailable("unconfirmed")
    area, degree, condition = raw.get("area"), raw.get("temperature_tenths_c"), raw.get("condition")
    when = _moment(raw.get("observed_at"))
    if not isinstance(area, str) or not area.strip() or not area.isprintable() or len(area) > 80:  # noqa: PLR2004 - source label bound
        return unavailable("unconfirmed")
    if type(degree) is not int or not _MIN_TEMP <= degree <= _MAX_TEMP or not isinstance(condition, str) or condition not in _CONDITIONS:
        return unavailable("unconfirmed")
    if when is None or not now - timedelta(hours=3) <= when <= now:
        return unavailable("unconfirmed")
    magnitude = abs(degree)
    temperature = f"{'-' if degree < 0 else ''}{magnitude // 10}.{magnitude % 10} °C"
    title = _line(f"{area}: {_CONDITIONS[condition]}, {temperature} (provider reading)")
    return _view([_item(f"weather:{_utc(when)}:{area}:{condition}:{degree}", "weather_report", "weather", title=title, at=when.isoformat())])


def connected_travel(raw: object, now: datetime) -> dict[str, Any]:
    """Convert a raw travel report into the briefing travel view, validating its updates."""
    updates = raw.get("updates") if isinstance(raw, dict) else None
    if not isinstance(updates, list) or len(updates) > _MAX_TRAVEL_REPORT:
        return unavailable("unconfirmed")
    found = []
    used = set()
    for value in updates:
        if not isinstance(value, dict):
            return unavailable("unconfirmed")
        key, name, state = value.get("id"), value.get("title"), value.get("status")
        recorded = _moment(value.get("observed_at"))
        if not isinstance(key, str) or not RECORD_ID.fullmatch(key) or key in used:
            return unavailable("unconfirmed")
        used.add(key)
        if not isinstance(name, str) or not name.strip() or not name.isprintable() or recorded is None:
            return unavailable("unconfirmed")
        if isinstance(state, str) and state in _TRAVEL and now - timedelta(hours=24) <= recorded <= now:
            found.append(
                _item(f"travel-update:{key}:{_utc(recorded)}:{state}", "trip_update", key, title=_line(_TRAVEL[state] + ": " + name), at=recorded.isoformat())
            )
    return _view(found)


# ---- invoices found by the documents watcher ----------------------------------------------------------------

OBLIGATIONS_FILE = "obligations.json"
MAX_TRACKED = 100
MAX_SCANNED = 20_000  # characters of one document
PAID_WINDOW = timedelta(days=60)  # a payment counts from this long before the due date
_INVOICE = re.compile(r"\binvoice\b", re.I)
_PAYEE = re.compile(r"^[ \t]*(?:from|payee)[ \t]*:[ \t]*(\S[^\r\n]{0,79}?)[ \t\r]*$", re.I | re.M)
_AMOUNT = re.compile(
    r"^[ \t]*(?:amount|total)[ \t]+due[ \t]*:[ \t]*(?:([A-Z]{3})[ \t]*([0-9]{1,12}(?:\.[0-9]{1,2})?)|([0-9]{1,12}(?:\.[0-9]{1,2})?)[ \t]*([A-Z]{3}))[ \t\r]*$",
    re.I | re.M,
)
_DUE = re.compile(r"^[ \t]*(?:due date|payment due|due)[ \t]*:[ \t]*([0-9]{4}-[0-9]{2}-[0-9]{2})[ \t\r]*$", re.I | re.M)


@dataclass(frozen=True)
class Obligation:
    """A bill or obligation expected soon: its payee and amount."""

    payee: str
    amount: Decimal
    currency: str
    due: date


def extract(text: str) -> Obligation | None:
    """The one obligation an invoice states, or None when anything is missing or stated twice."""
    text = text[:MAX_SCANNED]
    payees, amounts, dues = _PAYEE.findall(text), _AMOUNT.findall(text), _DUE.findall(text)
    if not _INVOICE.search(text) or not len(payees) == len(amounts) == len(dues) == 1:
        return None
    code, number, number_first, code_last = amounts[0]
    try:
        return Obligation(payees[0], recorded_money(number or number_first), (code or code_last).upper(), parse_date(dues[0]))
    except (CalcError, ExactError):
        return None


def unpaid(found: Iterable[tuple[str, Obligation]], txs: Iterable[Tx]) -> list[tuple[str, Obligation]]:
    """Those with no recorded expense of the same payee, amount and currency near the due date. One payment settles one obligation only."""
    free = [t for t in txs if t.kind == "expense" and not t.duplicate_of]
    out = []
    for ident, item in sorted(found, key=lambda pair: (pair[1].due, pair[0])):
        payee = " ".join(item.payee.casefold().split())
        match = next(
            (
                t
                for t in free
                if (t.amount, t.currency) == (item.amount, item.currency)
                and " ".join(t.merchant.casefold().split()) == payee
                and date.fromisoformat(t.day) >= item.due - PAID_WINDOW
            ),
            None,
        )
        if match is None:
            out.append((ident, item))
        else:
            free.remove(match)
    return out


class Obligations:
    """`watching(grant)` is the documents watcher's current opt-in; `read(source_id, sha)` gives (name, text) only while that exact version is readable."""

    def __init__(
        self,
        data_dir: Path,
        watching: Callable[[str], bool],
        read: Callable[[str, str], tuple[str, str] | None],
        payments: Callable[[], list[Tx] | None],
        today: Callable[[], date],
    ) -> None:
        self._file, self._watching, self._read, self._payments, self._today = data_dir / OBLIGATIONS_FILE, watching, read, payments, today
        self._lock = threading.Lock()

    def _load(self) -> dict[str, list[str]]:
        try:
            stored = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            return {}  # lost state shows nothing; it never invents an obligation
        if not isinstance(stored, dict):
            return {}
        return {k: v for k, v in stored.items() if isinstance(v, list) and len(v) == 2 and all(isinstance(x, str) for x in v)}  # noqa: PLR2004

    def note(self, grant: str, refs: Mapping[str, str]) -> None:
        """The watcher's changed items: keep those that now state an obligation, once per source id; drop those that no longer do."""
        if not self._watching(grant):
            return
        with self._lock:
            state = self._load()
            for ident, sha in refs.items():
                seen = self._read(ident, sha)
                state.pop(ident, None)
                if seen is not None and extract(seen[1]) is not None:
                    state[ident] = [sha, grant]
            save_json_state(self._file, dict(list(state.items())[-MAX_TRACKED:]))

    def version(self, ident: str, key: str) -> str | None:
        """The content hash of the document version behind one listed invoice, or None when `key` is not the kept version's or it is not readable now."""
        with self._lock:
            sha, grant = self._load().get(ident, ("", ""))
        if not sha or key != _key(ident, sha) or not self._watching(grant):
            return None
        seen = self._read(ident, sha)
        return None if seen is None or extract(seen[1]) is None else sha

    def items(self) -> list[dict[str, Any]]:
        """Attention items for unresolved obligations. Without permitted, consistent payment records nothing is claimed as unpaid."""
        with self._lock:
            state = self._load()
        found, names = [], {}
        for ident, (sha, grant) in state.items():
            if not self._watching(grant) or (seen := self._read(ident, sha)) is None or (item := extract(seen[1])) is None:
                continue
            found.append((ident, item))
            names[ident] = seen[0]
        txs = self._payments() if found else None
        if txs is None:
            return []
        today = self._today()
        return [
            {
                "kind": "unpaid_invoice",
                "record_id": ident,
                "title": _title(item, names[ident]),
                "due_on": item.due.isoformat(),  # the invoice's own due day, a calendar date (the Today strip counts it)
                "priority": "urgent" if item.due < today else "normal",
                "key": _key(ident, state[ident][0]),
                "area": load_rules().document_index_source,
            }
            for ident, item in unpaid(found, txs)
        ]


def _key(ident: str, sha: str) -> str:
    """The listed line's identity: the document's source id and the version it was read from."""
    return f"invoice:{ident}:{sha[:16]}"


def _title(item: Obligation, name: str) -> str:
    text = f"{item.payee[:60]}: {item.currency} {item.amount} due {item.due.isoformat()}; no recorded payment found. Source: {name}"
    return "".join(c if c >= " " else " " for c in text)[:200]
