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


def test_finance_preview_distinguishes_rejected_rows_from_source_only_rows(tmp_path):
    source = legacy(tmp_path / "finance.db", [*ROWS, (5, "2026-10-18", 500, "transfer", "x", "private row")])
    with sqlite3.connect(source) as db:
        db.executescript("CREATE TABLE history(note TEXT); INSERT INTO history VALUES('private history');")
    before = source.read_bytes()
    assert migration.preview_legacy_finance(source) == {
        "mapped_rows": 5,
        "unmappable_rows": 1,
        "source_only_rows": 1,
        "database_sha256": migration.sha256_file(source),
        "mapping_reconciled": False,
        "migration_performed": False,
    }
    assert source.read_bytes() == before and list(tmp_path.iterdir()) == [source]


def test_review_and_commit_refuse_mixed_legacy_exports_but_allow_finance_cache(tmp_path):
    source = legacy(tmp_path / "finance.db")
    cache = legacy(tmp_path / "finance_with_cache.db")
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE documents(sha256 TEXT, text TEXT, judged INTEGER)")
    db.close()
    with sqlite3.connect(cache) as db:
        db.execute("CREATE TABLE documents(sha256 TEXT, text TEXT, tags TEXT, kind TEXT, created TEXT)")
    db.close()
    sink = InMemoryRecords("finance")
    with pytest.raises(MigrationError, match="unknown_or_mixed_legacy_schema"):
        migration.preview_legacy_finance(source)
    with pytest.raises(MigrationError, match="unknown_or_mixed_legacy_schema"):
        migrate(source, sink)
    assert sink.records == {}
    assert migration.preview_legacy_finance(cache)["mapping_reconciled"]
    assert migrate(cache, sink).ok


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
    real_row, calls = store._import_owner_row, []

    def failing_row(record, origin):
        calls.append(record.record_id)
        if len(calls) == 3:
            raise OSError("disk full")
        return real_row(record, origin)

    store._import_owner_row = failing_row
    with pytest.raises(MigrationError, match="import_rolled_back"):
        migrate(source, sink)
    assert store.in_domain("finance") == []
    assert store.history("legacy-tx-1") == []  # no partial rows starting or disappearing from the journal
    store._import_owner_row = real_row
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


def test_migration_refuses_to_guess_pending_wal_frames(tmp_path):
    source = legacy(tmp_path / "finance.db")
    conn = sqlite3.connect(source)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("INSERT INTO transactions VALUES (5, '2026-10-24', 25, 'expense', 'tea', '')")
        conn.commit()
        sink = InMemoryRecords("finance")
        with pytest.raises(MigrationError, match="source_has_pending_journal"):
            migrate(source, sink)
        assert sink.records == {}
        assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 5
    finally:
        conn.close()


def test_old_finance_holdings_preserve_dated_amounts_and_binary_units_separately(tmp_path):
    source = legacy(tmp_path / "finance.db")
    with sqlite3.connect(source) as conn:
        conn.execute(
            "CREATE TABLE holdings(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, value_minor INTEGER, units REAL, price_minor INTEGER, currency TEXT, as_of TEXT)"
        )
        conn.execute("INSERT INTO holdings VALUES(1,'Example stock','investment',125001,0.1,4500,'USD','2026-10-21')")
        conn.execute("INSERT INTO holdings VALUES(2,'Example debt','debt',890123,NULL,NULL,'EUR','2026-10-16')")
    before = source.read_bytes()
    sink = InMemoryRecords("finance")
    report = migrate(source, sink)
    assert report.ok and ("holdings", 2) in report.tables
    holding = sink.records["legacy-holding-1"]
    assert holding.date == "2026-10-21"
    assert holding.fields == {
        "amount": "1250.01",
        "currency": "USD",
        "kind": "historical_holding",
        "category": "investment",
        "unit_price": "45.00",
        "archived_units_binary64": (0.1).hex(),
    }
    assert source.read_bytes() == before


def test_migration_plan_refuses_snapshot_with_a_new_hash_even_when_totals_are_equal(tmp_path):
    source = legacy(tmp_path / "finance.db")
    previous = inventory(source)
    with sqlite3.connect(source) as conn:
        conn.execute("UPDATE transactions SET note='Later note' WHERE id=1")
    with pytest.raises(MigrationError, match="original_changed"):
        dry_run(source, expected_hash=previous.sha256)
    assert inventory(source).expense_minor == previous.expense_minor


def test_migrated_holdings_are_private_and_dated_and_never_counted_as_transactions(tmp_path):
    from test_domains import DomainWorld
    from test_first_use_workflow import _api

    source = tmp_path / "legacy-finance.db"
    legacy(source)
    with sqlite3.connect(source) as conn:
        conn.execute(
            "CREATE TABLE holdings(id INTEGER PRIMARY KEY, name TEXT, kind TEXT, value_minor INTEGER, units REAL, price_minor INTEGER, currency TEXT, as_of TEXT)"
        )
        conn.execute("INSERT INTO holdings VALUES(1,'Example portfolio snapshot','investment',250000,0.1,4500,'USD','2026-10-21')")
    sink = InMemoryRecords("finance")
    assert migrate(source, sink).ok
    (tmp_path / "app").mkdir()
    world = DomainWorld(tmp_path / "app")
    world.sources["finance"] = sink
    try:
        core = world.build()
        call = _api(world, core)
        assert "historical_holdings" not in call("GET", "/v1/finance/summary")
        world.enable(core, "finance")
        summary = call("GET", "/v1/finance/summary")
        assert summary["transaction_count"] == 4
        assert summary["latest"]["total"] == "412.60"
        (holding,) = summary["historical_holdings"]
        assert (holding["amount"], holding["currency"], holding["date"]) == ("2500.00", "USD", "2026-10-21")
        assert "archived_units_binary64" not in holding and "units" not in holding
    finally:
        world.close()


