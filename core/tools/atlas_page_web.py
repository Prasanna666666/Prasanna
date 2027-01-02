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

from atlas_core import grouping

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
    "today": "M12 3v3m0 12v3M3 12h3m12 0h3M12 8c.6 2.600 1.400 3.400 4 4-2.600.6-3.400 1.400-4 4-.6-2.600-1.400-3.400-4-4 2.600-.6 3.400-1.400 4-4z",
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
    "energy": "/pages/energy",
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
    said = re.sub(r"^(\d+)( documents)$", r"\1<small>\2</small>", said)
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


def _line(points: Sequence[tuple[str, float, str]], *, tips: bool = True, mark: int = -1) -> str:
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
    end = f"<b class='end' style='left:{xy[mark][0] / 10:.1f}%;top:{xy[mark][1] / 3:.1f}%'></b>"  # the latest, or the reading the story names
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
    return (out or _uncounted(ctx)) + _grid(cells + _rest(answer, used))


def _uncounted(ctx: SimpleNamespace) -> str:
    """Why there are no totals when one record cannot be counted: an empty page would say nothing is there."""
    summary = ctx.fetch("/v1/finance/summary") if ctx.fetch is not None else None
    if not isinstance(summary, dict) or summary.get("state") != "failed":
        return ""
    return "<p role='alert'>Totals are not shown: one of your Finance records could not be counted. Open + to check the latest import.</p>"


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


def _clip(video: Any) -> str:
    """One video as a tile with its day; its file is asked for only when it is played."""
    said = words(video.taken[:10])
    return (
        f"<div class='cell' data-place='' style='--r:1.4'><a class='shot clip' href='/photos/video?f={quote(video.file)}' data-video "
        f"aria-label='Play video, {_e(said)}'><i></i><span>{_e(said)}</span></a></div>"
    )


def _videos(videos: Sequence[Any]) -> str:
    """The videos under the photos, newest first; the older ones open with one tap."""
    if not videos:
        return ""
    newest = sorted(videos, key=lambda v: v.taken, reverse=True)
    out = f"<div class='wall'>{''.join(map(_clip, newest[:WALL]))}</div>"
    if older := newest[WALL:]:
        out += f"<details class='more'><summary>{len(older)} more</summary><div class='wall'>{''.join(map(_clip, older))}</div></details>"
    return f"<section class='month videos'><h2>Videos</h2>{out}</section>"


def _asks(name: str, asked: str, rows: list[tuple[str, str]]) -> str:
    """Small buttons that ask the chat about one group of photos."""
    things = "".join(
        f"<button type='submit' class='thing' name='q' value='{_e(asked + label)}'>{_e(label)} <em>{_e(count)}</em></button>" for label, count in rows
    )
    return f"<form class='things' method='post' action='/chat' aria-label='{_e(name)}'>{things}</form>"


STRIP, MORE, TRIPS_SHOWN = 8, 60, 6  # a group shows a row of pictures; the rest of what it carries opens with one tap


def _strip(shots: Sequence[Any]) -> str:
    return f"<div class='strip'>{''.join(_shot(p) for p in shots)}</div>"


def _row(title: str, count: int, shots: Sequence[Any]) -> str:
    rest = shots[STRIP:MORE]
    more = f"<details class='more'><summary>{count - STRIP} more</summary>{_strip(rest)}</details>" if rest else ""
    return f"<section class='group'><h2>{_e(title)} <em>{count:,}</em></h2>{_strip(shots[:STRIP])}{more}</section>"


def _photo_groups(answer: Mapping[str, Any], photos: Sequence[Any], today: date) -> str:
    """On this day and Trips from the dates and places; then what the pictures show, as the Core grouped them."""
    out = ""
    if day := grouping.on_this_day(photos, today):
        out += _row("On this day", len(day), day)
    if trips_taken := grouping.trips(photos):
        runs = "".join(
            f"<h3>{_e(place)} <em>{MONTHS[first.month - 1]} {first.year}</em></h3>{_strip(run[:STRIP])}"
            for place, first, _last, run in trips_taken[:TRIPS_SHOWN]
        )
        out += f"<section class='group' data-group='trips'><h2>Trips</h2>{runs}</section>"
    known = {p.file: p for p in photos}
    for group in answer.get("groups") or []:
        there = [known[i["name"]] for i in group.get("items", []) if i.get("name") in known]  # only pictures this website can show
        if there:
            count = int(group.get("count", len(there))) - (len(group.get("items", [])) - len(there))
            out += _row(str(group.get("title", "")), max(count, len(there)), there)
    return out


def _photos(answer: Mapping[str, Any], ctx: SimpleNamespace) -> str:
    photos = sorted(ctx.photos, key=lambda p: p.taken, reverse=True)
    if not photos:  # never tables of counts in place of pictures
        return _videos(ctx.videos) or (
            "<p role='status'>No pictures to show yet. Keep your photo drive connected: they appear here as Atlas reads them.</p>"
            if answer.get("visuals")
            else ""
        )
    out = ""
    landscape = [p for p in photos if p.width >= p.height] or photos
    if len(landscape) >= 5:  # noqa: PLR2004 - the collage holds five pictures
        cover = landscape[:1] + [p for p in photos if p is not landscape[0]][:4]
        out = "<section class='collage'>" + "".join(_shot(p, large=n == 0, cls="big" if n == 0 else "") for n, p in enumerate(cover)) + "</section>"
    out += _photo_groups(answer, photos, ctx.today)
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
    return out + _videos(ctx.videos) + "<p class='tidy'><a href='/photos/duplicates'>Free up space: duplicate and blurred photos</a></p>"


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


DOCS_SHOWN = 5


def _document_groups(answer: Mapping[str, Any]) -> str:
    """The documents by meaning, one card a group; each row opens the document."""

    def row(item: Mapping[str, str]) -> str:
        name = str(item.get("name", ""))
        plain = _SUFFIX.sub("", name).replace("_", " ").replace("-", " ").strip()
        return (
            f"<li><a href='/documents/open?name={quote(name)}'><strong>{_e(plain[:1].upper() + plain[1:])}</strong>"
            f"<small>{_e(words(item.get('note', '')))}</small></a></li>"
        )

    cards = ""
    for group in answer.get("groups") or []:
        items, count = list(group.get("items", [])), int(group.get("count", 0))
        rest = items[DOCS_SHOWN:]
        more = f"<details class='more'><summary>{count - DOCS_SHOWN} more</summary><ul>{''.join(map(row, rest))}</ul></details>" if rest else ""
        cards += (
            f"<section class='docgroup' data-group='{_e(group.get('key', ''))}'><h2>{_e(group.get('title', ''))} <em>{count:,}</em></h2>"
            f"<ul>{''.join(map(row, items[:DOCS_SHOWN]))}</ul>{more}</section>"
        )
    return f"<div class='docgroups'>{cards}</div>" if cards else ""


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
    total_said = f"{listed['value']} documents" if str(listed["value"]).isdigit() else listed["value"]
    sheets = ""
    for n, item in enumerate(sorted(listed["items"], key=lambda i: str(i.get("value", "")), reverse=True)):
        name = str(item["label"])
        suffix = _SUFFIX.search(name)
        kind = suffix.group(0)[1:].upper() if suffix else ""
        colour = types.index(kind) % 6 + 1 if kind in types else 6
        plain = _SUFFIX.sub("", name).replace("_", " ").replace("-", " ").strip()
        sheets += (
            f"<a class='sheet' href='/documents/open?name={quote(name)}' style='--n:{n}'><span class='paper'>{_first_words(ctx.docs, name) or '<i></i><i></i><i></i><i></i><i></i>'}<em class='c{colour}'>{_e(kind or 'File')}</em></span>"
            f"<strong>{_e(plain[:1].upper() + plain[1:])}</strong><small>{_e(words(item.get('value', '')))}</small></a>"
        )
    out = f"<section class='shelf-head'>{_figure(total_said)}<div><div class='strip-types'>{strip}</div><ul class='key'>{legend}</ul></div></section>{_document_groups(answer)}<div class='sheets'>{sheets}</div>"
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


_CLOCK = re.compile(r"Today (\d\d):(\d\d)")


def _scene(answer: Mapping[str, Any], ctx: SimpleNamespace) -> str:
    """Your day under its own sky: the weather is the backdrop, with the events below it in time order."""
    weather, plan = _find(answer, "Weather"), _find(answer, "Your day")
    if not weather and not plan:
        return ""
    top, sky = "", ""
    if weather:
        now, _, sky = str(weather["value"]).partition(" ")
        ahead = ""
        for row in weather["items"][1:]:
            span, _, rest = str(row["value"]).partition(", ")
            kind, _, rain = rest.partition(" ")
            wet = f"<small>{_e(rain)}</small>" if kind in ("rain", "storm", "snow") and rain else ""
            ahead += f"<li><span>{_e(_weekday(row['label']))}</span>{_sky(kind)}<b>{_e(span.replace(' to ', ' / '))}</b>{wet}</li>"
        top = (
            f"<div class='weather' aria-label='Weather' role='group'><div class='figure'>{_e(now)}</div><p>{_sky(sky)}{_e(sky.capitalize())}</p></div>"
            f"<ul class='ahead'>{ahead}</ul>"
        )
    drops = "".join(f"<i style='--x:{n * 37 % 101};--d:{n * 53 % 29};--s:{n * 7 % 5}'></i>" for n in range(36)) if sky in ("rain", "storm", "snow") else ""
    return (
        f"<section class='scene on-{_e(sky or 'plain')}' aria-label='Your day'><div class='fx' aria-hidden='true'>{drops}</div>{top}{_wear(answer)}"
        f"{_plan(plan['items'], ctx) if plan else ''}</section>"
    )


def _plan(items: Sequence[Mapping[str, str]], ctx: SimpleNamespace) -> str:
    """Your day as a list in time order, one line each, with a line where the day is now; what has no time, or is tomorrow, comes after."""
    timed = sorted((int(at[1]) * 60 + int(at[2]), str(row["label"])) for row in items if (at := _CLOCK.fullmatch(str(row["value"]))))
    clock = datetime.now().astimezone()
    now = (
        clock.hour * 60 + clock.minute // 10 * 10 if clock.date() == ctx.today else None
    )  # in steps of ten minutes, so an open page is not redrawn all the time
    rows, marked = "", now is None
    for at, label in timed:
        if not marked and now is not None and at >= now:
            rows, marked = f"{rows}<li class='now'><small>Now</small></li>", True
        rows += f"<li{' class=past' if now is not None and at < now else ''}><small>{at // 60:02d}:{at % 60:02d}</small><b>{_e(label)}</b></li>"
    rest = "".join(f"<li><small>{_e(words(row['value']))}</small><b>{_e(row['label'])}</b></li>" for row in items if not _CLOCK.fullmatch(str(row["value"])))
    return f"<h2>Your day</h2><ul class='day-plan'>{rows}{rest}</ul>"


