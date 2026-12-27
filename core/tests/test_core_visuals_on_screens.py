"""End-to-end run items 3 and 4: the Core's 'Spending by category' ring is drawn as a donut on the Money screen, and the Core's '30-day trend'
visual is drawn on the Health screen. Synthetic Core answers; no network."""

from __future__ import annotations

import atlas_finance_web
import atlas_health_web
import atlas_page_web

CATEGORY = {
    "kind": "ring",
    "title": "Spending by category",
    "value": "EUR 300.00",
    "items": [{"label": "Food", "value": "EUR 100.00"}, {"label": "Rent", "value": "EUR 200.00"}],
}
TREND = {
    "kind": "track",
    "title": "30-day trend: resting heart rate (bpm)",
    "value": "3 readings",
    "items": [{"label": "2026-12-01 to 2026-12-07", "value": "60.5 from 3 readings"}],
}


def _fetch(path: str):
    if path == "/v1/pages/money":
        return {"status": "ok", "visuals": [CATEGORY]}
    if path == "/v1/pages/health":
        return {"status": "ok", "visuals": [TREND]}
    if path == atlas_finance_web.SUMMARY_PATH:
        return {"state": "ready", "computed_by_code": True, "currency": "EUR", "transaction_count": 2, "months": []}
    return None


def test_the_category_ring_is_drawn_as_a_donut_with_one_segment_per_category():
    html = atlas_page_web.core_visuals(_fetch, "money", atlas_page_web.TITLE_CATEGORY_PREFIX)
    assert "data-kind='ring'" in html and "Spending by category" in html
    assert html.count("<circle") == 2 and "stroke-dasharray='" in html  # Food 1/3 and Rent 2/3 of the ring
    assert "Food" in html and "EUR 100.00" in html


def test_the_money_screen_shows_the_category_donut_and_the_health_screen_the_thirty_day_trend():
    money = atlas_finance_web.finance_screen(_fetch).decode()
    assert "Spending by category" in money and "<svg class='donut'" in money
    assert atlas_page_web.core_visuals(lambda _path: None, "money", atlas_page_web.TITLE_CATEGORY_PREFIX) == ""
    trend = atlas_page_web.core_visuals(_fetch, "health", atlas_page_web.TREND_PREFIX)
    health = atlas_health_web.health_page(None, trend=trend).decode()
    assert "30-day trend: resting heart rate (bpm)" in health and "data-kind='track'" in health
    assert "30-day trend" not in atlas_health_web.health_page(None).decode()
