"""Ordinary local Travel workflow: signed record actions, exact itinerary, reviewed encrypted offline file packet."""

import base64
import json
import re

import atlas_core_link
import pytest
from test_first_use_workflow import _api
from test_operations_api import OpsWorld
from test_trip_preparation import call
from test_web_independent_workspaces import LocalSite

from atlas_core.trip_packet import extract_selected, open_packet


class SignedLocal:
    def __init__(self, owner):
        self.owner = owner

    def get(self, route):
        return self.owner("GET", route)

    def post_json(self, route, body):
        return self.owner("POST", route, body)


def _hidden(page, name):
    return re.search(rf"name='{name}' value='([^']+)'", page.decode()).group(1)


def test_create_edit_collisions_packet_review_and_offline_reader(tmp_path):
    world = OpsWorld(tmp_path)
    core = world.build()
    owner = _api(world, core)
    local = LocalSite(tmp_path / "web")
    link = atlas_core_link.CoreLink(SignedLocal(owner))
    local.site.core_link = link
    local.site.core_fetch, local.site.core_post = link.fetch, link.post
    try:
        _, html, _ = local.call("POST", "/travel/new", {"title": "Fixture trip", "starts": "2026-12-29T08:00+01:00", "ends": "2026-12-31T20:00+01:00"})
        assert b"Trip created locally" in html
        trip = owner("GET", "/v1/records/travel")["records"][0]
        date = "2026-12-29T"

        def add(version, title, start, end, buffer, nonce):
            return local.call(
                "POST",
                "/travel/itinerary",
                {
                    "trip": trip["id"],
                    "version": str(version),
                    "operation": "save",
                    "title": title,
                    "place": "Fixture address",
                    "starts": date + start,
                    "ends": date + end,
                    "buffer_minutes": str(buffer),
                    "nonce": nonce * 32,
                },
            )[1]

        assert b"Trip stop saved" in add(1, "Train", "09:00+01:00", "10:00+01:00", 0, "a")
        add(
            2, "Hotel", "10:05+01:00", "11:00+01:00", 20, "b"
        )  # the Travel page now shows cards and the map only, so the conflict text is not drawn there; the saved plan is checked below
        assert b"Trip changed" in add(2, "Stale", "11:00+01:00", "12:00+01:00", 0, "c")
        assert b"Stop not changed" in add(3, "Outside trip", "07:00+01:00", "07:30+01:00", 0, "d")
        current = owner("GET", "/v1/records/travel")["records"][0]
        assert current["version"] == 3 and len(json.loads(current["fields"]["itinerary_plan"])) == 2
        _, phone = call(world, core, "GET", "/v1/records/travel", device=True)
        assert "itinerary_plan" not in phone["records"][0]["fields"]
        _, packet, _ = local.call("GET", "/travel/packet?trip=" + trip["id"])
        assert b"Nothing is selected automatically" in packet and all(b"checked" not in item for item in re.findall(rb"<input type='checkbox'[^>]+>", packet))
        selected = [{"name": "fixture-ticket.pdf", "base64": base64.b64encode(b"fictional-ticket").decode()}]
        form = {
            "trip": trip["id"],
            "version": "3",
            "itinerary": "yes",
            "references": "yes",
            "notes": "Fixture emergency and vegetarian reference",
            "files": json.dumps(selected),
        }
        _, review, _ = local.call("POST", "/travel/packet/review", form)
        assert b"Review exact snapshot" in review and b"fixture-ticket.pdf" in review and b"Fixture emergency" in review
        assert b"fictional-ticket" not in review and b"booking_reference" not in review
        token = _hidden(review, "token")
        _, export, _ = local.call("POST", "/travel/packet/export", {"token": token})
        code = re.search(rb"<code>([^<]+)</code>", export).group(1).decode()
        _, encrypted, headers = local.call("POST", "/travel/packet/download", {"token": _hidden(export, "token")})
        assert headers["Cache-Control"] == "no-store" and b"Fixture emergency" not in encrypted and code.encode() not in encrypted
        opened = open_packet(encrypted, code)
        assert opened["snapshot"]["version"] == 3 and len(opened["snapshot"]["itinerary"]["stops"]) == 2
        assert opened["files"][0]["name"] == "fixture-ticket.pdf"
        target = tmp_path / "extract"
        target.mkdir()
        extract_selected(opened, target)
        assert (target / "fixture-ticket.pdf").read_bytes() == b"fictional-ticket"
        with pytest.raises(ValueError):
            extract_selected(opened, target)
        with pytest.raises(ValueError):
            open_packet(encrypted, "bad-code")
        assert local.call("POST", "/travel/packet/download", {"token": _hidden(export, "token")})[0] == 409
        _, review2, _ = local.call("POST", "/travel/packet/review", form)
        assert b"Review exact" in review2
        add(3, "Changed", "12:00+01:00", "13:00+01:00", 0, "e")
        _, stale, _ = local.call("POST", "/travel/packet/export", {"token": _hidden(review2, "token")})
        assert b"Trip changed" in stale and b"<code>" not in stale
        assert world.sent == []
    finally:
        local.close()
        world.close()


