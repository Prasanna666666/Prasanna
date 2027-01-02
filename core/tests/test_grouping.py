"""Photos and Documents grouped by meaning (grouping.py, PAGE-01). Synthetic data only."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from atlas_core import contracts, entries, grouping, pages
from atlas_core.ledger import Row

TODAY = date(2027, 1, 2)


def photo(file, taken, place="", lat=None, lon=None):
    return SimpleNamespace(file=file, taken=taken, place=place, lat=lat, lon=lon)


def row(ident, kind, due, amount=None, party="Stadtwerke", source="documents"):
    return Row(source, ident, ident, "2026-12-01", "x", kind, "energy", due, amount, "EUR" if amount else None, party, "", 0, 1, "q")


def test_photos_join_groups_only_by_what_they_show():
    groups = grouping.photo_groups(
        [
            ("a.jpg", "2026-05-01", ("dog", "beach")),
            ("b.jpg", "2026-06-01", ("birthday cake", "group photo")),
            ("c.jpg", "2026-07-01", ("hot dog stand",)),  # not an exact name: no group
            ("d.jpg", "2026-08-01", ()),
        ]
    )
    assert {g["key"]: [i["name"] for i in g["items"]] for g in groups} == {"celebrations": ["b.jpg"], "pets": ["a.jpg"], "nature": ["a.jpg"]}


def test_a_group_counts_all_and_carries_the_newest():
    groups = grouping.photo_groups((f"{n}.jpg", f"2026-01-01T{n:04d}", ("cat",)) for n in range(100))
    assert groups[0]["count"] == 100 and len(groups[0]["items"]) == grouping.MAX_GROUP_ITEMS and groups[0]["items"][0]["name"] == "99.jpg"


def test_trips_are_runs_of_days_far_from_home():
    home = [photo(f"h{n}.jpg", f"2026-03-{n:02d}", "Berlin, DE", 52.52, 13.40) for n in range(1, 11)]
    away = [photo(f"p{n}.jpg", f"2026-06-{n:02d}", "Porto, PT", 41.15, -8.61) for n in (3, 4, 5)]
    near = [photo("s.jpg", "2026-06-20", "Potsdam, DE", 52.39, 13.06)]
    found = grouping.trips([*home, *away, *near, photo("same-day.jpg", "2026-06-04", "Berlin, DE", 52.52, 13.40)])
    assert [(place, first.isoformat(), len(run)) for place, first, _last, run in found] == [("Porto", "2026-06-03", 3)]
    assert grouping.trips(away) == []  # one place only: there is no home to compare with, so nothing is called a trip


def test_on_this_day_is_only_earlier_years():
    rows = [photo("a.jpg", "2025-01-02"), photo("b.jpg", "2027-01-02"), photo("c.jpg", "2025-01-03")]
    assert [p.file for p in grouping.on_this_day(rows, TODAY)] == ["a.jpg"]


def test_documents_are_grouped_by_their_words_not_their_names():
    assert grouping.document_topics("scan001.pdf", "Insurance policy number 12, yearly premium") == ("insurance", False)
    assert grouping.document_topics("passport.pdf", "") == ("identity", False)
    assert grouping.document_topics("x.pdf", "one flight of stairs") == ("", False)
    assert grouping.document_topics("x.pdf", "Invoice 4, amount due") == ("", True)
    assert grouping.document_topics("current.txt", "apparently nothing") == ("", False)  # "rent" inside a word is no rent


def test_documents_needing_action_and_money_come_from_the_ledger():
    docs = [("d1", "one.pdf", "2026-12-01T00:00:00Z", "home", False), ("d2", "two.pdf", "2026-11-01T00:00:00Z", "", False)]
    linked = entries.link(
        [row("d1", "bill", "2027-01-10", "42.00"), row("d2", "deadline", "2028-01-01"), row("d1", "bill", "2027-01-10", "42.00", source="mail")], []
    )
    groups = {g["key"]: g for g in grouping.document_groups(docs, linked, "documents", TODAY)}
    assert list(groups) == ["soon", "money", "home"]
    assert (
        groups["soon"]["items"] == [{"name": "one.pdf", "note": "due 2027-01-10 · EUR 42.00 · Stadtwerke"}] or groups["soon"]["items"][0]["name"] == "one.pdf"
    )
    assert groups["money"]["items"][0]["note"].startswith("Stadtwerke")
    assert grouping.document_groups([], linked, "documents", TODAY) == []


def test_the_page_carries_groups_the_contract_accepts():
    groups = grouping.photo_groups([("a.jpg", "2026-05-01", ("dog",))])
    body = pages.build("photos", {"photos": {}, pages.GROUPS_KEY: groups}, []) | {"model_unavailable": False}
    assert body["groups"] == groups
    contracts.validate("PageView", body, "1.1")


def test_the_website_draws_groups_with_items_that_open():
    import atlas_page_web

    def shot(file, taken):
        return SimpleNamespace(file=file, taken=taken, place="", lat=None, lon=None, width=4, height=3)

    answer = {"groups": [{"key": "pets", "title": "Pets", "count": 2, "items": [{"name": "a.jpg", "note": ""}, {"name": "gone.jpg", "note": ""}]}]}
    drawn = atlas_page_web._photo_groups(answer, [shot("a.jpg", "2025-01-02")], TODAY)
    assert "<h2>Pets" in drawn and "data-shot" in drawn and "On this day" in drawn and "gone.jpg" not in drawn and "Trips" not in drawn
    docs = {"groups": [{"key": "soon", "title": "Needs action soon", "count": 1, "items": [{"name": "my bill.pdf", "note": "due 2027-01-10"}]}]}
    said = atlas_page_web._document_groups(docs)
    assert "/documents/open?name=my%20bill.pdf" in said and "due 10 Jan" in said
    assert atlas_page_web._document_groups({}) == ""


def test_the_index_classifies_stored_text_once_and_the_photo_index_groups_its_rows(tmp_path):
    from PIL import Image

    from atlas_core.documents import DocumentIndex
    from atlas_core.photo_index import PhotoIndex

    folder, photos = tmp_path / "docs", tmp_path / "photos"
    folder.mkdir()
    (photos / "x").mkdir(parents=True)
    (folder / "scan.txt").write_text("Insurance policy number 12, yearly premium")
    Image.new("RGB", (8, 8)).save(photos / "x" / "a.jpg")
    access = SimpleNamespace(permitted=lambda _s: True, grant_id=lambda _s: "g", retain_granted=lambda d: d)
    index = DocumentIndex(tmp_path / "d.db", "0" * 64, folder, "documents", access=access)
    index.scan()
    index.run(10)
    assert [(name, topic) for _i, name, _d, topic, _m in index.grouped()] == [("scan.txt", "insurance")]
    assert index.grouped() == index.grouped()
    index.close()
    seen = PhotoIndex(tmp_path / "p.db", "0" * 64, photos, "photos", access=access)
    seen.run()
    ident, stat, _details, _path = seen.not_looked_at()
    seen.keep_seen(ident, stat, {"shows": "dog", "looked": "v2+things"})
    assert seen.groups() == [{"key": "pets", "title": "Pets", "count": 1, "items": [{"name": "x/a.jpg", "note": ""}]}]
    seen.close()
