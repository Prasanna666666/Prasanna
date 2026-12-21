"""SCR-01 (Finance screen): the page shows the Core's summary escaped, and says so when no Core is connected. Synthetic data only."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_finance_web import finance_page, finance_summary

SUMMARY = {
    "state": "ready",
    "currency": "EUR",
    "transaction_count": 3,
    "computed_by_code": True,
    "planned_bills": [{"name": "Synthetic rent", "amount": "460.00", "due": "2026-12-01"}],
    "months": [{"month": "2026-10", "in": "1200.00", "out": "940.00"}],
}


def test_the_summary_is_shown_with_its_figures():
    page = finance_page(SUMMARY).decode()
    assert "Ready. Currency: EUR. Transactions: 3." in page and "Synthetic rent" in page and "460.00" in page and "2026-10" in page


def test_a_planned_bill_name_is_escaped_and_cannot_inject_markup():
    bad = {**SUMMARY, "planned_bills": [{"name": "<img src=x onerror=1>", "amount": "1"}]}
    page = finance_page(bad).decode()
    assert "<img src=x" not in page and "&lt;img" in page


def test_without_a_core_connection_the_page_says_so():
    page = finance_page(None).decode()
    assert "Finance is not connected" in page and "<table>" not in page


def test_a_reply_that_is_not_a_summary_is_treated_as_no_connection():
    assert finance_summary(lambda path: {"error": "denied"}) is None
    assert finance_summary(None) is None
    assert finance_summary(lambda path: SUMMARY) == SUMMARY
