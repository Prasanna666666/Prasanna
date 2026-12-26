"""UC-039 / UC-L04 / DOC-04 / PRD-Q09 / PRD-Q13 (review R11): the website's link must let the Home page read index progress and unreadable-file reasons.
Synthetic data only: a fake client returns Core-shaped replies, no real documents or Core."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_core_link
import atlas_web

STATUS_REPLY = {
    "state": "needs_attention",
    "indexed": 10,
    "total": 13,
    "newest_indexed": None,
    "failed": [{"reason_code": "extraction_failed", "count": 2}, {"reason_code": "ocr_required", "count": 1}],
    "paused": None,
    "sources": [],
}
UNREADABLE_REPLY = {
    "files": [
        {
            "source_type": "documents",
            "file_id": "d" + "0" * 24,
            "format": "pdf",
            "reason_code": "ocr_required",
            "size_bytes": 2048,
            "modified": None,
        }
    ],
    "truncated": False,
}


class FakeClient:
    def __init__(self, replies):
        self.replies = replies
        self.paths = []

    def get(self, path):
        self.paths.append(path)
        return self.replies.get(path)


def test_the_index_status_and_unreadable_routes_are_on_the_website_allow_list():
    assert "/v1/index/status" in atlas_core_link.FETCH_PATHS
    assert "/v1/index/unreadable" in atlas_core_link.FETCH_PATHS


def test_the_website_can_read_index_status_from_the_core():
    client = FakeClient({"/v1/index/status": STATUS_REPLY})
    assert atlas_core_link.CoreLink(client).fetch("/v1/index/status") == STATUS_REPLY
    assert client.paths == ["/v1/index/status"]


def test_the_website_can_read_unreadable_files_from_the_core():
    client = FakeClient({"/v1/index/unreadable": UNREADABLE_REPLY})
    assert atlas_core_link.CoreLink(client).fetch("/v1/index/unreadable") == UNREADABLE_REPLY


def test_the_home_index_panel_shows_progress_and_the_reason_for_each_unreadable_file():
    client = FakeClient({"/v1/index/status": STATUS_REPLY, "/v1/index/unreadable": UNREADABLE_REPLY})
    link = atlas_core_link.CoreLink(client)
    panel = atlas_web.index_panel(link.fetch("/v1/index/status"), link.fetch("/v1/index/unreadable"))
    assert "10 of 13 indexed" in panel
    assert "Could not be read (extraction_failed): 2" in panel
    assert "Needs text recognition (a scan) (ocr_required) · pdf · 2048 bytes" in panel
