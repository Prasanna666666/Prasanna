"""Exact travel preview is gated, no-fee-inference, and never starts a booking."""

import json
from datetime import UTC, datetime, timedelta

from test_operations_api import OpsWorld

from atlas_core.api import Request
from atlas_core.connectors import MemorySecrets
from atlas_core.contracts import validate

PATH = "/v1/travel/booking-preview"
OFFER = {
    "id": "test-trip",
    "provider": "fixture-carrier",
    "itinerary": "Synthetic return itinerary, 27 February to 3 March",
    "currency": "EUR",
    "total_minor": 36000,
    "travellers": 2,
    "fees_included": True,
    "expires_at": "2026-12-14T20:00:00+00:00",
    "refund_policy": "refundable",
    "refund_fee_minor": 6000,
    "refund_before": "2026-12-14T19:00:00+00:00",
}


class Quoted:
    def __init__(self):
        self.offer = dict(OFFER)
        self.reads = 0
        self.after_read = None

    def check(self, credentials):
        return "ok"

    def read(self, scope, credentials):
        assert scope == "booking_preview"
        self.reads += 1
        if self.after_read:
            self.after_read()
        return {"offers": [self.offer]}

    def act(self, *_):
        raise AssertionError("A quote preview must not execute a travel action")


def test_signed_exact_quote_refuses_unknown_fees_expired_quotes_and_disconnected_responses(tmp_path):
    from atlas_core.identity import sign_request

    adapter = Quoted()
    w = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"travel": adapter})
    w.clock.now = datetime(2026, 12, 14, 18, tzinfo=UTC)
    core = w.build()
    try:

        def get(phone=False):
            body = json.dumps({"quote_id": "test-trip"}).encode()
            key, cid = (w.device_key, "phone-device-0001") if phone else (w.key, "client-mac-0001")
            signed = sign_request(key, cid, "POST", PATH, body, w.clock(), version="1.1")
            reply = core.api.handle(Request("POST", PATH, signed, body))
            return reply.status, json.loads(reply.body)

        assert get(phone=True)[0] == 403
        assert get() == (200, {"status": "not_connected"}) and adapter.reads == 0
        core.connectors.link("travel", {"address": "https://synthetic.invalid", "token": "fixture"})
        status, result = get()
        assert status == 200 and result["offer"]["total_minor"] == 36000
        assert result["offer"]["refund_fee_minor"] == 6000 and result["offer"]["travellers"] == 2
        validate("BookingPreview", result, "1.1")
        adapter.offer["fees_included"] = False
        assert get() == (200, {"status": "unavailable"})
        adapter.offer["fees_included"] = True
        adapter.after_read = lambda: setattr(w.clock, "now", w.clock.now + timedelta(hours=1, minutes=5))
        assert get()[1]["offer"]["refund_policy"] == "window_passed"
        assert get() == (200, {"status": "expired"})
        adapter.after_read = lambda: core.connectors.unlink("travel")
        assert get() == (200, {"status": "unavailable"})
    finally:
        w.close()


def test_exact_booking_approval_rechecks_current_quote_and_requires_matching_receipt():
    from atlas_core.actions import ActionGateway
    from atlas_core.connectors import ConnectorHub

    now = datetime(2026, 12, 14, 18, tzinfo=UTC)

    class TransactionalProvider(Quoted):
        def __init__(self):
            super().__init__()
            self.confirmations = []
            self.receipt_matches = True

        def act(self, action, payload, credentials):
            assert action == "book"
            self.confirmations.append(payload)
            return {
                "done": True,
                "quote_id": payload["id"],
                "booking_reference": "synthetic-ticket",
                "paid_minor": payload["total_minor"] if self.receipt_matches else 1,
                "currency": payload["currency"],
            }

    bridge = TransactionalProvider()
    gateway = ActionGateway(clock=lambda: now)
    hub = ConnectorHub(gateway, MemorySecrets(), {"travel": bridge}, clock=lambda: now)
    hub.link("travel", {"address": "https://synthetic.invalid", "token": "fixture"})

    def approval(payload, key):
        first = gateway.propose("travel.book", payload, origin="owner_request", idempotency_key=key)
        assert first.status == "needs_approval" and gateway.grant(first.approval_id, by_owner=True)
        return first.approval_id

    shown = hub.travel_booking_preview("test-trip", lambda: now)["offer"]
    first = approval(shown, "original-approval")
    bridge.offer["total_minor"] += 100
    refused = gateway.propose("travel.book", shown, origin="owner_request", idempotency_key="stale-commit", approval_id=first)
    assert refused.status == "failed" and bridge.confirmations == []
    fresh = hub.travel_booking_preview("test-trip", lambda: now)["offer"]
    second = approval(fresh, "second-approval")
    done = gateway.propose("travel.book", fresh, origin="owner_request", idempotency_key="exact-commit", approval_id=second)
    assert done.status == "done" and done.result["booking_reference"] == "synthetic-ticket"
    assert gateway.propose("travel.book", fresh, origin="owner_request", idempotency_key="exact-commit", approval_id=second) == done
    assert len(bridge.confirmations) == 1
    duplicate_approval = approval(fresh, "duplicate-approval")
    duplicate = gateway.propose("travel.book", fresh, origin="owner_request", idempotency_key="duplicate-commit", approval_id=duplicate_approval)
    assert duplicate.code == "quote_already_attempted" and len(bridge.confirmations) == 1
    bridge.offer["id"] = "test-trip-second"
    next_quote = hub.travel_booking_preview("test-trip-second", lambda: now)["offer"]
    third = approval(next_quote, "third-approval")
    bridge.receipt_matches = False
    uncertain = gateway.propose("travel.book", next_quote, origin="owner_request", idempotency_key="unknown-commit", approval_id=third)
    assert uncertain.status == "failed" and uncertain.code == "outcome_unknown"


def test_quote_integer_units_are_preserved_for_known_zero_and_three_digit_currencies_and_unknown_is_refused():
    from atlas_core.booking_quote import quote_preview

    now = datetime(2026, 12, 14, 18, tzinfo=UTC)
    for symbol in ("JPY", "KWD"):
        offer = OFFER | {"currency": symbol, "total_minor": 25_001, "refund_fee_minor": 101}
        result = quote_preview({"offers": [offer]}, offer["id"], now)
        assert result["offer"]["currency"] == symbol
        assert result["offer"]["total_minor"] == 25_001 and result["offer"]["refund_fee_minor"] == 101
    unknown = OFFER | {"currency": "ZZZ"}
    assert quote_preview({"offers": [unknown]}, unknown["id"], now) == {"status": "unavailable"}
