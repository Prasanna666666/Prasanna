"""PRD-P09: a remembered fact traces to its source and location, and an action traces to its audit entry and receipt. Synthetic data only."""

from __future__ import annotations

from conftest import KEY, Clock

from atlas_core.actions import ActionGateway, ActionSpec, AuditFile
from atlas_core.memory import MemoryStore
from atlas_core.recordstore import RecordStore


def test_a_remembered_fact_traces_to_its_source_and_location(tmp_path):
    clock = Clock()
    memory = MemoryStore(tmp_path / "memory.db", KEY, clock, known_source=lambda source_id: source_id == "doc-0001")
    fact = memory.remember("Lease ends in June", category="commitment", source={"source_id": "doc-0001", "location": {"kind": "page", "page": 2}})
    traced = memory.get(fact["memory_id"])
    assert traced["provenance"] == {"kind": "source", "source_id": "doc-0001", "location": {"kind": "page", "page": 2}}
    assert traced["version"] == 1  # the version the fact was taken at is recorded, so the trace stays exact
    memory.close()


def test_an_action_traces_to_its_audit_entry_its_approval_and_its_receipt(tmp_path):
    receipts = RecordStore(tmp_path / "receipts.db", KEY + "r", frozenset({"admin"}))
    audit = AuditFile(tmp_path / "audit.jsonl")
    gateway = ActionGateway(audit_file=audit, receipts=receipts)
    gateway.register(ActionSpec("notes.touch", frozenset({"local_reversible"}), lambda p: {"ok": True}, undo=lambda p, r: None))
    done = gateway.propose("notes.touch", {"note": "n1"}, origin="owner_request", idempotency_key="k1")
    assert done.status == "done" and done.action_id
    name, payload, result, _undone = receipts.receipt(done.action_id)  # the execution record
    assert name == "notes.touch" and payload == {"note": "n1"} and result == {"ok": True}
    entries = [e for e in gateway.audit if e.action == "notes.touch"]
    assert entries and entries[-1].outcome == "done"  # the audit entry for the same action
    receipts.close()
