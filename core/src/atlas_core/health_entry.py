"""Save a reading entered by the owner; never estimate, infer or advise."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import secrets
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from .contracts import validate
from .errors import CoreError
from .health_calc import HEALTH_DOMAIN
from .health_export import load_export
from .health_history import MAX_GOALS, can_total, goal_status, goal_target
from .records import Record
from .recordstore import StoredRecords, StoreError

DECIMAL = re.compile(r"-?[0-9]{1,9}(?:\.[0-9]{1,6})?\Z")


CSV_FIELDS = ("observed_at", "measure", "unit", "value", "basis")
MAX_IMPORT_ROWS = 250
MAX_IMPORT_BYTES = 16_384
_SUGGESTION = re.compile(r"[^\x00-\x1f0-9]{1,200}")  # words only: every number on the page is computed by code
MAX_WELLNESS_FIELD_BYTES = 8_192


def _reading(domain: str, body: dict[str, Any], c_now: datetime, source: str) -> Record:
    try:
        when = datetime.fromisoformat(body["observed_at"].replace("Z", "+00:00"))
        if when.utcoffset() is None or when > c_now or not DECIMAL.fullmatch(body["value"]):
            raise ValueError
        measure, unit = body["measure"].strip(), body["unit"].strip()
        if not measure or not unit:
            raise ValueError
        fields = {"measure": measure, "unit": unit, "value": body["value"], "basis": body["basis"], "source": source}
        return Record(body["id"], domain, when.astimezone(UTC).isoformat(), measure, fields)
    except ValueError:
        raise CoreError("invalid_request") from None


def save_owner_health_reading(
    store: StoredRecords,
    body: dict[str, Any],
    *,
    c_now: datetime,
    permitted: Callable[[], bool],
    commit_if_permitted: Callable[[Callable[[], None]], bool],
) -> dict[str, Any]:
    """Save one owner health reading from the request body when the owner is permitted."""
    if not permitted():
        raise CoreError("source_denied")
    record = _reading(store.domain, body, c_now, "Owner entry")
    try:
        added = store.import_owner_health([record], commit_if_permitted, origin="owner_health_entry")
    except StoreError as error:
        raise CoreError("source_denied" if error.code == "source_denied" else "conflict") from None
    return {"id": record.record_id, "status": "saved" if added else "already_saved"}


def _parse_csv(text: str, c_now: datetime, origins: dict[str, str] | None = None) -> list[Record]:
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:
        raise CoreError("invalid_request") from None
    if size > MAX_IMPORT_BYTES:
        raise CoreError("invalid_request")
    reader = csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    records: list[Record] = []
    try:
        if tuple(next(reader, [])) != CSV_FIELDS:
            raise CoreError("invalid_request")
        for cells in reader:
            if len(records) >= MAX_IMPORT_ROWS or len(cells) != len(CSV_FIELDS):
                raise CoreError("invalid_request")
            body = {**dict(zip(CSV_FIELDS, cells, strict=True)), "id": "csv-provisional"}
            validate("OwnerHealthReading", body, "1.1")
            reading = _reading(HEALTH_DOMAIN, body, c_now, "Owner CSV")
            key = json.dumps([reading.date, dict(reading.fields)], sort_keys=True).encode()
            record = Record("csv-" + hashlib.sha256(key).hexdigest(), reading.domain, reading.date, reading.title, reading.fields)
            records.append(record)
            if origins is not None:
                origins[record.record_id] = json.dumps({"kind": "owner_csv", "row": len(records)}, sort_keys=True)
    except csv.Error:
        raise CoreError("invalid_request") from None
    if not records:
        raise CoreError("invalid_request")
    return records


def import_owner_health_csv(
    store: StoredRecords, text: str, *, c_now: datetime, permitted: Callable[[], bool], commit_if_permitted: Callable[[Callable[[], None]], bool]
) -> dict[str, Any]:
    """Import owner health readings from a CSV file when the owner is permitted."""
    if not permitted():
        raise CoreError("source_denied")
    locators: dict[str, str] = {}
    records = _parse_csv(text, c_now, locators)
    digest = hashlib.sha256(text.encode()).hexdigest()
    locators = {ident: json.dumps({**json.loads(locator), "sha256": digest}, sort_keys=True) for ident, locator in locators.items()}
    if not permitted():
        raise CoreError("source_denied")
    try:
        added = store.import_owner_health(records, commit_if_permitted, origins=locators)
    except StoreError as error:
        raise CoreError("source_denied" if error.code == "source_denied" else "conflict") from None
    return {"imported": added, "duplicates": len(records) - added}


def import_owner_health_export(
    store: StoredRecords, body: dict[str, str], *, c_now: datetime, permitted: Callable[[], bool], commit_if_permitted: Callable[[Callable[[], None]], bool]
) -> dict[str, Any]:
    """Import owner health readings from an export file when the owner is permitted."""
    try:
        first, last = date.fromisoformat(body["first"]), date.fromisoformat(body["last"])
    except ValueError:
        raise CoreError("invalid_request") from None
    collected: dict[str, dict[str, Any]] = {}
    records, omitted = load_export(Path(body["path"]), first, last, c_now, permitted, collected)
    locators = {ident: json.dumps(locator, sort_keys=True) for ident, locator in collected.items()}
    if not permitted():
        raise CoreError("source_denied")
    try:
        added = store.import_owner_health(records, commit_if_permitted, origin="owner_apple_health_export", origins=locators) if records else 0
    except StoreError as error:
        raise CoreError("source_denied" if error.code == "source_denied" else "conflict") from None
    if not permitted():
        raise CoreError("source_denied")
    return {"imported": added, "duplicates": len(records) - added, "skipped": sum(omitted.values()), "omitted": omitted}


HEALTHKIT_SOURCE = "HealthKit"


def import_healthkit_samples(
    store: StoredRecords, body: dict[str, Any], *, c_now: datetime, permitted: Callable[[], bool], commit_if_permitted: Callable[[Callable[[], None]], bool]
) -> dict[str, Any]:
    """HLT-03 Core side: a batch from a signed owner Apple client. Every sample is checked before any is stored, the batch is one transaction, and the
    record id is derived from the HealthKit sample id so a resent sample is a duplicate. Refusals name the rule, never the value."""
    if not permitted():
        raise CoreError("source_denied")
    samples = body.get("samples")
    if not isinstance(samples, list) or not samples or len(samples) > MAX_IMPORT_ROWS:
        raise CoreError("invalid_request")
    records: list[Record] = []
    locators: dict[str, str] = {}
    for position, sample in enumerate(samples, start=1):
        if not isinstance(sample, dict):
            raise CoreError("invalid_request")
        validate("OwnerHealthKitSamples", {"samples": [sample]}, "1.1")
        reading = _reading(HEALTH_DOMAIN, sample, c_now, HEALTHKIT_SOURCE)
        ident = "hk-" + hashlib.sha256(sample["id"].encode()).hexdigest()
        records.append(Record(ident, reading.domain, reading.date, reading.title, reading.fields))
        locators[ident] = json.dumps({"kind": "healthkit_sample", "batch_position": position}, sort_keys=True)
    if not permitted():
        raise CoreError("source_denied")
    try:
        added = store.import_owner_health(records, commit_if_permitted, origin="healthkit_import", origins=locators)
    except StoreError as error:
        raise CoreError("source_denied" if error.code == "source_denied" else "conflict") from None
    return {"imported": added, "duplicates": len(records) - added}


def owner_medication_log(
    store: StoredRecords,
    body: dict[str, Any] | None,
    *,
    c_now: datetime,
    permitted: Callable[[], bool],
    commit_if_permitted: Callable[[Callable[[], None]], bool],
) -> dict[str, Any]:
    """Record the owner's own words only, not a prescription, instruction, schedule or recommendation."""
    if not permitted():
        raise CoreError("source_denied")
    if body is None or "before" in body:
        try:
            result = store.owner_medication_log(None if body is None else body["before"])
        except StoreError as error:
            raise CoreError("not_found" if error.code == "not_found" else "conflict") from None
        if not permitted():
            raise CoreError("source_denied")
        return result
    entry = dict(body)
    if "name" in entry:
        try:
            entered = datetime.fromisoformat(entry["recorded_at"].replace("Z", "+00:00"))
            name = " ".join(entry["name"].split())
            if not name or entered.utcoffset() is None or entered > c_now:
                raise ValueError
            entry.update(recorded_at=entered.astimezone(UTC).replace(microsecond=0).isoformat(), name=name, note=entry["note"].strip())
        except (ValueError, OverflowError):
            raise CoreError("invalid_request") from None
    try:
        status = store.change_owner_medication_log(entry, commit_if_permitted)
    except StoreError as error:
        raise CoreError("source_denied" if error.code == "source_denied" else "conflict") from None
    return {"id": entry["id"], "status": status}


