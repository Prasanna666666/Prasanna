"""UC-L25 durable notifications and UC-032 capability discovery: kept by the Core across a restart, owner-controlled categories, content-free payloads, and a
registry of what Atlas can do computed from the running Core's real parts (never claiming what is not wired). Synthetic data only; no network."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from test_client import atlas_client
from test_operations_api import OpsWorld

from atlas_core import contracts
from atlas_core.capabilities import CoreState, registry
from atlas_core.errors import CoreError
from atlas_core.models import ModelStore
from atlas_core.watchers import CATEGORIES, Notification, NotificationCenter, notification_id

pytestmark = pytest.mark.criterion(5)

NOON = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
NIGHT = datetime(2026, 11, 20, 23, 0, tzinfo=UTC)
BILL = Notification("bill_due", "tx-0001", "normal", "bill_due:tx-0001:2026-11-21", "finance.review_bill")
CONFLICT = Notification("calendar_conflict", "e2", "normal", "conflict:e1:e2", "calendar.edit")


def centre(tmp_path, clock=lambda: NOON, sent=None):
    return NotificationCenter(tmp_path / "notifications.json", None if sent is None else sent.append, clock)


# ---- UC-L25: durable, deduplicated across a restart, read/dismissed state, categories --------------------------------------------------------------
def test_a_delivered_notification_is_kept_across_a_restart_and_never_delivered_twice(tmp_path):
    sent: list[dict[str, str]] = []
    assert centre(tmp_path, sent=sent).offer(BILL) == "delivered"
    again = centre(tmp_path, sent=sent)  # the Core restarted
    assert again.offer(BILL) == "duplicate" and len(sent) == 1
    listed = again.listing()
    assert [(n["kind"], n["record_id"], n["state"]) for n in listed["notifications"]] == [("bill_due", "tx-0001", "unread")]
    assert listed["notifications"][0]["id"] == notification_id(BILL.dedupe_key)
    contracts.validate("NotificationList", listed, "1.1")


def test_read_and_dismissed_states_survive_a_restart_and_a_dismissed_one_does_not_come_back(tmp_path):
    first = centre(tmp_path)
    first.offer(BILL)
    first.offer(CONFLICT)
    first.read(notification_id(BILL.dedupe_key))
    first.dismiss(notification_id(CONFLICT.dedupe_key))
    after = centre(tmp_path)
    assert [(n["kind"], n["state"]) for n in after.listing()["notifications"]] == [("bill_due", "read")]
    assert after.offer(CONFLICT) == "duplicate" and len(after.listing()["notifications"]) == 1
    with pytest.raises(CoreError) as missing:
        after.read("n" + "0" * 31)
    assert missing.value.code == "not_found"


def test_a_category_the_owner_turned_off_is_not_delivered_kept_or_held_and_the_choice_survives_a_restart(tmp_path):
    sent: list[dict[str, str]] = []
    night = centre(tmp_path, clock=lambda: NIGHT, sent=sent)
    assert night.offer(BILL) == "held"
    night.set_category("bill_due", False)
    later = centre(tmp_path, sent=sent)
    assert {c["category"]: c["on"] for c in later.listing()["categories"]} == {**dict.fromkeys(CATEGORIES, True), "bill_due": False}
    assert later.release_held() == 0 and later.offer(BILL) == "muted" and sent == [] and later.listing()["notifications"] == []
    later.set_category("bill_due", True)
    assert later.offer(BILL) == "delivered" and len(sent) == 1  # turned back on: a muted offer was never remembered, so it can still be told
    with pytest.raises(CoreError):
        later.set_category("lottery", True)


def test_a_notification_held_in_quiet_hours_is_kept_across_a_restart_and_released_once(tmp_path):
    sent: list[dict[str, str]] = []
    assert centre(tmp_path, clock=lambda: NIGHT, sent=sent).offer(CONFLICT) == "held"
    morning = centre(tmp_path, sent=sent)
    assert morning.release_held() == 1 and morning.release_held() == 0 and len(sent) == 1


def test_what_leaves_for_a_push_and_what_is_kept_on_disk_carry_no_content(tmp_path):
    sent: list[dict[str, str]] = []
    centre(tmp_path, sent=sent).offer(BILL)
    assert sent == [{"k": "bill_due", "id": "tx-0001"}]
    kept = json.loads((tmp_path / "notifications.json").read_text())
    assert set(kept["items"][0]) == {"id", "kind", "record_id", "priority", "suggested_action", "at", "state"}
    assert oct((tmp_path / "notifications.json").stat().st_mode & 0o777) == "0o600"


# ---- the signed 1.1 route, owner only, wired to the Core's watcher ---------------------------------------------------------------------------------
@pytest.fixture
def world(tmp_path):
    w = OpsWorld(tmp_path)
    core = w.build()
    core.start()
    yield w
    w.close()


def _overlap(owner):
    for rid, start, end in (("e1", "2026-10-20T09:00:00+00:00", "2026-10-20T10:00:00+00:00"), ("e2", "2026-10-20T09:30:00+00:00", "2026-10-20T10:30:00+00:00")):
        owner.act("calendar.create", {"id": rid, "date": start, "title": "Synthetic", "fields": {"starts": start, "ends": end}})


def test_the_owner_lists_reads_dismisses_and_sets_categories_over_signed_1_1_and_it_all_survives_a_restart(world):
    owner = world.client()
    _overlap(owner)
    core = world.cores[0]
    core.watch()
    assert core.watch() == 0  # the same conflict is never delivered twice
    listed = owner.notifications()
    contracts.validate("NotificationList", listed, "1.1")
    assert [(n["kind"], n["record_id"], n["state"]) for n in listed["notifications"]] == [("calendar_conflict", "e2", "unread")]
    nid = listed["notifications"][0]["id"]
    assert owner.read_notification(nid)["notifications"][0]["state"] == "read"
    prefs = owner.set_notification_category("possible_duplicate", False)
    contracts.validate("NotificationList", prefs, "1.1")
    with pytest.raises(atlas_client.ClientError) as device:
        world.device().notifications()
    assert device.value.code == "forbidden"
    with pytest.raises(atlas_client.ClientError) as bad:
        owner.set_notification_category("everything", False)
    assert bad.value.code == "invalid_request"
    world.close()
    restarted = world.build()
    restarted.start()
    assert restarted.watch() == 0  # deduplicated across the restart
    again = owner.notifications()
    assert [(n["id"], n["state"]) for n in again["notifications"]] == [(nid, "read")]
    assert {c["category"]: c["on"] for c in again["categories"]}["possible_duplicate"] is False
    assert owner.dismiss_notification(nid)["notifications"] == []


# ---- UC-032: the capability registry -----------------------------------------------------------------------------------------------------------------
def _by_id(caps):
    return {(c["kind"], c["id"]): (c["state"], c["asks_first"]) for c in caps}


def test_the_capability_registry_says_what_this_core_really_has_over_signed_1_1(world):
    owner = world.client()
    caps = owner.capabilities()
    contracts.validate("CapabilityList", {"capabilities": caps}, "1.1")
    found = _by_id(caps)
    assert found[("source", "documents")] == ("off", False)  # a reader, not turned on yet
    assert found[("source", "mail")] == ("not_set_up", False)  # this Core has no mailbox
    assert found[("source", "mail_attachment")] == ("not_built", False)  # deferred in the policy rules
    assert found[("records", "calendar")] == ("available", False) and found[("records", "finance")] == ("not_set_up", False)
    assert all(state == "not_set_up" for (kind, _), (state, _) in found.items() if kind == "connector")  # no credential store: nothing connected
    assert found[("research", "public_web")] == ("not_set_up", False) and found[("browser", "page_reading")] == ("not_set_up", False)
    assert found[("model", "primary-1")] == ("available", False)
    assert found[("action", "calendar.send_invitation")] == ("available", True) and found[("action", "notes.create")] == ("available", False)
    assert found[("future", "health_ingestion")] == ("not_built", False)
    world.enable(world.cores[0], "documents")
    assert _by_id(owner.capabilities())[("source", "documents")] == ("on", False)
    with pytest.raises(atlas_client.ClientError) as device:
        world.device().capabilities()
    assert device.value.code == "forbidden"


def test_a_core_without_the_owners_store_lists_no_action_and_no_own_records(tmp_path):
    w = OpsWorld(tmp_path, edits_key=None)
    core = w.build()
    try:
        caps = core.capabilities()
        contracts.validate("CapabilityList", caps, "1.1")
        kinds = {c["kind"] for c in caps["capabilities"]}
        assert "action" not in kinds and not any(c["kind"] == "records" and c["state"] == "available" for c in caps["capabilities"])
    finally:
        w.close()


def test_research_is_off_until_the_live_gate_is_on_and_connectors_report_their_real_state():
    base = {
        "offered": {"documents": False},
        "readable": frozenset(),
        "turned_on": frozenset(),
        "own_records": (),
        "summaries": {},
        "catalogue": ("calendar_caldav", "files_webdav"),
        "browser": True,
        "models": {"primary-1": False},
    }
    off = _by_id(registry(CoreState(**base, connectors={"calendar_caldav": "connected"}, research_configured=True, research_live=False))["capabilities"])
    assert off[("research", "public_web")] == ("off", False) and off[("model", "primary-1")] == ("not_installed", False)
    assert off[("connector", "calendar_caldav")] == ("connected", False) and off[("connector", "files_webdav")] == ("not_connected", False)
    assert off[("source", "documents")] == ("not_set_up", False) and off[("browser", "page_reading")] == ("on", False)
    on = _by_id(registry(CoreState(**base, connectors=None, research_configured=True, research_live=True))["capabilities"])
    assert on[("research", "public_web")] == ("on", False)


def test_a_model_whose_import_record_does_not_verify_is_not_available(world):
    store = ModelStore(world.tmp / "core" / "models", world.manifest, b"k" * 32)
    assert store.is_imported("primary-1")
    record = world.tmp / "core" / "models" / "primary-1.import.json"
    record.write_text(json.dumps({**json.loads(record.read_text()), "mac": "0" * 64}))
    assert not store.is_imported("primary-1")
    assert _by_id(world.client().capabilities())[("model", "primary-1")] == ("not_installed", False)
