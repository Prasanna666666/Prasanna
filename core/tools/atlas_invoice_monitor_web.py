"""Owner receipt on the existing Today surface, scoped only to watched invoice changes."""

from __future__ import annotations

from decimal import Decimal

from atlas_material_web import render as material_render

from atlas_core.invoice_monitor import InvoiceMonitor


def render(monitor: InvoiceMonitor | None) -> str:
    """Render the invoice monitor card, or an empty string when the monitor is off."""
    if monitor is None:
        return ""  # optional, explicitly reviewed only
    return (
        "<section class='card'><h2>Watched invoice deadlines</h2>"
        "<p>Only documents already supplied by your approved changed-document watcher are checked; "
        "not all documents or Finance. A due date is not a payment-status claim. "
        "The latest material receipt below is not a new notification. Source date is the indexed version date.</p>"
        "<p><a href='/pages/today'>Today</a> · <a href='/settings'>Settings</a></p></section>" + material_render(monitor.plan, monitor.receipt())
    )


def _safe(value: object) -> str:
    from html import escape

    return escape(str(value), quote=True)


_KIND = {"bill": "Bill changes", "commitment": "Due commitments", "offer": "Offers, jobs and events"}
_CHECK = {"local_model": "chosen by the local model", "fixed_rule": "set by the fixed rule"}


def _button(label: str, fields: dict[str, object]) -> str:
    hidden = "".join(f"<input type='hidden' name='{_safe(k)}' value='{_safe(v)}'>" for k, v in ({"enabled": "change"} | fields).items())
    return f"<form method='post' action='/watchers/invoices'>{hidden}<button type='submit'>{_safe(label)}</button></form>"


def _preference_fields(saved: dict) -> str:
    budget = saved.get("budget_minor")
    money = "" if budget is None else f"{budget / 100:.2f}"
    return (
        "<label>Interests, separated by commas (your goal words count too) "
        f"<input name='interests' maxlength='330' value='{_safe(', '.join(saved.get('interests', [])))}'></label>"
        f"<label>Currency <input name='currency' maxlength='3' value='{_safe(saved.get('currency', 'EUR'))}'></label>"
        f"<label>Offer budget (optional) <input name='budget' inputmode='decimal' value='{money}'></label>"
        f"<label>Smallest bill change to show <input name='bill_change' inputmode='decimal' value='{saved.get('bill_change_minor', 1) / 100:.2f}'></label>"
        f"<label><input type='checkbox' name='goals' value='yes'{' checked' if saved.get('goals', True) else ''}> Include my dated goal steps</label>"
        f"<label><input type='checkbox' name='payments' value='yes'{' checked' if saved.get('payments', True) else ''}> "
        "Stop an invoice that my recorded payments already settle (only while Finance is allowed)</label>"
    )


