"""Public search works without a private source only after the owner explicitly configures a provider."""

import json
from datetime import UTC, datetime

from test_egress import PUBLIC
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.api import Request
from atlas_core.contracts import validate
from atlas_core.egress import EgressGateway, Response
from atlas_core.identity import sign_request

SETTINGS = "/v1/settings/public-research"
SEARCH = "/v1/web/search"
TEMPLATE = "https://search.example.invalid/?q={query}"


def test_managed_public_search_does_not_contact_its_provider_until_an_explicit_public_query(tmp_path):
    world = OpsWorld(tmp_path)
    world.clock.now = datetime(2026, 12, 17, 16, tzinfo=UTC)
    core = world.build()
    requests, resolutions = [], []
    mode = "published"

    class ProviderFixture:
        def get(self, url, max_bytes, *, address, deadline):
            requests.append(url)
            if mode == "late":
                signed("POST", SETTINGS, {"template": None})
            if mode == "redirect":
                return Response(302, "text/plain", b"", "https://another.example.invalid/search")
            return Response(
                200,
                "text/html",
                b'<meta property="article:published_time" content="2026-12-16T12:00:00Z"><p>Fixture notice.</p>',
            )

    def resolve(host):
        resolutions.append(host)
        return [PUBLIC]

    def make_gateway(endpoint):
        return EgressGateway(ProviderFixture(), search_url=endpoint, lock_search_host=True, resolve=resolve, clock=world.clock)

    try:
        signed = _api(world, core)
        core.public_research._make = make_gateway
        public = {"query": "regional phoenix art opening date"}
        assert signed("GET", SETTINGS) == {"enabled": False, "template": None, "chat_internet": False}
        signed("POST", SEARCH, public, status=403)
        signed("POST", SETTINGS, {"template": "https://user:secret@search.example.invalid/?q={query}"}, status=400)
        signed("POST", SETTINGS, {"template": TEMPLATE}, status=200)
        assert signed("GET", SETTINGS) == {"enabled": True, "template": TEMPLATE, "chat_internet": False}
        assert resolutions == requests == []  # setup and readback are local only
        member_raw = json.dumps(public).encode()
        member = sign_request(world.device_key, "phone-device-0001", "POST", SEARCH, member_raw, world.clock(), version="1.1")
        assert core.api.handle(Request("POST", SEARCH, member, member_raw)).status == 403
        assert not requests

        result = signed("POST", SEARCH, public)
        validate("ResearchResult", result, "1.1")
        assert result["published_at"] == "2026-12-16T12:00:00+00:00"
        assert result["retrieved_at"] == "2026-12-17T16:00:00+00:00"
        assert result["trust"] == "untrusted" and result["authority"] == "none"
        assert not core.tasks.has_queued() and not core.access.permitted("documents")

        mode = "redirect"
        signed("POST", SEARCH, public, status=403)
        assert resolutions == ["search.example.invalid"] * 2 and len(requests) == 2
        mode = "late"
        signed("POST", SEARCH, public, status=403)
        assert len(requests) == 3 and signed("GET", SETTINGS) == {"enabled": False, "template": None, "chat_internet": False}
        core.close()
        core = world.build()
        assert _api(world, core)("GET", SETTINGS) == {"enabled": False, "template": None, "chat_internet": False}
    finally:
        world.close()


def test_public_search_withholds_serialized_reply_after_provider_generation_changes(tmp_path, monkeypatch):
    world = OpsWorld(tmp_path)
    core = world.build()
    requests = []

    class ProviderFixture:
        def get(self, url, max_bytes, *, address, deadline):
            requests.append(url)
            return Response(200, "text/plain", b"Synthetic public reply should not be released")

    try:
        signed = _api(world, core)
        core.public_research._make = lambda endpoint: EgressGateway(
            ProviderFixture(), search_url=endpoint, lock_search_host=True, resolve=lambda _: [PUBLIC], clock=world.clock
        )
        signed("POST", SETTINGS, {"template": TEMPLATE})
        original = core.api._reply
        stale_only = True

        def replace_while_serializing(status, value, contract, version="1.0"):
            nonlocal stale_only
            response = original(status, value, contract, version)
            if contract == "ResearchResult" and stale_only:
                stale_only = False
                signed("POST", SETTINGS, {"template": None})
                signed("POST", SETTINGS, {"template": TEMPLATE})  # same value but a new generation
            return response

        monkeypatch.setattr(core.api, "_reply", replace_while_serializing)
        query = {"query": "regional museum hours"}
        denied = signed("POST", SEARCH, query, status=403)
        assert denied["code"] == "forbidden" and "text" not in denied
        assert len(requests) == 1
        success = signed("POST", SEARCH, query)
        assert "Synthetic public reply" in success["text"] and len(requests) == 2
    finally:
        world.close()


def test_public_budget_is_shared_across_provider_reconfiguration_and_returns_a_retryable_code(tmp_path):
    from atlas_core.egress import PublicRequestBudget

    requests = []
    now = [0.0]
    budget = PublicRequestBudget(limit=1, now=lambda: now[0])

    class Provider:
        def get(self, url, maximum, *, address, deadline):
            requests.append(url)
            return Response(200, "text/plain", b"Untrusted public fixture")

    world = OpsWorld(tmp_path)
    core = world.build()
    try:
        signed = _api(world, core)
        core.public_research._make = lambda endpoint: EgressGateway(Provider(), search_url=endpoint, resolve=lambda _: [PUBLIC], budget=budget)
        signed("POST", SETTINGS, {"template": TEMPLATE})
        query = {"query": "regional museum hours"}
        assert signed("POST", SEARCH, query)["trust"] == "untrusted"
        signed("POST", SETTINGS, {"template": None})
        signed("POST", SETTINGS, {"template": TEMPLATE})
        error = signed("POST", SEARCH, query, status=429)
        assert error["code"] == "network_busy" and error["retryable"] is True and "text" not in error
        assert len(requests) == 1
        now[0] += 60
        assert signed("POST", SEARCH, query)["trust"] == "untrusted" and len(requests) == 2
    finally:
        world.close()
