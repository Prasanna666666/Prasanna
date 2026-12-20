"""Owner-only original reveal, not an open command or path leaked by Ask."""

import json

import pytest
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.api import Request
from atlas_core.identity import sign_request

ROUTE = "/v1/evidence/reveal-file"


def _answer(world, core):
    ports = _api(world, core)
    world.enable(core, "documents")
    document = world.docs / "private-maple-invoice.txt"
    document.write_text("Atlas Maple invoice AB-15 totals 1050.50 EUR.", encoding="utf-8")
    core.indexes["documents"].scan()
    core.indexes["documents"].run(100)
    world.runtime.current = "maple-reveal"
    world.runtime.scripts["maple-reveal"] = {
        "mode": "honest",
        "lang": "en",
        "answer": "Atlas Maple invoice AB-15 totals 1050.50 EUR.",
        "quote": "1050.50 EUR",
    }
    request = {
        "objective": "What amount is recorded for the Atlas Maple invoice AB-15?",
        "source_scope": ["documents"],
        "budget": {"max_seconds": 30, "max_retries": 0},
        "idempotency_key": "document-reveal-test",
    }
    task = ports("POST", "/v1/tasks", request, status=201)["task_id"]
    core.service.run(task)
    delivered = ports("GET", f"/v1/tasks/{task}/answer")
    assert "private-maple-invoice" not in json.dumps(delivered)
    proof = delivered["citations"][0]["evidence"]
    return document, {"task_id": task, "citation_index": 0, "expected_version": proof["version_sha256"]}


def test_original_is_revealed_for_the_exact_owner_citation_and_never_a_member_or_link(tmp_path):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        document, body = _answer(world, core)
        ports = _api(world, core)
        assert ports("POST", ROUTE, body) == {"path": str(document)}
        raw = json.dumps(body).encode()
        device = sign_request(world.device_key, "phone-device-0001", "POST", ROUTE, raw, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", ROUTE, device, raw)).status == 403
        assert "private-maple-invoice" not in repr(world.lines) if hasattr(world, "lines") else True
        ports("POST", ROUTE, {**body, "expected_version": "a" * 64}, status=409)
        unchanged_copy = tmp_path / "outside-documents.txt"
        unchanged_copy.write_bytes(document.read_bytes())
        document.unlink()
        document.symlink_to(unchanged_copy)
        ports("POST", ROUTE, body, status=403)
    finally:
        world.close()


def test_a_withdrawal_during_reveal_hides_even_the_original_path(tmp_path, monkeypatch):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        _, body = _answer(world, core)
        source = core.indexes["documents"]
        original = source.reveal_path

        def disappear(source_id, version):
            candidate = original(source_id, version)
            core.designation.withdraw("documents", "withdraw-during-owner-reveal")
            return candidate

        monkeypatch.setattr(source, "reveal_path", disappear)
        refused = _api(world, core)("POST", ROUTE, body, status=403)
        assert "path" not in refused
    finally:
        world.close()


@pytest.mark.xfail(
    strict=True,
    reason="OPEN (AUDIT_2026-12-20 finding 17): a status claim ('is paid') that the source contradicts is flagged only as partially_verified, with no named limitation",
)
def test_signed_ask_does_not_confirm_paid_status_from_a_same_amount_unpaid_invoice(tmp_path):
    world = OpsWorld(tmp_path)
    try:
        core = world.build()
        ports = _api(world, core)
        world.enable(core, "documents")
        document = world.docs / "synthetic-invoice.txt"
        document.write_text("Atlas Maple invoice AB-15 is unpaid. The total is 1050.50 EUR.", encoding="utf-8")
        core.indexes["documents"].scan()
        core.indexes["documents"].run(100)
        world.runtime.current = "maple-status"
        world.runtime.scripts["maple-status"] = {
            "mode": "honest",
            "lang": "en",
            "answer": "Atlas Maple invoice AB-15 is paid. The total is 1050.50 EUR.",
            "quote": "1050.50 EUR",
        }
        request = {
            "objective": "Was Atlas Maple invoice AB-15 paid?",
            "source_scope": ["documents"],
            "budget": {"max_seconds": 30, "max_retries": 0},
            "idempotency_key": "test-invoice-payment-status",
        }
        task = ports("POST", "/v1/tasks", request, status=201)["task_id"]
        core.service.run(task)
        result = ports("GET", f"/v1/tasks/{task}/answer")
        assert result["verification"]["status"] == "partially_verified"
        assert result["verification"]["unproven_figures"] == []
        assert result["citations"] and "partial_work" in result["limitations"]
        assert "status_unproven" in result["limitations"]  # proposed code: a status claim that contradicts the source is named, as figures are (figures_unproven)
    finally:
        world.close()
