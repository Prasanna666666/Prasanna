"""A shopping adapter can act only against an exact, still-valid and explicitly approved quote."""

import json
from datetime import UTC, datetime

import pytest
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.api import Request
from atlas_core.connectors import MemorySecrets
from atlas_core.contracts import validate
from atlas_core.identity import sign_request
from atlas_core.purchase_quote import purchase_preview

NOW = datetime(2026, 12, 17, 13, tzinfo=UTC)
QUOTE = {
    "id": "order-one",
    "vendor": "Fixture shop",
    "item": "Reusable bag",
    "quantity": 2,
    "destination": "Fixture delivery point",
    "currency": "EUR",
    "total_minor": 2350,
    "fees_included": True,
    "deliver_by": "2026-12-20",
    "expires_at": "2026-12-17T14:00:00+00:00",
    "cancellation": "cancellable",
    "cancel_before": "2026-12-17T13:30:00+00:00",
    "cancel_fee_minor": 0,
    "return_terms": "Unused items returnable in 14 days.",
}
PREVIEW = "/v1/shopping/purchase-preview"
ACTIONS = "/v1/actions"


class FixtureMerchant:
    def __init__(self, mismatch):
        self.offer = dict(QUOTE)
        self.mismatch = mismatch
        self.written = []

    def check(self, credentials):
        return "ok"

    def read(self, scope, credentials):
        assert scope == "purchase_preview"
        return {"offers": [dict(self.offer)]}

    def act(self, action, payload, credentials):
        self.written.append((action, payload))
        return {
            "done": True,
            "quote_id": payload["id"],
            "paid_minor": payload["total_minor"] + self.mismatch,
            "currency": payload["currency"],
            "order_reference": "synthetic-confirmation",
        }


@pytest.mark.parametrize("mismatch", [0, 1])
def test_signed_purchase_does_not_use_a_stale_or_ambiguous_quote(tmp_path, mismatch):
    adapter = FixtureMerchant(mismatch)
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"shopping": adapter})
    world.clock.now = NOW
    core = world.build()
    try:
        signed = _api(world, core)
        assert signed("POST", PREVIEW, {"quote_id": QUOTE["id"]}) == {"status": "not_connected"}
        core.connectors.link("shopping", {"address": "https://synthetic.invalid", "token": "fixture"})
        body = json.dumps({"quote_id": QUOTE["id"]}).encode()
        phone = sign_request(world.device_key, "phone-device-0001", "POST", PREVIEW, body, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", PREVIEW, phone, body)).status == 403

        def approve_for(key):
            preview = signed("POST", PREVIEW, {"quote_id": QUOTE["id"]})
            validate("PurchasePreview", preview, "1.1")
            assert preview["status"] == "reported_offer"
            proposal = {"action": "shopping.purchase", "payload": preview["offer"], "idempotency_key": key}
            pending = signed("POST", ACTIONS, proposal)
            assert pending["status"] == "needs_approval" and pending["exact_payload"] == preview["offer"] and pending["category"] == 2
            assert adapter.written == []
            assert signed("POST", "/v1/actions/approve", {"approval_id": pending["approval_id"]})["granted"]
            return proposal | {"approval_id": pending["approval_id"]}

        stale = approve_for("shopping-old-quote")
        adapter.offer["destination"] = "Different fixture delivery point"
        old = signed("POST", ACTIONS, stale)
        assert old["status"] == "failed" and adapter.written == []
        confirmed = approve_for("shopping-current-quote")
        outcome = signed("POST", ACTIONS, confirmed)
        assert outcome["status"] == ("failed" if mismatch else "done")
        if mismatch:
            assert outcome["code"] == "outcome_unknown"
        else:
            assert outcome["result"] == {"order_reference": "synthetic-confirmation", "paid_minor": 2350, "currency": "EUR"}
        assert signed("POST", ACTIONS, confirmed)["status"] == outcome["status"]
        assert adapter.written == [("purchase", confirmed["payload"])]
        (receipt,) = signed("GET", "/v1/actions/receipts")["receipts"]
        assert receipt["approval"]["category"] == 2
        assert receipt["status"] == ("outcome_unknown" if mismatch else "done")
    finally:
        world.close()


def test_partial_price_or_unknown_cancellation_has_no_reviewable_offer():
    for changed in ({"fees_included": False}, {"cancellation": "unknown"}, {"destination": ""}, {"cancel_fee_minor": 9999}):
        assert purchase_preview({"offers": [QUOTE | changed]}, QUOTE["id"], NOW) == {"status": "unavailable"}
    after_cancellation = NOW.replace(minute=30)
    assert purchase_preview({"offers": [QUOTE]}, QUOTE["id"], after_cancellation) == {"status": "expired"}


def test_inscrutable_checkout_price_is_not_offered_for_approval():
    supported = QUOTE | {"currency": "BHD", "total_minor": 1_003, "cancel_fee_minor": 101}
    answer = purchase_preview({"offers": [supported]}, supported["id"], NOW)
    assert answer["offer"]["total_minor"] == 1_003 and answer["offer"]["cancel_fee_minor"] == 101
    unknown = QUOTE | {"currency": "ZZZ"}
    assert purchase_preview({"offers": [unknown]}, unknown["id"], NOW) == {"status": "unavailable"}


def test_replacing_a_merchant_account_after_charge_reservation_sends_no_purchase(tmp_path, monkeypatch):
    adapter = FixtureMerchant(0)
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"shopping": adapter})
    world.clock.now = NOW
    try:
        core = world.build()
        own = _api(world, core)
        fields = {"address": "https://synthetic.invalid", "token": "fixture"}
        core.connectors.link("shopping", fields)
        offer = own("POST", PREVIEW, {"quote_id": QUOTE["id"]})["offer"]
        proposal = {"action": "shopping.purchase", "payload": offer, "idempotency_key": "shopping-replaced-account"}
        preview = own("POST", ACTIONS, proposal)
        approval = preview["approval_id"]
        assert own("POST", "/v1/actions/approve", {"approval_id": approval})["granted"]
        original_link = core.connectors.watcher_binding("shopping")
        gateway = core.operations._gateway
        reserve = gateway.reserve_external_charge

        def replace_at_reservation(*args):
            recorded = reserve(*args)
            core.connectors.unlink("shopping")
            core.connectors.link("shopping", fields)
            return recorded

        monkeypatch.setattr(gateway, "reserve_external_charge", replace_at_reservation)
        result = own("POST", ACTIONS, proposal | {"approval_id": approval})
        assert result["status"] == "failed" and result["code"] == "handler_failed"
        assert core.connectors.watcher_binding("shopping") != original_link
        assert adapter.written == []
    finally:
        world.close()


def test_purchase_preview_hides_quote_if_merchant_is_reconnected_while_reply_is_encoded(tmp_path, monkeypatch):
    adapter = FixtureMerchant(0)
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"shopping": adapter})
    world.clock.now = NOW
    try:
        core = world.build()
        own = _api(world, core)
        fields = {"address": "https://synthetic.invalid", "token": "fixture"}
        core.connectors.link("shopping", fields)
        encode = core.api._reply

        def replace_before_reply(status, value, contract, version="1.0"):
            reply = encode(status, value, contract, version)
            if contract == "PurchasePreview" and value["status"] == "reported_offer":
                core.connectors.unlink("shopping")
                core.connectors.link("shopping", fields)
            return reply

        monkeypatch.setattr(core.api, "_reply", replace_before_reply)
        assert own("POST", PREVIEW, {"quote_id": QUOTE["id"]}) == {"status": "unavailable"}
        assert not adapter.written
    finally:
        world.close()
