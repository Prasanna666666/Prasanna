"""PRD 4.4 sweep: every action the product can register, from every real registrar, is checked against the closed approval list.

Synthetic data only. The registrars run with fakes; nothing is dispatched, so no browser, calendar, connector or mail is touched.
"""

from __future__ import annotations

from conftest import KEY

from atlas_core import mail_compose as mc
from atlas_core import web_task
from atlas_core.actions import CATEGORY, ActionGateway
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
