"""Owner-reviewed opt-in and durable lifecycle for the watched-invoice monitor and, when the owner adds `review`, the follow-up monitor.

A plan is created only by an explicit owner approval. Pause, resume, priority, "not relevant" and corrected preferences change the same plan and keep
its history; stopping removes it."""

from __future__ import annotations

import json
import secrets
import threading
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import CoreError
from .evidence import StoredSource
from .finance_calc import Tx
from .follow_up import DEFAULT_PRIORITY, FollowUpMonitor, GoalStep, Preferences
from .invoice_monitor import SOURCE, TOPIC, InvoiceMonitor
from .material_monitor import MonitorError, Plan, Rule, Scope, eligible
from .monitor_queue import follow_up_entries, plan_entry
from .state_file import save_json_state


class InvoiceMonitorControl:
    """No monitor exists until an owner explicitly reviews and saves this bounded plan."""

    def __init__(  # noqa: PLR0913 - explicit guarded ports
        self,
        folder: Path,
        binding: Callable[[], tuple[str, str] | None],
        watch_current: Callable[[str, str, str], bool],
        owner_current: Callable[[str], bool],
        fingerprints: Callable[[], Mapping[str, tuple[str, str | None]] | None],
        read: Callable[[str], StoredSource | None],
        clock: Callable[[], datetime],
        *,
        goals: Callable[[], tuple[GoalStep, ...]] = tuple,
        ask_model: Callable[[str, str, str, Callable[[], bool]], Mapping[str, Any]] | None = None,
        payments: Callable[[], list[Tx] | None] = lambda: None,
    ) -> None:
        self._goals, self._ask_model, self._payments = goals, ask_model, payments
        self._file, self._statefile = folder / "invoice-monitor-plan.json", folder / "invoice-monitor-state.json"
        self._binding, self._watch_current, self._owner_current = binding, watch_current, owner_current
        self._fingerprints, self._read, self._clock = fingerprints, read, clock
        self._lock = threading.RLock()
        self._saved: dict[str, Any] | None = None
        self._monitor: InvoiceMonitor | FollowUpMonitor | None = None
        self._unavailable = False
        self._restore()

    def _active(self, identity: str, owner: str) -> bool:
        with self._lock:
            matches = self._saved is not None and self._saved.get("identity") == identity
        return matches and self._owner_current(owner)

    def _make(self, raw: dict[str, Any]) -> InvoiceMonitor | FollowUpMonitor:
        required = {"identity", "owner", "grant", "rule", "horizon_days", "stop_after", "zone"}
        if not required <= set(raw) <= required | {"review", "priorities", "paused"}:
            raise MonitorError("invalid_monitor_plan")
        if not isinstance(raw["owner"], str) or not raw["owner"]:
            raise MonitorError("invalid_monitor_plan")
        if "review" in raw:
            return self._make_follow_up(raw)
        plan = Plan(
            raw["identity"],
            raw["identity"],
            (Scope(SOURCE, raw["grant"]),),
            (Rule("invoice-due", TOPIC, "commitment", 4, raw["horizon_days"]),),
            raw["zone"],
            cadence_minutes=60,
            daily_budget=8,
            max_interruptions=3,
            daily_interruptions=5,
            quiet=(22 * 60, 7 * 60),
            stop_after=datetime.fromisoformat(raw["stop_after"]),
        )
        return InvoiceMonitor(
            self._statefile,
            plan,
            raw["rule"],
            self._watch_current,
            lambda: self._active(raw["identity"], raw["owner"]),
            self._fingerprints,
            self._read,
            clock=self._clock,
        )

    def _make_follow_up(self, raw: dict[str, Any]) -> FollowUpMonitor:
        preferences = Preferences.restore(raw["review"])
        priorities = raw.get("priorities", {})
        if not isinstance(priorities, dict) or not set(priorities) <= set(DEFAULT_PRIORITY):
            raise MonitorError("invalid_monitor_plan")
        plan = FollowUpMonitor.build_plan(
            raw["identity"],
            raw["grant"],
            preferences,
            priorities,
            raw["horizon_days"],
            raw["zone"],
            datetime.fromisoformat(raw["stop_after"]),
            paused=raw.get("paused", False) is True,
        )
        return FollowUpMonitor(
            self._statefile,
            plan,
            raw["rule"],
            preferences,
            self._watch_current,
            lambda: self._active(raw["identity"], raw["owner"]),
            self._fingerprints,
            read=self._read,
            clock=self._clock,
            goals=self._goals,
            ask_model=self._ask_model,
            payments=self._payments,
        )

    def _restore(self) -> None:
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
            if raw == {"disabled": True}:
                return
            if not isinstance(raw, dict):
                raise MonitorError("invalid_monitor_plan")
            self._monitor = self._make(raw)
            self._saved = raw
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, RecursionError, KeyError):
            self._unavailable = True

    def _current(self) -> InvoiceMonitor | FollowUpMonitor | None:
        with self._lock:
            return self._monitor

    def _disable(self, owner_active: Callable[[], bool]) -> None:
        """Save the disabled state and forget the current plan, if the owner is still the active owner."""
        with self._lock:
            if not owner_active():
                raise CoreError("forbidden")
            save_json_state(self._file, {"disabled": True}, durable=True)
            self._saved, self._monitor, self._unavailable = None, None, False

    def _install(self, raw: dict[str, Any], monitor: Any, bound: tuple[Any, Any], owner_active: Callable[[], bool]) -> None:
        """Save the new reviewed plan in place of any disabled plan, if nothing changed while it was being made."""
        if not owner_active() or self._binding() != bound:
            raise CoreError("source_denied")
        with self._lock:
            if self._monitor is not None or self._unavailable:
                raise CoreError("conflict")  # stop explicitly before a new reviewed plan
            if not owner_active():
                raise CoreError("forbidden")
            # Previous disabled plan's metadata is not authority for this new reviewed plan.
            self._statefile.unlink(missing_ok=True)
            save_json_state(self._file, raw, durable=True)
            self._saved, self._monitor = raw, monitor

    def configure(self, body: dict[str, Any], owner: str, owner_active: Callable[[], bool]) -> dict[str, Any]:
        """Configure the invoice monitor from the request body, refusing any change outside the reviewed bounds."""
        if not owner_active() or not self._owner_current(owner):
            raise CoreError("forbidden")
        if body == {"enabled": False}:
            self._disable(owner_active)
            return self.view()[0]
        if set(body) == {"enabled", "change"} and body["enabled"] is True:
            return self._change(body["change"], owner_active)
        if set(body) - {"review"} != {"enabled", "horizon_days", "duration_days", "zone"} or body["enabled"] is not True:
            raise CoreError("invalid_request")
        horizon, duration = body["horizon_days"], body["duration_days"]
        if type(horizon) is not int or not 1 <= horizon <= 30 or type(duration) is not int or not 1 <= duration <= 90:  # noqa: PLR2004 - reviewed bounds
            raise CoreError("invalid_request")
        try:
            ZoneInfo(body["zone"])
        except (TypeError, ValueError, ZoneInfoNotFoundError):
            raise CoreError("invalid_request") from None
        bound = self._binding()  # existing watcher must already be opted in
        if bound is None:
            raise CoreError("source_denied")
        grant, rule = bound
        raw = {
            "identity": secrets.token_hex(16),
            "owner": owner,
            "grant": grant,
            "rule": rule,
            "horizon_days": horizon,
            "stop_after": (self._clock() + timedelta(days=duration)).isoformat(),
            "zone": body["zone"],
        }
        if "review" in body:
            raw["review"] = body["review"]
        try:
            monitor = self._make(raw)
        except MonitorError:
            raise CoreError("invalid_request") from None
        self._install(raw, monitor, bound, owner_active)
        return self.view()[0]

    def _change(self, change: dict[str, Any], owner_active: Callable[[], bool]) -> dict[str, Any]:
        """One owner correction to the reviewed follow-up plan: the plan's identity and history are kept."""
        with self._lock:
            monitor, saved = self._monitor, self._saved
            if not isinstance(monitor, FollowUpMonitor) or saved is None:
                raise CoreError("conflict")
            if not owner_active():
                raise CoreError("forbidden")
            op = change.get("op")
            try:
                if op in ("dismiss", "restore"):
                    monitor.dismiss(change["item"], restore=op == "restore")
                    return self.view()[0]
                if op in ("pause", "resume"):
                    raw = saved | {"paused": op == "pause"}
                elif op == "priority":
                    raw = saved | {"priorities": saved.get("priorities", {}) | {change["kind"]: change["priority"]}}
                elif op == "preferences":
                    raw = saved | {"review": change["review"]}
                else:
                    raise CoreError("invalid_request")
                made = self._make(raw)
            except MonitorError as error:
                raise CoreError("not_found" if str(error) == "unknown_item" else "invalid_request") from None
            except KeyError:
                raise CoreError("invalid_request") from None
            save_json_state(self._file, raw, durable=True)
            self._saved, self._monitor = raw, made
        return self.view()[0]

    def note(self, grant: str, rule: str, refs: Mapping[str, str], *, left_out: bool) -> None:
        """Record a note about a monitor rule and the references it used, when the monitor is current."""
        monitor = self._current()
        if monitor is not None:
            monitor.note(grant, rule, refs, left_out=left_out)

    def tick(self, foreground_waiting: Callable[[], bool]) -> None:
        """Run one monitor step when no foreground work is waiting and the monitor is current."""
        monitor = self._current()
        if monitor is not None:
            monitor.tick(online=True, foreground_waiting=foreground_waiting)

    def queue_entries(self) -> list[dict[str, Any]]:
        """PRD-4-03: the reviewed plan's own row and, for a follow-up plan, its tracked items. Read only: nothing is looked at or written."""
        monitor = self._current()
        if monitor is None:
            return []
        is_follow_up = isinstance(monitor, FollowUpMonitor)
        rows: tuple[dict[str, Any], ...] = ()
        if isinstance(monitor, FollowUpMonitor):
            receipt, rows = monitor.follow_ups()
        else:
            receipt = monitor.receipt()
        plan, state, now = monitor.plan, receipt.state, self._clock()
        allowed = {scope.source: scope.binding for scope in plan.scopes}
        try:
            schedule = eligible(plan, state, allowed, now, online=True, trigger="scheduled")
        except MonitorError:
            schedule = None
        # due now -> now; a scheduled hold (cadence, quiet hours, budget) -> its time; a held plan (paused, stopped, scope changed) -> none
        next_check = None if schedule is None else now if schedule.status == "due" else schedule.next_at
        today = now.astimezone(ZoneInfo(plan.zone)).date()
        checks_today = state.runs if state.day == today else 0
        stop_after = plan.stop_after.isoformat() if plan.stop_after else None
        head = plan_entry("follow_up" if is_follow_up else "invoice", next_check.isoformat() if next_check else None, checks_today, stop_after, receipt.status)
        return [head, *follow_up_entries(rows)]

    def view(self) -> tuple[dict[str, Any], Callable[[], bool]]:
        """Return the monitor view and a check that the owner is still current."""
        monitor = self._current()
        ready = self._binding() is not None
        if monitor is None:
            with self._lock:
                unavailable = self._unavailable
            return {
                "enabled": False,
                "watcher_ready": ready,
                "status": "history_unavailable" if unavailable else "disabled",
                "plan": None,
                "last_check": None,
                "receipts": [],
            }, lambda: True
        rows: tuple[dict[str, Any], ...] = ()
        if isinstance(monitor, FollowUpMonitor):
            receipt, rows = monitor.follow_ups()
        else:
            receipt = monitor.receipt()
        plan = monitor.plan
        result = {
            "enabled": True,
            "watcher_ready": ready,
            "status": receipt.status,
            "plan": {"horizon_days": plan.rules[0].horizon_days, "stop_after": plan.stop_after.isoformat() if plan.stop_after else None, "zone": plan.zone},
            "last_check": receipt.state.last_poll.isoformat() if receipt.state.last_poll else None,
            "receipts": [
                {
                    "title": signal.title,
                    "reason": signal.reason,
                    "next_step": signal.next_step,
                    "source_id": signal.evidence[0].source_id,
                    "version_sha256": signal.evidence[0].version_sha256,
                    "locator": signal.evidence[0].locator,
                    "dated": signal.evidence[0].dated.isoformat(),
                }
                for signal in receipt.signals[:5]
            ],
        }

        if isinstance(monitor, FollowUpMonitor):
            result["follow_ups"] = list(rows)
            result["preferences"] = monitor.preferences.serialise()
            result["paused"] = plan.state == "paused"
            result["priorities"] = {rule.kind: rule.priority for rule in plan.rules}

        # The signed HTTP edge checks this again after serialisation; private
        # receipt content must still resolve to exact, currently permitted data.
        def current() -> bool:
            if self._current() is not monitor:
                return False
            if isinstance(monitor, FollowUpMonitor):
                return not rows or monitor.follow_ups()[1] == rows
            return not receipt.signals or monitor.receipt().signals == receipt.signals

        return result, current
