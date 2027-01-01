"""Storage usage and disk pressure (Stage 4; UC-044). Reports what the Core's own data uses, by category, and what the Core may do about pressure.

The rule that matters: pressure can PAUSE derived work (cache rebuilds, index growth, new backups) and tell the owner; it can never delete an original, a task, a grant or a backup, and nothing is dropped
silently. Derived data (the indexes) is the only thing the owner may ask to have rebuilt, and that is an explicit action, not a pressure response.
"""

from __future__ import annotations

import shutil
import stat
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

GIB = 1 << 30
LOW_FREE_FRACTION, CRITICAL_FREE_FRACTION = 0.10, 0.03
LOW_FREE_BYTES, CRITICAL_FREE_BYTES = 10 * GIB, 2 * GIB

CATEGORIES = {
    "tasks": ("tasks.db", "tasks.db-wal", "tasks.db-shm"),
    "designation": ("designation.db", "designation.db-wal", "designation.db-shm", "clients.json", "devices.json", "core.lock"),
    "owner_edits": ("edits.db", "edits.db-wal", "edits.db-shm"),
    "sensitive_records": (  # the Finance and Health stores, together: named by file, never by source type
        "finance-records.db",
        "finance-records.db-wal",
        "finance-records.db-shm",
        "health-records.db",
        "health-records.db-wal",
        "health-records.db-shm",
    ),
    "action_audit": ("actions-audit.jsonl", "actions-idempotency.jsonl", "sync-receipts.jsonl"),
    "indexes": (
        "documents.db",
        "documents.db-wal",
        "documents.db-shm",
        "mail.db",
        "mail.db-wal",
        "mail.db-shm",
        "mail-mirror.db",
        "mail-mirror.db-wal",
        "mail-mirror.db-shm",
    ),
}
# what pressure may do, by level; every entry pauses or warns, none deletes
ACTIONS = {
    "ok": (),
    "low": ("tell_owner", "defer_index_growth", "defer_new_backups_to_other_volume"),
    "critical": ("tell_owner", "pause_index_growth", "refuse_new_backups_here"),
}
NEVER = ("delete_original", "delete_task", "delete_grant", "delete_backup")


@dataclass(frozen=True)
class StorageReport:
    """Storage usage: bytes by category, free bytes and total bytes."""

    bytes_by_category: dict[str, int]
    free_bytes: int
    total_bytes: int
    pressure: str  # ok | low | critical
    actions: tuple[str, ...]
    budget_bytes: int | None
    over_budget: bool


def purge_retired(folder: Path, *, files: Sequence[str] = (), directories: Sequence[str] = ()) -> list[str]:
    """Remove the named leftovers of a removed feature from `folder`: exactly these names, a file only when it is a plain file and a folder only when
    it is a real folder, so a link is never followed or touched. Returns the names that could not be removed; the next start tries them again."""
    left = []
    wanted = [(name, stat.S_ISREG, Path.unlink) for name in files] + [(name, stat.S_ISDIR, shutil.rmtree) for name in directories]
    for name, expected, remove in wanted:
        path = folder / name
        try:
            if expected(path.lstat().st_mode):
                remove(path)
        except FileNotFoundError:
            continue
        except OSError:
            left.append(name)
    return left


def _file_info(path: Path) -> tuple[int, int]:
    try:
        info = path.lstat()
    except FileNotFoundError:
        # A background writer may have replaced or removed this name since listing it.
        return 0, 0
    return info.st_mode, info.st_size


def _size(path: Path) -> int:
    mode, size = _file_info(path)
    if stat.S_ISREG(mode):
        return size
    if not stat.S_ISDIR(mode):
        return 0
    total = 0
    for child in path.rglob("*"):
        mode, size = _file_info(child)
        if stat.S_ISREG(mode):
            total += size
    return total


def cache_bytes(data_dir: Path, source_type: str) -> int:
    """Bytes of the named local derived database, including its sidecars; not the source originals."""
    stem = f"{source_type}.db"
    return sum(_size(data_dir / (stem + ending)) for ending in ("", "-wal", "-shm"))


def pressure_of(free: int, total: int) -> str:
    """`critical` below 3% free or 2 GiB; `low` below 10% free or 10 GiB; otherwise `ok`. Either the fraction or the absolute floor trips it, whichever is stricter."""
    if free < max(total * CRITICAL_FREE_FRACTION, CRITICAL_FREE_BYTES):
        return "critical"
    if free < max(total * LOW_FREE_FRACTION, LOW_FREE_BYTES):
        return "low"
    return "ok"


def report(
    data_dir: Path,
    *,
    backups_dir: Path | None = None,
    backup_paths: Sequence[Path] | None = None,
    budget_bytes: int | None = None,
    usage: Callable[[Path], tuple[int, int, int]] = shutil.disk_usage,
) -> StorageReport:
    """What the Core's data uses, where. Originals are never copied into the data folder, so they are not counted: the report says what Atlas itself holds."""
    counted: dict[str, int] = {name: sum(_size(data_dir / f) for f in files) for name, files in CATEGORIES.items()}
    known = {f for files in CATEGORIES.values() for f in files} | {"models", "history"}
    counted["models"] = _size(data_dir / "models")
    counted["history"] = _size(data_dir / "history")
    counted["other"] = sum(_size(p) for p in data_dir.iterdir() if p.name not in known) if data_dir.exists() else 0
    if backup_paths is not None:
        counted["backups"] = sum(_size(path) for path in backup_paths)
    elif backups_dir is not None:
        counted["backups"] = _size(backups_dir)
    total, _used, free = usage(data_dir if data_dir.exists() else data_dir.parent)
    level = pressure_of(free, total)
    held = sum(counted.values())
    return StorageReport(counted, free, total, level, ACTIONS[level], budget_bytes, budget_bytes is not None and held > budget_bytes)


def status(r: StorageReport) -> dict[str, Any]:
    """The owner's storage view (API 1.1 `StorageStatus`; UC-044, UC-L24): what Atlas holds by category, the free space, the pressure level, what Atlas is
    doing about it (telling the owner, pausing or deferring derived work) and what it never does (delete an original, a task, a grant or a backup). Codes and
    sizes only, never a file name or a path; the app turns them into plain words."""
    return {
        "pressure": r.pressure,
        "free_bytes": r.free_bytes,
        "total_bytes": r.total_bytes,
        "categories": [{"category": name, "bytes": size} for name, size in r.bytes_by_category.items()],
        "doing": list(r.actions),
        "never": list(NEVER),
        "budget_bytes": r.budget_bytes,
        "over_budget": r.over_budget,
    }
