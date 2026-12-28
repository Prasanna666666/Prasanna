"""Today / Life Rewind (UC-057). Read-only view for a bounded, authorised evidence selection.

The host passes the source loader and original reader; this module owns no
filesystem, connector, model, route registration or permission authority.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import date
from html import escape
from urllib.parse import parse_qsl, urlencode

from atlas_decision_evidence import SelectedCitation
from atlas_shell import close_shell, open_shell
from atlas_style import CSS

from atlas_core.life_rewind import (
    DOMAIN_LABELS,
    DOMAINS,
    Comparison,
    Event,
    EvidenceRef,
    Interval,
    Observation,
    OriginalEvidence,
    Snapshot,
    compare,
    open_original,
)

ROUTE = "/today/rewind"
SOURCE_ROUTE = f"{ROUTE}/source"
FILE_ROUTE = f"{ROUTE}/file"  # the stored original file behind one selected item
FILE_DOMAINS = ("documents", "photos")
ATTACHED_DOMAINS = ("finance", "travel")  # UC-057: records whose stored original is a document the owner attached
ATTACH_ROUTE = f"{ROUTE}/document"
DEFAULT_OFF = ("health",)  # sensitive: read only when the owner ticks it
SOURCE_KEY_LENGTH = 64
LABELS = DOMAIN_LABELS
COVERAGE = {"complete": "Supplied selection read", "partial": "Partial selection", "unavailable": "Unavailable", "not_allowed": "Not allowed"}
SourceLoader = Callable[[tuple[str, ...], Interval, Interval], Iterable[Snapshot]]
PAGE_CSS = """
.rewind-select{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,230px),1fr));gap:16px}
.rewind-select fieldset{margin:0;border:1px solid var(--line);border-radius:var(--radius);padding:12px}
.rewind-select input[type=date]{display:block;width:100%;margin:4px 0 10px}
.rewind-controls{display:flex;align-items:end;gap:12px;flex-wrap:wrap;margin:15px 0}
.rewind-domains{display:flex;gap:12px;flex-wrap:wrap}
.rewind-columns{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,310px),1fr));gap:18px}
.rewind-period{min-width:0}
.rewind-events{list-style:none;padding-left:13px;border-left:2px solid var(--line)}
.rewind-event{position:relative;margin:0 0 16px;padding:12px 14px;background:var(--surface);border:1px solid var(--line);border-radius:var(--radius)}
.rewind-event:before{content:'';position:absolute;left:-20px;top:20px;width:10px;height:10px;background:var(--ink);border:2px solid var(--surface);border-radius:50%}
.rewind-event ul{margin:6px 0;padding-left:18px}
.rewind-event li{margin:4px 0;overflow-wrap:anywhere}
.rewind-event h3{margin:0}
.rewind-tag{display:inline-block;font-size:.82rem;padding:3px 8px;border:1px solid var(--line);border-radius:12px;margin:4px 5px 4px 0}
.rewind-count{font-size:2rem;font-weight:650;line-height:1.1;margin:.3rem 0}
.rewind-coverage{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0}
.rewind-coverage span{padding:7px 10px;border:1px solid var(--line);border-radius:10px}
"""


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _shell(body: str, title: str = "Life Rewind") -> bytes:
    head = "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
    return (
        head
        + f"<title>Atlas · {_e(title)}</title><style>"
        + CSS
        + PAGE_CSS
        + "</style></head><body>"
        + open_shell("today")
        + body
        + close_shell()
        + "</body></html>"
    ).encode()


def _date_field(name: str, label: str, values: Mapping[str, str], *, required: bool = True) -> str:
    return f"<label>{_e(label)} <input type='date' name='{name}' value='{_e(values.get(name, ''))}'{' required' if required else ''}></label>"


def _document_fields(values: Mapping[str, str]) -> dict[str, str]:
    chosen = SelectedCitation.from_fields(values.get("task", ""), values.get("n", ""), values.get("version", ""))
    return {"task": chosen.task_id, "n": str(chosen.index), "version": chosen.version} if chosen is not None else {}


def _controls(values: Mapping[str, str]) -> str:
    chosen = tuple(d for d in DOMAINS if values.get(d) == "1") if "compare" in values else tuple(d for d in DOMAINS if d not in DEFAULT_OFF)
    toggles = "".join(
        f"<label><input type='checkbox' name='{domain}' value='1'{' checked' if domain in chosen else ''}> {LABELS[domain]}</label>" for domain in DOMAINS
    )
    periods = "".join(
        f"<fieldset><legend>{label}</legend>{_date_field(prefix + '_from', 'From', values)}{_date_field(prefix + '_to', 'To', values)}</fieldset>"
        for prefix, label in (("a", "First period"), ("b", "Second period"))
    )
    document = _document_fields(values)
    hidden = "".join(f"<input type='hidden' name='{key}' value='{_e(value)}'>" for key, value in document.items())
    note = (
        "One checked answer citation selected (rechecked on comparison)."
        if document
        else "For Documents, open a checked document source from a prior answer and choose Use this checked document in Life Rewind."
    )
    return (
        f"<form method='get' action='{ROUTE}' class='card'><input type='hidden' name='compare' value='1'>{hidden}"
        f"<p class='muted'>{note} Photos use saved metadata; the other sources use saved records.</p>"
        f"<div class='rewind-select'>{periods}</div><div class='rewind-controls'><div><strong>Sources</strong><div class='rewind-domains'>{toggles}</div></div>"
        f"{_date_field('through', 'Show events through (optional)', values, required=False)}"
        "<button class='btn' type='submit'>Compare timeline</button></div></form>"
    )


def _evidence(observation: Observation, selected: Mapping[str, str]) -> str:
    ref = observation.evidence
    label = "Open original evidence" if ref.kind == "original" else "Open recorded evidence"
    version_label = "Version" if ref.kind == "original" else "Record view"
    query = _e(urlencode({"key": ref.key, **selected}))
    return (
        f"<li><span class='rewind-tag'>{LABELS[ref.domain]}</span> {_e(observation.title)} "
        f"<a href='{SOURCE_ROUTE}?{query}'>{label}</a> "
        f"<small>{version_label} {_e(ref.version[:12])} · {_e(ref.locator)} · {_e(observation.day or 'Date unknown')}</small></li>"
    )


def _event(event: Event, selected: Mapping[str, str]) -> str:
    headline = event.current[0].title if len(event.current) == 1 else "Linked evidence"
    status = {
        "conflict": "Conflicting dates — not placed in either period",
        "unknown": "Date unknown — not placed in either period",
        "some_dates_unknown": "Some supporting sources do not state a date",
        "dated": "",
    }[event.status]
    timeline_date = event.day or " / ".join(str(d) for d in event.dates) or "Undated"
    details = (
        f"<details><summary>Earlier record revisions ({len(event.earlier)}) — not separate life changes</summary>"
        f"<ul>{''.join(_evidence(o, selected) for o in event.earlier)}</ul></details>"
        if event.earlier
        else ""
    )
    revised = [o.revision for o in event.current if o.revision > 1]
    if revised and not event.earlier:
        details += "<p class='muted'>Current saved revision is newer; earlier date or content was not observed. It does not establish another life event or prove what was corrected.</p>"
    return (
        f"<li class='rewind-event'><small>{_e(timeline_date)}</small><h3>{_e(headline)}</h3>"
        + (f"<p class='muted'>{_e(status)}</p>" if status else "")
        + f"<ul>{''.join(_evidence(o, selected) for o in event.current)}</ul>{details}</li>"
    )


def _period(label: str, interval: Interval, events: tuple[Event, ...], total: int, selected: Mapping[str, str]) -> str:
    hidden = total - len(events)
    message = f"<p>{hidden} more in this period, outside the selected focus or display limit.</p>" if hidden else ""
    timeline = "".join(_event(event, selected) for event in events)
    return (
        f"<section class='rewind-period'><h2>{label}</h2><p>{interval.start} – {interval.end}</p>"
        f"<p class='rewind-count'>{total}</p><p>Distinct dated events in the supplied selection</p>"
        + (f"<ol class='rewind-events'>{timeline}</ol>" if timeline else "<p>No dated events shown in this interval.</p>")
        + message
        + "</section>"
    )


def _result(report: Comparison, values: Mapping[str, str]) -> str:
    selected = {
        "compare": "1",
        "a_from": str(report.first.start),
        "a_to": str(report.first.end),
        "b_from": str(report.second.start),
        "b_to": str(report.second.end),
        **dict.fromkeys(report.filtered_domains, "1"),
        **(_document_fields(values) if "documents" in report.filtered_domains else {}),
    }
    coverage = "".join(f"<span>{_e(LABELS[d])} · {COVERAGE[s]}</span>" for d, s in report.coverage)
    notes = "".join(f"<li><strong>{_e(LABELS[d])}:</strong> {_e(note)}</li>" for d, note in report.coverage_notes)
    unresolved = "".join(_event(event, selected) for event in report.unresolved)
    rest = report.unresolved_total - len(report.unresolved)
    focus = f" Timeline shown through {report.through}; counts use both full periods." if report.through else ""
    return (
        f"<div class='rewind-coverage' aria-label='Source coverage'>{coverage}</div>"
        + (f"<ul class='muted' aria-label='Source coverage details'>{notes}</ul>" if notes else "")
        + "<p class='muted'>Counts describe only the supplied authorised evidence, not everything in your life."
        f" Linked records are counted once; corrections are not new events. No causal connection is inferred.{focus}</p>"
        "<div class='rewind-columns'>"
        + _period("First period", report.first, report.first_events, report.first_total, selected)
        + _period("Second period", report.second, report.second_events, report.second_total, selected)
        + "</div>"
        + (
            f"<section><h2>Unresolved dates · {report.unresolved_total}</h2><p>These are not counted in either period.</p>"
            f"<ol class='rewind-events'>{unresolved}</ol>" + (f"<p>{rest} more unresolved events not shown.</p>" if rest else "") + "</section>"
            if report.unresolved_total
            else ""
        )
    )


def _selection(values: Mapping[str, str]) -> tuple[Interval, Interval, tuple[str, ...], date | None]:
    first = Interval(date.fromisoformat(values.get("a_from", "")), date.fromisoformat(values.get("a_to", "")))
    second = Interval(date.fromisoformat(values.get("b_from", "")), date.fromisoformat(values.get("b_to", "")))
    domains = tuple(d for d in DOMAINS if values.get(d) == "1")
    through = date.fromisoformat(values["through"]) if values.get("through") else None
    # Validate range/filter before the host makes any read.
    compare((), first, second, domains=domains, through=through)
    return first, second, domains, through


def page(values: Mapping[str, str], loader: SourceLoader) -> bytes:
    """Normal GET entry point. Merely opening Today / Life Rewind reads no sources."""
    head = (
        "<div class='content-head'><p><a href='/pages/today'>Today</a> / Life Rewind</p>"
        "<h1>What changed?</h1><p class='lead'>Compare two periods of your life using the evidence you choose to include.</p></div>"
    )
    controls = _controls(values)
    if values.get("compare") != "1":
        return _shell(head + controls + "<p>Choose two periods to begin. No sources have been read.</p>")
    try:
        first, second, domains, through = _selection(values)
    except ValueError:
        return _shell(
            head + controls + "<p role='alert'>Choose two valid, non-overlapping date ranges, at least one source, and a focus within the comparison.</p>"
        )
    try:
        snapshots = loader(domains, first, second)
        report = compare(snapshots, first, second, domains=domains, through=through)
    except OSError:
        return _shell(head + controls + "<p role='alert'>The currently selected sources could not be read.</p>")
    except ValueError:
        return _shell(
            head + controls + "<p role='alert'>The source selection is incomplete or exceeds the comparison limit. Narrow the selection and try again.</p>"
        )
    return _shell(head + controls + _result(report, values))


def _attached(ref: EvidenceRef, file_query: str) -> str:
    """Open or remove the record's attached document, and attach the one behind the answer citation this page was reached with."""
    values = dict(parse_qsl(file_query))

    def button(action: str, label: str) -> str:
        fields = {"action": action, "domain": ref.domain, "record_id": ref.source_id}
        if action == "attach":
            fields |= {"task": values["task"], "n": values["n"], "version": values["version"]}
        hidden = "".join(f"<input type='hidden' name='{_e(name)}' value='{_e(value)}'>" for name, value in fields.items())
        return f"<form method='post' action='{ATTACH_ROUTE}' class='inline'>{hidden}<button type='submit'>{label}</button></form>"

    attach = button("attach", "Attach the cited document to this record") if all(values.get(name) for name in ("task", "n", "version")) else ""
    how = "" if attach else "<br><small>To attach a document, ask about it and open Life Rewind from that answer's citation.</small>"
    return (
        f"<p><a class='btn' href='{_e(f'{FILE_ROUTE}?{file_query}')}'>Open the attached document</a></p>"
        + attach
        + button("remove", "Remove the attached document")
        + how
    )


