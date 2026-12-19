"""Portable exact-set recovery; fixture keys and source data never enter the receipt."""

from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path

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


def test_released_finance_library_and_aperture_schemas_round_trip_all_original_catalogues(tmp_path):
    root = Path(__file__).resolve().parents[2]
    fixtures = {
        "finance": root / "finance/tests/fixtures/release-5f7fa48.sql",
        "library": root / "library/tests/fixtures/release-573d04f.sql",
        "aperture": root / "images/tests/fixtures/release-aperture-5d3ddb5.sql",
    }
    sources = []
    before = {}
    for kind, seed in fixtures.items():
        source = tmp_path / f"synthetic-release-{kind}.sqlite"
        with sqlite3.connect(source) as db:
            db.executescript(seed.read_text())
        sources.append(legacy_set.Catalogue(source))
        before[kind] = source.read_bytes()
    selection = tuple(sources)
    preview = legacy_set.preview_catalogue_set(selection)
    assert [row["legacy_kind"] for row in preview["catalogues"]] == list(fixtures)
    assert [
        set(row["known_tables"]).issuperset(required)
        for row, required in zip(
            preview["inventories"],
            ({"transactions", "finance_docs"}, {"documents", "cases"}, {"items", "flags"}),
            strict=True,
        )
    ] == [True, True, True]
    cohort = tmp_path / "synthetic-old-releases.atlasvaultset"
    review = preview["review_sha256"]
    assert legacy_set.seal_catalogue_set(selection, cohort, PHRASE, reviewed=review)["authenticated"] is True
    for position, kind in enumerate(fixtures, 1):
        vault = tmp_path / f"checked-{kind}.atlasvault"
        recovered = tmp_path / f"new-{kind}.sqlite"
        assert legacy_set.recover_catalogue_set_member(cohort, PHRASE, position, vault, reviewed=review)["selected_position"] == position
        assert legacy_vault.recover_legacy_catalogue(vault, recovered, PHRASE)["legacy_kind"] == kind
        assert recovered.read_bytes() == before[kind] == sources[position - 1].path.read_bytes()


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


def test_rehearsal_reports_mapping_coverage_without_leaking_trip_keys_or_writing_an_import(tmp_path):
    root = Path(__file__).resolve().parents[2]
    finance, library, images = [tmp_path / f"synthetic-{kind}.sqlite" for kind in ("finance", "library", "images")]
    with sqlite3.connect(finance) as db:
        db.executescript((root / "finance/tests/fixtures/release-5f7fa48.sql").read_text())
    with sqlite3.connect(library) as db:
        db.execute("CREATE TABLE documents(sha256 TEXT, text TEXT, area TEXT)")
        db.execute("CREATE TABLE trip_items(id INTEGER PRIMARY KEY, trip TEXT, section TEXT, text TEXT, done INTEGER, pos INTEGER)")
        db.executemany(
            "INSERT INTO trip_items VALUES(?,?,?,?,?,?)",
            [
                (1, "1234567890abcdef", "Health", "A sensitive item name", 0, 0),
                (2, "1234567890abcdee", "Docs", "A malformed record", 2, 0),
                (3, "unknown identity", "Docs", "No exact travel match", 0, 0),
            ],
        )
    with sqlite3.connect(images) as db:
        db.execute("CREATE TABLE items(path TEXT, size INTEGER)")
    sources = tuple(map(legacy_set.Catalogue, (finance, library, images)))
    exact = [entry.path.read_bytes() for entry in sources]
    preview = legacy_set.preview_catalogue_set(sources)
    code, line = _cli(["rehearse-legacy-catalogue-set", preview["review_sha256"], *[str(x.path) for x in sources]], "\n\n\n")
    assert code == 0
    rehearsal = json.loads(line)
    plans = rehearsal["migration_routes"]
    assert plans[0]["route"] == "finance_reconciliation" and plans[0]["mapped_rows"] >= 0
    assert plans[1] == {
        "position": 2,
        "route": "exact_trip_checklists",
        "compatible_checklists": 1,
        "source_only_checklists": 1,
        "unassigned_rows": 1,
        "assessed_rows": 3,
        "coverage": "complete",
        "case_coverage": "unavailable",
    }
    assert plans[2]["route"] == "encrypted_custody_and_checked_original_recovery"
    assert rehearsal["migration_performed"] is False
    assert not any(secret in line for secret in ("1234567890abcdef", "A sensitive item name", "unknown identity"))
    assert [entry.path.read_bytes() for entry in sources] == exact


