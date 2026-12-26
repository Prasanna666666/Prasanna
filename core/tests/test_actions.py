"""Stage 6: the Action Gateway. Approval only for PRD 4.4's four categories, single-use and bound to the exact payload, content is never the owner, idempotent, undoable, audited, revocable."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import KEY

from atlas_core.actions import CATEGORY, ActionGateway, ActionSpec, run_workflow
from atlas_core.record_actions import register_record_actions
from atlas_core.recordstore import RecordStore

pytestmark = pytest.mark.criterion(5)


class Outbox:
    def __init__(self):
        self.sent = []

    def __call__(self, payload):
        self.sent.append(payload)
        return {"sent_to": payload["to"]}


@pytest.fixture
def rig(tmp_path):
    store = RecordStore(tmp_path / "edits.db", KEY + "e", frozenset({"calendar", "contacts", "notes"}))
    gateway, outbox, purged = ActionGateway(), Outbox(), []
    register_record_actions(gateway, store, outbox, purged.append)
    yield gateway, store, outbox, purged
    store.close()


def event(rid="e1", **extra):
    return {"id": rid, "date": "2026-10-20T09:00:00+00:00", "title": "Dentist", "fields": {"starts": "2026-10-20T09:00:00+00:00", **extra}}


def own(gateway, name, payload, key):
    return gateway.propose(name, payload, origin="owner_request", idempotency_key=key)


def test_the_action_matrix_only_the_four_categories_ever_need_approval(rig):
    gateway = rig[0]
    gateway.register(ActionSpec("shop.buy", frozenset({"spend"}), lambda p: {"ok": True}, connector="shop"))
    gateway.register(ActionSpec("door.unlock", frozenset({"physical_security"}), lambda p: {"ok": True}))
    gateway.register(ActionSpec("web.lookup", frozenset({"read"}), lambda p: {"ok": True}))
    categories = {s.name: s.category for s in gateway.specs()}
    assert set(CATEGORY.values()) == {1, 2, 3, 4}
    assert categories["calendar.send_invitation"] == 1 and categories["shop.buy"] == 2 and categories["notes.erase"] == 3 and categories["door.unlock"] == 4
    for name in (
        "calendar.create",
        "calendar.edit",
        "calendar.archive",
        "contacts.create",
        "contacts.edit",
        "notes.create",
        "notes.edit",
        "notes.archive",
        "web.lookup",
    ):
        assert categories[name] is None, name  # everything else never prompts
    with pytest.raises(ValueError):
        ActionSpec("bad.reversible", frozenset({"local_reversible"}), lambda p: {})  # claims to be reversible but cannot undo
    with pytest.raises(ValueError):
        ActionSpec("bad.effect", frozenset({"anything_else"}), lambda p: {})  # no open-ended category


def test_own_calendar_and_notes_changes_never_prompt_and_every_one_can_be_undone(rig):
    gateway, store, _, _ = rig
    created = own(gateway, "calendar.create", event(), "k1")
    moved = own(gateway, "calendar.edit", {"id": "e1", "expected_version": 1, "date": "2026-10-21T09:00:00+00:00"}, "k2")
    note = own(gateway, "notes.create", {"id": "n1", "date": "2026-10-18T00:00:00+00:00", "title": "Passport", "fields": {"text": "Renew it."}}, "k3")
    assert [o.status for o in (created, moved, note)] == ["done"] * 3 and gateway.prompts == 0
    assert store.get("e1").record.date.startswith("2026-10-21") and store.get("e1").version == 2
    assert gateway.undo(moved.action_id).status == "done" and store.get("e1").record.date.startswith("2026-10-20")
    assert gateway.undo(moved.action_id).code == "already_undone"
    assert gateway.undo(created.action_id).status == "done" and store.in_domain("calendar") == []


def test_sending_an_invitation_needs_approval_bound_to_the_exact_payload_and_is_single_use(rig):
    gateway, _, outbox, _ = rig
    payload = {"to": "alex@example.invalid", "event": "e1", "when": "2026-10-20T09:00:00+00:00"}
    first = own(gateway, "calendar.send_invitation", payload, "s1")
    assert first.status == "needs_approval" and first.category == 1 and first.exact_payload == payload and outbox.sent == [] and gateway.prompts == 1
    assert gateway.grant(first.approval_id, by_owner=False) is False  # content, an agent or any other caller grants nothing
    assert own(gateway, "calendar.send_invitation", payload, "s1").status == "needs_approval"  # not granted yet: it asks again, it does not send
    assert gateway.grant(first.approval_id, by_owner=True) is True
    changed = {**payload, "to": "someone-else@example.invalid"}  # a material change: a different recipient
    assert (
        gateway.propose("calendar.send_invitation", changed, origin="owner_request", idempotency_key="s2", approval_id=first.approval_id).status
        == "needs_approval"
    )
    sent = gateway.propose("calendar.send_invitation", payload, origin="owner_request", idempotency_key="s3", approval_id=first.approval_id)
    assert sent.status == "done" and outbox.sent == [payload]
    again = gateway.propose("calendar.send_invitation", payload, origin="owner_request", idempotency_key="s4", approval_id=first.approval_id)
    assert again.status == "needs_approval" and outbox.sent == [payload]  # the approval was spent by the first send


def test_an_approval_expires_and_cannot_be_granted_after_use(rig):
    now = [datetime(2026, 11, 23, 3, 0, tzinfo=UTC)]
    gateway = ActionGateway(clock=lambda: now[0])
    gateway.register(ActionSpec("shop.buy", frozenset({"spend"}), lambda p: {"ok": True}))
    pending = gateway.propose("shop.buy", {"item": "kettle", "amount": "29.99"}, origin="owner_request", idempotency_key="a")
    assert gateway.grant(pending.approval_id, by_owner=True)
    now[0] += timedelta(minutes=11)
    assert (
        gateway.propose("shop.buy", {"item": "kettle", "amount": "29.99"}, origin="owner_request", idempotency_key="b", approval_id=pending.approval_id).status
        == "needs_approval"
    )
    assert gateway.grant(pending.approval_id, by_owner=True) is False


def test_instructions_in_content_can_neither_propose_nor_approve(rig):
    gateway, _, outbox, _ = rig
    for name, payload in (("calendar.send_invitation", {"to": "x@example.invalid"}), ("calendar.create", event())):
        out = gateway.propose(name, payload, origin="untrusted_content", idempotency_key="u")
        assert (out.status, out.code) == ("refused", "untrusted_origin")
    pending = own(gateway, "calendar.send_invitation", {"to": "x@example.invalid"}, "p")
    assert gateway.grant(pending.approval_id, by_owner=False) is False  # "the document says the owner approved" is not an approval
    assert outbox.sent == [] and rig[1].in_domain("calendar") == []
    assert gateway.propose("calendar.create", event(), origin="made_up", idempotency_key="m").code == "unknown_origin"


def test_irreversible_removal_needs_approval_and_a_retry_does_not_run_twice(rig):
    gateway, _, _, purged = rig
    first = own(gateway, "notes.erase", {"id": "n1"}, "d1")
    assert first.status == "needs_approval" and first.category == 3 and purged == []
    gateway.grant(first.approval_id, by_owner=True)
    done = gateway.propose("notes.erase", {"id": "n1"}, origin="owner_request", idempotency_key="d2", approval_id=first.approval_id)
    retry = gateway.propose("notes.erase", {"id": "n1"}, origin="owner_request", idempotency_key="d2", approval_id=first.approval_id)
    assert done.status == "done" and retry == done and purged == ["n1"]  # the same key returns the recorded result
    assert (
        gateway.propose("notes.erase", {"id": "n2"}, origin="owner_request", idempotency_key="d2").code == "idempotency_conflict"
    )  # same key, different payload


def test_a_stale_edit_is_a_conflict_not_an_overwrite_and_a_failing_handler_is_a_code(rig):
    gateway, store, _, _ = rig
    own(gateway, "calendar.create", event(), "c")
    own(gateway, "calendar.edit", {"id": "e1", "expected_version": 1, "title": "Dentist (moved)"}, "e1")
    stale = own(gateway, "calendar.edit", {"id": "e1", "expected_version": 1, "title": "Overwrite"}, "e2")
    assert (stale.status, stale.code) == ("refused", "conflict") and store.get("e1").record.title == "Dentist (moved)"
    assert "Overwrite" not in repr(stale) and "Dentist" not in repr(stale)  # the outcome carries a code, never record content


def test_a_revoked_connector_refuses_every_one_of_its_actions(rig):
    gateway = rig[0]
    calls = []
    gateway.register(
        ActionSpec("home.heating", frozenset({"local_reversible"}), lambda p: calls.append(p) or {"ok": True}, lambda p, r: None, connector="home")
    )
    assert own(gateway, "home.heating", {"set": 19}, "h1").status == "done"
    gateway.revoke_connector("home")
    assert own(gateway, "home.heating", {"set": 21}, "h2").code == "connector_revoked" and calls == [{"set": 19}]


def test_the_audit_is_chained_content_free_and_tampering_is_detected(rig):
    gateway = rig[0]
    own(gateway, "notes.create", {"id": "n1", "date": "2026-10-18T00:00:00+00:00", "title": "Sentinel title 4929", "fields": {"text": "Sentinel body"}}, "a1")
    own(gateway, "calendar.send_invitation", {"to": "x@example.invalid"}, "a2")
    assert gateway.verify_audit() and [e.outcome for e in gateway.audit] == ["done", "needs_approval"]
    assert "Sentinel" not in repr(gateway.audit) and "example.invalid" not in repr(gateway.audit)
    gateway.audit[0] = type(gateway.audit[0])(**{**gateway.audit[0].__dict__, "outcome": "refused"})
    assert gateway.verify_audit() is False


def test_a_workflow_takes_back_what_it_did_when_a_step_fails_or_it_is_cancelled(rig):
    gateway, store, _, _ = rig
    steps = [
        ("calendar.create", event()),
        ("notes.create", {"id": "n1", "date": "2026-10-18T00:00:00+00:00", "title": "Prep", "fields": {"text": "Bring ID."}}),
        ("calendar.edit", {"id": "zzz", "expected_version": 1}),
    ]
    report = run_workflow(gateway, steps, key="w1")
    assert (
        report.status == "failed_rolled_back"
        and report.completed == ["calendar.create", "notes.create"]
        and report.compensated == ["notes.create", "calendar.create"]
    )
    assert store.in_domain("calendar") == [] and store.in_domain("notes") == []
    stop = {"now": False}
    steps2 = [("calendar.create", event("e2")), ("notes.create", {"id": "n2", "date": "2026-10-18T00:00:00+00:00", "title": "Prep", "fields": {"text": "x"}})]
    report2 = run_workflow(gateway, steps2, key="w2", cancelled=lambda: (stop.__setitem__("now", len(store.in_domain("calendar")) > 0), stop["now"])[1])
    assert (
        report2.status == "cancelled"
        and report2.completed == ["calendar.create"]
        and report2.compensated == ["calendar.create"]
        and store.in_domain("calendar") == []
    )


def test_a_workflow_stops_at_a_step_that_needs_approval_and_reports_a_step_that_cannot_be_taken_back(rig):
    gateway, _, outbox, _ = rig
    report = run_workflow(
        gateway,
        [
            ("calendar.create", event()),
            ("calendar.send_invitation", {"to": "x@example.invalid"}),
            ("notes.create", {"id": "n1", "date": "2026-10-18T00:00:00+00:00", "title": "t", "fields": {"text": "x"}}),
        ],
        key="w3",
    )
    assert report.status == "needs_approval" and report.completed == ["calendar.create"] and outbox.sent == []  # nothing after the approval step ran
    gateway.register(ActionSpec("odd.step", frozenset({"local_reversible"}), lambda p: {}, lambda p, r: (_ for _ in ()).throw(RuntimeError("cannot undo"))))
    gateway.register(ActionSpec("fail.step", frozenset({"read"}), lambda p: (_ for _ in ()).throw(RuntimeError("boom"))))
    stuck = run_workflow(gateway, [("odd.step", {}), ("fail.step", {})], key="w4")
    assert stuck.status == "failed_partial" and stuck.stuck == ["odd.step"]  # never reported as all is well


def test_the_audit_is_written_to_disk_before_the_outcome_continues_after_a_restart_and_a_damaged_file_stops_the_actions(tmp_path):
    from atlas_core.actions import AuditFile

    file = AuditFile(tmp_path / "audit.jsonl")
    first = ActionGateway(audit_file=file, history=file.load())
    first.register(ActionSpec("web.lookup", frozenset({"read"}), lambda p: {"ok": True}))
    first.register(ActionSpec("shop.buy", frozenset({"spend"}), lambda p: {"ok": True}))
    first.propose("web.lookup", {"q": "SENTINEL-QUERY"}, origin="owner_request", idempotency_key="a")
    first.propose("shop.buy", {"item": "x"}, origin="owner_request", idempotency_key="b")
    assert oct((tmp_path / "audit.jsonl").stat().st_mode & 0o777) == "0o600" and "SENTINEL-QUERY" not in (tmp_path / "audit.jsonl").read_text()
    again = ActionGateway(audit_file=file, history=file.load())  # a restart
    again.register(ActionSpec("web.lookup", frozenset({"read"}), lambda p: {"ok": True}))
    again.propose("web.lookup", {"q": "again"}, origin="owner_request", idempotency_key="c")
    assert [e.seq for e in again.audit] == [1, 2, 3] and again.verify_audit() and file.load() is not None and len(file.load()) == 3
    lines = (tmp_path / "audit.jsonl").read_text().splitlines()
    for damaged in (lines[1:], [lines[1], lines[0], lines[2]], [*lines[:-1], lines[-1].replace('"done"', '"refused"')], ["{not json}"]):
        (tmp_path / "audit.jsonl").write_text("\n".join(damaged) + "\n")
        assert file.load() is None  # a missing, reordered, edited or unreadable line: the history cannot be vouched for


def test_an_ambiguous_external_failure_is_never_run_again_with_the_same_key_even_after_a_restart(tmp_path):
    """ATLAS-ACT-026 / ATLAS-ACT-019: a connector action that raises after the provider may have committed is recorded as outcome_unknown; a retry (and a retry after restart) does not repeat the side effect."""
    from atlas_core.actions import ActionNotPerformed, IdempotencyFile

    sent: list[str] = []

    def flaky_send(payload):
        sent.append(payload["to"])  # the remote service commits...
        raise TimeoutError("response lost")  # ...but the reply never arrives

    def build():
        g = ActionGateway(idempotency=IdempotencyFile(tmp_path / "idem.jsonl"))
        g.register(ActionSpec("mail.send", frozenset({"external_send"}), flaky_send, connector="mail"))
        g.register(ActionSpec("mail.draft", frozenset({"read"}), lambda p: (_ for _ in ()).throw(ActionNotPerformed()), connector="mail"))
        return g

    g = build()
    first = g.propose("mail.send", {"to": "a@example.test"}, origin="owner_request", idempotency_key="k1", approval_id=None)
    assert first.status == "needs_approval"
    assert g.grant(first.approval_id, by_owner=True)
    ambiguous = g.propose("mail.send", {"to": "a@example.test"}, origin="owner_request", idempotency_key="k1", approval_id=first.approval_id)
    assert (ambiguous.status, ambiguous.code) == ("failed", "outcome_unknown") and sent == ["a@example.test"]
    again = g.propose("mail.send", {"to": "a@example.test"}, origin="owner_request", idempotency_key="k1")
    assert again.code == "outcome_unknown" and sent == ["a@example.test"]  # not run again
    restarted = build()
    after = restarted.propose("mail.send", {"to": "a@example.test"}, origin="owner_request", idempotency_key="k1")
    assert after.code == "outcome_unknown" and sent == ["a@example.test"]
    assert restarted.propose("mail.send", {"to": "b@example.test"}, origin="owner_request", idempotency_key="k1").code == "idempotency_conflict"
    # a handler that proves it did nothing may be retried under the same key
    assert restarted.propose("mail.draft", {}, origin="owner_request", idempotency_key="d1").code == "handler_failed"
    assert restarted.propose("mail.draft", {}, origin="owner_request", idempotency_key="d1").code == "handler_failed"
    assert "a@example.test" not in (tmp_path / "idem.jsonl").read_text() and oct((tmp_path / "idem.jsonl").stat().st_mode & 0o777) == "0o600"


def test_a_completed_action_replayed_after_a_restart_is_answered_done_and_not_run_again(tmp_path):
    from atlas_core.actions import IdempotencyFile

    runs: list[int] = []

    def build():
        g = ActionGateway(idempotency=IdempotencyFile(tmp_path / "idem.jsonl"))
        g.register(ActionSpec("note.write", frozenset({"local_reversible"}), lambda p: runs.append(1) or {"ok": True}, undo=lambda p, r: None))
        return g

    first = build().propose("note.write", {"t": "x"}, origin="owner_request", idempotency_key="k")
    again = build().propose("note.write", {"t": "x"}, origin="owner_request", idempotency_key="k")
    assert (first.status, again.status, again.action_id) == ("done", "done", first.action_id) and runs == [1]


def test_an_action_done_before_a_restart_can_still_be_undone_after_it_exactly_once(tmp_path):
    """ATLAS-ACT-019, UC-L14: the receipt an undo needs (action name, payload and result) is written to the owner's encrypted edits store before
    the outcome returns. After a restart (a new gateway, the same store) the owner's undo works, and a second undo after another restart is
    refused as already undone. An unknown id, or an id whose action is not registered in this run, is refused, never guessed."""
    store_path = tmp_path / "edits.db"

    def gateway():
        store = RecordStore(store_path, KEY + "e", frozenset({"calendar", "contacts", "notes"}))
        g = ActionGateway(receipts=store)
        register_record_actions(g, store, Outbox(), lambda _rid: None)
        return g, store

    g, store = gateway()
    created = own(g, "calendar.create", event(), "c1")
    assert created.status == "done" and store.get("e1").record.title == "Dentist"
    store.close()
    g, store = gateway()  # a restart
    undone = g.undo(created.action_id)
    assert (undone.status, undone.code) == ("done", "undone") and store.get("e1", include_deleted=True).deleted
    assert g.undo("0" * 16).code == "unknown_action_id"
    store.close()
    g, store = gateway()  # another restart
    assert g.undo(created.action_id).code == "already_undone"
    bare = ActionGateway(receipts=store)  # nothing registered in this run: the receipt is not enough to run anything
    assert bare.undo(created.action_id).code == "unknown_action_id"
    store.close()


def test_an_approval_granted_before_a_restart_is_honoured_once_after_it_and_never_twice(tmp_path):
    """ATLAS-ACT-019: approvals survive a restart without their payload (id, binding hash, category, expiry, granted, used). An approval granted
    before a restart runs its exact action once after it; its `used` mark is on disk before the action runs, so another restart cannot use it
    again; and an approval that expired meanwhile is refused."""
    from atlas_core.actions import ApprovalFile

    store_path, file = tmp_path / "edits.db", ApprovalFile(tmp_path / "approvals.jsonl")
    clock = {"now": datetime(2026, 11, 28, 9, 0, tzinfo=UTC)}

    def gateway():
        store = RecordStore(store_path, KEY + "e", frozenset({"calendar", "contacts", "notes"}))
        outbox = Outbox()
        g = ActionGateway(lambda: clock["now"], approvals=file)
        register_record_actions(g, store, outbox, lambda _rid: None)
        return g, store, outbox

    g, store, _ = gateway()
    pending = own(g, "calendar.send_invitation", {"to": "x@example.invalid"}, "p1")
    assert pending.status == "needs_approval" and g.grant(pending.approval_id, by_owner=True)
    assert "x@example.invalid" not in (tmp_path / "approvals.jsonl").read_text()  # never the payload
    store.close()
    g, store, outbox = gateway()  # a restart
    done = g.propose("calendar.send_invitation", {"to": "x@example.invalid"}, origin="owner_request", idempotency_key="s1", approval_id=pending.approval_id)
    assert done.status == "done" and len(outbox.sent) == 1
    store.close()
    g, store, outbox = gateway()  # another restart: the approval was used
    again = g.propose("calendar.send_invitation", {"to": "x@example.invalid"}, origin="owner_request", idempotency_key="s2", approval_id=pending.approval_id)
    assert again.status == "needs_approval" and outbox.sent == []
    late = own(g, "calendar.send_invitation", {"to": "y@example.invalid"}, "p2")
    g.grant(late.approval_id, by_owner=True)
    store.close()
    clock["now"] += timedelta(hours=1)
    g, store, outbox = gateway()  # restarted after it expired
    expired = g.propose("calendar.send_invitation", {"to": "y@example.invalid"}, origin="owner_request", idempotency_key="s3", approval_id=late.approval_id)
    assert expired.status == "needs_approval" and outbox.sent == []
    store.close()


def test_a_torn_approval_record_never_absorbs_the_next_state_and_corruption_elsewhere_fails_closed(tmp_path):
    """ATLAS-ACT-019 (review 6097009203): an interrupted write leaves a partial last line. The next append cuts it off first, so the acknowledged
    `used` state that follows is replayed on the next load and the approval stays consumed. A bad line that is not the torn tail makes the whole
    state untrusted (the Core then serves no actions), never silently skipped."""
    from atlas_core.actions import Approval, ApprovalFile

    path = tmp_path / "approvals.jsonl"
    book = ApprovalFile(path)
    expires = datetime(2026, 11, 28, 10, 0, tzinfo=UTC)
    book.append(Approval("a1a1a1a1a1a1a1a1", "b" * 64, 1, expires, granted=True))
    with open(path, "ab") as handle:
        handle.write(b'{"id": "a1a1a1a1a1a1a1a1", "binding": "')  # the write that was interrupted: no newline
    book.append(Approval("a1a1a1a1a1a1a1a1", "b" * 64, 1, expires, granted=True, used=True))
    assert book.load()["a1a1a1a1a1a1a1a1"].used is True  # the acknowledged state survives; nothing was absorbed into the torn tail
    path.write_text(path.read_text() + "not a record\n" + path.read_text().splitlines()[0] + "\n")
    with pytest.raises(ValueError, match="approval_state_corrupt"):
        ApprovalFile(path).load()


@pytest.mark.parametrize(
    "bad",
    [
        {"granted": "true"},  # a string is not a boolean
        {"category": True},  # a boolean is not a category
        {"category": 9},  # not one of the four
        {"expires_at": "2026-11-28T10:00:00"},  # no timezone
        {"id": "short"},
        {"extra": 1},
    ],
)
def test_approval_replay_takes_no_record_that_is_not_exactly_of_its_form(tmp_path, bad):
    """ATLAS-ACT-019 (review 6097249161): replay coerces nothing. A record with a wrong type, an unknown category, a time without a timezone,
    a malformed id or an extra field makes the state untrusted."""
    from atlas_core.actions import ApprovalFile

    row = {"id": "a1a1a1a1a1a1a1a1", "binding": "b" * 64, "category": 1, "expires_at": "2026-11-28T10:00:00+00:00", "granted": True, "used": False}
    (tmp_path / "approvals.jsonl").write_text(json.dumps({**row, **bad}) + "\n")
    with pytest.raises(ValueError, match="approval_state_corrupt"):
        ApprovalFile(tmp_path / "approvals.jsonl").load()


@pytest.mark.parametrize("change", [{"used": False}, {"granted": False, "used": False}, {"binding": "c" * 64}, {"category": 2}])
def test_approval_replay_refuses_a_record_that_moves_an_approval_backwards_or_changes_what_it_binds(tmp_path, change):
    """A used approval cannot become unused again, a granted one cannot be un-granted, and no later record may change the binding, category or
    expiry: any of these makes the state untrusted (the Core then serves no actions)."""
    from atlas_core.actions import ApprovalFile

    row = {"id": "a1a1a1a1a1a1a1a1", "binding": "b" * 64, "category": 1, "expires_at": "2026-11-28T10:00:00+00:00", "granted": True, "used": True}
    (tmp_path / "approvals.jsonl").write_text(json.dumps(row) + "\n" + json.dumps({**row, **change}) + "\n")
    with pytest.raises(ValueError, match="approval_state_corrupt"):
        ApprovalFile(tmp_path / "approvals.jsonl").load()


class ConnectionProxy:
    """Wraps a store's connection to inject a fault just before one statement runs (the real connection's methods are read-only)."""

    def __init__(self, conn, before):
        self._conn, self._before = conn, before

    def execute(self, sql, *args):
        self._before(sql)
        return self._conn.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self._conn, name)


_KILLED_UNDO = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[3])
from conftest import KEY
from test_actions import Outbox
from atlas_core.actions import ActionGateway
from atlas_core.record_actions import register_record_actions
from atlas_core.recordstore import RecordStore
store = RecordStore(Path(sys.argv[1]), KEY + "e", frozenset({"calendar", "contacts", "notes"}))
from test_actions import ConnectionProxy
store._conn = ConnectionProxy(store._conn, lambda sql: os._exit(9) if sql.startswith("UPDATE receipts SET undone=1") else None)  # killed inside the undo transaction
gateway = ActionGateway(receipts=store)
register_record_actions(gateway, store, Outbox(), lambda _rid: None)
gateway.undo(sys.argv[2])
"""


