"""Portable exact-set recovery; fixture keys and source data never enter the receipt."""

from __future__ import annotations

import io
import json
import sqlite3

import pytest
from kit.db import connect

from atlas_core import legacy_set, legacy_vault, maintenance
from atlas_core.migration import MigrationError

PHRASE = "synthetic cohort recovery phrase"
OLD_KEY = "synthetic exact catalogue key"


def _sources(tmp_path):
    finance, library, images = [tmp_path / f"private-{kind}.sqlite" for kind in ("finance", "library", "images")]
    with connect(finance, OLD_KEY) as db:
        db.execute("CREATE TABLE transactions(id INTEGER PRIMARY KEY, amount_minor INTEGER)")
        db.execute("INSERT INTO transactions VALUES(1,100)")
    with sqlite3.connect(library) as db:
        db.execute("CREATE TABLE documents(sha256 TEXT, text TEXT, area TEXT)")
        db.execute("INSERT INTO documents VALUES('aaa','private library record','private collection')")
    with sqlite3.connect(images) as db:
        db.execute("CREATE TABLE items(path TEXT, size INTEGER)")
    return legacy_set.Catalogue(finance, OLD_KEY), legacy_set.Catalogue(library), legacy_set.Catalogue(images)


def _cli(args, stdin=""):
    def never(*_):
        pytest.fail("Offline custody never touches live account keys")

    out = io.StringIO()
    status = maintenance.run(args, stdin=io.StringIO(stdin), out=out, read_key=never, write_keys=never)
    return status, out.getvalue()


def test_catalogue_set_preserves_multiple_types_and_offline_keys_without_import_or_overwrite(tmp_path):
    sources = _sources(tmp_path)
    catalogue_paths = [str(x.path) for x in sources]
    original = [x.path.read_bytes() for x in sources]
    status, inventory = _cli(["preview-legacy-catalogue-set", *catalogue_paths], OLD_KEY + "\n\n\n")
    assert status == 0
    report = json.loads(inventory)
    assert [row["legacy_kind"] for row in report["catalogues"]] == ["finance", "library", "images"]
    assert report["inventories"][1]["known_tables"] == {"documents": 1}
    assert report["original_files_included"] is report["access_restored"] is False
    assert [row["source_key_preserved"] for row in report["catalogues"]] == [True, False, False]
    assert not any(token in inventory for token in ("private-", "private library", OLD_KEY))
    reviewed = report["review_sha256"]
    cohort = tmp_path / "replacement.atlasvaultset"
    create = ["seal-legacy-catalogue-set", str(cohort), reviewed, *catalogue_paths]
    status, result = _cli(create, PHRASE + "\n" + OLD_KEY + "\n\n\n")
    assert status == 0 and json.loads(result)["authenticated"] is True
    assert cohort.stat().st_mode & 0o077 == 0
    before = cohort.read_bytes()
    assert OLD_KEY.encode() not in before and b"private library record" not in before
    status, _ = _cli(create, PHRASE + "\n" + OLD_KEY + "\n\n\n")
    assert status == 1 and cohort.read_bytes() == before
    assert [x.path.read_bytes() for x in sources] == original
    selected = tmp_path / "recovered-finance.atlasvault"
    assert _cli(["recover-legacy-catalogue-set-member", str(cohort), reviewed, "1", str(selected)], PHRASE + "\n")[0] == 0
    output = tmp_path / "restored.sqlite"
    recovered = legacy_vault.recover_legacy_catalogue(selected, output, PHRASE, reviewed_digest=report["catalogues"][0]["database_sha256"])
    assert recovered["source_key_preserved"] is True and output.read_bytes() == original[0]
    with connect(output, OLD_KEY) as db:
        assert db.execute("SELECT amount_minor FROM transactions").fetchone()[0] == 100


def test_catalogue_set_refuses_changed_reordered_or_duplicate_selection(tmp_path):
    first, second, _ = _sources(tmp_path)
    sources = first, second
    reviewed = legacy_set.preview_catalogue_set(sources)["review_sha256"]
    cohort = tmp_path / "wrong.atlasvaultset"
    with pytest.raises(MigrationError, match="vault_set_changed"):
        legacy_set.seal_catalogue_set(tuple(reversed(sources)), cohort, PHRASE, reviewed=reviewed)
    duplicate = tmp_path / "copy.sqlite"
    duplicate.write_bytes(second.path.read_bytes())
    with pytest.raises(MigrationError, match="vault_set_duplicate_catalogue"):
        legacy_set.preview_catalogue_set((second, legacy_set.Catalogue(duplicate)))
    with sqlite3.connect(second.path) as db:
        db.execute("INSERT INTO documents VALUES('bbb','updated archive','owner area')")
    with pytest.raises(MigrationError, match="vault_set_changed"):
        legacy_set.seal_catalogue_set(sources, cohort, PHRASE, reviewed=reviewed)
    assert not cohort.exists()


