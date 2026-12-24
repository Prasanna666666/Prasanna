"""PRD-P10: the existing photo index of the earlier app is reused without changing it or the photos. SYNTHETIC catalogue only."""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
from pathlib import Path

import pytest
from aperture_fixture import MIGRATIONS, build

from atlas_core import legacy_vault as lpi

KEY = "ab" * 32
FULL = len(MIGRATIONS)
PHOTOS = {1: "trips/beach.jpg", 2: "trips/receipt.jpg", 3: "home/garden.heic"}


def legacy(drive: Path, version: int = FULL) -> Path:
    """A synthetic drive: originals under Photos/, the old catalogue under Aperture/data/."""
    source = drive / "Aperture" / "data" / "aperture.db"
    db = build(source, version)
    for item, rel in PHOTOS.items():
        original = drive / "Photos" / rel
        original.parent.mkdir(parents=True, exist_ok=True)
        original.write_bytes(f"synthetic media {item}".encode())
        db.execute(
            "INSERT INTO items(id, path, rel_path, kind, size, mtime, taken_at, camera, place, missing) VALUES (?,?,?,'image',?,?,?,?,?,?)",
            (item, str(original), rel, original.stat().st_size, 1.0, f"2024-0{item}-01 10:00:00", "Synthcam", "Bengaluru, India", int(item == 3)),
        )
    db.execute("INSERT INTO people(id, name, hidden) VALUES (1,'Asha',0), (2,'Hidden Person',1)")
    db.execute("INSERT INTO faces(item_id, emb, person_id) VALUES (1, x'00', 1), (1, x'00', 1), (2, x'00', 2)")
    db.execute("INSERT INTO fts(rowid, text) VALUES (2, 'total 18.40 receipt 4417')")
    if version >= 5:
        db.execute("INSERT INTO captions(item_id, caption, model, created) VALUES (1, 'a dog running on sand', 'synthetic', 1.0)")
    if version >= 8:
        db.execute("INSERT INTO photo_labels(item_id, label, score, source) VALUES (1,'dog',0.9,'vision'), (3,'flower',0.8,'vision'), (99,'orphan',1,'x')")
        db.execute("INSERT INTO photo_text(item_id, text, score) VALUES (2, 'CORNER CAFE', 0.9)")
    db.commit()
    db.close()
    return source


def snapshot(folder: Path) -> dict[str, tuple[str, int]]:
    return {str(p.relative_to(folder)): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) for p in folder.rglob("*") if p.is_file()}


def found(destination: Path, query: str) -> set[str]:
    return {hit["rel_path"] for hit in lpi.search_imported_photos(destination, KEY, query)["hits"]}


def test_inspection_reports_version_location_and_counts(tmp_path):
    source = legacy(tmp_path / "drive")
    seen = lpi.inspect_legacy_photo_index(source)
    assert seen.compatible and seen.reason == "" and seen.version == FULL and seen.location == source
    assert seen.counts["items"] == 3 and seen.counts["photo_labels"] == 3


def test_import_keeps_every_original_byte_and_answers_like_the_old_index(tmp_path):
    drive, destination = tmp_path / "drive", tmp_path / "atlas" / "photos.db"
    source = legacy(drive)
    before = snapshot(drive)
    report = lpi.import_legacy_photo_index(source, destination, KEY)
    assert snapshot(drive) == before and not list(source.parent.glob("*-*"))
    assert (report.version, report.photos, report.missing) == (FULL, 3, 1)
    assert report.imported == {"label": 2, "text": 1, "caption": 1, "search_text": 1, "person": 1}
    assert report.skipped == {"label": 1, "text": 0, "caption": 0, "search_text": 0, "person": 0}
    assert destination.read_bytes()[:15] != b"SQLite format 3" and list(destination.parent.iterdir()) == [destination]
    # the same synthetic questions put to the old catalogue directly
    old = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    questions = {
        "dog": "SELECT rel_path FROM items i JOIN photo_labels l ON l.item_id = i.id WHERE l.label = 'dog'",
        "4417": "SELECT rel_path FROM items i JOIN fts ON fts.rowid = i.id WHERE fts MATCH '\"4417\"'",
        "asha": "SELECT DISTINCT rel_path FROM items i JOIN faces f ON f.item_id = i.id JOIN people p ON p.id = f.person_id WHERE p.name = 'Asha'",
        "bengaluru": "SELECT rel_path FROM items WHERE place LIKE '%bengaluru%'",
    }
    for word, sql in questions.items():
        assert found(destination, word) == {row[0] for row in old.execute(sql)}, word
    old.close()
    assert found(destination, "corner CAFE") == {"trips/receipt.jpg"} and found(destination, "hidden") == set()
    capped = lpi.search_imported_photos(destination, KEY, "synthcam", limit=1)
    assert capped["total"] == 3 and len(capped["hits"]) == 1