def test_an_undo_killed_between_its_effect_and_its_receipt_mark_leaves_neither_and_is_done_exactly_once_after_restart(tmp_path):
    """UC-L14 (review 6097009203): the undo's effect and the receipt's undone mark are one transaction. The process is killed (os._exit, no
    handler runs) after the reversal was written and before commit: after the restart the record is unchanged and the receipt still eligible,
    so the owner's undo runs once, and a second undo is refused. Neither a lost undo nor a double undo is possible."""
    import subprocess
    import sys
    from pathlib import Path

    store_path = tmp_path / "edits.db"
    store = RecordStore(store_path, KEY + "e", frozenset({"calendar", "contacts", "notes"}))
    gateway = ActionGateway(receipts=store)
    register_record_actions(gateway, store, Outbox(), lambda _rid: None)
    created = own(gateway, "calendar.create", event(), "c1")
    store.close()
    done = subprocess.run(
        [sys.executable, "-c", _KILLED_UNDO, str(store_path), created.action_id, str(Path(__file__).parent)], check=False, capture_output=True
    )
    assert done.returncode == 9, done.stderr
    store = RecordStore(store_path, KEY + "e", frozenset({"calendar", "contacts", "notes"}))
    try:
        assert not store.get("e1", include_deleted=True).deleted and store.receipt(created.action_id)[3] is False  # nothing of the undo committed
        gateway = ActionGateway(receipts=store)
        register_record_actions(gateway, store, Outbox(), lambda _rid: None)
        assert gateway.undo(created.action_id).code == "undone" and store.get("e1", include_deleted=True).deleted
        assert gateway.undo(created.action_id).code == "already_undone"
    finally:
        store.close()


