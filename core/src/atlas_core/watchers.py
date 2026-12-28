"""Proactive watchers and notifications (Stage 6): they observe and tell the owner; they never act.

A watcher looks at records the Core already holds (a bill due soon, a conflict in the calendar, an unusual transaction) and produces a Notification. A notification carries a kind, a record id and a priority
and NO content (no amount, no title, no name): it is safe to hand to the operating system's notification centre, which the owner's other devices and the lock screen can read. The text the owner sees is
fetched from the Core after the owner opens it, through the normal guarded path. Quiet hours hold non-urgent notifications; the same event is never delivered twice; and a watcher has no way to call the
Action Gateway: at most it names an action the owner may choose to take.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import tempfile
import threading
from collections import defaultdict, deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .errors import CoreError

QUIET_START, QUIET_END = time(22, 0), time(7, 0)
URGENT = "urgent"
DAYS_AHEAD_FOR_BILL = 3


@dataclass(frozen=True)
class Notification:
    """A notification for the owner: its kind, its dedupe key and its details."""

    kind: str  # bill_due | calendar_conflict | possible_duplicate | unusual_transaction | storage_pressure | custom
    record_id: str
    priority: str  # normal | urgent
    dedupe_key: str
    suggested_action: str | None = None  # the NAME of an action the owner may take; never an executed one
    grant_id: str | None = None  # internal only; never crosses the notification API or push boundary


def _quiet(now: datetime) -> bool:
    t = now.timetz().replace(tzinfo=None)
    return t >= QUIET_START or t < QUIET_END


def bills_due(items: Iterable[tuple[str, datetime]], now: datetime) -> list[Notification]:
    """`items`: (record id, due moment). Due within three days, not already past by more than a day. Overdue-by-today is urgent."""
    out = []
    for record_id, due in items:
        delta = due - now
        if timedelta(days=-1) <= delta <= timedelta(days=DAYS_AHEAD_FOR_BILL):
            out.append(
                Notification("bill_due", record_id, URGENT if delta <= timedelta(0) else "normal", f"bill_due:{record_id}:{due.date()}", "finance.review_bill")
            )
    return out


def _utc_interval(record_id: str, start: datetime, end: datetime) -> tuple[str, datetime, datetime]:
    return record_id, start.astimezone(UTC), end.astimezone(UTC)


def calendar_conflicts(events: Iterable[tuple[str, datetime, datetime]], *, limit: int | None = None) -> list[Notification]:
    """Pairs of events whose time ranges overlap (touching ends do not overlap)."""
    ordered = sorted((_utc_interval(a, b, c) for a, b, c in events if b.tzinfo is not None and c.tzinfo is not None), key=lambda e: (e[1], e[0]))
    ordered = [event for event in ordered if event[1] < event[2]]  # an empty range never overlaps
    out = []
    for i, (id_a, _, end_a) in enumerate(ordered):
        for j in range(i + 1, len(ordered)):
            id_b, start_b, _ = ordered[j]
            if start_b >= end_a:
                break
            first, second = sorted((id_a, id_b))
            out.append(Notification("calendar_conflict", second, "normal", f"conflict:{first}:{second}", "calendar.edit"))
            if limit is not None and len(out) >= limit:
                return out
    return out


def approvals_waiting(approval_ids: Iterable[str]) -> list[Notification]:
    """One notice for each approval that waits for the owner: its opaque id only, never what it would do."""
    return [Notification("approval_waiting", key, "normal", f"approval:{key}") for key in approval_ids]


def trips_starting(items: Iterable[Mapping[str, Any]]) -> list[Notification]:
    """One notice for each trip of `briefing.upcoming_sections` that starts soon; a changed start date is told again."""
    return [Notification("trip_starting", str(i["record_id"]), "normal", f"trip:{i['record_id']}:{str(i['at'])[:10]}") for i in items]


def unusual_transactions(record_ids: Iterable[str]) -> list[Notification]:
    """One notification per transaction the Finance calculation found unusual (finance_calc.unusual). Like every notification it carries a kind and
    a record id only: no amount, merchant or category, which the owner sees after opening it, through the Finance grant."""
    return [Notification("unusual_transaction", rid, "normal", f"unusual:{rid}", "finance.review") for rid in record_ids]


def storage_pressure(level: str, now: datetime) -> list[Notification]:
    """One notification when the disk Atlas keeps its data on is low or critical on space (UC-044, UC-L24): its kind and the level, nothing else (no size,
    no folder, no file). Critical is urgent, because Atlas has stopped taking in new items. Once a day at most per level; nothing when there is room. It
    names no action: Atlas itself only pauses derived work, and never deletes anything to make room."""
    if level not in ("low", "critical"):
        return []
    return [Notification("storage_pressure", level, URGENT if level == "critical" else "normal", f"storage_pressure:{level}:{now.date()}")]


MIN_PHONE_DIGITS = 7


def _phone(value: str) -> str:
    digits = "".join(ch for ch in value if ch.isdigit())
    return digits[-9:] if len(digits) >= MIN_PHONE_DIGITS else ""  # the last nine digits: +31 6 1234 5678 and 06 12345678 are one number


def record_duplicates(domain: str, records: Iterable[tuple[str, str, dict[str, str]]], *, limit: int | None = None) -> list[Notification]:
    """Pairs of the owner's own records that look like one thing recorded twice (UC-L23): contacts sharing an email address (without case) or a phone
    number (by its digits), and calendar events with the same title (without case or spacing) and the same start. Reported for the owner to decide;
    nothing is merged or removed, so both originals stay as they are."""
    keys: dict[str, list[str]] = defaultdict(list)
    for record_id, title, fields in records:
        if domain == "contacts":
            email = fields.get("email", "").strip().casefold()
            for key in (f"email:{email}" if email else "", f"phone:{_phone(fields.get('phone', ''))}" if _phone(fields.get("phone", "")) else ""):
                if key:
                    keys[key].append(record_id)
        elif domain == "calendar":
            try:
                start = datetime.fromisoformat(fields.get("starts", "").strip().replace("Z", "+00:00"))
            except ValueError:
                continue
            if start.utcoffset() is not None:
                keys[f"event:{' '.join(title.casefold().split())}:{start.astimezone(UTC).isoformat()}"].append(record_id)
    pairs = _duplicate_pairs(keys, limit)
    return [Notification("possible_duplicate", second, "normal", f"duplicate:{first}:{second}", f"{domain}.archive") for first, second in pairs]


def _duplicate_pairs(keys: dict[str, list[str]], limit: int | None) -> list[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for key in sorted(keys):
        ids = sorted(set(keys[key]))
        for i, first in enumerate(ids):
            for j in range(i + 1, len(ids)):
                pairs.add((first, ids[j]))
                if limit is not None and len(pairs) >= limit:
                    return sorted(pairs)
    return sorted(pairs)


class Notifier:
    """Delivers through an injected `deliver` (the OS notification centre on a Mac). Holds quiet-hours notifications until morning and never delivers one event twice."""

    def __init__(self, deliver: Callable[[Notification], None], clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._deliver, self._clock = deliver, clock
        self._seen: set[str] = set()
        self.held: list[Notification] = []

    def offer(self, notification: Notification) -> str:
        """Offer a notification unless it is a duplicate, and return how it was handled."""
        if notification.dedupe_key in self._seen:
            return "duplicate"
        if _quiet(self._clock()) and notification.priority != URGENT:
            if all(h.dedupe_key != notification.dedupe_key for h in self.held):
                self.held.append(notification)
            return "held"
        self._seen.add(notification.dedupe_key)
        self._deliver(notification)
        return "delivered"

    def release_held(self) -> int:
        """Called when quiet hours end: delivers what was held, once each."""
        if _quiet(self._clock()):
            return 0
        pending, self.held = self.held, []
        for n in pending:
            if n.dedupe_key not in self._seen:
                self._seen.add(n.dedupe_key)
                self._deliver(n)
        return len(pending)


def push_payload(notification: Notification) -> dict[str, str]:
    """What may leave the Mac for a push service (Stage 8): a kind and a record id, nothing else. The phone fetches the text from the Core, over the authenticated channel, after the owner opens it."""
    return {"k": notification.kind, "id": notification.record_id}


CATEGORIES = (
    "bill_due",
    "calendar_conflict",
    "possible_duplicate",
    "unusual_transaction",
    "briefing_ready",
    "source_changed",
    "storage_pressure",
    "place_reminder",  # UC-037
    "approval_waiting",
    "trip_starting",
)  # the kinds the owner can turn on or off, one switch each
MAX_KEPT = 200  # notifications kept for the in-app list (the oldest dismissed, then the oldest read, go first; unread ones are kept)
MAX_SEEN = 5000  # dedupe keys remembered across restarts
ITEM_STATES = ("unread", "read", "dismissed")


def notification_id(dedupe_key: str) -> str:
    """A content-free identifier of one notification (the dedupe key can name record ids; the id names nothing)."""
    return "n" + hashlib.sha256(dedupe_key.encode()).hexdigest()[:31]


def _valid_items(values: list[Any]) -> list[dict[str, Any]]:
    """Stored notification items of a known kind and state; anything else is damage and is dropped."""
    return [i for i in values if isinstance(i, dict) and i.get("kind") in CATEGORIES and i.get("state") in ITEM_STATES and isinstance(i.get("record_id"), str)]


def _held_from(raw: Any) -> Notification | None:
    if not (isinstance(raw, dict) and raw.get("kind") in CATEGORIES and raw.get("priority") in ("normal", URGENT)):
        return None
    if not (isinstance(raw.get("record_id"), str) and isinstance(raw.get("dedupe_key"), str)):
        return None
    return Notification(raw["kind"], raw["record_id"], raw["priority"], raw["dedupe_key"], raw.get("suggested_action"), raw.get("grant_id"))


_SEAL_MAGIC = b"ATNF1"  # the file format: magic, a 12-byte nonce, then the AES-256-GCM sealed JSON state
_SEAL_NONCE_BYTES = 12
_SEAL_KEY_BYTES = 32
_SEAL_AAD = b"atlas notifications file v1"  # binds the blob to this file's use


def seal_state(state: dict[str, Any], key: bytes) -> bytes:
    """Encrypt the watcher state under a fresh nonce with the key, and return the sealed bytes."""
    nonce = secrets.token_bytes(_SEAL_NONCE_BYTES)
    return _SEAL_MAGIC + nonce + AESGCM(key).encrypt(nonce, json.dumps(state).encode("utf-8"), _SEAL_AAD)


def read_notification_file(path: Path, key: bytes) -> dict[str, Any] | None:
    """The saved notification state, or None when the file is missing, not sealed with this key, or damaged."""
    try:
        blob = path.read_bytes()
    except OSError:
        return None
    head = len(_SEAL_MAGIC) + _SEAL_NONCE_BYTES
    if not blob.startswith(_SEAL_MAGIC) or len(blob) < head:
        return None
    try:
        plain = AESGCM(key).decrypt(blob[len(_SEAL_MAGIC) : head], blob[head:], _SEAL_AAD)
        data = json.loads(plain.decode("utf-8"))
    except (InvalidTag, ValueError):
        return None
    return data if isinstance(data, dict) else None


class NotificationCenter(Notifier):
    """The Core's durable notifications (UC-L25): the same quiet-hours and once-only rules as `Notifier`, kept in a file in the data folder so that a
    restart neither forgets what was delivered (no notification twice) nor what the owner read or dismissed. Each kind is a category the owner can turn
    off; an offer in a category that is off is not delivered, kept or remembered. Every kept notification carries a kind, a record id and a priority,
    never content, so a push payload says nothing private. The file itself is sealed (AES-256-GCM, a key derived from the designation key), so the
    kinds and record ids it holds are not readable from the data folder (PRIV-P3)."""

    def __init__(
        self,
        path: Path,
        deliver: Callable[[dict[str, str]], None] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        grant_current: Callable[[str, str, str | None], bool] | None = None,
        *,
        key: bytes,
    ) -> None:
        super().__init__(self._record, clock)
        self._grant_current = grant_current
        self._path, self._push, self._lock = path, deliver, threading.RLock()
        if not isinstance(key, bytes) or len(key) != _SEAL_KEY_BYTES:
            raise ValueError("notification_key_invalid")
        self._key = key  # PRIV-P3: the state file is sealed with this key, never written as plain JSON
        self._items: list[dict[str, Any]] = []
        self._off: set[str] = set()
        self._recent_keys: deque[str] = deque()
        self._pending_push: list[Notification] = []
        self._load()

    def _read_state(self) -> tuple[Any, bool]:
        """The saved state and whether it came from a file written before sealing (read once; the next save replaces it, sealed)."""
        state = read_notification_file(self._path, self._key)
        if state is not None or not self._path.is_file():
            return state, False
        try:
            return json.loads(self._path.read_text(encoding="utf-8")), True
        except (OSError, ValueError):
            return None, False  # damaged, or sealed with another key: start empty rather than fail the Core

    @staticmethod
    def _listed(raw: dict[str, Any], name: str) -> list[Any]:
        """A field of the wrong type is damage too: it reads as empty, never as a start-up failure."""
        value = raw.get(name)
        return value if isinstance(value, list) else []

    def _load_seen(self, raw: dict[str, Any]) -> None:
        keys = list(dict.fromkeys(k for k in self._listed(raw, "seen") if isinstance(k, str)))[-MAX_SEEN:]
        self._recent_keys.extend(keys)
        self._seen = set(keys)

    def _load(self) -> None:
        if not self._path.exists():
            return
        raw, legacy = self._read_state()
        if not isinstance(raw, dict):
            raw = {}  # a damaged file: start empty rather than fail the Core (at worst a notification is shown again)
        self._load_seen(raw)
        self._off = {c for c in self._listed(raw, "off") if c in CATEGORIES}
        self._items = _valid_items(self._listed(raw, "items"))
        self.held = [n for n in (_held_from(h) for h in self._listed(raw, "held")) if n is not None]
        if legacy:
            self._save()  # replace the plain-text file with the sealed one at once

    def _save(self) -> None:
        state = {
            "seen": list(self._recent_keys),
            "off": sorted(self._off),
            "items": self._items,
            "held": [
                {
                    "kind": n.kind,
                    "record_id": n.record_id,
                    "priority": n.priority,
                    "dedupe_key": n.dedupe_key,
                    "suggested_action": n.suggested_action,
                    **({"grant_id": n.grant_id} if n.grant_id is not None else {}),
                }
                for n in self.held
            ],
        }
        blob = seal_state(state, self._key)
        fd, scratch = tempfile.mkstemp(prefix=".atlas-notifications-", dir=self._path.parent)  # owner-only (0600) from creation
        temporary = Path(scratch)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(blob)
                handle.flush()
                os.fsync(handle.fileno())
            temporary.replace(self._path)
        finally:
            temporary.unlink(missing_ok=True)

    def _record(self, n: Notification) -> None:
        self._recent_keys.append(n.dedupe_key)
        if len(self._recent_keys) > MAX_SEEN:
            self._seen.discard(self._recent_keys.popleft())
        self._items.append(
            {
                "id": notification_id(n.dedupe_key),
                "kind": n.kind,
                "record_id": n.record_id,
                "priority": n.priority,
                "suggested_action": n.suggested_action,
                "at": self._clock().replace(microsecond=0).isoformat(),  # whole seconds: every client parses it the same way
                "state": "unread",
                **({"grant_id": n.grant_id} if n.grant_id is not None else {}),
            }
        )
        if len(self._items) > MAX_KEPT:  # the oldest dismissed, else the oldest read, goes; an unread notification is never dropped
            victim = next((i for i in self._items if i["state"] == "dismissed"), None) or next((i for i in self._items if i["state"] == "read"), None)
            if victim is not None:
                self._items.remove(victim)
        self._pending_push.append(n)

    def _flush_push(self) -> None:
        pending, self._pending_push = self._pending_push, []
        if self._push is not None:
            for n in pending:
                if n.kind not in self._off and self._visible(n.kind, n.record_id, n.grant_id):
                    with contextlib.suppress(Exception):  # the kept notification remains available even if the optional banner adapter fails
                        self._push(push_payload(n))  # content-free: a kind and a record id only

    def _persist_delivery(self, snapshot: tuple[list[dict[str, Any]], list[Notification], deque[str], set[str]]) -> bool:
        try:
            self._save()
        except OSError:
            self._items, self.held, self._recent_keys, self._seen = snapshot
            self._pending_push.clear()
            return False
        self._flush_push()
        return True

    def _delivery_snapshot(self) -> tuple[list[dict[str, Any]], list[Notification], deque[str], set[str]]:
        return self._items.copy(), self.held.copy(), self._recent_keys.copy(), self._seen.copy()

    def enabled(self, category: str) -> bool:
        """Return whether a notification category is enabled for the owner."""
        with self._lock:
            return category in CATEGORIES and category not in self._off

    def _visible(self, kind: str, record_id: str, grant_id: str | None) -> bool:
        return grant_id is None if self._grant_current is None else self._grant_current(kind, record_id, grant_id)

    def offer(self, notification: Notification) -> str:
        """Offer a notification to the owner if its category is known and visible, and return how it was handled."""
        with self._lock:
            if notification.kind not in CATEGORIES or not self._visible(notification.kind, notification.record_id, notification.grant_id):
                return "refused"
            if notification.kind in self._off:
                return "muted"
            snapshot = self._delivery_snapshot()
            outcome = super().offer(notification)
            if outcome != "duplicate" and not self._persist_delivery(snapshot):
                return "unavailable"
            return outcome

    def release_held(self) -> int:
        """Release the held notifications that may now be delivered, and return how many were released."""
        with self._lock:
            snapshot = self._delivery_snapshot()
            self.held = [n for n in self.held if self._visible(n.kind, n.record_id, n.grant_id)]
            removed = len(self.held) != len(snapshot[1])
            released = super().release_held()
            if (released or removed) and not self._persist_delivery(snapshot):
                return 0
            return released

    def listing(self) -> dict[str, Any]:
        """What the in-app list shows: every kept notification that is not dismissed, newest first, and each category's switch."""
        with self._lock:
            shown = [
                {key: value for key, value in i.items() if key != "grant_id"}
                for i in reversed(self._items)
                if i["state"] != "dismissed" and self._visible(i["kind"], i["record_id"], i.get("grant_id"))
            ]
            return {"notifications": shown, "categories": [{"category": c, "on": c not in self._off} for c in CATEGORIES]}

    def _mark(self, item_id: str, state: str, owner_active: Callable[[], bool]) -> dict[str, Any]:
        with self._lock:
            item = next((i for i in self._items if i["id"] == item_id), None)
            if item is None or not self._visible(item["kind"], item["record_id"], item.get("grant_id")):
                raise CoreError("not_found")
            if not owner_active():
                raise CoreError("forbidden")
            if item["state"] != "dismissed" and item["state"] != state:
                previous = item["state"]
                item["state"] = state  # dismissed is final; read never goes back to unread
                try:
                    self._save()
                except OSError:
                    item["state"] = previous
                    raise CoreError("internal_error") from None
            return self.listing()

    def read(self, item_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Mark a notification as read, if the owner is still active."""
        return self._mark(item_id, "read", owner_active)

    def dismiss(self, item_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Dismiss a notification, if the owner is still active."""
        return self._mark(item_id, "dismissed", owner_active)

    def set_category(self, category: str, on: bool, *, owner_active: Callable[[], bool] = lambda: True) -> dict[str, Any]:
        """Turn a notification category on or off, if the owner is still active."""
        with self._lock:
            if category not in CATEGORIES:
                raise CoreError("invalid_request")
            if not owner_active():
                raise CoreError("forbidden")
            previous_categories, previous_held = self._off.copy(), self.held
            if on:
                self._off.discard(category)
            else:
                self._off.add(category)
                self.held = [h for h in self.held if h.kind != category]  # nothing of a category the owner turned off is delivered later either
            try:
                self._save()
            except OSError:
                self._off, self.held = previous_categories, previous_held
                raise CoreError("internal_error") from None
            return self.listing()
