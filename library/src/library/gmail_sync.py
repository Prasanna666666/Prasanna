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


def sync_gmail(
    client: GmailReadOnlyClient,
    checkpoint_path: Path,
    consume: Callable[[SafeGmailMessage], None],
    *,
    max_pages: int = 100,
) -> GmailSyncResult:
    """Process new history, or bounded recent-message catch-up if its cursor expired.

    Only the provider history cursor is persisted. Messages are safety-checked and
    passed to the callback transiently. A failed read, safety check, callback or
    page limit leaves the checkpoint unchanged so the work can be retried.
    """
    if max_pages < 1:
        raise ValueError("max_pages must be positive")
    checkpoint = load_checkpoint(checkpoint_path)
    if checkpoint is None:
        baseline = client.get_profile_history_id()
        save_checkpoint(checkpoint_path, baseline, expected_previous=None)
        return GmailSyncResult(True, 0, baseline)

    previous = checkpoint.history_id
    page_token = None
    pages = 0
    message_ids: list[str] = []
    final_history_id = previous
    try:
        while True:
            if pages >= max_pages:
                raise RuntimeError("Gmail history catch-up exceeded its page limit; checkpoint was not advanced")
            ids, next_page, page_history_id = client.list_history(previous, page_token=page_token)
            pages += 1
            message_ids.extend(ids)
            if page_history_id:
                final_history_id = page_history_id
            if not next_page:
                break
            page_token = next_page
    except GmailHistoryExpired:
        baseline = client.get_profile_history_id()
        page_token = None
        pages = 0
        message_ids = []
        while True:
            if pages >= max_pages:
                raise RuntimeError("Gmail expired-history recovery exceeded its page limit; checkpoint was not advanced")
            ids, next_page = client.list_message_ids("newer_than:30d", page_token=page_token, max_results=100)
            pages += 1
            message_ids.extend(ids)
            if not next_page:
                break
            page_token = next_page
        for message_id in dict.fromkeys(message_ids):
            consume(client.get_safe_message(message_id))
        save_checkpoint(checkpoint_path, baseline, expected_previous=previous)
        return GmailSyncResult(False, len(set(message_ids)), baseline, True)

    for message_id in dict.fromkeys(message_ids):
        consume(client.get_safe_message(message_id))
    if final_history_id != previous:
        save_checkpoint(checkpoint_path, final_history_id, expected_previous=previous)
    return GmailSyncResult(False, len(set(message_ids)), final_history_id)
