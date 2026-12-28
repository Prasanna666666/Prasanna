"""PHO-04: the photo agent looks at each photo once, reuses an earlier index from another computer, and what it finds can be searched. Synthetic data."""

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from test_domains import DomainWorld

from atlas_core.photo_earlier import earlier_photos
from atlas_core.photo_folder import read_entries
from atlas_core.photo_look import AppleLook, seen_text
from atlas_core.rules import load_rules

PHOTOS = load_rules().photo_timeline_source
OLD = """
CREATE TABLE items(id INTEGER PRIMARY KEY, path TEXT, rel_path TEXT, size INTEGER, sha256 TEXT, place TEXT, missing INTEGER NOT NULL DEFAULT 0);
CREATE TABLE file_metadata(item_id INTEGER PRIMARY KEY, reader_version INTEGER, sha256 TEXT, data TEXT, read_at REAL);
CREATE TABLE photo_labels(item_id INTEGER, label TEXT, score REAL, source TEXT);
CREATE TABLE photo_text(item_id INTEGER, text TEXT, score REAL);
CREATE TABLE people(id INTEGER PRIMARY KEY, name TEXT, hidden INTEGER NOT NULL DEFAULT 0);
CREATE TABLE faces(id INTEGER PRIMARY KEY, item_id INTEGER, person_id INTEGER);
CREATE TABLE events(id INTEGER PRIMARY KEY, start TEXT, stop TEXT, n INTEGER, place TEXT, country TEXT);
CREATE TABLE photo_events(item_id INTEGER PRIMARY KEY, event_id INTEGER);
CREATE TABLE photo_vision(item_id INTEGER PRIMARY KEY, model TEXT, data TEXT, read_at REAL);
"""


def _photo(folder: Path, name: str, colour: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8), colour).save(folder / name)


def _digest(folder: Path, name: str) -> str:
    from hashlib import sha256

    return sha256((folder / name).read_bytes()).hexdigest()


def _earlier(folder: Path, *, digest: str | None, relative: str = "elsewhere/IMG.png", version: int = 15) -> Path:
    data = folder / "Aperture" / "data"
    data.mkdir(parents=True)
    (folder / "MacBackup.sparsebundle" / "bands").mkdir(parents=True)
    Image.new("RGB", (4, 4), "grey").save(folder / "MacBackup.sparsebundle" / "bands" / "x.png")  # a backup is not a photo folder
    Image.new("RGB", (4, 4), "grey").save(data / "preview.png")  # the earlier index's own previews are not photos
    db = sqlite3.connect(data / "aperture.db")
    db.executescript(OLD)
    db.execute("INSERT INTO items(id, path, rel_path, size) VALUES (1, '/Volumes/OldMac/IMG.png', ?, 1)", (relative,))
    db.execute("INSERT INTO file_metadata VALUES (1, 1, ?, '{}', 0)", (digest,))
    db.executemany("INSERT INTO photo_labels VALUES (1,?,?,?)", [("beach", 0.9, "vision"), ("dog", 0.8, "clip"), ("maybe", 0.1, "clip"), ("2024", 1.0, "meta")])
    db.execute("INSERT INTO photo_text VALUES (1, 'Strandcafe', 0.9)")
    db.executemany("INSERT INTO people VALUES (?,?,?)", [(1, "Test Person", 0), (2, None, 0), (3, "Hidden Person", 1)])
    db.executemany("INSERT INTO faces(item_id, person_id) VALUES (1,?)", [(1,), (2,), (3,)])
    db.execute("INSERT INTO events VALUES (1, '2024-07-01', '2024-07-05', 9, 'Zandvoort', 'Netherlands')")
    db.execute("INSERT INTO photo_events VALUES (1, 1)")
    db.execute("INSERT INTO photo_vision VALUES (1, 'm', ?, 0)", (json.dumps({"caption": "A dog runs along the water.", "people": {"count": 2}}),))
    db.execute(f"PRAGMA user_version={version}")
    db.commit()
    db.close()
    return data / "aperture.db"


@pytest.fixture
def world(tmp_path):
    world, photos = DomainWorld(tmp_path), tmp_path / "pictures"
    _photo(photos, "one.png", "blue")
    _photo(photos, "two.png", "red")
    looked = []

    def look(path):
        looked.append(path.name)
        return {"shows": "mountain, snow", "people": "1", "text_in_photo": ""}

    def start():
        core = world.build(photos=(PHOTOS, photos), photos_key="k" * 48, photo_look=look)
        world.enable(core, PHOTOS)
        index = core.indexes[PHOTOS]
        index.request_scan()
        index.run()
        return core, index

    try:
        yield SimpleNamespace(photos=photos, looked=looked, start=start)
    finally:
        world.close()


