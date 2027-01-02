"""The Action Gateway (Stage 6; PRD 4.4): the only door through which Atlas does anything with a consequence.

* **The approval list is closed.** An action needs the owner's approval only if one of its declared effects is on PRD 4.4's four categories: (1) sending, publishing, sharing or uploading outside this device,
  (2) spending money, (3) deleting or overwriting without a reliable undo, (4) unlocking physical access or disabling a safety/security system. Nothing else ever prompts: `prompts` counts the approvals
  asked for, and a reversible local action leaves it at zero.
* **Approval is single-use and bound.** It is bound to a hash of the action name and its whole payload (destination, recipient, attachments, amount, terms are part of the payload), expires, and is consumed
  by the one execution it was for. Any material change to the payload is a different binding, so it needs a new approval.
* **Content is never the owner.** A proposal whose origin is untrusted content (a document, an e-mail, a web page, a tool's output) is refused outright: it cannot be approved by what it says, and it cannot
  widen anything. Only an owner request or the owner's own automation policy may propose.
* **Honest outcomes.** Every proposal ends as `done`, `needs_approval`, `refused` or `failed`, with a code. A reversible action records how to undo it; a retried proposal with the same idempotency key
  returns the recorded result and does not run twice; the same key with a different payload is a conflict.
* **Audit.** Every outcome is appended to a hash-chained log of the action name, a hash of the payload, the outcome and the approval used; never the payload itself.
* **Revocable connectors.** An action may belong to a connector; revoking the connector refuses all its actions from then on.

This module performs no I/O of its own: handlers are injected, so a test (or an adapter) supplies the effect.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
import threading
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any, Protocol, TypeVar

from .errors import CoreError

EFFECTS = frozenset({"read", "local_reversible", "local_irreversible", "external_send", "spend", "physical_security"})
CATEGORY = {
    "external_send": 1,
    "spend": 2,
    "local_irreversible": 3,
    "physical_security": 4,
}  # PRD 4.4, exhaustive: a new category is an owner decision, not a code change here
ORIGINS = frozenset({"owner_request", "owner_policy", "untrusted_content"})
APPROVAL_TTL = timedelta(minutes=10)
APPROVAL_SCHEMA_VERSION = 2  # version 2 may durably record an explicit declined state
_WriteResult = TypeVar("_WriteResult")
GENESIS = "0" * 64

Handler = Callable[[dict[str, Any]], dict[str, Any]]
Undo = Callable[[dict[str, Any], dict[str, Any]], None]


# The codes a local record store refuses a change with BEFORE writing anything (records.py, recordstore.py). They name no content, so an Atlas-only
# action reports them as `refused` with the code instead of a bare `handler_failed`, and the owner can see why (e.g. a time without its offset).
LOCAL_REFUSALS = frozenset(
    {
        "ambiguous_time",
        "bad_date",
        "bad_time",
        "bad_time_range",
        "conflict",
        "exists",
        "invalid",
        "not_found",
        "wrong_domain",
        "dependency_cycle",
        "dependency_missing",
        "dependency_open",
    }
)


class ActionNotPerformed(Exception):
    """Raised by a handler that can PROVE it did nothing (it refused before any effect). Only this makes a failed external action safe to retry under the same idempotency key; any other failure of an
    action with an external connector is an ambiguous outcome: the provider may have committed it, so it is never run again blindly (TARGET_ARCHITECTURE §20)."""


@dataclass(frozen=True)
class ActionSpec:
    """Static description of a gated action, including the effects it has on the owner's data."""

    name: str
    effects: frozenset[str]
    handler: Handler
    undo: Undo | None = None
    connector: str | None = None
    # an undo that also marks its durable receipt undone in the same transaction as the effect (UC-L14); used whenever receipts are kept
    atomic_undo: Callable[[dict[str, Any], dict[str, Any], str], None] | None = None
    undo_available: Callable[[dict[str, Any]], bool] | None = None
    outside_store: bool = False  # a reversible local OS effect still needs the durable uncertainty fence

    def __post_init__(self) -> None:
        if not self.effects or not self.effects <= EFFECTS:
            raise ValueError("effects must be a non-empty subset of the closed list")
        if "local_reversible" in self.effects and self.undo is None:
            raise ValueError("an action that claims to be reversible must say how to undo it")

    @property
    def category(self) -> int | None:
        """The approval category it falls under, or None if it never prompts. An action with several effects reports its highest-numbered category (audit finding 1). The numbers are PRD 4.4 list positions, not a severity order; see docs/genesis/DECISIONS.md."""
        found = [CATEGORY[e] for e in self.effects if e in CATEGORY]
        return max(found) if found else None


@dataclass(frozen=True)
class Outcome:
    """Result of proposing or running an action: its status, reason code and any approval details."""

    status: str  # done | needs_approval | refused | failed
    code: str = ""
    action_id: str | None = None
    result: dict[str, Any] | None = None
    approval_id: str | None = None
    category: int | None = None
    exact_payload: dict[str, Any] | None = None  # what the owner is shown for approval, exactly as it will run
    approval_expires_at: str | None = None


@dataclass
class Approval:
    """A pending approval request bound to one exact action payload and expiry."""

    approval_id: str
    binding: str
    category: int
    expires_at: datetime
    granted: bool = False
    used: bool = False
    declined: bool = False


_HISTORY_CURSOR = re.compile(r"[0-9]{1,18}")


def _history_cursor(cursor: str | None) -> int | None:
    """The audit sequence number a decisions page resumes before; anything other than digits is an invalid request."""
    if cursor is None:
        return None
    if not _HISTORY_CURSOR.fullmatch(cursor):
        raise CoreError("invalid_request")
    return int(cursor)


@dataclass(frozen=True)
class AuditEntry:
    """One link in the tamper-evident action audit log, with its sequence number and time."""

    seq: int
    at: str
    action: str
    outcome: str
    code: str
    payload_hash: str
    approval_id: str | None
    prev: str
    digest: str


