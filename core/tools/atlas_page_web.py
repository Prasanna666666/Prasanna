"""PAGE-01 on the website: one page per screen, read from the Core's GET /v1/pages/{page}.

The Core computes every number and the visuals; this module only draws them. A page with no granted source (status `no_source`), or with the
Core not connected, shows one button for the next step and nothing else. Visuals with no items are never sent by the Core, so none is drawn here.
Bar lengths are proportions of the largest item, read from the Core's own value text; no figure is computed here.
"""

from __future__ import annotations

import html
import re
from typing import Any

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

PAGE_NAMES = ("today", "money", "health", "photos", "energy", "travel", "documents")
TITLES = {
    "today": "Today",
    "money": "Money",
    "health": "Health",
    "photos": "Photos",
    "energy": "Home & Energy",
    "travel": "Travel",
    "documents": "Documents",
}
NEXT_STEP = ("/consent", "Allow sources")  # the one button shown when there is nothing to draw
TITLE_CATEGORY_PREFIX, TREND_PREFIX = "Spending by category", "30-day trend"  # the Core's visual titles (pages.py) that these screens draw
_NUMBER = re.compile(r"-?[0-9][0-9,]*(?:\.[0-9]+)?")


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


def _amount(text: str) -> float:
    """The first number in a Core value text, for a bar length only."""
    found = _NUMBER.search(text or "")
    return float(found.group(0).replace(",", "")) if found else 0.0


def _bars(items: list[dict[str, str]]) -> str:
    """Horizontal bars, each as long as its share of the largest item. Labels and values are the Core's own words."""
    top = max((_amount(item.get("value", "")) for item in items), default=0.0) or 1.0
    rows = "".join(
        f"<div class='bar-row'><span>{_e(item.get('label', ''))}</span>"
        f"<span class='bar'><i style='width:{max(2.0, _amount(item.get('value', '')) / top * 100):.0f}%'></i></span>"
        f"<b>{_e(item.get('value', ''))}</b></div>"
        for item in items
    )
    return f"<div class='bars'>{rows}</div>"


def _tiles(items: list[dict[str, str]]) -> str:
    cells = "".join(f"<div class='tile'><b>{_e(i.get('value', ''))}</b><span>{_e(i.get('label', ''))}</span></div>" for i in items)
    return f"<div class='tiles'>{cells}</div>"


_MAP_W, _MAP_H = 1000, 500  # an equirectangular world frame: longitude runs left to right, latitude top to bottom