def test_interrupted_process_leaves_no_committed_finance_migration(tmp_path):
    import subprocess
    import sys

    from conftest import KEY

    from atlas_core.recordstore import RecordStore, StoredRecords

    source = legacy(tmp_path / "finance.db")
    original = source.read_bytes()
    target = tmp_path / "finance-records.db"
    code = """
import os
import sys
from pathlib import Path
from atlas_core.migration import migrate
from atlas_core.recordstore import RecordStore, StoredRecords

source, db = map(Path, sys.argv[1:3])
store = RecordStore(db, sys.argv[3], frozenset({"finance"}))
real = store._import_owner_row

def die(record, origin):
    real(record, origin)
    os._exit(23)

store._import_owner_row = die
migrate(source, StoredRecords(store, "finance"))
"""
    child = subprocess.run([sys.executable, "-c", code, str(source), str(target), KEY + "f"], check=False, capture_output=True, timeout=20)
    assert child.returncode == 23, child.stderr
    store = RecordStore(target, KEY + "f", frozenset({"finance"}))
    try:
        assert store.in_domain("finance") == [] and store.history("legacy-tx-1") == []
        assert source.read_bytes() == original
        assert migrate(source, StoredRecords(store, "finance")).migrated == 5
    finally:
        store.close()


def test_a_previous_migration_rollback_can_be_recovered_but_not_an_owner_deletion(tmp_path):
    from conftest import KEY

    from atlas_core.recordstore import RecordStore, StoredRecords

    source = legacy(tmp_path / "finance.db")
    store = RecordStore(tmp_path / "finance-records.db", KEY + "f", frozenset({"finance"}))
    sink = StoredRecords(store, "finance")
    try:
        first = dry_run(source).records[0]
        sink.put(first)
        sink.remove(first.record_id)
        assert not sink.records
        assert migrate(source, sink).ok and sink.records[first.record_id] == first
        version = store.get(first.record_id).version
        store.delete(first.record_id, version)
        with pytest.raises(MigrationError, match="import_rolled_back"):
            migrate(source, sink)
        assert first.record_id not in sink.records
    finally:
        store.close()


def _upgrade_currency_fixture(path: Path) -> Path:
    source = legacy(path)
    with sqlite3.connect(source) as conn:
        conn.executescript(
            "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);"
            "INSERT INTO settings VALUES ('currency', 'INR');"
            "ALTER TABLE transactions ADD COLUMN currency TEXT NOT NULL DEFAULT '';"
            "ALTER TABLE transactions ADD COLUMN transfer_id INTEGER;"
            "UPDATE transactions SET currency='EUR' WHERE id=1;"
            "UPDATE transactions SET currency='USD' WHERE id=2;"
            "UPDATE transactions SET currency='USD', transfer_id=4 WHERE id=3;"
            "UPDATE transactions SET currency='EUR', transfer_id=3 WHERE id=4;"
        )
    return source


def test_legacy_migration_keeps_currency_and_linked_transfers_out_of_cash_flow(tmp_path):
    from atlas_core.finance_calc import transactions

    source = _upgrade_currency_fixture(tmp_path / "finance.db")
    original = source.read_bytes()
    inv = inventory(source)
    assert inv.main_currency == "INR"
    assert inv.currency_totals == {("expense", "EUR"): 41230, ("expense", "USD"): 30, ("income", "EUR"): 300000}
    assert (inv.expense_minor, inv.income_minor) == (0, 0)  # base-currency subtotal only
    sink = InMemoryRecords("finance")
    assert migrate(source, sink).ok
    assert {t.record_id: t.currency for t in transactions(sink.records.values())} == {"legacy-tx-1": "EUR", "legacy-tx-2": "USD"}
    transfer = sink.records["legacy-tx-3"]
    assert transfer.fields["amount"] == "0.20"
    assert transfer.fields["legacy_direction"] == "expense" and transfer.fields["legacy_transfer_peer"] == "legacy-tx-4"
    assert next(row for row in sink.records.values() if row.fields["kind"] == "budget").fields["currency"] == "INR"
    assert source.read_bytes() == original
    # A same-value but differently denominated readback must never reconcile.
    row = sink.records["legacy-tx-1"]
    sink.records[row.record_id] = Record(row.record_id, row.domain, row.date, row.title, {**row.fields, "currency": "USD"})
    assert reconcile(inv, dry_run(source), sink).problems == ("sum_mismatch", "content_mismatch")


def test_a_dangling_legacy_transfer_is_neither_income_nor_spending_and_stops_import(tmp_path):
    source = _upgrade_currency_fixture(tmp_path / "finance.db")
    with sqlite3.connect(source) as conn:
        conn.execute("UPDATE transactions SET transfer_id=99 WHERE id=4")
    sink = InMemoryRecords("finance")
    with pytest.raises(MigrationError, match="unmappable_rows"):
        migrate(source, sink)
    assert dry_run(source).skipped == [(3, "unconfirmed_transfer"), (4, "unconfirmed_transfer")]
    assert not sink.records


def test_invalid_legacy_date_or_base_currency_refuses_before_writing(tmp_path):
    source = _upgrade_currency_fixture(tmp_path / "finance.db")
    with sqlite3.connect(source) as conn:
        conn.execute("UPDATE transactions SET day='2026-02-31' WHERE id=1")
    sink = InMemoryRecords("finance")
    with pytest.raises(MigrationError, match="unmappable_rows"):
        migrate(source, sink)
    with sqlite3.connect(source) as conn:
        conn.execute("UPDATE settings SET value='not set' WHERE key='currency'")
    with pytest.raises(MigrationError, match="bad_base_currency"):
        migrate(source, sink)
    assert not sink.records


def test_linked_refunds_cannot_exceed_the_original_purchase_in_total(tmp_path):
    source = legacy(
        tmp_path / "finance.db",
        [
            (1, "2026-10-12", 2000, "expense", "shopping", ""),
            (2, "2026-10-15", 1200, "income", "refund", ""),
            (3, "2026-10-16", 900, "income", "refund", ""),
        ],
    )
    with sqlite3.connect(source) as conn:
        conn.execute("ALTER TABLE transactions ADD COLUMN refund_of INTEGER")
        conn.execute("UPDATE transactions SET refund_of=1 WHERE id in (2,3)")
    sink = InMemoryRecords("finance")
    with pytest.raises(MigrationError, match="unmappable_rows"):
        migrate(source, sink)
    assert dry_run(source).skipped == [(3, "unconfirmed_refund")] and not sink.records


