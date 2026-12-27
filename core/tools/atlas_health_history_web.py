"""UC-018 / SCR-03: the interactive history on the Health page. One measure, a date range, and every reading the Core returned, drawn to scale by date.

The Core sends exact values, rounded display values, marks and gaps; this module only places them. Positions are pixels, never figures. Each point is a
link that opens its evidence below the chart. A marked reading keeps its value and gets its own shape; the line passes it by and stops at every gap.
Medication entries and calendar records are shown beside the readings by date only: nothing here says that one caused the other.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from html import escape
from itertools import pairwise
from typing import Any
from urllib.parse import urlencode

from atlas_core.health_history import display_value

Fetch = Callable[[str], dict[str, Any] | None]
Post = Callable[[str, dict[str, Any]], dict[str, Any] | None]

HISTORY = "/v1/health/history"
ORIGINAL = "/v1/health/original"
MEDICATIONS = "/v1/health/medication-log"
CALENDAR = "/v1/records/calendar"
VIEW_PAGES = 2  # pages of 500 readings drawn at once; older ones are one link away
CALENDAR_PAGES = 4
LISTED_EVENTS = 12
LABELLED_OFF_SCALE = 3
CROWDED = 150  # readings; above this the points are drawn smaller
WIDE, NARROW = (760, 300, "wide"), (360, 260, "narrow")
LEFT, RIGHT, TOP, BOTTOM = 52, 16, 26, 52
RANGES = (("all", "All dates", 0), ("30", "30 days", 30), ("90", "90 days", 90), ("365", "1 year", 365))
MARKS = {
    "outside_possible_range": (
        "Not a possible value",
        "This value is outside what is physically possible for this measure and unit, so it is probably a typing or unit mistake.",
    ),
    "unlike_other_readings": (
        "Unlike your other readings",
        "This value is more than three times, or less than a third of, the middle of your readings. It may be a mistake, or it may be right.",
    ),
}
SOURCES = {"apple_health_export": "Apple Health export", "owner_csv": "a CSV you imported", "owner_entry": "your own entry"}
# A marked reading's next step names where to check it. Atlas never changes the original, so the step points the owner back to it.
NEXT_STEPS = {
    "apple_health_export": "Check it in your Apple Health export, the file you imported",
    "owner_csv": "Check the row for this record in the CSV you imported",
    "owner_entry": "Check the value you entered",
    "": "Check the value against its original record",
}
ORIGINAL_LABELS = {"value": "Value", "unit": "Unit", "startDate": "Starts", "endDate": "Ends", "sourceName": "Source name"}
ORIGINAL_WORDS = {
    "changed": "The file this reading came from has changed since Atlas imported it, so it is not opened as the original. Nothing from the changed file is shown.",
    "denied": "Your permission for health records is off, so the original was not read.",
    "no_answer": "The Core did not answer, so the original was not read.",
    "not_found": "This reading is no longer in your records.",
    "not_recorded": "Atlas did not record where this reading came from, because it was imported before that was kept. Nothing is shown from a file.",
    "csv_not_kept": "This reading came from CSV text you imported, and Atlas does not keep that text, so its row cannot be opened.",
    "no_source_file": "You entered this reading yourself, so there is no original file to open.",
    "file_missing": "The Apple Health export file is no longer where you imported it, so the original cannot be opened.",
}
CSS = """
.health .tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,170px),1fr));gap:12px;margin:16px 0}
.health .tiles a.card{padding:14px 16px;display:block}
.health .tiles strong{display:block;font-size:1.5rem;line-height:1.2;overflow-wrap:anywhere}
.health .tiles small{display:block}
.health .history{border:1px solid var(--line);border-radius:var(--radius);background:var(--surface);padding:20px 22px;margin:16px 0;box-shadow:var(--shadow)}
.health .history h2{margin:0}
.health .filters{display:flex;flex-wrap:wrap;gap:12px;align-items:flex-end;margin:12px 0 0}
.health .filters .pill-row{margin:0;flex:1 1 100%}
.health .pill-row a[aria-current]{border-color:var(--accent);background:var(--accent-soft)}
.health .hero{font-size:3rem;line-height:1.05;margin:16px 0 0;font-weight:700;overflow-wrap:anywhere}
.health .hero span{font-size:1.1rem;color:var(--muted);font-weight:600}
.health .plot{--series:var(--accent);position:relative;margin:14px 0 0;border-radius:var(--radius-s)}
.health .plot:focus-visible{outline:3px solid var(--focus);outline-offset:3px}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]) .health .plot{--series:#e8777d}}
:root[data-theme="dark"] .health .plot{--series:#e8777d}
.health .plot svg{display:block;width:100%;height:auto;overflow:visible}
.health .plot svg.narrow{display:none}
.health .plot text{font-size:12px;fill:var(--muted);font-variant-numeric:tabular-nums}
.health .plot .last{fill:var(--ink);font-weight:650}
.health .plot .grid-line,.health .plot .hair{stroke:var(--line);stroke-width:1}
.health .plot .hair{stroke:var(--muted);visibility:hidden}
.health .plot .gap{fill:var(--surface-2)}
.health .plot .line{fill:none;stroke:var(--series);stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.health .plot .dot{fill:var(--series);stroke:var(--surface);stroke-width:2}
.health .plot .crowded .dot{stroke-width:.5}
.health .plot .odd{fill:var(--warn);stroke:var(--surface);stroke-width:2}
.health .plot a.on .dot,.health .plot a.on .odd,.health .plot a[aria-current] .dot,.health .plot a[aria-current] .odd{stroke:var(--ink);stroke-width:2.5}
.health .plot .event{fill:none;stroke:var(--muted);stroke-width:1.5}
.health .plot .event.med{fill:var(--muted)}
.health .tip{position:absolute;top:0;left:0;z-index:2;pointer-events:none;max-width:220px;padding:8px 12px;border:1px solid var(--line);border-radius:var(--radius-s);background:var(--surface);box-shadow:var(--shadow);font-size:.85rem;line-height:1.4}
.health .tip[hidden]{display:none}
.health .tip strong{display:block;font-size:1rem}
.health .key{display:flex;flex-wrap:wrap;gap:6px 18px;font-size:.85rem;color:var(--muted);margin:8px 0 0;padding:0;list-style:none}
.health .key svg{width:14px;height:14px;vertical-align:-2px;margin-right:5px;overflow:visible}
.health .key .dot{fill:var(--accent)}.health .key .odd{fill:var(--warn)}.health .key .event{fill:none;stroke:var(--muted);stroke-width:1.5}.health .key .event.med{fill:var(--muted)}
.health .evidence{border-left:3px solid var(--accent);background:var(--accent-soft);border-radius:0 var(--radius-s) var(--radius-s) 0;padding:12px 16px;margin:16px 0 0;scroll-margin-top:20px}
.health .evidence h3{margin:0 0 6px}
.health .evidence dl{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:4px 16px;margin:0}
.health .evidence dt{color:var(--muted)}.health .evidence dd{margin:0;overflow-wrap:anywhere}
.health .evidence nav{display:flex;flex-wrap:wrap;gap:16px;margin-top:10px}
.health .beside{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,280px),1fr));gap:16px;margin:16px 0}
.health .beside .card h2{margin:0 0 6px;font-size:1.1rem}
.health .beside ul{list-style:none;margin:0;padding:0}
.health .beside li{border-top:1px solid var(--line);padding:8px 0;overflow-wrap:anywhere}
.health .beside li:target{background:var(--accent-soft)}
.health .to-check{color:var(--warn);font-weight:650}
@media (max-width:640px){.health .plot svg.wide{display:none}.health .plot svg.narrow{display:block}.health .history{padding:16px 14px}}
"""
SCRIPT = """
<script>(function(){
  var plot=document.getElementById('plot');if(!plot)return;
  var tip=document.getElementById('plot-tip'),at=-1,shown=null;
  function svg(){return Array.prototype.find.call(plot.querySelectorAll('svg'),function(s){return s.getBoundingClientRect().width>0;});}
  function points(){return shown?Array.prototype.slice.call(shown.querySelectorAll('a.point')):[];}
  function clear(){points().forEach(function(p){p.classList.remove('on');});var h=shown&&shown.querySelector('.hair');if(h)h.style.visibility='hidden';tip.hidden=true;}
  function show(i){
    var all=points();if(!all.length)return;clear();at=Math.max(0,Math.min(all.length-1,i));
    var p=all[at],box=shown.viewBox.baseVal,size=shown.getBoundingClientRect(),x=+p.dataset.x,y=+p.dataset.y,h=shown.querySelector('.hair');
    p.classList.add('on');h.setAttribute('x1',x);h.setAttribute('x2',x);h.style.visibility='visible';
    tip.textContent='';
    [['strong',p.dataset.v],['div',p.dataset.d],['div',p.dataset.n]].forEach(function(row){if(!row[1])return;var e=document.createElement(row[0]);e.textContent=row[1];tip.appendChild(e);});
    tip.hidden=false;
    var px=x/box.width*size.width,py=y/box.height*size.height,left=px+14;
    if(left+tip.offsetWidth>size.width)left=px-14-tip.offsetWidth;
    tip.style.left=Math.max(0,left)+'px';tip.style.top=Math.max(0,py-tip.offsetHeight-10)+'px';
  }
  function nearest(e){
    shown=svg();var size=shown.getBoundingClientRect(),box=shown.viewBox.baseVal,x=(e.clientX-size.left)/size.width*box.width,y=(e.clientY-size.top)/size.height*box.height,best=-1,far=Infinity;
    points().forEach(function(p,i){var d=Math.abs(p.dataset.x-x)*50+Math.abs(p.dataset.y-y);if(d<far){far=d;best=i;}});return best;
  }
  plot.addEventListener('pointermove',function(e){var i=nearest(e);if(i>=0)show(i);});
  plot.addEventListener('pointerleave',function(){if(document.activeElement!==plot)clear();});
  plot.addEventListener('click',function(e){if(e.target.closest('a'))return;var i=nearest(e);if(i>=0)location.href=points()[i].getAttribute('href');});
  plot.addEventListener('focus',function(){shown=svg();var all=points();if(at<0)at=all.findIndex(function(p){return p.hasAttribute('aria-current');});if(at<0)at=all.length-1;show(at);});
  plot.addEventListener('blur',clear);
  plot.addEventListener('keydown',function(e){
    shown=svg();var last=points().length-1,to={ArrowLeft:at-1,ArrowRight:at+1,Home:0,End:last}[e.key];
    if(to!==undefined){e.preventDefault();show(to);}
    else if(e.key==='Enter'&&at>=0){location.href=points()[at].getAttribute('href');}
    else if(e.key==='Escape')clear();
  });
})();</script>
"""


def text(value: object) -> str:
    """Escape a value for safe use in HTML."""
    return escape(str(value), quote=True)


@dataclass(frozen=True)
class Choice:
    """What the owner is looking at. Every link on the page repeats it, so a view can be reopened."""

    measure: str
    unit: str
    span: str = "all"
    first: str = ""
    last: str = ""
    reading: str = ""
    cursor: str = ""
    find: str = ""
    notice: str = ""

    @property
    def metric(self) -> str:
        """Return the metric as a JSON pair of measure and unit."""
        return json.dumps([self.measure, self.unit])

    def dates(self) -> dict[str, str]:
        """Return the first and last dates that are set."""
        return {name: value for name, value in (("first", self.first), ("last", self.last)) if value}

    def href(self, anchor: str = "history", path: str = "/health", **changes: str) -> str:
        """A link to this view with some parts changed. The chosen reading is dropped unless named, and so is the page when the period or measure changes."""
        moved = bool({"metric", "span", "first", "last"} & set(changes))
        custom = {"first": self.first, "last": self.last} if self.span == "custom" else {}
        kept = {"metric": self.metric, "range": self.span, **custom, "find": self.find, "cursor": "" if moved else self.cursor}
        renamed = {("range" if key == "span" else key): value for key, value in changes.items()}
        return f"{path}?{urlencode({key: value for key, value in (kept | renamed).items() if value})}" + (f"#{anchor}" if anchor else "")


def day(raw: object) -> date | None:
    """Parse the date at the start of a value, or return None when it is not a date."""
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


def choose(query: dict[str, list[str]], measures: list[dict[str, Any]], today: date) -> Choice | None:
    """The view the address names. Only a measure in the Core's summary can be chosen; an unusable range shows all dates and says so."""

    def one(name: str) -> str:
        return query.get(name, [""])[0][:400]

    pairs = [(str(item["measure"]), str(item["unit"])) for item in measures]
    if not pairs:
        return None
    try:
        asked = tuple(json.loads(one("metric") or "[]"))
    except (ValueError, TypeError):
        asked = ()
    newest = max(range(len(pairs)), key=lambda index: (str(measures[index]["latest"]["date"]), measures[index]["count"]))
    measure, unit = next((pair for pair in pairs if pair == asked), pairs[newest])
    span, first, last, notice = one("range") or "all", "", "", ""
    days = {key: length for key, _label, length in RANGES}
    if span == "custom":
        start, end = day(one("first")), day(one("last"))
        if (one("first") and start is None) or (one("last") and end is None) or (start and end and start > end):
            span, notice = "all", "Those dates cannot be used, so all dates are shown."
        else:
            first, last = (value.isoformat() if value else "" for value in (start, end))
    elif days.get(span):
        first, last = (today - timedelta(days=days[span] - 1)).isoformat(), today.isoformat()
    else:
        span = "all"
    return Choice(measure, unit, span, first, last, one("reading"), one("cursor"), one("find")[:80].strip(), notice)


