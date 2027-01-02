"""PAGE-01 on the website: one page per screen, read from the Core's GET /v1/pages/{page} and drawn, each in its own layout.

The Core computes every number; this module only draws. Bar lengths, ring shares and line heights are proportions of the Core's own values, and
dates are only rewritten for reading ("26 Dec"). The Photos wall, the trip map and the reading lines use what the website already serves to the
signed-in owner: the photo catalogue, the Travel records and the Health history. A destination is placed on the map from the bundled offline
city list when the Core sent no pin, so nothing leaves this computer. A page with nothing to draw shows only a quiet picture of the page.
"""

from __future__ import annotations

import html
import itertools
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime
from itertools import groupby
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

PAGE_NAMES = ("today", "money", "health", "photos", "energy", "travel", "documents")
TITLES = {
    "today": "Today",
    "money": "Finance",
    "health": "Health",
    "photos": "Photos",
    "energy": "Home",
    "travel": "Travel",
    "documents": "Documents",
}
SECTION = {"documents": "search", "money": "finance", "energy": "house"}  # page -> its key in the menu
TITLE_CATEGORY_PREFIX, TREND_PREFIX = "Spending by category", "30-day trend"  # the Core's visual titles (pages.py) that these screens draw
TRIPS_PATH = "/v1/records/travel"
HISTORY_PATH = "/v1/health/history"
MAX_MEASURES, MAX_POINTS = 6, 90  # reading lines on the Health page, and the newest readings drawn on one line
EVENTS_SHOWN = 8
THINGS_SHOWN = 10  # what the photos show most, as small chips
WALL = 60  # photos on the wall; the rest is one tap away
PLACES_SHOWN = 6
PIN_TURNS_AT = 0.72  # a pin this far to the right shows its label on its left
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
MONTHS_LONG = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£", "INR": "₹"}
_NUMBER = re.compile(r"-?[0-9][0-9,]*(?:\.[0-9]+)?")
_ISO = re.compile(r"\b(\d{4})-(\d{2})(?:-(\d{2}))?\b")
_MONEY = re.compile(r"\b(EUR|USD|GBP|INR) (?=[\d-])")
_COUNTRIES = Path(__file__).with_name("static") / "map" / "countries.txt"  # Natural Earth 1:110m country outlines (public domain), as one SVG path

ICONS = {
    "money": "M4 19V9m6 10V5m6 14v-7m4 7H2",
    "wellbeing": "M3 12h4l2-6 4 12 2-6h6",
    "papers": "M7 3h7l5 5v13H7zM14 3v5h5M10 13h6M10 17h6",
    "inbox": "M4 6h16v12H4zM4 7l8 6 8-6",
    "travel": "M10.5 13.5 3 11l1.5-1.5 7 .5L16 5.500a1.600 1.600 0 0 1 2.500 2.500L14 12.500l.5 7L13 21z",
    "photos": "M4 5h16v14H4zM4 16l4.500-4.500L12 15l2.500-2.500L20 17",
    "energy": "M13 3 5 14h6l-1 7 8-11h-6z",
    "scan": "M20 11a8 8 0 1 0-2.300 6M20 5v6h-6",
    "add": "M12 5v14M5 12h14",
}
AREA_LINKS = {
    "money": "/pages/money",
    "wellbeing": "/pages/health",
    "papers": "/pages/documents",
    "inbox": "/home",
    "travel": "/pages/travel",
    "photos": "/pages/photos",
}


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


def _icon(name: str) -> str:
    return f"<svg class='i' viewBox='0 0 24 24' aria-hidden='true' focusable='false'><path d='{ICONS[name]}'/></svg>"


def _amount(text: object) -> float:
    """The first number in a Core value text, for a length or a height only."""
    found = _NUMBER.search(str(text or ""))
    return float(found.group(0).replace(",", "")) if found else 0.0


def words(text: object) -> str:
    """A Core text for reading: 2026-12-26 as 26 Dec, 2026-12 as December, EUR 12.00 as €12.00. No figure is changed."""

    def day(match: re.Match[str]) -> str:
        year, month, dom = match.groups()
        if not 1 <= int(month) <= len(MONTHS):
            return match.group(0)
        if dom is None:
            return MONTHS_LONG[int(month) - 1]
        return f"{int(dom)} {MONTHS[int(month) - 1]}" + ("" if int(year) == date.today().year else f" {year}")  # noqa: DTZ011 - the day on this computer

    return _MONEY.sub(lambda m: SYMBOLS[m.group(1)], _ISO.sub(day, str(text)))


def _title(text: object) -> str:
    said = words(text)
    return said[:1].upper() + said[1:]


def _figure(value: object) -> str:
    """A large number that never wraps; the cents are smaller."""
    said = _e(words(value))
    said = re.sub(r"(\d)(\.\d\d)(?!\d)", r"\1<small>\2</small>", said)
    return f"<div class='figure'>{said}</div>"


def _day(raw: object) -> date | None:
    try:
        return date.fromisoformat(str(raw or "")[:10])
    except ValueError:
        return None


# -- marks ------------------------------------------------------------------------------------------------------------------------------------


def _columns(items: Sequence[Mapping[str, str]], *, newest_first: bool = True) -> str:
    """One column per item, oldest on the left. The newest is the strong one; every column says its value when pointed at or focused."""
    rows = list(items)[::-1] if newest_first else list(items)
    top = max((_amount(row.get("value")) for row in rows), default=0.0) or 1.0
    bars = "".join(
        f"<li tabindex='0' data-tip='{_e(_title(row.get('label', '')))} · {_e(words(row.get('value', '')))}'>"
        f"<i style='height:calc((100% - 24px)*{max(0.03, _amount(row.get('value')) / top):.3f})'></i><span>{_e(_short(row.get('label', '')))}</span></li>"
        for row in rows
    )
    return f"<ol class='columns'>{bars}</ol>"


def _short(label: object) -> str:
    """The label under a column: a month as Dec, a day as its number, anything else as it is."""
    found = _ISO.fullmatch(str(label))
    if not found:
        return str(label)
    return str(int(found.group(3))) if found.group(3) else MONTHS[int(found.group(2)) - 1]


def _bars(items: Sequence[Mapping[str, str]], *, coloured: bool = False) -> str:
    """Rows with a thin bar, each as long as its share of the largest item."""
    top = max((_amount(item.get("value")) for item in items), default=0.0) or 1.0
    rows = "".join(
        f"<div class='bar-row'>{f'<em class=c{n % 6 + 1}></em>' if coloured else ''}<span>{_e(_title(item.get('label', '')))}</span><b>{_e(words(item.get('value', '')))}</b>"
        f"<span class='bar'><i {f'class=c{n % 6 + 1} ' if coloured else ''}style='width:{max(2.0, _amount(item.get('value')) / top * 100):.0f}%'></i></span></div>"
        for n, item in enumerate(items)
    )
    return f"<div class='bars'>{rows}</div>"


def _line(points: Sequence[tuple[str, float, str]], *, tips: bool = True) -> str:
    """A smooth line with a soft fill. `points` are (day, value, value text), oldest first; the curve never overshoots a reading."""
    if len(points) < 2:  # noqa: PLR2004 - a line needs two points
        return ""
    low, high = min(p[1] for p in points), max(p[1] for p in points)
    span = (high - low) or 1.0
    xy = [(n / (len(points) - 1) * 1000, 270 - (p[1] - low) / span * 230) for n, p in enumerate(points)]
    path = f"M{xy[0][0]:.1f} {xy[0][1]:.1f}"
    for (x0, y0), (x1, y1) in itertools.pairwise(xy):
        mid = (x0 + x1) / 2
        path += f"C{mid:.1f} {y0:.1f} {mid:.1f} {y1:.1f} {x1:.1f} {y1:.1f}"
    hits = ""
    if tips:
        width = 100 / len(points)
        hits = "".join(
            f"<li tabindex='0' style='left:{x / 10 - width / 2:.2f}%;width:{width:.2f}%;--y:{y / 3:.1f}%' data-tip='{_e(words(day))} · {_e(text)}'></li>"
            for (x, y), (day, _value, text) in zip(xy, points, strict=True)
        )
    end = f"<b class='end' style='left:100%;top:{xy[-1][1] / 3:.1f}%'></b>"
    return (
        f"<div class='line'><svg viewBox='0 0 1000 300' preserveAspectRatio='none' role='img' aria-label='{_e(words(points[0][0]))} to {_e(words(points[-1][0]))}'>"
        f"<path class='fill' d='{path}V300H0Z'/><path class='stroke' pathLength='1' d='{path}'/></svg>{end}<ol>{hits}</ol></div>"
    )


def _donut(items: Sequence[Mapping[str, str]], centre: str = "", note: str = "") -> str:
    """A ring split by each item's share of the total, with the Core's total in the middle and the items beside it."""
    amounts = [max(0.0, _amount(item.get("value"))) for item in items]
    total = sum(amounts)
    if total <= 0:
        return ""
    offset, segments = 0.0, []
    for n, (item, amount) in enumerate(zip(items, amounts, strict=True)):
        share = amount / total * 100
        if share > 0:
            gap = 0.8 if len(items) > 1 else 0.0
            segments.append(
                f"<circle class='c{n % 6 + 1}' cx='60' cy='60' r='50' pathLength='100' stroke-dasharray='{max(0.4, share - gap):.2f} {100 - max(0.4, share - gap):.2f}' "
                f"stroke-dashoffset='{-offset:.2f}' transform='rotate(-90 60 60)'><title>{_e(_title(item.get('label', '')))} · {_e(words(item.get('value', '')))}</title></circle>"
            )
        offset += share
    middle = f"<div class='hole'><b>{_e(words(centre))}</b><span>{_e(note)}</span></div>" if centre else ""
    return f"<div class='donut-wrap'><div class='ring'><svg class='donut' viewBox='0 0 120 120' role='img' aria-label='Shares'>{''.join(segments)}</svg>{middle}</div>{_bars(items, coloured=True)}</div>"