@pytest.mark.parametrize(
    ("expected_kind", "schema", "expected_tables"),
    [
        ("library", "CREATE TABLE documents(sha256 TEXT, text TEXT); INSERT INTO documents VALUES('private hash', 'private content')", {"documents": 1}),
        ("images", "CREATE TABLE items(path TEXT, size INTEGER); INSERT INTO items VALUES('/private-photo.jpg', 10)", {"items": 1}),
        (
            "aperture",
            "CREATE TABLE items(path TEXT, size INTEGER); CREATE TABLE photo_text(text TEXT); INSERT INTO photo_text VALUES('private OCR')",
            {"items": 0, "photo_text": 1},
        ),
    ],
)
def test_offline_migration_coverage_names_legacy_scope_without_disclosing_content(tmp_path, expected_kind, schema, expected_tables):
    import io
    import json

    from atlas_core.maintenance import run

    source = tmp_path / "offline.db"
    with sqlite3.connect(source) as db:
        db.executescript(schema + "; CREATE TABLE secret_name(payload TEXT); INSERT INTO secret_name VALUES('private value');")
    original, mtime = source.read_bytes(), source.stat().st_mtime_ns
    out = io.StringIO()

    def forbid(*_args):
        pytest.fail("the read-only inventory must not open Keychain or the live record sink")

    code = run(["inspect-legacy-migration", str(source)], stdin=io.StringIO("\n"), out=out, read_key=forbid, write_keys=forbid, open_sink=forbid)
    report = json.loads(out.getvalue())
    assert code == 0 and report["legacy_kind"] == expected_kind
    assert report["known_tables"] == expected_tables and report["other_table_count"] == 1
    assert report["tables_with_partial_or_full_mapping"] == [] and report["migration_performed"] is False
    assert "private" not in out.getvalue() and "secret_name" not in out.getvalue()
    assert source.read_bytes() == original and source.stat().st_mtime_ns == mtime


def test_library_inventory_discloses_the_checklist_mapping_but_not_other_tables(tmp_path):
    source = tmp_path / "legacy.db"
    with sqlite3.connect(source) as db:
        db.executescript(
            "CREATE TABLE documents(sha256 TEXT, text TEXT);"
            "CREATE TABLE trip_items(id INTEGER PRIMARY KEY, trip TEXT, section TEXT, text TEXT, done INTEGER, pos INTEGER);"
            "INSERT INTO trip_items(trip,section,text,done,pos) VALUES('private','Documents','Private item',0,1)"
        )
    coverage = migration.legacy_coverage(source)
    assert coverage["known_tables"] == {"documents": 0, "trip_items": 1}
    assert coverage["tables_with_partial_or_full_mapping"] == ["trip_items"]
    assert coverage["migration_performed"] is False and "Private item" not in repr(coverage)


def test_offline_coverage_does_not_confuse_encrypted_finance_rows_with_completed_migration(tmp_path):
    source = legacy(tmp_path / "finance.db", key="ab" * 32)
    found = migration.legacy_coverage(source, "ab" * 32)
    assert found["legacy_kind"] == "finance" and found["migration_performed"] is False
    assert found["known_tables"] == {"budgets": 1, "transactions": 4}
    assert found["tables_with_partial_or_full_mapping"] == ["budgets", "transactions"]
    with pytest.raises(MigrationError, match="wrong_key"):
        migration.legacy_coverage(source, "cd" * 32)


def test_offline_coverage_refuses_mixed_schema_journals_and_changed_source(tmp_path, monkeypatch):
    mixed = legacy(tmp_path / "mixed.db")
    with sqlite3.connect(mixed) as db:
        db.execute("CREATE TABLE documents(sha256 TEXT, text TEXT)")
    with pytest.raises(MigrationError, match="unknown_or_mixed_legacy_schema"):
        migration.legacy_coverage(mixed)

    source = legacy(tmp_path / "finance.db")
    journal = source.with_name("finance.db-wal")
    journal.write_bytes(b"synthetic pending journal")
    with pytest.raises(MigrationError, match="source_has_pending_journal"):
        migration.legacy_coverage(source)
    journal.unlink()

    classify = migration._legacy_origin

    def change_original(columns):
        with sqlite3.connect(source) as db:
            db.execute("INSERT INTO budgets VALUES('synthetic added category', 22)")
        return classify(columns)

    monkeypatch.setattr(migration, "_legacy_origin", change_original)
    with pytest.raises(MigrationError, match="original_changed"):
        migration.legacy_coverage(source)


def test_early_statement_schema_without_balances_does_not_block_transaction_import(tmp_path):
    source = legacy(tmp_path / "early-finance.db")
    with sqlite3.connect(source) as conn:
        conn.execute("CREATE TABLE statement_files (sha256 TEXT, name TEXT, found INTEGER, added INTEGER)")
        conn.execute("INSERT INTO statement_files VALUES ('unstructured', 'Do not expose', 0, 0)")
    before = source.read_bytes()
    sink = InMemoryRecords("finance")
    status = migrate(source, sink)
    assert status.ok and status.unmigrated_statement_file_rows == 1
    assert status.migrated == 5 and not any(k.startswith("legacy-stmt-") for k in sink.records)
    assert source.read_bytes() == before


