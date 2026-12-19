"""Unusual-spend notices use one Finance grant and never return a transaction's content."""

import json
from datetime import UTC, datetime, timedelta

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_domains import DomainWorld, fin
from test_first_use_workflow import _api

from atlas_core.api import Request
from atlas_core.identity import sign_request
from atlas_core.records import InMemoryRecords

DATA = [
    fin("fixture-small-a", "2026-12-01", "10.00", "household"),
    fin("fixture-small-b", "2026-12-02", "11.00", "household"),
    fin("fixture-small-c", "2026-12-03", "12.00", "household"),
    fin("fixture-old-anomaly", "2026-12-04", "90.00", "household", merchant="old-payee"),
    fin("fixture-new-anomaly", "2026-12-14", "987.65", "household", merchant="private-payee"),
]


def test_owner_only_finance_watcher_offers_one_recent_notice_and_hides_it_after_withdrawal(tmp_path):
    world = DomainWorld(tmp_path)
    world.clock.now = datetime(2026, 12, 14, 11, tzinfo=UTC)
    world.sources["finance"] = InMemoryRecords("finance", DATA)
    core = world.build()
    try:
        signed = _api(world, core)
        assert core.watch() == 0 and signed("GET", "/v1/notifications")["notifications"] == []
        world.enable(core, "finance")
        assert core.watch() == 1
        listed = signed("GET", "/v1/notifications")
        phone = "client-phone-0001"
        phone_key = Ed25519PrivateKey.generate()
        world.clients.register(phone, phone_key.public_key(), owner=False)
        route = "/v1/notifications"
        headers = sign_request(phone_key, phone, "GET", route, b"", world.clock(), version="1.1")
        assert core.api.handle(Request("GET", route, headers, b"")).status == 403
        assert len(listed["notifications"]) == 1 and listed["notifications"][0]["kind"] == "unusual_transaction"
        rendered = json.dumps(listed)
        for private in ("private-payee", "987.65", "fixture-new-anomaly", "grant_id"):
            assert private not in rendered
        assert core.watch() == 0
        core.designation.withdraw("finance", "withdraw-finance-watcher-test")
        assert signed("GET", "/v1/notifications")["notifications"] == []
        world.enable(core, "finance")
        assert core.watch() == 0  # a new grant must not revive an old receipt or repeat its notification
    finally:
        world.close()


def test_a_held_finance_notification_is_not_released_under_a_replacement_grant(tmp_path):
    world = DomainWorld(tmp_path)
    world.clock.now = datetime(2026, 12, 14, 23, tzinfo=UTC)
    world.sources["finance"] = InMemoryRecords("finance", DATA)
    core = world.build()
    try:
        world.enable(core, "finance")
        assert core.watch() == 0 and len(core.notifications.held) == 1
        before = core.notifications.held[0].grant_id
        core.designation.withdraw("finance", "replace-finance-watcher-test")
        world.enable(core, "finance")
        assert core.access.grant_id("finance") != before
        world.clock.advance(int(timedelta(hours=9).total_seconds()))
        assert core.notifications.release_held() == 0
        assert core.notifications.listing()["notifications"] == []
    finally:
        world.close()


def test_source_notice_can_only_be_read_or_updated_under_the_original_source_grant(tmp_path):
    world = DomainWorld(tmp_path)
    world.clock.now = datetime(2026, 12, 14, 11, tzinfo=UTC)
    core = world.build()
    try:
        signed = _api(world, core)
        world.enable(core, "documents")
        binding = core.access.grant_id("documents")
        now = world.clock()
        watchers = core.source_watch
        baseline = {"fixture-doc": ("initial-content", None)}
        changed = {"fixture-doc": ("updated-content", None)}
        assert watchers.polled("documents", baseline, True, now, grant_id=binding) == 0
        assert watchers.polled("documents", changed, True, now, grant_id=binding) == 1
        (item,) = signed("GET", "/v1/notifications")["notifications"]
        assert item["kind"] == "source_changed" and "binding" not in item
        core.designation.withdraw("documents", "withhold-durable-source-notice")
        assert signed("GET", "/v1/notifications")["notifications"] == []
        signed("POST", "/v1/notifications/read", {"notification_id": item["id"]}, status=404)
        world.enable(core, "documents")
        replacement = core.access.grant_id("documents")
        assert replacement != binding
        assert watchers.polled("documents", baseline, True, now, grant_id=replacement) == 0
        assert watchers.polled("documents", changed, True, now, grant_id=binding) == 0
        assert signed("GET", "/v1/notifications")["notifications"] == []
        core.close()
        restarted = world.build()
        assert _api(world, restarted)("GET", "/v1/notifications")["notifications"] == []
    finally:
        world.close()
