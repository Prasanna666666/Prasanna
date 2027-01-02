"""One real-source adapter for UC-058: reviewed invoice due-date commitments.

Takes only exact changed-document refs delivered by the existing opted-in
SourceWatchers.prepare_review callback. No new folder scan, Finance access,
payment assumption or external action. A maintenance caller may call tick only
at its normal no-foreground-work opportunity. Metadata and receipt references
are persisted in one durable state file; no title/text/amount/due date is saved.
The owner-plan controller must supply the already-reviewed Plan and current
watch preparation token; this component never creates or enables either.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from .briefing_inputs import MAX_SCANNED, extract
from .evidence import StoredSource
from .material_monitor import Candidate, Evidence, MonitorError, Outcome, Plan, Signal, Snapshot, State, eligible, evaluate
from .rules import load_rules
from .state_file import save_json_state

SOURCE = load_rules().document_index_source
TOPIC = "invoice_due"
MAX_TRACKED = 32
_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z")
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_DUE_LINE = re.compile(r"^[ \t]*(?:due date|payment due|due)[ \t]*:[ \t]*([0-9]{4}-[0-9]{2}-[0-9]{2})[ \t\r]*$", re.I | re.M)


@dataclass(frozen=True)
class Receipt:
    """A record of one invoice seen by the monitor: its marker and source."""

    marker: str
    source_id: str
    raw_sha: str
    text_sha: str


@dataclass(frozen=True)
class Ledger:
    """Ledger of the invoice monitor: its state and the references it holds."""

    state: State
    refs: dict[str, str]
    incomplete: bool = False
    receipts: tuple[Receipt, ...] = ()


def _valid_ref(source_id: str, version: str) -> bool:
    return isinstance(source_id, str) and isinstance(version, str) and _ID.fullmatch(source_id) is not None and _SHA.fullmatch(version) is not None


def _receipt(row: Any) -> Receipt:
    if not isinstance(row, dict) or set(row) != {"marker", "source_id", "raw_sha", "text_sha"}:
        raise MonitorError("invalid_monitor_history")
    if not _valid_ref(row["source_id"], row["raw_sha"]) or not _valid_ref(row["marker"], row["text_sha"]) or not _SHA.fullmatch(row["marker"]):
        raise MonitorError("invalid_monitor_history")
    return Receipt(row["marker"], row["source_id"], row["raw_sha"], row["text_sha"])


def _candidate(source: StoredSource, raw_id: str) -> Candidate | None:
    if source.source_type != SOURCE or source.source_id != raw_id or source.dated is None or len(source.text) > MAX_SCANNED:
        return None
    item = extract(source.text)
    if item is None:
        return None
    try:
        version_day = datetime.fromisoformat(source.dated)
        if version_day.utcoffset() is None:
            return None
    except ValueError:
        return None
    locators = [m for m in _DUE_LINE.finditer(source.text) if m.group(1) == item.due.isoformat()]
    if len(locators) != 1:
        return None
    line = source.text.count("\n", 0, locators[0].start()) + 1
    ref = Evidence(SOURCE, raw_id, source.version_sha256, f"Labelled invoice due date, line {line}; source date is indexed version date", version_day.date())
    title = f"Invoice due {item.due.isoformat()}: {item.payee[:80]}"
    return Candidate(raw_id, TOPIC, title, "commitment", ref, True, deadline=item.due)


class InvoiceMonitor:
    """A read-only ordinary subset. The plan's only rule is one owner-reviewed due-date horizon."""

    def __init__(  # noqa: PLR0913 - explicit independent guarded source and clock ports
        self,
        path: Path,
        plan: Plan,
        watch_rule: str,
        current: Callable[[str, str, str], bool],
        owner_active: Callable[[], bool],
        fingerprints: Callable[[], Mapping[str, tuple[str, str | None]] | None],
        read: Callable[[str], StoredSource | None],
        *,
        clock: Callable[[], datetime],
    ) -> None:
        if len(plan.scopes) != 1 or plan.scopes[0].source != SOURCE or len(plan.rules) != 1:
            raise MonitorError("invoice_scope_only")
        if plan.rules[0].kind != "commitment" or plan.rules[0].topic != TOPIC or plan.stop_when_resolved or not _ID.fullmatch(watch_rule):
            raise MonitorError("invoice_rule_only")
        self.path, self.plan, self.rule = path, plan, watch_rule
        self.current, self.owner_active = current, owner_active
        self.fingerprints, self.read, self.clock = fingerprints, read, clock
        self._lock = threading.RLock()
        # A new grant or watcher preparation revision cannot restore the old ledger.
        self._binding = hashlib.sha256(f"{plan.identity}:{plan.scopes[0].binding}:{watch_rule}".encode()).hexdigest()

    def _allowed(self) -> dict[str, str]:
        scope = self.plan.scopes[0]
        if self.owner_active() and self.current(scope.source, scope.binding, self.rule):
            return {scope.source: scope.binding}
        return {}

    def _load(self) -> Ledger:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return Ledger(State(self.plan.identity), {})
        except (OSError, ValueError, RecursionError) as exc:
            raise MonitorError("monitor_history_unavailable") from exc
        if not isinstance(raw, dict) or raw.get("binding") != self._binding:
            raise MonitorError("monitor_history_unavailable")
        raw_state = raw.get("state")
        if not isinstance(raw_state, dict):
            raise MonitorError("monitor_history_unavailable")
        state = State.restore(raw_state)
        refs, incomplete, receipts = (raw.get(key) for key in ("refs", "incomplete", "receipts"))
        if (
            state.plan_id != self.plan.identity
            or not isinstance(refs, dict)
            or len(refs) > MAX_TRACKED
            or not all(_valid_ref(k, v) for k, v in refs.items())
            or type(incomplete) is not bool
            or not isinstance(receipts, list)
            or len(receipts) > self.plan.max_interruptions
        ):
            raise MonitorError("monitor_history_unavailable")
        return Ledger(state, refs, incomplete, tuple(_receipt(row) for row in receipts))

    def _save(self, ledger: Ledger) -> None:
        save_json_state(
            self.path,
            {
                "binding": self._binding,
                "state": ledger.state.serialise(),
                "refs": ledger.refs,
                "incomplete": ledger.incomplete,
                "receipts": [vars(receipt) for receipt in ledger.receipts],
            },
            durable=True,
        )

    def note(self, grant: str, rule: str, refs: Mapping[str, str], *, left_out: bool = False) -> bool:
        """Called only by the existing authorized prepare_review notification, no source read."""
        scope = self.plan.scopes[0]
        if self.plan.state != "active" or grant != scope.binding or rule != self.rule or not self._allowed():
            return False
        if len(refs) > MAX_TRACKED or not all(_valid_ref(ident, sha) for ident, sha in refs.items()):
            raise MonitorError("invalid_watched_refs")
        with self._lock:
            try:
                ledger = self._load()
            except MonitorError:
                return False
            if self.plan.stop_after is not None and self.clock() >= self.plan.stop_after:
                return False
            joined = ledger.refs | dict(refs)
            bounded = dict(list(joined.items())[-MAX_TRACKED:])
            self._save(replace(ledger, refs=bounded, incomplete=ledger.incomplete or left_out or len(joined) > MAX_TRACKED))
        return bool(self._allowed())

    def _read_exact(self, refs: Mapping[str, str], yield_to: Callable[[], bool] = lambda: False) -> tuple[list[Candidate], bool]:
        """One metadata check before and after bounded exact reads; never scan a folder."""
        if yield_to():
            raise MonitorError("foreground")
        if not self._allowed():
            return [], False
        fingerprints = self.fingerprints()
        if fingerprints is None:
            return [], False
        found = []
        complete = True
        for ident, raw_sha in refs.items():
            if yield_to():
                raise MonitorError("foreground")
            if not self._allowed():
                return [], False
            if fingerprints.get(ident, (None, None))[0] != raw_sha:
                complete = False
                continue
            source = self.read(ident)
            if source is None or len(source.text) > MAX_SCANNED:
                complete = False
                continue
            item = _candidate(source, ident)
            if item is not None:
                found.append(item)
        if yield_to():
            raise MonitorError("foreground")
        if not self._allowed():
            return [], False
        checked = self.fingerprints()
        if checked is None or any(checked.get(ident) != fingerprints.get(ident) for ident in refs):
            return [], False
        return found, complete

    def _snapshot_ledger(self) -> Ledger | None:
        # Never call SourceWatchers while holding this lock: its prepare callback
        # can enter note while holding its own lock. Metadata locks are brief.
        with self._lock:
            try:
                return self._load()
            except MonitorError:
                return None

    def _proposal(self, ledger: Ledger, now: datetime, allowed: Mapping[str, str], trigger: str, yield_to: Callable[[], bool]) -> Outcome:
        try:
            found, complete = self._read_exact(ledger.refs, yield_to)
        except OSError:
            found, complete = [], False
        except MonitorError as error:
            if str(error) != "foreground":
                raise
            return Outcome("foreground", ledger.state)
        current = self._allowed()
        if current != allowed:
            return Outcome("scope_changed", ledger.state)
        snapshot = Snapshot(self.plan.scopes[0], now, complete and not ledger.incomplete and bool(ledger.refs), tuple(found))
        return evaluate(self.plan, ledger.state, current, now, (snapshot,), online=True, trigger=trigger)

    def _commit(self, ledger: Ledger, result: Outcome) -> bool:
        if not self._allowed():
            return False
        receipts = tuple(
            Receipt(signal.marker, signal.evidence[0].source_id, ledger.refs[signal.evidence[0].source_id], signal.evidence[0].version_sha256)
            for signal in result.signals
        )
        with self._lock:
            if self._load() != ledger:
                return False  # changed refs arrived while a bounded read was running; retry on next maintenance wake
            self._save(replace(ledger, state=result.state, receipts=receipts or ledger.receipts))
        return bool(self._allowed())

    def tick(self, *, online: bool, foreground_waiting: bool | Callable[[], bool] = False, trigger: str = "scheduled") -> Outcome:
        """Normal existing maintenance wake, not a new polling thread."""
        ledger = self._snapshot_ledger()
        if ledger is None:
            return Outcome("history_unavailable", State(self.plan.identity))
        now = self.clock()
        allowed = self._allowed()
        gate = eligible(self.plan, ledger.state, allowed, now, online=online, trigger=trigger)
        if gate.status != "due":
            return Outcome(gate.status, ledger.state, next_at=gate.next_at)
        yield_to = foreground_waiting if callable(foreground_waiting) else lambda: bool(foreground_waiting)
        if yield_to():
            return Outcome("foreground", ledger.state)
        result = self._proposal(ledger, now, allowed, trigger, yield_to)
        if result.status in {"scope_changed", "foreground"} or yield_to():
            return result if result.status in {"scope_changed", "foreground"} else Outcome("foreground", ledger.state)
        # One atomic file commits dedup AND owner-visible receipt. The view
        # never sends, and a crash after the save cannot lose the receipt.
        if not self._commit(ledger, result):
            return Outcome("source_changed" if self._allowed() else "scope_changed", ledger.state)
        return result

    def receipt(self) -> Outcome:
        """Owner opens the existing Today/receipt view; exact current source only, not a new alert."""
        ledger = self._snapshot_ledger()
        if ledger is None:
            return Outcome("history_unavailable", State(self.plan.identity))
        now = self.clock()
        allowed = self._allowed()
        if not allowed or self.plan.state != "active" or ledger.state.resolved or (self.plan.stop_after is not None and now >= self.plan.stop_after):
            return Outcome("scope_changed" if not allowed else "stopped", ledger.state)
        if not ledger.receipts:
            return Outcome("no_receipt", ledger.state)
        try:
            found, complete = self._read_exact({r.source_id: r.raw_sha for r in ledger.receipts})
        except OSError:
            return Outcome("receipt_unavailable", ledger.state)
        if not complete or self._snapshot_ledger() != ledger or not self._allowed():
            return Outcome("receipt_unavailable", ledger.state)
        signals = self._receipt_signals(ledger.receipts, found)
        return Outcome("last_receipt" if signals else "receipt_unavailable", ledger.state, signals)

    def _receipt_signals(self, receipts: tuple[Receipt, ...], found: list[Candidate]) -> tuple[Signal, ...]:
        items = {item.identity: item for item in found}
        rule, scope = self.plan.rules[0], self.plan.scopes[0]
        result = []
        for receipt in receipts:
            item = items.get(receipt.source_id)
            if item is None or item.evidence.version_sha256 != receipt.text_sha or item.deadline is None:
                continue
            result.append(
                Signal(
                    receipt.marker,
                    rule.identity,
                    rule.priority,
                    scope.source,
                    item.title,
                    "Previously surfaced by your reviewed invoice due-date plan. No payment status checked.",
                    "Open the original invoice and review its stated due date; no payment or external action was performed.",
                    (item.evidence,),
                    item.deadline,
                )
            )
        return tuple(result)
