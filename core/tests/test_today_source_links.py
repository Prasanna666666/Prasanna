"""Today lines open to their sources: an unpaid invoice (its document's text) and a calendar overlap (both events). Through the real Handler on a real socket over a real Core. Synthetic data only."""

from __future__ import annotations

import hashlib
import html
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_briefing_web
import atlas_client
import atlas_core_link
from conftest import KEY
from test_domains import FINANCE
from test_invoice_attention_contract import INVOICE, _poll
from test_operations_api import OpsWorld
from test_web_compare_and_filters import Website

from atlas_core.api import Request
from atlas_core.documents import source_id_for
from atlas_core.identity import sign_request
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
        page = web.call("GET", "/today?view=records")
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
        assert "Synthetic Energy" not in web.call("GET", "/today?view=records")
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

        def post(self, path, body):
            return {"record_id": body["record_id"], "path": "/docs/bill.txt", "content_sha256": "a" * 64}

    shown = []

    def document(path, content_sha256):
        shown.append((path, content_sha256))
        return INVOICE.replace("412.30", "999.99")

    page = atlas_briefing_web.today_source(Core(), {"kind": ["documents"], "id": ["doc-1"]}, document).decode()
    assert shown == [("/docs/bill.txt", "a" * 64)]
    assert "The document has changed since this line was made" in page and "Built from this line" in page
    assert "999.99" not in page and "Amount due" not in page and "<pre" not in page
    assert "Nothing was paid or sent." in page

    def gone(path, content_sha256):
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
        page = web.call("GET", "/today?view=records")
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
        assert "Synthetic dentist" not in web.call("GET", "/today?view=records")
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

    def __init__(self, *listings, path="/docs/bill.txt"):
        self.listings = list(listings)
        self.reads = 0
        self.path, self.asked = path, []

    def post(self, path, body):
        """The Core names the original of one record and version, or refuses (None)."""
        assert path == "/v1/evidence/attention-source"
        self.asked.append((body["record_id"], body["key"]))
        return None if self.path is None else {"record_id": body["record_id"], "path": self.path, "content_sha256": "a" * 64}

    def fetch(self, path):
        if path != "/v1/attention":
            return None
        self.reads += 1
        return self.listings.pop(0) if len(self.listings) > 1 else self.listings[0]


def _source(core, ident, document, kind="documents"):
    return atlas_briefing_web.today_source(core, {"kind": [kind], "id": [ident]}, document).decode()


def _document(text):
    names = []

    def read(path, content_sha256):
        assert content_sha256 == "a" * 64
        names.append(path)
        return text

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
    assert names == ["/docs/bill.txt"]  # the one named file is read, and nothing it says is shown
    assert "The document has changed since this line was made" in page and "Built from this line" in page
    assert "<pre" not in page and "Amount due" not in page and "Other Power" not in page and "1412.30" not in page


def test_a_document_is_not_the_source_of_a_different_record_listed_under_another_id():
    core = _Core(_invoice_listing(ident="doc-1"))
    read, names = _document(INVOICE)
    page = _source(core, "doc-2", read)
    assert names == []  # no record doc-2 is listed, so its file is not read
    assert "This invoice is not on Today now" in page and "<pre" not in page and "Amount due" not in page


@pytest.mark.parametrize("name", ["archive.zip/bill.txt", "mail.eml!bill.txt", "../bill.txt", ".hidden.txt", "bill.txt"])
def test_a_source_the_core_does_not_confirm_is_unavailable_and_its_named_file_is_never_read(name):
    """The name in the line is only shown: without the Core's exact source id and version nothing is opened by that name."""
    core = _Core(_invoice_listing(INVOICE_LINE.replace("bill.txt", name)), path=None)
    read, names = _document(INVOICE)
    page = _source(core, "doc-1", read)
    assert core.asked == [("doc-1", "invoice:doc-1:aaaaaaaaaaaaaaaa")]
    assert names == [] and "The source is unavailable" in page and "Built from this line" in page
    assert "<pre" not in page and "Amount due" not in page


def test_a_line_whose_file_name_was_cut_still_opens_by_its_source_id():
    cut = INVOICE_LINE.replace("bill.txt", "invoice-" + "x" * 200)[:200]
    core = _Core(_invoice_listing(cut), path="/docs/invoice-long.txt")
    read, names = _document(INVOICE)
    page = _source(core, "doc-1", read)
    assert names == ["/docs/invoice-long.txt"] and "Amount due: EUR 412.30" in page


def test_the_record_version_must_still_be_the_listed_one_after_the_document_is_read():
    """If the Core now lists the record under another version, the text read is not the version the line was made from."""
    core = _Core(_invoice_listing(), _invoice_listing(key="invoice:doc-1:bbbbbbbbbbbbbbbb"))
    read, names = _document(INVOICE)
    page = _source(core, "doc-1", read)
    assert names == ["/docs/bill.txt"]
    assert "The record has changed since this line was made" in page and "<pre" not in page and "Amount due" not in page


def test_the_exact_payee_date_and_amount_with_the_listed_version_still_shows_the_document_text():
    core = _Core(_invoice_listing())
    read, names = _document(INVOICE)
    page = _source(core, "doc-1", read)
    assert names == ["/docs/bill.txt"]
    assert "Read just now from your document." in page and "Amount due: EUR 412.30" in page and "<pre" in page


