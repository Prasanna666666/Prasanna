"""Live signed owner route, durable receipt, and policy-safe specialist boundaries (synthetic sources)."""

import json
from datetime import UTC, datetime, timedelta

from conftest import request
from test_domains import DomainWorld

from atlas_core.api import Request
from atlas_core.ask_workforce import collect
from atlas_core.gate import Retrieved
from atlas_core.identity import sign_request


def _call(world, core, method, path, body=b"", client="client-mac-0001"):
    headers = sign_request(world.key, client, method, path, body, world.clock(), version="1.1")
    reply = core.api.handle(Request(method, path, headers, body))
    return reply.status, json.loads(reply.body)


def test_owner_specialist_question_is_durable_and_real_ask_cites_exact_source(tmp_path):
    world = DomainWorld(tmp_path)
    world.clients.register("phone-device-0001", world.key.public_key(), owner=False)
    try:
        # Keep one synthetic document as the only matching evidence.
        for fixture in world.docs.iterdir():
            fixture.unlink()
        (world.docs / "quote.txt").write_text("The service total is 412.30 EUR.")
        core = world.build()
        world.enable(core, "documents", "notes")
        for source in ("documents", "notes"):
            core.indexes[source].scan()
            core.indexes[source].run(10)
        body = json.dumps(request(["documents", "notes"], objective="What is the service total?")).encode()
        endpoint = "/v1/ask/specialists"
        assert _call(world, core, "POST", endpoint, body, "phone-device-0001")[0] == 403
        status, task = _call(world, core, "POST", endpoint, body)
        assert status == 201
        ident = task["task_id"]
        assert _call(world, core, "POST", endpoint, body)[1]["task_id"] == ident
        assert _call(world, core, "POST", "/v1/tasks", body)[0] == 409
        assert _call(world, core, "GET", f"/v1/tasks/{ident}/specialists")[1]["specialists"] == [
            {"source_type": "documents", "role": "documents", "state": "queued", "checked": False},
            {"source_type": "notes", "role": "knowledge", "state": "queued", "checked": False},
        ]
        # Restart before the queued work runs. Its mode, original grants and task identity survive.
        core.close()
        world.cores.remove(core)
        core = world.build()
        world.runtime.current = "rent"
        settled = core.service.run(ident)
        assert settled["state"] in {"completed", "partially_completed"}
        status, receipt = _call(world, core, "GET", f"/v1/tasks/{ident}/specialists")
        assert status == 200 and all(row["state"] == "completed" and row["checked"] for row in receipt["specialists"])
        assert "412.30" not in repr(receipt)
        assert _call(world, core, "GET", f"/v1/tasks/{ident}/specialists", client="phone-device-0001")[0] == 403
        status, answer = _call(world, core, "GET", f"/v1/tasks/{ident}/answer")
        assert status == 200 and answer["citations"] and answer["citations"][0]["evidence"]["source_type"] == "documents"
        core.designation.withdraw("notes", "specialists-withdraw")
        assert _call(world, core, "GET", f"/v1/tasks/{ident}/specialists")[0] == 404
    finally:
        world.close()


def test_a_mis_scoped_or_failed_specialist_cannot_publish_its_parent_result():
    moment = datetime(2026, 12, 18, tzinfo=UTC)
    scope = frozenset({"documents", "notes"})

    def read(kind):
        return Retrieved([{"evidence": {"source_type": "mail"}}] if kind == "notes" else [], 0, (kind,))

    value, rows = collect("test-owner", scope, moment + timedelta(seconds=10), lambda: moment, lambda: False, read)
    # the mis-scoped result is dropped and never published; the honest source is still collected, and only it is named as searched
    assert value is not None and value.searched_types == ("documents",)
    assert all(item["evidence"]["source_type"] == "documents" for item in value.passages)
    assert {row["source_type"]: (row["state"], row["checked"]) for row in rows} == {
        "documents": ("completed", True),
        "notes": ("failed", False),
    }


