"""A Mac launch and a restore use the same local lock and preserve other files."""

import os

import pytest

from atlas_core import folder_lock, keyrestore
from atlas_core.app import CoreAlreadyRunning, acquire_data_dir


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo"])
def test_setup_and_restore_never_follow_or_replace_unrelated_lock_nodes(tmp_path, kind):
    current = tmp_path / "store"
    current.mkdir()
    original = tmp_path / "owner"
    original.write_bytes(b"synthetic owner file")
    node = current / folder_lock.FOLDER_LOCK
    if kind == "symlink":
        node.symlink_to(original)
    elif kind == "hardlink":
        os.link(original, node)
    else:
        os.mkfifo(node)
    before = node.lstat()
    with pytest.raises(CoreAlreadyRunning):
        acquire_data_dir(current)
    with pytest.raises(keyrestore.KeyRestoreError, match="target_in_use"):
        keyrestore.reserve(current)
    assert keyrestore._live(current)
    assert node.lstat().st_ino == before.st_ino
    assert original.read_bytes() == b"synthetic owner file"


def test_core_and_restore_both_hold_the_same_lock_without_unlinking_the_name(tmp_path):
    current = tmp_path / "store"
    fd = acquire_data_dir(current)
    lock = current / folder_lock.FOLDER_LOCK
    untouched = lock.stat().st_ino
    try:
        with pytest.raises(keyrestore.KeyRestoreError, match="target_in_use"):
            keyrestore.reserve(current)
    finally:
        os.close(fd)
    fd = keyrestore.reserve(current)
    try:
        with pytest.raises(CoreAlreadyRunning):
            acquire_data_dir(current)
        assert lock.stat().st_ino == untouched
    finally:
        os.close(fd)
    assert not keyrestore._live(current)


def test_late_lock_replacement_refuses_without_removing_either_file(tmp_path, monkeypatch):
    folder = tmp_path / "store"
    folder.mkdir()
    lock = folder / folder_lock.FOLDER_LOCK
    original = folder / "first"
    real = folder_lock.fcntl.flock

    def replace(fd, flags):
        real(fd, flags)
        lock.rename(original)
        lock.write_bytes(b"synthetic replacement")

    monkeypatch.setattr(folder_lock.fcntl, "flock", replace)
    with pytest.raises(CoreAlreadyRunning):
        acquire_data_dir(folder)
    assert lock.read_bytes() == b"synthetic replacement" and original.is_file()
