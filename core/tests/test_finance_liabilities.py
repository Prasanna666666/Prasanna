"""SCR-04 (Finance cockpit): the liabilities view. Owed amounts come from the legacy debt records by code, in exact decimals, per currency,
never across currencies, and a total is shown only when every archived record is listed. Synthetic data only."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from atlas_finance_web import finance_page

from atlas_core.finance_calc import CalcError, liability_totals


def _row(record_id, label, kind, amount, currency, date="2026-10-21"):
    return {"id": record_id, "label": label, "date": date, "kind": kind, "amount": amount, "currency": currency}


def _summary(rows, more=False):
    return {
        "state": "ready",
        "currency": "EUR",
        "transaction_count": 1,
        "computed_by_code": True,
        "historical_holdings": rows,
        "historical_holdings_count": len(rows) + (1 if more else 0),
        "more_historical_holdings": more,
    }


def _page(summary):
    return finance_page(summary).decode("utf-8")


def test_debt_records_are_summed_exactly_per_currency_and_assets_are_left_out():
    rows = [
        _row("legacy-holding-1", "Synthetic loan A", "debt", "1000.10", "EUR"),
        _row("legacy-holding-2", "Synthetic loan B", "debt", "250.05", "EUR"),
        _row("legacy-holding-3", "Synthetic card", "debt", "300.00", "USD"),
        _row("legacy-holding-4", "Synthetic fund", "investment", "9999.99", "EUR"),
    ]
    page = _page(_summary(rows))
    assert "<h2 id='liabilities'>Liabilities</h2>" in page
    assert "EUR: 2 record(s), total 1250.15 EUR" in page
    assert "USD: 1 record(s), total 300.00 USD" in page
    assert "9999.99" not in page.split("<h2 id='liabilities'>")[1].split("</details>")[0]


def test_decimal_sums_are_exact_not_float():
    rows = [_row("legacy-holding-1", "a", "debt", "0.10", "EUR"), _row("legacy-holding-2", "b", "debt", "0.20", "EUR")]
    (total,) = liability_totals(rows, complete=True)
    assert total == {"currency": "EUR", "count": 2, "total": "0.30"}


def test_currencies_are_never_added_together():
    rows = [_row("legacy-holding-1", "a", "debt", "10.00", "EUR"), _row("legacy-holding-2", "b", "debt", "10.00", "USD")]
    totals = liability_totals(rows, complete=True)
    assert [t["currency"] for t in totals] == ["EUR", "USD"]
    assert all(t["total"] == "10.00" for t in totals)


def test_no_total_is_given_when_not_every_archived_record_is_listed():
    rows = [_row("legacy-holding-1", "a", "debt", "10.00", "EUR")]
    page = _page(_summary(rows, more=True))
    assert "1 record(s) shown, no total because not every archived record is listed" in page
    assert "total 10.00" not in page


def test_no_liabilities_section_without_debt_records():
    page = _page(_summary([_row("legacy-holding-1", "Synthetic fund", "investment", "5.00", "EUR")]))
    assert "id='liabilities'" not in page
    assert "id='liabilities'" not in _page(_summary([]))


def test_labels_are_escaped_and_the_section_says_the_figures_are_historical():
    rows = [_row("legacy-holding-1", "<script>x</script>", "debt", "1.00", "EUR")]
    page = _page(_summary(rows))
    assert "<script>x</script>" not in page
    assert "&lt;script&gt;x&lt;/script&gt;" in page
    assert "Historical debt records from the legacy archive. Not live balances and not cash flow." in page


def test_a_malformed_amount_is_refused_by_code_and_no_total_is_given():
    with pytest.raises(CalcError):
        liability_totals([_row("legacy-holding-1", "a", "debt", "ten euros", "EUR")], complete=True)
