"""FIN-03: an owner-chosen bank statement (CSV or OFX) is imported into the Finance records exactly, once, and under consent."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from conftest import KEY

from atlas_core.bank_statement import import_statement, parse_statement
from atlas_core.errors import CoreError
from atlas_core.recordstore import RecordStore, StoredRecords

TODAY = date(2026, 12, 21)
CSV = b"""Date,Description,Amount
2026-12-01,SYNTHETIC GROCER,-42.10
2026-12-02,SYNTHETIC EMPLOYER PAY,"2,500.00"
2026-12-02,SYNTHETIC GROCER,-42.10
2026-12-02,SYNTHETIC GROCER,-42.10
2026-13-40,BAD DATE,-1.00
2026-12-03,BAD AMOUNT,abc
2099-01-01,FUTURE,-5.00
"""
OFX = b"""OFXHEADER:100
<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><BANKTRANLIST>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261205120000<TRNAMT>-19.99<FITID>F-001<NAME>SYNTHETIC STREAMING
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261206<TRNAMT>100.00<FITID>F-002<NAME>SYNTHETIC REFUND
</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>
"""


def allow(commit):
    commit()
    return True


def deny(commit):
    return False


@pytest.fixture
def store(tmp_path):
    raw = RecordStore(tmp_path / "finance.sqlite", KEY + "bank", frozenset({"finance"}))
    try:
        yield StoredRecords(raw, "finance")
    finally:
        raw.close()


def test_csv_rows_become_exact_expense_and_income_records(store):
    out = import_statement(store, CSV, "csv", account="current-1", currency="EUR", today=TODAY, commit_if_permitted=allow)
    assert out["added"] == 4 and out["rows"] == 7
    assert out["skipped"] == [{"line": 6, "code": "bad_date"}, {"line": 7, "code": "bad_amount"}, {"line": 8, "code": "future_date"}]
    rows = sorted(store.records.values(), key=lambda r: (r.date, r.fields["kind"]))
    assert [(r.date, r.fields["kind"], r.fields["amount"]) for r in rows] == [
        ("2026-12-01", "expense", "42.10"),
        ("2026-12-02", "expense", "42.10"),
        ("2026-12-02", "expense", "42.10"),
        ("2026-12-02", "income", "2500.00"),
    ]
    assert sum(Decimal(r.fields["amount"]) for r in rows if r.fields["kind"] == "expense") == Decimal("126.30")


def test_importing_the_same_statement_again_adds_nothing(store):
    import_statement(store, CSV, "csv", account="current-1", currency="EUR", today=TODAY, commit_if_permitted=allow)
    again = import_statement(store, CSV, "csv", account="current-1", currency="EUR", today=TODAY, commit_if_permitted=allow)
    assert (again["added"], again["already_saved"]) == (0, 4) and len(store.records) == 4


def test_two_identical_purchases_on_one_day_are_both_kept(store):
    import_statement(store, CSV, "csv", account="current-1", currency="EUR", today=TODAY, commit_if_permitted=allow)
    same_day = [r for r in store.records.values() if r.date == "2026-12-02" and r.fields["kind"] == "expense"]
    assert len(same_day) == 2


def test_ofx_uses_the_banks_own_transaction_ids(store):
    out = import_statement(store, OFX, "ofx", account="card-2", currency="GBP", today=TODAY, commit_if_permitted=allow)
    assert out["added"] == 2 and out["skipped"] == []
    kinds = {r.title: (r.date, r.fields["kind"], r.fields["amount"], r.fields["currency"]) for r in store.records.values()}
    assert kinds == {"SYNTHETIC STREAMING": ("2026-12-05", "expense", "19.99", "GBP"), "SYNTHETIC REFUND": ("2026-12-06", "income", "100.00", "GBP")}


def test_without_consent_nothing_is_written(store):
    with pytest.raises(CoreError) as caught:
        import_statement(store, CSV, "csv", account="current-1", currency="EUR", today=TODAY, commit_if_permitted=deny)
    assert caught.value.code == "forbidden" and store.records == {}


def test_a_slash_date_needs_the_owner_to_say_which_order():
    data = b"Date,Details,Debit,Credit\n03/04/2026,SYNTHETIC SHOP,12.00,\n03/04/2026,SYNTHETIC SALARY,,900.00\n"
    _, skipped = parse_statement(data, "csv", account="a", currency="EUR", today=TODAY)
    assert [s["code"] for s in skipped] == ["bad_date", "bad_date"]
    dmy, _ = parse_statement(data, "csv", account="a", currency="EUR", today=TODAY, date_order="dmy")
    mdy, _ = parse_statement(data, "csv", account="a", currency="EUR", today=TODAY, date_order="mdy")
    assert [(r.date, r.fields["kind"]) for r in dmy] == [("2026-04-03", "expense"), ("2026-04-03", "income")]
    assert {r.date for r in mdy} == {"2026-03-04"}


@pytest.mark.parametrize(
    ("data", "fmt", "currency"),
    [(b"", "csv", "EUR"), (b"Date,Amount\n2026-01-01,1\n", "csv", "EUR"), (CSV, "qif", "EUR"), (CSV, "csv", "euro")],
)
def test_a_statement_that_cannot_be_read_is_refused_whole(data, fmt, currency):
    with pytest.raises(CoreError):
        parse_statement(data, fmt, account="a", currency=currency, today=TODAY)


def test_skipped_lines_never_echo_row_content(store):
    out = import_statement(store, CSV, "csv", account="current-1", currency="EUR", today=TODAY, commit_if_permitted=allow)
    assert "BAD" not in repr(out["skipped"]) and "FUTURE" not in repr(out)
