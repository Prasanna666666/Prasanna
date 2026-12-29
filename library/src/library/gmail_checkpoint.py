"""Durable Gmail history checkpoints; stores provider cursors only, never message content.

The caller must advance the checkpoint only after every message in the corresponding
history page has completed retrieval and safety processing successfully.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path


class CheckpointError(RuntimeError):
    """A Gmail checkpoint could not be read or safely advanced."""


class CheckpointConflict(CheckpointError):
    """Another worker advanced the checkpoint since this worker read it."""


@dataclass(frozen=True)
class GmailCheckpoint:
    history_id: str
    updated_at: str


def load_checkpoint(path: Path) -> GmailCheckpoint | None:
    """Read the metadata-only cursor; missing state means first connection."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise CheckpointError("Gmail checkpoint is unreadable; refusing to skip history") from exc
    if not isinstance(raw, dict) or set(raw) != {"history_id", "updated_at"}:
        raise CheckpointError("Gmail checkpoint has an invalid schema")
    history_id = raw.get("history_id")
    updated_at = raw.get("updated_at")
    if not isinstance(history_id, str) or not history_id.isdigit() or not isinstance(updated_at, str):
        raise CheckpointError("Gmail checkpoint has invalid values")
    return GmailCheckpoint(history_id, updated_at)


def save_checkpoint(path: Path, history_id: str, expected_previous: str | None = None) -> GmailCheckpoint:
    """Atomically advance a cursor after successful processing; reject stale or regressive writes."""
    if not history_id.isdigit():
        raise ValueError("history_id must be a numeric Gmail history cursor")
    path.parent.mkdir(parents=True, exist_ok=True)
    current = load_checkpoint(path)
    current_id = current.history_id if current else None
    if current_id != expected_previous:
        raise CheckpointConflict("Gmail history changed during processing; reload and retry")
    if current_id is not None and int(history_id) < int(current_id):
        raise CheckpointConflict("Gmail history checkpoint cannot move backwards")
    checkpoint = GmailCheckpoint(history_id, datetime.now(UTC).isoformat())
    payload = json.dumps(
        {"history_id": checkpoint.history_id, "updated_at": checkpoint.updated_at},
        separators=(",", ":"),
    ).encode("utf-8")
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except OSError as exc:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise CheckpointError("Gmail checkpoint could not be saved") from exc
    return checkpoint
