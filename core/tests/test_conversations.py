"""UC-031 / UC-008 / UC-012: the owner's conversation history. Past questions survive a restart of the Core; the owner lists them, searches them by question text, pins,
archives and deletes them; delete really removes the task from the Core's store; an answer that cites a withdrawn source stays withheld. Owner client only. Synthetic data only."""

from __future__ import annotations

import json

import pytest
from conftest import KEY, SENTINEL_QUESTION, World, grant, request
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_api import Harness
from test_app import World as AppWorld
from test_client import atlas_client

from atlas_core import contracts
from atlas_core.actions import ActionGateway
from atlas_core.contracts import ContractError
from atlas_core.errors import CoreError
from atlas_core.operations import Operations
from atlas_core.record_actions import register_conversation_erase
from atlas_core.service import HIGHLIGHTS_QUESTION
from atlas_core.tasks import SCHEMA_VERSION, TaskStore

V = "1.1"
SEARCH, CHANGE = "/v1/conversations/search", "/v1/conversations/change"


def govern_deletion(h: Harness) -> Harness:
    """The app's own conversation.erase registration on an in-memory Action Gateway, so a deletion needs an approval (PRD 4.4 category 3)."""
    gateway = ActionGateway()
    register_conversation_erase(gateway, lambda tid, authorized: h.w.service.change_conversation(tid, "delete", authorized=authorized))
    h.api._ops = Operations(gateway, None)
    return h


@pytest.fixture
def h(tmp_path) -> Harness:
    return govern_deletion(Harness(World(tmp_path, [grant("documents")])))


def ask(h: Harness, objective: str, key: str) -> str:
    status, rec = h.json("POST", "/v1/tasks", request(objective=objective, key=key), version=V)
    assert status == 201
    h.w.service.run(rec["task_id"])
    return rec["task_id"]


def search(h: Harness, query: str = "", view: str = "active") -> dict:
    status, body = h.json("POST", SEARCH, {"query": query, "view": view}, version=V)
    assert status == 200, body
    contracts.validate("ConversationList", body, V)
    return body


def change(h: Harness, task_id: str, what: str) -> tuple[int, dict]:
    """One change. A delete goes through the owner's approval: the held answer, the approval, then the approved delete."""
    body_out = {"task_id": task_id, "change": what}
    status, body = h.json("POST", CHANGE, body_out, version=V)
    if what == "delete" and status == 200:
        assert body["status"] == "needs_approval" and body["code"] == "category_3"
        assert h.json("POST", "/v1/actions/approve", {"approval_id": body["approval_id"]}, version=V)[0] == 200
        status, body = h.json("POST", CHANGE, {**body_out, "approval_id": body["approval_id"]}, version=V)
    if status == 200:
        contracts.validate("ConversationChanged", body, V)
    return status, body


# ---- the Core: listing, search, pin, archive, delete ---------------------------------------------------------------------------------------------------
def test_the_owner_lists_past_questions_newest_first_with_their_text_and_answer_state(h):
    first = ask(h, "Synthetic question about the invoice total", "idem-key-c001")
    h.w.clock.advance(5)
    second = ask(h, "Synthetic question about the quarterly service", "idem-key-c002")
    body = search(h)
    assert [i["task_id"] for i in body["items"]] == [second, first] and body["more"] is False
    top = body["items"][0]
    assert (
        top["question"] == "Synthetic question about the quarterly service"
        and top["state"] in ("completed", "partially_completed")
        and top["answer"] == "ready"
    )
    assert top["pinned"] is False and top["archived"] is False
    assert top["source_scope"] == ["documents"]
    assert body["retention"] == "kept_until_deleted"  # UC-031: the history says how long questions are kept


def test_search_matches_the_question_text_case_insensitively_and_nothing_else(h):
    invoice = ask(h, "Synthetic question about the INVOICE total", "idem-key-c003")
    ask(h, "Synthetic question about the weather", "idem-key-c004")
    assert [i["task_id"] for i in search(h, "invoice")["items"]] == [invoice]
    assert search(h, "no-such-words-zz")["items"] == []


def test_pin_puts_a_conversation_first_and_unpin_restores_the_order(h):
    old = ask(h, "Synthetic older question", "idem-key-c005")
    h.w.clock.advance(5)
    new = ask(h, "Synthetic newer question", "idem-key-c006")
    status, body = change(h, old, "pin")
    assert status == 200 and body == {"task_id": old, "change": "pin", "pinned": True, "archived": False, "deleted": False}
    assert [i["task_id"] for i in search(h)["items"]] == [old, new] and search(h)["items"][0]["pinned"] is True
    change(h, old, "unpin")
    assert [i["task_id"] for i in search(h)["items"]] == [new, old]


