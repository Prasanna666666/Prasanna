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


HOME_CSS = """
.home-hero{padding:clamp(1.5rem,5vw,3.5rem) 0 1.5rem}
.home-hero .eyebrow{font:600 .75rem/1 var(--sans);letter-spacing:.16em;text-transform:uppercase;color:var(--accent);margin:0 0 1rem}
.home-hero h1{font-size:clamp(2.4rem,6vw,4.2rem);line-height:1.02;letter-spacing:-.03em;margin:0 0 1.6rem;max-width:14ch}
.home-search{display:flex;align-items:center;gap:.5rem;max-width:44rem;padding:.4rem .4rem .4rem 1.1rem;border-radius:999px;background:var(--surface);border:1px solid var(--line);box-shadow:var(--shadow)}
.home-search input{flex:1;min-width:0;border:0;background:transparent;font:1.05rem/1.4 var(--sans);color:var(--ink);padding:.55rem 0;outline:none}
.home-search button{border:0;border-radius:999px;background:var(--ink);color:var(--surface);font:600 .95rem/1 var(--sans);padding:.8rem 1.25rem;cursor:pointer}
.home-facts{display:flex;flex-wrap:wrap;gap:.4rem 1.4rem;margin:1.2rem 0 0;color:var(--muted);font-size:.95rem;padding:0;list-style:none}
.home-facts b{color:var(--ink);font-weight:650}
.home-index{list-style:none;margin:0;padding:0;border-top:1px solid var(--line)}
.home-index li{border-bottom:1px solid var(--line)}
.home-index a{display:grid;grid-template-columns:3.2rem 1fr auto;align-items:center;gap:.6rem 1rem;padding:1.15rem .25rem;color:var(--ink);text-decoration:none;transition:background .2s ease,padding .2s ease}
.home-index a:hover,.home-index a:focus-visible{background:var(--accent-soft);padding-left:.8rem}
.home-index .no{font:500 .85rem/1 var(--sans);color:var(--accent);letter-spacing:.06em}
.home-index strong{font:600 1.35rem/1.2 var(--serif);letter-spacing:-.01em}
.home-index small{display:block;color:var(--muted);font:.92rem/1.4 var(--sans);margin-top:.2rem}
.home-index .go{font-size:1.2rem;color:var(--accent)}
.home-recent{list-style:none;margin:0;padding:0}
.home-recent li{display:flex;align-items:center;gap:.7rem;padding:.7rem 0;border-bottom:1px dashed var(--line);font-size:.98rem}
.home-recent li::before{content:"";width:.5rem;height:.5rem;border-radius:50%;background:var(--accent);flex:none}
.home-head{display:flex;justify-content:space-between;align-items:baseline;gap:1rem;margin:2.6rem 0 .6rem}
.home-head h2{margin:0}
.home-head a{color:var(--accent);font-weight:600;text-decoration:none;font-size:.95rem}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]) .home-index a:hover,:root:not([data-theme="light"]) .home-index a:focus-visible{background:#1d2440}}
@media (max-width:640px){.home-index a{grid-template-columns:2.4rem 1fr}.home-index .go{display:none}}
"""


def _section(number: int, path: str, label: str) -> str:
    label = "Documents" if path == "/" else label
    return (
        f"<li><a href='{path}'><span class='no'>{number:02d}</span>"
        f"<span><strong>{_e(label)}</strong><small>{_e(DESCRIPTIONS.get(path, ''))}</small></span>"
        "<span class='go' aria-hidden='true'>&rarr;</span></a></li>"
    )


def home_page(site: Any, notice: str = "") -> bytes:
    docs, files = site.docs, site.files()
    sections = [(path, label) for _key, label, path, _icon in SECTIONS if _key != "home"]
    index = "".join(_section(number, path, label) for number, (path, label) in enumerate(sections, start=1))
    recent_items = recent(docs, files)
    added = "".join(f"<li>{_e(name)}</li>" for name in recent_items)
    alert = f"<p class='card' role='status'>{_e(notice)}</p>" if notice else ""
    page = (
        "<section class='home-hero'><p class='eyebrow'>Atlas</p>"
        "<h1>What are you looking for?</h1>"
        "<form class='home-search' method='get' action='/' role='search'>"
        "<input type='search' name='q' aria-label='Search your documents' placeholder='Search your documents'>"
        "<button type='submit'>Search</button></form>"
        f"<ul class='home-facts'><li><b>{len(files)}</b> documents in your folder</li>"
        f"<li><b>{len(recent_items)}</b> recently added</li>"
        "<li>Local only, no outside model</li></ul></section>"
        f"{alert}"
        "<div class='home-head'><h2>Sections</h2></div>"
        f"<ol class='home-index'>{index}</ol>"
        "<div class='home-head'><h2>Recently added</h2>"
        + ("<a href='/'>All documents &rarr;</a>" if added else "")
        + "</div>"
        + (
            f"<ul class='home-recent'>{added}</ul>"
            if added
            else empty_state("Nothing added yet", "Add a document from Documents and it will show here.", "/", "Go to Documents")
        )
    )
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas home</title><style>" + _CSS + HOME_CSS + "</style></head>"
        "<body>" + open_shell("home") + page + close_shell() + "</body></html>"
    )
    return html.encode()
