"""Audit (21 Dec 2026): an undo that is refused because the owner is no longer active, after its undo intent was recorded, must not leave the
receipt stuck as "undo outcome unknown". Nothing was sent, so the owner can undo it again. Synthetic data only."""

from __future__ import annotations

from conftest import KEY

from atlas_core.actions import ActionGateway, ActionSpec
from atlas_core.recordstore import RecordStore


def test_an_undo_refused_for_a_lost_owner_leaves_the_receipt_undoable(tmp_path):
    store = RecordStore(tmp_path / "receipts.db", KEY + "r", frozenset({"notes"}))
    compensated: list[bool] = []
    gateway = ActionGateway(receipts=store)
    gateway.register(
        ActionSpec(
            "ext.note",
            frozenset({"local_reversible"}),
            lambda _payload: {"id": "n1"},
            lambda _payload, _result: compensated.append(True),
            outside_store=True,
        )
    )
    done = gateway.propose("ext.note", {"text": "synthetic"}, origin="owner_request", idempotency_key="audit-undo-1")
    assert done.status == "done" and done.action_id

    # 1st check (undo entry) and 2nd check (before recording the intent) pass; the 3rd, after the intent is recorded, fails.
    answers = iter([True, True, False])
    refused = gateway.undo(done.action_id, owner_active=lambda: next(answers))
    assert refused.status == "refused" and refused.code == "approval_state_changed"
    assert compensated == []
    assert store.undo_pending(done.action_id) is False  # the intent was cleared: nothing was sent

    again = gateway.undo(done.action_id, owner_active=lambda: True)
    assert again.status == "done" and again.code == "undone"
    assert compensated == [True]