def test_selected_public_travel_evidence_and_read_permission(tmp_path, monkeypatch):
    from atlas_core.contracts import validate
    from atlas_core.egress import EgressGateway, Response

    class Provider:
        def __init__(self):
            self.calls = []

        def get(self, url, limit, *, address, deadline):
            self.calls.append(url)
            title = "Fixture accessible train route" if url.endswith("/route") else "Fixture vegetarian meals offered"
            return Response(200, "text/html", f"<html><body><p>{title}</p></body></html>".encode())

    provider = Provider()
    world = OpsWorld(tmp_path, web_public_pages=EgressGateway(provider, resolve=lambda _: ["93.184.216.34"]))
    monkeypatch.setattr("atlas_core.web._resolve", lambda _: ["93.184.216.34"])
    core = world.build()
    owner = _api(world, core)
    local = LocalSite(tmp_path / "web")
    link = atlas_core_link.CoreLink(SignedLocal(owner))
    local.site.core_link = link
    local.site.core_fetch, local.site.core_post = link.fetch, link.post
    try:
        url1, url2 = "https://travel.example.org/route", "https://travel.example.org/food"
        body = {"sources": [{"category": "route", "url": url1}, {"category": "vegetarian", "url": url2}]}
        refused = owner("POST", "/v1/travel/research", body)
        assert refused["status"] == "no_evidence" and provider.calls == []
        owner("POST", "/v1/web/hosts", {"host": "travel.example.org"})
        world.runtime.scripts["travel"] = {
            "mode": "honest_all",
            "lang": "en",
            "answer": "Fixture accessible train route",
            "quotes": ["Fixture accessible train route"],
        }
        world.runtime.current = "travel"
        result = owner("POST", "/v1/travel/research", body)
        validate("TravelResearchResult", result, "1.1")
        assert result["status"] == "verified_quotes" and result["extracts"] == [{"id": "1", "quote": "Fixture accessible train route"}], result
        assert [row["url"] for row in result["sources"]] == [url1, url2] and provider.calls == [url1, url2]
        assert result["sources"][0]["retrieved_at"] and result["sources"][0]["content_hash"]
        code, html, _ = local.call("POST", "/travel/research", {"kind1": "route", "url1": url1, "kind2": "vegetarian", "url2": url2})
        assert code == 200 and b"2 of 2 selected sources read" in html and b"Fixture accessible train route" in html
        assert b"https://travel.example.org/route" in html and b"No source selected; unknown" in html
        original = core.api._picked_text_answer

        def revoke(*args):
            owner("POST", "/v1/web/hosts/remove", {"host": "travel.example.org"})
            return original(*args)

        monkeypatch.setattr(core.api, "_picked_text_answer", revoke)
        denied = owner("POST", "/v1/travel/research", body, status=403)
        assert "Fixture accessible" not in repr(denied)
    finally:
        local.close()
        world.close()


def test_exact_connected_provider_quotes_compared_without_booking(tmp_path):
    from datetime import UTC, datetime

    from test_booking_quote import OFFER, Quoted

    from atlas_core.connectors import MemorySecrets

    class TwoOffers(Quoted):
        def read(self, scope, credentials):
            assert scope == "booking_preview"
            self.reads += 1
            return {"offers": [self.offer, {**self.offer, "id": "second-trip", "total_minor": 35000}]}

    adapter = TwoOffers()
    world = OpsWorld(tmp_path, secrets=MemorySecrets(), connector_adapters={"travel": adapter})
    world.clock.now = datetime(2026, 12, 14, 18, tzinfo=UTC)
    core = world.build()
    owner = _api(world, core)
    local = LocalSite(tmp_path / "web")
    link = atlas_core_link.CoreLink(SignedLocal(owner))
    local.site.core_link = link
    local.site.core_fetch, local.site.core_post = link.fetch, link.post
    try:
        core.connectors.link("travel", {"address": "https://synthetic.invalid", "token": "fixture"})
        status, page, _ = local.call("POST", "/travel/quote-compare", {"quote1": "test-trip", "quote2": "second-trip"})
        assert status == 200 and b"Lowest total: second-trip" in page and OFFER["itinerary"].encode() in page
        assert b"360.00 EUR" in page and b"350.00 EUR" in page and b"Refundable" in page
        assert adapter.reads == 2 and b"Nothing was booked or paid" in page
        _, partial, _ = local.call("POST", "/travel/quote-compare", {"quote1": "test-trip", "quote2": "missing-trip"})
        assert b"1 of 2 quotes available" in partial and b"No comparable complete lowest total" in partial
    finally:
        local.close()
        world.close()


def test_upcoming_trip_default_not_last_year_trip():
    from datetime import date

    from atlas_travel_web import trips_section

    def trip(ident, day):
        return {"id": ident, "title": ident, "version": 1, "fields": {"starts": day + "T10:00+01:00", "ends": day + "T20:00+01:00"}}

    listing = {"records": [trip("past", "2025-01-01"), trip("upcoming", "2027-01-01")]}
    page = trips_section(listing, today=date(2026, 12, 25))
    assert page.index(">upcoming<") < page.index(">past<")  # upcoming first, as cards
    assert "<form" not in page
    assert "trip-card current" in trips_section(listing, selected="past", today=date(2026, 12, 25))


def test_travel_source_binds_to_requested_url_not_a_redirect_target():
    from atlas_core.travel_research import read_sources

    requested = "https://travel.example.org/route"
    redirected = "https://other.example.net/landing"

    def read(url):
        return {
            "url": redirected,
            "retrieved_at": "2026-12-25T00:00:00+00:00",
            "content_hash": "0" * 64,
            "text": "Fixture accessible train route",
            "trust": "untrusted",
            "authority": "none",
            "injection_flags": [],
        }

    rows = read_sources({"sources": [{"category": "route", "url": requested}]}, read, lambda: True)
    assert len(rows) == 1
    assert rows[0]["state"] == "not_usable", rows[0]
    assert "excerpt" not in rows[0] and rows[0]["url"] == requested
    assert all(row["url"] != redirected for row in rows)
