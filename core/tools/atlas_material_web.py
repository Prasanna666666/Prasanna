"""Owner-facing material monitoring fragment; no fake controls or external action."""

from __future__ import annotations

from html import escape

from atlas_core.material_monitor import Outcome, Plan, Signal

CSS = """
.material-monitor{display:grid;gap:12px}
.material-monitor .material-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));gap:10px}
.material-monitor .material-card{padding:14px;border:1px solid var(--line);border-radius:var(--radius);background:var(--surface);min-width:0;overflow-wrap:anywhere}
.material-monitor .material-card h3{margin:0 0 8px}
.material-monitor .material-note{font-size:.86rem;color:var(--muted)}
"""
_STATUS = {
    "material": "Material changes to review",
    "last_receipt": "Previous material receipt (not a new alert)",
    "no_receipt": "No material receipt saved",
    "receipt_unavailable": "Previous receipt unavailable under current permissions or source version",
    "foreground": "Background work held while foreground work is active",
    "source_changed": "Watched references changed during the read; will recheck",
    "no_material": "No material changes in the permitted complete snapshots",
    "incomplete": "Some permitted snapshots unavailable or incomplete",
    "paused": "Monitoring paused",
    "stopped": "Monitoring stopped",
    "scope_changed": "Held: a reviewed connection is no longer authorised",
    "offline": "Host unavailable; no monitoring occurred",
    "resolved": "Monitoring stopped: the reviewed conditions were reported resolved",
    "expired": "Monitoring period ended",
    "expiry_before_next": "Monitoring period ends before the next check",
    "budget": "Daily check limit reached",
    "interrupt_budget": "Daily interruption limit reached",
    "cadence": "Next check not due yet",
    "quiet": "Quiet hours; no check performed",
    "trigger_not_granted": "This trigger was not approved",
    "clock_changed": "Host clock changed; timing needs review",
    "history_full": "Deduplication history full; review before resuming",
    "history_unavailable": "Saved monitoring history unavailable; held for review",
}


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _signal(signal: Signal) -> str:
    evidence = "".join(
        f"<li>{_e(ref.source)} · {_e(ref.dated)} · {_e(ref.locator)}<br><small>Record {_e(ref.source_id)} · version {_e(ref.version_sha256)}</small></li>"
        for ref in signal.evidence
    )
    return (
        f"<section class='material-card'><h3>{_e(signal.title)}</h3><p>{_e(signal.reason)}</p>"
        f"<p><strong>Suggested next step:</strong> {_e(signal.next_step)}</p>"
        f"<details><summary>Why this appeared and source evidence</summary><p>Reviewed rule {_e(signal.rule)} · priority {signal.priority}/5. Source {_e(signal.source)}.</p>"
        f"<ul>{evidence}</ul><p class='material-note'>Source locators are the adapter's references, not independent evidence that a provider is still current.</p></details></section>"
    )


def render(plan: Plan | None, result: Outcome | None) -> str:
    """Render the proactive monitoring card for a plan and its latest result."""
    if plan is None:
        return "<section class='card'><h2>Proactive monitoring</h2><p>No reviewed monitoring plan supplied. No sources are read here.</p></section>"
    if result is None or result.state.plan_id != plan.identity:
        return "<section class='card'><h2>Proactive monitoring</h2><p role='status'>No current check result for this plan; nothing is claimed.</p></section>"
    status = _STATUS.get(result.status, "Monitoring result unavailable")
    last = _e(result.state.last_poll) if result.state.last_poll is not None else "not yet checked"
    upcoming = _e(result.next_at) if result.next_at is not None else "not scheduled here"
    coverage = "".join(f"<li>{_e(source)}: {_e(complete)}</li>" for source, complete in result.coverage)
    rules = "".join(
        f"<li>{_e(rule.topic)} · {_e(rule.kind)} · priority {rule.priority}/5 · reviewed horizon {rule.horizon_days} day(s)</li>" for rule in plan.rules
    )
    quiet = "Not set" if plan.quiet is None else "–".join(f"{minute // 60:02d}:{minute % 60:02d}" for minute in plan.quiet)
    cards = "".join(_signal(signal) for signal in result.signals)
    deferred = (
        f"<p>{result.deferred} further matching change(s) not interrupted for this run; checked again against fresh evidence.</p>" if result.deferred else ""
    )
    return (
        f"<section class='card wide material-monitor'><style>{CSS}</style><h2>Proactive monitoring</h2><p role='status'>{_e(status)}</p>"
        f"<p class='material-note'>Last check: {last}. Next eligible check: {upcoming}. Actual host and source availability required.</p>"
        f"<div class='material-grid'>{cards}</div>{deferred}"
        f"<details><summary>Reviewed plan, scope and coverage</summary><p>Plan {_e(plan.identity)} · revision {_e(plan.reviewed_revision)} · {_e(plan.state)}. "
        f"Cadence {plan.cadence_minutes} min, at most {plan.daily_budget} check(s) and {plan.daily_interruptions} interruption(s) per local day. Quiet hours {_e(quiet)} ({_e(plan.zone)}).</p>"
        f"<p>Approved triggers: {_e(', '.join(sorted(plan.triggers)))}. End: {_e(plan.stop_after or 'owner stops plan')}.</p>"
        f"<p>Reviewed criteria:</p><ul>{rules}</ul><p>Latest coverage:</p><ul>{coverage or '<li>No check result for this wake</li>'}</ul>"
        "<p class='material-note'>Deterministic reviewed criteria; no local model planning is claimed by this component. Pause/edit/stop belongs to the owner-approved plan controller; "
        "this view does not change sources, execute actions, send messages, or book anything.</p></details></section>"
    )
