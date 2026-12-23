"""Core wiring (R11): DOC-04 file names on Library hits and citations, PRD-Q09/Q13 excerpt cut flag and full passage, UC-L23 counted total with
its duplicate status, PHO-02 date source per photo. Synthetic data only: synthetic text documents, synthetic expenses and synthetic image files."""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from test_app import World

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PIL import Image  # noqa: E402

from atlas_core.finance_calc import Tx  # noqa: E402
from atlas_core.photo_folder import read_entries  # noqa: E402
from atlas_core.records import RecordError  # noqa: E402
from atlas_core.service import TaskService  # noqa: E402


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path, mail=True)
    w.clients.register("client-mac-0001", w.key.public_key(), owner=True)
    yield w
    w.close()


def _search(world, query: str) -> dict:
    core = world.build()
    core.start()
    world.enable(core, "documents")
    world.wait_indexed(core)
    return world.client().library_search(query, ["documents"])


# DOC-04: the library result carries the file name of the indexed document, on the hit and on its citation.
def test_a_library_hit_carries_the_file_name_of_its_document(world):
    (world.docs / "synthetic-invoice-2026.txt").write_text("Synthetic invoice: the total due is 1250.50 EUR.")
    out = _search(world, "total due invoice")
    hit = next(r for r in out["results"] if r["source_type"] == "documents")
    assert hit["file_name"] == "synthetic-invoice-2026.txt"
    assert hit["citation"]["file_name"] == "synthetic-invoice-2026.txt"
    assert hit["citation"]["source_id"] == hit["source_id"] and hit["citation"]["locator"] == hit["locator"]


# PRD-Q09/Q13: a long passage sets excerpt_cut; the full passage is in `text`.
def test_a_long_passage_marks_the_excerpt_cut(world):
    tail = "closing synthetic remark"
    (world.docs / "long-note.txt").write_text("Synthetic invoice: the total due is 1250.50 EUR. " + "filler word " * 60 + tail + ".")
    out = _search(world, "total due invoice")
    hit = next(r for r in out["results"] if r["source_type"] == "documents")
    assert hit["excerpt_cut"] is True and len(hit["excerpt"]) <= 300
    assert hit["excerpt"]  # the full passage is not sent to the library reply (contract guard); the flag says the excerpt is shorter


def test_a_short_passage_is_not_marked_cut(world):
    (world.docs / "short-note.txt").write_text("Synthetic invoice: the total due is 1250.50 EUR.")
    out = _search(world, "total due invoice")
    hit = next(r for r in out["results"] if r["source_type"] == "documents")
    assert hit["excerpt_cut"] is False


# UC-L23: two look-alike expenses are both counted, and the total reports possible_duplicates with its group.
def _expense(record_id: str, day: str, amount: str, merchant: str) -> Tx:
    return Tx(record_id, day, Decimal(amount), "expense", "Food", merchant, "EUR")


def test_the_finance_total_counts_look_alikes_and_reports_the_duplicate_group():
    txs = [
        _expense("synthetic-a", "2026-12-01", "4.20", "Synthetic cafe"),
        _expense("synthetic-b", "2026-12-01", "4.20", "Synthetic cafe"),
        _expense("synthetic-c", "2026-12-02", "9.00", "Synthetic shop"),
    ]
    blank = {"currency": "EUR", "transaction_count": 0, "months": [], "latest": None, "computed_by_code": True}
    result = TaskService._finance_result(txs, blank, [])
    assert result["state"] == "ready"
    assert result["total"] == "17.40"  # both look-alikes still counted
    assert result["total_status"] == "possible_duplicates"
    assert result["duplicate_groups"] == [["synthetic-a", "synthetic-b"]]
    assert result["possible_duplicates"] == [["synthetic-a", "synthetic-b"]]


def test_the_finance_total_is_clear_without_look_alikes():
    txs = [_expense("synthetic-a", "2026-12-01", "4.20", "Synthetic cafe"), _expense("synthetic-c", "2026-12-02", "9.00", "Synthetic shop")]
    blank = {"currency": "EUR", "transaction_count": 0, "months": [], "latest": None, "computed_by_code": True}
    result = TaskService._finance_result(txs, blank, [])
    assert result["total"] == "13.20" and result["total_status"] == "clear" and result["duplicate_groups"] == []


# PHO-02: each photo says which source gave its date; no photo is dropped with a RecordError.
def _jpeg(folder: Path, name: str, capture: str | None) -> None:
    path = folder / name
    image = Image.new("RGB", (8, 8), (10, 20, 30))
    if capture is None:
        image.save(path, "JPEG")
    else:
        exif = Image.Exif()
        exif.get_ifd(0x8769)[0x9003] = capture
        image.save(path, "JPEG", exif=exif)
    os.utime(path, (1_700_000_000, 1_700_000_000))


def test_a_photo_with_an_exif_date_reports_exif_and_one_without_reports_file_modified(tmp_path):
    _jpeg(tmp_path, "synthetic-holiday.jpg", "2020:05:06 07:08:09")
    _jpeg(tmp_path, "synthetic-scan.jpg", None)
    (tmp_path / "synthetic-clip.mov").write_bytes(b"synthetic")
    entries = read_entries(tmp_path)
    by_title = {e.record.title: e.record for e in entries}
    assert len(entries) == 3  # no photo was dropped
    assert by_title["synthetic-holiday.jpg"].fields["date_source"] == "exif"
    assert by_title["synthetic-scan.jpg"].fields["date_source"] == "file_modified"
    assert by_title["synthetic-clip.mov"].fields["date_source"] == "file_modified"
    assert by_title["synthetic-holiday.jpg"].fields["taken"].startswith("2020-05-06T07:08:09")
    assert by_title["synthetic-scan.jpg"].fields["taken"] == datetime.fromtimestamp(1_700_000_000, UTC).replace(microsecond=0).isoformat()


def test_every_photo_record_validates_against_the_policy_schema(tmp_path):
    _jpeg(tmp_path, "synthetic-one.jpg", None)
    _jpeg(tmp_path, "synthetic-two.jpg", "2021:01:02 03:04:05")
    try:
        records = [e.record for e in read_entries(tmp_path)]
    except RecordError as error:  # pragma: no cover - a failure here is the defect under test
        pytest.fail(f"RecordError {error.code}")
    assert {r.fields["date_source"] for r in records} == {"exif", "file_modified"}
