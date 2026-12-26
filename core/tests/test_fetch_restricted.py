"""SRC-08 and G-021: the Core's one search (POST /v1/fetch) never reads or names Finance or Health, even with their grants on. Those
domains are read only through their own purpose-bound routes, as an ordinary question's scope already excludes them. Synthetic only."""

import json

from test_domains import DomainWorld

from atlas_core.api import Request
from atlas_core.identity import sign_request


def fetch(world, core, query):
    body = json.dumps({"query": query}).encode()
    headers = sign_request(world.key, "client-mac-0001", "POST", "/v1/fetch", body, world.clock(), version="1.1")
    reply = core.api.handle(Request("POST", "/v1/fetch", headers, body))
    return reply.status, json.loads(reply.body)


def test_fetch_never_searches_or_names_finance_or_health_even_when_granted(tmp_path):
    world = DomainWorld(tmp_path)
    core = world.build()
    core.start()
    try:
        world.enable(core, "finance", "health", "notes", "documents")
        for name in ("finance", "health", "notes"):
            world.wait(core, name)
        assert core.consent.fetch_scope() == sorted(set(core.indexes) - {"finance", "health"})
        for query in ("Rent", "heart", "412.30"):
            status, result = fetch(world, core, query)
            assert status == 200
            assert {hit["source_type"] for hit in result["results"]} <= {"documents", "notes", "calendar", "contacts"}
            assert {entry["source_type"] for entry in result["coverage"]}.isdisjoint({"finance", "health"})
            assert "412.30" not in json.dumps([hit for hit in result["results"] if hit["source_type"] != "documents"])
    finally:
        world.close()
