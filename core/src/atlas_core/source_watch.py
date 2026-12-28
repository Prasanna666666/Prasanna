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
import re
import secrets
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from datetime import UTC, date, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any

from .errors import CoreError
from .state_file import save_json_state
from .watchers import Notification

FILE = "watchers.json"
DEFAULT_CADENCE_MINUTES = 5
DEFAULT_DAILY_BUDGET = 288  # one look every five minutes, all day
PACES = ("morning", "asked")  # once each morning, or only when the owner asks; every other source keeps its minutes
MAX_SHOWN_UNOPENED = 20
MORNING_HOUR = 5  # the owner's own time: done before they are up
A_DAY = 24 * 60
MAX_MINUTES, MAX_BUDGET = 1440, 1440
STATES = ("active", "paused", "stopped", "budget_reached")
STOP_REASONS = ("source_revoked", "not_permitted", "schedule_finished")
ALERT_MODES = ("any_change", "new_only", "edited_only")
MAX_WATCH_DAYS = 365
MAX_PREPARED_ITEMS = 12
EXTERNAL_PREFIX = "connector_"
_DIGEST = re.compile(r"[a-f0-9]{32}\Z")
_NOTICE_DIGEST = re.compile(r"[a-f0-9]{24}\Z")
_BINDING = re.compile(r"[A-Za-z0-9._:-]{1,160}\Z")
_SAVED_OPTIONS = {"cadence_minutes": (1, MAX_MINUTES), "daily_budget": (1, MAX_BUDGET), "polls_today": (0, MAX_BUDGET), "changes_seen": (0, 2**63 - 1)}


def _digest(source_id: str, content_sha: str) -> str:
    return hashlib.sha256(f"{source_id}\x00{content_sha}".encode()).hexdigest()[:32]


def _key(source_id: str) -> str:
    return hashlib.sha256(source_id.encode()).hexdigest()[:32]  # the baseline names no source id either


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.astimezone(UTC).replace(microsecond=0).isoformat()


def _parse(text: Any) -> datetime | None:
    try:
        value = datetime.fromisoformat(text) if isinstance(text, str) else None
        return value.astimezone(UTC) if value is not None and value.tzinfo else None
    except (ValueError, OverflowError):
        return None


def _overdue(last: datetime | None, now: datetime, cadence_minutes: int) -> bool:
    """PRD-4-03: whether a look at `now` comes more than one whole interval after it was due. The two extra minutes allow for the Core's own round."""
    return last is not None and now - last > timedelta(minutes=2 * cadence_minutes + 2)


def _fresh() -> dict[str, Any]:
    return {
        "paused": False,
        "cadence_minutes": DEFAULT_CADENCE_MINUTES,
        "daily_budget": DEFAULT_DAILY_BUDGET,
        "day": None,
        "polls_today": 0,
        "last_poll_at": None,
        "last_poll_catch_up": False,  # the last look was late by more than one whole interval (PRD-4-03)
        "changes_seen": 0,
        "last_change_at": None,
        "stopped": None,
        "baseline": None,
        "alert_mode": "any_change",
        "stop_after": None,
        "prepare_token": None,  # nosec B105 - a field name or a state marker, not a credential
        "attachments": True,  # G-O18: files attached to mail are read with it, each after its safety check; only a mail source shows this switch
        "not_detected": [],  # PHO-04: the kinds of thing the owner does not want looked for in photos
        "background_runs": False,  # UC-030: the owner turned runs on for this watcher's changes
        "prepare_left_out": 0,  # changed records beyond MAX_PREPARED_ITEMS that got no draft (shown to the owner, never silent)
        "pending_notification": None,
    }


