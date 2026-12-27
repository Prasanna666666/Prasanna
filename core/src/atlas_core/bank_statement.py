"""Bank statement import (FIN-03): bring an owner-chosen bank export (CSV or OFX) into the Finance records, beyond the legacy table.

* **Exact and deterministic.** Amounts are parsed as exact decimals (never floats) and checked by `recorded_money`; a negative amount
  (or a debit column) is an expense, a positive one (or a credit column) income. Dates are ISO, or day-first or month-first only when
  the owner says which; an ambiguous or future date is skipped with a line number and a code, never guessed.
* **Idempotent.** Each row's id is a SHA-256 of the account, the bank's own transaction id (OFX FITID) or the row's date, amount,
  description and its occurrence number within the statement, so importing the same statement twice adds nothing.
* **One transaction, consent-bound.** All accepted rows are written in one store transaction under the caller's commit check (the
  owner's Finance grant), or none are. Skipped rows are reported by line and code only; no row content is echoed.
* **Local only.** The file is read from the bytes the owner chose; nothing is fetched or sent."""

from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import Counter
from collections.abc import Callable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from .errors import CoreError
from .finance_calc import MONEY_DOMAIN, CalcError, recorded_money
from .records import Record, RecordError
from .recordstore import StoredRecords, StoreError

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 20_000
UNCATEGORISED = "uncategorised"
_CURRENCY = re.compile(r"[A-Z]{3}\Z")
_DATE_COLUMNS = ("date", "transaction date", "posted", "posting date", "booking date", "value date")
_TEXT_COLUMNS = ("description", "details", "payee", "narrative", "memo", "name", "merchant")
_AMOUNT_COLUMNS = ("amount", "value", "transaction amount")
_DEBIT_COLUMNS = ("debit", "paid out", "withdrawal", "money out")
_CREDIT_COLUMNS = ("credit", "paid in", "deposit", "money in")
_OFX_TXN = re.compile(r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>)|(?=</BANKTRANLIST>))", re.S | re.I)
_OFX_TAG = re.compile(r"<([A-Z0-9.]+)>([^<\r\n]*)", re.I)


def _pick(header: list[str], names: tuple[str, ...]) -> int | None:
    return next((header.index(n) for n in names if n in header), None)


def _amount(text: str) -> Decimal:
    cleaned = text.strip().replace("\u00a0", "").replace(" ", "")
    negative = cleaned.startswith("(") and cleaned.endswith(")")
    cleaned = cleaned.strip("()")
    if re.fullmatch(r"[+-]?\d{1,3}(,\d{3})+(\.\d+)?", cleaned):
        cleaned = cleaned.replace(",", "")
    if not re.fullmatch(r"[+-]?\d+(\.\d+)?", cleaned):
        raise ValueError("bad_amount")
    value = Decimal(cleaned)
    return -value if negative else value


def _day(text: str, order: str) -> date:
    try:
        return _parse_day(text.strip(), order)
    except ValueError:
        raise ValueError("bad_date") from None


def _parse_day(text: str, order: str) -> date:
    if re.fullmatch(r"\d{8}", text):
        return date(int(text[:4]), int(text[4:6]), int(text[6:8]))
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return date.fromisoformat(text)
    match = re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})", text)
    if match is None or order not in {"dmy", "mdy"}:
        raise ValueError("bad_date")
    a, b, year = (int(g) for g in match.groups())
    day, month = (a, b) if order == "dmy" else (b, a)
    return date(year, month, day)


def _csv_columns(header: list[str]) -> tuple[int | None, int | None, int | None, int | None, int | None]:
    at_date, at_text = _pick(header, _DATE_COLUMNS), _pick(header, _TEXT_COLUMNS)
    at_amount, at_debit, at_credit = _pick(header, _AMOUNT_COLUMNS), _pick(header, _DEBIT_COLUMNS), _pick(header, _CREDIT_COLUMNS)
    if at_date is None or at_text is None or (at_amount is None and at_debit is None and at_credit is None):
        raise CoreError("invalid_request")
    return at_date, at_text, at_amount, at_debit, at_credit


def _cell(cells: list[str], index: int | None) -> str:
    return cells[index].strip() if index is not None and index < len(cells) else ""


def _csv_signed(cells: list[str], at_amount: int | None, at_debit: int | None, at_credit: int | None) -> Decimal:
    if at_amount is not None and _cell(cells, at_amount):
        return _amount(_cell(cells, at_amount))
    if _cell(cells, at_debit):
        return -abs(_amount(_cell(cells, at_debit)))
    if _cell(cells, at_credit):
        return abs(_amount(_cell(cells, at_credit)))
    raise ValueError("bad_amount")


def _csv_row(line: int, cells: list[str], columns: tuple[int | None, ...], order: str) -> tuple[int, dict[str, Any]]:
    at_date, at_text, at_amount, at_debit, at_credit = columns
    try:
        signed = _csv_signed(cells, at_amount, at_debit, at_credit)
        return line, {"day": _day(_cell(cells, at_date), order), "text": _cell(cells, at_text), "signed": signed, "bank_id": ""}
    except (ValueError, InvalidOperation) as error:
        return line, {"error": _row_error(error)}


