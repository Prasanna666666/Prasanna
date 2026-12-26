"""Portable restart tests for the encrypted action-intent durability boundary."""

from __future__ import annotations

import hashlib

import pytest
from conftest import KEY
from test_operations_api import OpsWorld
from test_trip_preparation import call

from atlas_core.actions import IdempotencyFile, Outcome
from atlas_core.recordstore import RecordStore


@pytest.mark.parametrize("damage", ["missing", "valid_prefix", "replacement", "unowned_path"])
def test_signed_restart_never_repeats_a_fake_send_if_its_intents_disappear(tmp_path, damage):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        path = "/v1/actions"
        invitation = {"to": "synthetic-person@example.invalid", "event": "sample"}
        body = {"action": "calendar.send_invitation", "payload": invitation, "idempotency_key": "owner-exact-invite"}
        status, preview = call(world, core, "POST", path, body)
        assert status == 200 and preview["status"] == "needs_approval"
        assert call(world, core, "POST", "/v1/actions/approve", {"approval_id": preview["approval_id"]})[0] == 200
        status, sent = call(world, core, "POST", path, body | {"approval_id": preview["approval_id"]})
        assert status == 200 and sent["status"] == "done" and world.sent == [invitation]
        log = core.config.data_dir / "actions-idempotency.jsonl"
        sealed = log.read_bytes()
        assert core.edits.action_intent_anchor() == (len(sealed), hashlib.sha256(sealed).hexdigest())
        assert core.close()

        if damage == "missing":
            log.unlink()
        elif damage == "valid_prefix":
            log.write_bytes(sealed.splitlines(keepends=True)[0])
        elif damage == "replacement":
            log.write_bytes(sealed.replace(b"owner-exact-invite", b"owner-other-invit"))
        else:
            alternate = log.with_name("untrusted-shadow")
            alternate.write_bytes(sealed)
            log.unlink()
            log.symlink_to(alternate)

        refused = world.build()
        assert refused.action_gateway is None and refused.close()
        if log.is_symlink():
            log.unlink()
            assert alternate.read_bytes() == sealed
        assert world.sent == [invitation]
        assert hashlib.sha256(sealed).hexdigest() != hashlib.sha256(log.read_bytes() if log.exists() else b"").hexdigest()
        log.write_bytes(sealed)
        recovered = world.build()
        status, replay = call(world, recovered, "POST", path, body)
        assert status == 200 and (replay["status"], replay["action_id"]) == ("done", sent["action_id"])
        assert world.sent == [invitation]
    finally:
        world.close()


def test_unanchored_tail_cannot_clear_a_durable_unknown_intent(tmp_path):
    journal_path = tmp_path / "intents.jsonl"
    record_path = tmp_path / "records.db"
    store = RecordStore(record_path, KEY, frozenset({"calendar"}))
    digest = "a" * 64
    action, key = "calendar.send_invitation", "exact-test-key"
    unknown = Outcome("failed", "outcome_unknown")
    journal = IdempotencyFile(journal_path, read_anchor=store.action_intent_anchor, save_anchor=store.set_action_intent_anchor)
    assert journal.load() == {}
    journal.append(action, key, digest, unknown)
    durable = journal_path.read_bytes()

    def no_commit(*_args):
        raise OSError("synthetic encrypted anchor write failed")

    fragile = IdempotencyFile(journal_path, read_anchor=store.action_intent_anchor, save_anchor=no_commit)
    with pytest.raises(OSError, match="anchor write failed"):
        fragile.append(action, key, digest, Outcome("forgotten"))
    assert journal_path.read_bytes().startswith(durable) and journal_path.read_bytes() != durable
    store.close()
    store = RecordStore(record_path, KEY, frozenset({"calendar"}))
    try:
        healed = IdempotencyFile(journal_path, read_anchor=store.action_intent_anchor, save_anchor=store.set_action_intent_anchor)
        assert healed.load()[(action, key)][1] == unknown
        healed.append(action, "unrelated-key", digest, unknown)
        assert healed.load()[(action, key)][1] == unknown
        assert b'"status": "forgotten"' not in journal_path.read_bytes()
    finally:
        store.close()


