"""A typed public lookup: the model proposes two names, code writes the outbound request, the private values stay here. Synthetic data, mock transport."""

import json
from datetime import UTC, datetime

import pytest
from test_egress import PUBLIC
from test_first_use_workflow import _api
from test_operations_api import OpsWorld

from atlas_core.egress import LOOKUP_REGIONS, LOOKUP_TOPICS, Denied, EgressGateway, Response, lookup_query

SETTINGS = "/v1/settings/public-research"
TEMPLATE = "https://search.example.invalid/?q={query}"
PRIVATE = "Synthetic mortgage statement. Outstanding balance EUR 214350.77, your rate 4.85 percent, account NL00TEST0123456789."
PROPOSAL = {"topic": "mortgage_rates", "region": "netherlands"}


def test_mixed_private_and_public_question_sends_only_the_templated_query_and_is_combined_locally(tmp_path):
    world = OpsWorld(tmp_path)
    world.clock.now = datetime(2026, 12, 17, 16, tzinfo=UTC)
    core = world.build()
    sent = []

    class ProviderFixture:
        def get(self, url, max_bytes, *, address, deadline):
            sent.append(url)
            return Response(200, "text/plain", b"Synthetic public notice: average rate 3.60 percent.")

    try:
        signed = _api(world, core)
        core.public_research._make = lambda endpoint: EgressGateway(
            ProviderFixture(), search_url=endpoint, lock_search_host=True, resolve=lambda _: [PUBLIC], clock=world.clock
        )
        off = core.service.public_lookup(PROPOSAL, private_texts=[PRIVATE])
        assert off == {"status": "provider_disabled", "outbound": [], "sources": []} and not sent

        signed("POST", SETTINGS, {"template": TEMPLATE})
        result = core.service.public_lookup(PROPOSAL, private_texts=[PRIVATE])
        url = "https://search.example.invalid/?q=current%20mortgage%20interest%20rates%20Netherlands"
        assert sent == [url]
        assert result["status"] == "ok"
        assert result["outbound"] == [
            {
                "method": "GET",
                "url": url,
                "headers": {"User-Agent": "Atlas-Core/1", "Accept": "text/html, text/plain, application/json"},
                "recipient": "search.example.invalid",
                "at": "2026-12-17T16:00:00+00:00",
            }
        ]
        assert not any(value in json.dumps(result["outbound"]) for value in ("214350", "4.85", "NL00TEST", "statement"))
        source = result["sources"][0]
        assert source["url"] == url and source["retrieved_at"] == "2026-12-17T16:00:00+00:00"
        assert source["trust"] == "untrusted" and source["authority"] == "none"
        assert "3.60" in source["text"] and "4.85" in PRIVATE  # both figures are now on this device; comparing them needs no further request

        for refused in (
            {"topic": "mortgage_rates", "region": "214350.77"},
            {"topic": PRIVATE, "region": "netherlands"},
            {**PROPOSAL, "note": "balance 214350.77"},
            "what are rates for a balance of 214350.77",
        ):
            assert core.service.public_lookup(refused, private_texts=[PRIVATE]) == {"status": "proposal_not_allowed", "outbound": [], "sources": []}
        copied = core.service.public_lookup(PROPOSAL, private_texts=["Notes: current mortgage interest rates, ask the bank."])
        assert copied["status"] == "private_content_in_request" and not copied["outbound"]
        ended = core.service.public_lookup(PROPOSAL, request_active=lambda: False)
        assert ended["status"] == "request_authorization_ended" and len(sent) == 1
    finally:
        world.close()


def test_every_allowed_proposal_is_a_fixed_query_and_passes_the_unchanged_egress_filter():
    for topic in LOOKUP_TOPICS:
        for region in LOOKUP_REGIONS:
            query = lookup_query({"topic": topic, "region": region})
            assert query == f"{LOOKUP_TOPICS[topic]} {LOOKUP_REGIONS[region]}" and not any(c.isdigit() for c in query)
    with pytest.raises(Denied):
        lookup_query({"topic": ["mortgage_rates"], "region": "netherlands"})
