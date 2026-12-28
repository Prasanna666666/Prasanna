"""A local decision workspace component for Today, with no persistence or actions.

Host integration: GET renders section(), POST to PATH calls section(form, permitted_evidence)
under the existing owner session. Pass a freshly authorised, version-checked evidence catalogue.
Comparison does not retrieve sources, schedule tasks, save decisions, buy, or contact anyone.
The optional owner's note uses the existing signed Memory form, not a separate store.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from decimal import Decimal
from html import escape
from typing import cast
from urllib.parse import urlencode

from atlas_decision_evidence import ADD_FIELD, CATALOGUE_FIELD, REMOVE_FIELD, catalogue_field, picked_link
from atlas_style import field_error, field_error_attributes

from atlas_core.decision_workspace import (
    CURRENCIES,
    MAX_MONTHS,
    MAX_QUANTITY,
    Assumption,
    Choice,
    Evidence,
    Interval,
    Option,
    Outcome,
    Priority,
    outcomes,
    recommend,
)

PATH = "/today/decision"
REMEMBER_PATH = PATH + "/remember"
AMOUNT = re.compile(r"[0-9]{1,7}(?:\.[0-9]{1,2})?")
FIELDS = (("upfront", "One-off cost"), ("monthly", "Monthly cost"), ("time", "Hours per month"))
OPTIONS = (1, 2, 3)
RANGE_PARTS = 2


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _amount(raw: str) -> int:
    if not AMOUNT.fullmatch(raw.strip()):
        raise ValueError("Enter a decimal amount or a range such as 100..150")
    result = int(Decimal(raw.strip()) * 100)
    if result > MAX_QUANTITY:
        raise ValueError("Amount exceeds workspace limit")
    return result


def _interval(raw: str) -> Interval | None:
    raw = raw.strip()
    if not raw:
        return None
    parts = raw.split("..")
    if len(parts) == 1:
        low = high = _amount(parts[0])
    elif len(parts) == RANGE_PARTS:
        low, high = map(_amount, parts)
    else:
        raise ValueError("Enter one amount or a range using ..")
    return Interval(low, high)


def _selected_evidence(ref: str, catalogue: Mapping[str, Evidence], metric: str, currency: str) -> Evidence | None:
    if not ref:
        return None
    item = catalogue.get(ref)
    if item is None or item.metric != metric or item.currency != (None if metric == "time" else currency):
        raise ValueError("A selected source is unavailable or does not match this amount")
    return item


def _assumption(form: Mapping[str, str], key: str, catalogue: Mapping[str, Evidence], metric: str, currency: str) -> Assumption:
    stated = _interval(form.get(key, ""))
    item = _selected_evidence(form.get(key + "_source", ""), catalogue, metric, currency)
    if item is None:
        return Assumption(stated)
    if stated is None or stated == item.interval:
        return Assumption(item.interval, item)
    # A changed figure is an owner assumption, never a factual claim attributed to the old evidence.
    return Assumption(stated)


def _option(form: Mapping[str, str], index: int, catalogue: Mapping[str, Evidence], currency: str) -> Option | None:
    name = form.get(f"name{index}", "").strip()
    if not name:
        if any(form.get(f"{field}{index}", "").strip() or form.get(f"{field}{index}_source", "") for field, _ in FIELDS):
            raise ValueError("Give every option with an amount a name")
        return None
    values = [_assumption(form, f"{field}{index}", catalogue, field, currency) for field, _ in FIELDS]
    return Option(name, values[0], values[1], values[2])


class _FieldError(ValueError):
    """A ValueError that belongs to one input, so the page can tie its message to that input."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field


def request_from_form(form: Mapping[str, str], evidence: Sequence[Evidence] = ()) -> Choice:
    """The form contains owner drafts and opaque references; only the host-supplied catalogue resolves facts."""
    raw_months = form.get("months", "")
    if not re.fullmatch(r"[0-9]{1,3}", raw_months):
        raise _FieldError("months", "Enter the number of months")
    currency = form.get("currency", "")
    catalogue = {item.ref: item for item in evidence}
    if len(catalogue) != len(evidence):
        raise ValueError("Source references are ambiguous; refresh the permitted sources")
    opts = tuple(option for index in OPTIONS if (option := _option(form, index, catalogue, currency)) is not None)
    priority = form.get("priority")
    if priority not in ("cost", "time"):
        raise _FieldError("priority", "Select what matters most")
    return Choice(form.get("title", "").strip(), int(raw_months), currency, cast(Priority, priority), opts)


def _select(name: str, selected: str, choices: Sequence[tuple[str, str]], attrs: str = "") -> str:
    return (
        f"<select name='{_e(name)}'{attrs}>"
        + "".join(f"<option value='{_e(value)}'{' selected' if value == selected else ''}>{_e(label)}</option>" for value, label in choices)
        + "</select>"
    )


