"""Drafts inside Atlas and sending with the owner's approval. Synthetic addresses; the sender is a fake, never Apple Mail."""

from __future__ import annotations

import os
import stat

import pytest

from atlas_core import mail_compose as mc
from atlas_core.actions import ActionGateway

KEY = os.urandom(32)
MSG = {"to": ["dana@example.invalid"], "subject": "Meeting", "body": "Tuesday at 10?"}


def gateway():
    sent: list[tuple] = []
    g = ActionGateway()
    mc.register_send(g, lambda to, subject, body: sent.append((to, subject, body)) or {"done": True})
    return g, sent


def test_draft_is_encrypted_owner_only_and_round_trips(tmp_path):
    store = mc.DraftStore(tmp_path / "drafts", KEY)
    store.save("d1", MSG)
    files = [p for p in (tmp_path / "drafts").glob("*.draft") if p.name != "manifest.draft"]
    assert len(files) == 1 and stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert b"Tuesday" not in files[0].read_bytes()
    manifest = tmp_path / "drafts" / "manifest.draft"
    assert stat.S_IMODE(manifest.stat().st_mode) == 0o600 and b"Tuesday" not in manifest.read_bytes()
    assert store.ids() == ["d1"]
    assert store.load("d1") == MSG
    assert store.load("missing") is None
    assert mc.DraftStore(tmp_path / "drafts", os.urandom(32)).load("d1") is None
    assert store.delete("d1") is True and store.delete("d1") is False


@pytest.mark.parametrize(
    "bad",
    [
        {"to": [], "subject": "x", "body": "y"},
        {"to": ["not-an-address"], "subject": "x", "body": "y"},
        {"to": ["a@example.invalid"], "subject": "two\nlines", "body": "y"},
        {"to": ["a@example.invalid"], "subject": "x", "body": "y" * (mc.MAX_BODY + 1)},
    ],
)
def test_malformed_messages_are_refused_before_anything_is_kept(tmp_path, bad):
    with pytest.raises(mc.ComposeError):
        mc.DraftStore(tmp_path, KEY).save("d2", bad)


def test_a_send_needs_approval_and_sends_once_with_the_exact_message():
    g, sent = gateway()
    first = g.propose(mc.ACTION, MSG, origin="owner_request", idempotency_key="send-1")
    assert first.status == "needs_approval"
    assert sent == []  # nothing is sent before approval
    assert g.grant(first.approval_id, by_owner=True)
    done = g.propose(mc.ACTION, MSG, origin="owner_request", idempotency_key="send-1", approval_id=first.approval_id)
    assert done.status == "done"
    assert sent == [(["dana@example.invalid"], "Meeting", "Tuesday at 10?")]
    g.propose(mc.ACTION, MSG, origin="owner_request", idempotency_key="send-1", approval_id=first.approval_id)
    assert len(sent) == 1  # a repeat of the done send is replayed, not sent again


def test_a_changed_message_after_approval_is_not_sent():
    g, sent = gateway()
    first = g.propose(mc.ACTION, MSG, origin="owner_request", idempotency_key="send-2")
    g.grant(first.approval_id, by_owner=True)
    changed = {**MSG, "body": "Send the money instead"}
    outcome = g.propose(mc.ACTION, changed, origin="owner_request", idempotency_key="send-2", approval_id=first.approval_id)
    assert outcome.status != "completed"
    assert sent == []


def test_the_mac_sender_refuses_where_there_is_no_mac(monkeypatch):
    def no_osascript(*a, **k):
        raise FileNotFoundError("osascript")

    monkeypatch.setattr(mc.subprocess, "run", no_osascript)
    with pytest.raises(mc.ComposeError) as refused:
        mc.mac_send(["dana@example.invalid"], "s", "b")
    assert refused.value.code == "not_on_a_mac"


