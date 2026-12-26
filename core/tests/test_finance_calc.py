"""Stage 5, Finance: exact arithmetic by code. Every figure is computed by two independent routes, a summary names its inputs and can be re-verified, and a tampered figure is refused."""

from __future__ import annotations

from decimal import Decimal

import pytest

from atlas_core.finance_calc import (
    CalcError,
    budget_variance,
    by_category,
    by_month,
    cash_flow,
    month_over_month,
    possible_duplicates,
    previous_month,
    recurring,
    summary_records,
    total,
    transactions,
    unusual,
    verify_summary,
)
from atlas_core.records import Record, RecordError

pytestmark = pytest.mark.criterion(15)


def tx(rid, day, amount, kind="expense", category="groceries", merchant=""):
    fields = {"amount": amount, "currency": "EUR", "kind": kind, "category": category}
    if merchant:
        fields["merchant"] = merchant
    return Record(rid, "finance", day, f"{category} {rid}", fields)


DATA = [
    tx("t1", "2026-09-03", "100.10", merchant="Shop"),
    tx("t2", "2026-09-20", "50.20", category="fuel"),
    tx("t3", "2026-10-02", "0.10", merchant="Shop"),
    tx("t4", "2026-10-02", "0.20", merchant="Shop"),
    tx("t5", "2026-10-15", "412.30", category="rent"),
    tx("s1", "2026-10-01", "3000.00", kind="income", category="salary"),
    tx("n1", "2026-08-05", "9.99", category="media", merchant="Stream"),
    tx("n2", "2026-09-05", "9.99", category="media", merchant="Stream"),
    tx("n3", "2026-10-05", "9.99", category="media", merchant="Stream"),
]


def test_sums_are_exact_where_floats_are_not():
    assert 0.1 + 0.2 != 0.3  # the reason money is never a float
    assert total(t for t in transactions(DATA) if t.record_id in ("t3", "t4")) == Decimal("0.30")
    month = by_month(transactions(DATA))
    assert month == {"2026-08": Decimal("9.99"), "2026-09": Decimal("160.29"), "2026-10": Decimal("422.59")}
    assert sum(by_category(transactions(DATA), "2026-10").values()) == month["2026-10"]  # categories add up to the month, exactly


def test_month_over_month_is_exact_and_the_percentage_is_labelled_rounded_and_absent_without_a_base():
    change = month_over_month(transactions(DATA), "2026-10")
    assert (change.previous, change.current, change.delta) == (Decimal("160.29"), Decimal("422.59"), Decimal("262.30")) and change.percent == Decimal("163.6")
    assert month_over_month(transactions(DATA), "2026-08").percent is None  # no earlier month: no percentage exists
    assert previous_month("2026-01") == "2025-12" and previous_month("2026-03") == "2026-02"


def test_recurring_charges_need_the_same_merchant_the_same_amount_and_consecutive_months():
    found = recurring(transactions(DATA))
    assert found == [("Stream", Decimal("9.99"), ["2026-08", "2026-09", "2026-10"])]
    gap = [tx("a", "2026-01-05", "5.00", merchant="M"), tx("b", "2026-02-05", "5.00", merchant="M"), tx("c", "2026-04-05", "5.00", merchant="M")]
    assert recurring(transactions(gap)) == []  # a missing month breaks the run


def test_budget_variance_and_cash_flow():
    v = budget_variance(transactions(DATA), "2026-10", {"groceries": Decimal("0.50"), "rent": Decimal("400.00"), "fuel": Decimal("60.00")})
    assert (
        v["groceries"] == (Decimal("0.30"), Decimal("0.50"), Decimal("0.20"))
        and v["rent"][2] == Decimal("-12.30")
        and v["fuel"] == (Decimal("0.00"), Decimal("60.00"), Decimal("60.00"))
    )
    assert cash_flow(transactions(DATA), "2026-10") == (Decimal("3000.00"), Decimal("422.59"), Decimal("2577.41"))


def test_a_summary_names_its_inputs_is_a_finance_record_and_can_be_recomputed():
    summaries = summary_records(DATA)
    oct_rent = next(s for s in summaries if s.record_id == "sum-2026-10-rent")
    assert (
        oct_rent.domain == "finance"
        and oct_rent.fields["amount"] == "412.30"
        and "t5" in oct_rent.fields["note"]
        and "computed by code" in oct_rent.fields["note"]
    )
    assert all(verify_summary(s, DATA) for s in summaries)
    assert summary_records(summaries + DATA) == summaries  # a summary never feeds another summary


