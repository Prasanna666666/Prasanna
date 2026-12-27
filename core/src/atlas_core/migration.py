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
closing balance), and dated historical holdings. Each is counted and summed in minor units by two routes (SQLite's own integer SUM over the original rows, and the sum of the mapped records) and read back from the sink the same way,
row for row. Legacy Finance documents, including incomplete ones, are carried as archived observations, never payment records. Other rows, rates, rules, audit and model bookkeeping remain in the original. It reads no key from the environment: an
encrypted legacy copy needs its key passed in.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import stat
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Protocol, runtime_checkable
from zipfile import BadZipFile, ZipFile

from kit.db import EncryptionError, connect

from .backup import sha256_file
from .legacy_statement_links import bind_statement_memberships_counted
from .packing import MAX_PACKING_ITEMS, PackingItem, packing_wire
from .records import Record, RecordError
from .rules import load_rules
from .state_file import private_staging_directory, publish_directory_at

_LEGACY_DOCUMENT_LABEL_MAX = 120
_LEGACY_LIBRARY_COLLECTION_MAX = 160
MONEY_DOMAIN = next(name for name, schema in load_rules().raw["records"].items() if schema.get("money"))
ID_PREFIX = "legacy-tx-"
_MONTH = re.compile(r"\d{4}-\d{2}\Z")
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_CREATED = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?\Z",
)
_CODE = re.compile(r"[A-Z]{3}\Z")


def _minor_text(minor: object) -> str:
    """Integer minor units as the exact two-place text a record carries (never through a float)."""
    if not isinstance(minor, int) or isinstance(minor, bool):
        raise ValueError("not_minor_units")
    return f"{Decimal(minor) / 100:.2f}"


def _day(text: object, *, legacy_created_time: bool = False) -> str:
    if isinstance(text, str):
        if _DAY.fullmatch(text):
            return date.fromisoformat(text).isoformat()
        if legacy_created_time and _CREATED.fullmatch(text):
            # SQLite writes a creation timestamp. Preserve its stated date instead of converting it to the host time zone.
            return datetime.fromisoformat(text).date().isoformat()
    raise ValueError("bad_day")


def _budget(row: sqlite3.Row, as_of: str, main: str) -> Record:
    category = str(row["category"])
    if not category.strip():
        raise ValueError("no_category")
    digest = hashlib.sha256(category.encode()).hexdigest()[:16]  # the category is the legacy key; an id holds only [A-Za-z0-9._-]
    fields = {"amount": _minor_text(row["monthly_minor"]), "currency": main, "kind": "budget", "category": category, "period": "monthly"}
    return Record(f"legacy-budget-{digest}", MONEY_DOMAIN, as_of, f"Monthly budget {category}", fields)


def _payslip(row: sqlite3.Row, as_of: str, main: str) -> Record:
    del as_of
    period = str(row["period"])
    if not (_MONTH.match(period) or _DAY.match(period)):
        raise ValueError("bad_period")
    fields = {"amount": _minor_text(row["net_minor"]), "currency": main, "kind": "payslip", "period": period, "gross": _minor_text(row["gross_minor"])}
    for column, name in (("tax_minor", "tax"), ("pension_minor", "pension"), ("holiday_minor", "holiday")):
        if row[column] is not None:
            fields[name] = _minor_text(row[column])
    day = _day(period if _DAY.match(period) else f"{period}-01")
    return Record(
        f"legacy-payslip-{row['sha256']}", MONEY_DOMAIN, day, f"Payslip {period}", fields
    )  # the file name is not carried: the period and figures are the record


def _goal(row: sqlite3.Row, as_of: str, main: str) -> Record:
    del as_of
    fields = {"amount": _minor_text(row["target_minor"]), "currency": main, "kind": "goal", "note": str(row["name"])}
    if row["by_date"]:
        fields["by_date"] = _day(row["by_date"])
    return Record(f"legacy-goal-{int(row['id'])}", MONEY_DOMAIN, fields.get("by_date") or _day(row["created"], legacy_created_time=True), "Saving goal", fields)


def _statement(row: sqlite3.Row, as_of: str, main: str) -> Record:
    del as_of
    start, end = _day(row["period_start"]), _day(row["period_end"])
    if end < start:
        raise ValueError("bad_period")
    currency = str(row["currency"] or main) if "currency" in frozenset(row.keys()) else main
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


def _holding(row: sqlite3.Row, as_of: str, main: str) -> Record:
    del as_of, main
    day = _day(row["as_of"])
    name, category, currency = str(row["name"]), str(row["kind"]), str(row["currency"])
    if not name.strip() or category not in ("investment", "asset", "debt") or not _CODE.fullmatch(currency):
        raise ValueError("invalid_holding")
    fields = {"amount": _minor_text(row["value_minor"]), "currency": currency, "kind": "historical_holding", "category": category}
    columns = frozenset(row.keys())
    for legacy, field_name in (("price_minor", "unit_price"), ("cost_minor", "historical_cost")):
        if legacy in columns and row[legacy] is not None:
            fields[field_name] = _minor_text(row[legacy])
    if row["units"] is not None:
        quantity = row["units"]
        if type(quantity) not in (int, float) or not math.isfinite(quantity):
            raise ValueError("invalid_holding_units")
        # The legacy quantity was stored as a binary float. Preserve it for audit, not calculations or live quantity claims.
        fields["archived_units_binary64"] = quantity.hex() if type(quantity) is float else f"integer:{quantity}"
    return Record(f"legacy-holding-{int(row['id'])}", MONEY_DOMAIN, day, name, fields)


def _document_title(row: sqlite3.Row, present: frozenset[str]) -> str:
    candidate = str(row["title"] or "").strip() if "title" in present else ""
    title = candidate or "Financial document"
    if len(title) > _LEGACY_DOCUMENT_LABEL_MAX or not title.isprintable():
        raise ValueError("unmappable_document_title")
    return title


def _document_currency(row: sqlite3.Row, present: frozenset[str], main: str, stamp: str, fields: dict[str, str]) -> None:
    currency = row["currency"] if "currency" in present else None
    if currency not in (None, ""):
        if not isinstance(currency, str) or not _CODE.fullmatch(currency):
            raise ValueError("bad_currency")
        fields["currency"] = currency
    elif stamp and "amount" in fields:
        # Keep identical previously allowed rows importable. Incomplete rows have no inferred currency.
        fields["currency"] = main


def _finance_fields(row: sqlite3.Row, present: frozenset[str], main: str, stamp: str) -> dict[str, str]:
    fields = {"kind": "historical_document"}
    if row["total_minor"] is not None:
        fields["amount"] = _minor_text(row["total_minor"])
    _document_currency(row, present, main, stamp, fields)
    if "vat_minor" in present and row["vat_minor"] is not None:
        fields["archived_vat"] = _minor_text(row["vat_minor"])
    if "due_date" in present and row["due_date"]:
        fields["archived_due_date"] = _day(row["due_date"])
    return fields


def _finance_document(row: sqlite3.Row, as_of: str, main: str) -> Record:
    del as_of
    identity = str(row["sha256"])
    if not re.fullmatch(r"[a-f0-9]{64}", identity):
        raise ValueError("invalid_document_digest")
    present = frozenset(row.keys())
    stamp = _day(row["doc_date"]) if row["doc_date"] not in (None, "") else ""
    title = _document_title(row, present)
    fields = _finance_fields(row, present, main, stamp)
    return Record(f"legacy-doc-{identity}", MONEY_DOMAIN, stamp, title, fields)


