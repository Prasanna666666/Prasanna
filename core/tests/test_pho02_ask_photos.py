"""PHO-02 for the ordinary Ask: a photo whose file name matches every word is a passage Ask can cite. The citation is checked against the
same stored text the search returned, so a citation is verified like a document one. Synthetic data only."""

from test_unified_search import KEY, Access

from atlas_core.evidence import CitationError, check_citation
from atlas_core.photo_index import PhotoIndex


class Store:
    def __init__(self, index):
        self.index = index

    def get(self, source_id):
        return self.index.stored_source(source_id)


def _index(tmp_path):
    folder = tmp_path / "photos"
    folder.mkdir()
    from PIL import Image

    Image.new("RGB", (8, 8), "navy").save(folder / "paris-beach.jpg")
    Image.new("RGB", (8, 8), "green").save(folder / "garden.jpg")
    index = PhotoIndex(tmp_path / "photos.db", KEY, folder, "photos", access=Access())
    index.scan()
    index.run()
    return index


def test_a_photo_name_match_is_a_passage_and_its_citation_checks_out(tmp_path):
    index = _index(tmp_path)
    [hit] = index.search("photos", "paris beach")
    assert hit["evidence"]["source_type"] == "photos"
    assert hit["evidence"]["locator"] == {"kind": "span_only"}
    assert "paris-beach.jpg" in hit["text"]
    citation = {"evidence": hit["evidence"], "quote": "paris-beach.jpg"}
    assert check_citation(citation, Store(index)) == hit["text"]


def test_every_word_must_match_and_other_sources_return_nothing(tmp_path):
    index = _index(tmp_path)
    assert index.search("photos", "paris garden") == []
    assert index.search("documents", "paris") == []


def test_a_citation_of_a_photo_not_in_the_index_is_refused(tmp_path):
    index = _index(tmp_path)
    citation = {
        "evidence": {
            "source_id": "p" + "0" * 24,
            "source_type": "photos",
            "version_sha256": "0" * 64,
            "locator": {"kind": "span_only"},
            "span": {"start": 0, "end": 1},
        },
        "quote": "x",
    }
    try:
        check_citation(citation, Store(index))
    except CitationError:
        return
    raise AssertionError("an unknown photo must not verify")


def test_the_passage_names_where_the_date_came_from(tmp_path):
    index = _index(tmp_path)
    [hit] = index.search("photos", "paris beach")
    assert "(from file modified time)" in hit["text"]  # the synthetic image has no EXIF capture time
    assert index.find(words=["paris"])[0]["date_source"] == "file"


def test_an_exif_capture_time_is_named_as_exif():
    from atlas_core.photo_index import _date_source

    assert _date_source("2026:01:05 10:20:30") == "exif"
    assert _date_source("not a time") == "file"
    assert _date_source(None) == "file"
