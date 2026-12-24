"""Today lines open to their sources: an unpaid invoice (its document's text) and a calendar overlap (both events). Through the real Handler on a real socket over a real Core. Synthetic data only."""

from __future__ import annotations

import html
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_briefing_web
import atlas_core_link
from conftest import KEY
from test_domains import FINANCE
from test_invoice_attention_contract import INVOICE, _poll
from test_operations_api import OpsWorld
from test_web_compare_and_filters import Website

from atlas_core.records import InMemoryRecords
from atlas_core.rules import load_rules


def _href(page: str, prefix: str) -> str:
    """The one link on the page whose target starts with `prefix`, decoded from its HTML form."""
    found = {html.unescape(h) for h in re.findall(r"href='([^']*)'", page) if h.startswith(prefix)}
    assert len(found) == 1, found
    return found.pop()


@pytest.fixture
def invoice(tmp_path):
    finance = InMemoryRecords("finance", FINANCE)
    world = OpsWorld(tmp_path, records={"finance": (finance, KEY + "fin")})
    world.clock.now = datetime(2029, 12, 20, 11, tzinfo=UTC)
    kind = load_rules().document_index_source
    core = world.build()
    core.start()
    try:
        world.enable(core, kind)
        world.enable(core, "finance")
        core.source_watch.configure({"watcher_id": kind, "prepare_review": True})
        _poll(world, core, kind)
        _poll(world, core, kind)  # the baseline: a file that arrives after it is the new invoice
        (world.docs / "bill.txt").write_text(INVOICE)
        _poll(world, core, kind)
        yield world, core, kind
    finally:
        core.close()
        world.close()


def test_an_unpaid_invoice_on_today_opens_to_its_document_and_says_when_the_document_has_changed_or_gone(invoice):
    world, core, kind = invoice
    web = Website(world.docs, atlas_core_link.CoreLink(world.client()))
    try:
        page = web.call("GET", "/today")
        assert "Synthetic Energy: EUR 412.30 due 2030-01-05" in page
        href = _href(page, "/today/source?kind=documents")
        source = web.call("GET", href)
        assert "Built from this line: Synthetic Energy: EUR 412.30 due 2030-01-05" in source  # the evidence line the item was built from
        assert "Amount due: EUR 412.30" in source and "Due date: 2030-01-05" in source  # the document's own text
        assert "Read just now from your document." in source and "Nothing was paid or sent." in source

        # The Core lists an invoice only for the document version it read, so an edited document leaves Today on the next read.
        (world.docs / "bill.txt").write_text(INVOICE.replace("412.30", "999.99"), encoding="utf-8")
        changed = web.call("GET", href)
        assert "This invoice is not on Today now" in changed
        assert "999.99" not in changed and "Amount due" not in changed  # no stale or different text is shown

        (world.docs / "bill.txt").unlink()
        _poll(world, core, kind)
        assert "Synthetic Energy" not in web.call("GET", "/today")
        gone = web.call("GET", href)
        assert "This invoice is not on Today now" in gone
        assert "Synthetic Energy" not in gone and "412.30" not in gone and "Amount due" not in gone
    finally:
        web.close()


def test_an_invoice_line_whose_document_no_longer_states_its_amount_says_so_and_shows_no_text():
    """Defence in depth: if the Core's line and the document's text ever disagree, the page says the document changed and shows no text."""
    line = "Synthetic Energy: EUR 412.30 due 2030-01-05; no recorded payment found. Source: bill.txt"
    listing = {
        "items": [
            {
                "kind": "unpaid_invoice",
                "record_id": "doc-1",
                "title": line,
                "priority": "normal",
                "key": "invoice:doc-1:x",
                "due_on": "2030-01-05",
                "area": "documents",
            }
        ]
    }

    class Core:
        def fetch(self, path):
            return listing if path == "/v1/attention" else None

    shown = []

    def document(name):
        shown.append(name)
        return (INVOICE.replace("412.30", "999.99"), "digest")

    page = atlas_briefing_web.today_source(Core(), {"kind": ["documents"], "id": ["doc-1"]}, document).decode()
    assert shown == ["bill.txt"]
    assert "The document has changed since this line was made" in page and "Built from this line" in page
    assert "999.99" not in page and "Amount due" not in page and "<pre" not in page
    assert "Nothing was paid or sent." in page

    def gone(name):
        raise ValueError("That document is not in your documents folder.")

    page = atlas_briefing_web.today_source(Core(), {"kind": ["documents"], "id": ["doc-1"]}, gone).decode()
    assert "no longer in your documents folder" in page and "<pre" not in page


