"""The Library: search through the same policy and retrieval path as a question, one result per source, and the coverage of each source so an incomplete index is never shown as a complete search."""

from __future__ import annotations

import pytest
from test_app import World
from test_client import atlas_client

pytestmark = pytest.mark.criterion(10)


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path, mail=True)
    w.clients.register("client-mac-0001", w.key.public_key(), owner=True)
    yield w
    w.close()


def test_a_search_over_an_enabled_source_returns_one_titled_result_per_source_with_its_coverage(world):
    core = world.build()
    core.start()
    world.enable(core, "documents")
    world.wait_indexed(core)
    out = world.client().library_search("total due invoice", ["documents"])
    assert out["state"] == "results" and 1 <= len(out["results"]) <= 20
    first = out["results"][0]
    assert first["source_type"] == "documents" and first["title"] and "1250.50" in " ".join(r["excerpt"] for r in out["results"])
    assert len({r["source_id"] for r in out["results"]}) == len(out["results"])  # one entry per source
    assert out["coverage"][0]["source_type"] == "documents" and out["coverage"][0]["complete"] is True and out["coverage"][0]["total"] > 0


def test_nothing_is_searched_without_a_current_grant(world):
    core = world.build()
    core.start()
    out = world.client().library_search("total due", ["documents"])
    assert out == {"state": "denied", "results": [], "coverage": []} and core.indexes["documents"].coverage()["total"] == 0


def test_a_search_with_no_matches_says_so_and_an_incomplete_index_is_never_presented_as_complete(world):
    core = world.build()
    core.start()
    world.enable(core, "documents")
    world.wait_indexed(core)
    assert world.client().library_search("zzzunmatchedwordzzz", ["documents"])["state"] == "no_results"
    # Block the real background maintenance round while observing the paused index.
    with core._maintenance_lock:
        core.indexes["documents"].pause_growth("disk_pressure")
        partial = world.client().library_search("zzzunmatchedwordzzz", ["documents"])
        assert partial["state"] == "partial_no_results" and partial["coverage"][0]["complete"] is False


def test_signed_library_search_distinguishes_paused_coverage_before_it_resumes(world):
    from test_first_use_workflow import _api

    core = world.build()
    world.enable(core, "documents")
    index = core.indexes["documents"]
    index.scan()
    while index.run(20)["pending"]:
        pass
    call = _api(world, core)
    miss = {"query": "zzzunmatchedwordzzz", "scope": ["documents"]}
    assert call("POST", "/v1/library/search", miss)["state"] == "no_results"
    index.pause_growth("disk_pressure")
    partial = call("POST", "/v1/library/search", miss)
    assert partial["state"] == "partial_no_results" and partial["results"] == [] and partial["coverage"][0]["complete"] is False
    index.run(20)
    recovered = call("POST", "/v1/library/search", miss)
    assert recovered["state"] == "no_results" and recovered["coverage"][0]["complete"] is True


def test_a_malformed_search_is_refused_and_titles_and_excerpts_are_single_clean_lines(world):
    core = world.build()
    core.start()
    world.enable(core, "documents")
    world.wait_indexed(core)
    client = world.client()
    for bad in ({"query": "", "scope": ["documents"]}, {"query": "x", "scope": []}, {"query": "x", "scope": ["Documents; DROP"]}):
        with pytest.raises(atlas_client.ClientError) as e:
            client._json("POST", "/v1/library/search", bad)
        assert e.value.code == "invalid_request"
    for r in client.library_search("invoice", ["documents"])["results"]:
        assert "\n" not in r["title"] + r["excerpt"] and len(r["excerpt"]) <= 300 and len(r["title"]) <= 120


