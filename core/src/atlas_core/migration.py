"""Reading the legacy Finance database into Atlas records, without touching it (Stage 5; UC-L18).

The rules, in the order they are applied:

1. **Inventory first.** Size, SHA-256, table row counts, and the number and exact sum (in minor units) of the transactions, before anything is read or written.
2. **The original is never opened.** The file's bytes are copied to a private scratch folder and every read is from that copy; afterwards the original's hash is compared with the inventory and a
   difference is an error. (Opening a database can change it, for example by switching it to WAL mode; a copy cannot.)
3. **Dry run.** The whole mapping is computed and checked (counts, sums, skipped rows with their codes) before a single record is written.
4. **Reconcile.** After the import the sink is read back: the record count, the expense and income sums and an order-independent hash of every record must equal what the original holds, row for row.
5. **No destructive step exists.** Nothing in this module deletes, moves or rewrites an original, and `retire_original` always refuses: retiring the legacy database is a separate, owner-approved action
   with its own acceptance, and rollback of an import is deleting the new records (the original was never changed).

It maps the legacy `transactions` table (money, dates, categories, notes) and the other legacy Finance tables that have an Atlas meaning (`TABLES`): `budgets` (a monthly budget per category),
`payslips` (net, gross, tax, pension and holiday pay per period), `goals` (a savings target, optionally by a date) and the `statement_files` rows that are statements (a period with an opening and a
closing balance). Each is counted and summed in minor units by two routes (SQLite's own integer SUM over the original rows, and the sum of the mapped records) and read back from the sink the same way,
row for row. The other legacy tables (`finance_docs`, `rates`, `holdings`, rules, audit and model bookkeeping) are inventoried and reported as not migrated. It reads no key from the environment: an
encrypted legacy copy needs its key passed in.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import sqlite3
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Protocol

from kit.db import EncryptionError, connect

from .backup import sha256_file
from .records import Record, RecordError
from .rules import load_rules

MONEY_DOMAIN = next(name for name, schema in load_rules().raw["records"].items() if schema.get("money"))
ID_PREFIX = "legacy-tx-"
_MONTH = re.compile(r"\d{4}-\d{2}\Z")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_CODE = re.compile(r"[A-Z]{3}\Z")


def _minor_text(minor: object) -> str:
    """Integer minor units as the exact two-place text a record carries (never through a float)."""
    if not isinstance(minor, int) or isinstance(minor, bool):
        raise ValueError("not_minor_units")
    return f"{Decimal(minor) / 100:.2f}"


def _day(text: object) -> str:
    day = str(text or "")[:10]
    if not _DAY.match(day):
        raise ValueError("bad_day")
    return day


def _budget(row: sqlite3.Row, as_of: str) -> Record:
    category = str(row["category"])
    if not category.strip():
        raise ValueError("no_category")
    digest = hashlib.sha256(category.encode()).hexdigest()[:16]  # the category is the legacy key; an id holds only [A-Za-z0-9._-]
    fields = {"amount": _minor_text(row["monthly_minor"]), "currency": "EUR", "kind": "budget", "category": category, "period": "monthly"}
    return Record(f"legacy-budget-{digest}", MONEY_DOMAIN, as_of, f"Monthly budget {category}", fields)


def _payslip(row: sqlite3.Row, as_of: str) -> Record:
    del as_of
    period = str(row["period"])
    if not (_MONTH.match(period) or _DAY.match(period)):
        raise ValueError("bad_period")
    fields = {"amount": _minor_text(row["net_minor"]), "currency": "EUR", "kind": "payslip", "period": period, "gross": _minor_text(row["gross_minor"])}
    for column, name in (("tax_minor", "tax"), ("pension_minor", "pension"), ("holiday_minor", "holiday")):
        if row[column] is not None:
            fields[name] = _minor_text(row[column])
    day = period if _DAY.match(period) else f"{period}-01"
    return Record(
        f"legacy-payslip-{row['sha256']}", MONEY_DOMAIN, day, f"Payslip {period}", fields
    )  # the file name is not carried: the period and figures are the record


def _goal(row: sqlite3.Row, as_of: str) -> Record:
    del as_of
    fields = {"amount": _minor_text(row["target_minor"]), "currency": "EUR", "kind": "goal", "note": str(row["name"])}
    if row["by_date"]:
        fields["by_date"] = _day(row["by_date"])
    return Record(f"legacy-goal-{int(row['id'])}", MONEY_DOMAIN, fields.get("by_date") or _day(row["created"]), "Saving goal", fields)


def _statement(row: sqlite3.Row, as_of: str) -> Record:
    del as_of
    start, end = _day(row["period_start"]), _day(row["period_end"])
    if end < start:
        raise ValueError("bad_period")
    currency = str(row["currency"] or "") or "EUR"  # '' is the legacy main currency, as for transactions
    if not _CODE.match(currency):
        raise ValueError("bad_currency")
    fields = {
        "amount": _minor_text(row["closing_minor"]),
        "opening": _minor_text(row["opening_minor"]),
        "currency": currency,
        "kind": "statement",
        "period_start": start,
        "period_end": end,
    }
    return Record(f"legacy-stmt-{row['sha256']}", MONEY_DOMAIN, end, f"Statement {start} to {end}", fields)  # the account number and file name are not carried


@dataclass(frozen=True)
class Table:
    """One legacy table that maps to Atlas records: which rows, how each maps, and which integer minor-unit columns are summed (by SQLite, and again from the mapped records' fields)."""

    name: str
    prefix: str
    key: str  # the legacy column that names a row in a report (never its content)
    where: str
    sums: tuple[tuple[str, str], ...]  # (legacy minor-unit column, record field)
    mapper: Callable[[sqlite3.Row, str], Record]


TABLES = (
    Table("budgets", "legacy-budget-", "rowid", "1", (("monthly_minor", "amount"),), _budget),
    Table(
        "payslips",
        "legacy-payslip-",
        "rowid",
        "1",
        (("net_minor", "amount"), ("gross_minor", "gross"), ("tax_minor", "tax"), ("pension_minor", "pension"), ("holiday_minor", "holiday")),
        _payslip,
    ),
    Table("goals", "legacy-goal-", "id", "1", (("target_minor", "amount"),), _goal),
    Table(  # only the files that are statements: a period with both balances (the other files were not statements)
        "statement_files",
        "legacy-stmt-",
        "rowid",
        "period_start IS NOT NULL AND period_end IS NOT NULL AND opening_minor IS NOT NULL AND closing_minor IS NOT NULL",
        (("opening_minor", "opening"), ("closing_minor", "amount")),
        _statement,
    ),
)


@dataclass(frozen=True)
class Totals:
    """What one legacy table holds that maps to Atlas: the row count and the exact sum of each minor-unit column."""

    rows: int
    sums: tuple[int, ...]


class MigrationError(Exception):
    """A migration step was refused. Carries only a code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Sink(Protocol):
    """Where migrated records go (a record source that accepts writes). `records` is read back to reconcile."""

    @property
    def records(self) -> dict[str, Record]: ...

    def put(self, record: Record) -> None: ...


@dataclass(frozen=True)
class Inventory:
    sha256: str
    size: int
    tables: dict[str, int]
    transactions: int
    expense_minor: int
    income_minor: int
    mapped: dict[str, Totals] = field(default_factory=dict)  # per table in TABLES that exists: counted and summed by SQLite itself


@dataclass
class Plan:
    records: list[Record] = field(default_factory=list)
    skipped: list[tuple[int, str]] = field(default_factory=list)  # (legacy row id, code); never the row's content
    expense_minor: int = 0
    income_minor: int = 0
    tables: dict[str, Totals] = field(default_factory=dict)  # per table in TABLES: counted and summed again from the mapped records
    skipped_rows: dict[str, list[int]] = field(default_factory=dict)  # per table in TABLES: the legacy row keys that cannot be carried over exactly


@dataclass(frozen=True)
class Reconciliation:
    ok: bool
    problems: tuple[str, ...]
    migrated: int  # every record read back, all tables
    skipped: int
    tables: tuple[tuple[str, int], ...] = ()  # per table (transactions first): the records read back from the sink


@contextmanager
def _scratch_copy(source: Path, key: str | None) -> Iterator[sqlite3.Connection]:
    """A connection to a private COPY of the database. The original is only read, as bytes, to make the copy."""
    with tempfile.TemporaryDirectory(prefix="atlmig") as scratch:
        copy = Path(scratch) / "legacy.db"
        shutil.copyfile(source, copy)
        if key:
            try:
                conn = connect(copy, key)
            except EncryptionError:
                raise MigrationError("wrong_key") from None
        else:
            conn = sqlite3.connect(str(copy))
            conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()


def _tables(conn: sqlite3.Connection) -> dict[str, int]:
    try:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {n: int(conn.execute(f'SELECT count(*) FROM "{n}"').fetchone()[0]) for n in names}
    except sqlite3.DatabaseError:
        raise MigrationError("not_a_database") from None


def inventory(source: Path, key: str | None = None) -> Inventory:
    if not source.is_file():
        raise MigrationError("missing_source")
    with _scratch_copy(source, key) as conn:
        tables = _tables(conn)
        count, expense, income = 0, 0, 0
        if "transactions" in tables:
            for row in conn.execute("SELECT kind, amount_minor FROM transactions"):
                count += 1
                if row["kind"] == "expense":
                    expense += int(row["amount_minor"])
                elif row["kind"] == "income":
                    income += int(row["amount_minor"])
        mapped = {t.name: _sql_totals(conn, t) for t in TABLES if t.name in tables}
    return Inventory(sha256_file(source), source.stat().st_size, tables, count, expense, income, mapped)


def _sql_totals(conn: sqlite3.Connection, table: Table) -> Totals:
    """The first route: SQLite's own count and integer SUM over the original rows (never TOTAL, which is a float)."""
    columns = ", ".join(f'SUM("{c}")' for c, _ in table.sums)
    try:
        row = conn.execute(f'SELECT count(*), {columns} FROM "{table.name}" WHERE {table.where}').fetchone()  # the names are constants
    except sqlite3.DatabaseError:
        raise MigrationError("unreadable_table") from None
    if any(v is not None and not isinstance(v, int) for v in row[1:]):
        raise MigrationError("not_minor_units")  # a REAL or text amount in a minor-unit column: never summed as a float
    return Totals(int(row[0]), tuple(int(v or 0) for v in row[1:]))


def _field_minor(record: Record, name: str) -> int:
    value = record.fields.get(name)
    return 0 if value is None else int(Decimal(value) * 100)


def _record_totals(records: list[Record], table: Table) -> Totals:
    """The second route: the count and the sums added up from the records' exact two-place fields."""
    return Totals(len(records), tuple(sum(_field_minor(r, f) for r in records) for _, f in table.sums))


def _as_of(conn: sqlite3.Connection) -> str:
    """The date a standing legacy value (a monthly budget) is recorded with: the first day of the month of the latest legacy transaction, so a re-run gives the same record."""
    latest = str(conn.execute("SELECT max(day) FROM transactions").fetchone()[0] or "")[:10]
    return f"{latest[:7]}-01" if _DAY.match(latest) else "1970-01-01"


def _record(row: sqlite3.Row) -> Record:
    minor = int(row["amount_minor"])
    note = str(row["note"] or "")
    fields = {"amount": f"{Decimal(minor) / 100:.2f}", "currency": "EUR", "kind": str(row["kind"]), "category": str(row["category"] or "other")}
    if note.strip():
        fields["note"] = note
    return Record(f"{ID_PREFIX}{int(row['id'])}", MONEY_DOMAIN, str(row["day"]), f"Transaction {row['day']} {fields['category']}", fields)


def dry_run(source: Path, key: str | None = None) -> Plan:
    """The whole mapping, computed and checked, with nothing written anywhere."""
    plan = Plan()
    with _scratch_copy(source, key) as conn:
        if "transactions" not in _tables(conn):
            raise MigrationError("no_transactions_table")
        for row in conn.execute("SELECT id, day, amount_minor, kind, category, note FROM transactions ORDER BY id"):
            try:
                record = _record(row)
            except (RecordError, ValueError, TypeError):
                plan.skipped.append((int(row["id"]), "unmappable"))
                continue
            plan.records.append(record)
            if record.fields["kind"] == "expense":
                plan.expense_minor += int(row["amount_minor"])
            else:
                plan.income_minor += int(row["amount_minor"])
        present, as_of = _tables(conn), _as_of(conn)
        for table in TABLES:
            if table.name not in present:
                continue
            mapped: list[Record] = []
            plan.skipped_rows[table.name] = []
            query = f'SELECT {table.key} AS legacy_key, * FROM "{table.name}" WHERE {table.where} ORDER BY {table.key}'  # the names are constants
            for row in conn.execute(query):
                try:
                    mapped.append(table.mapper(row, as_of))
                except (RecordError, ValueError, TypeError, IndexError, KeyError):
                    plan.skipped_rows[table.name].append(int(row["legacy_key"]))
            plan.records.extend(mapped)
            plan.tables[table.name] = _record_totals(mapped, table)
    return plan


def _digest(records: list[Record]) -> str:
    """Order-independent hash of records (id, date, title and every field)."""
    lines = sorted(f"{r.record_id}|{r.date}|{r.title}|" + "|".join(f"{k}={v}" for k, v in sorted(r.fields.items())) for r in records)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def reconcile(before: Inventory, plan: Plan, sink: Sink) -> Reconciliation:
    """Read the sink back and compare it with the original's inventory and with the plan, row for row."""
    problems: list[str] = []
    imported = [r for r in sink.records.values() if r.record_id.startswith(ID_PREFIX)]
    if len(imported) + len(plan.skipped) != before.transactions or plan.skipped:
        problems.append("count_mismatch")
    expense = sum(int(Decimal(r.fields["amount"]) * 100) for r in imported if r.fields["kind"] == "expense")
    income = sum(int(Decimal(r.fields["amount"]) * 100) for r in imported if r.fields["kind"] == "income")
    if expense != before.expense_minor or income != before.income_minor:
        problems.append("sum_mismatch")
    if _digest(imported) != _digest([r for r in plan.records if r.record_id.startswith(ID_PREFIX)]):
        problems.append("content_mismatch")
    counts = [("transactions", len(imported))]
    for table in TABLES:
        if table.name not in before.mapped:
            continue
        back = [r for r in sink.records.values() if r.record_id.startswith(table.prefix)]
        planned = [r for r in plan.records if r.record_id.startswith(table.prefix)]
        source, mapped, read = before.mapped[table.name], plan.tables.get(table.name), _record_totals(back, table)
        if plan.skipped_rows.get(table.name) or mapped is None or not source.rows == mapped.rows == read.rows:
            problems.append("count_mismatch")
        if mapped is None or not source.sums == mapped.sums == read.sums:
            problems.append("sum_mismatch")
        if _digest(back) != _digest(planned):
            problems.append("content_mismatch")
        counts.append((table.name, len(back)))
    unique = tuple(dict.fromkeys(problems))  # each kind of problem once, in the order first found
    return Reconciliation(not unique, unique, sum(n for _, n in counts), len(plan.skipped), tuple(counts))


def migrate(source: Path, sink: Sink, key: str | None = None) -> Reconciliation:
    """Inventory, dry run, write, reconcile. The original must be byte-for-byte unchanged afterwards; the first mismatch raises and leaves the sink for the caller to roll back by deleting what it holds."""
    before = inventory(source, key)
    plan = dry_run(source, key)
    if plan.skipped or any(plan.skipped_rows.values()):
        raise MigrationError("unmappable_rows")  # nothing is written when any row cannot be carried over exactly: the owner decides what to do with them first
    existing = set(sink.records)  # what was there before: a rollback never touches it
    written: list[str] = []
    try:
        for record in plan.records:
            sink.put(record)
            written.append(record.record_id)
        if sha256_file(source) != before.sha256:
            raise MigrationError("original_changed")
        outcome = reconcile(before, plan, sink)
    except BaseException as error:
        _roll_back(sink, [i for i in written if i not in existing])  # no partial import is left behind, whatever went wrong or whenever it was interrupted
        if isinstance(error, MigrationError | KeyboardInterrupt | SystemExit):
            raise
        raise MigrationError("import_rolled_back") from error
    if not outcome.ok:
        _roll_back(sink, [i for i in written if i not in existing])
    return outcome


def _roll_back(sink: Sink, ids: list[str]) -> None:
    remove = getattr(sink, "remove", None)
    for record_id in reversed(ids):
        if remove is not None:
            remove(record_id)


def retire_original(source: Path, *, approval: object = None) -> None:
    """Retiring the legacy database is a separate, owner-approved, separately accepted action. This function never does it."""
    del source, approval
    raise MigrationError("retirement_is_a_separate_approved_action")