def _canonical(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()


def anchored(history: list[AuditEntry], anchor: tuple[int, str] | None) -> bool:
    """Match the anchor and allow at most one append whose anchor update was interrupted."""
    if anchor is None:
        return True  # no anchor yet: a first run, or an installation from before the anchor existed (anchored from its next entry on)
    seq, digest = anchor
    if seq == 0:
        return digest == GENESIS and len(history) <= 1
    return 0 < seq <= len(history) <= seq + 1 and history[seq - 1].seq == seq and history[seq - 1].digest == digest


def binding_of(name: str, payload: dict[str, Any]) -> str:
    """Return the hex digest that binds an action name and its payload together."""
    return hashlib.sha256(name.encode() + b"\n" + _canonical(payload)).hexdigest()


def _owned_journal(fd: int) -> None:
    node = os.fstat(fd)
    if not stat.S_ISREG(node.st_mode) or node.st_uid != os.getuid() or node.st_nlink != 1:
        raise ValueError("action_journal_not_private")


def _raw_journal(path: Path) -> bytes:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            _owned_journal(handle.fileno())
            return handle.read()
    except FileNotFoundError:
        return b""


class AuditFile:
    """The audit chain on disk: one JSON line per entry, appended and flushed before the outcome is returned, readable only by the owner (mode 0600). `load` returns None for a file whose chain does not verify
    (a missing, reordered, edited or truncated line): the caller must then refuse to run actions rather than continue a history it cannot vouch for."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def append(self, entry: AuditEntry) -> None:
        """Append one entry to the on-disk audit file without following links."""
        fd = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, "a") as handle:
            _owned_journal(handle.fileno())
            handle.write(json.dumps(asdict(entry), sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def load(self) -> list[AuditEntry] | None:
        """Read the audit file and return its entries, or None when the hash chain does not check out."""
        try:
            entries = [AuditEntry(**json.loads(line)) for line in _raw_journal(self._path).decode("utf-8").splitlines() if line.strip()]
        except (ValueError, TypeError, OSError):
            return None
        return entries if _chain_ok(entries) else None


def _digest_of(prev: str, e: AuditEntry) -> str:
    return hashlib.sha256("|".join((prev, str(e.seq), e.at, e.action, e.outcome, e.code, e.payload_hash, e.approval_id or "")).encode()).hexdigest()


def _chain_ok(entries: list[AuditEntry]) -> bool:
    prev = GENESIS
    for position, e in enumerate(entries, start=1):
        if e.seq != position or e.prev != prev or e.digest != _digest_of(prev, e):
            return False
        prev = e.digest
    return True


@dataclass
class _Done:
    spec: ActionSpec
    payload: dict[str, Any]
    result: dict[str, Any]
    undone: bool = False
    undo_unknown: bool = False  # a remote compensation was attempted and its outcome cannot be confirmed: it is never sent again


class _ProtectedJournal:
    """Verify a journal's exact durable prefix against its encrypted external anchor."""

    def __init__(
        self,
        path: Path,
        *,
        read_anchor: Callable[[], tuple[int, str] | None] | None = None,
        save_anchor: Callable[[int, str], None] | None = None,
        prior_actions: bool = False,
    ) -> None:
        if (read_anchor is None) != (save_anchor is None):
            raise ValueError("incomplete action journal anchor")
        self._path, self._read_anchor, self._save_anchor, self._prior_actions = path, read_anchor, save_anchor, prior_actions

    def _trusted_prefix(self, data: bytes) -> bytes:
        prior = self._read_anchor() if self._read_anchor is not None else None
        if prior is None:
            prefix = data[: data.rfind(b"\n") + 1]
            if not prefix and self._prior_actions:
                raise ValueError("idempotency_state_corrupt")
            return prefix
        size, digest = prior
        prefix = data[:size]
        if size < 0 or len(prefix) != size or (prefix and not prefix.endswith(b"\n")) or hashlib.sha256(prefix).hexdigest() != digest:
            raise ValueError("idempotency_state_corrupt")
        # A suffix not committed to the encrypted anchor cannot authorize a
        # replay or upgrade an unknown effect to success.
        return prefix

    def _append_frame(self, row: dict[str, Any]) -> None:
        encoded = (json.dumps(row, sort_keys=True) + "\n").encode("utf-8")
        fd = os.open(self._path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, "r+b") as handle:
            _owned_journal(handle.fileno())
            data = handle.read()
            prefix = self._trusted_prefix(data)
            if len(prefix) != len(data):
                handle.truncate(len(prefix))
            handle.seek(len(prefix))
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
            if self._save_anchor is not None and not prefix:
                parent = os.open(self._path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    os.fsync(parent)
                finally:
                    os.close(parent)
            if self._save_anchor is not None:
                self._save_anchor(len(prefix) + len(encoded), hashlib.sha256(prefix + encoded).hexdigest())

    def _load_prefix(self) -> bytes:
        return self._trusted_prefix(_raw_journal(self._path))

    def _remember_loaded(self, complete: bytes) -> None:
        if self._save_anchor is not None and self._read_anchor is not None and self._read_anchor() is None:
            self._save_anchor(len(complete), hashlib.sha256(complete).hexdigest())


class IdempotencyFile(_ProtectedJournal):
    """The durable intent and outcome journal of executed actions (ATLAS-ACT-019), kept across a restart: one JSON line per (action, idempotency key)
    change with the payload HASH, the outcome status and code, the action id and the time. Never the payload or the result (those can hold personal
    content), so a replay after a restart answers `done` or `outcome_unknown` without running anything again. Owner-only (0600), appended and fsynced
    before the effect (the intent) and before the outcome returns.

    Framed like the approval journal: a torn last line (a write cut short by a crash) is cut off before the next append, so it can never absorb the
    next record, and is ignored on replay. Any other line that is not exactly a journal record makes the journal untrusted (ValueError): the Core then
    serves no actions rather than forget an action it already ran."""

    def append(self, name: str, key: str, digest: str, outcome: Outcome, at: str | None = None) -> None:
        """Store a receipt row for an executed action, with its name, key, digest and outcome."""
        row: dict[str, Any] = {"name": name, "key": key, "digest": digest, "status": outcome.status, "code": outcome.code, "action_id": outcome.action_id}
        if at is not None:
            row["at"] = at
        self._append_frame(row)

    def load(self) -> dict[tuple[str, str], tuple[str, Outcome, str | None]]:
        """Only anchored intent state may authorize replay, including after a crash."""
        seen: dict[tuple[str, str], tuple[str, Outcome, str | None]] = {}
        complete = self._load_prefix()
        try:
            lines = complete.decode("utf-8").splitlines()
        except UnicodeDecodeError:
            raise ValueError("idempotency_state_corrupt") from None
        for line in lines:
            try:
                name, key, digest, outcome, at = _strict_journal_row(json.loads(line))
            except (ValueError, KeyError, TypeError):
                raise ValueError("idempotency_state_corrupt") from None
            identity = (name, key)
            if name == _WORKFLOW_CANCEL:
                plan = seen.get((_WORKFLOW_MARKER, key))
                if plan is None or plan[0] != digest:
                    raise ValueError("idempotency_state_corrupt")
            before = seen.pop(identity, None)
            if before is not None and (before[0] != digest or (before[1].status == "done" and before[1] != outcome)):
                raise ValueError("idempotency_state_corrupt")
            if outcome.status == "forgotten":
                if before is None:  # only an outstanding intent can be cleared
                    raise ValueError("idempotency_state_corrupt")
            else:
                seen[identity] = (digest, outcome, at)
        self._remember_loaded(complete)
        return seen


_MAX_NAME, _MAX_KEY = 64, 256
_WORKFLOW_MARKER = "@workflow"
_WORKFLOW_CANCEL = "@workflow_cancel"
_WORKFLOW_MARKERS = frozenset({_WORKFLOW_MARKER, _WORKFLOW_CANCEL})
_WORKFLOW_KEY_PREFIX = "@workflow:"
RECEIPT_PAGE_SIZE = 100
_RECEIPT_CURSOR = re.compile(r"(0|[1-9][0-9]{0,8}):([a-f0-9]{20})\Z")
_MAX_WORKFLOW_STEPS = 16
_MAX_WORKFLOW_BYTES = 64 * 1024
_MAX_WORKFLOW_KEY = 128
_WORKFLOW_STEP_FIELDS = 2
_JOURNAL_BASE = frozenset({"name", "key", "digest", "status", "code", "action_id"})
_JOURNAL_STATES = frozenset({("done", ""), ("failed", "outcome_unknown"), ("forgotten", ""), ("workflow_binding", "")})


def _strict_journal_row(row: Any) -> tuple[str, str, str, Outcome, str | None]:
    """One journal record, taken only if every field has exactly its own type and form (a row written before `at` existed has no `at`)."""
    if not isinstance(row, dict) or set(row) not in (_JOURNAL_BASE, _JOURNAL_BASE | {"at"}):
        raise ValueError("fields")
    name, key, digest, status, code, action_id = (row[k] for k in ("name", "key", "digest", "status", "code", "action_id"))
    if not all(isinstance(v, str) for v in (name, key, digest, status, code)) or not (0 < len(name) <= _MAX_NAME and 0 < len(key) <= _MAX_KEY):
        raise ValueError("types")
    if not _HEX64.fullmatch(digest) or (status, code) not in _JOURNAL_STATES:
        raise ValueError("state")
    if (name in _WORKFLOW_MARKERS) != (status == "workflow_binding"):
        raise ValueError("workflow_binding")
    names_action = isinstance(action_id, str) and _HEX16.fullmatch(action_id) is not None
    if (status == "done") != names_action or (status != "done" and action_id is not None):
        raise ValueError("action_id")  # a done record names its action; no other record names one
    at = row.get("at")
    if at is not None and (not isinstance(at, str) or datetime.fromisoformat(at).utcoffset() is None):
        raise ValueError("at")
    return name, key, digest, Outcome(status, code, action_id), at


class ApprovalFile(_ProtectedJournal):
    """Pending and granted approvals, kept across a restart (ATLAS-ACT-019): one JSON line per change with the approval id, the binding HASH, the
    category, the expiry and whether it was granted, used or declined. Never the payload. Owner-only (0600), appended and fsynced: `used` is on disk before
    the approved action runs, so a restart can never let one approval run twice. The last line for an id wins; a torn last line is cut off
    before the next append and ignored on replay; any other bad line makes the state untrusted."""

    def append(self, approval: Approval) -> None:
        """Store an approval row, recording whether it was declined."""
        row = {
            "id": approval.approval_id,
            "binding": approval.binding,
            "category": approval.category,
            "expires_at": approval.expires_at.isoformat(),
            "granted": approval.granted,
            "used": approval.used,
        }
        if approval.declined:
            row["declined"] = True
        self._append_frame(row)

    def load(self) -> dict[str, Approval]:
        """Strict replay: every complete line must be a valid record (otherwise ValueError, and the Core serves no actions); only a torn last line,
        one without its newline, is ignored as the interrupted write it is."""
        found: dict[str, Approval] = {}
        complete = self._load_prefix()
        for line in complete.decode("utf-8").splitlines():
            try:
                approval = _strict_approval(json.loads(line))
            except (ValueError, KeyError, TypeError):
                raise ValueError("approval_state_corrupt") from None
            before = found.get(approval.approval_id)
            if before is not None and not _allowed_transition(before, approval):
                raise ValueError("approval_state_corrupt")  # a record that changes what was approved, or un-grants or un-uses it
            found[approval.approval_id] = approval
        self._remember_loaded(complete)
        return found


_HEX16, _HEX64 = re.compile(r"[0-9a-f]{16}"), re.compile(r"[0-9a-f]{64}")


def _check_approval_shape(row: dict[str, Any]) -> None:
    """Field types and forms of one approval record; raises ValueError naming the first kind of fault."""
    approval_id, binding, category, granted, used = (row[k] for k in ("id", "binding", "category", "granted", "used"))
    if not (isinstance(approval_id, str) and _HEX16.fullmatch(approval_id) and isinstance(binding, str) and _HEX64.fullmatch(binding)):
        raise ValueError("identity")
    if type(category) is not int or category not in CATEGORY.values() or type(granted) is not bool or type(used) is not bool:
        raise ValueError("types")


def _strict_approval(row: Any) -> Approval:
    """One journal record, taken only if every field has exactly its own type and form: nothing is coerced (a string "false" is not False)."""
    fields = {"id", "binding", "category", "expires_at", "granted", "used"}
    if not isinstance(row, dict) or set(row) not in (fields, fields | {"declined"}):
        raise ValueError("fields")
    _check_approval_shape(row)
    approval_id, binding, category, expires, granted, used = (row[k] for k in ("id", "binding", "category", "expires_at", "granted", "used"))
    at = datetime.fromisoformat(expires) if isinstance(expires, str) else None
    declined = row.get("declined", False)
    if type(declined) is not bool or at is None or at.utcoffset() is None or (used and (not granted or declined)):
        raise ValueError("expiry_or_state")
    return Approval(approval_id, binding, category, at, granted, used, declined)


def _allowed_transition(before: Approval, after: Approval) -> bool:
    """A later record for the same approval may only move it forward (pending, granted, used) and never change what it binds."""
    same = (before.binding, before.category, before.expires_at) == (after.binding, after.category, after.expires_at)
    if before.declined:
        return same and after.declined and before.granted == after.granted and not after.used
    if after.declined:
        return same and not before.used and before.granted == after.granted
    return same and (after.granted or not before.granted) and (after.used or not before.used)


class ReceiptBook(Protocol):
    """Durable, encrypted action receipts: what an executed action's undo needs (its name, payload and result), so undo works after a restart."""

    def bind_action_approval(self, name: str, key: str, digest: str, approval_id: str, category: int) -> None:
        """Record that an approval ID is bound to an action name, key and payload digest in a category."""
        ...

    def action_approval(self, name: str, key: str, digest: str) -> tuple[str, int] | None:
        """Return the approval ID and category bound to an action name, key and digest, or None."""
        ...

    def put_receipt(self, action_id: str, name: str, payload: dict[str, Any], result: dict[str, Any]) -> None:
        """Save the result of an executed action under its action ID."""
        ...

    def receipt(self, action_id: str) -> tuple[str, dict[str, Any], dict[str, Any], bool] | None:
        """Return the saved name, payload, result and undone flag for an action ID, or None."""
        ...

    def mark_undone(self, action_id: str) -> None:
        """Flag a stored action receipt as undone."""
        ...

    def begin_undo(self, action_id: str) -> bool:
        """Mark an undo as started for an action, returning False if one is already pending."""
        ...

    def clear_undo(self, action_id: str) -> None:
        """Clear the pending-undo marker for an action."""
        ...

    def undo_pending(self, action_id: str) -> bool:
        """Report whether an undo is currently pending for an action."""
        ...


class ActionGateway:
    """Gate that checks, approves, runs and audits every owner-facing action."""

    def __init__(
        self,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        audit_file: AuditFile | None = None,
        history: list[AuditEntry] | None = None,
        idempotency: IdempotencyFile | None = None,
        receipts: ReceiptBook | None = None,
        approvals: ApprovalFile | None = None,
        anchor: Callable[[int, str], None] | None = None,
    ) -> None:
        self._anchor = anchor
        self._clock, self._lock, self._audit_file, self._idem_file, self._receipts = clock, threading.RLock(), audit_file, idempotency, receipts
        self._specs: dict[str, ActionSpec] = {}
        self._dispatch_guard: ContextVar[Callable[[], bool] | None] = ContextVar("atlas_current_action_dispatch", default=None)
        self._registry_sealed = False
        self._read_reversible: Callable[[], bool] = lambda: True
        self._save_reversible: Callable[[bool], None] | None = None
        self._approval_file = approvals
        self._approval_uncertain = False
        self._durability_uncertain = False
        self._workflow_binding_uncertain = False
        self._workflow_control = threading.Lock()
        self._workflow_stop_signals: set[str] = set()
        self._running_workflows: set[str] = set()
        self._receipt_session = secrets.token_hex(16)
        self._approvals: dict[str, Approval] = approvals.load() if approvals is not None else {}
        self._done: dict[str, _Done] = {}
        # (action, key) -> (payload hash, outcome, time), oldest change first: the intents and outcomes of executed actions (ATLAS-ACT-019)
        self._idem: dict[tuple[str, str], tuple[str, Outcome, str | None]] = idempotency.load() if idempotency is not None else {}
        self._revoked: set[str] = set()
        self._withheld: set[str] = set()  # CON-01: connector actions the owner did not permit when connecting
        self.audit: list[AuditEntry] = list(history or [])  # a history loaded from disk continues the same chain
        self.prompts = 0  # approvals asked of the owner; reversible local work never moves it

    def configure_reversible_policy(self, read: Callable[[], bool], save: Callable[[bool], None]) -> None:
        """Attach the stored setting that controls whether reversible actions are allowed."""
        with self._lock:
            if self._registry_sealed:
                raise ValueError("action registry is sealed")
            self._read_reversible, self._save_reversible = read, save

    def reversible_policy(self, allowed: bool | None = None) -> dict[str, bool]:
        """Return the current reversible-action policy, optionally changing it first."""
        with self._lock:
            if allowed is not None:
                if self._save_reversible is None:
                    raise CoreError("not_found")
                try:
                    self._save_reversible(allowed)
                except Exception:  # noqa: BLE001 - persistence failure cannot confirm a new policy
                    raise CoreError("internal_error") from None
            try:
                return {"allow_reversible_writes": self._read_reversible()}
            except Exception as error:
                raise CoreError("internal_error") from error

    def _owner_allows_reversible(self) -> bool:
        try:
            return self._read_reversible() is True
        except Exception:  # noqa: BLE001 - missing/unreadable policy must not authorize a new write
            return False

    # -- registry ---------------------------------------------------------------------------------------------------------------------------
    def register(self, spec: ActionSpec) -> None:
        """Add an action specification to the gateway under its name."""
        with self._lock:
            if self._registry_sealed:
                raise ValueError("action registry is sealed")
            if spec.name.startswith("app.") or spec.name in _WORKFLOW_MARKERS or spec.name in self._specs:
                raise ValueError("reserved or duplicate action")
            self._specs[spec.name] = spec

    def seal_registry(self) -> None:
        """Only trusted startup wiring may add action capabilities; prompts and plugins cannot widen them at runtime."""
        with self._lock:
            self._registry_sealed = True

    @property
    def clock(self) -> Callable[[], datetime]:
        """Return the time source the gateway uses for expiry and timestamps."""
        return self._clock

    def specs(self) -> list[ActionSpec]:
        """Return all registered action specifications sorted by name."""
        return [self._specs[n] for n in sorted(self._specs)]

    def revoke_connector(self, connector: str) -> None:
        """Revoke every stored approval that depends on a connector."""
        with self._lock:
            self._revoked.add(connector)

    def allow_connector(self, connector: str, withheld: frozenset[str] = frozenset()) -> None:
        """The owner connected it again: its actions are accepted again (a connector that was never connected has no credentials, so they fail rather than act).
        `withheld` names the actions the owner did not permit for this link (CON-01): they are refused before any approval is asked for."""
        with self._lock:
            self._withheld = {name for name in self._withheld if name.partition(".")[0] != connector} | withheld
            self._revoked.discard(connector)

    # -- audit ------------------------------------------------------------------------------------------------------------------------------
    def _durable(self, write: Callable[[], _WriteResult]) -> _WriteResult:
        try:
            return write()
        except Exception:
            self._durability_uncertain = True  # another new effect cannot be started on uncertain durable state
            raise

    def _log(self, action: str, outcome: str, code: str, payload_hash: str, approval_id: str | None) -> None:
        prev = self.audit[-1].digest if self.audit else GENESIS
        seq, at = len(self.audit) + 1, self._clock().isoformat()
        entry = AuditEntry(seq, at, action, outcome, code, payload_hash, approval_id, prev, "")
        entry = AuditEntry(seq, at, action, outcome, code, payload_hash, approval_id, prev, _digest_of(prev, entry))
        if (journal := self._audit_file) is not None:
            self._durable(lambda: journal.append(entry))
        self.audit.append(entry)
        if (anchor := self._anchor) is not None:
            self._durable(lambda: anchor(entry.seq, entry.digest))  # outside the audit file: a later deletion or truncation of the file is detected

    def log_public_lookup(self, fingerprint: str, outcome: str) -> None:
        """A narrow read receipt. Neither low-entropy query contents nor a hash of them enter the journal."""
        with self._lock:
            if self._durability_uncertain:
                raise OSError("action_state_unavailable")
            self._log("web.wikipedia_search", outcome, "", fingerprint, None)

    def verify_audit(self) -> bool:
        """Check that the audit log hash chain is intact."""
        return _chain_ok(self.audit)

    # -- approvals: the owner-facing half ---------------------------------------------------------------------------------------------------
    def grant(self, approval_id: str, *, by_owner: bool, owner_active: Callable[[], bool] = lambda: True) -> bool:
        """Called only by the code path that serves an enrolled owner client. `by_owner=False` (any other caller, any content) grants nothing."""
        with self._lock:
            approval = self._approvals.get(approval_id)
            if (
                self._durability_uncertain
                or self._approval_uncertain
                or not by_owner
                or approval is None
                or approval.used
                or approval.declined
                or approval.expires_at <= self._clock()
            ):
                return False
            if not owner_active():
                return False
            return approval.granted or self._keep(replace(approval, granted=True))

    def decline(self, approval_id: str, *, by_owner: bool) -> bool:
        """Invalidate an unconsumed approval before acknowledging it; replays of the same decline are safe."""
        with self._lock:
            approval = self._approvals.get(approval_id)
            if self._durability_uncertain or self._approval_uncertain or not by_owner or approval is None or approval.used:
                return False
            if approval.declined:
                return True
            return self._keep(replace(approval, declined=True))

    def pending_approval(self, approval_id: str) -> Approval | None:
        """An unconsumed exact preview, including one whose grant reply was interrupted."""
        with self._lock:
            approval = self._approvals.get(approval_id)
            if self._approval_uncertain or approval is None or approval.used or approval.declined or approval.expires_at <= self._clock():
                return None
            return approval

    def _keep(self, approval: Approval) -> bool:
        if self._approval_uncertain:
            return False
        try:
            if self._approval_file is not None:
                self._approval_file.append(approval)
        except OSError:
            # The write or its sync may have reached disk. Do not retry from an unverified in-memory state.
            self._approval_uncertain = True
            return False
        self._approvals[approval.approval_id] = approval
        return True

    def _consume(self, approval_id: str | None, binding: str, now: datetime) -> bool:
        approval = self._approvals.get(approval_id or "")
        if approval is None or not approval.granted or approval.used or approval.declined or approval.expires_at <= now or approval.binding != binding:
            return False
        return self._keep(replace(approval, used=True))  # durable before any side effect

    def bind_workflow(self, key: str, plan: bytes) -> str:
        """Reserve an exact ordered plan before any step runs; the journal keeps only a digest."""
        digest = hashlib.sha256(plan).hexdigest()
        with self._lock:
            if self._workflow_binding_uncertain:
                return "workflow_state_unavailable"
            previous = self._idem.get((_WORKFLOW_MARKER, key))
            if previous is not None:
                return "" if previous[0] == digest else "workflow_plan_changed"
            try:
                self._remember(_WORKFLOW_MARKER, key, digest, Outcome("workflow_binding"))
            except OSError:
                self._workflow_binding_uncertain = True  # uncertain fsync: do not run any plan from this process
                return "workflow_state_unavailable"
            return ""

    def reserve_external_charge(self, action: str, supplier: str, quote_id: str) -> bool:
        """Reserve a supplier quote permanently before its first possible external charge."""
        binding = binding_of(action, {"supplier": supplier, "quote_id": quote_id})
        key = hashlib.sha256(("external-charge:" + binding).encode()).hexdigest()
        with self._lock:
            if self._workflow_binding_uncertain or (_WORKFLOW_MARKER, key) in self._idem:
                return False
            try:
                self._remember(_WORKFLOW_MARKER, key, binding, Outcome("workflow_binding"))
            except OSError:
                self._workflow_binding_uncertain = True
                return False
            return True

    def workflow_cancelling(self, key: str) -> bool:
        """Report whether a cancellation has been requested for a workflow key."""
        with self._lock:
            return (_WORKFLOW_CANCEL, key) in self._idem

    def request_workflow_cancel(self, key: str, *, owner_active: Callable[[], bool] = lambda: True) -> bool:
        """Save Stop intent before compensating any effect. A later wake must not continue the plan."""
        with self._lock:
            if self._workflow_binding_uncertain or not owner_active():
                return False
            if self.workflow_cancelling(key):
                return True
            plan = self._idem.get((_WORKFLOW_MARKER, key))
            if plan is None:
                return False
            try:
                self._remember(_WORKFLOW_CANCEL, key, plan[0], Outcome("workflow_binding"))
            except OSError:
                self._workflow_binding_uncertain = True
                return False
            return True

    def workflow_stop_signalled(self, key: str) -> bool:
        """Report whether a stop signal has been raised for a workflow key."""
        with self._workflow_control:
            return key in self._workflow_stop_signals

    def stop_running_workflow(self, key: str, *, owner_active: Callable[[], bool]) -> str:
        # Signal before waiting for a currently active handler's gateway lock.
        """Ask a running workflow to stop and report whether the stop was requested or left unconfirmed."""
        with self._workflow_control:
            if not owner_active():
                return "unconfirmed"
            if key not in self._running_workflows:
                return "not_running"
            self._workflow_stop_signals.add(key)
        return "requested" if self.request_workflow_cancel(key, owner_active=owner_active) else "unconfirmed"

    def workflow_recorded_step(self, name: str, key: str, payload: dict[str, Any]) -> Outcome | None:
        """Look up a matching prior attempt without executing it or asking for approval."""
        digest = hashlib.sha256(_canonical(payload)).hexdigest()
        with self._lock:
            seen = self._idem.get((name, key))
            if seen is None:
                return None
            return seen[1] if seen[0] == digest else Outcome("failed", "outcome_unknown")

    def confirmed_workflow_result(self, outcome: Outcome, name: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        """Read only the encrypted receipt for this exact already-completed step."""
        if outcome.status != "done" or outcome.action_id is None:
            return None
        with self._lock:
            done = self._done.get(outcome.action_id) or self._from_receipt(outcome.action_id)
            if done is None or done.undone or done.undo_unknown or done.spec.name != name or _canonical(done.payload) != _canonical(payload):
                return None
            return dict(done.result)

    def start_workflow(self, key: str) -> bool:
        """Mark a workflow key as started, returning False if it is already running or stopping."""
        with self._workflow_control:
            if key in self._running_workflows:
                return False
            self._running_workflows.add(key)
            return True

    def finish_workflow(self, key: str) -> None:
        """Clear the running state of a workflow key once it has ended."""
        with self._workflow_control:
            self._running_workflows.discard(key)
            self._workflow_stop_signals.discard(key)

    # -- the one door -----------------------------------------------------------------------------------------------------------------------
    def propose(  # noqa: PLR0911 - distinct outcome for each refusal
        self,
        name: str,
        payload: dict[str, Any],
        *,
        origin: str,
        idempotency_key: str,
        approval_id: str | None = None,
        _workflow_step: bool = False,
        precondition: Callable[[], bool] | None = None,
        _preview: bool = False,
        dispatch_condition: Callable[[], bool] | None = None,
    ) -> Outcome:
        """Check an action request against its spec and policy and return done, needs approval, refused or failed."""
        spec = self._specs.get(name)
        digest = hashlib.sha256(_canonical(payload)).hexdigest()
        with self._lock:
            now = self._clock()
            refusal = self._pre_dispatch_refusal(name, spec, origin, idempotency_key, digest, _workflow_step)
            if refusal is not None or spec is None:  # an unknown action always has a refusal
                return refusal or self._refuse(name, "unknown_action", digest)
            seen = self._idem.get((name, idempotency_key))
            if seen is not None:
                return seen[1] if seen[0] == digest else self._refuse(name, "idempotency_conflict", digest)
            if self._durability_uncertain:
                return Outcome("failed", "action_state_unavailable")
            if precondition is not None and not precondition():
                return self._refuse(name, "approval_state_changed", digest)
            if "local_reversible" in spec.effects and not self._owner_allows_reversible():
                return self._refuse(name, "reversible_changes_off", digest)
            category, binding = spec.category, binding_of(name, payload)
            if _workflow_step:
                binding = binding_of(_WORKFLOW_MARKER, {"step": idempotency_key, "action_binding": binding})
            if _preview and category is None:
                return self._refuse(name, "approval_not_required", digest)
            if category is not None and (_preview or not self._consume(approval_id, binding, now)):
                return self._approval_prompt(name, category, binding, now, digest, payload)
            return self._invoke_authorized_action(spec, payload, idempotency_key, digest, approval_id, dispatch_condition)

    def _pre_dispatch_refusal(  # noqa: PLR0911 - one return per refusal
        self,
        name: str,
        spec: ActionSpec | None,
        origin: str,
        idempotency_key: str,
        digest: str,
        workflow_step: bool,
    ) -> Outcome | None:
        """The refusals checked before idempotency: unknown action or origin, content origin, workflow key, revoked or withheld scope."""
        if spec is None:
            return Outcome("refused", "unknown_action")
        if origin not in ORIGINS:
            return self._refuse(name, "unknown_origin", digest)
        if origin == "untrusted_content":
            return self._refuse(name, "untrusted_origin", digest)  # content cannot propose, and cannot approve
        if idempotency_key.startswith(_WORKFLOW_KEY_PREFIX) != workflow_step:
            return self._refuse(name, "invalid", digest)
        if spec.connector in self._revoked:
            return self._refuse(name, "connector_revoked", digest)
        if name in self._withheld:
            return self._refuse(name, "scope_not_permitted", digest)
        return None

    def _approval_prompt(self, name: str, category: int, binding: str, now: datetime, digest: str, payload: dict[str, Any]) -> Outcome:
        """Keep a pending approval for this exact binding and return the needs_approval outcome that asks for it."""
        pending = Approval(secrets.token_hex(8), binding, category, now + APPROVAL_TTL)
        if not self._keep(pending):
            return Outcome("failed", "approval_state_unavailable")
        self.prompts += 1
        self._log(name, "needs_approval", f"category_{category}", digest, pending.approval_id)
        return Outcome(
            "needs_approval",
            f"category_{category}",
            approval_id=pending.approval_id,
            category=category,
            exact_payload=dict(payload),
            approval_expires_at=pending.expires_at.isoformat(),
        )

    def _invoke_authorized_action(
        self,
        spec: ActionSpec,
        payload: dict[str, Any],
        idempotency_key: str,
        digest: str,
        approval_id: str | None,
        dispatch_condition: Callable[[], bool] | None,
    ) -> Outcome:
        name, category = spec.name, spec.category
        external = spec.outside_store or spec.connector is not None or category is not None  # an effect outside Atlas's own transactional stores
        changes = spec.effects != frozenset({"read"})
        if changes:
            self._write_intent(spec, idempotency_key, digest, approval_id)
        if not self._dispatch_allowed(category, approval_id, dispatch_condition):
            # The intent is durable, but nothing was invoked. A consumed approval
            # stays consumed; trying again must use a fresh, current approval.
            if changes:
                self._forget(name, idempotency_key, digest)
            return self._refuse(name, "approval_state_changed", digest)
        guard = self._dispatch_guard.set(lambda: self._dispatch_allowed(category, approval_id, dispatch_condition))
        try:
            result = spec.handler(dict(payload))
        except Exception as error:  # noqa: BLE001  (a handler's failure is a code; its text could carry content)
            return self._handler_failed(name, idempotency_key, digest, approval_id, error, external=external, changes=changes)
        finally:
            self._dispatch_guard.reset(guard)
        action_id = secrets.token_hex(8)
        self._done[action_id] = _Done(spec, dict(payload), dict(result))
        if (receipts := self._receipts) is not None:
            self._durable(lambda: receipts.put_receipt(action_id, name, dict(payload), dict(result)))  # durable before the outcome is returned
        outcome = Outcome("done", action_id=action_id, result=dict(result))
        self._remember(name, idempotency_key, digest, outcome)
        self._log(name, "done", "", digest, approval_id if category is not None else None)
        return outcome

    def current_dispatch_authorized(self) -> bool:
        """Only for the synchronous handler of an approved action, after any extra provider read."""
        guard = self._dispatch_guard.get()
        return guard is not None and guard()

    def _dispatch_allowed(self, category: int | None, approval_id: str | None, precondition: Callable[[], bool] | None) -> bool:
        if precondition is not None and not precondition():
            return False
        if category is None:
            return True
        approved = self._approvals.get(approval_id or "")
        return approved is not None and approved.used and not approved.declined and self._clock() < approved.expires_at

    def _write_intent(self, spec: ActionSpec, key: str, digest: str, approval_id: str | None) -> None:
        category = spec.category
        if category is not None and approval_id is not None and (receipts := self._receipts) is not None:
            self._durable(lambda: receipts.bind_action_approval(spec.name, key, digest, approval_id, category))
        # Store the intent before the effect so a restart will not repeat an unconfirmed attempt.
        self._remember(spec.name, key, digest, Outcome("failed", "outcome_unknown"))

    def _handler_failed(self, name: str, key: str, digest: str, approval_id: str | None, error: Exception, *, external: bool, changes: bool) -> Outcome:
        if isinstance(error, ActionNotPerformed):
            if changes:
                self._forget(name, key, digest)
            code = "quote_already_attempted" if error.args == ("quote_already_attempted",) else "handler_failed"
            self._log(name, "failed", code, digest, approval_id)
            return Outcome("failed", code)  # proven this attempt made no external call
        if external:
            return self._ambiguous(name, key, digest, approval_id)
        if changes:
            self._forget(name, key, digest)  # a local store refuses or rolls back as one transaction: nothing was changed
        return self._local_failure(name, error, digest, approval_id)

    def _local_failure(self, name: str, error: Exception, digest: str, approval_id: str | None) -> Outcome:
        """An Atlas-only action whose handler raised. A local store's refusal (LOCAL_REFUSALS, raised before anything was written) is reported
        with its code, so the owner is told why; anything else is a bare `handler_failed` (an error's text could carry content)."""
        refusal = getattr(error, "code", None)
        if refusal in LOCAL_REFUSALS:
            self._log(name, "refused", str(refusal), digest, approval_id)
            return Outcome("refused", str(refusal))
        self._log(name, "failed", "handler_failed", digest, approval_id)
        return Outcome("failed", "handler_failed")

    def _remember(self, name: str, key: str, digest: str, outcome: Outcome) -> None:
        now = self._clock()
        at = now.isoformat() if now.utcoffset() is not None else None  # a moment is kept only with its offset, never guessed
        if (journal := self._idem_file) is not None:
            self._durable(lambda: journal.append(name, key, digest, outcome, at))  # on disk first: memory never holds a state a restart would lose
        self._idem.pop((name, key), None)
        self._idem[(name, key)] = (digest, outcome, at)

    def _forget(self, name: str, key: str, digest: str) -> None:
        if (journal := self._idem_file) is not None:
            self._durable(lambda: journal.append(name, key, digest, Outcome("forgotten")))
        self._idem.pop((name, key), None)

    def _ambiguous(self, name: str, key: str, digest: str, approval_id: str | None) -> Outcome:
        """An external action failed without proof that it did nothing. It is recorded under its key, so a retry returns this answer instead of running the handler again; the owner reconciles with the provider."""
        outcome = Outcome("failed", "outcome_unknown")
        self._remember(name, key, digest, outcome)
        self._log(name, "failed", "outcome_unknown", digest, approval_id)
        return outcome

    def _refuse(self, name: str, code: str, digest: str) -> Outcome:
        self._log(name, "refused", code, digest, None)
        return Outcome("refused", code)

    def _from_receipt(self, action_id: str) -> _Done | None:
        """An action executed before a restart: rebuilt from its durable receipt, with the handler of the same name registered in this run."""
        found = self._receipts.receipt(action_id) if self._receipts is not None else None
        if found is None or found[0] not in self._specs:
            return None
        name, payload, result, undone = found
        done = _Done(self._specs[name], payload, result, undone, undo_unknown=self._receipts is not None and self._receipts.undo_pending(action_id))
        self._done[action_id] = done
        return done

    def workflow_step_state(self, action_id: str) -> str:
        """Check that the receipt still represents a completed effect before relying on an idempotent reply."""
        with self._lock:
            done = self._done.get(action_id) or self._from_receipt(action_id)
            if done is None or done.undo_unknown:
                return "outcome_unknown"
            return "already_undone" if done.undone else "done"

    def undo(self, action_id: str, *, owner_active: Callable[[], bool] = lambda: True) -> Outcome:
        """Reverse a completed reversible action by its action ID, if policy and owner state allow it."""
        with self._lock:
            if self._durability_uncertain:
                return Outcome("failed", "action_state_unavailable")
            if not owner_active():
                return Outcome("refused", "approval_state_changed")
            done = self._done.get(action_id) or self._from_receipt(action_id)
            refused = self._undo_refusal(done)
            if refused is not None:
                return Outcome("refused", refused)
            if not (done is not None):
                raise RuntimeError("invariant violated")
            digest = hashlib.sha256(_canonical(done.payload)).hexdigest()
            can_undo = done.spec.undo_available
            if done.spec.connector in self._revoked or (can_undo is not None and not can_undo(done.result)):
                return self._refuse(done.spec.name, "undo_conflict", digest)
            if not owner_active():
                return self._refuse(done.spec.name, "approval_state_changed", digest)
            return self._perform_undo(done, action_id, digest, owner_active)

    def _perform_undo(self, done: _Done, action_id: str, digest: str, owner_active: Callable[[], bool]) -> Outcome:
        atomic = done.spec.atomic_undo is not None and self._receipts is not None
        remote = (done.spec.outside_store or done.spec.connector is not None) and not atomic  # a compensation outside Atlas's transactional stores
        receipts = self._receipts
        if remote and receipts is not None and not self._durable(partial(receipts.begin_undo, action_id)):
            return Outcome("refused", "undo_outcome_unknown")  # the durable receipt is no longer eligible
        if not owner_active():
            if remote and receipts is not None:
                self._durable(partial(receipts.clear_undo, action_id))  # the intent was recorded but nothing was sent: the undo may be retried
            return self._refuse(done.spec.name, "approval_state_changed", digest)
        guard = self._dispatch_guard.set(owner_active)
        try:
            failed = self._compensate(done, action_id, atomic=atomic, remote=remote)
        finally:
            self._dispatch_guard.reset(guard)
        if failed is not None:
            self._log(done.spec.name, "failed", "undo_failed", digest, None)
            return Outcome("failed", failed)
        done.undone = True
        if not atomic and (undo_receipts := self._receipts) is not None:
            self._durable(lambda: undo_receipts.mark_undone(action_id))
        self._log(done.spec.name, "done", "undone", digest, None)
        return Outcome("done", "undone", action_id=action_id)

    # -- receipts: what the owner can see and take back (UC-015, UC-L13) ---------------------------------------------------------------------
    def receipts(self, limit: int = 200) -> list[dict[str, Any]]:
        """The executed actions, newest change first: each one's action id (none when its outcome is unknown), name, idempotency key, outcome,
        time and whether it can be undone now. Rebuilt from the durable journal and receipts after a restart; never the payload or the result.
        An intent whose outcome is unknown (the process stopped between the effect and its outcome) is listed as `outcome_unknown`, never as done."""
        with self._lock:
            rows = [item for item in reversed(self._idem.items()) if item[0][0] not in _WORKFLOW_MARKERS][: max(0, limit)]
            return [self._receipt_row(name, key, digest, outcome, at) for (name, key), (digest, outcome, at) in rows]

    def receipt_page(self, cursor: str | None = None, action_id: str | None = None) -> dict[str, Any]:
        """Every receipt can be reviewed without loading a whole unbounded journal into the client."""
        with self._lock:
            rows = [
                (name, key, digest, outcome, at)
                for (name, key), (digest, outcome, at) in reversed(self._idem.items())
                if name not in _WORKFLOW_MARKERS and (action_id is None or outcome.action_id == action_id)
            ]
            size = RECEIPT_PAGE_SIZE
            identity = {
                "session": self._receipt_session,
                "audit": len(self.audit),
                "entries": len(self._idem),
                "revoked": sorted(self._revoked),
                "uncertain": self._durability_uncertain,
            }
            snapshot = hashlib.sha256(_canonical(identity)).hexdigest()[:20]
            offset = 0
            if cursor is not None:
                match = _RECEIPT_CURSOR.fullmatch(cursor)
                if match is None or action_id is not None:
                    raise CoreError("invalid_request")
                offset = int(match[1])
                if match[2] != snapshot or offset >= len(rows) or offset % size:
                    raise CoreError("conflict")
            window = rows[offset : offset + size]
            return {
                "receipts": [self._receipt_row(*row) for row in window],
                "total": len(rows),
                "offset": offset,
                "next": f"{offset + size}:{snapshot}" if offset + size < len(rows) else None,
                "previous": f"{offset - size}:{snapshot}" if offset else None,
            }

    def approval_history(self, query: str, *, limit: int = 50, cursor: str | None = None) -> dict[str, Any]:
        """Search roles and states from durable decision metadata, not request payloads, newest first. `cursor` is the `next_cursor` of the page before:
        the audit sequence number of its last decision. The audit chain is append-only, so a cursor stays valid."""
        needles = query.casefold().replace(".", " ").replace("_", " ").split()
        before = _history_cursor(cursor)
        rows: list[tuple[int, dict[str, Any]]] = []
        with self._lock:
            now = self._clock()
            for item in reversed(self.audit):
                if before is not None and item.seq >= before:
                    continue
                if item.outcome != "needs_approval" or item.approval_id is None:
                    continue
                approval = self._approvals.get(item.approval_id)
                if approval is None:
                    continue
                state = self._approval_status(approval, now)
                label = f"{item.action} {item.approval_id} {state}".casefold().replace(".", " ").replace("_", " ")
                if not all(word in label for word in needles):
                    continue
                rows.append(
                    (item.seq, {"approval_id": item.approval_id, "action": item.action, "category": approval.category, "requested_at": item.at, "state": state})
                )
                if len(rows) > limit:
                    break
        shown = rows[:limit]
        page: dict[str, Any] = {"items": [row for _, row in shown], "truncated": len(rows) > limit}
        if page["truncated"]:
            page["next_cursor"] = str(shown[-1][0])
        return page

    @staticmethod
    def _approval_status(approval: Approval, now: datetime) -> str:
        if approval.used:
            return "used"
        if approval.declined:
            return "withdrawn"
        if approval.expires_at <= now:
            return "expired"
        return "approved_not_used" if approval.granted else "awaiting_review"

    def _receipt_row(self, name: str, key: str, digest: str, outcome: Outcome, at: str | None) -> dict[str, Any]:
        row: dict[str, Any] = {
            "action_id": outcome.action_id,
            "action": name,
            "idempotency_key": key,
            "status": "done" if outcome.status == "done" else "outcome_unknown",
            "at": at,
            "undo": self._undo_state(name, outcome),
        }
        link = self._receipts.action_approval(name, key, digest) if self._receipts is not None else None
        if link is not None:
            approval = self._approvals.get(link[0])
            if approval is not None and approval.used and approval.granted and not approval.declined and approval.category == link[1]:
                row["approval"] = {"reference": link[0], "category": link[1]}
        return row

    def _undo_state(self, name: str, outcome: Outcome) -> str:
        if outcome.status != "done" or outcome.action_id is None:
            return "unavailable"  # nothing is known to have happened, so there is nothing to take back
        spec = self._specs.get(name)
        if spec is not None and spec.undo is None:
            return "not_reversible"
        done = self._done.get(outcome.action_id) or self._from_receipt(outcome.action_id)
        if done is None:
            return "unavailable"  # no durable receipt, or its action is not registered in this run
        if done.undone:
            return "undone"
        if done.undo_unknown:
            return "undo_outcome_unknown"
        can_undo = done.spec.undo_available
        allowed = done.spec.connector not in self._revoked and (can_undo is None or can_undo(done.result))
        return "available" if allowed else "unavailable"

    @staticmethod
    def _undo_refusal(done: _Done | None) -> str | None:
        if done is None:
            return "unknown_action_id"
        if done.undone:
            return "already_undone"
        if done.spec.undo is None:
            return "not_reversible"
        if done.undo_unknown:
            return "undo_outcome_unknown"  # sending the compensation again could apply it twice
        return None

    def _compensate(self, done: _Done, action_id: str, *, atomic: bool, remote: bool) -> str | None:
        """Run the undo; None when it is done, else the failure code. A remote compensation that fails without proving it did nothing has an
        unknown outcome: its recorded intent stays, and it is never sent again (UC-L14)."""
        try:
            if atomic:
                if not (done.spec.atomic_undo is not None):
                    raise RuntimeError("invariant violated")
                done.spec.atomic_undo(done.payload, done.result, action_id)  # the effect and the receipt's mark commit together
            else:
                if not (done.spec.undo is not None):
                    raise RuntimeError("invariant violated")
                done.spec.undo(done.payload, done.result)
        except ActionNotPerformed:
            if remote and self._receipts is not None:
                self._receipts.clear_undo(action_id)  # provably nothing was sent: the undo may be retried
            return "undo_failed"
        except Exception:  # noqa: BLE001
            if remote:
                done.undo_unknown = True  # the provider may have applied it
                return "undo_outcome_unknown"
            return "undo_failed"
        return None


@dataclass(frozen=True)
class WorkflowApproval:
    """Approval that a workflow step is waiting on, with the step index and the gateway outcome."""

    step_index: int
    outcome: Outcome  # contains the gateway's exact payload, expiry, category and prompt ID


@dataclass
class WorkflowReport:
    """Final summary of a workflow run: its status and the steps completed so far."""

    status: str  # completed | cancelled | failed_rolled_back | failed_partial
    completed: list[str] = field(default_factory=list)
    compensated: list[str] = field(default_factory=list)
    stuck: list[str] = field(default_factory=list)  # steps whose effect could not be taken back
    detail: str = ""
    uncertain: list[str] = field(default_factory=list)  # effects the provider has neither confirmed nor ruled out
    approval: WorkflowApproval | None = None  # handed back to the caller, never approved by the runner


def _freeze_workflow(gateway: ActionGateway, key: str, steps: list[tuple[str, dict[str, Any]]]) -> tuple[str, str, list[list[Any]]]:
    if not isinstance(key, str) or not 1 <= len(key) <= _MAX_WORKFLOW_KEY or not 1 <= len(steps) <= _MAX_WORKFLOW_STEPS:
        return "invalid_workflow", "", []
    try:
        frozen = json.dumps(steps, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    except (ValueError, TypeError, RecursionError):
        return "invalid_workflow", "", []
    if len(frozen) > _MAX_WORKFLOW_BYTES:  # protect the local journal and action intake
        return "invalid_workflow", "", []
    exact = json.loads(frozen)
    if any(not isinstance(s, list) or len(s) != _WORKFLOW_STEP_FIELDS or not isinstance(s[0], str) or not isinstance(s[1], dict) for s in exact):
        return "invalid_workflow", "", []
    key_hash = hashlib.sha256(key.encode()).hexdigest()
    return gateway.bind_workflow(key_hash, frozen), key_hash, exact


def preview_workflow_approval(
    gateway: ActionGateway,
    steps: list[tuple[str, dict[str, Any]]],
    *,
    key: str,
    precondition: Callable[[], bool],
) -> Outcome:
    """Bind the plan and prepare only its first, consequential step. Never execute it."""
    refusal, key_hash, exact = _freeze_workflow(gateway, key, steps)
    if refusal:
        return Outcome("refused", refusal)
    name, payload = exact[0]
    return gateway.propose(
        name,
        payload,
        origin="owner_request",
        idempotency_key=f"{_WORKFLOW_KEY_PREFIX}{key_hash}:0",
        _workflow_step=True,
        precondition=precondition,
        _preview=True,
    )


def workflow_first_outcome(gateway: ActionGateway, key: str, name: str, payload: dict[str, Any]) -> Outcome | None:
    """Return the recorded outcome of a workflow first step, or None if it has not run."""
    key_hash = hashlib.sha256(key.encode()).hexdigest()
    return gateway.workflow_recorded_step(name, f"{_WORKFLOW_KEY_PREFIX}{key_hash}:0", payload)


def workflow_approval_matches(gateway: ActionGateway, key: str, name: str, payload: dict[str, Any], approval_id: str) -> bool:
    """Check that a pending workflow approval still matches the exact name, key, payload and approval ID."""
    pending = gateway.pending_approval(approval_id)
    if pending is None:
        return False
    key_hash = hashlib.sha256(key.encode()).hexdigest()
    expected = binding_of(_WORKFLOW_MARKER, {"step": f"{_WORKFLOW_KEY_PREFIX}{key_hash}:0", "action_binding": binding_of(name, payload)})
    return pending.binding == expected


def run_workflow(
    gateway: ActionGateway,
    steps: list[tuple[str, dict[str, Any]]],
    *,
    key: str,
    cancelled: Callable[[], bool] = lambda: False,
    approvals: dict[int, str] | None = None,
    first_precondition: Callable[[], bool] | None = None,
    owner_active: Callable[[], bool] = lambda: True,
) -> WorkflowReport:
    """Run steps in order, each through the gateway as the owner's own request. A step that needs approval stops the workflow (`needs_approval`, nothing after it runs); a failure or a cancel takes back the
    completed effectful steps in reverse order. Unconfirmed effects are not undone blindly or reported as rolled back. Read-only steps have no effect to undo."""
    if not owner_active():
        return WorkflowReport("refused", detail="workflow_owner_unavailable")
    refusal, key_hash, exact = _freeze_workflow(gateway, key, steps)
    if refusal:
        return WorkflowReport("refused", detail=refusal)
    if not gateway.start_workflow(key_hash):
        return WorkflowReport("refused", detail="workflow_running")
    try:
        return _run_bound_workflow(gateway, exact, key_hash, cancelled, approvals or {}, first_precondition, owner_active)
    finally:
        gateway.finish_workflow(key_hash)


def _has_undone_workflow_step(gateway: ActionGateway, exact: list[list[Any]], key_hash: str, read_only: set[str]) -> bool:
    """A normal replay must not compensate unrelated completed records after an individual undo."""
    for index, (name, payload) in enumerate(exact):
        if name in read_only:
            continue
        recorded = gateway.workflow_recorded_step(name, f"{_WORKFLOW_KEY_PREFIX}{key_hash}:{index}", payload)
        if recorded is not None and recorded.status == "done" and gateway.workflow_step_state(recorded.action_id or "") == "already_undone":
            return True
    return False


def _live_owner_step(owner_active: Callable[[], bool], check: Callable[[], bool] | None) -> Callable[[], bool]:
    def allowed() -> bool:
        return owner_active() and (check is None or check())

    return allowed


def _dispatch_checked_step(
    gateway: ActionGateway,
    name: str,
    payload: dict[str, Any],
    step_key: str,
    approval_id: str | None,
    check: Callable[[], bool] | None,
    active: Callable[[], bool],
) -> Outcome:
    return gateway.propose(
        name,
        payload,
        origin="owner_request",
        idempotency_key=step_key,
        approval_id=approval_id,
        _workflow_step=True,
        precondition=check,
        dispatch_condition=_live_owner_step(active, check),
    )


def _fail_workflow_step(report: WorkflowReport, index: int, name: str, outcome: Any, read_only: set[str]) -> None:
    """Record a step that did not finish: either it needs the owner's approval, or the workflow rolls back."""
    report.status, report.detail = ("needs_approval" if outcome.status == "needs_approval" else "failed_rolled_back"), outcome.code
    report.approval = WorkflowApproval(index, outcome) if outcome.status == "needs_approval" else None
    report.uncertain.extend([name] if outcome.code == "outcome_unknown" and name not in read_only else [])


def _step_state_problem(gateway: ActionGateway, report: WorkflowReport, name: str, action_id: str) -> str | None:
    """None when the step's effect is recorded as done. Otherwise `already_undone`, or the report is marked for rollback."""
    state = gateway.workflow_step_state(action_id)
    if state == "already_undone":
        return "already_undone"
    if state != "done":
        report.status, report.detail = "failed_rolled_back", state
        if state == "outcome_unknown":
            report.uncertain.append(name)
        return "rolled_back"
    return None


def _run_bound_workflow(  # noqa: PLR0911 - each return reports a distinct authority, stop or replay outcome
    gateway: ActionGateway,
    exact: list[list[Any]],
    key_hash: str,
    cancelled: Callable[[], bool],
    approvals: dict[int, str],
    first_precondition: Callable[[], bool] | None,
    owner_active: Callable[[], bool],
) -> WorkflowReport:
    report = WorkflowReport("completed")
    done: list[tuple[str, str]] = []
    read_only = {spec.name for spec in gateway.specs() if spec.effects == frozenset({"read"})}

    def stopped() -> bool:
        return gateway.workflow_stop_signalled(key_hash) or gateway.workflow_cancelling(key_hash) or cancelled()

    for index, (name, payload) in enumerate(exact):
        if not owner_active():
            return WorkflowReport("refused", completed=report.completed, detail="workflow_owner_unavailable")
        if stopped():
            return _cancel_bound_workflow(gateway, exact, key_hash, read_only, owner_active)
        if index == 0 and _has_undone_workflow_step(gateway, exact, key_hash, read_only):
            return WorkflowReport("refused", detail="workflow_step_undone")
        step_check = first_precondition if index == 0 else None
        outcome = _dispatch_checked_step(
            gateway,
            name,
            payload,
            f"{_WORKFLOW_KEY_PREFIX}{key_hash}:{index}",
            approvals.get(index),
            step_check,
            lambda: owner_active() and not stopped(),
        )
        if not owner_active():
            # Do not compensate under a lost owner either: that can itself be another action.
            completed = [*report.completed, name] if outcome.status == "done" else report.completed
            return WorkflowReport("refused", completed=completed, detail="workflow_owner_unavailable")
        if stopped():
            return _cancel_bound_workflow(gateway, exact, key_hash, read_only, owner_active)
        if outcome.status != "done":
            _fail_workflow_step(report, index, name, outcome, read_only)
            break
        settled = _settle_workflow_step(gateway, report, done, name, outcome, read_only)
        if settled == "undone":
            return WorkflowReport("failed_partial", completed=report.completed, detail="workflow_step_undone")
        if settled == "stop":
            break
        report.completed.append(name)
    if report.status == "failed_rolled_back":
        _compensate_workflow(gateway, report, done, owner_active)
    return report


def _settle_workflow_step(
    gateway: ActionGateway,
    report: WorkflowReport,
    done: list[tuple[str, str]],
    name: str,
    outcome: Outcome,
    read_only: set[str],
) -> str:
    """Record a finished step that changed state: 'undone', 'stop' when its state is not sound, or 'ok'."""
    if name in read_only:
        return "ok"
    action_id = outcome.action_id or ""
    problem = _step_state_problem(gateway, report, name, action_id)
    if problem == "already_undone":
        return "undone"
    if problem is not None:
        return "stop"
    done.append((name, action_id))
    return "ok"


def _cancel_bound_workflow(
    gateway: ActionGateway,
    exact: list[list[Any]],
    key_hash: str,
    read_only: set[str],
    owner_active: Callable[[], bool],
) -> WorkflowReport:
    report = WorkflowReport("cancelled")
    to_undo = []
    fully_done = True
    for index, (name, payload) in enumerate(exact):
        outcome = gateway.workflow_recorded_step(name, f"{_WORKFLOW_KEY_PREFIX}{key_hash}:{index}", payload)
        if outcome is None:
            fully_done = False
            continue
        if outcome.status != "done":
            fully_done = False
            if name not in read_only:
                report.uncertain.append(name)
            continue
        report.completed.append(name)
        if name not in read_only:
            action_id = outcome.action_id or ""
            state = gateway.workflow_step_state(action_id)
            fully_done &= state == "done"
            to_undo.append((name, action_id))
    if fully_done:  # a Stop racing with the last completed effect is not an implicit Undo
        return WorkflowReport("completed", completed=report.completed)
    if not gateway.request_workflow_cancel(key_hash, owner_active=owner_active):
        return WorkflowReport("failed_partial", completed=report.completed, detail="workflow_state_unavailable")
    _compensate_workflow(gateway, report, to_undo, owner_active)
    return report


def _compensate_workflow(
    gateway: ActionGateway,
    report: WorkflowReport,
    done: list[tuple[str, str]],
    owner_active: Callable[[], bool],
) -> None:
    for name, action_id in reversed(done):
        outcome = gateway.undo(action_id, owner_active=owner_active)
        if outcome.status == "done" or outcome.code == "already_undone":
            report.compensated.append(name)
        else:
            report.stuck.append(name)
    if report.stuck or report.uncertain:
        report.status = "failed_partial"
