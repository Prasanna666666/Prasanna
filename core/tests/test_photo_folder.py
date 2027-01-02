"""The photos folder reader: metadata records only. Synthetic files, no real photos."""

import os
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from atlas_core.photo_folder import FolderPhotos, read_folder


def make(folder: Path, name: str, when: float) -> Path:
    path = folder / name
    path.write_bytes(b"synthetic")
    os.utime(path, (when, when))
    return path


def test_photos_and_videos_are_read_with_kind_and_utc_time(tmp_path):
    make(tmp_path, "a.JPG", 1_700_000_000)
    make(tmp_path, "clip.mov", 1_700_000_100)
    records = read_folder(tmp_path)
    kinds = {r.fields["kind"] for r in records}
    assert kinds == {"photo", "video"} and len(records) == 2
    taken = next(r for r in records if r.fields["kind"] == "photo").fields["taken"]
    assert datetime.fromisoformat(taken) == datetime.fromtimestamp(1_700_000_000, UTC)


def test_other_files_and_missing_folders_give_nothing(tmp_path):
    make(tmp_path, "notes.txt", 1_700_000_000)
    assert read_folder(tmp_path) == []
    assert read_folder(tmp_path / "missing") == []


def test_links_are_not_followed(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    make(real, "p.jpg", 1_700_000_000)
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "link.jpg").symlink_to(real / "p.jpg")
    assert read_folder(folder) == []


def test_record_ids_are_stable_and_distinct_per_file(tmp_path):
    make(tmp_path, "one.png", 1_700_000_000)
    make(tmp_path, "two.png", 1_700_000_000)
    first = read_folder(tmp_path)
    again = read_folder(tmp_path)
    assert [r.record_id for r in first] == [r.record_id for r in again]
    assert len({r.record_id for r in first}) == 2


def test_the_folder_source_gives_its_snapshot(tmp_path):
    make(tmp_path, "x.heic", 1_700_000_000)
    assert len(FolderPhotos(tmp_path).metadata_snapshot()) == 1


def test_the_read_is_bounded(tmp_path, monkeypatch):
    import atlas_core.photo_folder as module

    monkeypatch.setattr(module, "MAX_FILES", 2)
    for i in range(5):
        make(tmp_path, f"p{i}.jpg", 1_700_000_000 + i)
    assert len(read_folder(tmp_path)) == 2


def test_the_timeline_counts_the_folder_records_by_month(tmp_path):
    from atlas_core.photo_timeline import timeline

    make(tmp_path, "a.jpg", 1_700_000_000)
    make(tmp_path, "b.mp4", 1_700_000_100)
    report = timeline(read_folder(tmp_path), "photos", datetime(2030, 1, 1, tzinfo=UTC), {})
    assert report["state"] == "metadata_snapshot" and report["total_in_snapshot"] == 2
    assert report["months"] == [{"month": "2023-11", "photos": 1, "videos": 1}]


def test_heic_and_other_image_types_give_their_exif_details(tmp_path):
    from PIL import Image

    from atlas_core.photo_folder import file_details

    exif = Image.Exif()
    exif[0x010F] = "Synthetic Phone"
    formats = [("shot.heic", "HEIF"), ("shot.png", "PNG"), ("shot.bmp", "BMP"), ("shot.webp", "WEBP")]
    Image.init()
    if "HEIF" not in Image.SAVE:  # HEIC needs the optional pillow-heif extra (core/pyproject.toml [heic]); not installed here
        formats = [item for item in formats if item[1] != "HEIF"]
    for name, fmt in formats:
        path = tmp_path / name
        Image.new("RGB", (5, 2), "white").save(path, format=fmt, **({"exif": exif} if fmt in ("HEIF", "WEBP") else {}))
        details = file_details(path, "photo", name)
        assert details["width"] == "5" and details["height"] == "2", name
        assert details["image_format"] in ("HEIF", "PNG", "BMP", "WEBP"), name


def test_gps_becomes_decimal_latitude_and_longitude(tmp_path):
    from PIL import Image

    from atlas_core.photo_folder import file_details

    gps = Image.Exif().get_ifd(0x8825)
    gps.update({1: "S", 2: (33.0, 52.0, 0.0), 3: "E", 4: (151.0, 12.0, 0.0), 5: 0, 6: 10.5})
    exif = Image.Exif()
    exif[0x8825] = gps
    path = tmp_path / "gps.jpg"
    Image.new("RGB", (4, 3)).save(path, format="JPEG", exif=exif)
    details = file_details(path, "photo", "gps.jpg")
    assert abs(float(details["latitude"]) - (-33.866667)) < 1e-5  # south is negative
    assert abs(float(details["longitude"]) - 151.2) < 1e-5  # east is positive
    assert details["altitude_m"] == "10.5"
