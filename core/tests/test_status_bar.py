"""The status bar: each source's percentage and what is left, in Settings."""

import atlas_web


def test_each_source_has_a_percentage_and_what_is_left():
    status = {
        "sources": [
            {"source_type": "documents", "total": 200, "pending": 50},
            {"source_type": "photos", "total": 3, "pending": 0},
            {"source_type": "mail", "total": 10, "pending": 30, "indexing_off": True},
            {"source_type": "notes", "total": 5, "pending": 5, "indexing_off": True},
            {"source_type": "finance", "total": 4, "pending": 0},
        ]
    }
    assert atlas_web.read_progress(status) == [
        {"name": "Documents", "percent": 75, "left": 50},
        {"name": "Photos", "percent": 100, "left": 0},
        {"name": "Mail and attachments", "percent": 0, "left": 10},
    ]
    assert atlas_web.read_progress(None) == [] and atlas_web.read_progress({"sources": [{"source_type": "documents", "total": 0, "pending": 0}]}) == []
