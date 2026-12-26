"""Photos in a folder, for the local website (tools/atlas_photos.py). Synthetic images only."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from atlas_photos import search

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402


@pytest.fixture(autouse=True)
def sealed_cache():
    # SEC-06: the cache is sealed; these tests run with a synthetic key (never a real one).
    import atlas_cache_box

    atlas_cache_box.activate(bytes(range(32)))
    yield
    atlas_cache_box.deactivate()


def make_photo(path: Path, exif_date: str | None = None, fmt: str = "JPEG") -> None:
    image = Image.new("RGB", (8, 8), (200, 30, 30))
    if exif_date:
        exif = Image.Exif()
        exif[36867] = exif_date  # DateTimeOriginal
        image.save(path, fmt, exif=exif.tobytes())
    else:
        image.save(path, fmt)


@pytest.fixture
def photos(tmp_path):
    make_photo(tmp_path / "beach_holiday.jpg", exif_date="2025:07:14 10:00:00")
    make_photo(tmp_path / "school_play.png", fmt="PNG")
    (tmp_path / "scan.webp").write_bytes(b"not really an image")
    (tmp_path / ".hidden.jpg").write_bytes(b"")
    os.utime(tmp_path / "school_play.png", (1735689600, 1735689600))  # 2025-01-01 UTC
    return tmp_path


def names(result):
    return [p.file for p in result.photos]


def _clip_model_present() -> bool:
    """True only when the CLIP model files are really on disk (not a pointer, not a partial download). Tests never download a model."""
    import glob

    found = glob.glob("/tmp/fastembed_cache/models--Qdrant--clip-ViT-B-32-*/snapshots/*/model.onnx") + glob.glob(
        os.path.join(os.environ.get("FASTEMBED_CACHE_PATH", ""), "models--Qdrant--clip-ViT-B-32-*/snapshots/*/model.onnx")
    )
    return any(os.path.isfile(p) and os.path.getsize(os.path.realpath(p)) > 1_000_000 for p in found)


CLIP_SKIP = "CLIP model files are not in the local cache; these tests do not download models (their result is the same on every run)"


def test_all_photos_are_listed_newest_first_with_kind_and_date_source(photos):
    result = search(photos)
    assert names(result) == ["beach_holiday.jpg", "school_play.png"]
    beach = result.photos[0]
    assert (beach.taken, beach.source, beach.kind) == ("2025-07-14T10:00:00+00:00", "exif", "jpeg")
    assert result.photos[1].source == "file" and result.photos[1].kind == "png"


def test_name_search_is_case_insensitive_and_needs_every_word(photos):
    assert names(search(photos, "BEACH holiday")) == ["beach_holiday.jpg"]
    assert names(search(photos, "beach school")) == []


def test_date_and_kind_filters(photos):
    assert names(search(photos, since="2025-07-01")) == ["beach_holiday.jpg"]
    assert names(search(photos, until="2025-06-30")) == ["school_play.png"]
    assert names(search(photos, kind="png")) == ["school_play.png"]


def test_a_damaged_image_is_reported_not_listed(photos):
    result = search(photos)
    assert "scan.webp" in result.unreadable and "scan.webp" not in names(result)
    assert result.state == "partial"


def test_hidden_files_are_ignored_and_long_queries_refused(photos):
    assert ".hidden.jpg" not in names(search(photos))
    from atlas_query import QueryError

    with pytest.raises(QueryError, match="longer than"):
        search(photos, "x" * 301)


def test_a_photo_is_never_read_back_as_text_and_nothing_is_stored(photos, tmp_path):
    before = sorted(p.name for p in photos.iterdir())
    search(photos, "beach")
    assert sorted(p.name for p in photos.iterdir()) == before  # no cache or index written beside the photos


def test_albums_group_by_folder_and_duplicates_by_bytes(tmp_path):
    from atlas_photos import albums, duplicates

    Image.new("RGB", (8, 8), (10, 200, 10)).save(tmp_path / "top.jpg", "JPEG")  # a different picture
    (tmp_path / "trip").mkdir()
    make_photo(tmp_path / "trip" / "a.jpg")
    (tmp_path / "trip" / "copy_of_a.jpg").write_bytes((tmp_path / "trip" / "a.jpg").read_bytes())
    result = search(tmp_path)
    grouped = albums(result.photos)
    assert sorted(grouped) == ["", "trip"] and len(grouped["trip"]) == 2
    assert duplicates(result.photos) == [["trip/a.jpg", "trip/copy_of_a.jpg"]]


def test_thumbnails_are_small_jpegs_and_only_for_photos_inside_the_folder(tmp_path):
    from atlas_photos import thumbnail

    make_photo(tmp_path / "big.png", fmt="PNG")
    (tmp_path / "big.png").write_bytes((tmp_path / "big.png").read_bytes())
    data = thumbnail(tmp_path, "big.png")
    assert data[:2] == b"\xff\xd8"  # a JPEG
    with Image.open(__import__("io").BytesIO(data)) as thumb:
        assert max(thumb.size) <= 240
    (tmp_path.parent / "outside.jpg").write_bytes(b"x")
    for bad in ("../outside.jpg", "/etc/passwd", "missing.jpg", "big.png/../../outside.jpg"):
        with pytest.raises((ValueError, OSError)):
            thumbnail(tmp_path, bad)


def test_text_written_inside_a_picture_is_found_and_nothing_else_is(tmp_path):
    pytest.importorskip("rapidocr_onnxruntime")
    from PIL import ImageDraw, ImageFont

    sign = Image.new("RGB", (900, 200), "white")
    ImageDraw.Draw(sign).text((20, 60), "Boiler service 14 March", fill="black", font=ImageFont.load_default(size=48))
    sign.save(tmp_path / "receipt.png")
    make_photo(tmp_path / "plain.jpg")
    from atlas_photos import fast_text_search

    assert [p.file for p in fast_text_search(tmp_path, "boiler service")] == ["receipt.png"]
    assert [p.file for p in fast_text_search(tmp_path, "boiler OR plain")] == ["receipt.png"]
    assert fast_text_search(tmp_path, "dentist") == []


def test_content_search_ranks_a_red_picture_above_a_blue_one_for_red(tmp_path):
    pytest.importorskip("fastembed")
    if not _clip_model_present():
        pytest.skip(CLIP_SKIP)
    from atlas_photos import content_search

    try:
        from atlas_photos import _clip_image, _clip_text

        _clip_image()
        _clip_text()
    except Exception as error:
        pytest.skip(f"CLIP model not downloaded in this environment ({type(error).__name__})")

    Image.new("RGB", (224, 224), (230, 20, 20)).save(tmp_path / "red_square.png")
    Image.new("RGB", (224, 224), (20, 40, 230)).save(tmp_path / "blue_square.png")
    ranked = content_search(tmp_path, "a red picture")
    assert next(name for name, _ in ranked) == "red_square.png"
    assert all(isinstance(score, float) for _, score in ranked)


def test_the_saved_cache_is_reused_and_pruned_when_a_photo_is_deleted(tmp_path, monkeypatch):
    import atlas_photos as ap

    for i in range(3):
        Image.new("RGB", (8, 8), (i * 80, 10, 10)).save(tmp_path / f"c{i}.png")
    calls = []

    class Fake:
        def embed(self, paths):
            calls.extend(paths)
            return [[1.0, 0.0] for _ in paths]

    class FakeText:
        def embed(self, queries):
            return [[1.0, 0.0] for _ in queries]

    monkeypatch.setattr(ap, "_clip_image", Fake)
    monkeypatch.setattr(ap, "_clip_text", FakeText)
    ap.fast_content_search(tmp_path, "red", save=True)
    assert len(calls) == 3
    ap.fast_content_search(tmp_path, "red", save=True)
    assert len(calls) == 3  # second search reuses the saved numbers
    (tmp_path / "c0.png").unlink()
    ap.fast_content_search(tmp_path, "red", save=True)
    assert len(ap.load_cache(tmp_path)) == 2  # the deleted photo's saved data is gone
    assert not any(p.name.startswith(".") for p in tmp_path.glob("c*"))


def test_complex_text_queries_phrases_exclusions_and_whole_words():
    from atlas_photos import matches

    assert matches("boiler service", "Boiler service 14 March")  # every word, any order
    assert not matches('"boiler service"', "boiler 14 service")  # the quoted phrase must appear as written
    assert matches('"boiler service"', "Boiler service 14 March")
    assert not matches("boiler -gas", "boiler gas")  # an excluded word rules the line out
    assert matches("boiler -gas", "boiler oil")
    assert matches('"exact phrase" -x', "exact phrase here")  # -x excludes the word x, not the letters inside "exact"
    assert matches("beach holiday", "beach_holiday.jpg")  # file names split at punctuation
    assert not matches("serv", "service")  # whole words: a fragment is not a match


def test_place_comes_from_the_gps_tag_offline_and_can_be_searched(tmp_path):
    pytest.importorskip("geonamescache")
    from atlas_photos import search

    exif = Image.Exif()
    exif[0x8825] = {1: "N", 2: (52.0, 22.0, 3.6), 3: "E", 4: (4.0, 54.0, 15.6)}
    Image.new("RGB", (8, 8), (1, 2, 3)).save(tmp_path / "canal.jpg", "JPEG", exif=exif.tobytes())
    make_photo(tmp_path / "no_gps.jpg")
    places = {p.file: p.place for p in search(tmp_path).photos}
    assert places["canal.jpg"].startswith("Amsterdam") and places["no_gps.jpg"] == ""
    assert [p.file for p in search(tmp_path, place_query="amsterdam").photos] == ["canal.jpg"]
    assert search(tmp_path, place_query="paris").photos == []


def test_events_group_by_day_and_place(tmp_path):
    from atlas_photos import Photo, events

    photos = [
        Photo("a.jpg", "2025-07-14T10:00:00+00:00", "exif", "jpeg", 1, "", "Amsterdam, NL", "x"),
        Photo("b.jpg", "2025-07-14T15:00:00+00:00", "exif", "jpeg", 1, "", "Amsterdam, NL", "y"),
        Photo("c.jpg", "2025-07-15T09:00:00+00:00", "file", "png", 1, "", "", "z"),
    ]
    grouped = events(photos)
    assert list(grouped) == ["2025-07-15 · no place", "2025-07-14 · Amsterdam, NL"]
    assert [p.file for p in grouped["2025-07-14 · Amsterdam, NL"]] == ["a.jpg", "b.jpg"]


def test_an_image_too_large_to_decode_is_reported_unreadable_not_raised(tmp_path, monkeypatch):
    # Pillow refuses an oversized image with DecompressionBombError; one such file must not abort the whole listing (audit).
    import atlas_photos
    from PIL import Image

    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    Image.new("RGB", (40, 40)).save(tmp_path / "big.png")
    Image.new("RGB", (4, 4)).save(tmp_path / "small.png")
    result = atlas_photos.search(tmp_path)
    assert result.unreadable == ["big.png"]
    assert [p.file for p in result.photos] == ["small.png"]