def test_each_photo_is_looked_at_once_and_can_be_found_by_what_it_shows(world):
    core, index = world.start()
    core._look_at_photos()
    core._look_at_photos()
    assert sorted(world.looked) == ["one.png", "two.png"]
    found = index.search(PHOTOS, "snow mountain")
    assert len(found) == 2 and "Shows mountain, snow, 1 person." in found[0]["text"]
    assert index.stored_source(found[0]["evidence"]["source_id"]).text == found[0]["text"]  # the citation is checked against the same words
    assert index.shown() == [("mountain", 2), ("snow", 2)]
    _photo(world.photos, "one.png", "green")  # another picture under the same name
    index.request_scan()
    index.run()
    core._look_at_photos()
    assert world.looked.count("one.png") == 2


def test_results_from_another_computer_are_reused_and_only_the_rest_is_looked_at(world):
    database = _earlier(world.photos, digest=_digest(world.photos, "one.png"))
    before = database.read_bytes()
    core, index = world.start()
    assert index.coverage()["total"] == 2  # the earlier index's previews are not counted as photos
    core._look_at_photos()
    assert world.looked == ["two.png"]
    text = index.search(PHOTOS, "beach dog")[0]["text"]
    assert "one.png" in text and "A dog runs along the water." in text and "Test Person" in text and "Strandcafe" in text
    assert "Hidden Person" not in text and "maybe" not in text and "/Volumes" not in text
    assert index.search(PHOTOS, "zandvoort")
    assert database.read_bytes() == before


def test_a_photo_is_matched_by_its_place_in_the_folder_when_the_earlier_index_has_no_digest(world):
    _earlier(world.photos, digest=None, relative="one.png")
    size = (world.photos / "one.png").stat().st_size
    earlier = earlier_photos(world.photos)
    assert earlier.look({"file_name": "one.png", "size_bytes": str(size)}) is None  # another size: not the same photo
    assert earlier.look({"file_name": "one.png", "size_bytes": "1"})["names"] == "Test Person"
    earlier.close()


@pytest.mark.parametrize("version", [3, 99])
def test_an_unknown_format_is_left_alone(world, version):
    _earlier(world.photos, digest=None, version=version)
    assert earlier_photos(world.photos) is None
    assert len(read_entries(world.photos)) == 2


def test_nothing_is_looked_at_without_permission(world):
    core, _ = world.start()
    core.designation.withdraw(PHOTOS, "withdraw-photos")
    core._look_at_photos()
    assert world.looked == [] and core._photo_shown() == []


class _Request:
    def __init__(self, found):
        self._found = found

    def alloc(self):
        return self

    init = alloc

    def results(self):
        return self._found


def test_apples_recognition_becomes_plain_words():
    def label(name, sure):
        return SimpleNamespace(identifier=lambda: name, confidence=lambda: sure)

    text = SimpleNamespace(topCandidates_=lambda n: [SimpleNamespace(string=lambda: "Gate  B4")])
    handler = SimpleNamespace(initWithURL_options_=lambda url, options: SimpleNamespace(performRequests_error_=lambda requests, error: (True, None)))
    vision = SimpleNamespace(
        VNClassifyImageRequest=_Request([label("night_sky", 0.5), label("airport", 0.9), label("cat", 0.1)]),
        VNDetectFaceRectanglesRequest=_Request([1, 2]),
        VNRecognizeTextRequest=_Request([text]),
        VNImageRequestHandler=SimpleNamespace(alloc=lambda: handler),
    )
    seen = AppleLook(vision, str)(Path("/x.jpg"))
    assert seen == {"shows": "airport, night sky", "people": "2", "text_in_photo": "Gate B4"}
    assert seen_text(seen) == " Shows airport, night sky, 2 people. Text in the photo: Gate B4."


def test_a_large_library_is_matched_quickly(world):
    import time

    database = _earlier(world.photos, digest=None)
    db = sqlite3.connect(database)
    db.executemany("INSERT INTO items(id, rel_path, size, sha256) VALUES (?,?,?,?)", [(n, f"2024/{n}.jpg", n, f"{n:064x}") for n in range(2, 60_000)])
    db.executemany("INSERT INTO photo_labels VALUES (?,?,1.0,'vision')", [(n, "tree") for n in range(2, 60_000)])
    db.execute("CREATE INDEX l ON photo_labels(item_id)")
    db.commit()
    db.close()
    earlier = earlier_photos(world.photos)
    started = time.monotonic()
    assert all(earlier.look({"content_sha256": f"{n:064x}"})["shows"] == "tree" for n in range(2, 5_000))
    assert time.monotonic() - started < 10
    earlier.close()


def test_an_interrupted_first_read_keeps_what_it_has_and_goes_on_from_there(world):
    core, index = world.start()
    for number in range(4):
        _photo(world.photos, f"more{number}.png", "white")
    asked = []
    index.request_scan()
    index.run(yield_to=lambda: asked.append(1) or len(asked) > 2)  # noqa: PLR2004 - a question arrives part of the way
    kept = index.coverage()
    assert 2 <= kept["total"] < 6 and not kept["scan_complete"]  # noqa: PLR2004
    index.run()
    assert index.coverage()["total"] == 6 and index.coverage()["scan_complete"]  # noqa: PLR2004
