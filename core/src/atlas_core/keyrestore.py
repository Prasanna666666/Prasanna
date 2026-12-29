"""Putting recovered store keys into the Keychain so that no failure, interruption or second data folder is left half-replaced.

The store keys are account-wide Keychain items (`atlas-<name>`): one owner, one installation (PRD). So a restore is one account-wide,
serialized transaction, and the installation that owns the live keys is recorded:

1. **Ownership.** `atlas-installation` names the data folder whose files the live keys protect; every start records it add-only (`claim`).
   A restore into a different folder is refused while that folder still holds files, so a working installation is never orphaned. When no
   owner is recorded but live keys exist, ownership is unknown and the restore is refused too.
2. **Serialize.** Any earlier interrupted restore is finished or undone first. The journal (`atlas-restore-journal`, a Keychain item, so
   every data folder's start sees it) is added only if absent and read back: a second restore running at the same time is refused.
3. **Stage.** Each new key is written to an inactive item bound to this transaction (`atlas-staged-<tx>-<name>`, never read by the Core)
   and read back. Live items are not touched, so any failure here, including a failing clean-up, leaves the working installation as it was.
4. **Commit point.** The journal is rewritten with state `committing`. It holds item names, the transaction and the target folder only,
   never a key.
5. **Commit.** Verify every staged or already-promoted key against the witnessed restore set. Each live item takes its staged value and is read back; the journal records it as promoted; only then is the staged item
   removed. A staged item that is missing and was never recorded as promoted is an error, never taken as done. Last, ownership moves to the
   target and the journal is removed. Every step can be repeated.
6. **Recovery.** Before the Core reads any key (in any data folder), `recover` finishes a `committing` journal and undoes a `staging` one,
   so the live keys are always one consistent set, the old one or the new one, with the owner recorded to match.

Every step that reads or changes the journal, the owner record or the live keys runs under one account-wide, cross-process lock (`guard`):
a restore holds it from its first recovery to its last promotion, and a starting Core holds it across recovery, the ownership check and
its key reads (`open_keys`). So a live transaction is never mistaken for an interrupted one, and two recoveries never run at once.
A start refuses a data folder that does not own the live keys (`not_owner`) unless the recorded owner no longer holds files and this folder
is new. A folder is in use while it holds files or while its folder lock is held: a starting Core takes that lock before its key read and
keeps it for its life (so the gap between its key read and its first store is covered), and a restore holds its target's lock (`reserve`)
from before the first file is copied until its keys are active, so no Core can start on a partly restored folder. When the commit point's write may have persisted but cannot be confirmed, the journal is read again under the same lock: the target's
files are kept unless the journal is confirmed not to have reached the commit point.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Protocol, TypeVar

from .folder_lock import FOLDER_LOCK
from .folder_lock import take as take_folder_lock

T = TypeVar("T")
TargetIdentity = tuple[int, int, int, int]
_BOUND_TARGET: ContextVar[tuple[Path, TargetIdentity] | None] = ContextVar("atlas_restore_target", default=None)
ACCOUNT_LOCK = Path.home() / "Library" / "Application Support" / "Atlas" / "key-restore.lock"  # one per account, like the keys
LOCK_WAIT = 30.0

JOURNAL_ITEM, OWNER_ITEM = "atlas-restore-journal", "atlas-installation"
LIVE_PREFIX, STAGED_PREFIX = "atlas-", "atlas-staged-"
KEY_ITEMS = {
    "tasks.db": "task-store",
    "designation.db": "designation-store",
    "edits.db": "edits-store",
    "finance-records.db": "finance-records",
    "health-records.db": "health-records",
    "memory.db": "memory-store",
}
BUNDLE_ITEMS = {"documents_index": "documents-index", "model_record": "model-record"}
HISTORY_BUNDLE_ITEMS = {
    "designation_history": "designation-history-store",
    "designation_history_chain": "designation-history-chain-store",
    "paired_device_history": "paired-device-history",
}
REPLACEMENT_ANCHOR_FILE = "replacement-designation-anchor"
_LIVE_SERVICES = frozenset(
    LIVE_PREFIX + name for name in (*KEY_ITEMS.values(), *BUNDLE_ITEMS.values(), *HISTORY_BUNDLE_ITEMS.values())
) | frozenset({"atlas-mail-index"})
_JOURNAL_FIELDS = frozenset({"tx", "state", "target", "services", "promoted"})
_JOURNAL_LENGTH = 16_384
_TARGET_LENGTH = 4096
_CURRENT_JOURNAL_FIELDS = _JOURNAL_FIELDS | {"key_proof"}
_BOUND_JOURNAL_FIELDS = _CURRENT_JOURNAL_FIELDS | {"target_identity"}
_IDENTITY_FIELDS = 4
_KEY_PROOF_FORMAT = re.compile(r"[0-9a-f]{64}\Z")
_TX_FORMAT = re.compile(r"[0-9a-f]{16}\Z")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def replacement_anchor_hint(key: str) -> str:
    """Return the replacement anchor hint for a key, derived from the key with a fixed label."""
    return hashlib.sha256(b"atlas-replacement-designation-v1\0" + key.encode("utf-8")).hexdigest()


def replacement_anchor_namespace(data_dir: Path, key: str) -> str | None:
    """Return the replacement anchor namespace recorded in the data folder for a key, or None when there is none."""
    marker = data_dir / REPLACEMENT_ANCHOR_FILE
    try:
        try:
            fd = os.open(marker, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None  # ordinary installations keep their existing rollback anchor
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise KeyRestoreError("replacement_anchor_invalid")
            expected = replacement_anchor_hint(key)
            if os.read(fd, 65) != expected.encode("ascii"):
                raise KeyRestoreError("replacement_anchor_invalid")
            return expected
        finally:
            os.close(fd)
    except OSError:
        raise KeyRestoreError("replacement_anchor_invalid") from None


class KeyItems(Protocol):
    """Store for key items kept in the operating-system key store, by service name."""

    def read(self, service: str) -> str | None:
        """Return the value stored under a service name, or None when there is none."""
        ...

    def write(self, service: str, value: str) -> None:
        """Store a value under a service name."""
        ...

    def delete(self, service: str) -> None:
        """Remove the value stored under a service name."""
        ...

    def add_if_absent(self, service: str, value: str) -> None:
        """Store a value under a service name only when no value is already stored."""
        ...


class KeyRestoreError(Exception):
    """A key restore was refused or could not be verified. `code` names why; carries no key."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class KeyCommitIncomplete(KeyRestoreError):
    """Raised after the commit point: the new key set is complete and the next start's recovery finishes installing it, so the restored files
    that match it must be kept."""


