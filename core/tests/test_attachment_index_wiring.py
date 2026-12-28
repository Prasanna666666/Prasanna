"""INS-01 / PAGE-01: the running Core connects the encrypted attachment index to the mail index, under the mail and mail-attachment grants.

SYNTHETIC mail and attachments only. Without the independently qualified review package the index is not connected and the status is not_built.
"""

from __future__ import annotations

from pathlib import Path

from test_mail import INVOICE, MAIL, box, build
from test_mail_search import message

from atlas_core import app, mail_search
from atlas_core.access import AllowAll
from atlas_core.consent import ConsentService
from atlas_core.mail import MailIndex
from atlas_core.rules import load_rules

ATTACH_TYPE = load_rules().attachment_type
BILL = b"Synthetic invoice\nTotal 1250.50\nDue date: 2026-04-30\n"
MAIL_KEY = "k" * 64


class Grants:
    """TEST ONLY: an access check whose denied source types a test can change."""

    def __init__(self, *denied: str) -> None:
        self.denied = set(denied)

    def permitted(self, source_type: str) -> bool:
        return source_type not in self.denied


def _running_core(tmp_path: Path, *, qualified: bool, access) -> tuple[ConsentService, MailIndex]:
    """The same wiring the running Core uses: the attachment index from the composition root, then the mail index and the consent service."""
    store = app._mail_attachment_index(tmp_path / "mail-attachments", MAIL_KEY, qualified)
    index = MailIndex(tmp_path / "mail.db", MAIL_KEY, box(INVOICE), MAIL, access=access, attachment_store=store)
    build(index)
    consent = ConsentService(None, access, {MAIL: index})  # type: ignore[arg-type]
    return consent, index


def _write_entries(tmp_path: Path, index: MailIndex, store: mail_search.AttachmentIndex | None, version: str | None = None) -> None:
    """Store the attachment entries of the indexed message, with the mail row's content_sha as their version (the reader's contract)."""
    row = index._conn.execute("SELECT source_id, content_sha FROM msgs WHERE status='indexed'").fetchone()
    raw = message("ignored", "billing@example.invalid", "2026-03-14T09:30:00+00:00", "Invoice", "See attached.", [("bill.txt", "text/plain", BILL)])["raw"]
    assert store is not None
    store.ensure(row["source_id"], version or row["content_sha"], raw)


def test_the_running_core_builds_the_attachment_index_only_with_the_qualified_review(tmp_path):
    assert app._mail_attachment_index(tmp_path / "a", MAIL_KEY, False) is None  # not qualified: no index
    store = app._mail_attachment_index(tmp_path / "a", MAIL_KEY, True)
    assert isinstance(store, mail_search.AttachmentIndex)
    # the key is derived from the mail key: a different mail key opens nothing written under this one
    other = app._mail_attachment_index(tmp_path / "a", "j" * 64, True)
    assert other is not None and other._key != store._key and len(store._key) == 32


def test_with_a_granted_mail_attachment_and_an_index_the_running_core_shows_attachment_facts(tmp_path):
    consent, index = _running_core(tmp_path, qualified=True, access=AllowAll())
    _write_entries(tmp_path, index, index._attachment_store)
    listed = consent.list_mail_attachments()
    assert listed["state"] == "available"
    assert [f["name"] for f in listed["items"]] == ["bill.txt"]
    assert listed["items"][0]["amount"] == "1250.50" and listed["items"][0]["due"] == "2026-04-30"


def test_without_the_attachment_grant_the_running_core_shows_no_facts(tmp_path):
    grants = Grants()
    consent, index = _running_core(tmp_path, qualified=True, access=grants)
    _write_entries(tmp_path, index, index._attachment_store)
    assert [f["name"] for f in consent.list_mail_attachments()["items"]] == ["bill.txt"]
    grants.denied.add(ATTACH_TYPE)
    assert consent.list_mail_attachments() == {"state": "available", "items": []}


def test_without_an_index_the_status_is_not_built(tmp_path):
    consent, index = _running_core(tmp_path, qualified=False, access=AllowAll())
    assert index._attachment_store is None
    assert consent.list_mail_attachments() == {"state": "not_built", "items": []}


def test_a_stored_entry_is_used_only_when_its_version_equals_the_mail_rows_content_sha(tmp_path):
    consent, index = _running_core(tmp_path, qualified=True, access=AllowAll())
    _write_entries(tmp_path, index, index._attachment_store)  # version = the row's content_sha
    row = index._conn.execute("SELECT source_id, content_sha FROM msgs WHERE status='indexed'").fetchone()
    assert index._attachment_store.stored(row["source_id"], row["content_sha"]) is not None
    assert index._attachment_store.stored(row["source_id"], "0" * 64) is None
    assert [f["name"] for f in consent.list_mail_attachments()["items"]] == ["bill.txt"]
    # an entry written under another version is never read: the facts are empty
    other = tmp_path / "other"
    stale = mail_search.AttachmentIndex(other, index._attachment_store._key)
    stale.ensure(
        row["source_id"], "0" * 64, message("ignored", "b@example.invalid", "2026-03-14T09:30:00+00:00", "I", "x", [("bill.txt", "text/plain", BILL)])["raw"]
    )
    index._attachment_store = stale
    assert consent.list_mail_attachments() == {"state": "available", "items": []}
