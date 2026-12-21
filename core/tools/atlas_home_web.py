"""The Home portal of the local website (PRD-4-00, owner decision 21 Dec 2026): links to the six screens and the recently added documents.

Spaces and Tasks have no website screen any more; the Core keeps its own Space and task records. Everything shown is escaped.
"""

from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Any

from atlas_shell import SECTIONS, close_shell, empty_state, open_shell
from atlas_style import CSS as _CSS  # one stylesheet for every page

RECENT = 8


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def recent(docs: Path, files: list[str]) -> list[str]:
    def mtime(name: str) -> float:
        try:
            return (docs / name).stat().st_mtime
        except OSError:
            return 0.0

    return sorted(files, key=lambda n: (-mtime(n), n))[:RECENT]


DESCRIPTIONS = {
    "/": "Search the passages in your own files",
    "/photos": "Browse, group and find pictures",
    "/health": "Your owner summary, from the Core",
    "/finance": "Your summary, from the Core",
    "/travel": "Compare trips and costs",
    "/mail": "Read, search and draft mail",
}


def _tile(path: str, label: str, icon: str) -> str:
    label = "Documents" if path == "/" else label
    return (
        f"<a class='tile' href='{path}'><span class='ic'>"
        f"<svg viewBox='0 0 24 24' aria-hidden='true' focusable='false'><path d='{icon}'/></svg></span>"
        f"<strong>{_e(label)}</strong><small>{_e(DESCRIPTIONS.get(path, ''))}</small></a>"
    )


def home_page(site: Any, notice: str = "") -> bytes:
    docs, files = site.docs, site.files()
    tiles = "".join(_tile(path, label, icon) for _key, label, path, icon in SECTIONS if _key != "home")
    recent_items = recent(docs, files)
    added = "".join(f"<li class='card'>{_e(name)}</li>" for name in recent_items)
    alert = f"<p class='card' role='status'>{_e(notice)}</p>" if notice else ""
    count = len(files)
    page = (
        f"<h1>Welcome back</h1><p class='lead'>Everything you keep on this computer, in one place.</p>{alert}"
        f"<div class='stats'><div class='stat'><b>{count}</b><span>documents in your folder</span></div>"
        f"<div class='stat'><b>{len(recent_items)}</b><span>recently added</span></div>"
        "<div class='stat'><b>On</b><span>local only, no outside model</span></div></div>"
        f"<h2>Sections</h2><div class='tiles'>{tiles}</div>"
        f"<h2>Recently added</h2>"
        + (
            f"<ul class='list'>{added}</ul>"
            if added
            else empty_state("Nothing added yet", "Add a document from Documents and it will show here.", "/", "Go to Documents")
        )
    )
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas home</title><style>" + _CSS + "</style></head>"
        "<body>" + open_shell("home") + page + close_shell() + "</body></html>"
    )
    return html.encode()