def _staged(tx: str, live: str) -> str:
    return f"{STAGED_PREFIX}{tx}-{live.removeprefix(LIVE_PREFIX)}"


def _unique_json_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise KeyRestoreError("journal_unreadable")
    return fields


def _valid_target(value: object) -> bool:
    if not isinstance(value, str) or not 1 < len(value) <= _TARGET_LENGTH:
        return False
    if not value.startswith("/") or value.startswith("//") or _CONTROL.search(value) or os.path.normpath(value) != value:
        return False
    try:
        return len(value.encode("utf-8")) <= _TARGET_LENGTH
    except UnicodeEncodeError:
        return False


def _valid_services(value: object) -> bool:
    return (
        isinstance(value, list)
        and 1 <= len(value) <= len(_LIVE_SERVICES)
        and all(isinstance(service, str) and service in _LIVE_SERVICES for service in value)
        and len(set(value)) == len(value)
    )


def _valid_proof(proof: object, services: list[str]) -> bool:
    return (
        isinstance(proof, dict)
        and proof.keys() == set(services)
        and all(isinstance(digest, str) and _KEY_PROOF_FORMAT.fullmatch(digest) for digest in proof.values())
    )


def _key_proof(tx: str, name: str, value: str) -> str:
    # Scoped fingerprint of an independently generated store key, never the key itself.
    return hashlib.sha256(f"atlas-key-restore:{tx}:{name}:".encode() + value.encode()).hexdigest()


