"""The Get Started consent for the website's sources, through the Core's consent route (API 1.1).

The owner turns a source on here; the Core records the grant and decides what may be read. The page never reads a folder itself,
and it offers only sources the link allows. When the Core is not connected it says so and offers nothing.
"""

from __future__ import annotations

import html
import secrets
from typing import Any

from atlas_shell import close_shell, open_shell
from atlas_style import CSS

LABELS = {
    "documents": "your documents",
    "finance": "your finance records",
    "health": "your health records",
    "photos": "your photos",
}  # keep in step with atlas_core_link.ENABLEABLE


def new_nonce() -> str:
    return secrets.token_urlsafe(16)


def active_sources(state: dict[str, Any] | None) -> set[str]:
    """Sources with a grant that has not been revoked, from the Core's consent state. Anything unreadable counts as none."""
    if not isinstance(state, dict):
        return set()
    return {g.get("source_type") for g in state.get("grants", []) if isinstance(g, dict) and not g.get("revoked")}


def chosen(form: dict[str, str]) -> list[str]:
    """The sources one submitted form asks for: a single button's source, or the boxes ticked in the Get Started group."""
    if "source" in form:
        return [form["source"]]
    return [s for s in LABELS if form.get(f"get_{s}") == "yes"]


def _get_started(off: list[str]) -> str:
    """PRD-O01: one review and one choice for several sources. No box is ticked for the owner."""
    if not off:
        return ""
    boxes = "".join(f"<label><input type='checkbox' name='get_{s}' value='yes'> {html.escape(LABELS[s].capitalize())}</label><br>" for s in off)
    return (
        "<form method='post' action='/consent/enable' class='card'><fieldset><legend>Get started: tick what Atlas may read</legend>"
        f"{boxes}</fieldset><p>One choice covers routine reading, search and answers from the ticked sources. Your system may still ask for its own "
        "permission.</p><button type='submit'>Allow the ticked sources</button></form>"
    )


def page(state: dict[str, Any] | None, connected: bool, notice: str = "") -> str:
    banner = f"<p class='card' role='status'>{html.escape(notice)}</p>" if notice else ""
    if not connected:
        body = "<p>The Core is not connected, so nothing can be turned on from this page. Start Atlas with the launcher.</p>"
    else:
        on = active_sources(state)
        listed = "".join(f"<li>{html.escape(LABELS[s])}: on</li>" for s in sorted(on) if s in LABELS) or "<li>Nothing is on yet.</li>"
        forms = "".join(
            f"<form method='post' action='/consent/enable' ><input type='hidden' name='source' value='{s}'>"
            f"<button type='submit'>Allow {html.escape(LABELS[s])}</button></form>"
            for s in LABELS
            if s not in on
        )
        body = (
            "<p>Atlas reads only what you turn on here. Your files and records are processed on this computer.</p>"
            "<p>Public lookups on the internet stay off until you turn them on in <a href='/settings'>Settings</a>. "
            "A mail provider you connect receives your search words.</p>"
            "<p>Files, mail and photos: Turning a source on does not index it. They are indexed only after you press Index now on "
            "<a href='/home'>Home</a>, or save a watcher for that source that is not paused.</p>"
            "<p>Finance and health records are different: once you turn them on, Atlas indexes them on its own, without Index now.</p>"
            f"<h2>On</h2><ul class='facts'>{listed}</ul>{_get_started([s for s in LABELS if s not in on])}<div class='one-by-one quiet-tools'>{forms}</div>"
        )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas consent</title><style>{CSS}</style></head><body>{open_shell('settings')}<h1>What Atlas may read</h1>{banner}{body}{close_shell()}</body></html>"
    )
