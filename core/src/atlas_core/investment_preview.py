"""Portable owner-invoked preview of one Atlas-formatted allocation snapshot."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime
from typing import Any, BinaryIO, TextIO

from .investment_attribution import Attribution, attributed_change
from .investment_fees import FeeScenario, compare_fees
from .investment_fx import FXAssumptions, apply_fx
from .investment_overlap import FundOverlap, disclosed_overlap
from .investment_performance import Benchmark, Performance, compare_benchmark, time_weighted
from .investment_snapshot import AllocationSnapshot, Holding, SnapshotError, allocation_snapshot, by_account, concentration

MAX_BYTES = 256 * 1024
MAX_POSITIONS = 1_000
MAX_VALUE_MINOR = 10**12
_FIELDS = {"position_id", "account_id", "pie_id", "instrument_id", "currency", "value_minor"}


@dataclass(frozen=True)
class Preview:
    """Preview of an investment portfolio: its allocation and performance."""

    allocation: AllocationSnapshot
    performance: Performance | None
    fees: FeeScenario | None = None
    benchmark: Benchmark | None = None
    fund_overlap: FundOverlap | None = None
    attribution: Attribution | None = None
    fx: FXAssumptions | None = None
    accounts: tuple[tuple[str, AllocationSnapshot], ...] = ()


def _unique_pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise SnapshotError("duplicate_field")
        result[key] = value
    return result


def _holding(row: Any, priced_on: date) -> Holding:
    if not isinstance(row, dict) or set(row) != _FIELDS:
        raise SnapshotError("invalid_position")
    parts = {k: row[k] for k in _FIELDS - {"value_minor"}}
    value = row["value_minor"]
    if not all(isinstance(part, str) for part in parts.values()) or type(value) is not int or not 0 <= value <= MAX_VALUE_MINOR:
        raise SnapshotError("invalid_position")
    return Holding(parts["position_id"], parts["account_id"], parts["pie_id"], parts["instrument_id"], parts["currency"], value, priced_on)


def _valuation_date(raw: Any, today: date) -> date:
    if not isinstance(raw, str):
        raise SnapshotError("invalid_date")
    try:
        valued = date.fromisoformat(raw)
    except ValueError:
        raise SnapshotError("invalid_date") from None
    if valued.isoformat() != raw or valued > today:
        raise SnapshotError("invalid_date")
    return valued


def preview(document: bytes, today: date) -> Preview:
    """Build the investment preview from a portfolio document as of a date, refusing oversized input."""
    content = _load_document(document)
    _check_snapshot_shape(content)
    if type(content["version"]) is not int or content["version"] != 1:
        raise SnapshotError("unsupported_version")
    priced_on = _valuation_date(content["priced_on"], today)
    rows = content["positions"]
    if not isinstance(rows, list) or len(rows) > MAX_POSITIONS:
        raise SnapshotError("invalid_positions")
    target = content.get("target_bps", {})
    if not isinstance(target, dict) or len(target) > MAX_POSITIONS:
        raise SnapshotError("invalid_target")
    holdings = tuple(_holding(row, priced_on) for row in rows)
    allocation = allocation_snapshot(holdings, priced_on, target)
    assumptions = None
    if "fx" in content:
        converted, assumptions = apply_fx(content["fx"], holdings, priced_on, MAX_VALUE_MINOR)
        report = allocation_snapshot(converted, priced_on, target)
        allocation = replace(report, totals_by_currency=allocation.totals_by_currency)
    periods, fees, benchmark, overlap, attribution = _optional_sections(content, allocation)
    return Preview(allocation, periods, fees, benchmark, overlap, attribution, assumptions, by_account(holdings, priced_on))


def _load_document(document: bytes) -> dict[str, Any]:
    """Decode the portfolio document, refusing oversized or malformed input."""
    if len(document) > MAX_BYTES:
        raise SnapshotError("input_too_large")
    try:
        content = json.loads(document.decode("utf-8"), object_pairs_hook=_unique_pairs)
    except SnapshotError:
        raise
    except (ValueError, RecursionError):
        raise SnapshotError("invalid_json") from None
    return content


_SNAPSHOT_FIELDS = frozenset(
    {
        "version",
        "priced_on",
        "positions",
        "target_bps",
        "performance_periods",
        "fee_scenario",
        "benchmark",
        "fund_compositions",
        "performance_attribution",
        "fx",
    }
)


def _check_snapshot_shape(content: object) -> None:
    if not isinstance(content, dict) or not {"version", "priced_on", "positions"} <= content.keys() or content.keys() - _SNAPSHOT_FIELDS:
        raise SnapshotError("invalid_snapshot")


def _optional_sections(content: dict[str, Any], allocation: AllocationSnapshot) -> tuple[Any, Any, Any, Any, Any]:
    """Performance, fees, benchmark, overlap and attribution, each present only when its key is in the document."""
    periods = time_weighted(content["performance_periods"], allocation) if "performance_periods" in content else None
    fees = compare_fees(content["fee_scenario"], allocation) if "fee_scenario" in content else None
    benchmark = compare_benchmark(content["benchmark"], periods) if "benchmark" in content else None
    overlap = disclosed_overlap(content["fund_compositions"], allocation) if "fund_compositions" in content else None
    attribution = attributed_change(content["performance_attribution"], periods) if "performance_attribution" in content else None
    return periods, fees, benchmark, overlap, attribution


def _account(account_id: str, snapshot: AllocationSnapshot) -> dict[str, Any]:
    """One account in one of its source currencies (never converted): its total and each instrument's share of it."""
    (currency, total), *_ = snapshot.totals_by_currency.items()
    holdings = [{"instrument_id": e.instrument_id, "value_minor": e.value_minor, "share_bps": e.actual_bps} for e in snapshot.exposures]
    return {"account_id": account_id, "currency": currency, "total_minor": total, "holdings": holdings}


