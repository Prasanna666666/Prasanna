"""A consumed exact-payload approval stays linked to its attempt and result after a restart."""

import pytest
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.contracts import validate


class SimulatedInterruption(BaseException):
    pass


@pytest.mark.parametrize("interrupted", [False, True])
def test_approval_receipt_survives_a_real_store_reopen_even_after_losing_the_outcome(tmp_path, interrupted):
    sends = []

    def fixture_provider(payload):
        sends.append(payload)
        if interrupted:
            raise SimulatedInterruption
        return {"sent": True}

    world = OpsWorld(tmp_path, outbox=fixture_provider)
    core = world.build()
    try:
        call = _api(world, core)
        route, approve, receipts = "/v1/actions", "/v1/actions/approve", "/v1/actions/receipts"
        private = "synthetic-destination@example.invalid"
        payload = {"to": private, "title": "Synthetic invitation"}
        request = {"action": "calendar.send_invitation", "payload": payload, "idempotency_key": "preview-only-approval-receipt"}
        preview = call("POST", route, request)
        approval_id = preview["approval_id"]
        assert preview["status"] == "needs_approval" and sends == []
        assert preview["exact_payload"] == payload
        assert call("POST", approve, {"approval_id": approval_id})["granted"]
        assert call("GET", receipts)["receipts"] == []
        approved = request | {"approval_id": approval_id, "idempotency_key": "executed-external-approval-receipt"}
        if interrupted:
            with pytest.raises(SimulatedInterruption):
                call("POST", route, approved)
        else:
            assert call("POST", route, approved)["status"] == "done"
        assert sends == [payload]
        core.close()
        core = world.build()
        call = _api(world, core)
        rebuilt = call("GET", receipts)
        validate("ActionReceiptList", rebuilt, "1.1")
        (receipt,) = rebuilt["receipts"]
        assert receipt["status"] == ("outcome_unknown" if interrupted else "done")
        assert receipt["approval"] == {"reference": approval_id, "category": 1}
        assert receipt["idempotency_key"] == approved["idempotency_key"] and private not in repr(receipt)
        repeated = call("POST", route, approved)
        assert repeated["status"] == ("failed" if interrupted else "done")
        assert sends == [payload]
    finally:
        world.close()
