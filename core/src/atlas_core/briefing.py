"""The owner's scheduled briefing (UC-014, UC-029): at a time and cadence the owner chose, one briefing per period, from authorised local sources only.

* **Schedule.** Daily, on weekdays, or weekly on one day, at an hour and minute of the owner's local time. It is kept in the data folder, so a restart
  keeps it, and it is run by the Core's background tick. A period is produced at most once (its key is remembered): a restart, a second tick or a changed
  time never makes a second briefing for the same day or week. A period whose time came while the Core was off is produced once when it starts again;
  earlier periods are not produced in a backlog, and a period whose time was before the schedule was set is not produced at all.
* **Sources.** What needs the owner's attention (the Core's attention list), deadlines and calendar events and trips coming up in the owner's own records,
  unusual expenses (the Finance calculation, only under a current Finance grant) and what changed since the owner last looked (the UC-005 change log).
  A source that is not permitted now is skipped and the briefing says so; one this Core does not have is reported as unavailable. Weather and live travel
  updates need the network, which the briefing never uses: they are always reported as unavailable, and nothing is fetched.
* **Content-free at rest and in notifications.** The file holds the schedule, the period keys and, for each briefing, the keys of the items it listed
  (opaque fingerprints): no item title, amount, time or source record id. When the owner opens the briefing, each item's details are read
  again through the same guarded paths, so a grant withdrawn since withholds that section, and an item resolved since is counted as resolved. The
  notification that a briefing is ready carries its kind and id only.
* **Figures by code.** Every count, date difference and amount is computed by code from the records (amounts are the Finance calculation's exact
  decimals, passed through as text); nothing is estimated or written by a model.
* **Noise.** An item already listed in an earlier briefing is marked as not new; an unusual expense is listed in one briefing only (afterwards it is
  counted as already reported). Each section lists at most `MAX_ITEMS`, urgent first.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from datetime import UTC, date, datetime, timedelta, tzinfo
from datetime import time as clock_time
from pathlib import Path
from typing import Any

from .errors import CoreError
from .state_file import save_json_state
from .watchers import Notification

FILE = "briefing.json"
CADENCES = ("daily", "weekdays", "weekly")
AREAS = ("attention", "deadlines", "travel", "unusual_expenses", "changes", "weather", "travel_updates")
OPTIONAL_AREAS = ("planned_bills", "priority_mail", "connected_weather", "connected_travel_updates")
SCHEDULABLE_AREAS = (*AREAS, *OPTIONAL_AREAS)  # optional sources are never added to an existing schedule
NETWORK_AREAS = frozenset({"weather", "travel_updates"})  # need the public network: never fetched by a briefing
MAX_ITEMS = 20
MAX_KEPT = 14  # briefings remembered (content-free)
ITEM_KEY_FIELDS = 2
MAX_REPORTED = 2000  # item keys remembered for "already reported"
UNUSUAL_LOOKBACK_DAYS = 31
OVERDUE_DAYS = 7  # a deadline missed this many days ago or less is still listed (urgent)
REPORT_ONCE = frozenset({"unusual_expense", "priority_message", "trip_update"})
START_SOON = {"calendar": timedelta(hours=2), "travel": timedelta(days=1)}
RECORD_ID = re.compile(r"[A-Za-z0-9._-]{1,120}\Z")
ITEM_ID = re.compile(r"i[0-9a-f]{31}\Z")

Collector = Callable[[], dict[str, Any] | None]


def briefing_id(period: str) -> str:
    """A content-free identifier of one period's briefing."""
    return "b" + hashlib.sha256(f"briefing:{period}".encode()).hexdigest()[:31]


def item_id(key: str) -> str:
    """Return a stable item identifier derived from a key."""
    return "i" + hashlib.sha256(key.encode()).hexdigest()[:31]


