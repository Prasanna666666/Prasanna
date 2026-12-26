"""Finance authorization and exact read-only holdings against a simulated investment bridge."""

from datetime import UTC, datetime, timedelta

import pytest
from conftest import KEY
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.connected_portfolio import summarize
from atlas_core.connectors import MemorySecrets
from atlas_core.records import InMemoryRecords

NOW = datetime(2026, 12, 17, 18, tzinfo=UTC)
ROUTE = "/v1/investments/connected"
CAPTURED = (NOW - timedelta(minutes=5)).isoformat()
POSITIONS = [
    {"position_id": "lot-1", "account_id": "a", "pie_id": "p1", "instrument_id": "ABC", "currency": "EUR", "value_minor": 180_025},
    {"position_id": "lot-2", "account_id": "a", "pie_id": "p2", "instrument_id": "ABC", "currency": "EUR", "value_minor": 70_075},
]
PRICE = {"instrument_id": "ABC", "currency": "EUR", "unit_price_minor": 70_075, "observed_at": CAPTURED}
SNAPSHOT = {"captured_at": CAPTURED, "coverage": "complete", "positions": POSITIONS, "prices": [PRICE]}


class Portfolio:
    def __init__(self):
        self.reads = 0
        self.after = None

    def check(self, credentials):
        return "ok"

    def read(self, scope, credentials):
        assert scope == "valuations"
        self.reads += 1
        if self.after:
            self.after()
        return SNAPSHOT

    def act(self, *_):
        raise AssertionError("there is no order capability")


def test_exact_lots_prices_currency_separation_and_partial_totals():
    result = summarize(SNAPSHOT, NOW)
    assert result["totals_by_currency"] == {"EUR": 250_100} and result["status"] == "reported"
    [held] = result["instruments"]
    assert held == {
        "instrument": "ABC",
        "currency": "EUR",
        "value_minor": 250_100,
        "share_bps": 10_000,
        "lots": 2,
        "unit_price_minor": 70_075,
        "price_observed_at": CAPTURED,
    }
    other = POSITIONS[1] | {"position_id": "lot-3", "currency": "USD", "value_minor": 29_001}
    multi = summarize(SNAPSHOT | {"positions": [*POSITIONS, other]}, NOW)
    assert multi["totals_by_currency"] == {"EUR": 250_100, "USD": 29_001}
    assert [row["share_bps"] for row in multi["instruments"]] == [None, None]
    partial = summarize(SNAPSHOT | {"coverage": "partial"}, NOW)
    assert partial["totals_by_currency"] == {} and partial["instruments"][0]["share_bps"] is None
    stale = summarize(SNAPSHOT, NOW + timedelta(days=2))
    assert stale["stale"] is True


def test_conflicting_prices_and_positions_unknown_currency_and_future_data_are_refused():
    for invalid in (
        SNAPSHOT | {"prices": [PRICE, PRICE | {"unit_price_minor": 70_076}]},
        SNAPSHOT | {"positions": [POSITIONS[0], POSITIONS[0] | {"value_minor": 1}]},
        SNAPSHOT | {"positions": [POSITIONS[0] | {"currency": "XXX"}]},
        SNAPSHOT | {"captured_at": (NOW + timedelta(seconds=1)).isoformat()},
    ):
        assert summarize(invalid, NOW) == {"status": "unavailable"}


def test_signed_read_uses_current_finance_grant_and_link_and_does_not_save_a_position(tmp_path):
    broker = Portfolio()
    store = InMemoryRecords("finance")
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"brokerage": broker}, records={"finance": (store, KEY + "fin")})
    world.clock.now = NOW
    try:
        core = world.build()
        call = _api(world, core)
        call("POST", "/v1/connectors/brokerage/connect", {"fields": {"address": "https://example.invalid", "token": "synthetic"}})
        assert call("GET", ROUTE, status=401, signed=False)["code"] == "unauthenticated"
        assert call("GET", ROUTE) == {"status": "not_permitted"} and broker.reads == 0
        world.enable(core, "finance")
        assert call("GET", ROUTE)["totals_by_currency"] == {"EUR": 250_100} and store.records == {}
        grant = next(row["grant_id"] for row in call("GET", "/v1/consent")["grants"] if row["source_type"] == "finance")
        broker.after = lambda: call("DELETE", f"/v1/consent/{grant}")
        assert call("GET", ROUTE) == {"status": "not_permitted"}
        assert broker.reads == 2 and store.records == {}
    finally:
        world.close()


@pytest.mark.parametrize("change", ["disconnect", "grant_replacement", "owner_revocation"])
def test_connected_holdings_not_sent_when_exact_authority_changes_during_serialization(tmp_path, monkeypatch, change):
    broker = Portfolio()
    store = InMemoryRecords("finance")
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"brokerage": broker}, records={"finance": (store, KEY + "fin")})
    world.clock.now = NOW
    try:
        core = world.build()
        call = _api(world, core)
        call("POST", "/v1/connectors/brokerage/connect", {"fields": {"address": "https://example.invalid", "token": "synthetic"}})
        world.enable(core, "finance")
        original = core.api._reply

        def drop_authority(status, value, name, version="1.0"):
            reply = original(status, value, name, version)
            if name == "ConnectedPortfolio" and value["status"] == "reported":
                if change == "disconnect":
                    call("POST", "/v1/connectors/brokerage/disconnect", {})
                elif change == "grant_replacement":
                    core.designation.withdraw("finance", "withdraw-before-connected-reply")
                    world.enable(core, "finance")
                else:
                    world.clients.revoke("client-mac-0001")
            return reply

        monkeypatch.setattr(core.api, "_reply", drop_authority)
        if change == "owner_revocation":
            assert call("GET", ROUTE, status=403)["code"] == "forbidden"
        else:
            assert call("GET", ROUTE) == {"status": "not_permitted"}
        assert broker.reads == 1 and store.records == {}
    finally:
        world.close()