def _input(form: Mapping[str, str], key: str, label: str) -> str:
    return f"<label>{_e(label)} <input name='{_e(key)}' value='{_e(form.get(key, ''))}' maxlength='28' placeholder='0 or 100..150' inputmode='decimal'></label>"


def _field(form: Mapping[str, str], key: str, metric: str, label: str, evidence: Sequence[Evidence]) -> str:
    available = [
        (item.ref, f"{item.label} · {_quantity(item.interval, item.currency or 'h')} · {item.as_of} · citation {item.citation_index + 1} ({item.task_id[-8:]})")
        for item in evidence
        if item.metric == metric
    ]
    select = ""
    selected_ref = form.get(key + "_source", "")
    if selected_ref and not any(ref == selected_ref for ref, _ in available):
        available.append((selected_ref, "Previously selected source unavailable — review or clear"))
    if available or selected_ref:
        select = (
            "<label>Permitted source (optional) "
            + _select(key + "_source", form.get(key + "_source", ""), [("", "No source — my assumption"), *available])
            + "</label>"
        )
    return "<div>" + _input(form, key, label) + select + "</div>"


def _editor(form: Mapping[str, str], index: int, evidence: Sequence[Evidence]) -> str:
    name = f"name{index}"
    title = form.get(name, "").strip() or f"Option {index}" + (" (optional)" if index == OPTIONS[-1] else "")
    return (
        f"<fieldset class='card'><legend>{_e(title)}</legend><label>Name <input name='{name}' value='{_e(form.get(name, ''))}' maxlength='80'></label>"
        + "".join(_field(form, f"{metric}{index}", metric, label, evidence) for metric, label in FIELDS)
        + "</fieldset>"
    )


def _third_option(form: Mapping[str, str], evidence: Sequence[Evidence]) -> str:
    has_values = any(form.get(key, "").strip() for key in ("name3", *(f"{metric}3{suffix}" for metric, _ in FIELDS for suffix in ("", "_source"))))
    return f"<details{' open' if has_values else ''}><summary>Add a third option</summary>{_editor(form, OPTIONS[-1], evidence)}</details>"


def _source_controls(keys: tuple[str, ...]) -> str:
    if not keys:
        return ""
    rows = []
    for key in keys:
        task, index, version = key.split(".")
        href = "/source?" + urlencode({"task": task, "n": index})
        label = f"Citation {int(index) + 1} ({task[-8:]}) · {version[:12]}"
        rows.append(
            f"<li><a href='{_e(href)}' target='_blank' rel='noopener noreferrer'>{_e(label)}</a> "
            f"<button type='submit' name='{REMOVE_FIELD}' value='{_e(key)}'>Remove this source</button></li>"
        )
    return (
        "<details><summary>Selected sources</summary><p>Only removal here drops a selected source; other edits do not.</p><ul>"
        + "".join(rows)
        + "</ul></details>"
    )


def _form(form: Mapping[str, str], evidence: Sequence[Evidence], picked_keys: tuple[str, ...], field_errors: Mapping[str, str] | None = None) -> str:
    errors = field_errors or {}
    months_error = errors.get("months", "")
    priority_error = errors.get("priority", "")
    raw_link = form.get(ADD_FIELD, "")
    retry_link = raw_link[:512] if raw_link and picked_link(raw_link) is None else ""
    return (
        f"<form method='post' action='{PATH}'>"
        f"<input type='hidden' name='{CATALOGUE_FIELD}' value='{_e(','.join(picked_keys))}'>"
        f"<div class='card'><label>Decision <input name='title' value='{_e(form.get('title', ''))}' maxlength='120' "
        "placeholder='What am I choosing?'></label>"
        f"<label>Time horizon (months) <input name='months' type='number' min='1' max='{MAX_MONTHS}' value='{_e(form.get('months', ''))}'"
        f"{field_error_attributes('months-error') if months_error else ''}></label>"
        + (field_error("months-error", months_error) if months_error else "")
        + "<label>Currency "
        + _select("currency", form.get("currency", ""), [("", "Choose currency"), *((c, c) for c in sorted(CURRENCIES))])
        + "</label>"
        "<label>What matters most? "
        + _select(
            "priority",
            form.get("priority", ""),
            [("", "Choose priority"), ("cost", "Spend less money"), ("time", "Spend less time")],
            field_error_attributes("priority-error") if priority_error else "",
        )
        + "</label>"
        + (field_error("priority-error", priority_error) if priority_error else "")
        + "</div>"
        "<p class='muted'>Use amounts in the selected currency and hours, not cents. Enter 0 only for a known zero; leave unknowns blank. "
        "Enter a range with two dots (100..150). Choose an available source and leave the amount blank to use its value. Editing a sourced amount makes it your assumption.</p>"
        "<div class='tiles'>"
        + "".join(_editor(form, n, evidence) for n in OPTIONS[:-1])
        + "</div>"
        + _third_option(form, evidence)
        + _source_controls(picked_keys)
        + "<details><summary>Add another checked source</summary>"
        "<p>Open the source of another answer in a new tab. Copy its ‘Use this source in a decision comparison’ link here. "
        "Your existing comparison stays in place. Atlas rechecks the exact citation; it does not open the link.</p>"
        f"<label>Atlas source link <input name='{ADD_FIELD}' maxlength='512' value='{_e(retry_link)}'></label>"
        "<button type='submit'>Add source</button></details>" + _hidden_review_note(form) + "<button type='submit'>Compare scenarios</button></form>"
    )