def _journal(items: KeyItems) -> dict[str, Any] | None:
    raw = items.read(JOURNAL_ITEM)
    if raw is None:
        return None
    if len(raw) > _JOURNAL_LENGTH:
        raise KeyRestoreError("journal_unreadable")
    try:
        record = json.loads(raw, object_pairs_hook=_unique_json_fields)
    except (ValueError, RecursionError):
        raise KeyRestoreError("journal_unreadable") from None
    if not isinstance(record, dict) or record.keys() not in (_JOURNAL_FIELDS, _CURRENT_JOURNAL_FIELDS, _BOUND_JOURNAL_FIELDS):
        raise KeyRestoreError("journal_unreadable")
    tx, state, target, services, promoted = (record[key] for key in ("tx", "state", "target", "services", "promoted"))
    if not (_journal_core_ok(tx, state, target, services, promoted) and _journal_optional_ok(record, services)):
        raise KeyRestoreError("journal_unreadable")
    return record


def _journal_core_ok(tx: object, state: object, target: object, services: Any, promoted: object) -> bool:
    return (
        isinstance(tx, str)
        and _TX_FORMAT.fullmatch(tx) is not None
        and state in ("staging", "committing")
        and _valid_target(target)
        and _valid_services(services)
        and isinstance(promoted, list)
        and promoted == services[: len(promoted)]
        and (state != "staging" or not promoted)
    )


def _journal_optional_ok(record: dict[str, Any], services: Any) -> bool:
    return ("key_proof" not in record or _valid_proof(record["key_proof"], services)) and (
        "target_identity" not in record or _valid_identity(record["target_identity"])
    )


def _valid_identity(value: object) -> bool:
    return isinstance(value, list) and len(value) == _IDENTITY_FIELDS and all(type(part) is int and part >= 0 for part in value)


