"""Turns what the source indexes report into the API 1.1 `Coverage` object, and decides which limitations that coverage requires.

Honest by construction: an index that is still scanning, paused or holding pending items is `indexing`; failed or unsupported items make it `partial`; only a finished scan with
nothing pending, failed or unsupported is `complete`. A source type the Core cannot report on contributes an unknown total (`null`) and a `partial` state, never a guess.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

FAILED_REASON = {"corrupt": "corrupt", "oversized": "too_large", "unreadable": "extraction_failed", "malformed_message": "corrupt", "timeout": "timeout"}
Provider = Callable[[], Mapping[str, Any]]


def _bump(into: dict[str, int], key: str, amount: int) -> None:
    if amount > 0:
        into[key] = into.get(key, 0) + amount


def _tally(report: Mapping[str, Any], pending: dict[str, int], failed: dict[str, int]) -> None:
    """Add one source's pending and failed counts into the running totals, by reason."""
    _bump(pending, "not_yet_indexed", int(report["pending"]))
    _bump(pending, "unsupported_source", int(report.get("unsupported", 0)))
    counted = 0
    for reason, count in report.get("failed_reasons", {}).items():
        _bump(failed, FAILED_REASON.get(reason, "extraction_failed"), int(count))
        counted += int(count)
    _bump(failed, "extraction_failed", int(report["failed"]) - counted)


def _overall_state(scanning: bool, unknown: bool, pending: dict[str, int], failed: dict[str, int]) -> str:
    """indexing while any source scans or is pending, partial while anything is pending, failed or unknown, else complete."""
    if scanning or pending.get("not_yet_indexed"):
        pending.setdefault("not_yet_indexed", 0)
        return "indexing"
    if pending or failed or unknown:
        if unknown and not pending and not failed:
            pending["not_yet_indexed"] = 0  # coverage of that source is not reported: partial with an unknown total, never "complete"
        return "partial"
    return "complete"


def build_coverage(source_types: Iterable[str], providers: Mapping[str, Provider], now: datetime) -> dict[str, Any]:
    """Build a coverage report that says how many sources were searched and whether any are unknown or scanning."""
    searched = total = 0
    unknown = scanning = False
    pending: dict[str, int] = {}
    failed: dict[str, int] = {}
    sources: list[dict[str, Any]] = []
    for source_type in sorted(set(source_types)):
        provider = providers.get(source_type)
        if provider is None:
            unknown = True
            sources.append({"source_type": source_type, "state": "partial", "searched": 0, "total": None})
            continue
        report = provider()
        sources.append(_source_coverage(source_type, report))
        unknown = unknown or _limited(report)
        searched += int(report["searched"])
        total += int(report["total"])
        _tally(report, pending, failed)
        scanning = scanning or _still_scanning(report)
    state = _overall_state(scanning, unknown, pending, failed)
    return {
        "state": state,
        "searched": searched,
        "total": None if unknown else total,
        "pending": [{"category": k, "count": v} for k, v in sorted(pending.items())],
        "failed": [{"reason_code": k, "count": v} for k, v in sorted(failed.items())],
        "as_of": now.astimezone(UTC).isoformat(timespec="seconds"),
        **({"sources": sources} if sources else {}),
    }


def _still_scanning(report: Mapping[str, Any]) -> bool:
    return (not report["scan_complete"] and not report.get("coverage_limited")) or report["paused"] is not None or int(report.get("arrivals_queued", 0)) > 0


def _limited(report: Mapping[str, Any]) -> bool:
    """The source's total is not known to be covered: its listing is limited, or this search hit its result limit (PRD-Q09)."""
    return bool(report.get("coverage_limited") or report.get("result_limited"))


def _source_coverage(source_type: str, report: Mapping[str, Any]) -> dict[str, Any]:
    limited = _limited(report)
    indexing = _still_scanning(report) or int(report["pending"]) > 0
    partial = limited or int(report["failed"]) > 0 or int(report.get("unsupported", 0)) > 0
    state = "indexing" if indexing else ("partial" if partial else "complete")
    entry = {"source_type": source_type, "state": state, "searched": int(report["searched"]), "total": None if limited else int(report["total"])}
    return entry | ({"excluded": str(report["excluded"])} if report.get("excluded") else {})


def required_limitations(coverage: Mapping[str, Any]) -> list[str]:
    """The limitations the 1.1 contract ties to this coverage (it rejects an envelope that has one without the other)."""
    out = ["indexing_incomplete"] if coverage["state"] == "indexing" else []
    categories = {p["category"] for p in coverage["pending"]}
    if "unsupported_source" in categories:
        out.append("source_unsupported")
    if "os_access" in categories:
        out.append("os_access_missing")
    if coverage["failed"] or (coverage["state"] == "partial" and "not_yet_indexed" in categories):
        out.append("partial_work")
    return out