_DAYS = re.compile(r"(.*?)(\d+) (days?\b.*)")


def _ticket(row: Mapping[str, str]) -> str:
    """One thing to do as a card that opens the chat on it: how long is left is the largest thing on it."""
    *facts, when = words(row["value"]).split(" · ")
    found = _DAYS.fullmatch(when)
    left = (
        f"<small>{_e(found[1])}</small><strong>{_e(found[2])}</strong><small>{_e(found[3])}</small>" if found else f"<strong class='word'>{_e(when)}</strong>"
    )
    near = max(4, 100 - int(found[2]) * 100 // 30) if found and "late" not in found[3] else 100
    fact = f"<em>{_e(' · '.join(facts))}</em>" if facts else ""
    return (
        f"<button type='submit' class='ticket{' soon' if not found or near == 100 else ''}' name='q' value='{_e('Tell me about ' + str(row['label']))}'>"  # noqa: PLR2004
        f"<span class='left' style='--near:{near}%'>{left}</span><span class='what'><b>{_e(row['label'])}</b>{fact}</span></button>"
    )


def _to_do(answer: Mapping[str, Any]) -> str:
    """What is to be done, then what is coming up, as one set of tickets with the nearest first."""
    parts = [part for title in ("To do", "Coming up") if (part := _find(answer, title))]
    if not parts:
        return ""
    tickets = "".join(_ticket(row) for part in parts for row in part["items"])
    title = _e(parts[0]["title"])
    return f"<form class='tickets part' method='post' action='/chat' aria-label='{title}'><h2>{title}</h2><div>{tickets}</div></form>"


def _headlines(answer: Mapping[str, Any]) -> str:
    """Mail that needs an answer, news and scores as short headlines."""
    out = ""
    for title in ("Mail needing you", "News", "Scores"):
        if part := _find(answer, title):
            rows = "".join(f"<li><b>{_e(row['label'])}</b><small>{_e(words(row['value']))}</small></li>" for row in part["items"])
            head = f"<a href='/mail'>{title}</a>" if title == "Mail needing you" else title
            out += f"<section class='headlines' aria-label='{title}'><h2>{head}</h2><ul>{rows}</ul></section>"
    return f"<div class='agenda part'>{out}</div>" if out else ""


def _wear(answer: Mapping[str, Any]) -> str:
    """What to wear, under the weather it follows from."""
    clothes = _find(answer, "What to wear")
    if not clothes:
        return ""
    items = "".join(f"<li title='{_e(row['value'])}'>{_garment(row['label'])}{_e(row['label'])}</li>" for row in clothes["items"])
    return f"<ul class='wear' aria-label='What to wear'>{items}</ul>"


def _weekday(iso: str) -> str:
    try:
        return date.fromisoformat(iso).strftime("%a")
    except ValueError:
        return iso


def _today(answer: Mapping[str, Any], ctx: SimpleNamespace) -> str:
    """Today is a front page: in the order it matters: what cannot wait, the day with its weather and clothes, what to do, the top three, mail and news, then this day in an earlier year."""
    stories = [dict(c) for c in answer.get("insights", []) if not c.get("urgent") and not str(c.get("title", "")).startswith(_COUNTS)]
    planned = trips(ctx.fetch, ctx.today)
    if planned and len(stories) < TOP and not any(s.get("kind") == "travel" for s in stories):
        count, unit = _togo(planned[0], ctx.today)
        stories.append({"kind": "travel", "title": planned[0]["place"], "value": f"{count} {unit}".strip(), "detail": _span(planned[0])})
    burning = "".join(
        f"<a class='k-{_e(c.get('kind', ''))}' href='{AREA_LINKS.get(str(c.get('kind', '')), '/today')}'><span class='kicker'>{_mark(c)}{_e(words(c.get('title', '')))}</span>"
        f"{_huge(c.get('value', ''))}<small class='detail'>{_e(words(c.get('detail', '')))}</small></a>"
        for c in [c for c in answer.get("insights", []) if c.get("urgent")][:3]
    )
    now = f"<section class='burning' aria-label='Cannot wait'><h2>Cannot wait</h2><div>{burning}</div></section>" if burning else ""
    memory = _on_this_day(ctx.photos, ctx.today, past_trips(ctx.fetch, ctx.today), ctx.used)  # before the stories, which then show other photos
    top = _top(stories, ctx, linked=True)
    return now + _scene(answer, ctx) + _to_do(answer) + top + _headlines(answer) + memory  # duties, the day, then what is interesting


def _on_this_day(photos: Sequence[Any], today: date | None, past: Sequence[Mapping[str, Any]] = (), used: set[str] | None = None) -> str:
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
    if used is not None:
        used.update(p.file for p in shot[:5])
    trip = next((t for t in away if t["end"].year == year), None)
    near = list(dict.fromkeys(p.place for p in shot if p.place))[:2]
    told = f"You were on your {_span(trip)} trip to {trip['place']}." if trip else (f"You were near {' and '.join(near)}." if near else "")
    line = f"<p>{_e(told)}</p>" if told else ""
    shots = "".join(_shot(p, large=n == 0) for n, p in enumerate(shot[:5]))
    art = f"<div class='prints'>{shots}</div>" if shots else _rings(ago)
    return f"<section class='flashback{'' if shots else ' plain'}' aria-label='{title}'>{art}<div class='told'><h2>{title}</h2>{line}</div></section>"


def _on(today: date, year: int) -> date:
    """This day in `year`; 29 February falls back to the 28th."""
    try:
        return today.replace(year=year)
    except ValueError:
        return today.replace(year=year, day=28)


def _fill(count: int) -> list[str]:
    """Widths for `count` small tiles (the Mail page's) so that every row is full: rows of three, and a last row of two or four halves, or one whole."""
    if count % 3 == 1 and count > 1:
        return ["w4"] * (count - 4) + ["w6"] * 4
    return ["w4"] * (count - count % 3) + {0: [], 1: ["w12"], 2: ["w6", "w6"]}[count % 3]


# -- what Atlas noticed, as posters -------------------------------------------------------------------------------------------------------------
# A card's picture is chosen from its kind and from what its own text states; a card that states nothing to draw gets its area's sign. Every
# bar, dot and ring stands for a figure on the card or for the owner's own records, never for anything else.

_LEADS = re.compile(r"([+-]?[€$£₹]?-?\d[\d,]*)((?:\.\d+)?)(\s?[%°])?(?:\s+(.+))?")
_SAME = re.compile(
    r"(?:\bwas|\bfrom|\bunder|\busual day:|\blowest: \w+,|\bbefore[^:.]*:)\s+(?P<cur>[A-Z]{3} )?(?P<n>\d[\d,]*(?:\.\d+)?)(?: (?P<unit>[^\s.]+))?", re.IGNORECASE
)
_ABOVE = re.compile(r"(?P<cur>[A-Z]{3}) (?P<n>\d[\d,]*(?:\.\d+)?) above\b")
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_ORNAMENTS = ("coins", "names", "rings", "pile", "sign")  # pictures that say nothing the words do not: the lead story only
MOST_DOTS = 400
HALF = 30  # days in each half of the picture of a measure
NARROW, WIDE = 0.3, 0.62  # widths of a thin and a normal character, in em, to fit a figure to its poster


def _context(**given: Any) -> SimpleNamespace:
    """What the drawing functions may read. `used` holds the pictures already shown, so that no two posters share one."""
    return SimpleNamespace(**{"fetch": None, "post": None, "photos": (), "videos": (), "locate": None, "today": None, "docs": None, "used": set(), **given})


def _mark(card: Mapping[str, Any]) -> str:
    return _icon(str(card["kind"])) if card.get("kind") in ICONS else ""


def _width(text: str) -> float:
    return sum(NARROW if c in ",.'°iIl " else WIDE for c in text)


def _huge(value: object) -> str:
    """The card's value as large as its poster allows: the figure first, its unit smaller below it, words as they are."""
    said = words(value)
    found = _LEADS.fullmatch(said)
    if not found:
        longest = max((_width(word) for word in said.split()), default=1.0)
        return f"<div class='figure text' style='--w:{max(longest, _width(said) / 2, 2.4):.2f}'>{_e(said)}</div>"
    whole, cents, sign, unit = found[1], found[2], found[3] or "", found[4] or ""
    if len(unit) == 1:  # "16.0 C" is one figure
        sign, unit = f" {unit}", ""
    symbol = re.match(r"[^\d]*", whole)[0]  # type: ignore[index]
    dated = unit.split(" ")[0] in (*MONTHS, *MONTHS_LONG)  # a date does not count up
    digits = f"<span{'' if dated else ' data-count'}>{_e(whole[len(symbol) :])}</span>"
    small = f"<small class='cents'>{_e(cents)}</small>" if cents else ""
    width = _width(whole + sign) + _width(cents) * 0.6 + _width(f" {unit}" if unit else "") * 0.36
    return f"<div class='figure' style='--w:{max(width, 1.5):.2f}'>{_e(symbol)}{digits}{small}{_e(sign)}{f'<small class=unit> {_e(unit)}</small>' if unit else ''}</div>"


def _poster(card: Mapping[str, Any], ctx: SimpleNamespace, size: str, *, linked: bool = False) -> str:
    """One thing Atlas noticed: its title, value and detail, with a picture of what it says. Only the lead is in colour; the others are
    quiet, and keep a picture only when it shows something."""
    kind, lead = str(card.get("kind", "")), size == "lead"
    said = SimpleNamespace(kind=kind, title=str(card.get("title", "")), value=str(card.get("value", "")), detail=str(card.get("detail", "")))
    art, name = next(((drawn, draw.__name__.removeprefix("_art_")) for draw in _ARTS if (drawn := draw(said, ctx))), (_sign(kind), "sign"))
    if not lead:
        name = {"photo": "thumb"}.get(name, name)
        art = "" if name in _ORNAMENTS else art
    tag, link = ("a", f" href='{AREA_LINKS.get(kind, '/today')}'") if linked else ("section", "")
    look = "lead t-bright" if lead else "quiet t-paper"
    picture = f"<div class='art' aria-hidden='true'>{art}</div>" if art else ""
    return (
        f"<{tag} class='poster k-{_e(kind)} {look} {f'a-{name}' if art else 'bare'}'{link}><div class='say'><h2 class='kicker'>{_mark(card)}{_e(words(said.title))}</h2>"
        f"{_huge(said.value)}<small class='detail'>{_e(words(said.detail))}</small></div>{picture}</{tag}>"
    )


TOP = 3  # a page opens with the top three of the day, the best first


def _top(cards: Sequence[Mapping[str, Any]], ctx: SimpleNamespace, *, linked: bool = False) -> str:
    """The top stories side by side, the first in colour. They come already ranked; one alone needs no heading."""
    best = cards[:TOP]
    if not best:
        return ""
    drawn = "".join(_poster(card, ctx, "quiet" if n else "lead", linked=linked) for n, card in enumerate(best))
    head = f"<h2>Top {len(best)} today</h2>" if len(best) > 1 else ""
    return f"<section class='noticed' aria-label='Top of the day'>{head}<div class='{'best' if len(best) > 1 else ''}'>{drawn}</div></section>"


def _places(ctx: SimpleNamespace) -> list[str]:
    """The places the owner's trips and photos name, the longest name first."""
    if not hasattr(ctx, "places"):
        went = [t["place"] for past in (False, True) for t in trips(ctx.fetch, ctx.today, past=past)] if ctx.today else []
        ctx.places = sorted({p.split(",")[0].strip() for p in (*went, *(_place(p) for p in ctx.photos)) if p.strip()}, key=lambda p: (-len(p), p))
    return ctx.places


def _named(said: SimpleNamespace, ctx: SimpleNamespace) -> str:
    text = f"{said.title} {said.value} {said.detail}".lower()
    return next((p for p in _places(ctx) if re.search(rf"\b{re.escape(p.lower())}\b", text)), "")


def _art_photo(said: SimpleNamespace, ctx: SimpleNamespace) -> str:
    """The owner's own photo of the place a travel story is about, filling the poster."""
    place = _named(said, ctx) if said.kind == "travel" else ""
    there = [p for p in ctx.photos if place and _place(p).lower() == place.lower() and p.file not in ctx.used]
    if not there:
        return ""
    photo = next((p for p in there if p.width >= p.height), there[0])
    ctx.used.add(photo.file)
    return f"<img src='{_large(photo)}' alt=''>"


def _art_map(said: SimpleNamespace, ctx: SimpleNamespace) -> str:
    """Where it is, when there is no photo of it yet."""
    place = _named(said, ctx) if said.kind == "travel" and ctx.locate is not None else ""
    at = ctx.locate(place) if place and f"map {place}" not in ctx.used else None
    if not at:
        return ""
    ctx.used.add(f"map {place}")
    drawn = _map([{"title": place, "latitude": at[0], "longitude": at[1]}], ratio=1.5)
    # the poster is itself a link, and a link inside a link breaks it apart
    return re.sub(r"<a class='pin([^>]*?) href='[^']*'([^>]*)>(.*?)</a>", r"<span class='pin\1\2>\3</span>", drawn)


def _art_prints(said: SimpleNamespace, ctx: SimpleNamespace) -> str:
    """The photos a photo story counts, as a few prints: those of its place, or of its month."""
    if said.kind != "photos":
        return ""
    place, text = _named(said, ctx), f"{said.title} {said.value}"
    month = next((f"{text[at.end() :].strip()[:4]}-{n:02d}" for n, name in enumerate(MONTHS_LONG, 1) if (at := re.search(rf"\b{name}\b", text))), "")
    those = [p for p in ctx.photos if (_place(p).lower() == place.lower() if place else bool(month) and p.taken.startswith(month))]
    fresh = sorted(those, key=lambda p: p.file in ctx.used)  # what was not shown yet comes first
    ctx.used.update(p.file for p in fresh[:3])
    return "".join(f"<img src='{_large(p)}' alt=''>" for p in fresh[:3])


def _art_coins(said: SimpleNamespace, _ctx: SimpleNamespace) -> str:
    """The same charge, as often as it was taken."""
    times = re.search(r"\b([2-6]) times\b", said.detail) if said.kind == "money" else None
    return f"<b>{_e(words(said.value))}</b>" * int(times[1]) if times else ""


def _before(said: SimpleNamespace) -> tuple[float, str] | None:
    """The earlier or usual figure the detail states, when it is in the same unit as the value."""
    found, value = _SAME.search(said.detail), _LEADS.fullmatch(words(said.value))
    if not found or not value:
        return None
    unit = (value[4] or "").split(" ")[0]
    if (found["cur"] or "").strip() != (said.value[:3] if _MONEY.match(said.value) else "") or (
        not found["cur"] and (found["unit"] or "").rstrip(",.") != unit
    ):
        return None
    return _amount(found["n"]), words(f"{found['cur'] or ''}{found['n']}")


def _art_week(said: SimpleNamespace, _ctx: SimpleNamespace) -> str:
    """The week, with the day the story is about standing out and the day it is compared with at its own height."""
    top = next((n for n, day in enumerate(_WEEKDAYS) if re.search(rf"\b{day}s?\b", said.title)), None)
    if top is None:
        return ""
    low = next((n for n, day in enumerate(_WEEKDAYS) if f"Lowest: {day}" in said.detail), None)
    other, now = _before(said), _amount(said.value) or 1.0
    bars = ""
    for n, day in enumerate(_WEEKDAYS):
        height = 1.0 if n == top else min(1.0, other[0] / now) if other and n == low else 0.0
        bars += f"<li class='{'on' if n == top else 'low' if height else ''}'><i style='--h:{height:.3f}'></i><span>{day[:1]}</span></li>"
    return f"<ol>{bars}</ol>"


def _art_halves(said: SimpleNamespace, ctx: SimpleNamespace) -> str:
    """The readings of a measure as dots: the last 30 days against the 30 before, each with the average the card states."""
    other = _before(said) if said.kind == "wellbeing" and "30 days" in f"{said.title} {said.detail}" else None
    points = [(day, v) for d, v, _ in _readings_of(said, ctx) if (day := _day(d)) and 0 <= (ctx.today - day).days < 2 * HALF] if other else []
    if other is None or len(points) < 10:  # noqa: PLR2004 - too few dots are no picture
        return ""
    now = _amount(said.value)
    low, high = min(v for _, v in points), max(v for _, v in points)
    at = lambda v: 92 - (v - low) / ((high - low) or 1.0) * 84  # noqa: E731
    dots = "".join(
        f"<i class='{'on' if (ago := (ctx.today - d).days) < HALF else ''}' style='left:{(59 - ago) / 59 * 100:.1f}%;top:{at(v):.1f}%'></i>" for d, v in points
    )
    return f"{dots}<hr style='top:{at(other[0]):.1f}%'><hr class='on' style='top:{at(now):.1f}%'>"


def _art_duel(said: SimpleNamespace, _ctx: SimpleNamespace) -> str:
    """Two columns: what it was, and what it is now."""
    other, now = _before(said), _amount(said.value)
    top = max(other[0], now) if other else 0.0
    if other is None or top <= 0:
        return ""
    value = re.sub(r" .*", "", words(said.value))
    return f"<ol><li style='--h:{other[0] / top:.3f}'><b>{_e(other[1])}</b><i></i></li><li class='on' style='--h:{now / top:.3f}'><b>{_e(value)}</b><i></i></li></ol>"


def _art_above(said: SimpleNamespace, _ctx: SimpleNamespace) -> str:
    """One column, with the part that is above the usual lifted off it."""
    found, now = _ABOVE.search(said.detail), _amount(said.value)
    more = _amount(found["n"]) if found else 0.0
    if not found or not 0 < more < now:
        return ""
    return f"<div style='--more:{more / now:.3f}'><i class='on'><b>+{_e(words(found['cur'] + ' ' + found['n']))}</b></i><i></i></div>"


def _art_share(said: SimpleNamespace, _ctx: SimpleNamespace) -> str:
    """A share as a hundred dots, as many lit as the percentage says."""
    found = re.fullmatch(r"(\d{1,3})%", said.value)
    return _dots(100, int(found[1])) if found and int(found[1]) <= 100 else ""  # noqa: PLR2004


def _art_names(said: SimpleNamespace, _ctx: SimpleNamespace) -> str:
    """The names the detail lists, as a stack of cards."""
    names = [name.strip() for name in said.detail.rpartition(": ")[2].split(",")] if ": " in said.detail else []
    if len(names) < 2 or any(_NUMBER.search(name) or len(name) > 40 for name in names):  # noqa: PLR2004
        return ""
    return "".join(f"<span style='--n:{n}'><i>{_e(name[:1].upper())}</i>{_e(name)}</span>" for n, name in enumerate(names[:4]))


def _art_rings(said: SimpleNamespace, _ctx: SimpleNamespace) -> str:
    """A memory as the rings of a tree: one for each year."""
    found = re.match(r"(\d{1,2}) years? ago", said.value)
    return _rings(int(found[1])) if found else ""


def _art_tally(said: SimpleNamespace, _ctx: SimpleNamespace) -> str:
    """A count as that many marks: payments, photos, or the days still to go."""
    found = re.search(r"\b(\d[\d,]*) (?:payments|photos|days to go|days?$)", f"{said.detail} · {said.value}")
    count = int(_amount(found[1])) if found else 0
    return _dots(count, count) if 2 <= count <= MOST_DOTS else ""  # noqa: PLR2004


def _art_pile(said: SimpleNamespace, _ctx: SimpleNamespace) -> str:
    """A small count of papers as a pile of that many sheets."""
    count = int(said.value) if said.kind in ("papers", "inbox", "travel") and re.fullmatch(r"\d", said.value) else 0
    return "".join(f"<i style='--n:{n}'></i>" for n in range(count))


def _readings_of(said: SimpleNamespace, ctx: SimpleNamespace) -> list[tuple[str, float, str]]:
    """The history of the measure a health story names."""
    if said.kind != "wellbeing" or ctx.post is None or ctx.today is None:
        return []
    title = said.title.lower()
    found = next((m for m in _measures(_answer(ctx.fetch, "health")) if m["measure"].replace("_", " ").lower() in title), None)
    return readings(ctx.post, found["measure"], found["unit"]) if found else []


def _art_trace(said: SimpleNamespace, ctx: SimpleNamespace) -> str:
    points = _readings_of(said, ctx)
    named = re.search(r"\d{4}-\d{2}-\d{2}", said.detail)  # a story about one day marks that day
    at = next((n for n, point in enumerate(points) if named and point[0][:10] == named[0]), -1)
    return _line(points, tips=False, mark=at)


def _art_months(said: SimpleNamespace, ctx: SimpleNamespace) -> str:
    """The months of spending, for a story about one of them."""
    if said.kind != "money" or not re.search(r"\d{4}-\d{2}\b(?!-)", f"{said.title} {said.detail}"):
        return ""
    months = _find(_answer(ctx.fetch, "money"), "Spending by month")
    return _columns(months["items"]) if months else ""


_ARTS = (
    _art_photo, _art_map, _art_prints, _art_coins, _art_week, _art_halves, _art_duel, _art_above, _art_share, _art_names, _art_rings, _art_tally, _art_pile,
    _art_trace, _art_months,
)  # fmt: skip


def _dots(count: int, lit: int) -> str:
    across = count if count <= 10 else max(10, min(25, round((count * 1.6) ** 0.5)))  # noqa: PLR2004
    return f"<div style='--across:{across}'>{'<i class=on></i>' * lit}{'<i></i>' * (count - lit)}</div>"


def _rings(years: int) -> str:
    """One ring for each year, the newest outermost."""
    count = max(1, min(years, 40))
    return (
        "<svg class='years' viewBox='-50 -50 100 100' aria-hidden='true'>"
        + "".join(f"<circle r='{48 * (n + 1) / (count + 1) + 1:.1f}'/>" for n in range(count))
        + "<circle class='heart' r='3'/></svg>"
    )


def _sign(kind: str) -> str:
    return _icon(kind if kind in ICONS else "today")


DRAW: dict[str, Callable[[Mapping[str, Any], SimpleNamespace], str]] = {
    "today": _today, "money": _money, "health": _health, "photos": _photos, "energy": _energy, "travel": _travel, "documents": _documents,
}  # fmt: skip


def block(
    link: Any,
    name: str,
    *,
    photos: Sequence[Any] = (),
    videos: Sequence[Any] = (),
    locate: Callable[[str], Any] | None = None,
    today: date | None = None,
    docs: Any = None,
) -> str:
    """The page body for one Core page: only what the Core and the owner's own catalogue hold; with none, the quiet empty picture."""
    fetch = getattr(link, "fetch", None)
    ctx = _context(fetch=fetch, post=getattr(link, "post", None), photos=photos, videos=videos, locate=locate, today=today or date.today(), docs=docs)  # noqa: DTZ011 - the day on this computer
    answer = _answer(fetch, name)
    drawn = DRAW[name](answer, ctx)
    if name != "today":
        drawn = _noticed(answer, ctx) + drawn
    return drawn or _empty(name)


# Questions a tap puts to the chat. They ask; they state nothing.
QUESTIONS = {
    "today": ("What needs my attention today?", "What is coming up this week?"),
    "money": ("What did I spend last month?", "Which bills are due?"),
    "health": ("What do my health records say?", "When is my next appointment?"),
    "photos": ("Show my photos from last summer", "Which photos are blurred or twice?"),
    "energy": ("When do my home contracts renew?", "What did energy cost me?"),
    "travel": ("What trips do I have coming up?", "Which travel papers do I have?"),
    "documents": ("What are my newest documents about?", "Which documents need action?"),
    "mail": ("Which mails need a reply?", "What came in today?"),
    "actions": ("What have you done for me this week?", "What is waiting for my approval?"),
}
FILL_SHOTS = 6


def filler(name: str, fetch: Any, photos: Sequence[Any] = ()) -> str:
    """So that no page is blank or loses its look: the owner's own pictures, then cards for what is not connected, what is still being read and
    questions to tap. Nothing is made up."""
    out = ""
    newest = sorted((p for p in photos if p.width >= p.height), key=lambda p: p.taken, reverse=True)[:FILL_SHOTS]
    if newest:
        cells = "".join(f"<div class='cell' style='--r:{(p.width / p.height) if p.height else 1.4:.3f}'>{_shot(p)}</div>" for p in newest)
        out += f"<section class='month' aria-label='Latest pictures'><div class='wall'>{cells}</div></section>"
    cards = _to_connect(fetch) + _reading_cards(fetch)
    cards += "".join(
        f"<form method='post' action='/chat'><button type='submit' class='tile' name='q' value='{_e(q)}'><strong>{_e(q)}</strong></button></form>"
        for q in QUESTIONS.get(name, ())
    )
    return out + (f"<div class='fill'>{cards}</div>" if cards else "")


def _reading_cards(fetch: Any) -> str:
    status = fetch("/v1/index/status") if fetch is not None else None
    return "".join(
        f"<a class='tile' href='/settings'><strong>{_e(str(row.get('source_type')).capitalize())}</strong>"
        f"<progress max='{row['total']}' value='{row['indexed']}'></progress><small>{row['indexed']:,} of {row['total']:,}</small></a>"
        for row in (status or {}).get("sources", [])
        if isinstance(row.get("indexed"), int) and isinstance(row.get("total"), int) and row["indexed"] < row["total"]
    )


def _to_connect(fetch: Any) -> str:
    """A card for each source not connected yet, with its one step."""
    reply = fetch("/v1/sources") if fetch is not None else None
    steps = {"allow": ("Allow", "/consent"), "connect": ("Connect", "/mail/connect")}
    return "".join(
        f"<a class='tile' href='{steps[row['action']][1]}'><strong>{steps[row['action']][0]} {_e(row.get('title'))}</strong></a>"
        for row in (reply or {}).get("sources", [])
        if row.get("action") in steps
    )


# Cards that only repeat what the page already shows large: the month's total and change, and plain counts.
_COUNTS = ("Recent documents", "Documents indexed", "Latest document date", "Travel items", "Health readings", "Trips on file")  # a count is not news
_SHOWN_ALREADY = ("Spending in", "Change on last month", *_COUNTS)


def _noticed(answer: Mapping[str, Any], ctx: SimpleNamespace | None = None) -> str:
    """The top of what Atlas noticed in this page's own data, above the page's dashboard."""
    return _top([c for c in answer.get("insights", []) if not str(c.get("title", "")).startswith(_SHOWN_ALREADY)], ctx or _context())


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


def page(  # noqa: PLR0913 - what the website holds for the page, each by name
    link: Any,
    name: str,
    running: bool = False,
    *,
    photos: Sequence[Any] = (),
    videos: Sequence[Any] = (),
    locate: Callable[[str], Any] | None = None,
    today: date | None = None,
    docs: Any = None,
) -> bytes:
    """The whole screen for one Core page, in the shared frame."""
    today = today or date.today()  # noqa: DTZ011 - the day on this computer
    body = block(link, name, photos=photos, videos=videos, locate=locate, today=today, docs=docs)
    empty = "empty-frame" in body
    first = name in ("documents", "photos") or (name in _CHANGE and link is not None)  # an empty page still offers its first file
    # the whole screen is never blank: cards for what is still missing and, where no picture is shown yet, the latest ones
    body += filler(name, getattr(link, "fetch", None), photos if name != "photos" and "data-shot" not in body else ())
    action = "" if empty and not first and not photos else _action(name, running)
    title = TITLES[name]
    said = f"<span class='kicker'>{today.strftime('%A')} {today.day} {MONTHS_LONG[today.month - 1]}</span>" if name == "today" else ""
    head = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas {_e(title)}</title><style>{_CSS}{PAGE_CSS}</style></head><body>"
    )
    scripts = f"<script>{COUNT_SCRIPT}</script>" + (f"<script>{PHOTO_SCRIPT}</script>" if "data-shot" in body or "data-video" in body else "")
    if name in LIVE_REFRESH_PAGES:
        scripts += f"<script>{LIVE_REFRESH_SCRIPT}</script>"
    content = f"<div class='page p-{name}' data-live='{'5' if running else '30'}'><header class='top'><div>{said}<h1>{_e(title)}</h1></div>{action}</header>{body}</div>{scripts}"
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