@dataclass(frozen=True)
class Table:
    """One legacy table that maps to Atlas records: which rows, how each maps, and which integer minor-unit columns are summed (by SQLite, and again from the mapped records' fields)."""

    name: str
    prefix: str
    key: str  # the legacy column that names a row in a report (never its content)
    where: str
    sums: tuple[tuple[str, str], ...]  # (legacy minor-unit column, record field)
    mapper: Callable[[sqlite3.Row, str, str], Record]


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
    Table("holdings", "legacy-holding-", "id", "1", (("value_minor", "amount"), ("price_minor", "unit_price"), ("cost_minor", "historical_cost")), _holding),
    Table(
        "finance_docs",
        "legacy-doc-",
        "rowid",
        "1",
        (("total_minor", "amount"), ("vat_minor", "archived_vat")),
        _finance_document,
    ),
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
    def records(self) -> dict[str, Record]:
        """Return the records held by this sink, keyed by identifier."""

    def put(self, record: Record) -> None:
        """Store one record in the sink."""


@runtime_checkable
class AtomicFinanceSink(Sink, Protocol):
    """A sink that can import legacy finance records in one step, with a check that runs before commit."""

    def import_legacy_finance(self, records: list[Record], validate_before_commit: Callable[[], bool]) -> int:
        """Import finance records together, running the validation check before commit, and return the count."""


@dataclass(frozen=True)
class Inventory:
    """A fingerprint of a legacy source file: its digest, its size and its table row counts."""

    sha256: str
    size: int
    tables: dict[str, int]
    transactions: int
    expense_minor: int
    income_minor: int
    mapped: dict[str, Totals] = field(default_factory=dict)  # per table in TABLES that exists: counted and summed by SQLite itself
    currency_totals: dict[tuple[str, str], int] = field(default_factory=dict)
    main_currency: str = "EUR"


@dataclass
class Plan:
    """The records a migration will import, the rows skipped with their codes and the expense total."""

    records: list[Record] = field(default_factory=list)
    skipped: list[tuple[int, str]] = field(default_factory=list)  # (legacy row id, code); never the row's content
    expense_minor: int = 0
    income_minor: int = 0
    tables: dict[str, Totals] = field(default_factory=dict)  # per table in TABLES: counted and summed again from the mapped records
    skipped_rows: dict[str, list[int]] = field(default_factory=dict)  # per table in TABLES: the legacy row keys that cannot be carried over exactly
    unlinked_statements: int = 0  # archived statements left without a proof of their rows because a limit was passed (reported, never silent)


@dataclass(frozen=True)
class Reconciliation:
    """The result of reading back migrated records, with whether they match and any problems found."""

    ok: bool
    problems: tuple[str, ...]
    migrated: int  # every record read back, all tables
    skipped: int
    tables: tuple[tuple[str, int], ...] = ()  # per table (transactions first): the records read back from the sink
    unmigrated_document_rows: int = 0  # no valid source date/amount: explicitly kept only in the original
    unmigrated_statement_file_rows: int = 0  # missing original period or both balances
    other_unmigrated_rows: int = 0  # source-only ordinary table rows, never exposed by name or content


@dataclass(frozen=True)
class Snapshot:
    """A frozen read-only copy of a legacy database, with its connection, hash and size."""

    conn: sqlite3.Connection
    hash: str
    size: int


