"""UC-052: bounded, read-only energy workspace. No device action, persistence or connector call here.

Integration: render(report, query, schedule=...) where report is the signed
/v1/home/energy response and query is parse_qs from an already-authorised GET.
The regular Home/Energy route remains solely responsible for obtaining it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from html import escape
from statistics import median
from typing import Any

from atlas_core.energy_analysis import Evidence, Meter, Scenario, Selection, cost_estimate, day_value, decimal_value, report_evidence, select_days
from atlas_core.home_energy import MAX_METERS, EnergyReportError, _instant

ANOMALY_MIN_DAYS = 4

CSS = """
.energy-work{display:grid;gap:12px}
.energy-work form{display:grid;gap:12px}
.energy-work .energy-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,210px),1fr));gap:10px}
.energy-work .meter-card{border:1px solid var(--line);border-radius:var(--radius);background:var(--surface);padding:14px;min-width:0}
.energy-work .meter-card h3{margin:0 0 6px}
.energy-work .meter-card .big{font-size:clamp(1.3rem,3vw,2rem);font-weight:680;line-height:1.2}
.energy-work .meter-card .big small{font-size:.82rem;font-weight:500;display:block}
.energy-work .energy-chart{overflow-x:auto;margin:8px 0}
.energy-work .energy-days{display:flex;align-items:end;gap:4px;min-height:90px;padding:4px 0}
.energy-work .energy-day{display:grid;align-content:end;justify-items:center;gap:3px;min-width:26px;font-size:.72rem}
.energy-work .energy-bar{display:block;width:18px;border-radius:4px 4px 0 0;background:var(--accent);min-height:2px}
.energy-work .energy-gap{display:block;width:18px;height:20px;border:1px dashed var(--muted);text-align:center;color:var(--muted)}
.energy-work fieldset{border:1px solid var(--line);border-radius:var(--radius);padding:12px}
.energy-work .energy-room-members{display:flex;flex-wrap:wrap;gap:8px}
.energy-work label{min-width:0}
.energy-work .energy-note{font-size:.86rem;color:var(--muted)}
"""


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _one(query: Mapping[str, Sequence[str]], key: str, limit: int = 80) -> str:
    values = query.get(key, [])
    if len(values) > 1 or (values and not isinstance(values[0], str)):
        raise EnergyReportError("invalid_filter")
    value = values[0].strip() if values else ""
    if len(value) > limit:
        raise EnergyReportError("invalid_filter")
    return value


def _fmt(number: Decimal) -> str:
    return f"{number.normalize():f}"


def _hours(seconds: int) -> str:
    hours, leftover = divmod(seconds, 3600)
    minutes, seconds = divmod(leftover, 60)
    return f"{hours} h {minutes} min {seconds} s"


def _meter_title(meter: Meter) -> str:
    return "Whole home" if meter.identity == "whole" else meter.identity.removeprefix("device:")


def _option(value: str, label: str, selected: str) -> str:
    return f"<option value='{_e(value)}'{' selected' if value == selected else ''}>{_e(label)}</option>"


def _input(key: str, label: str, value: str, kind: str = "text", attrs: str = "") -> str:
    return f"<label>{_e(label)} <input name='{key}' type='{kind}' value='{_e(value)}' {attrs}></label>"


def _room_rows(room_map: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(room_map, dict) or room_map.get("state") != "ready":
        return []
    return room_map.get("assignments") or []


def _room_controls(evidence: Evidence, room_map: dict[str, Any] | None) -> str:
    if room_map is None:
        return ""
    if room_map.get("state") not in {"ready", "review_required"}:
        if room_map.get("reason") == "changed":
            return "<p role='status'>Room assignments changed while this report was read. Refresh before comparing by room.</p>"
        return "<p role='status'>Saved room assignments unavailable until the bridge reconnects.</p>"
    rows = _room_rows(room_map)
    known = {meter.identity.removeprefix("device:") for meter in evidence.meters[1:]}
    all_devices = sorted(known | {row["device"] for row in rows})
    choices = "".join(_option(device, device if device in known else f"{device} (not in report)", "") for device in all_devices)
    listed = "".join(f"<li>{_e(row['device'])} → {_e(row['room'])} (reviewed {_e(row['reviewed_on'])})</li>" for row in rows)
    held = "<p>The bridge link changed. Previous assignments are held; review new ones explicitly.</p>" if room_map.get("state") == "review_required" else ""
    older = room_map.get("held_assignments") or []
    if older:
        items = "".join(
            f"<li>{_e(row['device'])} → {_e(row['room'])} (reviewed {_e(row['reviewed_on'])}, previous link {_e(row['link_version'][:12])})</li>"
            for row in older
        )
        held += f"<details><summary>Held previous-link labels (not used in analysis)</summary><ul>{items}</ul></details>"
    if not all_devices:
        return held + "<p>No device meter is available to assign to a room.</p>"
    return (
        "<details><summary>Saved rooms · review meter assignments</summary>"
        + held
        + "<p>Choose the meter you recognize and name its room. This saves an owner label, never a heater change or summed room reading.</p>"
        + (f"<ul>{listed}</ul>" if listed else "<p>No room assignments yet.</p>")
        + "<form method='post' action='/house/room-map' aria-label='Review energy meter room assignment'>"
        + f"<input type='hidden' name='revision' value='{_e(room_map['revision'])}'>"
        + f"<input type='hidden' name='review' value='{_e(room_map['review'])}'>"
        + f"<label>Device meter <select name='device'>{choices}</select></label>"
        + "<label>Room <input name='room' maxlength='60' placeholder='Living room'></label>"
        + "<label>Change <select name='op'><option value='assign'>Assign room</option><option value='remove'>Remove assignment</option></select></label>"
        + "<button type='submit' name='reviewed' value='yes'>Save reviewed room assignment</button></form></details>"
    )


def _filters(evidence: Evidence, values: dict[str, str], members: tuple[str, ...], room_map: dict[str, Any] | None) -> str:
    choices = "".join(_option(m.identity, _meter_title(m), values["energy_meter"]) for m in evidence.meters)
    room_choices = ""
    for room in sorted({row["room"] for row in _room_rows(room_map)}, key=str.casefold):
        choices += _option("saved-room:" + room, f"{room} (saved room)", values["energy_meter"])
    if len(evidence.meters) > 1:
        choices += _option("room", "Room (your temporary grouping)", values["energy_meter"])
        ticks = "".join(
            f"<label><input type='checkbox' name='energy_room_device' value='{_e(m.identity)}'"
            f"{' checked' if m.identity in members else ''}> {_e(_meter_title(m))}</label>"
            for m in evidence.meters[1:]
        )
        room_choices = (
            f"<details{' open' if values['energy_meter'] == 'room' else ''}><summary>Group device meters by a room</summary>"
            + _input("energy_room", "Room label (not saved)", values["energy_room"], attrs="maxlength='60'")
            + f"<div class='energy-room-members'>{ticks}</div>"
            + "<p class='energy-note'>Your selection, not the bridge's room assignment. Meters stay separate, never a room total.</p></details>"
        )
    dates = f"min='{evidence.days[0]}' max='{evidence.days[-1]}'"
    return (
        "<form method='get' action='/house' aria-label='Energy analysis filters'>"
        f"<div class='energy-grid'><label>View <select name='energy_meter'>{choices}</select></label>"
        + _input("energy_from", "From (UTC)", values["energy_from"], "date", dates)
        + _input("energy_to", "Through (UTC)", values["energy_to"], "date", dates)
        + "</div>"
        + room_choices
        + _tariff_controls(values)
        + _scenario_controls(values)
        + "<button type='submit'>Update analysis only</button></form>"
    )


def _tariff_controls(values: dict[str, str]) -> str:
    expanded = any(values[key] for key in ("tariff", "compare", "energy_tariff_source", "energy_tariff_date", "energy_tariff_from", "energy_tariff_to"))
    return (
        f"<details{' open' if expanded else ''}><summary>Tariff and source</summary><div class='energy-grid'>"
        + _input("tariff", "EUR/kWh", values["tariff"], attrs="inputmode='decimal' maxlength='10'")
        + _input("energy_tariff_source", "Tariff source / invoice reference", values["energy_tariff_source"], attrs="maxlength='120'")
        + _input("energy_tariff_date", "Source date", values["energy_tariff_date"], "date")
        + _input("energy_tariff_from", "Rate effective from (UTC)", values["energy_tariff_from"], "date")
        + _input("energy_tariff_to", "Rate effective through (UTC)", values["energy_tariff_to"], "date")
        + _input("compare", "Alternative EUR/kWh", values["compare"], attrs="inputmode='decimal' maxlength='10'")
        + "</div><p class='energy-note'>Owner-entered tariff and reference, not independently verified. No fixed charges or live bill.</p></details>"
    )


def _scenario_controls(values: dict[str, str]) -> str:
    expanded = any(values[key] for key in ("energy_watts", "energy_usual", "energy_proposed"))
    return (
        f"<details{' open' if expanded else ''}><summary>Heating schedule what-if (does not change devices)</summary><div class='energy-grid'>"
        + _input("energy_watts", "Assumed rated watts", values["energy_watts"], attrs="inputmode='decimal' maxlength='10'")
        + _input("energy_usual", "Usual equivalent full-power hours/day", values["energy_usual"], attrs="inputmode='decimal' maxlength='10'")
        + _input("energy_proposed", "Proposed equivalent full-power hours/day", values["energy_proposed"], attrs="inputmode='decimal' maxlength='10'")
        + "</div><p class='energy-note'>Simple power × hours assumption, not a prediction of heat demand, cycling or weather. Choose the matching device meter to compare with actual evidence.</p></details>"
    )


def _values(query: Mapping[str, Sequence[str]], evidence: Evidence) -> dict[str, str]:
    keys = (
        "energy_meter",
        "energy_from",
        "energy_to",
        "energy_room",
        "tariff",
        "compare",
        "energy_tariff_source",
        "energy_tariff_date",
        "energy_tariff_from",
        "energy_tariff_to",
        "energy_watts",
        "energy_usual",
        "energy_proposed",
    )
    limits = {"energy_tariff_source": 120, "energy_room": 60, "energy_meter": 80}
    values = {key: _one(query, key, limits.get(key, 40)) for key in keys}
    values["energy_meter"] = values["energy_meter"] or "whole"
    values["energy_from"] = values["energy_from"] or str(evidence.days[0])
    values["energy_to"] = values["energy_to"] or str(evidence.days[-1])
    return values


def _members(query: Mapping[str, Sequence[str]], evidence: Evidence) -> tuple[str, ...]:
    members = tuple(query.get("energy_room_device", []))
    valid = {m.identity for m in evidence.meters[1:]}
    if len(members) > MAX_METERS or any(not isinstance(member, str) or member not in valid for member in members) or len(set(members)) != len(members):
        raise EnergyReportError("invalid_filter")
    return members


def _selected(evidence: Evidence, values: dict[str, str], members: tuple[str, ...], room_map: dict[str, Any] | None) -> tuple[Meter, ...]:
    if values["energy_meter"].startswith("saved-room:"):
        room = values["energy_meter"].removeprefix("saved-room:")
        identities = {f"device:{row['device']}" for row in _room_rows(room_map) if row["room"] == room}
        if not identities:
            raise EnergyReportError("choose_room")
        return tuple(m for m in evidence.meters if m.identity in identities)
    if values["energy_meter"] == "room":
        if not values["energy_room"] or not members:
            raise EnergyReportError("choose_room")
        return tuple(m for m in evidence.meters if m.identity in members)
    picked = tuple(m for m in evidence.meters if m.identity == values["energy_meter"])
    if not picked:
        raise EnergyReportError("unknown_meter")
    return picked


def _chart(selection: Selection) -> str:
    actual = dict(selection.actual)
    most = max(actual.values(), default=0)
    marks = []
    for day in selection.days:
        label = f"{day}: {actual[day]} Wh measured" if day in actual else f"{day}: no complete measured reading"
        if day in actual:
            height = round(actual[day] * 66 / most) if most else 0
            mark = f"<span class='energy-bar' style='height:{height}px' aria-hidden='true'></span>"
        else:
            mark = "<span class='energy-gap' aria-hidden='true'>?</span>"
        marks.append(f"<span class='energy-day' role='img' aria-label='{_e(label)}' title='{_e(label)}'>{mark}<span aria-hidden='true'>{day.day}</span></span>")
    return (
        "<div class='energy-chart'><div class='energy-days'>"
        + "".join(marks)
        + "</div></div><p class='energy-note'>Each bar is a complete measured UTC day. A question mark means the evidence is missing, partial or estimated, not zero.</p>"
    )


def _rate_selection(selection: Selection, values: dict[str, str]) -> Selection:
    first, last = values["energy_tariff_from"], values["energy_tariff_to"]
    if not first and not last:
        return selection
    if not first or not last or day_value(first) > day_value(last):
        raise EnergyReportError("invalid_tariff_period")
    dates = tuple(day for day in selection.days if day_value(first) <= day <= day_value(last))
    return Selection(dates, tuple((day, wh) for day, wh in selection.actual if day in dates), tuple(day for day in selection.missing if day in dates))


def _cost(selection: Selection, values: dict[str, str]) -> str:
    if not selection.actual:
        return "<p>No complete measured day, so the selected-date cost is unknown.</p>"
    if not values["tariff"]:
        return "<p>No tariff entered, so cost is unknown.</p>"
    rate = _rate_selection(selection, values)
    if not rate.actual:
        return "<p>No complete measured dates fall within the entered tariff period, so cost is unavailable.</p>"
    tariff = decimal_value(values["tariff"], "999")
    source = values["energy_tariff_source"]
    stamp = values["energy_tariff_date"]
    reference = _e(source) if source else "no source supplied, assumption only"
    if stamp:
        reference += f" ({_e(day_value(stamp))})"
    result = f"<p>Variable cost estimate: <strong>EUR {cost_estimate(rate.kwh, tariff)}</strong> at EUR {_fmt(tariff)}/kWh. Tariff reference: {reference}. Not a bill.</p>"
    result += f"<p>{len(rate.actual)} of {len(selection.actual)} complete measured date(s) included in cost."
    result += (
        f" Rate period {_e(values['energy_tariff_from'])} to {_e(values['energy_tariff_to'])} (owner-entered).</p>"
        if values["energy_tariff_from"]
        else " No effective period entered; the rate is an assumption over these dates.</p>"
    )
    if values["compare"]:
        other = decimal_value(values["compare"], "999")
        result += f"<p>Alternative tariff assumption EUR {_fmt(other)}/kWh: EUR {cost_estimate(rate.kwh, other)}; same measured dates.</p>"
    return result


def _coverage(meter: Meter) -> str:
    return (
        "<details><summary>Full report window: measurements, estimates and gaps</summary>"
        f"<p>{meter.measured_wh} Wh measured over {_hours(meter.measured_seconds)}. "
        f"{meter.estimated_wh} Wh estimated over {_hours(meter.estimated_seconds)}. "
        f"No reading for {_hours(meter.missing_seconds)}.</p>"
        "<p class='energy-note'>Bridge supplies these totals for the entire report only; no estimated or partial-day quantity is allocated to your dates.</p></details>"
    )


def _anomalies(selection: Selection) -> str:
    if len(selection.actual) < ANOMALY_MIN_DAYS:
        return "<p class='energy-note'>Not enough complete measured dates for an unusual-usage comparison.</p>"
    alerts = []
    for day, wh in selection.actual:
        baseline = median(Decimal(other) for other_day, other in selection.actual if day != other_day)
        if baseline > 0 and Decimal(wh) > baseline * 2:
            alerts.append(f"<li>{day}: {wh} Wh, more than twice the median of the other complete measured dates ({_fmt(baseline)} Wh).</li>")
    if not alerts:
        return "<p class='energy-note'>No unusually high date under the simple comparison rule (over twice the other-date median).</p>"
    return (
        "<details><summary>Unusually high measured usage · review</summary><ul>"
        + "".join(alerts)
        + "</ul><p>Observed comparison only. Weather, occupancy and causes are unknown.</p></details>"
    )


def _card(meter: Meter, selection: Selection, values: dict[str, str]) -> str:
    total = _fmt(selection.kwh) + " kWh" if selection.actual else "Unavailable"
    # Gap dates already have a labelled marker on the chart; do not repeat every one in the source list.
    days = "".join(f"<li>{day}: {wh} Wh measured</li>" for day, wh in selection.actual)
    listed = f"<ul>{days}</ul>" if days else "<p>No complete measured source readings in these dates.</p>"
    gaps = f"<p>{len(selection.missing)} selected date(s) lack complete measurement; see the question marks on the chart.</p>" if selection.missing else ""
    return (
        f"<section class='meter-card'><h3>{_e(_meter_title(meter))}</h3>"
        f"<p class='big'>{total}<small>Complete measured days only • {len(selection.actual)} of {len(selection.days)}</small></p>"
        + _chart(selection)
        + _cost(selection, values)
        + _coverage(meter)
        + _anomalies(selection)
        + f"<details><summary>Dates and source readings</summary>{listed}{gaps}"
        "<p>Source: connected home bridge (read for this view), not a device allocation.</p></details></section>"
    )


def _schedule_status(schedule: dict[str, Any] | None, meter: Meter) -> str:
    if not isinstance(schedule, dict) or schedule.get("state") != "armed" or meter.identity != f"device:{schedule.get('device')}":
        return "<p class='energy-note'>No matching armed schedule evidence in this view.</p>"
    return (
        "<p class='energy-note'>Connected schedule record is armed for this meter; expires "
        f"{_e(schedule.get('expires', 'not reported'))}. An armed schedule is not evidence that a heater consumed energy. Its temperature targets do not establish the heater's actual on-time.</p>"
    )


def _scenario_cost(selection: Selection, scenario: Scenario, values: dict[str, str]) -> str:
    """Compare variable charges over the same observed dates, never claim a bill or savings."""
    if not values["tariff"]:
        return "<p>Cost comparison unavailable until you enter a tariff.</p>"
    rate = _rate_selection(selection, values)
    if not rate.actual:
        return "<p>Cost comparison unavailable: no measured dates in the rate period.</p>"
    usual, proposed = scenario.for_days(len(rate.actual))
    tariff = decimal_value(values["tariff"], "999")
    return (
        f"<p>At the entered tariff: actual EUR {cost_estimate(rate.kwh, tariff)}; "
        f"usual assumption EUR {cost_estimate(usual, tariff)}; proposed assumption EUR {cost_estimate(proposed, tariff)}. "
        f"Variable-charge estimates on {len(rate.actual)} of {len(selection.actual)} measured date(s) only; no fixed charges or verified bill.</p>"
    )


def _scenario_dates(selection: Selection, scenario: Scenario) -> str:
    """Compare both assumptions day by day only where that meter has observed evidence."""
    usual, proposed = scenario.for_days(1)
    actual = dict(selection.actual)
    rows = "".join(
        f"<tr><td>{day}</td><td>{_fmt(Decimal(actual[day]) / 1000)}</td><td>{_fmt(usual)}</td><td>{_fmt(proposed)}</td></tr>"
        if day in actual
        else f"<tr><td>{day}</td><td>Unavailable</td><td colspan='2'>Not compared (no complete measured day)</td></tr>"
        for day in selection.days
    )
    return (
        "<details><summary>Compare each date (kWh)</summary><div class='energy-chart'>"
        "<table><thead><tr><th>Date (UTC)</th><th>Measured</th><th>Usual estimate</th><th>Proposed estimate</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div></details>"
    )


def _scenario(values: dict[str, str], selected: tuple[Meter, ...], days: tuple, schedule: dict[str, Any] | None) -> str:
    numbers = tuple(values[key] for key in ("energy_watts", "energy_usual", "energy_proposed"))
    if not any(numbers):
        return ""
    if not all(numbers):
        raise EnergyReportError("incomplete_scenario")
    scenario = Scenario.parse(*numbers)
    before, after = scenario.for_days(len(days))
    body = (
        "<section class='meter-card'><h3>Schedule scenario · estimate</h3>"
        f"<p>{len(days)} selected day(s), {_fmt(scenario.watts)} W assumed: usual {_fmt(before)} kWh; proposed {_fmt(after)} kWh. "
        f"Assumed difference {_fmt(after - before)} kWh. Not a forecast, heating command or confirmed savings.</p>"
        "<p class='energy-note'>Full-day assumptions over the selected calendar dates, even if the report covers only part of a date. Actual quantities are compared only on complete measured dates below.</p>"
    )
    if len(selected) != 1 or selected[0].identity == "whole" or values["energy_meter"].startswith("saved-room:") or values["energy_meter"] == "room":
        return (
            body
            + "<p>Select one matching device meter for an actual comparison; whole-home and room-group totals are not comparable to one heater.</p></section>"
        )
    meter = selected[0]
    selection = select_days(meter, days)
    body += _schedule_status(schedule, meter)
    if selection.actual:
        comparable_usual, comparable = scenario.for_days(len(selection.actual))
        body += (
            f"<p>Same {len(selection.actual)} complete measured date(s) only: actual {_fmt(selection.kwh)} kWh; "
            f"scenario {_fmt(comparable)} kWh. Usual assumption {_fmt(comparable_usual)} kWh. "
            f"Difference (estimate minus actual) {_fmt(comparable - selection.kwh)} kWh. "
            "Missing days excluded; comparison does not establish cause.</p>"
            + _scenario_cost(selection, scenario, values)
            + _scenario_dates(selection, scenario)
        )
    else:
        body += "<p>No complete measured dates for this device, so the actual comparison is unavailable.</p>"
    return body + "</section>"


def _comfort(report: dict[str, Any], days: tuple) -> str:
    """Selected whole-home comfort observations, never attributed to a device or extrapolated."""
    observations = []
    for row in (report.get("summary") or {}).get("comfort", []):
        try:
            when = _instant(row["observed_at"])
            if when.date() in days:
                observations.append((when, row))
        except (KeyError, EnergyReportError):
            continue
    observations.sort(key=lambda pair: pair[0])
    measured = {when.date() for when, row in observations if row.get("quality") == "measured"}
    recent = observations[-24:]
    entries = "".join(
        f"<li>{_e(when.isoformat())}: {_fmt(Decimal(row['temperature_tenths_c']) / 10)} C, "
        f"humidity {_fmt(Decimal(row['humidity_tenths_percent']) / 10)}% ({_e(row['quality'])})</li>"
        for when, row in recent
    )
    return (
        "<details><summary>Selected-date indoor comfort (whole home)</summary>"
        f"<p>{len(measured)} of {len(days)} selected date(s) have at least one measured observation; not continuous evidence.</p>"
        + (f"<ul>{entries}</ul>" if entries else "<p>No indoor observation in these dates.</p>")
        + (f"<p>{len(observations) - len(recent)} earlier observations are not listed.</p>" if len(observations) > len(recent) else "")
        + "<p>Not assigned to a room or device. Observed values do not establish energy usage.</p></details>"
    )


def render(
    report: dict[str, Any] | None,
    query: Mapping[str, Sequence[str]],
    *,
    schedule: dict[str, Any] | None = None,
    room_map: dict[str, Any] | None = None,
) -> str:
    """Render a GET-only fragment for the current permitted response, safely escaping owner labels and references."""
    try:
        evidence = report_evidence(report)
    except (EnergyReportError, OverflowError):
        evidence = None
    if evidence is None:
        return "<section class='card'><h2>Energy analysis</h2><p role='status'>Energy report unavailable. Reconnect or retry; no previous readings shown.</p></section>"
    try:
        values = _values(query, evidence)
        members = _members(query, evidence)
    except EnergyReportError:
        return "<section class='card'><h2>Energy analysis</h2><p role='alert'>Invalid filter. <a href='/pages/energy'>Reset analysis</a></p></section>"
    head = f"<section class='card wide energy-work'><style>{CSS}</style><h2>Energy analysis</h2><p>Source: connected home bridge, report window {_e(evidence.starts_at)} — {_e(evidence.ends_at)}.</p>"
    controls = _room_controls(evidence, room_map) + _filters(evidence, values, members, room_map)
    try:
        days = evidence.select(values["energy_from"], values["energy_to"])
        for tariff_key in ("tariff", "compare"):
            if values[tariff_key]:
                decimal_value(values[tariff_key], "999")
        if values["energy_tariff_date"]:
            day_value(values["energy_tariff_date"])
        # Validate even if selected data has no complete measurements.
        _rate_selection(Selection(days, (), days), values)
        selected = _selected(evidence, values, members, room_map)
        cards = "".join(_card(meter, select_days(meter, days), values) for meter in selected)
        room = f"<h3>{_e(values['energy_room'])} · your grouping</h3>" if values["energy_meter"] == "room" else ""
        if values["energy_meter"].startswith("saved-room:"):
            label = values["energy_meter"].removeprefix("saved-room:")
            total = sum(row["room"] == label for row in _room_rows(room_map))
            room = f"<h3>{_e(label)} · owner-reviewed room</h3><p>{len(selected)} of {total} mapped meters in this report. Meters stay separate, never a summed room total.</p>"
            if not selected:
                room += "<p>No mapped meter is present in this report, so room evidence is unavailable.</p>"
        scenario = _scenario(values, selected, days, schedule)
    except (EnergyReportError, OverflowError):
        return (
            head
            + controls
            + "<p role='alert'>Check the dates, selected meters, tariff or scenario inputs. No calculation shown for invalid values.</p></section>"
        )
    return head + controls + room + f"<div class='energy-grid'>{cards}</div>" + scenario + _comfort(report or {}, days) + "</section>"