def _folder_identity(target: Path) -> TargetIdentity:
    try:
        directory = os.open(target, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            root = os.fstat(directory)
            named = target.lstat()
            lock = os.stat(FOLDER_LOCK, dir_fd=directory, follow_symlinks=False)
        finally:
            os.close(directory)
    except OSError:
        raise KeyRestoreError("restore_target_changed") from None
    if (
        root.st_uid != os.geteuid()
        or lock.st_uid != os.geteuid()
        or not stat.S_ISREG(lock.st_mode)
        or lock.st_nlink != 1
        or (root.st_dev, root.st_ino) != (named.st_dev, named.st_ino)
    ):
        raise KeyRestoreError("restore_target_changed")
    return root.st_dev, root.st_ino, lock.st_dev, lock.st_ino


@contextmanager
def bind_reserved_target(target: Path, reservation: int) -> Iterator[None]:
    """Bind the Keychain call to the original restore folder and its already-held lock."""
    identity = _folder_identity(target)
    held = os.fstat(reservation)
    if (held.st_dev, held.st_ino) != identity[2:]:
        raise KeyRestoreError("restore_target_changed")
    slot = _BOUND_TARGET.set((target.resolve(), identity))
    try:
        yield
    finally:
        _BOUND_TARGET.reset(slot)


def _require_same_target(record: dict[str, Any]) -> None:
    saved = record.get("target_identity")
    if saved is not None and list(_folder_identity(Path(record["target"]))) != saved:
        raise KeyRestoreError("restore_target_changed")


def _save(items: KeyItems, record: dict[str, Any]) -> None:
    text = json.dumps(record, sort_keys=True)
    items.write(JOURNAL_ITEM, text)
    if items.read(JOURNAL_ITEM) != text:
        raise KeyRestoreError("verify")


def _discard_staged(items: KeyItems, tx: str, services: Iterable[str]) -> bool:
    """Best effort: an inactive item that cannot be removed now is harmless (the Core never reads it). Returns whether all were removed; if not,
    the journal is kept so the next recovery retries."""
    clean = True
    for live in services:
        try:
            items.delete(_staged(tx, live))
        except Exception:  # noqa: BLE001 - a failed clean-up is retried by the next recovery, never a reason to touch a live key
            clean = False
    return clean


def _verified_key(items: KeyItems, record: dict[str, Any], live: str, *, promoted: bool) -> str:
    tx = record["tx"]
    staged = _staged(tx, live)
    value = items.read(live if promoted else staged)
    if value is None:
        raise KeyRestoreError("promoted_missing" if promoted else "staged_missing")
    proof = record.get("key_proof")
    if proof is not None and not secrets.compare_digest(_key_proof(tx, live, value), proof[live]):
        raise KeyRestoreError("key_proof_mismatch")
    if proof is None and promoted:
        # Old journals have no fingerprint. Compare the staged key if it still exists.
        previous = items.read(staged)
        if previous is not None and previous != value:
            raise KeyRestoreError("key_proof_mismatch")
    return value


def _commit(items: KeyItems, record: dict[str, Any]) -> None:
    tx, promoted, services = record["tx"], record["promoted"], record["services"]
    _require_same_target(record)
    # Do not make a further promotion if another expected key already failed verification.
    for live in services:
        _verified_key(items, record, live, promoted=live in promoted)
    for live in services:
        _require_same_target(record)
        if live not in promoted:
            value = _verified_key(items, record, live, promoted=False)
            items.write(live, value)
            if items.read(live) != value:
                raise KeyRestoreError("verify")
            promoted.append(live)
            _save(items, record)
        items.delete(_staged(tx, live))
    for live in services:
        _verified_key(items, record, live, promoted=True)
    _require_same_target(record)
    target = record["target"]
    items.write(OWNER_ITEM, target)
    if items.read(OWNER_ITEM) != target:
        raise KeyRestoreError("verify")
    items.delete(JOURNAL_ITEM)


def _holds_files(folder: Path) -> bool:
    return folder.is_dir() and any(entry.name != FOLDER_LOCK for entry in folder.iterdir())


def _live(folder: Path) -> bool:
    """Whether a process holds the folder's lock: a Core that has started (it takes the lock before reading any key and keeps it for its life,
    so this covers the window after its key read and before its stores exist) or a restore that has reserved the folder."""
    try:
        fd = take_folder_lock(folder, create=False)
    except FileNotFoundError:
        return False
    except OSError:
        return True  # locked or unsafe to inspect: never treat it as available for key replacement
    os.close(fd)
    return False


def _in_use(folder: Path) -> bool:
    return _holds_files(folder) or _live(folder)


def reserve(folder: Path) -> int:
    """Take a restore target's own folder lock (the one a starting Core takes first), so no Core can start there while files are copied and the
    keys activated. Returns the descriptor; closing it releases the reservation."""
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        return take_folder_lock(folder, create=True)
    except OSError:
        raise KeyRestoreError("target_in_use") from None


@contextmanager
def guard(lock: Path, wait: float = LOCK_WAIT) -> Iterator[None]:
    """The account-wide, cross-process lock around every key-restore step. Released when the process ends, so a crash never leaves it held."""
    lock.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    except OSError:
        raise KeyRestoreError("unsafe_lock") from None
    try:
        meta = os.fstat(fd)
        if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.geteuid() or meta.st_nlink != 1 or stat.S_IMODE(meta.st_mode) & 0o077:
            raise KeyRestoreError("unsafe_lock")
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise KeyRestoreError("busy") from None
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)  # closing the descriptor releases the lock


def verify_owner(items: KeyItems, data_dir: Path) -> None:
    """Called under `guard`. Records, add-only, that this folder owns the live keys (the first start, or an installation from before ownership
    was recorded), then refuses unless it really does. A new, empty folder takes over only from a recorded owner that no longer holds files."""
    here = str(data_dir.resolve())
    if not _valid_target(here):
        raise KeyRestoreError("unsafe_restore_scope")
    items.add_if_absent(OWNER_ITEM, here)
    owner = items.read(OWNER_ITEM)
    if owner == here:
        return
    if not _valid_target(owner) or owner is None:
        raise KeyRestoreError("verify")
    if _in_use(Path(owner)) or _holds_files(data_dir):  # this folder's own lock is held by this start, so only its files count
        raise KeyRestoreError("not_owner")  # the keys protect another folder's files, or this folder's files are not under these keys
    items.write(OWNER_ITEM, here)
    if items.read(OWNER_ITEM) != here:
        raise KeyRestoreError("verify")


