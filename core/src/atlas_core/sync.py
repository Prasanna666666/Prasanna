"""Offline edits from a remote device, applied safely (Stage 8): offline queue, idempotent replay, conflicts reported and never silently overwritten.

A device that has been offline keeps an ordered queue of operations, each with a unique id and the record VERSION it was made against. When it reconnects it sends the queue to the Core, which applies each
operation to the owner's own records (Calendar, Contacts, Notes) through the same versioned store and the same Action Gateway as the Mac app:

* **Replay is safe.** An operation id the Core has already applied is answered `duplicate` and changes nothing.
* **Conflicts are reported.** An edit made against an old version is a `conflict` that returns the Core's current version for the device to resolve; it never overwrites.
* **The device has no extra authority.** A revoked device's whole queue is `rejected`; a restricted domain (Finance, Health) or any domain the store does not hold is `rejected`; nothing about the queue
  can trigger an action that needs approval (those operations do not exist in the queue vocabulary).
* **Device caches hold only what was authorised and expire.** `CachePolicy` names what a device may keep (the records it is authorised for) and for how long. `SyncService.cache_directive` is the Core's ruling on that cache: keep only the authorised domains while the device is known, active and inside the TTL, otherwise tell the device to wipe it (revoked, unknown or expired).
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .actions import ActionGateway
from .contracts import INVENTORY_OWNER_FIELDS, TRAVEL_OWNER_FIELDS
from .identity import ClientRegistry

QUEUE_OPS = frozenset(
    {
        "calendar.create",
        "calendar.edit",
        "calendar.archive",
        "contacts.create",
        "contacts.edit",
        "contacts.archive",
        "notes.create",
        "notes.edit",
        "notes.archive",
        "travel.create",
        "travel.edit",
        "travel.archive",
        "inventory.create",
        "inventory.edit",
        "inventory.archive",
    }
)
MAX_OPS = 500
CACHE_TTL = timedelta(days=7)


@dataclass(frozen=True)
class QueuedOp:
    """A queued operation from a device: its operation identifier, its name and its payload."""

    op_id: str
    name: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class OpResult:
    """The result of one queued operation: its identifier, its status and an optional code."""

    op_id: str
    status: str  # applied | duplicate | conflict | rejected
    code: str = ""
    current_version: int | None = None


class OfflineQueue:
    """The device side: an ordered, durable-by-the-caller list of operations."""

    def __init__(self) -> None:
        self.ops: list[QueuedOp] = []

    def add(self, op_id: str, name: str, payload: dict[str, Any]) -> None:
        """Queue an operation by name, refusing any name that is not a queue operation."""
        if name not in QUEUE_OPS:
            raise ValueError("not an operation a device may queue")  # approval-gated actions are not in the vocabulary at all
        if any(o.op_id == op_id for o in self.ops):
            raise ValueError("duplicate op id")
        self.ops.append(QueuedOp(op_id, name, payload))


class SyncService:
    """Applies operations queued by devices in order, skipping duplicates and reporting conflicts."""

    def __init__(self, gateway: ActionGateway, registry: ClientRegistry, version_of: Callable[[str], int | None], receipts: Path | None = None) -> None:
        self._gateway, self._registry, self._version_of = gateway, registry, version_of
        self._applied: dict[tuple[str, str], OpResult] = {}  # (device, op id) -> its recorded result
        self._digests: dict[tuple[str, str], str] = {}  # (device, op id) -> hash of the operation it was first used for (the name and payload)
        self._receipts, self._lock = receipts, threading.Lock()
        if receipts is not None and receipts.exists():
            self._load(receipts)

    def _load(self, path: Path) -> None:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
                key = (row["device"], row["op"])
                self._digests[key] = row["digest"]
                if "status" in row:
                    self._applied[key] = OpResult(row["op"], row["status"], row.get("code", ""), row.get("version"))
            except (ValueError, KeyError, TypeError):
                continue  # a damaged line (a crash mid-write) is skipped; the receipts before it still count

    def _receipt(self, row: dict[str, Any]) -> None:
        if self._receipts is None:
            return
        fd = os.open(self._receipts, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    @staticmethod
    def _digest(op: QueuedOp) -> str:
        return hashlib.sha256(json.dumps([op.name, op.payload], sort_keys=True, default=str).encode()).hexdigest()

    def apply(self, device_id: str, ops: list[QueuedOp]) -> list[OpResult]:
        """Apply the queued operations from a known device and return the result of each."""
        if not self._registry.known(device_id) or self._is_revoked(device_id) or len(ops) > MAX_OPS:
            return [OpResult(o.op_id, "rejected", "device_not_allowed") for o in ops]
        with self._lock:
            return [OpResult(op.op_id, "rejected", "device_not_allowed") if self._is_revoked(device_id) else self._apply_one(device_id, op) for op in ops]

    def _apply_one(self, device_id: str, op: QueuedOp) -> OpResult:
        key, digest = (device_id, op.op_id), self._digest(op)
        known = self._digests.get(key)
        if known is not None and known != digest:
            return OpResult(op.op_id, "rejected", "operation_id_reused")  # one id is one operation, whatever the process has forgotten
        seen = self._applied.get(key)
        if seen is not None:
            # A duplicate indicates a previously applied write, never a refused or conflicting request.
            return OpResult(op.op_id, "duplicate", current_version=seen.current_version) if seen.status == "applied" else seen
        if known is None:
            self._digests[key] = digest
            self._receipt({"device": device_id, "op": op.op_id, "digest": digest})  # the intent, durable BEFORE the record changes
        result = self._one(device_id, op)
        if result.status in ("applied", "conflict", "rejected"):
            self._applied[key] = result  # a final refusal stays refused: the device resolves it with a NEW op
            self._receipt(
                {"device": device_id, "op": op.op_id, "digest": digest, "status": result.status, "code": result.code, "version": result.current_version}
            )
        return result

    def _is_revoked(self, device_id: str) -> bool:
        return not self._registry.is_active(device_id)

    def device_cache(self, device_id: str, now: datetime) -> dict[str, Any]:
        """What the sync reply tells this device about its own cache, read from the registry at the moment of the call."""
        policy = cache_policy(CACHEABLE_DOMAINS, now)
        return directive_record(self.cache_directive(device_id, policy, now), policy.expires_at)

    def cache_directive(self, device_id: str, policy: CachePolicy, now: datetime | None = None) -> CacheDirective:
        """The Core's ruling on a device's cache, read from the durable registry at the moment of the call (a revoke is seen at once)."""
        return cache_directive(policy, known=self._registry.known(device_id), active=self._registry.is_active(device_id), now=now)

    def _one(self, device_id: str, op: QueuedOp) -> OpResult:
        if op.name not in QUEUE_OPS:
            return OpResult(op.op_id, "rejected", "operation_not_allowed")
        fields = op.payload.get("fields")
        domain = op.name.partition(".")[0]
        private = {"inventory": INVENTORY_OWNER_FIELDS, "travel": TRAVEL_OWNER_FIELDS}.get(domain, ())
        if isinstance(fields, dict) and (fields.keys() & private):
            return OpResult(op.op_id, "rejected", "operation_not_allowed")
        outcome = self._gateway.propose(op.name, op.payload, origin="owner_request", idempotency_key=f"{device_id}:{op.op_id}")
        if outcome.status == "done":
            return OpResult(op.op_id, "applied", current_version=self._version_of(op.payload.get("id", "")))
        if outcome.code in ("conflict", "exists", "not_found"):  # a stale version, a replayed create, a missing record
            return OpResult(op.op_id, "conflict", "stale_or_missing", self._version_of(op.payload.get("id", "")))
        if outcome.status == "failed":
            return OpResult(op.op_id, "rejected", "outcome_unknown")
        return OpResult(op.op_id, "rejected", outcome.code or outcome.status)


@dataclass(frozen=True)
class CachePolicy:
    """The cache rules for a device: the domains it may keep, its expiry and whether to wipe on revocation."""

    domains: frozenset[str]
    expires_at: datetime
    wipe_on_revocation: bool = True


@dataclass(frozen=True)
class CacheDirective:
    """What a device should do with its cache: the domains it may keep and whether to wipe the cache."""

    keep: frozenset[str]  # the domains the device may still read from its cache
    wipe: bool  # the device must purge its cache for this owner
    reason: str  # "" while usable; otherwise "revoked", "unknown" or "expired"


def cache_directive(policy: CachePolicy, *, known: bool, active: bool, now: datetime | None = None) -> CacheDirective:
    """Pure ruling on a device cache. A revoked or unknown device keeps nothing; an expired cache keeps nothing; a revocation purges unless the policy says otherwise."""
    if not known:
        return CacheDirective(frozenset(), True, "unknown")
    if not active:
        return CacheDirective(frozenset(), policy.wipe_on_revocation, "revoked")
    if (now or datetime.now(UTC)) >= policy.expires_at:
        return CacheDirective(frozenset(), True, "expired")
    return CacheDirective(policy.domains, False, "")


def directive_record(ruling: CacheDirective, expires_at: datetime | None) -> dict[str, Any]:
    """The wire form of a ruling (contract DeviceCacheDirective). A purge has no expiry to wait for."""
    return {
        "keep": sorted(ruling.keep),
        "wipe": ruling.wipe,
        "reason": ruling.reason,
        "expires_at": None if ruling.wipe or expires_at is None else expires_at.replace(microsecond=0).isoformat(),
    }


CACHEABLE_DOMAINS = frozenset(name.partition(".")[0] for name in QUEUE_OPS)


def cache_policy(authorised_domains: frozenset[str], now: datetime | None = None) -> CachePolicy:
    """What a device may keep: only the owner's own-record domains it is authorised for, for a limited time. Finance and Health are never cached on a device (the Core's rules keep them local)."""
    allowed = CACHEABLE_DOMAINS & authorised_domains
    return CachePolicy(allowed, (now or datetime.now(UTC)) + CACHE_TTL)