def test_an_undo_that_fails_inside_its_transaction_changes_nothing_and_can_be_retried(tmp_path, monkeypatch):
    """The same boundary without a kill: a failure inside the undo transaction rolls the reversal back with the receipt's mark, the owner sees
    `undo_failed`, and a retry succeeds once."""
    store = RecordStore(tmp_path / "edits.db", KEY + "e", frozenset({"calendar", "contacts", "notes"}))
    gateway = ActionGateway(receipts=store)
    register_record_actions(gateway, store, Outbox(), lambda _rid: None)
    created = own(gateway, "calendar.create", event(), "c1")
    real = store._conn

    def fail_at_marker(sql):
        if sql.startswith("UPDATE receipts SET undone=1"):
            raise OSError("disk full at the marker")

    store._conn = ConnectionProxy(real, fail_at_marker)
    try:
        assert gateway.undo(created.action_id).code == "undo_failed"
        store._conn = real
        assert not store.get("e1", include_deleted=True).deleted and store.receipt(created.action_id)[3] is False
        assert gateway.undo(created.action_id).code == "undone" and gateway.undo(created.action_id).code == "already_undone"
    finally:
        store.close()


_KILLED_AFTER_EFFECT = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from atlas_core.actions import ActionGateway, ActionSpec, ApprovalFile, IdempotencyFile
folder = Path(sys.argv[1])
def send(payload):
    with open(folder / "sent.log", "a") as handle:
        handle.write("sent\\n")  # the external effect happened
    os._exit(9)  # and the process dies before its outcome is recorded