def _opaque_key(value: str) -> str:
    """Preserve existing opaque keys while accepting pre-migration journals."""
    if ITEM_ID.fullmatch(value):
        return value
    kind, _, remainder = value.partition(":")
    if kind in ("deadline", "event", "trip"):
        record, _, recorded_at = remainder.partition(":")
        moment = _moment(recorded_at)
        if moment is not None:
            value = f"{kind}:{record}:{moment.astimezone(UTC).isoformat()}"
    return item_id(value)


def _moment(text: object) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        value = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo else None  # a time with no offset names no moment: skipped, never guessed


def _line(text: object) -> str:
    line = " ".join(str(text).split())
    return line if len(line) <= 200 else line[:199] + "…"  # noqa: PLR2004 - PRD-Q09: a cut line is marked as cut


def _item(key: str, kind: str, record_id: str, **fields: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "key": _opaque_key(key),
        "kind": kind,
        "record_id": str(record_id)[:200],
        "title": "",
        "priority": "normal",
        "at": None,
        "days_until": None,
        "amount": None,
        "typical": None,
        "currency": None,
        "category": None,
    }
    out.update(fields)
    return out


# ---- the sections, from what the Core holds ------------------------------------------------------------------------------------------------------
def attention_section(attention: dict[str, Any] | None) -> dict[str, Any]:
    """The Core's attention list (overlapping events, records that look recorded twice, a disk low on space), as items."""
    if attention is None:
        return {"state": "unavailable", "reason": "not_configured", "items": []}
    items = [
        _item(str(i["key"]), str(i["kind"]), str(i["record_id"]), title=_line(i.get("title", "")), priority=str(i.get("priority", "normal")))
        for i in attention.get("items", [])
    ]
    return {"state": "ready" if items else "empty", "reason": None, "items": items}


def horizon_days(cadence: str, today: date) -> int:
    """How far ahead a briefing looks: a week for a weekly one; otherwise to the end of the next day, or over the weekend on a Friday of a weekdays one."""
    if cadence == "weekly":
        return 7
    if cadence == "weekdays" and today.weekday() == 4:  # noqa: PLR2004  (Friday)
        return 3
    return 1


def _dated_record_deadlines(domain: str, record_id: str, title: str, fields: Mapping[str, Any], today: date, end: date) -> list[dict[str, Any]]:
    """Owner-entered dates are local calendar days, never guessed clock times."""
    if domain in ("admin", "projects", "commitments") and fields.get("status") != "open":
        return []
    if domain == "inventory" and fields.get("ownership_status") in ("returned", "sold"):
        return []
    kinds = {
        "admin": (("due_on", "Administrative deadline"), ("renewal_on", "Renewal due")),
        "projects": (("due_on", "Application follow-up" if fields.get("application_stage") else "Project deadline"),),
        "commitments": (("due_on", "Personal commitment"),),
        "inventory": (("return_by", "Return by"), ("warranty_until", "Warranty ends"), ("maintenance_due", "Maintenance due")),
    }[domain]
    if domain == "inventory" and fields.get("repair_status") == "in_progress":
        kinds = (*kinds, ("repair_due", "Repair follow-up"))
    items = []
    for field, label in kinds:
        raw = fields.get(field)
        if not isinstance(raw, str):
            continue
        try:
            due = date.fromisoformat(raw.strip())
        except ValueError:
            continue
        days = (due - today).days
        if days < -OVERDUE_DAYS or due >= end:
            continue
        high_priority = domain == "commitments" and fields.get("follow_up_priority") == "high"
        items.append(
            _item(
                f"{domain}:{field}:{record_id}:{due.isoformat()}",
                "deadline",
                record_id,
                title=_line(f"{label} {due.isoformat()}: {title}"),
                priority="urgent" if high_priority or days <= 1 else "normal",
                days_until=days,
            )
        )
    return items


def _due_entry(record_id: str, title: str, due: datetime, now: datetime, tz: tzinfo | None, local_today: date) -> dict[str, Any]:
    """A deadline item; urgent when it is due within a day."""
    return _item(
        f"deadline:{record_id}:{due.isoformat()}",
        "deadline",
        record_id,
        title=_line(title),
        priority="urgent" if due - now <= timedelta(days=1) else "normal",
        at=due.isoformat(),
        days_until=(due.astimezone(tz).date() - local_today).days,
    )


