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
from atlas_core.watchers import CATEGORIES, Notification, NotificationCenter, notification_id, read_notification_file

pytestmark = pytest.mark.criterion(5)

NOON = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
NIGHT = datetime(2026, 11, 20, 23, 0, tzinfo=UTC)
BILL = Notification("bill_due", "tx-0001", "normal", "bill_due:tx-0001:2026-11-21", "finance.review_bill")
CONFLICT = Notification("calendar_conflict", "e2", "normal", "conflict:e1:e2", "calendar.edit")


NOTIFICATION_KEY = bytes(range(32))  # the sealed state file's key (app.py derives its own from the designation key)


def centre(tmp_path, clock=lambda: NOON, sent=None):
    return NotificationCenter(tmp_path / "notifications.json", None if sent is None else sent.append, clock, key=NOTIFICATION_KEY)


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
    kept = read_notification_file(tmp_path / "notifications.json", NOTIFICATION_KEY)  # PRIV-P3: the file is sealed, not readable as JSON
    assert kept is not None and "tx-0001" not in (tmp_path / "notifications.json").read_text(errors="replace")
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
    assert found[("source", "mail_attachment")] == ("not_set_up", False)  # read live from the mail provider, and this Core has none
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


def test_signed_capabilities_distinguish_local_limited_and_connector_gated_actions(tmp_path):
    from atlas_core.api import Request
    from atlas_core.connectors import MemorySecrets
    from atlas_core.identity import sign_request

    class Bridge:
        def check(self, credentials):
            return "ok"

    w = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"home": Bridge()})
    core = w.build()
    try:
        path = "/v1/capabilities"

        def report(client="client-mac-0001", key=w.key):
            headers = sign_request(key, client, "GET", path, b"", w.clock(), version="1.1")
            return core.api.handle(Request("GET", path, headers))

        def rows():
            response = report()
            assert response.status == 200
            body = json.loads(response.body)
            contracts.validate("CapabilityList", body, "1.1")
            return _by_id(body["capabilities"])

        first = rows()
        assert first[("action", "home.control_device")] == ("not_connected", False)
        assert first[("action", "home.unlock_door")] == ("not_connected", True)
        assert first[("feature", "calculator")] == ("available", False)
        assert first[("feature", "local_health_csv")] == ("not_set_up", False)
        assert first[("future", "live_sports_feeds")] == ("not_built", False)
        assert report("phone-device-0001", w.device_key).status == 403
        core.connectors.link("home", {"address": "https://synthetic.invalid", "token": "fixture"})
        linked = rows()
        assert linked[("connector", "home")] == ("connected", False)
        assert linked[("action", "home.unlock_door")] == ("available", True)
        assert linked[("feature", "home_energy_report")] == ("available", False)
        core.connectors.unlink("home")
        assert rows()[("action", "home.unlock_door")] == ("not_connected", True)
    finally:
        w.close()


def test_storage_pressure_is_a_kept_content_free_and_muteable_category(tmp_path):
    from atlas_core.watchers import storage_pressure

    center = centre(tmp_path)
    (alert,) = storage_pressure("critical", NOON)
    assert center.offer(alert) == "delivered"
    body = center.listing()
    contracts.validate("NotificationList", body, "1.1")
    (item,) = body["notifications"]
    assert item["kind"] == "storage_pressure" and item["suggested_action"] is None
    center.set_category("storage_pressure", False)
    (update,) = storage_pressure("low", NOON)
    assert center.offer(update) == "muted"
    assert len(center.listing()["notifications"]) == 1


def test_recent_lexically_earlier_notification_id_is_retained_across_restart(tmp_path, monkeypatch):
    from atlas_core import watchers

    monkeypatch.setattr(watchers, "MAX_SEEN", 2)
    center = centre(tmp_path)
    for key in ("zz-prior", "mm-later", "aa-newest"):
        assert center.offer(Notification("bill_due", "tx-1", "normal", key)) == "delivered"
    reopened = centre(tmp_path)
    assert reopened.offer(Notification("bill_due", "tx-1", "normal", "aa-newest")) == "duplicate"
    assert reopened.offer(Notification("bill_due", "tx-1", "normal", "mm-later")) == "duplicate"


