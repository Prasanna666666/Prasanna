"""PHO-01 on the ordinary Photos timeline: each photo carries where its date came from, the website pages through the Core's cursor, and the
link only sends a well-formed cursor. Synthetic records only."""

import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_timeline_web

from atlas_core.photo_timeline import timeline
from atlas_core.records import Record

GOOD = "0:" + "a" * 64


def _record(rid, taken, source):
    return Record(rid, "photos", taken, "x", {"kind": "photo", "taken": taken, "date_source": source})


def test_each_photo_names_the_source_of_its_date():
    now = datetime(2026, 12, 23, tzinfo=UTC)
    records = [_record("exif1", "2026-01-05T10:00:00+00:00", "exif"), _record("file1", "2026-02-10T09:00:00+00:00", "file_modified")]
    latest = timeline(records, "photos", now, {})["latest"]
    sources = {row["taken_at"][:10]: row["date_source"] for row in latest}
    assert sources == {"2026-02-10": "file_modified", "2026-01-05": "exif"}


def test_the_page_offers_older_and_newer_links_by_cursor():
    row = {"id": "p" + "0" * 24, "taken_at": "2026-01-05T10:00:00+00:00", "kind": "photo", "size": None, "favourite": False, "date_source": "exif"}
    report = {"state": "metadata_snapshot", "months": [], "latest": [row], "total_in_snapshot": 1, "next_cursor": GOOD, "previous_cursor": "100:" + "b" * 64}
    html = atlas_timeline_web.timeline_page(report).decode("utf-8")
    assert "href='/photos/timeline?cursor=0%3Aaaaa" in html
    assert "Older photos" in html and "Newer photos" in html


def test_the_report_sends_only_a_well_formed_cursor_to_the_core():
    seen = []
    atlas_timeline_web.timeline_report(lambda path: seen.append(path) or {"state": "metadata_snapshot"}, GOOD)
    atlas_timeline_web.timeline_report(lambda path: seen.append(path) or {"state": "metadata_snapshot"}, "../../etc")
    assert seen == ["/v1/photos/timeline?cursor=" + GOOD, "/v1/photos/timeline"]


def test_the_link_accepts_a_timeline_page_only_with_a_valid_cursor():
    link = atlas_core_link.CoreLink.__new__(atlas_core_link.CoreLink)
    calls = []

    class Client:
        def get(self, path):
            calls.append(path)
            return {"state": "metadata_snapshot"}

    link._client = Client()
    assert link.fetch("/v1/photos/timeline?cursor=" + GOOD) == {"state": "metadata_snapshot"}
    assert link.fetch("/v1/photos/timeline?cursor=../x") is None
    assert calls == ["/v1/photos/timeline?cursor=" + GOOD]


def test_the_label_follows_the_date_actually_used(tmp_path):
    from PIL import Image
    from test_unified_search import KEY, Access

    from atlas_core.photo_index import PhotoIndex

    folder = tmp_path / "photos"
    folder.mkdir()
    exif = Image.Exif()
    exif[0x8769] = {36867: "2026:01:05 10:20:30"}  # DateTimeOriginal in the Exif sub-block, read as UTC like the photo folder does
    Image.new("RGB", (8, 8), "navy").save(folder / "exif.jpg", exif=exif.tobytes())
    Image.new("RGB", (8, 8), "green").save(folder / "plain.png")
    index = PhotoIndex(tmp_path / "photos.db", KEY, folder, "photos", access=Access())
    index.scan()
    index.run()
    by_name = {r.title: r for r in index.metadata_snapshot()}
    assert by_name["exif.jpg"].fields["date_source"] == "exif"
    assert by_name["exif.jpg"].fields["taken"].startswith("2026-01-05T10:20:30")
    assert by_name["plain.png"].fields["date_source"] == "file_modified"
