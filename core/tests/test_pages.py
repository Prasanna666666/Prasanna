"""PAGE-01: GET /v1/pages/{page}, one page per screen. Synthetic data only.

Every number comes from code; the model may only word the insight cards. No granted source gives no_source with empty visuals; each page reads and shows
only the sources the caller may see; a revoked device is refused; a model failure keeps the numbers with model_unavailable.
"""

from __future__ import annotations

import json

import pytest
from conftest import World, grant, signed
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from test_api import Harness
from test_insights import PHONE, _Consent, _docs, _money, _unavailable

from atlas_core import pages
from atlas_core.api import Request

PAGE = "/v1/pages/{}"


def _health() -> dict:
    measures = [
        {"measure": "heart_rate", "unit": "bpm", "count": 2, "latest": {"date": "2026-12-02", "value": "61", "basis": "measured"}},
        {"measure": "weight", "unit": "kg", "count": 1, "latest": {"date": "2026-12-01", "value": "72.5", "basis": "measured"}},
    ]
    return {"state": "ready", "reading_count": 3, "measures": measures, "computed_by_code": True}


def _photos() -> dict:
    months = [{"month": "2026-11", "photos": 4, "videos": 1}, {"month": "2026-10", "photos": 2, "videos": 0}]
    return {"state": "metadata_snapshot", "total_in_snapshot": 7, "input_capped": False, "months": months, "latest": []}


def _energy() -> dict:
    summary = {"measured_wh": 1200, "estimated_wh": 300, "measured_seconds": 3600, "estimated_seconds": 900, "missing_seconds": 0}
    return {"status": "available", "summary": summary}


def _travel() -> dict:
    return {"state": "ready", "quotes": [{"total": "400.00"}, {"total": "512.25"}], "unread": [{"reason": "scan"}]}


class _Connectors:
    def __init__(self, report: dict) -> None:
        self._report = report

    def home_energy(self, change_at=None) -> dict:
        return self._report


def _owner(tmp_path, grants=()) -> Harness:
    h = Harness(World(tmp_path, [grant(g) for g in grants]))
    h.api._consent = _Consent(_docs("synthetic plan.txt", "synthetic receipt.txt"))
    h.w.service.insight_wording = _unavailable  # the model is down unless a test says otherwise
    return h


def _page(h: Harness, page: str) -> tuple[int, dict]:
    return h.json("GET", PAGE.format(page), version="1.1")


# -- the pure builder ------------------------------------------------------------------------------------------------------------------------


def test_no_inputs_is_no_source_with_empty_visuals_and_insights():
    body = pages.build("money", {}, [])
    assert body == {"status": "no_source", "page": "money", "summary": {}, "visuals": [], "insights": [], "missing": []}


def test_an_empty_visual_is_hidden_never_sent():
    empty_health = {"state": "ready", "reading_count": 0, "measures": []}
    body = pages.build("health", {"wellbeing": empty_health}, [])
    assert body["status"] == "ok" and body["visuals"] == []


def test_money_page_computes_the_timeline_and_the_share_in_code():
    summary, visuals = pages.money_page(_money("100.00", "300.00"))
    assert summary["latest_total"] == "300.00" and summary["months"] == 2
    timeline = next(v for v in visuals if v["kind"] == "timeline")
    assert timeline["value"] == "EUR 300.00" and timeline["items"][0] == {"label": "2026-02", "value": "EUR 300.00"}
    ring = next(v for v in visuals if v["kind"] == "ring")
    assert ring["value"] == "75%"  # 300 / (100 + 300), computed here


def test_visuals_are_closed_kinds_and_items_are_capped():
    assert set(pages.VISUAL_KINDS) == {"ring", "split", "timeline", "track", "grid", "list", "carousel", "map"}
    rows = [{"title": f"doc {n}.txt", "modified": "2026-12-01T09:00:00Z"} for n in range(30)]
    _, visuals = pages.papers_page(rows)
    assert visuals[0]["kind"] == "list" and len(visuals[0]["items"]) == pages.MAX_ITEMS and visuals[0]["value"] == "30"


# -- the route ---------------------------------------------------------------------------------------------------------------------------------


def test_no_grant_returns_no_source_on_every_page(tmp_path):
    h = Harness(World(tmp_path, []))
    for page in pages.PAGES:
        status, body = _page(h, page)
        assert status == 200, page
        assert body == {"status": "no_source", "page": page, "summary": {}, "visuals": [], "insights": [], "missing": [], "model_unavailable": False}


def test_documents_grant_reaches_only_the_documents_page(tmp_path):
    h = _owner(tmp_path, ["documents"])  # no Finance grant: the real Finance read is refused, so nothing is read
    _, money = _page(h, "money")
    assert money["status"] == "no_source" and money["visuals"] == [] and money["insights"] == []  # money is not granted here: nothing is read
    _, docs = _page(h, "documents")
    assert docs["status"] == "ok" and [v["kind"] for v in docs["visuals"]] == ["list", "list"]
    assert {card["kind"] for card in docs["insights"]} == {"papers"}


