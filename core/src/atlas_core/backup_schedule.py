"""Scheduled backups to a destination the owner chose, with retention (Stage 4; UC-L15, S4-X02).

The backup itself is `backup.create_backup` (verified before it is renamed into place); this module decides WHERE and WHEN, and how many to keep:

* **Destination.** A folder the owner chose: an absolute path to an existing folder, writable (a probe file is created and removed), and never inside the Core's data folder. Whether it is a network share
  is left to what the operating system reports through those checks; nothing here inspects it further. A destination that is missing at backup time (an unplugged disk) is reported, never created.
* **Schedule.** Daily at an hour the owner chose (local time), persisted in the data folder and run by the Core's background tick. A day's backup is attempted once; when the destination is missing it
  is skipped and reported (`destination_missing`), and tried again on a later tick of the same day, so plugging the disk back in is enough.
* **Restore drill.** After a backup that verified, the same tick restores that backup into a scratch place (`backup.run_restore_drill`, as the owner's `drill` command does) when the last drill is 30 days old or missing. It uses the recovery passphrase the keychain already holds for verification; if that is unavailable the result is recorded as `not_run_passphrase_not_available` and the backup stands. A backup that does not verify is never drilled.
* **Retention.** After a backup, the newest `keep` backups that verify under this installation's store keys are kept and older verified ones are removed. A backup that does not verify is never
  deleted. Only folders named exactly as this module names them are ever considered, a link is never followed, and the newest verified backup is never deleted (`keep` is at least 1).
* **Content-free state.** The settings file and the status hold codes, counts, times and the destination the owner chose; never a key, a passphrase or a row.

The keys and the recovery passphrase are the `BackupEngine` seam (the OS keychain); tests use synthetic keys.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Protocol

from .backup import (
    MANIFEST,
    BackupError,
    DrillResult,
    VerifyResult,
    create_backup,
    drill_proof,
    manifest_digest,
    run_restore_drill,
    storage_inventory,
    verify_backup,
)

SETTINGS_FILE = "backup-settings.json"
DEFAULT_KEEP, MAX_KEEP = 7, 30
DRILL_INTERVAL = timedelta(days=30)  # the scheduled tick re-proves the newest verified backup this often (the Finance/Health gate allows 90 days)
BACKUP_NAME = re.compile(r"atlas-backup-(\d{8}T\d{6}Z)\Z")  # exactly what create_backup names a finished backup
DESTINATION_STATES = ("ready", "not_set", "not_absolute", "missing", "not_a_folder", "not_writable", "inside_data_folder")
OUTCOMES = frozenset(
    {
        "backed_up",
        "verified",
        "no_backup_yet",
        "could_not_complete",
        "verification_failed",
        "recovery_phrase_not_set",
        *(f"destination_{state}" for state in DESTINATION_STATES if state != "ready"),
        *(
            "weak_passphrase",
            "nothing_to_back_up",
            "not_enough_space",
            "backup_exists",
            "missing_db_key",
            "memory_not_available",
            "access_history_unavailable",
            "backup_destination_changed",
        ),  # create_backup's refusals
        *(
            "bad_manifest",
            "missing_file",
            "size_mismatch",
            "hash_mismatch",
            "bad_passphrase",
            "manifest_not_authentic",
            "db_unreadable",
            "integrity_failed",
            "count_mismatch",
            "action_state_mismatch",
        ),  # verify_backup's
    }
)


class BackupEngine(Protocol):
    """Makes and authenticates backups of one data folder using its store keys and the recovery passphrase."""

    def make(self, destination: Path) -> Path:
        """Create a backup in the destination folder and return the path of the new backup."""
        ...

    def verify(self, folder: Path) -> VerifyResult:
        """Check a backup folder and return its verification result."""
        ...


@dataclass
class KeyedBackups:
    """The engine over `create_backup`/`verify_backup`: `db_keys` and `keys` as `create_backup` takes them, and the recovery passphrase read only when it is needed."""

    data_dir: Path
    db_keys: Mapping[str, str]
    keys: Mapping[str, str]
    passphrase: Callable[[], str]
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)

    history_keys: Callable[[], Mapping[str, str]] = dict

    def _backup_keys(self) -> dict[str, str]:
        return {**self.keys, **self.history_keys()}

    def make(self, destination: Path, *, owner_active: Callable[[], bool] = lambda: True) -> Path:
        """Create a backup in the destination folder while the owner is active and return its path."""
        return create_backup(
            self.data_dir,
            destination,
            db_keys=self.db_keys,
            keys=self._backup_keys(),
            passphrase=self.passphrase(),
            clock=self.clock,
            destination_current=owner_active,
        )

    def make_with_memory(self, destination: Path, expected: str, *, owner_active: Callable[[], bool] = lambda: True) -> Path:
        """Create a backup that also records the expected memory state and return its path."""
        return create_backup(
            self.data_dir,
            destination,
            db_keys=self.db_keys,
            keys=self._backup_keys(),
            passphrase=self.passphrase(),
            clock=self.clock,
            include_memory=True,
            destination_current=lambda: owner_active() and memory_destination_stamp(destination) == expected,
        )

    def verify(self, folder: Path) -> VerifyResult:
        """Check a backup folder with the stored passphrase and database keys."""
        return verify_backup(folder, self.passphrase(), db_keys=self.db_keys)

    def drill(self, folder: Path, scratch: Path) -> DrillResult:
        """The same restore drill as the owner's `drill` command, with the recovery passphrase the verification step already reads from the keychain."""
        return run_restore_drill(folder, self.passphrase(), scratch, self.data_dir, self.clock)