def test_signed_library_and_settings_disclose_document_listing_limit_and_clear_it_when_scope_is_read(world):
    from test_first_use_workflow import _api

    (world.docs / "00-first.txt").write_text("northern orchid greenhouse")
    (world.docs / "zz-last.txt").write_text("southern daffodil meadow")
    core = world.build()
    world.enable(core, "documents")
    index = core.indexes["documents"]
    cap = index.scanner._max_files
    index.scanner._max_files = 1
    index.scan()
    while index.run(20)["pending"]:
        pass

    signed = _api(world, core)
    status = signed("GET", "/v1/index/status")
    assert status["state"] == "needs_attention"
    assert status["sources"][0]["coverage_limited"] is True and status["sources"][0]["listing_limit"] == 1

    def search(query):
        return signed("POST", "/v1/library/search", {"query": query, "scope": ["documents"]})

    hit = search("orchid greenhouse")
    assert hit["state"] == "partial" and hit["results"]
    assert hit["coverage"] == [{"source_type": "documents", "total": 1, "searched": 1, "complete": False, "coverage_limited": True, "listing_limit": 1}]
    miss = search("daffodil meadow")
    assert miss["state"] == "partial_no_results" and miss["results"] == [] and miss["coverage"] == hit["coverage"]
    index.scanner._max_files = cap
    index.scan()
    while index.run(20)["pending"]:
        pass
    recovered = search("daffodil meadow")
    assert recovered["state"] == "results"
    assert recovered["coverage"][0]["complete"] is True and "coverage_limited" not in recovered["coverage"][0]


def test_revoking_during_coverage_hides_a_previously_read_index_limit(world, monkeypatch):
    from test_first_use_workflow import _api

    core = world.build()
    world.enable(core, "documents", "mail")
    index = core.indexes["documents"]
    index.scanner._max_files = 1
    index.scan()
    provider = core.service._d.coverage["documents"]

    def revoke_during_report():
        report = provider()
        assert report["coverage_limited"]
        core.designation.withdraw("documents", "revoke-during-limit-report")
        return report

    monkeypatch.setitem(core.service._d.coverage, "documents", revoke_during_report)
    result = _api(world, core)("POST", "/v1/library/search", {"query": "generic document fixture", "scope": ["documents", "mail"]})
    assert result["coverage"][0] == {"source_type": "documents", "total": 0, "searched": 0, "complete": False}
    assert not any(row["source_type"] == "documents" for row in result["results"])


def test_signed_model_fallback_discloses_the_same_listing_boundary(world):
    from conftest import request
    from test_first_use_workflow import _api

    (world.docs / "00-first.txt").write_text("northern orchid greenhouse")
    core = world.build()
    world.enable(core, "documents")
    index = core.indexes["documents"]
    index.scanner._max_files = 1
    index.scan()
    while index.run(20)["pending"]:
        pass
    world.runtime.fail = True
    signed = _api(world, core)
    task = signed("POST", "/v1/tasks", request(scope=["documents"], objective="orchid greenhouse"), status=201)
    identity = task["task_id"]
    assert core.service.run(identity)["terminal_reason"] == "model_unavailable"
    result = signed("GET", f"/v1/tasks/{identity}/found")
    assert result["answer_written"] is False
    assert result["state"] == "partial" and result["results"]
    assert result["coverage"] == [{"source_type": "documents", "total": 1, "searched": 1, "complete": False, "coverage_limited": True, "listing_limit": 1}]


def test_bounded_document_index_still_reports_that_discovered_updates_are_queued(world, monkeypatch):
    from test_first_use_workflow import _api

    from atlas_core.coverage import build_coverage

    core = world.build()
    world.enable(core, "documents")
    index = core.indexes["documents"]
    report = {
        **index.coverage(),
        "scan_complete": False,
        "coverage_limited": True,
        "pending": 0,
        "paused": None,
        "arrivals_queued": 1,
    }
    monkeypatch.setattr(index, "coverage", lambda: report)
    status = _api(world, core)("GET", "/v1/index/status")
    assert status["state"] == "building"
    assert status["sources"][0]["coverage_limited"] is True
    aggregate = build_coverage(["documents"], {"documents": index.coverage}, world.clock())
    assert aggregate["state"] == "indexing" and aggregate["sources"][0]["total"] is None


def test_index_status_withholds_folder_limit_if_the_signed_owner_is_revoked_during_read(world, monkeypatch):
    from test_first_use_workflow import CLIENT, _api

    core = world.build()
    world.enable(core, "documents")
    index = core.indexes["documents"]
    index.scanner._max_files = 1
    index.scan()
    inspect = core.api._consent.index_status

    def revoke_after_read():
        checked = inspect()
        assert checked["sources"][0]["listing_limit"] == 1
        core.clients.revoke(CLIENT)
        return checked

    monkeypatch.setattr(core.api._consent, "index_status", revoke_after_read)
    result = _api(world, core)("GET", "/v1/index/status", status=403)
    assert result["code"] == "forbidden" and "sources" not in result and "listing_limit" not in result