def test_each_page_shows_only_its_own_granted_sources(tmp_path):
    h = _owner(tmp_path, ["finance", "health"])
    h.w.service.finance_summary = lambda: _money("100.00", "125.50")
    h.w.service.health_summary = lambda days=None: _health()
    h.api._photo_timeline_port = lambda filters: _photos()
    _, money = _page(h, "money")
    assert [v["kind"] for v in money["visuals"]] == ["timeline", "ring"]
    assert {card["kind"] for card in money["insights"]} == {"money"}
    _, health = _page(h, "health")
    grid = health["visuals"][0]
    assert grid["kind"] == "grid" and grid["items"][0] == {"label": "heart_rate (bpm)", "value": "61 on 2026-12-02"}
    assert {card["kind"] for card in health["insights"]} == {"wellbeing"}
    assert all(card["kind"] != "money" for card in health["insights"])


def test_photos_energy_and_travel_pages_read_their_own_sources(tmp_path):
    h = _owner(tmp_path, ["documents"])
    h.api._photo_timeline_port = lambda filters: _photos()
    h.api._connectors = _Connectors(_energy())
    h.api._travel_evidence_port = lambda body: (_travel(), lambda: True)
    _, photos = _page(h, "photos")
    assert photos["visuals"][0]["kind"] == "carousel" and photos["visuals"][0]["value"] == "7"
    _, energy = _page(h, "energy")
    assert energy["visuals"][0]["kind"] == "split" and energy["visuals"][0]["value"] == "1200 Wh measured"
    _, travel = _page(h, "travel")
    assert travel["visuals"][0]["items"][1] == {"label": "Quote 2", "value": "512.25"}
    assert travel["insights"][0]["kind"] == "travel"


def test_today_carries_the_insight_cards_of_every_granted_area(tmp_path):
    h = _owner(tmp_path, ["finance", "documents"])
    h.w.service.finance_summary = lambda: _money("100.00", "80.00")
    _, body = _page(h, "today")
    assert body["status"] == "ok" and {card["kind"] for card in body["insights"]} >= {"money", "papers"}
    assert body["visuals"][0]["title"] == "Today" and body["visuals"][0]["value"] == str(len(body["insights"]))


def test_a_model_failure_keeps_the_numbers_and_sets_model_unavailable(tmp_path):
    h = _owner(tmp_path, ["finance"])
    h.w.service.finance_summary = lambda: _money("100.00", "125.50")
    _, body = _page(h, "money")
    assert body["model_unavailable"] is True
    assert body["visuals"][0]["value"] == "EUR 125.50"
    assert body["insights"][0]["value"] == "EUR 125.50" and body["insights"][0]["title"] == "Spending in 2026-02"


def test_a_fake_model_cannot_change_a_number_on_the_page(tmp_path):
    h = _owner(tmp_path, ["finance"])
    h.w.service.finance_summary = lambda: _money("100.00", "125.50")
    h.w.service.insight_wording = lambda facts, sources: "1|Spend this month|EUR 999.00 across it"  # 999 is not computed
    _, body = _page(h, "money")
    assert body["model_unavailable"] is False
    assert body["insights"][0]["title"] == "Spending in 2026-02" and body["insights"][0]["value"] == "EUR 125.50"
    assert json.dumps(body).count("999") == 0
    h.w.service.insight_wording = lambda facts, sources: "1|Spend this month|Up on last month"
    _, body = _page(h, "money")
    assert body["insights"][0]["title"] == "Spend this month" and body["insights"][0]["value"] == "EUR 125.50"


def test_a_paired_phone_sees_only_the_documents_page_and_a_revoked_device_is_refused(tmp_path):
    h = _owner(tmp_path, ["finance", "documents"])
    h.w.service.finance_summary = lambda: _money("100.00", "80.00")
    phone_key = Ed25519PrivateKey.generate()
    h.registry.register(PHONE, phone_key.public_key(), owner=False)

    class Devices:
        def __init__(self, paired: bool) -> None:
            self.paired = paired

        def is_paired_owner_device(self, device_id: str) -> bool:
            return self.paired

    def get(page: str, client: str):
        raw = b""
        head = signed(phone_key, "GET", PAGE.format(page), raw, h.w.clock(), client=client, version="1.1")
        return h.api.handle(Request("GET", PAGE.format(page), head, raw))

    h.api._devices = Devices(paired=True)
    documents = get("documents", PHONE)
    assert documents.status == 200 and json.loads(documents.body)["status"] == "ok"
    money = json.loads(get("money", PHONE).body)
    assert money["status"] == "no_source" and money["visuals"] == []  # the policy does not let a phone see Finance

    h.api._devices = Devices(paired=False)  # the owner has revoked the phone
    assert get("documents", PHONE).status == 403


def test_a_request_that_is_not_get_has_a_query_or_an_unknown_page_is_refused(tmp_path):
    h = _owner(tmp_path, ["documents"])
    assert h.call("POST", PAGE.format("documents"), {}, version="1.1").status == 405
    assert h.call("GET", PAGE.format("documents") + "?all=1", version="1.1").status == 400
    assert h.call("GET", PAGE.format("tasks"), version="1.1").status == 404
    assert h.call("GET", PAGE.format("documents"), version="1.0").status == 404


@pytest.mark.parametrize("page", pages.PAGES)
def test_every_page_answers_in_the_contract_shape(tmp_path, page):
    h = _owner(tmp_path, ["finance", "documents", "health"])
    h.w.service.finance_summary = lambda: _money("100.00", "80.00")
    h.w.service.health_summary = lambda days=None: _health()
    _, body = _page(h, page)
    assert set(body) == {"status", "page", "summary", "visuals", "insights", "missing", "model_unavailable"}
    assert body["page"] == page
    assert all(visual["items"] for visual in body["visuals"])