def test_signed_capabilities_require_an_everyday_model_not_a_research_only_model(tmp_path, monkeypatch):
    from dataclasses import replace

    from test_first_use_workflow import _api

    w = OpsWorld(tmp_path)
    try:
        primary = w.manifest.get("primary-1")
        deep = replace(primary, model_id="deep-test-only", role="deep")
        core = w.build()
        call = _api(w, core)
        assert _by_id(call("GET", "/v1/capabilities")["capabilities"])[("feature", "everyday_local_model")] == ("available", False)
        monkeypatch.setattr(w.manifest, "entries", lambda: [deep, primary])
        monkeypatch.setattr(core.models, "is_available", lambda model_id: model_id == deep.model_id)
        result = _by_id(call("GET", "/v1/capabilities")["capabilities"])
        assert result[("model", deep.model_id)] == ("available", False)
        assert result[("model", primary.model_id)] == ("not_installed", False)
        assert result[("feature", "everyday_local_model")] == ("not_installed", False)
    finally:
        w.close()


def test_owner_refusal_and_unsaved_notification_changes_do_not_change_journal_or_view(tmp_path, monkeypatch):
    center = centre(tmp_path)
    assert center.offer(CONFLICT) == "delivered"
    nid = notification_id(CONFLICT.dedupe_key)
    expected = center.listing()
    for operation in (
        lambda: center.dismiss(nid, owner_active=lambda: False),
        lambda: center.set_category("calendar_conflict", False, owner_active=lambda: False),
    ):
        with pytest.raises(CoreError, match="forbidden"):
            operation()
    assert center.listing() == expected

    def disk_full():
        raise OSError("fixture disk full")

    monkeypatch.setattr(center, "_save", disk_full)
    with pytest.raises(CoreError, match="internal_error"):
        center.read(nid)
    with pytest.raises(CoreError, match="internal_error"):
        center.set_category("calendar_conflict", False)
    assert center.listing() == centre(tmp_path).listing() == expected


@pytest.mark.parametrize("change", ["grant", "owner"])
def test_signed_notification_list_withholds_items_when_authority_changes_during_encoding(tmp_path, monkeypatch, change):
    from conftest import KEY
    from test_first_use_workflow import _api

    from atlas_core.records import InMemoryRecords

    world = OpsWorld(tmp_path, records={"finance": (InMemoryRecords("finance"), KEY + "notice-fixture")})
    world.clock.now = NOON
    try:
        core = world.build()
        world.enable(core, "finance")
        grant = core.access.grant_id("finance")
        assert grant is not None
        notice = Notification("unusual_transaction", "opaque-synthetic-record", "normal", "synthetic-dedupe", grant_id=grant)
        assert core.notifications.offer(notice) == "delivered"
        call = _api(world, core)
        route = "/v1/notifications"
        assert call("GET", route)["notifications"][0]["kind"] == notice.kind
        encode = core.api._reply

        def revoke_after_encoding(status, value, contract, version="1.0"):
            reply = encode(status, value, contract, version)
            if contract == "NotificationList":
                if change == "grant":
                    core.designation.withdraw("finance", "withdraw-notification-during-reply")
                else:
                    world.clients.revoke("client-mac-0001")
            return reply

        monkeypatch.setattr(core.api, "_reply", revoke_after_encoding)
        code = 409 if change == "grant" else 403
        assert "notifications" not in call("GET", route, status=code)
    finally:
        world.close()