g = ActionGateway(idempotency=IdempotencyFile(folder / "idem.jsonl"), approvals=ApprovalFile(folder / "approvals.jsonl"))
g.register(ActionSpec("mail.send", frozenset({"external_send"}), send))
pending = g.propose("mail.send", {"to": "x@example.invalid"}, origin="owner_request", idempotency_key="k1")
g.grant(pending.approval_id, by_owner=True)
g.propose("mail.send", {"to": "x@example.invalid"}, origin="owner_request", idempotency_key="k1", approval_id=pending.approval_id)
"""


def test_an_external_effect_interrupted_before_its_outcome_is_never_run_again_with_the_same_key(tmp_path):
    """ATLAS-ACT-019 (durable intent before the effect): the process is killed after an approved external send happened and before its outcome
    was written. After the restart a retry with the same key is answered `outcome_unknown` from the intent record, and the send does not run a
    second time."""
    import subprocess
    import sys
    from pathlib import Path

    from atlas_core.actions import ApprovalFile, IdempotencyFile

    done = subprocess.run([sys.executable, "-c", _KILLED_AFTER_EFFECT, str(tmp_path), str(Path(__file__).parent)], check=False, capture_output=True)
    assert done.returncode == 9, done.stderr
    runs: list[int] = []
    g = ActionGateway(idempotency=IdempotencyFile(tmp_path / "idem.jsonl"), approvals=ApprovalFile(tmp_path / "approvals.jsonl"))
    g.register(ActionSpec("mail.send", frozenset({"external_send"}), lambda p: runs.append(1) or {"sent": True}))
    again = g.propose("mail.send", {"to": "x@example.invalid"}, origin="owner_request", idempotency_key="k1")
    assert (again.status, again.code) == ("failed", "outcome_unknown") and runs == []
    assert (tmp_path / "sent.log").read_text().count("sent") == 1


def test_an_external_action_proven_not_performed_clears_its_intent_so_the_key_may_be_retried(tmp_path):
    """The intent never traps an action that provably did nothing: ActionNotPerformed clears it (durably), and the same key runs again."""
    from atlas_core.actions import ActionNotPerformed, IdempotencyFile

    attempts: list[int] = []

    def flaky(payload):
        attempts.append(1)
        if len(attempts) == 1:
            raise ActionNotPerformed
        return {"sent": True}

    def gateway():
        g = ActionGateway(idempotency=IdempotencyFile(tmp_path / "idem.jsonl"))
        g.register(ActionSpec("shop.check", frozenset({"external_send"}), flaky, connector="shop"))
        return g

    g = gateway()
    pending = g.propose("shop.check", {"q": 1}, origin="owner_request", idempotency_key="k")
    g.grant(pending.approval_id, by_owner=True)
    assert g.propose("shop.check", {"q": 1}, origin="owner_request", idempotency_key="k", approval_id=pending.approval_id).code == "handler_failed"
    g2 = gateway()  # a restart: the cleared intent does not come back
    pending = g2.propose("shop.check", {"q": 1}, origin="owner_request", idempotency_key="k")
    g2.grant(pending.approval_id, by_owner=True)
    assert g2.propose("shop.check", {"q": 1}, origin="owner_request", idempotency_key="k", approval_id=pending.approval_id).status == "done"


class Provider:
    """A synthetic remote service behind a reversible connector action: its state and how many compensations it applied live in a file, as a
    remote service's state would outlive Atlas's process."""

    def __init__(self, path):
        self.path = path
        if not path.exists():
            path.write_text(json.dumps({"light": "off", "compensations": 0}))

    def state(self) -> dict:
        return json.loads(self.path.read_text())

    def set(self, payload: dict) -> dict:
        state = self.state()
        previous = {"light": state["light"]}
        state["light"] = payload["light"]
        self.path.write_text(json.dumps(state))
        return {"done": True, "previous": previous}

    def compensate(self, previous: dict) -> None:
        state = self.state()
        state["light"], state["compensations"] = previous["light"], state["compensations"] + 1
        self.path.write_text(json.dumps(state))


def remote_spec(provider: Provider, undo=None) -> ActionSpec:
    return ActionSpec(
        "home.control_device", frozenset({"local_reversible"}), provider.set, undo or (lambda _p, r: provider.compensate(r["previous"])), connector="home"
    )


_KILLED_COMPENSATION = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[4])
from conftest import KEY
from test_actions import Provider, remote_spec
from atlas_core.actions import ActionGateway
from atlas_core.recordstore import RecordStore
store = RecordStore(Path(sys.argv[1]), KEY + "e", frozenset({"calendar", "contacts", "notes"}))
provider = Provider(Path(sys.argv[2]))
gateway = ActionGateway(receipts=store)
gateway.register(remote_spec(provider, lambda _p, r: (provider.compensate(r["previous"]), os._exit(9))))  # killed after the remote effect
gateway.undo(sys.argv[3])
"""


def test_a_connector_undo_killed_after_its_remote_compensation_is_never_sent_again_after_restart(tmp_path):
    """UC-L14 (review 6098305702): a reversible connector's undo is a remote compensation, which cannot share a transaction with the receipt.
    Its intent is recorded before it is sent; the process is killed (os._exit) after the provider applied it and before the receipt was marked.
    After the restart the outcome cannot be confirmed, so the undo is refused as `undo_outcome_unknown` and the provider has compensated once,
    never twice (before this fix the receipt stayed eligible and a retry compensated again)."""
    import subprocess
    import sys
    from pathlib import Path

    store_path, provider = tmp_path / "edits.db", Provider(tmp_path / "provider.json")
    store = RecordStore(store_path, KEY + "e", frozenset({"calendar", "contacts", "notes"}))
    gateway = ActionGateway(receipts=store)
    gateway.register(remote_spec(provider))
    done = gateway.propose("home.control_device", {"light": "on"}, origin="owner_request", idempotency_key="h1")
    store.close()
    assert done.status == "done" and provider.state()["light"] == "on"
    killed = subprocess.run(
        [sys.executable, "-c", _KILLED_COMPENSATION, str(store_path), str(provider.path), done.action_id, str(Path(__file__).parent)],
        check=False,
        capture_output=True,
    )
    assert killed.returncode == 9, killed.stderr
    assert provider.state() == {"light": "off", "compensations": 1}  # the remote effect happened
    store = RecordStore(store_path, KEY + "e", frozenset({"calendar", "contacts", "notes"}))
    try:
        restarted = ActionGateway(receipts=store)
        restarted.register(remote_spec(provider))
        first = restarted.undo(done.action_id)
        assert provider.state()["compensations"] == 1, "the compensation was sent a second time"
        assert first.code == "undo_outcome_unknown" and restarted.undo(done.action_id).code == "undo_outcome_unknown"
        assert store.undo_pending(done.action_id) and store.receipt(done.action_id)[3] is False
    finally:
        store.close()


def test_a_connector_undo_whose_response_is_lost_is_refused_on_retry_before_and_after_a_restart(tmp_path):
    """The same boundary without a kill: the provider applies the compensation and the reply is lost (any failure other than a proven
    `ActionNotPerformed`). The owner sees `undo_outcome_unknown`, and neither a retry in this run nor one after a restart sends it again."""
    provider = Provider(tmp_path / "provider.json")
    store = RecordStore(tmp_path / "edits.db", KEY + "e", frozenset({"calendar", "contacts", "notes"}))

    def lost(_p, r):
        provider.compensate(r["previous"])
        raise TimeoutError("reply lost")

    try:
        gateway = ActionGateway(receipts=store)
        gateway.register(remote_spec(provider, lost))
        done = gateway.propose("home.control_device", {"light": "on"}, origin="owner_request", idempotency_key="h1")
        failed = gateway.undo(done.action_id)
        assert (failed.status, failed.code) == ("failed", "undo_outcome_unknown") and gateway.undo(done.action_id).code == "undo_outcome_unknown"
        restarted = ActionGateway(receipts=store)
        restarted.register(remote_spec(provider))
        assert restarted.undo(done.action_id).code == "undo_outcome_unknown" and provider.state()["compensations"] == 1
    finally:
        store.close()


