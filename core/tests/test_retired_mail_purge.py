"""An upgraded installation loses the removed mail index and attachment text, and nothing else. Synthetic files only."""

from __future__ import annotations

from types import SimpleNamespace

from atlas_core.app import Core
from atlas_core.storage import purge_retired

_RETIRED = ("mail.db", "mail.db-wal", "mail.db-shm", "mail.db-journal")


def _installation(root):
    data = root / "data"
    data.mkdir()
    for name in (*_RETIRED, "documents.db", "mail-checks.keep", "core-mail-checks.sealed"):
        (data / name).write_bytes(b"synthetic")
    (data / "mail-attachments" / "deep").mkdir(parents=True)
    (data / "mail-attachments" / "deep" / "text").write_bytes(b"synthetic")
    return data


def test_the_core_removes_only_the_retired_mail_data(tmp_path):
    data = _installation(tmp_path)

    Core._purge_retired_mail(SimpleNamespace(indexes={}), SimpleNamespace(data_dir=data))

    assert sorted(path.name for path in data.iterdir()) == ["core-mail-checks.sealed", "documents.db", "mail-checks.keep"]


def test_a_configured_local_mail_adapter_keeps_its_files(tmp_path):
    data = _installation(tmp_path)

    Core._purge_retired_mail(SimpleNamespace(indexes={"mail": object()}), SimpleNamespace(data_dir=data))

    assert (data / "mail.db").exists() and (data / "mail-attachments").is_dir()


def test_links_are_never_followed_and_drafts_stay(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "kept").write_bytes(b"synthetic")
    docs = tmp_path / "docs"
    (docs / ".atlas-drafts").mkdir(parents=True)
    (docs / ".atlas-attachment-text").symlink_to(outside, target_is_directory=True)
    (docs / "mail.db").symlink_to(outside / "kept")

    assert purge_retired(docs, files=("mail.db",), directories=(".atlas-attachment-text",)) == []
    assert (outside / "kept").exists() and (docs / "mail.db").is_symlink() and (docs / ".atlas-attachment-text").is_symlink()
    assert (docs / ".atlas-drafts").is_dir()

    (docs / ".atlas-attachment-text").unlink()
    (docs / ".atlas-attachment-text").mkdir()
    (docs / ".atlas-attachment-text" / "link").symlink_to(outside, target_is_directory=True)
    assert purge_retired(docs, directories=(".atlas-attachment-text",)) == []
    assert not (docs / ".atlas-attachment-text").exists() and (outside / "kept").exists()
