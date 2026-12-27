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


def _visual(visual: dict[str, Any]) -> str:
    kind = visual.get("kind", "")
    title = _e(visual.get("title", ""))
    items = [dict(i) for i in visual.get("items", []) if isinstance(i, dict)]
    value = _e(visual.get("value", ""))
    if kind == "ring":
        body = f"<div class='figure'>{value}</div>"
    elif kind == "split" or kind == "track":
        body = f"<div class='figure'>{value}</div>{_bars(items)}"
    elif kind == "timeline":
        body = _bars(items)
    else:  # grid, list, carousel: one tile per item
        body = _tiles(items)
    return f"<section class='visual' data-kind='{_e(kind)}'><h2>{title}</h2>{body}</section>"


def block(link: Any, name: str) -> str:
    """The page body for one Core page. Only the status, the figure and the visuals the Core returned are drawn."""
    value = link.fetch(f"/v1/pages/{name}") if link is not None else None
    if not isinstance(value, dict) or value.get("status") != "ok":
        href, label = NEXT_STEP
        return f"<p><a class='btn' href='{href}'>{label}</a></p>"
    visuals = [v for v in value.get("visuals", []) if isinstance(v, dict)]
    if not visuals:
        href, label = NEXT_STEP
        return f"<p><a class='btn' href='{href}'>{label}</a></p>"
    return "".join(_visual(v) for v in visuals)


def page(link: Any, name: str) -> bytes:
    """The whole screen for one Core page, in the shared frame."""
    head = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas {_e(TITLES[name])}</title><style>{_CSS}{PAGE_CSS}</style></head><body>"
    )
    body = f"<div class='content-head'><h1>{_e(TITLES[name])}</h1></div>{block(link, name)}"
    active = {"documents": "search"}.get(name, name)  # the rail key for Documents is "search"
    return (head + open_shell(active) + body + close_shell() + "</body></html>").encode()


PAGE_CSS = (
    ".visual{margin:0 0 28px}.visual h2{font-size:14px;font-weight:600;color:var(--muted);margin:0 0 8px}"
    ".figure{font-size:56px;font-weight:700;color:var(--accent);line-height:1.1;margin:8px 0}"
    ".bars{display:grid;gap:8px}.bar-row{display:grid;grid-template-columns:minmax(80px,1fr) 3fr auto;gap:12px;align-items:center}"
    ".bar{display:block;height:10px;background:var(--surface-2);border-radius:5px;overflow:hidden}.bar i{display:block;height:100%;background:var(--accent)}"
    ".tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:12px}.tile{display:grid;gap:4px}"
    ".tile b{font-size:22px;color:var(--accent)}.tile span{color:var(--muted);font-size:13px}"
)