def _quantity(interval: Interval | None, unit: str) -> str:
    if interval is None:
        return "Unknown"
    lower = f"{Decimal(interval.low).scaleb(-2):.2f}"
    upper = f"{Decimal(interval.high).scaleb(-2):.2f}"
    return f"{lower} {unit}" if lower == upper else f"{lower}–{upper} {unit}"


def _provenance(estimate: Assumption, unit: str) -> str:
    if estimate.interval is None:
        return "Unknown; not included as zero"
    value = _e(_quantity(estimate.interval, unit))
    if estimate.evidence is None:
        return f"{value} <small>Owner assumption, not independently verified</small>"
    item = estimate.evidence
    href = "/source?" + urlencode({"task": item.task_id, "n": item.citation_index})
    return f"{value} <small>Source: {_e(item.label)} · {_e(item.as_of)}. <a href='{_e(href)}'>Show source</a></small>"


def _result_card(outcome: Outcome, currency: str) -> str:
    option = outcome.option
    estimates = (
        (_provenance(option.upfront, currency), "One-off"),
        (_provenance(option.monthly, currency), "Monthly"),
        (_provenance(option.time, "h"), "Monthly time"),
    )
    return (
        f"<article class='card'><h3>{_e(option.name)}</h3><dl><dt>Total cost</dt><dd><strong>{_e(_quantity(outcome.total_cost, currency))}</strong></dd>"
        f"<dt>Total time</dt><dd><strong>{_e(_quantity(outcome.total_time, 'h'))}</strong></dd>"
        + "".join(f"<dt>{label}</dt><dd>{value}</dd>" for value, label in estimates)
        + "</dl></article>"
    )


def _visual(results: tuple[Outcome, ...], currency: str, priority: Priority) -> str:
    costs = priority == "cost"
    unit = currency if costs else "h"
    title = "Cost comparison" if costs else "Time comparison"
    ranges = [outcome.total_cost if costs else outcome.total_time for outcome in results]
    maximum = max((value.high for value in ranges if value is not None), default=0) or 1
    rows = []
    for row, interval in zip(results, ranges, strict=True):
        label = f"{_e(row.option.name)}: {_e(_quantity(interval, unit))}"
        if interval is None:
            rows.append(f"<li>{label}</li>")
        else:
            width = interval.high * 100 // maximum
            rows.append(f"<li><span>{label}</span> <meter min='0' max='100' value='{width}' aria-label='{label}'>{width}% of highest upper bound</meter></li>")
    return (
        f"<div class='card'><h3>{title}</h3><p>Bar length shows the upper stated amount, relative to the highest upper bound. Ranges remain visible.</p><ul>"
        + "".join(rows)
        + "</ul></div>"
    )


def _results(choice: Choice, form: Mapping[str, str], evidence: Sequence[Evidence], allow_save: bool) -> str:
    results = outcomes(choice)
    recommendation = recommend(choice, results)
    heading = "Consider " + recommendation.winner if recommendation.winner is not None else "Compare before deciding"
    return (
        f"<section aria-label='Decision outcome'><h2>{_e(choice.title)} · {choice.months} months</h2>"
        f"<div class='card'><h3>{_e(heading)}</h3><p>{_e(recommendation.reason)}</p><p>Recommendation follows your stated priority only. "
        "Cost = one-off + monthly × months; time = monthly hours × months. No inflation, interest, exchange rates or missing costs are inferred.</p></div>"
        "<div class='tiles'>"
        + "".join(_result_card(outcome, choice.currency) for outcome in results)
        + "</div>"
        + _visual(results, choice.currency, choice.priority)
        + (_retention(choice, form, evidence) if allow_save else "")
        + "</section>"
    )


def _hidden(name: str, value: str) -> str:
    return f"<input type='hidden' name='{_e(name)}' value='{_e(value)}'>"


def _hidden_review_note(form: Mapping[str, str]) -> str:
    # Preserve the owner's unsaved note across an explicit retry of the comparison.
    return _hidden("review_note", form.get("text", form.get("review_note", ""))[:2000]) + _hidden(
        "review_expiry", form.get("expires", form.get("review_expiry", ""))[:48]
    )