def _coordinate(value: object, limit: float) -> float | None:
    """A latitude or longitude from the Core, or None when it is missing, not a number, or out of range."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if abs(number) <= limit else None  # NaN fails the comparison too


def _map(items: list[dict[str, Any]], visual_index: int) -> str:
    """One quiet SVG map with a numbered pin per item that has coordinates. Tapping a pin (or its legend line) shows its title and
    detail beneath the map: a fragment link to an element that CSS shows only as the target, so no script is needed.
    Items without usable coordinates are skipped. No tiles, no outside files and no outside links are drawn."""
    pins = []
    for item in items:
        lat = _coordinate(item.get("latitude"), 90.0)
        lon = _coordinate(item.get("longitude"), 180.0)
        if lat is not None and lon is not None:
            pins.append((item, (lon + 180.0) / 360.0 * _MAP_W, (90.0 - lat) / 180.0 * _MAP_H))
    grid = "".join(f"<line class='map-grid' x1='{x}' y1='0' x2='{x}' y2='{_MAP_H}'/>" for x in range(_MAP_W // 6, _MAP_W, _MAP_W // 6))
    grid += "".join(f"<line class='map-grid' x1='0' y1='{y}' x2='{_MAP_W}' y2='{y}'/>" for y in range(_MAP_H // 6, _MAP_H, _MAP_H // 6))
    marks = "".join(
        f"<a href='#map{visual_index}-{n}'><circle class='pin' cx='{x:.1f}' cy='{y:.1f}' r='7'/>"
        f"<text x='{x:.1f}' y='{y - 11:.1f}' text-anchor='middle'>{n + 1}</text></a>"
        for n, (_, x, y) in enumerate(pins)
    )
    svg = (
        f"<svg class='map' viewBox='0 0 {_MAP_W} {_MAP_H}' role='img' aria-label='{len(pins)} places on the map'>"
        f"<rect class='map-sea' width='{_MAP_W}' height='{_MAP_H}'/>{grid}{marks}</svg>"
    )
    legend = "".join(f"<li><a href='#map{visual_index}-{n}'>{_e(item.get('title', ''))}</a></li>" for n, (item, _, _) in enumerate(pins))
    details = "".join(
        f"<div class='pin-detail' id='map{visual_index}-{n}'><b>{_e(item.get('title', ''))}</b>"
        f"<span>{_e(item.get('detail', ''))}</span></div>"
        for n, (item, _, _) in enumerate(pins)
    )
    key = f"<ol class='map-legend'>{legend}</ol>" if pins else ""
    return f"<div class='map-wrap'>{svg}{key}{details}</div>"


_PALETTE = ("var(--accent)", "#c8792b", "#4f6fa8", "#8a5fb0", "#3f8f5b", "#b5485a")  # donut segments, in the Core's order


def _donut(items: list[dict[str, str]]) -> str:
    """A ring split by each item's share of the total. Shares are drawn from the Core's own value text; no figure is computed here."""
    amounts = [max(0.0, _amount(item.get("value", ""))) for item in items]
    total = sum(amounts)
    if total <= 0:
        return ""
    radius = 46.0
    circumference = 2 * 3.141592653589793 * radius
    offset, segments, legend = 0.0, [], []
    for n, (item, amount) in enumerate(zip(items, amounts, strict=True)):
        colour = _PALETTE[n % len(_PALETTE)]
        length = amount / total * circumference
        if length > 0:
            segments.append(
                f"<circle cx='60' cy='60' r='{radius:g}' fill='none' stroke='{colour}' stroke-width='18' "
                f"stroke-dasharray='{length:.2f} {circumference - length:.2f}' stroke-dashoffset='{-offset:.2f}' transform='rotate(-90 60 60)'/>"
            )
        offset += length
        legend.append(
            f"<li><i style='background:{colour}'></i><span>{_e(item.get('label', ''))}</span><b>{_e(item.get('value', ''))}</b></li>"
        )
    ring = "".join(segments)
    return (
        f"<div class='donut-wrap'><svg class='donut' viewBox='0 0 120 120' role='img' aria-label='Share by category'>{ring}</svg>"
        f"<ul class='donut-legend'>{''.join(legend)}</ul></div>"
    )


def _visual(visual: dict[str, Any], visual_index: int = 0) -> str:
    kind = visual.get("kind", "")
    title = _e(visual.get("title", ""))
    items = [dict(i) for i in visual.get("items", []) if isinstance(i, dict)]
    value = _e(visual.get("value", ""))
    if kind == "map":
        body = _map(items, visual_index)
    elif kind == "ring":
        body = f"<div class='figure'>{value}</div>{_donut(items)}"
    elif kind in {"split", "track"}:
        body = f"<div class='figure'>{value}</div>{_bars(items)}"
    elif kind == "timeline":
        body = _bars(items)
    else:  # grid, list, carousel: one tile per item
        body = _tiles(items)
    return f"<section class='visual' data-kind='{_e(kind)}'><h2>{title}</h2>{body}</section>"


def core_visuals(fetch: Any, name: str, title_prefix: str) -> str:
    """Only the Core's visuals for one page whose title starts with `title_prefix`, drawn as on the page; "" when the Core does not return
    one (no empty visual, no next-step button). Used to put one Core visual on a screen that has its own layout."""
    value = fetch(f"/v1/pages/{name}") if fetch is not None else None
    if not isinstance(value, dict) or value.get("status") != "ok":
        return ""
    return "".join(
        _visual(v, k)
        for k, v in enumerate(value.get("visuals", []))
        if isinstance(v, dict) and str(v.get("title", "")).startswith(title_prefix)
    )


def _connect(name: str) -> str:
    """The one line shown when there is nothing to draw: "Connect <page>" and the Allow button. No paragraph."""
    return f"<p class='connect'>Connect {_e(TITLES[name])} <a class='btn' href='{NEXT_STEP[0]}'>Allow</a></p>"


def block(link: Any, name: str) -> str:
    """The page body for one Core page. Only the visuals the Core returned are drawn; with none, the one "Connect" line."""
    value = link.fetch(f"/v1/pages/{name}") if link is not None else None
    if not isinstance(value, dict) or value.get("status") != "ok":
        return _connect(name)
    visuals = [v for v in value.get("visuals", []) if isinstance(v, dict)]
    if not visuals:
        return _connect(name)
    return "".join(_visual(v, k) for k, v in enumerate(visuals))


def _scan_button(running: bool) -> str:
    """The Photos page's one action: scan the photo folder, or stop a scan that is running. No text is shown beside it."""
    if running:
        return "<form method='post' action='/photos/stop'><button class='btn ghost' type='submit'>Stop scan</button></form>"
    return "<form method='post' action='/photos/scan'><button class='btn' type='submit'>Scan photos</button></form>"


