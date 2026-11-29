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
  (a kind and record ids, as the notification file does): no title, amount, date or text. When the owner opens the briefing, each item's details are read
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
import os
import re
import secrets
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta, tzinfo
from datetime import time as clock_time
from pathlib import Path
from typing import Any

from .errors import CoreError
from .watchers import Notification

FILE = "briefing.json"
CADENCES = ("daily", "weekdays", "weekly")
AREAS = ("attention", "deadlines", "travel", "unusual_expenses", "changes", "weather", "travel_updates")
NETWORK_AREAS = frozenset({"weather", "travel_updates"})  # need the public network: never fetched by a briefing
MAX_ITEMS = 20
MAX_KEPT = 14  # briefings remembered (content-free)
MAX_REPORTED = 2000  # item keys remembered for "already reported"
UNUSUAL_LOOKBACK_DAYS = 31
OVERDUE_DAYS = 7  # a deadline missed this many days ago or less is still listed (urgent)
REPORT_ONCE = frozenset({"unusual_expense"})
RECORD_ID = re.compile(r"[A-Za-z0-9._-]{1,120}\Z")

Collector = Callable[[], dict[str, Any] | None]


def briefing_id(period: str) -> str:
    """A content-free identifier of one period's briefing."""
    return "b" + hashlib.sha256(f"briefing:{period}".encode()).hexdigest()[:31]


def item_id(key: str) -> str:
    return "i" + hashlib.sha256(key.encode()).hexdigest()[:31]


def _moment(text: object) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        value = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo else None  # a time with no offset names no moment: skipped, never guessed


def _line(text: object) -> str:
    return " ".join(str(text).split())[:200]


