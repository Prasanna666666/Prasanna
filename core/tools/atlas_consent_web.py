"""The Get Started consent for the website's sources, through the Core's consent route (API 1.1).

The owner turns a source on here; the Core records the grant and decides what may be read. The page never reads a folder itself,
and it offers only sources the link allows. When the Core is not connected it says so and offers nothing.
"""

from __future__ import annotations

import html
import secrets
from typing import Any

from atlas_permission_web import affected_card, source_label
from atlas_shell import close_shell, open_shell
from atlas_style import CSS

from atlas_core.permission_recovery import readable_sources, statuses

LABELS = {
    "documents": "your documents",
    "finance": "your finance records",
    "health": "your health records",
    "photos": "your photos",
}  # keep in step with atlas_core_link.ENABLEABLE


def new_nonce() -> str:
    """Return a new random token used once to protect a consent form."""
    return secrets.token_urlsafe(16)


def active_sources(state: dict[str, Any] | None) -> set[str]:
    """Existing owner consent AND currently reported system access; unknown is unavailable."""
    return readable_sources(state)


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


def _source_body(state: dict[str, Any] | None) -> str:
    current = statuses(state)
    if current is None:
        return "<p role='alert'>The Core did not return current permission status. Nothing is shown as on; refresh to check again.</p>"
    on = {row.source for row in current if row.readable}
    listed = (
        "".join(f"<li>{html.escape(LABELS[s]) if s in LABELS else source_label(s)}: on</li>" for s in sorted(on))
        or "<li>None of these sources is currently available.</li>"
    )
    held = "".join(affected_card(row, row.source in LABELS) for row in current)
    off = [row.source for row in current if row.status == "off" and row.source in LABELS]
    forms = "".join(
        f"<form method='post' action='/consent/enable' ><input type='hidden' name='source' value='{s}'>"
        f"<button type='submit'>Allow {html.escape(LABELS[s])}</button></form>"
        for s in off
    )
    return (
        "<p>Atlas reads only what you turn on here and the system currently permits. Your files and records are processed on this computer.</p>"
        "<p>Public lookups on the internet stay off until you turn them on in <a href='/settings'>Settings</a>. "
        "A mail provider you connect receives your search words.</p>"
        "<p>Files, mail and photos: Turning a source on does not index it. They are indexed only after you press Index now on "
        "<a href='/home'>Home</a>, or save a watcher for that source that is not paused.</p>"
        "<p>Finance and health records are different: once you turn them on, Atlas indexes them on its own, without Index now.</p>"
        f"<h2>On</h2><ul class='facts'>{listed}</ul>{held}{_get_started(off)}<div class='one-by-one quiet-tools'>{forms}</div>"
    )


def page(state: dict[str, Any] | None, connected: bool, notice: str = "") -> str:
    """Render the source permission page, with current source availability and an optional notice."""
    if notice == "Turned on.":
        notice = "Permission choice recorded. Current source availability is shown below."
    banner = f"<p class='card' role='status'>{html.escape(notice)}</p>" if notice else ""
    if not connected:
        body = "<p>The Core is not connected, so nothing can be turned on from this page. Start Atlas with the launcher.</p>"
    else:
        body = _source_body(state)
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>Atlas consent</title><style>{CSS}</style></head><body>{open_shell('settings')}<h1>What Atlas may read</h1>{banner}{body}{close_shell()}</body></html>"
    )
