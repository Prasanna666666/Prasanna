"""Travel-to-calendar workflow with a simulated provider, authorized only via the owner API."""

from datetime import UTC, datetime

from test_booking_quote import OFFER, Quoted
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.connectors import MemorySecrets

PREVIEW = "/v1/actions/workflow/travel/preview"
APPLY = "/v1/actions/workflow/travel/apply"
LINK = {"fields": {"address": "https://example.invalid", "token": "test-provider"}}


class Carrier(Quoted):
    sent = 0

    def __init__(self, *, uncertain=False):
        super().__init__()
        self.uncertain = uncertain
        self.offer = OFFER | {"expires_at": "2026-12-17T22:00:00+00:00", "refund_before": "2026-12-17T21:29:00+00:00"}

    def act(self, name, payload, _credentials):
        assert name == "book"
        self.sent += 1
        if self.uncertain:
            raise OSError("no confirmed response")
        return {
            "done": True,
            "quote_id": payload["id"],
            "booking_reference": "synthetic-confirmed",
            "paid_minor": payload["total_minor"],
            "currency": payload["currency"],
        }


def _world(tmp_path, carrier):
    w = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"travel": carrier})
    w.clock.now = datetime(2026, 12, 17, 20, tzinfo=UTC)
    return w


def _draft(call):
    call("POST", "/v1/connectors/travel/connect", LINK)
    chosen = call("POST", "/v1/travel/booking-preview", {"quote_id": "test-trip"})["offer"]
    return {
        "request_key": "1" * 32,
        "offer": chosen,
        "calendar": {"title": "Trip (private)", "starts": "2027-02-27T09:00:00+01:00", "ends": "2027-03-03T22:00:00+01:00"},
        "note": "Check the transfers.",
    }


def _review(call, draft):
    preview = call("POST", PREVIEW, draft)
    assert preview["status"] == "ready"
    return {**draft, "review_stamp": preview["review_stamp"], "approval_id": preview["approval_id"]}


def test_travel_review_has_no_side_effect_and_apply_books_once_then_adds_private_records(tmp_path):
    carrier = Carrier()
    world = _world(tmp_path, carrier)
    try:
        core = world.build()
        call = _api(world, core)
        draft = _draft(call)
        assert call("POST", PREVIEW, draft, status=401, signed=False)["code"] == "unauthenticated"
        reviewed = _review(call, draft)
        assert carrier.sent == 0 and not core.edits.in_domain("calendar")
        changed = reviewed | {"calendar": draft["calendar"] | {"title": "Changed after review"}}
        assert call("POST", APPLY, changed) == {"status": "changed"}
        assert carrier.sent == 0
        actual = call("POST", APPLY, reviewed)
        assert actual == {"status": "booked_and_saved", "booking": {"booking_reference": "synthetic-confirmed", "paid_minor": 36000, "currency": "EUR"}}
        assert carrier.sent == 1
        assert [x.record.title for x in core.edits.in_domain("calendar")] == ["Trip (private)"]
        assert [x.record.fields["text"] for x in core.edits.in_domain("notes")] == ["Check the transfers."]

        core.close()
        core = world.build()
        core.connectors.verify_all()
        call = _api(world, core)
        assert call("POST", APPLY, reviewed) == actual and carrier.sent == 1
        assert len(core.edits.in_domain("calendar")) == 1 and len(core.edits.in_domain("notes")) == 1
    finally:
        world.close()


def test_a_replaced_provider_cannot_receive_an_old_review(tmp_path):
    carrier = Carrier()
    world = _world(tmp_path, carrier)
    try:
        core = world.build()
        call = _api(world, core)
        reviewed = _review(call, _draft(call))
        call("POST", "/v1/connectors/travel/disconnect", {})
        call("POST", "/v1/connectors/travel/connect", LINK)
        assert call("POST", APPLY, reviewed) == {"status": "changed"}
        assert carrier.sent == 0 and not core.edits.in_domain("calendar")
    finally:
        world.close()


def test_uncertain_price_receipt_never_causes_calendar_writes_or_a_second_booking(tmp_path):
    carrier = Carrier(uncertain=True)
    world = _world(tmp_path, carrier)
    try:
        core = world.build()
        call = _api(world, core)
        reviewed = _review(call, _draft(call))
        assert call("POST", APPLY, reviewed) == {"status": "unconfirmed"}
        assert call("POST", APPLY, reviewed) == {"status": "unconfirmed"}
        assert carrier.sent == 1 and core.edits.in_domain("calendar") == [] and core.edits.in_domain("notes") == []
    finally:
        world.close()


