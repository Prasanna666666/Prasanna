"""When agents disagree, the coordinator exposes the conflict and never averages claims (UC-L10).

A claim is one agent's value for one question plus the evidence ids it cites. The result is `agreed` only when every
claim carries evidence and all values are identical; otherwise it is `conflict` and lists each claim unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Claim:
    """A claim made by one agent, with its value and the evidence behind it."""

    agent: str
    value: Any
    evidence: tuple[str, ...]


def reconcile(claims: list[Claim]) -> dict[str, Any]:
    """Reconcile agent claims into one result, reporting which claims lack evidence."""
    if not claims:
        return {"status": "no_claims"}
    unsupported = [c.agent for c in claims if not c.evidence]
    values = {repr(c.value) for c in claims}
    if not unsupported and len(values) == 1:
        return {"status": "agreed", "value": claims[0].value, "agents": sorted(c.agent for c in claims)}
    # Incompatible or unsupported claims are shown side by side; no value is chosen or averaged.
    return {
        "status": "conflict",
        "unsupported": sorted(unsupported),
        "claims": [{"agent": c.agent, "value": c.value, "evidence": list(c.evidence)} for c in claims],
    }