def _coordinate(value: object, limit: float) -> float | None:
    """A latitude or longitude, or None when it is missing, not a number, or out of range."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if abs(number) <= limit else None  # NaN fails the comparison too


def _map(items: Sequence[Mapping[str, Any]], visual_index: int = 0, *, ratio: float = 2.4) -> str:
    """The country outlines framed around the pins. Each pin is named on the map and opens its trip card below. No tiles and no outside files."""
    pins = []
    for item in items:
        lat, lon = _coordinate(item.get("latitude"), 90.0), _coordinate(item.get("longitude"), 180.0)
        if lat is not None and lon is not None:
            pins.append((item, (lon + 180.0) * 10, (90.0 - lat) * 10))
    xs, ys = [x for _, x, _ in pins] or [1800.0], [y for _, _, y in pins] or [450.0]
    width = max(900.0, (max(xs) - min(xs)) * 1.35, (max(ys) - min(ys)) * 1.7 * ratio)
    width = min(width, 3600.0)
    height = width / ratio
    left = min(max((min(xs) + max(xs)) / 2 - width / 2, 0.0), 3600.0 - width)
    top = min(max((min(ys) + max(ys)) / 2 - height / 2, 0.0), max(0.0, 1800.0 - height))
    marks = "".join(
        f"<a class='pin{' left' if (x - left) / width > PIN_TURNS_AT else ''}' href='#map{visual_index}-{n}' style='left:{(x - left) / width * 100:.2f}%;top:{(y - top) / height * 100:.2f}%;--n:{n}' "
        f"title='{_e(item.get('detail', ''))}'><i></i><span>{_e(item.get('title', ''))}</span></a>"
        for n, (item, x, y) in enumerate(pins)
    )
    try:
        land = _COUNTRIES.read_text(encoding="ascii")
    except OSError:
        land = ""
    return (
        f"<div class='map' style='--ratio:{ratio}'><svg viewBox='{left:.0f} {top:.0f} {width:.0f} {height:.0f}' preserveAspectRatio='xMidYMid slice' role='img' aria-label='{len(pins)} places on the map'>"
        f"<path d='{land}'/></svg>{marks}</div>"
    )


# -- one Core visual, for a screen that has its own layout --------------------------------------------------------------------------------------


def _visual(visual: Mapping[str, Any], visual_index: int = 0) -> str:
    kind, title = str(visual.get("kind", "")), visual.get("title", "")
    items = [dict(i) for i in visual.get("items", []) if isinstance(i, dict)]
    value = visual.get("value", "")
    if kind == "map":
        return f"<section class='tilecard wide bare' data-kind='map'>{_map(items, visual_index)}</section>"
    if kind == "ring":
        body = _donut(items, str(value))
    elif kind == "timeline":
        body = _figure(value) + _columns(items)
    elif kind == "track":
        points = [(str(i.get("label", ""))[:10], _amount(i.get("value")), words(i.get("value", ""))) for i in items if _NUMBER.search(str(i.get("value", "")))]
        body = _line(points) or _bars(items)
    elif kind == "split":
        body = _figure(value) + _bars(items)
    else:
        body = (
            "<ul class='rows'>"
            + "".join(f"<li><span>{_e(_title(i.get('label', '')))}</span><b>{_e(words(i.get('value', '')))}</b></li>" for i in items)
            + "</ul>"
        )
    return f"<section class='tilecard' data-kind='{_e(kind)}'><h2>{_e(_title(title))}</h2>{body}</section>"


def core_visuals(fetch: Any, name: str, title_prefix: str) -> str:
    """Only the Core's visuals for one page whose title starts with `title_prefix`; "" when the Core does not return one."""
    drawn = "".join(_visual(v, k) for k, v in enumerate(_answer(fetch, name).get("visuals", [])) if str(v.get("title", "")).startswith(title_prefix))
    return f"<style>{ALONE_CSS}</style><div class='page alone'>{drawn}</div>" if drawn else ""


def _answer(fetch: Any, name: str) -> dict[str, Any]:
    """The Core's page body with only usable visuals; {} when the Core did not answer or has no granted source."""
    value = fetch(f"/v1/pages/{name}") if fetch is not None else None
    if not isinstance(value, dict) or value.get("status") != "ok":
        return {}
    return {**value, "visuals": [v for v in value.get("visuals", []) if isinstance(v, dict)]}


def _find(answer: Mapping[str, Any], title: str) -> dict[str, Any] | None:
    return next((v for v in answer.get("visuals", []) if str(v.get("title", "")).startswith(title)), None)


def _empty(name: str = "") -> str:
    """Nothing to show yet: a quiet picture of the page and one line saying so, so that it does not read as broken. No button."""
    icon = {"money": "money", "health": "wellbeing", "documents": "papers", "travel": "travel", "photos": "photos", "energy": "energy"}.get(name, "photos")
    return f"<section class='empty-frame' data-kind='empty'><div class='ghosts' aria-hidden='true'><i></i><i></i><i></i></div>{_icon(icon)}<p>Nothing here yet.</p></section>"


# -- the pages ----------------------------------------------------------------------------------------------------------------------------------


def _change(answer: Mapping[str, Any]) -> str:
    """The Core's own card about the change on last month, as a small chip."""
    card = next((c for c in answer.get("insights", []) if "change" in str(c.get("title", "")).lower() and c.get("kind") == "money"), None)
    if card is None:
        return ""
    return f"<span class='chip'>{_e(words(card.get('value', '')))} <em>{_e(words(card.get('detail', '')))}</em></span>"


def _steps(items: Sequence[Mapping[str, str]]) -> str:
    return "".join(f"<li><span>{_e(_title(i['label']))}</span><b>{_e(words(i['value']))}</b></li>" for i in items[:3])


def _bills(ctx: SimpleNamespace) -> str:
    """The next planned bills, each with its day: what is still to be paid."""
    summary = ctx.fetch("/v1/finance/summary") if ctx.fetch is not None else None
    ahead = sorted((b for b in (summary or {}).get("planned_bills") or [] if str(b.get("due_date")) >= ctx.today.isoformat()), key=lambda b: str(b["due_date"]))
    return "".join(
        f"<li><i class='day'>{_e(words(b['due_date']))}</i><span>{_e(b.get('description'))}</span><b>{_e(words(str(b.get('currency')) + ' ' + str(b.get('amount'))))}</b></li>"
        for b in ahead[:4]
    )


def _money(answer: Mapping[str, Any], ctx: SimpleNamespace) -> str:
    months, ring, ahead = _find(answer, "Spending by month"), _find(answer, TITLE_CATEGORY_PREFIX), _find(answer, "Month-end balance")
    out = ""
    if months:
        latest = months["items"][0]["label"]
        out += (
            f"<section class='hero ledger' data-kind='timeline'><div class='hero-say'><h2>Spent in {_e(words(latest))}</h2>{_figure(months['value'])}{_change(answer)}</div>"
            f"{_columns(months['items'])}</section>"
        )
    cells = ""
    if ring:
        cells += f"<section class='tilecard {'w7' if ahead else 'w12'}' data-kind='ring'><h2>Where it went</h2>{_donut(ring['items'], ring['value'].split('.')[0], _short(months['items'][0]['label']) if months else '')}</section>"
    if ahead:
        cells += f"<section class='tilecard w5 calm' data-kind='list'><h2>Left at month end</h2>{_figure(ahead['value'])}<ul class='rows'>{_bills(ctx) or _steps(ahead['items'])}</ul></section>"
    used = ("Spending by month", TITLE_CATEGORY_PREFIX, "Month-end balance", "Share of the last two months")
    return out + _grid(cells + _rest(answer, used))


def _rest(answer: Mapping[str, Any], used: Sequence[str]) -> str:
    return "".join(_visual(v, 10 + k) for k, v in enumerate(answer.get("visuals", [])) if not str(v.get("title", "")).startswith(tuple(used)))


def _grid(cells: str) -> str:
    return f"<div class='bento'>{cells}</div>" if cells else ""


def readings(post: Callable[[str, dict[str, Any]], Any] | None, measure: str, unit: str) -> list[tuple[str, float, str]]:
    """The newest readings of one measure, oldest first, from the Core's Health history. [] when the Core did not answer."""
    page = post(HISTORY_PATH, {"measure": measure, "unit": unit}) if post is not None else None
    if not isinstance(page, dict) or not isinstance(page.get("readings"), list):
        return []
    rows = []
    for row in page["readings"][:MAX_POINTS]:
        when, value = str(row.get("observed_at") or row.get("date") or "")[:10], row.get("value")
        if when and _NUMBER.fullmatch(str(value)):
            rows.append((when, _amount(value), f"{value} {unit}"))
    return rows[::-1]


_MEASURE = re.compile(r"(.+) \(([^()]*)\)")
_LEAD = ("heart", "sleep", "steps", "weight")


def _measures(answer: Mapping[str, Any]) -> list[dict[str, str]]:
    found = []
    for item in (_find(answer, "Latest readings") or {}).get("items", []):
        named = _MEASURE.fullmatch(str(item.get("label", "")))
        value, _, when = str(item.get("value", "")).partition(" on ")
        if named:
            found.append({"measure": named.group(1), "unit": named.group(2), "value": value, "when": when})
    order = {word: n for n, word in enumerate(_LEAD)}
    found.sort(key=lambda m: min((n for word, n in order.items() if word in m["measure"].lower()), default=len(order)))
    return found[:MAX_MEASURES]


def _thousands(value: str) -> str:
    return f"{int(value):,}" if value.isdigit() else value


def _health(answer: Mapping[str, Any], ctx: SimpleNamespace) -> str:
    measures = _measures(answer)
    if not measures:
        return "".join(_visual(v, k) for k, v in enumerate(answer.get("visuals", [])))
    lead, *others = measures
    line = _line(readings(ctx.post, lead["measure"], lead["unit"]))
    if not line:  # no history answer: the Core's own 30-day blocks
        trend = _find(answer, f"{TREND_PREFIX}: {lead['measure']} ")
        items = trend["items"] if trend else []
        line = _line([(i["label"][:10], _amount(i["value"]), words(i["value"])) for i in items if _NUMBER.match(i["value"])])
    out = (
        f"<section class='hero pulse' data-kind='track'><div class='hero-say'><h2>{_e(_title(lead['measure']))}</h2>"
        f"<div class='figure'>{_e(_thousands(lead['value']))}<small> {_e(lead['unit'])}</small></div></div>{line}</section>"
    )
    cells = ""
    wide = {1: "w12", 2: "w6", 3: "w4", 4: "w6"}.get(len(others), "w4")
    for m in others:
        points = readings(ctx.post, m["measure"], m["unit"])
        chart = _line(points)
        if "step" in m["measure"].lower() and points:  # a daily total is a column, not a line
            chart = _columns([{"label": day, "value": text} for day, _value, text in points[-14:]], newest_first=False)
        unit = "" if m["unit"] == m["measure"] else f"<small> {_e(m['unit'])}</small>"
        cells += (
            f"<section class='tilecard {wide}'><h2>{_e(_title(m['measure']))}</h2><div class='figure'>{_e(_thousands(m['value']))}{unit}</div>{chart}</section>"
        )
    return out + _grid(cells + _rest(answer, ("Latest readings", TREND_PREFIX)))


def _src(photo: Any) -> str:
    return f"/thumb?f={quote(photo.file)}"


def _large(photo: Any) -> str:
    return f"/photos/image?f={quote(photo.file)}"


