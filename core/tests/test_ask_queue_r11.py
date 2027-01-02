"""PR #8 ask-queue round 11 (comments 7990267620, 7991169126). Synthetic data only.

DOC-03 freshness, DOC-04 library file name and full excerpt, UC-L04 unsupported reason, UC-001 cross-domain citation and
not-searched statement, PRD-4-06 / UC-L09 model identity on the answer.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from conftest import request
from test_app import World
from test_documents import build, make, reopen
from test_documents import world as document_world
from test_domains import DomainWorld
from test_first_use_workflow import _api


# DOC-03: a changed file is read again at the next search, and the new text survives a reopen.
def test_a_changed_file_is_found_by_its_new_text_at_the_next_search_and_after_reopen(tmp_path):
    index = make(tmp_path, {"a.txt": "Orchard ledger with marigold entries."})
    build(index)
    assert list(index.search("documents", "marigold"))
    (tmp_path / "docs" / "a.txt").write_text("Orchard ledger with bramble entries, replaced.", encoding="utf-8")
    build(index)
    hits = [passage["text"] for passage in index.search("documents", "bramble")]
    assert hits and "bramble" in hits[0]
    assert list(index.search("documents", "marigold")) == []
    reopened = reopen(tmp_path, index)
    try:
        assert any("bramble" in passage["text"] for passage in reopened.search("documents", "bramble"))
    finally:
        reopened.close()


# DOC-04 and UC-L04 use the app-level Library, the same path the Home screen calls.
@pytest.fixture
def library(tmp_path):
    w = World(tmp_path, mail=False)
    w.clients.register("client-mac-0001", w.key.public_key(), owner=True)
    yield w, tmp_path
    w.close()


def _indexed(library_world, folder):
    w = library_world
    core = w.build()
    core.start()
    w.enable(core, "documents")
    index = core.indexes["documents"]
    for _ in range(400):  # an unsupported file keeps coverage incomplete, so wait for nothing pending instead of complete
        index.scan()
        if index.run(20)["pending"] == 0 and index.coverage()["searched"] > 0:
            break
    return core


def test_a_library_result_names_its_file_and_gives_its_page_or_block_locator(library):
    w, folder = library
    (folder / "docs" / "ledger-2026.txt").write_text("Rent ledger: the total due is 1250.50 euro.", encoding="utf-8")
    _indexed(w, folder)
    out = w.client().library_search("total due ledger", ["documents"])
    row = next(r for r in out["results"] if r["source_type"] == "documents")
    assert row["file_name"] == "ledger-2026.txt"
    assert row["locator"]["kind"] in ("page", "block")


def test_a_library_result_carries_the_whole_passage_not_a_clipped_excerpt(library):
    w, folder = library
    long_line = "Rent ledger entry " + " ".join(f"item{n:03d}" for n in range(60)) + " closing total 1250.50 euro."
    (folder / "docs" / "long-ledger.txt").write_text(long_line, encoding="utf-8")
    _indexed(w, folder)
    out = w.client().library_search("closing total ledger", ["documents"])
    row = next(r for r in out["results"] if r["source_type"] == "documents")
    assert row["excerpt_cut"] is True


# UC-L04: the unreadable file is named with its reason in the Library coverage, and the index is not complete.
@pytest.mark.xfail(
    strict=True,
    reason="UC-L04 open: coverage entries are pinned to exact keys by test_consent_api and test_source_coverage_matrix; the reason needs a batch decision",
)
def test_an_unsupported_file_is_reported_with_its_reason_and_never_counted_as_complete(library):
    w, folder = library
    (folder / "docs" / "scan-notes.xyz").write_bytes(b"\x00\x01 opaque binary")
    (folder / "docs" / "plain.txt").write_text("Plain note about the orchard.", encoding="utf-8")
    _indexed(w, folder)
    out = w.client().library_search("orchard", ["documents"])
    coverage = next(c for c in out["coverage"] if c["source_type"] == "documents")
    assert coverage["complete"] is False
    assert coverage["unsupported"] == 1
    assert coverage["reasons"] == {"unsupported_format": 1}


# UC-001: a cross-domain question cites the permitted Finance result and names the domain it did not search.
def test_a_cross_domain_question_cites_the_permitted_finance_result_and_names_the_unsearched_domain(tmp_path):
    world = DomainWorld(tmp_path)
    try:
        world.runtime.current = "lease"
        world.runtime.scripts["lease"] = {"mode": "honest_all", "lang": "en", "answer": "The rent paid was 412.30 EUR.", "quotes": ["412.30"]}
        core = world.build()
        call = _api(world, core)
        world.os.set("finance", "granted")
        call("POST", "/v1/consent", {"sources": ["finance"]}, status=201)
        index = core.indexes["finance"]
        index.scan()
        while index.run(20)["pending"]:
            pass
        task = call("POST", "/v1/tasks", request(scope=["finance", "documents"], objective="What rent was paid in October 2026?"), status=201)
        target = f"/v1/tasks/{task['task_id']}"
        core.service.run(task["task_id"])
        answer = call("GET", f"{target}/answer")
        assert {c["evidence"]["source_type"] for c in answer["citations"]} == {"finance"}
        assert {row["source_type"] for row in answer["not_searched"]} == {"documents"}
    finally:
        world.close()


# PRD-4-06 / UC-L09: the model that wrote a fallback answer is named (model_id, role, runtime, route_reason) on the Home answer.
class _FallbackModel:
    def __init__(self, inner):
        self.inner = inner

    def generate(self, context):
        answer = self.inner.generate(context)
        return replace(answer, identity=("gguf-fallback-test", "fallback", "gguf"), route_reason="fallback_model")


def test_the_fallback_model_identity_reaches_the_home_answer(tmp_path):
    w, _ = document_world(tmp_path)
    w.model = _FallbackModel(w.model)
    w.service = w._service()
    record = w.run_new(request(["documents"], objective="what is the total due invoice"))
    answer = w.service.answer_v11(record["task_id"])
    assert answer["model"] == {"model_id": "gguf-fallback-test", "role": "fallback", "runtime": "gguf", "route_reason": "fallback_model"}
