"""GET /v1/sources: one plain row per source the owner can connect, from the grant state and each connector's own state.

Pure: the caller passes the facts (current grants, the source types this Core offers, deferred types, the Gmail link state and whether
the weather settings file exists) and the table of sources, which is data in policy-rules.json (`connectable_sources`). No path,
token, key or provider text enters a row; every detail is one of the fixed sentences below.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

SourceRows = dict[str, list[dict[str, Any]]]


@dataclass(frozen=True)
class SourceFacts:
    """What the Core knows about the owner's sources right now. Nothing here is a path or a secret."""

    granted: frozenset[str] = frozenset()  # policy source types with a current, unrevoked grant
    offered: frozenset[str] = frozenset()  # policy source types this Core lets the owner turn on
    deferred: frozenset[str] = frozenset()  # policy source types whose decision is deferred
    waiting_for_backup: frozenset[str] = frozenset()  # policy source types that open after one backup was made and restored as a test (G-O05)
    gmail: str = "not_configured"  # not_configured, connected, not_connected, waiting or unavailable (the Gmail link state)
    trips_open: bool = False  # the Travel records may be read (they stand under the calendar or travel grant)
    weather_configured: bool = False  # the owner's weather settings are saved


def _row(source: Mapping[str, Any], status: str, detail: str, action: str | None, explain_next: str) -> dict[str, Any]:
    return {"id": source["id"], "title": source["title"], "status": status, "detail": detail, "action": action, "explain_next": explain_next}


def _gmail(source: Mapping[str, Any], facts: SourceFacts) -> dict[str, Any]:
    kind = source["source_type"]
    if facts.gmail == "not_configured":
        return _row(source, "blocked", "Needs your Google client file.", "setup", "Add your Google client file to the Atlas data folder.")
    if kind not in facts.granted:
        return _row(source, "not_connected", "Atlas cannot read your Gmail yet.", "allow", "Allow Gmail, then connect it.")
    if facts.gmail == "connected":
        return _row(source, "connected", "Gmail is connected.", None, "Ask Atlas about your mail.")
    if facts.gmail == "waiting":
        return _row(source, "not_connected", "Waiting for you to finish Google sign-in.", "connect", "Finish the Google sign-in window.")
    return _row(source, "not_connected", "Gmail is allowed but not connected.", "connect", "Choose Connect Gmail.")


def _weather(source: Mapping[str, Any], facts: SourceFacts) -> dict[str, Any]:
    if facts.weather_configured:
        return _row(source, "connected", "Weather for your saved city.", None, "Ask Atlas about the weather.")
    return _row(source, "needs_setup", "No city saved for weather yet.", "setup", "Save your city in Settings.")


def _travel(source: Mapping[str, Any], facts: SourceFacts) -> dict[str, Any]:
    if facts.trips_open:
        return _row(source, "connected", "Trips from your calendar and chat.", None, "Tell Atlas about a trip in Chat.")
    return _row(source, "needs_setup", "Travel reads your calendar.", "setup", "Allow Calendar, then tell Atlas about a trip in Chat.")


def _policy(source: Mapping[str, Any], facts: SourceFacts) -> dict[str, Any]:
    kind = source["source_type"]
    if kind in facts.deferred:
        return _row(source, "blocked", "Waiting on a later release decision.", None, "Nothing to do yet.")
    if kind in facts.granted:
        return _row(source, "connected", "Atlas can read these.", None, "Ask Atlas a question about them.")
    if kind in facts.waiting_for_backup:
        return _row(source, "blocked", "Opens after one tested backup.", "setup", "Make a backup in Settings, Backup. Atlas tests it, then opens this.")
    if kind in facts.offered:
        return _row(source, "not_connected", "Atlas cannot read these yet.", "allow", "Choose Allow to let Atlas read them.")
    return _row(source, "needs_setup", "Not set up on this device yet.", "setup", "Finish its setup in Settings.")


def build_sources(facts: SourceFacts, table: Sequence[Mapping[str, Any]]) -> SourceRows:
    """Return {"sources": [...]}: exactly one row per entry of `table`, in its order. A connector row follows its connector's own state."""
    rows: list[dict[str, Any]] = []
    for source in table:
        connector = source.get("connector")
        if connector == "gmail":
            rows.append(_gmail(source, facts))
        elif connector == "weather":
            rows.append(_weather(source, facts))
        elif connector == "travel":
            rows.append(_travel(source, facts))
        else:
            rows.append(_policy(source, facts))
    return {"sources": rows}
