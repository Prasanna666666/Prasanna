"""Owner-selected encrypted custody of an offline legacy catalogue, byte for byte.

This is not a restore of permissions, keys into a live Keychain, or app credentials.
Every legacy table, including unmapped history, stays in the opaque catalogue.

The second part reuses the owner's existing photo index from the earlier Aperture app (PRD-P10). The selected catalogue is read from a
private scratch copy; neither it nor any photo is written, moved or opened (no media file is read at all). The searchable details go into a
separate encrypted catalogue, built aside and put in place in one step only after its counts agree with the old one; removing that new
catalogue undoes the import. An index this reader does not understand is refused with the reason in plain words. Not carried over (the old
catalogue keeps them): face vectors and boxes, picture embeddings, previews, quality flags, trips, moves, full file metadata, object boxes,
estimated locations and the stored picture analyses.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import struct
import tempfile
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import date, datetime
from pathlib import Path
from typing import Any, BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from kit.db import EncryptionError, connect

from .backup import MIN_PASSPHRASE, SCRYPT_N, SCRYPT_P, SCRYPT_R, SCRYPT_SALT_BYTES
from .finance_calc import MONEY_DOMAIN
from .migration import (
    _MAX_RECOVERY_BATCH_ENTRIES,
    MigrationError,
    _check_recovery_selection,
    _legacy_origin,
    _original_schema,
    _plan_frozen_case,
    _publish_recovery,
    _recovery_destination,
    _recovery_review_digest,
    _scratch_copy,
    _stable_stat,
    _tables,
    _validate_recovery_selection,
    _verify_original_export,
    check_legacy_batch,
    legacy_coverage,
    recover_legacy_batch,
    recover_legacy_folder,
)
from .rules import load_rules

MAGIC = b"AtlasLegacyVault\x00\x01"
CHUNK = 1 << 20
NONCE_PREFIX = 8
TAG = 16
MAX_MANIFEST = 4096
MAX_SECRET = 512
MAX_COUNTER = (1 << 32) - 1
SUFFIX = ".atlasvault"
_LIBRARY_TABLE = str(load_rules().raw["legacy_inventory"]["library_table"])


def _check_phrase(phrase: str) -> None:
    if len(phrase) < MIN_PASSPHRASE or len(phrase.encode("utf-8")) > MAX_SECRET or "\0" in phrase or "\n" in phrase:
        raise MigrationError("vault_passphrase_invalid")


def _cipher(phrase: str, salt: bytes) -> AESGCM:
    _check_phrase(phrase)
    return AESGCM(Scrypt(salt=salt, length=32, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(phrase.encode("utf-8")))


def _nonce(prefix: bytes, index: int) -> bytes:
    return prefix + struct.pack(">I", index)


def _manifest(coverage: dict[str, Any], source_key: str | None) -> bytes:
    if source_key is not None and (len(source_key.encode("utf-8")) > MAX_SECRET or "\0" in source_key or "\n" in source_key):
        raise MigrationError("invalid_key")
    body = {
        "kind": coverage["legacy_kind"],
        "size": coverage["database_bytes"],
        "digest": coverage["database_sha256"],
        "legacy_key": source_key or "",
    }
    encoded = json.dumps(body, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode("utf-8")
    if len(encoded) + TAG > MAX_MANIFEST:
        raise MigrationError("vault_manifest_invalid")
    return encoded


def _header(source: BinaryIO) -> tuple[bytes, bytes, bytes, int]:
    size = len(MAGIC) + SCRYPT_SALT_BYTES + NONCE_PREFIX + 4
    header = source.read(size)
    if len(header) != size or not header.startswith(MAGIC):
        raise MigrationError("vault_invalid")
    salt_start = len(MAGIC)
    prefix_start = salt_start + SCRYPT_SALT_BYTES
    length = struct.unpack(">I", header[-4:])[0]
    if not TAG < length <= MAX_MANIFEST:
        raise MigrationError("vault_invalid")
    return header, header[salt_start:prefix_start], header[prefix_start:-4], length


def _open_manifest(source: BinaryIO, phrase: str) -> tuple[AESGCM, dict[str, Any], bytes, bytes]:
    header, salt, prefix, length = _header(source)
    cipher = _cipher(phrase, salt)
    sealed = source.read(length)
    if len(sealed) != length:
        raise MigrationError("vault_invalid")
    try:
        info = json.loads(cipher.decrypt(_nonce(prefix, 0), sealed, header))
    except (InvalidTag, ValueError):
        raise MigrationError("vault_authentication_failed") from None
    if not isinstance(info, dict) or set(info) != {"kind", "size", "digest", "legacy_key"}:
        raise MigrationError("vault_invalid")
    if info["kind"] not in ("library", MONEY_DOMAIN, "images", "aperture") or type(info["size"]) is not int or not 0 < info["size"] <= MAX_COUNTER * CHUNK:
        raise MigrationError("vault_invalid")
    if not isinstance(info["digest"], str) or not re.fullmatch(r"[a-f0-9]{64}", info["digest"]) or not isinstance(info["legacy_key"], str):
        raise MigrationError("vault_invalid")
    return cipher, info, prefix, header + hashlib.sha256(sealed).digest()


def _retain_vault_reader(authorized: Callable[[], bool]) -> None:
    if not authorized():
        raise MigrationError("vault_access_ended")


def _open_chunks(
    source: BinaryIO,
    cipher: AESGCM,
    info: dict[str, Any],
    prefix: bytes,
    authenticated: bytes,
    *,
    authorized: Callable[[], bool] = lambda: True,
) -> Iterator[bytes]:
    remaining = info["size"]
    count = (remaining + CHUNK - 1) // CHUNK
    digest = hashlib.sha256()
    for index in range(1, count + 1):
        _retain_vault_reader(authorized)
        size = min(CHUNK, remaining)
        sealed = source.read(size + TAG)
        if len(sealed) != size + TAG:
            raise MigrationError("vault_truncated")
        nonce = _nonce(prefix, index)
        try:
            clear = cipher.decrypt(nonce, sealed, authenticated + nonce)
        except InvalidTag:
            raise MigrationError("vault_authentication_failed") from None
        digest.update(clear)
        remaining -= size
        _retain_vault_reader(authorized)
        yield clear
    if source.read(1) or digest.hexdigest() != info["digest"]:
        raise MigrationError("vault_data_mismatch")


def _open_regular(path: Path) -> BinaryIO:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    stream = os.fdopen(descriptor, "rb")
    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
        stream.close()
        raise MigrationError("vault_not_regular_file")
    return stream


def _fsync(stream: BinaryIO) -> None:
    stream.flush()
    os.fsync(stream.fileno())


def _seal(source: Path, destination: Path, coverage: dict[str, Any], phrase: str, key: str | None) -> None:
    data = _manifest(coverage, key)
    salt, prefix = secrets.token_bytes(SCRYPT_SALT_BYTES), secrets.token_bytes(NONCE_PREFIX)
    cipher = _cipher(phrase, salt)
    header = MAGIC + salt + prefix + struct.pack(">I", len(data) + TAG)
    sealed = cipher.encrypt(_nonce(prefix, 0), data, header)
    authenticated = header + hashlib.sha256(sealed).digest()
    with _open_regular(source) as raw:
        before = os.fstat(raw.fileno())
        if before.st_size != coverage["database_bytes"] or not 0 < before.st_size <= MAX_COUNTER * CHUNK:
            raise MigrationError("original_changed")
        digest = hashlib.sha256()
        with open(destination, "xb", opener=_private_file) as target:
            target.write(header)
            target.write(sealed)
            index = 0
            remaining = before.st_size
            while remaining:
                index += 1
                size = min(CHUNK, remaining)
                block = raw.read(size)
                if len(block) != size:
                    raise MigrationError("original_changed")
                digest.update(block)
                nonce = _nonce(prefix, index)
                target.write(cipher.encrypt(nonce, block, authenticated + nonce))
                remaining -= size
            if raw.read(1) or digest.hexdigest() != coverage["database_sha256"] or _stable_stat(before) != _stable_stat(os.fstat(raw.fileno())):
                raise MigrationError("original_changed")
            _fsync(target)


def _private_file(file: str, flags: int) -> int:
    return os.open(file, flags, 0o600)


def _read_vault(
    archive: Path,
    phrase: str,
    destination: BinaryIO | None = None,
    *,
    authorized: Callable[[], bool] = lambda: True,
) -> dict[str, Any]:
    _retain_vault_reader(authorized)
    try:
        with _open_regular(archive) as source:
            before = os.fstat(source.fileno())
            cipher, info, prefix, authenticated = _open_manifest(source, phrase)
            for block in _open_chunks(source, cipher, info, prefix, authenticated, authorized=authorized):
                if destination is not None:
                    destination.write(block)
            _retain_vault_reader(authorized)
            if _stable_stat(before) != _stable_stat(os.fstat(source.fileno())) or _stable_stat(before) != _stable_stat(archive.lstat()):
                raise MigrationError("vault_changed")
            if destination is not None:
                _fsync(destination)
            return info
    except OSError:
        raise MigrationError("vault_unavailable") from None


def _public(info: dict[str, Any]) -> dict[str, object]:
    return {"legacy_kind": info["kind"], "database_sha256": info["digest"], "database_bytes": info["size"], "source_key_preserved": bool(info["legacy_key"])}


def _check_reviewed_digest(found: object, reviewed: str | None) -> None:
    if reviewed is not None:
        if not re.fullmatch(r"[a-f0-9]{64}", reviewed):
            raise MigrationError("vault_review_invalid")
        if found != reviewed:
            raise MigrationError("vault_review_changed")


def seal_legacy_vault(source: Path, destination: Path, phrase: str, key: str | None = None, *, reviewed_digest: str | None = None) -> dict[str, object]:
    """Verify all bytes again before publishing into a new private destination; never changes the legacy source."""
    if destination.suffix.lower() != SUFFIX:
        raise MigrationError("vault_extension_required")
    _check_phrase(phrase)
    coverage = legacy_coverage(source, key)
    _check_reviewed_digest(coverage["database_sha256"], reviewed_digest)
    with _recovery_destination(destination) as (target, fd), tempfile.TemporaryDirectory(prefix=".atlas-legacy-vault-", dir=target.parent) as scratch:
        staged = Path(scratch) / "catalogue"
        _seal(source, staged, coverage, phrase, key)
        verified = _read_vault(staged, phrase)
        if verified["digest"] != coverage["database_sha256"] or verified["kind"] != coverage["legacy_kind"]:
            raise MigrationError("vault_data_mismatch")
        _verify_original_export(source, verified["digest"])
        _publish_recovery(staged, target, fd)
        os.fsync(fd)
        return _public(verified)


def verify_legacy_vault(archive: Path, phrase: str) -> dict[str, object]:
    return _public(_read_vault(archive, phrase))


def recover_legacy_catalogue(archive: Path, destination: Path, phrase: str, *, reviewed_digest: str | None = None) -> dict[str, object]:
    """Recover one exact catalogue in an empty private name without creating source grants or printing its old key."""
    with _recovery_destination(destination) as (target, fd), tempfile.TemporaryDirectory(prefix=".atlas-legacy-recovery-", dir=target.parent) as scratch:
        staged = Path(scratch) / "legacy.sqlite"
        with open(staged, "xb", opener=_private_file) as stream:
            info = _read_vault(archive, phrase, destination=stream)
        _check_reviewed_digest(info["digest"], reviewed_digest)
        coverage = legacy_coverage(staged, info["legacy_key"] or None)
        if coverage["database_sha256"] != info["digest"] or coverage["legacy_kind"] != info["kind"]:
            raise MigrationError("vault_data_mismatch")
        _publish_recovery(staged, target, fd)
        os.fsync(fd)
        return _public(info)


@contextmanager
def unlocked_legacy_vault(
    archive: Path,
    phrase: str,
    *,
    authorized: Callable[[], bool] = lambda: True,
) -> Iterator[tuple[Path, str | None]]:
    """Use the embedded legacy database key strictly inside disposable owner-only storage."""
    with tempfile.TemporaryDirectory(prefix="atlas-vault-inspection-") as scratch:
        path = Path(scratch) / "legacy.sqlite"
        with open(path, "xb", opener=_private_file) as stream:
            info = _read_vault(archive, phrase, destination=stream, authorized=authorized)
        _retain_vault_reader(authorized)
        yield path, info["legacy_key"] or None


def inspect_legacy_vault(archive: Path, phrase: str) -> dict[str, object]:
    with unlocked_legacy_vault(archive, phrase) as (source, key):
        return legacy_coverage(source, key)


# Explicit readable metadata from released catalogues. Do not select credential fields, media locations,
# native paths, executable confirmations, OCR/model output, embeddings, or faces. Full bytes stay sealed.
_BROWSE_FIELDS: dict[str, tuple[str, ...]] = {
    "transactions": ("id", "day", "kind", "category", "currency", "amount_minor", "note", "refund_of", "transfer_id"),
    "budgets": ("category", "monthly_minor"),
    "payslips": ("period", "net_minor", "gross_minor", "tax_minor", "pension_minor", "holiday_minor"),
    "goals": ("id", "name", "target_minor", "by_date", "created"),
    "holdings": ("id", "name", "kind", "currency", "value_minor", "as_of"),
    "statement_files": ("period_start", "period_end", "currency", "opening_minor", "closing_minor"),
    "finance_docs": ("doc_date", "due_date", "kind", "title", "currency", "total_minor", "vat_minor"),
    "notes": ("id", "title", "person_id", "created", "updated"),
    "tasks": ("id", "title", "due", "recurrence", "done", "person_id", "created"),
    "people": ("id", "name", "relation"),
    "important_dates": ("id", "person_id", "label", "month", "day", "year"),
    "events": ("id", "name", "main", "starts", "ends", "confirmed", "created"),
    "audit_log": ("id", "at", "action", "prev", "hash"),
    "truncation_audit": ("id", "at", "field", "original_chars", "kept_chars"),
    _LIBRARY_TABLE: ("id", "sha256", "name", "title", "kind", "area", "created", "case_id"),
    "cases": ("id", "label", "title", "created"),
    "links": ("sha_a", "sha_b", "same"),
    "trip_items": ("id", "section", "text", "done", "pos"),
    "pending_changes": ("id", "kind", "status", "created", "decided"),
    "file_moves": ("id", "batch", "op", "status", "at"),
    "write_audit": ("id", "at", "change_id", "action"),
    "trace": ("id", "at", "step", "seconds"),
    "items": ("id", "kind", "size", "width", "height", "taken_at", "missing"),
    "move_batches": ("id", "label", "created", "undone"),
    "moves": ("id", "batch", "item_id", "status"),
}
_BROWSE_BY_KIND = {
    MONEY_DOMAIN: {
        "transactions",
        "budgets",
        "payslips",
        "goals",
        "holdings",
        "statement_files",
        "finance_docs",
        "write_audit",
        "notes",
        "tasks",
        "people",
        "important_dates",
        "events",
        "audit_log",
        "truncation_audit",
    },
    "library": {_LIBRARY_TABLE, "cases", "links", "trip_items", "pending_changes", "file_moves", "write_audit", "trace"},
    "images": {"items", "move_batches", "moves"},
    "aperture": {"items", "move_batches", "moves"},
}
PAGE = 25
CELL = 240


def _identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _readable_cell(value: object, shortened: object) -> dict[str, object]:
    text = value if isinstance(value, str) else None
    if text is None:
        return {"text": None, "partial": bool(shortened)}
    cleaned = "".join(" " if unicodedata.category(char).startswith("C") else char for char in text)
    return {"text": cleaned, "partial": bool(shortened) or cleaned != text}


def _table_page(conn: sqlite3.Connection, kind: str, table: str, offset: int) -> dict[str, object]:
    if table not in _BROWSE_BY_KIND[kind]:
        raise MigrationError("vault_table_not_readable")
    sql_table = _identifier(table)
    exists = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=? COLLATE BINARY", (table,)).fetchone()
    if exists is None or not str(exists[0]).upper().startswith("CREATE TABLE "):
        raise MigrationError("vault_table_not_readable")
    schema = conn.execute(f"PRAGMA table_info({sql_table})").fetchall()
    present = {row[1] for row in schema}
    fields = [name for name in _BROWSE_FIELDS[table] if name in present]
    if not fields:
        raise MigrationError("vault_table_not_readable")
    primary = [row[1] for row in sorted(schema, key=lambda row: row[5]) if row[5]]
    order = ", ".join(_identifier(name) for name in primary) if primary else "ROWID"
    total = int(conn.execute(f"SELECT count(*) FROM {sql_table}").fetchone()[0])  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
    if offset and offset >= total:
        raise MigrationError("vault_page_changed")
    select: list[str] = []
    for field in map(_identifier, fields):
        select.append(
            f"CASE WHEN typeof({field})='blob' THEN NULL ELSE substr(CAST({field} AS TEXT),1,{CELL}) END,"
            f"CASE WHEN typeof({field})='blob' OR instr(CAST({field} AS BLOB),x'00')>0 OR length(CAST({field} AS TEXT))>{CELL} THEN 1 ELSE 0 END"
        )
    rows = conn.execute(f"SELECT {','.join(select)} FROM {sql_table} ORDER BY {order} LIMIT ? OFFSET ?", (PAGE, offset)).fetchall()  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
    return {
        "table": table,
        "columns": fields,
        "fields_not_shown": len(present) - len(fields),
        "total": total,
        "offset": offset,
        "rows": [[_readable_cell(row[i], row[i + 1]) for i in range(0, len(row), 2)] for row in rows],
        "next": offset + PAGE if offset + PAGE < total else None,
        "previous": offset - PAGE if offset else None,
    }


def browse_legacy_vault(archive: Path, phrase: str, table: str, offset: int = 0, *, reviewed_digest: str) -> dict[str, object]:
    """The owner explicitly requests one page of metadata. Nothing goes to indexing, tools, or logs."""
    if not re.fullmatch(r"[a-f0-9]{64}", reviewed_digest):
        raise MigrationError("vault_review_invalid")
    if offset < 0 or offset % PAGE or offset > 2**53 - PAGE:
        raise MigrationError("vault_page_invalid")
    if table not in _BROWSE_FIELDS:
        raise MigrationError("vault_table_not_readable")
    try:
        with unlocked_legacy_vault(archive, phrase) as (source, key), _scratch_copy(source, key) as frozen:
            _check_reviewed_digest(frozen.hash, reviewed_digest)
            kind = _legacy_origin(_original_schema(frozen.conn))
            return _table_page(frozen.conn, kind, table, offset) | {"legacy_kind": kind, "database_sha256": frozen.hash}
    except sqlite3.DatabaseError:
        raise MigrationError("vault_table_unavailable") from None


NOTE_BYTES = 16_384


def _read_exact_excerpt(conn: sqlite3.Connection, row_id: int, selection: str) -> str:
    if selection == "finance_note":
        kind, table, column, refused = MONEY_DOMAIN, "notes", "body", "vault_note_unavailable"
    elif selection == "library_case":
        kind, table, column, refused = "library", "cases", "summary", "vault_case_unavailable"
    else:
        raise MigrationError("vault_table_not_readable")
    if _legacy_origin(_original_schema(conn)) != kind:
        raise MigrationError(refused)
    definition = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=? COLLATE BINARY", (table,)).fetchone()
    if definition is None or not str(definition[0]).upper().startswith("CREATE TABLE "):
        raise MigrationError(refused)
    table_q, column_q = _identifier(table), _identifier(column)
    schema = conn.execute(f"PRAGMA table_info({table_q})").fetchall()
    key = [row for row in schema if row[5]]
    if len(key) != 1 or key[0][1] != "id" or str(key[0][2]).upper() != "INTEGER" or column not in {row[1] for row in schema}:
        raise MigrationError(refused)
    row = conn.execute(
        f"SELECT CASE WHEN typeof({column_q})='text' AND length(CAST({column_q} AS BLOB)) <= ? THEN {column_q} END "  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
        f"FROM {table_q} WHERE id=? AND typeof(id)='integer'",
        (NOTE_BYTES, row_id),
    ).fetchone()
    if row is None or not isinstance(row[0], str):
        raise MigrationError(refused)
    text = row[0]
    if not text.strip() or any(unicodedata.category(char).startswith("C") and char not in "\r\n\t" for char in text):
        raise MigrationError(refused)
    return text


def _read_finance_note(conn: sqlite3.Connection, note_id: int) -> str:
    return _read_exact_excerpt(conn, note_id, "finance_note")


def read_legacy_finance_note(archive: Path, phrase: str, note_id: int, *, reviewed_digest: str) -> dict[str, object]:
    """Open one exact opted-in legacy note offline without importing, indexing or interpreting it."""
    if type(note_id) is not int or not 1 <= note_id <= 2**63 - 1:
        raise MigrationError("vault_note_invalid")
    if not re.fullmatch(r"[a-f0-9]{64}", reviewed_digest):
        raise MigrationError("vault_review_invalid")
    try:
        before = _stable_stat(archive.lstat())
        with unlocked_legacy_vault(archive, phrase) as (source, key), _scratch_copy(source, key) as frozen:
            _check_reviewed_digest(frozen.hash, reviewed_digest)
            body = _read_finance_note(frozen.conn, note_id)
            if _stable_stat(archive.lstat()) != before:
                raise MigrationError("vault_changed")
            return {"id": note_id, "body": body, "database_sha256": frozen.hash}
    except sqlite3.DatabaseError:
        raise MigrationError("vault_note_unavailable") from None
    except OSError:
        raise MigrationError("vault_unavailable") from None


def read_legacy_library_case(archive: Path, phrase: str, case_id: int, *, reviewed_digest: str) -> dict[str, object]:
    """Read only one old generated summary, never its source files, paths, or linked records."""
    if type(case_id) is not int or not 1 <= case_id <= 2**63 - 1:
        raise MigrationError("vault_case_unavailable")
    if not re.fullmatch(r"[a-f0-9]{64}", reviewed_digest):
        raise MigrationError("vault_review_invalid")
    try:
        before = _stable_stat(archive.lstat())
        with unlocked_legacy_vault(archive, phrase) as (source, key), _scratch_copy(source, key) as frozen:
            _check_reviewed_digest(frozen.hash, reviewed_digest)
            summary = _read_exact_excerpt(frozen.conn, case_id, "library_case")
            if _stable_stat(archive.lstat()) != before:
                raise MigrationError("vault_changed")
            return {"id": case_id, "body": summary, "database_sha256": frozen.hash, "archive_excerpt": "library_case"}
    except sqlite3.DatabaseError:
        raise MigrationError("vault_case_unavailable") from None
    except OSError:
        raise MigrationError("vault_unavailable") from None


_TASK_FIELDS = frozenset({"id", "title", "due", "recurrence", "done", "person_id"})
_TASK_REVIEW_TITLE_LIMIT = 120
_TASK_READ_REFUSAL = "vault_task_unavailable"


def _date_only(value: object) -> str:
    if value == "":
        return ""
    if not isinstance(value, str):
        raise MigrationError(_TASK_READ_REFUSAL)
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise MigrationError(_TASK_READ_REFUSAL)


def _require_task_table(conn: sqlite3.Connection) -> None:
    if _legacy_origin(_original_schema(conn)) != MONEY_DOMAIN:
        raise MigrationError(_TASK_READ_REFUSAL)
    definition = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='tasks' COLLATE BINARY").fetchone()
    if definition is None or not str(definition[0]).upper().startswith("CREATE TABLE "):
        raise MigrationError(_TASK_READ_REFUSAL)
    fields = conn.execute('PRAGMA table_info("tasks")').fetchall()
    key, names = [row for row in fields if row[5]], {row[1] for row in fields}
    if not _TASK_FIELDS <= names <= _TASK_FIELDS | {"created"} or len(key) != 1 or key[0][1] != "id" or str(key[0][2]).upper() != "INTEGER":
        raise MigrationError(_TASK_READ_REFUSAL)


_TASK_INPUT = """
    SELECT id, CASE WHEN typeof(title)='text' AND length(CAST(title AS BLOB))<=480 THEN title END AS title,
           CASE WHEN due IS NULL THEN '' WHEN typeof(due)='text' AND length(CAST(due AS BLOB))<=10 THEN due END AS checked_due,
           recurrence COLLATE BINARY = 'none' AS standalone, CASE WHEN typeof(done)='integer' THEN done END AS done,
           person_id IS NOT NULL AS linked_person, CASE WHEN typeof(person_id)='integer' THEN person_id END AS exact_person_id
    FROM "tasks"