def memory_destination_stamp(path: Path) -> str | None:
    """Bind the owner opt-in to a directory, not only to a folder name or mounted volume path."""
    try:
        resolved = path.resolve(strict=True)
        if not resolved.is_dir():
            return None
        info = resolved.stat()
    except OSError:
        return None
    data = os.fsencode(resolved) + f":{info.st_dev}:{info.st_ino}".encode("ascii")
    return hashlib.sha256(data).hexdigest()


def destination_state(raw: str | None, data_dir: Path) -> str:  # noqa: PLR0911  (one return per reason, each a code)
    """Why a destination can or cannot be used right now, as one code from DESTINATION_STATES. Only reads, except a probe file that is created exclusively and removed at once."""
    if raw is None:
        return "not_set"
    path = Path(raw)
    if not path.is_absolute():
        return "not_absolute"
    resolved, data = path.resolve(), data_dir.resolve()
    if resolved == data or resolved.is_relative_to(data):
        return "inside_data_folder"  # a backup inside the folder it protects is lost with it
    if not resolved.exists():
        return "missing"
    if not resolved.is_dir():
        return "not_a_folder"
    probe = resolved / f".atlas-probe-{secrets.token_hex(6)}"
    try:
        os.close(os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        probe.unlink()
    except OSError:
        return "not_writable"  # what the operating system reports (read-only volume, permissions, an unreachable share)
    return "ready"


class BackupSchedule:
    """The owner's backup settings, the daily schedule, retention and the last outcome, persisted in `data_dir/backup-settings.json`."""

    def __init__(
        self,
        data_dir: Path,
        engine: BackupEngine,
        clock: Callable[[], datetime],
        tz: tzinfo | None = None,
        *,
        storage_allows: Callable[[Path], bool] | None = None,
    ) -> None:
        self._data_dir, self._engine, self._clock, self._tz = data_dir, engine, clock, tz
        self._storage_allows = storage_allows
        self._file = data_dir / SETTINGS_FILE
        self._lock = threading.Lock()  # the tick thread and the API thread
        self._state = self._load()
        self._verified_folder: Path | None = None  # the backup the last run verified, the only one a scheduled drill may prove

    # ---- persisted state ---------------------------------------------------------------------------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        state: dict[str, Any] = {
            "destination": None,
            "daily_hour": None,
            "keep": DEFAULT_KEEP,
            "last_outcome": None,
            "last_outcome_at": None,
            "last_day": None,
            "include_memory": False,
            "memory_destination_stamp": None,
            "verified_backups": 0,
            "latest_verified_at": None,
            "last_drill_outcome": None,
            "last_drill_at": None,
        }
        try:
            stored = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return state  # never set, or damaged: the schedule is off until the owner sets it again
        if isinstance(stored, dict):
            state.update({k: v for k, v in stored.items() if k in state})
        saved = state["memory_destination_stamp"]
        if not isinstance(saved, str) or not re.fullmatch(r"[a-f0-9]{64}", saved):
            state["memory_destination_stamp"] = None
        state["include_memory"] = state["include_memory"] is True and state["memory_destination_stamp"] is not None
        return state

    def _save(self) -> None:
        temporary = self._file.with_name(f".{SETTINGS_FILE}.{secrets.token_hex(4)}")
        temporary.write_text(json.dumps(self._state, sort_keys=True), encoding="utf-8")
        os.chmod(temporary, 0o600)
        os.replace(temporary, self._file)

    def _record(self, outcome: str) -> None:
        self._state["last_outcome"] = outcome if outcome in OUTCOMES else "could_not_complete"  # a code the contract does not know is never shown
        self._state["last_outcome_at"] = self._clock().isoformat()
        self._save()

    # ---- what the owner sees and sets --------------------------------------------------------------------------------------------------------------
    def status(self, refused: str | None = None) -> dict[str, Any]:
        """Return the backup schedule status, including the destination state and any refusal."""
        s = self._state
        state = destination_state(s["destination"], self._data_dir)
        out: dict[str, Any] = {
            "destination": s["destination"],
            "destination_state": state,
            "daily_hour": s["daily_hour"],
            "keep": s["keep"],
            "verified_backups": s["verified_backups"],
            "latest_verified_at": s["latest_verified_at"],
            "last_outcome": s["last_outcome"],
            "last_outcome_at": s["last_outcome_at"],
            "storage_inventory": storage_inventory(include_memory=s["include_memory"] is True),
            "include_memory": s["include_memory"] is True,
            "can_include_memory": self._memory_supported(),
        }
        if state == "ready" and self._memory_supported():
            stamp = memory_destination_stamp(Path(s["destination"]))
            if stamp is not None:
                out["memory_destination_stamp"] = stamp
        out["recovery"], out["restore_verified_at"] = self._recovery(state)
        if refused is not None:
            direct = {"memory_not_available", "backup_authority_ended", "backup_destination_changed"}
            out["refused"] = refused if refused in direct else f"destination_{refused}"
        return out

    def configure(self, body: Mapping[str, Any], *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Set any of the destination (or None to clear it), the daily hour (or None to turn the schedule off) and how many verified backups to keep. A destination that cannot be used is refused with
        its code and nothing is changed."""
        with self._lock:
            if not owner_active():
                return self.status(refused="backup_authority_ended")
            if body.get("destination") is not None:
                state = destination_state(str(body["destination"]), self._data_dir)
                if state != "ready":
                    return self.status(refused=state)
            if not owner_active():
                return self.status(refused="backup_authority_ended")
            try:
                approved = self._checked_memory_destination(body)
            except BackupError as error:
                return self.status(refused=error.code)
            updated = {**self._state, **{key: body[key] for key in ("destination", "daily_hour", "keep", "include_memory") if key in body}}
            if updated["destination"] != self._state["destination"]:
                # Verification and the daily attempt belong to the chosen folder, never to its replacement.
                updated.update(verified_backups=0, latest_verified_at=None, last_outcome=None, last_outcome_at=None, last_day=None)
                if "include_memory" not in body:
                    updated["include_memory"] = False
            if "include_memory" in body or not updated["include_memory"]:
                updated["memory_destination_stamp"] = approved
            if not owner_active():
                return self.status(refused="backup_authority_ended")
            previous = self._state
            self._state = updated
            try:
                self._save()
            except OSError:
                self._state = previous
                raise
            return self.status()

    def _checked_memory_destination(self, body: Mapping[str, Any]) -> str | None:
        if body.get("include_memory") is not True:
            return None
        if not self._memory_supported():
            raise BackupError("memory_not_available")
        destination = body.get("destination", self._state["destination"])
        state = destination_state(destination, self._data_dir)
        if state != "ready":
            raise BackupError(state)
        approved = memory_destination_stamp(Path(destination))
        if destination != self._state["destination"] or approved is None or approved != body.get("reviewed_destination"):
            raise BackupError("backup_destination_changed")
        return approved

    def _recovery(self, state: str) -> tuple[str, str | None]:
        """UC-L15: whether the newest backup is only integrity-checked, or also proven by a restore drill (which needs the recovery key)."""
        s = self._state
        if state != "ready" or s["latest_verified_at"] is None or s["last_outcome"] not in (None, "backed_up", "verified"):
            return "none", None
        try:
            backups = self._backups(Path(s["destination"]).resolve())
        except OSError:
            return "none", None
        if not backups or _time_of(backups[0]) != s["latest_verified_at"]:
            return "none", None
        proof = drill_proof(self._data_dir, self._clock)
        if proof is not None and proof[0] == manifest_digest(backups[0]):
            return "restore_verified", proof[1].isoformat()
        return "integrity_only", None

    # ---- running ---------------------------------------------------------------------------------------------------------------------------------
    def _backups(self, destination: Path) -> list[Path]:
        """The finished backups in `destination`, newest first: only folders named exactly as create_backup names them, never a link."""
        found = [p for p in destination.iterdir() if BACKUP_NAME.match(p.name) and not p.is_symlink() and p.is_dir()]
        return sorted(found, key=lambda p: p.name, reverse=True)

    def usage_paths(self) -> tuple[Path, ...] | None:
        """Atlas bundles in the chosen destination. Listing them does not write or open a backup."""
        raw = self._state["destination"]
        if not isinstance(raw, str) or not Path(raw).is_absolute():
            return None
        try:
            destination = Path(raw).resolve()
            if destination.is_relative_to(self._data_dir.resolve()):
                return None
            return tuple(path for path in self._backups(destination) if (path / MANIFEST).is_file())
        except OSError:
            return None  # the destination is unavailable; the storage report still works

    def _prune(self, destination: Path, owner_active: Callable[[], bool]) -> None:
        verified = []
        for folder in self._backups(destination):
            if not owner_active():
                raise BackupError("backup_authority_ended")
            result = self._engine.verify(folder)
            if result.ok and result.authenticated:
                verified.append(folder)
        for old in verified[max(1, int(self._state["keep"])) :]:  # the newest verified backup is never deleted
            if not owner_active():
                raise BackupError("backup_authority_ended")
            shutil.rmtree(old)
        kept = verified[: max(1, int(self._state["keep"]))]
        self._state["verified_backups"] = len(kept)
        self._state["latest_verified_at"] = _time_of(kept[0]) if kept else None

    def _space_ready(self) -> bool:
        return self._storage_allows is None or self._storage_allows(Path(self._state["destination"]).resolve())

    def _memory_supported(self) -> bool:
        return isinstance(self._engine, KeyedBackups) and "memory.db" in self._engine.db_keys

    def _make_selected_backup(self, destination: Path, owner_active: Callable[[], bool]) -> Path:
        if self._state["include_memory"] is not True:
            return self._engine.make(destination, owner_active=owner_active) if isinstance(self._engine, KeyedBackups) else self._engine.make(destination)
        if not isinstance(self._engine, KeyedBackups) or not self._memory_supported():
            raise BackupError("memory_not_available")
        expected = self._state.get("memory_destination_stamp")
        if not isinstance(expected, str) or memory_destination_stamp(destination) != expected:
            raise BackupError("backup_destination_changed")
        return self._engine.make_with_memory(destination, expected, owner_active=owner_active)

    def _run(self, owner_active: Callable[[], bool] = lambda: True) -> str:
        if not owner_active():
            return "backup_authority_ended"
        state = destination_state(self._state["destination"], self._data_dir)
        if state != "ready":
            return f"destination_{state}"
        if not self._space_ready():
            return "not_enough_space"
        destination = Path(self._state["destination"]).resolve()
        try:
            return self._run_verified_backup(destination, owner_active)
        except BackupError as error:
            return error.code if owner_active() else "backup_authority_ended"
        except OSError:
            return "could_not_complete"

    def _run_verified_backup(self, destination: Path, owner_active: Callable[[], bool]) -> str:
        if not owner_active():
            return "backup_authority_ended"
        folder = self._make_selected_backup(destination, owner_active)
        if not owner_active():
            return "backup_authority_ended"
        result = self._engine.verify(folder)
        if not (result.ok and result.authenticated):
            return result.problems[0] if result.problems else "verification_failed"
        if not owner_active():
            return "backup_authority_ended"
        self._prune(destination, owner_active)
        self._verified_folder = folder
        return "backed_up"

    def backup_now(self, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Start a backup now under the lock, checking the owner is active, and return the result."""
        with self._lock:
            outcome = self._run(owner_active)
            if outcome == "backup_authority_ended" or not owner_active():
                return self.status(refused="backup_authority_ended")
            self._record(outcome)
            return self.status()

    def backup_for_update(self) -> bool:
        """The pre-update backup: True only when a backup was made AND verified just now."""
        return self.backup_now()["last_outcome"] == "backed_up"

    def verify_now(self, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Verify the newest backup in the destination (authenticated), and record the outcome."""
        with self._lock:
            if not owner_active():
                return self.status(refused="backup_authority_ended")
            state = destination_state(self._state["destination"], self._data_dir)
            if state != "ready":
                self._record(f"destination_{state}")
                return self.status()
            backups = self._backups(Path(self._state["destination"]).resolve())
            if not backups:
                self._record("no_backup_yet")
                return self.status()
            try:
                result = self._engine.verify(backups[0])
                outcome = "verified" if result.ok and result.authenticated else (result.problems[0] if result.problems else "verification_failed")
            except BackupError as error:
                outcome = error.code
            if not owner_active():
                return self.status(refused="backup_authority_ended")
            self._record(outcome)
            return self.status()

    def _last_outcome_day(self) -> str | None:
        stamp = self._state["last_outcome_at"]
        if not isinstance(stamp, str):
            return None
        try:
            return datetime.fromisoformat(stamp).astimezone(self._tz).date().isoformat()
        except ValueError:
            return None

    def tick(self) -> None:
        """Called by the Core's background work: make the day's backup once the chosen hour has come. A missing destination is skipped and reported (once per outcome), and tried again later."""
        if self._state["daily_hour"] is None:
            return
        with self._lock:
            hour = self._state["daily_hour"]
            now = self._clock().astimezone(self._tz)
            today = now.date().isoformat()
            if hour is None or now.hour < int(hour) or self._state["last_day"] == today:
                return
            state = destination_state(self._state["destination"], self._data_dir)
            waiting = f"destination_{state}" if state != "ready" else (None if self._space_ready() else "not_enough_space")
            if waiting is not None:
                last_outcome = self._state["last_outcome"]
                if last_outcome != waiting or self._last_outcome_day() != now.date().isoformat():
                    self._record(waiting)  # visible without using the day's attempt, so same-day recovery works
                return
            self._state["last_day"] = today  # one attempt per day, whatever its outcome (a full disk is not hammered)
            self._verified_folder = None
            outcome = self._run()
            self._record(outcome)
            if outcome == "backed_up" and self._verified_folder is not None and self._drill_due():
                self._scheduled_drill(self._verified_folder)

    def _drill_due(self) -> bool:
        proof = drill_proof(self._data_dir, self._clock)  # None when missing, unreadable, or older than the 90-day gate
        return proof is None or self._clock() - proof[1] >= DRILL_INTERVAL

    def _scheduled_drill(self, folder: Path) -> None:
        """Restore the verified backup in a scratch place and record the marker, as the owner's drill does. A failure is recorded, never raised, and the backup stands."""
        now = self._clock().isoformat()
        try:
            if not isinstance(self._engine, KeyedBackups):
                outcome = "not_run_drill_unavailable"
            else:
                with TemporaryDirectory(prefix="atldrill") as scratch:
                    result = self._engine.drill(folder, Path(scratch) / "restore")
                outcome = "drill_ok" if result.ok else f"drill_refused_{result.code}"
        except BackupError as error:
            outcome = "not_run_passphrase_not_available" if error.code == "recovery_phrase_not_set" else f"not_run_{error.code}"
        except OSError:
            outcome = "not_run_io_failed"
        self._state["last_drill_outcome"], self._state["last_drill_at"] = outcome, now
        self._save()


def _time_of(folder: Path) -> str | None:
    match = BACKUP_NAME.match(folder.name)
    if match is None:
        return None
    return datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).isoformat()
