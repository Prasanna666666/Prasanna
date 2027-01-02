"""Ordinary synthetic invoice watcher -> scoped monitor -> durable owner receipt."""

import os
from dataclasses import replace
from datetime import timedelta

from atlas_invoice_monitor_web import render
from conftest import KEY
from test_designation import Env

from atlas_core.access import GRANTED, MISSING
from atlas_core.documents import DocumentIndex
from atlas_core.invoice_monitor import SOURCE, TOPIC, InvoiceMonitor
from atlas_core.material_monitor import Plan, Rule, Scope
from atlas_core.source_watch import SourceWatchers


class World:
    def __init__(self, path):
        self.env = Env(path)
        self.root = path / "docs"
        self.root.mkdir()
        self.index = DocumentIndex(path / "index.db", KEY, self.root, SOURCE, access=self.env.access)
        self.env.os.set(SOURCE, GRANTED)
        self.env.enable(SOURCE)
        self.monitor = None
        self.events = []
        self.reads = []
        self.watches = SourceWatchers(
            path,
            [SOURCE],
            self.env.access.permitted,
            self.env.clock,
            current_binding=self.env.access.grant_id,
            prepare_sources=frozenset({SOURCE}),
            prepare_review=self.note,
        )
        self.watches.configure({"watcher_id": SOURCE, "prepare_review": True})
        self.path = path / "invoice-monitor.json"
        self.check_changes()  # initial baseline, not a notification

    def close(self):
        self.index.close()
        self.env.store.close()

    def note(self, source, grant, rule, refs):
        assert source == SOURCE and self.watches.preparation_current(source, grant, rule)
        self.events.append((grant, rule, refs))
        if self.monitor is not None:
            self.monitor.note(grant, rule, refs)

    def check_changes(self):
        self.index.scan()
        self.index.run(20)
        return self.watches.polled(
            SOURCE, self.index.fingerprints(), self.index.coverage()["complete"], self.env.clock(), grant_id=self.env.access.grant_id(SOURCE)
        )

    def put(self, name, days=2):
        due = (self.env.clock().date() + timedelta(days=days)).isoformat()
        path = self.root / name
        path.write_text(f"Invoice\nPayee: Synthetic shop\nAmount due: EUR 9.00\nDue date: {due}\n", encoding="utf-8")
        at = self.env.clock().timestamp()
        os.utime(path, (at, at))

    def read(self, ident):
        self.reads.append(ident)
        return self.index.get(ident)

    def reviewed_plan(self, *, horizon=7, quiet=None):
        grant, token, refs = self.events[-1]
        plan = Plan(
            "invoice-plan", "approved-horizon", (Scope(SOURCE, grant),), (Rule("due-date", TOPIC, "commitment", 4, horizon),), "Europe/Amsterdam", quiet=quiet
        )
        self.monitor = self.restart(plan, token)
        assert self.monitor.note(grant, token, refs)
        return plan, token

    def restart(self, plan, token):
        return InvoiceMonitor(self.path, plan, token, self.watches.preparation_current, lambda: True, self.index.fingerprints, self.read, clock=self.env.clock)


def test_real_sourcewatch_callback_actual_index_durable_receipt_and_dedup(tmp_path):
    w = World(tmp_path)
    try:
        # Owner chose the existing watcher review and then explicitly reviewed a
        # due-date-only monitor. No source was read by that monitor before setup.
        w.put("watched.txt")
        assert w.check_changes() == 1 and w.monitor is None
        plan, token = w.reviewed_plan()
        assert w.reads == []
        result = w.monitor.tick(online=True)
        assert result.status == "material" and len(result.signals) == 1 and len(w.reads) == 1
        signal = result.signals[0]
        assert "Synthetic shop" in signal.title and "due" in signal.reason and len(signal.evidence) == 1
        assert "line 4" in signal.evidence[0].locator
        assert "unpaid" not in repr(signal) and "9.00" not in repr(signal)
        saved = w.path.read_text()
        assert "Synthetic shop" not in saved and "9.00" not in saved and "watched.txt" not in saved
        restarted = w.restart(plan, token)
        page = render(restarted)
        assert "Previous material receipt" in page and "Synthetic shop" in page
        assert "not all documents or Finance" in page and "No payment status checked" in page
        assert "<form" not in page
        w.env.clock.advance(3600)
        no_repeat = restarted.tick(online=True)
        assert not no_repeat.signals
        assert restarted.receipt().status == "last_receipt"
    finally:
        w.close()


def test_hold_before_read_for_foreground_quiet_and_revoked_watcher(tmp_path):
    w = World(tmp_path)
    try:
        w.put("watched.txt")
        w.check_changes()
        plan, token = w.reviewed_plan()
        assert w.monitor.tick(online=True, foreground_waiting=True).status == "foreground" and not w.reads
        minute = w.env.clock().astimezone(__import__("zoneinfo").ZoneInfo(plan.zone)).hour * 60
        quiet = replace(plan, quiet=(minute, (minute + 60) % 1440))
        held = w.restart(quiet, token)
        assert held.tick(online=True).status == "quiet" and not w.reads
        w.env.os.set(SOURCE, MISSING)
        assert held.tick(online=True).status == "scope_changed" and not w.reads
        assert held.receipt().status == "scope_changed" and not w.reads
    finally:
        w.close()


def test_changed_exact_version_is_withheld_and_new_due_date_can_surface(tmp_path):
    w = World(tmp_path)
    try:
        w.put("watched.txt")
        w.check_changes()
        w.reviewed_plan()
        assert w.monitor.tick(online=True).signals
        # Ordinary file edit without the watcher read updated yet: old evidence
        # must not render as if current.
        w.env.clock.advance(3600)
        w.put("watched.txt", 3)
        assert w.monitor.receipt().status == "receipt_unavailable"
        assert w.check_changes() == 1
        fresh = w.monitor.tick(online=True)
        assert fresh.signals and fresh.signals[0].deadline == w.env.clock().date() + timedelta(days=3)
    finally:
        w.close()


def test_only_owner_reviewed_horizon_and_explicit_stop_no_implicit_payment_state(tmp_path):
    w = World(tmp_path)
    try:
        w.put("watched.txt", 12)
        w.check_changes()
        plan, token = w.reviewed_plan(horizon=3)
        assert w.monitor.tick(online=True).status == "no_material"
        corrected = replace(plan, reviewed_revision="approved-new-horizon", rules=(replace(plan.rules[0], horizon_days=20),))
        w.env.clock.advance(3600)
        new = w.restart(corrected, token)
        assert new.tick(online=True).signals
        stopped = w.restart(replace(corrected, state="stopped"), token)
        count = len(w.reads)
        assert stopped.tick(online=True).status == "stopped" and stopped.receipt().status == "stopped"
        assert len(w.reads) == count
    finally:
        w.close()


def test_foreground_arriving_during_wake_yields_without_spending_check(tmp_path):
    w = World(tmp_path)
    try:
        w.put("watched.txt")
        w.check_changes()
        w.reviewed_plan()
        calls = 0

        def foreground():
            nonlocal calls
            calls += 1
            return calls >= 3

        held = w.monitor.tick(online=True, foreground_waiting=foreground)
        assert held.status == "foreground" and held.state.last_poll is None and not w.reads
        assert w.monitor.tick(online=True).signals
    finally:
        w.close()