def read(post: Post | None, choice: Choice, pages: int = VIEW_PAGES) -> dict[str, Any] | None:
    """The chosen readings, oldest first, from up to `pages` signed reads. None when the Core did not answer. If the records change between two pages,
    the read starts again once from the newest reading, so two versions are never mixed."""
    if post is None:
        return None
    body = {"measure": choice.measure, "unit": choice.unit, **choice.dates()}
    for start in (choice.cursor, ""):
        head, readings, cursor = None, [], start
        for _ in range(pages):
            page = post(HISTORY, {**body, "cursor": cursor} if cursor else body)
            if page is None and start:
                break  # a cursor the Core does not accept: start again from the newest reading
            if page is None or page.get("state") == "denied":
                return page
            if page["state"] == "changed":
                break
            head = head or page
            readings += page["readings"]
            cursor = page["next_cursor"] or ""
            if not cursor:
                return {**head, "readings": readings[::-1], "next_cursor": None, "restarted": bool(choice.cursor) and not start}
        else:
            return {**(head or {}), "readings": readings[::-1], "next_cursor": cursor, "restarted": bool(choice.cursor) and not start}
    return {"state": "changed"}


def medications_between(log: dict[str, Any] | None, choice: Choice) -> list[dict[str, Any]]:
    """Return the medication log entries that fall within the chosen date range."""
    entries = (log or {}).get("entries", [])
    return [
        row for row in entries if (not choice.first or row["recorded_at"][:10] >= choice.first) and (not choice.last or row["recorded_at"][:10] <= choice.last)
    ]