def _start_entry(domain: str, record_id: str, title: str, starts: datetime, now: datetime, tz: tzinfo | None, local_today: date) -> dict[str, Any]:
    """A calendar event or trip item; urgent when it starts within the domain's soon window."""
    kind = "trip" if domain == "travel" else "event"
    return _item(
        f"{kind}:{record_id}:{starts.isoformat()}",
        kind,
        record_id,
        title=_line(title),
        priority="urgent" if starts.astimezone(UTC) - now.astimezone(UTC) <= START_SOON[domain] else "normal",
        at=starts.isoformat(),
        days_until=(starts.astimezone(tz).date() - local_today).days,
    )


def upcoming_sections(
    records: list[tuple[str, str, str, Mapping[str, Any]]] | None, now: datetime, cadence: str, tz: tzinfo | None
) -> dict[str, dict[str, Any]]:
    """Deadlines (any own record's `due`), calendar events (`starts`) and trips (a travel record's `starts` or `departs`) coming up within the horizon.
    `records`: (domain, record id, title, fields). Dates are compared by code in the owner's local time; `days_until` is the number of local days from
    today. A record without a usable time is skipped, never guessed."""
    if records is None:
        blank = {"state": "unavailable", "reason": "not_configured", "items": []}
        return {"deadlines": dict(blank), "travel": dict(blank)}
    local_now = now.astimezone(tz)
    end = datetime.combine(local_now.date() + timedelta(days=horizon_days(cadence, local_now.date()) + 1), clock_time(0), tzinfo=local_now.tzinfo)
    deadlines: list[dict[str, Any]] = []
    travel: list[dict[str, Any]] = []
    for domain, record_id, title, fields in records:
        if domain in ("inventory", "admin", "projects", "commitments"):
            deadlines.extend(_dated_record_deadlines(domain, record_id, title, fields, local_now.date(), end.date()))
            continue
        if domain == "travel" and fields.get("journey_status") in ("visited", "not_taken"):
            continue  # past/not-taking is the owner's record only; no external booking is modified
        due = _moment(fields.get("due"))
        if due is not None and now - timedelta(days=OVERDUE_DAYS) <= due < end:
            deadlines.append(_due_entry(record_id, title, due, now, tz, local_now.date()))
        starts = _moment(fields.get("starts")) or (_moment(fields.get("departs")) if domain == "travel" else None)
        if starts is not None and now <= starts < end and domain in ("calendar", "travel"):
            (travel if domain == "travel" else deadlines).append(_start_entry(domain, record_id, title, starts, now, tz, local_now.date()))
    return {
        "deadlines": {"state": "ready" if deadlines else "empty", "reason": None, "items": deadlines},
        "travel": {"state": "ready" if travel else "empty", "reason": None, "items": travel},
    }


def unusual_section(finance: dict[str, Any] | None, now: datetime, tz: tzinfo | None) -> dict[str, Any]:
    """Unusual expenses of the last month, exactly as the Finance calculation found them (under the Finance grant: `denied` means nothing was read)."""
    if finance is None:
        return {"state": "unavailable", "reason": "not_configured", "items": []}
    if finance.get("state") == "denied":
        return {"state": "not_permitted", "reason": "not_permitted", "items": []}
    if finance.get("state") != "ready":
        return {"state": "empty", "reason": None, "items": []}
    today = now.astimezone(tz).date()
    items = []
    for u in finance.get("unusual", []):
        try:
            day = date.fromisoformat(str(u["day"]))
        except ValueError:
            continue
        ago = (today - day).days
        if 0 <= ago <= UNUSUAL_LOOKBACK_DAYS:
            items.append(
                _item(
                    f"unusual:{u['record_id']}",
                    "unusual_expense",
                    u["record_id"],
                    at=day.isoformat(),
                    days_until=-ago,
                    amount=str(u["amount"]),
                    typical=str(u["typical"]),
                    currency=str(u["currency"]),
                    category=_line(u["category"])[:60] or None,
                )
            )
    return {"state": "ready" if items else "empty", "reason": None, "items": items}


