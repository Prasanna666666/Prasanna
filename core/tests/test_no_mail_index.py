"""The Core never retains a local mailbox or mail-attachment index."""

from types import SimpleNamespace

import pytest

from atlas_core.app import Core, _purge_legacy_mail_indexes
from atlas_core.rules import load_rules
from atlas_core.access import AllowAll
from atlas_core.mail import InMemoryMailbox, MailIndex


def test_startup_migration_removes_legacy_mail_and_attachment_database_files(tmp_path):
    rules = load_rules()
    expected = []
    for source in (rules.mail_index_source, rules.attachment_type):
        for name in (source, f"own-{source}"):
            database = tmp_path / f"{name}.db"
            for path in (database, tmp_path / f"{database.name}-wal", tmp_path / f"{database.name}-shm"):
                path.write_text("legacy index", encoding="utf-8")
                expected.append(path)
    _purge_legacy_mail_indexes(tmp_path)
    assert all(not path.exists() for path in expected)


def test_startup_migration_leaves_document_and_photo_indexes_alone(tmp_path):
    documents = tmp_path / "documents.db"
    photos = tmp_path / "photos.db"
    documents.write_text("document index", encoding="utf-8")
    photos.write_text("photo index", encoding="utf-8")
    _purge_legacy_mail_indexes(tmp_path)
    assert documents.read_text(encoding="utf-8") == "document index"
    assert photos.read_text(encoding="utf-8") == "photo index"
def test_core_index_builder_skips_mail_sources_even_if_the_host_still_supplies_them(tmp_path):
    rules = load_rules()
    for source in (rules.mail_index_source, rules.attachment_type):
        (tmp_path / f"{source}.db").write_text("legacy index", encoding="utf-8")
    core = Core.__new__(Core)
    core.access = None
    config = SimpleNamespace(
        data_dir=tmp_path,
        documents=None,
        photos=None,
        records={source: (object(), "key") for source in (rules.mail_index_source, rules.attachment_type)},
        search_own_records=False,
    )
    assert core._build_indexes(config) == {}
    assert not (tmp_path / f"{rules.mail_index_source}.db").exists()
    assert not (tmp_path / f"{rules.attachment_type}.db").exists()


def test_mail_and_attachment_sources_are_rejected_by_the_generic_index_constructor(tmp_path):
    rules = load_rules()
    for source in (rules.mail_index_source, rules.attachment_type):
        with pytest.raises(ValueError, match="provider_mail_is_live_only"):
            MailIndex(tmp_path / f"{source}.db", "key", InMemoryMailbox(), source, access=AllowAll())