def test_library_original_verification_is_exact_collection_scoped_and_leaves_everything_unchanged(tmp_path):
    import hashlib
    import io

    from atlas_core.maintenance import run

    source = tmp_path / "synthetic-legacy.sqlite"
    original = tmp_path / "renamed-original.txt"
    original.write_bytes(b"synthetic author text")
    digest = hashlib.sha256(original.read_bytes()).hexdigest()
    collection = "Travel 2026"
    scoped = hashlib.sha256((collection + digest).encode()).hexdigest()
    db = connect(source, "da" * 32)
    try:
        db.execute("CREATE TABLE documents (sha256 TEXT, text TEXT, area TEXT, name TEXT, source TEXT, facts TEXT)")
        db.execute(
            "INSERT INTO documents VALUES (?,?,?,?,?,?)",
            (scoped, "Never show archived text", collection, "Old private name", "/old-path", "Never trust this fact"),
        )
        db.commit()
    finally:
        db.close()
    before = source.read_bytes(), source.stat().st_mtime_ns, original.read_bytes(), original.stat().st_mtime_ns

    def forbid(*args):
        raise AssertionError("Inspection must not read or write host keys or open a destination")

    def check(file, *scope, key="da" * 32):
        output = io.StringIO()
        state = run(
            ["check-legacy-original", str(source), str(file), *scope],
            stdin=io.StringIO(key + "\n"),
            out=output,
            read_key=forbid,
            write_keys=forbid,
            open_sink=forbid,
        )
        return state, output.getvalue()

    assert check(original, collection) == (0, "check-legacy-original: matched original bytes in selected collection; nothing imported\n")
    for scope in ((), ("travel 2026",), ("Other",)):
        assert check(original, *scope) == (1, "check-legacy-original: no exact match; nothing imported\n")
    assert check(original, collection, key="ea" * 32)[1].endswith("wrong_key\n")
    different = tmp_path / "actual-old-name.txt"
    different.write_bytes(b"one changed byte")
    assert check(different, collection)[1].endswith("no exact match; nothing imported\n")
    link = tmp_path / "not-explicitly-selected"
    link.symlink_to(original)
    assert check(link, collection)[1].endswith("missing_original_document\n")
    assert before == (source.read_bytes(), source.stat().st_mtime_ns, original.read_bytes(), original.stat().st_mtime_ns)


def test_media_original_match_uses_item_checksum_not_stale_cache_or_path(tmp_path):
    import hashlib
    import io

    from atlas_core.maintenance import run

    source = tmp_path / "synthetic-aperture.sqlite"
    original = tmp_path / "renamed.jpg"
    original.write_bytes(b"synthetic-image-content")
    stamp = original.stat().st_size
    digest = hashlib.sha256(original.read_bytes()).hexdigest()
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, path TEXT, size INTEGER, sha256 TEXT)")
        db.execute("CREATE TABLE photo_vision (item_id INTEGER, text TEXT)")
        db.execute("CREATE TABLE file_metadata (item_id INTEGER, sha256 TEXT, data TEXT)")
        db.execute("INSERT INTO items VALUES (1, '/private/old-name.jpg', ?, NULL)", (stamp,))
        db.execute("INSERT INTO file_metadata VALUES (1, ?, 'synthetic stale GPS')", (digest,))
        db.execute("INSERT INTO photo_vision VALUES (1, 'synthetic stale face label')")

    def forbid(*args):
        raise AssertionError("This read must never open the live installation or its keys")

    def check(file, *scope):
        output = io.StringIO()
        state = run(
            ["check-legacy-original", str(source), str(file), *scope], stdin=io.StringIO("\n"), out=output, read_key=forbid, write_keys=forbid, open_sink=forbid
        )
        return state, output.getvalue()

    assert check(original) == (1, "check-legacy-original: old media checksum unavailable; nothing imported\n")
    with sqlite3.connect(source) as db:
        db.execute("UPDATE items SET sha256=?, size=? WHERE id=1", (digest, stamp + 1))
    assert check(original) == (1, "check-legacy-original: no exact match; nothing imported\n")
    with sqlite3.connect(source) as db:
        db.execute("UPDATE items SET size=? WHERE id=1", (stamp,))
    state = source.read_bytes(), source.stat().st_mtime_ns, original.read_bytes(), original.stat().st_mtime_ns
    assert check(original) == (0, "check-legacy-original: matched original bytes in the old media catalogue; nothing imported\n")
    assert check(original, "Wrong scope")[1].endswith("unsupported_legacy_original_scope\n")
    assert state == (source.read_bytes(), source.stat().st_mtime_ns, original.read_bytes(), original.stat().st_mtime_ns)


def test_old_media_schema_without_fingerprints_reports_unavailable(tmp_path):
    source, original = tmp_path / "before-checksums.db", tmp_path / "media.bin"
    original.write_bytes(b"synthetic")
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE items(path TEXT, size INTEGER)")
    assert migration.verify_legacy_original(source, original) == "legacy_media_hash_unavailable"


def test_recover_original_copies_verified_content_but_never_overwrites_or_follows_destination(tmp_path, monkeypatch):
    import hashlib
    import io

    from atlas_core.maintenance import run

    source, original = tmp_path / "historical.db", tmp_path / "renamed.txt"
    original.write_bytes(b"synthetic recovered contents")
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE documents(sha256 TEXT, text TEXT, area TEXT)")
        db.execute("INSERT INTO documents VALUES (?,?,?)", (hashlib.sha256(original.read_bytes()).hexdigest(), "not the source bytes", ""))
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    destination = private / "restored.txt"
    inputs = source.read_bytes(), source.stat().st_mtime_ns, original.read_bytes(), original.stat().st_mtime_ns

    def forbid(*args):
        raise AssertionError("This operation never opens the app or changes grants")

    def recover(path, *scope):
        output = io.StringIO()
        state = run(
            ["recover-legacy-original", str(source), str(original), str(path), *scope],
            stdin=io.StringIO("\n"),
            out=output,
            read_key=forbid,
            write_keys=forbid,
            open_sink=forbid,
        )
        return state, output.getvalue()

    assert recover(destination, "other collection") == (1, "recover-legacy-original: refused no_exact_match; nothing copied\n")
    assert not list(private.iterdir())
    assert recover(destination) == (0, "recover-legacy-original: verified copy created; no source access changed\n")
    assert destination.read_bytes() == original.read_bytes() and destination.stat().st_mode & 0o777 == 0o600
    assert recover(destination)[1].endswith("recovery_destination_exists\n")
    dangling = private / "link"
    dangling.symlink_to(tmp_path / "outside")
    assert recover(dangling)[1].endswith("recovery_destination_exists\n") and not (tmp_path / "outside").exists()

    racer = private / "racer"
    verify = migration.verify_legacy_original

    def during_verification(*args):
        result = verify(*args)
        racer.write_bytes(b"another writer")
        return result

    monkeypatch.setattr(migration, "verify_legacy_original", during_verification)
    assert recover(racer)[1].endswith("recovery_destination_exists\n")
    assert racer.read_bytes() == b"another writer"
    assert not any(p.name.startswith(".atlas-recovery-") for p in private.iterdir())
    assert inputs == (source.read_bytes(), source.stat().st_mtime_ns, original.read_bytes(), original.stat().st_mtime_ns)