def changes_section(summary: dict[str, Any] | None) -> dict[str, Any]:
    """What changed since the owner last looked: the change log's counts (computed by code) and the sources it could not check now."""
    if summary is None:
        return {"state": "unavailable", "reason": "not_configured", "items": [], "counts": None, "not_checked": []}
    counts = {k: int(summary["counts"][k]) for k in ("added", "edited", "removed")}
    state = "ready" if summary["state"] == "changes" else "empty"
    return {"state": state, "reason": None, "items": [], "counts": counts, "not_checked": sorted(summary.get("not_checked", []))}


def planned_bill_section(finance: dict[str, Any] | None, now: datetime, cadence: str, tz: tzinfo | None) -> dict[str, Any]:
    """Dates explicitly entered by the owner; never infer that a bill is unpaid."""
    if finance is None:
        return {"state": "unavailable", "reason": "not_configured", "items": []}
    if finance.get("state") == "denied":
        return {"state": "not_permitted", "reason": "not_permitted", "items": []}
    if finance.get("state") == "failed":
        return {"state": "unavailable", "reason": "not_configured", "items": []}
    today = now.astimezone(tz).date()
    horizon = horizon_days(cadence, today)
    items = []
    for row in finance.get("bills", []):
        try:
            due = date.fromisoformat(row["date"])
            days = (due - today).days
        except (KeyError, TypeError, ValueError):
            continue
        if not -OVERDUE_DAYS <= days <= horizon:
            continue
        identity = row["id"]
        items.append(
            _item(
                f"planned_bill:{identity}:{due.isoformat()}",
                "bill_due",
                identity,
                title=_line(f"Review planned bill: {row['title']}"),
                priority="urgent" if days <= 1 else "normal",
                at=due.isoformat(),
                days_until=days,
            )
        )
    return {"state": "ready" if items else "empty", "reason": None, "items": items}


class BriefingSources:
    """The collectors a briefing reads. Each returns None when this Core does not have that source; each checks its own grant."""

    def __init__(
        self,
        attention: Collector | None = None,
        records: Callable[[], list[tuple[str, str, str, Mapping[str, Any]]]] | None = None,
        finance: Collector | None = None,
        changes: Collector | None = None,
        bills: Collector | None = None,
        finance_stamp: Callable[[], str | None] | None = None,
        optional_sections: Mapping[str, Collector] | None = None,
    ) -> None:
        self.attention, self.records, self.finance, self.changes = attention, records, finance, changes
        self.bills, self.finance_stamp = bills, finance_stamp
        self.optional_sections = dict(optional_sections or {})

    def collect(self, now: datetime, cadence: str, tz: tzinfo | None, selected: Iterable[str] = AREAS) -> dict[str, dict[str, Any]]:
        """Collect the briefing areas selected for a cadence and time zone, returning each area's content."""
        wanted = set(selected)
        restricted = wanted & {"unusual_expenses", "planned_bills"}
        stamp = self.finance_stamp() if self.finance_stamp is not None and restricted else None
        sections = self._source_sections(wanted, now, cadence, tz, stamp)
        sections.update(_unavailable_sections(wanted, self.optional_sections))
        self._apply_finance_gate(sections, restricted, stamp)
        for section in sections.values():
            section["items"] = [i for i in section["items"] if RECORD_ID.match(i["record_id"])]
            section["items"].sort(key=_item_order)
        return sections

    def _source_sections(self, wanted: set[str], now: datetime, cadence: str, tz: tzinfo | None, stamp: str | None) -> dict[str, dict[str, Any]]:
        """The areas this Core reads from its own collectors, each only when it was selected."""
        sections: dict[str, dict[str, Any]] = {}
        if "attention" in wanted:
            sections["attention"] = attention_section(None if self.attention is None else self.attention())
        if wanted & {"deadlines", "travel"}:
            upcoming = upcoming_sections(None if self.records is None else self.records(), now, cadence, tz)
            sections.update({area: value for area, value in upcoming.items() if area in wanted})
        if "unusual_expenses" in wanted:
            sections["unusual_expenses"] = unusual_section(self._restricted_read(self.finance, stamp), now, tz)
        if "planned_bills" in wanted:
            sections["planned_bills"] = planned_bill_section(self._restricted_read(self.bills, stamp), now, cadence, tz)
        if "changes" in wanted:
            sections["changes"] = changes_section(None if self.changes is None else self.changes())
        return sections

    def _apply_finance_gate(self, sections: dict[str, dict[str, Any]], restricted: set[str], stamp: str | None) -> None:
        """If the finance stamp changed while the restricted areas were read (or was never read), mark those areas not permitted."""
        if self.finance_stamp is not None and restricted and (stamp is None or self.finance_stamp() != stamp):
            for area in restricted:
                if sections[area]["state"] != "unavailable":
                    sections[area] = {"state": "not_permitted", "reason": "not_permitted", "items": []}

    def _restricted_read(self, call: Collector | None, stamp: str | None) -> dict[str, Any] | None:
        if call is not None and self.finance_stamp is not None and (stamp is None or self.finance_stamp() != stamp):
            return {"state": "denied"}
        return _offered(call)


