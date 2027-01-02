"""UC-041 scoped permission guidance from existing structured Core and bridge states."""

from __future__ import annotations

from html import escape
from typing import Any

from atlas_core.permission_recovery import PermissionStatus

_LABELS = {
    "documents": "Documents",
    "mail": "Local Mail",
    "finance": "Finance records",
    "health": "Health records",
    "photos": "Photos",
    "calendar": "Calendar",
    "contacts": "Contacts",
    "notes": "Notes",
}
_HEADING = {
    "available": "Available",
    "off": "Not allowed",
    "permission_missing": "System access missing",
    "permission_unknown": "System access unconfirmed",
    "reset_missing": "System access lost — previous approval ended",
    "reset_unknown": "Previous approval ended — system access unconfirmed",
    "reset_ready": "System access restored — owner approval needed",
}
_AFFECTED = frozenset({"permission_missing", "permission_unknown", "reset_missing", "reset_unknown", "reset_ready"})
_GUIDANCE = {
    "permission_missing": "Your Atlas approval is recorded, but the system reports no access. Reads are unavailable. Check access to the already-selected source in the system's privacy or file-access settings, then refresh this page.",
    "permission_unknown": "Atlas cannot confirm current system access. Reads are unavailable; your recorded approval has not been declared revoked. Check that the selected source is available, then refresh this page.",
    "reset_missing": "The system reported access lost and Atlas ended the previous approval. Reads are unavailable. If you want this source, restore access to the already-selected source in your system's privacy or file-access settings, then refresh this page.",
    "reset_unknown": "Atlas ended the previous approval after the system reported a loss. Its current system state is unconfirmed. Restore/check the already-selected source, then refresh this page.",
    "reset_ready": "The system now reports access, but the previous Atlas approval does not carry over. Reads remain unavailable until you explicitly allow this source again.",
}


def source_label(source: str) -> str:
    """Return the escaped human label for a permission source."""
    return escape(_LABELS.get(source, source), quote=True)


def affected_card(status: PermissionStatus, enableable: bool) -> str:
    """One scoped recovery path per held source, no automatic permission request."""
    if status.status not in _AFFECTED:
        return ""
    body = _GUIDANCE[status.status]
    if status.status in ("reset_missing", "reset_unknown") and enableable:
        body += " After system access is confirmed, explicitly allow this source again here."
    controls = ""
    if status.status == "reset_ready":
        if enableable:
            controls = (
                f"<form method='post' action='/consent/enable'><input type='hidden' name='source' value='{escape(status.source, quote=True)}'>"
                f"<button type='submit'>Allow {source_label(status.source)} again</button></form>"
            )
        else:
            body += " This website has no qualified re-enable control for this source; it remains off."
    return f"<section class='card' role='status'><h3>{source_label(status.source)}: {_HEADING[status.status]}</h3><p>{body}</p>{controls}</section>"


def workspace_notice(status: PermissionStatus | None) -> str:
    """Optional affected workspace's one link to the same existing permission surface."""
    if status is None:
        return "<p role='status'>Permission could not be checked. No source availability is claimed. <a href='/consent'>Check source access</a>.</p>"
    if status.status not in _AFFECTED:
        return ""
    return (
        f"<p role='status'>{source_label(status.source)}: {_HEADING[status.status]}. Reads are unavailable. "
        "<a href='/consent'>Review source access and recovery</a>.</p>"
    )


def desktop_notice(report: dict[str, Any] | None) -> str:
    """The existing bridge's permission_needed covers failure OR permission, not confirmed revocation."""
    if not isinstance(report, dict) or report.get("error") != "permission_needed":
        return ""
    return (
        "<p role='status'>Desktop window access could not be confirmed. The bridge reported that permission may be needed; no windows are shown. "
        "Check access for the existing local desktop bridge in your system's privacy settings, then retry from its authorised workspace. "
        "No setting is changed by Atlas.</p>"
    )
