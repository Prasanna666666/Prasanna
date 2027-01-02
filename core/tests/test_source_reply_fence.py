"""Portable signed delivery races: a source loses access after a response is serialized."""

import base64

import pytest
from conftest import request
from test_first_use_workflow import CLIENT, QUESTION, SETUP_CODE, _api, _workflow_world


@pytest.mark.parametrize("kind", ["answer", "citation", "library", "stream"])
def test_a_revocation_inside_final_serialization_cannot_deliver_private_data(tmp_path, monkeypatch, kind):
    world = _workflow_world(tmp_path)
    try:
        core = world.build()
        invoke = _api(world, core)
        public = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        invoke("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": public, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        for source in ("mail", "documents"):
            world.os.set(source, "granted")
        invoke("POST", "/v1/consent", {"sources": ["mail", "documents"]}, status=201)
        for source in ("mail", "documents"):
            index = core.indexes[source]
            index.scan()
            index.run(20)
        record = invoke("POST", "/v1/tasks", request(scope=["mail", "documents"], objective=QUESTION), status=201)
        task = record["task_id"]
        route = f"/v1/tasks/{task}"
        assert core.service.run(task)["state"] == "completed"
        answer = invoke("GET", route + "/answer")
        assert "460.00" in answer["answer"] and "495.00" in answer["answer"]
        position = next(i for i, cite in enumerate(answer["citations"]) if cite["evidence"]["source_type"] == "mail")
        called = []

        def revoke_once():
            if not called:
                called.append(True)
                core.designation.withdraw("mail", "fixture-final-serialization-revocation")

        if kind == "stream":
            from atlas_core import api

            original = api.json.dumps

            def encode(value, *args, **kwargs):
                data = original(value, *args, **kwargs)
                if isinstance(value, dict) and value.get("type") == "final":
                    assert "460.00" in data
                    revoke_once()
                return data

            monkeypatch.setattr(api.json, "dumps", encode)
            frames = b"".join(core.api._follow(task, 0, "1.1", CLIENT))
            assert called and b"460.00" not in frames and b"source_denied" in frames
            return

        targets = {
            "answer": ("GET", route + "/answer", None, "AnswerEnvelope"),
            "citation": ("GET", route + f"/citations/{position}", None, "PassageText"),
            "library": ("POST", "/v1/library/search", {"query": "Larkspur boiler", "scope": ["mail", "documents"]}, "LibraryResult"),
        }
        method, path, body, guarded_contract = targets[kind]
        original_reply = core.api._reply

        def serialize(status, value, contract, version="1.0"):
            response = original_reply(status, value, contract, version)
            if contract == guarded_contract and not called:
                if kind == "library":
                    assert any(row["source_type"] == "mail" for row in value["results"])
                else:
                    assert b"460.00" in response.body
                revoke_once()
            return response

        monkeypatch.setattr(core.api, "_reply", serialize)
        refusal = invoke(method, path, body, status=200 if kind == "library" else 403)
        assert called and "460.00" not in repr(refusal)
        if kind == "library":
            assert refusal["state"] == "partial_no_results" and refusal["results"] == []
            assert all(not row["complete"] and row["searched"] == 0 for row in refusal["coverage"])
        else:
            assert refusal["code"] == "source_denied"
    finally:
        world.close()


def test_unreadable_pages_cover_each_selected_source_and_never_resurrect_a_revoked_result(tmp_path, monkeypatch):
    from atlas_core import consent
    from atlas_core.mail import InMemoryMailbox

    monkeypatch.setattr(consent, "UNREADABLE_PAGE_SIZE", 2)
    world = _workflow_world(tmp_path)
    try:
        for path in world.docs.glob("*"):
            path.unlink()  # only synthetic World fixtures
        for index in range(5):
            (world.docs / f"private-{index}.unknown").write_text("PRIVATE BODY", encoding="utf-8")
        world.mailbox = InMemoryMailbox(
            [
                {
                    "message_id": f"synthetic-{index}@example.invalid",
                    "date": f"2026-03-1{index}T09:30:00+00:00",
                    "subject": "PRIVATE SUBJECT",
                    "body": "PRIVATE BODY",
                }
                for index in range(5)
            ]
        )  # missing sender marks these synthetic bodies malformed
        core = world.build()
        invoke = _api(world, core)
        public = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        invoke("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": public, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        for source in ("mail", "documents"):
            world.os.set(source, "granted")
        invoke("POST", "/v1/consent", {"sources": ["mail", "documents"]}, status=201)
        for source in ("mail", "documents"):
            index = core.indexes[source]
            index.scan()
            index.run(20)
        route = "/v1/index/unreadable/page"
        pages = {}
        for source, reason in (("mail", "corrupt"), ("documents", "unsupported_format")):
            query = {"source_type": source}
            first = invoke("POST", route, query)
            assert first["total"] == 5 and first["offset"] == 0 and first["previous"] is None
            second = invoke("POST", route, query | {"cursor": first["next"]})
            last = invoke("POST", route, query | {"cursor": second["next"]})
            assert last["offset"] == 4 and len(last["files"]) == 1 and last["next"] is None
            rows = first["files"] + second["files"] + last["files"]
            assert len({row["file_id"] for row in rows}) == 5
            assert all(row["reason_code"] == reason and row["source_type"] == source for row in rows)
            assert "PRIVATE" not in repr(rows) and "synthetic-" not in repr(rows) and "private-" not in repr(rows)
            pages[source] = first
        invoke("POST", route, {"source_type": "mail", "cursor": pages["documents"]["next"]}, status=409)
        (world.docs / "a-new.unknown").write_text("another source", encoding="utf-8")
        core.indexes["documents"].scan()
        invoke("POST", route, {"source_type": "documents", "cursor": pages["documents"]["next"]}, status=409)
        core.designation.withdraw("mail", "fixture-triage-grant-revoked")
        clear = invoke("POST", route, {"source_type": "mail", "cursor": pages["mail"]["next"]}, status=403)
        assert "files" not in clear and "total" not in clear
        assert (world.docs / "private-4.unknown").read_text() == "PRIVATE BODY"
    finally:
        world.close()


def test_owner_can_choose_a_bounded_document_budget_without_truncating_or_altering_originals(tmp_path, monkeypatch):
    from atlas_core import documents

    monkeypatch.setattr(documents, "MIN_SCAN_FILES", 100)
    world = _workflow_world(tmp_path)
    try:
        for path in world.docs.glob("*"):
            path.unlink()  # only synthetic World fixtures
        for index in range(102):
            (world.docs / f"private-{index:03d}.txt").write_text("Synthetic owner record.", encoding="utf-8")
        core = world.build()
        invoke = _api(world, core)
        public = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        invoke("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": public, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        path = "/v1/index/document-budget"
        invoke("GET", path, status=403)
        world.os.set("documents", "granted")
        invoke("POST", "/v1/consent", {"sources": ["documents"]}, status=201)
        grant_id = core.access.grant_id("documents")
        assert grant_id is not None
        record = invoke("GET", path)
        assert record["limit"] == record["maximum"] == 20000 and record["minimum"] == 100
        invoke("POST", path, {"limit": 20001, "grant_id": grant_id}, status=400)
        queued = invoke("POST", path, {"limit": 100, "grant_id": grant_id})
        assert queued["limit"] == 100 and queued["refresh_pending"]
        index = core.indexes["documents"]
        index.scan()
        index.run(200)
        report = index.coverage()
        assert report["total"] == report["searched"] == report["listing_limit"] == 100 and not report["complete"]
        assert (world.docs / "private-101.txt").read_text() == "Synthetic owner record."
        assert core.close()
        core = world.build()
        invoke = _api(world, core)
        assert invoke("GET", path)["limit"] == 100
        assert invoke("POST", path, {"limit": 20000, "grant_id": grant_id})["refresh_pending"]
        index = core.indexes["documents"]
        index.watch_arrivals()
        index.run(200)
        assert index.coverage()["complete"] and index.coverage()["searched"] == 102
        core.designation.withdraw("documents", "fixture-budget-revoked")
        invoke("POST", path, {"limit": 100, "grant_id": grant_id}, status=403)
        assert index.scanner.file_limit == documents.MAX_FILES
        invoke("POST", "/v1/consent", {"sources": ["documents"]}, status=201)
        assert core.access.grant_id("documents") != grant_id
        invoke("POST", path, {"limit": 100, "grant_id": grant_id}, status=403)
        assert invoke("GET", path)["limit"] == 20000
        assert len(list(world.docs.glob("*.txt"))) == 102
    finally:
        world.close()


def test_directory_listing_guard_reports_partial_without_pretending_to_have_read_contents(tmp_path, monkeypatch):
    from atlas_core import documents

    root = tmp_path / "large"
    root.mkdir()
    for name in ("left.txt", "center.txt", "right.txt"):
        (root / name).write_text("Synthetic owner record.", encoding="utf-8")
    monkeypatch.setattr(documents, "MAX_DIRECTORY_ENTRIES", 2)
    scanner = documents.Scanner(root, guard=lambda: None)
    assert scanner.walk() == ([], True)
    assert len(list(root.glob("*.txt"))) == 3


def test_owner_moves_the_documents_folder_without_a_restart_and_only_the_new_folder_is_answered(tmp_path):
    """Settings: changing the documents folder takes effect at once. Owner only; refused for a missing folder; old text is never answered."""
    world = _workflow_world(tmp_path)
    try:
        core = world.build()
        invoke = _api(world, core)
        public = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        invoke("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": public, "bootstrap_code": SETUP_CODE}, status=201, signed=False)
        path = "/v1/index/documents-folder"
        new = tmp_path / "new-docs"
        new.mkdir()
        (new / "fresh.txt").write_text("The new folder says TULIP.", encoding="utf-8")
        invoke("POST", path, {"folder": str(new)}, status=403)  # not yet an owner-permitted source
        world.os.set("documents", "granted")
        invoke("POST", "/v1/consent", {"sources": ["documents"]}, status=201)
        invoke("POST", path, {"folder": str(tmp_path / "missing")}, status=400)
        invoke("POST", path, {"folder": ""}, status=400)
        invoke("POST", path, {"folder": str(new)})
        index = core.indexes["documents"]
        assert index.scanner.root == new.resolve()
        index.scan()
        index.run(200)
        hits = list(index.search("documents", "tulip"))
        assert hits and all("TULIP" in h["text"] for h in hits)
    finally:
        world.close()