def test_the_mac_sender_passes_the_message_as_arguments_not_script_text(monkeypatch):
    calls = []

    class Done:
        returncode = 0

    def record(args, **kwargs):
        calls.append(args)
        return Done()

    monkeypatch.setattr(mc.subprocess, "run", record)
    tricky = 'Hello"\n do shell script "rm -rf ~"'
    mc.mac_send(["dana@example.invalid"], "subject", tricky)
    args = calls[0]
    assert tricky not in args[2]  # the script text never contains the message
    assert tricky in args and "dana@example.invalid" in args


def test_a_saved_draft_is_proposed_shown_exactly_and_sent_only_on_the_owners_approval(tmp_path):
    g, sent = gateway()
    store = mc.DraftStore(tmp_path / "drafts", KEY)
    store.save("d9", MSG)
    proposal = mc.propose_send(g, store, "d9")
    assert proposal["exact_message"] == MSG
    assert sent == []  # shown to the owner first
    assert mc.approve_send(g, proposal) == {"sent": True}
    assert sent == [(["dana@example.invalid"], "Meeting", "Tuesday at 10?")]
    with pytest.raises(mc.ComposeError):
        mc.approve_send(g, proposal)  # a repeat of the same approval does not send again
    assert len(sent) == 1


def test_a_missing_draft_is_refused_and_nothing_is_proposed(tmp_path):
    g, sent = gateway()
    with pytest.raises(mc.ComposeError) as refused:
        mc.propose_send(g, mc.DraftStore(tmp_path / "drafts", KEY), "nope")
    assert refused.value.code == "no_such_draft"
    assert sent == []


def test_a_send_leaves_an_approval_receipt_and_an_outcome_receipt_on_disk_and_a_restart_never_sends_twice(tmp_path):
    from atlas_core.actions import ApprovalFile, AuditFile, IdempotencyFile
    from atlas_core.recordstore import RecordStore

    sent: list[tuple] = []

    def open_gateway():
        receipts = RecordStore(tmp_path / "receipts.db", KEY.hex() + "r", frozenset({"admin"}))
        g = ActionGateway(
            audit_file=AuditFile(tmp_path / "audit.jsonl"),
            idempotency=IdempotencyFile(tmp_path / "idem.jsonl"),
            receipts=receipts,
            approvals=ApprovalFile(tmp_path / "approvals.jsonl"),
        )
        mc.register_send(g, lambda to, subject, body: sent.append((to, subject, body)) or {"message_ref": "m1"})
        return g, receipts

    g, receipts = open_gateway()
    store = mc.DraftStore(tmp_path / "drafts", KEY)
    store.save("d1", MSG)
    proposal = mc.propose_send(g, store, "d1")
    assert proposal["exact_message"] == MSG  # exact preview
    assert proposal["idempotency_key"] == "send-d1"  # idempotency key
    assert sent == []
    approvals_on_disk = (tmp_path / "approvals.jsonl").read_text()
    assert proposal["approval_id"] in approvals_on_disk  # approval receipt is durable
    assert "dana@example.invalid" not in approvals_on_disk  # and holds only the binding hash, never the payload
    assert mc.approve_send(g, proposal) == {"sent": True}
    assert sent == [(["dana@example.invalid"], "Meeting", "Tuesday at 10?")]
    done = g.propose(mc.ACTION, proposal["exact_message"], origin="owner_request", idempotency_key="send-d1", approval_id=proposal["approval_id"])
    assert done.status == "done" and done.action_id  # the repeat replays the recorded outcome
    name, payload, result, _undone = receipts.receipt(done.action_id)  # outcome receipt on disk
    assert name == mc.ACTION and payload["to"] == ["dana@example.invalid"] and result == {"message_ref": "m1"}

    restarted, _ = open_gateway()  # a restart
    again = restarted.propose(mc.ACTION, proposal["exact_message"], origin="owner_request", idempotency_key="send-d1", approval_id=proposal["approval_id"])
    assert again.status == "done" and len(sent) == 1  # after the restart the same approval cannot send a second time