def _review_fields(form: Mapping[str, str], evidence: Sequence[Evidence]) -> str:
    keys = (
        "title",
        "months",
        "currency",
        "priority",
        *(f"name{n}" for n in OPTIONS),
        *(f"{metric}{n}{suffix}" for n in OPTIONS for metric, _ in FIELDS for suffix in ("", "_source")),
    )
    return _hidden("review_" + CATALOGUE_FIELD, catalogue_field(evidence)) + "".join(_hidden("review_" + key, form.get(key, "")) for key in keys)


def _retention(choice: Choice, form: Mapping[str, str], evidence: Sequence[Evidence]) -> str:
    """A separate explicit owner statement, reviewed by writing it, then saved using Memory's normal route.

    No comparison, recommendation, source text or hypothetical financial figure is retained automatically.
    """
    return (
        "<details class='card'><summary>Remember my decision (optional)</summary>"
        "<p>Record the option you chose and your reasons in your own words. This is your note, not a verified source fact. "
        "Atlas saves no comparison figures or recommendation automatically. Later answers may use your saved note. "
        "Keep it until you delete it, or set an expiry below. You can correct or delete it in Memory.</p>"
        f"<form method='post' action='{REMEMBER_PATH}'>" + _review_fields(form, evidence) + f"<input type='hidden' name='topic' value='{_e(choice.title)}'>"
        "<input type='hidden' name='category' value='life_context'>"
        "<input type='hidden' name='confidence' value='confirmed'>"
        "<label>My decision and reasons <textarea name='text' rows='4' maxlength='2000' required "
        f"placeholder='I chose… because…'>{_e(form.get('text', form.get('review_note', ''))[:2000])}</textarea></label>"
        f"<label>Expiry (optional) <input name='expires' type='datetime-local' value='{_e(form.get('expires', form.get('review_expiry', ''))[:48])}'></label>"
        "<button type='submit'>Save my decision to Memory</button></form></details>"
    )


def section(
    form: Mapping[str, str] | None = None,
    evidence: Sequence[Evidence] = (),
    *,
    allow_save: bool = True,
    picked_keys: tuple[str, ...] | None = None,
    figures: bool = True,
) -> str:
    """The full interactive component; host calls only within an authorised local owner session.

    ``figures=False`` (UC-056) is set whenever any selected source is unavailable: no computed figure is shown
    beside an incomplete source set, only the reason and the editable form so the owner can review or remove it.
    """
    result = ""
    field_errors: dict[str, str] = {}
    if picked_keys is None:
        picked_keys = tuple(key for key in catalogue_field(evidence).split(",") if key)
    availability = (
        "Only selected, matching source values are evidence."
        if evidence
        else "No permitted evidence was supplied to this comparison. Enter your own assumptions; no figures will be presented as sourced facts."
    )
    if form is not None and not figures:
        result = "<p role='status'>No figures are shown while a selected source is unavailable. Review or remove that source, then compare again.</p>"
    elif form is not None:
        try:
            result = _results(request_from_form(form, evidence), form, evidence, allow_save)
        except _FieldError as exc:
            field_errors[exc.field] = str(exc)
        except ValueError as exc:
            result = f"<p role='alert'>{_e(exc)}</p>"
    if not allow_save and form is not None and form.get("text", form.get("review_note", "")):
        result += "<p role='status'>Your unsaved note is kept. Review the sources, compare again, then decide whether to save.</p>"
    return (
        "<section aria-label='Decision workspace'><h1>Compare a decision</h1><p>Explore what changes when you change an assumption. "
        "Nothing is saved or committed by comparing. Use only amounts you can review; this is not investment or lending advice.</p>"
        + f"<p>{_e(availability)}</p>"
        + result
        + _form(form or {}, evidence, picked_keys, field_errors)
        + "</section>"
    )


def page(
    form: Mapping[str, str] | None = None,
    evidence: Sequence[Evidence] = (),
    notice: str = "",
    *,
    picked_keys: tuple[str, ...] | None = None,
    figures: bool = True,
    prepared: str = "",
) -> bytes:
    """Contextual Today comparison, not another navigation destination."""
    from atlas_shell import close_shell, open_shell
    from atlas_style import CSS

    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas decision comparison</title><style>"
        + CSS
        + "</style></head><body>"
        + open_shell("today")
        + "<p><a href='/pages/today'>Back to Today</a></p>"
        + prepared  # the escaped evidence line of a comparison Today prepared
        + (f"<p role='alert'>{_e(notice)}</p>" if notice else "")
        + section(form, evidence, allow_save=not bool(notice), picked_keys=picked_keys, figures=figures)
        + close_shell()
        + "</body></html>"
    ).encode()
