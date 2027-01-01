"""Backup, restore and key recovery of the Core's NON-derivable state (Stage 4; UC-L15, UC-040).

What is backed up: the task, edits, Finance and Health stores (`tasks.db`, `edits.db`, `finance-records.db`, `health-records.db`), the designation store as read-only history (`designation.db`), the public client registry (`clients.json`), the content-free action audit chain (`actions-audit.jsonl`) and the Action Gateway's content-free intent/outcome and approval journals (`actions-idempotency.jsonl`, `actions-approvals.jsonl`), so an action key replayed after a restore never runs its action again. The wrapped store keys, historical paired-device labels and public Core fingerprints are in `keys.enc`. Earlier restored designation journals are carried as encrypted audit-only snapshots in later backups, never as current grants. What is NOT backed up: document/Mail/native indexes (derived and rebuilt from the owner's own sources), the model folder (re-imported from the signed manifest), the private Core signing key, designation rollback anchor, active pairing directory, connector credentials and originals (the owner's files and mail are never copied here).

Rules this module enforces:

* **Integrity before trust.** A backup carries a manifest with the size and SHA-256 of every file and the row count of every table of each database. `verify_backup` checks all of it; a restore verifies
  first and refuses on any problem. Given the recovery passphrase it also authenticates the manifest (HMAC) and opens every database with its recovered key.
* **Key recovery.** The store keys live in the OS keychain. The backup carries them in `keys.enc`, wrapped with AES-256-GCM under a key derived (scrypt) from an owner-held recovery passphrase, so a
  replacement Mac can recover them. Without the passphrase nothing in the bundle is readable; a wrong passphrase reveals nothing but the fact it is wrong.
* **Grants are never restored.** A restored copy of the designation store would be a rollback, which the store's external anchor exists to detect (a revoked permission must never come back). The backup's
  copy is restored as read-only history, NOT as the live store; the new Core starts with an empty, freshly anchored designation store, so every source is off until the owner turns it on again.
* **No silent deletion, no overwrite.** A backup is written to a temporary folder and renamed once complete. A restore goes only into a folder that does not exist or is empty, and removes only what it
  created if it fails. Nothing here deletes an original or touches the live data folder (the online SQLite backup API reads it).
* **Content-free errors.** Every failure is a short code; no path, key, passphrase or row is ever in a message or a log.

The platform seam is `provision_keys`: the production platform writes the recovered keys into the OS keychain; in CI it is a fake. The module touches no Keychain itself.
"""

from __future__ import annotations

import base64
import errno
import hashlib
import hmac
import json
import os
import secrets
import shutil
import stat
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from kit.db import EncryptionError, connect

from . import access_history_backup as history_backup
from . import device_backup
from .actions import AuditFile, anchored
from .keyrestore import (
    FOLDER_LOCK,
    REPLACEMENT_ANCHOR_FILE,
    KeyCommitIncomplete,
    KeyRestoreError,
    bind_reserved_target,
    replacement_anchor_hint,
    reserve,
)
from .state_file import rename_directory, sync_directory, sync_directory_tree

FORMAT = 1
MIN_PASSPHRASE = 12
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1
SCRYPT_SALT_BYTES = 16
ED25519_PUBLIC_KEY_BYTES = 32
SPACE_MARGIN = 1.5  # free space required, as a multiple of what is copied
MANIFEST, KEYS_FILE = "manifest.json", "keys.enc"
DB_FILES = (
    "tasks.db",
    "edits.db",
    "designation.db",
    "finance-records.db",
    "health-records.db",
    "memory.db",  # private; copied only when separately selected by the owner
)  # each opens with the key of the same name in `db_keys`; edits.db (the owner's own notes, contacts and events) cannot be rebuilt from anything
LIVE_DBS = (
    "tasks.db",
    "edits.db",
    "finance-records.db",
    "health-records.db",
    "memory.db",
)  # restored as live stores (designation.db is restored as history only)
PLAIN_FILES = (
    "clients.json",
    "actions-audit.jsonl",
    "actions-idempotency.jsonl",
    "actions-approvals.jsonl",
)  # public keys, the content-free action audit chain, and the Action Gateway's content-free intent/outcome journal and approval journal (hashes,
# codes, ids and times only; ATLAS-ACT-019): without them a key replayed after a restore would run its action again. The Core's identity key and
# the device list are NOT backed up: devices pair again after a restore
HISTORY_DIR, HISTORY_NAME = "history", "designation-history.db"
DERIVED = ("documents.db", "mail.db", "mail-mirror.db", "models")  # named in the manifest so a reader can see they are deliberately absent


def storage_inventory(*, include_memory: bool = False) -> list[dict[str, str]]:
    """The standard backup policy, not a claim that a particular archive has these bytes."""
    domains = {
        "tasks.db": "conversation_history",
        "edits.db": "owner_records",
        "designation.db": "access_history",
        "finance-records.db": "finance_records",
        "health-records.db": "health_records",
    }
    rows = [{"area": area, "mode": "restored_encrypted" if name in LIVE_DBS else "audit_only"} for name, area in domains.items()]
    rows.append({"area": "governed_memory", "mode": "restored_encrypted" if include_memory else "not_copied"})
    if PLAIN_FILES:
        rows.append({"area": "public_identity_and_action_journals", "mode": "audit_only"})
    rows.extend({"area": name, "mode": "not_copied"} for name in ("source_indexes", "models", "original_sources", "pairing_and_connector_secrets"))
    return rows