def test_migration_acceptance_inventories_rehearses_backs_up_restores_and_reconciles_four_source_kinds(tmp_path):
    import hashlib
    from zipfile import ZipFile

    from conftest import KEY
    from test_legacy_vault import _sealed_library_case
    from test_migration import legacy

    from atlas_core.migration import migrate, retire_original
    from atlas_core.recordstore import RecordStore, StoredRecords

    folders = [tmp_path / name for name in ("fi", "li", "im", "ap")]
    for folder in folders:
        folder.mkdir(mode=0o700)
    finance = legacy(folders[0] / "finance.sqlite")
    with sqlite3.connect(finance) as db:
        db.execute("CREATE TABLE finance_docs(sha256 TEXT PRIMARY KEY,title TEXT,doc_date TEXT,total_minor INTEGER,vat_minor INTEGER)")
        db.execute("INSERT INTO finance_docs VALUES(?, 'Synthetic archived data', NULL, NULL, NULL)", ("a" * 64,))
    library, _, _, originals = _sealed_library_case(folders[1])
    root = Path(__file__).resolve().parents[2]
    media = []
    for folder, kind in zip(folders[2:], ("images", "aperture"), strict=True):
        photo = folder / "test.jpg"
        photo.write_bytes(b"synthetic " + kind.encode())
        database = folder / f"{kind}.sqlite"
        with sqlite3.connect(database) as db:
            if kind == "aperture":
                db.executescript((root / "images/tests/fixtures/release-aperture-5d3ddb5.sql").read_text())
                db.execute("DELETE FROM items")
            else:
                db.execute(
                    "CREATE TABLE items(id INTEGER PRIMARY KEY,path TEXT UNIQUE,kind TEXT,size INTEGER,sha256 TEXT,width INTEGER,height INTEGER,taken_at REAL,taken_exif TEXT)"
                )
            db.execute(
                "INSERT INTO items(path,kind,size,sha256,width,height,taken_at,taken_exif) VALUES(?,?,?,?,?,?,?,?)",
                (
                    "/unused/old/location",
                    "image",
                    photo.stat().st_size,
                    hashlib.sha256(photo.read_bytes()).hexdigest(),
                    24,
                    32,
                    None,
                    0,
                ),
            )
        media.append((database, photo))
    sources = tuple(map(legacy_set.Catalogue, (finance, library, media[0][0], media[1][0])))
    original = [row.path.read_bytes() for row in sources]
    inventory = legacy_set.preview_catalogue_set(sources)
    assert [row["legacy_kind"] for row in inventory["catalogues"]] == ["finance", "library", "images", "aperture"]
    assert [row["database_sha256"] for row in inventory["catalogues"]] == [hashlib.sha256(raw).hexdigest() for raw in original]
    digest = inventory["review_sha256"]
    rehearsal = legacy_set.rehearse_catalogue_migration(sources, reviewed=digest)
    assert rehearsal["migration_routes"][0]["mapping_reconciled"] is True and rehearsal["migration_performed"] is False
    reports = rehearsal["migration_routes"]
    assert reports[1]["verified_case_references"] == 3 and reports[1]["source_only_case_rows"] == 0
    assert [(row["uniquely_matched_photo_rows"], row["source_only_item_rows"]) for row in reports[2:]] == [(1, 0), (1, 0)]
    cohort = tmp_path / "cohort.atlasvaultset"
    legacy_set.seal_catalogue_set(sources, cohort, PHRASE, reviewed=digest)
    restored = tmp_path / "reviewed encrypted catalogues"
    legacy_set.recover_catalogue_set_all(cohort, PHRASE, restored, reviewed=digest)
    for index, row in enumerate(inventory["catalogues"], 1):
        vault = restored / f"{index:02}.atlasvault"
        receipt = legacy_vault.verify_legacy_vault(vault, PHRASE)
        assert receipt["database_sha256"] == row["database_sha256"] and receipt["database_bytes"] == row["database_bytes"]
    copied_finance = tmp_path / "copied-finance.sqlite"
    legacy_vault.recover_legacy_catalogue(restored / "01.atlasvault", copied_finance, PHRASE)
    store = RecordStore(tmp_path / "destination.sqlite", KEY + "m", frozenset({"finance"}))
    try:
        sink = StoredRecords(store, "finance")
        receipt = migrate(copied_finance, sink)
        assert receipt.ok and receipt.unmigrated_document_rows == 0
        record = sink.records["legacy-doc-" + "a" * 64]
        assert record.date == "" and "amount" not in record.fields
    finally:
        store.close()
    lib = restored / "02.atlasvault"
    lib_digest = inventory["catalogues"][1]["database_sha256"]
    planned = legacy_vault.check_vault_case_originals(lib, PHRASE, lib_digest, 7, originals[:2])
    case = tmp_path / "Migrated library case.zip"
    assert (
        legacy_vault.recover_vault_case_originals(
            lib, PHRASE, 7, originals[:2], case, reviewed_database=lib_digest, reviewed_files=planned["review_sha256"], as_folder=False
        )
        == 2
    )
    with ZipFile(case) as package:
        assert [package.read(name) for name in package.namelist()] == [photo.read_bytes() for photo in originals[:2]]
    for index, (_, photo) in enumerate(media, 3):
        vault = restored / f"{index:02}.atlasvault"
        reviewed = inventory["catalogues"][index - 1]["database_sha256"]
        planned = legacy_vault.check_vault_originals(vault, PHRASE, reviewed, (photo,))
        destination = tmp_path / f"Migrated private photos {index}"
        assert (
            legacy_vault.recover_vault_photo_bundle(
                vault, PHRASE, (photo,), destination, reviewed_database=reviewed, reviewed_files=planned["review_sha256"], as_folder=True
            )
            == 1
        )
        assert (destination / "001-test.jpg").read_bytes() == photo.read_bytes()
        metadata = (destination / "atlas-legacy-photo-metadata.json").read_bytes()
        assert b"/unused/old/location" not in metadata and b'"height": 32' in metadata
    for row in sources:
        with pytest.raises(MigrationError, match="retirement_is_a_separate_approved_action"):
            retire_original(row.path, approval={"synthetic": True})
    assert [row.path.read_bytes() for row in sources] == original