def _controls(reply: dict) -> str:
    """Why, correct, reprioritise, pause: every control of the follow-up plan. Nothing here performs an outside action."""
    if "follow_ups" not in reply:
        return ""
    paused = reply.get("paused")
    items = []
    for row in reply["follow_ups"]:
        item, status = row.get("item"), str(row.get("status", "")).replace("_", " ")
        dismissed = row.get("status") == "dismissed"
        items.append(
            f"<li><strong>{_safe(row.get('title', 'Item no longer readable'))}</strong> · {_safe(status)}. {_safe(row.get('reason', ''))} "
            f"Next check {_safe(row.get('next_check'))}, {_safe(str(row.get('stop_when', '')).replace('-', ' '))}; "
            f"{_safe(_CHECK.get(str(row.get('selected_by')), 'unknown'))}."
            + (_button("Show this again", {"op": "restore", "item": item}) if dismissed else _button("Not relevant", {"op": "dismiss", "item": item}))
            + "</li>"
        )
    priorities = reply.get("priorities", {})
    ranking = "".join(
        "<form method='post' action='/watchers/invoices'><input type='hidden' name='enabled' value='change'>"
        f"<input type='hidden' name='op' value='priority'><input type='hidden' name='kind' value='{kind}'>"
        f"<label>{label} priority (1–5) <input name='priority' type='number' min='1' max='5' value='{_safe(priorities[kind])}'></label>"
        "<button type='submit'>Save priority</button></form>"
        for kind, label in _KIND.items()
        if kind in priorities
    )
    return (
        f"<h3>Follow-ups</h3><ul>{''.join(items) or '<li>Nothing tracked yet.</li>'}</ul>"
        + _button("Resume" if paused else "Pause", {"op": "resume" if paused else "pause"})
        + ranking
        + "<form method='post' action='/watchers/invoices'><input type='hidden' name='enabled' value='change'>"
        "<input type='hidden' name='op' value='preferences'>"
        + _preference_fields(reply.get("preferences", {}))
        + "<button type='submit'>Save corrected preferences</button></form>"
    )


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
        "No background scans or external actions. The invoice monitor alone reads no Finance and infers no payment.</p>"
    )
    if reply.get("enabled"):
        plan = reply.get("plan") or {}
        return (
            head
            + banner
            + f"<p>Horizon {_safe(plan.get('horizon_days'))} day(s), ends {_safe(plan.get('stop_after'))}; zone {_safe(plan.get('zone'))}.</p>"
            + _controls(reply)
            + "<form method='post' action='/watchers/invoices'><input type='hidden' name='enabled' value='no'>"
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
        "<fieldset><legend><label><input type='checkbox' name='follow_up' value='yes'> Also follow up bill changes, offers and my goals</label></legend>"
        "<p>Reads the documents your watcher already covers, including those present now, and your dated goal steps. The local model only picks "
        "when to check again. Nothing is bought, booked or sent.</p>" + _preference_fields({}) + "</fieldset>"
        "<button type='submit'>Approve this invoice deadline monitor</button></form></section>"
    )


def _minor(text: str) -> int:
    amount = Decimal(text.strip())
    if not amount.is_finite() or amount < 0 or amount.as_tuple().exponent < -2:  # noqa: PLR2004 - whole cents only
        raise ValueError("amount")
    return int(amount * 100)


def _review(form: dict[str, str]) -> dict[str, object]:
    out: dict[str, object] = {
        "interests": list(dict.fromkeys(word.strip() for word in form.get("interests", "").split(",") if word.strip())),
        "currency": (form.get("currency") or "EUR").strip().upper(),
        "goals": form.get("goals") == "yes",
        "payments": form.get("payments") == "yes",
        "bill_change_minor": _minor(form.get("bill_change") or "0.01"),
    }
    return out | ({"budget_minor": _minor(form["budget"])} if form.get("budget", "").strip() else {})


def _correction(form: dict[str, str]) -> dict[str, object]:
    op = form.get("op", "")
    if op in ("dismiss", "restore"):
        return {"op": op, "item": form.get("item", "")}
    if op == "priority":
        return {"op": op, "kind": form.get("kind", ""), "priority": int(form.get("priority", ""))}
    if op == "preferences":
        return {"op": op, "review": _review(form)}
    return {"op": op}


def change(link: object, form: dict[str, str]) -> str:
    """Handle an invoice monitor change form and return the notice to show."""
    if form.get("enabled") == "change":
        try:
            body: dict[str, object] = {"enabled": True, "change": _correction(form)}
        except (ValueError, ArithmeticError):
            return "Not saved: check the numbers."
    elif form.get("enabled") == "no":
        body = {"enabled": False}
    elif form.get("enabled") == "yes":
        try:
            horizon, duration = int(form.get("horizon_days", "")), int(form.get("duration_days", ""))
        except ValueError:
            return "Not saved: use whole numbers for days."
        if not 1 <= horizon <= 30 or not 1 <= duration <= 90:  # noqa: PLR2004 - reviewed ranges
            return "Not saved: dates outside the reviewed ranges."
        body = {"enabled": True, "horizon_days": horizon, "duration_days": duration, "zone": form.get("zone", "")[:80]}
        if form.get("follow_up") == "yes":
            try:
                body["review"] = _review(form)
            except (ValueError, ArithmeticError):
                return "Not saved: check the numbers."
    else:
        return "Not saved: explicit approval or stop required."
    post = getattr(link, "post", None)
    return "Saved." if post is not None and post("/v1/invoice-monitor/settings", body) is not None else "Not saved: the Core refused it."


def receipt_reply(reply: dict | None) -> str:
    """Render the receipt for an invoice monitor reply, or an empty string when there is none."""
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