def _unavailable_sections(wanted: set[str], optional_sections: Mapping[str, Collector]) -> dict[str, dict[str, Any]]:
    """Network areas (always off here) and optional areas, each either offered by its collector or marked unavailable."""
    sections: dict[str, dict[str, Any]] = {}
    for area in wanted & NETWORK_AREAS:
        sections[area] = {"state": "unavailable", "reason": "network_off", "items": []}
    for area in wanted & (set(OPTIONAL_AREAS) - {"planned_bills"}):
        sections[area] = _offered(optional_sections.get(area)) or {"state": "unavailable", "reason": "not_configured", "items": []}
    return sections


def _item_order(item: Mapping[str, Any]) -> tuple[bool, int, datetime, str]:
    at = _moment(item.get("at"))
    days = item.get("days_until")
    day_order = days if type(days) is int else 10**9
    # Keep date-only deadlines date-only on the wire, but sort their known day before applying tie-breaks.
    moment_order = datetime.max.replace(tzinfo=UTC) if at is None else at.astimezone(UTC)
    return item.get("priority") != "urgent", day_order, moment_order, str(item["key"])


def _offered(call: Collector | None) -> dict[str, Any] | None:
    if call is None:
        return None
    try:
        return call()
    except CoreError as error:
        if error.code == "not_found":
            return None  # this Core has no such source
        raise