"""
_TASK_PLAN_LIMIT = 10_000


def _task_mapping(row: sqlite3.Row, *, linked_ok: bool = False) -> tuple[str | None, dict[str, object]]:
    if row["linked_person"] and not linked_ok:
        return "linked_person", {}
    if row["standalone"] != 1:
        return "recurrence", {}
    title = row["title"]
    if (
        not isinstance(title, str)
        or not 1 <= len(title) <= _TASK_REVIEW_TITLE_LIMIT
        or title != title.strip()
        or any(unicodedata.category(char).startswith("C") for char in title)
    ):
        return "title", {}
    if type(row["done"]) is not int or row["done"] not in (0, 1) or type(row["id"]) is not int or row["id"] <= 0:
        return "status_or_identity", {}
    try:
        due = _date_only(row["checked_due"])
    except MigrationError:
        return "due_date_or_time", {}
    return None, {"id": row["id"], "title": title, "due_on": due, "done": bool(row["done"])}


def _task_copy_preview(conn: sqlite3.Connection, identity: int) -> dict[str, object]:
    _require_task_table(conn)
    row = conn.execute(_TASK_INPUT + " WHERE id=? AND typeof(id)='integer'", (identity,)).fetchone()
    if row is None:
        raise MigrationError(_TASK_READ_REFUSAL)
    reason, result = _task_mapping(row)
    if reason is not None:
        raise MigrationError(_TASK_READ_REFUSAL)
    return result


def _task_copy_plan(conn: sqlite3.Connection) -> dict[str, object]:
    _require_task_table(conn)
    skipped: dict[str, int] = {}
    inspected, eligible, limited = 0, 0, False
    for row in conn.execute(_TASK_INPUT + " ORDER BY id LIMIT ?", (_TASK_PLAN_LIMIT + 1,)):
        if inspected >= _TASK_PLAN_LIMIT:
            limited = True
            break
        inspected += 1
        reason, _ = _task_mapping(row)
        if reason is None:
            eligible += 1
        else:
            skipped[reason] = skipped.get(reason, 0) + 1
    return {"inspected": inspected, "eligible": eligible, "kept_in_vault": skipped, "limited": limited, "migration_performed": False}


def verify_legacy_finance_task(archive: Path, phrase: str, task_id: int, *, reviewed_digest: str) -> dict[str, object]:
    """Prove one exact copyable task from an unchanged archive; do not make a record yet."""
    if type(task_id) is not int or not 1 <= task_id <= 2**63 - 1:
        raise MigrationError(_TASK_READ_REFUSAL)
    if not re.fullmatch(r"[a-f0-9]{64}", reviewed_digest):
        raise MigrationError("vault_review_invalid")
    try:
        before = _stable_stat(archive.lstat())
        with unlocked_legacy_vault(archive, phrase) as (source, key), _scratch_copy(source, key) as frozen:
            _check_reviewed_digest(frozen.hash, reviewed_digest)
            task = _task_copy_preview(frozen.conn, task_id)
            if _stable_stat(archive.lstat()) != before:
                raise MigrationError("vault_changed")
            return task | {"database_sha256": frozen.hash}
    except sqlite3.DatabaseError:
        raise MigrationError(_TASK_READ_REFUSAL) from None
    except OSError:
        raise MigrationError("vault_unavailable") from None


def verify_legacy_finance_projects(
    archive: Path,
    phrase: str,
    selected_ids: tuple[int, ...],
    *,
    reviewed_digest: str,
    authorized: Callable[[], bool] = lambda: True,
) -> dict[str, object]:
    """Freeze and prove one exact explicitly selected group; a single unusable row refuses the entire group."""
    if (
        not 1 <= len(selected_ids) <= _PROJECT_BATCH_LIMIT
        or len(set(selected_ids)) != len(selected_ids)
        or any(type(identity) is not int or not 1 <= identity <= 2**63 - 1 for identity in selected_ids)
    ):
        raise MigrationError(_TASK_READ_REFUSAL)
    try:
        with _reviewed_original_vault(archive, phrase, reviewed_digest, authorized=authorized) as (source, key, recheck), _scratch_copy(source, key) as frozen:
            _check_reviewed_digest(frozen.hash, reviewed_digest)
            _require_task_table(frozen.conn)
            selected = []
            for identity in selected_ids:
                _retain_vault_reader(authorized)
                row = frozen.conn.execute(_TASK_INPUT + " WHERE id=? AND typeof(id)='integer'", (identity,)).fetchone()
                if row is None:
                    raise MigrationError(_TASK_READ_REFUSAL)
                reason, result = _task_mapping(row)
                if reason is not None:
                    raise MigrationError(_TASK_READ_REFUSAL)
                selected.append(result)
            recheck()
            return {"items": selected, "database_sha256": frozen.hash, "migration_performed": False}
    except sqlite3.DatabaseError:
        raise MigrationError(_TASK_READ_REFUSAL) from None


_PROJECT_BATCH_LIMIT = 20


_COMMITMENT_REFUSED = "vault_commitment_unavailable"


def _linked_task_copy_preview(conn: sqlite3.Connection, identity: int) -> dict[str, object]:
    _require_task_table(conn)
    if not _case_table(conn, "people", {"name"}):
        raise MigrationError(_COMMITMENT_REFUSED)
    row = conn.execute(_TASK_INPUT + " WHERE id=? AND typeof(id)='integer'", (identity,)).fetchone()
    if row is None or type(row["exact_person_id"]) is not int or row["exact_person_id"] <= 0:
        raise MigrationError(_COMMITMENT_REFUSED)
    reason, result = _task_mapping(row, linked_ok=True)
    if reason is not None:
        raise MigrationError(_COMMITMENT_REFUSED)
    linked = conn.execute(
        "SELECT CASE WHEN typeof(name)='text' AND length(CAST(name AS BLOB)) <= 480 THEN name END FROM people WHERE id=?",
        (row["exact_person_id"],),
    ).fetchone()
    name = linked[0] if linked else None
    if (
        not isinstance(name, str)
        or not 1 <= len(name) <= _TASK_REVIEW_TITLE_LIMIT
        or name != name.strip()
        or any(unicodedata.category(char).startswith("C") for char in name)
    ):
        raise MigrationError(_COMMITMENT_REFUSED)
    return result | {"person_id": row["exact_person_id"], "person": name}


def verify_legacy_finance_commitment(archive: Path, phrase: str, task_id: int, *, reviewed_digest: str) -> dict[str, object]:
    """Read one exact linked task and display name without a contact address, credentials or side effects."""
    if type(task_id) is not int or not 1 <= task_id <= 2**63 - 1:
        raise MigrationError(_COMMITMENT_REFUSED)
    if not re.fullmatch(r"[a-f0-9]{64}", reviewed_digest):
        raise MigrationError("vault_review_invalid")
    try:
        before = _stable_stat(archive.lstat())
        with unlocked_legacy_vault(archive, phrase) as (source, key), _scratch_copy(source, key) as frozen:
            _check_reviewed_digest(frozen.hash, reviewed_digest)
            commitment = _linked_task_copy_preview(frozen.conn, task_id)
            if _stable_stat(archive.lstat()) != before:
                raise MigrationError("vault_changed")
            return commitment | {"database_sha256": frozen.hash}
    except sqlite3.DatabaseError:
        raise MigrationError(_COMMITMENT_REFUSED) from None
    except OSError:
        raise MigrationError("vault_unavailable") from None


_EVENT_FIELDS = {"id", "name", "main", "starts", "ends", "confirmed"}
_EVENT_WIRE_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-][0-9]{2}:[0-9]{2})\Z")
_EVENT_REFUSED = "vault_event_unavailable"


def _event_copy_preview(conn: sqlite3.Connection, identity: int) -> dict[str, object]:
    if _legacy_origin(_original_schema(conn)) != MONEY_DOMAIN:
        raise MigrationError(_EVENT_REFUSED)
    definition = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='events' COLLATE BINARY").fetchone()
    if definition is None or not str(definition[0]).upper().startswith("CREATE TABLE "):
        raise MigrationError(_EVENT_REFUSED)
    schema = conn.execute('PRAGMA table_info("events")').fetchall()
    key, fields = [row for row in schema if row[5]], {row[1] for row in schema}
    if not _EVENT_FIELDS <= fields <= _EVENT_FIELDS | {"created"} or len(key) != 1 or key[0][1] != "id" or str(key[0][2]).upper() != "INTEGER":
        raise MigrationError(_EVENT_REFUSED)
    row = conn.execute(
        "SELECT id,main,CASE WHEN length(CAST(name AS BLOB))<=480 THEN name END AS name,"
        "CASE WHEN length(CAST(starts AS BLOB))<=25 THEN starts END AS starts,"
        "CASE WHEN length(CAST(ends AS BLOB))<=25 THEN ends END AS ends "
        "FROM events WHERE id=? AND typeof(confirmed)='integer' AND confirmed=1",
        (identity,),
    ).fetchone()
    if row is None or row["main"] not in {"sports", "events"}:
        raise MigrationError(_EVENT_REFUSED)
    name, start, end = row["name"], row["starts"], row["ends"]
    if (
        not isinstance(name, str)
        or not 1 <= len(name) <= _TASK_REVIEW_TITLE_LIMIT
        or name != name.strip()
        or any(unicodedata.category(char).startswith("C") for char in name)
        or not all(isinstance(value, str) and _EVENT_WIRE_TIME.fullmatch(value) and not value.endswith("-00:00") for value in (start, end))
    ):
        raise MigrationError(_EVENT_REFUSED)
    try:
        if datetime.fromisoformat(end) <= datetime.fromisoformat(start):
            raise MigrationError(_EVENT_REFUSED)
    except ValueError:
        raise MigrationError(_EVENT_REFUSED) from None
    return {"id": identity, "title": name, "starts": start, "ends": end, "group": row["main"]}


def verify_legacy_finance_event(archive: Path, phrase: str, event_id: int, *, reviewed_digest: str) -> dict[str, object]:
    """Only whole, confirmed legacy sports/event records with exact timed starts and ends."""
    if type(event_id) is not int or not 1 <= event_id <= 2**63 - 1:
        raise MigrationError(_EVENT_REFUSED)
    if not re.fullmatch(r"[a-f0-9]{64}", reviewed_digest):
        raise MigrationError("vault_review_invalid")
    try:
        before = _stable_stat(archive.lstat())
        with unlocked_legacy_vault(archive, phrase) as (source, key), _scratch_copy(source, key) as frozen:
            _check_reviewed_digest(frozen.hash, reviewed_digest)
            event = _event_copy_preview(frozen.conn, event_id)
            if _stable_stat(archive.lstat()) != before:
                raise MigrationError("vault_changed")
            return event | {"database_sha256": frozen.hash}
    except sqlite3.DatabaseError:
        raise MigrationError(_EVENT_REFUSED) from None
    except OSError:
        raise MigrationError("vault_unavailable") from None


# Search ordinary owner-facing labels, not generated summaries, bodies, file paths or sensitive keys.
_SEARCH_LABELS = {
    _LIBRARY_TABLE: ("title", "name"),
    "cases": ("title", "label"),
    "notes": ("title",),
    "tasks": ("title",),
    "people": ("name",),
    "important_dates": ("label",),
    "events": ("name",),
    "finance_docs": ("title",),
    "goals": ("name",),
    "holdings": ("name",),
}
_SEARCH_MAX_ROWS = 10_000
_SEARCH_MAX_HITS = 40
_SEARCH_QUERY_CHARS = 100


def _search_private_label(value: object, *, field: str) -> str | None:
    # The SQL read already refuses anything over 4 * CELL bytes; the same bound applies here, so a label is never dropped silently.
    if not isinstance(value, str) or not 1 <= len(value) <= 4 * CELL:
        return None
    if not value.strip() or any(unicodedata.category(char).startswith("C") for char in value):
        return None
    if field == "name" and ("/" in value or "\\" in value):
        return None
    return value


def _legacy_title_search(conn: sqlite3.Connection, kind: str, table: str, query: str) -> dict[str, object]:
    if table not in _BROWSE_BY_KIND[kind] or table not in _SEARCH_LABELS:
        raise MigrationError("vault_title_search_unavailable")
    definition = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=? COLLATE BINARY", (table,)).fetchone()
    if definition is None or not str(definition[0]).upper().startswith("CREATE TABLE "):
        raise MigrationError("vault_title_search_unavailable")
    table_q = _identifier(table)
    schema = conn.execute(f"PRAGMA table_info({table_q})").fetchall()
    primary, fields = [row for row in schema if row[5]], {row[1] for row in schema}
    labels = [field for field in _SEARCH_LABELS[table] if field in fields]
    primary_name, primary_type = ("sha256", "TEXT") if table == "finance_docs" else ("id", "INTEGER")
    if len(primary) != 1 or primary[0][1] != primary_name or str(primary[0][2]).upper() != primary_type or not labels:
        raise MigrationError("vault_title_search_unavailable")
    order = _identifier(primary_name)
    if table == "finance_docs" and conn.execute(f"SELECT 1 FROM {table_q} WHERE {order} IS NULL LIMIT 1").fetchone():  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
        # A nullable SQLite TEXT primary key can share an indistinguishable sort position. Don't guess its browse page.
        raise MigrationError("vault_title_search_unavailable")
    select = ", ".join(f"CASE WHEN typeof({name})='text' AND length(CAST({name} AS BLOB)) <= {4 * CELL} THEN {name} END" for name in map(_identifier, labels))
    rows = conn.execute(f"SELECT {select} FROM {table_q} ORDER BY {order} LIMIT ?", (_SEARCH_MAX_ROWS + 1,))  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
    return _matching_archive_titles(rows, labels, query)


def _matching_archive_titles(rows: Iterator[sqlite3.Row], labels: list[str], query: str) -> dict[str, object]:
    matches: list[dict[str, object]] = []
    examined, partial = 0, False
    for position, row in enumerate(rows):
        if position == _SEARCH_MAX_ROWS:
            partial = True
            break
        examined += 1
        for field, raw in zip(labels, row, strict=True):
            value = _search_private_label(raw, field=field)
            if value is not None and query in unicodedata.normalize("NFC", value).casefold():
                if len(matches) >= _SEARCH_MAX_HITS:
                    partial = True
                    break
                matches.append({"row": position + 1, "offset": (position // PAGE) * PAGE, "label": value})
                break
        if partial:
            break
    return {"found": matches, "examined": examined, "partial": partial}


def search_legacy_vault_titles(archive: Path, phrase: str, table: str, title: str, *, reviewed_digest: str) -> dict[str, object]:
    """Find the matching page within a bounded set of exact, private catalogue labels."""
    title = title.strip()
    if not 1 <= len(title) <= _SEARCH_QUERY_CHARS or any(unicodedata.category(char).startswith("C") for char in title):
        raise MigrationError("vault_title_search_unavailable")
    if not re.fullmatch(r"[a-f0-9]{64}", reviewed_digest):
        raise MigrationError("vault_review_invalid")
    if table not in _SEARCH_LABELS:
        raise MigrationError("vault_title_search_unavailable")
    query = unicodedata.normalize("NFC", title).casefold()
    try:
        before = _stable_stat(archive.lstat())
        with unlocked_legacy_vault(archive, phrase) as (source, key), _scratch_copy(source, key) as frozen:
            _check_reviewed_digest(frozen.hash, reviewed_digest)
            kind = _legacy_origin(_original_schema(frozen.conn))
            matches = _legacy_title_search(frozen.conn, kind, table, query)
            if _stable_stat(archive.lstat()) != before:
                raise MigrationError("vault_changed")
            return matches | {"table": table, "legacy_kind": kind, "database_sha256": frozen.hash}
    except sqlite3.DatabaseError:
        raise MigrationError("vault_title_search_unavailable") from None
    except OSError:
        raise MigrationError("vault_unavailable") from None


def preview_legacy_finance_task_plan(archive: Path, phrase: str, *, reviewed_digest: str) -> dict[str, object]:
    """Describe only copy compatibility and counts, never task titles or original paths."""
    if not re.fullmatch(r"[a-f0-9]{64}", reviewed_digest):
        raise MigrationError("vault_review_invalid")
    try:
        before = _stable_stat(archive.lstat())
        with unlocked_legacy_vault(archive, phrase) as (source, key), _scratch_copy(source, key) as frozen:
            _check_reviewed_digest(frozen.hash, reviewed_digest)
            report = _task_copy_plan(frozen.conn)
            if _stable_stat(archive.lstat()) != before:
                raise MigrationError("vault_changed")
            return report | {"database_sha256": frozen.hash}
    except sqlite3.DatabaseError:
        raise MigrationError(_TASK_READ_REFUSAL) from None
    except OSError:
        raise MigrationError("vault_unavailable") from None


@contextmanager
def _reviewed_original_vault(
    archive: Path,
    phrase: str,
    reviewed_database: str,
    *,
    authorized: Callable[[], bool] = lambda: True,
) -> Iterator[tuple[Path, str | None, Callable[[], None]]]:
    if not re.fullmatch(r"[a-f0-9]{64}", reviewed_database):
        raise MigrationError("vault_review_invalid")
    _retain_vault_reader(authorized)
    try:
        before = _stable_stat(archive.lstat())

        def recheck() -> None:
            _retain_vault_reader(authorized)
            if _stable_stat(archive.lstat()) != before:
                raise MigrationError("vault_changed")

        with unlocked_legacy_vault(archive, phrase, authorized=authorized) as (source, key):
            _verify_original_export(source, reviewed_database)
            recheck()
            yield source, key, recheck
    except OSError:
        raise MigrationError("vault_unavailable") from None


def check_vault_originals(
    archive: Path,
    phrase: str,
    reviewed_database: str,
    originals: tuple[Path, ...],
    area: str = "",
) -> dict[str, object]:
    """Compare only owner-selected originals to the exact catalogue inside a sealed vault."""
    with _reviewed_original_vault(archive, phrase, reviewed_database) as (source, key, recheck):
        report = check_legacy_batch(source, originals, area, key)
        recheck()
        return report


def recover_vault_originals(  # noqa: PLR0913 - independent archive and complete per-file review bindings
    archive: Path,
    phrase: str,
    originals: tuple[Path, ...],
    destination: Path,
    area: str = "",
    *,
    reviewed_database: str,
    reviewed_files: str,
    as_folder: bool,
) -> int:
    """Recheck the sealed catalogue and previously matched file set before one no-overwrite publication."""
    recover = recover_legacy_folder if as_folder else recover_legacy_batch
    with _reviewed_original_vault(archive, phrase, reviewed_database) as (source, key, recheck):
        return recover(source, originals, destination, area, key, reviewed_digest=reviewed_files, before_publish=recheck)


_CASE_RECOVERY_REFUSED = "vault_case_originals_unavailable"


def _case_table(conn: sqlite3.Connection, name: str, required: set[str]) -> bool:
    definition = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=? COLLATE BINARY", (name,)).fetchone()
    if definition is None or not str(definition[0]).upper().startswith("CREATE TABLE "):
        return False
    schema = conn.execute(f"PRAGMA table_info({_identifier(name)})").fetchall()
    key = [row for row in schema if row[5]]
    return len(key) == 1 and key[0][1] == "id" and str(key[0][2]).upper() == "INTEGER" and required <= {row[1] for row in schema}


def _library_case_hashes(conn: sqlite3.Connection, case_id: int) -> dict[str, tuple[str, str]]:
    if _legacy_origin(_original_schema(conn)) != "library" or type(case_id) is not int or not 1 <= case_id <= 2**63 - 1:
        raise MigrationError(_CASE_RECOVERY_REFUSED)
    if not _case_table(conn, "cases", {"input_hash", "members"}) or not _case_table(conn, _LIBRARY_TABLE, {"sha256", "kind", "area"}):
        raise MigrationError(_CASE_RECOVERY_REFUSED)
    row = conn.execute(
        "SELECT input_hash, CASE WHEN length(CAST(members AS BLOB)) <= 4096 THEN members END FROM cases WHERE id=? AND typeof(id)='integer'",
        (case_id,),
    ).fetchone()
    if row is None or not isinstance(row[0], str) or not re.fullmatch(r"[a-f0-9]{20}", row[0]) or not isinstance(row[1], str):
        raise MigrationError(_CASE_RECOVERY_REFUSED)
    try:
        member_ids = json.loads(row[1])
    except (ValueError, RecursionError):
        raise MigrationError(_CASE_RECOVERY_REFUSED) from None
    if (
        not isinstance(member_ids, list)
        or not 1 <= len(member_ids) <= _MAX_RECOVERY_BATCH_ENTRIES
        or any(type(member) is not int or not 1 <= member <= 2**63 - 1 for member in member_ids)
        or len(set(member_ids)) != len(member_ids)
    ):
        raise MigrationError(_CASE_RECOVERY_REFUSED)
    return _validate_library_case_members(conn, member_ids, row[0])


def _validate_library_case_members(conn: sqlite3.Connection, member_ids: list[int], binding: str) -> dict[str, tuple[str, str]]:
    marks = ",".join("?" for _ in member_ids)
    rows = conn.execute(f"SELECT id,sha256,kind,area FROM {_identifier(_LIBRARY_TABLE)} WHERE id IN ({marks})", member_ids).fetchall()  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
    if len(rows) != len(member_ids):
        raise MigrationError(_CASE_RECOVERY_REFUSED)
    by_id: dict[int, str] = {}
    originals: dict[str, tuple[str, str]] = {}
    for identity, digest, kind, area in rows:
        if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest) or not isinstance(kind, str) or kind.casefold() == "email":
            raise MigrationError(_CASE_RECOVERY_REFUSED)
        if not isinstance(area, str):
            raise MigrationError(_CASE_RECOVERY_REFUSED)
        by_id[identity] = digest
        originals[digest] = (area, kind)
    if set(by_id) != set(member_ids):
        raise MigrationError(_CASE_RECOVERY_REFUSED)
    ordered = "".join(f"{member}:{by_id[member]}" for member in member_ids)
    if len(originals) != len(member_ids) or hashlib.sha256(ordered.encode("ascii")).hexdigest()[:20] != binding:
        raise MigrationError(_CASE_RECOVERY_REFUSED)
    return originals


def verify_legacy_library_project(
    archive: Path,
    phrase: str,
    case_id: int,
    *,
    reviewed_digest: str,
    authorized: Callable[[], bool] = lambda: True,
) -> dict[str, object]:
    """Inventory a reviewed file-backed case, without reading its generated summary or paths."""
    try:
        with _reviewed_original_vault(archive, phrase, reviewed_digest, authorized=authorized) as (source, key, recheck), _scratch_copy(source, key) as frozen:
            _check_reviewed_digest(frozen.hash, reviewed_digest)
            originals = _library_case_hashes(frozen.conn, case_id)
            recheck()
            return {"case_id": case_id, "database_sha256": frozen.hash, "catalogue_members": len(originals)}
    except sqlite3.DatabaseError:
        raise MigrationError(_CASE_RECOVERY_REFUSED) from None
    except OSError:
        raise MigrationError("vault_unavailable") from None


def _case_originals_plan(source: Path, key: str | None, case_id: int, originals: tuple[Path, ...]) -> tuple[dict[str, object], tuple[str, ...]]:
    try:
        with _scratch_copy(source, key) as frozen:
            required = _library_case_hashes(frozen.conn, case_id)
            result, areas = _plan_frozen_case(frozen, originals, required)
        _verify_original_export(source, frozen.hash)
    except sqlite3.DatabaseError:
        raise MigrationError(_CASE_RECOVERY_REFUSED) from None
    return result | {"required_count": len(required), "case_id": case_id}, areas


def _case_review_receipt(case_id: int, file_review: str) -> str:
    return hashlib.sha256(f"atlas-library-case-recovery-v1:{case_id}:{file_review}".encode("ascii")).hexdigest()


def check_vault_case_originals(archive: Path, phrase: str, reviewed_database: str, case_id: int, originals: tuple[Path, ...]) -> dict[str, object]:
    """Inventory one exact case and prove the selected originals are the entire case, not just files from the same vault."""
    with _reviewed_original_vault(archive, phrase, reviewed_database) as (source, key, recheck):
        report, _ = _case_originals_plan(source, key, case_id, originals)
        receipt = report.get("review_sha256")
        if isinstance(receipt, str):
            report["review_sha256"] = _case_review_receipt(case_id, receipt)
        recheck()
        return report


def recover_vault_case_originals(  # noqa: PLR0913 - independent archive and complete per-file review bindings
    archive: Path,
    phrase: str,
    case_id: int,
    originals: tuple[Path, ...],
    destination: Path,
    *,
    reviewed_database: str,
    reviewed_files: str,
    as_folder: bool,
) -> int:
    """Recover one complete checked case as a single private folder or ZIP; never trust an archive path or restore grants."""
    if not re.fullmatch(r"[a-f0-9]{64}", reviewed_files):  # checked first: compare_digest raises TypeError on a non-ASCII str
        raise MigrationError("reviewed_recovery_changed")
    recover = recover_legacy_folder if as_folder else recover_legacy_batch
    with _reviewed_original_vault(archive, phrase, reviewed_database) as (source, key, recheck):
        report, areas = _case_originals_plan(source, key, case_id, originals)
        receipt = report.get("review_sha256")
        if not isinstance(receipt, str) or not secrets.compare_digest(_case_review_receipt(case_id, receipt), reviewed_files):
            raise MigrationError("reviewed_recovery_changed")
        return recover(source, originals, destination, areas, key, reviewed_digest=receipt, before_publish=recheck)


_MEDIA_LABEL_REFUSED = "vault_media_labels_unavailable"
_MEDIA_MAX_DIMENSION = 100_000


def _camera_date(raw: object, source: object) -> str | None:
    if type(source) is not int or source != 1 or not isinstance(raw, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", raw):
        return None
    try:
        return datetime.fromisoformat(raw).isoformat()
    except ValueError:
        return None


def _media_label(db: sqlite3.Connection, digest: str, length: int, position: int, *, has_flags: bool) -> dict[str, object]:
    rows = db.execute(
        "SELECT id, width, height, taken_exif, CASE WHEN length(CAST(taken_at AS BLOB))=19 THEN taken_at END "
        "FROM items WHERE sha256=? COLLATE BINARY AND size=? AND typeof(size)='integer' AND kind IN ('photo','image') LIMIT 2",
        (digest, length),
    ).fetchall()
    if len(rows) != 1:
        raise MigrationError(_MEDIA_LABEL_REFUSED)
    identity, width, height, camera, date_text = rows[0]
    label: dict[str, object] = {"position": position, "sha256": digest, "size_bytes": length}
    if all(type(value) is int and 1 <= value <= _MEDIA_MAX_DIMENSION for value in (width, height)):
        label["legacy_dimensions"] = {"width": width, "height": height}
    taken = _camera_date(date_text, camera)
    if taken is not None:
        label["legacy_camera_time"] = {"local_datetime": taken, "time_zone": "unknown"}
    if has_flags:
        rows = db.execute("SELECT status FROM flags WHERE item_id=? AND status IN ('ok','defect') LIMIT 2", (identity,)).fetchall()
        if len(rows) == 1:
            label["legacy_quality_decision"] = rows[0][0]
    return label


def _media_flags_present(db: sqlite3.Connection) -> bool:
    row = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='flags' COLLATE BINARY").fetchone()
    if row is None or not str(row[0]).upper().startswith("CREATE TABLE "):
        return False
    return {"item_id", "status"} <= {column[1] for column in db.execute('PRAGMA table_info("flags")')}


def _photo_labels(db: sqlite3.Connection, members: dict[str, tuple[str, int]]) -> list[dict[str, object]]:
    columns = _original_schema(db)
    if _legacy_origin(columns) not in {"images", "aperture"} or not {"width", "height", "taken_at", "taken_exif"} <= columns.get("items", set()):
        raise MigrationError(_MEDIA_LABEL_REFUSED)
    has_flags = _media_flags_present(db)
    return [_media_label(db, digest, length, position, has_flags=has_flags) for position, (digest, length) in enumerate(members.values(), 1)]


def _photo_bundle_metadata(db: sqlite3.Connection, members: dict[str, tuple[str, int]]) -> bytes:
    if len(set(members.values())) != len(members):
        raise MigrationError("duplicate_recovery_original")
    labels = _photo_labels(db, members)
    # Exact safe archive leaf (never an old path), position and digest bind each label to an original.
    entries = [label | {"archive_member": name} for name, label in zip(members, labels, strict=True)]
    return (json.dumps({"format": "atlas-legacy-photo-bundle-v1", "items": entries}, ensure_ascii=True, indent=2) + "\n").encode("ascii")


def recover_vault_photo_bundle(
    archive: Path,
    phrase: str,
    originals: tuple[Path, ...],
    destination: Path,
    *,
    reviewed_database: str,
    reviewed_files: str,
    as_folder: bool = False,
) -> int:
    """Publish all checked photo bytes and their private labels together or neither."""
    with _reviewed_original_vault(archive, phrase, reviewed_database) as (source, key, recheck):
        recover = recover_legacy_folder if as_folder else recover_legacy_batch
        return recover(source, originals, destination, "", key, reviewed_digest=reviewed_files, before_publish=recheck, manifest=_photo_bundle_metadata)


def _checked_media_labels(source: Path, key: str | None, originals: tuple[Path, ...], reviewed: str) -> list[dict[str, object]]:
    _validate_recovery_selection(originals, "")
    try:
        with _scratch_copy(source, key) as frozen:
            rows, expected = _check_recovery_selection(frozen.conn, originals, "")
            if len(rows) != len(expected) or not secrets.compare_digest(_recovery_review_digest(frozen.hash, "", expected), reviewed):
                raise MigrationError("reviewed_recovery_changed")
            labels = _photo_labels(frozen.conn, expected)
        _verify_original_export(source, frozen.hash)
        return labels
    except sqlite3.DatabaseError:
        raise MigrationError(_MEDIA_LABEL_REFUSED) from None


def export_vault_media_labels(
    archive: Path,
    phrase: str,
    originals: tuple[Path, ...],
    destination: Path,
    *,
    reviewed_database: str,
    reviewed_files: str,
) -> int:
    """Write a private, versioned technical sidecar for exactly the previously checked original photos."""
    if destination.suffix.lower() != ".json" or not re.fullmatch(r"[a-f0-9]{64}", reviewed_files):
        raise MigrationError(_MEDIA_LABEL_REFUSED)
    with _reviewed_original_vault(archive, phrase, reviewed_database) as (source, key, recheck):
        labels = _checked_media_labels(source, key, originals, reviewed_files)
        with _recovery_destination(destination) as (target, parent), tempfile.TemporaryDirectory(prefix=".atlas-media-", dir=target.parent) as scratch:
            staged = Path(scratch) / "media-metadata.json"
            fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump({"format": "atlas-legacy-photo-metadata-v1", "items": labels}, file, ensure_ascii=True, indent=2)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
            recheck()
            _publish_recovery(staged, target, parent)
            os.fsync(parent)
        return len(labels)


# ---------- reusing the earlier app's photo index (PRD-P10) ----------

NEWEST_VERSION = 15  # the last schema version the old app released
_FORMAT = "atlas-legacy-photos-1"
SEARCH_LIMIT = 500

_ITEM_COLUMNS = ("id", "path", "rel_path", "kind", "size", "mtime", "missing")
_OPTIONAL_ITEM_COLUMNS = ("taken_at", "camera", "lens", "place", "gps_lat", "gps_lon", "sha256")
# table: (the schema version that created it, the columns read)
_TABLES = {
    "items": (1, _ITEM_COLUMNS),
    "people": (1, ("id", "name", "hidden")),
    "faces": (1, ("item_id", "person_id")),
    "captions": (5, ("item_id", "caption")),
    "photo_labels": (8, ("item_id", "label")),
    "photo_text": (8, ("item_id", "text")),
}
# what becomes a note about a photo: kind, the table it needs, and (item id, text) rows from the old catalogue
_NOTES = {
    "label": ("photo_labels", "SELECT item_id, label FROM photo_labels"),
    "text": ("photo_text", "SELECT item_id, text FROM photo_text"),
    "caption": ("captions", "SELECT item_id, caption FROM captions"),
    "search_text": ("fts_content", "SELECT id, c0 FROM fts_content"),  # the old full-text table's own rows (recognised text and captions)
    "person": (
        "people",
        "SELECT DISTINCT f.item_id, p.name FROM faces f JOIN people p ON p.id = f.person_id WHERE p.hidden = 0 AND p.name IS NOT NULL AND p.name <> ''",
    ),
}
_REASONS = {
    "missing_source": "The selected file could not be read. Is the drive connected?",
    "source_has_pending_journal": "The old index has unfinished changes in a side file (-wal or -journal). Close the old app so it can finish, then try again.",
    "original_changed": "The old index changed while it was being read. Close the old app, then try again.",
    "not_a_database": "The selected file is not a readable, unencrypted SQLite database.",
}
_UNCHANGED = " The old index and the photos were not changed."

_SCHEMA = (
    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE items (id INTEGER PRIMARY KEY, path TEXT NOT NULL, rel_path TEXT NOT NULL, kind TEXT NOT NULL, size INTEGER, mtime REAL,"
    " missing INTEGER NOT NULL, taken_at TEXT, camera TEXT, lens TEXT, place TEXT, gps_lat REAL, gps_lon REAL, sha256 TEXT, haystack TEXT NOT NULL)",
    "CREATE TABLE notes (item_id INTEGER NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL)",
    "CREATE INDEX notes_item ON notes(item_id)",
)


class LegacyPhotoIndexError(Exception):
    """`code` names the refusal; `reason` says it in plain words."""

    def __init__(self, code: str, reason: str) -> None:
        super().__init__(code)
        self.code = code
        self.reason = reason + _UNCHANGED


@dataclass(frozen=True)
class Inspection:
    location: Path
    compatible: bool
    reason: str  # empty when compatible
    version: int | None = None
    counts: dict[str, int] = dataclass_field(default_factory=dict)  # rows in each table that is read


@dataclass(frozen=True)
class ImportReport:
    source_sha256: str
    version: int
    photos: int
    missing: int  # photos the old app had already marked as gone
    imported: dict[str, int]  # notes carried, per kind
    skipped: dict[str, int]  # rows left behind per kind: no such photo, or no readable text


def _refused(code: str) -> LegacyPhotoIndexError:
    return LegacyPhotoIndexError(code, _REASONS.get(code, "The old index could not be read."))


def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in db.execute("SELECT * FROM pragma_table_info(?)", (table,))}


def _check(db: sqlite3.Connection) -> tuple[int, dict[str, int]]:
    """The schema version and row counts of a catalogue this reader understands; a refusal says what is wrong otherwise."""
    tables = _tables(db)  # ordinary tables only (never a view), read with query_only on and the schema untrusted
    version = int(db.execute("PRAGMA user_version").fetchone()[0])
    if "items" not in tables or version < 1:
        raise LegacyPhotoIndexError("not_a_photo_index", "This database is not an Aperture photo index.")
    if version > NEWEST_VERSION:
        raise LegacyPhotoIndexError("newer_version", f"This index uses schema version {version}; Atlas reads versions 1 to {NEWEST_VERSION}.")
    for table, (since, wanted) in _TABLES.items():
        if version < since:
            continue
        if table not in tables or not set(wanted) <= _columns(db, table):
            raise LegacyPhotoIndexError("damaged_schema", f"This index says it is version {version} but its {table} table is missing or incomplete.")
    if "fts_content" in tables and not {"id", "c0"} <= _columns(db, "fts_content"):
        raise LegacyPhotoIndexError("damaged_schema", "The full-text table of this index has an unknown layout.")
    return version, {name: count for name, count in tables.items() if name in _TABLES or name == "fts_content"}


@contextmanager
def _catalogue(source: Path) -> Iterator[tuple[sqlite3.Connection, str]]:
    """A scratch copy of the selected catalogue; on leaving, the original must still be byte for byte what was copied."""
    try:
        with _scratch_copy(source, None) as frozen:
            yield frozen.conn, frozen.hash
        _verify_original_export(source, frozen.hash)
    except MigrationError as error:
        raise _refused(str(error)) from None
    except sqlite3.DatabaseError:
        raise _refused("not_a_database") from None


def inspect_legacy_photo_index(source: Path) -> Inspection:
    """Version, location and compatibility of the one catalogue the owner selected. Writes nothing."""
    try:
        with _catalogue(source) as (db, _):
            version, counts = _check(db)
    except LegacyPhotoIndexError as error:
        return Inspection(source, False, error.reason)
    return Inspection(source, True, "", version, counts)


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _copy(old: sqlite3.Connection, new: sqlite3.Connection) -> tuple[dict[str, int], dict[str, int]]:
    """Copy every photo row and note; returns the notes carried and left behind, per kind."""
    present = _columns(old, "items")
    wanted = _ITEM_COLUMNS + _OPTIONAL_ITEM_COLUMNS
    select = ", ".join(name if name in present else f"NULL AS {name}" for name in wanted)
    haystacks: dict[int, list[str]] = {}
    for row in old.execute(f"SELECT {select} FROM items"):  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
        item = dict(zip(wanted, row, strict=True))
        for name in ("path", "rel_path", "kind"):
            item[name] = _text(item[name])
        haystacks[item["id"]] = [item["rel_path"], *(_text(item[name]) for name in ("camera", "lens", "place", "taken_at"))]
        new.execute(f"INSERT INTO items VALUES ({', '.join('?' * (len(wanted) + 1))})", (*(item[name] for name in wanted), ""))  # nosec B608 - only "?" marks are formatted in
    imported: dict[str, int] = {}
    skipped: dict[str, int] = {}
    tables = _tables(old)
    for kind, (table, query) in _NOTES.items():
        imported[kind] = skipped[kind] = 0
        if table not in tables:
            continue
        for item_id, value in old.execute(query):
            text = _text(value).strip()
            if item_id in haystacks and text:
                haystacks[item_id].append(text)
                new.execute("INSERT INTO notes VALUES (?, ?, ?)", (item_id, kind, text))
                imported[kind] += 1
            else:
                skipped[kind] += 1
    new.executemany("UPDATE items SET haystack=? WHERE id=?", [("\n".join(parts).lower(), item_id) for item_id, parts in haystacks.items()])
    return imported, skipped


def _reconcile(old: sqlite3.Connection, new: sqlite3.Connection, imported: dict[str, int], skipped: dict[str, int]) -> tuple[int, int]:
    """Count both sides independently: every old row is in the new catalogue or counted as left behind. Returns (photos, missing)."""
    count = "SELECT count(*), coalesce(sum(missing <> 0), 0) FROM items"
    before, after = tuple(old.execute(count).fetchone()), tuple(new.execute(count).fetchone())
    agreed = before == after
    tables = _tables(old)
    for kind, (table, query) in _NOTES.items():
        rows = old.execute(f"SELECT count(*) FROM ({query})").fetchone()[0] if table in tables else 0  # nosec B608 - fixed queries above
        stored = new.execute("SELECT count(*) FROM notes WHERE kind=?", (kind,)).fetchone()[0]
        agreed = agreed and stored == imported[kind] and stored + skipped[kind] == rows
    if not agreed:
        raise LegacyPhotoIndexError("counts_differ", "The imported counts did not match the old index, so nothing was kept.")
    return int(after[0]), int(after[1])


@contextmanager
def _imported(destination: Path, key: str) -> Iterator[sqlite3.Connection]:
    """An imported catalogue, opened only if it is one this module made with this key."""
    if not key or destination.is_symlink() or not destination.is_file():
        raise LegacyPhotoIndexError("no_imported_index", "There is no imported photo index at that place.")
    db = None
    try:
        db = connect(destination, key)
        row = db.execute("SELECT value FROM meta WHERE key='format'").fetchone()
    except Exception:  # noqa: BLE001  (a wrong key, a plain database or any other file: the same refusal, without its error text)
        row = None
    try:
        if db is None or row is None or row[0] != _FORMAT:
            raise LegacyPhotoIndexError("not_an_imported_index", "That file is not a photo index Atlas imported with this key.")
        yield db
    finally:
        if db is not None:
            db.close()


def import_legacy_photo_index(source: Path, destination: Path, key: str) -> ImportReport:
    """Import the selected catalogue into an encrypted catalogue at `destination`. A failure leaves an earlier import as it was."""
    if not key:
        raise LegacyPhotoIndexError("key_required", "The imported index is stored encrypted and needs its key.")
    if destination.is_symlink() or destination.resolve().is_relative_to(source.resolve().parent):
        raise LegacyPhotoIndexError("unsafe_destination", "The imported index must be kept apart from the old index's own folder.")
    if destination.exists():
        with _imported(destination, key):
            pass  # only an earlier import may be replaced
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".atlas-import-", dir=destination.parent) as aside:
        staged = Path(aside) / "index.db"
        with _catalogue(source) as (old, digest):
            version, _ = _check(old)
            try:
                new = connect(staged, key)
            except EncryptionError:
                raise LegacyPhotoIndexError("encryption_unavailable", "Encrypted storage is not available, so nothing was imported.") from None
            try:
                for statement in _SCHEMA:
                    new.execute(statement)
                imported, skipped = _copy(old, new)
                photos, missing = _reconcile(old, new, imported, skipped)
                new.executemany("INSERT INTO meta VALUES (?, ?)", [("format", _FORMAT), ("source_sha256", digest), ("source_version", str(version))])
                new.commit()
            finally:
                new.close()
        os.replace(staged, destination)  # reached only after the original was checked unchanged
    return ImportReport(digest, version, photos, missing, imported, skipped)


def search_imported_photos(destination: Path, key: str, query: str, *, limit: int = SEARCH_LIMIT) -> dict[str, Any]:
    """Photos whose recorded details contain every word (case-insensitive substrings). `total` counts every match, also past `limit`."""
    words = query.lower().split()
    with _imported(destination, key) as db:
        if not words:
            return {"total": 0, "hits": []}
        where = " AND ".join("instr(haystack, ?) > 0" for _ in words)
        total = db.execute(f"SELECT count(*) FROM items WHERE {where}", words).fetchone()[0]  # nosec B608 - fixed clauses; values are bound
        rows = db.execute(
            f"SELECT rel_path, kind, taken_at, place, missing FROM items WHERE {where} ORDER BY taken_at DESC, id DESC LIMIT ?",  # nosec B608 - fixed clauses; values are bound
            [*words, max(0, min(limit, SEARCH_LIMIT))],
        ).fetchall()
    hits = [{"rel_path": r[0], "kind": r[1], "taken_at": r[2], "place": r[3], "missing": bool(r[4])} for r in rows]
    return {"total": int(total), "hits": hits}


def remove_imported_photo_index(destination: Path, key: str) -> None:
    """Undo an import: delete the new catalogue, and only a file that is one."""
    with _imported(destination, key):
        pass
    destination.unlink()
