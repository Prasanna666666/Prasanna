"""Owner receipt on the existing Today surface, scoped only to watched invoice changes."""

from __future__ import annotations

from atlas_material_web import render as material_render

from atlas_core.invoice_monitor import InvoiceMonitor


def render(monitor: InvoiceMonitor | None) -> str:
    if monitor is None:
        return ""  # optional, explicitly reviewed only
    return (
        "<section class='card'><h2>Watched invoice deadlines</h2>"
        "<p>Only documents already supplied by your approved changed-document watcher are checked; "
        "not all documents or Finance. A due date is not a payment-status claim. "
        "The latest material receipt below is not a new notification. Source date is the indexed version date.</p>"
        "<p><a href='/today'>Today</a> · <a href='/settings'>Settings</a></p></section>" + material_render(monitor.plan, monitor.receipt())
    )


def _safe(value: object) -> str:
    from html import escape

    return escape(str(value), quote=True)


def settings(reply: dict | None, notice: str = "") -> str:
    """One explicit, narrowly reviewed opt-in; no permission controls duplicated."""
    if reply is None:
        return "<section class='card'><h2>Watched invoice deadlines</h2><p>Core status unavailable. Nothing is enabled here.</p></section>"
    banner = f"<p role='status'>{_safe(notice)}</p>" if notice else ""
    head = (
        "<section class='card'><h2>Watched invoice deadlines</h2>"
        "<p>Use only changed documents from your existing approved document review watcher. "
        "Check once per hour when the host is free, at most eight checks and five material receipts per day, "
        "quiet hours 22:00–07:00 in the reviewed time zone. "
        "No Finance, unpaid/payment inference, background scans, external actions or model claims.</p>"
    )
    if reply.get("enabled"):
        plan = reply.get("plan") or {}
        return (
            head + banner + f"<p>Horizon {_safe(plan.get('horizon_days'))} day(s), ends {_safe(plan.get('stop_after'))}; zone {_safe(plan.get('zone'))}.</p>"
            "<form method='post' action='/watchers/invoices'><input type='hidden' name='enabled' value='no'>"
            "<button type='submit'>Stop invoice monitoring</button></form></section>"
        )
    if reply.get("status") == "history_unavailable":
        return (
            head
            + banner
            + "<p>Plan status unavailable. Explicitly stop it before reviewing a replacement.</p><form method='post' action='/watchers/invoices'><input type='hidden' name='enabled' value='no'><button type='submit'>Stop invoice monitoring</button></form></section>"
        )
    if not reply.get("watcher_ready"):
        return (
            head
            + banner
            + "<p>First explicitly turn on document review drafts in Watched sources. This option does not change those permissions.</p></section>"
        )
    return (
        head + banner + "<form method='post' action='/watchers/invoices'>"
        "<input type='hidden' name='enabled' value='yes'>"
        "<label>Alert horizon (days, 1–30) <input name='horizon_days' type='number' min='1' max='30' value='7' required></label>"
        "<label>Stop after (days, 1–90) <input name='duration_days' type='number' min='1' max='90' value='30' required></label>"
        "<label>Quiet-hour time zone (IANA name) <input name='zone' maxlength='80' value='UTC' required></label>"
        "<button type='submit'>Approve this invoice deadline monitor</button></form></section>"
    )


def change(link: object, form: dict[str, str]) -> str:
    if form.get("enabled") == "no":
        body = {"enabled": False}
    elif form.get("enabled") == "yes":
        try:
            horizon, duration = int(form.get("horizon_days", "")), int(form.get("duration_days", ""))
        except ValueError:
            return "Not saved: use whole numbers for days."
        if not 1 <= horizon <= 30 or not 1 <= duration <= 90:  # noqa: PLR2004 - reviewed ranges
            return "Not saved: dates outside the reviewed ranges."
        body = {"enabled": True, "horizon_days": horizon, "duration_days": duration, "zone": form.get("zone", "")[:80]}
    else:
        return "Not saved: explicit approval or stop required."
    post = getattr(link, "post", None)
    return "Saved." if post is not None and post("/v1/invoice-monitor/settings", body) is not None else "Not saved: the Core refused it."


def receipt_reply(reply: dict | None) -> str:
    if not reply or not reply.get("enabled"):
        return ""
    status = _safe(str(reply.get("status", "unavailable")).replace("_", " "))
    cards = []
    for row in reply.get("receipts", []):
        if not isinstance(row, dict):
            continue
        cards.append(
            f"<div class='card'><h3>{_safe(row.get('title'))}</h3><p>{_safe(row.get('reason'))}</p>"
            f"<p>{_safe(row.get('next_step'))}</p><details><summary>Exact source evidence</summary>"
            f"<p>{_safe(row.get('source_id'))} · version {_safe(row.get('version_sha256'))}</p>"
            f"<p>{_safe(row.get('locator'))} · {_safe(row.get('dated'))}</p></details></div>"
        )
    return (
        "<section class='card'><h2>Watched invoice deadlines</h2>"
        f"<p>Most recent receipt (not a new alert). Status: {status}. Last check: {_safe(reply.get('last_check') or 'not yet checked')}.</p>"
        "<p>Only selected changed documents; no payment check or external action.</p>"
        + "".join(cards)
        + "<p><a href='/watchers'>Review or stop the plan</a></p></section>"
    )
