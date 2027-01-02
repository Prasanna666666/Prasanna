"""Stage 8 (Core side): a device's offline queue is applied once, in order; conflicts are reported not overwritten; a revoked device or a forbidden operation changes nothing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from conftest import KEY
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from atlas_core.actions import ActionGateway
from atlas_core.identity import ClientRegistry
from atlas_core.record_actions import register_record_actions
from atlas_core.recordstore import RecordStore, StoreError
from atlas_core.sync import MAX_OPS, CachePolicy, OfflineQueue, QueuedOp, SyncService, cache_policy

pytestmark = pytest.mark.criterion(14)


class Rig:
    def __init__(self, tmp, receipts=None):
        self.receipts = receipts
        self.store = RecordStore(tmp / "edits.db", KEY + "e", frozenset({"calendar", "contacts", "notes"}))
        self.registry = ClientRegistry()
        self.registry.register("phone-0001", Ed25519PrivateKey.generate().public_key())
        self.restart()

    def restart(self):
        """A restart of the Core: a new gateway and a new sync service (their memory of op ids is gone); the store and the registry are durable."""
        self.gateway = ActionGateway()
        register_record_actions(self.gateway, self.store, lambda p: {}, lambda rid: None)
        self.sync = SyncService(self.gateway, self.registry, self.version, self.receipts)

    def version(self, record_id):
        try:
            return self.store.get(record_id, include_deleted=True).version
        except StoreError:
            return None


@pytest.fixture
def rig(tmp_path):
    r = Rig(tmp_path)
    yield r
    r.store.close()


def note(rid, text="x"):
    return {"id": rid, "date": "2026-10-18T00:00:00+00:00", "title": f"Note {rid}", "fields": {"text": text}}


def test_an_offline_queue_is_applied_in_order_and_reported_per_operation(rig):
    queue = OfflineQueue()
    queue.add("op-1", "notes.create", note("n1", "first"))
    queue.add("op-2", "notes.edit", {"id": "n1", "expected_version": 1, "fields": {"text": "second"}})
    queue.add("op-3", "notes.edit", {"id": "n1", "expected_version": 2, "fields": {"text": "third"}})
    results = rig.sync.apply("phone-0001", queue.ops)
    assert [(r.op_id, r.status) for r in results] == [("op-1", "applied"), ("op-2", "applied"), ("op-3", "applied")] and results[-1].current_version == 3
    assert rig.store.get("n1").record.fields["text"] == "third"


def test_replaying_the_queue_changes_nothing_even_after_a_restart_of_the_core(rig):
    queue = OfflineQueue()
    queue.add("op-1", "notes.create", note("n1"))
    queue.add("op-2", "notes.edit", {"id": "n1", "expected_version": 1, "fields": {"text": "edited"}})
    rig.sync.apply("phone-0001", queue.ops)
    again = rig.sync.apply("phone-0001", queue.ops)
    assert [r.status for r in again] == ["duplicate", "duplicate"] and rig.store.get("n1").version == 2
    rig.restart()  # the Core restarts: its memory of op ids is gone, the versions are not
    restarted = rig.sync.apply("phone-0001", queue.ops)
    assert (
        [r.status for r in restarted] == ["conflict", "conflict"] and rig.store.get("n1").version == 2 and rig.store.get("n1").record.fields["text"] == "edited"
    )


def test_an_edit_made_against_an_old_version_is_a_conflict_that_never_overwrites(rig):
    rig.sync.apply("phone-0001", [QueuedOp("op-1", "notes.create", note("n1", "from phone"))])
    rig.gateway.propose(
        "notes.edit", {"id": "n1", "expected_version": 1, "fields": {"text": "edited on the Mac"}}, origin="owner_request", idempotency_key="mac-1"
    )
    stale = rig.sync.apply(
        "phone-0001", [QueuedOp("op-2", "notes.edit", {"id": "n1", "expected_version": 1, "fields": {"text": "edited on the phone, offline"}})]
    )[0]
    assert (stale.status, stale.code, stale.current_version) == (
        "conflict",
        "stale_or_missing",
        2,
    )  # the device learns the current version and resolves it with a new operation
    assert rig.store.get("n1").record.fields["text"] == "edited on the Mac"
    resolved = rig.sync.apply("phone-0001", [QueuedOp("op-3", "notes.edit", {"id": "n1", "expected_version": 2, "fields": {"text": "merged"}})])[0]
    assert resolved.status == "applied" and rig.store.get("n1").record.fields["text"] == "merged"


def test_a_revoked_or_unknown_device_has_its_whole_queue_rejected(rig):
    ops = [QueuedOp("op-1", "notes.create", note("n1"))]
    assert [r.status for r in rig.sync.apply("stranger-0001", ops)] == ["rejected"]
    rig.registry.revoke("phone-0001")
    assert [(r.status, r.code) for r in rig.sync.apply("phone-0001", ops)] == [("rejected", "device_not_allowed")] and rig.store.in_domain("notes") == []


def test_a_device_cannot_queue_what_needs_approval_or_touch_a_restricted_domain(rig):
    queue = OfflineQueue()
    for name in ("calendar.send_invitation", "notes.erase", "finance.create", "shop.buy"):
        with pytest.raises(ValueError):
            queue.add("op-x", name, {})
    forged = rig.sync.apply("phone-0001", [QueuedOp("op-1", "notes.erase", {"id": "n1"}), QueuedOp("op-2", "finance.create", {"id": "f1"})])
    assert [(r.status, r.code) for r in forged] == [("rejected", "operation_not_allowed")] * 2  # also refused when a hostile device skips the queue class
    with pytest.raises(ValueError):
        queue.add("dup", "notes.create", note("n1"))
        queue.add("dup", "notes.create", note("n2"))


def test_an_oversized_queue_is_refused_whole(rig):
    ops = [QueuedOp(f"op-{i}", "notes.create", note(f"n{i}")) for i in range(MAX_OPS + 1)]
    assert {r.status for r in rig.sync.apply("phone-0001", ops)} == {"rejected"} and rig.store.in_domain("notes") == []


def test_a_device_cache_holds_only_own_record_domains_and_expires():
    now = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
    policy = cache_policy(frozenset({"notes", "finance", "health", "calendar"}), now)
    assert policy.domains == frozenset({"notes", "calendar"}) and policy.expires_at == now + timedelta(days=7) and policy.wipe_on_revocation is True


def test_an_operation_id_is_one_operation_even_across_a_restart(tmp_path):
    """ATLAS-SYNC-040: with durable receipts, the same id with the same payload is a duplicate after a restart and the same id with a changed payload is refused, so one id never has two effects."""
    r = Rig(tmp_path, tmp_path / "sync-receipts.jsonl")
    try:
        first = QueuedOp("op-1", "notes.create", note("n1"))
        assert r.sync.apply("phone-0001", [first])[0].status == "applied"
        r.restart()
        assert r.sync.apply("phone-0001", [first])[0].status == "duplicate"
        changed = QueuedOp("op-1", "notes.create", note("n2"))
        outcome = r.sync.apply("phone-0001", [changed])[0]
        assert (outcome.status, outcome.code) == ("rejected", "operation_id_reused") and r.version("n2") is None
        # a crash after the intent was written but before the result: the same payload may be applied once more (the store's version check keeps it safe), a different one never
        (tmp_path / "sync-receipts.jsonl").write_text(
            (tmp_path / "sync-receipts.jsonl").read_text()
            + '{"device": "phone-0001", "op": "op-2", "digest": "'
            + r.sync._digest(QueuedOp("op-2", "notes.create", note("n3")))
            + '"}\n{"torn line'
        )
        r.restart()
        assert r.sync.apply("phone-0001", [QueuedOp("op-2", "notes.create", note("n4"))])[0].code == "operation_id_reused"
        assert r.sync.apply("phone-0001", [QueuedOp("op-2", "notes.create", note("n3"))])[0].status == "applied"
        assert oct((tmp_path / "sync-receipts.jsonl").stat().st_mode & 0o777) == "0o600"
    finally:
        r.store.close()


def test_a_synced_edit_the_store_refuses_for_its_content_is_rejected_with_the_reason_not_reported_as_a_conflict(rig):
    """A phone's queued edit with a time without its offset is not a version conflict: it is `rejected` with `ambiguous_time`, so the phone does
    not ask the owner to resolve a conflict that does not exist."""
    queue = OfflineQueue()
    queue.add("op-1", "calendar.create", {"id": "e1", "date": "2026-10-20", "title": "Dentist", "fields": {"starts": "2026-10-20T09:00:00"}})
    [result] = rig.sync.apply("phone-0001", queue.ops)
    assert (result.status, result.code) == ("rejected", "ambiguous_time")


def test_conflict_receipt_does_not_turn_into_a_successful_duplicate_after_restart(tmp_path):
    r = Rig(tmp_path, tmp_path / "receipts.jsonl")
    try:
        r.sync.apply("phone-0001", [QueuedOp("op-create", "notes.create", note("n1", "from Mac"))])
        stale = QueuedOp("op-stale", "notes.edit", {"id": "n1", "expected_version": 99, "fields": {"text": "saved offline"}})
        before = r.sync.apply("phone-0001", [stale])[0]
        assert before.status == "conflict"
        r.restart()
        assert r.sync.apply("phone-0001", [stale])[0] == before
        assert r.store.get("n1").record.fields["text"] == "from Mac"
    finally:
        r.store.close()


def test_revoke_between_batch_steps_prevents_later_steps_from_being_applied(rig, monkeypatch):
    propose = rig.gateway.propose

    def apply_then_revoke(*args, **kwargs):
        result = propose(*args, **kwargs)
        rig.registry.revoke("phone-0001")
        return result

    monkeypatch.setattr(rig.gateway, "propose", apply_then_revoke)
    results = rig.sync.apply("phone-0001", [QueuedOp("op-first", "notes.create", note("n1")), QueuedOp("op-later", "notes.create", note("n2"))])
    assert [row.status for row in results] == ["applied", "rejected"] and results[1].code == "device_not_allowed"
    assert rig.version("n1") == 1 and rig.version("n2") is None


def test_a_device_cache_is_kept_only_while_the_device_is_active_and_inside_its_ttl(rig):
    """UC-L16: local data on a lost or revoked device is purged, and an expired cache is never read again."""
    now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    policy = cache_policy(frozenset({"notes", "calendar", "finance"}), now)
    live = rig.sync.cache_directive("phone-0001", policy, now + timedelta(days=1))
    assert (live.keep, live.wipe, live.reason) == (frozenset({"notes", "calendar"}), False, "")
    expired = rig.sync.cache_directive("phone-0001", policy, now + timedelta(days=7))
    assert (expired.keep, expired.wipe, expired.reason) == (frozenset(), True, "expired")


def test_a_revoke_turns_the_device_cache_into_a_purge_at_the_next_ruling(rig):
    now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    policy = cache_policy(frozenset({"notes", "calendar"}), now)
    assert rig.sync.cache_directive("phone-0001", policy, now).keep == frozenset({"notes", "calendar"})
    rig.registry.revoke("phone-0001")
    revoked = rig.sync.cache_directive("phone-0001", policy, now)
    assert (revoked.keep, revoked.wipe, revoked.reason) == (frozenset(), True, "revoked")


def test_an_unknown_device_gets_no_cache_and_a_purge_order(rig):
    now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    policy = cache_policy(frozenset({"notes"}), now)
    unknown = rig.sync.cache_directive("stranger-0001", policy, now)
    assert (unknown.keep, unknown.wipe, unknown.reason) == (frozenset(), True, "unknown")


def test_a_revocation_without_a_purge_flag_still_leaves_the_device_no_domain(rig):
    """The purge flag is honoured as the policy states it, but a revoked device never keeps a readable domain."""
    now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    policy = CachePolicy(frozenset({"notes"}), now + timedelta(days=7), wipe_on_revocation=False)
    rig.registry.revoke("phone-0001")
    ruling = rig.sync.cache_directive("phone-0001", policy, now)
    assert (ruling.keep, ruling.wipe, ruling.reason) == (frozenset(), False, "revoked")


# UC-L16: the sync and revoke replies carry the Core's cache ruling, through the signed routes.


def test_the_sync_reply_says_what_the_device_may_keep_and_the_revoke_reply_says_purge(tmp_path):
    from test_operations_api import OpsWorld
    from test_trip_preparation import call

    from atlas_core.contracts import validate

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        status, synced = call(world, core, "POST", "/v1/sync", {"ops": []}, device=True)
        assert status == 200
        validate("SyncResult", synced, "1.1")
        ruling = synced["cache"]
        assert ruling["keep"] == ["calendar", "contacts", "inventory", "notes", "travel"]  # never Finance or Health
        assert (ruling["wipe"], ruling["reason"]) == (False, "")
        assert datetime.fromisoformat(ruling["expires_at"]) == world.clock().replace(microsecond=0) + timedelta(days=7)

        status, revoked = call(world, core, "POST", "/v1/devices/revoke", {"device_id": "phone-device-0001"})
        assert status == 200
        validate("RevokeResult", revoked, "1.1")
        assert revoked == {"revoked": True, "cache": {"keep": [], "wipe": True, "reason": "revoked", "expires_at": None}}

        status, refused = call(world, core, "POST", "/v1/sync", {"ops": []}, device=True)
        assert status == 403 and "cache" not in refused and "keep" not in refused  # a revoked device is refused and told nothing else
    finally:
        world.close()


def test_an_authorised_sync_renews_the_cache_ttl_so_expiry_is_enforced_by_the_device_while_offline(tmp_path):
    """UC-L16: each authorised sync reply gives a fresh seven-day expiry (the Core re-reads the device as active). A device that stays
    offline keeps the last expires_at it was given and must enforce it on its own clock (Swift DeviceCacheRuling.outcome); the Core cannot
    send an expiry purge for an active device that has not asked."""
    from test_operations_api import OpsWorld
    from test_trip_preparation import call

    from atlas_core.contracts import validate

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        status, first = call(world, core, "POST", "/v1/sync", {"ops": []}, device=True)
        assert status == 200 and first["cache"]["wipe"] is False
        first_expiry = datetime.fromisoformat(first["cache"]["expires_at"])
        world.clock.advance(6 * 24 * 3600)
        status, renewed = call(world, core, "POST", "/v1/sync", {"ops": []}, device=True)
        assert status == 200
        validate("SyncResult", renewed, "1.1")
        assert renewed["cache"]["wipe"] is False and renewed["cache"]["reason"] == ""
        assert datetime.fromisoformat(renewed["cache"]["expires_at"]) == first_expiry + timedelta(days=6)
    finally:
        world.close()