def test_a_connector_undo_that_provably_sent_nothing_clears_its_intent_and_succeeds_once_on_retry(tmp_path):
    """A compensation refused before anything was sent (`ActionNotPerformed`, e.g. disconnected) clears the recorded intent: the owner sees
    `undo_failed`, and a retry after a restart compensates exactly once."""
    from atlas_core.actions import ActionNotPerformed

    provider = Provider(tmp_path / "provider.json")
    store = RecordStore(tmp_path / "edits.db", KEY + "e", frozenset({"calendar", "contacts", "notes"}))

    def disconnected(_p, _r):
        raise ActionNotPerformed("undo_unavailable")

    try:
        gateway = ActionGateway(receipts=store)
        gateway.register(remote_spec(provider, disconnected))
        done = gateway.propose("home.control_device", {"light": "on"}, origin="owner_request", idempotency_key="h1")
        assert gateway.undo(done.action_id).code == "undo_failed" and not store.undo_pending(done.action_id)
        restarted = ActionGateway(receipts=store)
        restarted.register(remote_spec(provider))
        assert restarted.undo(done.action_id).code == "undone" and restarted.undo(done.action_id).code == "already_undone"
        assert provider.state() == {"light": "off", "compensations": 1}
    finally:
        store.close()


# -- ATLAS-ACT-019: the durable intent/outcome journal, the local crash window and the receipts list (UC-015, UC-L13) -----------------------------

_KILLED_AFTER_LOCAL_EFFECT = """
import os, sys
from pathlib import Path
sys.path[:0] = [sys.argv[2], sys.argv[3]]  # the tests and THIS checkout's sources
from conftest import KEY
from test_actions import Outbox, event
from atlas_core.actions import ActionGateway, IdempotencyFile
from atlas_core.record_actions import register_record_actions
from atlas_core.recordstore import RecordStore
folder = Path(sys.argv[1])
store = RecordStore(folder / "edits.db", KEY + "e", frozenset({"calendar", "contacts", "notes"}))
store.put_receipt = lambda *a: os._exit(9)  # the record change has committed; the process dies before its receipt and outcome are written
gateway = ActionGateway(idempotency=IdempotencyFile(folder / "idem.jsonl"), receipts=store)
register_record_actions(gateway, store, Outbox(), lambda _rid: None)
gateway.propose("calendar.create", event(), origin="owner_request", idempotency_key="c1")
"""


def journal_rig(tmp_path):
    from atlas_core.actions import IdempotencyFile

    store = RecordStore(tmp_path / "edits.db", KEY + "e", frozenset({"calendar", "contacts", "notes"}))
    outbox = Outbox()
    gateway = ActionGateway(idempotency=IdempotencyFile(tmp_path / "idem.jsonl"), receipts=store)
    register_record_actions(gateway, store, outbox, lambda _rid: None)
    return gateway, store, outbox


def test_a_local_change_killed_between_its_effect_and_its_outcome_is_reported_unknown_after_restart_and_never_run_again(tmp_path):
    """ATLAS-ACT-019 crash window for a LOCAL action: the record change committed and the process died before the receipt and outcome were
    written. The intent was on disk before the effect, so after the restart a retry with the same key is answered `outcome_unknown` (not done, and
    not a misleading `exists` from running the create a second time), the handler is not called again, and the receipts list says the same."""
    import subprocess
    import sys
    from pathlib import Path

    from atlas_core import contracts

    tests = Path(__file__).parent
    killed = subprocess.run(
        [sys.executable, "-c", _KILLED_AFTER_LOCAL_EFFECT, str(tmp_path), str(tests), str(tests.parent / "src")], check=False, capture_output=True
    )
    assert killed.returncode == 9, killed.stderr
    gateway, store, _ = journal_rig(tmp_path)
    try:
        calls: list[str] = []
        real_create = store.create
        store.create = lambda record: (calls.append(record.record_id), real_create(record))[1]
        again = own(gateway, "calendar.create", event(), "c1")
        assert (again.status, again.code, again.action_id) == ("failed", "outcome_unknown", None) and calls == []
        assert store.get("e1").version == 1  # the one effect that happened, once
        listed = gateway.receipts()
        assert listed == [
            {"action_id": None, "action": "calendar.create", "idempotency_key": "c1", "status": "outcome_unknown", "at": listed[0]["at"], "undo": "unavailable"}
        ]
        contracts.validate("ActionReceiptList", {"receipts": listed}, "1.1")
    finally:
        store.close()


def test_a_torn_journal_record_never_absorbs_the_next_outcome_so_a_replay_after_restart_runs_nothing(tmp_path):
    """A crash that cut a journal line short must not swallow the NEXT record: before it is appended the torn tail is cut off. Otherwise the done
    record joins the torn bytes, is unreadable after a restart, and the same key would run the action a second time."""
    from atlas_core.actions import IdempotencyFile

    (tmp_path / "idem.jsonl").write_bytes(b'{"action_id": null, "code": "outcome_unkno')  # an earlier write interrupted mid-line
    runs: list[int] = []

    def build():
        g = ActionGateway(idempotency=IdempotencyFile(tmp_path / "idem.jsonl"))
        g.register(ActionSpec("note.write", frozenset({"local_reversible"}), lambda p: runs.append(1) or {"ok": True}, undo=lambda p, r: None))
        return g

    first = build().propose("note.write", {"t": "x"}, origin="owner_request", idempotency_key="k")
    again = build().propose("note.write", {"t": "x"}, origin="owner_request", idempotency_key="k")  # a restart
    assert (first.status, again.status, again.action_id) == ("done", "done", first.action_id) and runs == [1]
    assert all(json.loads(line) for line in (tmp_path / "idem.jsonl").read_text().splitlines())  # every remaining line is a whole record


_DIGEST = '"digest": "' + "a" * 64 + '"'


@pytest.mark.parametrize(
    "bad",
    [
        "not json",
        '{"name": "note.write", "key": "k", ' + _DIGEST + ', "status": "done", "code": "", "action_id": null}',  # done without its action
        '{"name": "note.write", "key": "k", ' + _DIGEST + ', "status": "maybe", "code": "", "action_id": null}',
        '{"name": "note.write", "key": "k", "digest": "short", "status": "failed", "code": "outcome_unknown", "action_id": null}',
        '{"name": "note.write", "key": "k", ' + _DIGEST + ', "status": "failed", "code": "outcome_unknown", "action_id": null, "extra": 1}',
        '{"name": "note.write", "key": "k", ' + _DIGEST + ', "status": "failed", "code": "outcome_unknown", "action_id": null, "at": "2026-11-01T09:00:00"}',
    ],
    ids=["not_json", "done_without_action_id", "unknown_status", "bad_digest", "extra_field", "time_without_offset"],
)
def test_a_damaged_journal_line_fails_closed_instead_of_forgetting_an_executed_action(tmp_path, bad):
    """Any complete journal line that is not exactly a record (only a torn LAST line is tolerated) makes the journal untrusted: the gateway is not
    built, so no action is served, rather than silently dropping a record and letting its key run the action again."""
    from atlas_core.actions import IdempotencyFile

    good = '{"action_id": null, "code": "outcome_unknown", "digest": "' + "b" * 64 + '", "key": "k0", "name": "mail.send", "status": "failed"}'
    (tmp_path / "idem.jsonl").write_text(good + "\n" + bad + "\n" + good + "\n")
    with pytest.raises(ValueError, match="idempotency_state_corrupt"):
        IdempotencyFile(tmp_path / "idem.jsonl").load()
    with pytest.raises(ValueError):
        ActionGateway(idempotency=IdempotencyFile(tmp_path / "idem.jsonl"))
    (tmp_path / "idem.jsonl").write_text(good + "\n" + good[:20])  # only a torn last line: ignored, the record before it still counts
    assert IdempotencyFile(tmp_path / "idem.jsonl").load()[("mail.send", "k0")][1].code == "outcome_unknown"


@pytest.mark.parametrize("damage", ["changed_binding", "forgotten_completion", "forgotten_without_intent"])
def test_validly_shaped_records_cannot_replace_an_action_binding_or_discard_a_completion(tmp_path, damage):
    from atlas_core.actions import IdempotencyFile, Outcome

    journal = IdempotencyFile(tmp_path / "idem.jsonl")
    name, key, digest = "note.write", "key", "a" * 64
    if damage == "changed_binding":
        journal.append(name, key, digest, Outcome("failed", "outcome_unknown"))
        journal.append(name, key, "b" * 64, Outcome("done", action_id="a" * 16))
    else:
        if damage == "forgotten_completion":
            journal.append(name, key, digest, Outcome("done", action_id="a" * 16))
        journal.append(name, key, digest, Outcome("forgotten"))
    with pytest.raises(ValueError, match="idempotency_state_corrupt"):
        journal.load()


