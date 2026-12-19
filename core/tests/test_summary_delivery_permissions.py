"""Portable MAC-15 proof through the signed API, with real grant withdrawal in the Core."""

from __future__ import annotations

import json

import pytest
from test_domains import DomainWorld

from atlas_core import service
from atlas_core.api import Request
from atlas_core.contracts import validate
from atlas_core.identity import sign_request

CLIENT = "client-mac-0001"


@pytest.mark.parametrize(
    ("domain", "boundary", "empty"),
    [
        ("finance", "read", False),
        ("health", "read", False),
        ("finance", "calculation", False),
        ("finance", "calculation", True),
        ("health", "calculation", False),
    ],
)
def test_signed_summary_withholds_all_counts_and_figures_if_access_ends_before_delivery(tmp_path, monkeypatch, domain, boundary, empty):
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        world.enable(core, domain)
        route = f"/v1/{domain}/summary"
        contract = "FinanceSummary" if domain == "finance" else "HealthSummary"

        def get(status=200):
            headers = sign_request(world.key, CLIENT, "GET", route, b"", world.clock(), version="1.1")
            reply = core.api.handle(Request("GET", route, headers))
            assert reply.status == status
            payload = json.loads(reply.body)
            if status == 200:
                validate(contract, payload, "1.1")
            else:
                assert set(payload) == {"code", "message", "retryable"}
            return payload

        before = get()
        assert before["state"] == "ready"
        assert before.get("latest") is not None if domain == "finance" else bool(before["measures"])
        target = core.service._d if boundary == "read" else service
        attr = f"{domain}_records" if boundary == "read" else ("by_month" if domain == "finance" else "summarise")
        original = getattr(target, attr)

        def finish_then_withdraw(*args, **kwargs):
            result = original(*args, **kwargs)
            core.designation.withdraw(domain, f"withdraw-{domain}-before-delivery")
            return {} if empty else result

        monkeypatch.setattr(target, attr, finish_then_withdraw)
        withheld = get(status=403)
        assert withheld["code"] == "source_denied"
        assert not ({"transaction_count", "latest", "measures", "months", "by_category", "categories"} & withheld.keys())
    finally:
        world.close()


def test_paired_signature_probe_does_not_read_restricted_index_status(tmp_path, monkeypatch):
    world = DomainWorld(tmp_path)
    world.clients.register("phone-device-0001", world.key.public_key())
    core = world.build()
    try:
        world.enable(core, "health", "finance")
        original = core.consent.index_status
        calls = []

        def observed():
            calls.append(True)
            return original()

        monkeypatch.setattr(core.consent, "index_status", observed)
        route = "/v1/index/status"

        def reply(client):
            signed = sign_request(world.key, client, "GET", route, b"", world.clock(), version="1.1")
            return core.api.handle(Request("GET", route, signed))

        probe = reply("phone-device-0001")
        assert probe.status == 200 and json.loads(probe.body)["sources"] == []
        assert not calls
        owner_status = reply(CLIENT)
        assert owner_status.status == 200 and calls == [True]
        assert {row["source_type"] for row in json.loads(owner_status.body)["sources"]} >= {"finance", "health"}
    finally:
        world.close()


def test_signed_consent_reports_platform_loss_not_owner_withdrawal_without_prompting(tmp_path):
    world = DomainWorld(tmp_path)
    core = world.build()
    try:
        prompts = []
        core.consent._requester = prompts.append
        world.enable(core, "documents", "finance")
        path = "/v1/consent"

        def get():
            headers = sign_request(world.key, CLIENT, "GET", path, b"", world.clock(), version="1.1")
            reply = core.api.handle(Request("GET", path, headers))
            assert reply.status == 200
            value = json.loads(reply.body)
            validate("ConsentState", value, "1.1")
            return value

        before = get()
        grant = next(row["grant_id"] for row in before["grants"] if row["source_type"] == "documents")
        world.os.set("documents", "missing")
        core.designation.withdraw("finance", "explicit-owner-withdrawal")
        after = get()
        states = {row["source_type"]: row for row in after["sources"]}
        assert states["documents"]["system_revocation_id"] == grant
        assert "system_revocation_id" not in states["finance"] and not prompts
        world.enable(core, "documents")
        fresh = get()
        assert "system_revocation_id" not in next(row for row in fresh["sources"] if row["source_type"] == "documents")
    finally:
        world.close()


def test_access_history_distinguishes_owner_withdrawal_from_platform_loss_without_grant_ids(tmp_path):
    world = DomainWorld(tmp_path)
    world.clients.register("phone-device-0001", world.key.public_key())
    core = world.build()
    try:
        world.enable(core, "documents", "finance")
        documents_id = core.access.grant_id("documents")
        finance_id = core.access.grant_id("finance")
        assert documents_id and finance_id
        world.os.set("documents", "missing")
        assert core.access.grant_id("documents") is None
        core.designation.withdraw("finance", "withdraw-for-owner-history")
        route = "/v1/consent/history"

        def get(client):
            signed = sign_request(world.key, client, "GET", route, b"", world.clock(), version="1.1")
            return core.api.handle(Request("GET", route, signed))

        assert get("phone-device-0001").status == 403
        reply = get(CLIENT)
        history = json.loads(reply.body)
        assert reply.status == 200 and history["has_earlier"] is False
        validate("SourceAccessHistory", history, "1.1")
        events = {(row["source_type"], row["event"]) for row in history["entries"]}
        assert {("documents", "system_withdrawal"), ("finance", "withdrawn"), ("finance", "cache_cleared")} <= events
        assert all(set(row) == {"id", "at", "source_type", "event"} for row in history["entries"])
        assert documents_id not in repr(history) and finance_id not in repr(history)
    finally:
        world.close()