def _item(key: str, kind: str, record_id: str, **fields: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "key": key,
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
        due = _moment(fields.get("due"))
        if due is not None and now - timedelta(days=OVERDUE_DAYS) <= due < end:
            urgent = due - now <= timedelta(days=1)
            deadlines.append(
                _item(
                    f"deadline:{record_id}:{due.isoformat()}",
                    "deadline",
                    record_id,
                    title=_line(title),
                    priority="urgent" if urgent else "normal",
                    at=due.isoformat(),
                    days_until=(due.astimezone(tz).date() - local_now.date()).days,
                )
            )
        starts = _moment(fields.get("starts")) or (_moment(fields.get("departs")) if domain == "travel" else None)
        if starts is not None and now <= starts < end and domain in ("calendar", "travel"):
            kind = "trip" if domain == "travel" else "event"
            entry = _item(
                f"{kind}:{record_id}:{starts.isoformat()}",
                kind,
                record_id,
                title=_line(title),
                at=starts.isoformat(),
                days_until=(starts.astimezone(tz).date() - local_now.date()).days,
            )
            (travel if domain == "travel" else deadlines).append(entry)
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


class BriefingSources:
    """The collectors a briefing reads. Each returns None when this Core does not have that source; each checks its own grant."""

    def __init__(
        self,
        attention: Collector | None = None,
        records: Callable[[], list[tuple[str, str, str, Mapping[str, Any]]]] | None = None,
        finance: Collector | None = None,
        changes: Collector | None = None,
    ) -> None:
        self.attention, self.records, self.finance, self.changes = attention, records, finance, changes

    def collect(self, now: datetime, cadence: str, tz: tzinfo | None) -> dict[str, dict[str, Any]]:
        sections = {"attention": attention_section(None if self.attention is None else self.attention())}
        sections.update(upcoming_sections(None if self.records is None else self.records(), now, cadence, tz))
        sections["unusual_expenses"] = unusual_section(_offered(self.finance), now, tz)
        sections["changes"] = changes_section(None if self.changes is None else self.changes())
        for area in NETWORK_AREAS:
            sections[area] = {"state": "unavailable", "reason": "network_off", "items": []}  # never fetched: a briefing makes no network request
        for section in sections.values():
            section["items"] = [i for i in section["items"] if RECORD_ID.match(i["record_id"])]  # an id the contract cannot carry is not shown (never altered)
            section["items"].sort(key=lambda i: (i["priority"] != "urgent", i["at"] or "", i["key"]))
        return sections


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
    if not (isinstance(hour, int) and 0 <= hour <= 23 and isinstance(minute, int) and 0 <= minute <= 59):  # noqa: PLR2004
        return None
    if raw["cadence"] == "weekly":
        if not (isinstance(weekday, int) and 0 <= weekday <= 6):  # noqa: PLR2004
            return None
    else:
        weekday = None
    return {"cadence": raw["cadence"], "hour": hour, "minute": minute, "weekday": weekday}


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
        self._state = self._load()

    def _load(self) -> dict[str, Any]:
        state: dict[str, Any] = {"schedule": None, "set_at": None, "periods": [], "briefings": [], "reported": []}
        try:
            stored = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return state  # never set, or damaged: no schedule until the owner sets it again
        if isinstance(stored, dict):
            state["schedule"] = _valid_schedule(stored.get("schedule"))
            state["set_at"] = stored.get("set_at") if _moment(stored.get("set_at")) else None
            for key in ("periods", "reported"):
                state[key] = [p for p in stored.get(key, []) if isinstance(p, str)]
            state["briefings"] = [b for b in stored.get("briefings", []) if isinstance(b, dict) and isinstance(b.get("period"), str)]
        return state

    def _save(self) -> None:
        temporary = self._file.with_name(f".{FILE}.{secrets.token_hex(4)}")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(self._state, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self._file)

    # ---- when ------------------------------------------------------------------------------------------------------------------------------------
    def _moment_on(self, schedule: Mapping[str, Any], day: date) -> datetime:
        local = datetime.combine(day, clock_time(schedule["hour"], schedule["minute"]))
        return local.replace(tzinfo=self._tz) if self._tz is not None else local.astimezone()

    def _due(self, now: datetime) -> tuple[str, datetime] | None:
        """The period whose time has come and that has not been produced, if any (the most recent one only: no backlog)."""
        schedule, set_at = self._state["schedule"], _moment(self._state["set_at"])
        if schedule is None or set_at is None:
            return None
        today = now.astimezone(self._tz).date()
        for back in range(8):
            day = today - timedelta(days=back)
            period, at = period_of(schedule, day), self._moment_on(schedule, day)
            if period is None or at > now:
                continue
            if at < set_at or period in self._state["periods"]:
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
            if period is not None and at > now and period not in self._state["periods"]:
                return at
        return None

    # ---- running ---------------------------------------------------------------------------------------------------------------------------------
    def tick(self) -> str | None:
        """Called by the Core's background work: produce the due period's briefing once. Returns its id when one was produced."""
        with self._lock:
            now = self._clock()
            due = self._due(now)
            if due is None:
                return None
            period, _at = due
            schedule = self._state["schedule"]
            sections = self._sources.collect(now, schedule["cadence"], self._tz)
            reported = set(self._state["reported"])
            stored, newly = [], []
            for area in AREAS:
                section = sections[area]
                keys: list[list[Any]] = []
                already = 0
                for item in section["items"]:
                    if item["kind"] in REPORT_ONCE and item["key"] in reported:
                        already += 1
                        continue
                    if len(keys) < MAX_ITEMS:
                        keys.append([item["key"], item["key"] not in reported])
                        newly.append(item["key"])
                stored.append({"area": area, "state": section["state"], "reason": section["reason"], "keys": keys, "already_reported": already})
            identifier = briefing_id(period)
            self._state["periods"] = [*self._state["periods"], period][-200:]
            self._state["reported"] = [*[k for k in self._state["reported"] if k not in set(newly)], *newly][-MAX_REPORTED:]
            self._state["briefings"] = [
                *self._state["briefings"],
                {
                    "id": identifier,
                    "period": period,
                    "cadence": schedule["cadence"],
                    "generated_at": now.astimezone(UTC).replace(microsecond=0).isoformat(),
                    "sections": stored,
                },
            ][-MAX_KEPT:]
            self._save()
        if self._notify is not None:
            self._notify(Notification("briefing_ready", identifier, "normal", f"briefing:{period}"))  # content-free: a kind and an id
        return identifier

    # ---- what the owner sees and sets ------------------------------------------------------------------------------------------------------------
    def view(self) -> dict[str, Any]:
        """The schedule, when the next briefing is due, and the latest briefing with each item's details read again now under the current grants."""
        with self._lock:
            now = self._clock()
            next_at = self.next_at(now)
            out: dict[str, Any] = {
                "schedule": self._state["schedule"],
                "next_at": None if next_at is None else next_at.astimezone(UTC).replace(microsecond=0).isoformat(),
                "latest": None,
            }
            if not self._state["briefings"]:
                return out
            latest = self._state["briefings"][-1]
            live = self._sources.collect(now, latest["cadence"], self._tz)
        sections, skipped = [], []
        for stored in latest["sections"]:
            area = stored["area"]
            now_section = live[area]
            entry: dict[str, Any] = {
                "area": area,
                "state": now_section["state"],
                "reason": now_section["reason"],
                "items": [],
                "already_reported": int(stored.get("already_reported", 0)),
                "resolved": 0,
                "counts": now_section.get("counts"),
                "not_checked": now_section.get("not_checked", []),
            }
            if now_section["state"] in ("not_permitted", "unavailable"):
                skipped.append({"area": area, "reason": now_section["reason"]})  # withheld now, whatever it held when it was made
                entry["already_reported"] = 0
            else:
                by_key = {i["key"]: i for i in now_section["items"]}
                for key, new in stored["keys"]:
                    if key in by_key:
                        shown = {k: v for k, v in by_key[key].items() if k != "key"}
                        entry["items"].append({"id": item_id(key), **shown, "new": bool(new)})
                    else:
                        entry["resolved"] += 1  # listed then, gone now (an overlap fixed, a deadline moved)
                if stored["state"] != "ready" and not stored["keys"] and area != "changes":
                    entry["state"] = "empty" if now_section["state"] == "ready" else now_section["state"]  # nothing listed when it was made
            sections.append(entry)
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

    def set_schedule(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Set the schedule (`{"schedule": {...}}`) or turn it off (`{"schedule": null}`). A briefing already produced for a period stays the only one for it."""
        raw = body.get("schedule")
        schedule = None if raw is None else _valid_schedule(raw)
        if raw is not None and schedule is None:
            raise CoreError("invalid_request")
        with self._lock:
            self._state["schedule"] = schedule
            self._state["set_at"] = self._clock().isoformat() if schedule is not None else None
            self._save()
        return self.view()