@pytest.mark.parametrize("damage", ["trailing", "truncated", "header", "wrong_key", "same_count_changed"])
def test_failed_set_authentication_never_recovers_a_single_member(tmp_path, damage):
    sources = _sources(tmp_path)
    selected = sources[:2]
    reviewed = legacy_set.preview_catalogue_set(selected)["review_sha256"]
    cohort = tmp_path / "cohort.atlasvaultset"
    legacy_set.seal_catalogue_set(selected, cohort, PHRASE, reviewed=reviewed)
    data = cohort.read_bytes()
    phrase = PHRASE
    if damage == "trailing":
        cohort.write_bytes(data + b"x")
    elif damage == "truncated":
        cohort.write_bytes(data[:-1])
    elif damage == "header":
        cohort.write_bytes(b"X" + data[1:])
    elif damage == "wrong_key":
        phrase = PHRASE + " different"
    else:
        replacement = tmp_path / "other.atlasvaultset"
        alternative = sources[1:]
        alternate_review = legacy_set.preview_catalogue_set(alternative)["review_sha256"]
        legacy_set.seal_catalogue_set(alternative, replacement, PHRASE, reviewed=alternate_review)
        cohort.write_bytes(replacement.read_bytes())
    destination = tmp_path / "selected.atlasvault"
    with pytest.raises(MigrationError):
        legacy_set.recover_catalogue_set_member(cohort, phrase, 1, destination, reviewed=reviewed)
    assert not destination.exists()
    assert not list(tmp_path.glob(".atlas-vaultset-*"))


def test_cohort_refuses_symlinks_hardlinked_duplicates_and_oversize_before_reading_any_tables(tmp_path, monkeypatch):
    first, second, _ = _sources(tmp_path)
    alias = tmp_path / "alias.sqlite"
    alias.symlink_to(second.path)
    monkeypatch.setattr(legacy_set, "legacy_coverage", lambda *_: pytest.fail("unvalidated selection was read"))
    with pytest.raises(MigrationError, match="vault_set_invalid_selection"):
        legacy_set.preview_catalogue_set((first, legacy_set.Catalogue(alias)))
    alias.unlink()
    alias.hardlink_to(first.path)
    with pytest.raises(MigrationError, match="vault_set_duplicate_catalogue"):
        legacy_set.preview_catalogue_set((first, legacy_set.Catalogue(alias)))
    monkeypatch.setattr(legacy_set, "MAX_SET_BYTES", first.path.stat().st_size)
    with pytest.raises(MigrationError, match="vault_set_byte_limit"):
        legacy_set.preview_catalogue_set((first, second))


def test_full_cohort_recovery_publishes_all_encrypted_members_together(tmp_path):
    sources = _sources(tmp_path)
    review = legacy_set.preview_catalogue_set(sources)["review_sha256"]
    cohort = tmp_path / "cohort.atlasvaultset"
    legacy_set.seal_catalogue_set(sources, cohort, PHRASE, reviewed=review)
    destination = tmp_path / "new private folder"
    command = ["recover-legacy-catalogue-set-all", str(cohort), review, str(destination)]
    status, result = _cli(command, PHRASE + "\n")
    assert status == 0 and json.loads(result)["recovered_all"] is True
    assert {path.name for path in destination.iterdir()} == {"01.atlasvault", "02.atlasvault", "03.atlasvault"}
    assert destination.stat().st_mode & 0o077 == 0
    before = [path.read_bytes() for path in sorted(destination.iterdir())]
    assert _cli(command, PHRASE + "\n")[0] == 1
    assert before == [path.read_bytes() for path in sorted(destination.iterdir())]
    assert [legacy_vault.verify_legacy_vault(path, PHRASE)["legacy_kind"] for path in sorted(destination.iterdir())] == ["finance", "library", "images"]


def test_wrong_or_tampered_later_member_cannot_leak_an_earlier_recovered_copy(tmp_path, monkeypatch):
    sources = _sources(tmp_path)
    review = legacy_set.preview_catalogue_set(sources)["review_sha256"]
    cohort = tmp_path / "cohort.atlasvaultset"
    legacy_set.seal_catalogue_set(sources, cohort, PHRASE, reviewed=review)
    destination = tmp_path / "must not appear"
    old = cohort.read_bytes()
    cohort.write_bytes(old[:-1] + bytes((old[-1] ^ 1,)))
    with pytest.raises(MigrationError):
        legacy_set.recover_catalogue_set_all(cohort, PHRASE, destination, reviewed=review)
    assert not destination.exists() and not list(tmp_path.glob(".atlas-recovery-*"))
    cohort.write_bytes(old)

    original = legacy_set._same_review

    def changed(report, expected):
        original(report, expected)
        staged = next(tmp_path.glob(".atlas-recovery-*")) / "01.atlasvault"
        with staged.open("ab") as stream:
            stream.write(b"synthetic ciphertext change")

    monkeypatch.setattr(legacy_set, "_same_review", changed)
    with pytest.raises(MigrationError, match="recovery_folder_changed"):
        legacy_set.recover_catalogue_set_all(cohort, PHRASE, destination, reviewed=review)
    assert not destination.exists() and not list(tmp_path.glob(".atlas-recovery-*"))
