"""Stage 5, UC-L18: importing the legacy Finance database. The original is never opened or changed, nothing is written before a clean dry run, the import reconciles row for row, and nothing here can delete."""

from __future__ import annotations

import re
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest
from kit.db import connect

from atlas_core import migration
from atlas_core.migration import MigrationError, dry_run, inventory, migrate, reconcile, retire_original
from atlas_core.records import InMemoryRecords, Record

pytestmark = pytest.mark.criterion(15)
SCHEMA = (
    "CREATE TABLE transactions (id INTEGER PRIMARY KEY, day TEXT NOT NULL, amount_minor INTEGER NOT NULL, kind TEXT NOT NULL, category TEXT NOT NULL DEFAULT 'other', note TEXT NOT NULL DEFAULT '');"
    "CREATE TABLE budgets (category TEXT PRIMARY KEY, monthly_minor INTEGER NOT NULL);"
)
ROWS = [
    (1, "2026-10-15", 41230, "expense", "rent", "October"),
    (2, "2026-10-16", 10, "expense", "tea", ""),
    (3, "2026-10-17", 20, "expense", "tea", ""),
    (4, "2026-10-01", 300000, "income", "salary", "Employer"),
]


def legacy(path: Path, rows=ROWS, key: str | None = None) -> Path:
    if key:
        conn = connect(path, key)
        conn.executescript(SCHEMA)
    else:
        conn = sqlite3.connect(str(path))
        conn.executescript(SCHEMA)
    conn.executemany("INSERT INTO transactions VALUES (?,?,?,?,?,?)", rows)
    conn.execute("INSERT INTO budgets VALUES ('tea', 500)")
    conn.commit()
    conn.close()
    for sidecar in (path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        sidecar.unlink(missing_ok=True)
    return path


def test_the_inventory_counts_and_sums_before_anything_is_read_or_written(tmp_path):
    inv = inventory(legacy(tmp_path / "finance.db"))
    assert inv.tables == {"budgets": 1, "transactions": 4} and inv.transactions == 4 and (inv.expense_minor, inv.income_minor) == (41260, 300000)
    assert len(inv.sha256) == 64 and inv.size > 0


def test_the_import_reconciles_row_for_row_and_the_original_is_byte_for_byte_unchanged(tmp_path):
    source = legacy(tmp_path / "finance.db")
    before_bytes, before_mtime = source.read_bytes(), source.stat().st_mtime_ns
    sink = InMemoryRecords("finance")
    result = migrate(source, sink)
    assert result.ok and result.problems == () and (result.migrated, result.skipped) == (5, 0) and result.tables == (("transactions", 4), ("budgets", 1))
    assert source.read_bytes() == before_bytes and source.stat().st_mtime_ns == before_mtime  # the original was never opened for writing
    assert not list(tmp_path.glob("*-wal")) and not list(tmp_path.glob("*-shm"))
    rent = sink.records["legacy-tx-1"]
    assert (
        rent.fields["amount"] == "412.30"
        and rent.fields["kind"] == "expense"
        and rent.fields["note"] == "October"
        and Decimal(rent.fields["amount"]) * 100 == 41230
    )


def test_a_dry_run_writes_nothing_and_reports_what_would_happen(tmp_path):
    plan = dry_run(legacy(tmp_path / "finance.db"))
    assert len(plan.records) == 5 and plan.skipped == [] and (plan.expense_minor, plan.income_minor) == (41260, 300000)
    assert plan.tables == {"budgets": migration.Totals(1, (500,))} and plan.skipped_rows == {"budgets": []}


def test_a_row_that_cannot_be_carried_over_exactly_stops_the_import_before_anything_is_written(tmp_path):
    source = legacy(tmp_path / "finance.db", [*ROWS, (5, "2026-10-18", 500, "transfer", "x", "")])  # a kind Atlas does not carry
    sink = InMemoryRecords("finance")
    plan = dry_run(source)
    assert plan.skipped == [(5, "unmappable")] and len(plan.records) == 5  # four transactions and the budget
    with pytest.raises(MigrationError) as e:
        migrate(source, sink)
    assert e.value.code == "unmappable_rows" and sink.records == {}  # and the report carries the row's id, never its content


def test_reconciliation_catches_a_changed_a_missing_and_an_extra_record(tmp_path):
    source = legacy(tmp_path / "finance.db")
    inv, plan = inventory(source), dry_run(source)
    sink = InMemoryRecords("finance")
    migrate(source, sink)
    assert reconcile(inv, plan, sink).ok
    sink.records["legacy-tx-1"] = Record(
        "legacy-tx-1",
        "finance",
        "2026-10-15",
        "Transaction 2026-10-15 rent",
        {"amount": "412.31", "currency": "EUR", "kind": "expense", "category": "rent", "note": "October"},
    )
    assert reconcile(inv, plan, sink).problems == ("sum_mismatch", "content_mismatch")
    sink.remove("legacy-tx-2")
    assert "count_mismatch" in reconcile(inv, plan, sink).problems


def test_an_encrypted_legacy_copy_needs_its_key_and_a_wrong_key_is_a_code(tmp_path):
    source = legacy(tmp_path / "finance.db", key="ab" * 32)
    assert inventory(source, "ab" * 32).transactions == 4
    with pytest.raises(MigrationError) as e:
        inventory(source, "cd" * 32)
    assert e.value.code == "wrong_key"
    with pytest.raises(MigrationError) as e2:
        inventory(tmp_path / "missing.db")
    assert e2.value.code == "missing_source"
    (tmp_path / "junk.db").write_bytes(b"not a database at all" * 50)
    with pytest.raises(MigrationError) as e3:
        inventory(tmp_path / "junk.db")
    assert e3.value.code == "not_a_database"


def test_retiring_the_original_is_never_done_here_and_the_module_has_no_way_to_delete():
    with pytest.raises(MigrationError) as e:
        retire_original(Path("/nonexistent"), approval="yes please")
    assert e.value.code == "retirement_is_a_separate_approved_action"
    source = Path(migration.__file__).read_text()
    code = re.sub(r'""".*?"""', "", source, flags=re.S)
    assert not re.search(
        r"\.unlink\(|os\.remove|shutil\.rmtree|\.rename\(|os\.replace|shutil\.move|\.write_bytes\(|\.write_text\(", code
    )  # it can copy and read; it cannot change or remove an original


def test_a_migrated_finance_database_is_durable_and_listed_newest_first(tmp_path):
    from conftest import KEY

    from atlas_core.recordstore import RecordStore, StoredRecords

    source = legacy(tmp_path / "finance.db")
    store = RecordStore(tmp_path / "finance-records.db", KEY + "f", frozenset({"finance"}))
    result = migrate(source, StoredRecords(store, "finance"))
    assert result.ok and len(store.in_domain("finance")) == 5  # four transactions and the budget
    store.close()
    again = RecordStore(tmp_path / "finance-records.db", KEY + "f", frozenset({"finance"}))  # a restart: the records are still there, byte for byte
    try:
        sink = StoredRecords(again, "finance")
        assert sink.records["legacy-tx-1"].fields["amount"] == "412.30"
        assert migrate(source, sink).ok and len(again.in_domain("finance")) == 5  # running the import again changes nothing
        page = sink.list_page(None, 2)
        assert [i.message_id for i in page.items] == ["legacy-tx-3", "legacy-tx-2"] and page.next_cursor == "2"  # newest first, paged
        assert sink.read("legacy-tx-1")["body"].count("amount: 412.30") == 1 and sink.read("missing") is None
    finally:
        again.close()


def test_a_failure_part_way_through_leaves_no_partial_import_and_touches_nothing_that_was_there(tmp_path):
    """ATLAS-MIG-039: whatever fails after some records were written, those records are taken back; records that existed before are untouched."""
    from atlas_core.records import Record

    source = legacy(tmp_path / "finance.db")
    before = Record("mine-1", "finance", "2026-09-01", "pre-existing", {"amount": "1.00", "currency": "EUR", "kind": "expense"})
    for failing_write in (2, 3, 4):

        class Flaky(InMemoryRecords):
            writes = 0

            def put(self, record, failing_write=failing_write):
                if record.record_id.startswith("legacy-"):
                    Flaky.writes += 1
                    if Flaky.writes == failing_write:
                        raise OSError("disk full")
                super().put(record)

        sink = Flaky("finance", [before])
        with pytest.raises(MigrationError) as failed:
            migrate(source, sink)
        assert failed.value.code == "import_rolled_back" and set(sink.records) == {"mine-1"} and sink.records["mine-1"] == before

    class Interrupted(InMemoryRecords):
        def put(self, record):
            if record.record_id == "legacy-tx-3":
                raise KeyboardInterrupt
            super().put(record)

    sink = Interrupted("finance", [before])
    with pytest.raises(KeyboardInterrupt):
        migrate(source, sink)
    assert set(sink.records) == {"mine-1"}  # even an interrupt rolls back
    clean = InMemoryRecords("finance", [before])
    assert migrate(source, clean).ok and len(clean.records) == 6  # and a retry afterwards succeeds


def test_a_durable_store_import_that_fails_is_rolled_back_in_the_store(tmp_path):
    from conftest import KEY

    from atlas_core.recordstore import RecordStore, StoredRecords

    source = legacy(tmp_path / "finance.db")
    store = RecordStore(tmp_path / "finance-records.db", KEY + "f", frozenset({"finance"}))
    sink = StoredRecords(store, "finance")
    real_put, calls = sink.put, []

    def failing_put(record):
        calls.append(record.record_id)
        if len(calls) == 3:
            raise OSError("disk full")
        real_put(record)

    sink.put = failing_put
    with pytest.raises(MigrationError):
        migrate(source, sink)
    assert store.in_domain("finance") == []  # nothing visible is left (the history keeps what was written and taken back)
    sink.put = real_put
    assert migrate(source, sink).ok and len(store.in_domain("finance")) == 5
    store.close()


FULL_SCHEMA = (
    "CREATE TABLE payslips (sha256 TEXT PRIMARY KEY, name TEXT NOT NULL, period TEXT NOT NULL, gross_minor INTEGER NOT NULL, net_minor INTEGER NOT NULL,"
    " tax_minor INTEGER, pension_minor INTEGER, holiday_minor INTEGER);"
    "CREATE TABLE goals (id INTEGER PRIMARY KEY, name TEXT NOT NULL, target_minor INTEGER NOT NULL, by_date TEXT, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);"
    "CREATE TABLE statement_files (sha256 TEXT PRIMARY KEY, name TEXT NOT NULL, found INTEGER NOT NULL, added INTEGER NOT NULL, at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,"
    " account TEXT NOT NULL DEFAULT '', period_start TEXT, period_end TEXT, opening_minor INTEGER, closing_minor INTEGER, currency TEXT NOT NULL DEFAULT '');"
    "CREATE TABLE finance_docs (sha256 TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, total_minor INTEGER);"
    "CREATE TABLE rates (day TEXT NOT NULL, currency TEXT NOT NULL, per_eur TEXT NOT NULL, PRIMARY KEY (day, currency));"
)
SLIP_A, SLIP_B, STMT = "a" * 64, "b" * 64, "c" * 64


def full_legacy(path: Path, payslip_period: str = "2026-10", net_minor: object = 250001) -> Path:
    """A SYNTHETIC legacy database with every table the legacy Finance app keeps money in."""
    legacy(path)
    conn = sqlite3.connect(str(path))
    conn.executescript(FULL_SCHEMA)
    conn.execute("INSERT INTO budgets VALUES ('rent', 41230)")
    conn.execute("INSERT INTO payslips VALUES (?, 'slip-oct.pdf', ?, 330001, ?, 70000, 9999, 1)", (SLIP_A, payslip_period, net_minor))
    conn.execute("INSERT INTO payslips VALUES (?, 'slip-sep.pdf', '2026-09', 330000, 250000, NULL, NULL, NULL)", (SLIP_B,))
    conn.execute("INSERT INTO goals VALUES (1, 'New bicycle', 120099, '2027-06-30', '2026-01-02 10:00:00')")
    conn.execute("INSERT INTO goals VALUES (2, 'Rainy day', 500000, NULL, '2026-02-03 10:00:00')")
    conn.execute(
        "INSERT INTO statement_files (sha256, name, found, added, account, period_start, period_end, opening_minor, closing_minor)"
        " VALUES (?, 's.pdf', 4, 4, 'NL00SYNTH', '2026-10-01', '2026-10-31', 100000, 358740)",
        (STMT,),
    )
    conn.execute("INSERT INTO statement_files (sha256, name, found, added) VALUES ('d', 'not-a-statement.pdf', 0, 0)")  # a file that was not a statement
    conn.execute("INSERT INTO finance_docs VALUES ('e', 'invoice.pdf', 'invoice', 1999)")
    conn.execute("INSERT INTO rates VALUES ('2026-10-01', 'USD', '1.0850')")
    conn.commit()
    conn.close()
    return path


def test_budgets_payslips_goals_and_statements_are_carried_over_exactly_and_reconciled_by_two_routes(tmp_path):
    source = full_legacy(tmp_path / "finance.db")
    before_bytes = source.read_bytes()
    inv = inventory(source)
    assert inv.mapped == {  # route one: SQLite's own count and integer SUM over the original rows
        "budgets": migration.Totals(2, (41730,)),
        "payslips": migration.Totals(2, (500001, 660001, 70000, 9999, 1)),
        "goals": migration.Totals(2, (620099,)),
        "statement_files": migration.Totals(1, (100000, 358740)),  # the file that was not a statement is not one of them
    }
    plan = dry_run(source)
    assert plan.tables == inv.mapped and all(v == [] for v in plan.skipped_rows.values())  # route two: the mapped records add up to the same, exactly
    sink = InMemoryRecords("finance")
    result = migrate(source, sink)
    assert result.ok and result.migrated == 11
    assert result.tables == (("transactions", 4), ("budgets", 2), ("payslips", 2), ("goals", 2), ("statement_files", 1))
    assert source.read_bytes() == before_bytes and not list(tmp_path.glob("*-wal"))  # the original is byte for byte unchanged
    slip = sink.records[f"legacy-payslip-{SLIP_A}"]
    assert (slip.date, dict(slip.fields)) == (
        "2026-10-01",
        {
            "amount": "2500.01",
            "currency": "EUR",
            "kind": "payslip",
            "period": "2026-10",
            "gross": "3300.01",
            "tax": "700.00",
            "pension": "99.99",
            "holiday": "0.01",
        },
    )
    assert set(sink.records[f"legacy-payslip-{SLIP_B}"].fields) == {
        "amount",
        "currency",
        "kind",
        "period",
        "gross",
    }  # an absent figure stays absent, never 0.00
    goal = sink.records["legacy-goal-1"]
    assert (goal.date, goal.fields["amount"], goal.fields["by_date"], goal.fields["note"]) == ("2027-06-30", "1200.99", "2027-06-30", "New bicycle")
    assert sink.records["legacy-goal-2"].date == "2026-02-03" and "by_date" not in sink.records["legacy-goal-2"].fields
    statement = sink.records[f"legacy-stmt-{STMT}"]
    assert dict(statement.fields) == {
        "amount": "3587.40",
        "opening": "1000.00",
        "currency": "EUR",
        "kind": "statement",
        "period_start": "2026-10-01",
        "period_end": "2026-10-31",
    }
    budgets = sorted((r.fields["category"], r.fields["amount"], r.date) for r in sink.records.values() if r.fields["kind"] == "budget")
    assert budgets == [("rent", "412.30", "2026-10-01"), ("tea", "5.00", "2026-10-01")]
    assert not any("NL00SYNTH" in str(r) or "slip-oct" in str(r) for r in sink.records.values())  # the account number and file names are not carried
    assert {"finance_docs", "rates"} <= set(inv.tables) and not any(
        i.startswith(("legacy-doc", "legacy-rate")) for i in sink.records
    )  # inventoried, not migrated


def test_reconciliation_catches_a_changed_a_missing_or_an_extra_budget_payslip_goal_or_statement(tmp_path):
    source = full_legacy(tmp_path / "finance.db")
    inv, plan = inventory(source), dry_run(source)
    sink = InMemoryRecords("finance")
    assert migrate(source, sink).ok
    slip = sink.records[f"legacy-payslip-{SLIP_A}"]
    sink.put(Record(slip.record_id, "finance", slip.date, slip.title, {**slip.fields, "tax": "700.01"}))  # one cent in one column
    assert reconcile(inv, plan, sink).problems == ("sum_mismatch", "content_mismatch")
    sink.put(slip)
    goal = sink.records["legacy-goal-1"]
    sink.put(Record(goal.record_id, "finance", goal.date, goal.title, {**goal.fields, "note": "Old bicycle"}))  # the same money, different content
    assert reconcile(inv, plan, sink).problems == ("content_mismatch",)
    sink.put(goal)
    statement = sink.records[f"legacy-stmt-{STMT}"]
    sink.remove(statement.record_id)
    assert reconcile(inv, plan, sink).problems == ("count_mismatch", "sum_mismatch", "content_mismatch")
    sink.put(statement)
    assert reconcile(inv, plan, sink).ok
    sink.put(
        Record("legacy-budget-extra", "finance", "2026-10-01", "Monthly budget x", {"amount": "0.00", "currency": "EUR", "kind": "budget", "category": "x"})
    )
    assert reconcile(inv, plan, sink).problems == ("count_mismatch", "content_mismatch")  # an extra record is caught even when it adds nothing to a sum


def test_a_payslip_or_amount_that_cannot_be_carried_over_exactly_stops_the_whole_import_before_anything_is_written(tmp_path):
    source = full_legacy(tmp_path / "finance.db", payslip_period="October")  # a period that is not a month or a day
    assert dry_run(source).skipped_rows["payslips"] == [1]  # the legacy row number, never the row's content
    sink = InMemoryRecords("finance")
    with pytest.raises(MigrationError) as e:
        migrate(source, sink)
    assert e.value.code == "unmappable_rows" and sink.records == {}
    real = full_legacy(tmp_path / "real.db", net_minor=2500.015)  # a REAL in a minor-unit column: never summed or carried as a float
    with pytest.raises(MigrationError) as e2:
        migrate(real, InMemoryRecords("finance"))
    assert e2.value.code == "not_minor_units"


def test_re_running_the_full_import_into_the_durable_store_changes_nothing(tmp_path):
    from conftest import KEY

    from atlas_core.recordstore import RecordStore, StoredRecords

    source = full_legacy(tmp_path / "finance.db")
    store = RecordStore(tmp_path / "finance-records.db", KEY + "f", frozenset({"finance"}))
    try:
        sink = StoredRecords(store, "finance")
        assert migrate(source, sink).ok
        first = {s.record.record_id: (s.version, s.record) for s in store.in_domain("finance")}
        again = migrate(source, sink)
        assert again.ok and again.migrated == 11
        assert {s.record.record_id: (s.version, s.record) for s in store.in_domain("finance")} == first  # the same records and versions: nothing was rewritten
    finally:
        store.close()