def test_recovered_original_is_searchable_only_under_current_documents_grant(tmp_path):
    import hashlib

    from test_app import World
    from test_first_use_workflow import _api

    world = World(tmp_path)
    world.docs.chmod(0o700)
    original, source = tmp_path / "offline-original.txt", tmp_path / "old-library.db"
    content = b"Falcon cabinet label. The receipt number is 7746."
    original.write_bytes(content)
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE documents(sha256 TEXT, text TEXT, area TEXT)")
        db.execute("INSERT INTO documents VALUES (?,?,?)", (hashlib.sha256(content).hexdigest(), "Falcon cabinet label. Invented receipt 9988.", ""))
    destination = world.docs / "verified-original.txt"
    assert migration.recover_legacy_original(source, original, destination) == "copied_original"
    core = world.build()
    try:
        call = _api(world, core)
        query = {"query": "Falcon cabinet label", "scope": ["documents"]}
        assert not call("POST", "/v1/library/search", query)["results"]
        world.enable(core, "documents")
        index = core.indexes["documents"]
        index.scan()
        while index.run(20)["pending"]:
            pass
        hits = call("POST", "/v1/library/search", query)["results"]
        assert any("7746" in hit["excerpt"] for hit in hits) and not any("9988" in hit["excerpt"] for hit in hits)
        core.designation.withdraw("documents", "synthetic-withdraw-recovered-original")
        assert not call("POST", "/v1/library/search", query)["results"]
    finally:
        world.close()


def test_bulk_recovery_checks_all_before_publishing_one_private_archive(tmp_path):
    import hashlib
    import io
    import json
    from zipfile import ZipFile

    from atlas_core.maintenance import run

    source = tmp_path / "old.db"
    first, second = tmp_path / "document.txt", tmp_path / "second"
    second.mkdir()
    second = second / "document.txt"
    both = (b"first original", b"second original")
    for path, data in zip((first, second), both, strict=True):
        path.write_bytes(data)
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    destination = private / "recovered.zip"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE documents(sha256 TEXT, text TEXT, area TEXT)")
        db.executemany("INSERT INTO documents VALUES (?,?,?)", [(hashlib.sha256(data).hexdigest(), "not the actual contents", "") for data in both])

    def forbid(*args):
        raise AssertionError("This operation never opens the app or grants access")

    def invoke(command, *args):
        output = io.StringIO()
        state = run([command, str(source), *map(str, args)], stdin=io.StringIO("\n"), out=output, read_key=forbid, write_keys=forbid, open_sink=forbid)
        return state, output.getvalue()

    def recover(digest, *paths):
        return invoke("recover-legacy-batch", destination, "", digest, *paths)

    other = tmp_path / "unmatched.txt"
    other.write_bytes(b"not in catalogue")
    before = source.read_bytes(), source.stat().st_mtime_ns
    code, report = invoke("check-legacy-batch", "", first, other, tmp_path / "missing.txt")
    assert code == 1
    assert json.loads(report) == {
        "selected_count": 3,
        "matched_count": 1,
        "ready": False,
        "recovery_performed": False,
        "items": [
            {"position": 1, "status": "matched_original"},
            {"position": 2, "status": "no_exact_match"},
            {"position": 3, "status": "missing_original_document"},
        ],
    }
    assert not list(private.iterdir()) and (source.read_bytes(), source.stat().st_mtime_ns) == before
    code, report = invoke("check-legacy-batch", "", first, second)
    assert code == 0 and json.loads(report)["ready"] is True and not list(private.iterdir())
    review = json.loads(report)["review_sha256"]
    assert recover(review, first, other) == (1, "recover-legacy-batch: refused no_exact_match\n")
    assert not list(private.iterdir())
    before = source.read_bytes(), source.stat().st_mtime_ns
    status, summary = recover(review, first, second)
    assert status == 0 and summary == "recover-legacy-batch: verified archive created with 2 originals; no source access changed\n"
    assert destination.stat().st_mode & 0o777 == 0o600
    with ZipFile(destination) as archive:
        assert archive.namelist() == ["001-document.txt", "002-document.txt"]
        assert tuple(archive.read(name) for name in archive.namelist()) == both
    original_archive = destination.read_bytes()
    assert recover(review, first, second)[1].endswith("recovery_destination_exists\n")
    assert destination.read_bytes() == original_archive
    assert (source.read_bytes(), source.stat().st_mtime_ns) == before
    assert (first.read_bytes(), second.read_bytes()) == both


def test_bulk_recovery_never_publishes_if_catalogue_changes_after_readback(tmp_path, monkeypatch):
    import hashlib

    old, original = tmp_path / "old.db", tmp_path / "first.txt"
    original.write_bytes(b"selected original")
    with sqlite3.connect(old) as db:
        db.execute("CREATE TABLE documents(sha256 TEXT, text TEXT, area TEXT)")
        db.execute("INSERT INTO documents VALUES (?,?,?)", (hashlib.sha256(original.read_bytes()).hexdigest(), "", ""))
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    destination = private / "batch.zip"
    verify = migration._verify_recovery_batch

    def change_catalogue(path, expected):
        verify(path, expected)
        with sqlite3.connect(old) as db:
            db.execute("DELETE FROM documents")

    review = migration.check_legacy_batch(old, (original,))["review_sha256"]
    monkeypatch.setattr(migration, "_verify_recovery_batch", change_catalogue)
    with pytest.raises(MigrationError, match="original_changed"):
        migration.recover_legacy_batch(old, (original,), destination, reviewed_digest=review)
    assert not list(private.iterdir()) and original.read_bytes() == b"selected original"


