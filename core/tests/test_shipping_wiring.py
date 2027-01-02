"""The ordinary signed client routes exercise Stage 6 without any real accounts or external effects."""

from datetime import UTC, datetime

from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.egress import EgressGateway, Response


class PublicFixture:
    def get(self, url, maximum, *, address, deadline):
        return Response(200, "text/plain", b"Synthetic public opening hours.")


def test_owner_workflows_reach_review_watchers_and_inert_web_on_the_same_running_core(tmp_path, monkeypatch):
    monkeypatch.setattr("atlas_core.web._resolve", lambda _: ["93.184.216.34"])
    world = OpsWorld(tmp_path, web_public_pages=EgressGateway(PublicFixture()))
    world.clock.now = datetime(2026, 12, 17, 12, tzinfo=UTC)
    core = world.build()
    try:
        owner = _api(world, core)
        for i, title in enumerate(("Quiet review", "Other review")):
            outcome = owner(
                "POST",
                "/v1/actions",
                {
                    "action": "calendar.create",
                    "payload": {
                        "id": f"fixture-event-{i}",
                        "title": title,
                        "date": "2026-12-17",
                        "fields": {"starts": "2026-12-17T13:00:00+00:00", "ends": "2026-12-17T14:00:00+00:00"},
                    },
                    "idempotency_key": f"wiring-fixture-calendar-{i}",
                },
            )
            assert outcome["status"] == "done"
        review = owner("GET", "/v1/review")
        assert review["status"] == "completed" and all(t["state"] == "completed" for t in review["tasks"])
        calendar = next(s for s in review["sections"] if s["area"] == "calendar")
        assert calendar["state"] == "ready" and calendar["summary"].startswith("1 event pair overlaps: ")
        assert owner("GET", "/v1/notifications")["notifications"] == []
        core.tick()
        (notice,) = owner("GET", "/v1/notifications")["notifications"]
        assert notice["kind"] == "calendar_conflict"
        assert "Other review" not in repr(notice)
        assert owner("POST", "/v1/web/hosts", {"host": "hours.example.org"})["hosts"] == ["hours.example.org"]
        page = owner("POST", "/v1/web/read", {"url": "https://hours.example.org/open"})
        assert page["text"] == "Synthetic public opening hours." and page["authority"] == "none"
        assert world.sent == [] and world.erased == []
    finally:
        world.close()


def test_inert_public_read_does_not_depend_on_the_actions_or_connector_store(tmp_path, monkeypatch):
    monkeypatch.setattr("atlas_core.web._resolve", lambda _: ["93.184.216.34"])
    world = OpsWorld(tmp_path, edits_key=None, web_public_pages=EgressGateway(PublicFixture()))
    core = world.build()
    try:
        owner = _api(world, core)
        assert core.action_gateway is None and core.operations is None and core.connectors is None
        owner("POST", "/v1/web/hosts", {"host": "hours.example.org"})
        page = owner("POST", "/v1/web/read", {"url": "https://hours.example.org/open"})
        assert page["authority"] == "none"
        owner("POST", "/v1/actions", {"action": "calendar.create", "payload": {}, "idempotency_key": "should-not-run"}, status=404)
    finally:
        world.close()
