"""Photo index: full scan with progress and stop, saved per-photo records, owner labels, summaries and proposed albums.
All images are synthetic and generated in the test; nothing real is read."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_index
from atlas_index import (
    SOFT_SHARPNESS,
    LabelError,
    ScanJob,
    build_records,
    change_label,
    load_labels,
    propose_albums,
    run_scan,
    summarize,
)
from atlas_photos import search
from atlas_web import render_index


@pytest.fixture(autouse=True)
def sealed_cache():
    # SEC-06: the cache is sealed; these tests run with a synthetic key (never a real one).
    import atlas_cache_box

    atlas_cache_box.activate(bytes(range(32)))
    yield
    atlas_cache_box.deactivate()


def sharp_image(path: Path) -> None:
    image = Image.new("RGB", (120, 120), "white")
    draw = ImageDraw.Draw(image)
    for x in range(0, 120, 8):
        draw.line([(x, 0), (x, 119)], fill="black", width=2)
    image.save(path, "PNG")


def blurred_image(path: Path) -> None:
    sharp = Image.new("RGB", (120, 120), "white")
    ImageDraw.Draw(sharp).rectangle([30, 30, 90, 90], fill="black")
    sharp.filter(ImageFilter.GaussianBlur(12)).save(path, "PNG")


def gps_jpeg(path: Path, when: str, lat, lon, colour: int = 9) -> None:
    exif = Image.Exif()
    exif[0x8825] = {1: "N", 2: lat, 3: "E", 4: lon}
    exif[36867] = when
    Image.new("RGB", (32, 32), (colour, colour, colour)).save(path, "JPEG", exif=exif.tobytes())


@pytest.fixture
def folder(tmp_path):
    sharp_image(tmp_path / "grid.png")
    blurred_image(tmp_path / "soft.png")
    Image.new("RGB", (16, 16), (200, 0, 0)).save(tmp_path / "red.jpg", "JPEG")
    return tmp_path


def job_run(folder, **kw):
    job = ScanJob()
    job.begin()
    run_scan(folder, job, use_clip=False)
    return job


def test_a_full_scan_saves_a_record_per_photo_and_a_second_scan_reuses_them(folder):
    first = job_run(folder)
    assert first.status == "done" and first.total == 3 and first.done == 3
    assert first.computed == 3 and first.reused == 0
    second = job_run(folder)
    assert second.status == "done" and second.computed == 0 and second.reused == 3


def test_the_sharpness_score_separates_sharp_from_blurred_synthetic_images(folder):
    job_run(folder)
    records = {r.file: r for r in build_records(folder, search(folder).photos)}
    assert records["grid.png"].sharpness > SOFT_SHARPNESS
    assert records["soft.png"].sharpness < SOFT_SHARPNESS
    assert records["soft.png"].soft and not records["grid.png"].soft
    assert records["grid.png"].sharpness > 2 * SOFT_SHARPNESS
    assert (records["grid.png"].width, records["grid.png"].height) == (120, 120)


def test_a_stop_keeps_the_chunks_already_finished(folder, monkeypatch):
    monkeypatch.setattr(atlas_index, "CHUNK", 1)
    job = ScanJob()
    job.begin()
    real_save = atlas_index.add_to_cache
    calls = []

    def stop_after_first_chunk(*args, **kwargs):
        real_save(*args, **kwargs)
        calls.append(1)
        job.stop_requested.set()

    monkeypatch.setattr(atlas_index, "add_to_cache", stop_after_first_chunk)
    run_scan(folder, job, use_clip=False)
    assert job.status == "stopped" and job.done == 1
    monkeypatch.setattr(atlas_index, "add_to_cache", real_save)
    rest = job_run(folder)
    assert rest.reused == 1 and rest.computed == 2  # the finished photo was kept, the rest were done now


def test_a_damaged_image_is_counted_as_unreadable_not_scanned(folder):
    (folder / "broken.jpg").write_bytes(b"not an image")
    job = job_run(folder)
    assert job.unreadable == 1 and job.total == 3


def test_a_label_is_added_removed_and_follows_a_renamed_file(folder):
    change_label(folder, "red.jpg", "holiday", add=True)
    change_label(folder, "red.jpg", "holiday", add=True)  # no duplicates
    assert list(load_labels(folder).values()) == [["holiday"]]
    change_label(folder, "red.jpg", "holiday", add=False)
    assert load_labels(folder) == {}
    change_label(folder, "red.jpg", "beach", add=True)
    (folder / "red.jpg").rename(folder / "renamed.jpg")
    records = {r.file: r for r in build_records(folder, search(folder).photos)}
    assert records["renamed.jpg"].labels == ["beach"]


@pytest.mark.parametrize(
    ("file", "text", "message"),
    [
        ("red.jpg", "   ", "needs some text"),
        ("red.jpg", "x" * 41, "at most 40"),
        ("missing.jpg", "beach", "not in the folder"),
    ],
)
def test_bad_labels_are_refused_with_the_reason(folder, file, text, message):
    with pytest.raises(LabelError, match=message):
        change_label(folder, file, text, add=True)


def test_summary_and_proposals_come_from_the_saved_records(folder):
    gps = (52.0, 22.0, 3.6), (4.0, 54.0, 15.6)
    for name, colour in (("trip1.jpg", 10), ("trip2.jpg", 20), ("trip3.jpg", 30)):  # different bytes, so different photos
        gps_jpeg(folder / name, "2025:07:14 10:00:00", *gps, colour=colour)
    change_label(folder, "trip1.jpg", "canal", add=True)
    change_label(folder, "trip2.jpg", "canal", add=True)
    job = job_run(folder)
    photos = search(folder).photos
    records = build_records(folder, photos)
    counts = summarize(records, photos, job.unreadable, job.skipped)
    assert counts["photos"] == 6 and counts["labelled"] == 2
    titles = [p["title"] for p in propose_albums(photos, records)]
    assert any(t.startswith("Place: ") for t in titles)
    assert "Label: canal" in titles


def test_the_library_page_shows_status_counts_and_proposals(folder):
    job = job_run(folder)
    site = SimpleNamespace(docs=folder, photos=folder, scan=job, lock=__import__("threading").Lock(), save_topics=False)
    body = render_index(site).decode()
    assert "Scan: done" in body and "3 of 3 photos checked" in body
    assert "Proposals only" in body and "Stop scan" not in body and "Scan all photos" in body


def test_a_second_scan_cannot_start_while_one_is_running():
    job = ScanJob()
    assert job.begin() is True
    assert job.begin() is False


def test_a_scan_with_the_picture_model_saves_the_visual_data_too(folder):
    pytest.importorskip("fastembed")
    from test_atlas_photos import CLIP_SKIP, _clip_model_present

    if not _clip_model_present():
        pytest.skip(CLIP_SKIP)
    job = ScanJob()
    job.begin()
    run_scan(folder, job, use_clip=True)
    assert job.status == "done"
    from atlas_photos import load_cache

    saved = load_cache(folder)
    assert all("clip" in entry and "ocr" in entry and "meta" in entry for entry in saved.values())
    again = ScanJob()
    again.begin()
    run_scan(folder, again, use_clip=True)
    assert again.computed == 0 and again.reused == 3


def test_a_separate_photo_folder_is_the_one_scanned_and_listed(tmp_path):
    # Owner decision (22 Dec 2026): photos can sit in their own folder (e.g. an external drive), separate from the documents folder.
    from atlas_web import Site, _all_photos
    from PIL import Image

    documents = tmp_path / "documents"
    photos = tmp_path / "photos"
    (photos / "2019" / "beach").mkdir(parents=True)
    documents.mkdir()
    Image.new("RGB", (16, 16), (200, 0, 0)).save(photos / "2019" / "beach" / "shell.jpg", "JPEG")
    site = Site(documents, save_topics=False, photos=photos)
    assert site.photos == photos and site.docs == documents
    assert [p.file for p in _all_photos(site)] == ["2019/beach/shell.jpg"]


def test_without_a_photo_folder_the_documents_folder_is_used(tmp_path):
    from atlas_web import Site

    documents = tmp_path / "documents"
    documents.mkdir()
    assert Site(documents, save_topics=False).photos == documents
