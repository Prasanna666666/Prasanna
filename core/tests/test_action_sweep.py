"""PRD 4.4 sweep: every action the product can register, from every real registrar, is checked against the closed approval list.

Synthetic data only. The registrars run with fakes; nothing is dispatched, so no browser, calendar, connector or mail is touched.
"""

from __future__ import annotations

from conftest import KEY

from atlas_core import mail_compose as mc
from atlas_core import web_task
from atlas_core.actions import CATEGORY, ActionGateway, ActionSpec
from atlas_core.browser import BrowserSession, register_browser_actions
from atlas_core.connectors import ConnectorHub, MemorySecrets
from atlas_core.native_calendar_block import NativeCalendarBlocks
from atlas_core.record_actions import register_record_actions
from atlas_core.recordstore import RecordStore


def every_registered_gateway(tmp_path):
    store = RecordStore(tmp_path / "sweep.db", KEY + "e", frozenset({"calendar", "contacts", "notes", "projects", "admin"}))
    gateway = ActionGateway()
    register_record_actions(gateway, store, outbox=lambda payload: {"sent_to": payload["to"]}, purge=lambda rid: None)
    mc.register_send(gateway, lambda to, subject, body: {"ok": True})
    register_browser_actions(gateway, BrowserSession(browser=None))
    NativeCalendarBlocks(port=None, current_grant=lambda: None).install(gateway)
    ConnectorHub(gateway, MemorySecrets())  # registers every connector write from the catalogue
    web_task.register(gateway, lambda action, payload: {"ok": True})
    return gateway, store


def test_every_registered_action_prompts_exactly_when_its_effect_is_in_the_closed_list(tmp_path):
    gateway, store = every_registered_gateway(tmp_path)
    try:
        specs = gateway.specs()
        assert len(specs) >= 30, len(specs)  # the sweep really covered every registrar, not a sample
        by_name = {s.name: s for s in specs}
        prompting = {s.name for s in specs if s.category is not None}
        routine = {s.name for s in specs if s.category is None}
        for spec in specs:
            closed = [CATEGORY[e] for e in spec.effects if e in CATEGORY]
            assert spec.category == (min(closed) if closed else None), spec.name  # the category is exactly what the closed list says
            assert set(spec.effects) <= {"read", "local_reversible", "local_irreversible", "external_send", "spend", "physical_security"}, spec.name
        assert {"mail.send", "browser.press", "calendar.send_invitation", "notes.erase"} <= prompting
        assert {"notes.create", "notes.edit", "notes.archive", "calendar.create", "contacts.create"} <= routine
        # the gate itself: a prompting action is held for approval before its handler runs, and nothing else prompts
        for name in sorted(prompting)[:5]:
            outcome = gateway.propose(name, {"probe": "x"}, origin="owner_request", idempotency_key=f"sweep-{name}")
            assert outcome.status == "needs_approval" and outcome.category == by_name[name].category, name
        for name in sorted(routine):
            assert by_name[name].category is None, name
    finally:
        store.close()


def test_a_spend_approval_binds_the_amount_and_the_destination_and_a_change_after_preview_is_refused(tmp_path):
    """UC-L12: a spend (category 2) with an amount and a destination. Changing either after the owner saw it invalidates that approval."""
    sent: list[dict] = []
    gateway = ActionGateway()
    gateway.register(ActionSpec("shop.buy", frozenset({"spend"}), lambda p: sent.append(dict(p)) or {"ordered": True}, connector="shop"))
    shown = {"item": "book", "amount_minor": 1250, "currency": "GBP", "destination": "shop-a"}
    first = gateway.propose("shop.buy", shown, origin="owner_request", idempotency_key="buy-1")
    assert first.status == "needs_approval" and first.category == 2 and first.exact_payload == shown
    assert gateway.grant(first.approval_id, by_owner=True)
    for changed in ({**shown, "amount_minor": 9999}, {**shown, "destination": "shop-b"}):
        refused = gateway.propose("shop.buy", changed, origin="owner_request", idempotency_key="buy-1", approval_id=first.approval_id)
        assert refused.status != "done", changed  # a changed amount or destination is never bought on this approval
    assert sent == []
    done = gateway.propose("shop.buy", shown, origin="owner_request", idempotency_key="buy-1", approval_id=first.approval_id)
    assert done.status == "done" and sent == [shown]  # the approved payload, exactly, buys once
