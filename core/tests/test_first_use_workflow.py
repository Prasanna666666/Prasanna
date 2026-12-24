"""Portable first-use workflow through Core's signed application interface."""

from __future__ import annotations

import base64
import json

import pytest
from conftest import request
from test_app import World
from test_domains import DomainWorld

from atlas_core.api import Request
from atlas_core.identity import H_VERSION, sign_request
from atlas_core.mail import InMemoryMailbox

CLIENT = "client-mac-0001"
SETUP_CODE = "synthetic-setup-code"
QUESTION = "For the Larkspur boiler service, does the approved estimate match the revised invoice?"


def _workflow_world(tmp_path):
    world = World(tmp_path, mail=True, durable_clients=True, bootstrap_code=SETUP_CODE)
    world.mailbox = InMemoryMailbox(
        [
            {
                "message_id": "larkspur-approval@example.invalid",
                "sender": "owner@example.invalid",
                "date": "2026-03-14T09:30:00+00:00",
                "subject": "Larkspur boiler service estimate approval",
                "body": "The approved estimate for the Larkspur boiler service is 460.00 euro.",
            }
        ]
    )
    (world.docs / "larkspur-revised-invoice.txt").write_text("The revised invoice for the Larkspur boiler service is 495.00 euro.", encoding="utf-8")
    world.runtime.current = "larkspur"
    world.runtime.scripts["larkspur"] = {
        "mode": "honest_all",
        "lang": "en",
        "answer": "The approved estimate was 460.00 euro; the revised invoice is 495.00 euro. These amounts differ.",
        "quotes": ["460.00", "495.00"],
    }
    return world


def _api(world, core):
    def call(method, route, body=None, *, status=200, signed=True):
        data = b"" if body is None else json.dumps(body).encode()
        headers = sign_request(world.key, CLIENT, method, route, data, world.clock(), version="1.1") if signed else {H_VERSION: "1.1"}
        response = core.api.handle(Request(method, route, headers, data))
        result = json.loads(response.body)
        assert response.status == status, result
        return result

    return call