@pytest.fixture
def calendar(tmp_path):
    world = OpsWorld(tmp_path, timezone=UTC)
    world.clock.now = datetime(2026, 12, 14, 11, tzinfo=UTC)
    core = world.build()
    core.start()
    try:
        for record_id, title, start, end in (("ev-a", "Synthetic standup", "10:00", "11:00"), ("ev-b", "Synthetic dentist", "10:30", "11:30")):
            reply = world.client().act(
                "calendar.create",
                {
                    "id": record_id,
                    "date": "2026-12-01",
                    "title": title,
                    "fields": {"starts": f"2026-12-15T{start}:00+00:00", "ends": f"2026-12-15T{end}:00+00:00"},
                },
            )
            assert reply["status"] == "done", reply
        yield world
    finally:
        core.close()
        world.close()


def test_a_calendar_overlap_on_today_opens_to_both_events_and_says_when_one_is_gone(calendar):
    world = calendar
    web = Website(world.docs, atlas_core_link.CoreLink(world.client()))
    try:
        page = web.call("GET", "/today")
        line = "“Synthetic standup” overlaps “Synthetic dentist”"
        assert line in page and "Two events overlap" in page
        href = _href(page, "/today/source?kind=calendar")
        assert "with=ev-a" in href and "id=ev-b" in href  # the key names both events of the pair
        source = web.call("GET", href)
        assert f"Built from this line: {line}" in source
        assert "2026-12-15T10:00:00+00:00" in source and "2026-12-15T10:30:00+00:00" in source  # both events, as their records are now
        assert source.count("<th scope='row'>Record date</th>") == 2

        reply = world.client().act("calendar.archive", {"id": "ev-b", "expected_version": 1})
        assert reply["status"] == "done", reply
        assert "Synthetic dentist" not in web.call("GET", "/today")
        gone = web.call("GET", href)
        assert "No overlap between these two events is reported now" in gone
        assert "Synthetic standup" not in gone and "Synthetic dentist" not in gone and "Built from this line" not in gone
    finally:
        web.close()


# ---- R75: the invoice source is the record and version the Core lists, and the document must state the same payee, date and amount ----

INVOICE_LINE = "Synthetic Energy: EUR 412.30 due 2030-01-05; no recorded payment found. Source: bill.txt"


def _invoice_listing(title: str = INVOICE_LINE, *, ident: str = "doc-1", key: str = "invoice:doc-1:aaaaaaaaaaaaaaaa") -> dict:
    return {
        "items": [
            {
                "kind": "unpaid_invoice",
                "record_id": ident,
                "title": title,
                "priority": "normal",
                "key": key,
                "due_on": "2030-01-05",
                "area": "documents",
            }
        ]
    }


class _Core:
    """A Core stub whose attention listing is answered in turn: the last listing repeats."""

    def __init__(self, *listings):
        self.listings = list(listings)
        self.reads = 0

    def fetch(self, path):
        if path != "/v1/attention":
            return None
        self.reads += 1
        return self.listings.pop(0) if len(self.listings) > 1 else self.listings[0]


def _source(core, ident, document, kind="documents"):
    return atlas_briefing_web.today_source(core, {"kind": [kind], "id": [ident]}, document).decode()


def _document(text):
    names = []

    def read(name):
        names.append(name)
        return (text, "digest")

    return read, names


@pytest.mark.parametrize(
    "other_text",
    [
        INVOICE.replace("Synthetic Energy", "Other Power"),  # same file name, different payee
        INVOICE.replace("2030-01-05", "2030-02-05"),  # same amount, different due date
        INVOICE.replace("412.30", "1412.30"),  # a similar amount that contains the line's figure
        INVOICE.replace("EUR 412.30", "USD 412.30"),  # same figure, different currency
    ],
)
def test_a_document_with_the_same_file_name_but_a_different_payee_date_or_amount_is_not_the_source(other_text):
    core = _Core(_invoice_listing())
    read, names = _document(other_text)
    page = _source(core, "doc-1", read)
    assert names == ["bill.txt"]  # the one named file is read, and nothing it says is shown
    assert "The document has changed since this line was made" in page and "Built from this line" in page
    assert "<pre" not in page and "Amount due" not in page and "Other Power" not in page and "1412.30" not in page


def test_a_document_is_not_the_source_of_a_different_record_listed_under_another_id():
    core = _Core(_invoice_listing(ident="doc-1"))
    read, names = _document(INVOICE)
    page = _source(core, "doc-2", read)
    assert names == []  # no record doc-2 is listed, so its file is not read
    assert "This invoice is not on Today now" in page and "<pre" not in page and "Amount due" not in page