def test_backup_refuses_a_journal_from_a_different_action_snapshot(tmp_path):
    from atlas_core import backup

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        log = core.config.data_dir / "actions-idempotency.jsonl"
        request = {
            "action": "notes.create",
            "payload": {"id": "safe-note", "date": "2026-10-12", "title": "Synthetic local note", "fields": {"text": "Nothing is sent."}},
            "idempotency_key": "safe-local-note",
        }
        assert call(world, core, "POST", "/v1/actions", request)[1]["status"] == "done"
        original = log.read_bytes()
        dest = tmp_path / "archives"
        phrase = "synthetic recovery phrase for tests"
        keys = {"tasks.db": KEY + "t", "edits.db": KEY + "e", "designation.db": KEY + "d"}
        good = backup.create_backup(core.config.data_dir, dest, db_keys=keys, keys={}, passphrase=phrase)
        assert backup.verify_backup(good, phrase).ok
        bad_dest = tmp_path / "inconsistent"
        log.write_bytes(original + original.splitlines(keepends=True)[0])
        with pytest.raises(backup.BackupError, match="verification_failed"):
            backup.create_backup(core.config.data_dir, bad_dest, db_keys=keys, keys={}, passphrase=phrase)
        assert list(bad_dest.iterdir()) == [] and backup.verify_backup(good, phrase).ok
        assert log.read_bytes() != original  # failed publication did not modify the live file
    finally:
        world.close()


def test_a_failed_live_audit_write_blocks_other_effects_until_an_exact_restart(tmp_path, monkeypatch):
    from atlas_core.actions import AuditFile

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        path = "/v1/actions"
        invitation = {"to": "synthetic-person@example.invalid", "event": "sample"}
        request = {"action": "calendar.send_invitation", "payload": invitation, "idempotency_key": "owner-exact-live"}
        _, preview = call(world, core, "POST", path, request)
        assert call(world, core, "POST", "/v1/actions/approve", {"approval_id": preview["approval_id"]})[0] == 200
        exact = request | {"approval_id": preview["approval_id"]}

        def write_failed(*_):
            raise OSError("synthetic failing audit sink")

        with monkeypatch.context() as local:
            local.setattr(AuditFile, "append", write_failed)
            assert call(world, core, "POST", path, exact)[0] == 500
        assert world.sent == [invitation]
        other = request | {"idempotency_key": "new-different-operation"}
        _, refused = call(world, core, "POST", path, other)
        assert refused["status"] == "failed" and refused["code"] == "action_state_unavailable"
        assert world.sent == [invitation]
        assert core.close()
        core = world.build()
        status, replay = call(world, core, "POST", path, exact)
        assert status == 200 and replay["status"] == "done" and world.sent == [invitation]
    finally:
        world.close()


