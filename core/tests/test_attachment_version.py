"""INS-01 / PAGE-01: the attachment index entry is written under the mail row's content_sha, the version the reader checks.

SYNTHETIC mail and attachments only.
"""

from __future__ import annotations

from test_mail_search import message

from atlas_core import mail_search

BILL = b"Synthetic invoice\nTotal 1250.50\nDue date: 2026-04-30\n"
KEY = bytes(range(32))
SHA_A = "a" * 64
SHA_B = "b" * 64


def _mail(content_sha):
    msg = message("m1", "billing@example.invalid", "2026-03-14T09:30:00+00:00", "Invoice", "See attached.", [("bill.txt", "text/plain", BILL)])
    msg["content_sha"] = content_sha
    return msg


def _search(store, content_sha):
    return mail_search.run([_mail(content_sha)], "invoice", store)


def test_an_entry_written_for_a_row_is_read_back_as_current(tmp_path):
    store = mail_search.AttachmentIndex(tmp_path / "idx", KEY)
    _search(store, SHA_A)
    entries = store.stored("m1", SHA_A)
    assert entries is not None and [e["name"] for e in entries] == ["bill.txt"]
    assert entries[0]["status"] == "searched"


def test_a_changed_row_content_sha_makes_the_entry_not_current(tmp_path):
    store = mail_search.AttachmentIndex(tmp_path / "idx", KEY)
    _search(store, SHA_A)
    assert store.stored("m1", SHA_B) is None  # the row changed: the stored entry is not current
    _search(store, SHA_B)  # the next search writes the entry under the new version
    assert store.stored("m1", SHA_B) is not None
    assert store.stored("m1", SHA_A) is None


def test_a_row_without_content_sha_is_not_current(tmp_path):
    store = mail_search.AttachmentIndex(tmp_path / "idx", KEY)
    result = _search(store, None)
    assert result["total"] == 1  # the search still runs; the message matches on its subject
    assert store.stored("m1", SHA_A) is None
    assert store.stored("m1", "") is None
    assert not (tmp_path / "idx").exists() or not any((tmp_path / "idx").iterdir())  # nothing stored without a version


def test_a_row_without_content_sha_does_not_overwrite_a_current_entry(tmp_path):
    store = mail_search.AttachmentIndex(tmp_path / "idx", KEY)
    _search(store, SHA_A)
    _search(store, None)
    assert store.stored("m1", SHA_A) is not None
