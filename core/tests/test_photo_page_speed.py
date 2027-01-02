"""PAGE-01 / PHO-03: a page request does not grow with work that was already done, while photos are indexed and looked at. Synthetic data."""

import random
from pathlib import Path

import atlas_photos
import pytest
from atlas_cache_box import activate, deactivate
from test_photo_agent import PHOTOS, _photo, world  # noqa: F401 - the shared fixture

from atlas_core import photo_index, photo_timeline


def test_the_pages_read_each_row_once_until_it_changes(world, monkeypatch):  # noqa: F811
    core, index = world.start()
    assert len(index.metadata_snapshot()) == 2 and index.shown() == []
    read = []
    real = photo_index._held
    monkeypatch.setattr(photo_index, "_held", lambda source_id, *rest: read.append(source_id) or real(source_id, *rest))
    assert len(index.metadata_snapshot()) == 2 and index.reading_items() == {} and read == []
    core._look_at_photos()
    assert index.shown() == [("mountain", 2), ("snow", 2)] and len(read) == 2 and len(index.reading_items()) == 2 and len(read) == 2
    (world.photos / "two.png").unlink()
    _photo(world.photos, "three.png", "green")
    index.request_scan()
    index.run()
    assert sorted(record.title for record in index.metadata_snapshot()) == ["one.png", "three.png"] and len(read) == 3
    assert index.shown() == [("mountain", 1), ("snow", 1)]
    index.purge()
    assert index.metadata_snapshot() == [] and index.shown() == []


def test_the_counts_are_read_from_indexes(world):  # noqa: F811
    _, index = world.start()
    for query in (
        "SELECT count(*), max(epoch) FROM photos",
        "SELECT count(*) FROM photos WHERE kind='photo'",
        "SELECT count(*) FROM photos WHERE kind='photo' AND instr(details, '\"looked\"')>0",
    ):
        assert all("COVERING INDEX" in row[-1] or "photos_looked" in row[-1] for row in index._conn.execute("EXPLAIN QUERY PLAN " + query))


def test_places_are_grouped_as_before_without_comparing_every_photo_with_every_group(monkeypatch):
    spread = random.Random(1)
    located = [(spread.uniform(-89, 89), spread.uniform(-180, 180), "2026-01-01T00:00:00+00:00", None) for _ in range(300)]
    located += [(52 + spread.random(), 4 + spread.random(), "2026-02-01T00:00:00+00:00", None) for _ in range(1500)]
    located += [(0.0, 179.99, None, "East"), (0.0, -179.99, None, None), (89.95, 0.0, None, "Pole"), (89.95, 180.0, None, None)]
    plain: list[list[float]] = []  # the rule itself: a photo joins the first group whose first photo is near enough
    for lat, lon, _taken, _place in sorted(located, key=lambda row: (row[0], row[1], row[2] or "", row[3] or "")):
        for group in plain:
            if photo_timeline._km_between(group[0], group[1], lat, lon) <= photo_timeline.PLACE_RADIUS_KM:
                group[2] += 1
                break
        else:
            plain.append([lat, lon, 1])
    compared = []
    real = photo_timeline._km_between
    monkeypatch.setattr(photo_timeline, "_km_between", lambda *at: compared.append(1) or real(*at))
    assert [row["photos"] for row in photo_timeline.place_groups(located)] == sorted((group[2] for group in plain), reverse=True)
    assert len(compared) < len(located) * 20


@pytest.fixture
def sealed():
    activate(b"k" * 32)
    yield
    deactivate()


def test_a_checkpoint_writes_only_what_was_read_and_a_whole_save_gathers_it(tmp_path: Path, sealed):
    atlas_photos.save_cache(tmp_path, {"a": {"ocr": []}}, {"a"})
    main = tmp_path / atlas_photos.CACHE_DIR / atlas_photos.CACHE_FILE
    before = main.read_bytes()
    atlas_photos.add_to_cache(tmp_path, {"b": {"ocr": ["words"]}})
    assert main.read_bytes() == before and atlas_photos.load_cache(tmp_path) == {"a": {"ocr": []}, "b": {"ocr": ["words"]}}
    assert not atlas_photos.cache_is_plain(tmp_path)
    atlas_photos.save_cache(tmp_path, atlas_photos.load_cache(tmp_path), {"b"})
    assert atlas_photos.load_cache(tmp_path) == {"b": {"ocr": ["words"]}} and list(main.parent.glob(atlas_photos.CACHE_PARTS)) == []


def test_the_saved_catalogue_is_opened_once_until_it_changes(tmp_path: Path, sealed, monkeypatch):
    _photo(tmp_path, "one.png", "blue")
    assert len(atlas_photos.catalogued(tmp_path).photos) == 1
    opened = []
    real = atlas_photos.cache_box.load_json
    monkeypatch.setattr(atlas_photos.cache_box, "load_json", lambda path, name: opened.append(name) or real(path, name))
    for _ in range(3):
        assert len(atlas_photos.saved_catalogue(tmp_path).photos) == 1
    assert opened.count("catalogue") <= 1
    _photo(tmp_path, "two.png", "red")
    atlas_photos.catalogued(tmp_path)
    assert len(atlas_photos.saved_catalogue(tmp_path).photos) == 2
    deactivate()
    assert atlas_photos.saved_catalogue(tmp_path).photos == []
