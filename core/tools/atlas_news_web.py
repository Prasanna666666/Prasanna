"""UC-053: a small local news desk over the Core's existing signed news routes.

Catalogue entries are offline editorial claims, and imported headlines are publisher claims. This view only asks the Core to read one public feed after the owner explicitly submits its URL under the existing host permission. It never
opens an owner file itself, stores a feed or sends its text to a model unless the owner explicitly requests local evidence selection. An owner may explicitly open a cited source in their browser.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import date, timedelta
from html import escape
from typing import Any
from urllib.parse import urlsplit

from atlas_shell import close_shell, empty_state, open_shell
from atlas_style import CSS

ROUTE = "/news"
PREVIEW = "/news/preview"
CATALOGUE_API = "/v1/interests/news"
FEED_API = "/v1/interests/news-file"
PUBLIC_FEED_API = "/v1/web/feed"
BRIEF_API = "/v1/interests/news-brief"
MAX_FEED = 24_000
MAX_FILES = 3
MAX_URL = 500
MAX_INTEREST = 120
MAX_DAYS = 30
MAX_FORM = MAX_FEED * 12 + 1024  # percent-encoded UTF-8 bytes, not a local file upload
TOPICS = {"": "All topics", "developer-tools": "Developer tools", "models": "AI models"}
ROLES = {"announcement": "Announcement", "availability": "Availability", "usage": "Usage", "analysis": "Analysis"}
KINDS = {"announcement": "Announcements", "analysis": "Analysis", "rumour": "Rumours", "unclassified": "Unclassified"}

PAGE_CSS = """
.news-top{display:flex;align-items:start;justify-content:space-between;gap:14px;flex-wrap:wrap}
.news-chip-row{display:flex;flex-wrap:wrap;gap:7px;margin:12px 0}
.news-chip-row a,.news-chip-row button{display:inline-flex;align-items:center;font:inherit;font-weight:600;padding:7px 12px;
  min-height:40px;border-radius:999px;background:var(--surface);color:var(--ink);border:1px solid var(--line);cursor:pointer}