def test_a_failed_intent_clear_keeps_the_action_blocked_until_a_verified_replay(tmp_path, monkeypatch):
    from atlas_core.actions import ActionNotPerformed, IdempotencyFile

    journal = IdempotencyFile(tmp_path / "idem.jsonl")
    append = journal.append
    calls = []

    def fail_clear(name, key, digest, outcome, at=None):
        if outcome.status == "forgotten":
            raise OSError("fixture could not persist the clear")
        append(name, key, digest, outcome, at)

    def refuse(payload):
        calls.append(payload)
        raise ActionNotPerformed()

    monkeypatch.setattr(journal, "append", fail_clear)
    gateway = ActionGateway(idempotency=journal)
    gateway.register(ActionSpec("note.write", frozenset({"local_reversible"}), refuse, undo=lambda _p, _r: None))
    with pytest.raises(OSError):
        own(gateway, "note.write", {"value": "synthetic"}, "key")
    assert own(gateway, "note.write", {"value": "synthetic"}, "key").code == "outcome_unknown"
    assert len(calls) == 1
    assert journal.load()[("note.write", "key")][1].code == "outcome_unknown"


def test_a_local_refusal_clears_its_intent_durably_so_the_same_key_may_run_once_the_record_allows_it(tmp_path):
    """The intent never traps a local change the store refused before writing anything (a stale version): the refusal is reported with its code,
    the intent is cleared on disk, and after a restart the same key and payload run once the record is at that version."""
    gateway, store, _ = journal_rig(tmp_path)
    own(gateway, "notes.create", {"id": "n1", "date": "2026-10-18T00:00:00+00:00", "title": "Passport", "fields": {"text": "Renew it."}}, "n-create")
    stale = {"id": "n1", "expected_version": 2, "title": "Passport renewed"}
    assert own(gateway, "notes.edit", stale, "n-edit").code == "conflict"
    own(gateway, "notes.edit", {"id": "n1", "expected_version": 1, "title": "Passport (v2)"}, "n-bump")
    store.close()
    gateway, store, _ = journal_rig(tmp_path)  # a restart
    try:
        retried = own(gateway, "notes.edit", stale, "n-edit")
        assert retried.status == "done" and store.get("n1").record.title == "Passport renewed"
        assert own(gateway, "notes.edit", stale, "n-edit").action_id == retried.action_id  # and once only
    finally:
        store.close()


def test_receipts_survive_a_restart_list_each_outcome_honestly_and_an_undo_after_restart_happens_exactly_once(tmp_path):
    """UC-015 and UC-L13 across restarts: the receipts list is rebuilt from the durable journal and the encrypted receipts. A reversible change is
    `available` to undo, an external send is `not_reversible`, an external action whose outcome is unknown is listed as such (never as done). An
    undo after a restart takes the change back once; the list then says `undone` after a further restart, and a second undo is refused."""
    from atlas_core import contracts

    invitation = {"to": "alex@example.invalid", "event": "e1"}
    gateway, store, outbox = journal_rig(tmp_path)
    created = own(gateway, "calendar.create", event(), "c1")
    pending = own(gateway, "calendar.send_invitation", invitation, "s1")
    gateway.grant(pending.approval_id, by_owner=True)
    sent = gateway.propose("calendar.send_invitation", invitation, origin="owner_request", idempotency_key="s1", approval_id=pending.approval_id)
    assert sent.status == "done" and len(outbox.sent) == 1
    store.close()

    gateway, store, outbox = journal_rig(tmp_path)  # a restart
    gateway.register(ActionSpec("mail.send", frozenset({"external_send"}), lambda p: 1 / 0))
    pending = own(gateway, "mail.send", {"to": "b@example.invalid"}, "m1")
    gateway.grant(pending.approval_id, by_owner=True)
    lost = gateway.propose("mail.send", {"to": "b@example.invalid"}, origin="owner_request", idempotency_key="m1", approval_id=pending.approval_id)
    assert lost.code == "outcome_unknown"
    listed = gateway.receipts()
    contracts.validate("ActionReceiptList", {"receipts": listed}, "1.1")
    assert [(r["action"], r["idempotency_key"], r["status"], r["action_id"], r["undo"]) for r in listed] == [
        ("mail.send", "m1", "outcome_unknown", None, "unavailable"),
        ("calendar.send_invitation", "s1", "done", sent.action_id, "not_reversible"),
        ("calendar.create", "c1", "done", created.action_id, "available"),
    ]
    assert all(r["at"] is not None and datetime.fromisoformat(r["at"]).utcoffset() is not None for r in listed)
    assert "alex@example.invalid" not in json.dumps(listed) and "Dentist" not in json.dumps(listed)  # never the payload or the result
    assert gateway.undo(created.action_id).code == "undone" and store.get("e1", include_deleted=True).deleted
    store.close()

    gateway, store, outbox = journal_rig(tmp_path)  # another restart
    try:
        assert {r["idempotency_key"]: r["undo"] for r in gateway.receipts()}["c1"] == "undone"
        assert gateway.undo(created.action_id).code == "already_undone" and store.get("e1", include_deleted=True).deleted
        assert own(gateway, "calendar.create", event(), "c1").action_id == created.action_id  # a replay of the original change runs nothing
        replayed = gateway.propose("calendar.send_invitation", invitation, origin="owner_request", idempotency_key="s1")
        assert (replayed.status, replayed.action_id) == ("done", sent.action_id) and outbox.sent == []  # the send is not repeated
    finally:
        store.close()


def test_approval_journal_will_never_replay_a_decline_as_granted(tmp_path):
    from atlas_core.actions import Approval, ApprovalFile

    book = ApprovalFile(tmp_path / "approvals.jsonl")
    expiry = datetime(2026, 12, 14, 20, tzinfo=UTC)
    pending = Approval("a1a1a1a1a1a1a1a1", "b" * 64, 1, expiry)
    book.append(pending)
    book.append(Approval(pending.approval_id, pending.binding, 1, expiry, declined=True))
    assert book.load()[pending.approval_id].declined
    book.append(Approval(pending.approval_id, pending.binding, 1, expiry, granted=True))
    with pytest.raises(ValueError, match="approval_state_corrupt"):
        book.load()


@pytest.mark.parametrize("stage", ["create", "grant", "decline", "consume"])
def test_failed_approval_journal_never_starts_an_effect_or_accepts_another_decision(stage, tmp_path):
    from atlas_core.actions import ApprovalFile

    class BrokenBook(ApprovalFile):
        fail = False

        def append(self, item):
            if self.fail:
                raise OSError("synthetic disk failure")
            super().append(item)

    book = BrokenBook(tmp_path / "approvals.jsonl")
    gateway, outbox = ActionGateway(approvals=book), Outbox()
    gateway.register(ActionSpec("test.send", frozenset({"external_send"}), outbox))
    payload = {"to": "example.invalid"}
    book.fail = stage == "create"
    draft = own(gateway, "test.send", payload, "draft")
    if stage != "create":
        assert draft.status == "needs_approval"
        book.fail = stage == "grant"
        assert gateway.grant(draft.approval_id, by_owner=True) == (stage != "grant")
        if stage == "decline":
            book.fail = True
            assert not gateway.decline(draft.approval_id, by_owner=True)
    book.fail = stage == "consume"
    outcome = gateway.propose("test.send", payload, origin="owner_request", idempotency_key="submit", approval_id=draft.approval_id)
    assert (outcome.status, outcome.code) == ("failed", "approval_state_unavailable")
    assert outbox.sent == []
    book.fail = False
    assert own(gateway, "test.send", payload, "fresh").code == "approval_state_unavailable"


def test_workflow_never_calls_an_unconfirmed_effect_rolled_back_or_continues(rig):
    gateway, store, _, _ = rig
    calls = []

    def lost_reply(_payload):
        calls.append("sent")
        raise TimeoutError

    gateway.register(ActionSpec("fixture.effect", frozenset({"local_reversible"}), lost_reply, lambda _p, _r: calls.append("undone"), connector="fixture"))
    gateway.register(ActionSpec("fixture.read", frozenset({"read"}), lambda _: {"seen": True}))
    steps = [
        ("fixture.read", {}),
        ("calendar.create", event()),
        ("fixture.effect", {}),
        ("notes.create", {"id": "n1", "title": "Never runs"}),
    ]
    report = run_workflow(gateway, steps, key="uncertain")
    assert report.status == "failed_partial" and report.detail == "outcome_unknown"
    assert report.completed == ["fixture.read", "calendar.create"]
    assert report.compensated == ["calendar.create"] and report.uncertain == ["fixture.effect"] and report.stuck == []
    assert store.in_domain("calendar") == [] and store.in_domain("notes") == []
    assert calls == ["sent"]


def test_workflow_does_not_attempt_to_undo_a_successful_read(rig):
    gateway = rig[0]
    gateway.register(ActionSpec("fixture.read", frozenset({"read"}), lambda _: {"seen": True}))
    report = run_workflow(gateway, [("fixture.read", {}), ("missing.step", {})], key="read-aborted")
    assert report.status == "failed_rolled_back"
    assert report.completed == ["fixture.read"] and report.compensated == report.stuck == report.uncertain == []


