"""PRD-O02: the Finance and Health copies the website reads are sealed at rest; the website reads them as before, and only with its own key."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_cache_box
from atlas_local_records import ExportedRecords, load_export, open_exports

from atlas_core.finance_calc import MONEY_DOMAIN

ROW = {
    "record_id": "m1",
    "domain": MONEY_DOMAIN,
    "date": "2026-12-01",
    "title": "Synthetic bill",
    "fields": {"amount": "10.00", "currency": "EUR", "kind": "expense"},
}


@pytest.fixture(autouse=True)
def website_key():
    atlas_cache_box.activate(b"k" * 32)
    yield
    atlas_cache_box.deactivate()


def _sealed(folder: Path) -> Path:
    path = folder / "money.json"
    atlas_cache_box.save_json(path, path.name, [ROW])
    return path


def test_the_website_reads_a_sealed_export(tmp_path):
    path = _sealed(tmp_path)
    assert b"Synthetic bill" not in path.read_bytes()
    assert [record.title for record in load_export(tmp_path, MONEY_DOMAIN)] == ["Synthetic bill"]


def test_a_sealed_export_is_not_readable_without_the_key_or_under_another_name(tmp_path):
    path = _sealed(tmp_path)
    atlas_cache_box.activate(b"x" * 32)
    assert load_export(tmp_path, MONEY_DOMAIN) is None
    atlas_cache_box.deactivate()
    assert load_export(tmp_path, MONEY_DOMAIN) is None
    atlas_cache_box.activate(b"k" * 32)
    path.rename(tmp_path / "health.json")
    assert atlas_cache_box.load_json(tmp_path / "health.json", "health.json") is None


def test_earlier_plain_exports_of_both_domains_are_sealed_when_the_website_starts(tmp_path):
    money, health = tmp_path / "money.json", tmp_path / "health.json"
    money.write_text(json.dumps([ROW]), encoding="utf-8")
    health.write_text(json.dumps([{"title": "Synthetic reading"}]), encoding="utf-8")
    open_exports(tmp_path)
    assert b"Synthetic bill" not in money.read_bytes() and b"Synthetic reading" not in health.read_bytes()
    assert money.stat().st_mode & 0o777 == 0o600 and health.stat().st_mode & 0o777 == 0o600
    assert [record.record_id for record in load_export(tmp_path, MONEY_DOMAIN)] == ["m1"]


def test_without_the_key_an_earlier_export_is_left_as_it_is(tmp_path):
    path = tmp_path / "money.json"
    path.write_text(json.dumps([ROW]), encoding="utf-8")
    atlas_cache_box.deactivate()
    open_exports(tmp_path)
    assert json.loads(path.read_text(encoding="utf-8")) == [ROW]


def test_the_websites_answers_are_unchanged(tmp_path):
    _sealed(tmp_path)
    site = open_exports(tmp_path)
    assert isinstance(site, ExportedRecords)
    assert site.fetch("/v1/finance/summary") is None and site.fetch("/v1/health/summary") is None  # no Core grant: still not connected


def test_without_the_key_a_plain_earlier_export_is_not_read_and_the_page_is_not_connected(tmp_path):
    """PRD-O02: a plain copy is shown only when the website key is active; with the key locked the Finance page is not connected."""
    path = tmp_path / "money.json"
    path.write_text(json.dumps([ROW]), encoding="utf-8")
    atlas_cache_box.deactivate()
    assert load_export(tmp_path, MONEY_DOMAIN) is None
    assert open_exports(tmp_path).fetch("/v1/finance/summary") is None
    assert json.loads(path.read_text(encoding="utf-8")) == [ROW]  # left as it is for the next start with the key
