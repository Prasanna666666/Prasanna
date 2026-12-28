"""SCR-01 (Finance screen): the page shows the Core's summary escaped, and says so when no Core is connected. Synthetic data only."""

import re
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
from atlas_finance_web import BAR_PATH, CORE_MONTH_PATH, finance_page, finance_summary, handle
from conftest import KEY
from test_domains import DomainWorld
from test_web_compare_and_filters import Website

from atlas_core import contracts
from atlas_core.finance_calc import Tx, monthly_evidence
from atlas_core.records import Record
from atlas_core.recordstore import RecordStore, StoredRecords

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


# A chart bar opens the records it sums. The Core's month records are read here with the real evidence calculation over synthetic
# transactions; the expected sums are written by hand, so the page is checked against them and not against itself.
DECEMBER = [Tx(f"d{number:02d}", "2026-12-02", Decimal("1.10"), "expense", "groceries", "Synthetic Market", "EUR") for number in range(1, 26)]
DECEMBER += [
    Tx("d26", "2026-12-03", Decimal("5.00"), "expense", "transport", "<i>Synthetic</i> Bus", "EUR"),
    Tx("i1", "2026-12-01", Decimal("100.00"), "income", "pay", "Synthetic Employer", "EUR"),
]
BARS_SUMMARY = {
    "state": "ready",
    "currency": "EUR",
    "transaction_count": 27,
    "computed_by_code": True,
    "months": [{"month": "2026-12", "total": "32.50"}],
    "latest": {"month": "2026-12", "total": "32.50", "categories": [{"category": "groceries", "total": "27.50"}, {"category": "transport", "total": "5.00"}]},
    "cash_flow": [{"currency": "EUR", "month": "2026-12", "income": "100.00", "expense": "32.50", "net": "67.50"}],
}


def _core_month(txs, calls):
    def post(path, body):
        assert path == CORE_MONTH_PATH, path
        calls.append(dict(body))
        return monthly_evidence(txs, body["month"], body["currency"], "grant", body.get("cursor") or None)

    return post


def _bar_fields(page, kind, category=None):
    """The hidden fields of the page's bar of this kind (as the browser would post them)."""
    for form in re.findall(r"<form method='post' action='/finance/bar-evidence'>(.*?)</form>", page):
        fields = dict(re.findall(r"name='(\w+)' value='([^']*)'", form))
        if fields.get("kind") == kind and (category is None or fields.get("category") == category):
            return fields
    raise AssertionError(f"no {kind} bar on the page")


def _open(fields, txs=DECEMBER, summary=BARS_SUMMARY, calls=None):
    calls = [] if calls is None else calls
    status, body = handle(BAR_PATH, fields, _core_month(txs, calls), lambda path: summary)
    assert status == 200
    return body.decode()


def _listed(page):
    """The record rows of the drilldown section only: (record ids, exact sum of their amounts)."""
    section = page.split("<section><h2>Records behind", 1)[1].split("</section>", 1)[0]
    rows = re.findall(r"<tr><td>([^<]+)</td><td>([^<]+)</td><td>([0-9.]+)</td><td>(\w+)</td>", section)
    return [record_id for record_id, *_ in rows], sum((Decimal(amount) for _id, _date, amount, _kind in rows), Decimal("0"))


def test_the_spending_bar_lists_every_record_of_its_month_across_pages_and_they_add_to_the_bar():
    calls: list[dict] = []
    page = _open(_bar_fields(finance_page(BARS_SUMMARY, can_write=True).decode(), "spending"), calls=calls)
    ids, total = _listed(page)
    assert len(ids) == 26 and "d26" in ids and "i1" not in ids  # expense records only: the income record is the money-in bar
    assert total == Decimal("32.50") and "Records: 26. Their exact sum is 32.50 EUR, the amount the bar shows (32.50 EUR)." in page
    assert len(calls) == 2 and "cursor" not in calls[0] and calls[1]["cursor"]  # the Core's two pages, read in order
    assert "<i>Synthetic</i>" not in page and "&lt;i&gt;Synthetic&lt;/i&gt; Bus" in page  # a payee is escaped


def test_the_category_and_money_bars_list_their_own_records_and_add_to_their_bar():
    page = finance_page(BARS_SUMMARY, can_write=True).decode()
    ids, total = _listed(_open(_bar_fields(page, "category", category="groceries")))
    assert len(ids) == 25 and total == Decimal("27.50") and "d26" not in ids
    ids, total = _listed(_open(_bar_fields(page, "category", category="transport")))
    assert ids == ["d26"] and total == Decimal("5.00")
    ids, total = _listed(_open(_bar_fields(page, "money_in")))
    assert ids == ["i1"] and total == Decimal("100.00")
    ids, total = _listed(_open(_bar_fields(page, "money_out")))
    assert len(ids) == 26 and total == Decimal("32.50")