# ---- the schedule ----------------------------------------------------------------------------------------------------------------------------------
def _valid_schedule(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or raw.get("cadence") not in CADENCES:
        return None
    hour, minute, weekday = raw.get("hour"), raw.get("minute", 0), raw.get("weekday")
    if not (type(hour) is int and 0 <= hour <= 23 and type(minute) is int and 0 <= minute <= 59):  # noqa: PLR2004
        return None
    if raw["cadence"] == "weekly":
        if not (type(weekday) is int and 0 <= weekday <= 6):  # noqa: PLR2004
            return None
    else:
        weekday = None
    schedule = {"cadence": raw["cadence"], "hour": hour, "minute": minute, "weekday": weekday}
    if "areas" in raw:
        areas = _valid_areas(raw["areas"])
        if areas is None:
            return None
        schedule["areas"] = [area for area in SCHEDULABLE_AREAS if area in areas]
    return schedule


def _valid_areas(areas: Any) -> list[str] | None:
    """A non-empty, duplicate-free list of schedulable area names, or None."""
    if not isinstance(areas, list) or not areas or not all(isinstance(area, str) and area in SCHEDULABLE_AREAS for area in areas):
        return None
    return None if len(set(areas)) != len(areas) else areas


def period_of(schedule: Mapping[str, Any], day: date) -> str | None:
    """The period a scheduled day belongs to, or None when the cadence has no briefing that day."""
    cadence = schedule["cadence"]
    if cadence == "weekdays" and day.weekday() >= 5:  # noqa: PLR2004
        return None
    if cadence == "weekly":
        if day.weekday() != schedule["weekday"]:
            return None
        year, week, _ = day.isocalendar()
        return f"{year}-W{week:02d}"
    return day.isoformat()


def _restore_briefings(value: Any) -> list[dict[str, Any]]:
    """Read old journals without retaining their raw source keys in the next saved snapshot."""
    if not isinstance(value, list):
        return []
    out = []
    for row in value[-MAX_KEPT:]:
        if not isinstance(row, dict) or not isinstance(row.get("period"), str) or not isinstance(row.get("sections"), list):
            continue
        sections = []
        for section in row["sections"]:
            if not isinstance(section, dict) or section.get("area") not in SCHEDULABLE_AREAS or not isinstance(section.get("keys"), list):
                continue
            keys = [
                [_opaque_key(entry[0]), bool(entry[1])]
                for entry in section["keys"]
                if isinstance(entry, list) and len(entry) == ITEM_KEY_FIELDS and isinstance(entry[0], str)
            ]
            sections.append({**section, "keys": keys})
        out.append({**row, "sections": sections})
    return out


class BriefingService:
    """The owner's briefing schedule and the briefings it produced, persisted (content-free) in `data_dir/briefing.json`."""

    def __init__(
        self,
        data_dir: Path,
        sources: BriefingSources,
        clock: Callable[[], datetime],
        notify: Callable[[Notification], Any] | None = None,
        tz: tzinfo | None = None,
    ) -> None:
        self._file, self._sources, self._clock, self._notify, self._tz = data_dir / FILE, sources, clock, notify, tz
        self._lock = threading.RLock()  # the tick thread and the API thread
        self._retrying_notice = False
        self._state = self._load()

    def _load(self) -> dict[str, Any]:
        state: dict[str, Any] = {"schedule": None, "set_at": None, "periods": [], "briefings": [], "reported": [], "pending_notice": None}
        try:
            stored = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return state  # never set, or damaged: no schedule until the owner sets it again
        if isinstance(stored, dict):
            state["schedule"] = _valid_schedule(stored.get("schedule"))
            state["set_at"] = stored.get("set_at") if _moment(stored.get("set_at")) else None
            for key in ("periods", "reported"):
                values = stored.get(key)
                if isinstance(values, list):
                    state[key] = [p for p in values if isinstance(p, str)]
            state["reported"] = [_opaque_key(value) for value in state["reported"]]
            state["briefings"] = _restore_briefings(stored.get("briefings"))
            pending = stored.get("pending_notice")
            if state["schedule"] and state["briefings"] and pending == state["briefings"][-1]["period"]:
                state["pending_notice"] = pending
        return state

    def _commit(self, changes: Mapping[str, Any]) -> None:
        """Publish the new in-memory state only after the atomic snapshot succeeds (caller holds the lock)."""
        candidate = {**self._state, **changes}
        save_json_state(self._file, candidate)
        self._state = candidate

    # ---- when ------------------------------------------------------------------------------------------------------------------------------------
    def _moment_on(self, schedule: Mapping[str, Any], day: date) -> datetime:
        local = datetime.combine(day, clock_time(schedule["hour"], schedule["minute"]))
        if self._tz is None:
            # System-local conversions honor the date's offset. A gap can normalize backward;
            # choose the later round trip only when neither fold is the requested wall time.
            choices = (local.astimezone(), local.replace(fold=1).astimezone())
            exact = [choice for choice in choices if choice.replace(tzinfo=None) == local]
            return min(exact, key=lambda value: value.astimezone(UTC)) if exact else max(choices, key=lambda value: value.astimezone(UTC))
        # Fold 0 is the first occurrence of an autumn repeat. A spring gap normalizes
        # forward by the gap, keeping the minute within the shifted hour.
        return local.replace(tzinfo=self._tz).astimezone(UTC).astimezone(self._tz)

    def _due(self, now: datetime) -> tuple[str, datetime] | None:
        """The period whose time has come and that has not been produced, if any (the most recent one only: no backlog)."""
        schedule, set_at = self._state["schedule"], _moment(self._state["set_at"])
        if schedule is None or set_at is None:
            return None
        today = now.astimezone(self._tz).date()
        current_utc, set_utc = now.astimezone(UTC), set_at.astimezone(UTC)
        for back in range(8):
            day = today - timedelta(days=back)
            period, at = period_of(schedule, day), self._moment_on(schedule, day)
            if period is None or at.astimezone(UTC) > current_utc:
                continue
            if at.astimezone(UTC) < set_utc or period in self._state["periods"]:
                return None
            if schedule["cadence"] == "weekly" or back == 0:
                return period, at
            return None  # a daily period from an earlier day is not produced late
        return None

    def next_at(self, now: datetime | None = None) -> datetime | None:
        """When the next briefing is due: now (its time has come and it is not produced yet) or the next scheduled moment."""
        schedule = self._state["schedule"]
        if schedule is None:
            return None
        now = now or self._clock()
        due = self._due(now)
        if due is not None:
            return due[1]
        today = now.astimezone(self._tz).date()
        for ahead in range(15):
            day = today + timedelta(days=ahead)
            period, at = period_of(schedule, day), self._moment_on(schedule, day)
            if period is not None and at.astimezone(UTC) > now.astimezone(UTC) and period not in self._state["periods"]:
                return at
        return None

    # ---- running ---------------------------------------------------------------------------------------------------------------------------------
    def _retry_latest_notice(self) -> None:
        notify = self._notify
        if notify is None:
            return
        with self._lock:
            period = self._state["pending_notice"]
            if period is None or self._retrying_notice:
                return
            self._retrying_notice = True
        try:
            identifier = briefing_id(period)
            if self.permits_notice(identifier):
                try:
                    result = notify(Notification("briefing_ready", identifier, "normal", f"briefing:{period}"))
                except OSError:
                    return
                if result == "unavailable":
                    return
            with self._lock, suppress(OSError):
                if self._state["pending_notice"] == period:
                    self._commit({"pending_notice": None})
        finally:
            with self._lock:
                self._retrying_notice = False

    def permits_notice(self, identifier: str) -> bool:
        """A scheduled reminder stays current for one day; do not alert for earlier or disabled briefings."""
        with self._lock:
            briefings = self._state["briefings"]
            since = _moment(self._state["set_at"])
            if self._state["schedule"] is None or not briefings or since is None or briefings[-1]["id"] != identifier:
                return False
            generated = _moment(briefings[-1]["generated_at"])
            return generated is not None and generated >= since.replace(microsecond=0) and timedelta(0) <= self._clock() - generated < timedelta(days=1)

    def tick(self) -> str | None:
        """Called by the Core's background work: produce the due period's briefing once. Returns its id when one was produced."""
        self._retry_latest_notice()
        with self._lock:
            now = self._clock()
            due = self._due(now)
            if due is None:
                return None
            period, _at = due
            schedule = self._state["schedule"]
            selected = schedule.get("areas", AREAS)
            sections = self._sources.collect(now, schedule["cadence"], self._tz, selected)
            reported = set(self._state["reported"])
            stored, newly = [], []
            for area in selected:
                section = sections[area]
                keys: list[list[Any]] = []
                already = omitted = 0
                for item in section["items"]:
                    if item["kind"] in REPORT_ONCE and item["key"] in reported:
                        already += 1
                        continue
                    if len(keys) < MAX_ITEMS:
                        keys.append([item["key"], item["key"] not in reported])
                        newly.append(item["key"])
                    else:
                        omitted += 1  # PRD-Q09: the cap is visible to the owner, never a silent drop
                stored.append(
                    {"area": area, "state": section["state"], "reason": section["reason"], "keys": keys, "already_reported": already, "omitted": omitted}
                )
            identifier = briefing_id(period)
            new_keys = set(newly)
            brief = {
                "id": identifier,
                "period": period,
                "cadence": schedule["cadence"],
                "generated_at": now.astimezone(UTC).replace(microsecond=0).isoformat(),
                "sections": stored,
            }
            self._commit(
                {
                    "periods": [*self._state["periods"], period][-200:],
                    "reported": [*[k for k in self._state["reported"] if k not in new_keys], *newly][-MAX_REPORTED:],
                    "briefings": [*self._state["briefings"], brief][-MAX_KEPT:],
                    "pending_notice": period if self._notify is not None else None,
                }
            )
        self._retry_latest_notice()
        return identifier

    # ---- what the owner sees and sets ------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _section_view(stored: dict[str, Any], now_section: dict[str, Any]) -> dict[str, Any]:
        area = stored["area"]
        entry: dict[str, Any] = {
            "area": area,
            "state": now_section["state"],
            "reason": now_section["reason"],
            "items": [],
            "already_reported": int(stored.get("already_reported", 0)),
            "omitted": int(stored.get("omitted", 0)),
            "resolved": 0,
            "counts": now_section.get("counts"),
            "not_checked": now_section.get("not_checked", []),
        }
        if now_section["state"] in ("not_permitted", "unavailable"):
            entry["already_reported"] = 0
            return entry
        by_key = {item["key"]: item for item in now_section["items"]}
        for key, new in stored["keys"]:
            if key in by_key:
                shown = {k: v for k, v in by_key[key].items() if k != "key"}
                entry["items"].append({"id": key, **shown, "new": bool(new)})
            else:
                entry["resolved"] += 1
        if stored["state"] != "ready" and not stored["keys"] and area != "changes" and now_section["state"] == "ready":
            entry["state"] = "empty"
        return entry

    def _zone_name(self, now: datetime) -> str:
        """The zone the schedule's times are read in, shown with the schedule so the owner can see it (UC-L21): the named zone, or the system zone with its offset."""
        if self._tz is not None:
            return str(self._tz)
        local = now.astimezone()
        return f"{local.tzname() or 'local'} (UTC{local.strftime('%z')})"

    def view(self) -> dict[str, Any]:
        """The schedule, when the next briefing is due, and the latest briefing with each item's details read again now under the current grants."""
        with self._lock:
            now = self._clock()
            next_at = self.next_at(now)
            out: dict[str, Any] = {
                "schedule": self._state["schedule"],
                "next_at": None if next_at is None else next_at.astimezone(UTC).replace(microsecond=0).isoformat(),
                "latest": None,
                "timezone": self._zone_name(now),
            }
            if not self._state["briefings"]:
                return out
            latest = self._state["briefings"][-1]
            enabled = set((self._state["schedule"] or {}).get("areas", AREAS))
            selected = [stored for stored in latest["sections"] if stored["area"] in enabled]
            live = self._sources.collect(now, latest["cadence"], self._tz, (stored["area"] for stored in selected))
        sections = [self._section_view(stored, live[stored["area"]]) for stored in selected]
        skipped = [{"area": section["area"], "reason": section["reason"]} for section in sections if section["state"] in ("not_permitted", "unavailable")]
        out["latest"] = {
            "id": latest["id"],
            "period": latest["period"],
            "cadence": latest["cadence"],
            "generated_at": latest["generated_at"],
            "opened_at": now.astimezone(UTC).replace(microsecond=0).isoformat(),
            "sections": sections,
            "skipped": skipped,
            "computed_by_code": True,
        }
        return out

    def set_schedule(self, body: Mapping[str, Any], *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Set the schedule (`{"schedule": {...}}`) or turn it off (`{"schedule": null}`). A briefing already produced for a period stays the only one for it."""
        raw = body.get("schedule")
        schedule = None if raw is None else _valid_schedule(raw)
        if raw is not None and schedule is None:
            raise CoreError("invalid_request")
        with self._lock:
            if not owner_active():
                raise CoreError("forbidden")
            self._commit({"schedule": schedule, "set_at": self._clock().isoformat() if schedule is not None else None, "pending_notice": None})
        return self.view()
