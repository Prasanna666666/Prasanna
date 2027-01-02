"""PHO-04: the photo agent looks at each photo once, reuses an earlier index from another computer, and what it finds can be searched. Synthetic data."""

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image
from test_domains import DomainWorld

from atlas_core.contracts import validate
from atlas_core.errors import CoreError
from atlas_core.photo_earlier import earlier_photos
from atlas_core.photo_folder import read_entries
from atlas_core.photo_look import KINDS, AppleLook, colours, seen_text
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
    looked, asked = [], []

    def look(path, kinds):
        looked.append(path.name)
        asked.append(kinds)
        return {"shows": "mountain, snow", "people": "1", "text_in_photo": ""}

    def start():
        core = world.build(photos=(PHOTOS, photos), photos_key="k" * 48, photo_look=look)
        world.enable(core, PHOTOS)
        index = core.indexes[PHOTOS]
        index.request_scan()
        index.run()
        return core, index

    try:
        yield SimpleNamespace(photos=photos, looked=looked, asked=asked, start=start)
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


def test_photos_an_earlier_index_already_read_count_as_read_and_are_not_looked_at_again(world):
    database = _earlier(world.photos, digest=_digest(world.photos, "one.png"))
    before = database.read_bytes()
    core, index = world.start()
    assert index.coverage()["total"] == 2  # the earlier index's previews are not counted as photos
    core._look_at_photos()
    assert world.looked == ["two.png"] and index.looked() == 2  # one.png was read by the earlier index: taken over and counted
    text = index.search(PHOTOS, "beach dog")[0]["text"]
    assert "Shows beach, dog" in text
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


def _seen(name, sure=1.0, area=(0, 0, 1, 1), **more):
    left, low, wide, high = area
    place = SimpleNamespace(origin=SimpleNamespace(x=left, y=low), size=SimpleNamespace(width=wide, height=high))
    values = {"identifier": name, "confidence": sure, "boundingBox": place, **more}
    return SimpleNamespace(**{key: (lambda value=value: value) for key, value in values.items()})


def _words(text):
    return SimpleNamespace(topCandidates_=lambda n: [SimpleNamespace(string=lambda: text)])


def _vision(missing=(), fails=(), **found):
    names = {
        "things": "VNClassifyImageRequest",
        "animals": "VNRecognizeAnimalsRequest",
        "faces": "VNDetectFaceRectanglesRequest",
        "bodies": "VNDetectHumanRectanglesRequest",
        "words": "VNRecognizeTextRequest",
        "codes": "VNDetectBarcodesRequest",
        "papers": "VNDetectDocumentSegmentationRequest",
        "subject": "VNGenerateObjectnessBasedSaliencyImageRequest",
        "purpose": "VNCalculateImageAestheticsScoresRequest",
    }
    requests = {wanted: _Request(found.get(name, [])) for name, wanted in names.items() if name not in missing}
    broken = {id(requests[names[name]]) for name in fails}
    handler = SimpleNamespace(
        initWithURL_options_=lambda url, options: SimpleNamespace(performRequests_error_=lambda asked, error: (not broken & {id(r) for r in asked}, None))
    )
    return SimpleNamespace(**requests, VNImageRequestHandler=SimpleNamespace(alloc=lambda: handler))


def _painted(tmp_path, *parts, back="white", size=(400, 400)):
    picture = Image.new("RGB", size, back)
    for colour, (left, low, wide, high) in parts:  # as Apple measures: shares of the photo from the bottom left
        box = (int(left * size[0]), int((1 - low - high) * size[1]), int((left + wide) * size[0]), int((1 - low) * size[1]))
        picture.paste(colour, box)
    picture.save(tmp_path / "x.png")
    return tmp_path / "x.png"


def test_the_colour_of_the_dog_and_of_the_clothes_can_be_found(tmp_path):
    dog, person = (0.05, 0.05, 0.3, 0.3), (0.6, 0.2, 0.3, 0.6)
    path = _painted(tmp_path, ((120, 72, 30), dog), ((200, 20, 25), person), back=(90, 170, 80))
    seen = AppleLook(_vision(animals=[_seen("", area=dog, labels=[_seen("Dog")])], bodies=[_seen("", area=person)], things=[_seen("grass", 0.9)]), str)(path)
    assert seen["shows"] == "dog, grass" and seen["people"] == "1"
    assert "brown dog" in seen["looks"] and "person in red" in seen["looks"] and "mostly green" in seen["looks"]
    assert "Shows dog, grass, 1 person, brown dog, person in red" in seen_text(seen)


def test_everything_apples_recognition_offers_becomes_plain_words(tmp_path):
    face = _seen("", area=(0.2, 0.2, 0.5, 0.5))
    vision = _vision(
        things=[_seen("night_sky", 0.5), _seen("airport", 0.9), _seen("cat", 0.1)],
        faces=[face] * 5,
        words=[_words("Gate  B4")],
        codes=[_seen("", symbology="VNBarcodeSymbologyQR"), _seen("", symbology="VNBarcodeSymbologyEAN13")],
        papers=[_seen("")],
        purpose=[_seen("", isUtility=True)],
    )
    seen = AppleLook(vision, str)(_painted(tmp_path))
    assert seen["shows"] == "airport, night sky, QR code, barcode, document, screenshot or note, group photo, close-up of a face"
    assert seen["people"] == "5" and seen["text_in_photo"] == "Gate B4"