def _place(photo: Any) -> str:
    return str(photo.place or "").rsplit(",", 1)[0]


def _shot(photo: Any, *, large: bool = False, cls: str = "") -> str:
    """One photo that opens full screen in place. Its caption is the place and the day, never the file name."""
    said = " · ".join(part for part in (_place(photo), words(photo.taken[:10])) if part)
    ratio = photo.width / photo.height if photo.width and photo.height else 1.4
    return (
        f"<a class='shot {cls}' href='{_large(photo)}' data-shot data-say='{_e(said)}' style='--r:{ratio:.3f}'>"
        f"<img src='{_large(photo) if large else _src(photo)}' alt='{_e(said)}' loading='{'eager' if large else 'lazy'}'></a>"
    )


def _asks(name: str, asked: str, rows: list[tuple[str, str]]) -> str:
    """Small buttons that ask the chat about one group of photos."""
    things = "".join(
        f"<button type='submit' class='thing' name='q' value='{_e(asked + label)}'>{_e(label)} <em>{_e(count)}</em></button>" for label, count in rows
    )
    return f"<form class='things' method='post' action='/chat' aria-label='{_e(name)}'>{things}</form>"


def _photos(answer: Mapping[str, Any], ctx: SimpleNamespace) -> str:
    photos = sorted(ctx.photos, key=lambda p: p.taken, reverse=True)
    if not photos:
        return _grid("".join(_visual(v, k) for k, v in enumerate(answer.get("visuals", []))))
    out = ""
    landscape = [p for p in photos if p.width >= p.height] or photos
    if len(landscape) >= 5:  # noqa: PLR2004 - the collage holds five pictures
        cover = landscape[:1] + [p for p in photos if p is not landscape[0]][:4]
        out = "<section class='collage'>" + "".join(_shot(p, large=n == 0, cls="big" if n == 0 else "") for n, p in enumerate(cover)) + "</section>"
    named = [p for p in photos if p.place]
    groups = sorted(((k, list(g)) for k, g in groupby(sorted(named, key=_place), key=_place)), key=lambda kv: -len(kv[1]))
    if len(groups) > 1:
        chips = "<button type='button' class='place on' data-place=''><span>All</span></button>" + "".join(
            f"<button type='button' class='place' data-place='{_e(name)}'><img src='{_src(rows[0])}' alt=''><span>{_e(name)}</span></button>"
            for name, rows in groups[:PLACES_SHOWN]
        )
        out += f"<div class='places' role='group' aria-label='Places'>{chips}</div>"
    if (events := _find(answer, "Events")) is not None:  # each opens the chat on those days
        out += _asks("Events", "Show my photos from ", [(item["label"], item["value"].split()[0]) for item in events["items"][:EVENTS_SHOWN]])
    if (shown := _find(answer, "What is in them")) is not None:  # each opens the chat on it: the photo agent's finds are searchable there
        out += _asks("What is in them", "Show my photos with ", [(item["label"], item["value"].split()[0]) for item in shown["items"][:THINGS_SHOWN]])
    for month, rows in groupby(photos[:WALL], key=lambda p: p.taken[:7]):
        shots = "".join(
            f"<div class='cell' data-place='{_e(_place(p))}' style='--r:{(p.width / p.height) if p.width and p.height else 1.4:.3f}'>{_shot(p)}</div>"
            for p in rows
        )
        year = "" if month[:4] == str(date.today().year) else f" {month[:4]}"  # noqa: DTZ011 - the day on this computer
        out += (
            f"<section class='month'><h2>{MONTHS_LONG[int(month[5:7]) - 1]}{year}</h2><div class='wall'>{shots}</div></section>"
            if _ISO.fullmatch(month)
            else f"<div class='wall'>{shots}</div>"
        )
    return out


_SUFFIX = re.compile(r"\.[A-Za-z0-9]{1,5}$")


def _first_words(folder: Any, name: str) -> str:
    """The first lines of the owner's own text document, for its small sheet. '' for any other kind of file, or one outside the folder."""
    if folder is None or not name.lower().endswith((".txt", ".md")):
        return ""
    try:
        at = (folder / name).resolve()
        if folder.resolve() not in at.parents or not at.is_file():
            return ""
        with at.open("r", encoding="utf-8", errors="replace") as file:
            text = file.read(420)
    except (OSError, ValueError):
        return ""
    lines = [line.strip(" #*-\t") for line in text.splitlines()]
    kept = [line for line in lines if line][:7]
    return f"<b>{_e(kept[0])}</b>{''.join(f'<span>{_e(line)}</span>' for line in kept[1:])}" if kept else ""


def _documents(answer: Mapping[str, Any], ctx: SimpleNamespace) -> str:
    listed, kinds = _find(answer, "Documents"), _find(answer, "Documents by type")
    listed = next((v for v in answer.get("visuals", []) if v.get("title") == "Documents"), listed)
    if not listed:
        return _grid("".join(_visual(v, k) for k, v in enumerate(answer.get("visuals", []))))
    types = [str(k["label"]) for k in (kinds or {}).get("items", [])]
    legend = "".join(
        f"<li><em class='c{n % 6 + 1}'></em>{_e(k['label'])}<b>{_e(_NUMBER.search(k['value']).group(0) if _NUMBER.search(k['value']) else '')}</b></li>"
        for n, k in enumerate((kinds or {}).get("items", []))
    )
    total = sum(_amount(k["value"]) for k in (kinds or {}).get("items", [])) or 1.0
    strip = "".join(f"<i class='c{n % 6 + 1}' style='flex:{_amount(k['value']) / total:.3f}'></i>" for n, k in enumerate((kinds or {}).get("items", [])))
    sheets = ""
    for n, item in enumerate(sorted(listed["items"], key=lambda i: str(i.get("value", "")), reverse=True)):
        name = str(item["label"])
        suffix = _SUFFIX.search(name)
        kind = suffix.group(0)[1:].upper() if suffix else ""
        colour = types.index(kind) % 6 + 1 if kind in types else 6
        plain = _SUFFIX.sub("", name).replace("_", " ").replace("-", " ").strip()
        sheets += (
            f"<a class='sheet' href='/documents?name={quote(name)}' style='--n:{n}'><span class='paper'>{_first_words(ctx.docs, name) or '<i></i><i></i><i></i><i></i><i></i>'}<em class='c{colour}'>{_e(kind or 'File')}</em></span>"
            f"<strong>{_e(plain[:1].upper() + plain[1:])}</strong><small>{_e(words(item.get('value', '')))}</small></a>"
        )
    out = f"<section class='shelf-head'>{_figure(listed['value'])}<div><div class='strip-types'>{strip}</div><ul class='key'>{legend}</ul></div></section><div class='sheets'>{sheets}</div>"
    return out + _grid(_rest(answer, ("Documents",)))


def trips(fetch: Any, today: date, *, past: bool = False) -> list[dict[str, Any]]:
    """The owner's Travel records as upcoming trips (or, with `past`, the ones that are over), by start. [] when the Core did not return them."""
    listing = fetch(TRIPS_PATH) if fetch is not None else None
    rows = []
    for record in (listing or {}).get("records") or [] if isinstance(listing, dict) else []:
        data = record.get("fields") or {}
        start, end = _day(data.get("starts")), _day(data.get("ends"))
        status = data.get("journey_status", "planned")
        if (end or start) is None or ((end or start) < today) != past or status not in (("visited",) if past else ("planned", "underway")):
            continue
        rows.append(
            {
                "id": str(record.get("id", "")),
                "title": str(record.get("title", "")),
                "place": str(data.get("destination") or record.get("title", "")),
                "start": start or end,
                "end": end or start,
            }
        )
    return sorted(rows, key=lambda r: r["start"])


def past_trips(fetch: Any, today: date) -> list[dict[str, Any]]:
    """the trips the owner took: only a record marked visited is said to have happened."""
    return trips(fetch, today, past=True)


def _span(trip: Mapping[str, Any]) -> str:
    a, b = trip["start"], trip["end"]
    if a == b:
        return f"{a.day} {MONTHS[a.month - 1]}"
    return f"{a.day}–{b.day} {MONTHS[a.month - 1]}" if a.month == b.month else f"{a.day} {MONTHS[a.month - 1]} – {b.day} {MONTHS[b.month - 1]}"


def _togo(trip: Mapping[str, Any], today: date) -> tuple[str, str]:
    days = (trip["start"] - today).days
    return ("Now", "") if days <= 0 else (str(days), "day" if days == 1 else "days")


def _photo_of(place: str, photos: Sequence[Any]) -> Any:
    """One of the owner's own photos from that place, a landscape one first."""
    there = [p for p in photos if _place(p) and _place(p).lower() == place.split(",", maxsplit=1)[0].strip().lower()]
    return next((p for p in there if p.width >= p.height), there[0] if there else None)


def _travel(answer: Mapping[str, Any], ctx: SimpleNamespace) -> str:
    planned = trips(ctx.fetch, ctx.today)
    pins = [dict(i) for v in answer.get("visuals", []) if v.get("kind") == "map" for i in v.get("items", [])]
    if not pins and ctx.locate is not None:
        for trip in planned:
            at = ctx.locate(trip["place"])
            if at:
                pins.append({"title": trip["place"], "latitude": at[0], "longitude": at[1], "detail": _span(trip)})
    out = f"<section class='atlas-map' data-kind='map'>{_map(pins)}</section>" if pins else ""
    weather = {i["label"]: i["value"].split(" · ")[-1] for i in (_find(answer, "Trips") or {}).get("items", []) if str(i.get("value", "")).count(" · ") > 1}
    cards = ""
    for n, trip in enumerate(planned):
        count, unit = _togo(trip, ctx.today)
        photo = _photo_of(trip["place"], ctx.photos)
        art = f"<img src='{_large(photo)}' alt=''>" if photo is not None else f"<i class='sky s{n % 4}'></i>"
        sky = f"<span>{_e(weather[trip['title']])}</span>" if trip["title"] in weather else ""
        cards += (
            f"<article class='pass' id='map0-{n}' style='--n:{n}'><div class='art'>{art}<h2><a href='/travel?trip={quote(trip['id'])}'>{_e(trip['place'])}</a></h2></div>"
            f"<div class='stub'><b>{_e(count)}</b><small>{_e(unit)}</small></div><div class='facts'><strong>{_e(_span(trip))}</strong><span>{_e(trip['title'])}</span>{sky}</div></article>"
        )
    out += f"<div class='passes'>{cards}</div>" if cards else ""
    return out + _grid(_rest(answer, ("Trips",)))