def test_archive_moves_a_conversation_out_of_the_active_view_into_the_archived_view_and_back(h):
    tid = ask(h, "Synthetic question to archive", "idem-key-c007")
    assert change(h, tid, "archive")[1]["archived"] is True
    assert search(h)["items"] == []
    assert [i["task_id"] for i in search(h, view="archived")["items"]] == [tid]
    assert [i["task_id"] for i in search(h, view="all")["items"]] == [tid]
    change(h, tid, "unarchive")
    assert [i["task_id"] for i in search(h)["items"]] == [tid] and search(h, view="archived")["items"] == []


def test_delete_removes_the_task_its_question_events_and_answer_from_the_core_store(h):
    tid = ask(h, "Synthetic question to delete", "idem-key-c008")
    keep = ask(h, "Synthetic question to keep", "idem-key-c009")
    status, body = change(h, tid, "delete")
    assert status == 200 and body["deleted"] is True
    assert [i["task_id"] for i in search(h, view="all")["items"]] == [keep]
    assert h.json("GET", f"/v1/tasks/{tid}/answer", version=V)[0] == 404
    assert h.json("GET", f"/v1/tasks/{tid}", version=V)[0] == 404
    conn = h.w.store._conn
    for table in ("tasks", "task_events", "answers"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE task_id=?", (tid,)).fetchone()[0] == 0, table
    assert conn.execute("SELECT COUNT(*) FROM tasks WHERE objective LIKE '%to delete%'").fetchone()[0] == 0
    assert change(h, tid, "delete")[0] == 404  # already gone


def test_an_unfinished_task_cannot_be_deleted(h):
    _, rec = h.json("POST", "/v1/tasks", request(key="idem-key-c010"), version=V)  # queued, not run
    status, body = change(h, rec["task_id"], "delete")
    assert status == 409 and body["code"] == "conflict"
    assert [i["answer"] for i in search(h)["items"]] == ["pending"]


def test_an_answer_built_from_a_withdrawn_source_is_reported_and_served_as_withheld(h):
    tid = ask(h, "Synthetic question about the invoice total", "idem-key-c011")
    assert search(h)["items"][0]["answer"] == "ready"
    h.w.grants._grants[:] = []  # the owner withdraws Documents
    assert search(h)["items"][0]["answer"] == "withheld"
    assert search(h)["items"][0]["source_scope"] == ["documents"]
    _, envelope = h.json("GET", f"/v1/tasks/{tid}/answer", version=V)
    assert "answer_withheld" in envelope["limitations"] and envelope["citations"] == []


def test_a_purged_source_leaves_the_history_entry_withheld(h):
    ask(h, "Synthetic question about the invoice total", "idem-key-c012")
    h.w.service.purge_source_type("documents")
    assert search(h)["items"][0]["answer"] == "withheld"


def test_a_cancelled_task_has_no_answer_to_read(h):
    _, rec = h.json("POST", "/v1/tasks", request(key="idem-key-c013"), version=V)
    h.json("POST", f"/v1/tasks/{rec['task_id']}/cancel", version=V)
    assert search(h)["items"][0]["answer"] == "none"
    assert change(h, rec["task_id"], "delete")[0] == 200


def test_the_daily_highlights_question_is_not_an_owner_conversation(h):
    h.w.service.submit(request(objective=HIGHLIGHTS_QUESTION, key="highlights-20261128-documents"))
    mine = ask(h, "Synthetic owner question", "idem-key-c014")
    assert [i["task_id"] for i in search(h, view="all")["items"]] == [mine]


def test_a_long_or_multi_line_question_is_listed_on_one_shortened_line_and_search_reads_the_whole_question(h):
    tid = ask(h, "Synthetic first line\nsecond line " + "x" * 300 + " needle-at-the-end", "idem-key-c015")
    item = search(h)["items"][0]
    assert "\n" not in item["question"] and len(item["question"]) == 200
    assert [i["task_id"] for i in search(h, "needle-at-the-end")["items"]] == [tid]


def test_the_question_text_and_the_search_words_are_never_logged(h):
    ask(h, SENTINEL_QUESTION, "idem-key-c016")
    h.w.lines.clear()
    search(h, "secret-total")
    tid = search(h)["items"][0]["task_id"]
    change(h, tid, "pin")
    change(h, tid, "delete")
    text = "\n".join(h.w.lines)
    assert "secret-total" not in text and SENTINEL_QUESTION not in text and "Synthetic" not in text


# ---- the boundary: owner client only, strict requests, API 1.1 only ------------------------------------------------------------------------------------------
def test_a_paired_member_client_is_refused_before_the_history_is_read(tmp_path):
    owner = Harness(World(tmp_path, [grant("documents")]))
    tid = ask(owner, "Synthetic question", "idem-key-c017")
    member = Harness(owner.w, owner=False)
    for path, body in ((SEARCH, {"query": "", "view": "all"}), (CHANGE, {"task_id": tid, "change": "delete"})):
        status, out = member.json("POST", path, body, version=V)
        assert status == 403 and out["code"] == "forbidden"
    assert [i["task_id"] for i in search(owner, view="all")["items"]] == [tid]  # nothing changed


def test_malformed_requests_are_refused_and_the_routes_exist_only_in_1_1(h):
    tid = ask(h, "Synthetic question", "idem-key-c018")
    for path, body in (
        (SEARCH, {"query": "a\nb", "view": "all"}),
        (SEARCH, {"query": "", "view": "everything"}),
        (SEARCH, {"query": "", "view": "all", "extra": 1}),
        (CHANGE, {"task_id": tid, "change": "rename"}),
        (CHANGE, {"task_id": "bad id!", "change": "pin"}),
    ):
        status, out = h.json("POST", path, body, version=V)
        assert status == 400 and out["code"] == "invalid_request", body
    assert h.json("GET", SEARCH, version=V)[0] == (405 if V == "1.1" else 400)  # API 1.1: a wrong method is method_not_allowed
    assert h.json("POST", SEARCH, {"query": "", "view": "all"})[0] == 404  # 1.0 has no history routes


def test_the_contract_types_are_strict_and_carry_no_free_text_beyond_the_one_line_question():
    good = {
        "task_id": "task-0001",
        "question": "Synthetic",
        "state": "completed",
        "created_at": "2026-11-28T00:00:00+00:00",
        "pinned": False,
        "archived": False,
        "answer": "ready",
    }
    contracts.validate("ConversationList", {"items": [good], "more": False, "retention": "kept_until_deleted"}, V)
    contracts.validate("ConversationSearch", {"query": "", "view": "active"}, V)
    contracts.validate("ConversationChange", {"task_id": "task-0001", "change": "delete"}, V)
    contracts.validate("ConversationChanged", {"task_id": "task-0001", "change": "delete", "pinned": False, "archived": False, "deleted": True}, V)
    for bad in (
        {"items": [{**good, "answer_text": "x"}], "more": False, "retention": "kept_until_deleted"},
        {"items": [{**good, "question": "two\nlines"}], "more": False, "retention": "kept_until_deleted"},
        {"items": [{**good, "question": "x" * 201}], "more": False, "retention": "kept_until_deleted"},
        {"items": [{**good, "answer": "maybe"}], "more": False, "retention": "kept_until_deleted"},
        {"items": [{**good, "source_scope": ["documents", "documents"]}], "more": False, "retention": "kept_until_deleted"},
        {"items": [{**good, "source_scope": ["grant-identifier"]}], "more": False, "retention": "kept_until_deleted"},
        {"items": [good]},
    ):
        with pytest.raises(ContractError):
            contracts.validate("ConversationList", bad, V)
    names = {"ConversationSearch", "ConversationList", "ConversationChange", "ConversationChanged"}
    assert names <= set(contracts.type_names("1.1")) and not names & set(contracts.type_names("1.0"))


# ---- the store: an earlier store gains the marks; a restart keeps them ---------------------------------------------------------------------------------------
def test_a_version_2_store_is_upgraded_additively_and_its_tasks_start_unpinned_and_active(tmp_path):
    w = World(tmp_path, [grant("documents")])
    record, _ = w.service.submit(request(key="idem-key-c019"))
    store = w.store
    store._conn.execute("ALTER TABLE tasks DROP COLUMN pinned")
    store._conn.execute("ALTER TABLE tasks DROP COLUMN archived")
    store._conn.execute("PRAGMA user_version = 2")
    store.close()
    again = TaskStore(tmp_path / "tasks.db", KEY)
    assert again._conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 4
    assert [(e["task_id"], e["pinned"], e["archived"]) for e in again.conversations()] == [(record["task_id"], False, False)]
    assert again.mark(record["task_id"], pinned=True) == {"pinned": True, "archived": False}
    with pytest.raises(CoreError):
        again.mark("task-unknown-01", pinned=True)


def test_history_and_marks_survive_a_restart_of_the_service(h):
    tid = ask(h, "Synthetic question before the restart", "idem-key-c020")
    change(h, tid, "pin")
    h.w.restart()
    restarted = Harness(h.w)  # a new API over the new service on the same encrypted store
    item = search(restarted)["items"][0]
    assert (item["task_id"], item["question"], item["pinned"], item["answer"]) == (tid, "Synthetic question before the restart", True, "ready")
    assert item["source_scope"] == ["documents"]


# ---- end to end: a real Core on the owner-only socket, driven by the reference client, restarted -------------------------------------------------------------
@pytest.fixture
def app(tmp_path):
    w = AppWorld(tmp_path)
    w.extra = {"edits_key": KEY + "e"}  # the Action Gateway, as the app runs it
    w.clients.register("client-mac-0001", w.key.public_key(), owner=True)
    yield w
    w.close()


def test_end_to_end_the_history_survives_a_core_restart_and_delete_really_removes_it(app):
    core = app.build()
    core.start()
    app.enable(core, "documents")
    app.wait_indexed(core)
    client = app.client()
    question, scope = app.question("en-total")
    task_id = client.ask(question, scope)
    client.result(task_id)
    core.close()

    core = app.build()  # a new Core process on the same data folder: nothing was kept in memory
    core.start()
    client = app.client()
    listed = client.conversations()
    contracts.validate("ConversationList", listed, V)
    assert [(i["task_id"], i["question"], i["answer"]) for i in listed["items"]] == [(task_id, question, "ready")]
    word = question.split()[-1].strip("?.")
    assert [i["task_id"] for i in client.conversations(word)["items"]] == [task_id]
    assert client.change_conversation(task_id, "pin")["pinned"] is True
    assert client.change_conversation(task_id, "archive")["archived"] is True
    assert client.conversations()["items"] == [] and client.conversations(view="archived")["items"][0]["pinned"] is True
    assert client.answer(task_id)["answer"]  # still readable before deletion

    held = client.change_conversation(task_id, "delete")
    assert held["status"] == "needs_approval" and client.conversations(view="all")["items"]
    assert client.approve(held["approval_id"])
    done = client.change_conversation(task_id, "delete", held["approval_id"])
    contracts.validate("ConversationChanged", done, V)
    assert done["deleted"] is True and client.conversations(view="all")["items"] == []
    with pytest.raises(atlas_client.ClientError) as e:
        client.answer(task_id)
    assert e.value.code == "not_found"
    with pytest.raises(CoreError):
        core.tasks.record(task_id)


def test_end_to_end_a_withdrawn_source_leaves_the_restored_history_entry_withheld(app):
    core = app.build()
    core.start()
    app.enable(core, "documents")
    app.wait_indexed(core)
    client = app.client()
    task_id = client.ask(*app.question("en-total"))
    client.result(task_id)
    core.designation.withdraw("documents", "request-withdraw-c1")
    core.close()
    core = app.build()
    core.start()
    client = app.client()
    assert client.conversations()["items"][0]["answer"] == "withheld"
    assert "answer_withheld" in client.answer(task_id)["limitations"]


def test_end_to_end_a_member_client_cannot_read_the_history(app):
    core = app.build()
    core.start()
    member_key = Ed25519PrivateKey.generate()
    app.clients.register("client-phone-01", member_key.public_key(), owner=False)
    member = atlas_client.AtlasClient(str(app.sock), member_key, "client-phone-01", clock=app.clock)
    with pytest.raises(atlas_client.ClientError) as e:
        member.conversations()
    assert e.value.code == "forbidden"
    assert json.loads(json.dumps(app.client().conversations())) == {"items": [], "more": False, "retention": "kept_until_deleted"}


def test_two_enrolled_owner_clients_read_the_same_conversation_and_task_history_before_and_after_a_core_restart(app):
    """UC-033: two owner clients (a Mac and a tablet, both enrolled owners, synthetic keys) see one durable history: the same list, the same
    task events and the same answer; a mark made on one shows on the other; a Core restart changes none of it."""
    tablet_key = Ed25519PrivateKey.generate()
    app.clients.register("client-ipad-0002", tablet_key.public_key(), owner=True)
    core = app.build()
    core.start()
    app.enable(core, "documents")
    app.wait_indexed(core)
    mac = app.client()
    tablet = atlas_client.AtlasClient(str(app.sock), tablet_key, "client-ipad-0002", clock=app.clock)
    question, scope = app.question("en-total")
    task_id = mac.ask(question, scope)
    mac.result(task_id)

    def view(client):
        listed = client.conversations(view="all")
        contracts.validate("ConversationList", listed, V)
        events = [(e["seq"], e["type"]) for e in client.events(task_id)]
        return listed["items"], events, client.answer(task_id)

    before = view(mac)
    assert [(i["task_id"], i["question"], i["answer"]) for i in before[0]] == [(task_id, question, "ready")]
    assert view(tablet) == before and before[1] and before[2]["answer"]

    assert tablet.change_conversation(task_id, "pin")["pinned"] is True  # a mark made on one client
    assert mac.conversations()["items"][0]["pinned"] is True and mac.conversations()["items"][0]["task_id"] == task_id
    before = view(mac)
    assert view(tablet) == before

    core.close()
    core = app.build()  # the Core restarts on the same data folder
    core.start()
    mac, tablet = app.client(), atlas_client.AtlasClient(str(app.sock), tablet_key, "client-ipad-0002", clock=app.clock)
    after = view(mac)
    assert after == before and view(tablet) == before
    assert after[0][0]["pinned"] is True and after[0][0]["answer"] == "ready"


# ---- PRD 4.4 category 3: a deletion needs the owner's single-use approval of exactly that conversation -------------------------------------------------
def delete(h: Harness, task_id: str, approval: str | None = None) -> tuple[int, dict]:
    body = {"task_id": task_id, "change": "delete", **({} if approval is None else {"approval_id": approval})}
    return h.json("POST", CHANGE, body, version=V)


def ids(h: Harness) -> set[str]:
    return {i["task_id"] for i in search(h, view="all")["items"]}


def test_nothing_is_deleted_without_a_granted_approval_of_exactly_that_conversation_used_once(h):
    first = ask(h, "Synthetic first question", "idem-key-c030")
    second = ask(h, "Synthetic second question", "idem-key-c031")
    status, held = delete(h, first)
    assert status == 200 and held["status"] == "needs_approval" and held["exact_payload"] == {"task_id": first}
    contracts.validate("ActionOutcome", held, V)
    status, again = delete(h, first, held["approval_id"])  # asked for, never granted
    assert status == 200 and again["status"] == "needs_approval" and ids(h) == {first, second}

    assert h.json("POST", "/v1/actions/approve", {"approval_id": held["approval_id"]}, version=V)[0] == 200
    status, other = delete(h, second, held["approval_id"])  # a changed target
    assert status == 200 and other["status"] == "needs_approval" and ids(h) == {first, second}
    status, done = delete(h, first, held["approval_id"])
    assert status == 200 and done["deleted"] is True and ids(h) == {second}
    status, reused = delete(h, second, held["approval_id"])  # a used approval
    assert status != 200 or reused["status"] == "needs_approval"
    assert delete(h, first, held["approval_id"])[0] == 404 and ids(h) == {second}


def test_a_declined_approval_deletes_nothing_and_pin_and_archive_take_no_approval(h):
    tid = ask(h, "Synthetic question to keep", "idem-key-c032")
    _, held = delete(h, tid)
    h.json("POST", "/v1/actions/approve", {"approval_id": held["approval_id"], "decision": "decline"}, version=V)
    status, out = delete(h, tid, held["approval_id"])
    assert status == 200 and out["status"] == "needs_approval" and ids(h) == {tid}
    status, out = h.json("POST", CHANGE, {"task_id": tid, "change": "pin", "approval_id": held["approval_id"]}, version=V)
    assert status == 400 and out["code"] == "invalid_request"
    for what in ("pin", "unpin", "archive", "unarchive"):
        status, out = h.json("POST", CHANGE, {"task_id": tid, "change": what}, version=V)
        assert status == 200 and out["deleted"] is False, what


def test_without_an_action_gateway_nothing_can_be_deleted(tmp_path):
    bare = Harness(World(tmp_path, [grant("documents")]))
    tid = ask(bare, "Synthetic question", "idem-key-c033")
    assert delete(bare, tid)[0] == 404 and ids(bare) == {tid}


def test_the_deletion_audit_of_the_running_core_never_holds_the_question_text(app):
    core = app.build()
    core.start()
    app.enable(core, "documents")
    app.wait_indexed(core)
    client = app.client()
    question, scope = app.question("en-total")
    task_id = client.ask(question, scope)
    client.result(task_id)
    held = client.change_conversation(task_id, "delete")
    assert client.approve(held["approval_id"])
    assert client.change_conversation(task_id, "delete", held["approval_id"])["deleted"] is True
    data = app.tmp / "core"
    audit = (data / "actions-audit.jsonl").read_text(encoding="utf-8")
    assert "conversation.erase" in audit and held["approval_id"] in audit
    for name in ("actions-audit.jsonl", "actions-approvals.jsonl", "actions-idempotency.jsonl"):
        assert question not in (data / name).read_text(encoding="utf-8"), name