def test_released_aperture_catalogue_recovers_only_exact_selected_originals(tmp_path):
    import hashlib
    from zipfile import ZipFile

    source = tmp_path / "aperture.sqlite"
    fixture = Path(__file__).parents[2] / "images/tests/fixtures/release-aperture-5d3ddb5.sql"
    first, second = tmp_path / "first.jpg", tmp_path / "second.jpg"
    first.write_bytes(b"synthetic-photo-one")
    second.write_bytes(b"synthetic-photo-two")
    sizes = [len(path.read_bytes()) for path in (first, second)]
    hashes = [hashlib.sha256(path.read_bytes()).hexdigest() for path in (first, second)]
    with sqlite3.connect(source) as db:
        db.executescript(fixture.read_text(encoding="utf-8"))
        db.executemany("UPDATE items SET size=?, sha256=? WHERE id=?", zip(sizes, hashes, (1, 2), strict=True))
    before = source.read_bytes()
    assert migration.legacy_coverage(source)["legacy_kind"] == "aperture"
    assert migration.verify_legacy_original(source, first) == "matched_media_original"
    review = migration.check_legacy_batch(source, (first, second))
    assert review["matched_count"] == 2
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    assert migration.recover_legacy_original(source, first, private / "first.jpg") == "copied_original"
    archive = private / "both.zip"
    assert migration.recover_legacy_batch(source, (first, second), archive, reviewed_digest=review["review_sha256"]) == 2
    with ZipFile(archive) as result:
        assert result.namelist() == ["001-first.jpg", "002-second.jpg"]
        assert result.read("002-second.jpg") == second.read_bytes()
    assert source.read_bytes() == before and (private / "first.jpg").read_bytes() == first.read_bytes()
    with pytest.raises(MigrationError, match="unsupported_legacy_original_scope"):
        migration.verify_legacy_original(source, first, area="not a media filter")


def test_recovery_dry_run_does_not_confirm_a_selected_file_that_changes(tmp_path, monkeypatch):
    import hashlib

    old, original = tmp_path / "old.db", tmp_path / "first.txt"
    original.write_bytes(b"selected original")
    with sqlite3.connect(old) as db:
        db.execute("CREATE TABLE documents(sha256 TEXT, text TEXT, area TEXT)")
        db.execute("INSERT INTO documents VALUES (?,?,?)", (hashlib.sha256(original.read_bytes()).hexdigest(), "", ""))
    match = migration._match_original

    def change_file(*args):
        result = match(*args)
        original.write_bytes(b"replacement bytes")
        return result

    monkeypatch.setattr(migration, "_match_original", change_file)
    report = migration.check_legacy_batch(old, (original,))
    assert not report["ready"] and report["matched_count"] == 0
    assert report["items"] == [{"position": 1, "status": "original_document_changed"}]


@pytest.mark.parametrize(
    ("relative_fixture", "kind"),
    [
        ("finance/tests/fixtures/release-5f7fa48.sql", "finance"),
        ("library/tests/fixtures/release-573d04f.sql", "library"),
        ("images/tests/fixtures/release-aperture-5d3ddb5.sql", "aperture"),
    ],
)
def test_settings_inventory_helper_handles_actual_released_catalogue_layouts(tmp_path, relative_fixture, kind):
    import io
    import json

    from atlas_core.maintenance import run

    fixture = Path(__file__).resolve().parents[2] / relative_fixture
    source = tmp_path / "old-export.db"
    with sqlite3.connect(source) as db:
        db.executescript(fixture.read_text())
        db.execute("CREATE TABLE sqliteXprivate(text TEXT)")
    original = source.read_bytes(), source.stat().st_mtime_ns

    def forbid(*_args):
        pytest.fail("the Settings inventory must not open Keychain or the live record sink")

    out = io.StringIO()
    assert run(["inspect-legacy-migration", str(source)], stdin=io.StringIO("\n"), out=out, read_key=forbid, write_keys=forbid, open_sink=forbid) == 0
    report = json.loads(out.getvalue())
    assert report["legacy_kind"] == kind and report["migration_performed"] is False
    assert report["known_tables"] and report["other_table_count"] >= 1
    assert set(report["tables_with_partial_or_full_mapping"]) <= set(report["known_tables"])
    assert "sqliteXprivate" not in out.getvalue() and str(source) not in out.getvalue()
    assert original == (source.read_bytes(), source.stat().st_mtime_ns)


@pytest.mark.parametrize("collection", ["", "Finance 2026"])
def test_recovers_exact_legacy_pdf_with_stray_leading_bytes(tmp_path, collection):
    import hashlib
    from zipfile import ZipFile

    old, selected = tmp_path / "old.db", tmp_path / "renamed.bin"
    content = b"\xef\xbb\xbf\n%PDF-1.6\noriginal bytes\n%%EOF"
    selected.write_bytes(content)
    raw = hashlib.sha256(content).hexdigest()
    repaired = hashlib.sha256((raw + "pdf-after-stray-bytes").encode()).hexdigest()
    digest = hashlib.sha256((collection + repaired).encode()).hexdigest() if collection else repaired
    with sqlite3.connect(old) as db:
        db.execute("CREATE TABLE documents(sha256 TEXT, text TEXT, area TEXT, kind TEXT)")
        db.execute("INSERT INTO documents VALUES (?, 'discarded parsed text', ?, 'pdf')", (digest, collection))

    parent = tmp_path / "private"
    parent.mkdir(mode=0o700)
    assert migration.verify_legacy_original(old, selected, collection) == "matched_original"
    assert migration.verify_legacy_original(old, selected, "other collection") == "no_exact_match"
    review = migration.check_legacy_batch(old, (selected,), collection)
    assert review["ready"] is True
    assert not list(parent.iterdir())

    output = parent / "restored.bin"
    assert migration.recover_legacy_original(old, selected, output, collection) == "copied_original"
    assert output.read_bytes() == content
    archive = parent / "bundle.zip"
    assert migration.recover_legacy_batch(old, (selected,), archive, collection, reviewed_digest=review["review_sha256"]) == 1
    with ZipFile(archive) as check:
        assert check.read("001-renamed.bin") == content
    with sqlite3.connect(old) as db:
        db.execute("UPDATE documents SET kind='text'")
    assert migration.verify_legacy_original(old, selected, collection) == "no_exact_match"
    with sqlite3.connect(old) as db:
        db.execute("UPDATE documents SET kind='pdf'")
    selected.write_bytes(content[1:])
    assert migration.verify_legacy_original(old, selected, collection) == "no_exact_match"