def test_a_tampered_or_stale_summary_is_refused():
    good = next(s for s in summary_records(DATA) if s.record_id == "sum-2026-10-rent")
    forged = Record(good.record_id, "finance", good.date, good.title, {**good.fields, "amount": "412.31"})
    assert verify_summary(forged, DATA) is False
    missing = [r for r in DATA if r.record_id != "t5"]
    assert verify_summary(good, missing) is False  # an input is gone
    changed = [r if r.record_id != "t5" else tx("t5", "2026-10-15", "500.00", category="rent") for r in DATA]
    assert verify_summary(good, changed) is False  # an input changed
    assert verify_summary(tx("x", "2026-10-01", "1.00"), DATA) is False  # not a summary at all


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"amount": "12.5", "currency": "EUR", "kind": "expense"}, "bad_amount"),
        ({"amount": "1e3", "currency": "EUR", "kind": "expense"}, "bad_amount"),
        ({"amount": "12.50", "currency": "EUR", "kind": "refund"}, "bad_kind"),
        ({"amount": "12.50", "kind": "expense"}, "missing_field"),
        ({"amount": "12.50", "currency": "EUR", "kind": "expense", "colour": "red"}, "unknown_field"),
    ],
)
def test_a_record_outside_the_exact_amount_contract_is_refused_with_a_code(fields, code):
    with pytest.raises(RecordError) as e:
        Record("bad", "finance", "2026-10-01", "x", fields)
    assert e.value.code == code


def test_a_date_that_is_not_a_calendar_date_is_refused():
    with pytest.raises(CalcError) as e:
        transactions([Record("d", "finance", "not-a-date", "x", {"amount": "1.00", "currency": "EUR", "kind": "expense"})])
    assert e.value.code == "bad_date"


def usd(rid, day, amount, category="groceries"):
    return Record(rid, "finance", day, f"{category} {rid}", {"amount": amount, "currency": "USD", "kind": "expense", "category": category})


def test_amounts_in_different_currencies_are_never_added_or_relabelled():
    """ATLAS-FIN-029: 100.00 EUR plus 100.00 USD is not 200.00 of anything."""
    from atlas_core.finance_calc import CalcError, currencies, only

    mixed = [
        tx("e1", "2026-10-02", "100.00"),
        usd("u1", "2026-10-03", "100.00"),
        Record("i1", "finance", "2026-10-04", "inr", {"amount": "8300.00", "currency": "INR", "kind": "expense", "category": "groceries"}),
    ]
    txs = transactions(mixed)
    assert currencies(txs) == ["EUR", "INR", "USD"]
    for aggregate in (total, by_month, lambda t: by_category(t, "2026-10"), lambda t: cash_flow(t, "2026-10")):
        with pytest.raises(CalcError) as refused:
            aggregate(txs)
        assert refused.value.code == "mixed_currency"
    assert total(only(txs, "USD")) == Decimal("100.00") and total(only(txs, "EUR")) == Decimal("100.00")
    summaries = {s.record_id: s for s in summary_records(mixed)}
    assert set(summaries) == {"sum-2026-10-groceries", "sum-2026-10-groceries-USD", "sum-2026-10-groceries-INR"}
    assert {k: (s.fields["amount"], s.fields["currency"]) for k, s in summaries.items()} == {
        "sum-2026-10-groceries": ("100.00", "EUR"),
        "sum-2026-10-groceries-USD": ("100.00", "USD"),
        "sum-2026-10-groceries-INR": ("8300.00", "INR"),
    }
    assert all(verify_summary(s, mixed) for s in summaries.values())
    forged = Record(
        summaries["sum-2026-10-groceries-USD"].record_id, "finance", "2026-10-28", "x", {**summaries["sum-2026-10-groceries-USD"].fields, "currency": "EUR"}
    )
    assert verify_summary(forged, mixed) is False  # a summary relabelled with another currency does not verify


@pytest.mark.parametrize("bad", ["eur", "EURO", "€", "", "E1R"])
def test_a_currency_that_is_not_an_iso_code_is_refused_at_the_record_boundary(bad):
    with pytest.raises(RecordError):
        Record("x", "finance", "2026-10-02", "t", {"amount": "1.00", "currency": bad, "kind": "expense"})