def _stable_stat(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _assert_no_pending_journal(source: Path) -> None:
    # Copying only the database would drop committed WAL frames or uncommitted rollback-journal state.
    for suffix in ("-wal", "-journal"):
        try:
            if source.with_name(source.name + suffix).lstat().st_size:
                raise MigrationError("source_has_pending_journal")
        except FileNotFoundError:
            continue


@contextmanager
def _scratch_copy(source: Path, key: str | None) -> Iterator[Snapshot]:
    """Read an isolated, stable copy of an offline export. Never open the original as a database."""
    _assert_no_pending_journal(source)
    with tempfile.TemporaryDirectory(prefix="atlmig") as scratch:
        copy = Path(scratch) / "legacy.db"
        try:
            fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as handle, copy.open("xb") as out:
                info = os.fstat(handle.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise MigrationError("missing_source")
                shutil.copyfileobj(handle, out, 1024 * 1024)
                if _stable_stat(info) != _stable_stat(os.fstat(handle.fileno())) or _stable_stat(info) != _stable_stat(source.lstat()):
                    raise MigrationError("original_changed")
        except OSError:
            raise MigrationError("missing_source") from None
        _assert_no_pending_journal(source)
        digest = sha256_file(copy)
        if key:
            try:
                conn = connect(copy, key)
            except EncryptionError:
                raise MigrationError("wrong_key") from None
        else:
            conn = sqlite3.connect(str(copy))
            conn.row_factory = sqlite3.Row
        try:
            yield Snapshot(conn, digest, info.st_size)
        finally:
            conn.close()


def _tables(conn: sqlite3.Connection) -> dict[str, int]:
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
        definitions = conn.execute("SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*' ORDER BY name")
        names = [name for name, definition in definitions if str(definition).upper().startswith("CREATE TABLE ")]
        identifiers = {name: name.replace('"', '""') for name in names}
        return {name: int(conn.execute(f'SELECT count(*) FROM "{escaped}"').fetchone()[0]) for name, escaped in identifiers.items()}  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
    except sqlite3.DatabaseError:
        raise MigrationError("not_a_database") from None


def _main_currency(conn: sqlite3.Connection, tables: dict[str, int]) -> str:
    if "settings" not in tables:
        return "EUR"
    row = conn.execute("SELECT value FROM settings WHERE key=?", ("currency",)).fetchone()
    main = "EUR" if row is None else row[0]
    if not isinstance(main, str) or not _CODE.fullmatch(main):
        raise MigrationError("bad_base_currency")
    return main


def _tx_columns(conn: sqlite3.Connection) -> set[str]:
    return {row[1] for row in conn.execute("PRAGMA table_info(transactions)")}


def _raw_tx_totals(conn: sqlite3.Connection, main: str) -> dict[tuple[str, str], int]:
    totals: dict[tuple[str, str], int] = {}
    currency = "COALESCE(NULLIF(currency, ''), ?)" if "currency" in _tx_columns(conn) else "?"
    for kind, cur, minor in conn.execute(f"SELECT kind, {currency}, amount_minor FROM transactions", (main,)):  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
        if not isinstance(cur, str) or not _CODE.fullmatch(cur):
            raise MigrationError("bad_currency")
        if type(minor) is not int:
            raise MigrationError("not_minor_units")
        totals[kind, cur] = totals.get((kind, cur), 0) + minor
    return totals


_OPTIONAL_MAPPING_COLUMNS = {
    "finance_docs": {"sha256", "doc_date", "total_minor"},
    "statement_files": {"sha256", "period_start", "period_end", "opening_minor", "closing_minor"},
}


def _mapping_supported(table: Table, tables: dict[str, int], conn: sqlite3.Connection) -> bool:
    if table.name not in tables:
        return False
    required = _OPTIONAL_MAPPING_COLUMNS.get(table.name)
    if required is None:
        return True
    columns = {row[1] for row in conn.execute(f'PRAGMA table_info("{table.name}")')}
    return columns >= required


def inventory(source: Path, key: str | None = None, *, require_finance: bool = False) -> Inventory:
    """Describe a legacy source file by its hash, size and table counts, reading from a scratch copy."""
    if not source.is_file():
        raise MigrationError("missing_source")
    with _scratch_copy(source, key) as frozen:
        conn = frozen.conn
        tables = _tables(conn)
        if require_finance and _legacy_origin(_legacy_columns(conn, tables.keys())) != MONEY_DOMAIN:
            raise MigrationError("not_finance_export")
        main = _main_currency(conn, tables)
        totals = _raw_tx_totals(conn, main) if "transactions" in tables else {}
        expense, income = totals.get(("expense", main), 0), totals.get(("income", main), 0)
        mapped = {t.name: _sql_totals(conn, t) for t in TABLES if _mapping_supported(t, tables, conn)}
    return Inventory(frozen.hash, frozen.size, tables, tables.get("transactions", 0), expense, income, mapped, totals, main)


_LEGACY_POLICY = load_rules().raw["legacy_inventory"]
_LEGACY_TABLES = frozenset(name for name in _LEGACY_POLICY["official_tables"] if re.fullmatch(r"[a-z_]+", name))


def _verify_original_export(path: Path, expected_digest: str) -> None:
    _assert_no_pending_journal(path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise MigrationError("original_changed")
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if digest != expected_digest or _stable_stat(before) != _stable_stat(os.fstat(stream.fileno())):
                raise MigrationError("original_changed")
            if _stable_stat(before) != _stable_stat(path.lstat()):
                raise MigrationError("original_changed")
    except OSError:
        raise MigrationError("original_changed") from None
    _assert_no_pending_journal(path)


def _legacy_origin(columns: dict[str, set[str]]) -> str:
    finance = "amount_minor" in columns.get("transactions", set())
    documents = columns.get(_LEGACY_POLICY["library_table"], set())
    # Released Finance databases also hold a cache named documents. Exclude that
    # specific schema, not genuine Library tables in an ambiguous mixed export.
    finance_cache = finance and {"tags", "kind", "created"} <= documents and not ({"judged", "ready", "case_id"} & documents)
    families = {
        MONEY_DOMAIN: finance,
        "library": {"text", "sha256"} <= documents and not finance_cache,
        "images": {"path", "size"} <= columns.get("items", set()),
    }
    active = [name for name, found in families.items() if found]
    if len(active) != 1:
        raise MigrationError("unknown_or_mixed_legacy_schema")
    if active[0] == "images" and any(name in columns for name in ("photo_vision", "photo_text", "photo_labels")):
        return "aperture"
    return active[0]


def _legacy_columns(db: sqlite3.Connection, names: Iterable[str]) -> dict[str, set[str]]:
    return {name: {column[1] for column in db.execute(f'PRAGMA table_info("{name}")')} for name in set(names) & _LEGACY_TABLES}


def legacy_coverage(source: Path, key: str | None = None) -> dict[str, object]:
    """Inventory standard legacy exports before migration; no fact text, path, key, or action authority in the result."""
    try:
        with _scratch_copy(source, key) as frozen:
            db = frozen.conn
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            definitions = db.execute("SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'").fetchall()
            # Only known ordinary tables are counted. Unknown extensions, virtual tables and history remain unimported.
            checked = {r[0] for r in definitions if r[0] in _LEGACY_TABLES and str(r[1]).upper().startswith("CREATE TABLE ")}
            columns = _legacy_columns(db, checked)
            origin = _legacy_origin(columns)
            available = {name: int(db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]) for name in sorted(checked)}  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
            supported = (
                {"transactions", *(t.name for t in TABLES if _mapping_supported(t, available, db))}
                if origin == MONEY_DOMAIN
                else ({"trip_items"} if origin == "library" else set())
            )
            potentially_mapped = sorted(checked & supported)
        _verify_original_export(source, frozen.hash)
    except sqlite3.DatabaseError:
        raise MigrationError("not_a_database") from None
    return {
        "legacy_kind": origin,
        "database_sha256": frozen.hash,
        "database_bytes": frozen.size,
        "known_tables": available,
        "tables_with_partial_or_full_mapping": potentially_mapped,
        "other_table_count": len(definitions) - len(checked),
        "migration_performed": False,
    }


@dataclass(frozen=True)
class OriginalFingerprint:
    """The digest, size and PDF-preamble flag of an original source file."""

    digest: str
    size: int
    pdf_with_preamble: bool


def _hash_selected_original(path: Path, *, parent: int | None = None) -> OriginalFingerprint:
    """Hash only the selected ordinary file, never following a final symlink or trusting a changed pathname."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise MigrationError("missing_original_document")
            # Reproduce the legacy PDF sniff using the same stable descriptor
            # that supplies the full byte digest; never use the filename or extension.
            leading = stream.read(1024)
            digest = hashlib.sha256(leading)
            while chunk := stream.read(1024 * 1024):
                digest.update(chunk)
            visible = os.stat(path, dir_fd=parent, follow_symlinks=False)
            if _stable_stat(before) != _stable_stat(os.fstat(stream.fileno())) or _stable_stat(before) != _stable_stat(visible):
                raise MigrationError("original_document_changed")
    except OSError:
        raise MigrationError("missing_original_document") from None
    return OriginalFingerprint(digest.hexdigest(), before.st_size, not leading.startswith(b"%PDF") and b"%PDF-" in leading)


def _original_schema(conn: sqlite3.Connection) -> dict[str, set[str]]:
    conn.execute("PRAGMA query_only=ON")
    conn.execute("PRAGMA trusted_schema=OFF")
    table = _LEGACY_POLICY["library_table"]
    definitions = conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='table' AND name IN (?,'transactions','items','photo_vision','photo_text','photo_labels')", (table,)
    )
    return {
        n: {c[1] for c in conn.execute(f'PRAGMA table_info("{n}")')}
        for n, sql in definitions
        if n in _LEGACY_TABLES and str(sql).upper().startswith("CREATE TABLE ")
    }


def _library_fingerprint(digest: str, area: str) -> str:
    return hashlib.sha256((area + digest).encode()).hexdigest() if area else digest


def _match_library_original(conn: sqlite3.Connection, columns: set[str], fingerprint: OriginalFingerprint, area: str) -> str:
    table = _LEGACY_POLICY["library_table"]
    if table not in _LEGACY_TABLES or "area" not in columns:
        raise MigrationError("unsupported_library_schema")
    lookup = f'SELECT 1 FROM "{table}" WHERE sha256 = ? COLLATE BINARY AND area = ? COLLATE BINARY'  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
    if conn.execute(lookup + " LIMIT 1", (_library_fingerprint(fingerprint.digest, area), area)).fetchone():
        return "matched_original"
    if fingerprint.pdf_with_preamble and "kind" in columns:
        # The old scanner used a versioned identity for PDFs repaired before parsing.
        # It still starts with the digest of the *entire* original, including stray bytes.
        repaired = hashlib.sha256((fingerprint.digest + "pdf-after-stray-bytes").encode()).hexdigest()
        if conn.execute(lookup + " AND kind = 'pdf' COLLATE BINARY LIMIT 1", (_library_fingerprint(repaired, area), area)).fetchone():
            return "matched_original"
    return "no_exact_match"


def _match_original(conn: sqlite3.Connection, fingerprint: OriginalFingerprint, area: str) -> str:
    columns = _original_schema(conn)
    kind = _legacy_origin(columns)
    if kind == "library":
        return _match_library_original(conn, columns[_LEGACY_POLICY["library_table"]], fingerprint, area)
    if kind not in {"images", "aperture"} or area:
        raise MigrationError("unsupported_legacy_original_scope")
    return _match_media_original(conn, columns["items"], fingerprint.digest, fingerprint.size)


def _match_media_original(conn: sqlite3.Connection, columns: set[str], digest: str, size: int) -> str:
    if "sha256" not in columns:
        return "legacy_media_hash_unavailable"
    # Aperture uses the same item table as Images. Ignore generated OCR, embeddings,
    # metadata caches, file paths and face labels; none proves the original byte identity.
    row = conn.execute(
        "SELECT 1 FROM items WHERE typeof(size)='integer' AND size=? AND sha256 = ? COLLATE BINARY LIMIT 1",
        (size, digest),
    ).fetchone()
    if row:
        return "matched_media_original"
    candidate = conn.execute(
        "SELECT 1 FROM items WHERE typeof(size)='integer' AND size=? AND (typeof(sha256)<>'text' OR length(sha256)<>64 OR sha256 GLOB '*[^a-f0-9]*') LIMIT 1",
        (size,),
    ).fetchone()
    return "legacy_media_hash_unavailable" if candidate else "no_exact_match"


def verify_legacy_original(source: Path, original: Path, area: str = "", key: str | None = None) -> str:
    """Check selected original bytes against Library or the current Images/Aperture item fingerprint."""
    _validate_library_collection(area)
    fingerprint = _hash_selected_original(original)
    try:
        with _scratch_copy(source, key) as frozen:
            match = _match_original(frozen.conn, fingerprint, area)
        _verify_original_export(source, frozen.hash)
    except sqlite3.DatabaseError:
        raise MigrationError("not_a_database") from None
    if match.startswith("matched_") and _hash_selected_original(original) != fingerprint:
        raise MigrationError("original_document_changed")
    return match


def _validate_library_collection(area: str) -> None:
    if len(area) > _LEGACY_LIBRARY_COLLECTION_MAX or (area and (not area.isprintable() or area != area.strip())):
        raise MigrationError("invalid_library_collection")


def _stage_original_copy(original: Path, staged: Path, *, parent: int | None = None) -> tuple[int, int]:
    fd = os.open(original, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise MigrationError("missing_original_document")
        out = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        with os.fdopen(out, "wb") as target:
            shutil.copyfileobj(stream, target, 1024 * 1024)
            target.flush()
            os.fsync(target.fileno())
            created = os.fstat(target.fileno())
        if _stable_stat(before) != _stable_stat(os.fstat(stream.fileno())) or _stable_stat(before) != _stable_stat(original.lstat()):
            raise MigrationError("original_document_changed")
        if _stable_stat(created) != _stable_stat(os.stat(staged, dir_fd=parent, follow_symlinks=False)):
            raise MigrationError("recovery_destination_changed")
        return created.st_dev, created.st_ino


def _publish_recovery(staged: Path, destination: Path, parent: int) -> None:
    _require_recovery_parent(destination, parent)
    os.link(staged, destination.name, dst_dir_fd=parent, follow_symlinks=False)


def _require_recovery_parent(destination: Path, parent: int) -> None:
    directory, visible = os.fstat(parent), destination.parent.lstat()
    if (directory.st_dev, directory.st_ino) != (visible.st_dev, visible.st_ino) or not stat.S_ISDIR(visible.st_mode):
        raise MigrationError("recovery_destination_changed")
    if visible.st_uid != os.getuid() or visible.st_mode & 0o077:
        raise MigrationError("recovery_destination_not_private")


@contextmanager
def _recovery_destination(destination: Path) -> Iterator[tuple[Path, int]]:
    if not destination.name or destination.name in {".", ".."}:
        raise MigrationError("invalid_recovery_destination")
    try:
        # Resolve ancestors once, without following a final destination-folder symlink.
        final = destination.parent
        target = final.parent.resolve(strict=True) / final.name / destination.name if final.name else final.resolve(strict=True) / destination.name
        fd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            directory = os.fstat(fd)
            if directory.st_uid != os.getuid() or directory.st_mode & 0o077:
                raise MigrationError("recovery_destination_not_private")
            if os.path.lexists(target):
                raise MigrationError("recovery_destination_exists")
            yield target, fd
        finally:
            os.close(fd)
    except FileExistsError:
        raise MigrationError("recovery_destination_exists") from None
    except OSError:
        raise MigrationError("recovery_copy_failed") from None


def recover_legacy_original(source: Path, original: Path, destination: Path, area: str = "", key: str | None = None) -> str:
    """Copy one catalogue-verified original to a new owner-selected private file; never grant Atlas access."""
    with _recovery_destination(destination) as (target, fd), tempfile.TemporaryDirectory(prefix=".atlas-recovery-", dir=target.parent) as scratch:
        staged = Path(scratch) / "original"
        _stage_original_copy(original, staged)
        status = verify_legacy_original(source, staged, area, key)
        if not status.startswith("matched_"):
            return status
        _publish_recovery(staged, target, fd)
        return "copied_original"


_RecoveryAreas = str | tuple[str, ...]


def _recovery_area_at(areas: _RecoveryAreas, index: int) -> str:
    return areas if isinstance(areas, str) else areas[index]


_MAX_RECOVERY_BATCH_ENTRIES = 100
_MAX_RECOVERY_LABEL_BYTES = 200


def _recovery_entry(original: Path, number: int) -> str:
    # Each ZIP entry is a safe leaf, independent of stored legacy paths or extraction conventions.
    name = original.name
    if not name or not name.isprintable() or len(name.encode("utf-8")) > _MAX_RECOVERY_LABEL_BYTES or any(ch in name for ch in "\\:"):
        raise MigrationError("invalid_recovery_filename")
    return f"{number:03d}-{name}"


def _write_recovery_batch(
    db: sqlite3.Connection,
    archive: ZipFile,
    originals: tuple[Path, ...],
    scratch: Path,
    area: _RecoveryAreas,
) -> dict[str, tuple[str, int]]:
    expected: dict[str, tuple[str, int]] = {}
    for number, original in enumerate(originals, 1):
        name = _recovery_entry(original, number)
        with tempfile.TemporaryDirectory(prefix="entry-", dir=scratch) as temporary:
            staged = Path(temporary) / "original"
            _stage_original_copy(original, staged)
            fingerprint = _hash_selected_original(staged)
            outcome = _match_original(db, fingerprint, _recovery_area_at(area, number - 1))
            if not outcome.startswith("matched_"):
                raise MigrationError(outcome)
            archive.write(staged, arcname=name)
            expected[name] = (fingerprint.digest, fingerprint.size)
    return expected


def _verify_recovery_batch(path: Path, expected: dict[str, tuple[str, int]]) -> None:
    try:
        with ZipFile(path) as archive:
            if archive.namelist() != list(expected):
                raise MigrationError("recovery_archive_mismatch")
            for entry, (digest, size) in expected.items():
                with archive.open(entry) as stream:
                    found = hashlib.sha256()
                    while chunk := stream.read(1024 * 1024):
                        found.update(chunk)
                    if archive.getinfo(entry).file_size != size or found.hexdigest() != digest:
                        raise MigrationError("recovery_archive_mismatch")
    except BadZipFile:
        raise MigrationError("recovery_archive_mismatch") from None


def _validate_recovery_selection(originals: tuple[Path, ...], area: _RecoveryAreas) -> None:
    if not originals or len(originals) > _MAX_RECOVERY_BATCH_ENTRIES or len(set(originals)) != len(originals):
        raise MigrationError("invalid_recovery_batch")
    if not isinstance(area, str) and len(area) != len(originals):
        raise MigrationError("invalid_recovery_batch")
    for collection in (area,) if isinstance(area, str) else area:
        _validate_library_collection(collection)
    for number, original in enumerate(originals, 1):
        _recovery_entry(original, number)


def _recovery_review_digest(database: str, area: _RecoveryAreas, members: dict[str, tuple[str, int]]) -> str:
    """Bind the locally reviewed catalogue and exact output membership, without returning paths or separate file hashes."""
    wire = json.dumps(["atlas-recovery-review-v1", database, area, list(members.items())], ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(wire.encode("ascii")).hexdigest()


def _recovery_report(
    frozen: Snapshot,
    area: _RecoveryAreas,
    rows: list[dict[str, object]],
    members: dict[str, tuple[str, int]],
    *,
    exact: bool = True,
) -> dict[str, object]:
    matched = sum(str(row["status"]).startswith("matched_") for row in rows)
    ready = matched == len(rows) and exact
    return {
        "selected_count": len(rows),
        "matched_count": matched,
        "ready": ready,
        "items": rows,
        "recovery_performed": False,
        **({"review_sha256": _recovery_review_digest(frozen.hash, area, members)} if ready else {}),
    }


def _case_original_identity(
    fingerprint: OriginalFingerprint,
    required: Mapping[str, tuple[str, str]],
    collections: tuple[str, ...],
) -> tuple[str, str]:
    candidates: list[tuple[str, str]] = []
    repaired = hashlib.sha256((fingerprint.digest + "pdf-after-stray-bytes").encode()).hexdigest() if fingerprint.pdf_with_preamble else None
    for area in collections:
        identity = _library_fingerprint(fingerprint.digest, area)
        if identity in required and required[identity][0] == area:
            candidates.append((identity, area))
        if repaired is not None:
            identity = _library_fingerprint(repaired, area)
            if required.get(identity) == (area, "pdf"):
                candidates.append((identity, area))
    if not candidates:
        raise MigrationError("not_in_reviewed_case")
    if len(candidates) != 1:
        raise MigrationError("ambiguous_case_original")
    return candidates[0]


def _plan_frozen_case(
    frozen: Snapshot,
    originals: tuple[Path, ...],
    required: Mapping[str, tuple[str, str]],
) -> tuple[dict[str, object], tuple[str, ...]]:
    _validate_recovery_selection(originals, "")
    collections = tuple(sorted({collection for collection, _ in required.values()}))
    for collection in collections:
        _validate_library_collection(collection)
    rows: list[dict[str, object]] = []
    staged_areas: list[str] = []
    seen: set[str] = set()
    members: dict[str, tuple[str, int]] = {}
    for position, original in enumerate(originals, 1):
        chosen_area = ""
        try:
            fingerprint = _hash_selected_original(original)
            identity, chosen_area = _case_original_identity(fingerprint, required, collections)
            if identity in seen:
                raise MigrationError("ambiguous_case_original")
            if _hash_selected_original(original) != fingerprint:
                raise MigrationError("original_document_changed")
        except MigrationError as error:
            status = error.code
        else:
            status = "matched_original"
            seen.add(identity)
            members[_recovery_entry(original, position)] = (fingerprint.digest, fingerprint.size)
        staged_areas.append(chosen_area)
        rows.append({"position": position, "status": status})
    areas = tuple(staged_areas)
    return _recovery_report(frozen, areas, rows, members, exact=seen == required.keys()), areas


def check_legacy_batch(
    source: Path,
    originals: tuple[Path, ...],
    area: str = "",
    key: str | None = None,
) -> dict[str, object]:
    """Dry-run exact recovery on one frozen catalogue, returning selected positions, never filenames."""
    _validate_recovery_selection(originals, area)
    try:
        with _scratch_copy(source, key) as frozen:
            rows, members = _check_recovery_selection(frozen.conn, originals, area)
            report = _recovery_report(frozen, area, rows, members)
        _verify_original_export(source, frozen.hash)
        return report
    except sqlite3.DatabaseError:
        raise MigrationError("not_a_database") from None


def _check_recovery_selection(
    db: sqlite3.Connection,
    originals: tuple[Path, ...],
    area: str,
) -> tuple[list[dict[str, object]], dict[str, tuple[str, int]]]:
    rows: list[dict[str, object]] = []
    matched: list[tuple[int, Path, OriginalFingerprint]] = []
    for index, original in enumerate(originals):
        try:
            fingerprint = _hash_selected_original(original)
        except MigrationError as error:
            status = error.code
        else:
            status = _match_original(db, fingerprint, area)
            if status.startswith("matched_"):
                matched.append((index, original, fingerprint))
        rows.append({"position": index + 1, "status": status})
    members: dict[str, tuple[str, int]] = {}
    for index, original, fingerprint in matched:
        try:
            current = _hash_selected_original(original)
        except MigrationError:
            current = None
        if current != fingerprint:
            rows[index]["status"] = "original_document_changed"
        else:
            members[_recovery_entry(original, index + 1)] = (fingerprint.digest, fingerprint.size)
    return rows, members


_RECOVERY_METADATA_NAME = "atlas-legacy-photo-metadata.json"
_MAX_RECOVERY_METADATA_BYTES = 128_000
_RecoveryManifest = Callable[[sqlite3.Connection, dict[str, tuple[str, int]]], bytes]


def _write_reviewed_archive(
    path: Path,
    frozen: Snapshot,
    originals: tuple[Path, ...],
    area: _RecoveryAreas,
    reviewed_digest: str,
    manifest: _RecoveryManifest | None,
) -> dict[str, tuple[str, int]]:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        with ZipFile(stream, mode="w") as archive:
            expected = _write_recovery_batch(frozen.conn, archive, originals, path.parent, area)
            if _recovery_review_digest(frozen.hash, area, expected) != reviewed_digest:
                raise MigrationError("reviewed_recovery_changed")
            if manifest is not None:
                content = manifest(frozen.conn, expected)
                if not content or len(content) > _MAX_RECOVERY_METADATA_BYTES:
                    raise MigrationError("recovery_archive_mismatch")
                archive.writestr(_RECOVERY_METADATA_NAME, content)
                expected[_RECOVERY_METADATA_NAME] = (hashlib.sha256(content).hexdigest(), len(content))
        stream.flush()
        os.fsync(stream.fileno())
    return expected


def recover_legacy_batch(  # noqa: PLR0913 - separate reviewed membership, authority and optional metadata
    source: Path,
    originals: tuple[Path, ...],
    destination: Path,
    area: _RecoveryAreas = "",
    key: str | None = None,
    *,
    reviewed_digest: str,
    before_publish: Callable[[], None] = lambda: None,
    manifest: _RecoveryManifest | None = None,
) -> int:
    """Verify every selected file on one frozen catalogue, then atomically publish one private archive."""
    if destination.suffix.lower() != ".zip":
        raise MigrationError("invalid_recovery_batch")
    if not re.fullmatch(r"[a-f0-9]{64}", reviewed_digest):
        raise MigrationError("invalid_recovery_review")
    _validate_recovery_selection(originals, area)
    with _recovery_destination(destination) as (target, fd), tempfile.TemporaryDirectory(prefix=".atlas-recovery-", dir=target.parent) as temporary:
        path = Path(temporary) / "recovery.zip"
        try:
            with _scratch_copy(source, key) as frozen:
                expected = _write_reviewed_archive(path, frozen, originals, area, reviewed_digest, manifest)
            _verify_recovery_batch(path, expected)
            _verify_original_export(source, frozen.hash)
            before_publish()
            _publish_recovery(path, target, fd)
            os.fsync(fd)
            return len(originals)
        except sqlite3.DatabaseError:
            raise MigrationError("not_a_database") from None


def _identity_at(parent: int, name: str) -> tuple[int, int]:
    entry = os.stat(name, dir_fd=parent, follow_symlinks=False)
    return entry.st_dev, entry.st_ino


def _copy_recovery_folder(
    frozen: Snapshot,
    originals: tuple[Path, ...],
    area: _RecoveryAreas,
    staged: int,
    own_files: dict[str, tuple[int, int]],
) -> dict[str, tuple[str, int]]:
    members: dict[str, tuple[str, int]] = {}
    for number, original in enumerate(originals, 1):
        name = _recovery_entry(original, number)
        own_files[name] = _stage_original_copy(original, Path(name), parent=staged)
        selected = _hash_selected_original(Path(name), parent=staged)
        outcome = _match_original(frozen.conn, selected, _recovery_area_at(area, number - 1))
        if not outcome.startswith("matched_"):
            raise MigrationError(outcome)
        members[name] = (selected.digest, selected.size)
    return members


def _verify_recovery_folder(folder: int, expected: dict[str, tuple[str, int]], owners: dict[str, tuple[int, int]]) -> None:
    if set(os.listdir(folder)) != set(expected):
        raise MigrationError("recovery_folder_changed")
    for name, fingerprint in expected.items():
        if _identity_at(folder, name) != owners[name]:
            raise MigrationError("recovery_folder_changed")
        actual = _hash_selected_original(Path(name), parent=folder)
        if (actual.digest, actual.size) != fingerprint:
            raise MigrationError("recovery_folder_changed")


def _finish_manifest_folder(
    frozen: Snapshot,
    members: dict[str, tuple[str, int]],
    owners: dict[str, tuple[int, int]],
    folder: int,
    manifest: _RecoveryManifest,
) -> None:
    content = manifest(frozen.conn, members)
    if not content or len(content) > _MAX_RECOVERY_METADATA_BYTES or _RECOVERY_METADATA_NAME in members:
        raise MigrationError("recovery_folder_changed")
    name = _RECOVERY_METADATA_NAME
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
    with os.fdopen(fd, "wb") as stream:
        actual = os.fstat(stream.fileno())
        owners[name] = (actual.st_dev, actual.st_ino)
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    members[name] = (hashlib.sha256(content).hexdigest(), len(content))


def recover_legacy_folder(  # noqa: PLR0913 - bind both selected originals and their optional manifest
    source: Path,
    originals: tuple[Path, ...],
    destination: Path,
    area: _RecoveryAreas = "",
    key: str | None = None,
    *,
    reviewed_digest: str,
    before_publish: Callable[[], None] = lambda: None,
    manifest: _RecoveryManifest | None = None,
) -> int:
    """Recheck a reviewed batch in a private staging directory and publish it once, without changing source access."""
    if not re.fullmatch(r"[a-f0-9]{64}", reviewed_digest):
        raise MigrationError("invalid_recovery_review")
    _validate_recovery_selection(originals, area)
    try:
        with _recovery_destination(destination) as (target, parent), private_staging_directory(parent) as (stage, staged, owners):
            with _scratch_copy(source, key) as frozen:
                members = _copy_recovery_folder(frozen, originals, area, staged, owners)
                if _recovery_review_digest(frozen.hash, area, members) != reviewed_digest:
                    raise MigrationError("reviewed_recovery_changed")
                if manifest is not None:
                    _finish_manifest_folder(frozen, members, owners, staged, manifest)
            _verify_recovery_folder(staged, members, owners)
            _verify_original_export(source, frozen.hash)
            os.fsync(staged)
            _require_recovery_parent(target, parent)
            info = os.fstat(staged)
            if _identity_at(parent, stage) != (info.st_dev, info.st_ino):
                raise MigrationError("recovery_folder_changed")
            before_publish()
            publish_directory_at(parent, stage, target.name)
            try:
                os.fsync(parent)
                _require_recovery_parent(target, parent)
                if _identity_at(parent, target.name) != (info.st_dev, info.st_ino):
                    raise MigrationError("recovery_copy_unconfirmed")
            except (OSError, MigrationError):
                raise MigrationError("recovery_copy_unconfirmed") from None
            return len(originals)
    except sqlite3.DatabaseError:
        raise MigrationError("not_a_database") from None


_LEGACY_TRIP_PLACE_MAX = 80


def legacy_packing_preview(source: Path, place: str, start: str, key: str | None = None) -> dict[str, object]:
    """Read only one exact old Library trip's owner-entered checklist, without creating an Atlas record."""
    try:
        # Legacy trip_key used this exact normalization; never infer a trip from a partial place or a timezone.
        if len(place) > _LEGACY_TRIP_PLACE_MAX or not place.strip() or date.fromisoformat(start).isoformat() != start:
            raise ValueError("invalid_trip")
        identity = hashlib.sha256(f"{place.casefold()}|{start}".encode()).hexdigest()[:16]
        with _scratch_copy(source, key) as frozen:
            db = frozen.conn
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            found = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trip_items' AND sql LIKE 'CREATE TABLE %'").fetchone()
            if found is None:
                raise MigrationError("no_legacy_packing")
            rows = db.execute(
                "SELECT section, text, done FROM trip_items WHERE trip=? ORDER BY pos,id LIMIT ?",
                (identity, MAX_PACKING_ITEMS + 1),
            ).fetchall()
            items = [_legacy_packing_item(row) for row in rows]
            wire = packing_wire(items)
        _verify_original_export(source, frozen.hash)
    except sqlite3.DatabaseError:
        raise MigrationError("not_a_database") from None
    except (ValueError, UnicodeError):
        raise MigrationError("unmappable_checklist") from None
    return {"status": "ready" if items else "no_matching_trip", "item_count": len(items), "packed_count": sum(item.packed for item in items), "checklist": wire}


def _legacy_packing_item(row: sqlite3.Row) -> PackingItem:
    if not isinstance(row["text"], str) or not isinstance(row["section"], str) or type(row["done"]) is not int or row["done"] not in (0, 1):
        raise ValueError("unmappable_item")
    return PackingItem(row["text"], bool(row["done"]), row["section"])


_LEGACY_PACKING_REHEARSAL_MAX = 4_000


def legacy_packing_rehearsal(source: Path, key: str | None, *, reviewed: str) -> dict[str, object]:
    """Count complete importable legacy trip checklists, without exposing old trip keys or names."""
    try:
        with _scratch_copy(source, key) as frozen:
            if frozen.hash != reviewed:
                raise MigrationError("original_changed")
            db = frozen.conn
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            schema = _original_schema(db)
            if _legacy_origin(schema) != "library":
                raise MigrationError("unknown_or_mixed_legacy_schema")
            ordinary = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='trip_items' COLLATE BINARY").fetchone()
            columns = (
                {row[1] for row in db.execute('PRAGMA table_info("trip_items")')}
                if ordinary is not None and str(ordinary[0]).upper().startswith("CREATE TABLE ")
                else set()
            )
            if not {"id", "trip", "section", "text", "done", "pos"} <= columns:
                return {"compatible_checklists": 0, "source_only_checklists": 0, "assessed_rows": 0, "coverage": "unavailable"}
            if frozen.conn.execute("SELECT count(*) FROM trip_items").fetchone()[0] > _LEGACY_PACKING_REHEARSAL_MAX:
                return {"compatible_checklists": 0, "source_only_checklists": 0, "assessed_rows": 0, "coverage": "over_limit"}
            result = _packing_group_rehearsal(frozen.conn)
        _verify_original_export(source, frozen.hash)
        return result
    except sqlite3.DatabaseError:
        raise MigrationError("not_a_database") from None


def _packing_group_rehearsal(conn: sqlite3.Connection) -> dict[str, object]:
    excluded = checked = 0
    state: dict[str, list[PackingItem] | None] = {}
    groups = conn.execute(
        "SELECT CASE WHEN length(CAST(trip AS BLOB))=16 THEN trip END AS trip, "
        "CASE WHEN length(CAST(section AS BLOB))<=1024 THEN section END AS section, "
        "CASE WHEN length(CAST(text AS BLOB))<=1024 THEN text END AS text, done FROM trip_items ORDER BY trip, pos, id"
    )
    for row in groups:
        checked += 1
        identifier = row["trip"]
        if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{16}", identifier):
            excluded += 1  # unlabeled entries have no trustworthy group identity, so count them separately
            continue
        items = state.setdefault(identifier, [])
        if items is None:
            continue
        try:
            if len(items) >= MAX_PACKING_ITEMS:
                raise ValueError("unmappable_checklist")
            items.append(_legacy_packing_item(row))
            packing_wire(items)
        except (ValueError, UnicodeError):
            state[identifier] = None
    accepted = sum(items is not None for items in state.values())
    rejected = len(state) - accepted
    return {
        "compatible_checklists": accepted,
        "source_only_checklists": rejected,
        "unassigned_rows": excluded,
        "assessed_rows": checked,
        "coverage": "complete",
    }


def _sql_totals(conn: sqlite3.Connection, table: Table) -> Totals:
    """The first route: SQLite's own count and integer SUM over the original rows (never TOTAL, which is a float)."""
    present = {row[1] for row in conn.execute(f'PRAGMA table_info("{table.name}")')}
    # A missing optional legacy column contributes nothing instead of being interpreted as a literal string by SQLite.
    # The mapper treats these columns as optional; a missing one must contribute nothing, as it does in the mapped records.
    optional = ("cost_minor", "vat_minor", "price_minor")
    columns = ", ".join("NULL" if c in optional and c not in present else f'SUM("{c}")' for c, _ in table.sums)
    try:
        row = conn.execute(
            f'SELECT count(*), {columns} FROM "{table.name}" WHERE {table.where}'  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
        ).fetchone()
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


def _record(row: sqlite3.Row, main: str) -> Record:
    minor = _minor_text(row["amount_minor"])
    note = str(row["note"] or "")
    day = _day(row["day"])
    direction = str(row["kind"])
    fields = {"amount": minor, "currency": str(row["currency"] or main), "kind": direction, "category": str(row["category"] or "other")}
    if row["transfer_id"] is not None:
        if type(row["transfer_id"]) is not int or direction not in ("expense", "income"):
            raise ValueError("bad_transfer")
        fields.update(kind="legacy_transfer", legacy_direction=direction, legacy_transfer_peer=f"{ID_PREFIX}{row['transfer_id']}")
    if row["refund_of"] is not None:
        if type(row["refund_of"]) is not int or direction != "income" or "legacy_transfer_peer" in fields:
            raise ValueError("bad_refund")
        fields.update(kind="legacy_refund", legacy_direction=direction, legacy_refund_of=f"{ID_PREFIX}{row['refund_of']}")
    if note.strip():
        fields["note"] = note
    return Record(f"{ID_PREFIX}{int(row['id'])}", MONEY_DOMAIN, day, f"Transaction {day} {fields['category']}", fields)


def _transaction_plan(conn: sqlite3.Connection, main: str, plan: Plan) -> None:
    columns = _tx_columns(conn)
    money = "currency" if "currency" in columns else "NULL AS currency"
    peer = "transfer_id" if "transfer_id" in columns else "NULL AS transfer_id"
    refund = "refund_of" if "refund_of" in columns else "NULL AS refund_of"
    for row in conn.execute(f"SELECT id, day, amount_minor, kind, category, note, {money}, {peer}, {refund} FROM transactions ORDER BY id"):  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
        try:
            record = _record(row, main)
        except (RecordError, ValueError, TypeError):
            plan.skipped.append((int(row["id"]), "unmappable"))
            continue
        plan.records.append(record)
        if record.fields["currency"] != main:
            continue
        if row["kind"] == "expense":
            plan.expense_minor += row["amount_minor"]
        else:
            plan.income_minor += row["amount_minor"]


def _check_transfer_peers(plan: Plan) -> None:
    by_id = {record.record_id: record for record in plan.records}
    for row in plan.records:
        if "legacy_transfer_peer" not in row.fields:
            continue
        other = by_id.get(row.fields["legacy_transfer_peer"])
        if other is None or other.fields.get("legacy_transfer_peer") != row.record_id or other.fields.get("legacy_direction") == row.fields["legacy_direction"]:
            plan.skipped.append((int(row.record_id.removeprefix(ID_PREFIX)), "unconfirmed_transfer"))


def _check_refund_links(plan: Plan) -> None:
    by_id = {record.record_id: record for record in plan.records}
    amounts: dict[str, int] = {}
    for refund in plan.records:
        if refund.fields["kind"] != "legacy_refund":
            continue
        target_id = refund.fields["legacy_refund_of"]
        purchase = by_id.get(target_id)
        amount = _field_minor(refund, "amount")
        total = amounts.get(target_id, 0) + amount  # only accepted refunds count toward the purchase; a rejected one never does
        if (
            purchase is None
            or purchase.fields["kind"] != "expense"
            or purchase.date > refund.date
            or purchase.fields["currency"] != refund.fields["currency"]
            or total > _field_minor(purchase, "amount")
            or amount <= 0
        ):
            plan.skipped.append((int(refund.record_id.removeprefix(ID_PREFIX)), "unconfirmed_refund"))
        else:
            amounts[target_id] = total


def dry_run(source: Path, key: str | None = None, *, expected_hash: str | None = None) -> Plan:
    """The whole mapping, computed and checked, with nothing written anywhere."""
    plan = Plan()
    with _scratch_copy(source, key) as frozen:
        if expected_hash is not None and expected_hash != frozen.hash:
            raise MigrationError("original_changed")
        conn = frozen.conn
        present = _tables(conn)
        if "transactions" not in present:
            raise MigrationError("no_transactions_table")
        main, as_of = _main_currency(conn, present), _as_of(conn)
        _transaction_plan(conn, main, plan)
        _check_transfer_peers(plan)
        _check_refund_links(plan)
        for table in TABLES:
            if not _mapping_supported(table, present, conn):
                continue
            mapped: list[Record] = []
            plan.skipped_rows[table.name] = []
            query = f'SELECT {table.key} AS legacy_key, * FROM "{table.name}" WHERE {table.where} ORDER BY {table.key}'  # the names are constants  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
            for row in conn.execute(query):
                try:
                    mapped.append(table.mapper(row, as_of, main))
                except (RecordError, ValueError, TypeError, IndexError, KeyError):
                    plan.skipped_rows[table.name].append(int(row["legacy_key"]))
            plan.records.extend(mapped)
            plan.tables[table.name] = _record_totals(mapped, table)
        plan.records, plan.unlinked_statements = bind_statement_memberships_counted(conn, plan.records)
    return plan


def _digest(records: list[Record]) -> str:
    """Order-independent hash of records (id, date, title and every field)."""
    rows = [[r.record_id, r.domain, r.date, r.title, dict(r.fields)] for r in sorted(records, key=lambda record: record.record_id)]
    return hashlib.sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def reconcile(before: Inventory, plan: Plan, sink: Sink) -> Reconciliation:
    """Read the sink back and compare it with the original's inventory and with the plan, row for row."""
    return _reconcile_records(before, plan, list(sink.records.values()))


def _transaction_problems(before: Inventory, plan: Plan, imported: list[Record]) -> list[str]:
    problems: list[str] = []
    if len(imported) + len(plan.skipped) != before.transactions or plan.skipped:
        problems.append("count_mismatch")
    totals: dict[tuple[str, str], int] = {}
    for record in imported:
        key = (record.fields.get("legacy_direction", record.fields["kind"]), record.fields["currency"])
        totals[key] = totals.get(key, 0) + _field_minor(record, "amount")
    if totals != before.currency_totals:
        problems.append("sum_mismatch")
    if _digest(imported) != _digest([r for r in plan.records if r.record_id.startswith(ID_PREFIX)]):
        problems.append("content_mismatch")
    return problems


def _table_problems(before: Inventory, plan: Plan, table: Table, back: list[Record], planned: list[Record]) -> list[str]:
    problems: list[str] = []
    source, mapped, read = before.mapped[table.name], plan.tables.get(table.name), _record_totals(back, table)
    if plan.skipped_rows.get(table.name) or mapped is None or not source.rows == mapped.rows == read.rows:
        problems.append("count_mismatch")
    if mapped is None or not source.sums == mapped.sums == read.sums:
        problems.append("sum_mismatch")
    if _digest(back) != _digest(planned):
        problems.append("content_mismatch")
    return problems


def _reconcile_records(before: Inventory, plan: Plan, visible: list[Record]) -> Reconciliation:
    imported = [r for r in visible if r.record_id.startswith(ID_PREFIX)]
    problems: list[str] = _transaction_problems(before, plan, imported)
    counts = [("transactions", len(imported))]
    for table in TABLES:
        if table.name not in before.mapped:
            continue
        back = [r for r in visible if r.record_id.startswith(table.prefix)]
        planned = [r for r in plan.records if r.record_id.startswith(table.prefix)]
        problems.extend(_table_problems(before, plan, table, back, planned))
        counts.append((table.name, len(back)))
    unique = tuple(dict.fromkeys(problems))  # each kind of problem once, in the order first found
    return Reconciliation(
        not unique,
        unique,
        sum(n for _, n in counts),
        len(plan.skipped),
        tuple(counts),
        _only_in_original(before, "finance_docs"),
        _only_in_original(before, "statement_files"),
        sum(_only_in_original(before, name) for name in before.tables if name not in ("transactions", "finance_docs", "statement_files")),
    )


def _only_in_original(before: Inventory, name: str) -> int:
    mapped = before.mapped.get(name, Totals(0, ())).rows
    return max(0, before.tables.get(name, 0) - mapped)


def preview_legacy_finance(source: Path, key: str | None = None) -> dict[str, object]:
    """Report mapping counts from an exact, offline export without opening any destination."""
    try:
        before = inventory(source, key, require_finance=True)
        plan = dry_run(source, key, expected_hash=before.sha256)
    except sqlite3.DatabaseError:
        raise MigrationError("not_a_database") from None
    # Match the durable import's unique IDs and compare mapped totals with independent SQL counts/sums.
    result = _reconcile_records(before, plan, list({record.record_id: record for record in plan.records}.values()))
    _verify_original_export(source, before.sha256)
    skipped = len(plan.skipped) + sum(map(len, plan.skipped_rows.values()))
    return {
        "mapped_rows": result.migrated,
        "unmappable_rows": skipped,
        "database_sha256": before.sha256,
        "source_only_rows": result.unmigrated_document_rows + result.unmigrated_statement_file_rows + result.other_unmigrated_rows,
        "unlinked_statements": plan.unlinked_statements,
        "mapping_reconciled": result.ok and skipped == 0 and plan.unlinked_statements == 0,
        "migration_performed": False,
    }


def prepare_legacy_finance(source: Path, key: str | None = None, *, reviewed_digest: str | None = None) -> tuple[Inventory, Plan]:
    """Fully reconcile the preflight before an importer opens the live destination."""
    if reviewed_digest is not None and not re.fullmatch(r"[a-f0-9]{64}", reviewed_digest):
        raise MigrationError("invalid_review_digest")
    before = inventory(source, key, require_finance=True)
    if reviewed_digest is not None and before.sha256 != reviewed_digest:
        raise MigrationError("original_changed")
    plan = dry_run(source, key, expected_hash=before.sha256)
    if plan.skipped or any(plan.skipped_rows.values()) or plan.unlinked_statements:
        raise MigrationError("unmappable_rows")  # nothing is written when any row cannot be carried over exactly: the owner decides what to do with them first
    predicted = _reconcile_records(before, plan, list({record.record_id: record for record in plan.records}.values()))
    if not predicted.ok:
        raise MigrationError("source_not_reconciled")
    _verify_original_export(source, before.sha256)
    return before, plan


def migrate(source: Path, sink: Sink, key: str | None = None, *, reviewed_digest: str | None = None) -> Reconciliation:
    """Inventory and dry run; reconcile and recheck source inside the durable write transaction before commit."""
    before, plan = prepare_legacy_finance(source, key, reviewed_digest=reviewed_digest)
    return commit_legacy_finance(source, sink, before, plan)


def commit_legacy_finance(source: Path, sink: Sink, before: Inventory, plan: Plan) -> Reconciliation:
    """Write a prepared import. Revalidate after opening the sink and again before committing."""
    _verify_original_export(source, before.sha256)
    if isinstance(sink, AtomicFinanceSink):
        return _migrate_in_transaction(source, sink, before, plan)
    existing = set(sink.records)  # compatibility for synthetic sinks without transactions
    written: list[str] = []
    try:
        for record in plan.records:
            sink.put(record)
            written.append(record.record_id)
        _verify_original_export(source, before.sha256)
        outcome = reconcile(before, plan, sink)
    except BaseException as error:
        _roll_back(sink, [i for i in written if i not in existing])  # no partial import is left behind, whatever went wrong or whenever it was interrupted
        if isinstance(error, MigrationError | KeyboardInterrupt | SystemExit):
            raise
        raise MigrationError("import_rolled_back") from error
    if not outcome.ok:
        _roll_back(sink, [i for i in written if i not in existing])
    return outcome


def _migrate_in_transaction(source: Path, sink: AtomicFinanceSink, before: Inventory, plan: Plan) -> Reconciliation:
    result: Reconciliation | None = None

    def prove() -> bool:
        nonlocal result
        _verify_original_export(source, before.sha256)
        result = reconcile(before, plan, sink)
        return result.ok

    try:
        sink.import_legacy_finance(plan.records, prove)
    except MigrationError:
        raise
    except Exception as error:
        if result is not None and not result.ok:
            return result  # the sink rejected the commit; these conditions describe the rolled-back read-back
        raise MigrationError("import_rolled_back") from error
    if result is None or not result.ok:
        raise MigrationError("import_unconfirmed")
    return result


def _roll_back(sink: Sink, ids: list[str]) -> None:
    remove = getattr(sink, "remove", None)
    for record_id in reversed(ids):
        if remove is not None:
            remove(record_id)


def retire_original(source: Path, *, approval: object = None) -> None:
    """Retiring the legacy database is a separate, owner-approved, separately accepted action. This function never does it."""
    del source, approval
    raise MigrationError("retirement_is_a_separate_approved_action")