def test_same_provider_quote_after_uncertainty_cannot_be_charged_under_a_new_workflow(tmp_path):
    carrier = Carrier(uncertain=True)
    world = _world(tmp_path, carrier)
    try:
        core = world.build()
        call = _api(world, core)
        draft = _draft(call)
        reviewed = _review(call, draft)
        assert call("POST", APPLY, reviewed) == {"status": "unconfirmed"}
        core.close()
        core = world.build()
        core.connectors.verify_all()
        call = _api(world, core)
        new_review = _review(call, draft | {"request_key": "2" * 32})
        assert call("POST", APPLY, new_review) == {"status": "unconfirmed"}
        assert carrier.sent == 1 and not core.edits.in_domain("calendar")
    finally:
        world.close()


def test_a_confirmed_booking_remains_distinct_from_a_failed_local_followup(tmp_path):
    from atlas_core.recordstore import StoreError

    carrier = Carrier()
    world = _world(tmp_path, carrier)
    try:
        core = world.build()
        call = _api(world, core)
        reviewed = _review(call, _draft(call))
        write = core.edits.create

        def fail_note(*args, **kwargs):
            if args[0].domain == "notes":
                raise StoreError("conflict")
            return write(*args, **kwargs)

        core.edits.create = fail_note
        result = call("POST", APPLY, reviewed)
        assert result["status"] == "booked_local_not_confirmed" and result["booking"]["booking_reference"] == "synthetic-confirmed"
        assert core.edits.in_domain("calendar") == [] and core.edits.in_domain("notes") == []
        assert carrier.sent == 1
    finally:
        world.close()


def test_inflight_booking_stops_before_provider_dispatch_if_owner_loses_authority(tmp_path, monkeypatch):
    from test_first_use_workflow import CLIENT

    carrier = Carrier()
    world = _world(tmp_path, carrier)
    try:
        core = world.build()
        call = _api(world, core)
        reviewed = _review(call, _draft(call))
        gateway = core.operations._gateway
        write = gateway._write_intent

        def revoke_after_intent(spec, *args):
            write(spec, *args)
            if spec.name == "travel.book":
                core.clients.revoke(CLIENT)

        monkeypatch.setattr(gateway, "_write_intent", revoke_after_intent)
        assert call("POST", APPLY, reviewed, status=403)["code"] == "forbidden"
        assert carrier.sent == 0
        assert core.edits.in_domain("calendar") == core.edits.in_domain("notes") == []
    finally:
        world.close()


def test_shutdown_after_a_confirmed_booking_hides_reply_and_defers_local_steps_without_rebooking(tmp_path, monkeypatch):
    carrier = Carrier()
    world = _world(tmp_path, carrier)
    try:
        core = world.build()
        call = _api(world, core)
        reviewed = _review(call, _draft(call))
        old_act = carrier.act

        def pause_after_post(*args):
            booking = old_act(*args)
            core.api.begin_shutdown()
            return booking

        monkeypatch.setattr(carrier, "act", pause_after_post)
        result = call("POST", APPLY, reviewed, status=403)
        assert result["code"] == "forbidden" and "booking" not in result
        assert carrier.sent == 1
        assert core.edits.in_domain("calendar") == core.edits.in_domain("notes") == []
        assert core.close()
        core = world.build()
        core.connectors.verify_all()
        result = _api(world, core)("POST", APPLY, reviewed)
        assert result["status"] == "booked_and_saved" and carrier.sent == 1
        assert len(core.edits.in_domain("calendar")) == len(core.edits.in_domain("notes")) == 1
    finally:
        world.close()


def test_travel_owner_loss_after_final_quote_read_and_reservation_sends_no_booking(tmp_path, monkeypatch):
    from test_first_use_workflow import CLIENT

    carrier = Carrier()
    world = _world(tmp_path, carrier)
    try:
        core = world.build()
        own = _api(world, core)
        reviewed = _review(own, _draft(own))
        gateway = core.operations._gateway
        reserve = gateway.reserve_external_charge

        def revoke_at_reservation(*args):
            decided = reserve(*args)
            core.clients.revoke(CLIENT)
            return decided

        monkeypatch.setattr(gateway, "reserve_external_charge", revoke_at_reservation)
        assert own("POST", APPLY, reviewed, status=403)["code"] == "forbidden"
        assert not carrier.sent and core.edits.in_domain("calendar") == core.edits.in_domain("notes") == []
    finally:
        world.close()


def test_expired_travel_quote_at_final_dispatch_sends_no_booking(tmp_path, monkeypatch):
    carrier = Carrier()
    carrier.offer["expires_at"] = "2026-12-17T20:01:00+00:00"
    world = _world(tmp_path, carrier)
    try:
        core = world.build()
        own = _api(world, core)
        reviewed = _review(own, _draft(own))
        gateway = core.operations._gateway
        reserve = gateway.reserve_external_charge

        def advance_after_reservation(*args):
            decided = reserve(*args)
            world.clock.advance(70)
            return decided

        monkeypatch.setattr(gateway, "reserve_external_charge", advance_after_reservation)
        response = own("POST", APPLY, reviewed)
        assert response["status"] != "booked" and not carrier.sent
        assert core.edits.in_domain("calendar") == core.edits.in_domain("notes") == []
    finally:
        world.close()