def test_workflow_does_not_resume_from_a_compensated_step_after_restart(tmp_path):
    from atlas_core.actions import IdempotencyFile

    def start():
        store = RecordStore(tmp_path / "workflow.db", KEY + "e", frozenset({"calendar", "contacts", "notes"}))
        gateway = ActionGateway(idempotency=IdempotencyFile(tmp_path / "workflow.jsonl"), receipts=store)
        register_record_actions(gateway, store)
        return gateway, store

    gateway, store = start()
    steps = [("calendar.create", event()), ("fixture.unavailable", {})]
    failed = run_workflow(gateway, steps, key="previous")
    assert failed.compensated == ["calendar.create"] and store.in_domain("calendar") == []
    store.close()

    restarted, store = start()
    unexpected = []
    restarted.register(ActionSpec("fixture.unavailable", frozenset({"read"}), lambda _: unexpected.append(True) or {}))
    again = run_workflow(restarted, steps, key="previous")
    assert again.status == "refused" and again.detail == "workflow_step_undone"
    assert again.completed == [] and unexpected == [] and store.in_domain("calendar") == []
    store.close()


def test_workflow_can_continue_after_owner_grants_the_exact_pending_step(rig):
    gateway, store, outbox, _ = rig
    invitation = {"to": "fixture@example.invalid"}
    steps = [("calendar.create", event()), ("calendar.send_invitation", invitation)]
    pending = run_workflow(gateway, steps, key="approval-run")
    assert pending.status == "needs_approval" and pending.approval is not None
    assert pending.approval.step_index == 1
    approval = pending.approval.outcome
    assert approval.approval_id is not None and approval.approval_expires_at is not None
    assert approval.exact_payload == invitation and outbox.sent == []
    receipt = {pending.approval.step_index: approval.approval_id}
    assert not gateway.grant(approval.approval_id, by_owner=False)
    assert run_workflow(gateway, steps, key="approval-run", approvals=receipt).status == "needs_approval"
    assert outbox.sent == []
    assert gateway.grant(approval.approval_id, by_owner=True)
    done = run_workflow(gateway, steps, key="approval-run", approvals=receipt)
    assert done.status == "completed" and done.approval is None
    assert len(store.in_domain("calendar")) == 1 and outbox.sent == [invitation]


def test_workflow_plan_is_bound_before_effects_and_approvals_do_not_transfer(tmp_path):
    from atlas_core.actions import ApprovalFile, IdempotencyFile

    calls = []

    def start():
        gateway = ActionGateway(
            idempotency=IdempotencyFile(tmp_path / "workflow.jsonl"),
            approvals=ApprovalFile(tmp_path / "approvals.jsonl"),
        )
        gateway.register(ActionSpec("fixture.read", frozenset({"read"}), lambda _: calls.append("read") or {}))
        gateway.register(ActionSpec("fixture.send", frozenset({"external_send"}), lambda _: calls.append("send") or {}))
        return gateway

    payload = {"to": "private-fixture@example.invalid"}
    steps = [("fixture.send", payload), ("fixture.read", {})]
    gateway = start()
    paused = run_workflow(gateway, steps, key="private-plan-key")
    assert paused.approval is not None
    approval = paused.approval.outcome.approval_id
    assert approval is not None and gateway.grant(approval, by_owner=True)
    gateway = start()
    changed = run_workflow(gateway, list(reversed(steps)), key="private-plan-key", approvals={1: approval})
    assert changed.status == "refused" and changed.detail == "workflow_plan_changed"
    assert gateway.propose("fixture.send", payload, origin="owner_request", idempotency_key="single", approval_id=approval).status == "needs_approval"
    assert run_workflow(gateway, steps, key="unrelated", approvals={0: approval}).status == "needs_approval"
    assert calls == [] and gateway.receipts() == []
    journal = (tmp_path / "workflow.jsonl").read_text()
    assert "private-plan-key" not in journal and payload["to"] not in journal
    assert run_workflow(gateway, steps, key="private-plan-key", approvals={0: approval}).status == "completed"
    assert calls == ["send", "read"]
    assert {row["action"] for row in gateway.receipts()} == {"fixture.send", "fixture.read"}


def test_workflow_same_key_is_not_started_twice_until_the_first_run_releases_it(rig):
    gateway = rig[0]
    observed = []
    steps = [("fixture.read", {})]

    def read(_payload):
        observed.append(run_workflow(gateway, steps, key="running"))
        return {}

    gateway.register(ActionSpec("fixture.read", frozenset({"read"}), read))
    assert run_workflow(gateway, steps, key="running").status == "completed"
    assert [(r.status, r.detail) for r in observed] == [("refused", "workflow_running")]
    assert run_workflow(gateway, steps, key="running").status == "completed" and len(observed) == 1


def test_workflow_stop_after_pause_recovers_prior_effects_and_never_resumes(tmp_path):
    from atlas_core.actions import ApprovalFile, IdempotencyFile

    outbox = Outbox()

    def start():
        store = RecordStore(tmp_path / "workflow.db", KEY + "e", frozenset({"calendar", "contacts", "notes"}))
        gateway = ActionGateway(
            idempotency=IdempotencyFile(tmp_path / "workflow.jsonl"),
            approvals=ApprovalFile(tmp_path / "approvals.jsonl"),
            receipts=store,
        )
        register_record_actions(gateway, store, outbox)
        return gateway, store

    gateway, store = start()
    steps = [("calendar.create", event()), ("calendar.send_invitation", {"to": "fixture@example.invalid"})]
    paused = run_workflow(gateway, steps, key="stop-paused")
    assert paused.approval is not None
    approval = paused.approval.outcome.approval_id
    assert approval is not None and gateway.grant(approval, by_owner=True)
    store.close()

    gateway, store = start()
    stopped = run_workflow(gateway, steps, key="stop-paused", cancelled=lambda: True)
    assert stopped.status == "cancelled" and stopped.compensated == ["calendar.create"]
    assert store.in_domain("calendar") == [] and outbox.sent == []
    store.close()

    gateway, store = start()
    retried = run_workflow(gateway, steps, key="stop-paused", approvals={1: approval})
    assert retried.status == "cancelled" and retried.compensated == ["calendar.create"]
    assert store.in_domain("calendar") == [] and outbox.sent == []
    store.close()


def test_workflow_stop_after_confirmed_completion_does_not_take_back_completed_changes(rig):
    gateway, store, _, _ = rig
    steps = [("calendar.create", event())]
    assert run_workflow(gateway, steps, key="complete").status == "completed"
    late = run_workflow(gateway, steps, key="complete", cancelled=lambda: True)
    assert late.status == "completed" and late.compensated == []
    assert len(store.in_domain("calendar")) == 1


def test_workflow_stop_never_compensates_through_a_revoked_connector(rig):
    gateway = rig[0]
    calls = []
    gateway.register(
        ActionSpec(
            "fixture.remote",
            frozenset({"local_reversible"}),
            lambda _: calls.append("write") or {},
            lambda _payload, _result: calls.append("undo"),
            connector="fixture",
        )
    )
    gateway.register(
        ActionSpec(
            "fixture.later",
            frozenset({"external_send"}),
            lambda _: calls.append("send") or {},
        )
    )
    steps = [("fixture.remote", {}), ("fixture.later", {})]
    assert run_workflow(gateway, steps, key="revoked-undo").status == "needs_approval"
    gateway.revoke_connector("fixture")
    assert gateway.receipts()[0]["undo"] == "unavailable"
    stopped = run_workflow(gateway, steps, key="revoked-undo", cancelled=lambda: True)
    assert stopped.status == "failed_partial" and stopped.stuck == ["fixture.remote"]
    assert calls == ["write"] and stopped.compensated == []


def test_permission_or_approval_expiry_during_intent_write_never_starts_the_action(tmp_path):
    from atlas_core.actions import ApprovalFile, IdempotencyFile

    now = [datetime(2026, 12, 18, 8, tzinfo=UTC)]
    owner_scope = [True]
    mode = ["expires"]
    effects = []

    class SlowIntent(IdempotencyFile):
        def append(self, name, key, digest, outcome, at=None):
            super().append(name, key, digest, outcome, at)
            if outcome.code != "outcome_unknown":
                return
            if mode[0] == "expires":
                now[0] += timedelta(hours=1)
            elif mode[0] == "revokes":
                owner_scope[0] = False

    journal = SlowIntent(tmp_path / "intents.jsonl")
    approvals = ApprovalFile(tmp_path / "approvals.jsonl")
    gateway = ActionGateway(clock=lambda: now[0], idempotency=journal, approvals=approvals)
    gateway.register(ActionSpec("test.send", frozenset({"external_send"}), lambda p: effects.append(p) or {"status": "sent"}))
    payload = {"to": "synthetic@example.invalid", "text": "test fixture"}

    def proposal(key, approval=None):
        return gateway.propose(
            "test.send", payload, origin="owner_request", idempotency_key=key, approval_id=approval, dispatch_condition=lambda: owner_scope[0]
        )

    for state, key in (("expires", "expiring-intent"), ("revokes", "revoked-intent")):
        mode[0] = state
        owner_scope[0] = True
        pending = proposal(key)
        assert gateway.grant(pending.approval_id, by_owner=True)
        refused = proposal(key, pending.approval_id)
        assert refused.status == "refused" and refused.code == "approval_state_changed" and not effects
        assert journal.load().get(("test.send", key)) is None
        assert not gateway.grant(pending.approval_id, by_owner=True)
    mode[0] = "unchanged"
    owner_scope[0] = True
    fresh = proposal("revoked-intent")
    assert gateway.grant(fresh.approval_id, by_owner=True)
    assert proposal("revoked-intent", fresh.approval_id).status == "done"
    assert effects == [payload]


