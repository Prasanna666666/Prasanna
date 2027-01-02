"""Owner-facing view of the existing signed ConsentState; never grants access.

A recorded owner consent is distinct from current platform permission. A
system-revocation receipt is evidence of loss; an unknown observation is not.
The existing SourceAccess gate remains the enforcement and purge authority.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class PermissionStatus:
    """The permission state of one source: its status and whether a grant was recorded."""

    source: str
    status: str
    grant_recorded: bool
    platform: str

    @property
    def readable(self) -> bool:
        """Return whether the source is available to read."""
        return self.status == "available"


def _rows(raw: Any) -> dict[str, dict[str, Any]] | None:
    if not isinstance(raw, list):
        return None
    result = {}
    for row in raw:
        if not isinstance(row, dict):
            return None
        source = row.get("source_type")
        if not isinstance(source, str) or not source or source in result:
            return None
        result[source] = row
    return result


def _status(source: str, grant: dict[str, Any], observation: dict[str, Any]) -> PermissionStatus:
    active = grant.get("revoked") is False
    platform = observation.get("os_access", "unknown")
    if platform not in ("granted", "missing", "unknown"):
        platform = "unknown"
    receipt = observation.get("system_revocation_id")
    lost = grant.get("revoked") is True and isinstance(receipt, str) and bool(receipt) and receipt == grant.get("grant_id")
    if lost:
        code = {"granted": "reset_ready", "missing": "reset_missing", "unknown": "reset_unknown"}[platform]
    elif not active:
        code = "off"
    else:
        code = {"granted": "available", "missing": "permission_missing", "unknown": "permission_unknown"}[platform]
    return PermissionStatus(source, code, active, platform)


def statuses(state: dict[str, Any] | None) -> tuple[PermissionStatus, ...] | None:
    """No status response is not an all-off result; malformed/ambiguous rows fail closed."""
    if not isinstance(state, dict):
        return None
    grants, observations = _rows(state.get("grants")), _rows(state.get("sources"))
    if grants is None or observations is None:
        return None
    if any(type(grant.get("revoked")) is not bool for grant in grants.values()):
        return None
    return tuple(_status(source, grants.get(source, {}), observations.get(source, {})) for source in sorted(grants.keys() | observations.keys()))


def readable_sources(state: dict[str, Any] | None) -> set[str]:
    """Strictly current effective read eligibility, not permission to perform an operation."""
    return {row.source for row in statuses(state) or () if row.readable}