def test_an_older_macos_or_one_failing_kind_still_gives_the_rest(tmp_path):
    path = _painted(tmp_path)
    vision = _vision(missing=("purpose", "papers", "animals"), fails=("codes",), things=[_seen("beach", 0.9)])
    assert AppleLook(vision, str)(path)["shows"] == "beach"
    every = ("things", "animals", "faces", "bodies", "words", "codes", "papers", "subject", "purpose")
    assert AppleLook(_vision(fails=every), str)(path) is None


def test_a_format_only_apple_can_open_keeps_what_apple_saw(tmp_path):
    path = tmp_path / "x.cr3"
    path.write_bytes(b"camera raw")
    seen = AppleLook(_vision(things=[_seen("beach", 0.9)], bodies=[_seen("", area=(0, 0, 1, 1))]), str)(path)
    assert seen == {"shows": "beach", "people": "1", "looks": "", "text_in_photo": ""}


def test_what_the_picture_itself_is_like(tmp_path):
    def looks(path, **found):
        return AppleLook(_vision(things=[], **found), str)(path)["looks"]

    assert "dark photo" in looks(_painted(tmp_path, back=(5, 5, 10)))
    assert "panorama" in looks(_painted(tmp_path, back="blue", size=(900, 300))) and "mostly blue" in looks(tmp_path / "x.png")
    assert "black and white" in looks(_painted(tmp_path, ("black", (0, 0, 0.5, 1)), back="grey"))
    main = SimpleNamespace(salientObjects=lambda: [_seen("", area=(0.3, 0.3, 0.4, 0.4))])
    assert "yellow main subject" in looks(_painted(tmp_path, ((240, 220, 20), (0.3, 0.3, 0.4, 0.4)), back="grey"), subject=[main])
    exif = Image.Exif()
    exif.get_ifd(0x8769).update({0x9003: "2026:07:01 19:30:00", 0xA434: "iPhone front camera 2.7mm"})
    Image.new("RGB", (300, 300), "green").save(tmp_path / "s.jpg", exif=exif)
    assert "selfie, taken in the evening" in looks(tmp_path / "s.jpg")


@pytest.mark.parametrize(
    ("rgb", "name"),
    [
        ((200, 30, 30), "red"),
        ((240, 140, 20), "orange"),
        ((120, 72, 30), "brown"),
        ((225, 205, 165), "beige"),
        ((30, 60, 200), "blue"),
        ((30, 150, 50), "green"),
        ((235, 110, 170), "pink"),
        ((120, 40, 170), "purple"),
        ((15, 15, 15), "black"),
        ((250, 250, 250), "white"),
        ((128, 128, 128), "grey"),
    ],
)
def test_colours_have_their_everyday_names(rgb, name):
    assert colours(Image.new("RGB", (50, 50), rgb)) == [name]


def test_the_owner_chooses_what_is_looked_for_and_a_new_choice_goes_back_over_every_photo(world):
    core, index = world.start()
    core.source_watch.configure({"watcher_id": PHOTOS, "detects": {"animals": False, "colours": False}})
    core._look_at_photos()
    assert len(world.looked) == 2 and world.asked[0] == frozenset(KINDS) - {"animals", "colours"}
    listed = core.source_watch.configure({"watcher_id": PHOTOS, "detects": {"colours": True}})
    validate("WatcherList", listed, "1.1")
    row = next(item for item in listed["watchers"] if item["watcher_id"] == PHOTOS)
    assert row["detects"] == {kind: kind != "animals" for kind in KINDS}
    core._look_at_photos()
    core._look_at_photos()
    assert len(world.looked) == 4  # each existing photo once more, for the colours
    core.source_watch.configure({"watcher_id": PHOTOS, "detects": {"words": False}})
    core._look_at_photos()
    assert len(world.looked) == 4 and index.search(PHOTOS, "snow mountain")  # switching off looks at nothing again and forgets nothing
    for wrong in ({"faces": True}, {"words": "no"}, {}):
        with pytest.raises(CoreError):
            core.source_watch.configure({"watcher_id": PHOTOS, "detects": wrong})


def test_a_photo_looked_at_by_an_older_atlas_is_looked_at_again(world):
    core, index = world.start()
    for source_id, stat in index._conn.execute("SELECT id, stat FROM photos").fetchall():
        index.keep_seen(source_id, stat, {"shows": "beach", "description": "An old note.", "looked": "yes"})
    core._look_at_photos()
    assert len(world.looked) == 2
    text = index.search(PHOTOS, "beach")[0]["text"]
    assert "An old note." in text and "Shows beach, mountain, snow" in text


def test_photos_on_a_drive_that_is_not_connected_wait_for_it(world):
    core, index = world.start()
    away = world.photos.with_name("away")
    world.photos.rename(away)
    core._look_at_photos()
    assert world.looked == [] and index.not_looked_at() is not None
    away.rename(world.photos)
    core._look_at_photos()
    assert len(world.looked) == 2


def test_only_the_chosen_kinds_are_asked_of_apple(tmp_path):
    vision = _vision(things=[_seen("beach", 0.9)], words=[_words("Gate B4")], faces=[_seen("")])
    seen = AppleLook(vision, str)(_painted(tmp_path), frozenset({"words"}))
    assert seen == {"shows": "", "people": "", "looks": "", "text_in_photo": "Gate B4"}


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
    _core, index = world.start()
    for number in range(4):
        _photo(world.photos, f"more{number}.png", "white")
    asked = []
    index.request_scan()
    index.run(yield_to=lambda: asked.append(1) or len(asked) > 2)
    kept = index.coverage()
    assert 2 <= kept["total"] < 6 and not kept["scan_complete"]
    index.run()
    assert index.coverage()["total"] == 6 and index.coverage()["scan_complete"]
