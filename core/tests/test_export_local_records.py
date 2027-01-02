"""The Mac export of Finance and Health records to sealed local files (scripts/export_local_records.py; SCR-03, SCR-04 in docs/REQUIREMENTS.md). Synthetic records and fake stores only: the Keychain is not touched."""

import importlib.util
import json
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "core" / "src"))
sys.path.insert(0, str(ROOT / "core" / "tools"))

import atlas_cache_box  # noqa: E402

spec = importlib.util.spec_from_file_location("export_local_records", ROOT / "scripts" / "export_local_records.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


@pytest.fixture(autouse=True)
def website_key():
    atlas_cache_box.activate(b"k" * 32)  # a synthetic key: the Keychain is not touched
    yield
    atlas_cache_box.deactivate()


def opened(path):
    return atlas_cache_box.load_json(path, path.name)


class FakeRecord:
    def __init__(self, record_id, domain, date, title, fields):
        self.record_id, self.domain, self.date, self.title, self.fields = record_id, domain, date, title, fields


class FakeSource:
    def __init__(self, records):
        self._records = records

    def records(self):
        return self._records


def fake_stores(closed):
    def open_stores(data_dir, keys):
        money = FakeSource({"m1": FakeRecord("m1", "finance", "2026-12-01", "Synthetic bill", {"amount": "10.00"})})
        health = FakeSource({"h1": FakeRecord("h1", "health", "2026-12-02", "Synthetic reading", {"value": "1"})})
        return {module.MONEY_DOMAIN: (money, "k"), module.HEALTH_DOMAIN: (health, "k")}, (lambda: closed.append(True),)

    return open_stores


def run(tmp_path, **kwargs):
    closed = []
    return module.export(tmp_path, read_keys=lambda _: {}, open_stores=fake_stores(closed), **kwargs), closed


def test_the_exports_hold_the_records_and_the_stores_are_closed(tmp_path):
    counts, closed = run(tmp_path)
    assert counts == {module.MONEY_DOMAIN: 1, module.HEALTH_DOMAIN: 1}
    rows = opened(tmp_path / "plain-records" / "money.json")
    assert rows[0]["title"] == "Synthetic bill" and rows[0]["fields"] == {"amount": "10.00"}
    assert closed == [True]


def test_the_export_files_are_owner_only(tmp_path):
    run(tmp_path)
    mode = stat.S_IMODE((tmp_path / "plain-records" / "health.json").stat().st_mode)
    assert mode == 0o600


def test_an_earlier_export_is_not_overwritten_without_replace(tmp_path):
    run(tmp_path)
    with pytest.raises(SystemExit):
        run(tmp_path)
    run(tmp_path, replace=True)


def test_the_encrypted_stores_are_not_touched(tmp_path):
    """The export only reads: it creates nothing in the data folder except plain-records/."""
    (tmp_path / "money-records.db").write_bytes(b"synthetic encrypted bytes")
    run(tmp_path)
    assert (tmp_path / "money-records.db").read_bytes() == b"synthetic encrypted bytes"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["money-records.db", "plain-records"]


def test_a_symlink_where_the_old_temporary_file_was_is_never_written_through(tmp_path):
    """Synthetic sentinel: a link at the old predictable temporary path must not receive the records."""
    out = tmp_path / "plain-records"
    out.mkdir()
    sentinel = tmp_path / "sentinel.txt"
    sentinel.write_text("synthetic sentinel", encoding="utf-8")
    (out / "money.json.tmp").symlink_to(sentinel)
    (out / "health.json.tmp").symlink_to(sentinel)
    run(tmp_path)
    assert sentinel.read_text(encoding="utf-8") == "synthetic sentinel"
    assert (out / "money.json.tmp").is_symlink()  # an unrelated node is left alone
    assert opened(out / "money.json")[0]["title"] == "Synthetic bill"


def test_an_existing_permissive_temporary_file_is_not_reused_and_the_export_is_owner_only(tmp_path):
    out = tmp_path / "plain-records"
    out.mkdir()
    leftover = out / "money.json.tmp"
    leftover.write_text("old synthetic leftover", encoding="utf-8")
    leftover.chmod(0o644)
    run(tmp_path)
    assert stat.S_IMODE((out / "money.json").stat().st_mode) == 0o600
    assert stat.S_IMODE((out / "health.json").stat().st_mode) == 0o600
    assert leftover.read_text(encoding="utf-8") == "old synthetic leftover"  # not touched


def test_a_link_in_place_of_the_export_folder_is_refused(tmp_path):
    real = tmp_path / "elsewhere"
    real.mkdir()
    (tmp_path / "plain-records").symlink_to(real, target_is_directory=True)
    with pytest.raises(SystemExit):
        run(tmp_path)
    assert list(real.iterdir()) == []


def test_a_destination_created_after_the_check_is_never_overwritten_without_replace(tmp_path):
    """Synthetic race: the destination appears after the initial absence check and before the write."""
    target = tmp_path / "plain-records" / "money.json"

    def read_keys_creating_destination(_):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("synthetic earlier export", encoding="utf-8")
        return {}

    closed = []
    with pytest.raises(SystemExit):
        module.export(tmp_path, read_keys=read_keys_creating_destination, open_stores=fake_stores(closed))
    assert target.read_text(encoding="utf-8") == "synthetic earlier export"
    assert not [p for p in target.parent.iterdir() if p.name.endswith(".tmp")]


def test_replace_still_overwrites_the_destination(tmp_path):
    target = tmp_path / "plain-records" / "money.json"
    target.parent.mkdir(parents=True)
    target.write_text("old synthetic export", encoding="utf-8")
    run(tmp_path, replace=True)
    assert opened(target)[0]["title"] == "Synthetic bill"


def test_no_record_text_is_written_in_clear(tmp_path):
    run(tmp_path)
    for name, title in (("money.json", b"Synthetic bill"), ("health.json", b"Synthetic reading")):
        blob = (tmp_path / "plain-records" / name).read_bytes()
        assert title not in blob and b"amount" not in blob and b"m1" not in blob.split(b'"ct"')[0]


def test_without_the_website_key_nothing_is_exported_and_no_store_is_opened(tmp_path):
    atlas_cache_box.deactivate()
    closed = []
    with pytest.raises(SystemExit):
        module.export(tmp_path, read_keys=lambda _: pytest.fail("keys read"), open_stores=fake_stores(closed))
    assert not (tmp_path / "plain-records").exists() and closed == []


def test_an_earlier_plain_copy_is_sealed_in_place_even_when_the_rerun_is_refused(tmp_path):
    # PRD-O02: a plain copy from an earlier export is sealed on the next run, before the refusal that asks for --replace.
    out = tmp_path / "plain-records"
    out.mkdir()
    (out / "money.json").write_text(json.dumps([{"title": "Synthetic bill"}]), encoding="utf-8")
    report: list[str] = []
    with pytest.raises(SystemExit):
        module.export(tmp_path, read_keys=lambda _: {}, open_stores=fake_stores([]), report=report)
    sealed = out / "money.json"
    assert b"Synthetic bill" not in sealed.read_bytes()
    assert stat.S_IMODE(sealed.stat().st_mode) == 0o600
    assert report == ["money.json: earlier plain copy sealed in place"]
    assert opened(sealed)[0]["title"] == "Synthetic bill"


def test_a_first_export_reports_no_sealed_copies(tmp_path):
    report: list[str] = []
    module.export(tmp_path, read_keys=lambda _: {}, open_stores=fake_stores([]), report=report)
    assert report == []


def test_a_sealed_copy_is_not_sealed_twice(tmp_path):
    run(tmp_path)
    report: list[str] = []
    with pytest.raises(SystemExit):
        module.export(tmp_path, read_keys=lambda _: {}, open_stores=fake_stores([]), report=report)
    assert report == []