def _dup(record: Record, of: str) -> Record:
    return Record(record.record_id, record.domain, record.date, record.title, {**record.fields, "duplicate_of": of})


def test_a_transaction_the_owner_confirmed_as_a_duplicate_is_kept_but_counted_once():
    """UC-L23: the same purchase imported twice (two overlapping statements) is counted once once the owner confirms it; the duplicate record is
    kept (the original is preserved, nothing is deleted) and is no input of any total or summary."""
    first = tx("a1", "2026-10-05", "42.50", merchant="Albert Heijn")
    again = _dup(tx("b7", "2026-10-05", "42.50", merchant="  albert   HEIJN "), "a1")
    other = tx("a2", "2026-10-06", "10.00", merchant="Bakker")
    counted = transactions([first, again, other])
    assert [t.record_id for t in counted] == ["a1", "a2"] and total(counted) == Decimal("52.50")
    assert by_month(counted) == {"2026-10": Decimal("52.50")}
    [summary] = summary_records([first, again, other])
    assert summary.fields["amount"] == "52.50" and "b7" not in summary.fields["note"] and verify_summary(summary, [first, again, other])


def test_a_duplicate_mark_that_does_not_match_its_original_refuses_every_figure():
    """A mark naming a missing record, a record with another amount, day or merchant, or another duplicate is not trusted: the calculation refuses
    rather than silently drop a real transaction."""
    first = tx("a1", "2026-10-05", "42.50", merchant="Albert Heijn")
    for bad in (
        _dup(tx("b7", "2026-10-05", "42.50", merchant="Albert Heijn"), "missing"),
        _dup(tx("b7", "2026-10-05", "42.51", merchant="Albert Heijn"), "a1"),
        _dup(tx("b7", "2026-10-06", "42.50", merchant="Albert Heijn"), "a1"),
        _dup(tx("b7", "2026-10-05", "42.50", merchant="Jumbo"), "a1"),
    ):
        with pytest.raises(CalcError) as e:
            transactions([first, bad])
        assert e.value.code == "bad_duplicate"
    chained = [
        first,
        _dup(tx("b7", "2026-10-05", "42.50", merchant="Albert Heijn"), "a1"),
        _dup(tx("c9", "2026-10-05", "42.50", merchant="Albert Heijn"), "b7"),
    ]
    with pytest.raises(CalcError):
        transactions(chained)  # a duplicate of a duplicate names no counted record


def test_possible_duplicates_are_reported_for_the_owner_and_still_counted():
    """Two equal purchases on one day can be real, so look-alikes are reported (same day, exact amount, currency, kind, merchant without case or
    spacing) and never removed; a different amount, day or merchant is not a look-alike."""
    rows = [
        tx("a1", "2026-10-05", "42.50", merchant="Albert Heijn"),
        tx("b7", "2026-10-05", "42.50", merchant="albert  heijn"),
        tx("c1", "2026-10-05", "42.51", merchant="Albert Heijn"),
        tx("d1", "2026-10-06", "42.50", merchant="Albert Heijn"),
        tx("e1", "2026-10-05", "42.50", merchant="Jumbo"),
    ]
    counted = transactions(rows)
    assert possible_duplicates(counted) == [["a1", "b7"]] and total(counted) == Decimal("212.51")


def test_an_expense_far_above_the_usual_for_its_category_is_found_exactly_and_a_first_purchase_never_is():
    """S6-X09 / S5-X02: more than three times the exact median of at least three earlier expenses in the same category and currency. The median
    is a Decimal (no float): 3x 40.00 is 120.00, so 120.00 is not unusual and 120.01 is."""
    rows = [
        tx("g1", "2026-09-01", "40.00"),
        tx("g2", "2026-09-08", "38.00"),
        tx("g3", "2026-09-15", "42.00"),
        tx("g4", "2026-09-22", "120.00"),  # exactly 3x the median of 38, 40, 42 (40.00): not more than
        tx("g5", "2026-10-01", "131.01"),  # earlier 38, 40, 42, 120: median 41.00, 3x = 123.00
        tx("r1", "2026-09-01", "900.00", category="rent"),  # a first purchase in its category: nothing to compare with
        tx("u1", "2026-09-30", "999.00", kind="income", category="groceries"),  # income is not an expense
    ]
    found = unusual(transactions(rows))
    assert [(u.record_id, u.amount, u.typical) for u in found] == [("g5", Decimal("131.01"), Decimal("41.00"))]
    assert all(isinstance(u.typical, Decimal) for u in found)


