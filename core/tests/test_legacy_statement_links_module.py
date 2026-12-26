"""Archived statement membership proof (atlas_core.legacy_statement_links): a digest of exact rows, order-independent."""

from atlas_core.legacy_statement_links import statement_members_digest
from atlas_core.records import Record


def row(rid, amount, day="2026-12-05"):
    fields = {"kind": "expense", "currency": "EUR", "amount": amount}
    return Record(rid, "finance", day, "Groceries", fields)


def test_the_digest_does_not_depend_on_row_order():
    rows = [row("t1", "10.00"), row("t2", "25.50", "2026-12-06")]
    assert statement_members_digest(rows) == statement_members_digest(list(reversed(rows)))


def test_changing_one_amount_changes_the_digest():
    assert statement_members_digest([row("t1", "10.00")]) != statement_members_digest([row("t1", "10.01")])


def test_a_digest_is_a_64_character_hex_sha256():
    digest = statement_members_digest([row("t1", "10.00")])
    assert len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)