class BackupError(Exception):
    """A backup or restore step was refused. Carries only a code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class VerifyResult:
    """Result of checking a backup: whether it is valid and the list of problems found."""

    ok: bool
    problems: tuple[str, ...]
    authenticated: bool  # True only if the passphrase was given and the manifest MAC and every database checked out
    memory_included: bool | None = None  # never inferred from an unauthenticated manifest or a damaged backup
    archived_access_count: int | None = None  # only disclosed after the wrapped history authenticates
    archived_device_count: int | None = None  # inert old display rows, not actively paired clients


@dataclass
class RestoreReport:
    """Result of a restore: the target folder and the size in bytes of each restored file."""

    target: Path
    files: dict[str, int] = field(default_factory=dict)  # file name -> bytes
    rows: dict[str, dict[str, int]] = field(default_factory=dict)  # database -> table -> rows, as verified after the copy
    grants_restored: bool = False  # always False: see the module docstring
    manifest_sha256: str = ""  # digest of the authenticated manifest snapshot used for this restore


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)


def sha256_file(path: Path) -> str:
    """Return the SHA-256 hex digest of a file, read in chunks."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def _derive(passphrase: str, salt: bytes) -> tuple[bytes, bytes]:
    """Two independent 32-byte keys from the recovery passphrase: one wraps the key bundle, one authenticates the manifest."""
    raw = Scrypt(salt=salt, length=64, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(passphrase.encode("utf-8"))
    return raw[:32], raw[32:]


def _canonical(manifest: Mapping[str, Any]) -> bytes:
    body = {k: v for k, v in manifest.items() if k != "mac"}
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _tables(conn: Any) -> dict[str, int]:
    names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {n: int(conn.execute(f'SELECT count(*) FROM "{n}"').fetchone()[0]) for n in names}  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters


def _snapshot(src: Path, dst: Path, key: str) -> dict[str, int]:
    """A consistent copy of one encrypted database, made with the online backup API so a running Core is not stopped. The copy is encrypted under the same key."""
    source = connect(src, key)
    try:
        target = connect(dst, key)
        try:
            source.backup(target)
            target.commit()
            return _tables(target)
        finally:
            target.close()
    finally:
        source.close()


_ACTION_ANCHOR_FILES = {
    "action_intent_anchor": "actions-idempotency.jsonl",
    "action_approval_anchor": "actions-approvals.jsonl",
}


def _action_anchors(conn: Any, rows: Mapping[str, int]) -> dict[str, tuple[int, str]]:
    result: dict[str, tuple[int, str]] = {}
    for table, file in _ACTION_ANCHOR_FILES.items():
        if table in rows:
            mark = conn.execute(f'SELECT byte_count, digest FROM "{table}" WHERE one=1').fetchone()  # nosec B608 - SQL identifiers are fixed names or constants; values are bound parameters
            if mark is not None:
                result[file] = (int(mark[0]), str(mark[1]))
    if "audit_anchor" in rows:
        audit = conn.execute("SELECT seq, digest FROM audit_anchor WHERE one=1").fetchone()
        if audit is not None:
            result["actions-audit.jsonl"] = (int(audit[0]), str(audit[1]))
    return result


def _inspect(path: Path, key: str) -> tuple[str, dict[str, int], dict[str, tuple[int, str]]]:
    """Integrity, counts, and protection metadata from a private copy."""
    with tempfile.TemporaryDirectory(prefix="atlbk") as scratch:
        copy = Path(scratch) / "db"
        shutil.copyfile(path, copy)
        conn = connect(copy, key)
        try:
            rows = _tables(conn)
            return str(conn.execute("PRAGMA integrity_check").fetchone()[0]), rows, _action_anchors(conn, rows) if path.name == "edits.db" else {}
        finally:
            conn.close()


def _actions_match_backup(folder: Path, anchors: Mapping[str, tuple[int, str]], entries: Mapping[str, Any]) -> bool:
    empty = (0, hashlib.sha256(b"").hexdigest())
    # A backup cannot decide whether a journal newer than the edits snapshot
    # contains external effects. It must not publish that mixed checkpoint.
    for name, anchor in anchors.items():
        if name == "actions-audit.jsonl":
            history = AuditFile(folder / name).load()
            if history is None or not anchored(history, anchor) or len(history) != anchor[0]:
                return False
        elif anchor != ((entries[name]["size"], entries[name]["sha256"]) if name in entries else empty):
            return False
    return True


def _free_bytes(folder: Path) -> int:
    return shutil.disk_usage(folder).free


def _source_stat(path: Path) -> os.stat_result:
    try:
        info = path.lstat()
    except OSError:
        raise BackupError("could_not_complete") from None
    if not stat.S_ISREG(info.st_mode):
        raise BackupError("could_not_complete")
    return info


def _identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _file_revision(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return (*_identity(info), info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _copy_stable_journal(source: Path, target: Path, before: os.stat_result) -> None:
    """Copy the observed journal range through one ordinary descriptor or refuse the backup."""
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as incoming, target.open("xb") as outgoing:
            opened = os.fstat(incoming.fileno())
            if not stat.S_ISREG(opened.st_mode) or _file_revision(opened) != _file_revision(before):
                raise BackupError("could_not_complete")
            remaining = opened.st_size
            while remaining:
                chunk = incoming.read(min(remaining, 1 << 20))
                if not chunk:
                    raise BackupError("could_not_complete")
                outgoing.write(chunk)
                remaining -= len(chunk)
            if _file_revision(os.fstat(incoming.fileno())) != _file_revision(opened) or _file_revision(_source_stat(source)) != _file_revision(opened):
                raise BackupError("could_not_complete")
    except OSError:
        raise BackupError("could_not_complete") from None


def _backup_sources(data_dir: Path, *, include_memory: bool = False) -> dict[str, os.stat_result]:
    """Distinguish a missing optional store from a replaced, unsafe or unreadable path."""
    found: dict[str, os.stat_result] = {}
    for name in DB_FILES + PLAIN_FILES:
        if name == "memory.db" and not include_memory:
            continue
        path = data_dir / name
        try:
            path.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            raise BackupError("could_not_complete") from None
        info = _source_stat(path)
        if info.st_size > MAX_BACKUP_FILE_BYTES:
            raise BackupError("could_not_complete")
        found[name] = info
    return found


def _copy_files(data_dir: Path, temp: Path, present: Mapping[str, os.stat_result], db_keys: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    files: dict[str, dict[str, Any]] = {}
    for name, before in present.items():
        source, out = data_dir / name, temp / name
        if _identity(_source_stat(source)) != _identity(before):
            raise BackupError("could_not_complete")
        if name in DB_FILES:
            if name not in db_keys:
                raise BackupError("missing_db_key")
            rows: dict[str, int] | None = _snapshot(source, out, db_keys[name])
            if _identity(_source_stat(source)) != _identity(before):
                raise BackupError("could_not_complete")
        else:
            _copy_stable_journal(source, out, before)
            rows = None
        os.chmod(out, 0o600)
        files[name] = {"sha256": sha256_file(out), "size": out.stat().st_size, **({"rows": rows} if rows is not None else {})}
    return files


def _seal_keys(temp: Path, bundle: Mapping[str, str], passphrase: str) -> tuple[bytes, bytes, dict[str, Any]]:
    """Write `keys.enc` (the bundle wrapped under the passphrase) and return the salt, the manifest MAC key and the file's manifest entry."""
    salt, nonce = secrets.token_bytes(SCRYPT_SALT_BYTES), secrets.token_bytes(12)
    wrap_key, mac_key = _derive(passphrase, salt)
    plain = json.dumps(dict(bundle), sort_keys=True).encode("utf-8")
    if len(plain) + MIN_KEY_ENVELOPE_BYTES > MAX_KEY_ENVELOPE_BYTES:
        raise BackupError("key_envelope_too_large")
    sealed = AESGCM(wrap_key).encrypt(nonce, plain, KEYS_FILE.encode())
    (temp / KEYS_FILE).write_bytes(nonce + sealed)
    os.chmod(temp / KEYS_FILE, 0o600)
    return salt, mac_key, {"sha256": sha256_file(temp / KEYS_FILE), "size": (temp / KEYS_FILE).stat().st_size}


def _write_manifest(temp: Path, files: dict[str, dict[str, Any]], salt: bytes, mac_key: bytes, created_at: str) -> None:
    manifest: dict[str, Any] = {
        "format": FORMAT,
        "created_at": created_at,
        "files": files,
        "derived_not_backed_up": list(DERIVED),
        "kdf": {"name": "scrypt", "n": SCRYPT_N, "r": SCRYPT_R, "p": SCRYPT_P, "salt": _b64(salt)},
        "grants_restored": False,
    }
    manifest["mac"] = hmac.new(mac_key, _canonical(manifest), hashlib.sha256).hexdigest()
    (temp / MANIFEST).write_text(json.dumps(manifest, sort_keys=True, indent=1), encoding="utf-8")
    os.chmod(temp / MANIFEST, 0o600)


def _sync_completed_backup(folder: Path, names: tuple[str, ...]) -> None:
    for name in names:
        fd = os.open(folder / name, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise BackupError("verification_failed")
            os.fsync(fd)
        finally:
            os.close(fd)
    sync_directory(folder)


def _publish_checked_backup(temp: Path, final: Path, destination_current: Callable[[], bool]) -> None:
    if not destination_current():
        raise BackupError("backup_destination_changed")
    try:
        rename_directory(temp, final)
    except OSError as error:
        if error.errno in (errno.EEXIST, errno.ENOTEMPTY):
            raise BackupError("backup_exists") from None
        raise BackupError("could_not_complete") from None
    sync_directory(final.parent)


def _previous_access_archive(data_dir: Path, keys: Mapping[str, str], db_keys: Mapping[str, str]) -> tuple[bytes, str] | None:
    """Carry the previous encrypted journals, without ever restoring them as live authority."""
    folder = data_dir / HISTORY_DIR
    try:
        archived = history_backup.read_private(folder, history_backup.ARCHIVE, history_backup.MAX_ARCHIVE_BYTES)
        newest = history_backup.read_private(folder, HISTORY_NAME, history_backup.MAX_HISTORY_BYTES)
        if archived is None and newest is None:
            return None
        older = history_backup.open_archive(archived, keys[history_backup.ARCHIVE_KEY]) if archived is not None else ()
        if newest is not None:
            # Older ordinary restores kept the old audit file under their current designation key.
            # A replacement has a separate old key and must never fall back to its fresh authority.
            replacement = os.path.lexists(data_dir / REPLACEMENT_ANCHOR_FILE)
            prior = keys.get(history_backup.HISTORY_KEY) if replacement else db_keys.get("designation.db")
            if prior is None:
                raise history_backup.AccessHistoryError()
            with tempfile.TemporaryDirectory(prefix="atlas-history-check-") as work:
                source = Path(work) / HISTORY_NAME
                source.write_bytes(newest)
                verdict, _, _ = _inspect(source, prior)
                if verdict != "ok":
                    raise history_backup.AccessHistoryError()
            older += (history_backup.ArchiveEntry(newest, prior),)
        return history_backup.pack_archive(older)
    except (history_backup.AccessHistoryError, KeyError, EncryptionError, OSError):
        raise BackupError("access_history_unavailable") from None


def _write_previous_access(temp: Path, original: tuple[bytes, str] | None, entries: dict[str, dict[str, Any]]) -> dict[str, str]:
    if original is None:
        return {}
    blob, key = original
    path = temp / history_backup.ARCHIVE
    path.write_bytes(blob)
    path.chmod(0o600)
    entries[history_backup.ARCHIVE] = {"sha256": hashlib.sha256(blob).hexdigest(), "size": len(blob)}
    return {history_backup.ARCHIVE_KEY: key}


def _discard_owned_incomplete(temp: Path, expected: tuple[int, int, int]) -> None:
    try:
        if _node_identity(temp.lstat()) == expected:
            shutil.rmtree(temp, ignore_errors=True)
    except OSError:
        pass  # never delete a substituted directory


def _backup_key_bundle(data_dir: Path, temp: Path, keys: Mapping[str, str]) -> dict[str, str]:
    active = {label: value for label, value in keys.items() if label not in {history_backup.HISTORY_KEY, history_backup.ARCHIVE_KEY}}
    try:
        if history := device_backup.merge(data_dir, temp, active.get(device_backup.KEY_LABEL)):
            active[device_backup.KEY_LABEL] = history
    except (ValueError, RecursionError, history_backup.AccessHistoryError):
        raise BackupError("device_history_unavailable") from None
    return active


def _backup_db_keys(db_keys: Mapping[str, str], include_memory: bool) -> dict[str, str]:
    return {f"db:{name}": key for name, key in db_keys.items() if name != "memory.db" or include_memory}


def create_backup(  # noqa: PLR0913 - explicit independent encryption, destination and safety inputs
    data_dir: Path,
    destination: Path,
    *,
    db_keys: Mapping[str, str],
    keys: Mapping[str, str],
    passphrase: str,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    include_memory: bool = False,
    destination_current: Callable[[], bool] = lambda: True,
) -> Path:
    """Write a verified backup folder under `destination` and return its path. `db_keys` maps each database file name to its key (used to snapshot it); `keys` is the whole bundle to protect
    (every store key the replacement Mac will need). Refuses a weak passphrase, a destination without room, or a name that already exists."""
    if len(passphrase) < MIN_PASSPHRASE:
        raise BackupError("weak_passphrase")
    present = _backup_sources(data_dir, include_memory=include_memory)
    if include_memory and ("memory.db" not in present or "memory.db" not in db_keys):
        raise BackupError("memory_not_available")
    if "tasks.db" not in present:
        raise BackupError("nothing_to_back_up")
    if not destination_current():
        raise BackupError("backup_destination_changed")
    previous = _previous_access_archive(data_dir, keys, db_keys)
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    total_size = sum(info.st_size for info in present.values()) + (len(previous[0]) if previous is not None else 0)
    if _free_bytes(destination) < total_size * SPACE_MARGIN:
        raise BackupError("not_enough_space")
    final = destination / f"atlas-backup-{clock().strftime('%Y%m%dT%H%M%SZ')}"
    if final.exists() or final.is_symlink():
        raise BackupError("backup_exists")
    temp = destination / f".incomplete-{secrets.token_hex(6)}"
    temp.mkdir(mode=0o700)
    temp_identity = _node_identity(temp.lstat())
    try:
        files = _copy_files(data_dir, temp, present, db_keys)
        archived_keys = _write_previous_access(temp, previous, files)
        bundle = _backup_key_bundle(data_dir, temp, keys) | archived_keys | _backup_db_keys(db_keys, include_memory)
        salt, mac_key, files[KEYS_FILE] = _seal_keys(temp, bundle, passphrase)
        _write_manifest(temp, files, salt, mac_key, clock().isoformat())
        if not verify_backup(temp, passphrase, db_keys=None).ok:  # a backup that does not verify is not a backup
            raise BackupError("verification_failed")
        _sync_completed_backup(temp, (*files, MANIFEST))
        _publish_checked_backup(temp, final, destination_current)
        return final
    except BaseException:
        _discard_owned_incomplete(temp, temp_identity)
        raise


MAX_MANIFEST_BYTES = 1 << 20
MAX_KEY_ENVELOPE_BYTES = 64 << 10
MIN_KEY_ENVELOPE_BYTES = 12 + 16


def _load_manifest(folder: Path) -> dict[str, Any] | None:
    path = folder / MANIFEST
    try:
        if not _regular(path):
            return None
        with path.open("rb") as stream:
            raw = stream.read(MAX_MANIFEST_BYTES + 1)
        if len(raw) > MAX_MANIFEST_BYTES:
            return None
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if not (isinstance(data, dict) and data.get("format") == FORMAT and isinstance(data.get("files"), dict) and isinstance(data.get("kdf"), dict)):
        return None
    return data if _entries_ok(data["files"]) and _kdf_ok(data["kdf"]) else None


SHA256_HEX_LENGTH = 64
MAX_BACKUP_FILE_BYTES = 64 << 30  # a hard ceiling on one recorded size; a manifest claiming more is refused before anything is hashed


def _kdf_ok(kdf: dict[str, Any]) -> bool:
    """Format 1 has one KDF and parameter set, with a 16-byte binary salt."""
    if kdf.get("name") != "scrypt":
        return False
    for field_name, expected in (("n", SCRYPT_N), ("r", SCRYPT_R), ("p", SCRYPT_P)):
        value = kdf.get(field_name)
        if type(value) is not int or value != expected:
            return False
    salt = kdf.get("salt")
    if not isinstance(salt, str):
        return False
    try:
        return len(_unb64(salt)) == SCRYPT_SALT_BYTES
    except ValueError:
        return False


def _entries_ok(files: dict[Any, Any]) -> bool:
    """Every manifest entry names a file of THIS format (the fixed allowlist, never a path) with an integer size and a 64-hex SHA-256. Checked before any file is opened, so a hostile manifest cannot make the
    verifier read anywhere else."""
    allowed = {KEYS_FILE, history_backup.ARCHIVE, *DB_FILES, *PLAIN_FILES}
    for name, entry in files.items():
        if name not in allowed or not isinstance(entry, dict):
            return False
        size, digest = entry.get("size"), entry.get("sha256")
        if not isinstance(size, int) or isinstance(size, bool) or not 0 <= size <= MAX_BACKUP_FILE_BYTES:
            return False
        if name == KEYS_FILE and not MIN_KEY_ENVELOPE_BYTES <= size <= MAX_KEY_ENVELOPE_BYTES:
            return False
        if name == history_backup.ARCHIVE and not 1 <= size <= history_backup.MAX_ARCHIVE_BYTES:
            return False
        if not isinstance(digest, str) or len(digest) != SHA256_HEX_LENGTH or any(c not in "0123456789abcdef" for c in digest):
            return False
    return {"tasks.db", KEYS_FILE} <= files.keys()


def _regular(path: Path) -> bool:
    """A regular file that is not a symlink (lstat, so a link is never followed)."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def recover_keys(folder: Path, passphrase: str) -> dict[str, str]:
    """The key bundle, recovered with the owner's passphrase. A wrong passphrase, a damaged bundle or a manifest that does not authenticate all raise the same code."""
    manifest = _load_manifest(folder)
    if manifest is None:
        raise BackupError("bad_manifest")
    return _recover_manifest_keys(folder, manifest, passphrase)


def _read_wrapped_keys(folder: Path, entry: Mapping[str, Any]) -> bytes:
    """Read only one bounded regular file from the exact selected archive."""
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(KEYS_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size != entry["size"]:
                raise BackupError("bad_passphrase")
            blob = stream.read(MAX_KEY_ENVELOPE_BYTES + 1)
            if (
                len(blob) != entry["size"]
                or len(blob) > MAX_KEY_ENVELOPE_BYTES
                or hashlib.sha256(blob).hexdigest() != entry["sha256"]
                or _file_revision(os.fstat(stream.fileno())) != _file_revision(info)
            ):
                raise BackupError("bad_passphrase")
            path = os.stat(KEYS_FILE, dir_fd=directory, follow_symlinks=False)
            if _node_identity(path) != _node_identity(info) or _node_identity(folder.lstat()) != _node_identity(os.fstat(directory)):
                raise BackupError("bad_passphrase")
            return blob
    finally:
        os.close(directory)


def _recover_manifest_keys(folder: Path, manifest: dict[str, Any], passphrase: str) -> dict[str, str]:
    try:
        blob = _read_wrapped_keys(folder, manifest["files"][KEYS_FILE])
        wrap_key, mac_key = _derive(passphrase, _unb64(manifest["kdf"]["salt"]))
        plain = AESGCM(wrap_key).decrypt(blob[:12], blob[12:], KEYS_FILE.encode())
    except (OSError, ValueError, KeyError, InvalidTag):
        raise BackupError("bad_passphrase") from None
    mac = manifest.get("mac")
    # hmac.compare_digest raises TypeError on a non-ASCII str, so a tampered MAC is refused by type first.
    if not isinstance(mac, str) or not mac.isascii() or not hmac.compare_digest(hmac.new(mac_key, _canonical(manifest), hashlib.sha256).hexdigest(), mac):
        raise BackupError("manifest_not_authentic")
    try:
        bundle = json.loads(plain)
    except ValueError:
        raise BackupError("bad_passphrase") from None
    if not isinstance(bundle, dict) or any(not name or not isinstance(value, str) or not value for name, value in bundle.items()):
        raise BackupError("bad_passphrase")
    return bundle


def verify_backup(folder: Path, passphrase: str | None = None, *, db_keys: Mapping[str, str] | None = None) -> VerifyResult:
    """Check a backup. Without a passphrase: every file present, with the recorded size and SHA-256 (corruption). With the passphrase: also the manifest MAC (tampering), and every database opened
    with its recovered key, integrity-checked and compared with the recorded row counts. `db_keys` lets a caller that already holds the keys name them for the database check."""
    manifest = _load_manifest(folder)
    if manifest is None:
        return VerifyResult(False, ("bad_manifest",), False)
    return _verify_manifest(folder, manifest, passphrase, db_keys)[0]


def _authenticated_archive_count(folder: Path, files: Mapping[str, Any], bundle: Mapping[str, str]) -> int | None:
    if history_backup.ARCHIVE not in files:
        return 0 if history_backup.ARCHIVE_KEY not in bundle else None
    try:
        blob = history_backup.read_private(folder, history_backup.ARCHIVE, history_backup.MAX_ARCHIVE_BYTES, enforce_private=False)
        if blob is None or hashlib.sha256(blob).hexdigest() != files[history_backup.ARCHIVE]["sha256"]:
            return None
        return len(history_backup.open_archive(blob, bundle[history_backup.ARCHIVE_KEY]))
    except (history_backup.AccessHistoryError, KeyError):
        return None


def _backup_file_problems(folder: Path, files: Mapping[str, Any]) -> list[str]:
    problems = []
    for name, entry in files.items():
        path = folder / name
        try:
            if not _regular(path):
                problems.append("missing_file")
            elif path.stat().st_size != entry.get("size"):
                problems.append("size_mismatch")
            elif sha256_file(path) != entry.get("sha256"):
                problems.append("hash_mismatch")
        except OSError:
            problems.append("missing_file")
    return problems


def _check_db_files(folder: Path, manifest: dict[str, Any], keys: Mapping[str, str], problems: list[str]) -> None:
    """Inspect each database the manifest lists and append a problem code for each one that fails."""
    for name in DB_FILES:
        entry = manifest["files"].get(name)
        if entry is None:
            continue
        try:
            verdict, rows, action_anchor = _inspect(folder / name, keys[name])
        except (EncryptionError, KeyError):
            problems.append("db_unreadable")
            continue
        if verdict != "ok":
            problems.append("integrity_failed")
        elif rows != entry.get("rows"):
            problems.append("count_mismatch")
        elif not _actions_match_backup(folder, action_anchor, manifest["files"]):
            problems.append("action_state_mismatch")


def _verify_manifest(
    folder: Path, manifest: dict[str, Any], passphrase: str | None, db_keys: Mapping[str, str] | None = None
) -> tuple[VerifyResult, dict[str, str]]:
    """Authenticate and check one manifest snapshot; release its keys only on success."""
    problems = _backup_file_problems(folder, manifest["files"])
    authenticated = False
    archive_count: int | None = None
    bundle: dict[str, str] = {}
    if passphrase is not None and not problems:
        try:
            bundle = _recover_manifest_keys(folder, manifest, passphrase)
        except BackupError as error:
            return VerifyResult(False, (error.code,), False), {}
        recovered = {name: bundle[f"db:{name}"] for name in DB_FILES if f"db:{name}" in bundle}
        keys = recovered if db_keys is None else {name: key for name, key in recovered.items() if db_keys.get(name) == key}
        _check_db_files(folder, manifest, keys, problems)
        archive_count = _authenticated_archive_count(folder, manifest["files"], bundle)
        if archive_count is None:
            problems.append("verification_failed")
        authenticated = not problems
    device_count = None
    if authenticated:
        try:
            device_count = device_backup.count(bundle.get(device_backup.KEY_LABEL))
        except (ValueError, RecursionError):
            problems.append("verification_failed")
            authenticated = False
    included = "memory.db" in manifest["files"] if authenticated else None
    return VerifyResult(
        not problems, tuple(dict.fromkeys(problems)), authenticated, included, archive_count if authenticated else None, device_count
    ), bundle if authenticated else {}


@dataclass(frozen=True)
class _OwnedNode:
    identity: tuple[int, int, int]
    revision: tuple[int, int, int, int, int] | None = None

    def unchanged(self, path: Path) -> bool:
        """Report whether a file still matches the digest recorded for it."""
        try:
            info = path.lstat()
            return _node_identity(info) == self.identity and (self.revision is None or _file_revision(info) == self.revision)
        except OSError:
            return False


_OwnedNodes = dict[Path, _OwnedNode]
MAX_CLIENT_REGISTRY_BYTES = 4 << 20


def _node_identity(info: os.stat_result) -> tuple[int, int, int]:
    return info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode)


def _node_still_owned(path: Path, expected: tuple[int, int, int] | None) -> bool:
    try:
        return expected is not None and _node_identity(path.lstat()) == expected
    except OSError:
        return False


def _copy_verified(source: Path, out: Path, entry: dict[str, Any], mode: int, made: _OwnedNodes, *, retire_owner: bool | None = None) -> None:
    """Copy `source` to a new file `out`, hashing the exact bytes copied, and refuse unless they match the recorded size and SHA-256. The source is opened without following a link and must be a regular
    file; the destination is created exclusively, so nothing existing (or a planted link) is ever written through. A backup file swapped after verification is caught here."""
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    try:
        src = os.open(source, os.O_RDONLY | nofollow | os.O_NONBLOCK)
    except OSError:
        raise BackupError("missing_file") from None
    digest, size = hashlib.sha256(), 0
    with os.fdopen(src, "rb") as reader:
        if not stat.S_ISREG(os.fstat(reader.fileno()).st_mode):
            raise BackupError("missing_file")
        with os.fdopen(os.open(out, os.O_RDWR | os.O_CREAT | os.O_EXCL | nofollow, 0o600), "w+b") as writer:
            made[out] = _OwnedNode(_node_identity(os.fstat(writer.fileno())))
            while block := reader.read(1 << 20):
                digest.update(block)
                size += len(block)
                if size > entry["size"]:
                    break
                writer.write(block)
            if size != entry["size"] or digest.hexdigest() != entry["sha256"]:
                raise BackupError("hash_mismatch")
            if retire_owner is not None:
                _retire_devices(writer, reenrol_owner=retire_owner)
            os.fchmod(writer.fileno(), mode)
            writer.flush()
            os.fsync(writer.fileno())
            made[out] = _OwnedNode(made[out].identity, _file_revision(os.fstat(writer.fileno())))


def _copy_state(folder: Path, target: Path, manifest: dict[str, Any], made: _OwnedNodes, report: RestoreReport, *, reenrol_owner: bool = False) -> None:
    for name in (*LIVE_DBS, *PLAIN_FILES):
        if name in manifest["files"]:
            out = target / name
            retire = reenrol_owner if name == "clients.json" else None
            _copy_verified(folder / name, out, manifest["files"][name], 0o600, made, retire_owner=retire)
            report.files[name] = out.stat().st_size
    available = {"designation.db": HISTORY_NAME, history_backup.ARCHIVE: history_backup.ARCHIVE}
    selected = {name: archived for name, archived in available.items() if name in manifest["files"]}
    if selected:
        history = target / HISTORY_DIR
        history.mkdir(mode=0o700)
        made[history] = _OwnedNode(_node_identity(history.lstat()))
        for name, archived in selected.items():
            out = history / archived
            _copy_verified(folder / name, out, manifest["files"][name], 0o400, made)
            report.files[archived] = out.stat().st_size  # archive copies never become live designation state


def _retire_devices(clients: BinaryIO, *, reenrol_owner: bool = False) -> None:
    """Device policy after a restore: devices pair again (the Core's identity key and the device list are not backed up), so every restored NON-owner client is marked revoked. No active client is ever left
    that the owner cannot see or revoke. A specifically selected replacement-device restore retires the old owner public key as well: the next boot must use the normal one-time local bootstrap."""
    try:
        clients.seek(0)
        raw = clients.read(MAX_CLIENT_REGISTRY_BYTES + 1)
        if len(raw) > MAX_CLIENT_REGISTRY_BYTES:
            raise ValueError
        rows = json.loads(raw)
        if not isinstance(rows, dict):
            raise ValueError
        active_owners = 0
        for row in rows.values():
            if not isinstance(row, dict) or type(row.get("owner")) is not bool or type(row.get("revoked")) is not bool:
                raise ValueError
            key = row.get("key")
            if not isinstance(key, str) or len(base64.b64decode(key, validate=True)) != ED25519_PUBLIC_KEY_BYTES:
                raise ValueError
            active_owners += int(row["owner"] and not row["revoked"])
            if reenrol_owner or row["owner"] is not True:
                row["revoked"] = True
        if active_owners > 1:
            raise ValueError
    except (ValueError, RecursionError):
        raise BackupError("bad_manifest") from None
    clients.seek(0)
    clients.write(json.dumps(rows, sort_keys=True).encode("utf-8"))
    clients.truncate()  # this is the same exclusively created inode; no old owner or unrelated file is replaced


def _check_copies(target: Path, manifest: dict[str, Any], bundle: Mapping[str, str], report: RestoreReport) -> None:
    for name in DB_FILES:
        entry = manifest["files"].get(name)
        if entry is None:
            continue
        copy = target / (name if name in LIVE_DBS else f"{HISTORY_DIR}/{HISTORY_NAME}")
        verdict, report.rows[name], action_anchor = _inspect(copy, bundle[f"db:{name}"])
        if verdict != "ok" or report.rows[name] != entry["rows"]:
            raise BackupError("count_mismatch")
        if not _actions_match_backup(target, action_anchor, manifest["files"]):
            raise BackupError("action_state_mismatch")


def _restore_paths_current(made: _OwnedNodes, target: Path, root: tuple[int, int, int]) -> bool:
    if not _node_still_owned(target, root):
        return False
    if not all(node.unchanged(path) for path, node in made.items()):
        return False
    for directory in (target, *(path for path, node in made.items() if node.identity[2] == stat.S_IFDIR)):
        if any(child not in made and child != target / FOLDER_LOCK for child in directory.iterdir()):
            return False
    return True


def _remove_made(made: _OwnedNodes, target: Path, root: tuple[int, int, int]) -> None:
    for path, node in reversed(list(made.items())):
        folder = made.get(path.parent)
        parent = root if path.parent == target else (folder.identity if folder is not None else None)
        if not _node_still_owned(target, root) or not _node_still_owned(path.parent, parent):
            continue
        if node.unchanged(path):
            try:
                if node.identity[2] == stat.S_IFDIR:
                    path.rmdir()  # no recursion: a directory containing anything new is left alone
                else:
                    path.unlink()
            except OSError:
                continue  # preserve an uncertain occupant rather than sweeping the folder


def restore_backup(
    folder: Path,
    passphrase: str,
    target: Path,
    *,
    provision_keys: Callable[[Mapping[str, str]], None],
    reenrol_owner: bool = False,
) -> RestoreReport:
    """Restore into `target` (which must not exist or be empty). Verifies everything first, then copies, then re-verifies the copy and hands the recovered keys to `provision_keys` (the Keychain on a
    Mac). On any failure removes only what this call created and re-raises. The new Core starts with every source off. An explicit replacement-device restore also withdraws the previous owner
    registration in the restored copy; the new device enrolls locally with a fresh first-run code. It does not change the backup or the old device."""
    manifest = _load_manifest(folder)
    if manifest is None:
        raise BackupError("bad_manifest")
    result, bundle = _verify_manifest(folder, manifest, passphrase)
    if not result.ok:
        raise BackupError(result.problems[0])
    if target.is_symlink() or (target.exists() and (not target.is_dir() or _has_entries(target))):
        raise BackupError("target_not_empty")  # a link is never a restore target: writes would land wherever it points
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    if target.is_symlink():  # replaced between the check and the create
        raise BackupError("target_not_empty")
    try:
        reservation = reserve(target)  # the target's own folder lock, held until the keys are active: no Core can start on a partial restore
    except KeyRestoreError:
        raise BackupError("target_in_use") from None
    try:
        with bind_reserved_target(target, reservation):
            if _has_entries(target):  # written by a Core that ran between the first check and the reservation
                raise BackupError("target_not_empty")
            return _restore_into(folder, target, manifest, bundle, provision_keys, reenrol_owner=reenrol_owner)
    finally:
        # The lock file is never unlinked: removing its name while this descriptor (or a Core's) holds the inode would let a new opener
        # lock a different file at the same path. A folder holding only its lock file is empty (keyrestore and the restore both say so).
        os.close(reservation)


def _has_entries(folder: Path) -> bool:
    return any(entry.name != FOLDER_LOCK for entry in folder.iterdir())


def _replacement_access_bundle(target: Path, made: _OwnedNodes, previous: Mapping[str, str]) -> dict[str, str]:
    """The recovered designation key opens history only. A replacement makes a fresh, empty active authority."""
    fresh = dict(previous)
    old = fresh.pop("db:designation.db", None)
    if old is not None:
        fresh["designation_history"] = old
    key = fresh["db:designation.db"] = secrets.token_hex(32)
    marker = target / REPLACEMENT_ANCHOR_FILE
    fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        info = os.fstat(stream.fileno())
        made[marker] = _OwnedNode(_node_identity(info))
        stream.write(replacement_anchor_hint(key).encode("ascii"))
        stream.flush()
        os.fsync(stream.fileno())
        made[marker] = _OwnedNode(_node_identity(info), _file_revision(os.fstat(stream.fileno())))
    return fresh


def _write_device_history_anchor(target: Path, made: _OwnedNodes, installed: Mapping[str, str]) -> None:
    history = installed.get(device_backup.KEY_LABEL)
    if history is None:
        return
    marker = target / device_backup.MARKER
    fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        info = os.fstat(stream.fileno())
        made[marker] = _OwnedNode(_node_identity(info))
        stream.write(device_backup.bind(history))
        stream.flush()
        os.fsync(stream.fileno())
        made[marker] = _OwnedNode(_node_identity(info), _file_revision(os.fstat(stream.fileno())))


def _digest_of(manifest: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def manifest_digest(folder: Path) -> str | None:
    """The digest a restore drill records for this backup, or None when its manifest cannot be read."""
    manifest = _load_manifest(folder)
    return None if manifest is None else _digest_of(manifest)


def _restore_into(
    folder: Path,
    target: Path,
    manifest: dict[str, Any],
    bundle: Mapping[str, str],
    provision_keys: Callable[[Mapping[str, str]], None],
    *,
    reenrol_owner: bool = False,
) -> RestoreReport:
    made: _OwnedNodes = {}
    root = _node_identity(target.lstat())
    digest = _digest_of(manifest)
    report = RestoreReport(target, manifest_sha256=digest)
    try:
        _copy_state(folder, target, manifest, made, report, reenrol_owner=reenrol_owner)
        if not _restore_paths_current(made, target, root):
            raise BackupError("target_not_empty")
        _check_copies(target, manifest, bundle, report)
        installed = _replacement_access_bundle(target, made, bundle) if reenrol_owner else bundle
        _write_device_history_anchor(target, made, installed)
        # Recovered keys must not become active before the verified copies and
        # their directory entries have been flushed.
        sync_directory_tree(target)
        sync_directory(target.parent)
        if not _restore_paths_current(made, target, root):
            raise BackupError("target_not_empty")
        provision_keys(installed)
        return report
    except KeyCommitIncomplete:
        raise  # past the key commit point: the restored files match the new keys, which the next start's recovery finishes installing
    except BaseException:
        _remove_made(made, target, root)
        raise


DRILL_FILE = "restore-drill.json"
DRILL_VALID_DAYS = 90


@dataclass(frozen=True)
class DrillResult:
    """Result of a restore drill: whether it passed and a code naming any failure."""

    ok: bool
    code: str = ""


def run_restore_drill(folder: Path, passphrase: str, scratch: Path, data_dir: Path, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> DrillResult:
    """Prove a backup can really be restored: restore it into `scratch` (a place that must not exist or be empty), check the copy, then remove what the drill created. On success the live data folder gets a
    small marker (the manifest's hash and the time) that the Core reads to allow sensitive domains. Nothing in the live data folder other than that marker is touched."""
    try:
        if scratch.is_symlink() or (scratch.exists() and (not scratch.is_dir() or any(scratch.iterdir()))):
            return DrillResult(False, "target_not_empty")
        # Give the drill an owned directory. Even an empty directory supplied by the
        # owner is not ours to delete, and a normal restore's lock must stay in place.
        parent = scratch if scratch.is_dir() else scratch.parent
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".atlas-restore-drill-", dir=parent) as owned:
            report = restore_backup(folder, passphrase, Path(owned) / "restored", provision_keys=lambda keys: None)
        _write_drill_marker(data_dir, report.manifest_sha256, clock())
    except BackupError as error:
        return DrillResult(False, error.code)
    except OSError:
        return DrillResult(False, "drill_io_failed")
    return DrillResult(True)


def _write_drill_marker(data_dir: Path, digest: str, at: datetime) -> None:
    fd, name = tempfile.mkstemp(prefix=".atlas-drill-", dir=data_dir)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"manifest_sha256": digest, "at": at.isoformat()}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(data_dir / DRILL_FILE)
    finally:
        temporary.unlink(missing_ok=True)


def drill_passed(data_dir: Path, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> bool:
    """True if a restore drill succeeded within the last 90 days. A missing, unreadable or old marker is False."""
    return drill_proof(data_dir, clock) is not None


def drill_proof(data_dir: Path, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> tuple[str, datetime] | None:
    """Which backup (its manifest digest) the last restore drill proved, and when; None if that is missing, unreadable or over 90 days old."""
    try:
        path = data_dir / DRILL_FILE
        with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | os.O_NONBLOCK), "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return None
            marker = json.loads(handle.read(4096))
        at, digest, now = datetime.fromisoformat(marker["at"]), marker["manifest_sha256"], clock()
        if at.utcoffset() is None or now.utcoffset() is None:
            return None  # a drill time must be timezone-aware
        if not isinstance(digest, str) or len(digest) != SHA256_HEX_LENGTH or any(c not in "0123456789abcdef" for c in digest):
            return None
        if not timedelta(0) <= now - at <= timedelta(days=DRILL_VALID_DAYS):  # never in the future, never older than the window
            return None
        return digest, at
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
