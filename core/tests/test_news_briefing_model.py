"""Synthetic ordinary news briefing through the actual owner Core and website route."""

import json
from datetime import timedelta
from email.utils import format_datetime

import atlas_core_link
from test_first_use_workflow import _api
from test_operations_api import OpsWorld
from test_public_news_feed import ADDR, FEED, Transport
from test_web_independent_workspaces import LocalSite

from atlas_core.api import Request
from atlas_core.contracts import validate
from atlas_core.egress import EgressGateway
from atlas_core.identity import sign_request

ROUTE = "/v1/interests/news-brief"


def _feed(world, title="Fixture chip release", category="announcement", url="https://press.example.org/chip"):
    when = format_datetime(world.clock() - timedelta(days=1))
    return f"<rss><channel><item><title>{title}</title><category>{category}</category><pubDate>{when}</pubDate><link>{url}</link></item></channel></rss>"


def _model(world, *, quote="Fixture chip release"):
    world.runtime.scripts["news"] = {"mode": "honest_all", "lang": "en", "answer": quote, "quotes": [quote]}
    world.runtime.current = "news"


def _body(feeds=(), urls=()):
    return {"feeds": list(feeds), "urls": list(urls), "interest": "chip", "days": 7}


def test_local_brief_is_source_linked_and_normal_web_opt_in(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    owner = _api(world, core)
    local = LocalSite(tmp_path / "web")
    try:

        class SignedLocal:
            def get(self, route):
                return owner("GET", route)

            def post_json(self, route, body):
                return owner("POST", route, body)

        local.site.core_link = atlas_core_link.CoreLink(SignedLocal())
        feed = _feed(world)
        available_model = core.api._picked_text_answer
        core.api._picked_text_answer = None
        unavailable = owner("POST", ROUTE, _body([feed]))
        core.api._picked_text_answer = available_model
        assert unavailable["status"] == "model_unavailable" and unavailable["extracts"] == []
        _model(world)
        result = owner("POST", ROUTE, _body([feed, feed]))
        validate("NewsDeskBriefing", result, "1.1")
        assert result["status"] == "verified_quotes" and result["coverage"]["duplicate_occurrences"] == 1
        assert result["extracts"] == [{"id": result["headlines"][0]["id"], "quote": "Fixture chip release"}]
        assert result["headlines"][0]["source_url"] == "https://press.example.org/chip"
        status, page, _ = local.call("POST", "/news/preview", {"feed": feed, "brief": "yes", "interest": "chip", "days": "7"})
        assert status == 200 and b"Your news briefing: chip" in page and b"Local model-selected source extracts" in page
        assert b"https://press.example.org/chip" in page and b"Fixture chip release" in page
        assert not core.tasks.ids_in(("queued", "running", "completed"))
    finally:
        local.close()
        world.close()


def test_public_read_permission_and_revocation_while_model_works(tmp_path, monkeypatch):
    transport = Transport()
    world = OpsWorld(tmp_path, web_public_pages=EgressGateway(transport, resolve=lambda _: [ADDR]))
    transport.world = world
    monkeypatch.setattr("atlas_core.web._resolve", lambda _: [ADDR])
    core = world.build()
    owner = _api(world, core)
    try:
        _model(world, quote="Example official release")
        result = owner("POST", ROUTE, (_body(urls=[FEED]) | {"interest": "official release"}))
        assert result["read"] == 0 and result["status"] == "no_evidence" and transport.requests == []
        owner("POST", "/v1/web/hosts", {"host": "press.example.org"})
        result = owner("POST", ROUTE, (_body(urls=[FEED]) | {"interest": "official release"}))
        assert result["status"] == "verified_quotes" and transport.requests[-1][0] == FEED
        assert result["headlines"][0]["source_url"] == "https://news.example.org/article"
        data = json.dumps(_body(urls=[FEED]) | {"interest": "official release"}).encode()
        phone_headers = sign_request(world.device_key, "phone-device-0001", "POST", ROUTE, data, world.clock(), version="1.1")
        previous_reads = len(transport.requests)
        assert core.api.handle(Request("POST", ROUTE, phone_headers, data)).for_delivery().status == 403
        assert len(transport.requests) == previous_reads
        headers = sign_request(world.key, "client-mac-0001", "POST", ROUTE, data, world.clock(), version="1.1")
        prepared = core.api.handle(Request("POST", ROUTE, headers, data))
        assert prepared.status == 200
        owner("POST", "/v1/web/hosts/remove", {"host": "press.example.org"})
        refused = prepared.for_delivery()
        assert refused.status == 403 and b"Example official release" not in refused.body
        owner("POST", "/v1/web/hosts", {"host": "press.example.org"})
        original = core.api._picked_text_answer

        def changed(*args, **choices):
            owner("POST", "/v1/web/hosts/remove", {"host": "press.example.org"})
            return original(*args, **choices)

        monkeypatch.setattr(core.api, "_picked_text_answer", changed)
        denied = owner("POST", ROUTE, (_body(urls=[FEED]) | {"interest": "official release"}), status=403)
        assert "Example official release" not in repr(denied)
    finally:
        world.close()


def test_conflicts_and_unverifiable_model_leave_only_source_headlines(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    owner = _api(world, core)
    try:
        _model(world, quote="Not asserted anywhere")
        a = _feed(world)
        b = _feed(world, "Conflicting release", "rumour")
        c = _feed(world, "Separate chip analysis", "analysis", "https://press.example.org/analysis")
        result = owner("POST", ROUTE, _body([a, b, c]))
        assert result["coverage"]["conflicts"] == 1 and result["status"] == "not_verified" and result["extracts"] == []
        assert [row["title"] for row in result["headlines"]] == ["Separate chip analysis"]
        assert result["headlines"][0]["publisher_category"] == "analysis"
        assert [row["title"] for row in result["conflict_evidence"][0]["variants"]] == ["Fixture chip release", "Conflicting release"]
        assert result["conflict_evidence"][0]["variants"][1]["publisher_category"] == "rumour"
        assert result["coverage"]["outside_interest"] == 0
    finally:
        world.close()


def test_interest_filter_and_unreadable_source_receipt_do_not_echo_xml(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    owner = _api(world, core)
    try:
        _model(world)
        wanted = _feed(world)
        other = _feed(world, "Completely unrelated sports headline", "analysis", "https://press.example.org/sports")
        invalid = "private fixture broken XML"
        result = owner("POST", ROUTE, _body([wanted, other, invalid]))
        assert [row["title"] for row in result["headlines"]] == ["Fixture chip release"]
        assert result["coverage"]["outside_interest"] == 1
        assert result["source_reports"][2] == {"kind": "file", "number": 3, "state": "unavailable"}
        assert invalid not in repr(result)
        result = owner("POST", ROUTE, _body([other]))
        assert result["headlines"] == [] and result["status"] == "no_evidence" and result["model_candidates"] == 0
    finally:
        world.close()


def test_conflicting_dates_remain_separate_even_outside_selected_window(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    owner = _api(world, core)
    try:
        _model(world)
        fresh = _feed(world)
        original = format_datetime(world.clock() - timedelta(days=1))
        older = fresh.replace(original, format_datetime(world.clock() - timedelta(days=10)))
        result = owner("POST", ROUTE, _body([fresh, older]))
        assert result["headlines"] == [] and result["status"] == "no_evidence"
        assert result["coverage"]["conflicts"] == 1 and len(result["conflict_evidence"][0]["variants"]) == 2
        assert result["conflict_evidence"][0]["variants"][0]["published"] != result["conflict_evidence"][0]["variants"][1]["published"]
    finally:
        world.close()
