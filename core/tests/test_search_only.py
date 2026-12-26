"""UC-L08 Model unavailable: no cloud fallback, and a useful search-only alternative. When the local model is not available the task still fails with
`model_unavailable` (nothing reads as an answer), and the owner can then ask the signed API 1.1 for what Atlas found for that question in the task's own
sources: the passages with their locators, through the same policy, gated retrieval and final revocation check as a Library search, labelled as no
answer written. Synthetic data only (the evaluation set's invoice); no network."""

from __future__ import annotations

import json

import pytest
from test_client import ClientError, Core

from atlas_core import contracts


@pytest.fixture
def core(tmp_path):
    c = Core(tmp_path)
    yield c
    c.close()


def _failed_for_want_of_a_model(core, client) -> str:
    core.runtime.fail = True
    task_id = client.ask(*core.q("en-total"))
    with pytest.raises(ClientError) as e:
        client.result(task_id)
    assert e.value.code == "model_unavailable"
    assert (client.status(task_id)["state"], client.status(task_id)["terminal_reason"]) == ("failed", "model_unavailable")
    return task_id


def test_a_task_that_failed_because_the_model_was_unavailable_offers_what_atlas_found_with_locators_and_no_answer(core):
    client = core.client(core.serve())
    task_id = _failed_for_want_of_a_model(core, client)
    found = client.search_only(task_id)
    contracts.validate("SearchOnlyResult", found, "1.1")
    assert found["answer_written"] is False and found["reason"] == "model_unavailable"
    assert found["state"] == "results" and found["results"], found
    first = found["results"][0]
    assert first["source_type"] == "documents" and first["locator"]["kind"] == first["locator_kind"]
    assert "1250.50" in " ".join(r["excerpt"] for r in found["results"])  # the passage the owner asked about, found by search, not written by a model
    assert found["coverage"][0]["source_type"] == "documents" and found["coverage"][0]["complete"] is True
    assert all("draft" not in r and "text" not in r for r in found["results"])  # nothing reads as a written answer


def test_the_search_only_alternative_is_revocation_checked_like_library_search(core):
    client = core.client(core.serve())
    task_id = _failed_for_want_of_a_model(core, client)
    core.grants._grants[:] = []  # the owner turned the source off after the task failed
    found = client.search_only(task_id)
    contracts.validate("SearchOnlyResult", found, "1.1")
    assert found == {"answer_written": False, "reason": "model_unavailable", "state": "denied", "results": [], "coverage": []}
    assert "1250.50" not in json.dumps(found)


def test_the_search_only_alternative_is_only_for_a_model_unavailable_failure_and_only_on_api_1_1(core):
    path = core.serve()
    client = core.client(path)
    answered = client.ask(*core.q("en-total"))
    client.result(answered)
    with pytest.raises(ClientError) as done:
        client.search_only(answered)  # a task that was answered has an answer, not a fallback
    assert done.value.code == "conflict"
    task_id = _failed_for_want_of_a_model(core, client)
    with pytest.raises(ClientError) as old:
        core.client(path, version="1.0").search_only(task_id)
    assert old.value.code == "not_found"
    with pytest.raises(ClientError) as unknown:
        client.search_only("no-such-task-0001")
    assert unknown.value.code == "not_found"


def test_the_search_only_alternative_waits_for_the_task_to_finish(tmp_path):
    c = Core(tmp_path, start_worker=False)
    try:
        client = c.client(c.serve())
        c.runtime.fail = True
        task_id = client.ask(*c.q("en-total"))
        with pytest.raises(ClientError) as early:
            client.search_only(task_id)
        assert early.value.code == "conflict"
    finally:
        c.close()