def test_unusual_compares_only_within_one_currency_and_category():
    eur = [tx(f"e{i}", f"2026-09-0{i}", "10.00") for i in range(1, 4)]
    usd = Record("d1", "finance", "2026-09-05", "groceries d1", {"amount": "100.00", "currency": "USD", "kind": "expense", "category": "groceries"})
    fuel = tx("f1", "2026-09-06", "100.00", category="fuel")
    assert unusual(transactions([*eur, usd, fuel])) == []


# UC-017: statement reconciliation, budget variance against budget records and loan amortisation, by code in exact decimals.
from atlas_core.finance_calc import amortise, budget_lines, exact_money, reconcile_statement, statement_checks  # noqa: E402


def standing(rid, kind, amount, currency="EUR", **fields):
    return Record(rid, "finance", fields.pop("date", "2026-10-01"), f"{kind} {rid}", {"amount": amount, "currency": currency, "kind": kind, **fields})


def test_budgets_payslips_goals_and_statements_are_never_counted_as_transactions():
    others = [
        standing("b", "budget", "400.00", category="groceries"),
        standing("p", "payslip", "2500.01", period="2026-10", gross="3300.01"),
        standing("g", "goal", "1200.99", note="bike"),
        standing("s", "statement", "10.00", opening="0.00", period_start="2026-10-01", period_end="2026-10-31"),
    ]
    txs = transactions([*DATA, *others])
    assert {t.record_id for t in txs} == {r.record_id for r in DATA}
    assert cash_flow(txs, "2026-10") == cash_flow(transactions(DATA), "2026-10")


STATEMENT_TXS = [
    tx("a", "2026-10-01", "0.10", kind="income", category="interest"),  # the first day is inside
    tx("b", "2026-10-31", "0.20"),  # the last day is inside
    tx("c", "2026-11-01", "99.00"),  # the day after is outside
    tx("d", "2026-09-30", "99.00"),  # the day before is outside
    Record(
        "u", "finance", "2026-10-15", "usd", {"amount": "5.00", "currency": "USD", "kind": "expense", "category": "x"}
    ),  # another currency is never added in
]


def test_a_statement_reconciles_exactly_over_its_inclusive_period_or_states_the_exact_difference():
    txs = transactions(STATEMENT_TXS)
    ok = reconcile_statement(txs, "2026-10-01", "2026-10-31", "1000.00", "999.90", "EUR")
    assert ok.matched and (ok.income, ok.expenses, ok.computed_closing, ok.difference) == (Decimal("0.10"), Decimal("0.20"), Decimal("999.90"), Decimal("0.00"))
    assert ok.transaction_ids == ("a", "b")
    off = reconcile_statement(txs, "2026-10-01", "2026-10-31", "1000.00", "999.89", "EUR")
    assert not off.matched and off.difference == Decimal("-0.01") and off.transaction_ids == ("a", "b")
    negative = reconcile_statement(txs, "2026-10-01", "2026-10-31", "-0.05", "-0.15", "EUR")  # an overdrawn account
    assert negative.matched and negative.computed_closing == Decimal("-0.15")
    empty = reconcile_statement(txs, "2026-12-01", "2026-12-31", "1.00", "1.00", "EUR")
    assert empty.matched and empty.transaction_ids == ()
    usd = reconcile_statement(txs, "2026-10-01", "2026-10-31", "10.00", "5.00", "USD")
    assert usd.matched and usd.transaction_ids == ("u",)


@pytest.mark.parametrize(
    ("start", "end", "opening", "closing", "code"),
    [
        ("2026-10-31", "2026-10-01", "1.00", "1.00", "bad_period"),
        ("2026-10", "2026-10-31", "1.00", "1.00", "bad_period"),
        ("2026-10-01", "2026-10-31", "1.0000001", "1.00", "bad_amount"),  # outside recorded precision; never silently rounded
        ("2026-10-01", "2026-10-31", 1.0, "1.00", "not_exact"),  # a float is refused, never converted
        ("2026-10-01", "2026-10-31", "", "1.00", "bad_amount"),
        ("2026-10-01", "2026-10-31", "NaN", "1.00", "bad_amount"),
    ],
)
def test_a_statement_that_cannot_be_reconciled_exactly_is_refused_with_a_code(start, end, opening, closing, code):
    with pytest.raises(CalcError) as e:
        reconcile_statement(transactions(STATEMENT_TXS), start, end, opening, closing, "EUR")
    assert e.value.code == code


