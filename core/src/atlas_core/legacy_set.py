"""Private multi-catalogue custody without enabling any source or changing older data."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from .legacy_vault import _case_table, _check_phrase, _library_case_hashes, seal_legacy_vault, verify_legacy_vault
from .migration import (
    MONEY_DOMAIN,
    MigrationError,
    _identity_at,
    _original_schema,
    _publish_recovery,
    _recovery_destination,
    _require_recovery_parent,
    _scratch_copy,
    _verify_original_export,
    _verify_recovery_folder,
    legacy_coverage,
    legacy_packing_rehearsal,
    preview_legacy_finance,
)
from .state_file import private_staging_directory, publish_directory_at

MIN_CATALOGUES, MAX_CATALOGUES = 2, 6
MAX_SET_BYTES = 8 * 1024**3
COPY_CHUNK = 1024 * 1024
_FORMAT = "atlas-legacy-catalogue-set-v1"
_SUFFIX = ".atlasvaultset"
_MAGIC = b"ATLASSET\x01"
_SIZE_BYTES = 8


@dataclass(frozen=True)
class Catalogue:
    """Catalogue of legacy sets: its file path and the old key, if any."""

    path: Path
    old_key: str | None = None


def _member(index: int) -> str:
    return f"{index:02d}.atlasvault"


def _identity(row: dict[str, object], index: int, *, key_preserved: bool) -> dict[str, object]:
    return {
        "position": index,
        "legacy_kind": row["legacy_kind"],
        "database_sha256": row["database_sha256"],
        "database_bytes": row["database_bytes"],
        "source_key_preserved": key_preserved,
    }


def _report(items: list[dict[str, object]]) -> dict[str, object]:
    if len({item["database_sha256"] for item in items}) != len(items):
        raise MigrationError("vault_set_duplicate_catalogue")
    if sum(int(str(item["database_bytes"])) for item in items) > MAX_SET_BYTES:
        raise MigrationError("vault_set_byte_limit")
    ordered = [{**item} for item in items]
    expected = hashlib.sha256(json.dumps([_FORMAT, ordered], separators=(",", ":"), sort_keys=True).encode("ascii")).hexdigest()
    return {"format": _FORMAT, "catalogues": ordered, "review_sha256": expected, "original_files_included": False, "access_restored": False}


def _require_review(reviewed: str) -> None:
    if not re.fullmatch(r"[a-f0-9]{64}", reviewed):
        raise MigrationError("vault_set_invalid_review")


def _same_review(result: dict[str, object], reviewed: str) -> None:
    if result["review_sha256"] != reviewed:
        raise MigrationError("vault_set_changed")


def _source_budget(sources: tuple[Catalogue, ...]) -> None:
    if not MIN_CATALOGUES <= len(sources) <= MAX_CATALOGUES or len({entry.path for entry in sources}) != len(sources):
        raise MigrationError("vault_set_invalid_selection")
    try:
        identities: set[tuple[int, int]] = set()
        total = 0
        for source in sources:
            info = source.path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
                raise MigrationError("vault_set_invalid_selection")
            pair = info.st_dev, info.st_ino
            if pair in identities:
                raise MigrationError("vault_set_duplicate_catalogue")
            identities.add(pair)
            total += info.st_size
            if total > MAX_SET_BYTES:
                raise MigrationError("vault_set_byte_limit")
    except OSError:
        raise MigrationError("vault_set_invalid_selection") from None


def preview_catalogue_set(sources: tuple[Catalogue, ...]) -> dict[str, object]:
    """Inventory only explicit offline exports, including each member's exact inventory and compatibility counts."""
    _source_budget(sources)
    coverages = [legacy_coverage(entry.path, entry.old_key) for entry in sources]
    identities = [_identity(row, index, key_preserved=bool(entry.old_key)) for index, (entry, row) in enumerate(zip(sources, coverages, strict=True), 1)]
    for entry, row in zip(sources, coverages, strict=True):
        _verify_original_export(entry.path, str(row["database_sha256"]))
    return _report(identities) | {
        "inventories": [
            {
                "position": index,
                "known_tables": row["known_tables"],
                "mapped_tables": row["tables_with_partial_or_full_mapping"],
                "other_table_count": row["other_table_count"],
            }
            for index, row in enumerate(coverages, 1)
        ],
        "migration_performed": False,
    }