def _energy(answer: Mapping[str, Any], ctx: SimpleNamespace) -> str:
    split = _find(answer, "Energy in the window")
    if not split:
        return ""
    report = ctx.fetch("/v1/home/energy") if ctx.fetch is not None else None
    days = ((report or {}).get("summary") or {}).get("measured_days") or [] if isinstance(report, dict) else []
    kwh = lambda wh: f"{_amount(wh) / 1000:,.1f}"  # noqa: E731 - watt-hours read as kilowatt-hours
    chart = _columns([{"label": d["day"], "value": f"{kwh(d['energy_wh'])} kWh"} for d in days], newest_first=False) if days else ""
    items = [{"label": i["label"], "value": f"{kwh(i['value'])} kWh"} for i in split["items"]]
    over = f"{len(days)} days" if days else "Measured"
    return (
        f"<section class='hero sun' data-kind='split'><div class='hero-say'><h2>{over}</h2><div class='figure'>{kwh(split['items'][0]['value'])}<small> kWh</small></div></div>{chart}</section>"
        + _grid(f"<section class='tilecard w12'>{_bars(items)}</section>" + _rest(answer, ("Energy in the window",)))
    )


SKY = {
    "clear": "M12 4V2m0 20v-2m8-8h2M2 12h2m13.7-5.700 1.400-1.400M4.900 19.100l1.400-1.400m11.400 0 1.400 1.400M4.900 4.900l1.400 1.400M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10",
    "cloudy": "M7 18a4 4 0 0 1-.5-8 6 6 0 0 1 11.500 1.500A3.300 3.300 0 0 1 17.500 18z",
    "rain": "M7 14a4 4 0 0 1-.5-8 6 6 0 0 1 11.500 1.500A3.300 3.300 0 0 1 17.500 14zM8 17l-1 3m5-3-1 3m5-3-1 3",
    "snow": "M7 14a4 4 0 0 1-.5-8 6 6 0 0 1 11.500 1.500A3.300 3.300 0 0 1 17.500 14zM8 18h.01M12 18h.01M16 18h.01M10 21h.01M14 21h.01",
    "fog": "M4 9h16M3 13h18M5 17h14",
    "storm": "M7 13a4 4 0 0 1-.5-8 6 6 0 0 1 11.500 1.500A3.300 3.300 0 0 1 17.500 13zM12.500 11l-3 5h4l-3 5",
}


def _sky(condition: str) -> str:
    return f"<svg viewBox='0 0 24 24' aria-hidden='true'><path d='{SKY.get(condition, SKY['cloudy'])}'/></svg>"


GARMENTS = {  # the first word found in what the Core suggests picks the picture
    "umbrella": "M12 3v1M3 13a9 9 0 0 1 18 0zM12 13v6a2 2 0 0 0 4 0",
    "sunglasses": "M3 9h18M4 9v3a3 3 0 0 0 6 0V9m4 0v3a3 3 0 0 0 6 0V9M10 10h4",
    "gloves": "M7 21v-6L5 9.500a1.300 1.300 0 0 1 2.400-1L9 12V4.500a1.300 1.300 0 0 1 2.600 0V10 3.800a1.300 1.300 0 0 1 2.600 0V10 5a1.300 1.300 0 0 1 2.600 0v9.500L15.500 21z",
    "hat": "M5 15a7 7 0 0 1 14 0M4 15h16v4H4zM12 8V5m-1.500 0h3",
    "scarf": "M7 4h10v5a5 5 0 0 1-10 0zM13 13l3 8h-5l-1-7",
    "boots": "M8 3h6v10l5 3v4H8zM8 17h11",
    "shoes": "M3 9v8h18v-2c0-2-3-2-5-3l-4-4-3 2zM3 14h7",
    "clothes": "M8 4 3 7l2 4 2-1v10h10V10l2 1 2-4-5-3a4 4 0 0 1-8 0z",
    "sleeves": "M8 4 3 8l1 10h3l1-7v9h8v-9l1 7h3l1-10-5-4a4 4 0 0 1-8 0z",
    "coat": "M9 3 4 6l-1 11h3l1-6v10h10V11l1 6h3L20 6l-5-3-3 4zM12 7v14M9.500 15h.01M14.500 15h.01",
}


def _garment(label: str) -> str:
    said = str(label).lower()
    path = next((d for word, d in GARMENTS.items() if word in said), GARMENTS["coat"])
    return f"<svg viewBox='0 0 24 24' aria-hidden='true'><path d='{path}'/></svg>"


def _day_glance(answer: Mapping[str, Any]) -> str:
    """The day itself, first on the page: the weather with the days ahead, what is planned, what is due and what is coming up. A part with nothing is not drawn."""
    out = ""
    weather = _find(answer, "Weather")
    if weather:
        now, _, sky = str(weather["value"]).partition(" ")
        ahead = ""
        for row in weather["items"][1:]:
            span, _, rest = str(row["value"]).partition(", ")
            kind, _, rain = rest.partition(" ")
            ahead += f"<li><span>{_e(_weekday(row['label']))}</span>{_sky(kind)}<small>{_e(rain if kind in ('rain', 'storm', 'snow') else '')}</small><b>{_e(span.replace(' to ', ' / '))}</b></li>"
        out += f"<section class='forecast on-{_e(sky)}' aria-label='Weather'>{_sky(sky)}<div class='figure'>{_e(now)}</div><p>{_e(sky.capitalize())}</p><ul>{ahead}</ul></section>"
    clothes = _find(answer, "What to wear")
    if clothes:
        items = "".join(f"<li>{_garment(row['label'])}<b>{_e(row['label'])}</b><small>{_e(row['value'])}</small></li>" for row in clothes["items"])
        out += f"<section class='wear' aria-label='What to wear'><h2>Wear today</h2><ul>{items}</ul></section>"
    for title in ("Your day", "To do", "Coming up", "Mail needing you", "News", "Scores"):
        part = _find(answer, title)
        if part:
            rows = "".join(f"<li><b>{_e(row['label'])}</b><small>{_e(words(row['value']))}</small></li>" for row in part["items"])
            head = f"<a href='/mail'>{title}</a>" if title == "Mail needing you" else title
            out += f"<section class='plan-card{' later' if title == 'Coming up' else ''}' aria-label='{title}'><h2>{head}</h2><ul>{rows}</ul></section>"
    return f"<div class='day'>{out}</div>" if out else ""


def _weekday(iso: str) -> str:
    try:
        return date.fromisoformat(iso).strftime("%a")
    except ValueError:
        return iso


def _today(answer: Mapping[str, Any], ctx: SimpleNamespace) -> str:
    """Today is a front page. The Core (its model) picks the stories and their order; each story is drawn with its own area's picture."""
    stories = [dict(c) for c in answer.get("insights", []) if not c.get("urgent") and not str(c.get("title", "")).startswith(_COUNTS)]
    burning = [c for c in answer.get("insights", []) if c.get("urgent")][:3]
    now = "".join(
        f"<a class='tilecard story urgent k-{_e(c.get('kind', ''))} {size}' href='{AREA_LINKS.get(str(c.get('kind', '')), '/today')}'><span class='kicker'>{_icon(c['kind']) if c.get('kind') in ICONS else ''}{_e(words(c.get('title', '')))}</span>"
        f"<div class='figure'>{_e(words(c.get('value', '')))}</div><small>{_e(words(c.get('detail', '')))}</small></a>"
        for c, size in zip(burning, _fill(len(burning)), strict=True)
    )
    planned = trips(ctx.fetch, ctx.today)
    photos = sorted(ctx.photos, key=lambda p: p.taken, reverse=True)
    cells, seen, drawn = [], set(), set()
    for story in stories:
        kind = str(story.get("kind", ""))
        monthly = kind != "money" or not any("Spending in" in str(s.get("title")) for s in stories) or "Spending in" in str(story.get("title"))
        art = _story_art(kind, ctx, planned) if kind not in drawn and monthly else ""  # the monthly bars belong to the month's own story
        if art:
            drawn.add(kind)
        seen.add(kind)
        if kind == "wellbeing" and art:
            lead = _measures(_answer(ctx.fetch, "health"))[0]  # the reading itself, not how many there are
            shown = {**story, "title": _title(lead["measure"]), "value": f"{lead['value']} {lead['unit']}", "detail": lead["when"]}
            cells.append((kind, shown, art))
            continue
        cells.append((kind, story, art))
    if planned and "travel" not in seen:
        count, unit = _togo(planned[0], ctx.today)
        cells.insert(0, ("travel", {"title": planned[0]["place"], "value": f"{count} {unit}".strip(), "detail": _span(planned[0])}, ""))
    out = ""
    cover = _photo_of(planned[0]["place"], photos) if planned else None
    lead = next((c for c in cells if c[0] == "travel"), None) if cover is not None else None
    if lead is not None:
        cells.remove(lead)
        count, unit = _togo(planned[0], ctx.today)
        out = (
            f"<a class='cover' href='/pages/travel'><img src='{_large(cover)}' alt=''><div><span class='kicker'>{_e(_span(planned[0]))}</span>"
            f"<h2>{_e(planned[0]['place'])}</h2></div><div class='count'><b>{_e(count)}</b><small>{_e(unit)}</small></div></a>"
        )
    tiles = ""
    cells.sort(key=lambda cell: not cell[2])  # stable: the stories with a picture lead, each in the Core's order
    pictured = sum(1 for cell in cells if cell[2])
    sizes = ["w6"] * (pictured - pictured % 2) + ["w12"] * (pictured % 2) + _fill(len(cells) - pictured)
    for n, ((kind, story, art), size) in enumerate(zip(cells, sizes, strict=True)):
        tiles += (
            f"<a class='tilecard story k-{_e(kind)} {size}' href='{AREA_LINKS.get(kind, '/today')}' style='--n:{n}'><span class='kicker'>{_icon(kind) if kind in ICONS else ''}{_e(words(story.get('title', '')))}</span>"
            f"<div class='figure'>{_e(words(story.get('value', '')))}</div><small>{_e(words(story.get('detail', '')))}</small>{art}</a>"
        )
    tiles += _on_this_day(photos, ctx.today, past_trips(ctx.fetch, ctx.today))
    if len(photos) >= 4:  # noqa: PLR2004 - the memory strip holds four pictures
        tiles += "<section class='memory w12'>" + "".join(_shot(p) for p in photos[:6]) + "</section>"
    first = f"<section class='burning' aria-label='Cannot wait'><h2>Cannot wait</h2>{_grid(now)}</section>" if now else ""
    return first + _day_glance(answer) + out + _grid(tiles)