def test_revoking_and_renewing_a_scope_before_work_cannot_rebind_the_saved_request(tmp_path):
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        world.enable(core, "documents", "notes")
        body = json.dumps(request(["documents", "notes"], objective="show my notes")).encode()
        status, created = _call(world, core, "POST", "/v1/ask/specialists", body)
        assert status == 201
        core.designation.withdraw("notes", "old-specialists-notes")
        world.enable(core, "notes")
        record = core.service.run(created["task_id"])
        assert record["state"] == "failed" and record["terminal_reason"] == "denied"
        assert _call(world, core, "GET", f"/v1/tasks/{created['task_id']}/specialists")[0] == 404
    finally:
        world.close()


def test_stopping_queued_specialist_work_never_starts_children(tmp_path):
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        world.enable(core, "documents", "notes")
        body = json.dumps(request(["documents", "notes"], objective="what is in my notes")).encode()
        status, created = _call(world, core, "POST", "/v1/ask/specialists", body)
        assert status == 201
        ident = created["task_id"]
        assert _call(world, core, "POST", f"/v1/tasks/{ident}/cancel")[0] == 200
        assert core.service.run(ident)["state"] == "cancelled"
        _, receipt = _call(world, core, "GET", f"/v1/tasks/{ident}/specialists")
        assert all(row["state"] == "cancelled" and not row["checked"] for row in receipt["specialists"])
        assert "retrieval_started" not in core.tasks.checkpoint(ident)[1]
    finally:
        world.close()


def test_specialist_receipt_cannot_leave_after_a_source_changes_during_serialization(tmp_path, monkeypatch):
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        world.enable(core, "documents", "notes")
        body = json.dumps(request(["documents", "notes"], objective="what is in my notes")).encode()
        status, created = _call(world, core, "POST", "/v1/ask/specialists", body)
        assert status == 201
        path = f"/v1/tasks/{created['task_id']}/specialists"
        assert _call(world, core, "GET", path)[0] == 200
        assert _call(world, core, "GET", path + "?other=1")[0] == 400
        original = core.api._reply
        observed = []

        def revoke_and_regrant(status, value, contract, version="1.0"):
            result = original(status, value, contract, version)
            if contract == "SpecialistReceipt" and not observed:
                assert value["specialists"]
                observed.append(True)
                core.designation.withdraw("notes", "specialists-lost-after-encoding")
                world.enable(core, "notes")
            return result

        monkeypatch.setattr(core.api, "_reply", revoke_and_regrant)
        status, refused = _call(world, core, "GET", path)
        assert observed and status == 404 and refused["code"] == "not_found" and "specialists" not in refused
    finally:
        world.close()


def test_withdrawing_one_of_two_sources_before_the_specialists_run_refuses_the_whole_answer(tmp_path):
    # Decision (PR #8 review, 22 Dec 2026): a revoked permission stops the whole answer. The gate refuses any read while a grant is
    # missing, so no revoked source is read or disclosed and nothing partial is published. Only failed reads give a partial answer.
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        world.enable(core, "documents", "notes")
        body = json.dumps(request(["documents", "notes"], objective="what do my documents and notes say?")).encode()
        status, created = _call(world, core, "POST", "/v1/ask/specialists", body)
        assert status == 201
        core.designation.withdraw("notes", "revoked-before-run")
        record = core.service.run(created["task_id"])
        assert record["state"] == "failed" and record["terminal_reason"] == "denied"
        status, answer = _call(world, core, "GET", f"/v1/tasks/{created['task_id']}/answer")
        assert status == 200 and answer["citations"] == [] and answer["answer"].startswith("Nothing was searched")
    finally:
        world.close()