def _row_error(error: Exception) -> str:
    return str(error) if str(error) in {"bad_amount", "bad_date"} else "bad_row"


def _rows_from_csv(text: str, order: str) -> list[tuple[int, dict[str, Any]]]:
    reader = csv.reader(io.StringIO(text))
    try:
        header = [h.strip().lower() for h in next(reader)]
    except StopIteration:
        raise CoreError("invalid_request") from None
    columns = _csv_columns(header)
    out: list[tuple[int, dict[str, Any]]] = []
    for line, cells in enumerate(reader, start=2):
        if any(c.strip() for c in cells):
            out.append(_csv_row(line, cells, columns, order))
    return out


def _rows_from_ofx(text: str) -> list[tuple[int, dict[str, Any]]]:
    out: list[tuple[int, dict[str, Any]]] = []
    for n, block in enumerate(_OFX_TXN.findall(text), start=1):
        tags = {k.upper(): v.strip() for k, v in _OFX_TAG.findall(block)}
        try:
            signed = _amount(tags.get("TRNAMT", ""))
            day = _day(tags.get("DTPOSTED", "")[:8], "iso")
            out.append((n, {"day": day, "text": tags.get("NAME") or tags.get("MEMO") or "", "signed": signed, "bank_id": tags.get("FITID", "")}))
        except (ValueError, InvalidOperation) as error:
            out.append((n, {"error": _row_error(error)}))
    return out


def _validate_request(data: bytes, fmt: str, account: str, currency: str) -> None:
    if not isinstance(data, bytes) or not data or len(data) > MAX_BYTES or fmt not in {"csv", "ofx"} or not _CURRENCY.match(currency or ""):
        raise CoreError("invalid_request")
    if not account or len(account) > 80:  # noqa: PLR2004
        raise CoreError("invalid_request")


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _statement_record(line: int, row: dict[str, Any], account: str, currency: str, today: date, seen: Counter[str]) -> tuple[Record | None, str | None]:
    """One parsed row as a Finance record, or the skip code it is given. Exactly one of the pair is set."""
    if "error" in row:
        return None, row["error"]
    merchant = " ".join(row["text"].split())[:200]
    signed: Decimal = row["signed"]
    if row["day"] > today:
        return None, "future_date"
    if not merchant or signed == 0:
        return None, "bad_row"
    try:
        amount = recorded_money(abs(signed))
    except CalcError:
        return None, "bad_amount"
    basis = f"{account}|{row['bank_id']}" if row["bank_id"] else f"{account}|{row['day']}|{signed}|{merchant}"
    seen[basis] += 1
    identity = "bank-" + hashlib.sha256(f"{basis}|{seen[basis]}".encode()).hexdigest()[:40]
    fields = {"amount": str(amount), "currency": currency, "kind": "expense" if signed < 0 else "income", "category": UNCATEGORISED, "merchant": merchant}
    try:
        return Record(identity, MONEY_DOMAIN, row["day"].isoformat(), merchant, fields), None
    except RecordError:
        return None, "bad_row"


def parse_statement(data: bytes, fmt: str, *, account: str, currency: str, today: date, date_order: str = "iso") -> tuple[list[Record], list[dict[str, Any]]]:
    """The statement's rows as Finance records, and the skipped rows as {line, code}. Nothing is written."""
    _validate_request(data, fmt, account, currency)
    text = _decode(data)
    rows = _rows_from_csv(text, date_order) if fmt == "csv" else _rows_from_ofx(text)
    if len(rows) > MAX_ROWS:
        raise CoreError("invalid_request")
    records: list[Record] = []
    skipped: list[dict[str, Any]] = []
    seen: Counter[str] = Counter()
    for line, row in rows:
        record, code = _statement_record(line, row, account, currency, today, seen)
        if record is not None:
            records.append(record)
        else:
            skipped.append({"line": line, "code": code})
    return records, skipped


def import_statement(  # noqa: PLR0913 - the statement, its account, currency, date order, day and consent check are each needed
    store: StoredRecords,
    data: bytes,
    fmt: str,
    *,
    account: str,
    currency: str,
    today: date,
    commit_if_permitted: Callable[[Callable[[], None]], bool],
    date_order: str = "iso",
) -> dict[str, Any]:
    """Parse and write the statement in one consent-bound transaction. Returns counts and the skipped lines; never row content."""
    records, skipped = parse_statement(data, fmt, account=account, currency=currency, today=today, date_order=date_order)
    try:
        added = store.import_bank_statement(records, commit_if_permitted) if records else 0
    except StoreError as error:
        raise CoreError("forbidden" if error.code == "source_denied" else "conflict") from None
    return {"rows": len(records) + len(skipped), "added": added, "already_saved": len(records) - added, "skipped": skipped}


__all__ = ["MAX_BYTES", "MAX_ROWS", "import_statement", "parse_statement"]