@pytest.mark.parametrize("change", ["different-known-content", "catalogue", "order", "filename"])
def test_bulk_recovery_refuses_a_different_plan_even_when_all_selected_bytes_are_known(tmp_path, change):
    import hashlib

    old = tmp_path / "old.db"
    first, second = tmp_path / "first.txt", tmp_path / "second.txt"
    first.write_bytes(b"first known contents")
    second.write_bytes(b"second known contents")
    with sqlite3.connect(old) as db:
        db.execute("CREATE TABLE documents(sha256 TEXT, text TEXT, area TEXT)")
        db.executemany("INSERT INTO documents VALUES (?,'','')", [(hashlib.sha256(path.read_bytes()).hexdigest(),) for path in (first, second)])
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    destination = private / "batch.zip"
    picked = (first, second)
    initial = migration.check_legacy_batch(old, picked)
    assert initial["ready"] and len(initial["review_sha256"]) == 64
    if change == "different-known-content":
        first.write_bytes(second.read_bytes())
    elif change == "catalogue":
        with sqlite3.connect(old) as db:
            db.execute("UPDATE documents SET text='different catalogue'")
    elif change == "order":
        picked = (second, first)
    else:
        renamed = first.rename(tmp_path / "renamed.txt")
        picked = (renamed, second)
    current = migration.check_legacy_batch(old, picked)
    assert current["ready"] and current["review_sha256"] != initial["review_sha256"]
    with pytest.raises(MigrationError, match="reviewed_recovery_changed"):
        migration.recover_legacy_batch(old, picked, destination, reviewed_digest=initial["review_sha256"])
    assert not list(private.iterdir())
    assert migration.recover_legacy_batch(old, picked, destination, reviewed_digest=current["review_sha256"]) == 2


@pytest.mark.parametrize("invalid", ["2026-02-01junk", "2026-02-01T22:00:00+05:30", "2026-02-01 89:99:00"])
def test_legacy_transaction_civil_day_is_never_silently_extracted_from_unproved_tail(tmp_path, invalid):
    source = legacy(tmp_path / "finance.db", [(1, invalid, 250, "expense", "shopping", "synthetic")])
    before = source.read_bytes()
    sink = InMemoryRecords("finance")
    with pytest.raises(MigrationError, match="unmappable_rows"):
        migrate(source, sink)
    assert source.read_bytes() == before and not sink.records


def test_a_valid_legacy_sqlite_creation_timestamp_preserves_the_original_civil_day(tmp_path):
    source = full_legacy(tmp_path / "finance.db")
    with sqlite3.connect(source) as conn:
        conn.execute("UPDATE goals SET created='2026-02-03 23:59:30.456' WHERE id=2")
    before = source.read_bytes()
    sink = InMemoryRecords("finance")
    assert migrate(source, sink).ok
    assert sink.records["legacy-goal-2"].date == "2026-02-03"
    assert source.read_bytes() == before


def _folder_recovery_fixture(tmp_path):
    import hashlib

    old, private = tmp_path / "legacy.sqlite", tmp_path / "private"
    private.mkdir(mode=0o700)
    originals = (tmp_path / "first.txt", tmp_path / "second.txt")
    with sqlite3.connect(old) as db:
        db.execute("CREATE TABLE documents(sha256 TEXT, text TEXT, area TEXT)")
        for index, file in enumerate(originals):
            file.write_bytes(f"Exact synthetic original {index}".encode())
            db.execute("INSERT INTO documents VALUES (?,?,?)", (hashlib.sha256(file.read_bytes()).hexdigest(), "stale cached text", ""))
    receipt = migration.check_legacy_batch(old, originals)
    return old, private, originals, receipt["review_sha256"]


def test_recover_folder_publishes_all_exact_verified_originals_once_without_live_access(tmp_path):
    import io

    from atlas_core.maintenance import run

    old, private, originals, review = _folder_recovery_fixture(tmp_path)
    output = io.StringIO()
    before = old.read_bytes()
    target = private / "documents"

    def forbid(*_):
        pytest.fail("Recovery must not touch the live app or Keychain")

    command = ["recover-legacy-folder", str(old), str(target), "", review, *map(str, originals)]
    assert run(command, stdin=io.StringIO("\n"), out=output, read_key=forbid, write_keys=forbid, open_sink=forbid) == 0
    assert output.getvalue() == "recover-legacy-folder: verified folder created with 2 originals; no source access changed\n"
    assert list(private.iterdir()) == [target] and target.stat().st_mode & 0o777 == 0o700
    for name, original in zip(sorted(target.iterdir()), originals, strict=True):
        assert name.read_bytes() == original.read_bytes() and name.stat().st_mode & 0o777 == 0o600
    assert old.read_bytes() == before
    with pytest.raises(MigrationError, match="recovery_destination_exists"):
        migration.recover_legacy_folder(old, originals, target, reviewed_digest=review)


def test_recover_folder_refuses_before_publish_on_payload_change_and_preserves_unrelated_folder(tmp_path, monkeypatch):
    old, private, originals, review = _folder_recovery_fixture(tmp_path)
    target = private / "documents"
    originals[1].write_text("replaced after preview", encoding="utf-8")
    with pytest.raises(MigrationError, match="no_exact_match"):
        migration.recover_legacy_folder(old, originals, target, reviewed_digest=review)
    assert not list(private.iterdir())

    originals[1].write_bytes(b"Exact synthetic original 1")
    publish = migration.publish_directory_at

    def concurrent_target(parent, staging, final):
        target.mkdir(mode=0o700)
        (target / "unrelated.txt").write_text("keep this")
        publish(parent, staging, final)

    monkeypatch.setattr(migration, "publish_directory_at", concurrent_target)
    with pytest.raises(MigrationError, match="recovery_destination_exists"):
        migration.recover_legacy_folder(old, originals, target, reviewed_digest=review)
    assert list(private.iterdir()) == [target]
    assert [file.name for file in target.iterdir()] == ["unrelated.txt"]


def test_recover_folder_never_writes_to_a_replacement_parent_after_staging(tmp_path, monkeypatch):
    old, private, originals, review = _folder_recovery_fixture(tmp_path)
    target = private / "documents"
    retained = private.with_name("retained")
    verify = migration._verify_recovery_folder

    def swap(folder, expected, owners):
        verify(folder, expected, owners)
        private.rename(retained)
        private.mkdir(mode=0o700)
        (private / "sentinel.txt").write_text("unchanged")

    monkeypatch.setattr(migration, "_verify_recovery_folder", swap)
    with pytest.raises(MigrationError, match="recovery_destination_changed"):
        migration.recover_legacy_folder(old, originals, target, reviewed_digest=review)
    assert [file.name for file in private.iterdir()] == ["sentinel.txt"]
    assert not list(retained.iterdir())


