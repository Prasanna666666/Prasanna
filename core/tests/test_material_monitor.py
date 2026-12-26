"""Normal synthetic source snapshots, reviewed criteria and read-only outcomes for UC-058."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from atlas_material_web import render

from atlas_core.material_monitor import Candidate, Evidence, MonitorError, Plan, Rule, Scope, Snapshot, State, eligible, evaluate

NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)
TODAY = NOW.date()
DOC = Scope("documents", "grant-doc")
WORK = Scope("work", "grant-work")
ALLOWED = {DOC.source: DOC.binding, WORK.source: WORK.binding}
RULES = (
    Rule("bill", "energy", "bill", 4, 7, "EUR", 1000),
    Rule("commit", "lease", "commitment", 5, 7),
    Rule("event", "sport", "offer", 2, 30, "EUR", 6000),
)


def plan():
    return Plan("planA", "review1", (DOC, WORK), RULES, "Europe/Amsterdam")


def ref(source, *, earlier=False, version="a"):
    return Evidence(source, f"{source}-1", version * 64, "Page 1, line 1", TODAY - timedelta(days=1 if earlier else 0))


def bill(amount=8500):
    return Candidate(
        "bill1",
        "energy",
        "December energy bill",
        "bill",
        ref(DOC.source),
        True,
        currency="EUR",
        amount=amount,
        previous_amount=7000,
        previous_evidence=ref(DOC.source, earlier=True, version="b"),
    )


def commitment(days=2):
    return Candidate("commit1", "lease", "Lease notice", "commitment", ref(DOC.source), True, deadline=TODAY + timedelta(days=days))


def event(amount=5000):
    return Candidate("event1", "sport", "Ticket offer", "offer", ref(WORK.source), True, deadline=TODAY + timedelta(days=3), currency="EUR", amount=amount)


def snapshots(now=NOW, docs=None, work=None):
    return (Snapshot(DOC, now, True, docs if docs is not None else (bill(), commitment())), Snapshot(WORK, now, True, work if work is not None else (event(),)))


def run(p=None, state=None, now=NOW, *, supplied=None, allowed=ALLOWED, online=True, trigger="scheduled"):
    p = p or plan()
    return evaluate(p, state or State(p.identity), allowed, now, supplied if supplied is not None else snapshots(now), online=online, trigger=trigger)


def test_material_bill_commitment_offer_have_reason_and_dated_evidence_and_rank():
    result = run()
    assert result.status == "material"
    assert [s.rule for s in result.signals] == ["commit", "bill", "event"]
    assert result.signals[1].reason.startswith("Reported bill changed by 1500")
    assert result.signals[1].evidence == (bill().evidence, bill().previous_evidence)
    assert "unverified" in result.signals[2].reason and "commitment" in result.signals[2].next_step
    assert result.coverage == (("documents", "complete"), ("work", "complete"))
    assert result.next_at == NOW + timedelta(hours=1)
    shown = render(plan(), result)
    assert "Material changes to review" in shown and "Page 1, line 1" in shown
    assert "December energy bill" in shown and "Deterministic reviewed criteria" in shown
    assert "<form" not in shown and "execute actions" in shown


def test_noise_and_wrong_topic_never_interrupt():
    irrelevant = replace(event(), identity="other1", topic="something_else")
    result = run(supplied=snapshots(docs=(bill(7010), commitment(60)), work=(event(6001), irrelevant)))
    assert result.status == "no_material" and not result.signals


def test_restart_resaves_are_deduplicated_and_actual_change_resurfaces():
    first = run()
    serialised = json.dumps(first.state.serialise())
    assert all(value not in serialised for value in ("December energy bill", "Ticket offer", "grant-doc", "Page 1"))
    prior = State.restore(json.loads(serialised))
    now = NOW + timedelta(hours=1)
    resaved = replace(bill(), evidence=ref(DOC.source, version="c"))
    same = run(state=prior, now=now, supplied=snapshots(now, docs=(resaved, commitment())))
    assert same.status == "no_material" and same.state.seen == prior.seen
    later = now + timedelta(hours=1)
    changed = run(state=same.state, now=later, supplied=snapshots(later, docs=(bill(9200), commitment())))
    assert [s.rule for s in changed.signals] == ["bill"]


def test_corrected_owner_budget_changes_eligibility_without_new_source_claim():
    first = run(supplied=snapshots(docs=(), work=(event(6500),)))
    assert first.status == "no_material"
    updated = replace(plan(), reviewed_revision="review2", rules=(*RULES[:2], replace(RULES[2], amount_limit=7000)))
    now = NOW + timedelta(hours=1)
    result = run(updated, first.state, now, supplied=snapshots(now, docs=(), work=(event(6500),)))
    assert [s.rule for s in result.signals] == ["event"]
    assert "7000-unit budget" in result.signals[0].reason


@pytest.mark.parametrize(
    "p, online, trigger, allowed, expected",
    [
        (replace(plan(), state="paused"), True, "scheduled", ALLOWED, "paused"),
        (replace(plan(), state="stopped"), True, "scheduled", ALLOWED, "stopped"),
        (plan(), False, "scheduled", ALLOWED, "offline"),
        (plan(), True, "event", ALLOWED, "trigger_not_granted"),
        (plan(), True, "scheduled", {"documents": "replacement", "work": "grant-work"}, "scope_changed"),
        (replace(plan(), stop_after=NOW), True, "scheduled", ALLOWED, "expired"),
    ],
)
def test_gates_refuse_reads_and_expose_truthful_status(p, online, trigger, allowed, expected):
    state = State(p.identity)
    assert eligible(p, state, allowed, NOW, online=online, trigger=trigger).status == expected
    outcome = run(p, state, supplied=(), online=online, trigger=trigger, allowed=allowed)
    assert outcome.status == expected and outcome.state == state
    with pytest.raises(MonitorError, match="snapshot_not_due"):
        run(p, state, online=online, trigger=trigger, allowed=allowed)


def test_quiet_hours_defer_and_daily_interruptions_are_bounded():
    p = replace(plan(), quiet=(22 * 60, 7 * 60), max_interruptions=1, daily_budget=2)
    quiet = datetime(2026, 12, 24, 21, tzinfo=UTC)
    missed = run(p, now=quiet, supplied=())
    assert missed.status == "quiet" and missed.next_at == datetime(2026, 12, 25, 6, tzinfo=UTC)
    first = run(p)
    assert first.deferred == 2 and [s.rule for s in first.signals] == ["commit"]
    later = NOW + timedelta(hours=1)
    second = run(p, first.state, later)
    assert second.deferred == 1 and [s.rule for s in second.signals] == ["bill"]
    assert second.next_at == datetime(2026, 12, 25, 6, tzinfo=UTC)
    assert run(p, second.state, later + timedelta(hours=1), supplied=()).status == "budget"


def test_repeated_event_capped_by_cadence():
    p = replace(plan(), triggers=frozenset({"event"}))
    first = run(p, trigger="event")
    second = run(p, first.state, NOW + timedelta(minutes=5), supplied=(), trigger="event")
    assert second.status == "cadence" and second.state == first.state


def test_offline_restart_catch_up_reads_once_under_existing_grant():
    initial = run()
    later = NOW + timedelta(days=3)
    missed = run(state=initial.state, now=later, supplied=(), online=False)
    assert missed.status == "offline" and missed.state.last_poll == NOW
    current = run(state=State.restore(missed.state.serialise()), now=later, supplied=snapshots(later))
    assert current.status == "no_material" and current.state.runs == 1 and current.state.last_poll == later


def test_incomplete_coverage_is_not_claimed_complete_and_known_signal_keeps_provenance():
    result = run(supplied=(Snapshot(DOC, NOW, False, (bill(),)),))
    assert result.status == "material" and [s.rule for s in result.signals] == ["bill"]
    assert result.coverage == (("documents", "partial"), ("work", "missing"))
    empty = run(supplied=())
    assert empty.status == "incomplete" and "unavailable or incomplete" in render(plan(), empty)


def test_stale_wrong_binding_and_cross_source_evidence_rejected():
    with pytest.raises(MonitorError, match="stale_snapshot"):
        run(supplied=snapshots(NOW - timedelta(hours=2)))
    with pytest.raises(MonitorError, match="snapshot_outside_scope"):
        run(supplied=(Snapshot(Scope("documents", "other"), NOW, True, (bill(),)),))
    with pytest.raises(MonitorError, match="evidence_outside_scope"):
        Snapshot(WORK, NOW, True, (bill(),))


def test_offer_expired_or_stale_and_future_evidence_not_reported():
    expired = replace(event(), deadline=TODAY - timedelta(days=1))
    stale = replace(event(), evidence=replace(event().evidence, dated=TODAY - timedelta(days=31)))
    future = replace(event(), evidence=replace(event().evidence, dated=TODAY + timedelta(days=1)))
    for item in (expired, stale, future):
        assert run(supplied=snapshots(docs=(), work=(item,))).status == "no_material"


def test_explicit_resolved_plan_stops_but_missing_data_never_implies_resolution():
    p = replace(plan(), stop_when_resolved=True)
    incomplete = run(p, supplied=())
    assert not incomplete.state.resolved
    closed = snapshots(docs=(replace(bill(), open=False), replace(commitment(), open=False)), work=(replace(event(), open=False),))
    result = run(p, supplied=closed)
    assert result.status == "resolved" and result.state.resolved
    assert run(p, State.restore(result.state.serialise()), NOW + timedelta(days=1), supplied=()).status == "resolved"


def test_state_corruption_requires_explicit_review():
    state = State("planA").serialise()
    state["seen"] = ["not a digest"]
    with pytest.raises(MonitorError, match="invalid_state"):
        State.restore(state)


def test_escaped_title_and_locator_are_never_markup():
    suspicious = replace(commitment(), title="<b>Bill</b>", evidence=replace(commitment().evidence, locator="<b>Page</b>"))
    result = run(supplied=snapshots(docs=(suspicious,), work=()))
    view = render(plan(), result)
    assert "&lt;b&gt;Bill&lt;/b&gt;" in view and "<b>Bill</b>" not in view
    assert "&lt;b&gt;Page&lt;/b&gt;" in view and "<b>Page</b>" not in view


def test_daily_interruptions_are_independently_limited_and_restorable():
    p = replace(plan(), max_interruptions=3, daily_interruptions=2)
    first = run(p)
    assert len(first.signals) == 2 and first.deferred == 1
    restored = State.restore(first.state.serialise())
    later = NOW + timedelta(hours=1)
    held = run(p, restored, later, supplied=())
    assert held.status == "interrupt_budget" and held.state.signals_today == 2
    tomorrow = NOW + timedelta(days=1)
    resumed = run(p, restored, tomorrow)
    assert len(resumed.signals) == 1 and resumed.state.signals_today == 1


def test_owner_priority_change_reorders_signals_without_new_source_claim():
    reordered = tuple(replace(rule, priority={"event": 5, "bill": 4, "commit": 1}[rule.identity]) for rule in RULES)
    result = run(replace(plan(), rules=reordered))
    assert result.status == "material"
    assert [s.rule for s in result.signals] == ["event", "bill", "commit"]
    assert result.signals[0].evidence == (event().evidence,)


@pytest.mark.parametrize("state_name, expected", [("paused", "paused"), ("stopped", "stopped")])
def test_owner_pause_and_stop_hold_before_any_read(state_name, expected):
    p = replace(plan(), state=state_name)
    state = State(p.identity)
    outcome = run(p, state, supplied=())
    assert outcome.status == expected and outcome.state == state and outcome.signals == ()
    with pytest.raises(MonitorError, match="snapshot_not_due"):
        run(p, state)


def test_offer_without_reviewed_budget_makes_no_price_claim():
    p = replace(plan(), rules=(Rule("tour", "sport", "offer", 2, 30),))
    result = run(p, supplied=snapshots(docs=(), work=(event(),)))
    assert [s.rule for s in result.signals] == ["tour"]
    reason = result.signals[0].reason
    assert "no price claim" in reason and "unverified" in reason
    assert not any(word in reason.lower() for word in ("good deal", "cheap", "bargain", "best price"))


def test_offer_over_reviewed_budget_is_not_reported_as_a_deal():
    result = run(supplied=snapshots(docs=(), work=(event(amount=7000),)))
    assert result.status == "no_material"
    assert result.signals == ()


def test_every_signal_reason_states_its_dated_source_and_uncertainty():
    result = run()
    assert [s.rule for s in result.signals] == ["commit", "bill", "event"]
    for signal in result.signals:
        assert f"Source dated {TODAY.isoformat()}" in signal.reason
        assert "not verified" in signal.reason or "unverified" in signal.reason
    assert result.signals[1].reason.startswith("Reported bill changed by 1500")
