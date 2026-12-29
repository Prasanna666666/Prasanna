"""Incremental, safety-gated Gmail history retrieval.

Only the provider history cursor is persisted here. Message bodies and attachments
are passed to the caller transiently and are never written by this module.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .gmail import GmailReadOnlyClient, SafeGmailMessage
from .gmail_checkpoint import load_checkpoint, save_checkpoint


@dataclass(frozen=True)
class GmailSyncResult:
    initialized: bool
    messages_processed: int
    history_id: str


def sync_gmail(
    client: GmailReadOnlyClient,
    checkpoint_path: Path,
    consume: Callable[[SafeGmailMessage], None],
    *,
    max_pages: int = 100,
) -> GmailSyncResult:
    """Process all new history messages, then atomically advance the cursor.

    The callback runs only after the message and every attachment pass the client's
    mandatory safety gate. Any retrieval, safety, or callback error leaves the
    checkpoint unchanged so the same history can be retried.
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
    processed = 0
    final_history_id = previous
    pages = 0
    while True:
        if pages >= max_pages:
            raise RuntimeError("Gmail history catch-up exceeded its page limit; checkpoint was not advanced")
        ids, next_page, page_history_id = client.list_history(previous, page_token=page_token)
        pages += 1
        for message_id in ids:
            message = client.get_safe_message(message_id)
            consume(message)
            processed += 1
        if page_history_id:
            final_history_id = page_history_id
        if not next_page:
            break
        page_token = next_page

    if final_history_id != previous:
        save_checkpoint(checkpoint_path, final_history_id, expected_previous=previous)
    return GmailSyncResult(False, processed, final_history_id)