def event_day(row: dict[str, Any]) -> str:
    """Return the day an event happened on, from its start field or its date."""
    return str((row.get("fields") or {}).get("starts") or row.get("date") or "")[:10]


def calendar_records(fetch: Fetch) -> tuple[list[dict[str, Any]], bool] | None:
    """The owner's calendar records, soonest first, and whether all were read. None when the Core did not give them."""
    rows: list[dict[str, Any]] = []
    path = CALENDAR
    for _ in range(CALENDAR_PAGES):
        reply = fetch(path)
        if not isinstance(reply, dict) or "records" not in reply:
            return None if path == CALENDAR else (sorted(rows, key=event_day), False)
        rows += [row for row in reply["records"] if day(event_day(row)) is not None]
        if not reply.get("next_cursor"):
            return sorted(rows, key=event_day), True
        path = f"{CALENDAR}?cursor={reply['next_cursor']}"
    return sorted(rows, key=event_day), False


def matching_events(rows: list[dict[str, Any]], choice: Choice) -> list[dict[str, Any]]:
    """Calendar records from the start of the period onwards (a coming appointment matters too), narrowed by the owner's own words."""
    words = choice.find.casefold()
    return [
        row
        for row in rows
        if (not choice.first or event_day(row) >= choice.first)
        and (not words or words in f"{row.get('title', '')} {(row.get('fields') or {}).get('location', '')}".casefold())
    ]