# The large figures count up once when they come into view. The text ends exactly as it was sent; with reduced motion nothing moves.
COUNT_SCRIPT = """
(function(){
  if(matchMedia('(prefers-reduced-motion: reduce)').matches||!('IntersectionObserver' in window))return;
  var seen=new IntersectionObserver(function(list){list.forEach(function(e){
    if(!e.isIntersecting)return;seen.unobserve(e.target);
    var el=e.target,said=el.textContent,end=Number(said.replace(/,/g,'')),from=performance.now(),page=el.closest('.page');
    if(!(end>3)||!page||page.classList.contains('settled'))return;
    requestAnimationFrame(function step(now){var k=Math.min(1,Math.max(0,(now-from)/1100)),n=Math.round(end*(1-Math.pow(1-k,4)));
      el.textContent=k<1?(said.indexOf(',')>0?n.toLocaleString('en-US'):String(n)):said;if(k<1)requestAnimationFrame(step);});
  });},{threshold:.4});
  document.querySelectorAll('.page [data-count]').forEach(function(el){seen.observe(el);});
})();
"""

# Photos open full screen in place (arrows and swipe move, Esc closes), and a place filters the wall without a new page.
PHOTO_SCRIPT = """
(function(){
  var root=document.querySelector('.page');if(!root)return;
  function list(a){var s=a&&a.closest('.strip');if(s)return Array.prototype.slice.call(s.querySelectorAll('[data-shot]'));return Array.prototype.filter.call(root.querySelectorAll('.wall [data-shot]'),function(a){return a.offsetParent;}).concat(root.querySelector('.wall')?[]:Array.prototype.slice.call(root.querySelectorAll('[data-shot]')));}
  var box=null,at=0,all=[];
  function show(n){at=(n+all.length)%all.length;var a=all[at];var img=box.querySelector('img');img.classList.remove('in');img.onload=function(){img.classList.add('in');};img.src=a.getAttribute('href');box.querySelector('p').textContent=a.getAttribute('data-say');}
  function open(a){
    all=list(a);at=all.findIndex(function(x){return x.getAttribute('href')===a.getAttribute('href');});if(at<0){all=[a];at=0;}
    box=document.createElement('dialog');box.className='viewer-box';box.innerHTML="<img alt=''><p></p><button type='button' class='prev' aria-label='Previous'>&#8249;</button><button type='button' class='next' aria-label='Next'>&#8250;</button><button type='button' class='shut' aria-label='Close'>&#215;</button>";
    document.body.appendChild(box);box.showModal();show(at);
    box.addEventListener('click',function(e){if(e.target.className==='prev')show(at-1);else if(e.target.className==='next')show(at+1);else if(e.target.tagName!=='IMG')box.close();});
    box.addEventListener('keydown',function(e){if(e.key==='ArrowLeft')show(at-1);if(e.key==='ArrowRight')show(at+1);});
    var x=0;box.addEventListener('pointerdown',function(e){x=e.clientX;});box.addEventListener('pointerup',function(e){var d=e.clientX-x;if(Math.abs(d)>50)show(at+(d<0?1:-1));});
    box.addEventListener('close',function(){box.remove();});
  }
  function play(a){
    var v=document.createElement('dialog');v.className='viewer-box';v.innerHTML="<video controls autoplay playsinline></video><button type='button' class='shut' aria-label='Close'>&#215;</button>";
    var film=v.querySelector('video');film.src=a.getAttribute('href');film.setAttribute('aria-label',a.getAttribute('aria-label'));
    document.body.appendChild(v);v.showModal();
    v.addEventListener('click',function(e){if(e.target!==film)v.close();});
    v.addEventListener('close',function(){film.pause();film.removeAttribute('src');film.load();v.remove();});
  }
  root.addEventListener('click',function(e){
    var c=e.target.closest('[data-video]');if(c){e.preventDefault();e.stopPropagation();play(c);return;}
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
.hero .chip{align-self:flex-start;margin-top:auto}.chip b,.chip em{white-space:nowrap}.chip{display:inline-flex;flex-wrap:wrap;gap:8px;padding:8px 14px;border-radius:99px;background:rgba(255,255,255,.16);font-size:.9rem;font-weight:650}.chip em{color:rgba(255,255,255,.86);font-weight:500}
.hero .columns,.hero .line{height:240px}.hero .columns li>i{background:rgba(255,255,255,.28)}.hero .columns li:last-child>i,.hero .columns li:hover>i{background:#fff}.hero .columns li>span{color:rgba(255,255,255,.86)}
.hero .line .fill{opacity:.2}.hero .line .end,.hero .line li:hover::before{box-shadow:0 0 0 5px rgba(255,255,255,.25)}.hero .line .stroke{stroke-width:3.5}
.ledger{background:linear-gradient(140deg,#0d2b4f,#1c569c 70%,#2b6fbf)}
.pulse{background:linear-gradient(140deg,#7a1730,#b8324a 60%,#c8483f);grid-template-columns:1fr;gap:8px;padding-bottom:0}.pulse .line{height:170px;margin:0 calc(-1*clamp(24px,3.6cqi,40px))}.pulse .end{left:calc(100% - 26px)!important;display:none}
.sun{background:radial-gradient(circle at 92% -10%,#d98b16,transparent 46%),linear-gradient(140deg,#5c3500,#8a5406 60%,#9c600a)}
/* What Atlas noticed: one lead story in colour, the others quiet. */
.page{--bright:#8fe3c9;--bright-ink:#05302a;--deep:#0f3b33;--pop:#8ad5c2}
.k-money{--bright:#a5d0ff;--bright-ink:#06224a;--deep:#0d3474;--pop:#8cc4ff}.k-wellbeing{--bright:#ffb4a2;--bright-ink:#4a0d14;--deep:#7d1732;--pop:#ffab9b}.k-travel{--bright:#d2ee76;--bright-ink:#1b3206;--deep:#1d4c28;--pop:#cdea74}
.k-papers,.k-inbox{--bright:#cdc2ff;--bright-ink:#21145f;--deep:#34278f;--pop:#c9bdff}.k-photos{--bright:#ffb5da;--bright-ink:#4d0b33;--deep:#771c53;--pop:#ffb0d9}.k-energy{--bright:#ffd479;--bright-ink:#3d2600;--deep:#6b4300;--pop:#ffd27a}
.poster{position:relative;max-width:none;display:grid;grid-template-columns:minmax(0,1fr);grid-template-rows:auto minmax(0,1fr);gap:22px;min-width:0;min-height:380px;padding:26px 28px;border-radius:34px;overflow:hidden;isolation:isolate;transition:transform .45s cubic-bezier(.2,.8,.2,1),box-shadow .45s}
a.poster:hover{text-decoration:none;transform:translateY(-6px);box-shadow:0 34px 60px -30px rgba(0,0,0,.55)}
.t-bright{background:var(--bright);color:var(--bright-ink);--on:var(--bright-ink);--off:color-mix(in srgb,var(--bright-ink) 20%,transparent);--back:var(--bright)}
.t-paper{background:var(--surface);color:var(--ink);box-shadow:var(--lift);--on:var(--accent);--off:color-mix(in srgb,var(--accent) 22%,transparent);--back:var(--surface)}
.say{container-type:inline-size;display:flex;flex-direction:column;gap:10px;min-width:0;position:relative;z-index:1}
.poster .kicker,.burning .kicker{margin:0;color:inherit;font-size:1.06rem;font-weight:700;letter-spacing:-.015em;line-height:1.25}.t-paper .kicker,.t-paper .figure:not(.text){color:var(--accent)}
.poster .figure,.burning .figure{--most:7.5rem;color:inherit;font-weight:800;line-height:.9;letter-spacing:-.065em;white-space:normal;font-size:clamp(2.4rem,calc(98cqi/var(--w)),var(--most));margin:4px 0 2px -.03em}
.poster .figure.text{--most:3.9rem;line-height:.96;letter-spacing:-.055em;text-wrap:balance;overflow-wrap:anywhere}
.poster .figure small,.burning .figure small{opacity:1}.figure .cents{font-size:.6em;letter-spacing:-.03em;font-weight:750}.figure .unit{font-size:max(1.1rem,.34em);letter-spacing:-.02em;font-weight:700}
.detail{color:inherit;font-size:1.02rem;line-height:1.42;font-weight:550;text-wrap:pretty;opacity:.92}
.art{position:relative;min-width:0;min-height:150px;display:grid}
.poster.lead:not(.a-photo){grid-template-columns:minmax(0,1.05fr) minmax(0,1fr);grid-template-rows:minmax(0,1fr)}
.poster.lead{min-height:250px;padding:clamp(24px,3cqi,36px);gap:clamp(22px,4cqi,56px)}.lead>.art{max-height:210px}.lead:is(.a-map,.a-duel,.a-photo)>.art{max-height:none}.lead:is(.a-week,.a-halves,.a-trace)>.art{width:100%}.lead .figure{--most:7rem}.lead .figure.text{--most:4.6rem}.lead .detail{font-size:1.12rem;margin-top:auto;padding-top:12px;max-width:25em}.lead .kicker{font-size:1.14rem}
.poster.quiet{grid-template-columns:minmax(0,1fr) minmax(0,38%);grid-template-rows:auto auto 1fr;align-items:start;gap:8px 20px;min-height:0;padding:22px 24px;border-radius:26px}.quiet>.say{display:contents;container-type:normal}.quiet .kicker{grid-column:1/-1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.quiet .figure,.quiet .detail{grid-column:1}.quiet>.art{grid-column:2;grid-row:2/4;align-self:end;width:100%}.quiet .kicker .i{flex:none}.poster.quiet.bare{grid-template-columns:minmax(0,1fr)}.poster.quiet.w12{grid-template-columns:minmax(0,1fr) minmax(0,26%)}.poster.quiet.w12.bare{grid-template-columns:minmax(0,1fr)}
.quiet .kicker{font-size:1rem;font-weight:650}.quiet .figure{--most:2.9rem;letter-spacing:-.05em;line-height:1}.quiet .figure.figure{margin:0;font-size:var(--most)}.quiet .figure.text{--most:1.9rem;line-height:1.15;padding:4px 0 6px}.quiet .detail{font-size:.96rem;font-weight:500;color:var(--muted);opacity:1}
.quiet>.art{min-height:0;height:112px}.quiet.quiet .art :is(ol,div){min-height:0;height:100%}.quiet:is(.a-share,.a-tally) .art>div{height:auto;gap:3px}.quiet.a-week ol{gap:5px}.quiet.a-week li{gap:5px;font-size:.78rem}.quiet.a-duel li{gap:5px}.quiet.a-duel li b{font-size:.84rem;font-weight:650;letter-spacing:-.02em}.quiet.a-duel .art{margin-bottom:0}.quiet.a-duel li i{border-radius:10px 10px 0 0}.quiet.a-above b{font-size:.84rem}.quiet.a-above i{border-radius:12px}.quiet.a-above .art>div{gap:5px;width:min(80%,130px)}.quiet.a-above i.on{min-height:30px}.quiet.a-halves .art>i{width:6px;height:6px;margin:-3px}.quiet.a-halves .art{margin:0}.quiet.a-thumb img{width:100%;height:112px;object-fit:cover;border-radius:16px}.quiet.a-map .art{margin:0;border-radius:16px;overflow:hidden}.quiet.a-map .pin span{display:none}
/* their pictures */
.a-photo{color:#fff;background:#10201c}.a-photo .art{position:absolute;inset:0;z-index:-1}.a-photo .art img{width:100%;height:100%;object-fit:cover;aspect-ratio:auto;transition:transform 1.4s cubic-bezier(.2,.8,.2,1)}a.a-photo:hover .art img{transform:scale(1.05)}
.a-photo .art::after{content:"";position:absolute;inset:0;background:linear-gradient(to top,rgba(4,16,13,.9),rgba(4,16,13,.5) 46%,rgba(4,16,13,.12) 78%)}.a-photo .say{justify-content:flex-end;grid-row:1/-1}.a-photo :is(.kicker,.figure.figure){color:#fff}.a-photo .detail{margin-top:0}
.a-map .art{margin:-28px -28px -28px 0}.lead.a-map .art{margin:calc(-1*clamp(26px,3.6cqi,44px)) calc(-1*clamp(26px,3.6cqi,44px)) calc(-1*clamp(26px,3.6cqi,44px)) 0}.poster.poster.poster .map{height:100%;min-height:112px;background:color-mix(in srgb,var(--on) 10%,var(--back))}.poster.poster.poster .map path{fill:color-mix(in srgb,var(--on) 30%,var(--back));stroke:var(--back)}.poster .pin i{background:var(--on);border-color:#fff;animation:beat 2.4s ease-in-out infinite}@keyframes beat{50%{box-shadow:0 0 0 14px color-mix(in srgb,var(--on) 0%,transparent)}0%{box-shadow:0 0 0 0 color-mix(in srgb,var(--on) 60%,transparent)}}
.a-prints .art{grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);grid-template-rows:minmax(0,1fr);gap:8px}.a-prints .art img{width:100%;height:100%;min-height:0;aspect-ratio:auto;object-fit:cover;border-radius:16px}.quiet.a-prints .art img{border-radius:12px}
.a-coins .art{display:flex;align-items:center;justify-content:center}.a-coins b{display:grid;place-items:center;flex:0 1 200px;min-width:0;aspect-ratio:1;border-radius:50%;background:var(--on);color:var(--back);font-size:1.45rem;letter-spacing:-.05em;box-shadow:inset 0 0 0 9px var(--on),inset 0 0 0 11px color-mix(in srgb,var(--back) 45%,transparent),0 14px 30px -14px rgba(0,0,0,.5);animation:drop .7s cubic-bezier(.2,1.3,.4,1) both}.a-coins b+b{margin-left:14px;background:var(--back);color:inherit;box-shadow:inset 0 0 0 3px var(--on),inset 0 0 0 12px var(--back),inset 0 0 0 13px var(--off);animation-delay:.18s}
.a-week ol,.a-duel ol{display:flex;align-items:stretch;gap:clamp(5px,1.4cqi,14px);margin:0;padding:0;list-style:none;min-height:170px}.a-week li{flex:1;display:flex;flex-direction:column;justify-content:flex-end;gap:10px;margin:0;text-align:center;font-weight:700}
.a-week li i{display:block;width:100%;height:calc((100% - 34px)*var(--h));min-height:0;aspect-ratio:auto;border-radius:99px;background:var(--off);transform-origin:bottom;animation:grow .9s cubic-bezier(.2,.8,.2,1) both}.a-week li:not(.on,.low) i{height:auto;aspect-ratio:1}.a-week .on i{background:var(--on)}.a-week .low i{background:none;box-shadow:inset 0 0 0 3px var(--on)}.a-week li:not(.on,.low) span{opacity:.75}
.a-duel li{flex:1;display:flex;flex-direction:column;justify-content:flex-end;gap:10px;margin:0}.a-duel li b{font-size:1.35rem;letter-spacing:-.04em;font-variant-numeric:tabular-nums}.a-duel li i{display:block;height:calc((100% - 40px)*var(--h));border-radius:22px 22px 0 0;background:var(--off);transform-origin:bottom;animation:grow .9s cubic-bezier(.2,.8,.2,1) both}.a-duel .on i{background:var(--on);animation-delay:.25s}.a-duel .art{margin-bottom:-26px}.lead.a-duel .art{margin-bottom:calc(-1*clamp(26px,3.6cqi,44px))}.lead.a-duel li b{font-size:1.8rem}.lead.a-duel li i{border-radius:30px 30px 0 0}
.a-halves .art{margin:10px 6px}.a-halves .art>i{position:absolute;width:9px;height:9px;margin:-4.5px;border-radius:50%;background:var(--off);animation:fade .8s both}.a-halves .art>.on{background:var(--on)}.lead.a-halves .art>i{width:13px;height:13px;margin:-6.5px}.a-halves hr{position:absolute;left:0;width:48%;margin:-2px 0 0;height:4px;border:0;border-radius:9px;background:color-mix(in srgb,var(--on) 46%,var(--back))}.a-halves hr.on{left:52%;background:var(--on)}
.a-above .art{display:grid;justify-items:center}.a-above .art>div{display:flex;flex-direction:column;gap:9px;width:min(62%,230px);height:100%;min-height:200px}.a-above i{flex:1 1 0;display:grid;place-items:center;border-radius:20px;background:var(--off)}.a-above i.on{flex:0 0 calc(100%*var(--more));min-height:44px;background:var(--on);color:var(--back);animation:drop .8s cubic-bezier(.2,1.3,.4,1) both}.a-above i{font-style:normal}.a-above b{font-size:1.2rem;letter-spacing:-.04em;color:var(--back)}
.a-share .art>div,.a-tally .art>div{align-self:end;display:grid;grid-template-columns:repeat(var(--across),minmax(0,1fr));gap:clamp(3px,.7cqi,7px)}:is(.a-share,.a-tally) i{aspect-ratio:1;border-radius:50%;background:var(--off)}:is(.a-share,.a-tally) .on{background:var(--on)}
.a-names .art{align-content:center;justify-items:start}.a-names .art span{display:flex;align-items:center;gap:13px;padding:10px 24px 10px 10px;border-radius:99px;background:var(--on);color:var(--back);font-size:1.2rem;font-weight:750;letter-spacing:-.03em;margin:4px 0;max-width:100%;white-space:nowrap;box-shadow:0 10px 22px -12px rgba(0,0,0,.6),0 0 0 4px var(--back);animation:fade .6s both;animation-delay:calc(var(--n)*.12s)}.a-names i{display:grid;place-items:center;width:44px;height:44px;border-radius:50%;background:var(--back);color:var(--on);font-style:normal;flex:none}.t-paper.a-names i{color:var(--on)}
.years{width:100%;height:100%;max-height:420px;overflow:visible}.years circle{fill:none;stroke:var(--on);stroke-width:1.1;opacity:.85}.years .heart{fill:var(--on)}
.a-rings .art{place-items:center}
.a-pile .art{place-items:center}.a-pile .art i{grid-area:1/1;width:min(50%,200px);aspect-ratio:.78;border-radius:8px 30px 8px 8px;background:linear-gradient(var(--off),var(--off)) 20px 30%/46% 7px no-repeat,linear-gradient(var(--off),var(--off)) 20px 44%/66% 7px no-repeat,linear-gradient(var(--off),var(--off)) 20px 58%/58% 7px no-repeat,var(--back);box-shadow:inset 0 0 0 3px var(--on);transform:translate(calc(var(--n)*16px - 16px),calc(var(--n)*10px - 10px))}
.a-trace .line,.a-months .columns{height:100%;min-height:150px;--accent:var(--on)}.a-trace .line .end{box-shadow:0 0 0 6px var(--off)}.a-trace .line .stroke{stroke-width:3.5;stroke-dasharray:none;animation:none}.a-trace .line svg{animation:unveil 1.3s cubic-bezier(.3,.6,.2,1) both}@keyframes unveil{from{clip-path:inset(-20px 100% -20px -20px)}to{clip-path:inset(-20px)}}.a-months .columns li>i{background:var(--off)}.a-months .columns li:last-child>i{background:var(--on)}.a-months .columns li>span{color:inherit}
.a-sign .art{overflow:visible}.a-sign .art::before{content:"";position:absolute;right:-120px;bottom:-140px;width:380px;aspect-ratio:1;border-radius:50%;background:repeating-radial-gradient(circle,transparent 0 21px,var(--off) 22px 24px)}.a-sign .art .i{position:absolute;right:0;bottom:-16px;width:min(64%,210px);height:auto;stroke:var(--on);stroke-width:1.1}
/* Today: what cannot wait */
.burning{margin-top:18px;padding:20px 24px 22px;border-radius:26px;background:color-mix(in srgb,#ff6b42 20%,var(--surface));color:var(--ink)}.burning>h2{margin:0 0 18px;font-size:1.06rem;font-weight:750;color:inherit}.burning>div{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,230px),1fr));gap:22px 0}.burning a{container-type:inline-size;display:grid;align-content:start;gap:8px;padding:0 26px;color:inherit;border-left:3px solid color-mix(in srgb,#ff6b42 45%,transparent)}.burning a:first-child{padding-left:0;border:0}.burning a:hover{text-decoration:none}.burning a:hover .figure{text-decoration:underline;text-decoration-thickness:4px}.burning .figure{--most:2.9rem;margin:0;line-height:1}.burning .figure.text{--most:2rem}
/* Today: the day under its own sky */
.scene{position:relative;display:grid;grid-template-columns:auto minmax(0,1fr);gap:20px 40px;align-items:start;margin-top:18px;padding:clamp(24px,3.4cqi,40px);border-radius:40px;overflow:hidden;isolation:isolate;color:#fff;background:linear-gradient(168deg,#0f3b33,#1b6a5b)}
.scene h2{grid-column:1/-1;margin:6px 0 -14px;font-size:1.06rem;font-weight:700;color:#fff}.scene svg{fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
.on-rain,.on-storm{background:linear-gradient(168deg,#0e1b30,#1f4363 62%,#35708b)}.on-clear{background:linear-gradient(168deg,#0b3f8f,#2468b8 64%,#2f78c4)}.on-snow,.on-fog{background:linear-gradient(168deg,#2c4257,#4d6c82)}.on-cloudy{background:linear-gradient(168deg,#1d3a48,#376a78)}
.weather .figure{font-size:clamp(4rem,9cqi,6rem);font-weight:800;line-height:.8;letter-spacing:-.08em;color:#fff}.weather p{display:flex;align-items:center;gap:8px;margin:18px 0 0;font-size:1.35rem;font-weight:700;letter-spacing:-.03em}.weather p svg{width:30px;height:30px}
.ahead{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);gap:8px;justify-self:end;width:min(100%,520px)}.ahead li{display:grid;justify-items:center;align-content:start;gap:7px;margin:0;padding:12px 2px;font-variant-numeric:tabular-nums}.ahead li:first-child{border-radius:22px;background:rgba(255,255,255,.14)}.ahead svg{width:30px;height:30px}.ahead span{font-weight:700}.ahead b{white-space:nowrap;font-size:.95rem}.ahead small{color:#fff;font-weight:600}
.fx{position:absolute;inset:0;z-index:-1;overflow:hidden}.fx i{position:absolute;left:calc(var(--x)*1%);top:-60px;width:2px;height:calc(26px + var(--s)*9px);border-radius:9px;background:linear-gradient(transparent,rgba(255,255,255,.5));animation:rain calc(.9s + var(--s)*.14s) linear infinite;animation-delay:calc(var(--d)*-.09s)}@keyframes rain{to{transform:translate(-60px,820px)}}
.on-snow .fx i{width:calc(5px + var(--s)*1px);height:calc(5px + var(--s)*1px);border-radius:50%;background:rgba(255,255,255,.75);animation:snow calc(9s + var(--s)*2s) linear infinite;animation-delay:calc(var(--d)*-.7s)}@keyframes snow{50%{transform:translate(26px,410px)}to{transform:translate(-14px,820px)}}
.on-clear .fx::before{content:"";position:absolute;right:-110px;bottom:-150px;width:400px;height:400px;border-radius:50%;background:radial-gradient(circle,#ffc54d 0 34%,rgba(255,180,60,.42) 35%,transparent 70%);animation:breathe 7s ease-in-out infinite}
:is(.on-cloudy,.on-fog) .fx::before,:is(.on-cloudy,.on-fog) .fx::after{content:"";position:absolute;left:-20%;top:-90px;width:70%;height:240px;border-radius:50%;background:rgba(255,255,255,.17);filter:blur(34px);animation:drift 26s ease-in-out infinite alternate}:is(.on-cloudy,.on-fog) .fx::after{left:40%;top:60px;animation-duration:36s}@keyframes drift{to{transform:translateX(50%)}}
.day-plan{grid-column:1/-1;display:grid;grid-template-columns:max-content minmax(0,1fr);column-gap:22px;margin:0;padding:0;list-style:none}.day-plan li{display:grid;grid-column:1/-1;grid-template-columns:subgrid;align-items:baseline;margin:0;padding:13px 0;border-top:1px solid rgba(255,255,255,.2)}.day-plan small{color:#fff;font-size:1rem;font-weight:600;font-variant-numeric:tabular-nums;opacity:.85}.day-plan b{font-size:1.08rem;overflow-wrap:anywhere}.day-plan .past{opacity:.6}.day-plan .now{padding:0;border-top:2px solid #ffd166}.day-plan .now small{padding-top:5px;color:#ffdf94;font-size:.85rem;opacity:1}.day-plan .now+li{border-top:0;padding-top:4px}
/* Today: this day in an earlier year */
.flashback{position:relative;display:grid;align-items:end;min-height:360px;margin-top:18px;border-radius:34px;overflow:hidden;isolation:isolate;color:#fff;background:var(--deep);--on:var(--pop)}.flashback .told{position:relative;z-index:2;padding:clamp(24px,3.6cqi,44px);max-width:min(100%,46rem);pointer-events:none}.flashback h2{margin:0;color:#fff;font-size:clamp(2rem,4.6cqi,3.4rem);font-weight:800;line-height:.94;letter-spacing:-.06em}.flashback p{margin:16px 0 0;font-size:1.3rem;font-weight:600;line-height:1.35;color:#fff}
.flashback .prints .shot:first-child{position:absolute;inset:0;border-radius:0;z-index:0}.flashback .prints .shot:first-child::after{content:"";position:absolute;inset:0;background:linear-gradient(to top,rgba(4,16,13,.88),rgba(4,16,13,.3) 52%,transparent 76%)}.flashback .prints .shot:not(:first-child){position:absolute;z-index:3;right:calc(32px + var(--at,0)*162px);top:32px;width:150px;aspect-ratio:.84;border:3px solid #fff;border-radius:16px;overflow:hidden}.flashback .shot:nth-child(3){--at:1;}.flashback .shot:nth-child(4){--at:2;}.flashback .shot:nth-child(5){--at:3;}
.flashback.plain{min-height:340px}.plain .years{position:absolute;right:-60px;top:-30px;width:min(70%,460px);height:460px;max-height:none}
/* Today: what to do, and what to wear */
.calm.calm{display:flex;flex-direction:column}.calm.calm>.rows{flex:1;display:grid;grid-auto-rows:1fr;margin-top:12px}.calm.calm>.rows li{align-items:center}.part{margin-top:38px}.agenda{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:30px 28px}.agenda>*{margin:0}.part h2,.noticed>h2{margin:0 0 14px;font-size:1.5rem;letter-spacing:-.04em}.agenda h2 a{color:inherit}.agenda+*{margin-top:34px}.scene+.noticed,.tickets+.noticed{margin-top:38px}
.tickets{display:block}.tickets>div{display:grid;width:100%;grid-template-columns:repeat(auto-fit,minmax(min(100%,164px),1fr));gap:12px}.tickets>div:has(>:nth-child(5)){display:flex;flex-wrap:wrap}.tickets>div:has(>:nth-child(5))>*{flex:1 1 30%}.ticket{display:flex;flex-direction:column;align-items:flex-start;justify-content:space-between;gap:14px;min-height:0;width:100%;padding:18px 18px 16px;border:0;border-radius:26px;background:var(--surface);color:var(--ink);font:inherit;text-align:left;box-shadow:var(--lift);cursor:pointer;transition:transform .3s cubic-bezier(.2,.8,.2,1),box-shadow .3s}.ticket:hover{transform:translateY(-5px);box-shadow:var(--lift-2);filter:none}
.ticket .left{display:flex;flex-wrap:wrap;align-items:baseline;gap:0 6px;width:100%;padding-bottom:13px;background:linear-gradient(var(--accent),var(--accent)) 0 100%/var(--near) 5px no-repeat,linear-gradient(var(--accent-soft),var(--accent-soft)) 0 100%/100% 5px no-repeat}.ticket strong{font-size:2.4rem;font-weight:800;line-height:.86;letter-spacing:-.07em;color:var(--accent)}.ticket strong.word{font-size:1.72rem;line-height:1.1;letter-spacing:-.05em}.ticket small{font-weight:650;color:var(--muted);font-size:.95rem}.ticket .what{display:grid;gap:2px;width:100%;line-height:1.25}.ticket .what b{font-size:1.08rem;font-weight:700;letter-spacing:-.02em;overflow-wrap:anywhere}.ticket em{font-weight:600;font-variant-numeric:tabular-nums}
.ticket.soon .left{background:linear-gradient(var(--accent),var(--accent)) 0 100%/100% 5px no-repeat}
.headlines ul{display:grid;gap:14px}.headlines li{margin:0;padding-top:14px;border-top:3px solid var(--ink)}.headlines b{display:block;font-size:1.5rem;font-weight:750;line-height:1.12;letter-spacing:-.045em;text-wrap:balance;overflow-wrap:anywhere}.headlines small{display:block;margin-top:8px;font-weight:600}
.wear{grid-column:1/-1;display:flex;flex-wrap:wrap;gap:8px;margin:0;padding:0;list-style:none}.wear li{display:inline-flex;align-items:center;gap:7px;margin:0;padding:7px 13px 7px 10px;border-radius:99px;background:rgba(255,255,255,.14);font-size:.9rem;font-weight:600}.wear svg{width:19px;height:19px;flex:none}
.noticed{margin-bottom:18px}.best{display:grid;gap:12px}.best:has(>.bare)>.poster.poster.poster:not(.a-photo)>.art{display:none}.best:has(>.bare)>.poster.quiet.quiet.quiet{grid-template-columns:minmax(0,1fr)}
@container (min-width:761px){.best{grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);grid-template-rows:auto auto auto minmax(60px,1fr);gap:16px}.best>.poster.poster.poster.poster{grid-row:1/-1;grid-template-columns:minmax(0,1fr);grid-template-rows:subgrid;align-items:start;min-height:256px;padding:22px 24px;gap:8px;border-radius:28px}
.best>.poster.poster:not(.a-photo)>.say{display:contents;container-type:normal}.best>.a-photo.a-photo>.say{grid-row:1/-1;align-self:end}.best>.poster.poster.poster :is(.kicker,.figure,.detail){grid-column:1}.best>.poster.poster .kicker{font-size:.97rem;white-space:normal}.best>.poster.poster.poster .figure{align-self:end;margin:0;line-height:1;font-size:clamp(1.4rem,calc((31cqi - 50px)/var(--w)),3.1rem)}.best>.quiet.poster.poster .figure{font-size:clamp(1.4rem,calc((31cqi - 50px)/var(--w)),2.5rem)}.best>.poster.poster .figure .unit{font-size:max(.85rem,.34em)}.best>.poster.poster.poster .figure.text{font-size:1.8rem}.best>.poster.poster .detail{margin:0;padding:0;font-size:.96rem}
.best>.poster.poster:not(.a-photo)>.art{grid-column:1;grid-row:4;align-self:end;width:100%;height:92px;min-height:0;max-height:none;margin:8px 0 0}.best>.poster.a-map.a-map>.art{width:auto;height:112px;margin:8px -24px -22px}.best>.poster.a-duel.a-duel>.art{margin-bottom:-22px;height:104px}.best>.poster.poster .art :is(ol,div){min-height:0;height:100%}.best>.poster.a-duel li b{font-size:.9rem}.best>.a-halves.a-halves .art>i{width:6px;height:6px;margin:-3px}.best>.poster.a-tally.a-tally .art>div{height:auto;width:min(100%,150px);gap:3px}.best>.a-thumb.a-thumb img{height:100%}.best:has(>.bare){grid-template-rows:repeat(3,auto)}.best:has(>.bare)>.poster.poster.poster.poster{min-height:0}}
/* the Mail page's tiles */
.story{gap:8px}.story .figure{font-size:clamp(1.7rem,3.6cqi,2.5rem);white-space:normal}.story>small{color:var(--muted);font-size:.95rem}.story .kicker{color:var(--accent)}.story.urgent{background:color-mix(in srgb,var(--accent) 12%,var(--surface))}.story.urgent .figure{color:var(--accent)}
.plan-card{background:var(--surface);color:var(--ink)}.plan-card h2{margin:0 0 6px;font-size:1.05rem;color:var(--muted);font-weight:600}.plan-card ul{margin:0;padding:0;list-style:none;display:grid}.plan-card li{position:relative}
.k-money{--accent:#1f5fae}.k-wellbeing{--accent:#b3313f}.k-papers,.k-inbox{--accent:#5546b8}.k-travel{--accent:#3d6a17}.k-photos{--accent:#a12d6d}.k-energy{--accent:#8a5a00}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]) .k-money{--accent:#9cc4f7}:root:not([data-theme="light"]) .k-wellbeing{--accent:#ffa3a5}:root:not([data-theme="light"]) :is(.k-papers,.k-inbox){--accent:#beb5ff}:root:not([data-theme="light"]) .k-travel{--accent:#b5da8b}:root:not([data-theme="light"]) .k-photos{--accent:#f3a3cb}:root:not([data-theme="light"]) .k-energy{--accent:#f2c36b}}
:root[data-theme="dark"] .k-money{--accent:#9cc4f7}:root[data-theme="dark"] .k-wellbeing{--accent:#ffa3a5}:root[data-theme="dark"] :is(.k-papers,.k-inbox){--accent:#beb5ff}:root[data-theme="dark"] .k-travel{--accent:#b5da8b}:root[data-theme="dark"] .k-photos{--accent:#f3a3cb}
/* Photos: a gallery */
.shot{display:block;position:relative;overflow:hidden;border-radius:14px;background:var(--surface-2)}.shot img{width:100%;height:100%;aspect-ratio:auto;object-fit:cover;transition:transform .7s cubic-bezier(.2,.8,.2,1)}.shot:hover img{transform:scale(1.05)}
.collage{display:grid;grid-template-columns:2fr 1fr 1fr;grid-template-rows:repeat(2,calc(var(--stage)/2 - 5px));gap:10px;border-radius:34px;overflow:hidden}.collage .shot{border-radius:0}.collage .big{grid-row:span 2}
.things{display:flex;gap:8px;margin:4px 0 6px;overflow-x:auto;padding:4px;scrollbar-width:none}.thing{flex:0 0 auto;min-height:36px;padding:6px 14px;border:0;border-radius:99px;background:var(--accent-soft);color:var(--ink);font:inherit;font-size:.88rem;cursor:pointer}.thing em{font-style:normal;color:var(--muted)}
.tidy{margin:22px 0 0}.tidy a{display:inline-block;padding:11px 18px;border-radius:999px;border:1px solid currentColor;text-decoration:none;font-weight:600}
.places{display:flex;gap:14px;margin:26px 0 6px;overflow-x:auto;padding:6px 4px 10px;scrollbar-width:none}
.place{flex:0 0 auto!important;display:flex;align-items:center;gap:10px;min-height:52px;padding:6px 20px 6px 6px;border-radius:99px;background:var(--surface);color:var(--ink);box-shadow:var(--lift);font-size:.95rem}.place:first-child{padding-left:20px}.place img{width:40px;height:40px;border-radius:50%}.place.on{background:var(--accent);color:var(--accent-ink)}
.month h2{margin:28px 0 12px;font-size:1.25rem}.wall{display:flex;flex-wrap:wrap;gap:8px}.wall::after{content:"";flex:1000 1 0}
.cell{flex:var(--r) 1 calc(var(--r)*200px);max-width:calc(var(--r)*330px)}.cell[hidden]{display:none}.cell .shot{height:100%;aspect-ratio:var(--r)}
.shot.clip{background:#1c2a27;color:#fff}.clip i{position:absolute;left:50%;top:50%;width:54px;height:54px;margin:-27px 0 0 -27px;border-radius:50%;background:rgba(255,255,255,.18);transition:background .2s}.clip i::after{content:"";position:absolute;left:21px;top:17px;border-style:solid;border-width:10px 0 10px 16px;border-color:transparent transparent transparent #fff}.clip:hover i{background:rgba(255,255,255,.32)}.clip span{position:absolute;left:12px;bottom:8px;font-size:.8rem;font-weight:600}
.videos .more>summary{min-height:44px;display:flex;align-items:center;cursor:pointer;font-weight:600}
.viewer-box video{max-width:100vw;max-height:calc(100dvh - 150px);width:auto;height:auto}
.viewer-box{width:100vw;height:100dvh;max-width:none;max-height:none;margin:0;padding:0;border:0;background:rgba(8,12,11,.96);display:grid;place-items:center;animation:fade .25s both}.viewer-box img{max-width:100vw;max-height:100dvh;width:auto;height:auto;aspect-ratio:auto;object-fit:contain;opacity:0;transform:scale(.97);transition:opacity .3s,transform .3s}.viewer-box img.in{opacity:1;transform:none}
.viewer-box p{position:absolute;left:0;right:0;bottom:22px;margin:0 auto;text-align:center;color:#fff;font-weight:600;text-shadow:0 1px 8px #000}.viewer-box button{position:absolute;display:grid;place-items:center;width:52px;height:52px;padding:0;border-radius:50%;background:rgba(255,255,255,.16);color:#fff;font-size:1.8rem;line-height:1}.viewer-box .prev{left:18px;top:calc(50% - 26px)}.viewer-box .next{right:18px;top:calc(50% - 26px)}.viewer-box .shut{right:18px;top:18px}
@keyframes fade{from{opacity:0}}
.group h2,.docgroup h2{margin:28px 0 10px;font-size:1.25rem}.group h2 em,.docgroup h2 em,.group h3 em{margin-left:8px;font-style:normal;font-weight:500;color:var(--muted);font-size:.9rem}.group h3{margin:12px 0 8px;font-size:1rem}
.strip{display:flex;gap:8px;overflow-x:auto;padding-bottom:4px;scrollbar-width:none}.strip .shot{flex:0 0 calc(var(--r)*132px);max-width:260px;height:132px}.group .more>summary,.docgroup .more>summary{min-height:44px;display:flex;align-items:center;cursor:pointer;font-weight:600}.group .more .strip{flex-wrap:wrap}
/* Documents by meaning */
.docgroups{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,280px),1fr));gap:18px;margin-top:20px;align-items:start}.docgroup{padding:4px 20px 12px;border-radius:24px;background:var(--surface);box-shadow:var(--lift);min-width:0}.docgroup h2{margin:16px 0 4px}.docgroup ul{display:block;margin:0;padding:0;list-style:none}.docgroup li{display:block;margin:0;border-top:1px solid var(--line)}.docgroup li:first-child{border-top:0}.docgroup li a{display:grid;gap:2px;min-height:44px;align-content:center;padding:8px 0;border:0;border-radius:0;background:none;box-shadow:none;color:var(--ink)}.docgroup strong{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.docgroup small{color:var(--muted)}
/* Documents: sheets on a shelf */
.shelf-head{display:grid;grid-template-columns:minmax(0,1fr);align-content:space-between;gap:24px;min-height:240px;padding:clamp(24px,3.6cqi,40px);border-radius:34px;color:#fff;background:linear-gradient(140deg,#2c2369,#5546b8)}.shelf-head .figure{font-size:clamp(3.4rem,8cqi,5.4rem);color:#fff}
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
.passes{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr));gap:18px;margin-top:18px}
.pass{display:grid;grid-template:"art stub" 170px "facts stub" auto/minmax(0,1fr) 112px;border-radius:28px;background:var(--surface);box-shadow:var(--lift);overflow:hidden;scroll-margin:24px;animation:rise .5s cubic-bezier(.2,.8,.2,1) both;animation-delay:calc(var(--n)*60ms);transition:box-shadow .3s,transform .3s}.pass:hover{transform:translateY(-4px);box-shadow:var(--lift-2)}.pass:target{box-shadow:0 0 0 3px var(--accent),var(--lift-2)}
.pass .art{grid-area:art;position:relative;display:flex;align-items:flex-end;padding:18px 22px;overflow:hidden}.pass .art::after{content:"";position:absolute;inset:0;background:linear-gradient(to top,rgba(6,20,17,.72),transparent 70%)}.pass .art img,.sky{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;aspect-ratio:auto}.pass .art h2{position:relative;z-index:1;margin:0;color:#fff;font-size:2rem;letter-spacing:-.045em}
.s0{background:radial-gradient(circle at 74% 34%,#fff3d6 0 7%,transparent 8%),linear-gradient(#e58b6b,#6f4a83)}.s1{background:radial-gradient(circle at 26% 30%,#fff 0 5%,transparent 6%),linear-gradient(#1b3a6b,#2f8a84)}.s2{background:radial-gradient(circle at 70% 30%,#ffe9e2 0 8%,transparent 9%),linear-gradient(#d98aa0,#7d5a94)}.s3{background:radial-gradient(circle at 40% 32%,#fff6d0 0 7%,transparent 8%),linear-gradient(#4aa0b5,#2d6a55)}
.stub{grid-area:stub;display:grid;place-content:center;text-align:center;border-left:3px dashed var(--bg);background:var(--accent-soft)}.stub b{font-size:2.5rem;line-height:1;letter-spacing:-.05em;color:var(--accent)}.stub small{font-weight:600}
.facts{grid-area:facts;display:flex;flex-wrap:wrap;gap:2px 14px;padding:16px 22px 18px;color:var(--muted)}.facts strong{color:var(--ink)}
/* nothing yet */
.empty-frame{position:relative;display:grid;place-items:center;min-height:min(60vh,520px);border-radius:34px;background:linear-gradient(150deg,var(--accent-soft),transparent 75%);overflow:hidden}.empty-frame>p{position:relative;margin:12px 24px 0;text-align:center;font-weight:650}.empty-frame{align-content:center}.empty-frame>.i{width:64px;height:64px;color:var(--accent);stroke-width:1.2;animation:breathe 4s ease-in-out infinite}
.ghosts{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;gap:22px}.ghosts i{width:26%;aspect-ratio:.86;border-radius:26px;background:var(--surface);opacity:.5}.ghosts i:first-child{transform:rotate(-5deg)}.ghosts i:last-child{transform:rotate(5deg)}@keyframes breathe{50%{transform:scale(1.08)}}
/* arrive once */
.page:not(.settled) :is(.hero,.poster.lead,.burning,.scene,.flashback,.collage,.shelf-head,.atlas-map){animation:rise .55s cubic-bezier(.2,.8,.2,1) both}.page:not(.settled) .bento>*{animation:rise .55s cubic-bezier(.2,.8,.2,1) both}.bento>:nth-child(1){animation-delay:.06s}.bento>:nth-child(2){animation-delay:.12s}.bento>:nth-child(3){animation-delay:.18s}.bento>:nth-child(n+4){animation-delay:.24s}
.page.settled :not(.fx,.fx *,.now){animation:none!important}
@keyframes rise{from{opacity:0;transform:translateY(16px)}}
@container (max-width:900px){.chip{padding:7px 11px;gap:6px;font-size:.78rem}.donut-wrap{grid-template-columns:minmax(110px,140px) minmax(0,1fr);gap:20px}.ring .hole b{font-size:1.05rem}.bar-row{font-size:.88rem;gap:4px 8px}.bento>.w4 .columns li>span{font-size:.56rem;letter-spacing:-.04em}}
@container (max-width:760px){
.poster.lead.lead:not(.a-photo){grid-template-columns:minmax(0,1fr);grid-template-rows:auto minmax(0,1fr)}.poster.lead.lead{min-height:0;padding:24px 22px;border-radius:30px;gap:20px}.poster.a-photo.a-photo{min-height:340px}.lead .figure{--most:5.4rem}.lead .figure.text{--most:3.4rem}.lead .detail{margin-top:2px;padding-top:0;font-size:1.05rem}.lead>.art{min-height:150px}.lead.a-prints>.art{margin-top:34px}.lead.a-map.a-map .art{height:190px;margin:0 -22px -24px}.lead.a-duel.a-duel .art{margin-bottom:-24px;height:190px}.a-names .art span{font-size:1.06rem}.poster.quiet.quiet{padding:18px 20px;border-radius:24px;gap:14px}.quiet .figure{--most:2.3rem}.quiet .figure.text{--most:1.6rem}
.burning{padding:22px 22px 24px;border-radius:30px}.burning a{padding:0;border:0}.burning a+a{padding-top:20px;border-top:3px solid color-mix(in srgb,#ff6b42 45%,transparent)}
.on-clear .fx::before{right:-60px;top:-70px;bottom:auto;width:190px;height:190px}.scene{grid-template-columns:minmax(0,1fr);border-radius:34px;padding:26px 20px;gap:22px}.weather{display:flex;align-items:flex-end;gap:16px}.weather .figure{font-size:4.6rem}.weather p{margin:0 0 4px}.ahead{width:100%;gap:2px}.ahead b{font-size:.82rem}.scene h2{margin-bottom:-4px}.day-plan{column-gap:14px}
.flashback{min-height:340px;border-radius:34px}.flashback p{font-size:1.1rem}.flashback .prints .shot:not(:first-child){width:104px;top:20px;right:calc(20px + var(--at,0)*114px)}
.part{margin-top:30px}.ticket .left small{font-size:.74rem;letter-spacing:-.02em}.tickets>div:has(>:nth-child(5)){display:grid}.tickets>div{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.tickets .ticket:last-child:nth-child(odd){grid-column:1/-1;min-height:0}.wear{gap:6px}.wear li{padding:6px 11px 6px 9px;font-size:.84rem}
.bento{gap:12px}.bento>*{grid-column:1/-1!important}.bento>.story.w4{grid-column:span 6!important}.hero{grid-template-columns:minmax(0,1fr);gap:26px;border-radius:28px}.hero .columns,.hero .line{height:126px}.hero .columns{gap:4px}.hero .columns li>span{font-size:.62rem;overflow:visible;margin:0 -4px}
.donut-wrap{grid-template-columns:1fr;justify-items:center}.donut-wrap .bars{width:100%}.ring{width:min(210px,70%)}
.page{--stage:340px}.collage{grid-template-columns:repeat(4,minmax(0,1fr));grid-template-rows:240px 90px;border-radius:26px}.collage .big{grid-row:auto;grid-column:1/-1}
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
