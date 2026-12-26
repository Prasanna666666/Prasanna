"""The holdings and performance cockpit on the Finance screen (UC-054, FIN-05): the Core's deterministic figures, shown with their dates.

Pure HTML from the Core's answers; nothing is added, converted or priced here. Every figure carries the date it was valued or
measured on. Market prices are never implied: holdings are valued on the owner's supplied date, and connected quotes are shown with
the time each was observed. The cockpit has no form, button or link that trades, moves money or saves anything.
"""

from __future__ import annotations

from collections.abc import Iterable
from html import escape
from typing import Any

FACTS_NOTE = "These figures come only from your own snapshot and the Core's arithmetic. They are not market news, forecasts or advice, and nothing here trades or moves money."
STALE_AFTER_NOTE = "This capture is more than 24 hours old, so its values are not current."


def _text(value: object) -> str:
    return escape("not available" if value is None else str(value), quote=True)


def _pct(bps: object) -> str:
    """A signed percentage from basis points, exact to two decimals; not available for a missing figure."""
    if type(bps) is not int:
        return "not available"
    sign, magnitude = ("-" if bps < 0 else ""), abs(bps)
    return f"{sign}{magnitude // 100}.{magnitude % 100:02d}%"


def _table(heads: tuple[str, ...], rows: Iterable[tuple[object, ...]]) -> str:
    head = "".join(f"<th>{_text(h)}</th>" for h in heads)
    body = "".join("<tr>" + "".join(f"<td>{_text(cell)}</td>" for cell in row) + "</tr>" for row in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _section(title: str, note: str, body: str) -> str:
    return f"<h3>{_text(title)}</h3><p>{_text(note)}</p>{body}"


def _dates(preview: dict[str, Any]) -> str:
    rows: list[tuple[object, ...]] = [("Holdings valued on", preview.get("priced_on"), "your supplied valuation date, not a live price")]
    performance = preview.get("performance")
    if isinstance(performance, dict):
        rows.append(("Performance measured", f"{performance.get('start')} to {performance.get('end')}", "the same dates as the valuations you supplied"))
    fx = preview.get("fx")
    if isinstance(fx, dict):
        rows.append(("Exchange rates as of", fx.get("as_of"), "rates you supplied"))
    return _section("As-of times", FACTS_NOTE, _table(("Figure", "Date", "Basis"), rows))


def _performance(preview: dict[str, Any]) -> str:
    performance = preview.get("performance")
    if not isinstance(performance, dict):
        return ""
    drawdown = preview.get("observed_drawdown") or {}
    worst = f"{_pct(drawdown.get('drop_bps'))} from {drawdown.get('peak')} to {drawdown.get('trough')}" if drawdown.get("peak") is not None else "none observed"
    rows = [
        ("Return, time-weighted", _pct(performance.get("return_bps"))),
        ("Periods reconciled", performance.get("period_count")),
        ("Deposited, minor units", performance.get("deposited_minor")),
        ("Withdrawn, minor units", performance.get("withdrawn_minor")),
        ("Net external flow, minor units", performance.get("net_external_flow_minor")),
        ("Value change excluding flows, minor units", performance.get("value_change_excluding_flows_minor")),
        ("Largest observed drop", worst),
    ]
    note = f"Currency {performance.get('currency')}. Return is compounded over each period between your valuations and external flows."
    return _section("Performance", note, _table(("Measure", "Value"), rows))


def _benchmark(preview: dict[str, Any]) -> str:
    benchmark = preview.get("benchmark")
    if not isinstance(benchmark, dict):
        return ""
    rows = [
        ("Benchmark", benchmark.get("label")),
        ("Benchmark return", _pct(benchmark.get("return_bps"))),
        ("Portfolio minus benchmark", _pct(benchmark.get("portfolio_minus_bps"))),
    ]
    return _section("Benchmark", "Your benchmark levels over the same dates and currency as the performance above.", _table(("Measure", "Value"), rows))


def _concentration(preview: dict[str, Any]) -> str:
    direct = preview.get("concentration")
    if not isinstance(direct, dict):
        return ""
    rows = [
        ("Largest holding", ", ".join(direct.get("largest_instruments") or []) or "none"),
        ("Largest holding share", _pct(direct.get("largest_share_bps"))),
        ("Top five share", _pct(direct.get("top_five_share_bps"))),
        ("Held in more than one account or pie", ", ".join(direct.get("instruments_across_pies") or []) or "none"),
    ]
    return _section("Concentration", "Direct holdings only. Fund constituents are not inferred.", _table(("Measure", "Value"), rows))


def _targets(preview: dict[str, Any]) -> str:
    exposures = [e for e in preview.get("exposures", []) if e.get("target_bps") is not None]
    if not exposures:
        return ""
    rows = [(e["instrument_id"], e["currency"], _pct(e.get("actual_bps")), _pct(e.get("target_bps")), _pct(e.get("difference_bps"))) for e in exposures]
    return _section(
        "Exposure against your target",
        "Shares of each account-and-currency total. Differences are shown only; nothing is rebalanced.",
        _table(("Instrument", "Currency", "Actual share", "Target share", "Difference"), rows),
    )


def _fees(preview: dict[str, Any]) -> str:
    fee = preview.get("fee_scenario")
    if not isinstance(fee, dict):
        return ""
    rows = [
        ("Starting value, minor units", fee.get("starting_minor")),
        ("No fees, minor units", fee.get("no_fee_minor")),
        (f"Current fee {_pct(fee.get('current_fee_bps'))} a year, minor units", fee.get("current_minor")),
        (f"Alternative fee {_pct(fee.get('alternative_fee_bps'))} a year, minor units", fee.get("alternative_minor")),
        ("Alternative minus current, minor units", fee.get("alternative_delta_minor")),
    ]
    note = (
        f"Scenario over {fee.get('years')} years in {fee.get('currency')}: the same gross change of {_pct(fee.get('gross_return_bps'))} a year, "
        "with each plan's fee deducted after it. No deposits, taxes or exchange rates are included. This is a calculation, not a forecast."
    )
    return _section("Fee scenario", note, _table(("Scenario result", "Value"), rows))


def _fx(preview: dict[str, Any]) -> str:
    fx = preview.get("fx")
    if not isinstance(fx, dict):
        return ""
    rows = [(r.get("currency"), r.get("original_minor"), r.get("reporting_minor"), r.get("source")) for r in fx.get("rates", [])]
    note = f"Converted to {fx.get('reporting_currency')} as of {fx.get('as_of')} with {fx.get('rounding')} rounding, using the rates you supplied."
    return _section("Currency", note, _table(("Currency", "Original, minor units", "Reporting, minor units", "Rate source"), rows))


def _overlap(preview: dict[str, Any]) -> str:
    overlap = preview.get("fund_overlap")
    if not isinstance(overlap, dict):
        return ""
    rows = [(r.get("instrument_id"), ", ".join(r.get("fund_ids") or []), _pct(r.get("known_bps"))) for r in overlap.get("rows", [])]
    note = (
        f"Funds are {_pct(overlap.get('fund_value_bps'))} of the portfolio; disclosed holdings cover {_pct(overlap.get('disclosed_value_bps'))}. "
        "Only the holdings you disclosed are counted."
    )
    return _section("Fund overlap", note, _table(("Instrument", "Funds holding it", "Known share of the portfolio"), rows))


def _attribution(preview: dict[str, Any]) -> str:
    attribution = preview.get("attribution")
    if not isinstance(attribution, dict):
        return ""
    rows = [
        ("Retained income, minor units", attribution.get("retained_income_minor")),
        ("Charged fees, minor units", attribution.get("charged_fee_minor")),
        ("Withheld tax, minor units", attribution.get("withheld_tax_minor")),
        ("Net known, minor units", attribution.get("net_known_minor")),
        ("Unattributed change, minor units", attribution.get("unattributed_change_minor")),
    ]
    note = f"{attribution.get('currency')} from {attribution.get('start')} to {attribution.get('end')}, from the events you recorded."
    return _section("Where the change came from", note, _table(("Source", "Value"), rows))


def sections(preview: dict[str, Any]) -> str:
    """The cockpit beyond the account allocation: dates, performance, benchmark, concentration, target gaps, scenarios, FX, overlap, attribution."""
    return "".join(
        part
        for part in (
            _dates(preview),
            _performance(preview),
            _benchmark(preview),
            _concentration(preview),
            _targets(preview),
            _fees(preview),
            _fx(preview),
            _overlap(preview),
            _attribution(preview),
        )
        if part
    )


_CONNECTED_MESSAGES = {
    "not_connected": "No brokerage is connected, so no connected holdings are shown.",
    "not_permitted": "Connected holdings need your Finance permission.",
}


def connected(reply: dict[str, Any] | None) -> str:
    """The connected brokerage holdings the Core reports, with the time of each capture and quote and whether they are stale."""
    status = reply.get("status") if isinstance(reply, dict) else None
    if status != "reported":
        message = _CONNECTED_MESSAGES.get(status, "Connected holdings are not available right now.")
        return _section("Connected holdings", "Read from your connected brokerage through the Core.", f"<p>{_text(message)}</p>")
    rows = [
        (
            i.get("instrument"),
            i.get("currency"),
            i.get("value_minor"),
            _pct(i.get("share_bps")),
            i.get("lots"),
            "no quote" if i.get("unit_price_minor") is None else i.get("unit_price_minor"),
            i.get("price_observed_at") or "not observed",
        )
        for i in reply.get("instruments", [])
    ]
    notes = [f"Captured at {reply.get('captured_at')} with {reply.get('coverage')} coverage."]
    if reply.get("stale"):
        notes.append(STALE_AFTER_NOTE)
    if reply.get("coverage") != "complete":
        notes.append("Coverage is partial, so shares and totals are hidden.")
    notes.append("Quotes are the provider's last observed values at the times shown. Atlas shows no live price.")
    totals = reply.get("totals_by_currency") or {}
    total_rows = [(currency, amount) for currency, amount in totals.items()]
    body = _table(("Instrument", "Currency", "Value, minor units", "Share", "Lots", "Last quote, minor units", "Quote observed at"), rows)
    if total_rows:
        body += _table(("Currency", "Total, minor units"), total_rows)
    return _section("Connected holdings", " ".join(notes), body)
