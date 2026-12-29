"""Incremental, safety-gated Gmail history retrieval.

Only the provider history cursor is persisted here. Message bodies and attachments
are passed to the caller transiently and are never written by this module.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .gmail import GmailHistoryExpired, GmailReadOnlyClient, SafeGmailMessage
from .gmail_checkpoint import load_checkpoint, save_checkpoint


@dataclass(frozen=True)
class GmailSyncResult:
    initialized: bool
    messages_processed: int
    history_id: str
    recovered_expired_history: bool = False


def _collect_history(client: GmailReadOnlyClient, start: str, max_pages: int) -> tuple[list[str], str]:
    page_token = None
    pages = 0
    message_ids: list[str] = []
    final_history_id = start
    while True:
        if pages >= max_pages:
            raise RuntimeError("Gmail history catch-up exceeded its page limit; checkpoint was not advanced")
        ids, next_page, page_history_id = client.list_history(start, page_token=page_token)
        pages += 1
        message_ids.extend(ids)
        if page_history_id:
            final_history_id = page_history_id
        if not next_page:
            return message_ids, final_history_id
        page_token = next_page


def _catch_up_recent(client: GmailReadOnlyClient, max_pages: int) -> tuple[list[str], str]:
    baseline = client.get_profile_history_id()
    page_token = None
    pages = 0
    message_ids: list[str] = []
    while True:
        if pages >= max_pages:
            raise RuntimeError("Gmail expired-history recovery exceeded its page limit; checkpoint was not advanced")
        ids, next_page = client.list_message_ids("newer_than:30d", page_token=page_token, max_results=100)
        pages += 1
        message_ids.extend(ids)
        if not next_page:
            return message_ids, baseline
        page_token = next_page


def sync_gmail(
    client: GmailReadOnlyClient,
    checkpoint_path: Path,
    consume: Callable[[SafeGmailMessage], None],
    *,
    max_pages: int = 100,
) -> GmailSyncResult:
    """Process new history or bounded recent-message catch-up if its cursor expired."""
    if max_pages < 1:
        raise ValueError("max_pages must be positive")
    checkpoint = load_checkpoint(checkpoint_path)
    if checkpoint is None:
        baseline = client.get_profile_history_id()
        save_checkpoint(checkpoint_path, baseline, expected_previous=None)
        return GmailSyncResult(True, 0, baseline)

    previous = checkpoint.history_id
    try:
        message_ids, final_history_id = _collect_history(client, previous, max_pages)
        recovered = False
    except GmailHistoryExpired as expired:
        try:
            message_ids, final_history_id = _catch_up_recent(client, max_pages)
        except RuntimeError as recovery_error:
            raise recovery_error from expired
        recovered = True

    unique_ids = list(dict.fromkeys(message_ids))
    for message_id in unique_ids:
        consume(client.get_safe_message(message_id))
    if final_history_id != previous:
        save_checkpoint(checkpoint_path, final_history_id, expected_previous=previous)
    return GmailSyncResult(False, len(unique_ids), final_history_id, recovered)