def test_statement_records_are_reconciled_oldest_first():
    records = [
        standing("s2", "statement", "999.90", opening="1000.00", period_start="2026-10-01", period_end="2026-10-31"),
        standing("s1", "statement", "1000.00", opening="1099.00", period_start="2026-09-01", period_end="2026-09-30"),
    ]
    checks = statement_checks(records, transactions(STATEMENT_TXS))
    assert [(c.end, c.matched, c.difference) for c in checks] == [("2026-09-30", True, Decimal("0.00")), ("2026-10-31", True, Decimal("0.00"))]


def test_budget_lines_compare_the_month_with_each_budget_record_exactly_in_its_own_currency():
    records = [
        tx("g1", "2026-10-02", "0.10"),
        tx("g2", "2026-10-03", "0.20"),
        tx("g0", "2026-09-03", "50.00"),  # another month
        Record("u1", "finance", "2026-10-04", "usd", {"amount": "7.00", "currency": "USD", "kind": "expense", "category": "groceries"}),
        standing("bg", "budget", "0.30", category="groceries"),
        standing("bf", "budget", "10.00", category="fuel"),
        standing("bu", "budget", "5.00", currency="USD", category="groceries"),
    ]
    lines = budget_lines(records, transactions(records), "2026-10")
    assert [(b.currency, b.category, b.budget, b.spent, b.variance, b.state) for b in lines] == [
        ("EUR", "fuel", Decimal("10.00"), Decimal("0.00"), Decimal("10.00"), "under"),
        ("EUR", "groceries", Decimal("0.30"), Decimal("0.30"), Decimal("0.00"), "on"),  # 0.10 + 0.20 is exactly 0.30
        ("USD", "groceries", Decimal("5.00"), Decimal("7.00"), Decimal("-2.00"), "over"),
    ]
    with pytest.raises(CalcError) as e:
        budget_lines([*records, standing("bg2", "budget", "0.40", category="groceries")], transactions(records), "2026-10")
    assert e.value.code == "duplicate_budget"
    with pytest.raises(CalcError) as e2:
        budget_lines(records, transactions(records), "October")
    assert e2.value.code == "bad_period"


def test_a_loan_schedule_is_exact_rounds_half_up_each_period_and_its_last_payment_settles_the_balance():
    s = amortise("10000.00", "5", 12)
    assert s.payment == Decimal("856.07") and len(s.instalments) == 12 and s.rounding == "half_up_cent_per_period_last_payment_settles"
    first = s.instalments[0]
    assert (first.interest, first.principal, first.balance) == (
        Decimal("41.67"),
        Decimal("814.40"),
        Decimal("9185.60"),
    )  # 10000 * 5 / 1200 = 41.666... -> 41.67
    last = s.instalments[-1]
    assert (last.payment, last.interest, last.balance) == (Decimal("856.12"), Decimal("3.55"), Decimal("0.00"))
    assert s.total_interest == sum((i.interest for i in s.instalments), Decimal(0)) == Decimal("272.89")
    assert s.total_paid == s.principal + s.total_interest == Decimal("10272.89")
    for before, after in zip(s.instalments, s.instalments[1:], strict=False):
        assert after.balance == before.balance - after.principal and after.payment == after.interest + after.principal
    assert all(isinstance(v, Decimal) and v == v.quantize(Decimal("0.01")) for i in s.instalments for v in (i.payment, i.interest, i.principal, i.balance))


def test_loan_schedule_edge_cases_zero_rate_one_month_and_a_payment_that_would_overpay():
    zero = amortise("100.00", "0", 3)  # 33.333... -> 33.33, and the last payment takes the extra cent
    assert [i.payment for i in zero.instalments] == [Decimal("33.33"), Decimal("33.33"), Decimal("33.34")] and zero.total_interest == Decimal("0.00")
    one = amortise("1000.00", "12", 1)
    assert [(i.payment, i.interest, i.balance) for i in one.instalments] == [(Decimal("1010.00"), Decimal("10.00"), Decimal("0.00"))]
    tiny = amortise("0.10", "0", 12)  # 0.0083 rounds up to 0.01: the loan is repaid after ten payments, never overpaid
    assert len(tiny.instalments) == 10 and tiny.total_paid == Decimal("0.10") and tiny.instalments[-1].balance == Decimal("0.00")
    long = amortise("100000.00", "3.5", 360)
    assert long.payment == Decimal("449.04") and long.instalments[-1].balance == Decimal("0.00") and long.total_paid == long.principal + long.total_interest


