"""What Atlas can do, said truthfully (UC-032): one registry computed from the running Core's real state, never from a list of hopes.

Every entry is a kind, an identifier and a state code (no free text; the app turns the codes into plain words):

* `source`: a source type the policy rules offer. `on` (the owner turned it on and it is not withdrawn), `off` (this Core can read it, the owner has
  not turned it on), `not_set_up` (no reader for it on this Core) or `not_built` (deferred in the policy rules).
* `records`: the owner's own record domains (`available` with the owner's edits store, else `not_set_up`); Finance and Health summaries likewise.
* `connector`: each integration in the catalogue: `connected`, `not_connected`, `needs_attention`, or `not_set_up` when this Core keeps no credentials.
* `research` (public web search) and `browser` (reading one allowed page): `on` only when every gate is open; otherwise `off` or `not_set_up`.
* `model`: each approved model: `available` when it was imported and verified, else `not_installed`.
* `action`: each action the Action Gateway has registered, with `asks_first` when it needs the owner's approval each time.
* `future`: what is documented but not built yet (`not_built`); it is never offered as working.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

# Known features with no working native or live path in this build. Bounded/manual alternatives are reported separately.
FUTURE = (
    "health_ingestion",
    "clinical_health_import",
    "phone_push",
    "heating_schedule_control",
    "live_sports_feeds",
    "live_news_feeds",
    "portfolio_account_sync",
    "ambient_context",
)


@dataclass(frozen=True)
class CoreState:
    """The facts the registry is computed from, read from the running Core by the composition root."""

    offered: Mapping[str, bool]  # source type -> deferred in the policy rules
    readable: frozenset[str]  # source types this Core has a reader (an index) for
    turned_on: frozenset[str]  # source types with a grant that is not withdrawn
    own_records: tuple[str, ...]  # the owner's own record domains (empty without the edits store)
    summaries: Mapping[str, bool]  # finance / health -> this Core has that source
    connectors: Mapping[str, str] | None  # connector id -> state, or None when the Core keeps no credentials
    catalogue: tuple[str, ...]  # every connector id Atlas knows
    research_configured: bool
    research_live: bool
    browser: bool
    models: Mapping[str, bool]  # model id -> imported and verified
    actions: Mapping[str, bool] = field(default_factory=dict)  # action name -> asks the owner first
    action_connector: Mapping[str, str] = field(default_factory=dict)
    features: Mapping[str, str] = field(default_factory=dict)  # feature -> existing state code


def _entry(kind: str, ident: str, state: str, asks_first: bool = False) -> dict[str, Any]:
    return {"kind": kind, "id": ident, "state": state, "asks_first": asks_first}


def _source_state(name: str, deferred: bool, s: CoreState) -> str:
    if deferred:
        return "not_built"
    if name not in s.readable:
        return "not_set_up"
    return "on" if name in s.turned_on else "off"


def _connector_state(connector: str, s: CoreState) -> str:
    return "not_set_up" if s.connectors is None else s.connectors.get(connector, "not_connected")


def _action_state(name: str, s: CoreState) -> str:
    connector = s.action_connector.get(name)
    if connector is None:
        return "available"
    state = _connector_state(connector, s)
    return "available" if state == "connected" else state


def registry(s: CoreState) -> dict[str, Any]:
    """Build the capability registry: one entry per source, record type and their availability state."""
    out = [_entry("source", name, _source_state(name, deferred, s)) for name, deferred in sorted(s.offered.items())]
    out += [_entry("records", d, "available") for d in s.own_records]
    out += [_entry("records", d, "available" if present else "not_set_up") for d, present in sorted(s.summaries.items())]
    out += [_entry("connector", c, _connector_state(c, s)) for c in s.catalogue]
    research = "not_set_up" if not s.research_configured else ("on" if s.research_live else "off")
    out += [_entry("research", "public_web", research), _entry("browser", "page_reading", "on" if s.browser else "not_set_up")]
    out += [_entry("model", m, "available" if ok else "not_installed") for m, ok in sorted(s.models.items())]
    out += [_entry("action", name, _action_state(name, s), asks) for name, asks in sorted(s.actions.items())]
    out += [_entry("feature", f, state) for f, state in sorted(s.features.items())]
    out += [_entry("future", f, "not_built") for f in FUTURE]
    return {"capabilities": out}


def asks_first(categories: Iterable[tuple[str, int | None]]) -> dict[str, bool]:
    """Action name -> whether it falls under an approval category (PRD §4.4)."""
    return {name: category is not None for name, category in categories}