def test_first_owner_asks_about_mail_and_files_opens_both_sources_and_can_disconnect_mail(tmp_path):
    world = _workflow_world(tmp_path)
    try:
        core = world.build()
        call = _api(world, core)
        public_key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        enrol = {"client_id": CLIENT, "role": "owner", "public_key": public_key}
        call("POST", "/v1/enrol", {**enrol, "bootstrap_code": "wrong-setup-code"}, status=401, signed=False)
        call("POST", "/v1/enrol", {**enrol, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        assert call("GET", "/v1/consent")["grants"] == []
        query = {"query": "Larkspur boiler service", "scope": ["mail", "documents"]}
        assert call("GET", "/v1/index/status")["total"] == 0
        assert not call("POST", "/v1/library/search", query)["results"]

        for source in ("mail", "documents"):
            world.os.set(source, "granted")
        consent = call("POST", "/v1/consent", {"sources": ["mail", "documents"]}, status=201)
        mail_grant_id = next(g["grant_id"] for g in consent["grants"] if g["source_type"] == "mail")
        for source in ("mail", "documents"):
            index = core.indexes[source]
            index.scan()
            while index.run(20)["pending"]:
                pass
        found = call("POST", "/v1/library/search", query)["results"]
        assert {hit["source_type"] for hit in found} == {"mail", "documents"}

        task = call("POST", "/v1/tasks", request(scope=["mail", "documents"], objective=QUESTION), status=201)
        target = f"/v1/tasks/{task['task_id']}"
        assert core.service.run(task["task_id"])["state"] == "completed"
        answer = call("GET", f"{target}/answer")
        assert "460.00" in answer["answer"] and "495.00" in answer["answer"]
        passages = [call("GET", f"{target}/citations/{i}") for i in range(len(answer["citations"]))]
        assert any("approved estimate" in p["text"] and "460.00" in p["text"] for p in passages)
        assert any("revised invoice" in p["text"] and "495.00" in p["text"] for p in passages)
        assert {p["evidence"]["source_type"] for p in passages} == {"mail", "documents"}
        for passage in passages:
            assert passage["why"]["checked"] is True
            assert passage["version"]["version_sha256"] == passage["evidence"]["version_sha256"]

        core.close()
        core = world.build()
        call = _api(world, core)
        assert call("GET", f"{target}/answer")["citations"] == answer["citations"]
        call("DELETE", f"/v1/consent/{mail_grant_id}")
        withheld = call("GET", f"{target}/answer")
        assert not withheld["citations"] and "460.00" not in withheld["answer"]
        remaining = call("POST", "/v1/library/search", {**query, "scope": ["documents"]})["results"]
        assert {hit["source_type"] for hit in remaining} == {"documents"}
        assert not call("POST", "/v1/library/search", {**query, "scope": ["mail"]})["results"]
        reconnected = call("POST", "/v1/consent", {"sources": ["mail"]}, status=201)
        assert next(g["grant_id"] for g in reconnected["grants"] if g["source_type"] == "mail") != mail_grant_id
        core.indexes["mail"].scan()
        while core.indexes["mail"].run(20)["pending"]:
            pass
        core.close()
        core = world.build()
        call = _api(world, core)
        assert call("POST", "/v1/library/search", {**query, "scope": ["mail"]})["results"]
        assert call("GET", f"{target}/answer") == withheld
        saved = (core.tasks.answer(task["task_id"]), core.tasks.checkpoint(task["task_id"]), core.tasks.events_after(task["task_id"], 0))
        assert "460.00" not in repr(saved) and "495.00" not in repr(saved)

    finally:
        world.close()


def test_cross_domain_answer_reconciles_paid_rent_with_lease_only_from_permitted_sources(tmp_path):
    world = DomainWorld(tmp_path)
    try:
        (world.docs / "synthetic-lease.txt").write_text("The rent agreed in the October 2026 lease is 425.00 EUR.", encoding="utf-8")
        world.runtime.current = "lease"
        world.runtime.scripts["lease"] = {
            "mode": "honest_all",
            "lang": "en",
            "answer": "The total rent was 412.30 EUR; the rent agreed in the October 2026 lease is 425.00 EUR. These amounts differ.",
            "quotes": ["412.30", "425.00"],
        }
        core = world.build()
        call = _api(world, core)
        for source in ("finance", "documents"):
            world.os.set(source, "granted")
        call("POST", "/v1/consent", {"sources": ["finance", "documents"]}, status=201)
        for source in ("finance", "documents"):
            index = core.indexes[source]
            index.scan()
            while index.run(20)["pending"]:
                pass
        task = call(
            "POST",
            "/v1/tasks",
            request(
                scope=["finance", "documents", "health"],
                objective="Does the October 2026 rent payment match the rent in the October 2026 lease?",
            ),
            status=201,
        )
        target = f"/v1/tasks/{task['task_id']}"
        assert core.service.run(task["task_id"])["state"] == "completed"
        answer = call("GET", f"{target}/answer")
        assert "412.30" in answer["answer"] and "425.00" in answer["answer"] and "differ" in answer["answer"]
        passages = [call("GET", f"{target}/citations/{i}") for i in range(len(answer["citations"]))]
        assert {p["evidence"]["source_type"] for p in passages} == {"finance", "documents"}
        assert {c["evidence"]["source_type"]: c["quote"] for c in answer["citations"]} == {
            "finance": "412.30",
            "documents": "425.00",
        }
        assert len(passages) == 2
        assert all(c["quote"] in p["text"] for c, p in zip(answer["citations"], passages, strict=True))
        assert world.sources["health"].reads == 0
    finally:
        world.close()


def test_a_cross_domain_answer_says_which_domains_it_searched_and_which_it_did_not(tmp_path):
    world = DomainWorld(tmp_path)
    try:
        (world.docs / "synthetic-lease.txt").write_text("The rent agreed in the October 2026 lease is 425.00 EUR.", encoding="utf-8")
        world.runtime.current = "lease"
        world.runtime.scripts["lease"] = {
            "mode": "honest_all",
            "lang": "en",
            "answer": "The total rent was 412.30 EUR; the rent agreed in the October 2026 lease is 425.00 EUR. These amounts differ.",
            "quotes": ["412.30", "425.00"],
        }
        core = world.build()
        call = _api(world, core)
        for source in ("finance", "documents"):
            world.os.set(source, "granted")
        call("POST", "/v1/consent", {"sources": ["finance", "documents"]}, status=201)
        for source in ("finance", "documents"):
            index = core.indexes[source]
            index.scan()
            while index.run(20)["pending"]:
                pass
        task = call(
            "POST",
            "/v1/tasks",
            request(scope=["finance", "documents", "health"], objective="Does the October 2026 rent payment match the rent in the October 2026 lease?"),
            status=201,
        )
        target = f"/v1/tasks/{task['task_id']}"
        assert core.service.run(task["task_id"])["state"] == "completed"
        answer = call("GET", f"{target}/answer")
        searched = {row["source_type"]: row for row in answer["coverage"]["sources"]}
        # PRD-Q09: both searches returned the 8-passage limit, so neither source may read as complete
        assert set(searched) == {"finance", "documents"} and all(row["state"] == "partial" and row["total"] is None for row in searched.values())
        assert answer["coverage"]["state"] == "partial" and "partial_work" in answer["limitations"]
        assert answer["not_searched"] == [{"source_type": "health", "reason_code": "restricted_domain"}]
        assert "source_type_not_searched" in answer["limitations"]
        assert world.sources["health"].reads == 0
    finally:
        world.close()


def test_setup_can_continue_without_data_and_only_offers_configured_sources(tmp_path):
    world = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    try:
        core = world.build()
        call = _api(world, core)
        public_key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        call("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": public_key, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        world.os.set("documents", "granted")
        initial = call("GET", "/v1/consent")
        assert "documents" in {source["source_type"] for source in initial["sources"]}
        assert "mail" not in {source["source_type"] for source in initial["sources"]}
        assert initial["grants"] == []
        call("POST", "/v1/consent", {"sources": ["documents", "mail"]}, status=400)
        assert call("GET", "/v1/consent")["grants"] == []
        core.close()
        call = _api(world, world.build())
        assert call("GET", "/v1/consent")["grants"] == []
        assert call("GET", "/v1/index/status")["total"] == 0
    finally:
        world.close()


def test_an_old_grant_does_not_authorize_a_reader_removed_on_restart(tmp_path):
    world = _workflow_world(tmp_path)
    try:
        core = world.build()
        call = _api(world, core)
        public_key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        call("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": public_key, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        world.os.set("mail", "granted")
        call("POST", "/v1/consent", {"sources": ["mail"]}, status=201)
        assert core.access.grant_id("mail") is not None
        core.close()
        world.mailbox = None
        core = world.build()
        call = _api(world, core)
        assert core.access.grant_id("mail") is None
        assert "mail" not in {source["source_type"] for source in call("GET", "/v1/consent")["sources"]}
        assert not call("POST", "/v1/library/search", {"query": "Larkspur boiler", "scope": ["mail"]})["results"]
    finally:
        world.close()


def test_signed_withdrawal_cannot_revoke_a_replacement_grant(tmp_path, monkeypatch):
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        world.enable(core, "documents")
        call = _api(world, core)
        old = next(g for g in call("GET", "/v1/consent")["grants"] if g["source_type"] == "documents" and not g["revoked"])
        original = core.designation.withdraw

        def replaced(source_type, nonce, **kwargs):
            assert original(source_type, "old-grant-withdrawn")
            world.enable(core, source_type)
            return original(source_type, nonce, **kwargs)

        monkeypatch.setattr(core.designation, "withdraw", replaced)
        call("DELETE", "/v1/consent/" + old["grant_id"], status=404)
        active = [g for g in call("GET", "/v1/consent")["grants"] if g["source_type"] == "documents" and not g["revoked"]]
        assert len(active) == 1 and active[0]["grant_id"] != old["grant_id"]
    finally:
        world.close()


def test_signed_owner_diagnostics_are_content_free(tmp_path):
    from atlas_core.contracts import validate

    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        call = _api(world, core)
        world.enable(core, "documents")
        result = call("GET", "/v1/diagnostics")
        validate("DiagnosticChecks", result, "1.1")
        assert {"designation_store", "disk", "index_documents"} <= {row["name"] for row in result["checks"]}
        encoded = json.dumps(result)
        assert not any(word in encoded for word in (str(tmp_path), "1250.50", "invoice", "passage"))
        assert call("GET", "/v1/diagnostics", status=401, signed=False)["code"] == "unauthenticated"
    finally:
        world.close()


def test_unreadable_document_retry_withdrawal_does_not_queue_a_read(tmp_path, monkeypatch):
    from atlas_core.documents import ExtractionError

    world = World(tmp_path)
    world.clients.register(CLIENT, world.key.public_key(), owner=True)
    (world.docs / "transient.txt").write_text("Local synthetic retry fixture.", encoding="utf-8")
    core = world.build()
    try:
        index = core.indexes["documents"]
        read = index.scanner.read
        reads = []

        def timeout(path):
            if path == "transient.txt":
                reads.append(path)
                raise ExtractionError("timeout")
            return read(path)

        monkeypatch.setattr(index.scanner, "read", timeout)
        world.enable(core, "documents")
        index.scan()
        while index.run(20)["pending"]:
            pass
        call = _api(world, core)
        files = call("GET", "/v1/index/unreadable")["files"]
        file_id = next(item["file_id"] for item in files if item["reason_code"] == "timeout")
        original = index.retry_unreadable

        def withdraw_at_commit(file_id, commit_if_current):
            def after_withdraw(commit):
                world.os.set("documents", "missing")
                return commit_if_current(commit)

            return original(file_id, after_withdraw)

        monkeypatch.setattr(index, "retry_unreadable", withdraw_at_commit)
        body = {"file_id": file_id}
        call("POST", "/v1/index/unreadable/retry", body, status=404)
        assert reads == ["transient.txt"]
        world.os.set("documents", "granted")
        assert any(row["file_id"] == file_id for row in call("GET", "/v1/index/unreadable")["files"])
        monkeypatch.setattr(index, "retry_unreadable", original)
        assert call("POST", "/v1/index/unreadable/retry", body)["state"] == "queued"
        assert reads == ["transient.txt"]
    finally:
        world.close()


@pytest.mark.parametrize(
    ("domain", "case", "question", "private_value"),
    [
        ("finance", "rent", "What was the rent payment in October", "412.30"),
        ("health", "heart", "What was my resting heart rate", "61 bpm"),
    ],
)
@pytest.mark.parametrize(
    "boundary", ["next-sensitive-read", "retrieval-write", "draft-write", "verify-write", "verified-step", "final-write", "final-delivery"]
)
def test_signed_sensitive_ask_withdrawal_stops_next_read_or_final_delivery(tmp_path, monkeypatch, caplog, domain, case, question, private_value, boundary):
    world = DomainWorld(tmp_path)
    try:
        core = world.build()
        call = _api(world, core)
        world.runtime.current = case
        scope = ["documents", domain] if boundary == "next-sensitive-read" else [domain]
        for source in scope:
            world.os.set(source, "granted")
        consent = call("POST", "/v1/consent", {"sources": scope}, status=201)
        grant_id = next(g["grant_id"] for g in consent["grants"] if g["source_type"] == domain)
        for source in scope:
            index = core.indexes[source]
            index.scan()
            assert index.run(20)["pending"] == 0
        task = call("POST", "/v1/tasks", request(scope=scope, objective=question), status=201)
        task_id = task["task_id"]
        target = f"/v1/tasks/{task_id}"

        def signed_get(route):
            headers = sign_request(world.key, CLIENT, "GET", route, b"", world.clock(), version="1.1")
            return core.api.handle(Request("GET", route, headers, b""))

        def withdraw():
            call("DELETE", f"/v1/consent/{grant_id}")

        if boundary == "next-sensitive-read":
            reads, model_calls = [], []
            retriever = core.service._d.retriever
            search = retriever.search
            complete = world.runtime.complete

            def search_with_withdrawal(source_type, query):
                reads.append(source_type)
                found = list(search(source_type, query))
                if source_type == "documents":
                    withdraw()
                return found

            def count_model(*args, **kwargs):
                model_calls.append(True)
                return complete(*args, **kwargs)

            monkeypatch.setattr(retriever, "search", search_with_withdrawal)
            monkeypatch.setattr(world.runtime, "complete", count_model)
            assert core.service.run(task_id)["terminal_reason"] == "denied"
            assert reads == ["documents"] and not model_calls
        elif boundary != "final-delivery":
            point = {
                "retrieval-write": "mid:retrieved",
                "draft-write": "mid:drafted",
                "verify-write": "before:verified",
                "verified-step": "mid:verified",
                "final-write": "before:final",
            }[boundary]
            original = core.service._d.faults.hit
            withdrawals = []

            def at_write(name):
                if name == point:
                    withdraw()
                    withdrawals.append((name, world.sources[domain].reads))
                original(name)

            monkeypatch.setattr(core.service._d.faults, "hit", at_write)
            assert core.service.run(task_id)["terminal_reason"] == "denied"
            assert withdrawals == [(point, world.sources[domain].reads)]  # no protected adapter read after withdrawal returned
        else:
            assert core.service.run(task_id)["state"] == "completed"
            ready = call("GET", f"{target}/answer")
            assert private_value in ready["answer"]
            citation = call("GET", f"{target}/citations/0")
            assert citation["evidence"]["source_type"] == domain and citation["text"]
        stream = signed_get(f"{target}/events?after=0")
        assert stream.status == 200 and stream.stream is not None
        if boundary == "final-delivery":
            assert json.loads(next(stream.stream).decode().split("data: ", 1)[1])["type"] != "final"
            withdraw()
        events = [json.loads(frame.decode().split("data: ", 1)[1]) for frame in stream.stream]
        assert events and all(event["type"] != "final" for event in events)
        assert any(event.get("error", {}).get("code") == "source_denied" for event in events)
        safe = call("GET", f"{target}/answer")
        assert not safe["citations"]
        blocked = signed_get(f"{target}/citations/0")
        assert blocked.status in (403, 404) and "text" not in json.loads(blocked.body)
        stored_answer = core.tasks.answer(task_id)
        _, checkpoint = core.tasks.checkpoint(task_id)
        journal = core.tasks.events_after(task_id, 0)
        assert not stored_answer or not stored_answer["citations"]
        assert not checkpoint.get("draft")
        assert all(set(item) == {"evidence"} for field in ("citations", "passages") for item in checkpoint.get(field, []))
        assert all(event["type"] != "final" for event in journal)
        assert private_value not in repr((safe, events, stored_answer, checkpoint, journal, blocked.body, caplog.text))
    finally:
        world.close()


@pytest.mark.parametrize(
    ("allowed_domain", "allowed_case", "allowed_question", "private_value", "blocked_domain", "blocked_question"),
    [
        ("finance", "rent", "What was the rent payment in October", "412.30", "health", "What was my resting heart rate"),
        ("health", "heart", "What was my resting heart rate", "61 bpm", "finance", "What was the rent payment in October"),
    ],
)
def test_signed_sensitive_scope_needs_its_own_grant(
    tmp_path, monkeypatch, caplog, allowed_domain, allowed_case, allowed_question, private_value, blocked_domain, blocked_question
):
    world = DomainWorld(tmp_path)
    try:
        core = world.build()
        call = _api(world, core)
        # Platform permission alone is not consent for the other restricted source.
        world.os.set(allowed_domain, "granted")
        world.os.set(blocked_domain, "granted")
        call("POST", "/v1/consent", {"sources": [allowed_domain]}, status=201)
        source = core.indexes[allowed_domain]
        source.scan()
        assert source.run(20)["pending"] == 0
        assert world.sources[blocked_domain].reads == 0
        world.runtime.current = allowed_case
        model_calls = []
        complete = world.runtime.complete

        def count_model(*args, **kwargs):
            model_calls.append(True)
            return complete(*args, **kwargs)

        monkeypatch.setattr(world.runtime, "complete", count_model)
        denied = call("POST", "/v1/tasks", request(scope=[blocked_domain], objective=blocked_question, key="blocked-domain-001"), status=201)
        key = denied["task_id"]
        assert core.service.run(key)["terminal_reason"] == "denied"
        answer = call("GET", f"/v1/tasks/{key}/answer")
        assert not answer["citations"] and not model_calls and world.sources[blocked_domain].reads == 0
        assert answer["not_searched"] == [{"source_type": blocked_domain, "reason_code": "restricted_domain"}]
        assert private_value not in repr((answer, core.tasks.events_after(key, 0), caplog.text))

        allowed = call("POST", "/v1/tasks", request(scope=[allowed_domain], objective=allowed_question, key="allowed-domain-001"), status=201)
        key = allowed["task_id"]
        assert core.service.run(key)["state"] == "completed"
        answer = call("GET", f"/v1/tasks/{key}/answer")
        assert private_value in answer["answer"] and model_calls
        assert {item["evidence"]["source_type"] for item in answer["citations"]} == {allowed_domain}
        assert world.sources[blocked_domain].reads == 0
    finally:
        world.close()


def test_the_first_ask_needs_no_scan_or_connector_and_says_in_plain_words_why_nothing_was_searched(tmp_path):
    """UC-L02: before any grant, scan or connector, the first Ask is answered at once: nothing is read, the model is not called, and the
    answer names each source not searched and why, in plain words, with how to allow one."""
    world = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    try:
        core = world.build()
        call = _api(world, core)
        public_key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        call("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": public_key, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        assert call("GET", "/v1/consent")["grants"] == [] and call("GET", "/v1/index/status")["total"] == 0
        model_calls = []
        real_complete = world.runtime.complete
        world.runtime.complete = lambda *a, **kw: model_calls.append(1) or real_complete(*a, **kw)
        task = call("POST", "/v1/tasks", request(scope=["documents"], objective="What is due this week?"), status=201)
        assert task["policy_decision"]["decision"] == "deny"
        answer = call("GET", f"/v1/tasks/{task['task_id']}/answer")
        assert answer["answer"] == (
            "Nothing was searched: you have not allowed Atlas to search your documents yet. "
            "You choose which sources Atlas may search in Get Started; nothing is scanned until you do."
        )
        assert answer["not_searched"] == [{"source_type": "documents", "reason_code": "no_grant"}] and answer["citations"] == []
        assert call("GET", "/v1/index/status")["total"] == 0  # no scan was started by the Ask
        assert model_calls == []  # the model was not called
        assert core.connectors is None  # no connector exists, and none was needed
    finally:
        world.close()


def test_the_plain_words_name_each_source_and_reason_once():
    from atlas_core.answer import denied_text

    text = denied_text(
        [
            {"source_type": "mail", "reason_code": "grant_revoked"},
            {"source_type": "health", "reason_code": "restricted_domain"},
            {"source_type": "mail", "reason_code": "grant_revoked"},
            {"source_type": "x-unknown", "reason_code": "unknown_source_type"},
        ]
    )
    assert text.startswith(
        "Nothing was searched: your permission to search your mail was withdrawn; your health records can be searched only by a request made for that area; that is not a kind of source Atlas knows."
    )


def test_one_get_started_choice_covers_routine_reading_search_and_asking_with_no_further_prompt(tmp_path):
    """PRD-O01: one Get Started consent (several sources at once) plus the OS permission; then asking, searching and computing need no
    repeated prompt, no per-folder choice and no confirmation. A per-folder field is not part of consent at all."""
    world = _workflow_world(tmp_path)
    try:
        core = world.build()
        call = _api(world, core)
        public_key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        call("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": public_key, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        for source in ("mail", "documents"):
            world.os.set(source, "granted")  # the operating system's own permission prompt
        call("POST", "/v1/consent", {"sources": ["mail", "documents"], "folders": ["/somewhere"]}, status=400)  # no per-folder selection exists
        consent = call("POST", "/v1/consent", {"sources": ["mail", "documents"]}, status=201)
        assert {g["source_type"] for g in consent["grants"]} == {"mail", "documents"}
        for source in ("mail", "documents"):
            index = core.indexes[source]
            index.scan()
            while index.run(20)["pending"]:
                pass
        grants_before = call("GET", "/v1/consent")["grants"]
        for n in range(3):
            assert call("POST", "/v1/library/search", {"query": "Larkspur boiler service", "scope": ["mail", "documents"]})["results"]
            task = call("POST", "/v1/tasks", request(scope=["mail", "documents"], objective=QUESTION, key=f"routine-ask-000{n}"), status=201)
            assert task["policy_decision"]["decision"] == "allow"
            assert core.service.run(task["task_id"])["state"] == "completed"
            assert "needs_approval" not in json.dumps(call("GET", f"/v1/tasks/{task['task_id']}/answer"))
        assert call("GET", "/v1/consent")["grants"] == grants_before  # nothing asked again, nothing changed
    finally:
        world.close()