def _on_this_day(photos: Sequence[Any], today: date | None, past: Sequence[Mapping[str, Any]] = ()) -> str:
    """This day in the latest earlier year that has something to remember: where the owner was (Travel records) and that day's photos.
    Only a date the camera wrote counts (never a file's own time), so nothing is placed on a day it may not be from."""
    if today is None:
        return ""
    day = today.isoformat()[5:]
    then = [p for p in photos if p.source == "exif" and p.taken[5:10] == day and p.taken[:4] < str(today.year)]
    away = [t for t in past if any(t["start"] <= _on(today, year) <= t["end"] for year in range(t["start"].year, min(t["end"].year, today.year - 1) + 1))]
    years = [int(p.taken[:4]) for p in then] + [t["end"].year for t in away]
    if not years:
        return ""
    year = max(years)
    ago = today.year - year
    title = f"On this day, {ago} year{'s' if ago > 1 else ''} ago"
    shot = [p for p in then if int(p.taken[:4]) == year]
    trip = next((t for t in away if t["end"].year == year), None)
    near = list(dict.fromkeys(p.place for p in shot if p.place))[:2]
    told = f"You were on your {_span(trip)} trip to {trip['place']}." if trip else (f"You were near {' and '.join(near)}." if near else "")
    line = f"<p>{_e(told)}</p>" if told else ""
    shots = "".join(_shot(p) for p in shot[:6])
    return f"<section class='w12' aria-label='{title}'><h2>{title}</h2>{line}" + (f"<div class='memory'>{shots}</div>" if shots else "") + "</section>"


def _on(today: date, year: int) -> date:
    """This day in `year`; 29 February falls back to the 28th."""
    try:
        return today.replace(year=year)
    except ValueError:
        return today.replace(year=year, day=28)


def _fill(count: int) -> list[str]:
    """Widths for `count` small tiles so that every row is full: rows of three, and a last row of two or four halves, or one whole."""
    if count % 3 == 1 and count > 1:
        return ["w4"] * (count - 4) + ["w6"] * 4
    return ["w4"] * (count - count % 3) + {0: [], 1: ["w12"], 2: ["w6", "w6"]}[count % 3]


def _story_art(kind: str, ctx: SimpleNamespace, planned: Sequence[Mapping[str, Any]]) -> str:
    """The small picture on a story: the area's own chart, from the area's own page."""
    if kind == "money":
        months = _find(_answer(ctx.fetch, "money"), "Spending by month")
        return _columns(months["items"]) if months else ""
    if kind == "wellbeing":
        measures = _measures(_answer(ctx.fetch, "health"))
        return _line(readings(ctx.post, measures[0]["measure"], measures[0]["unit"]), tips=False) if measures else ""
    if kind == "travel" and planned and ctx.locate is not None:
        at = ctx.locate(planned[0]["place"])
        drawn = _map([{"title": planned[0]["place"], "latitude": at[0], "longitude": at[1]}]) if at else ""
        # the card it sits in is itself a link, and a link inside a link breaks the card apart
        return re.sub(r"<a class='pin([^>]*?) href='[^']*'([^>]*)>(.*?)</a>", r"<span class='pin\1\2>\3</span>", drawn)
    return ""


DRAW: dict[str, Callable[[Mapping[str, Any], SimpleNamespace], str]] = {
    "today": _today, "money": _money, "health": _health, "photos": _photos, "energy": _energy, "travel": _travel, "documents": _documents,
}  # fmt: skip


def block(link: Any, name: str, *, photos: Sequence[Any] = (), locate: Callable[[str], Any] | None = None, today: date | None = None, docs: Any = None) -> str:
    """The page body for one Core page: only what the Core and the owner's own catalogue hold; with none, the quiet empty picture."""
    fetch = getattr(link, "fetch", None)
    ctx = SimpleNamespace(fetch=fetch, post=getattr(link, "post", None), photos=photos, locate=locate, today=today or date.today(), docs=docs)  # noqa: DTZ011 - the day on this computer
    answer = _answer(fetch, name)
    drawn = DRAW[name](answer, ctx)
    if name != "today":
        drawn = _noticed(answer) + drawn
    return drawn or _empty(name)


# Cards that only repeat what the page already shows large: the month's total and change, and plain counts.
_COUNTS = ("Recent documents", "Documents indexed", "Latest document date", "Travel items", "Health readings", "Trips on file")  # a count is not news
_SHOWN_ALREADY = ("Spending in", "Change on last month", *_COUNTS)


def _noticed(answer: Mapping[str, Any]) -> str:
    """What Atlas noticed on this page's own data, first on the page."""
    cards = [c for c in answer.get("insights", []) if not str(c.get("title", "")).startswith(_SHOWN_ALREADY)]
    tiles = "".join(
        f"<section class='tilecard story k-{_e(c.get('kind', ''))} {size}'><span class='kicker'>{_icon(c['kind']) if c.get('kind') in ICONS else ''}{_e(words(c.get('title', '')))}</span>"
        f"<div class='figure'>{_e(words(c.get('value', '')))}</div><small>{_e(words(c.get('detail', '')))}</small></section>"
        for c, size in zip(cards, _fill(len(cards)), strict=True)
    )
    return f"<section class='noticed' aria-label='Atlas noticed'>{_grid(tiles)}</section>" if tiles else ""


# The earlier screens' addresses. Each now opens the one page for that part of life; what can be added or changed there is behind its "+" (`?view=records`).
REPLACED = {"/today": "/pages/today", "/finance": "/pages/money", "/health": "/pages/health", "/travel": "/pages/travel", "/house": "/pages/energy"}
_CHANGE = {"money": "/finance", "health": "/health"}  # the parts of life the owner types or imports records for


def _action(name: str, running: bool) -> str:
    """The one quiet control a page has: look for new photos, add a document, or open what can be added and changed. An icon, named for a screen reader."""
    if name == "photos":
        path, label = ("/photos/stop", "Stop scan") if running else ("/photos/scan", "Scan photos")
        return f"<form method='post' action='{path}' class='act{' busy' if running else ''}'><button type='submit' aria-label='{label}' title='{label}'>{_icon('scan')}</button></form>"
    if name == "documents":
        return f"<form class='act'><label title='Add a document'>{_icon('add')}<input type='file' name='file' accept='.txt,.md,.pdf,.docx' aria-label='Add a document' data-send></label></form>"
    if name in _CHANGE:
        label = "Import a bank statement" if name == "money" else "Import health readings"
        return f"<a class='act' href='{_CHANGE[name]}?view=records' aria-label='{label}' title='{label}'>{_icon('add')}</a>"
    return ""


def import_page(name: str, said: str = "", currency: str = "EUR") -> bytes:
    """The one thing the "+" of Finance and Health opens: choose the file, import it, and read what was saved. Nothing is typed."""
    if name == "money":
        title, action, kinds = "Import a bank statement", "/finance/bank-statement", ".csv,.ofx,.qfx,text/csv"
        more = (
            f"<input type='hidden' name='account' value='main'><input type='hidden' name='currency' value='{_e(currency)}'>"
            "<label>Dates in the file look like <select name='date_order'><option value='dmy'>31/12/2026</option>"
            "<option value='iso'>2026-12-31</option><option value='mdy'>12/31/2026</option></select></label>"
        )
    else:
        title, action, kinds, more = "Import health readings", "/health/import-csv", ".csv,text/csv", ""
    form = (
        f"<form class='import' method='post' action='{action}' enctype='multipart/form-data'>"
        f"<label class='pick'>{_icon('add')}<span>Choose a file</span><input type='file' name='file' accept='{kinds}' required onchange=\"if(this.files[0])this.previousElementSibling.textContent=this.files[0].name\"></label>"
        f"{more}<button type='submit'>Import</button></form>"
    )
    head = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas {title}</title><style>{_CSS}{PAGE_CSS}</style></head><body>"
    )
    back = f"<p><a href='/pages/{name}'>Back to {TITLES[name]}</a></p>"
    content = f"<div class='page p-{name}'><header class='top'><div><h1>{title}</h1></div></header>{said}{form}{back}</div>"
    return (head + open_shell(SECTION.get(name, name)) + content + close_shell() + "</body></html>").encode()


def page(
    link: Any,
    name: str,
    running: bool = False,
    *,
    photos: Sequence[Any] = (),
    locate: Callable[[str], Any] | None = None,
    today: date | None = None,
    docs: Any = None,
) -> bytes:
    """The whole screen for one Core page, in the shared frame."""
    today = today or date.today()  # noqa: DTZ011 - the day on this computer
    body = block(link, name, photos=photos, locate=locate, today=today, docs=docs)
    empty = "empty-frame" in body
    first = name in ("documents", "photos") or (name in _CHANGE and link is not None)  # an empty page still offers its first file
    action = "" if empty and not first and not photos else _action(name, running)
    title = TITLES[name]
    said = f"<span class='kicker'>{today.strftime('%A')} {today.day} {MONTHS_LONG[today.month - 1]}</span>" if name == "today" else ""
    # Below the page, not in its header: the title stays where every other page has it, and the frame's "draw only what changed" comparison
    # does not see a clock that differs on every fetch.
    updated = f"<p class='kicker'>Last updated {datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S')}</p>" if name in LIVE_REFRESH_PAGES else ""
    head = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas {_e(title)}</title><style>{_CSS}{PAGE_CSS}</style></head><body>"
    )
    scripts = f"<script>{PHOTO_SCRIPT}</script>" if name in ("photos", "today") else ""
    if name in LIVE_REFRESH_PAGES:
        scripts += f"<script>{LIVE_REFRESH_SCRIPT}</script>"
    content = f"<div class='page p-{name}' data-live='{'5' if running else '30'}'><header class='top'><div>{said}<h1>{_e(title)}</h1></div>{action}</header>{body}</div>{updated}{scripts}"
    return (head + open_shell(SECTION.get(name, name)) + content + close_shell() + "</body></html>").encode()


# Dashboard pages re-read live provider evidence while visible; the 05:00 run remains recovery only.
LIVE_REFRESH_PAGES = frozenset(("today", "money", "health", "energy", "travel", "documents"))
LIVE_REFRESH_SCRIPT = """
(function(){
  var root=document.querySelector('.page[data-live]');if(!root)return;
  var pages=['p-today','p-money','p-health','p-energy','p-travel','p-documents'];
  if(!pages.some(function(name){return root.classList.contains(name);}))return;
  var timer=null,delay=300000;
  function schedule(ms){if(timer!==null)clearTimeout(timer);timer=setTimeout(refresh,ms);}
  function refresh(){if(document.visibilityState==='visible')window.location.reload();else schedule(delay);}
  document.addEventListener('visibilitychange',function(){if(document.visibilityState==='visible')schedule(1000);});
  window.addEventListener('pagehide',function(){if(timer!==null)clearTimeout(timer);});
  schedule(delay);
})();
"""


