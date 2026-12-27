"""Read-only, deterministic allocation from explicitly supplied, same-date valuations.

Amounts are source-currency minor units (never mixed or converted here). Holdings
of one instrument in separate pies are combined; repeated export rows are not.
No network, portfolio advice, trade simulation, market prices, or writes.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date

BASIS_POINTS = 10_000
_TOKEN = re.compile(r"[A-Za-z0-9._:-]{1,100}")
_CURRENCY = re.compile(r"[A-Z]{3}")


class SnapshotError(ValueError):
    """The supplied figures cannot be reconciled; exposes only a stable code."""


@dataclass(frozen=True)
class Holding:
    """One portfolio holding: its position ID, account and value details."""

    position_id: str  # stable source identifier for this exact position, scoped by account
    account_id: str
    pie_id: str
    instrument_id: str  # canonical ID established by caller; "CASH" is an ordinary group
    currency: str
    value_minor: int
    priced_on: date


@dataclass(frozen=True)
class Exposure:
    """Exposure of one instrument: its ID and currency."""

    instrument_id: str
    currency: str
    value_minor: int
    actual_bps: int | None
    target_bps: int | None
    difference_bps: int | None
    sources: tuple[tuple[str, str, str], ...]  # account, pie and position ID


@dataclass(frozen=True)
class Concentration:
    """Concentration of the portfolio: its largest instruments and their share in basis points."""

    largest_instruments: tuple[str, ...]
    largest_share_bps: int
    top_five_share_bps: int
    instruments_across_pies: tuple[str, ...]


@dataclass(frozen=True)
class AllocationSnapshot:
    """Allocation snapshot of the portfolio: its date and totals by currency."""

    priced_on: date
    totals_by_currency: dict[str, int]
    total_minor: int | None
    reporting_currency: str | None
    exposures: tuple[Exposure, ...]
    status: str


def _validate(holding: Holding, as_of: date) -> None:
    if any(not _TOKEN.fullmatch(value) for value in (holding.position_id, holding.account_id, holding.pie_id, holding.instrument_id)):
        raise SnapshotError("invalid_identifier")
    if not _CURRENCY.fullmatch(holding.currency) or type(holding.value_minor) is not int or holding.value_minor < 0:
        raise SnapshotError("invalid_valuation")
    if holding.priced_on != as_of:
        raise SnapshotError("inconsistent_valuation_date")


def unique_holdings(holdings: Iterable[Holding], as_of: date) -> tuple[Holding, ...]:
    """Return the holdings with duplicates removed, keeping one holding for each position as of a date."""
    seen: dict[tuple[str, str], Holding] = {}
    for holding in holdings:
        _validate(holding, as_of)
        key = holding.account_id, holding.position_id
        if key in seen and seen[key] != holding:
            raise SnapshotError("conflicting_position")
        seen[key] = holding
    return tuple(seen.values())


def _target(allocations: Mapping[str, int] | None) -> dict[str, int]:
    target = dict(allocations or {})
    if target and (
        any(not _TOKEN.fullmatch(key) or type(weight) is not int or weight < 0 for key, weight in target.items()) or sum(target.values()) != BASIS_POINTS
    ):
        raise SnapshotError("invalid_target")
    return target


def _group_lots(holdings: Iterable[Holding], as_of: date) -> tuple[dict[str, int], dict[tuple[str, str], list[Holding]]]:
    """Total value per currency, and the de-duplicated holdings per (instrument, currency)."""
    totals: dict[str, int] = defaultdict(int)
    lots: dict[tuple[str, str], list[Holding]] = defaultdict(list)
    for holding in unique_holdings(holdings, as_of):
        totals[holding.currency] += holding.value_minor
        lots[holding.instrument_id, holding.currency].append(holding)
    return totals, lots


def _exposures(lots: Mapping[tuple[str, str], list[Holding]], target: Mapping[str, int], total: int | None) -> list[Exposure]:
    """Each instrument's value, actual share and gap to its target, in sorted order."""
    exposures = []
    for (instrument, denomination), rows in sorted(lots.items()):
        value = sum(row.value_minor for row in rows)
        actual = (2 * BASIS_POINTS * value + total) // (2 * total) if total else None
        desired = target.get(instrument, 0) if target and actual is not None else None
        exposures.append(
            Exposure(
                instrument, denomination, value, actual, desired, desired - actual if desired is not None and actual is not None else None,
                tuple(sorted((row.account_id, row.pie_id, row.position_id) for row in rows)),
            )
        )  # fmt: skip
    return exposures


def allocation_snapshot(holdings: Iterable[Holding], as_of: date, allocations: Mapping[str, int] | None = None) -> AllocationSnapshot:
    """Compare actual portfolio shares to an optional explicit target, without rebalancing.

    Shares round half up to whole basis points. If there are multiple currencies
    or no positive single-currency total, suppress the combined value and shares.
    """
    target = _target(allocations)
    totals, lots = _group_lots(holdings, as_of)
    currency = next(iter(totals)) if len(totals) == 1 else None
    total = totals[currency] if currency is not None else None
    status = "empty" if not totals else "missing_fx" if currency is None else "no_positive_total" if not total else "priced_snapshot"
    if currency is not None and total:
        for missing in target.keys() - {instrument for instrument, _ in lots}:
            lots[missing, currency] = []
    exposures = _exposures(lots, target, total)
    return AllocationSnapshot(as_of, dict(sorted(totals.items())), total, currency, tuple(exposures), status)


def by_account(holdings: Iterable[Holding], as_of: date) -> tuple[tuple[str, AllocationSnapshot], ...]:
    """One allocation for each account and currency, so that neither is ever mixed with another."""
    groups: dict[tuple[str, str], list[Holding]] = defaultdict(list)
    for holding in unique_holdings(holdings, as_of):
        groups[holding.account_id, holding.currency].append(holding)
    return tuple((account, allocation_snapshot(rows, as_of)) for (account, _), rows in sorted(groups.items()))


def concentration(snapshot: AllocationSnapshot) -> Concentration | None:
    """Direct holding concentration only; never infer constituents of a fund."""
    total = snapshot.total_minor
    if not total:
        return None
    positions = [item for item in snapshot.exposures if item.value_minor > 0]
    ranked = sorted(positions, key=lambda item: (-item.value_minor, item.instrument_id))
    largest = ranked[0].value_minor
    top_five = sum(item.value_minor for item in ranked[:5])

    def share(value: int) -> int:
        return (2 * BASIS_POINTS * value + total) // (2 * total)

    return Concentration(
        largest_instruments=tuple(item.instrument_id for item in ranked if item.value_minor == largest),
        largest_share_bps=share(largest),
        top_five_share_bps=share(top_five),
        instruments_across_pies=tuple(sorted(item.instrument_id for item in positions if len({(account, pie) for account, pie, _ in item.sources}) > 1)),
    )