def owner_wellness_plan(
    store: StoredRecords,
    draft: dict[str, Any] | None,
    *,
    permitted: Callable[[], bool],
    commit_if_permitted: Callable[[Callable[[], None]], bool],
) -> dict[str, Any]:
    """The owner's current written plan only; never used as advice, inference or a reading."""
    if not permitted():
        raise CoreError("source_denied")
    if draft is not None:
        try:
            if any("\x00" in draft[name] or len(draft[name].encode()) > MAX_WELLNESS_FIELD_BYTES for name in ("meals", "fitness")):
                raise ValueError
        except ValueError:
            raise CoreError("invalid_request") from None
    try:
        result = store.owner_wellness_plan(draft, commit_if_permitted)
    except StoreError as error:
        raise CoreError("source_denied" if error.code == "source_denied" else "conflict") from None
    if not permitted():
        raise CoreError("source_denied")
    return result


def owner_health_goals(
    store: StoredRecords,
    body: dict[str, Any] | None,
    *,
    today: date,
    permitted: Callable[[], bool],
    commit_if_permitted: Callable[[Callable[[], None]], bool],
    suggest: Callable[[list[str]], tuple[str, list[str]]],
) -> dict[str, Any]:
    """SCR-03: the owner's goals with progress by code. `add` and `remove` change them; `review` is the goal workflow: code measures every
    goal, the local model words one next step for each goal not met (`suggest`), and code keeps only steps that carry no number."""
    if not permitted():
        raise CoreError("source_denied")
    records = list(store.records.values())
    revision, goals = store.health_goals()
    action = None if body is None else body["action"]
    if body is not None and action in ("add", "remove"):
        if body["revision"] != revision:
            raise CoreError("conflict")
        if action == "add":
            goals = [*goals, _new_goal(body, records, goals, today)]
        else:
            if all(goal["id"] != body["id"] for goal in goals):
                raise CoreError("not_found")
            goals = [goal for goal in goals if goal["id"] != body["id"]]
        try:
            revision = store.save_health_goals(revision, goals, commit_if_permitted)
        except StoreError as error:
            raise CoreError("source_denied" if error.code == "source_denied" else "conflict") from None
    statuses = [goal_status(goal, records, today) for goal in goals]
    result: dict[str, Any] = {"revision": revision, "goals": statuses}
    if action == "review":
        result["review"] = _review(statuses, suggest)
    if not permitted():
        raise CoreError("source_denied")
    return result