# ---- the chart ----------------------------------------------------------------------------------------------------------------------------------------


def moment(raw: str) -> str:
    """2026-10-12T08:00:00+00:00 as "2026-10-12 08:00 UTC"; a recorded day stays a day."""
    return raw if "T" not in raw else f"{raw[:10]} {raw[11:16]} UTC"


def _instant(raw: str) -> float:
    """Seconds, for placing only. A recorded day without a time is placed at noon."""
    value = datetime.fromisoformat(raw) if "T" in raw else datetime.combine(date.fromisoformat(raw), time(12), UTC)
    return value.timestamp()


def ticks(low: Decimal, high: Decimal, wanted: int = 4) -> list[Decimal]:
    """Round tick values that cover low to high."""
    if low == high:
        room = max(abs(low) / 20, Decimal(1))
        low, high = low - room, high + room
    rough = (high - low) / wanted
    base = Decimal(1).scaleb(rough.adjusted())
    step = next(base * times for times in (1, 2, 5, 10) if base * times >= rough)
    start = (low / step).to_integral_value(rounding="ROUND_FLOOR") * step
    out = [start]
    while out[-1] < high:
        out.append(out[-1] + step)
    return out


@dataclass(frozen=True)
class _Scale:
    start: float
    end: float
    marks: list[Decimal]
    width: int
    height: int

    def x(self, seconds: float) -> float:
        """Map a time in seconds to an x position on the chart."""
        return round(LEFT + (seconds - self.start) / (self.end - self.start) * (self.width - LEFT - RIGHT), 1)

    def y(self, value: Decimal) -> float:
        """Map a value to a y position on the chart, limited to the chart range."""
        share = min(max(float((value - self.marks[0]) / (self.marks[-1] - self.marks[0])), 0.0), 1.0)
        return round(self.height - BOTTOM - share * (self.height - TOP - BOTTOM), 1)

    def holds(self, value: Decimal) -> bool:
        """Return True when a value lies within the chart range."""
        return self.marks[0] <= value <= self.marks[-1]


def _scale(readings: list[dict[str, Any]], choice: Choice, size: tuple[int, int, str]) -> _Scale:
    seen = [_instant(row["observed_at"]) for row in readings]
    start, end = min(seen), max(seen)
    if choice.first and not choice.cursor:
        start = min(start, _instant(choice.first + "T00:00:00+00:00"))
    if choice.last and not choice.cursor:
        end = max(end, _instant(choice.last + "T23:59:59+00:00"))
    room = max((end - start) * 0.02, 43_200.0)
    usual = [Decimal(row["value"]) for row in readings if "quality" not in row] or [Decimal(row["value"]) for row in readings]
    return _Scale(start - room, end + room, ticks(min(usual), max(usual)), size[0], size[1])