def test_a_truncated_approval_journal_cannot_restore_a_used_approval_for_a_different_key(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        path = "/v1/actions"
        invitation = {"to": "synthetic-person@example.invalid", "event": "sample"}
        request = {"action": "calendar.send_invitation", "payload": invitation, "idempotency_key": "owner-exact-approval"}
        _, preview = call(world, core, "POST", path, request)
        assert call(world, core, "POST", "/v1/actions/approve", {"approval_id": preview["approval_id"]})[0] == 200
        log = core.config.data_dir / "actions-approvals.jsonl"
        until_approved = log.read_bytes()
        signed_request = request | {"approval_id": preview["approval_id"]}
        assert call(world, core, "POST", path, signed_request)[1]["status"] == "done"
        consumed = log.read_bytes()
        assert consumed.startswith(until_approved) and consumed != until_approved
        assert core.close()
        log.write_bytes(until_approved)  # a syntactically valid, older approval state
        refuser = world.build()
        assert refuser.action_gateway is None and refuser.close()
        assert world.sent == [invitation]
        log.write_bytes(consumed)
        current = world.build()
        distinct_request = signed_request | {"idempotency_key": "second-key-same-approval"}
        assert call(world, current, "POST", path, distinct_request)[1]["status"] == "needs_approval"
        assert world.sent == [invitation]
    finally:
        world.close()


def test_old_audit_prefix_cannot_be_published_as_a_coherent_backup(tmp_path):
    from atlas_core import backup

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        audit = core.config.data_dir / "actions-audit.jsonl"
        request = {
            "action": "notes.create",
            "payload": {"id": "safe-note", "date": "2026-10-12", "title": "Synthetic local note", "fields": {"text": "Nothing is sent."}},
            "idempotency_key": "safe-local-note",
        }
        assert call(world, core, "POST", "/v1/actions", request)[1]["status"] == "done"
        first = audit.read_bytes()
        assert (
            call(
                world,
                core,
                "POST",
                "/v1/actions",
                request
                | {
                    "idempotency_key": "another-local-note",
                    "payload": request["payload"] | {"id": "another-note"},
                },
            )[1]["status"]
            == "done"
        )
        audit.write_bytes(first)
        keys = {"tasks.db": KEY + "t", "edits.db": KEY + "e", "designation.db": KEY + "d"}
        dest = tmp_path / "archives"
        with pytest.raises(backup.BackupError, match="verification_failed"):
            backup.create_backup(core.config.data_dir, dest, db_keys=keys, keys={}, passphrase="synthetic recovery phrase")
        assert list(dest.iterdir()) == [] and audit.read_bytes() == first
    finally:
        world.close()


def test_receipt_pages_reach_the_oldest_entries_and_exact_undo_does_not_depend_on_the_front_page(tmp_path, monkeypatch):
    from atlas_core import actions

    monkeypatch.setattr(actions, "RECEIPT_PAGE_SIZE", 2)
    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        submitted = []
        for i in range(5):
            item = {"id": f"note-{i}", "date": "2026-10-12", "title": f"Private note {i}", "fields": {"text": "PRIVATE BODY"}}
            status, made = call(
                world,
                core,
                "POST",
                "/v1/actions",
                {
                    "action": "notes.create",
                    "payload": item,
                    "idempotency_key": f"receipt-fixture-{i}",
                },
            )
            assert status == 200 and made["status"] == "done"
            submitted.append(made["action_id"])
        path = "/v1/actions/receipts/page"
        assert call(world, core, "GET", path, device=True)[0] == 403
        assert call(world, core, "GET", path + "?cursor=bogus")[0] == 400
        assert call(world, core, "GET", path + "?action_id=bogus")[0] == 400
        status, first = call(world, core, "GET", path)
        assert status == 200 and first["total"] == 5 and first["offset"] == 0 and first["previous"] is None
        assert [row["action_id"] for row in first["receipts"]] == [submitted[4], submitted[3]]
        _, second = call(world, core, "GET", path + "?cursor=" + first["next"])
        _, last = call(world, core, "GET", path + "?cursor=" + second["next"])
        assert [row["action_id"] for row in last["receipts"]] == [submitted[0]] and last["next"] is None
        assert call(world, core, "GET", path + "?cursor=" + last["previous"])[1] == second
        lookup = path + "?action_id=" + submitted[0]
        latest = call(world, core, "GET", lookup)[1]
        assert latest["total"] == 1 and latest["receipts"][0]["undo"] == "available"
        assert "PRIVATE" not in repr(first) + repr(second) + repr(last)
        assert call(world, core, "POST", "/v1/actions/undo", {"action_id": submitted[0]})[1]["status"] == "done"
        assert call(world, core, "GET", lookup)[1]["receipts"][0]["undo"] == "undone"
        assert call(world, core, "GET", path + "?cursor=" + first["next"])[0] == 409
        fresh = call(world, core, "GET", path)[1]
        assert core.close()
        core = world.build()
        assert call(world, core, "GET", path + "?cursor=" + fresh["next"])[0] == 409
        assert call(world, core, "GET", lookup)[1]["receipts"][0]["undo"] == "undone"
    finally:
        world.close()
