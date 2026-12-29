"""Shared local website page wrapper for lightweight feature pages."""

from __future__ import annotations

from html import escape

from atlas_shell import close_shell, open_shell
from atlas_style import CSS


def page(title: str, body: str, section: str = "mail") -> bytes:
    """Render a complete local page in the common Atlas shell."""
    safe_title = escape(title, quote=True)
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{safe_title}</title><style>{CSS}</style></head><body>"
        + open_shell(section)
        + f"<main><h1>{safe_title}</h1>{body}</main>"
        + close_shell()
        + "</body></html>"
    ).encode()