def page(link: Any, name: str, running: bool = False) -> bytes:
    """The whole screen for one Core page, in the shared frame. Photos carries its one Scan button under the heading."""
    head = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas {_e(TITLES[name])}</title><style>{_CSS}{PAGE_CSS}</style></head><body>"
    )
    action = _scan_button(running) if name == "photos" else ""
    body = f"<div class='content-head'><h1>{_e(TITLES[name])}</h1>{action}</div>{block(link, name)}"
    active = {"documents": "search"}.get(name, name)  # the rail key for Documents is "search"
    return (head + open_shell(active) + body + close_shell() + "</body></html>").encode()


PAGE_CSS = (
    ".visual{margin:0 0 28px}.visual h2{font-size:14px;font-weight:600;color:var(--muted);margin:0 0 8px}"
    ".figure{font-size:56px;font-weight:700;color:var(--accent);line-height:1.1;margin:8px 0}"
    ".bars{display:grid;gap:8px}.bar-row{display:grid;grid-template-columns:minmax(80px,1fr) 3fr auto;gap:12px;align-items:center}"
    ".bar{display:block;height:10px;background:var(--surface-2);border-radius:5px;overflow:hidden}.bar i{display:block;height:100%;background:var(--accent)}"
    ".tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:12px}.tile{display:grid;gap:4px}"
    ".tile b{font-size:22px;color:var(--accent)}.tile span{color:var(--muted);font-size:13px}"
    ".map{display:block;width:100%;height:auto;border-radius:8px}.map-sea{fill:var(--surface-2)}"
    ".map-grid{stroke:var(--muted);stroke-opacity:.18;stroke-width:1}.pin{fill:var(--accent);stroke:var(--paper,#fff);stroke-width:2}"
    ".map text{fill:var(--accent);font-size:13px;font-weight:600}.map-legend{margin:12px 0 0;padding:0;list-style:none;display:flex;flex-wrap:wrap;gap:6px 16px}"
    ".map-legend a{color:var(--accent);text-decoration:none;font-size:14px}.pin-detail{display:none;margin-top:14px;gap:4px}"
    ".pin-detail:target{display:grid}.pin-detail span{color:var(--muted);font-size:14px}"
    ".donut-wrap{display:grid;grid-template-columns:minmax(120px,180px) 1fr;gap:20px;align-items:center;margin-top:8px}"
    ".donut{width:100%;height:auto}.donut-legend{list-style:none;margin:0;padding:0;display:grid;gap:6px}"
    ".donut-legend li{display:grid;grid-template-columns:12px 1fr auto;gap:8px;align-items:center;font-size:14px}"
    ".donut-legend i{display:block;width:12px;height:12px;border-radius:3px}.donut-legend b{color:var(--accent)}"
)
