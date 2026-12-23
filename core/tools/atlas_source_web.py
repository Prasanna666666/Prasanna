"""The "Why / show source" page of one answer citation (UC-007, DOC-04): the exact passage, where it is, which version, why, and the file's name.

Everything comes from the Core's owner-only reads, which check permission again. Only the file's name is shown, never its folder path.
"""

from __future__ import annotations

import html
from pathlib import PurePath
from typing import Any

from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

REVEAL = "/v1/evidence/reveal-file"
DATED = {"file_modified": "File changed", "message_date": "Message date", "record_date": "Record date"}


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _file_name(link: Any, task_id: str, index: int, version: str) -> str:
    """A cited document's original name. Messages and records have none, and nothing is guessed when the Core refuses."""
    found = link.post(REVEAL, {"task_id": task_id, "citation_index": index, "expected_version": version})
    return PurePath(str(found["path"])).name if found and found.get("path") else ""


def _where(location: dict[str, Any]) -> str:
    kind = str(location.get("kind", "")).replace("_", " ")
    number = next((location[key] for key in ("page", "paragraph", "section", "cell") if location.get(key) is not None), "")
    return f"{kind} {number}".strip()


def _body(link: Any, task_id: str, index: int) -> str:
    detail = link.citation(task_id, index) if link is not None else None
    if detail is None:
        return "<p role='alert'>The source cannot be shown: it changed, is no longer allowed, or the Core did not answer.</p>"
    version = detail.get("version") or {}
    why = detail.get("why") or {}
    name = _file_name(link, task_id, index, str(version.get("version_sha256", "")))
    dated = f"{DATED.get(str(version.get('dated_kind')), 'Date')}: {_e(version['dated'])}" if version.get("dated") else "Date: unknown"
    checked = "Atlas found this passage again exactly as cited." if why.get("checked") else "Atlas could not re-check this passage."
    return (
        "<section class='card'>"
        + (f"<p><strong>File:</strong> {_e(name)}</p>" if name else "")
        + f"<p><strong>Location:</strong> {_e(_where(detail.get('location') or {}))}</p>"
        + f"<p><strong>Version:</strong> {_e(str(version.get('version_sha256', ''))[:12])} · {dated}</p>"
        + f"<p><strong>Why:</strong> {_e(why.get('summary') or checked)}</p>"
        + f"<h2>Exact passage</h2><p class='quote' style='white-space: pre-wrap'>{_e(detail.get('text'))}</p></section>"
    )


def page(link: Any, task_id: str, index: int) -> bytes:
    body = f"<div class='content-head'><h1>Why Atlas says this</h1><p class='lead'><a href='/home?task={_e(task_id)}'>Back to the answer</a></p></div>" + _body(
        link, task_id, index
    )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas source</title><style>" + _CSS + "</style></head><body>" + open_shell("home") + body + close_shell() + "</body></html>"
    ).encode()