class SourceWatchers:
    """The cadence, budget, lifecycle and deduplicated changes of one watcher per source type, persisted in `data_dir/watchers.json`."""

    def __init__(  # noqa: PLR0913 - explicit clock, policy, notification and task ports
        self,
        data_dir: Path,
        source_types: Iterable[str],
        permitted: Callable[[str], bool],
        clock: Callable[[], datetime],
        notify: Callable[[Notification], Any] | None = None,
        tz: tzinfo | None = None,
        *,
        current_binding: Callable[[str], str | None] | None = None,
        prepare_sources: frozenset[str] = frozenset(),
        prepare_review: Callable[[str, str, str, dict[str, str]], None] | None = None,
        on_change: Callable[[str, str, dict[str, str], bool], None] | None = None,
        resumed: Callable[[str], None] | None = None,
        pace: Mapping[str, str] | None = None,
        unopened: Mapping[str, Callable[[], list[dict[str, str]]]] | None = None,
        kinds: Mapping[str, Sequence[str]] | None = None,
    ) -> None:
        self._file, self._permitted, self._clock, self._notify, self._tz = data_dir / FILE, permitted, clock, notify, tz
        self._kinds = dict(kinds or {})  # the sources that are looked at for several kinds of thing, each with its own switch
        self._unopened = dict(unopened or {})  # the sources whose items carry files, and what was not opened of them
        self._lock = threading.RLock()
        self._dispatching: set[str] = set()
        self._binding = current_binding
        self._resumed = resumed  # told when the owner saves a local watcher that is not paused: an explicit request to look at that source
        self._prepare_sources, self._prepare_review = prepare_sources, prepare_review
        self._on_change = on_change
        self._types = sorted(source_types)
        self._state: dict[str, dict[str, Any]] = {
            t: (_fresh() | {"paused": True, "cadence_minutes": 60, "daily_budget": 24, "last_poll_unavailable": False})
            if t.startswith(EXTERNAL_PREFIX)
            else _fresh()
            for t in self._types
        }
        self._pace = {source: kept for source, kept in (pace or {}).items() if kept in PACES}
        self._asked: set[str] = set()  # the owner pressed "Update now": one look, even while the automatic update is off
        self._load()
        for source in self._pace.keys() & self._state.keys():
            self._state[source]["cadence_minutes"] = A_DAY  # its pace decides; saved minutes from before it had one do not

    def _load(self) -> None:
        try:
            stored = json.loads(self._file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return  # fresh installation: local defaults and external watchers off
        except (OSError, ValueError, RecursionError):
            stored = None
        if not isinstance(stored, dict):
            for entry in self._state.values():
                entry["paused"] = True  # damaged state is not permission to restart a watch
            return
        for source_type, raw in stored.items():
            candidate = self._state.get(source_type)
            if candidate is None:
                continue
            if not isinstance(raw, dict):
                candidate["paused"] = True
                continue
            self._restore_entry(candidate, raw, self._clock(), external=source_type.startswith(EXTERNAL_PREFIX))
            candidate["pending_notification"] = self._saved_notice(raw.get("pending_notification"))
            candidate["background_runs"] = raw.get("background_runs") is True
            candidate["attachments"] = raw.get("attachments", True) is True
            off = raw.get("not_detected")
            candidate["not_detected"] = [kind for kind in self._kinds.get(source_type, ()) if isinstance(off, list) and kind in off]
            saved_token = raw.get("prepare_token")
            if source_type in self._prepare_sources and isinstance(saved_token, str) and _DIGEST.fullmatch(saved_token):
                candidate["prepare_token"] = saved_token

    @staticmethod
    def _saved_notice(value: Any) -> dict[str, str | None] | None:
        if not isinstance(value, dict) or set(value) != {"fingerprint", "binding"}:
            return None
        fingerprint, binding = value["fingerprint"], value["binding"]
        if not isinstance(fingerprint, str) or not _NOTICE_DIGEST.fullmatch(fingerprint):
            return None
        if binding is not None and (not isinstance(binding, str) or not _BINDING.fullmatch(binding)):
            return None
        return {"fingerprint": fingerprint, "binding": binding}

    @staticmethod
    def _restore_entry(entry: dict[str, Any], raw: dict[str, Any], now: datetime, *, external: bool) -> None:
        valid = type(raw.get("paused")) is bool
        if valid:
            entry["paused"] = raw["paused"]
        for key, (floor, ceiling) in _SAVED_OPTIONS.items():
            value = raw.get(key, entry[key])
            if type(value) is int and floor <= value <= ceiling:
                entry[key] = value
            else:
                valid = False
        for key in ("last_poll_at", "last_change_at", "stop_after"):
            value = raw.get(key)
            parsed = _parse(value)
            if value is None or (parsed is not None and parsed - now <= timedelta(days=MAX_WATCH_DAYS)):
                entry[key] = _iso(parsed)
            else:
                valid = False
        entry["last_poll_catch_up"] = raw.get("last_poll_catch_up") is True  # display only: never a reason to pause the watch
        polled = _parse(entry["last_poll_at"])
        if polled is not None and polled > now:
            entry["last_poll_at"] = None  # a poll cannot be in the future: a clock that was ahead must not freeze the watch until it catches up
        if not SourceWatchers._restore_dates_and_baseline(entry, raw, external=external):
            valid = False
        if not valid:
            entry["paused"] = True
            entry["baseline"] = None

    @staticmethod
    def _restore_dates_and_baseline(entry: dict[str, Any], raw: dict[str, Any], *, external: bool) -> bool:
        # all() evaluates every check in order (no short-circuit), as the original sequence did.
        valid = all(
            [
                SourceWatchers._restore_day(entry, raw),
                SourceWatchers._restore_stop(entry, raw),
                SourceWatchers._restore_alert_mode(entry, raw, external=external),
                SourceWatchers._restore_baseline(entry, raw),
            ]
        )
        if external:
            entry["last_poll_unavailable"] = raw.get("last_poll_unavailable") is True
        return valid

    @staticmethod
    def _restore_day(entry: dict[str, Any], raw: dict[str, Any]) -> bool:
        day = raw.get("day")
        try:
            if day is not None:
                if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
                    raise ValueError
                entry["day"] = day
        except ValueError:
            return False
        return True

    @staticmethod
    def _restore_stop(entry: dict[str, Any], raw: dict[str, Any]) -> bool:
        stopped = raw.get("stopped")
        if (stopped not in STOP_REASONS and stopped is not None) or (stopped == "schedule_finished" and entry["stop_after"] is None):
            return False
        entry["stopped"] = stopped
        return True

    @staticmethod
    def _restore_alert_mode(entry: dict[str, Any], raw: dict[str, Any], *, external: bool) -> bool:
        mode = raw.get("alert_mode", "any_change")
        if mode not in ALERT_MODES or (external and mode != "any_change"):
            return False
        entry["alert_mode"] = mode
        return True

    @staticmethod
    def _restore_baseline(entry: dict[str, Any], raw: dict[str, Any]) -> bool:
        baseline = raw.get("baseline")
        if baseline is None:
            return True
        if isinstance(baseline, dict) and all(isinstance(v, str) and _DIGEST.fullmatch(k) and _DIGEST.fullmatch(v) for k, v in baseline.items()):
            entry["baseline"] = baseline
            return True
        return False

    def _save(self) -> None:
        save_json_state(self._file, self._state)

    def look_now(self, source_type: str) -> bool:
        """The owner asked for a look now: the watcher is due at once. Its daily budget and pause still apply.
        False when it had never been looked at, so it was due already."""
        with self._lock:
            entry = self._state.get(source_type)
            if entry is not None and entry["last_poll_at"] is not None:
                entry["last_poll_at"] = None
                self._save()
                return True
            return False

    def _commit_entry(self, source: str, replacement: dict[str, Any]) -> None:
        previous = self._state[source]
        self._state[source] = replacement
        try:
            self._save()
        except OSError:
            self._state[source] = previous
            raise

    def _same_binding(self, source: str, grant: str | None) -> bool:
        return self._binding is None or (grant is not None and self._binding(source) == grant)

    def _today(self, now: datetime) -> str:
        return now.astimezone(self._tz).date().isoformat()

    # ---- the lifecycle -------------------------------------------------------------------------------------------------------------------------------
    def stop(self, source_type: str, reason: str) -> None:
        """Stop a watcher: its source is no longer permitted. A withdrawn grant (`source_revoked`) also forgets the baseline (the index is purged)."""
        with self._lock:
            entry = self._state.get(source_type)
            if entry is None:
                return
            previous = entry["stopped"]
            stopped = previous if previous == "schedule_finished" else ("source_revoked" if "source_revoked" in (reason, previous) else reason)
            changed = entry["stopped"] != stopped
            entry["stopped"] = stopped
            if reason == "source_revoked" and entry["baseline"] is not None:
                entry["baseline"], changed = None, True
            if reason == "source_revoked" and entry["background_runs"]:
                entry["background_runs"], changed = False, True
            if reason == "source_revoked" and entry["prepare_token"] is not None:
                entry["prepare_token"], changed = None, True
            if reason == "source_revoked" and entry["pending_notification"] is not None:
                entry["pending_notification"], changed = None, True
            if entry["last_poll_at"] is not None:
                entry["last_poll_at"], changed = None, True  # when the source is permitted again it is looked at at once, not after the cadence
            if changed:
                self._save()

    def disconnect_external(self, connector_id: str) -> None:
        """Relinking does not renew the previous account's watch opt-in."""
        watcher = EXTERNAL_PREFIX + connector_id
        with self._lock:
            entry = self._state.get(watcher)
            if entry is None:
                return
            entry["paused"] = True
            entry["last_poll_unavailable"] = False
            self.stop(watcher, "source_revoked")
            self._save()

    @staticmethod
    def _ended(entry: Mapping[str, Any], now: datetime) -> bool:
        cutoff = _parse(entry.get("stop_after"))
        return entry["stopped"] == "schedule_finished" or (cutoff is not None and cutoff <= now)

    def permits_notification(self, source_type: str, grant_id: str | None = None) -> bool:
        """The notification queue checks again at delivery without reading any source."""
        with self._lock:
            entry = self._state.get(source_type)
            return (
                entry is not None
                and not self._finish(entry, self._clock())
                and not entry["paused"]
                and self._permitted(source_type)
                and (grant_id is None or self._same_binding(source_type, grant_id))
            )

    def preparing(self, source: str, grant: str) -> bool:
        """The owner's opt-in is on now: this watcher prepares, is not paused, and still holds that grant."""
        with self._lock:
            entry = self._state.get(source)
            return entry is not None and entry["prepare_token"] is not None and self.permits_notification(source, grant)

    def runs_in_background(self, source: str, grant: str) -> bool:
        """UC-030: the owner's opt-in to background runs is on now, the watcher is not paused and still holds that grant."""
        with self._lock:
            entry = self._state.get(source)
            return entry is not None and entry["background_runs"] and self.permits_notification(source, grant)

    def preparation_current(self, source: str, grant: str, rule: str) -> bool:
        """Return whether a prepared watch for this source, grant and rule is still current."""
        with self._lock:
            entry = self._state.get(source)
            return (
                entry is not None
                and source in self._prepare_sources
                and entry["prepare_token"] == rule
                and self.permits_notification(source)
                and self._binding is not None
                and self._binding(source) == grant
            )

    def preparation_binding(self, source: str) -> tuple[str, str] | None:
        """Internal metadata only: a current owner-opted-in preparation token and grant."""
        with self._lock:
            entry = self._state.get(source)
            grant = None if self._binding is None else self._binding(source)
            token = None if entry is None else entry.get("prepare_token")
            return (grant, token) if grant and token and self.preparation_current(source, grant, token) else None

    def _finish(self, entry: dict[str, Any], now: datetime) -> bool:
        if not self._ended(entry, now):
            return False
        if entry["stopped"] != "schedule_finished" or entry["baseline"] is not None:
            entry["stopped"] = "schedule_finished"
            entry["baseline"] = None
            entry["pending_notification"] = None
            self._save()
        return True

    def _budget_available(self, entry: Mapping[str, Any], now: datetime) -> bool:
        today, saved = self._today(now), entry["day"]
        return saved is None or today > saved or (today == saved and entry["polls_today"] < entry["daily_budget"])

    def due(self, source_type: str, now: datetime) -> bool:
        """Whether the Core may look at this source now: permitted (checked first, before anything is read), not paused, within today's budget, and
        its cadence has passed since the last look. A source that is not permitted stops its watcher here."""
        with self._lock:
            entry = self._state.get(source_type)
            if entry is None or self._finish(entry, now):
                return False
            if not self._permitted(source_type):
                self.stop(source_type, "not_permitted")
                return False
            if entry["stopped"] is not None:
                entry["stopped"] = None  # permitted again: the watcher starts again (from a fresh baseline after a revocation)
                self._save()
            if entry["pending_notification"] is not None:
                return False
            if source_type in self._asked:
                return True
            next_at = None if entry["paused"] else self._planned(source_type, entry, _parse(entry["last_poll_at"]), now)
            return self._budget_available(entry, now) and next_at is not None and now >= next_at

    def _planned(self, source: str, entry: Mapping[str, Any], last: datetime | None, now: datetime) -> datetime | None:
        """When this source is looked at next without being asked: now if it never was, then at its own pace. None: only when the owner asks."""
        if last is None:
            return now
        pace = self._pace.get(source)
        if pace == "asked":
            return None
        if pace is None:
            return last + timedelta(minutes=entry["cadence_minutes"])
        local = last.astimezone(self._tz)
        morning = local.replace(hour=MORNING_HOUR, minute=0, second=0, microsecond=0)
        return (morning if local < morning else morning + timedelta(days=1)).astimezone(UTC)

    @staticmethod
    def _current_digests(prints: Mapping[str, tuple[str, str | None]] | None, complete: bool) -> dict[str, str] | None:
        return None if prints is None or not complete else {_key(sid): _digest(sid, sha) for sid, (sha, _when) in prints.items()}

    def _diff_and_select(self, original: dict[str, Any], previous: dict[str, str] | None, current: dict[str, str] | None) -> tuple[list[str], list[str]]:
        """Return (changed keys, keys that should raise a notice) for this poll against the saved baseline."""
        changed = [] if current is None or previous is None else sorted(key for key in set(previous) | set(current) if previous.get(key) != current.get(key))
        notice_for = (
            self._select_changes(changed, previous, current, original["alert_mode"]) if changed and previous is not None and current is not None else []
        )
        return changed, notice_for

    @staticmethod
    def _mark_pending_notice(entry: dict[str, Any], current: dict[str, str], notice_for: list[str], grant_id: str | None) -> None:
        fingerprint = hashlib.sha256("|".join(f"{key}:{current.get(key, '')}" for key in notice_for).encode()).hexdigest()[:24]
        entry["pending_notification"] = {"fingerprint": fingerprint, "binding": grant_id}

    def polled(
        self, source_type: str, prints: Mapping[str, tuple[str, str | None]] | None, complete: bool, now: datetime, *, grant_id: str | None = None
    ) -> int:
        """Save and notify only for the same still-authorized poll, even if comparing a large snapshot took time."""
        with self._lock:
            original = self._state[source_type]
            now = max(now, self._clock())
            if not self._poll_current(source_type, original, now, grant_id):
                return 0
            current = self._current_digests(prints, complete)
            previous = original["baseline"]
            changed, notice_for = self._diff_and_select(original, previous, current)
            now = max(now, self._clock())
            if not self._poll_current(source_type, original, now, grant_id):
                return 0
            entry = self._updated_poll(original, source_type, current, prints is None, changed, now)
            if current is not None and notice_for and self._notify is not None:
                self._mark_pending_notice(entry, current, notice_for, grant_id)
            self._commit_entry(source_type, entry)
            self._asked.discard(source_type)
            if prints is not None:
                self._prepare_matching_items(source_type, grant_id, entry, prints, notice_for)
                self._report_changes(source_type, grant_id, prints, notice_for, previous or {})
        self._drain_notice(source_type)
        return len(changed)

    def retry_notifications(self) -> int:
        """Retry only previously saved notices. Never poll a source just to retry a delivery."""
        return sum(self._drain_notice(source) for source in self._types)

    def _drain_notice(self, source: str) -> int:
        notify = self._notify
        if notify is None:
            return 0
        with self._lock:
            pending = self._state[source]["pending_notification"]
            if pending is None or source in self._dispatching:
                return 0
            self._dispatching.add(source)
        try:
            outcome = self._offer_saved_notice(source, pending, notify)
            if outcome == "unavailable":
                return 0
            with self._lock, suppress(OSError):
                entry = self._state[source]
                if entry["pending_notification"] == pending:
                    self._commit_entry(source, dict(entry, pending_notification=None))
            return int(outcome == "delivered")
        finally:
            with self._lock:
                self._dispatching.discard(source)

    def _offer_saved_notice(self, source: str, pending: dict[str, str | None], notify: Callable[[Notification], Any]) -> Any:
        grant, fingerprint = pending["binding"], pending["fingerprint"]
        if not self.permits_notification(source, grant):
            return "refused"
        try:
            return notify(Notification("source_changed", source, "normal", f"source_changed:{source}:{fingerprint}", grant_id=grant))
        except OSError:
            return "unavailable"

    def _poll_current(self, source: str, entry: dict[str, Any], now: datetime, grant: str | None) -> bool:
        last = _parse(entry["last_poll_at"])
        return (
            not self._finish(entry, now)
            and (source in self._asked or (not entry["paused"] and self._budget_available(entry, now)))
            and self._permitted(source)
            and entry["pending_notification"] is None
            and self._same_binding(source, grant)
            and (last is None or now >= last)
        )

    def _updated_poll(
        self, original: dict[str, Any], source: str, current: dict[str, str] | None, unavailable: bool, changed: list[str], now: datetime
    ) -> dict[str, Any]:
        state = dict(original)
        today = self._today(now)
        if state["day"] != today:
            state["day"], state["polls_today"] = today, 0
        state["polls_today"] += 1
        state["last_poll_catch_up"] = self._pace.get(source) != "asked" and _overdue(_parse(state["last_poll_at"]), now, state["cadence_minutes"])
        state["last_poll_at"] = _iso(now)
        if source.startswith(EXTERNAL_PREFIX):
            state["last_poll_unavailable"] = unavailable
        if current is not None:
            state["baseline"] = current
        if changed:
            state["changes_seen"] += len(changed)
            state["last_change_at"] = _iso(now)
        return state

    def _report_changes(
        self, source: str, grant: str | None, prints: Mapping[str, tuple[str, str | None]], matched: list[str], previous: Mapping[str, str]
    ) -> None:
        """UC-030: where the owner turned runs on, the items this look found new or changed (a removed item is not one), newest first, and whether all of them are new."""
        entry = self._state.get(source)
        if self._on_change is None or entry is None or not entry["background_runs"] or not grant or not matched:
            return
        selected = set(matched)
        ordered = sorted(((date or "", ident, sha) for ident, (sha, date) in prints.items() if _key(ident) in selected), reverse=True)
        items = {ident: sha for _, ident, sha in ordered[:MAX_PREPARED_ITEMS]}
        if items:
            self._on_change(source, grant, items, all(_key(ident) not in previous for ident in items))

    def _prepare_matching_items(
        self,
        source: str,
        grant: str | None,
        entry: dict[str, Any],
        prints: Mapping[str, tuple[str, str | None]],
        matched: list[str],
    ) -> None:
        token = entry["prepare_token"]
        if self._prepare_review is None or not grant or not token or not matched or not self.preparation_current(source, grant, token):
            return
        selected = set(matched)
        ordered = sorted(((date or "", ident, sha) for ident, (sha, date) in prints.items() if _key(ident) in selected), reverse=True)
        if ordered and self.preparation_current(source, grant, token):
            left_out = max(0, len(ordered) - MAX_PREPARED_ITEMS)
            with self._lock:
                self._state[source]["prepare_left_out"] = left_out
                self._save()
            with suppress(CoreError, OSError):  # an optional draft must not stop the watcher
                self._prepare_review(source, grant, token, {ident: sha for _, ident, sha in ordered[:MAX_PREPARED_ITEMS]})

    @staticmethod
    def _select_changes(changed: list[str], baseline: Mapping[str, str], current: Mapping[str, str], mode: str) -> list[str]:
        if mode == "new_only":
            return [issue for issue in changed if issue in current and issue not in baseline]
        if mode == "edited_only":
            return [issue for issue in changed if issue in current and issue in baseline]
        return changed

    # ---- what the owner sees and sets -------------------------------------------------------------------------------------------------------------
    def _row_state(self, source_type: str, entry: dict[str, Any], now: datetime) -> tuple[str, str | None, int]:
        """The watcher's state, why it stopped if it did, and how many polls it has made today."""
        permitted = self._permitted(source_type)
        stopped = "schedule_finished" if self._finish(entry, now) else (None if permitted else (entry["stopped"] or "not_permitted"))
        today, saved = self._today(now), entry["day"]
        clock_rewound = saved is not None and today < saved
        today_polls = entry["polls_today"] if saved is not None and today <= saved else 0
        if stopped is not None:
            state = "stopped"
        elif entry["paused"]:
            state = "paused"
        elif clock_rewound or today_polls >= entry["daily_budget"]:
            state = "budget_reached"
        else:
            state = "active"
        return state, stopped, today_polls

    def _next_poll(self, source: str, entry: dict[str, Any], state: str, last: datetime | None, now: datetime) -> datetime | None:
        """When an active watcher polls next on its own (`_planned`), not after its stop date."""
        if state != "active" or entry["pending_notification"] is not None:
            return None
        planned = self._planned(source, entry, last, now)
        if planned is None:
            return None
        next_at = max(now, planned)
        cutoff = _parse(entry["stop_after"])
        if cutoff is not None and next_at >= cutoff:
            return None
        return next_at

    def _row(self, source_type: str, now: datetime) -> dict[str, Any]:
        entry = self._state[source_type]
        state, stopped, today_polls = self._row_state(source_type, entry, now)
        last = _parse(entry["last_poll_at"])
        next_at = self._next_poll(source_type, entry, state, last, now)
        return {
            "watcher_id": source_type,
            **({"pace": self._pace[source_type]} if source_type in self._pace else {}),
            **({"updating": True} if source_type in self._asked else {}),
            **({"attachments": entry["attachments"], "unopened": self._unopened[source_type]()[:MAX_SHOWN_UNOPENED]} if source_type in self._unopened else {}),
            **({"detects": {kind: kind not in entry["not_detected"] for kind in self._kinds[source_type]}} if source_type in self._kinds else {}),
            "background_runs": entry["background_runs"],
            "state": state,
            "stop_reason": stopped,
            "cadence_minutes": entry["cadence_minutes"],
            "daily_budget": entry["daily_budget"],
            "polls_today": today_polls,
            "last_poll_at": entry["last_poll_at"],
            "next_poll_at": _iso(next_at),
            "changes_seen": entry["changes_seen"],
            "last_change_at": entry["last_change_at"],
            "alert_mode": entry["alert_mode"],
            **({"notification_pending": True} if entry["pending_notification"] is not None else {}),
            **({"last_poll_catch_up": True} if entry["last_poll_catch_up"] and last is not None else {}),
            **({"catch_up_due": True} if next_at is not None and _overdue(last, now, entry["cadence_minutes"]) else {}),
            "stop_after": entry["stop_after"],
            **({"prepare_review": entry["prepare_token"] is not None} if source_type in self._prepare_sources else {}),
            **({"review_left_out": entry["prepare_left_out"]} if source_type in self._prepare_sources and entry.get("prepare_left_out") else {}),
            **({"last_poll_unavailable": entry["last_poll_unavailable"]} if source_type.startswith(EXTERNAL_PREFIX) else {}),
        }

    def reads_attachments(self, source_type: str) -> bool:
        """Whether the owner lets the files attached to this source's items be read."""
        with self._lock:
            entry = self._state.get(source_type)
            return source_type in self._unopened and entry is not None and entry["attachments"] is True

    def detects(self, source_type: str) -> list[str]:
        """The kinds of thing the owner lets Atlas look for in this source."""
        with self._lock:
            entry = self._state.get(source_type)
            return [] if entry is None else [kind for kind in self._kinds.get(source_type, ()) if kind not in entry["not_detected"]]

    def listing(self) -> dict[str, Any]:
        """Return the listing of watchers, with their rows as of now."""
        with self._lock:
            now = self._clock()
            return {"watchers": [self._row(t, now) for t in self._types]}

    def _check_switches(self, source: str, body: Mapping[str, Any]) -> None:
        # Checks run in this order and all happen before anything changes.
        self._check_numeric_limits(body)
        if "paused" in body and type(body["paused"]) is not bool:
            raise CoreError("invalid_request")
        if source in self._pace and body.keys() & {"cadence_minutes", "daily_budget"}:
            raise CoreError("invalid_request")  # updated in the morning or when asked: it has no minutes to set
        if "update_now" in body and (body["update_now"] is not True or source.startswith(EXTERNAL_PREFIX) or not self._permitted(source)):
            raise CoreError("invalid_request")
        if "read_attachments" in body and (type(body["read_attachments"]) is not bool or source not in self._unopened):
            raise CoreError("invalid_request")
        if "detects" in body:
            self._check_detects(source, body["detects"])
        self._check_prepare_review(source, body)
        self._check_background_runs(source, body)

    def _check_detects(self, source: str, wanted: Any) -> None:
        known = self._kinds.get(source, ())
        if not isinstance(wanted, dict) or not wanted or any(kind not in known or type(on) is not bool for kind, on in wanted.items()):
            raise CoreError("invalid_request")

    @staticmethod
    def _check_numeric_limits(body: Mapping[str, Any]) -> None:
        for key, top in (("cadence_minutes", MAX_MINUTES), ("daily_budget", MAX_BUDGET)):
            value = body.get(key, 1)
            if not (isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= top):
                raise CoreError("invalid_request")  # checked before anything changes

    def _check_prepare_review(self, source: str, body: Mapping[str, Any]) -> None:
        if "prepare_review" in body and (
            type(body["prepare_review"]) is not bool or source not in self._prepare_sources or (body["prepare_review"] and not self._permitted(source))
        ):
            raise CoreError("invalid_request")

    def _check_background_runs(self, source: str, body: Mapping[str, Any]) -> None:
        if "background_runs" in body and (type(body["background_runs"]) is not bool or (body["background_runs"] and not self._permitted(source))):
            raise CoreError("invalid_request")

    def _check_cutoff(self, body: Mapping[str, Any], entry: Mapping[str, Any], now: datetime) -> datetime | None:
        stop_after = body.get("stop_after", entry["stop_after"])
        cutoff = _parse(stop_after)
        if "stop_after" in body and stop_after is not None and (cutoff is None or not now < cutoff <= now + timedelta(days=MAX_WATCH_DAYS)):
            raise CoreError("invalid_request")
        return cutoff

    def _check_config(self, source: str, entry: Mapping[str, Any], body: Mapping[str, Any], now: datetime) -> tuple[str, datetime | None]:
        self._check_switches(source, body)
        requested_mode = body.get("alert_mode", entry["alert_mode"])
        if requested_mode not in ALERT_MODES or (source.startswith(EXTERNAL_PREFIX) and requested_mode != "any_change"):
            raise CoreError("invalid_request")
        return requested_mode, self._check_cutoff(body, entry, now)

    def _apply_end_state(self, entry: dict[str, Any], body: Mapping[str, Any], now: datetime) -> None:
        if self._ended(entry, now):
            entry["stopped"] = None if "stop_after" in body else "schedule_finished"
            entry["baseline"] = None

    @staticmethod
    def _apply_prepare_and_flags(entry: dict[str, Any], body: Mapping[str, Any]) -> None:
        if "prepare_review" in body or entry["prepare_token"] is not None:
            enabled = body.get("prepare_review", entry["prepare_token"] is not None)
            entry["prepare_token"] = secrets.token_hex(16) if enabled else None
        if "background_runs" in body:
            entry["background_runs"] = body["background_runs"]
        if "read_attachments" in body:
            entry["attachments"] = body["read_attachments"]
        if "detects" in body:
            entry["not_detected"] = sorted(
                {kind for kind in entry["not_detected"] if kind not in body["detects"]} | {k for k, on in body["detects"].items() if not on}
            )
        if "paused" in body:
            entry["paused"] = body["paused"]
        for key in ("cadence_minutes", "daily_budget"):
            if key in body:
                entry[key] = body[key]

    def configure(self, body: Mapping[str, Any], *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Pause or resume one watcher and set its cadence (minutes) and daily budget (looks per day). An unknown watcher is not found."""
        with self._lock:
            if not owner_active():
                raise CoreError("forbidden")
            source = str(body.get("watcher_id"))
            original = self._state.get(source)
            if original is None:
                raise CoreError("not_found")
            entry = dict(original)
            now = self._clock()
            requested_mode, cutoff = self._check_config(source, entry, body, now)
            self._apply_end_state(entry, body, now)
            if entry["alert_mode"] != requested_mode or body.get("paused") is True or self._ended(original, now):
                entry["pending_notification"] = None
            entry["alert_mode"], entry["stop_after"] = requested_mode, _iso(cutoff)
            self._apply_prepare_and_flags(entry, body)
            if not owner_active():
                raise CoreError("forbidden")
            self._commit_entry(source, entry)
            asked = "update_now" in body
            if asked:
                self._asked.add(source)
        if self._resumed is not None and not source.startswith(EXTERNAL_PREFIX) and (asked or not entry["paused"]):
            self._resumed(source)
        return self.listing()
