"""Materialise bounded historical Test results from a local Cricsheet JSON ZIP, never by extracting files."""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO

from .cricket_batting import extract_batting
from .cricket_bowling import extract_bowling
from .cricket_stats import MAX_SNAPSHOT_BYTES, _rows, _unique_pairs, file_revision
from .errors import CoreError

MAX_ARCHIVE_BYTES = 110_000_000
MAX_EXPANDED_BYTES = 450_000_000
MAX_MEMBER_BYTES = 2_500_000
MAX_ENTRIES = 12_000
ID = re.compile(r"([1-9][0-9]{0,9})\.json")


def _match(raw: dict[str, Any], match_id: str) -> dict[str, Any] | None:
    info = raw["info"]
    if info["match_type"] != "Test":
        return None
    outcome = info["outcome"]
    batting = extract_batting(raw)
    bowling = extract_bowling(raw)
    return {
        "match": match_id,
        "date": max(info["dates"]),
        "gender": info["gender"],
        "teams": info["teams"],
        "result": outcome["winner"] if "winner" in outcome else outcome["result"],
        **{field: info[field] for field in ("city", "venue") if field in info},
        **({"series": info["event"]["name"]} if "event" in info else {}),
        **({"batting": batting} if batting is not None else {}),
        **({"bowling": bowling} if bowling is not None else {}),
    }


def _convert(source: Path) -> dict[str, Any]:
    if not source.is_absolute() or source.suffix.casefold() != ".zip":
        raise ValueError("expected a local ZIP file")
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as handle:
        checked = os.fstat(handle.fileno())
        if not stat.S_ISREG(checked.st_mode) or checked.st_size > MAX_ARCHIVE_BYTES:
            raise ValueError("archive too large or not a file")
        matches = _scan_zip(handle)
        if file_revision(os.fstat(fd)) != file_revision(checked) or file_revision(source.lstat()) != file_revision(checked):
            raise ValueError("archive changed during import")
    return {"version": 1, "matches": sorted(matches, key=lambda a: (a["date"], a["match"]))}


def _scan_zip(handle: BinaryIO) -> list[dict[str, Any]]:
    matches = []
    with zipfile.ZipFile(handle) as archive:
        members = archive.infolist()
        if len(members) > MAX_ENTRIES or sum(i.file_size for i in members) > MAX_EXPANDED_BYTES:
            raise ValueError("expanded archive too large")
        for entry in members:
            match = ID.fullmatch(entry.filename)
            if not match:
                continue  # no extraction; nested paths and non-match members are not read
            if entry.file_size > MAX_MEMBER_BYTES:
                raise ValueError("member too large")
            with archive.open(entry) as member:
                data = member.read(MAX_MEMBER_BYTES + 1)
            if len(data) > MAX_MEMBER_BYTES:
                raise ValueError("member too large")
            row = _match(json.loads(data, object_pairs_hook=_unique_pairs), match[1])
            if row is not None:
                matches.append(row)
    return matches


def _snapshot(source: Path) -> tuple[bytes, dict[str, Any]]:
    parsed = _convert(source)
    rows = _rows(parsed)
    payload = (json.dumps(parsed, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    if len(payload) > MAX_SNAPSHOT_BYTES:
        raise ValueError("snapshot too large")
    coverage = {"matches": len(rows), "first_date": rows[0]["date"].isoformat(), "last_date": rows[-1]["date"].isoformat()}
    return payload, coverage


def export_snapshot(source: Path, target: Path, *, replace: bool = False, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
    """Validate everything before an atomic publish. An invalid archive cannot affect the previous snapshot."""
    try:
        payload, coverage = _snapshot(source.absolute())
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, zipfile.BadZipFile):
        raise CoreError("invalid_request") from None
    if target.is_symlink() or (not replace and target.exists()):
        raise CoreError("conflict")
    name = ""
    try:
        fd, name = tempfile.mkstemp(prefix=".atlas-cricket-", dir=target.parent)
        with os.fdopen(fd, "wb") as writer:
            writer.write(payload)
            writer.flush()
            os.fsync(writer.fileno())
        if not owner_active():
            raise CoreError("forbidden")
        if replace:
            os.replace(name, target)
        else:
            os.link(name, target)  # no overwrite even if an existing archive appears during conversion
    except FileExistsError:
        raise CoreError("conflict") from None
    except OSError:
        raise CoreError("internal_error") from None
    finally:
        if name:
            Path(name).unlink(missing_ok=True)
    return {"status": "imported", **coverage}