_REHEARSAL_MEDIA_MAX = 250_000
_REHEARSAL_CASE_MAX = 1000


def _rehearse_photo_identity(db: sqlite3.Connection) -> dict[str, object]:
    columns = _original_schema(db).get("items", set())
    count = int(db.execute("SELECT count(*) FROM items").fetchone()[0])
    if not {"sha256", "size", "kind", "width", "height", "taken_at", "taken_exif"} <= columns:
        return {"coverage": "unavailable", "catalogue_item_rows": count}
    if count > _REHEARSAL_MEDIA_MAX:
        return {"coverage": "over_limit", "catalogue_item_rows": count}
    # Count distinct, well-formed byte identities only. No path, generated text, or individual hash is read or disclosed.
    ready = db.execute(
        "SELECT count(*) FROM (SELECT sha256,size FROM items WHERE typeof(size)='integer' AND size>0 "
        "AND typeof(sha256)='text' AND length(sha256)=64 AND sha256 NOT GLOB '*[^a-f0-9]*' "
        "AND kind IN ('photo','image') GROUP BY sha256,size HAVING count(*)=1)"
    ).fetchone()[0]
    return {"coverage": "complete", "catalogue_item_rows": count, "uniquely_matched_photo_rows": ready, "source_only_item_rows": count - ready}


def _rehearse_library_cases(db: sqlite3.Connection) -> dict[str, object]:
    if not _case_table(db, "cases", {"members", "input_hash"}):
        return {"case_coverage": "unavailable"}
    count = int(db.execute("SELECT count(*) FROM cases").fetchone()[0])
    if count > _REHEARSAL_CASE_MAX:
        return {"case_coverage": "over_limit", "case_rows_in_catalogue": count}
    ready = 0
    for (identity,) in db.execute("SELECT id FROM cases ORDER BY id"):
        try:
            _library_case_hashes(db, identity)
        except MigrationError:
            continue
        ready += 1
    return {"case_coverage": "complete", "case_rows_in_catalogue": count, "verified_case_references": ready, "source_only_case_rows": count - ready}


def _rehearse_selected_file_graph(source: Catalogue, digest: str, kind: object) -> dict[str, object]:
    try:
        with _scratch_copy(source.path, source.old_key) as frozen:
            if frozen.hash != digest:
                raise MigrationError("vault_set_changed")
            frozen.conn.execute("PRAGMA query_only=ON")
            frozen.conn.execute("PRAGMA trusted_schema=OFF")
            report = _rehearse_library_cases(frozen.conn) if kind == "library" else _rehearse_photo_identity(frozen.conn)
        _verify_original_export(source.path, digest)
        return report
    except sqlite3.DatabaseError:
        raise MigrationError("not_a_database") from None


def _rehearse_member(source: Catalogue, row: dict[str, object]) -> dict[str, object]:
    digest, kind, slot = str(row["database_sha256"]), row["legacy_kind"], row["position"]
    if kind == MONEY_DOMAIN:
        result = preview_legacy_finance(source.path, source.old_key)
        if result["database_sha256"] != digest:
            raise MigrationError("vault_set_changed")
        stats = {key: result[key] for key in ("mapped_rows", "unmappable_rows", "source_only_rows", "mapping_reconciled")}
        return {"position": slot, "route": "finance_reconciliation", **stats}
    if kind == "library":
        report = legacy_packing_rehearsal(source.path, source.old_key, reviewed=digest)
        cases = _rehearse_selected_file_graph(source, digest, kind)
        return {"position": slot, "route": "exact_trip_checklists", **report, **cases}
    media = _rehearse_selected_file_graph(source, digest, kind)
    return {"position": slot, "route": "encrypted_custody_and_checked_original_recovery", **media}


