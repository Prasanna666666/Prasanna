"""Transient Gmail dashboard updates backed by Gmail history, never a mailbox index.

Only a short-lived in-memory list of safety-checked message headers is retained for the
open dashboard. Message bodies and attachment bytes are discarded after each response.
The durable checkpoint contains only Gmail's history cursor.
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .gmail import SafeGmailMessage, client_from_keychain
from .gmail_sync import sync_gmail

_CACHE_LIMIT = 30
_CACHE_TTL_SECONDS = 24 * 60 * 60
_lock = threading.Lock()
_sync_lock = threading.Lock()
_recent: deque[tuple[float, dict[str, str]]] = deque(maxlen=_CACHE_LIMIT)
_last_sync: str | None = None
_last_error: str | None = None
_last_recovered = False


def _checkpoint_path() -> Path:
    home = Path(os.environ.get("ATLAS_HOME", Path.home() / ".atlas"))
    return home / "gmail-history.json"


def _summary(message: SafeGmailMessage) -> dict[str, str]:
    headers = {key.lower(): value for key, value in message.headers.items()}
    return {
        "message_id": message.message_id[:200],
        "thread_id": message.thread_id[:200],
        "subject": headers.get("subject", "(no subject)")[:240],
        "from": headers.get("from", "")[:200],
        "date": headers.get("date", "")[:100],
        "internal_date": message.internal_date[:20],
    }


def _prune(now: float) -> None:
    while _recent and now - _recent[0][0] > _CACHE_TTL_SECONDS:
        _recent.popleft()


def refresh_gmail_updates() -> dict[str, Any]:
    """Advance Gmail history safely and return recent safe headers from this process's RAM cache."""
    global _last_sync, _last_error, _last_recovered
    client_id = os.environ.get("ATLAS_GMAIL_CLIENT_ID", "").strip()
    if not client_id:
        return {
            "connected": False,
            "messages": [],
            "new_messages": 0,
            "recovered_expired_history": False,
            "error": None,
        }
    try:
        with _sync_lock:
            client = client_from_keychain(client_id)
            fresh: list[dict[str, str]] = []

            def consume(message: SafeGmailMessage) -> None:
                fresh.append(_summary(message))

            result = sync_gmail(client, _checkpoint_path(), consume)
        now = time.monotonic()
        with _lock:
            _prune(now)
            for item in fresh:
                _recent.append((now, item))
            _last_sync = datetime.now(UTC).isoformat()
            _last_error = None
            _last_recovered = result.recovered_expired_history
            messages = [item for _, item in reversed(_recent)]
        return {
            "connected": True,
            "messages": messages,
            "new_messages": result.messages_processed,
            "initialized": result.initialized,
            "recovered_expired_history": result.recovered_expired_history,
            "last_sync": _last_sync,
            "error": None,
        }
    except Exception:
        # Do not include provider responses, email content, tokens or filesystem paths in diagnostics.
        with _lock:
            _last_error = "Gmail could not be refreshed; check the connection and message safety checks."
            _prune(time.monotonic())
            messages = [item for _, item in reversed(_recent)]
            last_sync = _last_sync
            recovered = _last_recovered
        return {
            "connected": True,
            "messages": messages,
            "new_messages": 0,
            "recovered_expired_history": recovered,
            "last_sync": last_sync,
            "error": _last_error,
        }
