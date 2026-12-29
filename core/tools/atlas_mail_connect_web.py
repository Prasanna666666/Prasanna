"""Small website helpers for the Core-owned Gmail sign-in.

The website does not keep a second Gmail connector or mailbox session. All message and
attachment reads go through the Core's live provider connector and its single Mail grant.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any


def core_state(link: Any) -> str:
    """Return the Core's current Gmail sign-in status without reading mail."""
    reply = None if link is None else link.mail("status", {})
    return str(reply.get("status", "")) if reply else ""


def core_check(link: Any) -> tuple[tuple[datetime | None, bool], str, bool]:
    """Return the Core's last check, account and save status without guessing malformed timestamps."""
    reply = None if link is None else link.mail("status", {})
    if not reply:
        return (None, False), "", False
    account, unsaved = str(reply.get("account") or ""), reply.get("last_check_saved") is False
    try:
        when = datetime.fromisoformat(str(reply.get("last_check")))
    except ValueError:
        return (None, False), account, unsaved
    return (when, reply.get("status") != "connected"), account, unsaved


def core_sign_in(link: Any) -> str:
    """Start the Core's Gmail read-only sign-in and return only Google's authorization URL."""
    reply = None if link is None else link.mail("begin", {})
    url = str(reply.get("authorization_url", "")) if reply else ""
    return url if url.startswith("https://accounts.google.com/") else ""


def core_sign_out(link: Any) -> bool:
    """Drop the Core's Gmail sign-in and verify that it is no longer active."""
    if link is None:
        return True
    link.mail("disconnect", {})
    return core_state(link) not in ("connected", "waiting")
