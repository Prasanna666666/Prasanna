"""Resolve a minute in a named time zone without silently moving or disambiguating it."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

YEAR_MIN, YEAR_MAX = 1900, 2099
_LOCAL = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}")
_ZONE = re.compile(r"[A-Za-z0-9_+-]{1,32}(?:/[A-Za-z0-9_+-]{1,32}){1,3}")


class WallTimeError(ValueError):
    """Only content-free input or unavailable-zone reason codes."""


@dataclass(frozen=True)
class WallTime:
    """A local wall-clock minute with its time zone and the state it resolves to."""

    local_minute: str
    time_zone: str
    state: str
    choices: tuple[datetime, ...]  # ordered by UTC, each keeping its named zone's offset


def resolve_wall_time(local: str, time_zone: str) -> WallTime:
    """Return no choice for a gap, one for an exact time, both for a fold.

    Each candidate is round-tripped through UTC. Merely assigning a ZoneInfo to a
    naive datetime assigns an offset even in a gap; round-tripping detects that.
    """
    if not _LOCAL.fullmatch(local) or not _ZONE.fullmatch(time_zone) or time_zone.startswith(("posix/", "right/")):
        raise WallTimeError("invalid_wall_time")
    try:
        naive = datetime.fromisoformat(local)
    except ValueError:
        raise WallTimeError("invalid_wall_time") from None
    try:
        zone = ZoneInfo(time_zone)
    except (ZoneInfoNotFoundError, ValueError):
        raise WallTimeError("unavailable_time_zone") from None
    if not YEAR_MIN <= naive.year <= YEAR_MAX:
        raise WallTimeError("unsupported_year")
    candidates = {}
    for fold in (0, 1):
        instant = naive.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        back = instant.astimezone(zone)
        if back.replace(tzinfo=None) == naive:
            candidates[instant] = back
    choices = tuple(candidates[key] for key in sorted(candidates))
    return WallTime(local, time_zone, ("nonexistent", "exact", "ambiguous")[len(choices)], choices)