.news-chip-row [aria-current='page'],.news-chip-row [aria-pressed='true']{background:var(--accent);color:var(--accent-ink);border-color:var(--accent)}
.news-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr));gap:13px;margin:14px 0}
.news-story{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:16px;box-shadow:var(--shadow);overflow-wrap:anywhere}
.news-story h3{line-height:1.35;margin:5px 0 10px}.news-story ul{margin:8px 0 0}.news-story li{margin:5px 0}
.news-story details>summary{cursor:pointer;font-weight:650}.news-story blockquote{margin:8px 0;color:var(--muted);border-left:3px solid var(--line);padding-left:12px}
.news-meta{font-size:.84rem;color:var(--muted)}.news-coverage{background:var(--surface-2);border-radius:var(--radius-s);padding:10px 14px}
.news-kind{font-size:.82rem;font-weight:650;color:var(--muted)}.news-kind.rumour{color:var(--warn)}
.news-feed-form{display:grid;gap:10px;justify-items:start}.news-feed-form textarea{width:100%;min-height:110px}.news-feed-form input[type=file]{min-width:0;max-width:100%}
.news-feed-form details{width:100%}.news-story[hidden]{display:none}
"""

PAGE_SCRIPT = r"""
(function(){
 const form=document.getElementById('news-import'), file=document.getElementById('news-file'), feed=document.getElementById('news-feed');
 const warning=document.getElementById('news-import-status');
 if(form&&file&&feed)form.addEventListener('submit',async function(e){
   if(!file.files.length)return;
   e.preventDefault();
   const selected=Array.from(file.files);
   if(feed.value.trim()){warning.textContent='Choose a file or paste feed XML, not both.';return;}
   if(selected.length>3||selected.reduce((sum,f)=>sum+f.size,0)>24000){warning.textContent='Choose up to 3 files totaling at most 24 KB.';return;}
   try{
     const texts=await Promise.all(selected.map(async f=>new TextDecoder('utf-8',{fatal:true}).decode(await f.arrayBuffer())));
     if(texts.some(text=>!text.trim())){warning.textContent='One selected file is empty.';return;}
     if(texts.length===1)feed.value=texts[0];
     else {const packed=document.createElement('input');packed.name='feeds';packed.type='hidden';packed.value=JSON.stringify(texts);form.appendChild(packed);}
     file.value='';form.requestSubmit();
   }catch(error){warning.textContent='The selected file could not be read as UTF-8.';}
 });
 const chips=Array.from(document.querySelectorAll('[data-news-kind]')), rows=Array.from(document.querySelectorAll('[data-coverage-kind]'));
 const result=document.getElementById('news-visible'), terms=document.getElementById('news-interest'), days=document.getElementById('news-days');
 let kind='all';
 function filter(){
   const wanted=(terms?.value||'').trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
   const since=days?.value||'';
   rows.forEach(function(row){
     row.hidden=(kind!=='all'&&kind!==row.dataset.coverageKind)||(since&&row.dataset.newsDate<since)||
       !wanted.every(function(term){return row.textContent.toLocaleLowerCase().includes(term);});
   });
   if(result)result.textContent=String(rows.filter(function(row){return !row.hidden;}).length)+' of '+String(rows.length)+' returned headlines shown.';
 }
 chips.forEach(function(chip){chip.addEventListener('click',function(){
   kind=chip.dataset.newsKind;
   chips.forEach(function(c){c.setAttribute('aria-pressed',String(c===chip));});
   filter();
 });});
 if(terms)terms.addEventListener('input',filter);
 if(days)days.addEventListener('change',filter);
})();
"""


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _rows(value: object) -> list[dict[str, Any]]:
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _source(url: object, title: object) -> str:
    """Only explicit source links; no prefetch, tracking additions, or implicit external requests."""
    if not isinstance(url, str):
        return _e(title)
    try:
        split = urlsplit(url)
        valid = split.scheme == "https" and bool(split.hostname) and split.netloc.lower() == split.hostname and bool(split.path)
    except ValueError:
        valid = False
    return f"<a href='{_e(url)}' target='_blank' rel='noopener noreferrer'>{_e(title)}</a>" if valid else _e(title) + " (source link unavailable)"


def _topic(value: object) -> str:
    return value if isinstance(value, str) and value in TOPICS else ""


def _topics(chosen: str) -> str:
    chips = []
    for key, name in TOPICS.items():
        current = " aria-current='page'" if key == chosen else ""
        chips.append(f"<a href='{ROUTE}{'?topic=' + key if key else ''}'{current}>{_e(name)}</a>")
    return "<nav class='news-chip-row' aria-label='Catalogue topic'>" + "".join(chips) + "</nav>"


def _story(row: dict[str, Any]) -> str:
    sources = "".join(
        f"<li>{_e(ROLES.get(source.get('role'), 'Context'))} · {_source(source.get('url'), source.get('publisher', 'Source'))}</li>"
        for source in _rows(row.get("sources"))
    )
    return (
        f"<article class='news-story'><div class='news-meta'>{_e(row.get('published', 'Date unavailable'))} · "
        f"{_e(TOPICS.get(row.get('topic'), 'Other topic'))}</div><h3>{_e(row.get('title', 'Untitled story'))}</h3>"
        f"<p>{_e(row.get('changed', 'No reported change.'))}</p>"
        f"<details><summary>Why it may matter and sources</summary><p>{_e(row.get('matters', 'Not stated.'))}</p>"
        f"<ul>{sources}</ul></details></article>"
    )


def _catalogue(result: dict[str, Any] | None, today: date, topic: str) -> str:
    if result is None:
        return empty_state("Catalogue unavailable", "The Core did not return this briefing. Live news coverage is not available here.", ROUTE, "Try again")
    through = result.get("catalogue_through")
    try:
        cutoff = date.fromisoformat(through)
    except (TypeError, ValueError):
        return empty_state("Catalogue date unavailable", "Nothing is shown as current without a catalogue date.")
    rows = _rows(result.get("stories"))
    selected = [row for row in rows if not topic or row.get("topic") == topic]
    omitted = _count(result.get("omitted"))
    timing = f"No coverage is claimed after {_e(cutoff.isoformat())}." if cutoff <= today else "This catalogue is dated later than today."
    coverage = (
        f"<p class='news-coverage'>Dated editorial catalogue through {_e(cutoff.isoformat())}. {timing} "
        "Publisher links have not been independently checked here; this is not live or verified news.</p>"
    )
    counts = f"<p class='news-meta' role='status'>{len(selected)} of {len(rows)} returned stories shown. "
    counts += "Additional omitted stories: " + (str(omitted) if omitted is not None else "not reported") + ".</p>"
    content = (
        "<div class='news-grid'>" + "".join(_story(row) for row in selected) + "</div>"
        if selected
        else empty_state(
            "No entries in this view",
            "Try another topic or preview a saved news feed. No conclusion about today's events can be drawn from an empty catalogue.",
        )
    )
    return coverage + _topics(topic) + counts + content


def _headline_kind(row: dict[str, Any]) -> str:
    value = row.get("publisher_category")
    return value if isinstance(value, str) and value in KINDS else "unclassified"


def _headline(row: dict[str, Any]) -> str:
    kind = _headline_kind(row)
    date_kind = "Updated only" if row.get("reported_date_kind") == "updated" else "Reported publication"
    label = "Rumour · unverified" if kind == "rumour" else KINDS[kind]
    excerpt = row.get("publisher_excerpt")
    updated = row.get("reported_updated_at")
    details = f"<blockquote>{_e(excerpt)}</blockquote><small>Publisher's excerpt, not an Atlas finding.</small>" if isinstance(excerpt, str) else ""
    update = f"<p class='news-meta'>Publisher update: {_e(updated)}</p>" if isinstance(updated, str) else ""
    return (
        f"<article class='news-story' data-coverage-kind='{kind}' data-news-date='{_e(str(row.get('published', ''))[:10])}'>"
        f"<div class='news-kind {kind}'>Publisher label: {_e(label)}</div>"
        f"<h3>{_e(row.get('title', 'Untitled headline'))}</h3><div class='news-meta'>{date_kind}: {_e(row.get('published', 'Unavailable'))}</div>"
        f"{update}{details}<p>{_source(row.get('source_url'), 'Open original source')}</p></article>"
    )


def _conflict_panel(conflicts: object, omitted: object) -> str:
    disputes = _rows(conflicts)
    if not disputes and not _count(omitted):
        return ""
    cards = []
    for conflict in disputes:
        variants = _rows(conflict.get("variants"))
        choices = "".join(
            f"<li>{_e(KINDS[_headline_kind(row)])} · {_e(row.get('published'))} <strong>{_e(row.get('title'))}</strong>"
            + (f"<blockquote>{_e(row['publisher_excerpt'])}</blockquote>" if isinstance(row.get("publisher_excerpt"), str) else "")
            + f"{_source(row.get('source_url'), 'Original source')}</li>"
            for row in variants
        )
        cards.append(f"<article class='news-story'><ul>{choices}</ul><p>{_e(conflict.get('omitted_variants', 0))} additional variants not shown.</p></article>")
    return (
        "<section aria-label='Conflicting source evidence'><h3>Conflicting source evidence</h3><p>These publisher claims disagree at the same source. "
        "Atlas has not selected a winner. They are excluded from normal headlines and model input.</p>"
        f"<div class='news-grid'>{''.join(cards)}</div><p>{_e(omitted or 0)} additional conflicting-source group observations not shown by the feed or merge limits.</p></section>"
    )


def _source_reports(reports: object) -> str:
    rows = []
    for item in _rows(reports):
        label = "Selected file" if item.get("kind") == "file" else "Selected public feed"
        state = (
            f"Read — {item.get('returned')} returned of {item.get('entries')} entries; {item.get('omitted')} beyond feed limits"
            if item.get("state") == "read"
            else "Unavailable — no headlines returned"
        )
        rows.append(f"<li>{label} {_e(item.get('number'))}: {_e(state)}</li>")
    return "<h3>Selected source coverage</h3><ul>" + "".join(rows) + "</ul>" if rows else ""


def _feed_result(result: dict[str, Any], today: date, *, public: bool = False) -> str:
    rows = _rows(result.get("headlines"))
    accepted, received, omitted = (_count(result.get(key)) for key in ("accepted", "entry_count", "omitted"))
    if accepted is None or received is None or omitted is None or not len(rows) + omitted == accepted <= received:
        return "<p role='alert'>The feed coverage could not be confirmed, so no headlines are shown.</p>"
    counts = (
        f"<p class='news-coverage'>{accepted} of {received} entries accepted; {received - accepted} excluded (duplicates, conflicting, "
        f"invalid, outside the date window or unsupported); {omitted} accepted headlines beyond the display limit. "
        + (
            "These are publisher-reported claims from one selected public feed read now; publication dates come from the publisher. Not comprehensive or verified news."
            if public
            else "These are publisher-reported claims from your selected file, not live coverage or verified facts."
        )
        + "</p>"
    )
    if isinstance(result.get("merge_note"), str):
        counts = f"<p class='news-coverage'>{_e(result['merge_note'])}</p>"
    chips = "".join(
        f"<button type='button' data-news-kind='{key}' aria-pressed='{'true' if key == 'all' else 'false'}'>{_e(name)}"
        f" ({len(rows) if key == 'all' else sum(_headline_kind(row) == key for row in rows)})</button>"
        for key, name in {"all": "All headlines", **KINDS}.items()
    )
    return (
        f"<section aria-label='Imported feed preview'><h2>{'Public feed read' if public else 'Selected feed'}</h2>{counts}"
        f"<div class='news-chip-row' aria-label='Filter publisher coverage'>{chips}</div>"
        "<label>Focus on my interests <input id='news-interest' type='search' placeholder='AI, technology, science…' maxlength='120'></label>"
        "<label>Reported calendar date <select id='news-days'><option value=''>All returned dates</option>"
        f"<option value='{today.isoformat()}'>Today</option><option value='{(today - timedelta(days=6)).isoformat()}'>Last 7 calendar days</option>"
        "</select></label><p class='news-meta'>Filters only these returned headlines, on this computer; your interest text is not sent to the publisher.</p>"
        f"<p id='news-visible' class='news-meta' role='status'>{len(rows)} of {len(rows)} returned headlines shown.</p>"
        f"<div class='news-grid'>{''.join(_headline(row) for row in rows)}</div>"
        + _source_reports(result.get("source_reports"))
        + _conflict_panel(result.get("conflicts"), result.get("conflicts_omitted"))
        + f"<p><a href='{ROUTE}'>Clear preview</a> · "
        + (
            "Only the chosen public feed was requested. No article links were fetched, and no headlines are saved."
            if public
            else "Nothing is saved by Atlas or sent to a publisher as part of this preview."
        )
        + "</p></section>"
    )


def _brief_options() -> str:
    return (
        "<details><summary>Prepare a personalised local briefing</summary>"
        "<label>News interest (matches at least one full word) <input name='interest' maxlength='120' placeholder='AI models, astronomy, chips'></label>"
        "<label>Look back <select name='days'><option value='7'>7 days</option><option value='30'>30 days</option><option value='1'>24 hours</option></select></label>"
        "<label><input type='checkbox' name='brief' value='yes'> Use the local model to select exact source quotes about this interest</label>"
        "<p>Atlas sends only selected public feed data to its local model, never your interest or personal records to a publisher. "
        "No automated refresh is enabled here.</p></details>"
    )


def _import_form(topic: str) -> str:
    return (
        "<section class='card'><h2>Preview a saved news feed</h2><p>Choose up to three downloaded RSS or Atom files (UTF-8, total max 24 KB). "
        "Atlas previews recent headlines on this computer; it does not subscribe, refresh or save the feed.</p>"
        f"<form method='post' action='{PREVIEW}' class='news-feed-form' id='news-import'>"
        f"<input type='hidden' name='topic' value='{_e(topic)}'>"
        "<label>News feed file <input id='news-file' type='file' multiple accept='.rss,.atom,.xml,application/rss+xml,application/atom+xml,text/xml'></label>"
        "<details><summary>Or paste feed XML</summary><label>Feed XML <textarea id='news-feed' name='feed' maxlength='24000'></textarea></label></details>"
        + _brief_options()
        + "<p id='news-import-status' role='status'></p><button type='submit'>Preview feed</button></form></section>"
    )


def _public_form(topic: str) -> str:
    return (
        "<section class='card'><h2>Read a public news feed</h2><p>Choose an approved publisher's exact public RSS or Atom URL. "
        "Atlas reads it once, only when you press the button. The Core checks the owner's existing website permission. "
        "No article links are opened, your personal records are not included, and no subscription is made.</p>"
        f"<form method='post' action='{PREVIEW}' class='news-feed-form'>"
        f"<input type='hidden' name='topic' value='{_e(topic)}'>"
        "<label>Public RSS or Atom address <input type='url' name='public_url' required maxlength='500' placeholder='https://publisher.example/feed.xml'></label>"
        + _brief_options()
        + "<button type='submit'>Read selected public feed</button></form></section>"
    )


def _html(body: str) -> bytes:
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas News</title><style>{CSS}{PAGE_CSS}</style></head><body>{open_shell('news')}"
        "<header class='news-top'><div><h1>News desk</h1><p>Follow developments without mixing reports, analysis and speculation.</p></div>"
        "<a href='/pages/today'>Back to Today</a></header>"
        f"{body}{close_shell()}<script>{PAGE_SCRIPT}</script></body></html>"
    ).encode()


def page(
    link: Any,
    today: date,
    topic: str = "",
    *,
    result: dict[str, Any] | None = None,
    notice: str = "",
    public: bool = False,
    brief: dict[str, Any] | None = None,
) -> bytes:
    """Display either the dated catalogue or an explicit ephemeral local feed preview."""
    topic = _topic(topic)
    if link is None:
        return _html(empty_state("The Core is not connected", "Connect Atlas to its local Core to preview news. No live sources were checked."))
    said = f"<p role='alert'>{_e(notice)}</p>" if notice else ""
    catalogue = _catalogue(link.fetch(CATALOGUE_API), today, topic)
    return _html(
        said
        + (_brief_result(brief) if brief is not None else "")
        + (_feed_result(result, today, public=public) if result is not None else "")
        + "<h2>Editorial catalogue</h2>"
        + catalogue
        + _import_form(topic)
        + _public_form(topic)
    )


def _brief_result(brief: dict[str, Any]) -> str:
    rows = _rows(brief.get("headlines"))
    groups = {kind: [row for row in rows if _headline_kind(row) == kind] for kind in KINDS}
    by_id = {row.get("id"): row for row in rows}
    extracts = []
    for item in _rows(brief.get("extracts")):
        row = by_id.get(item.get("id"))
        quote = item.get("quote")
        if row and isinstance(quote, str) and quote.strip() and (quote in str(row.get("title", "")) or quote in str(row.get("publisher_excerpt", ""))):
            extracts.append(
                f"<li>{_e(KINDS[_headline_kind(row)])} · {_e(row.get('published'))} <q>{_e(quote)}</q> — {_source(row.get('source_url'), 'Original source')}</li>"
            )
    state = brief.get("status")
    model = (
        "<h3>Local model-selected source extracts</h3><ul>" + "".join(extracts) + "</ul>"
        if state == "verified_quotes" and extracts
        else "<p role='status'>Local model unavailable or no exact extract verified. Showing source headlines only, not an AI answer.</p>"
    )
    coverage = brief.get("coverage") or {}
    counts = (
        f"{_e(brief.get('read'))} of {_e(brief.get('requested'))} selected feeds read; {_e(coverage.get('entries'))} publisher entries. "
        f"{_e(coverage.get('duplicate_occurrences'))} repeated sources removed; {_e(coverage.get('conflicts'))} conflicting sources withheld. "
        f"{_e(coverage.get('outside_date'))} unique undisputed headlines outside the selected date range; {_e(coverage.get('omitted'))} beyond individual feed limits; "
        f"{_e(coverage.get('outside_interest'))} outside the whole-word interest filter; {_e(coverage.get('outside_display'))} beyond briefing display. {_e(brief.get('model_candidates'))} source candidates supplied to the model."
    )
    sections = "".join(
        f"<section><h3>{_e(KINDS[kind])}</h3><div class='news-grid'>{''.join(_headline(row) for row in group)}</div></section>"
        for kind, group in groups.items()
        if group
    )
    return (
        f"<section class='card'><h2>Your news briefing: {_e(brief.get('interest'))}</h2><p>As of {_e(brief.get('as_of'))}; previous {_e(brief.get('days'))} days.</p>"
        f"<p class='news-coverage'>{counts} Publisher claims, not independently verified. Different URLs may cover the same event; no claim of complete live coverage.</p>"
        "<p>Headlines match at least one full word from your selected interest; matches are ranked by word count then date. This is not semantic retrieval. Conflicts from returned feed snapshots are listed separately even if outside this interest or date range.</p>"
        + _source_reports(brief.get("source_reports"))
        + _conflict_panel(brief.get("conflict_evidence"), coverage.get("conflicts_omitted"))
        + (
            "<p role='status'>Conflict evidence was capped; local model selection was withheld because not all conflicting source identities were available.</p>"
            if coverage.get("conflicts_omitted")
            else ""
        )
        + f"{model}{sections}<p><a href='{ROUTE}'>Clear briefing</a> · This briefing is not saved or subscribed.</p></section>"
    )


def _prepare_brief(link: Any, today: date, topic: str, form: Mapping[str, str], feeds: list[str], urls: list[str]) -> bytes:
    try:
        interest = form.get("interest", "").strip()
        days = int(form.get("days", "7"))
        if not interest or len(interest) > MAX_INTEREST or not 1 <= days <= MAX_DAYS or not 1 <= len(feeds) + len(urls) <= MAX_FILES:
            raise ValueError("bad selection")
    except ValueError:
        return page(link, today, topic, notice="Choose your interest, date range and one to three feeds to prepare a briefing.")
    result = link.post(BRIEF_API, {"feeds": feeds, "urls": urls, "interest": interest, "days": days}) if link is not None else None
    if not isinstance(result, dict):
        return page(link, today, topic, notice="The selected briefing was unavailable. No AI or live coverage is claimed.")
    return page(link, today, topic, brief=result)


def _combine(results: list[dict[str, Any] | None]) -> dict[str, Any]:
    """Merge only returned records, never assume undisplayed/failed feed coverage; exact source duplicates only."""
    variants: dict[str, list[dict[str, Any]]] = {}
    disputed = set()
    known_omitted: dict[str, int] = {}
    valid = received = returned = omitted = hidden_conflicts = 0
    reports = []
    returned_ids = set()
    for number, result in enumerate(results, 1):
        report = {"kind": "file", "number": number, "state": "unavailable"}
        if not isinstance(result, dict):
            reports.append(report)
            continue
        rows = _rows(result.get("headlines"))
        total, accepted, hidden = (_count(result.get(key)) for key in ("entry_count", "accepted", "omitted"))
        if (
            total is None
            or accepted is None
            or hidden is None
            or not len(rows) + hidden == accepted <= total
            or any(not isinstance(row.get("id"), str) or not isinstance(row.get("published"), str) for row in rows)
        ):
            reports.append(report)
            continue
        reports.append(report | {"state": "read", "entries": total, "returned": len(rows), "omitted": hidden})
        valid += 1
        received += total
        returned += len(rows)
        omitted += hidden
        hidden_conflicts += _count(result.get("conflicts_omitted")) or 0
        for row in rows:
            key = row["id"]
            returned_ids.add(key)
            found = variants.setdefault(key, [])
            if row not in found:
                found.append(row)
        for conflict in _rows(result.get("conflicts")):
            key = conflict["id"]
            disputed.add(key)
            known_omitted[key] = known_omitted.get(key, 0) + conflict.get("omitted_variants", 0)
            found = variants.setdefault(key, [])
            for row in _rows(conflict.get("variants")):
                if row not in found:
                    found.append(row)
    disputed.update(key for key, items in variants.items() if len(items) > 1)
    disputes = sorted(disputed)
    conflicts = [
        {"id": key, "variants": variants[key][:3], "omitted_variants": known_omitted.get(key, 0) + max(0, len(variants[key]) - 3)} for key in disputes[:12]
    ]
    merged = sorted((items[0] for key, items in variants.items() if key not in disputed), key=lambda row: (row["published"], row["id"]), reverse=True)
    return {
        "headlines": merged,
        "entry_count": received,
        "accepted": len(merged),
        "omitted": 0,
        "source_reports": reports,
        "conflicts": conflicts,
        "conflicts_omitted": hidden_conflicts + max(0, len(disputes) - 12),
        "merge_note": (
            f"{valid} of {len(results)} selected files returned usable previews; {len(results) - valid} unavailable. "
            f"{returned} returned headlines from {received} entries; {returned - len(returned_ids)} repeated source occurrences removed; "
            f"{len(disputed)} conflicting source records withheld. {len(merged)} unique non-conflicting headlines shown. "
            f"{omitted} accepted headlines were beyond individual feed limits and cannot be compared. "
            "Publisher-reported local snapshots, not verified or live news; different URLs may still describe the same event."
        ),
    }


def _preview_multiple(link: Any, today: date, topic: str, packed: str, form: Mapping[str, str]) -> bytes:
    try:
        texts = json.loads(packed)
        if not isinstance(texts, list) or not 1 <= len(texts) <= MAX_FILES or any(not isinstance(item, str) or not item.strip() for item in texts):
            raise ValueError("invalid selection")
        if sum(len(item.encode("utf-8")) for item in texts) > MAX_FEED:
            raise ValueError("too large")
    except (ValueError, UnicodeEncodeError):
        return page(link, today, topic, notice="Choose up to three non-empty UTF-8 feeds totaling at most 24 KB.")
    if form.get("brief") == "yes":
        return _prepare_brief(link, today, topic, form, texts, [])
    replies = [link.post(FEED_API, {"feed": item}) for item in texts] if link is not None else []
    return page(link, today, topic, result=_combine(replies))


def _preview_public(link: Any, today: date, topic: str, public_url: str, form: Mapping[str, str]) -> bytes:
    try:
        split = urlsplit(public_url)
        valid_url = (
            len(public_url) <= MAX_URL
            and split.scheme == "https"
            and bool(split.hostname)
            and bool(split.path)
            and not split.query
            and not split.fragment
            and split.netloc == split.hostname
        )
    except ValueError:
        valid_url = False
    if not valid_url:
        return page(link, today, topic, notice="Choose an exact public HTTPS feed address without a query or fragment.")
    if form.get("brief") == "yes":
        return _prepare_brief(link, today, topic, form, [], [public_url])
    result = link.post(PUBLIC_FEED_API, {"url": public_url}) if link is not None else None
    if not isinstance(result, dict):
        return page(
            link, today, topic, notice="The Core could not read this public feed. It may not be approved, available, or supported. No live coverage is claimed."
        )
    return page(link, today, topic, result=result, public=True)


def preview(link: Any, today: date, form: Mapping[str, str]) -> bytes:  # noqa: PLR0911 - each explicit owner selection has its own receipt
    """Call only existing signed news routes, after a deliberate owner submit."""
    text = form.get("feed", "").replace("\r\n", "\n").replace("\r", "\n")  # native HTML form line endings; preserve logical XML
    topic = _topic(form.get("topic"))
    public_url = form.get("public_url", "").strip()
    packed = form.get("feeds", "")
    if sum(bool(value) for value in (text.strip(), packed, public_url)) > 1:
        return page(link, today, topic, notice="Choose one import method, not several.")
    if packed:
        return _preview_multiple(link, today, topic, packed, form)
    if public_url:
        return _preview_public(link, today, topic, public_url, form)
    try:
        valid = bool(text.strip()) and len(text.encode("utf-8")) <= MAX_FEED
    except UnicodeEncodeError:
        valid = False
    if not valid:
        return page(link, today, topic, notice="Choose a non-empty UTF-8 feed of at most 24 KB.")
    if form.get("brief") == "yes":
        return _prepare_brief(link, today, topic, form, [text], [])
    result = link.post(FEED_API, {"feed": text}) if link is not None else None
    if not isinstance(result, dict):
        return page(link, today, topic, notice="The Core could not preview this file. No headlines were saved.")
    return page(link, today, topic, result=result)
