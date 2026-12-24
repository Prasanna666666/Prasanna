"""SCR-01 (Finance screen): the page shows the Core's summary escaped, and says so when no Core is connected. Synthetic data only."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_finance_web import finance_page, finance_summary, handle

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


CORE_SUMMARY = {
    "state": "ready",
    "currency": "EUR",
    "transaction_count": 7,
    "computed_by_code": True,
    "latest": {"month": "2026-12", "total": "940.10", "delta": "40.10", "categories": [{"category": "rent", "total": "700.00"}]},
    "months": [{"month": "2026-11", "total": "900.00"}, {"month": "2026-12", "total": "940.10"}],
    "cash_flow": [{"currency": "EUR", "month": "2026-12", "income": "1200.00", "expense": "940.10", "net": "259.90"}],
    "planned_bills": [
        {"description": "Synthetic later", "due_date": "2027-02-01", "amount": "10.00", "currency": "EUR"},
        {"description": "Synthetic sooner", "due_date": "2027-01-01", "amount": "20.00", "currency": "EUR", "payment_state": "not_confirmed"},
    ],
}


def _what_if(form):
    status, body = handle("/finance/what-if", form, lambda path, body: pytest.fail("a what-if must not write"), lambda path: CORE_SUMMARY)
    assert status == 200
    return body.decode()


def test_the_figures_are_drawn_from_the_summary_and_the_entry_forms_are_collapsed_not_removed():
    page = finance_page(CORE_SUMMARY, can_write=True).decode()
    assert "<b>259.90 EUR</b>" in page and "Spending by month (EUR)" in page and "<svg role='img' aria-label='rent: 700.00 EUR'>" in page
    assert page.index("Synthetic sooner") < page.index("Synthetic later") and "Payment not confirmed" in page
    assert "<details><summary>Add, correct or import records</summary><h2>Record an entry</h2>" in page
    assert "action='/finance/edit'" in page and "action='/finance/bank-statement'" in page and "<script src" not in page


def test_an_empty_summary_draws_no_bar_and_says_why():
    page = finance_page({"state": "empty", "computed_by_code": True, "months": [], "latest": None}, can_write=True).decode()
    assert "<rect" not in page and "nothing to chart" in page and "No planned bills" in page and "nothing to change" in page


def test_a_monthly_change_is_computed_exactly_from_the_recorded_net():
    page = _what_if({"scenario": "monthly", "currency": "EUR", "change": "0.10", "months": "3"})
    assert "becomes <strong>259.80 EUR</strong>" in page and "779.70 becomes <strong>779.40 EUR</strong> (difference -0.30)" in page
    assert "every month repeats 2026-12" in page


def test_a_loan_comparison_is_computed_by_the_core_arithmetic_and_states_its_assumption():
    page = _what_if({"scenario": "loan", "principal": "1200", "rate": "0", "term": "12", "rate_b": "", "term_b": "24"})
    assert "monthly payment 100.00" in page and "monthly payment 50.00" in page and "Comparison minus first: monthly payment -50.00" in page
    assert "fixed nominal annual rate" in page


@pytest.mark.parametrize(
    "form",
    [
        {"scenario": "monthly", "currency": "USD", "change": "1", "months": "3"},
        {"scenario": "monthly", "currency": "EUR", "change": "1.001", "months": "3"},
        {"scenario": "monthly", "currency": "EUR", "change": "1", "months": "121"},
        {"scenario": "loan", "principal": "0", "rate": "5", "term": "12"},
        {"scenario": "loan", "principal": "10", "rate": "101", "term": "12"},
        {"scenario": "loan", "principal": "1e9", "rate": "5", "term": "12"},
    ],
)
def test_a_what_if_with_a_bad_input_calculates_nothing(form):
    assert "Nothing was calculated." in _what_if(form)