def rehearse_catalogue_migration(sources: tuple[Catalogue, ...], *, reviewed: str) -> dict[str, object]:
    """Report concrete current migration coverage without opening any active destination."""
    _require_review(reviewed)
    preview = preview_catalogue_set(sources)
    _same_review(preview, reviewed)
    rows = preview["catalogues"]
    if not (isinstance(rows, list)):
        raise ValueError("invariant violated")
    reports = []
    for source, row in zip(sources, rows, strict=True):
        try:
            reports.append(_rehearse_member(source, row))
        except MigrationError as error:
            if error.code in {"original_changed", "vault_set_changed"}:
                raise MigrationError("vault_set_changed") from None
            reports.append({"position": row["position"], "route": "locked_to_encrypted_custody", "reason": error.code})
    for source, row in zip(sources, rows, strict=True):
        _verify_original_export(source.path, str(row["database_sha256"]))
    return preview | {"migration_routes": reports, "migration_performed": False}


def _copy_bytes(source: BinaryIO, target: BinaryIO, length: int) -> str:
    remaining = length
    digest = hashlib.sha256()
    while remaining:
        content = source.read(min(COPY_CHUNK, remaining))
        if not content:
            raise MigrationError("vault_set_invalid_package")
        remaining -= len(content)
        digest.update(content)
        target.write(content)
    return digest.hexdigest()


def _read_set_count(stream: BinaryIO) -> int:
    info = os.fstat(stream.fileno())
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_SET_BYTES:
        raise MigrationError("vault_set_invalid_package")
    prefix = stream.read(len(_MAGIC) + 1)
    if len(prefix) != len(_MAGIC) + 1 or prefix[:-1] != _MAGIC or not MIN_CATALOGUES <= prefix[-1] <= MAX_CATALOGUES:
        raise MigrationError("vault_set_invalid_package")
    return prefix[-1]


@dataclass(frozen=True)
class _PrivateSetDirectory:
    fd: int
    created: dict[str, tuple[int, int]]
    digests: dict[str, tuple[str, int]]


def _copy_member(stream: BinaryIO, child: Path, remaining: int, private: _PrivateSetDirectory | None) -> int:
    header = stream.read(_SIZE_BYTES)
    if len(header) != _SIZE_BYTES:
        raise MigrationError("vault_set_invalid_package")
    (size,) = struct.unpack(">Q", header)
    if not 0 < size <= remaining - _SIZE_BYTES:
        raise MigrationError("vault_set_invalid_package")
    fd = os.open(
        child if private is None else child.name,
        os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
        0o600,
        dir_fd=private.fd if private is not None else None,
    )
    with os.fdopen(fd, "wb") as target:
        if private is not None:
            owned = os.fstat(target.fileno())
            private.created[child.name] = (owned.st_dev, owned.st_ino)
        digest = _copy_bytes(stream, target, size)
        if private is not None:
            private.digests[child.name] = (digest, size)
        target.flush()
        os.fsync(target.fileno())
    return size + _SIZE_BYTES


def _check_set(
    path: Path,
    phrase: str,
    work: Path,
    keep: int | None = None,
    *,
    private: _PrivateSetDirectory | None = None,
) -> dict[str, object]:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        count = _read_set_count(stream)
        if keep is not None and not 1 <= keep <= count:
            raise MigrationError("vault_set_invalid_selection")
        members = []
        remaining = os.fstat(stream.fileno()).st_size - len(_MAGIC) - 1
        for index in range(1, count + 1):
            child = work / _member(index)
            remaining -= _copy_member(stream, child, remaining, private)
            result = verify_legacy_vault(child, phrase)
            members.append(_identity(result, index, key_preserved=result["source_key_preserved"] is True))
            if private is None and index != keep:
                child.unlink()
        if remaining != 0 or stream.read(1):
            raise MigrationError("vault_set_invalid_package")
    return _report(members)


def verify_catalogue_set(path: Path, phrase: str, *, reviewed: str) -> dict[str, object]:
    """Authenticate all member chunks and compare the selected order with the original review."""
    _require_review(reviewed)
    _check_phrase(phrase)
    try:
        with tempfile.TemporaryDirectory(prefix="atlas-vaultset-") as work:
            report = _check_set(path, phrase, Path(work))
        _same_review(report, reviewed)
        return report | {"authenticated": True, "migration_performed": False}
    except OSError:
        raise MigrationError("vault_set_invalid_package") from None