def _archived_statement_with_members(tmp_path, change=None):
    account = "NL00PRIVATE00001234"
    filename = "private-bank-statement.pdf"
    other_account = "NL00OTHER00005678"
    source = legacy(
        tmp_path / "linked-archive.db",
        rows=[
            (1, "2026-10-01", 10000, "income", "salary", ""),
            (2, "2026-10-03", 5000, "expense", "groceries", ""),
            (3, "2026-10-04", 1000, "income", "refunds", ""),
            (4, "2026-10-05", 2000, "expense", "transfer", ""),
            (5, "2026-10-05", 2000, "income", "transfer", ""),
            (6, "2026-10-06", 99000, "income", "salary", ""),
        ],
    )
    sid = "a" * 64
    with sqlite3.connect(source) as db:
        db.executescript(
            "ALTER TABLE transactions ADD COLUMN source TEXT;"
            "ALTER TABLE transactions ADD COLUMN account TEXT;"
            "ALTER TABLE transactions ADD COLUMN currency TEXT DEFAULT 'EUR';"
            "ALTER TABLE transactions ADD COLUMN transfer_id INTEGER;"
            "ALTER TABLE transactions ADD COLUMN refund_of INTEGER;"
            "CREATE TABLE statement_files (sha256 TEXT PRIMARY KEY, name TEXT, found INTEGER, added INTEGER, status TEXT, issues TEXT,"
            "account TEXT, period_start TEXT, period_end TEXT, opening_minor INTEGER, closing_minor INTEGER, currency TEXT);"
        )
        db.execute("UPDATE transactions SET source=?, account=? WHERE id<=4", (filename, account))
        db.execute("UPDATE transactions SET source='separate.pdf', account=? WHERE id>4", (other_account,))
        db.execute("UPDATE transactions SET refund_of=2 WHERE id=3")
        db.execute("UPDATE transactions SET transfer_id=5 WHERE id=4")
        db.execute("UPDATE transactions SET transfer_id=4 WHERE id=5")
        db.execute(
            "INSERT INTO statement_files VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                sid,
                filename,
                4,
                4,
                "verified",
                "",
                account,
                "2026-10-01",
                "2026-10-31",
                30000,
                34000,
                "EUR",
            ),
        )
        if change is not None:
            db.execute(change)
    return source, "legacy-stmt-" + sid, account, filename


def test_legacy_reconciliation_uses_only_exact_archived_account_rows_including_refund_and_transfer(tmp_path):
    from atlas_core.finance_calc import transactions
    from atlas_core.records import render
    from atlas_core.service import _statement_view

    source, statement_id, account, filename = _archived_statement_with_members(tmp_path)
    before = source.read_bytes()
    sink = InMemoryRecords("finance")
    assert migrate(source, sink).ok
    records = list(sink.records.values())
    [statement] = _statement_view(records, transactions(records))[0]
    assert statement["statement_id"] == statement_id and statement["state"] == "matched"
    assert (statement["computed_closing"], statement["difference"]) == ("340.00", "0.00")
    assert statement["transaction_ids"] == [f"legacy-tx-{i}" for i in range(1, 5)]
    assert account not in repr(records) and filename not in repr(records)
    assert all("legacy_statement" not in render(row) for row in records)
    assert source.read_bytes() == before


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE statement_files SET added=3",
        "UPDATE statement_files SET issues='needs review'",
        "UPDATE transactions SET account='NL00OTHER00005678' WHERE id=2",
        "UPDATE transactions SET currency='USD' WHERE id=1",
        "INSERT INTO statement_files SELECT printf('%064x',7),name,found,added,status,issues,account,period_start,period_end,opening_minor,closing_minor,currency FROM statement_files",
    ],
)
def test_legacy_statement_withholds_derived_balances_for_ambiguous_or_incomplete_account_proof(tmp_path, change):
    from atlas_core.finance_calc import transactions
    from atlas_core.service import _statement_view

    source, _, _, _ = _archived_statement_with_members(tmp_path, change)
    data = migration.dry_run(source).records
    rows, _ = _statement_view(data, transactions(data))
    assert rows and all(row["state"] == "archive_scope_incomplete" and row["computed_closing"] is None for row in rows)
    assert all("legacy_statement_ref" not in row.fields for row in data)


def test_archive_does_not_reconcile_if_an_imported_member_later_changes(tmp_path):
    from dataclasses import replace

    from atlas_core.finance_calc import transactions
    from atlas_core.service import _statement_view

    source, _, _, _ = _archived_statement_with_members(tmp_path)
    records = migration.dry_run(source).records
    changed = [replace(row, fields=dict(row.fields) | {"amount": "500.00"}) if row.record_id == "legacy-tx-1" else row for row in records]
    [statement] = _statement_view(changed, transactions(changed))[0]
    assert statement["state"] == "archive_scope_incomplete" and statement["computed_closing"] is None


def test_exact_archived_statement_rows_are_visible_only_under_the_signed_finance_grant(tmp_path):
    import json

    from test_domains import DomainWorld
    from test_first_use_workflow import _api

    source, statement_id, account, filename = _archived_statement_with_members(tmp_path)
    sink = InMemoryRecords("finance")
    assert migrate(source, sink).ok
    work = tmp_path / "core-fixture"
    work.mkdir()
    world = DomainWorld(work)
    world.sources["finance"] = sink
    try:
        core = world.build()
        signed = _api(world, core)
        assert not signed("GET", "/v1/finance/summary").get("statements")
        world.enable(core, "finance")
        result = signed("GET", "/v1/finance/summary")
        [line] = result["statements"]
        assert line["statement_id"] == statement_id and line["state"] == "matched"
        assert line["transaction_ids"] == [f"legacy-tx-{i}" for i in range(1, 5)]
        assert account not in json.dumps(result) and filename not in json.dumps(result)
        core.designation.withdraw("finance", "statement-fixture-grant-withdrawn")
        assert not signed("GET", "/v1/finance/summary").get("statements")
    finally:
        world.close()
