"""One search across sources: photos matched on every detail with filters, and text passages from another source, each result naming its
source and coverage. A filter is never answered by a source that cannot apply it. Synthetic data only."""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "kit" / "src"))

from atlas_core.photo_index import PhotoIndex
from atlas_core.unified_search import unified_search

KEY = "k" * 64


class Access:
    def __init__(self, allowed=("photos", "documents")):
        self.allowed = set(allowed)

    def permitted(self, source_type):
        return source_type in self.allowed


class TextIndex:
    """A stand-in for the document or mail index: passages with exact evidence."""

    def __init__(self, source_type, passages, complete=True):
        self.source_type = source_type
        self._passages = passages
        self._complete = complete

    def search(self, source_type, query):
        return [p for p in self._passages if all(w.lower() in p["text"].lower() for w in query.split())] if source_type == self.source_type else []

    def coverage(self):
        return {"total": len(self._passages), "complete": self._complete}


def _jpeg(folder: Path, name: str, make: str, lat=None, lon=None) -> None:
    from PIL import Image

    exif = Image.Exif()
    exif[0x010F] = make
    if lat is not None:
        gps = exif.get_ifd(0x8825)
        gps.update({1: "N" if lat >= 0 else "S", 2: (abs(lat), 0.0, 0.0), 3: "E" if lon >= 0 else "W", 4: (abs(lon), 0.0, 0.0)})
        exif[0x8825] = gps
    Image.new("RGB", (4, 3), "white").save(folder / name, format="JPEG", exif=exif)


@pytest.fixture
def photos(tmp_path):
    folder = tmp_path / "photos"
    folder.mkdir()
    _jpeg(folder, "paris.jpg", "Synthetic Camera", 48.8566, 2.3522)
    _jpeg(folder, "beach.jpg", "Other Camera")
    os.utime(folder / "paris.jpg", (1_700_000_000, 1_700_000_000))
    os.utime(folder / "beach.jpg", (1_700_100_000, 1_700_100_000))
    index = PhotoIndex(tmp_path / "photos.db", KEY, folder, "photos", access=Access())
    index.run()
    index.request_scan()
    index.run()
    yield index
    index.close()


def test_a_word_from_any_photo_detail_finds_the_photo(photos):
    result = unified_search("synthetic", indexes={"photos": photos}, access=Access())
    assert [r["title"] for r in result["results"]] == ["paris.jpg"]  # matched on the camera tag
    assert result["results"][0]["source_type"] == "photos"


def test_every_word_must_match_and_results_name_their_source(photos):
    assert unified_search("paris", indexes={"photos": photos}, access=Access())["results"][0]["title"] == "paris.jpg"
    assert unified_search("paris beach", indexes={"photos": photos}, access=Access())["results"] == []


def test_a_filter_is_applied_exactly_and_by_place(photos):
    near_paris = unified_search("", indexes={"photos": photos}, access=Access(), filters={"near": [48.85, 2.35, 50]})
    assert [r["title"] for r in near_paris["results"]] == ["paris.jpg"]
    newer = unified_search("", indexes={"photos": photos}, access=Access(), filters={"since": "2023-11-15T00:00:00"})
    assert [r["title"] for r in newer["results"]] == ["beach.jpg"]


def test_a_source_that_cannot_apply_a_filter_is_skipped_not_answered(photos):
    text = TextIndex("documents", [{"evidence": {"source_id": "d1", "source_type": "documents"}, "text": "lease renewal"}])
    result = unified_search("lease", indexes={"photos": photos, "documents": text}, access=Access(), filters={"min_bytes": 1})
    documents = next(c for c in result["coverage"] if c["source_type"] == "documents")
    assert documents == {
        "source_type": "documents",
        "searched": False,
        "reason": "filter_not_supported",
        "total": 1,
        "complete": True,
    }  # the count and completeness are the index's own
    assert all(r["source_type"] == "photos" for r in result["results"])


def test_text_passages_from_documents_are_returned_with_their_evidence(photos):
    text = TextIndex(
        "documents", [{"evidence": {"source_id": "d1", "source_type": "documents", "locator": {"kind": "block", "block": 0}}, "text": "lease renewal date"}]
    )
    result = unified_search("lease renewal", indexes={"photos": photos, "documents": text}, access=Access())
    hit = next(r for r in result["results"] if r["source_type"] == "documents")
    assert hit["score"] == 2 and hit["evidence"]["locator"] == {"kind": "block", "block": 0}
    assert result["results"][0]["score"] >= result["results"][-1]["score"]  # best match first