# Photos open full screen in place (arrows and swipe move, Esc closes), and a place filters the wall without a new page.
PHOTO_SCRIPT = """
(function(){
  var root=document.querySelector('.page');if(!root)return;
  function list(){return Array.prototype.filter.call(root.querySelectorAll('.wall [data-shot]'),function(a){return a.offsetParent;}).concat(root.querySelector('.wall')?[]:Array.prototype.slice.call(root.querySelectorAll('[data-shot]')));}
  var box=null,at=0,all=[];
  function show(n){at=(n+all.length)%all.length;var a=all[at];var img=box.querySelector('img');img.classList.remove('in');img.onload=function(){img.classList.add('in');};img.src=a.getAttribute('href');box.querySelector('p').textContent=a.getAttribute('data-say');}
  function open(a){
    all=list();at=all.findIndex(function(x){return x.getAttribute('href')===a.getAttribute('href');});if(at<0){all=[a];at=0;}
    box=document.createElement('dialog');box.className='viewer-box';box.innerHTML="<img alt=''><p></p><button type='button' class='prev' aria-label='Previous'>&#8249;</button><button type='button' class='next' aria-label='Next'>&#8250;</button><button type='button' class='shut' aria-label='Close'>&#215;</button>";
    document.body.appendChild(box);box.showModal();show(at);
    box.addEventListener('click',function(e){if(e.target.className==='prev')show(at-1);else if(e.target.className==='next')show(at+1);else if(e.target.tagName!=='IMG')box.close();});
    box.addEventListener('keydown',function(e){if(e.key==='ArrowLeft')show(at-1);if(e.key==='ArrowRight')show(at+1);});
    var x=0;box.addEventListener('pointerdown',function(e){x=e.clientX;});box.addEventListener('pointerup',function(e){var d=e.clientX-x;if(Math.abs(d)>50)show(at+(d<0?1:-1));});
    box.addEventListener('close',function(){box.remove();});
  }
  root.addEventListener('click',function(e){
    var a=e.target.closest('[data-shot]');if(a){e.preventDefault();e.stopPropagation();open(a);return;}
    var b=e.target.closest('button[data-place]');if(!b)return;
    function run(){var want=b.getAttribute('data-place');root.querySelectorAll('button[data-place]').forEach(function(x){x.classList.toggle('on',x===b);x.setAttribute('aria-pressed',String(x===b));});
      root.querySelectorAll('.cell').forEach(function(c){c.hidden=!!want&&c.getAttribute('data-place')!==want;});
      root.querySelectorAll('.month').forEach(function(m){m.hidden=!m.querySelector('.cell:not([hidden])');});}
    if(document.startViewTransition&&!matchMedia('(prefers-reduced-motion: reduce)').matches)document.startViewTransition(run);else run();
  });
})();
"""