def test_a_bar_with_no_records_in_its_month_says_so_honestly_and_lists_nothing():
    summary = {**BARS_SUMMARY, "cash_flow": [{"currency": "EUR", "month": "2026-12", "income": "0.00", "expense": "32.50", "net": "-32.50"}]}
    no_income = [t for t in DECEMBER if t.kind != "income"]
    page = _open(_bar_fields(finance_page(summary, can_write=True).decode(), "money_in"), txs=no_income, summary=summary)
    assert "No income record in 2026-12 for EUR makes up this bar. It shows 0.00 EUR, which is zero" in page
    assert "<td>d01</td>" not in page and "<td>i1</td>" not in page


def test_a_bar_whose_records_do_not_add_up_to_it_lists_nothing():
    tampered = {**BARS_SUMMARY, "months": [{"month": "2026-12", "total": "33.00"}]}
    page = _open(_bar_fields(finance_page(tampered, can_write=True).decode(), "spending"), summary=tampered)
    assert "add up to 32.50 EUR, not the 33.00 EUR the bar shows. Nothing is listed." in page and "<td>d01</td>" not in page


def test_a_selected_category_keeps_its_identity_when_the_figures_refresh():
    """R75: a category bar is keyed on the Core's category name. After a refresh that reorders the list, the drilldown still shows the
    selected category only; a refresh that changes its amount, or removes it and moves another category into its old position,
    gives an honest notice and lists nothing. It never shows a different category."""
    picked = _bar_fields(finance_page(BARS_SUMMARY, can_write=True).decode(), "category", category="transport")
    assert picked["category"] == "transport" and "index" not in picked

    reordered = {
        **BARS_SUMMARY,
        "latest": {
            "month": "2026-12",
            "total": "32.50",
            "categories": [{"category": "transport", "total": "5.00"}, {"category": "groceries", "total": "27.50"}],
        },
    }
    page = _open(picked, summary=reordered)
    ids, total = _listed(page)
    assert ids == ["d26"] and total == Decimal("5.00") and "Where it went, 2026-12: transport" in page
    assert "<td>d01</td>" not in page and "<td>b01</td>" not in page

    changed_amount = {
        **BARS_SUMMARY,
        "latest": {
            "month": "2026-12",
            "total": "33.50",
            "categories": [{"category": "groceries", "total": "27.50"}, {"category": "transport", "total": "6.00"}],
        },
    }
    page = _open(picked, summary=changed_amount)
    assert "not in the current Finance figures" in page and "<section><h2>Records behind" not in page
    assert "<td>d26</td>" not in page and "<td>d01</td>" not in page

    moved_into_old_position = {
        **BARS_SUMMARY,
        "latest": {"month": "2026-12", "total": "27.50", "categories": [{"category": "groceries", "total": "27.50"}]},
    }
    page = _open(picked, summary=moved_into_old_position)
    assert "not in the current Finance figures" in page and "<section><h2>Records behind" not in page
    assert "<td>d01</td>" not in page and "<td>d26</td>" not in page

    stale_groceries = _bar_fields(finance_page(BARS_SUMMARY, can_write=True).decode(), "category", category="groceries")
    groceries_changed = {
        **BARS_SUMMARY,
        "latest": {
            "month": "2026-12",
            "total": "33.00",
            "categories": [{"category": "groceries", "total": "28.00"}, {"category": "transport", "total": "5.00"}],
        },
    }
    page = _open(stale_groceries, summary=groceries_changed)
    assert "not in the current Finance figures" in page and "<section><h2>Records behind" not in page and "<td>d01</td>" not in page


@pytest.mark.parametrize(
    ("fields", "notice"),
    [
        ({"kind": "spending", "month": "2026-09", "currency": "EUR", "amount": "0.00"}, "not in the current Finance figures"),
        ({"kind": "spending", "month": "2026-12", "currency": "EUR", "amount": "33.00"}, "not in the current Finance figures"),
        ({"kind": "category", "month": "2026-12", "currency": "EUR", "amount": "27.50", "category": "fitness"}, "not in the current Finance figures"),
        ({"kind": "category", "month": "2026-12", "currency": "EUR", "amount": "27.50"}, "not in the current Finance figures"),
        ({"kind": "category", "month": "2026-12", "currency": "EUR", "amount": "27.50", "category": ""}, "not in the current Finance figures"),
        ({"kind": "rent", "month": "2026-12", "currency": "EUR", "amount": "1.00"}, "Choose a bar from the chart"),
        ({"kind": "spending", "month": "December", "currency": "EUR", "amount": "32.50"}, "Choose a bar from the chart"),
    ],
)
def test_a_bar_the_current_figures_do_not_show_reads_nothing(fields, notice):
    calls: list[dict] = []
    page = _open(fields, calls=calls)
    assert notice in page and calls == [] and "<td>d01</td>" not in page