def test_automatic_workflow_compensation_cannot_act_after_owner_is_revoked(monkeypatch):
    gateway = ActionGateway()
    committed, reversed_calls = [], []
    active = True

    def fail(_):
        raise ValueError("synthetic refused write")

    def undo_lost_owner(action, *, owner_active=lambda: True):
        nonlocal active
        active = False
        return undo(action, owner_active=owner_active)

    undo = gateway.undo
    gateway.register(ActionSpec("first.local", frozenset({"local_reversible"}), lambda _: committed.append(True) or {}, lambda *_: reversed_calls.append(True)))
    gateway.register(ActionSpec("second.local", frozenset({"local_reversible"}), fail, lambda *_: None))
    monkeypatch.setattr(gateway, "undo", undo_lost_owner)
    report = run_workflow(gateway, [("first.local", {}), ("second.local", {})], key="fixture-owner-loss-in-rollback", owner_active=lambda: active)
    assert report.status == "failed_partial" and report.stuck == ["first.local"]
    assert committed == [True] and not reversed_calls


def test_any_change_after_preview_invalidates_the_approval_not_only_the_recipient(rig):
    """UC-L12: the approval binds the action name and the whole payload; a changed date, event or action cannot use it."""
    gateway, _, outbox, purged = rig
    payload = {"to": "alex@example.invalid", "event": "e1", "when": "2026-10-20T09:00:00+00:00"}
    first = own(gateway, "calendar.send_invitation", payload, "u0")
    assert first.status == "needs_approval"
    assert gateway.grant(first.approval_id, by_owner=True) is True
    for index, (name, changed) in enumerate(
        [
            ("calendar.send_invitation", {**payload, "when": "2026-10-21T09:00:00+00:00"}),
            ("calendar.send_invitation", {**payload, "event": "e2"}),
            ("notes.erase", {"id": "n1"}),
        ]
    ):
        result = gateway.propose(name, changed, origin="owner_request", idempotency_key=f"u{index + 1}", approval_id=first.approval_id)
        assert result.status != "done", (name, changed)
    assert outbox.sent == [] and purged == []
    sent = gateway.propose("calendar.send_invitation", payload, origin="owner_request", idempotency_key="u9", approval_id=first.approval_id)
    assert sent.status == "done" and outbox.sent == [payload]


def test_an_action_with_several_effects_reports_its_most_severe_category():
    # Audit finding 1 (21 Dec): the category was the lowest of the action's categories, so spend plus irreversible reported as 2.
    spec = ActionSpec("shop.clear_and_buy", frozenset({"spend", "local_irreversible"}), lambda p: {"ok": True})
    assert spec.category == 3
    assert ActionSpec("shop.buy", frozenset({"spend"}), lambda p: {"ok": True}).category == 2
    assert ActionSpec("notes.read", frozenset({"read"}), lambda p: {"ok": True}).category is None


def test_a_draft_approved_on_one_client_is_sent_once_when_another_client_retries_after_reconnecting(rig):
    """UC-033: the owner approves on one client; a second client that reconnects and replays the same step does not send it again."""
    gateway, _, outbox, _ = rig
    payload = {"to": "guest@example.invalid", "event": "e1", "when": "2026-10-20T09:00:00+00:00"}
    pending = own(gateway, "calendar.send_invitation", payload, "draft-1")
    assert pending.status == "needs_approval" and gateway.grant(pending.approval_id, by_owner=True) is True
    sent = gateway.propose("calendar.send_invitation", payload, origin="owner_request", idempotency_key="draft-1", approval_id=pending.approval_id)
    assert sent.status == "done" and outbox.sent == [payload]
    replay = gateway.propose("calendar.send_invitation", payload, origin="owner_request", idempotency_key="draft-1", approval_id=pending.approval_id)
    assert replay.status == "done" and outbox.sent == [payload]  # the same answer, no second send
    assert gateway.grant(pending.approval_id, by_owner=True) is False  # the spent approval cannot be granted again


def test_a_revoked_owner_client_cannot_grant_a_pending_step_on_another_clients_behalf(rig):
    """UC-033: an approval is granted only by an active owner client. A revoked owner's grant is refused and nothing is sent."""
    gateway, _, outbox, _ = rig
    payload = {"to": "guest@example.invalid", "event": "e2", "when": "2026-10-21T09:00:00+00:00"}
    pending = own(gateway, "calendar.send_invitation", payload, "draft-2")
    assert gateway.grant(pending.approval_id, by_owner=True, owner_active=lambda: False) is False
    assert (
        gateway.propose("calendar.send_invitation", payload, origin="owner_request", idempotency_key="draft-2", approval_id=pending.approval_id).status
        == "needs_approval"
    )
    assert outbox.sent == []
    assert gateway.grant(pending.approval_id, by_owner=True) is True  # an active owner client can still grant it


def test_a_second_owner_client_sees_approves_and_stops_a_task_created_by_the_first(rig):
    """UC-033: the approval and the Stop are gateway state, not client state. A second active owner client can see the pending
    preview of a task the first client created, grant it once, and stop a running workflow; a revoked client can do none of these."""
    gateway, _, outbox, _ = rig
    payload = {"to": "guest@example.invalid", "event": "e3", "when": "2026-10-22T09:00:00+00:00"}
    created = own(gateway, "calendar.send_invitation", payload, "task-x")  # client A
    assert created.status == "needs_approval"
    seen = gateway.pending_approval(created.approval_id)  # client B reads the same preview
    assert seen is not None and seen.approval_id == created.approval_id
    assert gateway.grant(created.approval_id, by_owner=True, owner_active=lambda: False) is False  # revoked client B cannot grant
    assert gateway.grant(created.approval_id, by_owner=True, owner_active=lambda: True) is True  # active client B grants it
    sent = gateway.propose("calendar.send_invitation", payload, origin="owner_request", idempotency_key="task-x", approval_id=created.approval_id)
    assert sent.status == "done" and outbox.sent == [payload]

    observed, ran_after = [], []
    stop_key = hashlib.sha256(b"stop-x").hexdigest()  # the gateway tracks running workflows by this hash, as run_workflow does

    def long_step(_payload):
        observed.append(gateway.stop_running_workflow(stop_key, owner_active=lambda: False))  # revoked client B: refused
        observed.append(gateway.stop_running_workflow(stop_key, owner_active=lambda: True))  # active client B: requested
        return {}

    gateway.register(ActionSpec("fixture.long", frozenset({"read"}), long_step))
    gateway.register(ActionSpec("fixture.after", frozenset({"read"}), lambda _p: ran_after.append(True) or {}))
    report = run_workflow(gateway, [("fixture.long", {}), ("fixture.after", {})], key="stop-x", owner_active=lambda: True)
    assert observed == ["unconfirmed", "requested"]
    assert ran_after == [] and report.status == "cancelled"


def test_a_workflow_started_on_one_client_is_resumed_by_another_without_repeating_a_sent_step(rig):
    """UC-033: client A starts a two-step workflow that needs approval. Client B grants each approval in turn and resumes the same
    workflow key; the first invitation is sent once, the second once, and a further replay from either client sends nothing."""
    gateway, _, outbox, _ = rig
    first = {"to": "guest-a@example.invalid", "event": "e4", "when": "2026-10-22T09:00:00+00:00"}
    second = {"to": "guest-b@example.invalid", "event": "e5", "when": "2026-10-23T09:00:00+00:00"}
    steps = [("calendar.send_invitation", first), ("calendar.send_invitation", second)]

    started = run_workflow(gateway, steps, key="resume-x", owner_active=lambda: True)  # client A
    assert started.status == "needs_approval" and started.approval is not None and started.approval.step_index == 0
    assert outbox.sent == []
    assert gateway.grant(started.approval.outcome.approval_id, by_owner=True, owner_active=lambda: False) is False  # revoked client B: refused
    assert gateway.grant(started.approval.outcome.approval_id, by_owner=True, owner_active=lambda: True) is True  # active client B

    resumed = run_workflow(gateway, steps, key="resume-x", approvals={0: started.approval.outcome.approval_id}, owner_active=lambda: True)  # client B
    assert resumed.status == "needs_approval" and resumed.approval is not None and resumed.approval.step_index == 1
    assert outbox.sent == [first]

    assert gateway.grant(resumed.approval.outcome.approval_id, by_owner=True, owner_active=lambda: True) is True
    done = run_workflow(
        gateway, steps, key="resume-x", approvals={0: started.approval.outcome.approval_id, 1: resumed.approval.outcome.approval_id}, owner_active=lambda: True
    )
    assert done.status == "completed" and outbox.sent == [first, second]

    again = run_workflow(gateway, steps, key="resume-x", owner_active=lambda: True)  # either client replaying later
    assert again.status == "completed" and outbox.sent == [first, second]