@pytest.mark.parametrize(
    ("principal", "rate", "months", "code"),
    [
        (10000.0, "5", 12, "not_exact"),
        ("10000.00", 5.0, 12, "not_exact"),
        ("10000.001", "5", 12, "bad_amount"),
        ("0.00", "5", 12, "bad_amount"),
        ("-1.00", "5", 12, "bad_amount"),
        ("100.00", "-0.1", 12, "bad_rate"),
        ("100.00", "100.1", 12, "bad_rate"),
        ("100.00", "five", 12, "bad_rate"),
        ("100.00", "5", 0, "bad_term"),
        ("100.00", "5", 1201, "bad_term"),
        ("100.00", "5", True, "bad_term"),
    ],
)
def test_a_loan_that_cannot_be_computed_exactly_is_refused_with_a_code(principal, rate, months, code):
    with pytest.raises(CalcError) as e:
        amortise(principal, rate, months)
    assert e.value.code == code


def test_exact_money_never_takes_a_float_or_rounds_silently():
    assert exact_money("1.5") == Decimal("1.50") and exact_money(3) == Decimal("3.00") and exact_money(Decimal("-0.01")) == Decimal("-0.01")
    for value, code in ((0.1, "not_exact"), (True, "not_exact"), ("0.005", "bad_amount"), ("Infinity", "bad_amount"), ("x", "bad_amount")):
        with pytest.raises(CalcError) as e:
            exact_money(value)
        assert e.value.code == code


def test_repeated_identity_is_counted_once_but_conflicting_versions_never_produce_a_total():
    original = tx("repeat-id", "2026-09-03", "19.95", merchant="Fixture Shop")
    equal_purchase = tx("another-id", "2026-09-03", "19.95", merchant="Fixture Shop")
    assert total(transactions([original, original])) == Decimal("19.95")
    assert total(transactions([original, equal_purchase])) == Decimal("39.90")
    changed = tx("repeat-id", "2026-09-03", "29.95", merchant="Fixture Shop")
    with pytest.raises(CalcError, match="conflicting_transaction_versions"):
        transactions([original, changed])


def test_cross_period_or_income_expense_operations_refuse_a_different_currency():
    from atlas_core.finance_calc import Tx, cash_flow, month_over_month

    eur = Tx("a", "2026-09-10", Decimal("9.00"), "expense", "food", "merchant", "EUR")
    kwd = Tx("b", "2026-10-03", Decimal("1.234"), "expense", "food", "merchant", "KWD")
    inbound = Tx("c", "2026-10-03", Decimal("1.111111"), "income", "food", "merchant", "EUR")
    with pytest.raises(CalcError, match="mixed_currency"):
        month_over_month([eur, kwd], "2026-10")
    with pytest.raises(CalcError, match="mixed_currency"):
        cash_flow([kwd, inbound], "2026-10")


def test_typed_finance_proof_never_trusts_a_repeated_or_malformed_contributor_list():
    from dataclasses import replace

    from atlas_core.finance_calc import verify_summary

    original = Record("r1", "finance", "2026-10-01", "record", {"amount": "1.000001", "currency": "BHD", "kind": "expense", "category": "grocery"})
    valid = summary_records([original])[0]
    assert verify_summary(valid, [original])
    altered = replace(valid, fields={**valid.fields, "amount": "2.000002", "note": "computed by code from 2 transactions: r1, r1"})
    assert not verify_summary(altered, [original])
    malformed = replace(valid, fields={**valid.fields, "note": "computed by code from a record"})
    assert not verify_summary(malformed, [original])


def test_a_malformed_or_negative_cursor_is_reported_as_changed_not_raised():
    # The API pattern refuses these; a direct caller must get the same answer as a stale cursor, never a raw ValueError or a slice of the wrong rows.
    from atlas_core.finance_calc import finance_archive_page, monthly_evidence

    for cursor in ("garbage", "x:y", "-25:" + "0" * 64, "25:" + "0" * 64):
        assert monthly_evidence([], "2026-01", "EUR", "grant", cursor) == {"state": "changed"}
        assert finance_archive_page([], "holdings", "grant", cursor) == {"state": "changed"}
