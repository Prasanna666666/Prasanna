"""PRD-4-03: one read-only queue across the owner's three monitors, built from their existing durable ledgers.

The source watchers (`watch`), the reviewed invoice plan (`invoice`) and the follow-up items of a reviewed follow-up plan (`follow_up`) each keep their own
file and their own state. This module only reads what those monitors already report and orders it. It writes nothing, adds no field to any persisted
format and changes no contract. Each entry is content-free: an opaque item key, times, counts, codes and the stop condition.

What is not recorded is shown as null, never inferred: a watcher has no model choice, so its `selected_by` is null; a follow-up item has no check count of
its own, so its `check_count` is null (the plan row carries the checks run today).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

MONITORS = ("watch", "invoice", "follow_up")
_ORDER = {name: index for index, name in enumerate(MONITORS)}
ENTRY_KEYS = ("monitor", "item", "next_check", "check_count", "stop_condition", "selected_by", "status")


def _entry(
    monitor: str, item: str, next_check: str | None, check_count: int | None, stop_condition: str | None, selected_by: str | None, status: str
) -> dict[str, Any]:
    return {
        "monitor": monitor,
        "item": item,
        "next_check": next_check,
        "check_count": check_count,
        "stop_condition": stop_condition,
        "selected_by": selected_by,
        "status": status,
    }


def watch_entries(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One entry per source watcher, from the watcher listing (`SourceWatchers.listing()["watchers"]`)."""
    return [
        _entry(
            "watch",
            str(row["watcher_id"]),
            row.get("next_poll_at"),
            int(row.get("polls_today", 0)),
            row.get("stop_after") or "owner stops or pauses",
            None,
            str(row["state"]),
        )
        for row in rows
    ]


def plan_entry(monitor: str, next_check: str | None, checks_today: int, stop_after: str | None, status: str) -> dict[str, Any]:
    """The reviewed plan's own row: the invoice plan, or the follow-up plan as a whole. Its checks are the ones run today."""
    return _entry(monitor, "plan", next_check, checks_today, stop_after or "owner stops or pauses", None, status)


def follow_up_entries(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One entry per tracked follow-up item, from `FollowUpMonitor.follow_ups()`. The model's choice and the stop line are the reviewed ones."""
    return [
        _entry(
            "follow_up",
            str(row["item"]),
            row.get("next_check"),
            None,
            row.get("stop_when"),
            row.get("selected_by"),
            str(row["status"]),
        )
        for row in rows
    ]


def build(watch: Iterable[Mapping[str, Any]], plans: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """The queue: entries ordered by next check (nothing scheduled last), then by monitor and item. Pure; the inputs are not changed."""
    entries = [*watch_entries(watch), *[dict(entry) for entry in plans]]
    entries.sort(key=lambda e: (e["next_check"] is None, e["next_check"] or "", _ORDER[e["monitor"]], e["item"]))
    return {"entries": entries}