def test_a_source_not_permitted_is_not_searched_and_an_incomplete_index_is_not_called_complete(photos):
    text = TextIndex("mail", [{"evidence": {"source_id": "m1", "source_type": "mail"}, "text": "invoice"}], complete=False)
    result = unified_search("invoice", indexes={"photos": photos, "mail": text}, access=Access(allowed=("photos",)))
    mail = next(c for c in result["coverage"] if c["source_type"] == "mail")
    assert mail["searched"] is False and mail["reason"] == "not_permitted"
    assert result["results"] == []
    open_access = Access(allowed=("mail",))
    partial = unified_search("invoice", indexes={"mail": text}, access=open_access)
    assert partial["coverage"][0]["complete"] is False and partial["results"][0]["source_id"] == "m1"


def test_an_empty_query_with_no_filter_searches_nothing(photos):
    assert unified_search("   ", indexes={"photos": photos}, access=Access())["state"] == "empty_query"


class RevokedAfterFirstRead(Access):
    """Permitted when each source is first checked; a revocation takes effect after the first source has been read."""

    def __init__(self):
        super().__init__(allowed=("documents", "photos"))
        self.checks = 0

    def permitted(self, source_type):
        self.checks += 1
        if self.checks > 2:  # the first source's check and its read, then the final checks
            return source_type != "documents"
        return super().permitted(source_type)


def test_a_revocation_during_a_multi_source_search_leaves_no_earlier_results(photos):
    text = TextIndex("documents", [{"evidence": {"source_id": "d1", "source_type": "documents"}, "text": "lease renewal"}])
    result = unified_search("lease", indexes={"documents": text, "photos": photos}, access=RevokedAfterFirstRead())
    assert all(r["source_type"] != "documents" for r in result["results"])  # the documents read happened, its results are withheld
    documents = next(c for c in result["coverage"] if c["source_type"] == "documents")
    assert documents["searched"] is False and documents["reason"] == "not_permitted" and documents["matched"] == 0


class ChangedGrant(Access):
    """The first check binds the grant; the owner re-grants the source before the final check, so the answer is bound to a grant no longer in force."""

    def __init__(self):
        super().__init__(allowed=("documents",))
        self.grant = "first"
        self.checks = 0

    def grant_id(self, source_type):
        return self.grant

    def permitted(self, source_type):
        self.checks += 1
        if self.checks > 1:
            self.grant = "second"
        return super().permitted(source_type)


def test_a_grant_changed_during_the_search_is_not_answered(photos):
    text = TextIndex("documents", [{"evidence": {"source_id": "d1", "source_type": "documents"}, "text": "invoice"}])
    result = unified_search("invoice", indexes={"documents": text}, access=ChangedGrant())
    assert result["results"] == []
    assert result["coverage"][0]["searched"] is False


class AtomicRevocation:
    """Every grant is current until the one atomic final check; that check then withdraws `revoked`. It records how often the check ran."""

    def __init__(self, revoked):
        self.revoked = set(revoked)
        self.retain_calls = 0

    def permitted(self, source_type):
        return True

    def grant_id(self, source_type):
        return f"grant-{source_type}"

    def retain_granted(self, observed):
        self.retain_calls += 1
        return {source for source in observed if source not in self.revoked}


def test_a_filtered_source_that_reported_counts_loses_them_when_its_grant_is_withdrawn(photos):
    text = TextIndex("documents", [{"evidence": {"source_id": "d1", "source_type": "documents"}, "text": "lease"}])
    access = AtomicRevocation(revoked={"documents"})
    result = unified_search("lease", indexes={"documents": text, "photos": photos}, access=access, filters={"min_bytes": 1})
    documents = next(c for c in result["coverage"] if c["source_type"] == "documents")
    assert documents == {"source_type": "documents", "searched": False, "reason": "not_permitted", "total": 0, "matched": 0, "complete": False}


def test_the_final_grant_check_is_one_atomic_call_over_every_bound_source(photos):
    text = TextIndex("documents", [{"evidence": {"source_id": "d1", "source_type": "documents"}, "text": "invoice"}])
    access = AtomicRevocation(revoked={"documents"})
    result = unified_search("invoice", indexes={"documents": text, "photos": photos}, access=access)
    assert access.retain_calls == 1  # one check for all sources, not one per source
    assert all(r["source_type"] != "documents" for r in result["results"])