def open_keys(items: KeyItems, data_dir: Path, lock: Path | None, read: Callable[[], T]) -> T:
    """A starting Core's whole key step under the lock: finish or undo an interrupted restore, verify that this folder owns the keys, read them."""
    with guard(lock or ACCOUNT_LOCK):
        recover(items)
        verify_owner(items, data_dir)
        return read()


def _commit_point_persisted(items: KeyItems, record: dict[str, Any]) -> bool:
    """Whether the `committing` journal may be in the Keychain after its write could not be confirmed: true unless it reads back as not committed."""
    try:
        stored = _journal(items)
    except Exception:  # noqa: BLE001 - unreadable: it may have persisted, so the restored files are kept for recovery to resolve
        return True
    return stored is not None and stored.get("tx") == record["tx"] and stored.get("state") == "committing"


def provision(
    items: KeyItems,
    keys: Mapping[str, str],
    target: Path,
    lock: Path | None = None,
    *,
    require_reservation: bool = False,
) -> None:
    """Install `keys` (live item name -> value) as one unit for the installation in `target`, recoverably and serialized account-wide."""
    with guard(lock or ACCOUNT_LOCK):
        _provision(items, keys, target, require_reservation=require_reservation)


def _validate_replacement_scope(items: KeyItems, target: Path, services: list[str]) -> None:
    if not _valid_services(services) or not _valid_target(str(target)):
        raise KeyRestoreError("unsafe_restore_scope")
    owner = items.read(OWNER_ITEM)
    if owner is None:
        if any(items.read(live) for live in services):
            raise KeyRestoreError("owner_unknown")  # live keys whose installation is unrecorded
    elif not _valid_target(owner):
        raise KeyRestoreError("owner_unknown")
    elif Path(owner) != target and _in_use(Path(owner)):
        raise KeyRestoreError("another_installation")  # replacing the keys would orphan that folder's files


def _provision(items: KeyItems, keys: Mapping[str, str], target: Path, *, require_reservation: bool) -> None:
    recover(items)  # an earlier interrupted restore is finished or undone before this one starts
    target, services = target.resolve(), list(keys)
    _validate_replacement_scope(items, target, services)
    tx = secrets.token_hex(8)
    record: dict[str, Any] = {
        "tx": tx,
        "state": "staging",
        "target": str(target),
        "services": services,
        "promoted": [],
        "key_proof": {name: _key_proof(tx, name, value) for name, value in keys.items()},
    }
    bound = _BOUND_TARGET.get()
    if bound is not None and bound[0] == target:
        record["target_identity"] = list(bound[1])
    elif require_reservation or bound is not None:
        raise KeyRestoreError("restore_target_changed")
    _require_same_target(record)
    items.add_if_absent(JOURNAL_ITEM, json.dumps(record, sort_keys=True))
    if _journal(items) != record:
        raise KeyRestoreError("restore_in_progress")  # another restore added its journal first
    try:
        for live, value in keys.items():
            items.write(_staged(tx, live), value)
            if items.read(_staged(tx, live)) != value:
                raise KeyRestoreError("verify")
    except BaseException:
        if _discard_staged(items, tx, services):
            items.delete(JOURNAL_ITEM)
        raise
    record["state"] = "committing"
    try:
        _require_same_target(record)
        _save(items, record)  # the commit point: from here the new set is completed, never abandoned
    except Exception as error:
        if _commit_point_persisted(items, record):
            raise KeyCommitIncomplete("commit_unconfirmed") from error  # kept: recovery under the lock finishes it
        if _discard_staged(items, tx, services):
            items.delete(JOURNAL_ITEM)
        raise
    try:
        _commit(items, record)
    except Exception as error:
        raise KeyCommitIncomplete("commit_incomplete") from error


def recover(items: KeyItems) -> str:
    """Called under `guard`. Finish or undo an interrupted key restore, whichever data folder is starting. Returns 'none', 'completed' (rolled
    forward) or 'discarded'."""
    record = _journal(items)
    if record is None:
        return "none"
    if record.get("state") == "committing":
        _commit(items, record)
        return "completed"
    if _discard_staged(items, record["tx"], [str(s) for s in record["services"]]):
        items.delete(JOURNAL_ITEM)
    return "discarded"