def recover_catalogue_set_member(
    path: Path,
    phrase: str,
    position: int,
    destination: Path,
    *,
    reviewed: str,
) -> dict[str, object]:
    """Recover one existing encrypted vault only after authenticating the entire exact set."""
    _require_review(reviewed)
    _check_phrase(phrase)
    if type(position) is not int or not 1 <= position <= MAX_CATALOGUES or destination.suffix.lower() != ".atlasvault":
        raise MigrationError("vault_set_invalid_selection")
    with _recovery_destination(destination) as (target, parent), tempfile.TemporaryDirectory(prefix=".atlas-vaultset-", dir=target.parent) as work:
        report = _check_set(path, phrase, Path(work), keep=position)
        _same_review(report, reviewed)
        _publish_recovery(Path(work) / _member(position), target, parent)
        os.fsync(parent)
    return report | {"authenticated": True, "selected_position": position, "migration_performed": False}


def _publish_checked_catalogues(target: Path, parent: int, stage: str, private: _PrivateSetDirectory) -> None:
    _verify_recovery_folder(private.fd, private.digests, private.created)
    _require_recovery_parent(target, parent)
    info = os.fstat(private.fd)
    identity = (info.st_dev, info.st_ino)
    if _identity_at(parent, stage) != identity:
        raise MigrationError("vault_set_changed")
    os.fsync(private.fd)
    publish_directory_at(parent, stage, target.name)
    try:
        os.fsync(parent)
        _require_recovery_parent(target, parent)
        if _identity_at(parent, target.name) != identity:
            raise OSError("catalogue set final directory changed")
    except (OSError, MigrationError):
        raise MigrationError("recovery_copy_unconfirmed") from None


def recover_catalogue_set_all(path: Path, phrase: str, destination: Path, *, reviewed: str) -> dict[str, object]:
    """Recover every encrypted member together. There is no live key or application import."""
    _require_review(reviewed)
    _check_phrase(phrase)
    with _recovery_destination(destination) as (target, parent), private_staging_directory(parent) as (stage, fd, created):
        private = _PrivateSetDirectory(fd, created, {})
        report = _check_set(path, phrase, target.parent / stage, private=private)
        _same_review(report, reviewed)
        _publish_checked_catalogues(target, parent, stage, private)
    return report | {"authenticated": True, "recovered_all": True, "migration_performed": False}


def _write_set(path: Path, sources: tuple[Catalogue, ...], report: dict[str, object], phrase: str) -> None:
    items = report["catalogues"]
    if not (isinstance(items, list)):
        raise ValueError("invariant violated")
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as target:
        target.write(_MAGIC + bytes((len(sources),)))
        for index, (source, row) in enumerate(zip(sources, items, strict=True), 1):
            child = path.parent / _member(index)
            seal_legacy_vault(source.path, child, phrase, source.old_key, reviewed_digest=row["database_sha256"])
            with child.open("rb") as stream:
                size = os.fstat(stream.fileno()).st_size
                if size > MAX_SET_BYTES - target.tell() - _SIZE_BYTES:
                    raise MigrationError("vault_set_byte_limit")
                target.write(struct.pack(">Q", size))
                _copy_bytes(stream, target, size)
            child.unlink()
        target.flush()
        os.fsync(target.fileno())


def seal_catalogue_set(sources: tuple[Catalogue, ...], destination: Path, phrase: str, *, reviewed: str) -> dict[str, object]:
    """Publish all reviewed encrypted catalogues together or leave the output untouched."""
    _require_review(reviewed)
    _check_phrase(phrase)
    if destination.suffix.lower() != _SUFFIX:
        raise MigrationError("vault_set_extension_required")
    report = preview_catalogue_set(sources)
    _same_review(report, reviewed)
    with _recovery_destination(destination) as (target, parent), tempfile.TemporaryDirectory(prefix=".atlas-vaultset-", dir=target.parent) as work:
        staged = Path(work) / "checked-set"
        _write_set(staged, sources, report, phrase)
        final = verify_catalogue_set(staged, phrase, reviewed=reviewed)
        rows = final["catalogues"]
        if not (isinstance(rows, list)):
            raise ValueError("invariant violated")
        for source, row in zip(sources, rows, strict=True):
            _verify_original_export(source.path, str(row["database_sha256"]))
        _publish_recovery(staged, target, parent)
        os.fsync(parent)
    return final
