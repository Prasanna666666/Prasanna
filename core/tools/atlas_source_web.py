"""The "Why / show source" page of one answer citation (UC-007, DOC-04): the exact passage, where it is, which version, why, and the file's name.

Everything comes from the Core's owner-only reads, which check permission again. Only the file's name is shown, never its folder path.
"""

from __future__ import annotations

import html
from pathlib import PurePath
from typing import Any
from urllib.parse import urlencode

from atlas_decision_evidence import SelectedCitation
from atlas_shell import close_shell, open_shell
from atlas_style import CSS as _CSS

from atlas_core.explain import SENDER_MARKER

REVEAL = "/v1/evidence/reveal-file"
DATED = {"file_modified": "File changed", "message_date": "Message date", "record_date": "Record date"}


def _e(value: object) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def file_name(link: Any, task_id: str, index: int, version: str) -> str:
    """A cited document's original name. Messages and records have none, and nothing is guessed when the Core refuses."""
    found = link.post(REVEAL, {"task_id": task_id, "citation_index": index, "expected_version": version})
    return PurePath(str(found["path"])).name if found and found.get("path") else ""


def _where(location: dict[str, Any]) -> str:
    kind = str(location.get("kind", "")).replace("_", " ")
    number = next((location[key] for key in ("page", "paragraph", "section", "cell") if location.get(key) is not None), "")
    return f"{kind} {number}".strip()


QUOTED_LABEL = "Quoted or forwarded earlier email (Atlas does not say who wrote it)"
OWN_LABEL = "Message text, not marked as quoted"


def message_provenance(detail: dict[str, Any]) -> tuple[str, str, str]:
    """(stored sender, the passage's label, the summary without the sender) from the Core's passage; the first two are empty for other sources.
    The sender is only the stored From header the Core put after its marker: none is read from, or guessed for, the passage."""
    kind = str((detail.get("location") or {}).get("kind", ""))
    summary = str((detail.get("why") or {}).get("summary") or "")
    if kind not in ("message_text", "message_details", "earlier_message"):
        return "", "", summary
    base, _, sender = summary.partition(SENDER_MARKER)
    label = {"earlier_message": QUOTED_LABEL, "message_text": OWN_LABEL}.get(kind, "")
    return sender, label, base.strip()


def _body(link: Any, task_id: str, index: int) -> str:
    detail = link.citation(task_id, index) if link is not None else None
    if detail is None:
        return "<p role='alert'>The source cannot be shown: it changed, is no longer allowed, or the Core did not answer.</p>"
    version = detail.get("version") or {}
    why = detail.get("why") or {}
    name = file_name(link, task_id, index, str(version.get("version_sha256", "")))
    dated = f"{DATED.get(str(version.get('dated_kind')), 'Date')}: {_e(version['dated'])}" if version.get("dated") else "Date: unknown"
    checked = "Atlas found this passage again exactly as cited." if why.get("checked") else "Atlas could not re-check this passage."
    sender, label, summary = message_provenance(detail)
    selection = SelectedCitation.from_fields(task_id, str(index), str(version.get("version_sha256", "")))
    decision = ""
    if why.get("checked") is True and selection is not None:
        query = urlencode({"task": task_id, "n": index, "version": selection.version})
        decision = f"<p><a href='/today/decision?{_e(query)}'>Use this source in a decision comparison</a><br><small>Already comparing? Copy this link into Add another checked source.</small></p>"
        cited = (detail.get("evidence") or {}).get("source_type")
        if cited in ("documents", "mail"):
            decision += f"<p><a href='/today/rewind?{_e(query)}'>Use this checked {'document' if cited == 'documents' else 'message'} in Life Rewind</a></p>"
    return (
        "<section class='card'>"
        + (f"<p><strong>Stored sender (From header):</strong> {_e(sender)}</p>" if sender else "")
        + (f"<p><strong>{_e(label)}</strong></p>" if label else "")
        + (f"<p><strong>File:</strong> {_e(name)}</p>" if name else "")
        + f"<p><strong>Location:</strong> {_e(_where(detail.get('location') or {}))}</p>"
        + f"<p><strong>Version:</strong> {_e(str(version.get('version_sha256', ''))[:12])} · {dated}</p>"
        + f"<p><strong>Why:</strong> {_e(summary or checked)}</p>"
        + f"<h2>Exact passage</h2><p class='quote' style='white-space: pre-wrap'>{_e(detail.get('text'))}</p>{decision}</section>"
    )


def _shell(body: str) -> bytes:
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Atlas source</title><style>" + _CSS + "</style></head><body>" + open_shell("home") + body + close_shell() + "</body></html>"
    ).encode()


def compared(kept: dict[str, Any] | None, side: str, index: int, grants: tuple[str, str], document: tuple[str, str] | None) -> bytes:
    """SRC-07: one source of a Home comparison. Shown only while the same Finance and documents grants stand; the document only while
    unchanged. A Finance record is shown as the Core returned it: the exact quote and the record's id, version and place."""
    head = "<div class='content-head'><h1>Comparison source</h1><p class='lead'><a href='/home'>Back to Home</a></p></div>"
    gone = head + "<p role='alert'>The source cannot be shown: it changed, is no longer allowed, or the comparison is no longer held.</p>"
    if kept is None or grants != (kept["finance_grant"], kept["documents_grant"]):
        return _shell(gone)
    report = kept["report"]
    items = report.get("domain_citations" if side == "finance" else "file_quotes") or []
    if side not in ("finance", "file") or not 0 <= index < len(items):
        return _shell(gone)
    if side == "file":
        if document is None or document[1] != kept["digest"]:
            return _shell(gone)
        return _shell(
            head
            + f"<section class='card'><p><strong>File:</strong> {_e(kept['file'])}</p><p><strong>Version:</strong> {_e(kept['digest'][:12])}</p>"
            + f"<h2>Quoted passage</h2><p class='quote' style='white-space: pre-wrap'>{_e(items[index])}</p>"
            + f"<h2>The text you reviewed</h2><p class='quote' style='white-space: pre-wrap'>{_e(document[0])}</p></section>"
        )
    evidence = items[index].get("evidence") or {}
    return _shell(
        head
        + f"<section class='card'><p><strong>Finance record id:</strong> {_e(evidence.get('source_id'))}</p>"
        + f"<p><strong>Location:</strong> {_e(_where(evidence.get('locator') or {}))}</p>"
        + f"<p><strong>Version:</strong> {_e(str(evidence.get('version_sha256', ''))[:12])}</p>"
        + f"<h2>Exact quoted text</h2><p class='quote' style='white-space: pre-wrap'>{_e(items[index].get('quote'))}</p></section>"
    )


def page(link: Any, task_id: str, index: int) -> bytes:
    """Render the page that explains why Atlas gave a task's answer."""
    body = f"<div class='content-head'><h1>Why Atlas says this</h1><p class='lead'><a href='/home?task={_e(task_id)}'>Back to the answer</a></p></div>" + _body(
        link, task_id, index
    )
    return _shell(body)