def test_a_banner_is_sent_only_after_the_kept_notification_is_on_disk(tmp_path, monkeypatch):
    delivered = []
    center = centre(tmp_path, sent=delivered)

    def cannot_save():
        raise OSError("fixture disk full")

    with monkeypatch.context() as context:
        context.setattr(center, "_save", cannot_save)
        assert center.offer(CONFLICT) == "unavailable"
        assert delivered == [] and center.listing()["notifications"] == []
    assert center.offer(CONFLICT) == "delivered"
    assert delivered == [{"k": CONFLICT.kind, "id": CONFLICT.record_id}]
    assert centre(tmp_path).offer(CONFLICT) == "duplicate"


def test_failed_persistence_of_a_held_notification_keeps_it_held_for_later(tmp_path, monkeypatch):
    sent = []
    moment = NIGHT
    center = centre(tmp_path, clock=lambda: moment, sent=sent)
    assert center.offer(CONFLICT) == "held"
    moment = NOON

    def cannot_save():
        raise OSError("fixture disk full")

    with monkeypatch.context() as context:
        context.setattr(center, "_save", cannot_save)
        assert center.release_held() == 0
        assert center.held == [CONFLICT] and sent == []
    assert center.release_held() == 1 and len(sent) == 1
    assert centre(tmp_path).release_held() == 0


def test_one_signed_workspace_registry_matches_each_local_record_route_and_persistent_action(tmp_path):
    from test_first_use_workflow import _api

    from atlas_core.records import LOCAL_EDIT_DOMAINS

    unique = "2026-12-18T10:00:00+00:00"
    sample = {
        "calendar": {"starts": unique},
        "contacts": {"name": "Synthetic contact"},
        "notes": {"text": "Synthetic note"},
        "travel": {"starts": unique},
        "inventory": {"category": "Synthetic item"},
        "admin": {"status": "open"},
        "projects": {"status": "open"},
        "commitments": {"person": "Synthetic person", "status": "open"},
        "groceries": {"status": "needed"},
    }
    assert sample.keys() == LOCAL_EDIT_DOMAINS
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        all_caps = _by_id(call("GET", "/v1/capabilities")["capabilities"])
        assert {name for (kind, name), (state, _) in all_caps.items() if kind == "records" and state == "available"} == set(sample)
        for domain, fields in sample.items():
            assert all_caps[("action", f"{domain}.create")] == ("available", False)
            assert all_caps[("action", f"{domain}.edit")] == ("available", False)
            assert all_caps[("action", f"{domain}.archive")] == ("available", False)
            payload = {"id": f"{domain}-unified", "title": f"Synthetic {domain}", "date": "2026-12-18", "fields": fields}
            made = call("POST", "/v1/actions", {"action": f"{domain}.create", "idempotency_key": f"workspace-{domain}-create", "payload": payload})
            assert made["status"] == "done"
        core.close()
        core = world.build()
        call = _api(world, core)
        for domain, fields in sample.items():
            shown = call("GET", f"/v1/records/{domain}")
            assert shown["total"] == 1 and shown["records"][0]["id"] == f"{domain}-unified"
            assert shown["records"][0]["fields"] == fields
        assert call("GET", "/v1/records/nonexistent", status=404)["code"] == "not_found"
    finally:
        world.close()


def test_an_unread_notification_is_never_dropped_when_the_kept_list_is_full(tmp_path):
    sent: list[dict[str, str]] = []
    kept = centre(tmp_path, sent=sent)
    first = Notification("bill_due", "tx-0000", "normal", "bill_due:tx-0000:2026-11-21", "finance.review_bill")
    assert kept.offer(first) == "delivered"
    for n in range(1, 201):  # 200 more, all unread: the list goes past MAX_KEPT rather than drop one the owner has not seen
        kept.offer(Notification("bill_due", f"tx-{n:04d}", "normal", f"bill_due:tx-{n:04d}:2026-11-21", "finance.review_bill"))
    listed = kept.listing()["notifications"]
    assert len(listed) == 201 and all(item["state"] == "unread" for item in listed)
    assert any(item["id"] == notification_id(first.dedupe_key) for item in listed)