@pytest.mark.parametrize(
    "title",
    [
        "Synthetic Energy: EUR 412.30 due 2030-01-05; no recorded payment found. Source: archive.zip/bill.txt",
        "Synthetic Energy: EUR 412.30 due 2030-01-05; no recorded payment found. Source: mail.eml!bill.txt",
        "Synthetic Energy: EUR 412.30 due 2030-01-05; no recorded payment found. Source: ../bill.txt",
        "Synthetic Energy: EUR 412.30 due 2030-01-05; no recorded payment found. Source: .hidden.txt",
    ],
)
def test_a_nested_source_without_verified_provenance_shows_no_text(title):
    core = _Core(_invoice_listing(title))
    read, names = _document(INVOICE)
    page = _source(core, "doc-1", read)
    assert names == []  # a nested or non-plain name is never read as if it were the owner's file
    assert "nested or not a file in your documents folder" in page and "Built from this line" in page
    assert "<pre" not in page and "Amount due" not in page


def test_a_line_cut_at_the_Core_length_limit_shows_no_text_because_its_source_name_may_be_incomplete():
    cut = "Synthetic Energy: EUR 412.30 due 2030-01-05; no recorded payment found. Source: invoice-2030-01-05-synthetic-energy-long-name"
    cut = cut + "-" * (200 - len(cut))  # the Core's cap: its name may be a prefix of another file's name
    core = _Core(_invoice_listing(cut))
    read, names = _document(INVOICE)
    page = _source(core, "doc-1", read)
    assert names == [] and "<pre" not in page


def test_the_record_version_must_still_be_the_listed_one_after_the_document_is_read():
    """If the Core now lists the record under another version, the text read is not the version the line was made from."""
    core = _Core(_invoice_listing(), _invoice_listing(key="invoice:doc-1:bbbbbbbbbbbbbbbb"))
    read, names = _document(INVOICE)
    page = _source(core, "doc-1", read)
    assert names == ["bill.txt"]
    assert "The record has changed since this line was made" in page and "<pre" not in page and "Amount due" not in page


def test_the_exact_payee_date_and_amount_with_the_listed_version_still_shows_the_document_text():
    core = _Core(_invoice_listing())
    read, names = _document(INVOICE)
    page = _source(core, "doc-1", read)
    assert names == ["bill.txt"]
    assert "Read just now from your document." in page and "Amount due: EUR 412.30" in page and "<pre" in page


# ---- R76: the file name is an exact identity only when no other listed source shares it ----


def _listing(*rows: tuple[str, str]) -> dict:
    """An attention listing with one unpaid invoice per (record id, title) pair."""
    return {
        "items": [
            {
                "kind": "unpaid_invoice",
                "record_id": ident,
                "title": title,
                "priority": "normal",
                "key": f"invoice:{ident}:aaaaaaaaaaaaaaaa",
                "due_on": "2030-01-05",
                "area": "documents",
            }
            for ident, title in rows
        ]
    }


def test_two_documents_with_the_same_basename_in_different_folders_show_no_text():
    """Both folders' files are listed under the one basename: the name cannot say which document the line came from, so no text is shown."""
    core = _Core(_listing(("doc-1", INVOICE_LINE), ("doc-2", INVOICE_LINE)))
    read, names = _document(INVOICE)
    page = _source(core, "doc-1", read)
    assert names == []  # the file is not read at all
    assert "The source identity is unavailable" in page and "Built from this line" in page
    assert "<pre" not in page and "Amount due" not in page and "Read just now from your document." not in page
    assert "Nothing was paid or sent." in page


def test_a_same_basename_source_whose_line_is_cut_or_unparseable_also_blocks_the_text():
    """A listed line that cannot be read in full may name the same file, so it counts as sharing the name. A fully read line with another name does not."""
    truncated = (
        "P" * 150
    ) + ": EUR 99.00 due 2030-02-01; no recorded payment found. Source: bil"  # over the Core's length cap: its name is cut to a prefix of bill.txt
    core = _Core(_listing(("doc-1", INVOICE_LINE), ("doc-3", truncated)))
    read, names = _document(INVOICE)
    page = _source(core, "doc-1", read)
    assert names == [] and "<pre" not in page and "The source identity is unavailable" in page


def test_a_single_unambiguous_top_level_document_still_shows_its_text_next_to_other_listed_sources():
    """Another invoice with a different file name does not make this one ambiguous."""
    other = "Other Power: EUR 99.00 due 2030-02-01; no recorded payment found. Source: other-invoice.txt"
    core = _Core(_listing(("doc-1", INVOICE_LINE), ("doc-4", other)))
    read, names = _document(INVOICE)
    page = _source(core, "doc-1", read)
    assert names == ["bill.txt"]
    assert "Read just now from your document." in page and "Amount due: EUR 412.30" in page and "<pre" in page
    assert "source identity is unavailable" not in page


def test_a_single_unambiguous_top_level_document_shows_its_text_on_its_own():
    core = _Core(_listing(("doc-1", INVOICE_LINE)))
    read, names = _document(INVOICE)
    page = _source(core, "doc-1", read)
    assert names == ["bill.txt"] and "Amount due: EUR 412.30" in page and "<pre" in page