def attach_result(state: str | None) -> bytes:
    words = {
        "attached": "The document is attached to this record.",
        "removed": "The record has no attached document now.",
    }.get(state or "", "Nothing was changed: the document or the record changed, or is not permitted now.")
    head = f"<div class='content-head'><p><a href='{ROUTE}'>Life Rewind</a></p><h1>Attached document</h1></div>"
    return _shell(head + f"<p role='status'>{words}</p>", "Attached document")


def source_page(snapshots: Iterable[Snapshot], key: str, reader: Callable[[EvidenceRef], OriginalEvidence | None], *, file_query: str = "") -> bytes:
    """Open exact original evidence only from the host's currently authorised selection."""
    head = f"<div class='content-head'><p><a href='{ROUTE}'>Life Rewind</a></p><h1>Original evidence</h1></div>"
    try:
        original = open_original(snapshots, key, reader)
    except (OSError, ValueError):
        original = None
    if original is None:
        return _shell(head + "<p role='alert'>This evidence is unavailable, changed, or no longer permitted.</p>", "Original evidence")
    ref = original.ref
    label = "Version" if ref.kind == "original" else "Record view"
    if ref.kind == "original" and ref.domain == "documents":
        head += "<p>This is the exact current checked passage from the selected answer citation, not the entire document.</p>"
    if ref.kind == "record_view":
        head = (
            head.replace("<h1>Original evidence</h1>", "<h1>Recorded evidence</h1>")
            + "<p>This is the verified current Atlas record view, not an original document or receipt.</p>"
        )
    if file_query and ref.domain in FILE_DOMAINS:
        link = _e(f"{FILE_ROUTE}?{file_query}")
        head += f"<p><a class='btn' href='{link}'>Open the stored file</a><br><small>The file is checked against this record before it is opened.</small></p>"
    if file_query and ref.domain in ATTACHED_DOMAINS:
        head += _attached(ref, file_query)
    return _shell(
        head + f"<section class='card'><h2>{_e(original.title)}</h2><p>{LABELS[ref.domain]} · {label} {_e(ref.version)} · {_e(ref.locator)}</p>"
        f"<p class='quote' style='white-space:pre-wrap'>{_e(original.excerpt)}</p></section>",
        "Original evidence",
    )