def payload(result: Preview) -> dict[str, Any]:
    """The preview's JSON representation, shared by the CLI and the local API."""
    full = asdict(result.allocation)
    full["priced_on"] = result.allocation.priced_on.isoformat()
    if result.performance is not None:
        performance = asdict(result.performance)
        full["observed_drawdown"] = performance.pop("drawdown")
        full["performance"] = performance
    if result.fx is not None:
        assumptions = asdict(result.fx)
        assumptions["rates"] = list(assumptions["rates"])
        full["fx"] = assumptions
    if result.attribution is not None:
        full["attribution"] = asdict(result.attribution)
    if result.benchmark is not None:
        full["benchmark"] = asdict(result.benchmark)
    if result.fund_overlap is not None:
        overlap = asdict(result.fund_overlap)
        overlap["rows"] = [{**row, "fund_ids": list(row["fund_ids"])} for row in overlap["rows"]]
        full["fund_overlap"] = overlap
    if result.fees is not None:
        full["fee_scenario"] = asdict(result.fees)
    direct = concentration(result.allocation)
    if direct is not None:
        full["concentration"] = {key: list(value) if isinstance(value, tuple) else value for key, value in asdict(direct).items()}
    full["accounts"] = [_account(account, snapshot) for account, snapshot in result.accounts]
    full["exposures"] = [{**row, "sources": [list(source) for source in row["sources"]]} for row in full["exposures"]]
    return full


def run(stdin: BinaryIO, stdout: TextIO, stderr: TextIO, today: date) -> int:
    """Run the investment preview from standard input and write its JSON result, returning an exit code."""
    try:
        result = preview(stdin.read(MAX_BYTES + 1), today)
    except SnapshotError as error:
        print(f"portfolio-preview: refused {error}", file=stderr)
        return 1
    except OSError:
        print("portfolio-preview: refused could_not_read", file=stderr)
        return 1
    print(json.dumps(payload(result), separators=(",", ":"), sort_keys=True), file=stdout)
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 1:
        sys.exit("usage: python -m atlas_core.investment_preview < snapshot.json")
    sys.exit(run(sys.stdin.buffer, sys.stdout, sys.stderr, datetime.now(UTC).date()))