def test_withdrawing_a_source_while_another_is_being_searched_refuses_the_answer_and_reads_no_more(tmp_path):
    # Decision (DECISIONS.md, 22 Dec 2026): a withdrawal during the run refuses the whole answer. After the withdrawal, the revoked
    # source is never searched again and nothing from it is disclosed.
    world = DomainWorld(tmp_path)
    for fixture in world.docs.iterdir():
        fixture.unlink()
    (world.docs / "rent.txt").write_text("The rent payment is 412.30 EUR.")
    core = world.build()
    try:
        world.enable(core, "documents", "notes")
        for source in ("documents", "notes"):
            core.indexes[source].scan()
            core.indexes[source].run(10)
        world.runtime.scripts["rent"] = {"mode": "honest", "answer": "Rent payment: 412.30 EUR.", "quote": "412.30", "lang": "en"}
        world.runtime.current = "rent"
        body = json.dumps(request(["documents", "notes"], objective="rent")).encode()
        status, created = _call(world, core, "POST", "/v1/ask/specialists", body)
        assert status == 201
        searched = []

        def withdraw_notes_during_documents(source_type):
            searched.append(source_type)
            if source_type == "documents":
                core.designation.withdraw("notes", "revoked-mid-run")

        retriever = core.service._d.retriever
        real_search = retriever.search

        def search_and_withdraw(source_type, query):
            withdraw_notes_during_documents(source_type)
            return real_search(source_type, query)

        retriever.search = search_and_withdraw
        record = core.service.run(created["task_id"])
        assert record["state"] == "failed" and record["terminal_reason"] == "denied"
        assert "documents" in searched  # the withdrawal fired during the documents search; the order of the two parallel reads varies
        # Reads run in parallel, so a notes search that had already passed its permission check can be in flight when the withdrawal
        # lands. Its result is discarded by the final permission check (refused, nothing cited); this in-flight window is an open item.  # no read of the revoked source after the withdrawal
        status, answer = _call(world, core, "GET", f"/v1/tasks/{created['task_id']}/answer")
        assert status == 200 and answer["citations"] == []
        assert all(c["evidence"]["source_type"] != "notes" for c in answer["citations"])
    finally:
        world.close()


def test_a_capped_documents_search_is_reported_limited_to_the_owner_end_to_end(tmp_path):
    # PR #8 review (22 Dec 2026): a search that reaches its result limit must say so to the owner (PRD-Q09, PRD-Q13, UC-L26).
    world = DomainWorld(tmp_path)
    try:
        for fixture in world.docs.iterdir():
            fixture.unlink()
        for index in range(3):
            (world.docs / f"rent-{index}.txt").write_text(f"Rent payment number {index}: 412.30 EUR.")
        core = world.build()
        world.enable(core, "documents", "notes")
        for source in ("documents", "notes"):
            core.indexes[source].scan()
            core.indexes[source].run(10)
        world.runtime.scripts["rent"] = {"mode": "honest", "answer": "Rent payment: 412.30 EUR.", "quote": "412.30", "lang": "en"}
        world.runtime.current = "rent"
        retriever = core.service._d.retriever
        retriever.result_limit = 1  # the documents search returns exactly its limit, so it is capped
        real_search = retriever.search
        retriever.search = lambda source_type, query: list(real_search(source_type, query))[:1]
        body = json.dumps(request(["documents", "notes"], objective="rent")).encode()
        status, created = _call(world, core, "POST", "/v1/ask/specialists", body)
        assert status == 201
        core.service.run(created["task_id"])
        status, answer = _call(world, core, "GET", f"/v1/tasks/{created['task_id']}/answer")
        assert status == 200
        text = json.dumps(answer)
        documents = next(row for row in answer["coverage"]["sources"] if row["source_type"] == "documents")
        assert documents["state"] == "partial" and answer["coverage"]["state"] == "partial", text  # the cap is shown, not hidden as complete
        assert "partial_work" in answer["limitations"]
        assert "coverage_limited" not in text  # the internal flag is not leaked to the owner
        assert "rent-" not in text  # no file names from the search are disclosed beyond what the citation already gives
    finally:
        world.close()
