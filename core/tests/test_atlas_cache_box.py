"""SEC-06: the website's saved photo data and owner labels are sealed at rest. Synthetic data and a synthetic key only."""

import json
import os
import stat
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import atlas_cache_box as box
import atlas_index

KEY = bytes(range(32))


@pytest.fixture(autouse=True)
def active():
    box.activate(KEY)
    yield
    box.deactivate()


def test_a_saved_value_reads_back_and_the_file_holds_no_clear_text(tmp_path):
    path = tmp_path / "labels.json"
    box.save_json(path, "labels", {"a.jpg": ["holiday"]})
    assert box.load_json(path, "labels") == {"a.jpg": ["holiday"]}
    assert b"holiday" not in path.read_bytes() and b"a.jpg" not in path.read_bytes()


def test_the_file_is_private_owner_only(tmp_path):
    path = tmp_path / "labels.json"
    box.save_json(path, "labels", {"a.jpg": ["x"]})
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_a_blob_moved_to_another_file_name_is_refused(tmp_path):
    # the file name is the associated data, so the labels blob cannot be read as the photo cache
    labels, photos = tmp_path / "labels.json", tmp_path / "photos.json"
    box.save_json(labels, "labels", {"a.jpg": ["x"]})
    photos.write_bytes(labels.read_bytes())
    assert box.load_json(photos, "photos") is None


def test_a_tampered_blob_is_treated_as_empty(tmp_path):
    path = tmp_path / "labels.json"
    box.save_json(path, "labels", {"a.jpg": ["x"]})
    envelope = json.loads(path.read_bytes())
    envelope["ct"] = envelope["ct"][:-4] + ("AAAA" if not envelope["ct"].endswith("AAAA") else "BBBB")
    path.write_bytes(json.dumps(envelope).encode())
    assert box.load_json(path, "labels") is None


def test_a_different_key_cannot_open_the_cache(tmp_path):
    path = tmp_path / "labels.json"
    box.save_json(path, "labels", {"a.jpg": ["x"]})
    box.activate(bytes(range(1, 33)))
    assert box.load_json(path, "labels") is None


def test_with_no_key_nothing_is_read_or_written(tmp_path):
    path = tmp_path / "labels.json"
    box.save_json(path, "labels", {"a.jpg": ["x"]})
    box.deactivate()
    assert box.locked()
    assert box.load_json(path, "labels") is None
    with pytest.raises(box.CacheLocked):
        box.save_json(tmp_path / "other.json", "labels", {})
    assert not (tmp_path / "other.json").exists()


def test_owner_labels_refuse_to_save_without_a_key(tmp_path):
    box.deactivate()
    with pytest.raises(atlas_index.LabelError) as refused:
        atlas_index._save_labels(tmp_path, {"a.jpg": ["x"]})
    assert "Keychain key" in str(refused.value)


def test_an_older_plain_json_file_is_read_once_and_sealed_on_the_next_save(tmp_path):
    path = tmp_path / "labels.json"
    path.write_text(json.dumps({"a.jpg": ["holiday"]}), encoding="utf-8")
    assert box.load_json(path, "labels") == {"a.jpg": ["holiday"]}
    box.save_json(path, "labels", {"a.jpg": ["holiday"]})
    assert b"holiday" not in path.read_bytes()


def test_the_key_comes_from_the_keychain_store_as_32_bytes():
    class FakeItems:
        def secret(self, name):
            assert name == "website-cache"
            return "ab" * 32

    assert box.key_from_keychain(FakeItems()) == bytes.fromhex("ab" * 32)
    with pytest.raises(ValueError):
        box.activate(b"short")


def test_plain_labels_whose_text_looks_like_an_envelope_are_kept(tmp_path):
    # Audit finding 26 (21 Dec): a byte search for "v" and "ct" took plain labels with those words for a sealed file and discarded them.
    path = tmp_path / "labels.json"
    path.write_text(json.dumps({"a" * 64: ["v", "ct"]}), encoding="utf-8")
    assert box.load_json(path, "labels") == {"a" * 64: ["v", "ct"]}


def test_two_writers_of_one_file_each_get_their_own_temp_file_and_the_file_is_whole_json(tmp_path, monkeypatch):
    """F3: both writers used the same temp name (path.with_suffix('.tmp')). One writer's rename published the other's temp file and the other's rename then failed. Each save needs its own temp file, and both saves succeed."""
    path = tmp_path / "labels.json"
    box.save_json(path, "labels", {"who": "seed"})
    box.save_json(path, "labels", {"who": "second"})
    assert box.load_json(path, "labels") == {"who": "second"}  # sequential writers: last one wins, whole

    barrier = threading.Barrier(2, timeout=5)
    real_fsync, real_replace = os.fsync, os.replace
    published: list[str] = []

    def fsync(fd):
        barrier.wait()  # both writers have written their temp file before either publishes
        real_fsync(fd)

    def replace(src, dst):
        published.append(Path(src).name)
        real_replace(src, dst)

    monkeypatch.setattr(box.os, "fsync", fsync)
    monkeypatch.setattr(box.os, "replace", replace)
    errors: list[str] = []

    def writer(who: str) -> None:
        try:
            box.save_json(path, "labels", {"who": who, "pad": "x" * 4096})
        except Exception as error:
            errors.append(f"{who}: {error!r}")

    threads = [threading.Thread(target=writer, args=(who,)) for who in ("A", "B")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert errors == []
    assert len(set(published[-2:])) == 2  # each interleaved writer published its own temp file
    assert box.load_json(path, "labels") in ({"who": "A", "pad": "x" * 4096}, {"who": "B", "pad": "x" * 4096})
    assert list(tmp_path.glob("*.tmp")) == []  # no temp file is left behind
