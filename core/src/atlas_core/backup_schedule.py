"""Scheduled backups to a destination the owner chose, with retention (Stage 4; UC-L15, S4-X02).

The backup itself is `backup.create_backup` (verified before it is renamed into place); this module decides WHERE and WHEN, and how many to keep:

* **Destination.** A folder the owner chose: an absolute path to an existing folder, writable (a probe file is created and removed), and never inside the Core's data folder. Whether it is a network share
  is left to what the operating system reports through those checks; nothing here inspects it further. A destination that is missing at backup time (an unplugged disk) is reported, never created.
* **Schedule.** Daily at an hour the owner chose (local time), persisted in the data folder and run by the Core's background tick. A day's backup is attempted once; when the destination is missing it
  is skipped and reported (`destination_missing`), and tried again on a later tick of the same day, so plugging the disk back in is enough.
* **Retention.** After a backup, the newest `keep` backups that verify under this installation's store keys are kept and older verified ones are removed. A backup that does not verify is never
  deleted. Only folders named exactly as this module names them are ever considered, a link is never followed, and the newest verified backup is never deleted (`keep` is at least 1).
* **Content-free state.** The settings file and the status hold codes, counts, times and the destination the owner chose; never a key, a passphrase or a row.

The keys and the recovery passphrase are the `BackupEngine` seam (on the Mac, the Keychain); tests use synthetic keys.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from typing import Any, Protocol

from .backup import MANIFEST, BackupError, VerifyResult, create_backup, verify_backup

SETTINGS_FILE = "backup-settings.json"
DEFAULT_KEEP, MAX_KEEP = 7, 30
BACKUP_NAME = re.compile(r"atlas-backup-(\d{8}T\d{6}Z)\Z")  # exactly what create_backup names a finished backup
DESTINATION_STATES = ("ready", "not_set", "not_absolute", "missing", "not_a_folder", "not_writable", "inside_data_folder")
OUTCOMES = frozenset(
    {
        "backed_up",
        "verified",
        "no_backup_yet",
        "could_not_complete",
        "verification_failed",
        *(f"destination_{state}" for state in DESTINATION_STATES if state != "ready"),
        *("weak_passphrase", "nothing_to_back_up", "not_enough_space", "backup_exists", "missing_db_key"),  # create_backup's refusals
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
        ),  # verify_backup's
    }
)


class BackupEngine(Protocol):
    """Makes and authenticates backups of one data folder using its store keys and the recovery passphrase."""

    def make(self, destination: Path) -> Path: ...
    def verify(self, folder: Path) -> VerifyResult: ...


@dataclass
class KeyedBackups:
    """The engine over `create_backup`/`verify_backup`: `db_keys` and `keys` as `create_backup` takes them, and the recovery passphrase read only when it is needed."""

    data_dir: Path
    db_keys: Mapping[str, str]
    keys: Mapping[str, str]
    passphrase: Callable[[], str]
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)

    def make(self, destination: Path) -> Path:
        return create_backup(self.data_dir, destination, db_keys=self.db_keys, keys=self.keys, passphrase=self.passphrase(), clock=self.clock)

    def verify(self, folder: Path) -> VerifyResult:
        return verify_backup(folder, self.passphrase(), db_keys=self.db_keys)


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

    def __init__(self, data_dir: Path, engine: BackupEngine, clock: Callable[[], datetime], tz: tzinfo | None = None) -> None:
        self._data_dir, self._engine, self._clock, self._tz = data_dir, engine, clock, tz
        self._file = data_dir / SETTINGS_FILE
        self._lock = threading.Lock()  # the tick thread and the API thread
        self._state = self._load()

    # ---- persisted state ---------------------------------------------------------------------------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        state: dict[str, Any] = {
            "destination": None,
            "daily_hour": None,
            "keep": DEFAULT_KEEP,
            "last_outcome": None,
            "last_outcome_at": None,
            "last_day": None,
            "verified_backups": 0,
            "latest_verified_at": None,
        }
        try:
            stored = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return state  # never set, or damaged: the schedule is off until the owner sets it again
        if isinstance(stored, dict):
            state.update({k: v for k, v in stored.items() if k in state})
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
        s = self._state
        out: dict[str, Any] = {
            "destination": s["destination"],
            "destination_state": destination_state(s["destination"], self._data_dir),
            "daily_hour": s["daily_hour"],
            "keep": s["keep"],
            "verified_backups": s["verified_backups"],
            "latest_verified_at": s["latest_verified_at"],
            "last_outcome": s["last_outcome"],
            "last_outcome_at": s["last_outcome_at"],
        }
        if refused is not None:
            out["refused"] = f"destination_{refused}"
        return out

    def configure(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Set any of the destination (or None to clear it), the daily hour (or None to turn the schedule off) and how many verified backups to keep. A destination that cannot be used is refused with
        its code and nothing is changed."""
        with self._lock:
            if body.get("destination") is not None:
                state = destination_state(str(body["destination"]), self._data_dir)
                if state != "ready":
                    return self.status(refused=state)
            for key in ("destination", "daily_hour", "keep"):
                if key in body:
                    self._state[key] = body[key]
            self._save()
            return self.status()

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

    def _prune(self, destination: Path) -> None:
        verified = []
        for folder in self._backups(destination):
            result = self._engine.verify(folder)
            if result.ok and result.authenticated:
                verified.append(folder)
        for old in verified[max(1, int(self._state["keep"])) :]:  # the newest verified backup is never deleted
            shutil.rmtree(old)
        kept = verified[: max(1, int(self._state["keep"]))]
        self._state["verified_backups"] = len(kept)
        self._state["latest_verified_at"] = _time_of(kept[0]) if kept else None

    def _run(self) -> str:
        state = destination_state(self._state["destination"], self._data_dir)
        if state != "ready":
            return f"destination_{state}"
        destination = Path(self._state["destination"]).resolve()
        try:
            folder = self._engine.make(destination)
            result = self._engine.verify(folder)
            if not (result.ok and result.authenticated):
                return result.problems[0] if result.problems else "verification_failed"
            self._prune(destination)
        except BackupError as error:
            return error.code
        except OSError:
            return "could_not_complete"
        return "backed_up"

    def backup_now(self) -> dict[str, Any]:
        with self._lock:
            self._record(self._run())
            return self.status()

    def backup_for_update(self) -> bool:
        """The pre-update backup: True only when a backup was made AND verified just now."""
        return self.backup_now()["last_outcome"] == "backed_up"

    def verify_now(self) -> dict[str, Any]:
        """Verify the newest backup in the destination (authenticated), and record the outcome."""
        with self._lock:
            state = destination_state(self._state["destination"], self._data_dir)
            if state != "ready":
                self._record(f"destination_{state}")
                return self.status()
            backups = self._backups(Path(self._state["destination"]).resolve())
            if not backups:
                self._record("no_backup_yet")
                return self.status()
            result = self._engine.verify(backups[0])
            self._record("verified" if result.ok and result.authenticated else (result.problems[0] if result.problems else "verification_failed"))
            return self.status()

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
            if state != "ready":
                outcome = f"destination_{state}"
                if self._state["last_outcome"] != outcome or not str(self._state["last_outcome_at"] or "").startswith(today):
                    self._record(outcome)  # reported, not retried in a loop of writes
                return
            self._state["last_day"] = today  # one attempt per day, whatever its outcome (a full disk is not hammered)
            self._record(self._run())


def _time_of(folder: Path) -> str | None:
    match = BACKUP_NAME.match(folder.name)
    if match is None:
        return None
    return datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).isoformat()
