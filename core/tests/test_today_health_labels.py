"""Today and Health show no internal source file name, and Today mixes every granted area instead of leading with finance.

Synthetic data only: the document names below are invented, the money and health figures are invented, and no real file is read.
"""

from __future__ import annotations

import json
import re

from atlas_core import insights, pages
from test_insights import _Consent, _docs, _money
from test_pages import _health, _owner, _page

# A file name or any file extension: "transactions.csv", "health-readings.pdf", "notes.txt".
FILE_NAME = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z]{2,4}\b")
SYNTHETIC_DOCS = ("transactions.csv", "health-readings.csv", "synthetic plan.txt")


def _money_with_bills() -> dict:
    summary = _money("100.00", "80.00")
    summary["month_end"] = {
        "as_of": "2026-12-01",
        "month_end": "2026-12-31",
        "balance": "500.00",
        "bills_due": "120.00",
        "bill_count": 2,
        "projected": "380.00",
    }
    return summary


def _labels(body: dict) -> str:
    return json.dumps({"visuals": body["visuals"], "insights": body["insights"], "summary": body["summary"], "missing": body["missing"]})


def test_no_page_visual_or_insight_contains_a_file_name_or_extension(tmp_path):
    h = _owner(tmp_path, ["finance", "documents", "health"])
    h.api._consent = _Consent(_docs(*SYNTHETIC_DOCS))
    h.w.service.finance_summary = lambda: _money_with_bills()
    h.w.service.health_summary = lambda days=None: _health()
    for page in ("today", "health", "money"):
        _, body = _page(h, page)
        assert body["status"] == "ok", page
        assert not FILE_NAME.search(_labels(body)), page
        assert not any(name in _labels(body) for name in SYNTHETIC_DOCS), page


def test_the_insight_cards_never_carry_a_document_name_to_the_model_or_the_page():
    cards = insights.document_cards(_docs(*SYNTHETIC_DOCS))
    assert not any(FILE_NAME.search(text) for card in cards for text in card.values())
    assert not any(FILE_NAME.search(line) for line in insights.facts(cards))


def test_today_contains_items_from_at_least_two_granted_sources_when_both_have_data(tmp_path):
    h = _owner(tmp_path, ["finance", "documents", "health"])
    h.api._consent = _Consent(_docs(*SYNTHETIC_DOCS))
    h.w.service.finance_summary = lambda: _money_with_bills()
    h.w.service.health_summary = lambda days=None: _health()
    _, body = _page(h, "today")
    kinds = {card["kind"] for card in body["insights"]}
    assert len(kinds) >= 2 and {"money", "papers", "wellbeing"} <= kinds
    assert len(body["insights"]) <= 5  # the PageView contract bounds the list
    assert body["visuals"][0]["title"] == "Today" and body["visuals"] and len(body["visuals"]) == 1


def test_today_is_not_led_by_finance_when_other_sources_have_data(tmp_path):
    h = _owner(tmp_path, ["finance", "documents", "health"])
    h.api._consent = _Consent(_docs(*SYNTHETIC_DOCS))
    h.w.service.finance_summary = lambda: _money_with_bills()
    h.w.service.health_summary = lambda days=None: _health()
    _, body = _page(h, "today")
    money = [card for card in body["insights"] if card["kind"] == "money"]
    assert len(money) <= insights.TODAY_PER_KIND
    assert [card["kind"] for card in body["insights"]].count("money") < len(body["insights"])


def test_a_source_with_no_grant_contributes_nothing_to_today(tmp_path):
    h = _owner(tmp_path, ["documents"])
    h.api._consent = _Consent(_docs(*SYNTHETIC_DOCS))
    denied = {"state": "denied", "currency": "EUR", "transaction_count": 0, "months": [], "computed_by_code": True}
    h.w.service.finance_summary = lambda: denied  # the real service answers `denied` without the grant
    h.w.service.health_summary = lambda days=None: {"state": "denied", "reading_count": 0, "measures": [], "computed_by_code": True}
    _, body = _page(h, "today")
    assert {card["kind"] for card in body["insights"]} == {"papers"}
    assert not any(card["kind"] in ("money", "wellbeing") for card in body["insights"])
    assert "Spending" not in _labels(body)


def test_the_mix_takes_one_item_from_each_area_before_a_second_one_from_any(tmp_path):
    money = [{"kind": "money", "title": f"Money {i}", "value": "1", "detail": "", "source": "finance", "action": "Open Money"} for i in range(4)]
    health = [{"kind": "wellbeing", "title": "Latest reading", "value": "61 bpm", "detail": "heart_rate on 2026-12-02", "source": "health", "action": "Open Health"}]
    papers = [{"kind": "papers", "title": "Documents indexed", "value": "2", "detail": "2 with a date", "source": "documents", "action": "Open Documents"}]
    mix = insights.today_mix(money + health + papers)
    assert [card["kind"] for card in mix] == ["money", "money", "wellbeing", "papers"]  # two from money at most, then the others
    ordered = insights.today_mix(money + health + papers, order=[4, 5, 0])  # the model ranks money first, then health, then money
    assert ordered[0]["kind"] == "wellbeing" and "Money 0" in [card["title"] for card in ordered]  # the model's first pick leads


def test_the_model_order_is_read_from_its_numbers_and_unknown_numbers_are_dropped():
    assert insights.parse_order("3 1 9 1 2", 3) == [2, 0, 1]
    assert insights.parse_order("no numbers here", 3) == []


def test_pages_build_for_today_takes_only_the_cards_it_is_given():
    cards = [{"kind": "wellbeing", "title": "Latest reading", "value": "61 bpm", "detail": "heart_rate on 2026-12-02", "source": "health", "action": "Open Health"}]
    body = pages.build("today", {"wellbeing": _health()}, cards)
    assert body["visuals"][0]["items"] == [{"label": "Latest reading", "value": "61 bpm · heart_rate on 2026-12-02"}]
    assert body["missing"] == [] and not FILE_NAME.search(_labels(body))