def _new_goal(body: dict[str, Any], records: list[Record], goals: list[dict[str, str]], today: date) -> dict[str, str]:
    measure, unit = body["measure"], body["unit"]
    target = goal_target(body["target"])
    known = any(record.fields["measure"] == measure and record.fields["unit"] == unit for record in records)
    if target is None or not known or (body["kind"] == "daily" and not can_total(measure, unit)):
        raise CoreError("invalid_request")
    if len(goals) >= MAX_GOALS:
        raise CoreError("conflict")
    kept = {"measure": measure, "unit": unit, "kind": body["kind"], "direction": body["direction"]}
    return {"id": secrets.token_hex(8), **kept, "target": format(target, "f"), "set_on": today.isoformat()}


def _review(statuses: list[dict[str, Any]], suggest: Callable[[list[str]], tuple[str, list[str]]]) -> dict[str, Any]:
    open_goals = [status for status in statuses if status["finding"] != "met"]
    if not open_goals:
        return {"state": "nothing_to_suggest", "suggestions": []}
    facts = []
    for status in open_goals:
        goal = status["goal"]
        words = "latest reading" if goal["kind"] == "latest" else "each day's total"
        finding = "no recent readings" if status["finding"] == "no_recent_readings" else "not met yet"
        facts.append(f"{goal['measure']} ({goal['unit']}): {words} {goal['direction'].replace('_', ' ')} the target; {finding}")
    state, texts = suggest(facts)
    steps = [{"id": status["goal"]["id"], "text": text} for status, text in zip(open_goals, texts, strict=False) if _SUGGESTION.fullmatch(text)]
    return {"state": state if state != "suggested" or steps else "nothing_to_suggest", "suggestions": steps}