@pytest.mark.parametrize("version", [1, 4, 5, 8])
def test_older_released_versions_are_read(tmp_path, version):
    source = legacy(tmp_path / "drive", version)
    destination = tmp_path / "photos.db"
    assert lpi.import_legacy_photo_index(source, destination, KEY).version == version
    assert found(destination, "4417") == {"trips/receipt.jpg"}


@pytest.mark.parametrize(
    ("damage", "code_words"),
    [
        (f"PRAGMA user_version={FULL + 1}", "schema version"),
        ("PRAGMA user_version=0", "not an Aperture"),
        ("DROP TABLE photo_labels", "photo_labels"),
        ("ALTER TABLE items RENAME TO other; CREATE VIEW items AS SELECT * FROM other", "not an Aperture"),
    ],
)
def test_an_incompatible_index_is_named_plainly_and_nothing_is_written(tmp_path, damage, code_words):
    source = legacy(tmp_path / "drive")
    db = sqlite3.connect(source)
    db.executescript(damage)
    db.close()
    before = snapshot(tmp_path)
    seen = lpi.inspect_legacy_photo_index(source)
    assert not seen.compatible and code_words in seen.reason and "were not changed" in seen.reason
    with pytest.raises(lpi.LegacyPhotoIndexError):
        lpi.import_legacy_photo_index(source, tmp_path / "atlas" / "photos.db", KEY)
    assert snapshot(tmp_path) == before


def test_unfinished_changes_and_a_file_that_is_no_database_are_refused(tmp_path):
    source = legacy(tmp_path / "drive")
    Path(f"{source}-wal").write_bytes(b"pending")
    assert "unfinished changes" in lpi.inspect_legacy_photo_index(source).reason
    other = tmp_path / "note.db"
    other.write_bytes(b"not a database at all" * 100)
    assert "SQLite" in lpi.inspect_legacy_photo_index(other).reason


def test_a_disconnected_drive_is_refused_the_earlier_import_still_answers_and_reconnecting_works(tmp_path):
    drive, away, destination = tmp_path / "drive", tmp_path / "unplugged", tmp_path / "photos.db"
    source = legacy(drive)
    lpi.import_legacy_photo_index(source, destination, KEY)
    shutil.move(drive, away)
    assert "drive connected" in lpi.inspect_legacy_photo_index(source).reason
    before = destination.read_bytes()
    with pytest.raises(lpi.LegacyPhotoIndexError, match="missing_source"):
        lpi.import_legacy_photo_index(source, destination, KEY)
    assert destination.read_bytes() == before and found(destination, "dog") == {"trips/beach.jpg"}
    shutil.move(away, drive)
    assert lpi.import_legacy_photo_index(source, destination, KEY).photos == 3


def test_a_failed_import_keeps_the_earlier_one(tmp_path, monkeypatch):
    source, destination = legacy(tmp_path / "drive"), tmp_path / "atlas" / "photos.db"
    lpi.import_legacy_photo_index(source, destination, KEY)
    before = destination.read_bytes()

    def fail(*_):
        raise lpi.LegacyPhotoIndexError("counts_differ", "synthetic")

    monkeypatch.setattr(lpi, "_reconcile", fail)
    with pytest.raises(lpi.LegacyPhotoIndexError, match="counts_differ"):
        lpi.import_legacy_photo_index(source, destination, KEY)
    assert destination.read_bytes() == before and list(destination.parent.iterdir()) == [destination]


def test_only_an_import_made_here_is_replaced_or_removed(tmp_path):
    source = legacy(tmp_path / "drive")
    stranger = tmp_path / "keep.db"
    stranger.write_bytes(b"the owner's own file")
    for action in (lambda: lpi.import_legacy_photo_index(source, stranger, KEY), lambda: lpi.remove_imported_photo_index(stranger, KEY)):
        with pytest.raises(lpi.LegacyPhotoIndexError, match="not_an_imported_index"):
            action()
    assert stranger.read_bytes() == b"the owner's own file"
    for unsafe in (source, source.parent / "new.db"):
        with pytest.raises(lpi.LegacyPhotoIndexError, match="unsafe_destination"):
            lpi.import_legacy_photo_index(source, unsafe, KEY)
    with pytest.raises(lpi.LegacyPhotoIndexError, match="key_required"):
        lpi.import_legacy_photo_index(source, tmp_path / "photos.db", "")
    destination = tmp_path / "photos.db"
    lpi.import_legacy_photo_index(source, destination, KEY)
    with pytest.raises(lpi.LegacyPhotoIndexError, match="not_an_imported_index"):
        lpi.search_imported_photos(destination, "cd" * 32, "dog")
    before = snapshot(tmp_path / "drive")
    lpi.remove_imported_photo_index(destination, KEY)
    assert not destination.exists() and snapshot(tmp_path / "drive") == before
