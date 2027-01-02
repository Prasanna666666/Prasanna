"""Compute disclosed one-layer overlap only from the owner's dated, local fund weights."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from .investment_snapshot import BASIS_POINTS, AllocationSnapshot, SnapshotError

_MAX_FUNDS = 16
_MAX_COMPONENTS = 250
_MAX_SHOWN = 25
_IDENTIFIER = re.compile(r"[A-Za-z0-9._:-]{1,100}")


@dataclass(frozen=True)
class OverlapRow:
    """One instrument's overlap across funds: its ID and the funds that hold it."""

    instrument_id: str
    fund_ids: tuple[str, ...]
    known_bps: int


@dataclass(frozen=True)
class FundOverlap:
    """Overlap of one fund: its own value and the disclosed value in basis points."""

    fund_value_bps: int
    disclosed_value_bps: int
    overlapping_count: int
    rows: tuple[OverlapRow, ...]


def _weights(raw: Any, date: str) -> dict[str, dict[str, int]]:
    if not isinstance(raw, dict) or not 2 <= len(raw) <= _MAX_FUNDS:  # noqa: PLR2004 - at least two funds are needed for overlap
        raise SnapshotError("invalid_fund_compositions")
    result: dict[str, dict[str, int]] = {}
    for fund, supplied in raw.items():
        if not _IDENTIFIER.fullmatch(fund) or not isinstance(supplied, dict) or set(supplied) != {"priced_on", "weights_bps"} or supplied["priced_on"] != date:
            raise SnapshotError("invalid_fund_compositions")
        weights = supplied["weights_bps"]
        if not isinstance(weights, dict) or not 1 <= len(weights) <= _MAX_COMPONENTS:
            raise SnapshotError("invalid_fund_compositions")
        if (
            any(
                not _IDENTIFIER.fullmatch(instrument) or instrument in raw or type(bps) is not int or not 1 <= bps <= BASIS_POINTS
                for instrument, bps in weights.items()
            )
            or sum(weights.values()) > BASIS_POINTS
        ):
            raise SnapshotError("invalid_fund_compositions")
        result[fund] = weights
    return result


def disclosed_overlap(raw: Any, snapshot: AllocationSnapshot) -> FundOverlap | None:
    """Same-date positive funds only; missing weights, unseen funds and currencies are never imputed."""
    weights = _weights(raw, snapshot.priced_on.isoformat())
    total = snapshot.total_minor
    if not total or snapshot.reporting_currency is None:
        return None
    held = {row.instrument_id: row.value_minor for row in snapshot.exposures if row.value_minor > 0}
    if not weights.keys() <= held.keys():
        raise SnapshotError("invalid_fund_compositions")

    contributed: dict[str, dict[str, int]] = defaultdict(dict)
    for fund, components in weights.items():
        for instrument, share in components.items():
            contributed[instrument][fund] = held[fund] * share
    rows = [(sum(funds.values()), instrument, tuple(sorted(funds))) for instrument, funds in contributed.items() if len(funds) > 1]
    rows.sort(key=lambda row: (-row[0], row[1]))

    def bps(value_times_bps: int) -> int:
        return (2 * value_times_bps + total) // (2 * total)

    return FundOverlap(
        fund_value_bps=bps(sum(held[fund] for fund in weights) * BASIS_POINTS),
        disclosed_value_bps=bps(sum(sum(funds.values()) for funds in contributed.values())),
        overlapping_count=len(rows),
        rows=tuple(OverlapRow(instrument, funds, bps(value)) for value, instrument, funds in rows[:_MAX_SHOWN]),
    )