PAGE_CSS = """
@layer pages{
.page{--c1:#0c8a72;--c2:#d17a1c;--c3:#3f6fd1;--c4:#c2497f;--c5:#7a9a1f;--c6:#8259c4}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]) .page{--c1:#2fa08c;--c2:#d07f2a;--c3:#5b8bea;--c4:#d4608f;--c5:#86a52c;--c6:#9a76dc}}
:root[data-theme="dark"] .page{--c1:#2fa08c;--c2:#d07f2a;--c3:#5b8bea;--c4:#d4608f;--c5:#86a52c;--c6:#9a76dc}
.page{--stage:340px}.top{justify-content:space-between;gap:16px}.top>div{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 16px}.top .kicker{order:2}
.top h1{margin:0;font-size:clamp(2.2rem,5vw,3.2rem);letter-spacing:-.045em;line-height:1}
.kicker{display:flex;align-items:center;gap:8px;font-size:.9rem;font-weight:600;color:var(--muted)}
.i{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;flex:none}
.import{display:grid;gap:18px;padding:28px;border-radius:30px;background:var(--surface);box-shadow:var(--lift)}.import label{display:grid;gap:8px;margin:0;font-weight:600}.import .pick{place-items:center;align-content:center;min-height:190px;border:2px dashed var(--field-line);border-radius:22px;cursor:pointer;position:relative}.import .pick svg{width:34px;height:34px;fill:none;stroke:var(--accent);stroke-width:2}.import .pick input{position:absolute;inset:0;width:100%;height:100%;opacity:0;cursor:pointer}.import .pick:focus-within{outline:3px solid var(--accent)}.import button{justify-self:start}
.act{margin:0}.act button,.act label,a.act{position:relative;display:grid;place-items:center;width:46px;height:46px;min-height:0;padding:0;border-radius:50%;background:var(--accent-soft);color:var(--accent);cursor:pointer;transition:transform .2s,background .2s}
.act button:hover,.act label:hover,a.act:hover{transform:scale(1.06);filter:none}.act label input{position:absolute;inset:0;width:100%;height:100%;min-height:0;opacity:0;cursor:pointer;font-size:0}
.act label:focus-within{outline:3px solid var(--focus);outline-offset:3px}.busy .i{animation:turn 1.1s linear infinite}@keyframes turn{to{transform:rotate(360deg)}}
.figure{font-size:clamp(2rem,4.4cqi,2.9rem);font-weight:700;letter-spacing:-.045em;line-height:1.05;font-variant-numeric:tabular-nums;white-space:nowrap;color:var(--ink)}
.figure small{font-size:.48em;letter-spacing:-.01em;font-weight:600;color:inherit;opacity:.62}
/* cards */
.bento{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:18px;margin-top:18px}
.rows .day{display:block;flex:none;margin:0;min-width:58px;font-style:normal;color:var(--muted)}.rows .day+span{flex:1}
.tilecard{position:relative;grid-column:span 6;display:flex;flex-direction:column;gap:14px;min-width:0;padding:24px;border-radius:26px;background:var(--surface);color:var(--ink);box-shadow:var(--lift);overflow:hidden}
.tilecard.wide,.w12{grid-column:span 12!important}.w7{grid-column:span 7}.w5{grid-column:span 5}.w6{grid-column:span 6}.w4{grid-column:span 4}
.tilecard h2,.hero h2{margin:0;font-size:1rem;font-weight:600;letter-spacing:-.01em;color:var(--muted)}
a.tilecard{transition:transform .3s cubic-bezier(.2,.8,.2,1),box-shadow .3s}a.tilecard:hover{transform:translateY(-4px);text-decoration:none;box-shadow:var(--lift-2)}
.calm{background:var(--accent-soft);box-shadow:none}
.rows{display:grid;gap:0;margin-top:auto}.rows li{display:flex;justify-content:space-between;gap:16px;margin:0;padding:11px 0;border-top:1px solid color-mix(in srgb,var(--ink) 10%,transparent);font-size:.95rem}.rows b{white-space:nowrap;font-variant-numeric:tabular-nums}
.c1{--c:var(--c1)}.c2{--c:var(--c2)}.c3{--c:var(--c3)}.c4{--c:var(--c4)}.c5{--c:var(--c5)}.c6{--c:var(--c6)}
/* charts */
.columns{display:flex;align-items:stretch;gap:clamp(4px,1cqi,12px);height:150px;margin:auto 0 0;padding:0;list-style:none}
.columns li{position:relative;flex:1;min-width:0;display:flex;flex-direction:column;justify-content:flex-end;gap:8px;margin:0;border-radius:10px;outline-offset:2px}
.columns li>i{display:block;flex:none;border-radius:8px 8px 4px 4px;background:color-mix(in srgb,var(--accent) 26%,var(--surface));transform-origin:bottom;animation:grow .7s cubic-bezier(.2,.8,.2,1) both;transition:background .2s}
.columns li:last-child>i,.columns li:hover>i{background:var(--accent)}.columns li>span{height:16px;text-align:center;font-size:.76rem;line-height:16px;font-weight:600;color:var(--muted);white-space:nowrap}
@keyframes grow{from{transform:scaleY(0)}}
[data-tip]:hover::after,[data-tip]:focus-visible::after{content:attr(data-tip);position:absolute;z-index:3;left:50%;bottom:calc(100% + 6px);transform:translateX(-50%);padding:6px 11px;border-radius:10px;background:#10201c;color:#fff;font-size:.8rem;font-weight:600;white-space:nowrap;pointer-events:none}
.columns li:first-child::after{left:0!important;transform:none!important}.columns li:last-child::after{left:auto!important;right:0;transform:none!important}
.line{position:relative;height:150px;margin-top:auto}.line svg{position:absolute;inset:0;width:100%;height:100%;overflow:visible}
.line .fill{fill:var(--accent);opacity:.13}.line .stroke{fill:none;stroke:var(--accent);stroke-width:2.5;vector-effect:non-scaling-stroke;stroke-linecap:round;stroke-linejoin:round;stroke-dasharray:1;animation:draw 1.1s ease-out both}
@keyframes draw{from{stroke-dashoffset:1}}
.line .end{position:absolute;width:12px;height:12px;margin:-6px;border-radius:50%;background:var(--accent);box-shadow:0 0 0 4px var(--surface)}
.line ol{position:absolute;inset:0;margin:0;padding:0;list-style:none}.line li{position:absolute;top:0;bottom:0;margin:0}
.line li:hover::before,.line li:focus-visible::before{content:"";position:absolute;left:50%;top:var(--y);width:12px;height:12px;margin:-6px;border-radius:50%;background:var(--accent);box-shadow:0 0 0 4px var(--surface)}
.line li:nth-last-child(-n+8)::after{left:auto!important;right:0;transform:none!important}.line li:nth-child(-n+8)::after{left:0!important;transform:none!important}
.bars{display:grid;gap:14px}.bar-row{display:grid;grid-template-columns:auto minmax(0,1fr) auto;gap:4px 10px;align-items:center;font-size:.95rem}.bar-row>em{width:10px;height:10px;border-radius:50%;background:var(--c)}
.bar-row>span:first-child{grid-column:1/3}.bar-row b{font-variant-numeric:tabular-nums;white-space:nowrap}.bar{grid-column:1/-1;display:block;height:6px;border-radius:99px;background:var(--surface-2);overflow:hidden}.bar i{display:block;height:100%;border-radius:99px;background:var(--c,var(--accent));transform-origin:left;animation:slide .8s cubic-bezier(.2,.8,.2,1) both}@keyframes slide{from{transform:scaleX(0)}}
.donut-wrap{display:grid;grid-template-columns:minmax(150px,220px) minmax(0,1fr);gap:32px;align-items:center}.ring{position:relative}.donut{display:block;width:100%;height:auto;overflow:visible}
.donut circle{fill:none;stroke:var(--c);stroke-width:13;transition:stroke-width .2s}.donut circle:hover{stroke-width:17}
.hole{position:absolute;inset:0;display:grid;place-content:center;text-align:center;pointer-events:none}.hole b{font-size:1.45rem;letter-spacing:-.04em}.hole span{font-size:.8rem;color:var(--muted)}
/* heroes: one per page, each its own colour and picture */
.hero{position:relative;display:grid;grid-template-columns:minmax(220px,1fr) minmax(0,2.1fr);gap:clamp(20px,4cqi,56px);align-items:end;min-height:var(--stage);padding:clamp(24px,3.6cqi,40px);border-radius:34px;color:#fff;--ink:#fff;--accent:#fff;--surface:transparent;overflow:hidden;isolation:isolate}
.hero h2{color:rgba(255,255,255,.86);font-size:1.05rem}.hero .figure{font-size:clamp(3rem,7.4cqi,5rem);color:#fff}.hero .figure small{opacity:.8}.hero-say{align-self:stretch;display:flex;flex-direction:column;gap:12px}
.hero .chip{align-self:flex-start;margin-top:auto}.chip{display:inline-flex;gap:8px;padding:8px 14px;border-radius:99px;background:rgba(255,255,255,.16);font-size:.9rem;font-weight:650}.chip em{color:rgba(255,255,255,.86);font-weight:500}
.hero .columns,.hero .line{height:240px}.hero .columns li>i{background:rgba(255,255,255,.28)}.hero .columns li:last-child>i,.hero .columns li:hover>i{background:#fff}.hero .columns li>span{color:rgba(255,255,255,.86)}
.hero .line .fill{opacity:.2}.hero .line .end,.hero .line li:hover::before{box-shadow:0 0 0 5px rgba(255,255,255,.25)}.hero .line .stroke{stroke-width:3.5}
.ledger{background:linear-gradient(140deg,#0d2b4f,#1c569c 70%,#2b6fbf)}
.pulse{background:linear-gradient(140deg,#7a1730,#b8324a 60%,#c8483f);grid-template-columns:1fr;gap:8px;padding-bottom:0}.pulse .line{height:170px;margin:0 calc(-1*clamp(24px,3.6cqi,40px))}.pulse .end{left:calc(100% - 26px)!important;display:none}
.sun{background:radial-gradient(circle at 92% -10%,#d98b16,transparent 46%),linear-gradient(140deg,#5c3500,#8a5406 60%,#9c600a)}
/* Today: a front page */
.day{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:16px;margin-bottom:16px}.day>*{display:flex;flex-direction:column;min-width:0;padding:22px 22px 16px;border-radius:30px;box-shadow:var(--lift)}
.forecast{position:relative;overflow:hidden;color:#fff;background:linear-gradient(155deg,#2b6c8f,#4d9aa6)}.on-clear{background:linear-gradient(155deg,#d9822b,#efb04a)}.on-rain,.on-storm{background:linear-gradient(155deg,#22384f,#3f6b86)}.on-snow,.on-fog{background:linear-gradient(155deg,#5b7486,#93aab5)}
.forecast svg{fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}.forecast>svg{position:absolute;right:14px;top:14px;width:104px;height:104px;opacity:.9}.forecast .figure,.forecast li span,.forecast li b,.forecast li small{color:inherit}.forecast .figure{font-size:4rem;line-height:1;font-weight:650;letter-spacing:-.04em}.forecast p{margin:6px 0 0;font-weight:600;color:inherit}
.forecast ul,.plan-card ul{list-style:none;margin:auto 0 0;padding:0;display:grid}.forecast li{display:grid;grid-template-columns:3em 24px 1fr auto;gap:10px;align-items:center;padding:8px 0;border-top:1px solid rgba(255,255,255,.22)}.forecast li svg{width:22px;height:22px}.forecast li small{color:inherit;opacity:.9}
.day>.wear{order:1;grid-column:span 2;background:var(--surface);gap:16px}.day>.later{order:2;min-height:0}.wear h2{margin:0;font-size:1.05rem;color:var(--muted);font-weight:600}.wear ul{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px 16px}
.wear li{display:grid;grid-template-columns:46px auto;column-gap:12px;align-items:center}.wear svg{grid-row:span 2;width:46px;height:46px;padding:10px;border-radius:15px;background:var(--accent-soft);fill:none;stroke:var(--accent);stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}.wear b{font-weight:600;align-self:end}.wear small{color:var(--muted);align-self:start}
.plan-card{background:var(--surface);color:var(--ink);text-decoration:none}.plan-card:hover{text-decoration:none;box-shadow:var(--lift-2)}.plan-card h2{margin:0 0 6px;font-size:1.05rem;color:var(--muted);font-weight:600}.plan-card ul{margin:0}.plan-card li{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 12px;align-items:baseline;padding:9px 0 9px 16px;position:relative}.plan-card li:before{content:'';position:absolute;left:0;top:11px;bottom:11px;width:4px;border-radius:4px;background:var(--accent)}.plan-card b{font-weight:600;overflow-wrap:anywhere}.plan-card small{color:var(--muted);text-align:right}
.cover{position:relative;display:flex;align-items:flex-end;justify-content:space-between;gap:20px;min-height:var(--stage);padding:clamp(24px,3.6cqi,40px);border-radius:34px;overflow:hidden;color:#fff;isolation:isolate;box-shadow:var(--lift-2)}
.cover:hover{text-decoration:none}.cover>img{position:absolute;inset:0;z-index:-2;width:100%;height:100%;object-fit:cover;aspect-ratio:auto;transition:transform 1.2s cubic-bezier(.2,.8,.2,1)}.cover:hover>img{transform:scale(1.04)}
.cover::before{content:"";position:absolute;inset:0;z-index:-1;background:linear-gradient(to top,rgba(6,20,17,.82),rgba(6,20,17,.12) 62%)}
.cover .kicker{color:#fff;font-size:1rem}.cover h2{margin:4px 0 0;font-size:clamp(3rem,9cqi,6rem);line-height:.95;letter-spacing:-.055em;color:#fff}
.count{text-align:right;line-height:1}.count b{display:block;font-size:clamp(2.6rem,7cqi,4.6rem);letter-spacing:-.05em}.count small{color:#fff;font-size:1rem;font-weight:600}
.story{gap:8px}.story .columns,.story .line{height:110px;margin-top:auto}.story .columns li>span{display:none}.story .figure{font-size:clamp(1.7rem,3.6cqi,2.5rem);white-space:normal}.story>small{color:var(--muted);font-size:.95rem}.story .kicker{color:var(--accent)}
.noticed{margin-bottom:18px}@media (max-width:760px){.noticed .bento>.story{grid-column:1/-1!important}}.burning{margin-bottom:22px}.burning h2{margin:0;font-size:1.05rem;color:var(--muted);font-weight:600}.burning .bento{margin-top:12px}.day>*{padding:20px 22px 12px}.wear{align-content:start}.day>.wear{grid-column:1/-1}.day>.later{order:0}.wear ul{grid-template-columns:repeat(auto-fit,minmax(180px,1fr))!important}.forecast li{padding:5px 0}.forecast ul{margin-top:12px}.forecast .figure{font-size:3.2rem}.forecast>svg{width:76px;height:76px}.story.urgent{background:color-mix(in srgb,var(--accent) 12%,var(--surface))}.story.urgent .figure{color:var(--accent)}
.k-money{--accent:#1f5fae}.k-wellbeing{--accent:#b3313f}.k-papers,.k-inbox{--accent:#5546b8}.k-travel{--accent:#3d6a17}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]) .k-money{--accent:#9cc4f7}:root:not([data-theme="light"]) .k-wellbeing{--accent:#ffa3a5}:root:not([data-theme="light"]) :is(.k-papers,.k-inbox){--accent:#beb5ff}:root:not([data-theme="light"]) .k-travel{--accent:#b5da8b}}
:root[data-theme="dark"] .k-money{--accent:#9cc4f7}:root[data-theme="dark"] .k-wellbeing{--accent:#ffa3a5}:root[data-theme="dark"] :is(.k-papers,.k-inbox){--accent:#beb5ff}:root[data-theme="dark"] .k-travel{--accent:#b5da8b}
.memory{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:10px}.memory .shot{aspect-ratio:1;border-radius:20px}
/* Photos: a gallery */
.shot{display:block;position:relative;overflow:hidden;border-radius:14px;background:var(--surface-2)}.shot img{width:100%;height:100%;aspect-ratio:auto;object-fit:cover;transition:transform .7s cubic-bezier(.2,.8,.2,1)}.shot:hover img{transform:scale(1.05)}
.collage{display:grid;grid-template-columns:2fr 1fr 1fr;grid-template-rows:repeat(2,calc(var(--stage)/2 - 5px));gap:10px;border-radius:34px;overflow:hidden}.collage .shot{border-radius:0}.collage .big{grid-row:span 2}
.things{display:flex;gap:8px;margin:4px 0 6px;overflow-x:auto;padding:4px;scrollbar-width:none}.thing{flex:0 0 auto;min-height:36px;padding:6px 14px;border:0;border-radius:99px;background:var(--accent-soft);color:var(--ink);font:inherit;font-size:.88rem;cursor:pointer}.thing em{font-style:normal;color:var(--muted)}
.places{display:flex;gap:14px;margin:26px 0 6px;overflow-x:auto;padding:6px 4px 10px;scrollbar-width:none}
.place{flex:0 0 auto!important;display:flex;align-items:center;gap:10px;min-height:52px;padding:6px 20px 6px 6px;border-radius:99px;background:var(--surface);color:var(--ink);box-shadow:var(--lift);font-size:.95rem}.place:first-child{padding-left:20px}.place img{width:40px;height:40px;border-radius:50%}.place.on{background:var(--accent);color:var(--accent-ink)}
.month h2{margin:28px 0 12px;font-size:1.25rem}.wall{display:flex;flex-wrap:wrap;gap:8px}.wall::after{content:"";flex:1000 1 0}
.cell{flex:var(--r) 1 calc(var(--r)*200px);max-width:calc(var(--r)*330px)}.cell[hidden]{display:none}.cell .shot{height:100%;aspect-ratio:var(--r)}
.viewer-box{width:100vw;height:100dvh;max-width:none;max-height:none;margin:0;padding:0;border:0;background:rgba(8,12,11,.96);display:grid;place-items:center;animation:fade .25s both}.viewer-box img{max-width:100vw;max-height:100dvh;width:auto;height:auto;aspect-ratio:auto;object-fit:contain;opacity:0;transform:scale(.97);transition:opacity .3s,transform .3s}.viewer-box img.in{opacity:1;transform:none}
.viewer-box p{position:absolute;left:0;right:0;bottom:22px;margin:0 auto;text-align:center;color:#fff;font-weight:600;text-shadow:0 1px 8px #000}.viewer-box button{position:absolute;display:grid;place-items:center;width:52px;height:52px;padding:0;border-radius:50%;background:rgba(255,255,255,.16);color:#fff;font-size:1.8rem;line-height:1}.viewer-box .prev{left:18px;top:calc(50% - 26px)}.viewer-box .next{right:18px;top:calc(50% - 26px)}.viewer-box .shut{right:18px;top:18px}
@keyframes fade{from{opacity:0}}
/* Documents: sheets on a shelf */
.shelf-head{display:grid;grid-template-columns:minmax(0,1fr);align-content:space-between;gap:24px;min-height:var(--stage);padding:clamp(24px,3.6cqi,40px);border-radius:34px;color:#fff;background:linear-gradient(140deg,#2c2369,#5546b8)}.shelf-head .figure{font-size:clamp(3.4rem,8cqi,5.4rem);color:#fff}
.strip-types{display:flex;gap:4px;height:16px}.strip-types i{border-radius:99px;background:#fff}.strip-types i:nth-child(n+2){opacity:.62}.strip-types i:nth-child(n+3){opacity:.36}.key{display:flex;flex-wrap:wrap;gap:6px 22px;margin-top:14px}.key li{margin:0;font-weight:600}.key b{margin-left:8px;opacity:.85}.key em{display:none}
.sheets{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:30px 20px;margin-top:20px}.sheet strong{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:8px}.paper{grid-auto-rows:max-content;-webkit-mask:linear-gradient(#000 60%,rgba(0,0,0,.88))}.paper::after{content:'';position:absolute;inset:auto 0 0;height:52%;background:linear-gradient(transparent,var(--surface) 44%)}.paper em{z-index:1}.paper b,.paper span{display:block;overflow:hidden;color:var(--muted);font-size:.8rem;font-weight:500;line-height:1.35;overflow-wrap:anywhere}.paper b{color:var(--ink);font-size:.95rem;font-weight:700;letter-spacing:-.02em}.sheet{display:grid;gap:3px;min-width:0;align-content:start;color:var(--ink);animation:rise .5s cubic-bezier(.2,.8,.2,1) both;animation-delay:calc(var(--n)*30ms)}.sheet:hover{text-decoration:none}.sheet strong{margin-top:10px;line-height:1.3}.sheet small{font-weight:500}
.paper{position:relative;display:grid;align-content:start;gap:11px;aspect-ratio:.92;overflow:hidden;padding:24px 22px;border-radius:6px 30px 14px 14px;background:var(--surface);box-shadow:var(--lift);transition:transform .35s cubic-bezier(.2,.8,.2,1),box-shadow .35s}.sheet:hover .paper{transform:translateY(-8px) rotate(-1.2deg);box-shadow:var(--lift-2)}
.paper i{height:7px;border-radius:9px;background:var(--surface-2)}.paper i:first-child{width:52%;height:11px;margin-bottom:8px;background:var(--line)}.paper i:nth-child(3){width:86%}.paper i:nth-child(5){width:62%}.paper em{position:absolute;left:18px;bottom:18px;padding:4px 11px;border-radius:9px;background:var(--c);color:#fff;font-size:.76rem;font-weight:700}
/* Travel: the map and the boarding passes */
.atlas-map{border-radius:34px;overflow:hidden}.map{position:relative;height:var(--stage);background:#cfe3e4;overflow:hidden}.map svg{position:absolute;inset:0;width:100%;height:100%}.map path{fill:#f3f5ec;stroke:#b9cfc6;stroke-width:1.2;vector-effect:non-scaling-stroke}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]) .map{background:#12272a}:root:not([data-theme="light"]) .map path{fill:#27403a;stroke:#3d5b53}}:root[data-theme="dark"] .map{background:#12272a}:root[data-theme="dark"] .map path{fill:#27403a;stroke:#3d5b53}
.pin{position:absolute;display:flex;align-items:center;height:0;transform:translateX(-9px);gap:8px;color:#10201c;animation:drop .6s cubic-bezier(.2,1.4,.4,1) both;animation-delay:calc(var(--n)*90ms + .2s)}.pin.left{flex-direction:row-reverse;transform:translateX(calc(-100% + 9px))}.pin:hover{text-decoration:none;z-index:2}
.pin i{width:18px;height:18px;border-radius:50%;background:#14675c;border:4px solid #fff;box-shadow:0 2px 10px rgba(0,0,0,.35);flex:none}.pin span{padding:5px 12px;border-radius:99px;background:#fff;font-size:.88rem;font-weight:650;box-shadow:0 2px 12px rgba(0,0,0,.16);white-space:nowrap}
@keyframes drop{from{opacity:0;margin-top:-22px}}
.pass{position:relative}.pass h2 a{color:inherit;text-decoration:none}.pass h2 a::after{content:"";position:absolute;inset:0;z-index:2}
.passes{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:18px;margin-top:18px}
.pass{display:grid;grid-template:"art stub" 170px "facts stub" auto/minmax(0,1fr) 112px;border-radius:28px;background:var(--surface);box-shadow:var(--lift);overflow:hidden;scroll-margin:24px;animation:rise .5s cubic-bezier(.2,.8,.2,1) both;animation-delay:calc(var(--n)*60ms);transition:box-shadow .3s,transform .3s}.pass:hover{transform:translateY(-4px);box-shadow:var(--lift-2)}.pass:target{box-shadow:0 0 0 3px var(--accent),var(--lift-2)}
.art{grid-area:art;position:relative;display:flex;align-items:flex-end;padding:18px 22px;overflow:hidden}.art::after{content:"";position:absolute;inset:0;background:linear-gradient(to top,rgba(6,20,17,.72),transparent 70%)}.art img,.sky{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;aspect-ratio:auto}.art h2{position:relative;z-index:1;margin:0;color:#fff;font-size:2rem;letter-spacing:-.045em}
.s0{background:radial-gradient(circle at 74% 34%,#fff3d6 0 7%,transparent 8%),linear-gradient(#e58b6b,#6f4a83)}.s1{background:radial-gradient(circle at 26% 30%,#fff 0 5%,transparent 6%),linear-gradient(#1b3a6b,#2f8a84)}.s2{background:radial-gradient(circle at 70% 30%,#ffe9e2 0 8%,transparent 9%),linear-gradient(#d98aa0,#7d5a94)}.s3{background:radial-gradient(circle at 40% 32%,#fff6d0 0 7%,transparent 8%),linear-gradient(#4aa0b5,#2d6a55)}
.stub{grid-area:stub;display:grid;place-content:center;text-align:center;border-left:3px dashed var(--bg);background:var(--accent-soft)}.stub b{font-size:2.5rem;line-height:1;letter-spacing:-.05em;color:var(--accent)}.stub small{font-weight:600}
.facts{grid-area:facts;display:flex;flex-wrap:wrap;gap:2px 14px;padding:16px 22px 18px;color:var(--muted)}.facts strong{color:var(--ink)}
/* nothing yet */
.empty-frame{position:relative;display:grid;place-items:center;min-height:min(60vh,520px);border-radius:34px;background:linear-gradient(150deg,var(--accent-soft),transparent 75%);overflow:hidden}.empty-frame>p{position:relative;margin:12px 24px 0;text-align:center;font-weight:650}.empty-frame{align-content:center}.empty-frame>.i{width:64px;height:64px;color:var(--accent);stroke-width:1.2;animation:breathe 4s ease-in-out infinite}
.ghosts{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;gap:22px}.ghosts i{width:26%;aspect-ratio:.86;border-radius:26px;background:var(--surface);opacity:.5}.ghosts i:first-child{transform:rotate(-5deg)}.ghosts i:last-child{transform:rotate(5deg)}@keyframes breathe{50%{transform:scale(1.08)}}
/* arrive once */
.page:not(.settled) :is(.hero,.cover,.collage,.shelf-head,.atlas-map){animation:rise .55s cubic-bezier(.2,.8,.2,1) both}.page:not(.settled) .bento>*{animation:rise .55s cubic-bezier(.2,.8,.2,1) both}.bento>:nth-child(1){animation-delay:.06s}.bento>:nth-child(2){animation-delay:.12s}.bento>:nth-child(3){animation-delay:.18s}.bento>:nth-child(n+4){animation-delay:.24s}
.page.settled *{animation:none!important}
@keyframes rise{from{opacity:0;transform:translateY(16px)}}
@container (max-width:760px){
.day{grid-template-columns:minmax(0,1fr);gap:12px;margin-bottom:12px}.day>.plan-card{min-height:0;order:2}.day>.wear{grid-column:auto}.wear ul{grid-template-columns:repeat(2,minmax(0,1fr))}.wear li{grid-template-columns:42px auto}.wear svg{width:42px;height:42px}.bento{gap:12px}.bento>*{grid-column:1/-1!important}.bento>.story.w4{grid-column:span 6!important}.hero{grid-template-columns:minmax(0,1fr);gap:26px;border-radius:28px}.hero .columns,.hero .line{height:126px}.hero .columns{gap:4px}.hero .columns li>span{font-size:.62rem;overflow:visible;margin:0 -4px}
.donut-wrap{grid-template-columns:1fr;justify-items:center}.donut-wrap .bars{width:100%}.ring{width:min(210px,70%)}
.page{--stage:340px}.cover{border-radius:28px}.memory{grid-template-columns:repeat(3,minmax(0,1fr))}.collage{grid-template-columns:repeat(4,minmax(0,1fr));grid-template-rows:240px 90px;border-radius:26px}.collage .big{grid-row:auto;grid-column:1/-1}
.cell{flex-basis:calc(var(--r)*108px)}.sheets{grid-template-columns:1fr 1fr;gap:24px 14px}.shelf-head{grid-template-columns:1fr;border-radius:28px}.atlas-map{border-radius:28px}.pin span{font-size:.78rem;padding:4px 9px}.pass{grid-template-columns:minmax(0,1fr) 92px}.passes{gap:12px}}
@media (prefers-reduced-motion:reduce){.page *{animation:none!important;transition:none!important}}
}
"""

# One of these cards on another page: only the card's own rules, held inside it, so nothing else on that page changes.
_CARD_RULE = re.compile(
    r"^(?:\.page\{--c1|:root.*\.page\{--c1|@media \(prefers-color-scheme:dark\).*--c1|\.tilecard|\.c1\{|\.bars|\.bar-row|\.donut|\.ring|\.line|\.plot|\.area|\.trend|\.spark)"
)
_CARD_LINES = [line for line in PAGE_CSS.splitlines() if _CARD_RULE.match(line)]
ALONE_CSS = (
    ".page.alone{display:block;margin:0 0 16px}.page.alone>.tilecard{max-width:560px}"
    + "".join(line for line in _CARD_LINES if "--c1:" in line)
    + ".page.alone{"
    + "".join(line for line in _CARD_LINES if "--c1:" not in line)
    + "}"
)