def _date_axis(scale: _Scale, wanted: int) -> str:
    first, last = (datetime.fromtimestamp(value, UTC).date() for value in (scale.start, scale.end))
    first += timedelta(days=1)
    step = max(1, -(-(last - first).days // wanted))
    out, year = "", 0
    while first <= last:
        x = scale.x(datetime.combine(first, time(), UTC).timestamp())
        label = f"{first.day} {first:%b}" + (f" {first.year}" if first.year != year else "")
        anchor = "end" if x > scale.width - RIGHT - 30 else "middle"
        out += f"<text x='{x}' y='{scale.height - 14}' text-anchor='{anchor}'>{label}</text>"
        year = first.year
        first += timedelta(days=step)
    return out


def _gap_bands(readings: list[dict[str, Any]], scale: _Scale) -> str:
    out = ""
    for before, after in pairwise(readings):
        if "gap_before_days" not in after:
            continue
        left, right = scale.x(_instant(before["observed_at"])), scale.x(_instant(after["observed_at"]))
        words = f"{after['gap_before_days']} days without readings"
        out += f"<rect class='gap' x='{left}' y='{TOP}' width='{round(right - left, 1)}' height='{scale.height - TOP - BOTTOM}'><title>{words}</title></rect>"
        if right - left > 7 * len(words):
            out += f"<text x='{round((left + right) / 2, 1)}' y='{scale.height - BOTTOM - 8}' text-anchor='middle'>{words}</text>"
    return out


def _lines(readings: list[dict[str, Any]], scale: _Scale) -> str:
    """The line joins neighbouring readings only. It stops at a gap and passes marked readings by."""
    runs: list[list[str]] = [[]]
    for row in readings:
        if "gap_before_days" in row:
            runs.append([])
        if "quality" not in row:
            runs[-1].append(f"{scale.x(_instant(row['observed_at']))} {scale.y(Decimal(row['value']))}")
    return "".join(f"<path class='line' d='M{' L'.join(run)}'/>" for run in runs if len(run) > 1)


def _points(readings: list[dict[str, Any]], scale: _Scale, choice: Choice) -> str:
    out, labelled = "", 0
    radius = 4.5 if len(readings) <= CROWDED else 2.5
    for row in readings:
        value = Decimal(row["value"])
        x, y = scale.x(_instant(row["observed_at"])), scale.y(value)
        mark = MARKS[row["quality"]][0] if "quality" in row else ""
        note = mark + (", off the scale" if mark and not scale.holds(value) else "")
        shown = f"{row['display']} {choice.unit}"
        shape = f"<path class='odd' d='M{x} {round(y - 8, 1)}l7.5 13h-15z'/>" if mark else f"<circle class='dot' cx='{x}' cy='{y}' r='{radius}'/>"
        if mark and not scale.holds(value) and labelled < LABELLED_OFF_SCALE:
            labelled += 1
            near_end = x > scale.width / 2
            shape += f"<text x='{x - 12 if near_end else x + 12}' y='{y + 4}' text-anchor='{'end' if near_end else 'start'}'>{text(shown)}</text>"
        chosen = " aria-current='true'" if row["record_id"] == choice.reading else ""
        out += (
            f"<a class='point' tabindex='-1' href='{text(choice.href('evidence', reading=row['record_id']))}'{chosen} data-x='{x}' data-y='{y}' "
            f"data-v='{text(shown)}' data-d='{moment(row['observed_at'])}' data-n='{text(note)}' "
            f"aria-label='{text(shown)}, {moment(row['observed_at'])}{', ' + text(note) if note else ''}'>{shape}</a>"
        )
    return out


def _events(marks: list[tuple[str, str, str]], scale: _Scale) -> str:
    """Medication entries (filled) and calendar records (open) on their dates, below the axis line."""
    out = ""
    for kind, on, name in marks:
        x, y = scale.x(_instant(on)), scale.height - BOTTOM + 14
        if LEFT <= x <= scale.width - RIGHT:
            out += f"<path class='event {kind}' d='M{x} {y - 5}l5 5l-5 5l-5-5z'><title>{text(name)}, {text(on[:10])}</title></path>"
    return out


def _svg(readings: list[dict[str, Any]], choice: Choice, marks: list[tuple[str, str, str]], size: tuple[int, int, str]) -> str:
    scale = _scale(readings, choice, size)
    grid = "".join(
        f"<line class='grid-line' x1='{LEFT}' y1='{scale.y(mark)}' x2='{scale.width - RIGHT}' y2='{scale.y(mark)}'/>"
        f"<text x='{LEFT - 8}' y='{scale.y(mark) + 4}' text-anchor='end'>{format(mark, ',f')}</text>"
        for mark in scale.marks
    )
    latest = readings[-1]
    label = ""
    if "quality" not in latest and len(readings) > 1:
        x, y = scale.x(_instant(latest["observed_at"])), scale.y(Decimal(latest["value"]))
        drop = 20 if y > scale.y(Decimal(readings[-2]["value"])) else -11  # on the side the line does not come from
        label = f"<text class='last' x='{min(x + 6, scale.width - 4)}' y='{round(y + drop, 1)}' text-anchor='end'>{text(latest['display'])}</text>"
    if len(readings) == 1 and not choice.first:
        axis = f"<text x='{scale.x(_instant(latest['observed_at']))}' y='{scale.height - 14}' text-anchor='middle'>{text(latest['observed_at'][:10])}</text>"
    else:
        axis = _date_axis(scale, 5 if size is WIDE else 2)
    crowded = " crowded" if len(readings) > CROWDED else ""
    return (
        f"<svg class='{size[2]}{crowded}' viewBox='0 0 {scale.width} {scale.height}' role='group' aria-label='{text(choice.measure)} by date'>"
        f"{_gap_bands(readings, scale)}{grid}<text x='{LEFT - 8}' y='{TOP - 14}' text-anchor='end'>{text(choice.unit)}</text>"
        f"<line class='hair' x1='0' x2='0' y1='{TOP}' y2='{scale.height - BOTTOM}'/>{_lines(readings, scale)}{_points(readings, scale, choice)}{label}"
        f"{_events(marks, scale)}{axis}</svg>"
    )


_KEY = {
    "dot": "<circle class='dot' cx='7' cy='7' r='4.5'/>",
    "odd": "<path class='odd' d='M7 1l6 11h-12z'/>",
    "med": "<path class='event med' d='M7 2l5 5l-5 5l-5-5z'/>",
    "cal": "<path class='event' d='M7 2l5 5l-5 5l-5-5z'/>",
}


def _key(readings: list[dict[str, Any]], marks: list[tuple[str, str, str]]) -> str:
    kinds = {kind for kind, _on, _name in marks}
    rows = [("dot", "Reading")]
    rows += [("odd", "Reading to check")] if any("quality" in row for row in readings) else []
    rows += [("med", "Medication entry")] if "med" in kinds else []
    rows += [("cal", "Calendar record")] if "cal" in kinds else []
    if len(rows) == 1:
        return ""
    return "<ul class='key'>" + "".join(f"<li><svg viewBox='0 0 14 14' aria-hidden='true'>{_KEY[kind]}</svg>{label}</li>" for kind, label in rows) + "</ul>"


# ---- the words around it ------------------------------------------------------------------------------------------------------------------------------


def _signed(value: str) -> str:
    return value if value.startswith("-") or not value.strip("0.") else f"+{value}"


def _origin(reading: dict[str, Any]) -> str:
    """Where a comparison reading came from, named for the owner, wherever it sits in the period."""
    return SOURCES.get(str(reading.get("source", "")), "source not named")


def change(history: dict[str, Any], measure: str, unit: str) -> str:
    """What changed over the period, as the Core worked it out, or why nothing is compared. Both ends of the comparison name their source, even when
    they are older than the readings on this page."""
    trend = history.get("trend") or {}
    state = trend.get("state")
    if state == "recorded_change":
        first, latest, exact = trend["first"], trend["latest"], trend["change"]
        shown = display_value(measure, unit, Decimal(exact))
        extra = f" (exactly {_signed(exact)})" if Decimal(shown) != Decimal(exact) else ""
        return (
            f"{_signed(shown)} {unit}{extra} since {first['date']}, when it was {first['value']} {unit} ({_origin(first)}). "
            f"The latest reading is {latest['value']} {unit} on {latest['date']} ({_origin(latest)}). "
            "First and latest reading of this period; other readings are on the chart."
        )
    return {
        "one_reading": "One reading is not a trend. A second reading on another day will allow a comparison.",
        "insufficient_dates": "All of these readings are from one day, so there is no trend yet.",
        "ambiguous": "Not compared: the readings on the first or last day disagree.",
        "unusual_endpoint": "Not compared: the first or latest reading needs checking.",
    }.get(str(state), "No comparison is available.")


def quality_note(history: dict[str, Any], unit: str) -> str:
    """How readings were checked for mistakes, in plain words, with the limits used."""
    check = history["quality_check"]
    if check["state"] != "checked":
        return "Atlas has no limits for this measure and unit, so these readings were not checked for typing mistakes."
    middle = f" and against {check['median']} {unit}, the middle of your readings" if "median" in check else ""
    return f"Checked for typing and unit mistakes against {check['low']} to {check['high']} {unit}{middle}. These are not healthy ranges."


def _gap_words(history: dict[str, Any]) -> str:
    """The longest breaks in the whole period, named by day, with how many more there are. Empty when there are none."""
    gaps = history.get("gaps") or {}
    if not gaps.get("count"):
        return ""
    named = "; ".join(f"{gap['from']} to {gap['to']} ({gap['days']} days)" for gap in gaps["longest"])
    more = f", and {gaps['count'] - len(gaps['longest'])} more" if gaps["count"] > len(gaps["longest"]) else ""
    return f"{named}{more}"


def coverage_words(history: dict[str, Any]) -> str:
    """How far the period's readings reach and where they stop, for the whole period and not only the readings on this page."""
    coverage = history.get("coverage")
    if not coverage:
        return ""
    days = coverage["days"]
    out = f"Readings run from {coverage['first']} to {coverage['last']}, on {days} {'day' if days == 1 else 'days'}."
    gaps = _gap_words(history)
    return f"{out} Days without readings: {gaps}." if gaps else out


def _gap_note(history: dict[str, Any]) -> str:
    gaps = _gap_words(history)
    return f"<p class='note'>The line stops where there are no readings: {gaps}.</p>" if gaps else ""


def original_for(post: Post | None, history: dict[str, Any] | None, choice: Choice) -> dict[str, Any] | None:
    """UC-018: the chosen reading's original, checked by the Core now, or None when no reading is chosen or it is not in view. An owner entry has no file."""
    row = next((item for item in (history or {}).get("readings", []) if item["record_id"] == choice.reading), None) if choice.reading else None
    if row is None:
        return None
    if row.get("source") == "owner_entry":
        return {"state": "unavailable", "reason": "no_source_file"}
    answer = post(ORIGINAL, {"record_id": choice.reading}) if post is not None else None
    return answer if answer is not None else {"state": "no_answer"}


def _same_again(original: dict[str, Any]) -> str:
    """UC-018: the same reading in other rows of the export is said, not hidden; the row shown is the first of them. A locator kept before
    repeats were counted has no count, so the page says the number is not known rather than none."""
    if "duplicates" not in original:
        return (
            " This reading was imported before Atlas counted repeated rows, so the row shown may be one of several equal rows; how many there are is not known."
        )
    count = original["duplicates"]
    if not isinstance(count, int) or count <= 0:
        return ""
    return f" The same reading also appears in {count} other row{'s' if count != 1 else ''} of this export; the row shown is the first of them."


def _identity(original: dict[str, Any]) -> str:
    """UC-018: which file and row these are, by content, and whether other imported files carried the reading too."""
    if "file_sha256" not in original:
        return ""
    others = int(original.get("other_files", 0))
    also = f" {others} other imported file{'s' if others != 1 else ''} carried this reading too." if others else ""
    return f"<p class='meta'>File digest {text(original['file_sha256'])}<br>Row digest {text(original['row_sha256'])}.{also}</p>"


def _original(original: dict[str, Any] | None) -> str:
    """The original of the chosen reading: its own row as the file holds it when the file still matches, otherwise the state and why."""
    if original is None:
        return ""
    if original.get("state") == "ready":
        facts = "".join(f"<dt>{text(ORIGINAL_LABELS.get(key, key))}</dt><dd>{text(value)}</dd>" for key, value in original["attributes"].items())
        return (
            f"<section class='original' id='original'><h4>Original record</h4><p>Record {text(original['row'])} in {text(original['file'])}, "
            f"unchanged since Atlas imported it. This is the row as the file holds it.{_same_again(original)}</p><dl>{facts}</dl>{_identity(original)}</section>"
        )
    words = ORIGINAL_WORDS.get(str(original.get("reason") or original.get("state")), ORIGINAL_WORDS["no_answer"])
    return f"<section class='original' id='original'><h4>Original record</h4><p>{text(words)}</p></section>"


def _evidence(readings: list[dict[str, Any]], choice: Choice, original: dict[str, Any] | None = None) -> str:
    at = next((index for index, row in enumerate(readings) if row["record_id"] == choice.reading), None)
    if at is None:
        words = "That reading is not in this view." if choice.reading else "Choose a point to see where the reading came from."
        return f"<div class='evidence' id='evidence'><p>{words}</p></div>"
    row = readings[at]
    mark = (
        f"<dt>Check</dt><dd><span class='to-check'>{text(MARKS[row['quality']][0])}.</span> {text(MARKS[row['quality']][1])} The reading was not changed.</dd>"
        if "quality" in row
        else ""
    )
    rounded = f" (shown as {text(row['display'])})" if row["display_is_rounded"] else ""
    step = (
        f"<p class='next'>Next step: {text(NEXT_STEPS.get(row.get('source', ''), NEXT_STEPS['']))} before you rely on it. Record {text(row['record_id'])}.</p>"
        if "quality" in row
        else ""
    )
    beside = [(at - 1, "Earlier reading"), (at + 1, "Later reading")]
    steps = "".join(
        f"<a href='{text(choice.href('evidence', reading=readings[index]['record_id']))}'>{label}</a>" for index, label in beside if 0 <= index < len(readings)
    )
    return (
        f"<div class='evidence' id='evidence'><h3>{text(row['display'])} {text(choice.unit)} on {row['observed_at'][:10]}</h3><dl>"
        f"<dt>Exact value</dt><dd>{text(row['value'])} {text(choice.unit)}{rounded}</dd><dt>Recorded</dt><dd>{moment(row['observed_at'])}</dd>"
        f"<dt>Basis</dt><dd>{text(row['basis'])}</dd><dt>Source</dt><dd>{text(SOURCES.get(row.get('source', ''), 'not named'))}</dd>"
        f"<dt>Record</dt><dd>{text(row['record_id'])}</dd>{mark}</dl>{step}{_original(original)}<nav aria-label='Readings beside this one'>{steps}</nav></div>"
    )


def _plot_values(readings: list[dict[str, Any]], choice: Choice) -> str:
    """Every plotted value as text for screen readers (the chart's points are out of the tab order and their labels are not read as a list)."""
    items = "".join(
        f"<li>{text(moment(row['observed_at']))}: {text(row['display'])} {text(choice.unit)}"
        f"{', ' + text(MARKS[row['quality']][0]) if 'quality' in row else ''}</li>"
        for row in readings
    )
    return f"<ul class='visually-hidden'>{items}</ul>"


def _table(readings: list[dict[str, Any]], choice: Choice) -> str:
    rows = "".join(
        f"<tr><td><a href='{text(choice.href('evidence', reading=row['record_id']))}'>{moment(row['observed_at'])}</a></td><td>{text(row['value'])}</td>"
        f"<td>{text(row['basis'])}</td><td>{text(SOURCES.get(row.get('source', ''), 'not named'))}</td><td>{text(MARKS[row['quality']][0]) if 'quality' in row else ''}</td></tr>"
        for row in reversed(readings)
    )
    return (
        f"<details class='fold'><summary>These readings as a table</summary><table><thead><tr><th>Recorded</th><th>Exact value, {text(choice.unit)}</th><th>Basis</th>"
        f"<th>Source</th><th>Check</th></tr></thead><tbody>{rows}</tbody></table></details>"
    )


def tiles(measures: list[dict[str, Any]], choice: Choice) -> str:
    """Every measure with its latest value; choosing one opens its history."""
    out = ""
    for item in measures:
        measure, unit, latest = str(item["measure"]), str(item["unit"]), item["latest"]
        current = " aria-current='true'" if (measure, unit) == (choice.measure, choice.unit) else ""
        try:
            shown = display_value(measure, unit, Decimal(str(latest["value"])))
        except InvalidOperation:
            shown = str(latest["value"])
        count = item["count"]
        out += (
            f"<a class='card' href='{text(choice.href(metric=json.dumps([measure, unit])))}'{current}><span>{text(measure)}</span><strong>{text(shown)} <small style='display:inline'>{text(unit)}</small></strong>"
            f"<small>{text(latest['date'])} · {text(count)} {'reading' if count == 1 else 'readings'}</small></a>"
        )
    return f"<nav class='tiles' aria-label='Measures'>{out}</nav>"


def _filters(choice: Choice) -> str:
    pills = "".join(f"<a href='{text(choice.href(span=key))}'{' aria-current=true' if key == choice.span else ''}>{label}</a>" for key, label, _days in RANGES)
    return (
        f"<form class='filters' method='get' action='/health#history'><div class='pill-row' role='group' aria-label='Period'>{pills}</div>"
        f"<input type='hidden' name='metric' value='{text(choice.metric)}'><input type='hidden' name='range' value='custom'><input type='hidden' name='find' value='{text(choice.find)}'>"
        f"<label>From <input type='date' name='first' value='{choice.first}'></label><label>To <input type='date' name='last' value='{choice.last}'></label>"
        "<button type='submit'>Show these dates</button></form>"
    )


def _medication_card(entries: list[dict[str, Any]], has_earlier: bool) -> str:
    items = "".join(
        f"<li id='med-{index}'><strong>{text(row['name'])}</strong><br><small>{text(row['recorded_at'][:10])}{' · ' + text(row['note']) if row.get('note') else ''}</small></li>"
        for index, row in enumerate(entries)
    )
    earlier = "<p class='note'>Only your 50 newest entries are read here.</p>" if has_earlier else ""
    return (
        f"<section class='card'><h2>Your medication entries in this period</h2>{f'<ul>{items}</ul>' if items else '<p>None recorded.</p>'}{earlier}</section>"
    )


def _calendar_card(found: tuple[list[dict[str, Any]], bool] | None, choice: Choice) -> str:
    if found is None:
        return "<section class='card'><h2>Appointments</h2><p>Your calendar records could not be read. <a href='/consent'>Check what Atlas may read</a>.</p></section>"
    rows = matching_events(found[0], choice)
    items = "".join(
        f"<li><strong>{text(row.get('title') or 'Untitled')}</strong><br><small>{text(event_day(row))}{' · ' + text(place) if (place := (row.get('fields') or {}).get('location')) else ''}</small></li>"
        for row in rows[:LISTED_EVENTS]
    )
    more = f"<p class='note'>{len(rows) - LISTED_EVENTS} more. Search to narrow them.</p>" if len(rows) > LISTED_EVENTS else ""
    partial = "" if found[1] else "<p class='note'>Only part of your calendar was read.</p>"
    hidden = {"metric": choice.metric, "range": choice.span, **(choice.dates() if choice.span == "custom" else {})}
    keep = "".join(f"<input type='hidden' name='{name}' value='{text(value)}'>" for name, value in hidden.items())
    return (
        "<section class='card' id='appointments'><h2>Appointments</h2><p class='note'>Your calendar records from this period onwards. Atlas does not guess which are medical; search for the ones you mean.</p>"
        f"<form method='get' action='/health#appointments'>{keep}<label>Search your calendar <input name='find' value='{text(choice.find)}' maxlength='80'></label> <button type='submit'>Search</button></form>"
        f"{f'<ul>{items}</ul>' if items else '<p>No calendar records match.</p>'}{more}{partial}</section>"
    )


def _notes(history: dict[str, Any], choice: Choice) -> str:
    shown, total, offset = len(history["readings"]), history["total"], history["offset"]
    out = f"<p class='notice' role='status'>{text(choice.notice)}</p>" if choice.notice else ""
    if history.get("restarted"):
        out += "<p class='notice' role='status'>Your records changed, so the newest readings are shown.</p>"
    if shown < total:
        links = f" <a href='{text(choice.href(cursor=history['next_cursor']))}'>Show earlier readings</a>" if history["next_cursor"] else ""
        links += f" <a href='{text(choice.href(cursor=''))}'>Show the newest</a>" if offset else ""
        out += f"<p class='note'>The chart shows {shown} of {total} readings in this period.{links}</p>"
    if history.get("coverage"):
        out += f"<p class='note'>{text(coverage_words(history))}</p>"
    if history["undated"]:
        out += f"<p class='note'>Readings without a date, not on the chart: {history['undated']}.</p>"
    return out


def section(
    history: dict[str, Any] | None,
    choice: Choice,
    measures: list[dict[str, Any]],
    log: dict[str, Any] | None,
    calendar: tuple[list[dict[str, Any]], bool] | None,
    original: dict[str, Any] | None = None,
) -> str:
    """The measures, the chosen one's chart with its evidence, and the medication and calendar records beside it."""
    heading = f"<section class='history' id='history'><h2>{text(choice.measure)}</h2>{_filters(choice)}"
    state = (history or {}).get("state")
    if history is None or state not in {"ready", "empty"}:
        # UC-018: with no current read, the summary figures are withheld too, not shown as if current.
        words = {
            "denied": "Your permission for health records is off, so nothing was read, and no figures are shown.",
            "changed": "Your records are changing. Open this page again in a moment. No figures are shown until then.",
        }
        return f"{heading}<p role='status'>{words.get(str(state), 'The Core did not answer, so no readings or figures are shown.')}</p></section>"
    top = f"{tiles(measures, choice)}{heading}"
    entries = medications_between(log, choice)
    dossier = text(choice.href("", "/health/dossier", metric=choice.metric))
    foot = (
        f"<p><a class='btn' href='{dossier}'>Prepare an appointment dossier</a></p></section>"
        f"<div class='beside'>{_medication_card(entries, bool((log or {}).get('has_earlier'))) if log is not None else ''}{_calendar_card(calendar, choice)}</div>"
    )
    if state == "empty":
        return f"{top}{_notes(history, choice)}<p>No readings in this period.</p>{foot}"
    readings = history["readings"]
    latest = readings[-1]
    marks = [("med", row["recorded_at"], str(row["name"])) for row in entries]
    marks += [("cal", event_day(row), str(row.get("title") or "Untitled")) for row in matching_events(calendar[0], choice)] if calendar and choice.find else []
    drawn = _scale(readings, choice, WIDE)
    marks = [mark for mark in marks if drawn.start <= _instant(mark[1]) <= drawn.end]  # the list beside the chart still names every one
    flagged = (
        f"<p><span class='to-check'>{history['flagged']} {'reading needs' if history['flagged'] == 1 else 'readings need'} checking.</span> Nothing was changed; choose a triangle to see why.</p>"
        if history["flagged"]
        else ""
    )
    warn = f" · <span class='to-check'>{text(MARKS[latest['quality']][0])}</span>" if "quality" in latest else ""
    hint = "Use the arrow keys to move between readings and Enter to open one."
    return (
        f"{top}<p class='hero'>{text(latest['display'])} <span>{text(choice.unit)}</span></p>"
        f"<p class='meta'>{'Latest' if not history['offset'] else 'Latest shown'}, {moment(latest['observed_at'])}{warn}</p>"
        f"<p class='change'>{text(change(history, choice.measure, choice.unit))}</p>{flagged}{_notes(history, choice)}"
        f"<div class='plot' id='plot' tabindex='0' role='group' aria-label='Chart of {text(choice.measure)}, {len(readings)} readings. {hint}'>"
        f"{_svg(readings, choice, marks, WIDE)}{_svg(readings, choice, marks, NARROW)}<div class='tip' id='plot-tip' role='status' hidden></div>"
        f"{_plot_values(readings, choice)}</div>"
        f"{_key(readings, marks)}{_gap_note(history)}{_evidence(readings, choice, original)}{_table(readings, choice)}<p class='note'>{text(quality_note(history, choice.unit))}</p>{foot}{SCRIPT}"
    )
