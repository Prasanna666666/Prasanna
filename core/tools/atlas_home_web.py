"""The Home portal of the local website (PRD-4-00, owner decision 21 Dec 2026): links to the six screens and the recently added documents.

Spaces and Tasks have no website screen any more; the Core keeps its own Space and task records. Everything shown is escaped.
"""

from __future__ import annotations

from html import escape
from pathlib import Path
from typing import Any

from atlas_style import CSS as _CSS  # one stylesheet for every page

RECENT = 8
SCREENS = (
    ("/", "Documents"),
    ("/photos", "Photos"),
    ("/health", "Health"),
    ("/finance", "Finance"),
    ("/travel", "Travel"),
    ("/mail", "Mail"),
)


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def recent(docs: Path, files: list[str]) -> list[str]:
    def mtime(name: str) -> float:
        try:
            return (docs / name).stat().st_mtime
        except OSError:
            return 0.0

    return sorted(files, key=lambda n: (-mtime(n), n))[:RECENT]


def home_page(site: Any, notice: str = "") -> bytes:
    docs, files = site.docs, site.files()
    links = "".join(f"<li><a href='{href}'>{_e(title)}</a></li>" for href, title in SCREENS)
    added = "".join(f"<li>{_e(name)}</li>" for name in recent(docs, files)) or "<li>Nothing added yet.</li>"
    alert = f"<p role='status'>{_e(notice)}</p>" if notice else ""
    html = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas home</title><style>" + _CSS + "</style></head>"
        f"<body><h1>Atlas</h1>{alert}<p>{len(files)} documents in your folder. Everything here stays on this computer.</p>"
        f"<nav aria-label='Atlas'><ul>{links}</ul></nav><h2>Recently added</h2><ul>{added}</ul></body></html>"
    )
    return html.encode("utf-8")
