"""Watchers over the owner's authorised local sources (UC-038), with a visible cadence and budget and a disconnect/revoke lifecycle.

One watcher per source the Core indexes (documents, Mail, the record domains). It decides WHEN the Core looks at that source again for changes (its
cadence), HOW OFTEN it may in one local day (its budget), and what changed since the last look (deduplicated: the same change is reported once, also
across a restart). It never reaches the network: every source here is local, read through its own guarded index.

Lifecycle: a source that is not permitted now (grant withdrawn, platform permission gone) has its watcher stopped BEFORE any further read: `due` answers
False and the Core does not look. A withdrawn grant (the index is purged) also forgets the watcher's baseline, so a new grant starts from what the source
then holds and reports nothing for the re-indexing. A paused watcher does not look either; the owner can pause and resume it and change its cadence and
budget. The first look after a source is turned on only sets the baseline (once the index has caught up), so turning a source on is not reported as
"everything changed".

Content-free: the file holds codes, counts and times, and for the baseline a one-way digest per indexed item (of its opaque id and the index's own content
hash: no name, no text). A change notification carries its kind and the watcher's id (the source type) only.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

from .errors import CoreError
from .watchers import Notification

FILE = "watchers.json"
DEFAULT_CADENCE_MINUTES = 5
DEFAULT_DAILY_BUDGET = 288  # one look every five minutes, all day
MAX_MINUTES, MAX_BUDGET = 1440, 1440
STATES = ("active", "paused", "stopped", "budget_reached")
STOP_REASONS = ("source_revoked", "not_permitted")


def _digest(source_id: str, content_sha: str) -> str:
    return hashlib.sha256(f"{source_id}\x00{content_sha}".encode()).hexdigest()[:32]


def _key(source_id: str) -> str:
    return hashlib.sha256(source_id.encode()).hexdigest()[:32]  # the baseline names no source id either


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.astimezone(UTC).replace(microsecond=0).isoformat()


def _parse(text: Any) -> datetime | None:
    try:
        value = datetime.fromisoformat(text) if isinstance(text, str) else None
    except ValueError:
        return None
    return value if value is not None and value.tzinfo else None


def _fresh() -> dict[str, Any]:
    return {
        "paused": False,
        "cadence_minutes": DEFAULT_CADENCE_MINUTES,
        "daily_budget": DEFAULT_DAILY_BUDGET,
        "day": None,
        "polls_today": 0,
        "last_poll_at": None,
        "changes_seen": 0,
        "last_change_at": None,
        "stopped": None,
        "baseline": None,
    }


class SourceWatchers:
    """The cadence, budget, lifecycle and deduplicated changes of one watcher per source type, persisted in `data_dir/watchers.json`."""

    def __init__(
        self,
        data_dir: Path,
        source_types: Iterable[str],
        permitted: Callable[[str], bool],
        clock: Callable[[], datetime],
        notify: Callable[[Notification], Any] | None = None,
        tz: tzinfo | None = None,
    ) -> None:
        self._file, self._permitted, self._clock, self._notify, self._tz = data_dir / FILE, permitted, clock, notify, tz
        self._lock = threading.RLock()
        self._types = sorted(source_types)
        self._state = {t: _fresh() for t in self._types}
        self._load()

    def _load(self) -> None:
        try:
            stored = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return  # none yet, or damaged: every watcher starts fresh (at worst a baseline is set again; nothing is reported twice from it)
        if not isinstance(stored, dict):
            return
        for source_type, raw in stored.items():
            if source_type not in self._state or not isinstance(raw, dict):
                continue
            entry = self._state[source_type]
            for key, kind in (("paused", bool), ("cadence_minutes", int), ("daily_budget", int), ("polls_today", int), ("changes_seen", int)):
                if isinstance(raw.get(key), kind):
                    entry[key] = raw[key]
            for key in ("day", "last_poll_at", "last_change_at"):
                entry[key] = raw.get(key) if isinstance(raw.get(key), str) else None
            entry["stopped"] = raw.get("stopped") if raw.get("stopped") in STOP_REASONS else None
            baseline = raw.get("baseline")
            entry["baseline"] = {k: v for k, v in baseline.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(baseline, dict) else None

    def _save(self) -> None:
        temporary = self._file.with_name(f".{FILE}.{secrets.token_hex(4)}")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(self._state, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self._file)

    def _today(self, now: datetime) -> str:
        return now.astimezone(self._tz).date().isoformat()

    # ---- the lifecycle -------------------------------------------------------------------------------------------------------------------------------
    def stop(self, source_type: str, reason: str) -> None:
        """Stop a watcher: its source is no longer permitted. A withdrawn grant (`source_revoked`) also forgets the baseline (the index is purged)."""
        with self._lock:
            entry = self._state.get(source_type)
            if entry is None:
                return
            stopped = "source_revoked" if "source_revoked" in (reason, entry["stopped"]) else reason
            changed = entry["stopped"] != stopped
            entry["stopped"] = stopped
            if reason == "source_revoked" and entry["baseline"] is not None:
                entry["baseline"], changed = None, True
            if entry["last_poll_at"] is not None:
                entry["last_poll_at"], changed = None, True  # when the source is permitted again it is looked at at once, not after the cadence
            if changed:
                self._save()

    def due(self, source_type: str, now: datetime) -> bool:
        """Whether the Core may look at this source now: permitted (checked first, before anything is read), not paused, within today's budget, and
        its cadence has passed since the last look. A source that is not permitted stops its watcher here."""
        with self._lock:
            entry = self._state.get(source_type)
            if entry is None:
                return False
            if not self._permitted(source_type):
                self.stop(source_type, "not_permitted")
                return False
            if entry["stopped"] is not None:
                entry["stopped"] = None  # permitted again: the watcher starts again (from a fresh baseline after a revocation)
                self._save()
            if entry["paused"]:
                return False
            if entry["day"] != self._today(now):
                entry["day"], entry["polls_today"] = self._today(now), 0
            if entry["polls_today"] >= entry["daily_budget"]:
                return False
            last = _parse(entry["last_poll_at"])
            return last is None or now - last >= timedelta(minutes=entry["cadence_minutes"])

    def polled(self, source_type: str, prints: Mapping[str, tuple[str, str | None]] | None, complete: bool, now: datetime) -> int:
        """Record one look and what it found (`prints`: the index's own fingerprints, None when the source was not permitted any more). Returns how many
        items changed since the last look; one content-free notification is offered for a non-empty change, once."""
        with self._lock:
            entry = self._state[source_type]
            if entry["day"] != self._today(now):
                entry["day"], entry["polls_today"] = self._today(now), 0
            entry["polls_today"] += 1
            entry["last_poll_at"] = _iso(now)
            if prints is None:
                self._save()
                return 0
            current = {_key(sid): _digest(sid, sha) for sid, (sha, _when) in prints.items()}
            baseline = entry["baseline"]
            if baseline is None:
                if complete:
                    entry["baseline"] = current  # the first look: what is there now is the starting point, not a change
                self._save()
                return 0
            changed = sorted(k for k in set(baseline) | set(current) if baseline.get(k) != current.get(k))
            entry["baseline"] = current
            if changed:
                entry["changes_seen"] += len(changed)
                entry["last_change_at"] = _iso(now)
            self._save()
        if changed and self._notify is not None:
            fingerprint = hashlib.sha256("|".join(f"{k}:{current.get(k, '')}" for k in changed).encode()).hexdigest()[:24]
            self._notify(Notification("source_changed", source_type, "normal", f"source_changed:{source_type}:{fingerprint}"))
        return len(changed)

    # ---- what the owner sees and sets -------------------------------------------------------------------------------------------------------------
    def _row(self, source_type: str, now: datetime) -> dict[str, Any]:
        entry = self._state[source_type]
        permitted = self._permitted(source_type)
        stopped = entry["stopped"] if entry["stopped"] is not None else (None if permitted else "not_permitted")
        today_polls = entry["polls_today"] if entry["day"] == self._today(now) else 0
        if stopped is not None:
            state = "stopped"
        elif entry["paused"]:
            state = "paused"
        elif today_polls >= entry["daily_budget"]:
            state = "budget_reached"
        else:
            state = "active"
        last = _parse(entry["last_poll_at"])
        next_at = None
        if state == "active":
            next_at = now if last is None else max(now, last + timedelta(minutes=entry["cadence_minutes"]))
        return {
            "watcher_id": source_type,
            "state": state,
            "stop_reason": stopped,
            "cadence_minutes": entry["cadence_minutes"],
            "daily_budget": entry["daily_budget"],
            "polls_today": today_polls,
            "last_poll_at": entry["last_poll_at"],
            "next_poll_at": _iso(next_at),
            "changes_seen": entry["changes_seen"],
            "last_change_at": entry["last_change_at"],
        }

    def listing(self) -> dict[str, Any]:
        with self._lock:
            now = self._clock()
            return {"watchers": [self._row(t, now) for t in self._types]}

    def configure(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Pause or resume one watcher and set its cadence (minutes) and daily budget (looks per day). An unknown watcher is not found."""
        with self._lock:
            entry = self._state.get(str(body.get("watcher_id")))
            if entry is None:
                raise CoreError("not_found")
            for key, top in (("cadence_minutes", MAX_MINUTES), ("daily_budget", MAX_BUDGET)):
                value = body.get(key, 1)
                if not (isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= top):
                    raise CoreError("invalid_request")  # checked before anything changes
            if "paused" in body:
                entry["paused"] = bool(body["paused"])
            for key in ("cadence_minutes", "daily_budget"):
                if key in body:
                    entry[key] = body[key]
            self._save()
            return self.listing()
