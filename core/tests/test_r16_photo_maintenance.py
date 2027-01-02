"""R16 (review comment 7996650960): with a document folder and a photo folder both enabled, the maintenance round must refresh the photos
without failing, index newly added photos, and keep indexing documents. Synthetic documents and EXIF-free synthetic photo files only."""

import os
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kit" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_operations_api import OpsWorld

PHOTO_KEY = "p" * 64


def _photo(folder: Path, name: str, when: float) -> None:
    path = folder / name
    path.write_bytes(b"\x89PNG synthetic")  # EXIF-free: the file facts are the only details
    os.utime(path, (when, when))


def test_maintenance_refreshes_photos_and_documents_together(tmp_path):
    photos = tmp_path / "photos"
    photos.mkdir()
    _photo(photos, "first.png", 1_700_000_000)
    world = OpsWorld(tmp_path, photos=("photos", photos), photos_key=PHOTO_KEY)
    core = world.build()
    try:
        (world.docs / "note.txt").write_text("Synthetic marker zebracorn.", encoding="utf-8")
        world.enable(core, "documents", "photos")
        core._maintenance_round()  # must not raise: the photo refresh is part of the round
        assert core.indexes["photos"].coverage()["total"] == 1
        assert core.indexes["photos"].coverage()["complete"] is True

        _photo(photos, "second.png", 1_700_000_100)  # a newly added photo
        world.clock.now = world.clock.now + timedelta(hours=1)  # the source's watch cadence has passed, so the Core looks at the folder again
        core._maintenance_round()
        assert core.indexes["photos"].coverage()["total"] == 2
        assert {p["file_name"] for p in core.indexes["photos"].find()} == {"first.png", "second.png"}

        documents = core.indexes["documents"]
        documents.scan()
        while documents.run(20)["pending"]:
            pass
        assert list(documents.search("documents", "zebracorn"))
    finally:
        world.close()