def _selected_snapshots(values: Mapping[str, str], loader: SourceLoader) -> tuple[Iterable[Snapshot], str]:
    """The explicit bounded selection a link names, re-loaded now; empty when the link is not valid."""
    key = values.get("key", "")
    if len(key) != SOURCE_KEY_LENGTH or any(c not in "0123456789abcdef" for c in key) or values.get("compare") != "1":
        return (), ""
    try:
        first, second, domains, _ = _selection(values)
        return tuple(loader(domains, first, second)), key
    except (OSError, ValueError):
        return (), ""


def source_page_for_selection(values: Mapping[str, str], loader: SourceLoader, reader: Callable[[EvidenceRef], OriginalEvidence | None]) -> bytes:
    """Normal source-link request: re-load the explicit bounded selection, never retain a personal snapshot."""
    snapshots, key = _selected_snapshots(values, loader)
    return source_page(snapshots, key, reader, file_query=urlencode(dict(values)))


def original_for_selection(
    values: Mapping[str, str], loader: SourceLoader, reader: Callable[[EvidenceRef], OriginalEvidence | None]
) -> OriginalEvidence | None:
    """The currently permitted item a file link names, or None."""
    snapshots, key = _selected_snapshots(values, loader)
    try:
        return open_original(snapshots, key, reader)
    except (OSError, ValueError):
        return None


def file_unavailable() -> bytes:
    head = f"<div class='content-head'><p><a href='{ROUTE}'>Life Rewind</a></p><h1>Stored file</h1></div>"
    return _shell(
        head + "<p role='alert'>The stored file is not available: it changed, moved, is no longer permitted, or does not match this record.</p>", "Stored file"
    )