def test_a_bar_with_no_summary_or_a_changed_record_set_says_so_and_lists_nothing():
    fields = _bar_fields(finance_page(BARS_SUMMARY, can_write=True).decode(), "spending")
    status, body = handle(BAR_PATH, fields, _core_month(DECEMBER, []), lambda path: {"error": "denied"})
    assert status == 200 and "The Core did not show the Finance figures. Nothing was read." in body.decode()

    def changed(path, body):
        return {"state": "changed"}

    status, body = handle(BAR_PATH, fields, changed, lambda path: BARS_SUMMARY)
    assert status == 200 and "The records changed. Open the bar again." in body.decode() and "<td>d01</td>" not in body.decode()


def _money(rid, day, amount, kind, merchant, category):
    return Record(
        rid, "finance", day, f"Synthetic {kind} {rid}", {"amount": amount, "currency": "EUR", "kind": kind, "category": category, "merchant": merchant}
    )


def test_through_the_real_core_each_chart_bar_opens_the_records_it_sums_and_they_add_to_it(tmp_path):
    # The first API 1.1 response in a process builds the 1.1 contract (about 8-9 s here, meta-checking 342 delta definitions). That is a
    # one-time start-up cost, not the page under test, so it is paid before the client's 10 s read timeout starts. Validation is unchanged.
    contracts._validator("FinanceSummary", "1.1")
    world = DomainWorld(tmp_path)
    world.clock.now = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
    store = RecordStore(tmp_path / "finance.sqlite", KEY + "web-bars", frozenset({"finance"}))
    records = [
        _money("b-oct", "2026-10-05", "40.00", "expense", "Synthetic Gym", "fitness"),
        *[_money(f"b{number:02d}", "2026-12-02", "1.10", "expense", "Synthetic Market", "groceries") for number in range(1, 26)],
        _money("b-bus", "2026-12-03", "5.00", "expense", "Synthetic Bus", "transport"),
        _money("b-pay", "2026-12-01", "100.00", "income", "Synthetic Employer", "pay"),
    ]
    for record in records:
        store.create(record)
    world.sources["finance"] = StoredRecords(store, "finance")
    web = None
    try:
        core = world.build()
        core.start()
        world.enable(core, "finance")
        web = Website(world.docs, atlas_core_link.CoreLink(world.client()))
        page = web.call("GET", "/finance?view=records")
        forms = [
            dict(re.findall(r"name='(\w+)' value='([^']*)'", form))
            for form in re.findall(r"<form method='post' action='/finance/bar-evidence'>(.*?)</form>", page)
        ]
        assert len(forms) == 6  # two months of spending, two categories of the latest month, money in and out of that month
        expect = {
            ("spending", "2026-12", None): (26, Decimal("32.50")),
            ("spending", "2026-10", None): (1, Decimal("40.00")),
            ("money_out", "2026-12", None): (26, Decimal("32.50")),
            ("money_in", "2026-12", None): (1, Decimal("100.00")),
        }
        for (kind, month, _none), (count, total) in expect.items():
            fields = next(f for f in forms if f["kind"] == kind and f["month"] == month)
            body = web.call("POST", "/finance/bar-evidence", fields)
            section = body.split("<section><h2>Records behind", 1)[1].split("</section>", 1)[0]
            rows = re.findall(r"<tr><td>([^<]+)</td><td>([^<]+)</td><td>([0-9.]+)</td><td>(\w+)</td>", section)
            assert len(rows) == count, (kind, month)
            assert sum((Decimal(amount) for _id, _date, amount, _kind in rows), Decimal("0")) == total == Decimal(fields["amount"])
            assert f"Their exact sum is {fields['amount']} EUR" in body
        categories = [f for f in forms if f["kind"] == "category"]
        groceries = next(f for f in categories if f["category"] == "groceries")
        body = web.call("POST", "/finance/bar-evidence", groceries)
        assert "Records: 25. Their exact sum is 27.50 EUR" in body and "<td>b-bus</td>" not in body
        forged = {**groceries, "amount": "28.00"}  # a bar the page does not show: nothing is read
        assert "not in the current Finance figures" in web.call("POST", "/finance/bar-evidence", forged) and "<td>b01</td>" not in web.call(
            "POST", "/finance/bar-evidence", forged
        )
        assert "<td>b01</td>" not in web.call("POST", "/finance/bar-evidence", {"kind": "spending", "month": "2026-09", "currency": "EUR", "amount": "0.00"})
    finally:
        if web is not None:
            web.close()
        world.close()
        store.close()
