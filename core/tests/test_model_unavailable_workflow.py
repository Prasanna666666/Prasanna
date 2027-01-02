"""Portable signed search-only fallback on the real encrypted Core."""

import base64

import pytest
from conftest import request
from test_app import World
from test_first_use_workflow import CLIENT, SETUP_CODE, _api

from atlas_core.contracts import validate


@pytest.mark.parametrize("permission_change", ["none", "during_search", "replacement_after_restart", "new_after_restart", "all_replaced", "missing_binding"])
def test_model_unavailable_falls_back_to_permitted_search_not_an_answer(tmp_path, monkeypatch, permission_change):
    world = World(tmp_path, mail=True, durable_clients=True, bootstrap_code=SETUP_CODE)
    try:
        core = world.build()
        public_key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        _api(world, core)(
            "POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": public_key, "bootstrap_code": SETUP_CODE}, status=201, signed=False
        )
        initial = ("documents",) if permission_change == "new_after_restart" else ("documents", "mail")
        world.enable(core, *initial)

        def index_sources(*sources):
            for source in sources:
                index = core.indexes[source]
                index.scan()
                while index.run(20)["pending"]:
                    pass

        index_sources(*initial)
        question, _ = world.question("en-total")
        world.runtime.fail = True
        call = _api(world, core)
        scope = ["documents", "mail"]
        payload = request(scope=scope, objective=question)
        task_id = call("POST", "/v1/tasks", payload, status=201)["task_id"]
        failure = core.service.run(task_id)
        assert failure["terminal_reason"] == "model_unavailable"
        call("GET", f"/v1/tasks/{task_id}/answer", status=409)
        if permission_change == "missing_binding":
            core.service._d.store.note(task_id, {"grant_binding": {}}, world.clock())
        core.close()
        core = world.build()
        call = _api(world, core)
        if permission_change in ("replacement_after_restart", "all_replaced"):
            core.designation.withdraw("documents", "replace-documents-grant")
            if permission_change == "all_replaced":
                core.designation.withdraw("mail", "replace-mail-grant")
            replacement = ("documents", "mail") if permission_change == "all_replaced" else ("documents",)
            world.enable(core, *replacement)
            index_sources(*replacement)
        if permission_change == "new_after_restart":
            world.enable(core, "mail")
            index_sources("mail")
        history = call("POST", "/v1/conversations/search", {"query": question, "view": "active"})["items"]
        (entry,) = history
        assert (entry["task_id"], entry["state"], entry["answer"]) == (task_id, "failed", "none")
        seen = []
        retriever = core.service._d.retriever
        original = type(retriever).search

        def search(self, source_type, query):
            seen.append(source_type)
            found = list(original(self, source_type, query))
            if permission_change == "during_search" and source_type == "documents":
                core.designation.withdraw("documents", "owner-withdraw-during-search")
            return found

        monkeypatch.setattr(type(retriever), "search", search)
        if permission_change == "during_search":
            refused = call("GET", f"/v1/tasks/{task_id}/found", status=403)
            assert seen == ["documents"] and refused["code"] == "source_denied"
            assert not ({"results", "coverage", "answer_written"} & refused.keys())
            return
        found = call("GET", f"/v1/tasks/{task_id}/found")
        validate("SearchOnlyResult", found, "1.1")
        assert found["answer_written"] is False
        if permission_change in ("all_replaced", "missing_binding"):
            assert not seen and found["state"] == "denied" and found["results"] == found["coverage"] == []
        elif permission_change in ("replacement_after_restart", "new_after_restart"):
            original = "mail" if permission_change == "replacement_after_restart" else "documents"
            assert seen == [original]
            assert {row["source_type"] for row in found["results"]} <= {original}
            hidden = next(row for row in found["coverage"] if row["source_type"] != original)
            assert not hidden["complete"] and hidden["total"] == hidden["searched"] == 0
        else:
            assert "1250.50" in " ".join(row["excerpt"] for row in found["results"])
            assert any(row["locator"]["kind"] == row["locator_kind"] for row in found["results"])
    finally:
        world.close()