# ---- DOC-02 / R76: nested and same-named files are told apart by the Core's source id and version, over the real socket ----


@pytest.fixture
def same_names(tmp_path):
    finance = InMemoryRecords("finance", FINANCE)
    world = OpsWorld(tmp_path, records={"finance": (finance, KEY + "fin")})
    world.clock.now = datetime(2029, 12, 20, 11, tzinfo=UTC)
    kind = load_rules().document_index_source
    core = world.build()
    core.start()
    web = Website(world.docs, atlas_core_link.CoreLink(world.client()))
    try:
        world.enable(core, kind)
        world.enable(core, "finance")
        core.source_watch.configure({"watcher_id": kind, "prepare_review": True})
        _poll(world, core, kind)
        _poll(world, core, kind)
        for folder, mark in (("home", "Reference: HOME-1"), ("office", "Reference: OFFICE-2")):
            (world.docs / folder).mkdir()
            (world.docs / folder / "bill.txt").write_text(INVOICE + mark + "\n", encoding="utf-8")
        _poll(world, core, kind)
        yield world, core, kind, web
    finally:
        web.close()
        core.close()
        world.close()


def test_two_nested_files_with_one_name_each_open_to_their_own_exact_text(same_names):
    world, _, _, web = same_names
    rows = [r for r in world.client().get("/v1/attention")["items"] if r["kind"] == "unpaid_invoice"]
    assert len(rows) == 2 and rows[0]["title"] == rows[1]["title"]  # the lines alone cannot tell them apart
    pages = {row["record_id"]: web.call("GET", f"/today/source?kind=documents&id={row['record_id']}") for row in rows}
    for folder, mark, other in (("home", "HOME-1", "OFFICE-2"), ("office", "OFFICE-2", "HOME-1")):
        page = pages[source_id_for(f"{folder}/bill.txt")]
        assert mark in page and other not in page and "Read just now from your document." in page
        assert f"Original: {folder}/bill.txt, version " in page  # the nested original is shown by its place, not only by its name


def test_the_core_names_an_original_only_for_the_listed_version_the_owner_and_a_current_grant(same_names):
    world, core, kind, _ = same_names
    client, path = world.client(), "/v1/evidence/attention-source"
    row = next(r for r in client.get("/v1/attention")["items"] if r["record_id"] == source_id_for("home/bill.txt"))
    body = {"record_id": row["record_id"], "key": row["key"]}
    original = world.docs / "home" / "bill.txt"
    raw = original.read_bytes()
    assert client.post_json(path, body) == {"record_id": row["record_id"], "path": str(original), "content_sha256": hashlib.sha256(raw).hexdigest()}

    def refused(sent) -> str:
        with pytest.raises(atlas_client.ClientError) as error:
            client.post_json(path, sent)
        return error.value.code

    assert refused(body | {"key": row["key"][:-1] + ("0" if row["key"][-1] != "0" else "1")}) == "conflict"  # another version
    assert refused(body | {"record_id": source_id_for("office/bill.txt")}) == "conflict"  # another document's version
    device = json.dumps(body).encode()
    signed = sign_request(world.device_key, "phone-device-0001", "POST", path, device, world.clock(), version="1.1")
    assert core.api.handle(Request("POST", path, signed, device)).status == 403  # not the owner
    original.write_bytes(raw + b"changed")
    assert refused(body) == "conflict"
    original.write_bytes(raw)
    core.designation.withdraw(kind, "withdraw-for-attention-source")
    assert refused(body) == "source_denied"


# ---- R85 item 8 / DOC-04: Today shows the original's visible location, its version, and what the extraction did not read ----


def test_today_shows_the_original_location_inside_the_documents_folder_and_its_version(tmp_path):
    core = _Core(_invoice_listing(), path=str(tmp_path / "home" / "bill.txt"))
    read, _ = _document(INVOICE)
    page = atlas_briefing_web.today_source(core, {"kind": ["documents"], "id": ["doc-1"]}, read, tmp_path).decode()
    assert "Original: home/bill.txt, version aaaaaaaaaaaa" in page
    assert "Amount due: EUR 412.30" in page


def test_a_partly_read_original_says_what_was_not_read_and_still_shows_the_text_that_was(tmp_path):
    from atlas_attach_web import Reading

    partial = Reading(text=INVOICE, note="Partly read: page 2 has parts that are only a picture and were not read.")
    core = _Core(_invoice_listing(), path=str(tmp_path / "bill.txt"))
    page = atlas_briefing_web.today_source(core, {"kind": ["documents"], "id": ["doc-1"]}, lambda p, s: partial, tmp_path).decode()
    assert "Partly read: page 2 has parts that are only a picture and were not read." in page
    assert "Amount due: EUR 412.30" in page and "<pre" in page


def test_an_unreadable_original_says_why_and_is_not_reported_as_changed(tmp_path):
    from atlas_attach_web import Reading

    unreadable = Reading(note="This file is damaged or cannot be read.")
    core = _Core(_invoice_listing(), path=str(tmp_path / "bill.txt"))
    page = atlas_briefing_web.today_source(core, {"kind": ["documents"], "id": ["doc-1"]}, lambda p, s: unreadable, tmp_path).decode()
    assert "This file is damaged or cannot be read." in page and "its text is not shown" in page
    assert "has changed" not in page and "<pre" not in page and "Original: bill.txt, version aaaaaaaaaaaa" in page
